"""Vérifier les fills de chaque vault suivi contre la source (5/12/2026) — Florent : « il ne vérifie pas les données du
coffre », « reproduire les données à la seconde », « Fais ce qui est encore possible »."""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import verifier_fills as VF  # noqa: E402

V = "0xd2c555b02faa9814a6cc9f458dd41f7bc6d0d381"
NOW = 1_796_400_000_000
T = NOW - 3 * 86_400_000                 # dans l'horizon de 7 jours


def _brut(tid: int, t: int) -> dict:
    """Un fill tel que l'API userFillsByTime le rend."""
    return {"coin": "BTC", "px": "51000.0", "sz": "0.01", "side": "B", "time": t, "startPosition": "0.0",
            "dir": "Open Long", "closedPnl": "0.0", "hash": f"0x{tid:064x}", "oid": 900 + tid, "crossed": True,
            "fee": "0.1", "tid": tid, "feeToken": "USDC"}


def _coffre(racine: Path, tids_connus: list[int]) -> None:
    from hl_observer.collection import vault_fills_backfill as VB

    lignes = [{**x, "source": "LIVE_POLL"} for x in VB.parser_fills([_brut(t, T + t) for t in tids_connus], vault=V)]
    chemin = racine / "runtime/coffre_certifie/local/shards/fills_forward/a__vault_fills_poll.jsonl.gz"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(gzip.compress(("\n".join(json.dumps(x) for x in lignes) + "\n").encode()))
    index = {"shards": [{"shard": chemin.relative_to(racine).as_posix(), "famille": "fills_forward",
                         "ts_min_ms": T, "ts_max_ms": NOW - 86_400_000}]}
    (racine / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps(index), encoding="utf-8")
    (racine / "runtime/data").mkdir(parents=True, exist_ok=True)
    (racine / "runtime/data/vaults_suivis.json").write_text(json.dumps({"vaults": [V]}), encoding="utf-8")


class _Limiteur:
    intervalle_s = 0.0


def _poster(pages: list[list[dict]] | Exception, appels: list):
    def poster(vault, a, b):
        appels.append((vault, a, b))
        if isinstance(pages, Exception):
            raise pages
        return pages.pop(0) if pages else []
    return poster


def test_seuls_les_fills_absents_du_coffre_sont_ecrits_et_le_curseur_avance(tmp_path: Path, monkeypatch) -> None:
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    assert BVF is not None
    _coffre(tmp_path, [1, 2])
    appels: list = []
    bilan = VF.executer(tmp_path, budget_s=60, now_ms=NOW, limiteur=_Limiteur(), journal=lambda _t: None,
                        poster=_poster([[_brut(1, T + 1), _brut(2, T + 2), _brut(3, T + 3)]], appels))
    assert bilan[V]["etat"] == "COMPLET" and bilan[V]["source"] == 3 and bilan[V]["manquants_ajoutes"] == 1
    (ligne,) = [json.loads(x) for x in (tmp_path / VF.SORTIE).read_text(encoding="utf-8").splitlines()]
    assert ligne["tid"] == 3 and ligne["source"] == VF.SOURCE and ligne["causal_forward_eligible"] is False
    assert appels[0][1] == NOW - VF.HORIZON_J * 86_400_000, "première fois : tout l'horizon"
    fin = NOW - 86_400_000
    assert VF.charger_etat(tmp_path)["vaults"][V]["verifie_jusqu_a_ms"] == fin, "vérifié jusqu'au dernier fill scellé"
    appels.clear()
    VF.executer(tmp_path, budget_s=60, now_ms=NOW, limiteur=_Limiteur(), journal=lambda _t: None,
                poster=_poster([], appels))
    assert appels == [], "déjà vérifié jusqu'au dernier fill scellé : aucune requête"


def test_une_reponse_incomplete_ou_une_panne_n_avance_rien_de_trop(tmp_path: Path, monkeypatch) -> None:
    from hl_observer.collection import collecte_fiable as CF
    from hl_observer.collection import vault_fills_backfill as VB

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    _coffre(tmp_path, [])
    debut = NOW - VF.HORIZON_J * 86_400_000
    panne = VF.executer(tmp_path, budget_s=60, now_ms=NOW, limiteur=_Limiteur(), journal=lambda _t: None,
                        poster=_poster(OSError("réseau"), []))
    assert panne[V]["etat"] == "ECHEC"
    assert VF.charger_etat(tmp_path)["vaults"][V]["verifie_jusqu_a_ms"] == debut, "panne : rien d'acquis"
    pleines = [[_brut(10_000 + k * VB.CAP_USERFILLS + j, T + k * 10_000 + j) for j in range(VB.CAP_USERFILLS)]
               for k in range(VF.MAX_PAGES)]
    quota = VF.executer(tmp_path, budget_s=60, now_ms=NOW, limiteur=_Limiteur(), journal=lambda _t: None,
                        poster=_poster(pleines, []))
    assert quota[V]["etat"] == "QUOTA_EPUISE"
    jusqu_a = VF.charger_etat(tmp_path)["vaults"][V]["verifie_jusqu_a_ms"]
    assert debut < jusqu_a < NOW - 86_400_000, "vu jusqu'au curseur seulement ; la suite au passage suivant"


