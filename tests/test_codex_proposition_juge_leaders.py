"""Vérifie le correctif proposé sans modifier le juge ni lire son corpus."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import codex_proposition_juge_leaders as proposition  # noqa: E402


@pytest.fixture
def juge():
    source = proposition.CIBLE.read_text(encoding="utf-8")
    if hashlib.sha256(source.encode("utf-8")).hexdigest() != proposition.SOURCE_SHA256:
        pytest.skip("La source du juge a changé. Revoir la proposition avant de la tester.")
    source = proposition.proposer(source)
    module = ModuleType("juge_propose")
    module.__file__ = str(proposition.CIBLE)
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    return module


@pytest.fixture
def dossier(juge, tmp_path):
    args = ["--espace", str(tmp_path), "--variante", "en_avant"]
    assert juge.main(["--pre-enregistrer", *args]) == 0
    nom_pre, nom_resultat = juge.fichiers("en_avant")
    pre = json.loads((tmp_path / nom_pre).read_text(encoding="utf-8"))
    resultat = {"schema": juge.SCHEMA, "variante": "en_avant",
                "pre_enregistrement_sha256": pre["empreinte_sha256"], "signaux": 3, "leaders": 2,
                "horizons": {"300": {}}, "couples_retenus": [], "conclusion": "AUCUN_COUPLE",
                "paper_read_only": True, "real_execution": False}
    return args, tmp_path / nom_pre, tmp_path / nom_resultat, resultat


def test_un_recu_historique_lie_ne_declenche_pas_de_nouveau_regard(juge, dossier, capsys):
    args, _, sortie, resultat = dossier
    sortie.write_text(json.dumps(resultat), encoding="utf-8")
    assert juge.main(["--mesurer", *args]) == 0
    assert "HISTORIQUE_SANS_EMPREINTE" in capsys.readouterr().out
    assert json.loads(sortie.read_text(encoding="utf-8")) == resultat


@pytest.mark.parametrize("corruption", ["tronque", "autre_pre", "autre_variante", "empreinte", "doublon"])
def test_un_recu_invalide_est_refuse_sans_recalcul(juge, dossier, corruption):
    args, _, sortie, resultat = dossier
    if corruption == "tronque":
        texte = '{"schema":'
    elif corruption == "doublon":
        texte = '{"schema":"a","schema":"b"}'
    else:
        if corruption == "autre_pre":
            resultat["pre_enregistrement_sha256"] = "0" * 64
        elif corruption == "autre_variante":
            resultat["variante"] = "courte"
        else:
            resultat["empreinte_sha256"] = "0" * 64
        texte = json.dumps(resultat)
    sortie.write_text(texte, encoding="utf-8")
    assert juge.main(["--mesurer", *args]) == 2
    assert sortie.read_text(encoding="utf-8") == texte


def test_pre_enregistrement_modifie_est_refuse(juge, dossier):
    args, pre, sortie, resultat = dossier
    sortie.write_text(json.dumps(resultat), encoding="utf-8")
    contenu = json.loads(pre.read_text(encoding="utf-8"))
    contenu["corpus"] = "autre"
    pre.write_text(json.dumps(contenu), encoding="utf-8")
    assert juge.main(["--mesurer", *args]) == 2


def test_une_empreinte_valide_est_verifiee_puis_une_modification_est_refusee(juge, dossier):
    args, _, sortie, resultat = dossier
    resultat["empreinte_sha256"] = juge.base._empreinte(resultat)
    sortie.write_text(json.dumps(resultat), encoding="utf-8")
    assert juge.main(["--mesurer", *args]) == 0
    resultat["signaux"] = 4
    sortie.write_text(json.dumps(resultat), encoding="utf-8")
    assert juge.main(["--mesurer", *args]) == 2
