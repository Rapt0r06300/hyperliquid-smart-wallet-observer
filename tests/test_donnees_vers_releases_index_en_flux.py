"""Tâche AB (16/12/2026) : l'envoi lit l'index en flux, mêmes réponses, mémoire bornée par la ligne la plus longue."""
from __future__ import annotations

import json
import sys
import tracemalloc
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))
sys.path.insert(0, str(RACINE / "src"))

import donnees_vers_releases as DVR  # noqa: E402

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402


def _ecrire(root: Path, lignes: list[dict], *, brut_en_plus: str = "") -> Path:
    rel = Path("runtime") / "donnees_en_ligne" / "EN_LIGNE_TICKS.ndjson"
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    with open(root / rel, "w", encoding="utf-8", newline="\n") as f:
        for ligne in lignes:
            f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
        f.write(brut_en_plus)
    return rel


def _ligne(tag: str, piece: str, chemins: list[str]) -> dict:
    return {"tag": tag, "piece": piece, "sha256_piece": "0" * 64,
            "fichiers": [{"chemin": c, "sha256": c[-1] * 64, "octets": len(c)} for c in chemins]}


def _index_type(root: Path) -> Path:
    lignes = [_ligne("ticks-locaux-a", f"bbo__2026-12-0{k}__p{k}.tar", [f"runtime/data/market_ticks/a/bbo/f{k}{j}"
                                                                       for j in range(3)]) for k in range(1, 5)]
    lignes.append(_ligne("ticks-locaux-b", "bbo__2026-12-01__p7.tar", ["runtime/data/market_ticks/b/bbo/x1"]))
    lignes.append(_ligne("ticks-locaux-a", "bbo__2026-12-01__p9.tar", ["runtime/data/market_ticks/a/bbo/f10"]))
    # séparateurs que splitlines reconnaît, écrits tels quels avec ensure_ascii=False
    lignes.append(_ligne("ticks-locaux-a", "bbo__2026-12-02__p2.tar", ["runtime/data/market_ticks/a/bbo/é\u00e9"]))
    return _ecrire(root, lignes, brut_en_plus="\n   \n")


def test_flux_rend_les_memes_lignes_que_lignes_index(tmp_path: Path) -> None:
    rel = _index_type(tmp_path)
    assert list(DVR._lignes_index_en_flux(tmp_path, rel)) == CEL.lignes_index(tmp_path, rel)


def test_flux_coupe_comme_splitlines_y_compris_u2028(tmp_path: Path) -> None:
    rel = _ecrire(tmp_path, [_ligne("t", "p", ["a"])], brut_en_plus=json.dumps(_ligne("t", "q", ["b"])) + "\u2028"
                  + json.dumps(_ligne("t", "r", ["c"])) + "\r" + json.dumps(_ligne("t", "s", ["d"])) + "\n")
    assert list(DVR._lignes_index_en_flux(tmp_path, rel)) == CEL.lignes_index(tmp_path, rel)
    assert [x["piece"] for x in DVR._lignes_index_en_flux(tmp_path, rel)] == ["p", "q", "r", "s"]


def test_index_absent_rien(tmp_path: Path) -> None:
    assert list(DVR._lignes_index_en_flux(tmp_path, Path("nulle_part.ndjson"))) == []


def test_ligne_invalide_leve_comme_avant(tmp_path: Path) -> None:
    rel = _ecrire(tmp_path, [_ligne("t", "p", ["a"])], brut_en_plus="{pas du json\n")
    for lire in (lambda: CEL.lignes_index(tmp_path, rel), lambda: list(DVR._lignes_index_en_flux(tmp_path, rel))):
        try:
            lire()
        except json.JSONDecodeError:
            continue
        raise AssertionError("une ligne invalide doit lever")


def _deja_avant(root: Path, index: Path):
    """La version d'avant AB, recopiée : tout l'index en mémoire."""
    from collections import defaultdict
    empreintes, dernier = {}, defaultdict(int)
    for ligne in CEL.lignes_index(root, index):
        for f in ligne["fichiers"]:
            empreintes[f["chemin"]] = (int(f["octets"]), str(f.get("sha256") or ""))
        m = DVR.PIECE_NUMEROTEE.match(str(ligne["piece"]))
        if m:
            cle = (str(ligne["tag"]), m.group("prefixe"))
            dernier[cle] = max(dernier[cle], int(m.group("k")))
    return empreintes, dernier


def test_deja_en_ligne_meme_resultat_sur_les_chemins_demandes(tmp_path: Path) -> None:
    rel = _index_type(tmp_path)
    avant_e, avant_d = _deja_avant(tmp_path, rel)
    voulus = ["runtime/data/market_ticks/a/bbo/f10", "runtime/data/market_ticks/a/bbo/f21", "inconnu"]
    e, d = DVR._deja_en_ligne(tmp_path, rel, chemins=voulus)
    assert e == {c: avant_e[c] for c in voulus if c in avant_e}       # la dernière inscription gagne, comme avant
    assert dict(d) == dict(avant_d)                                     # numérotation : tout l'index, comme avant
    assert DVR._deja_en_ligne(tmp_path, rel) == (avant_e, avant_d)      # sans filtre : identique à avant


def test_paquets_neufs_identiques_a_avant(tmp_path: Path, monkeypatch) -> None:
    rel = _index_type(tmp_path)
    for c, contenu in (("runtime/data/market_ticks/a/bbo/f10", "x" * 35), ("runtime/data/market_ticks/a/bbo/neuf", "y")):
        (tmp_path / c).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / c).write_text(contenu, encoding="utf-8")
    groupes = {("ticks-locaux-a", "bbo__2026-12-01"): [("runtime/data/market_ticks/a/bbo/f10", 35),
                                                         ("runtime/data/market_ticks/a/bbo/neuf", 1)]}
    apres = DVR._paquets_neufs(tmp_path, groupes, 10**9, rel)
    monkeypatch.setattr(DVR, "_deja_en_ligne", lambda root, index, **_k: _deja_avant(root, index))
    assert DVR._paquets_neufs(tmp_path, groupes, 10**9, rel) == apres


def test_memoire_bornee_par_la_ligne_la_plus_longue(tmp_path: Path) -> None:
    """Le rouge d'avant AB : ``_deja_en_ligne`` gardait tout l'index décodé (ici ~40 Mo de texte)."""
    chemins = [f"runtime/data/market_ticks/z/bbo/fichier_{i:07d}" for i in range(5_000)]
    lignes = [_ligne("ticks-locaux-z", f"bbo__2026-12-01__p{k}.tar", chemins) for k in range(1, 81)]
    rel = _ecrire(tmp_path, lignes)
    taille = (tmp_path / rel).stat().st_size
    tracemalloc.start()
    try:
        DVR._deja_en_ligne(tmp_path, rel, chemins=chemins[:10])
        pic = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert taille > 40_000_000
    assert pic < taille / 4, (pic, taille)
