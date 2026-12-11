"""Diagnostic du compte PAPER en direct : il nomme la cause sans rien modifier, et ne l'invente pas."""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import diagnostic_paper_direct as X  # noqa: E402


def test_le_diagnostic_nomme_les_tables_vieilles_la_grille_negative_et_les_motifs(tmp_path):
    d = tmp_path / X.DATA
    d.mkdir(parents=True)
    t = 2_000_000_000.0
    (d / "raw_probe_status.json").write_text(json.dumps({"budget_usd": 20.0, "positions_ouvertes": 0, "ts_ms": (t - 120) * 1000,
                                                         "canonical_ledger_snapshot": {"event_count": 1}}), encoding="utf-8")
    (d / "raw_probe_ledger.jsonl").write_text("\n".join(json.dumps({"evt": "NO_TRADE", "ts_ms": (t - 86_400) * 1000,
                                                                    "reason_codes": ["EDGE_UNMEASURABLE", m]}) for m in ("signal is too old", "signal is too old", "edge remaining is negative")) + "\n{casse", encoding="utf-8")
    (d / "copy_prelim_edge.json").write_text(json.dumps({"maj_ms": int((t - 27 * 86_400) * 1000), "source_prix": "candles_5m",
                                                          "table": {}, "n_coins_positifs": 3}), encoding="utf-8")
    (d / "raw_shadow_variantes.json").write_text(json.dumps({"grille": [{"net_bps_moyen": -111.9}, {"net_bps_moyen": -80.0}]}), encoding="utf-8")
    s = X.diagnostiquer(tmp_path, now=t)
    raw = s["cohortes"]["RAW_PROBE"]
    assert raw["evenements"] == {"NO_TRADE": 3} and raw["motifs"]["EDGE_UNMEASURABLE"] == 3 and raw["etat_il_y_a_minutes"] == 2.0
    assert s["cohortes"]["ALPHA_PAPER"]["journal"].startswith("ABSENT")
    assert s["tables_d_avantage"]["copy_prelim_gele_v1.json"]["verdict"] == "ABSENTE" and s["tables_d_avantage"]["copy_prelim_edge.json"]["vieille"] is True
    assert s["grille_de_controle_du_moteur"] == {"cases": 2, "cases_positives": 0, "meilleure_case_bps": -80.0, "pire_case_bps": -111.9}
    assert len(s["pourquoi_aucun_trade"]) == 3 and "negative partout" in s["pourquoi_aucun_trade"][1]


def test_sans_aucun_fichier_le_diagnostic_dit_qu_il_ne_sait_pas(tmp_path):
    s = X.diagnostiquer(tmp_path, now=1.0)
    assert s["grille_de_controle_du_moteur"]["cases"] == 0
    assert s["pourquoi_aucun_trade"][0].startswith("aucune table d'avantage admissible")       # tables absentes : c'est une cause réelle
    assert all(c["journal"].startswith("ABSENT") for c in s["cohortes"].values())
