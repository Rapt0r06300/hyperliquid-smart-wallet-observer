"""Y (16/12/2026) : un jour compacté pendant le téléchargement du jour suivant est inscrit à l'index SANS attendre la fin.

Mesuré le 16/12 : le prix de marque du 11/12 était au coffre à 03:32 mais absent d'INDEX.ndjson, parce que
l'inscription n'avait lieu qu'entre deux jours (~2 h 30 pour un jour de prix de marque). Tout ce qui lit l'index
(EXTERNE_INDEX.json, certification, inventaires) voyait le jour manquant pendant ce temps. Désormais, la garde du
disque appelée pendant le téléchargement (tous les 1 000 fichiers) récolte aussi les compactions finies.
"""
from __future__ import annotations

import importlib.util
import json
import threading
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("recents_aides_y", RACINE / "tests" / "test_cryptohftdata_recents.py")
aides = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(aides)
CR, COMP = aides.CR, aides.COMP


def _jours_a_l_index(root: Path) -> set[str]:
    p = root / COMP.CERTIFIE / COMP.INDEX
    if not p.is_file():
        return set()
    return {json.loads(x).get("jour") for x in p.read_text(encoding="utf-8").splitlines() if x.strip()}


def test_un_jour_compacte_pendant_le_telechargement_suivant_est_inscrit_avant_la_fin_de_ce_jour(tmp_path, monkeypatch):
    root = aides._racine(tmp_path)
    compacte = threading.Event()
    vrai_compacter, vrai_ecrire = CR._compacter, CR.MAX.ecrire_jour
    vus: dict[str, set[str]] = {}

    def compacter(*a, **k):
        try:
            return vrai_compacter(*a, **k)
        finally:
            compacte.set()

    def ecrire_jour(dossier, marche, type_, jour, symboles, lire, **k):
        if jour == "2026-12-11":                       # le jour SUIVANT : le 12/12 se compacte pendant ce temps
            assert compacte.wait(60)
            time.sleep(0.5)                            # le fil de compaction rend son résultat
            k["garde_disque"]()                        # ce que fait ecrire_jour tous les 1 000 fichiers
            vus["pendant"] = _jours_a_l_index(root)
        return vrai_ecrire(dossier, marche, type_, jour, symboles, lire, **k)

    monkeypatch.setattr(CR, "_compacter", compacter)
    monkeypatch.setattr(CR.MAX, "ecrire_jour", ecrire_jour)
    r = CR.executer(root, lire=aides._vrai_horaire, catalogue={"orderbook": ["BTC"]}, couverts=aides._tout_couvert(),
                    debut="2026-12-11", maintenant=aides.MIDI)
    assert r["jours_ecrits"] == 2 and r["compactes"] == 2
    assert "2026-12-12" in vus["pendant"], "le 12/12 compacté doit être à l'index pendant le téléchargement du 11/12"
    lignes = [json.loads(x) for x in (root / COMP.CERTIFIE / COMP.INDEX).read_text(encoding="utf-8").splitlines()]
    assert sorted(x["jour"] for x in lignes) == ["2026-12-11", "2026-12-12"]          # jamais de doublon
