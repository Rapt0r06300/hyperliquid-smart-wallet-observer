"""Calendrier externe des déblocages : téléchargement prudent (sans réseau en test) et extraction sans rien deviner."""
from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import calendrier_deblocages as C  # noqa: E402

FICHIER = {"supplyMetrics": {"maxSupply": 1000.0},
           "metadata": {"events": [
               {"timestamp": 86_400 * 20_000 + 5, "noOfTokens": [10.0], "category": "insiders", "unlockType": "cliff"},
               {"timestamp": 86_400 * 20_001, "noOfTokens": [0, 3.0], "category": "insiders", "unlockType": "linear"},   # pas un cliff
               {"timestamp": 86_400 * 20_002, "noOfTokens": [0.0], "category": "airdrop", "unlockType": "cliff"},        # zéro token
               {"timestamp": "illisible", "noOfTokens": [5.0], "category": "x", "unlockType": "cliff"}]}}


def test_le_telechargement_ne_redemande_pas_un_fichier_present_et_s_arrete_si_la_source_refuse(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CORRESPONDANCE", {"AAA": "aaa", "BBB": "bbb", "CCC": "ccc", "DDD": "ddd"})
    (tmp_path / C.DOSSIER / "brut").mkdir(parents=True)
    (tmp_path / C.DOSSIER / "brut" / "aaa.json").write_text(json.dumps(FICHIER), encoding="utf-8")
    demandes = []

    def lire(chemin):
        demandes.append(chemin)
        raise urllib.error.HTTPError(chemin, 402, "paiement requis", None, None)

    r = C.telecharger(tmp_path, lire=lire, pause_s=0.0)
    assert demandes == ["emissions/bbb", "emissions/ccc"]             # « aaa » déjà là ; arrêt au deuxième refus
    assert r == {"fichiers": 1, "mo": 0.0, "refus": 2}
    manifeste = json.loads((tmp_path / C.DOSSIER / "MANIFESTE.json").read_text(encoding="utf-8"))
    assert manifeste["fichiers"][0]["fichier"] == "aaa.json" and "jamais un historique" in manifeste["nature"]


def test_l_extraction_ne_garde_que_les_deblocages_dates_et_compte_les_fichiers_illisibles(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CORRESPONDANCE", {"AAA": "aaa", "BBB": "bbb", "CCC": "ccc"})
    brut = tmp_path / C.DOSSIER / "brut"
    brut.mkdir(parents=True)
    (brut / "aaa.json").write_text(json.dumps(FICHIER), encoding="utf-8")
    (brut / "bbb.json").write_text("{pas du json", encoding="utf-8")
    (brut / "ccc.json").write_text(json.dumps({**FICHIER, "supplyMetrics": {"maxSupply": 0}}), encoding="utf-8")
    s = C.extraire(tmp_path)
    assert s["illisibles"] == ["BBB", "CCC"]                          # illisible, ou offre maximale inconnue : pas de part inventée
    assert len(s["evenements"]) == 1
    e = s["evenements"][0]
    assert (e["coin"], e["jour"], e["date"], e["categorie"]) == ("AAA", 20_000, "2024-10-04", "insiders")
    assert e["part_du_maximum"] == 0.01
