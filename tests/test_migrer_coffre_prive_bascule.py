"""La BASCULE de l'index du coffre vers le dépôt privé (19/12/2026).

Florent, 19/12/2026 : « Le but est de transférer toutes nos données sur le dépôt privé GitHub […] Normalement, il [le
labo] doit aller se servir là-bas ». Les 827 pièces des 30 releases ``coffre-local`` sont copiées au privé (reçus
vérifiés) ; la bascule fait LIRE le labo au privé : pour chaque inscription de l'index dont TOUS les morceaux ont un reçu
identique, la même inscription est AJOUTÉE sous le nom privé (la dernière inscrite gagne). Rien n'est retiré de
l'index, rien n'est supprimé au public ; chaque fichier garde exactement le même contenu.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

import migrer_coffre_prive as M  # noqa: E402

CEL = M.CEL
INDEX = M.DV.INDEX


def _ligne(tag: str, piece: str, fichiers: list[tuple[str, str]], *, morceaux: list[tuple[str, str, int]] | None = None,
           sha_piece: str | None = None) -> dict:
    ligne = {"tag": tag, "piece": piece, "sha256_piece": sha_piece or ("p" + piece).ljust(64, "0")[:64],
             "taille_piece": 100, "fichiers": [{"chemin": c, "octets": 10, "sha256": s} for c, s in fichiers],
             "envoye_a": "2026-12-15T14:17:02+01:00"}
    if morceaux:
        ligne["morceaux"] = [{"nom": n, "sha256": s, "taille": t} for n, s, t in morceaux]
    return ligne


def _recu(ligne: dict, *, nom: str | None = None, sha: str | None = None, taille: int | None = None) -> dict:
    m = CEL.morceaux_de(ligne)[0] if nom is None else next(x for x in CEL.morceaux_de(ligne) if x["nom"] == nom)
    return {"tag_source": ligne["tag"], "tag_prive": M.tag_prive_de(ligne["tag"]), "nom": m["nom"],
            "sha256": sha or m["sha256"], "taille": m["taille"] if taille is None else taille, "id_public": 1,
            "id_prive": 2, "copie_le": "2026-12-18T19:28:57+01:00", "public_supprime": False}


def _monde(tmp_path: Path, lignes: list[dict], recus: list[dict]) -> Path:
    index = tmp_path / INDEX
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    (tmp_path / M.RECUS).write_text("".join(json.dumps(x) + "\n" for x in recus), encoding="utf-8")
    return index


def _effectif(racine: Path) -> dict[str, tuple[str, str, str]]:
    return {c: (v["tag"], v["piece"], v["sha256"]) for c, v in CEL.lire_index(racine).items()}


A = _ligne("coffre-local-book_l2", "book_l2__2026-10-01__p1.tar", [("runtime/a.zst", "a" * 64), ("runtime/b.zst", "b" * 64)])
B = _ligne("coffre-local-spot_ctx", "spot_ctx__2026-11-29__p1.tar", [("runtime/c.zst", "c" * 64)])


def test_chaque_fichier_copie_est_lu_au_prive_avec_le_meme_contenu_et_rien_n_est_retire(tmp_path: Path) -> None:
    index = _monde(tmp_path, [A, B], [_recu(A), _recu(B)])
    avant_octets, avant = index.read_bytes(), _effectif(tmp_path)
    bilan = M.basculer(tmp_path, faire=True)
    assert bilan["basculees"] == 2 and bilan["ecrit"] is True
    assert index.read_bytes().startswith(avant_octets), "l'index n'est qu'AJOUTÉ : aucune ligne retirée ni changée"
    apres = _effectif(tmp_path)
    assert set(apres) == set(avant)
    for chemin, (tag, piece, sha) in avant.items():
        assert apres[chemin] == (M.tag_prive_de(tag), piece, sha)
        assert CEL.depot_du_tag(apres[chemin][0]) == CEL.DEPOT_PRIVE
    ajoutee = json.loads(index.read_text(encoding="utf-8").splitlines()[-1])
    assert ajoutee["bascule_de"] == "coffre-local-spot_ctx" and ajoutee["sha256_piece"] == B["sha256_piece"]


def test_une_seconde_bascule_n_ajoute_rien(tmp_path: Path) -> None:
    index = _monde(tmp_path, [A, B], [_recu(A), _recu(B)])
    M.basculer(tmp_path, faire=True)
    une_fois = index.read_bytes()
    assert M.basculer(tmp_path, faire=True)["basculees"] == 0
    assert index.read_bytes() == une_fois


def test_sans_faire_rien_n_est_ecrit(tmp_path: Path) -> None:
    index = _monde(tmp_path, [A, B], [_recu(A), _recu(B)])
    avant = index.read_bytes()
    bilan = M.basculer(tmp_path, faire=False)
    assert bilan["basculees"] == 2 and bilan["ecrit"] is False and index.read_bytes() == avant


def test_sans_recu_ou_avec_un_recu_different_la_piece_reste_au_public(tmp_path: Path) -> None:
    for recus in ([], [_recu(A, sha="f" * 64)], [_recu(A, taille=999)]):
        racine = tmp_path / str(len(list(tmp_path.iterdir())))
        _monde(racine, [A], recus)
        bilan = M.basculer(racine, faire=True)
        assert bilan["basculees"] == 0 and bilan["sans_recu"] == 1
        assert _effectif(racine)["runtime/a.zst"][0] == "coffre-local-book_l2"


def test_une_piece_en_morceaux_ne_bascule_que_si_tous_ses_morceaux_sont_recus(tmp_path: Path) -> None:
    gros = _ligne("coffre-local-bbo", "bbo__2026-11-09__p1.tar", [("runtime/g.zst", "g" * 64)],
                  morceaux=[("bbo__2026-11-09__p1.tar.001", "1" * 64, 50), ("bbo__2026-11-09__p1.tar.002", "2" * 64, 50)])
    _monde(tmp_path, [gros], [_recu(gros, nom="bbo__2026-11-09__p1.tar.001")])
    assert M.basculer(tmp_path, faire=True)["basculees"] == 0
    with open(tmp_path / M.RECUS, "a", encoding="utf-8") as f:
        f.write(json.dumps(_recu(gros, nom="bbo__2026-11-09__p1.tar.002")) + "\n")
    assert M.basculer(tmp_path, faire=True)["basculees"] == 1
    assert _effectif(tmp_path)["runtime/g.zst"][0] == "coffre-local-bbo.prive"


def test_une_inscription_remplacee_ne_ramene_jamais_un_contenu_plus_ancien(tmp_path: Path) -> None:
    """a.zst est réinscrit plus tard dans une pièce SANS reçu : basculer l'ancienne ligne ferait relire l'ancien a."""
    nouveau = _ligne("coffre-local-book_l2", "book_l2__2026-10-02__p1.tar", [("runtime/a.zst", "e" * 64)])
    _monde(tmp_path, [A, nouveau], [_recu(A)])
    bilan = M.basculer(tmp_path, faire=True)
    assert bilan["basculees"] == 0 and bilan["remplacees"] == 1
    effectif = _effectif(tmp_path)
    assert effectif["runtime/a.zst"] == ("coffre-local-book_l2", "book_l2__2026-10-02__p1.tar", "e" * 64)
    assert effectif["runtime/b.zst"][0] == "coffre-local-book_l2", "b reste lu au public, sans risque"


def test_les_pieces_deja_privees_et_les_autres_releases_ne_bougent_pas(tmp_path: Path) -> None:
    prive = _ligne("coffre-local-candle.prive", "candle__2026-12-18__p1.tar", [("runtime/d.zst", "d" * 64)])
    index = _monde(tmp_path, [prive], [])
    avant = index.read_bytes()
    bilan = M.basculer(tmp_path, faire=True)
    assert bilan["basculees"] == 0 and bilan["deja_privees"] == 1 and bilan["autres"] == 0 and index.read_bytes() == avant


def test_un_envoi_en_cours_interdit_la_bascule(tmp_path: Path) -> None:
    index = _monde(tmp_path, [A], [_recu(A)])
    avant = index.read_bytes()
    verrou = tmp_path / M.VERROU_ENVOI
    verrou.write_text(json.dumps({"pid": os.getppid(), "ts": __import__("time").time()}), encoding="utf-8")
    with pytest.raises(M.BasculeRefusee, match="envoi"):
        M.basculer(tmp_path, faire=True)
    assert index.read_bytes() == avant and verrou.exists(), "le verrou de l'envoi n'est jamais retiré par la bascule"


def test_la_bascule_rend_le_verrou_de_l_envoi_qu_elle_a_pris(tmp_path: Path) -> None:
    _monde(tmp_path, [A], [_recu(A)])
    M.basculer(tmp_path, faire=True)
    assert not (tmp_path / M.VERROU_ENVOI).exists()


def test_main_basculer_dit_le_bilan(tmp_path: Path, capsys) -> None:
    _monde(tmp_path, [A, B], [_recu(A), _recu(B)])
    assert M.main(["--racine", str(tmp_path), "--basculer"]) == 0
    sortie = capsys.readouterr().out
    assert "2 inscription(s) basculée(s)" in sortie
    assert _effectif(tmp_path)["runtime/c.zst"][0] == "coffre-local-spot_ctx.prive"