def test_un_fill_ajoute_passe_le_vrai_certificateur(tmp_path: Path, monkeypatch) -> None:
    import sceller_coffre_local as S

    from hl_observer.collection import collecte_fiable as CF

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    monkeypatch.setenv("COFFRE_SANS_PARALLELE", "1")
    _coffre(tmp_path, [1])
    VF.executer(tmp_path, budget_s=60, now_ms=NOW, limiteur=_Limiteur(), journal=lambda _t: None,
                poster=_poster([[_brut(1, T + 1), _brut(7, T + 7)]], []))
    (tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").unlink()    # coffre neuf : seul le fichier ajouté compte
    assert S.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    index = json.loads((tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text(encoding="utf-8"))
    (shard,) = [s for s in index["shards"] if s.get("famille") == "fills_backfill"]
    assert shard["deposes"] == 1
    assert '"tid":7' in gzip.decompress((tmp_path / shard["shard"]).read_bytes()).decode("utf-8")


def _coffre_ledger(racine: Path, connus: list[dict], ts_min_ms: int = T) -> None:
    chemin = racine / "runtime/coffre_certifie/local/shards/vault_ledger/a__vault_ledger.jsonl.gz"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(gzip.compress(("\n".join(json.dumps(x) for x in connus) + "\n").encode()))
    index = json.loads((racine / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text(encoding="utf-8"))
    index["shards"].append({"shard": chemin.relative_to(racine).as_posix(), "famille": "vault_ledger",
                            "ts_min_ms": ts_min_ms, "ts_max_ms": NOW - 86_400_000})
    (racine / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps(index), encoding="utf-8")


def test_les_mouvements_de_fonds_absents_sont_ajoutes_seuls(tmp_path: Path, monkeypatch) -> None:
    from hl_observer.collection import collecte_fiable as CF
    from hl_observer.collection import vault_ledger as VL

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    _coffre(tmp_path, [])
    brut = [{"time": T + 5, "hash": "0xaa", "delta": {"type": "vaultDeposit", "vault": V, "user": "0x1", "usdc": "100.0"}},
            {"time": T + 9, "hash": "0xbb", "delta": {"type": "vaultDeposit", "vault": V, "user": "0x2", "usdc": "50.0"}}]
    (deja,) = VL.parser_ledger([brut[0]], vault=V)
    _coffre_ledger(tmp_path, [deja])
    pages = {"n": 0}

    def poster(vault, a, b):
        pages["n"] += 1
        return [x for x in brut if a <= x["time"] <= b]

    bilan = VF.executer_ledger(tmp_path, budget_s=60, now_ms=NOW, poster=poster, limiteur=_Limiteur(),
                               journal=lambda _t: None)
    assert bilan[V]["etat"] == "COMPLET" and bilan[V]["manquants_ajoutes"] == 1
    (ligne,) = [json.loads(x) for x in (tmp_path / VF.SORTIE_LEDGER).read_text(encoding="utf-8").splitlines()]
    assert ligne["hash"] == "0xbb" and ligne["source"] == VF.SOURCE
    assert pages["n"] >= 7, "une fenêtre par jour sur l'horizon de 7 jours"


def test_une_fenetre_en_echec_arrete_le_curseur_du_ledger(tmp_path: Path, monkeypatch) -> None:
    from hl_observer.collection import collecte_fiable as CF

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    _coffre(tmp_path, [])
    _coffre_ledger(tmp_path, [])

    def poster(vault, a, b):
        if a > T:
            raise OSError("réseau")
        return []

    bilan = VF.executer_ledger(tmp_path, budget_s=60, now_ms=NOW, poster=poster, limiteur=_Limiteur(),
                               journal=lambda _t: None)
    assert bilan[V]["etat"] == "ECHEC_PARTIEL"
    assert VF.charger_etat(tmp_path)["ledger"][V]["verifie_jusqu_a_ms"] < NOW - 86_400_000


def test_un_arret_demande_finit_le_vault_en_cours_puis_s_arrete(tmp_path: Path, monkeypatch) -> None:
    """7/12/2026 : fills et mouvements de fonds tournent pendant les réparations locales ; un arrêt demandé laisse
    finir le vault en cours (lignes écrites, curseur sauvé), puis s'arrête avant le suivant."""
    import threading

    from hl_observer.collection import collecte_fiable as CF

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    _coffre(tmp_path, [1])
    autre = "0x" + "e" * 40
    (tmp_path / "runtime/data/vaults_suivis.json").write_text(json.dumps({"vaults": [V, autre]}), encoding="utf-8")
    arret, vus = threading.Event(), []

    def poster(vault, a, b):
        vus.append(vault)
        arret.set()
        return []

    bilan = VF.executer(tmp_path, budget_s=60, now_ms=NOW, limiteur=_Limiteur(), journal=lambda _t: None,
                        poster=poster, arret=arret)
    assert len(bilan) == 1 and len(set(vus)) == 1, "un seul vault : celui en cours, fini"
    assert len(VF.charger_etat(tmp_path)["vaults"]) == 1, "son curseur est sauvé"
    _coffre_ledger(tmp_path, [])
    arret.clear()
    vus.clear()
    ledger = VF.executer_ledger(tmp_path, budget_s=60, now_ms=NOW, poster=poster, limiteur=_Limiteur(),
                                journal=lambda _t: None, arret=arret)
    assert len(ledger) == 1 and len(set(vus)) == 1


def test_la_verification_profonde_retrouve_un_fill_d_un_ancien_trou_et_reprend(tmp_path: Path, monkeypatch) -> None:
    """8/12/2026 — Florent : « Il ne faut pas de trou ! ». La vérification ordinaire ne regarde que les 7 derniers
    jours ; les trous des 20-22/11 restaient hors de portée. Le mode PROFOND vérifie une période ancienne choisie contre
    la source (l'API garde les 10 000 fills les plus récents), verse les fills absents dans la sortie que le
    Certificateur scelle, note ce qui est fait, et ne redemande rien au passage suivant."""
    from hl_observer.collection import collecte_fiable as CF

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    _coffre(tmp_path, [1, 2])
    ancien = NOW - 15 * 86_400_000                   # hors de l'horizon de 7 jours
    appels: list = []
    poster = _poster([[_brut(9, ancien)]], appels)
    assert VF.executer(tmp_path, budget_s=60, now_ms=NOW, limiteur=_Limiteur(), journal=lambda _t: None,
                       poster=_poster([], [])) is not None
    assert not (tmp_path / VF.SORTIE).exists() or "\"tid\": 9" not in (tmp_path / VF.SORTIE).read_text(encoding="utf-8")
    debut, fin = NOW - 20 * 86_400_000, NOW - 10 * 86_400_000
    bilan = VF.executer_profond(tmp_path, debut_ms=debut, fin_ms=fin, now_ms=NOW, poster=poster,
                                limiteur=_Limiteur(), journal=lambda _t: None)
    assert bilan[V]["manquants_ajoutes"] == 1 and bilan[V]["etat"] == "COMPLET"
    (ligne,) = [json.loads(x) for x in (tmp_path / VF.SORTIE).read_text(encoding="utf-8").splitlines()
                if json.loads(x).get("tid") == 9]
    assert ligne["source"] == VF.SOURCE and ligne["causal_forward_eligible"] is False, "rattrapé, jamais « en direct »"
    assert appels[0][1] == debut and appels[0][2] <= fin
    appels.clear()
    assert VF.executer_profond(tmp_path, debut_ms=debut, fin_ms=fin, now_ms=NOW, poster=poster,
                               limiteur=_Limiteur(), journal=lambda _t: None) == {}
    assert appels == [], "période déjà vérifiée : rien n'est redemandé"


def test_la_verification_profonde_du_ledger_retrouve_un_ancien_mouvement_et_reprend(tmp_path: Path,
                                                                                     monkeypatch) -> None:
    """8/12/2026 — même trou que les fills : les mouvements de fonds plus vieux que 7 jours n'étaient jamais
    revérifiés. Le mode PROFOND du ledger vérifie une période ancienne choisie, n'ajoute que l'absent, ne touche pas
    au curseur ordinaire et ne redemande rien une fois la période faite."""
    from hl_observer.collection import collecte_fiable as CF
    from hl_observer.collection import vault_ledger as VL

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    _coffre(tmp_path, [])
    ancien = NOW - 15 * 86_400_000
    brut = [{"time": ancien, "hash": "0xaa", "delta": {"type": "vaultDeposit", "vault": V, "user": "0x1", "usdc": "1"}},
            {"time": ancien + 9, "hash": "0xbb", "delta": {"type": "vaultDeposit", "vault": V, "user": "0x2",
                                                           "usdc": "2"}}]
    (deja,) = VL.parser_ledger([brut[0]], vault=V)
    _coffre_ledger(tmp_path, [deja], ts_min_ms=ancien)
    appels: list = []

    def poster(vault, a, b):
        appels.append((a, b))
        return [x for x in brut if a <= x["time"] <= b]

    debut, fin = NOW - 20 * 86_400_000, NOW - 10 * 86_400_000
    bilan = VF.executer_ledger_profond(tmp_path, debut_ms=debut, fin_ms=fin, now_ms=NOW, poster=poster,
                                       limiteur=_Limiteur(), journal=lambda _t: None)
    assert bilan[V]["etat"] == "COMPLET" and bilan[V]["manquants_ajoutes"] == 1
    (ligne,) = [json.loads(x) for x in (tmp_path / VF.SORTIE_LEDGER).read_text(encoding="utf-8").splitlines()]
    assert ligne["hash"] == "0xbb" and ligne["causal_forward_eligible"] is False
    assert min(a for a, _b in appels) == debut and max(b for _a, b in appels) <= fin
    assert V not in VF.charger_etat(tmp_path).get("ledger", {}), "le curseur ordinaire n'est pas touché"
    appels.clear()
    assert VF.executer_ledger_profond(tmp_path, debut_ms=debut, fin_ms=fin, now_ms=NOW, poster=poster,
                                      limiteur=_Limiteur(), journal=lambda _t: None) == {}
    assert appels == []


def test_fill_source_sans_tid_n_est_jamais_compte_comme_deja_present(tmp_path: Path, monkeypatch) -> None:
    from hl_observer.collection import collecte_fiable as CF

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    source = _brut(77, T + 7)
    source.pop("tid")
    bilan = VF.verifier_un_vault(tmp_path, V, T, T + 1000, tids=None,
                                 poster=lambda *_: [source], limiteur=_Limiteur(), now_ms=NOW)
    assert bilan["etat"] == "ECHEC"
    assert bilan["motif"] == "IDENTIFIANT_SOURCE_INVALIDE"
    assert bilan["deja_au_coffre"] is None
    assert bilan["manquants_ajoutes"] == 0
    assert bilan["verifie_jusqu_a_ms"] == T
    assert not (tmp_path / VF.SORTIE).exists()


def test_reponse_ledger_non_liste_reste_incomplete(tmp_path: Path, monkeypatch) -> None:
    from hl_observer.collection import collecte_fiable as CF

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    bilan = VF.verifier_ledger_un_vault(tmp_path, V, T, T + 3000, connus=set(),
                                        poster=lambda *_: {"error": "temporarily unavailable"},
                                        limiteur=_Limiteur(), now_ms=NOW)
    assert bilan["etat"] == "ECHEC_PARTIEL"
    assert bilan["deja_au_coffre"] is None
    assert bilan["manquants_ajoutes"] == 0
    assert bilan["verifie_jusqu_a_ms"] == T
    assert not (tmp_path / VF.SORTIE_LEDGER).exists()


def test_ledger_sature_a_la_granularite_minimale_n_est_pas_complet(tmp_path: Path, monkeypatch) -> None:
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF

    monkeypatch.setattr(CF, "ceder_au_direct", lambda *a, **k: 0.0)
    monkeypatch.setattr(CF, "prendre_la_pause", lambda *a, **k: 0.0)
    page = [{"time": T + 1, "hash": f"0x{i:064x}", "delta": {"type": "deposit", "usdc": "1"}}
            for i in range(BVF.CAP_LEDGER)]
    bilan = VF.verifier_ledger_un_vault(tmp_path, V, T, T + 3000, connus=set(),
                                        poster=lambda *_: page, limiteur=_Limiteur(), now_ms=NOW)
    assert bilan["etat"] == "ECHEC_PARTIEL"
    assert bilan["deja_au_coffre"] is None
    assert bilan["manquants_ajoutes"] == 0
    assert bilan["verifie_jusqu_a_ms"] == T
    assert not (tmp_path / VF.SORTIE_LEDGER).exists()
