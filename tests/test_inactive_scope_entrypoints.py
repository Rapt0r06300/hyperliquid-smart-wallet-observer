"""Les anciens outils économiques ne doivent pas écrire ni lire des preuves sous un scope désactivé."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "src", ROOT / "tools"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import compte_paper_unique as compte  # noqa: E402
import etude_portage_elargi as portage_etude  # noqa: E402
import portage_couvert_suivi as portage_couvert  # noqa: E402
import portage_entre_places_fixe as portage_places  # noqa: E402


def test_les_entrees_legacy_refusent_le_scope_sans_toucher_au_runtime(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    # 11/12/2026 : les JUGES EN AVANT PAPER du portage et de HLP (goal2_hlp papier/prospectif, portage_suivi_en_avant,
    # portage_regle_gelee_en_avant, portage_marge_portefeuille_en_avant) repassent : decision deleguee par Florent,
    # gardee par tests/test_juges_en_avant_portage_hlp.py. Ces entrees-ci (compte papier, gels d'etudes) restent fermees.
    appels_interdits: list[str] = []
    root = ["--root", str(tmp_path)]
    commandes = (
        (compte.main, root),
        (portage_couvert.main, [*root, "--geler"]),
        (portage_places.main, [*root, "--geler"]),
        (portage_etude.main, [*root, "--paires", str(tmp_path / "absent.json")]),
    )

    for main, args in commandes:
        assert main(args) == 3
        assert "DISABLED_BY_SCOPE" in capsys.readouterr().err

    assert appels_interdits == []
    assert list(tmp_path.iterdir()) == []
