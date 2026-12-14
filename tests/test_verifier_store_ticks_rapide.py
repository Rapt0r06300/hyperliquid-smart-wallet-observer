"""Vérification des ticks : chaque ligne lue avec le lecteur JSON rapide, repli standard (7/12/2026).

Mesuré pendant la passe du 7/12 : l'étape 3/3 (magasin de ticks natifs, « jusqu'au bout ») tourne à 100 % d'un cœur
pendant des heures ; chaque morceau est décompressé et CHAQUE ligne validée avec ``json.loads``. Le lecteur rapide
(orjson, déjà la règle de lecture du scelleur) fait le même travail ; ce qu'il refuse est relu par la lecture
standard : exactement les mêmes lignes acceptées ou refusées, mêmes compteurs, même empreinte.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import verifier_store_ticks as V  # noqa: E402


def _morceau(dossier: Path, lignes: list[str]) -> Path:
    p = dossier / "ticks.000001.jsonl.gz"
    p.write_bytes(gzip.compress("".join(x + "\n" for x in lignes).encode("utf-8")))
    return p


def _tick(recu: int, **extra) -> str:
    return json.dumps({"schema_version": V.TICK_RECORD_SCHEMA, "received_ts_ms": recu, **extra})


def test_les_lignes_ordinaires_ne_passent_plus_par_la_lecture_standard(tmp_path: Path, monkeypatch) -> None:
    pytest.importorskip("orjson")
    morceau = _morceau(tmp_path, [_tick(1_796_000_000_000 + i, px="1.5") for i in range(500)])
    attendu = V._sha256_et_stats_ticks(morceau)

    def interdit(*_a, **_k):
        raise AssertionError("lecture standard utilisée pour une ligne ordinaire")

    monkeypatch.setattr(V.json, "loads", interdit)
    assert V._sha256_et_stats_ticks(morceau) == attendu
    assert attendu == (hashlib.sha256(morceau.read_bytes()).hexdigest(), 500, 1_796_000_000_000, 1_796_000_000_499)


def test_memes_lignes_acceptees_et_refusees_qu_avec_la_lecture_standard(tmp_path: Path) -> None:
    geant = _tick(1_796_000_000_000, n=10 ** 20)                 # entier hors 64 bits : orjson le refuse
    morceau = _morceau(tmp_path, [_tick(1_796_000_000_001), geant, _tick(1_796_000_000_002)])
    assert V._sha256_et_stats_ticks(morceau)[1:] == (3, 1_796_000_000_000, 1_796_000_000_002)
    mauvais = _morceau(tmp_path, [_tick(1_796_000_000_001), '{"schema_version": "autre", "received_ts_ms": 5}'])
    with pytest.raises(ValueError, match="événement ticks invalide à la ligne 2"):
        V._sha256_et_stats_ticks(mauvais)
    casse = _morceau(tmp_path, [_tick(1_796_000_000_001), "{pas du json"])
    with pytest.raises(ValueError):
        V._sha256_et_stats_ticks(casse)


def test_la_base_n_est_plus_validee_apres_chaque_morceau(tmp_path: Path, monkeypatch) -> None:
    """7/12/2026 — mesuré sur ce disque : une validation SQLite par ligne coûte 4 ms (une pour tout un lot : 0,003 ms
    par ligne) ; la vérification validait après CHAQUE morceau (~250 000 au rattrapage du 7/12 : ~17 min). Validation
    au plus toutes les 2 s : un arrêt brutal ne fait perdre que les dernières secondes, refaites au passage suivant ;
    jamais une preuve enregistrée sans avoir été faite. Mêmes résultats."""
    from tests import test_verifier_store_ticks as T

    for i in range(40):
        T._shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", f"ticks.1-2.{i:03d}.jsonl.gz")
    validations = {"n": 0}
    vraie = V._connexion

    class Compteur:
        def __init__(self, cnx):
            self._cnx = cnx

        def commit(self):
            validations["n"] += 1
            return self._cnx.commit()

        def __getattr__(self, nom):
            return getattr(self._cnx, nom)

    monkeypatch.setattr(V, "_connexion", lambda path: Compteur(vraie(path)))
    resume = V.verifier_store(tmp_path, budget_s=1e9)
    assert resume["complet"] and resume["shards_verifies"] == 40 and resume["anomalies"] == 0
    assert validations["n"] < 15, f"{validations['n']} validations pour 40 morceaux"
    reprise = V.verifier_store(tmp_path, budget_s=1e9)
    assert reprise["shards_verifies"] == 40 and reprise["verifies_ce_passage"] == 0, "les preuves sont bien gardées"


def test_la_verification_donne_son_avancement_dossier_par_dossier(tmp_path: Path) -> None:
    """7/12/2026 : sans avancement, l'écran du Certificateur restait figé des heures (« L'écran est bug je crois »)."""
    from tests import test_verifier_store_ticks as T

    for instrument in ("BTC", "ETH", "SOL"):
        T._shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", instrument, "ticks.1-2.001.jsonl.gz")
    vus: list[dict] = []
    resume = V.verifier_store(tmp_path, budget_s=1e9, progression=vus.append, intervalle_progression_s=0.0)
    assert resume["complet"] and resume["shards_verifies"] == 3
    assert [v["ticks_dossiers_faits"] for v in vus] == [1, 2, 3]
    assert vus[-1]["ticks_controles"] == 3 and vus[-1]["ticks_anomalies"] == 0
    assert vus[-1]["ticks_dossier"].endswith("hyperliquid_mainnet_readonly/bbo/SOL")
    assert all("ticks_dossiers_connus" in v for v in vus)


def _morceau_invalide(root: Path, nom: str) -> Path:
    """Un morceau dont une ligne n'a pas d'heure de réception (le défaut Bybit du 8/12) : invalide pour toujours."""
    dossier = root / V.STORE / "bybit_public_readonly" / "native_market" / "ARKM"
    (dossier / "shards").mkdir(parents=True, exist_ok=True)
    chemin = dossier / "shards" / nom
    lignes = [json.dumps({"schema_version": V.TICK_RECORD_SCHEMA, "received_ts_ms": 0, "event_kind": "SNAPSHOT"})]
    chemin.write_bytes(gzip.compress(("\n".join(lignes) + "\n").encode("utf-8")))
    chemin.with_name(nom + ".manifest.json").write_text(json.dumps({
        "bytes": chemin.stat().st_size, "event_count": 1, "file_name": nom, "first_received_ts_ms": 0,
        "last_received_ts_ms": 0, "sha256": hashlib.sha256(chemin.read_bytes()).hexdigest(),
        "schema_version": "alina.tick_shard_manifest.v2", "stream_name": "ticks", "read_only": True,
        "real_execution": False}), encoding="utf-8")
    (dossier / "ticks.manifest.json").write_text(json.dumps({"immutable_shards": [nom]}), encoding="utf-8")
    return chemin


def test_un_morceau_immuable_deja_juge_invalide_n_est_plus_relu(tmp_path: Path, monkeypatch) -> None:
    """8/12/2026 — mesuré : 298 247 morceaux invalides (261 438 Bybit, lignes sans heure de réception) étaient
    RELUS à chaque passe. Même fichier, même manifeste, mêmes règles → même verdict : il n'est plus relu, il reste
    compté comme anomalie ; si les règles de vérification changent, il est relu."""
    from tests import test_verifier_store_ticks as T

    T._shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1-2.001.jsonl.gz")
    _morceau_invalide(tmp_path, "ticks.0-0.002.jsonl.gz")
    premier = V.verifier_store(tmp_path, budget_s=1e9)
    assert premier["shards_verifies"] == 1 and premier["anomalies"] == 1
    relus: list[str] = []
    vrai = V.verifier_shard

    def tracer(shard, **k):
        relus.append(Path(shard).name)
        return vrai(shard, **k)

    monkeypatch.setattr(V, "verifier_shard", tracer)
    second = V.verifier_store(tmp_path, budget_s=1e9)
    assert relus == [], f"relus sans raison : {relus}"
    assert second["anomalies"] == 1, "toujours compté comme anomalie"
    monkeypatch.setattr(V, "REGLES_VERIFICATION", V.REGLES_VERIFICATION + "-nouvelles")
    V.verifier_store(tmp_path, budget_s=1e9)
    # 13/12/2026 : règles changées -> TOUT est relu, le morceau invalide comme le valide (contrat :
    # test_verifier_store_ticks.py::test_changement_des_regles_invalide_les_preuves_et_la_generation ; une règle
    # nouvelle peut invalider un morceau jugé bon). Ce test vérifie que l'invalide en fait partie.
    assert sorted(relus) == ["ticks.0-0.002.jsonl.gz", "ticks.1-2.001.jsonl.gz"], "règles changées : tout est relu"
