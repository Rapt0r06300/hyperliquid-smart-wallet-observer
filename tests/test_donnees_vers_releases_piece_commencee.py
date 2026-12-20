"""20/12/2026 : un envoi coupé en plein « gh release upload » (arrêt, réseau) laisse au dépôt une pièce « commencée » :
taille annoncée, AUCUNE empreinte. GitHub refuse ensuite ce nom dans cette release. L'envoi la prenait pour « un autre
contenu sous ce nom » (NOM_PRIS_SUR_GITHUB_PAR_UN_AUTRE_CONTENU) et sautait le paquet à CHAQUE passage, pour toujours.

Désormais une pièce sans empreinte n'est ni « reçue » ni « un autre contenu » : le paquet part dans une autre release de
la même suite (``.suite2``…), tous ses morceaux ensemble. Rien n'est effacé en ligne."""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tests"))
from test_donnees_vers_releases_emballe_pendant_l_envoi import DV, FauxGitHub, _paquets  # noqa: E402

TAG = "dossier-reports-2026-12"


def _lignes(root: Path) -> list[dict]:
    return [json.loads(x) for x in (root / DV.INDEX_DOSSIERS).read_text(encoding="utf-8").splitlines()]


def test_une_piece_commencee_ne_bloque_plus_le_paquet_qui_part_dans_la_suite(tmp_path) -> None:
    paquets = _paquets(tmp_path, [(TAG, "a__2026-12.tar", b"A" * 40)])
    gh = FauxGitHub()
    gh.releases[f"{TAG}.prive"] = {"a__2026-12.tar": {"taille": 10240, "digest": None}}      # envoi coupé
    bilan = DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp")
    assert not bilan["problemes"] and bilan["envoyes"] == 1
    assert gh.releases[f"{TAG}.prive"]["a__2026-12.tar"]["digest"] is None, "rien n'est effacé ni écrasé en ligne"
    assert gh.releases[f"{TAG}.prive.suite2"]["a__2026-12.tar"]["digest"].startswith("sha256:")
    assert [x["tag"] for x in _lignes(tmp_path)] == [f"{TAG}.prive.suite2"]


def test_un_paquet_en_morceaux_coupe_au_second_repart_entier_ailleurs(tmp_path) -> None:
    paquets = _paquets(tmp_path, [(TAG, "x__2026-12.tar", bytes(range(256)) * 40)])
    gh = FauxGitHub()
    vrai_env = gh.envoyer
    coupe = []

    def env_coupe(tag, chemin):
        if chemin.name.endswith(".002") and not coupe:
            coupe.append(chemin.name)
            gh.releases[tag][chemin.name] = {"taille": chemin.stat().st_size, "digest": None}
            raise RuntimeError("HTTP 502: connexion coupée pendant l'envoi")
        vrai_env(tag, chemin)

    gh.envoyer = env_coupe
    premier = DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp", limite_morceau=6000)
    assert premier["problemes"] and not (tmp_path / DV.INDEX_DOSSIERS).exists()
    assert sorted(gh.releases[f"{TAG}.prive"]) == ["x__2026-12.tar.001", "x__2026-12.tar.002"]

    gh.envoyer = vrai_env
    bilan = DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp", limite_morceau=6000)
    assert not bilan["problemes"] and bilan["envoyes"] == 1
    ligne = _lignes(tmp_path)[-1]
    assert ligne["tag"] == f"{TAG}.prive.suite2" and len(ligne["morceaux"]) >= 2      # TOUS les morceaux, ensemble
    assert {m["nom"] for m in ligne["morceaux"]} <= set(gh.releases[f"{TAG}.prive.suite2"])
    assert all(gh.releases[ligne["tag"]][m["nom"]]["digest"] == "sha256:" + m["sha256"] for m in ligne["morceaux"])
    assert gh.releases[f"{TAG}.prive"]["x__2026-12.tar.002"]["digest"] is None, "rien n'est effacé en ligne"
    assert not list((tmp_path / "tmp").iterdir())
