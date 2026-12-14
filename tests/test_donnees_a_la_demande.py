"""Données à la demande (14/12/2026) : un fichier re-téléchargeable quitte le disque avec sa preuve, et ne revient que
si le labo le demande, identique à sa preuve."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import coffre_externe_telechargements as CX  # noqa: E402
import donnees_a_la_demande as AD  # noqa: E402
import telecharger_donnees as TD  # noqa: E402

MAINTENANT = time.mktime((2026, 12, 14, 12, 0, 0, 0, 0, -1))
VIEUX, RECENT = "2025-10-10", "2026-12-01"


def _verser(root: Path, source: str, jeu: str, nom: str, octets: bytes, jour: str | None) -> Path:
    TD.verser(root, source, jeu, nom, octets, {"url": f"https://huggingface.co/x/{jeu}/{nom}", "jour": jour})
    return root / TD.DOSSIER / source / jeu / nom


def _man(root: Path, source: str) -> dict:
    return json.loads(TD.chemin_manifeste(root, source).read_text(encoding="utf-8"))["fichiers"]


def _ranger(root: Path, **kw):
    kw.setdefault("maintenant", MAINTENANT)
    return AD.ranger(root, **kw)


def test_un_fichier_ancien_du_perimetre_quitte_le_disque_avec_sa_preuve(tmp_path: Path) -> None:
    f = _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"donnees" * 1000, VIEUX)
    sha = hashlib.sha256(f.read_bytes()).hexdigest()
    bilan = _ranger(tmp_path, faire=True)
    assert not f.exists()
    m = _man(tmp_path, "chainticks")[f"funding/{VIEUX}.parquet"]
    assert m["statut"] == TD.VALIDE and m["sha256"] == sha and m["url"]
    assert m["a_la_demande"]["sha256"] == sha and m["a_la_demande"]["octets"] == 7000 and m["a_la_demande"]["retire_le"]
    assert bilan["retires"] == 1 and bilan["octets"] == 7000
    ligne = json.loads((tmp_path / AD.REGISTRE).read_text(encoding="utf-8").splitlines()[-1])
    assert ligne["source"] == "chainticks" and ligne["sha256"] == sha and ligne["url"]


def test_le_plan_seul_ne_touche_a_rien(tmp_path: Path) -> None:
    f = _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"x" * 100, VIEUX)
    bilan = _ranger(tmp_path, faire=False)
    assert f.exists() and "a_la_demande" not in _man(tmp_path, "chainticks")[f"funding/{VIEUX}.parquet"]
    assert [p["fichier"] for p in bilan["plan"]] == [f"chainticks/funding/{VIEUX}.parquet"]


def test_les_jours_recents_et_les_jours_demandes_restent(tmp_path: Path) -> None:
    recent = _verser(tmp_path, "chainticks", "funding", f"{RECENT}.parquet", b"r" * 100, RECENT)
    demande = _verser(tmp_path, "chainticks", "funding", "2025-08-01.parquet", b"d" * 100, "2025-08-01")
    AD.demander(tmp_path, ["2025-08-01"], motif="banc des hypothèses", maintenant=MAINTENANT)
    _ranger(tmp_path, faire=True)
    assert recent.exists() and demande.exists()


def test_les_sources_hors_perimetre_ne_sont_jamais_touchees(tmp_path: Path) -> None:
    carnet = _verser(tmp_path, "gionuibk_carnets", "carnets", f"{VIEUX}.parquet", b"c" * 100, VIEUX)
    fills = _verser(tmp_path, "hydromancer_fills", "comptes_du_labo", f"{VIEUX}.parquet", b"f" * 100, VIEUX)
    photos = _verser(tmp_path, "probioticfarmer", "snapshots_perp", f"{VIEUX}.parquet", b"p" * 100, VIEUX)
    valeurs = _verser(tmp_path, "probioticfarmer", "account_values", f"{VIEUX}.parquet", b"v" * 100, VIEUX)
    _ranger(tmp_path, faire=True)
    assert carnet.exists() and fills.exists() and photos.exists()
    assert not valeurs.exists()


def test_un_fichier_different_de_son_manifeste_reste(tmp_path: Path) -> None:
    f = _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"x" * 100, VIEUX)
    f.write_bytes(b"y" * 100)
    bilan = _ranger(tmp_path, faire=True)
    assert f.exists() and bilan["retires"] == 0 and bilan["refus"]


def test_un_fichier_lie_au_coffre_reste(tmp_path: Path) -> None:
    f = _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"x" * 100, VIEUX)
    lien = tmp_path / "lien.parquet"
    os.link(f, lien)
    bilan = _ranger(tmp_path, faire=True)
    assert f.exists() and bilan["retires"] == 0 and "lié" in bilan["refus"][0]["motif"]


def test_un_fichier_retire_n_est_pas_retelecharge_sauf_si_le_labo_le_demande(tmp_path: Path) -> None:
    _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"x" * 100, VIEUX)
    _ranger(tmp_path, faire=True)
    assert TD.deja_la(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet") is True
    AD.demander(tmp_path, [VIEUX], motif="test", maintenant=time.time())
    assert TD.deja_la(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet") is False


def test_un_fichier_revenu_identique_reprend_sa_place(tmp_path: Path) -> None:
    _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"x" * 100, VIEUX)
    _ranger(tmp_path, faire=True)
    m = _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"x" * 100, VIEUX)
    entree = _man(tmp_path, "chainticks")[f"funding/{VIEUX}.parquet"]
    assert m.exists() and entree["statut"] == TD.VALIDE and "a_la_demande" not in entree


def test_un_fichier_revenu_different_de_sa_preuve_est_rejete(tmp_path: Path) -> None:
    _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"x" * 100, VIEUX)
    _ranger(tmp_path, faire=True)
    _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"z" * 100, VIEUX)
    entree = _man(tmp_path, "chainticks")[f"funding/{VIEUX}.parquet"]
    assert entree["statut"] == TD.REJETE and any("retiré" in x for x in entree["motifs"])


class _Client:
    pass


def test_le_job_hugging_face_saute_un_fichier_retire_non_demande(tmp_path: Path, monkeypatch) -> None:
    contenu = b"x" * 100
    sha = hashlib.sha256(contenu).hexdigest()
    _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", contenu, VIEUX)
    _ranger(tmp_path, faire=True)
    telecharges: list[str] = []
    monkeypatch.setattr(TD, "lister_hf", lambda _c, _d, _p: [{"path": f"funding/{VIEUX}.parquet",
                                                                "lfs": {"oid": sha, "size": 100}}])

    def faux(_client, url, cible):
        telecharges.append(url)
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_bytes(contenu)
        return sha, len(contenu)

    monkeypatch.setattr(TD, "_telecharger_fichier", faux)

    class _Pq:
        class ParquetFile:
            def __init__(self, _f):
                raise ValueError("pas un vrai parquet")

    out = TD._job_hugging_face(tmp_path, _Client(), "chainticks", "depot", {"funding": "funding"}, budget_octets=1e9, pq=_Pq)
    assert telecharges == [] and out["funding"]["DEJA_LA"] == 1
    AD.demander(tmp_path, [VIEUX], motif="test", maintenant=time.time())
    TD._job_hugging_face(tmp_path, _Client(), "chainticks", "depot", {"funding": "funding"}, budget_octets=1e9, pq=_Pq)
    assert len(telecharges) == 1


def test_un_fichier_republie_pendant_son_absence_n_est_pas_range_en_version(tmp_path: Path, monkeypatch) -> None:
    _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"x" * 100, VIEUX)
    _ranger(tmp_path, faire=True)
    monkeypatch.setattr(TD, "lister_hf", lambda _c, _d, _p: [{"path": f"funding/{VIEUX}.parquet",
                                                                "lfs": {"oid": "f" * 64, "size": 100}}])
    monkeypatch.setattr(TD, "_telecharger_fichier", lambda *_a: pytest.fail("rien ne doit être téléchargé"))
    out = TD._job_hugging_face(tmp_path, _Client(), "chainticks", "depot", {"funding": "funding"}, budget_octets=1e9, pq=None)
    assert out["funding"]["REPUBLIE_PENDANT_L_ABSENCE"] == 1
    assert not (tmp_path / TD.DOSSIER / "chainticks" / "funding" / "versions").exists()


def test_l_admission_au_coffre_ne_refuse_pas_un_fichier_a_la_demande(tmp_path: Path) -> None:
    _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"x" * 100, VIEUX)
    garde = _verser(tmp_path, "chainticks", "funding", f"{RECENT}.parquet", b"r" * 100, RECENT)
    _ranger(tmp_path, faire=True)
    c, _jeux = CX.admettre_source(tmp_path, "chainticks", TD.DOSSIER / "chainticks")
    assert c["A_LA_DEMANDE"] == 1 and c["REFUSE"] == 0 and c["ADMIS"] == 1 and garde.exists()


def test_un_arret_entre_le_manifeste_et_le_retrait_reprend_proprement(tmp_path: Path) -> None:
    f = _verser(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet", b"x" * 100, VIEUX)
    man = json.loads(TD.chemin_manifeste(tmp_path, "chainticks").read_text(encoding="utf-8"))
    e = man["fichiers"][f"funding/{VIEUX}.parquet"]
    e["a_la_demande"] = {"sha256": e["sha256"], "octets": e["octets"], "retire_le": "2026-12-14T12:00:00"}
    TD._ecrire_manifeste(tmp_path, "chainticks", man)
    assert TD.deja_la(tmp_path, "chainticks", "funding", f"{VIEUX}.parquet") is True, "présent et intact : déjà là"
    bilan = _ranger(tmp_path, faire=True)
    assert not f.exists() and bilan["retires"] == 1


def test_une_demande_expire(tmp_path: Path) -> None:
    AD.demander(tmp_path, ["2025-08-01"], motif="test", maintenant=MAINTENANT, duree_s=3600)
    assert "2025-08-01" in AD.jours_voulus(tmp_path, maintenant=MAINTENANT + 60)
    assert "2025-08-01" not in AD.jours_voulus(tmp_path, maintenant=MAINTENANT + 7200)
    assert "2026-12-01" in AD.jours_voulus(tmp_path, maintenant=MAINTENANT), "les 45 derniers jours sont toujours voulus"
