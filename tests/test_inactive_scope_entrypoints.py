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
import goal2_hlp as hlp  # noqa: E402
import portage_couvert_suivi as portage_couvert  # noqa: E402
import portage_entre_places_fixe as portage_places  # noqa: E402
import portage_marge_portefeuille_en_avant as portage_marge_avant  # noqa: E402
import portage_regle_gelee_en_avant as portage_regle  # noqa: E402
import portage_suivi_en_avant as portage_avant  # noqa: E402


def test_les_entrees_legacy_refusent_le_scope_sans_toucher_au_runtime(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    appels_interdits: list[str] = []
    monkeypatch.setattr(hlp, "lire", lambda: appels_interdits.append("requête HLP"))
    root = ["--root", str(tmp_path)]
    commandes = (
        (compte.main, root),
        (hlp.main, ["--lire", "--segment", "papier"]),
        (portage_couvert.main, [*root, "--geler"]),
        (portage_places.main, [*root, "--geler"]),
        (portage_regle.main, [*root, "--juger"]),
        (portage_avant.main, root),
        (portage_etude.main, [*root, "--paires", str(tmp_path / "absent.json")]),
        (portage_marge_avant.main, [*root, "--juger"]),
    )

    for main, args in commandes:
        assert main(args) == 3
        assert "DISABLED_BY_SCOPE" in capsys.readouterr().err

    assert appels_interdits == []
    assert list(tmp_path.iterdir()) == []
