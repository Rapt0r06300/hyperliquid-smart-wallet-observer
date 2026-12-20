import pytest

from tools.codex_identite_etude import identite_etude


def test_identite_inclut_les_imports_indirects_et_les_outils(tmp_path):
    runtime = tmp_path / "src/hl_observer"
    runtime.mkdir(parents=True)
    outil = tmp_path / "tools/etude.py"
    outil.parent.mkdir()
    (outil.parent / "codex_identite_etude.py").write_text("# identité", encoding="utf-8")
    module = runtime / "execution.py"
    module.write_text("x = 1", encoding="utf-8")
    outil.write_text("# étude", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[project]", encoding="utf-8")
    outils = ("tools/etude.py",)
    premier = identite_etude(tmp_path, outils)
    assert identite_etude(tmp_path, outils) == premier
    module.write_text("x = 2", encoding="utf-8")
    assert identite_etude(tmp_path, outils)["sha256"] != premier["sha256"]
    module.write_text("x = 1", encoding="utf-8")
    outil.write_text("# modifiée", encoding="utf-8")
    assert identite_etude(tmp_path, outils)["sha256"] != premier["sha256"]
    with pytest.raises(ValueError, match="hors du dépôt"):
        identite_etude(tmp_path, ("../exterieur.py",))
