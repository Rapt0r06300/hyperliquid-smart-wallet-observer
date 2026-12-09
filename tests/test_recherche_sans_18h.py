"""8/12/2026 — Florent : « le fichier s'appelle recherche 18h alors que ça doit être recherche tout court et toujours
améliorer les stratégies et trouver un meilleur pnl ». La mécanique de recherche ne porte plus « 18h » dans ses noms ;
ses réglages se nomment HYPERSMART_RECHERCHE_* et l'ancien nom HYPERSMART_18H_* reste lu (rien ne casse)."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import config_recherche as CFG  # noqa: E402


def test_aucun_module_de_recherche_ne_porte_plus_18h_dans_son_nom() -> None:
    restants = sorted(p.name for p in (RACINE / "tools").glob("*18h*.py"))
    assert restants == [], restants
    assert (RACINE / "tools" / "recherche_continue.py").is_file() and (RACINE / "tools" / "pipeline_recherche.py").is_file()


def test_le_nouveau_reglage_est_lu_et_l_ancien_reste_compris(monkeypatch) -> None:
    monkeypatch.delenv("HYPERSMART_RECHERCHE_MAX_WORKERS", raising=False)
    monkeypatch.setenv("HYPERSMART_18H_MAX_WORKERS", "3")
    assert CFG.limites()["MAX_WORKERS"] == 3, "ancien nom : encore compris"
    monkeypatch.setenv("HYPERSMART_RECHERCHE_MAX_WORKERS", "2")
    assert CFG.limites()["MAX_WORKERS"] == 2, "le nouveau nom l'emporte"
