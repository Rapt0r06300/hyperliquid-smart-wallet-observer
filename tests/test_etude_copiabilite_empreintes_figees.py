"""Empreintes de cache calculées sur la source CHARGÉE, jamais relue sur le disque en cours d'étude (9/12/2026).

Constat du 9/12/2026 : ``_code_fingerprint`` appelait ``inspect.getsource``, qui relit le fichier sur le disque
(``linecache.checkcache``) aux numéros de ligne du code chargé. Une modification plus haut dans le fichier pendant une
étude (Codex et moi écrivons dans ce dépôt) faisait lire au processus principal un autre morceau de code : son
empreinte changeait, tout le cache devenait « invalide », et il cherchait ensuite des fichiers que ses processus de
lecture (qui, eux, rechargent le fichier) avaient écrits sous la vraie empreinte. Verrouille :
- l'empreinte ne bouge pas quand le fichier change sur le disque après le chargement ;
- la source retenue est exactement celle d'``inspect`` quand rien n'a changé (les caches existants restent valides).
"""
from __future__ import annotations

import hashlib
import importlib.util
import inspect
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import etude_copiabilite as E  # noqa: E402


def _charger(chemin: Path, nom: str):
    spec = importlib.util.spec_from_file_location(nom, chemin)
    module = importlib.util.module_from_spec(spec)
    sys.modules[nom] = module
    spec.loader.exec_module(module)
    return module


def _empreintes(m) -> dict[str, str]:
    m._code_fingerprint.cache_clear()
    m._fills_parser_fingerprint.cache_clear()
    return {
        "demi_ecarts": m._code_fingerprint(f"{m.SPREAD_CACHE_VERSION}:sample_every=5",
                                           (m._spreads_observes, m._spreads_d_un_shard)),
        "funding": m._code_fingerprint(m.FUNDING_CACHE_VERSION, (m._lire_funding, m._funding_d_un_shard)),
        "mids": m._mids_cache_fingerprint(),
        "parseur_fills": m._fills_parser_fingerprint(m.PARSER_VERSION, "np", "pd", (3, 14)),
    }


def test_les_empreintes_ne_bougent_pas_si_le_fichier_change_pendant_l_etude(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))          # le module copié ajoute son propre « src »
    copie = tmp_path / "tools" / "etude_copie_empreintes.py"
    copie.parent.mkdir()
    copie.write_bytes((RACINE / "tools" / "etude_copiabilite.py").read_bytes())
    nom = "etude_copie_empreintes"
    try:
        m = _charger(copie, nom)
        au_chargement = _empreintes(m)
        assert au_chargement == _empreintes(E)                # même source que le vrai module : mêmes caches
        copie.write_bytes("# trois lignes ajoutées plus haut pendant l'étude\n\n\n".encode()
                          + copie.read_bytes())
        assert _empreintes(m) == au_chargement
    finally:
        sys.modules.pop(nom, None)


def test_un_module_fige_garde_sa_source_et_son_empreinte_de_chargement(tmp_path, monkeypatch) -> None:
    fichier = tmp_path / "lecteur_temporaire_empreinte.py"
    fichier.write_text("def lire(x):\n    return x * 2\n", encoding="utf-8")
    avant = hashlib.sha256(fichier.read_bytes()).hexdigest()
    nom = "lecteur_temporaire_empreinte"
    try:
        m = _charger(fichier, nom)
        E.figer_source(m.__file__)
        fichier.write_text("# ajout\n# ajout\ndef lire(x):\n    return x * 3\n", encoding="utf-8")
        assert E._source_chargee(m.lire) == "def lire(x):\n    return x * 2\n"
        assert E._sha256_charge(m.__file__) == avant
    finally:
        sys.modules.pop(nom, None)


def test_la_source_retenue_est_exactement_celle_d_inspect_quand_rien_n_a_change() -> None:
    fonctions = (E._spreads_observes, E._spreads_d_un_shard, E._lire_funding, E._funding_d_un_shard,
                 E._mids_d_un_shard, E._construire_panneau_par_shard, E._construire_panneau, E._parse_fills_shard,
                 E.cop.build_mid_panel)
    for fonction in fonctions:
        assert E._source_chargee(fonction) == inspect.getsource(fonction), fonction.__name__
    for module in (E.cop, sys.modules[E.cop.build_mid_panel.__module__], sys.modules[E.cop.parse_fill_row.__module__]):
        assert E._cle_source(module.__file__) in E._SOURCES_CHARGEES          # figé au chargement, pas relu
        assert E._sha256_charge(module.__file__) == E._sha256_file(Path(module.__file__))
    assert E._cle_source(E.__file__) in E._SOURCES_CHARGEES
