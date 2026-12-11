"""« Aucun écran ne doit bug » (10/12/2026) : avant sa première ligne « [decouverte] N decisions », le moteur compactait
plus de 1 000 lots de fills, lisait les épisodes rattrapés et traitait 4 groupes de vaults sans rien dire."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools", RACINE / "tests"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import decouverte_copyvault as T  # noqa: E402
from test_decouverte_copyvault_outil import (  # noqa: E402,F401  (dossier court sous xdist)
    _faux_coffre,
    tmp_path,
)


def test_la_construction_des_decisions_dit_ou_elle_en_est(tmp_path, capsys):  # noqa: F811
    _faux_coffre(tmp_path)
    assert T.main(["--root", str(tmp_path), "--campagne", "--sans-ecarts-mesures"]) == 0
    lignes = capsys.readouterr().out.splitlines()
    fin = next(i for i, ligne in enumerate(lignes) if " decisions de " in ligne)
    avant = lignes[:fin]
    assert any(ligne.startswith("[decouverte] lecture de 0 lot(s) de fills observes") for ligne in avant), lignes
    assert [ligne for ligne in avant if ligne.startswith("[decouverte] groupe de vaults ")] == [
        f"[decouverte] groupe de vaults {g}/{T.N_GROUPES}..." for g in range(1, T.N_GROUPES + 1)]
    apres = lignes[fin + 1:]
    assert any(ligne.startswith("[decouverte] prix 1 h, funding et ecarts") for ligne in apres), lignes
