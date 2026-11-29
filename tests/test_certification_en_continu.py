"""Le nom historique ``CERTIFIER_EN_CONTINU`` ne doit plus lancer de boucle."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))


def _module():
    spec = importlib.util.spec_from_file_location(
        "sceller_coffre", RACINE / "tools" / "sceller_coffre_local.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_point_entree_ne_fait_qu_une_passe_manuelle():
    module = _module()
    appels: list[list[str]] = []
    module.main = lambda argv: appels.append(list(argv)) or 0

    code = module._point_d_entree(["--root", ".", "--tout"], verrouiller=False)

    assert code == 0
    assert appels == [["--root", ".", "--tout"]]
    assert not hasattr(module, "boucler")


def test_ancienne_option_de_boucle_est_refusee():
    module = _module()
    with pytest.raises(SystemExit) as error:
        module.main(["--root", ".", "--boucle-s", "1800"])
    assert error.value.code == 2


def test_ctrl_c_est_converti_en_arret_propre():
    module = _module()

    def interrupted(_argv):
        raise KeyboardInterrupt

    module.main = interrupted
    assert module._aiguiller(["--root", "."]) == 130


def test_certificateur_periodique_est_absent_des_collecteurs():
    from hl_observer.ops import collecteur_registry as registry
    from tools.collecteurs_exploitation import SOUTIENS_COPY_VAULT
    from tools.watch_economic_collectors import DEFAULT_NAMES

    assert "coffre-certificateur" not in {row["nom"] for row in registry.REGISTRE}
    assert "coffre-certificateur" not in registry.COLLECTEURS_HARVEST
    assert "coffre-certificateur" not in SOUTIENS_COPY_VAULT
    assert "coffre-certificateur" not in DEFAULT_NAMES


def test_alias_historique_ne_fait_que_deleguer_au_lanceur_manuel():
    source = (RACINE / "CERTIFIER_EN_CONTINU.cmd").read_text(encoding="utf-8")
    assert 'call "%~dp0Certificateur Coffre Fort.cmd" %*' in source
    assert "--boucle-s" not in source
    assert ":boucle" not in source.lower()
    assert "timeout /t" not in source.lower()


def test_harnais_ne_lance_pas_une_certification_longue_par_accident():
    source = (RACINE / "tools" / "tester_cmds.py").read_text(encoding="utf-8")
    assert '("CERTIFIER_EN_CONTINU",  "CERTIFIER_EN_CONTINU.cmd",          ["--help"]' in source
