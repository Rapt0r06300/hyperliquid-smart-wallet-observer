"""20/12/2026 : pour CHAQUE place de ticks, l'envoi décodait deux fois tout l'index des ticks (3,1 Go) : ~36 passes et
~112 Go par passage, en concurrence avec le labo et les collecteurs.

Désormais une carte « quelles lignes concernent quelle place, quelle release » est faite UNE fois par passage, puis
allongée des seules lignes ajoutées. Chaque place ne relit que ses lignes. Les réponses doivent être EXACTEMENT celles
d'une relecture complète : mêmes empreintes (la dernière ligne gagne), même dernier numéro de pièce, mêmes lignes
inscrites. Un index réécrit (et pas seulement allongé) est relu en entier."""
from __future__ import annotations

import importlib.util
import json
import sys
from collections import defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("dvr_carte", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_carte"] = DV
spec.loader.exec_module(DV)

IDX = DV.INDEX_TICKS


def _ligne(place: str, piece: str, fichiers: list[tuple[str, int, str]], suite: str = "") -> dict:
    return {"tag": f"ticks-locaux-{place}{suite}", "piece": piece,
            "fichiers": [{"chemin": f"runtime/data/market_ticks/{place}/{c}", "octets": o, "sha256": s}
                         for c, o, s in fichiers]}


def _ecrire(root: Path, lignes: list[dict], *, ajouter: bool = False) -> None:
    f = root / IDX
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a" if ajouter else "w", encoding="utf-8", newline="\n") as sortie:
        for x in lignes:
            sortie.write(json.dumps(x, ensure_ascii=False) + "\n")


def _reference(root: Path, chemins: set[str]):
    """L'algorithme d'avant : tout l'index relu ligne à ligne."""
    empreintes, dernier = {}, defaultdict(int)
    for ligne in DV._lignes_index_en_flux(root, IDX):
        for f in ligne["fichiers"]:
            if f["chemin"] in chemins:
                empreintes[f["chemin"]] = (int(f["octets"]), str(f.get("sha256") or ""))
        m = DV.PIECE_NUMEROTEE.match(str(ligne["piece"]))
        if m:
            cle = (DV.tag_de_base(ligne["tag"]), m.group("prefixe"))
            dernier[cle] = max(dernier[cle], int(m.group("k")))
    return empreintes, dict(dernier)


def _index_de_trois_places(root: Path) -> None:
    _ecrire(root, [
        _ligne("okx", "bbo__BTC__2026-12-01__p1.tar", [("bbo/BTC/a.gz", 1, "aa"), ("bbo/BTC/b.gz", 2, "bb")]),
        _ligne("gate", "trades__ETH__2026-12-01__p1.tar", [("trades/ETH/c.gz", 3, "cc")]),
        _ligne("okx", "bbo__BTC__2026-12-01__p2.tar", [("bbo/BTC/a.gz", 9, "a2")], suite=".prive"),   # la dernière gagne
        _ligne("bybit", "l2__SOL__2026-12-02__p1.tar", [("l2/SOL/d.gz", 4, "dd")]),
        _ligne("okx", "bbo__BTC__2026-12-01__p3.tar", [("bbo/BTC/e.gz", 5, "ee")], suite=".prive.suite2"),
    ])


def _chemins(place: str, *noms: str) -> set[str]:
    return {f"runtime/data/market_ticks/{place}/{n}" for n in noms}


def test_les_reponses_sont_celles_d_une_relecture_complete_place_par_place(tmp_path) -> None:
    _index_de_trois_places(tmp_path)
    for place, noms in (("okx", ("bbo/BTC/a.gz", "bbo/BTC/b.gz", "bbo/BTC/e.gz", "bbo/BTC/neuf.gz")),
                        ("gate", ("trades/ETH/c.gz",)), ("bybit", ("l2/SOL/d.gz", "l2/SOL/x.gz"))):
        voulus = _chemins(place, *noms)
        empreintes, dernier = DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
        assert (empreintes, dict(dernier)) == _reference(tmp_path, voulus), place


def test_chaque_place_ne_decode_que_ses_lignes_apres_la_premiere(tmp_path, monkeypatch) -> None:
    _index_de_trois_places(tmp_path)
    DV._deja_en_ligne(tmp_path, IDX, chemins=_chemins("okx", "bbo/BTC/a.gz"))       # carte faite : 5 lignes décodées
    decodes = []
    vrai = DV.json.loads
    monkeypatch.setattr(DV.json, "loads", lambda s, *a, **k: decodes.append(s) or vrai(s, *a, **k))
    DV._deja_en_ligne(tmp_path, IDX, chemins=_chemins("gate", "trades/ETH/c.gz"))
    assert len(decodes) == 1, f"{len(decodes)} lignes décodées pour une place qui en a une"


def test_une_ligne_ajoutee_pendant_le_passage_est_vue(tmp_path) -> None:
    _index_de_trois_places(tmp_path)
    voulus = _chemins("okx", "bbo/BTC/a.gz", "bbo/BTC/f.gz")
    DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
    _ecrire(tmp_path, [_ligne("okx", "bbo__BTC__2026-12-01__p4.tar", [("bbo/BTC/f.gz", 6, "ff")])], ajouter=True)
    empreintes, dernier = DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
    assert (empreintes, dict(dernier)) == _reference(tmp_path, voulus)
    assert empreintes["runtime/data/market_ticks/okx/bbo/BTC/f.gz"] == (6, "ff")
    assert dernier[("ticks-locaux-okx", "bbo__BTC__2026-12-01")] == 4


def test_un_index_reecrit_est_relu_en_entier(tmp_path) -> None:
    _index_de_trois_places(tmp_path)
    voulus = _chemins("okx", "bbo/BTC/a.gz")
    DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
    _ecrire(tmp_path, [_ligne("okx", "bbo__BTC__2026-12-01__p1.tar", [("bbo/BTC/a.gz", 7, "zz")]),
                       _ligne("gate", "trades__ETH__2026-12-01__p1.tar", [("trades/ETH/c.gz", 3, "cc")])] * 3)
    empreintes, dernier = DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
    assert (empreintes, dict(dernier)) == _reference(tmp_path, voulus)


def test_une_ligne_en_cours_d_ecriture_n_est_pas_prise_puis_l_est_une_fois_finie(tmp_path) -> None:
    _index_de_trois_places(tmp_path)
    voulus = _chemins("bybit", "l2/SOL/d.gz", "l2/SOL/g.gz")
    complete = json.dumps(_ligne("bybit", "l2__SOL__2026-12-02__p2.tar", [("l2/SOL/g.gz", 8, "gg")])) + "\n"
    with open(tmp_path / IDX, "a", encoding="utf-8", newline="\n") as f:
        f.write(complete[:40])                                             # la ligne n'est pas encore finie
    try:
        avant = DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
    except ValueError:
        avant = None                                                       # comme avant : JSON coupé
    with open(tmp_path / IDX, "a", encoding="utf-8", newline="\n") as f:
        f.write(complete[40:])
    empreintes, dernier = DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
    assert (empreintes, dict(dernier)) == _reference(tmp_path, voulus)
    assert avant is None or "runtime/data/market_ticks/bybit/l2/SOL/g.gz" not in avant[0]


def test_les_lignes_inscrites_d_une_release_sont_celles_d_une_relecture_complete(tmp_path) -> None:
    _index_de_trois_places(tmp_path)
    voulues = {("ticks-locaux-okx", "bbo__BTC__2026-12-01__p2.tar"), ("ticks-locaux-gate", "trades__ETH__2026-12-01__p1.tar"),
               ("ticks-locaux-okx", "absent.tar")}
    attendu = {(DV.tag_de_base(x["tag"]), x["piece"]): x for x in DV._lignes_index_en_flux(tmp_path, IDX)
               if (DV.tag_de_base(x["tag"]), x["piece"]) in voulues}
    assert DV._lignes_inscrites(tmp_path, IDX, voulues) == attendu


def test_une_derniere_ligne_complete_sans_fin_de_ligne_compte_comme_avant(tmp_path) -> None:
    _index_de_trois_places(tmp_path)
    voulus = _chemins("gate", "trades/ETH/c.gz", "trades/ETH/h.gz")
    DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
    with open(tmp_path / IDX, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(_ligne("gate", "trades__ETH__2026-12-01__p7.tar", [("trades/ETH/h.gz", 2, "hh")])))
    empreintes, dernier = DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
    assert (empreintes, dict(dernier)) == _reference(tmp_path, voulus)
    assert dernier[("ticks-locaux-gate", "trades__ETH__2026-12-01")] == 7


def test_un_index_reecrit_au_dela_de_son_debut_est_reconnu_par_sa_fin_couverte(tmp_path, monkeypatch) -> None:
    """Le début (témoin de 64 octets ici) est le même, la fin couverte a changé, le fichier n'a pas raccourci."""
    monkeypatch.setattr(DV, "CARTE_TEMOIN_OCTETS", 64)
    _index_de_trois_places(tmp_path)
    voulus = _chemins("okx", "bbo/BTC/a.gz", "bbo/BTC/e.gz")
    DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
    lignes = (tmp_path / IDX).read_text(encoding="utf-8").splitlines()
    remplace = _ligne("okx", "bbo__BTC__2026-12-01__p9.tar", [("bbo/BTC/e.gz", 55, "e9")], suite=".prive.suite2")
    (tmp_path / IDX).write_text("\n".join([*lignes[:-1], json.dumps(remplace), *lignes[1:3]]) + "\n", encoding="utf-8",
                                newline="\n")
    empreintes, dernier = DV._deja_en_ligne(tmp_path, IDX, chemins=voulus)
    assert (empreintes, dict(dernier)) == _reference(tmp_path, voulus)
