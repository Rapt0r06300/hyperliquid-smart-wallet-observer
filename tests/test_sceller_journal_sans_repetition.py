"""8/12/2026 — « Aucun écran ne doit bug ». Au passage du 7/12, le journal du Certificateur a reçu 756 fois la MÊME
ligne « Audit magasin en parallele : catalogue SAFE : 0 fichiers 0 dossiers | » (une toutes les 2 s pendant l'audit des
magasins) : l'avancement réel noyé. Une ligne identique n'est réécrite qu'au bout d'une minute (battement : on voit
que ça tourne) ; une ligne nouvelle s'écrit tout de suite."""
from __future__ import annotations

import io
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import sceller_coffre_local as S  # noqa: E402


def test_une_ligne_identique_n_est_reecrite_qu_au_battement() -> None:
    journal, memoire = io.StringIO(), {}
    ecrites = [S._journal_sans_repetition(journal, "Audit A", memoire, t) for t in (0.0, 2.0, 4.0, 30.0)]
    assert ecrites == [True, False, False, False]
    assert S._journal_sans_repetition(journal, "Audit B", memoire, 32.0), "une ligne nouvelle passe tout de suite"
    assert not S._journal_sans_repetition(journal, "Audit B", memoire, 60.0)
    assert S._journal_sans_repetition(journal, "Audit B", memoire, 92.5), "battement d'une minute"
    assert journal.getvalue().splitlines() == ["Audit A", "Audit B", "Audit B"]
