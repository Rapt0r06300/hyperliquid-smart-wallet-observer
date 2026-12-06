"""Tests du formateur de fills de l'affichage temps réel."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

import affichage_temps_reel as A  # noqa: E402


def test_sens_depuis_signe():
    assert "ACHAT" in A.formater_fill({"coin": "ETH", "px": "1", "sz": "1", "signe": 1})
    assert "VENTE" in A.formater_fill({"coin": "ETH", "px": "1", "sz": "1", "signe": -1})


def test_sens_depuis_side_et_aggressor():
    assert "ACHAT" in A.formater_fill({"coin": "ETH", "px": 1, "sz": 1, "side": "B"})
    assert "VENTE" in A.formater_fill({"coin": "ETH", "px": 1, "sz": 1, "side": "A"})
    assert "VENTE" in A.formater_fill({"coin": "ETH", "price": 1, "size": 1, "aggressor_side": "SELL"})


def test_rejet_si_incomplet():
    assert A.formater_fill({"coin": "ETH"}) is None
    assert A.formater_fill({"px": "1", "sz": "1"}) is None


def test_l_ecran_montre_une_ecriture_refusee_recente_et_sa_suite(tmp_path):
    """5/12/2026 : l'écran disait « 19/19 actifs » pendant 4 jours de trades perdus (WinError 665). Une écriture refusée
    depuis moins de 30 min s'affiche en clair, avec le ruban de suite où la collecte continue ; une vieille alerte non."""
    import json as _json
    import time as _time

    import affichage_temps_reel as A

    data = tmp_path / "data"
    data.mkdir()
    alertes = tmp_path / "alertes_ecriture"
    alertes.mkdir()
    maintenant_ms = int(_time.time() * 1000)
    (alertes / "copy_vault_trades_lane.jsonl.json").write_text(_json.dumps({
        "fichier": "x", "nombre": 12, "derniere_ms": maintenant_ms - 120_000, "erreur": "OSError: [WinError 665] ...",
        "suite": "copy_vault_trades_lane_1796492573585.jsonl"}), encoding="utf-8")
    (alertes / "vieux.jsonl.json").write_text(_json.dumps({
        "nombre": 3, "derniere_ms": maintenant_ms - 5 * 3_600_000, "erreur": "OSError: [WinError 665] ..."}), encoding="utf-8")
    lignes = A.lignes_ecritures_refusees(data, maintenant_ms=maintenant_ms)
    assert len(lignes) == 1
    assert "copy_vault_trades_lane.jsonl" in lignes[0] and "665" in lignes[0] and "12" in lignes[0]
    assert "copy_vault_trades_lane_1796492573585.jsonl" in lignes[0]
    assert A.lignes_ecritures_refusees(tmp_path / "ailleurs" / "data", maintenant_ms=maintenant_ms) == []
