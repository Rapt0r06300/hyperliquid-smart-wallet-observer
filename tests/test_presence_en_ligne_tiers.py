"""Mesure AI (Grok Bot, 16/12/2026) : un fichier des tiers retiré du disque mais inscrit au dépôt PRIVÉ
(runtime/donnees_en_ligne/EN_LIGNE_TIERS.ndjson, même empreinte) n'est ni redemandé à la source, ni effacé d'une
preuve, ni sauté en silence. Sans inscription en ligne, chaque lecteur garde son comportement d'avant."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import telecharger_donnees as TD  # noqa: E402

JOUR = 86400.0
MAINTENANT = 2_000_000_000.0


def _inscrire_en_ligne(root: Path, rel: str, octets: bytes) -> None:
    p = root / "runtime" / "donnees_en_ligne" / "EN_LIGNE_TIERS.ndjson"
    p.parent.mkdir(parents=True, exist_ok=True)
    ligne = {"tag": "tiers-test-1", "piece": "p001.tar", "sha256_piece": "0" * 64, "taille_piece": 1,
             "fichiers": [{"chemin": rel, "sha256": hashlib.sha256(octets).hexdigest(), "octets": len(octets)}]}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(ligne) + "\n")


def _verse_puis_retire(root: Path, source: str, rel: str, octets: bytes, meta: dict, *, en_ligne: bool) -> Path:
    jeu, nom = rel.split("/", 1)
    TD.verser(root, source, jeu, nom, octets, meta)
    f = root / TD.DOSSIER / source / rel
    if en_ligne:
        _inscrire_en_ligne(root, (TD.DOSSIER / source / rel).as_posix(), octets)
    f.unlink()        # ce que fait donnees_vers_releases.retirer : le manifeste de la source n'est pas touché
    return f


# 1. telecharger_donnees.deja_la : avant, False => tout le jeu redemandé à la source.
@pytest.mark.parametrize("en_ligne", [True, False])
def test_deja_la_vrai_si_retire_mais_en_ligne(tmp_path: Path, en_ligne: bool) -> None:
    octets = b"a" * 50
    _verse_puis_retire(tmp_path, "chainticks", "funding/2025-10-10.parquet", octets, {"jour": "2025-10-10"},
                       en_ligne=en_ligne)
    assert TD.deja_la(tmp_path, "chainticks", "funding", "2025-10-10.parquet") is en_ligne


# 2. coffre_externe_telechargements.admettre_source : avant, REFUSE + preuve d'admission effacée.
def test_admission_garde_sa_preuve_pour_un_fichier_en_ligne(tmp_path: Path) -> None:
    import coffre_externe_telechargements as CET

    octets = b"b" * 40
    rel = "funding/2025-10-10.parquet"
    TD.verser(tmp_path, "chainticks", "funding", "2025-10-10.parquet", octets, {"jour": "2025-10-10"})
    transit = TD.DOSSIER / "chainticks"
    CET.admettre_source(tmp_path, "chainticks", transit)
    p_adm = tmp_path / CET.COFFRE_EXTERNE / "chainticks" / "ADMISSION.json"
    assert rel in json.loads(p_adm.read_text(encoding="utf-8"))["fichiers"]
    # retrait d'un fichier COPIÉ (pas lié) : la copie du coffre part aussi, comme un fichier non lié retiré
    (tmp_path / transit / rel).unlink()
    cible = CET.chemin(tmp_path, "chainticks", rel)
    if cible.exists():
        cible.unlink()
    _inscrire_en_ligne(tmp_path, (transit / rel).as_posix(), octets)
    c, _ = CET.admettre_source(tmp_path, "chainticks", transit)
    assert c["REFUSE"] == 0 and c["EN_LIGNE"] == 1
    assert rel in json.loads(p_adm.read_text(encoding="utf-8"))["fichiers"], "la preuve d'admission reste"


# 3. plan_jours_telecharges.jours_valides : avant, le jour retiré sortait du plan (fenêtre coupée sans le dire).
def test_plan_garde_un_jour_sqd_retire_mais_en_ligne(tmp_path: Path) -> None:
    import plan_jours_telecharges as PJ

    for jour, en_ligne in (("2026-11-01", True), ("2026-11-02", False)):
        octets = jour.encode() * 10
        _verse_puis_retire(tmp_path, PJ.SOURCE_SQD, f"comptes_du_labo/{jour}.parquet", octets, {"jour": jour},
                           en_ligne=en_ligne)
    assert PJ.jours_valides(tmp_path) == ["2026-11-01"]


# 4. sqd_fills._verifier_fichiers_du_jour : avant, « invalide » => ~470 Mo redemandés au portail SQD.
def test_sqd_un_jour_retire_mais_en_ligne_reste_couvert(tmp_path: Path) -> None:
    import sqd_fills as SF

    octets = b"c" * 30
    rel = "comptes_du_labo/2026-11-03.parquet"
    _verse_puis_retire(tmp_path, SF.SOURCE, rel, octets, {"jour": "2026-11-03"}, en_ligne=True)
    preuve = {"jour": "2026-11-03", "octets": len(octets), "sha256": hashlib.sha256(octets).hexdigest()}
    assert SF._verifier_fichiers_du_jour(tmp_path, {rel: preuve}) == []
    assert SF._verifier_fichiers_du_jour(tmp_path, {rel: {**preuve, "sha256": "f" * 64}}) == [rel]


# 5. CryptoHFTData : un jour compacté retiré mais en ligne compte comme présent (sinon redemandé au site).
def test_jours_cryptohftdata_comptent_le_compacte_en_ligne(tmp_path: Path) -> None:
    import couverture_labo as CL
    import cryptohftdata_au_besoin as CAB

    rel = (CAB.CERTIFIE / "hyperliquid_futures" / "orderbook" / "2026-11-04.parquet").as_posix()
    _inscrire_en_ligne(tmp_path, rel, b"d" * 20)
    assert "2026-11-04" in CAB._jours_presents(tmp_path, "hyperliquid_futures", "orderbook")
    assert "2026-11-04" in CL._jours_cryptohftdata(tmp_path, "hyperliquid_futures/orderbook")


def test_recents_ne_replanifie_pas_un_compacte_en_ligne(tmp_path: Path) -> None:
    import cryptohftdata_compacteur as COMP
    import cryptohftdata_recents as CR

    c = COMP.chemin_compacte(tmp_path, CR.MARCHE, "orderbook", "2026-11-05")
    _inscrire_en_ligne(tmp_path, c.relative_to(tmp_path).as_posix(), b"e" * 20)
    assert CR._compacte_en_ligne(tmp_path, "orderbook", "2026-11-05")
    assert not CR._compacte_en_ligne(tmp_path, "orderbook", "2026-11-06")


# 6. labo_menage : le cache à la demande ne part que s'il est en ligne (même empreinte) ou lié au coffre.
def _jour(s: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(s, dt.UTC).strftime("%Y-%m-%d")


def test_menage_garde_le_cache_pas_encore_en_ligne(tmp_path: Path) -> None:
    import labo_menage as LM

    base = tmp_path / LM.CACHE_A_LA_DEMANDE / "cryptohftdata" / "orderbook"
    vieux = _jour(MAINTENANT - (LM.GARDE_A_LA_DEMANDE_JOURS + 1) * JOUR)
    pas_en_ligne, en_ligne = base / vieux / "12" / "BTC.parquet", base / vieux / "12" / "ETH.parquet"
    for f, octets in ((pas_en_ligne, b"x" * 100), (en_ligne, b"y" * 100)):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(octets)
        os.utime(f, (MAINTENANT - JOUR, MAINTENANT - JOUR))
    _inscrire_en_ligne(tmp_path, en_ligne.relative_to(tmp_path).as_posix(), b"y" * 100)
    LM.passer(tmp_path, faire=True, maintenant=MAINTENANT, seuil_octets=1, niveau=3, fils=0,
              empreinte_cache=None, shas_vivants=None)
    assert pas_en_ligne.exists(), "seule copie : la retirer, c'est la redemander au site ou la perdre"
    assert not en_ligne.exists()


# 7. lecteur_telechargements._ramener_compacte : avant, un échec du dépôt était ignoré (retour au site horaire).
def test_lecteur_arrete_si_compacte_inscrit_pas_ramene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hl_observer.backtesting import lecteur_telechargements as LT

    monkeypatch.setattr(LT.CEL, "ramener", lambda *a, **k: {"rendus": [], "refuses": ["x: sha différent"],
                                                              "inconnus": []})
    lecteur = LT.LecteurTelechargements(tmp_path, vaults=["0xabc"])
    chemin = tmp_path / LT.COMPACTE / "orderbook" / "2026-11-07.parquet"
    for _ in range(2):        # jamais sauté au deuxième appel
        with pytest.raises(RuntimeError, match="pas ramené"):
            lecteur._ramener_compacte(chemin)
