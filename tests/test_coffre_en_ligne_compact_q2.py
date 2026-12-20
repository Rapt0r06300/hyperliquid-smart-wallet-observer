"""Tâche Q, 2e partie (17/12/2026) : la TABLE COMPACTE d'un gros index rend EXACTEMENT ce que rendaient la lecture
complète et les places de la tâche K, sans garder 9,5 M de chemins en mémoire (l'index des ticks : 816 lignes, 2,3 Go).

Données synthétiques. Références : l'ancien code figé (``tests/donnees_k/coffre_en_ligne_avant_k.py``, via le test K) et
le chemin des places du même module (petits index)."""
from __future__ import annotations

import json
import random
import sys
import tracemalloc

import pytest

from hl_observer.datasets import coffre_en_ligne as C
from hl_observer.datasets import porte_ticks as P
from tests.test_coffre_en_ligne_places_k import (
    A,
    I,
    _contenu,
    _ecrire_index,
    _index_aleatoire,
    _monter_coffre,
    _piece,
    _ramener,
    _sans_temporaire,
    _telecharger,
    _vieillir,
)


@pytest.fixture(autouse=True)
def _caches_vides():
    C._PLACES.clear()
    C._COMPACTS.clear()
    yield
    C._PLACES.clear()
    C._COMPACTS.clear()


@pytest.fixture
def compact(monkeypatch):
    """Tout index est « gros » : la table compacte sert dès qu'elle le peut."""
    monkeypatch.setattr(C, "PLACES_COMPACTES_DES_OCTETS", 0)


@pytest.fixture
def sans_repli(monkeypatch, compact):
    """... et le chemin d'avant (places de la tâche K, lecture complète) est interdit."""
    def interdit(*_a, **_k):
        raise AssertionError("chemin d'avant emprunté")

    monkeypatch.setattr(C, "_places", interdit)
    monkeypatch.setattr(C, "lire_index", interdit)


def _reponse(appel):
    try:
        return ("ok", appel())
    except Exception as e:  # noqa: BLE001
        return ("erreur", type(e).__name__, str(e))


NON_SIMPLES = ["data\\ticks\\book\\x.gz", "./data/ticks/book/y.gz", ".\\data\\ticks\\z.gz", "/data/abs.gz", "seul.gz",
               "data//double/k.gz"]


def _avec_non_simples(graine):
    lignes = _index_aleatoire(graine)
    lignes.append(_piece("ticks-locaux-x", "ns.tar", NON_SIMPLES))
    return lignes


# ------------------------------------------------------------------------------------------- mêmes réponses qu'avant

@pytest.mark.parametrize("graine", range(8))
@pytest.mark.parametrize("fin", ["\n", "\r\n"])
def test_entrees_identiques_a_la_lecture_complete(tmp_path, sans_repli, graine, fin):
    _ecrire_index(tmp_path, _avec_non_simples(graine), fin=fin)
    complet = A.lire_index(tmp_path, I)
    hasard = random.Random(graine)
    voulus = hasard.sample(sorted(complet), min(15, len(complet))) + ["data/ticks/inconnu.gz", "seul.gz"]
    for freres in (True, False):
        vue = C._index_pour(tmp_path, I, voulus, freres=freres)
        attendu = {rel: complet[rel] for rel in voulus if rel in complet}
        if freres:
            for rel in list(attendu):
                for f in complet[rel]["fichiers"]:
                    attendu[f["chemin"]] = complet[f["chemin"]]
        assert vue == attendu


@pytest.mark.parametrize("graine", range(8))
def test_inscrits_sous_identique(tmp_path, sans_repli, graine):
    _ecrire_index(tmp_path, _avec_non_simples(graine))
    dossiers = {rel.rsplit("/", 1)[0] for rel in A.lire_index(tmp_path, I) if "/" in rel}
    dossiers |= {"data/ticks", "data/ticks/trades", "data", "", "/", "data\\ticks\\book\\2026-12-01\\C1", "inconnu",
                 "data/", "data//double"}
    for d in sorted(dossiers):
        for motif in ("*", "f1*", "*-0.gz", "?[0-9]*", "F1*"):
            assert C.inscrits_sous(tmp_path, d, motif, index=I) == A.inscrits_sous(tmp_path, d, motif, index=I), (d, motif)


@pytest.mark.parametrize("graine", range(4))
def test_chemins_inscrits_identique(tmp_path, sans_repli, graine):
    _ecrire_index(tmp_path, _avec_non_simples(graine))
    assert C.chemins_inscrits(tmp_path, I) == sorted(A.lire_index(tmp_path, I))


PREFIXES = ["", "data/", "data/ticks/", "data/ticks/bo", "data/ticks/book/2026-12-01/C1/f1", "zzz/", "/", "seul",
            ("data/ticks/trades/", "data/ticks/bbo/"), ("data/ticks/book/2026-12-02/",)]


def _attendu_sous(racine, prefixes):
    p = (prefixes,) if isinstance(prefixes, str) else tuple(prefixes)
    return [k for k in sorted(A.lire_index(racine, I)) if k.startswith(p) or "\\" in k or k.startswith("./")]


@pytest.mark.parametrize("graine", range(4))
def test_chemins_inscrits_sous_compact_et_places_identiques(tmp_path, monkeypatch, graine):
    _ecrire_index(tmp_path, _avec_non_simples(graine))
    for prefixes in PREFIXES:
        assert C.chemins_inscrits_sous(tmp_path, I, prefixes) == _attendu_sous(tmp_path, prefixes), prefixes   # places
    monkeypatch.setattr(C, "PLACES_COMPACTES_DES_OCTETS", 0)
    monkeypatch.setattr(C, "_places", lambda *a, **k: pytest.fail("places"))
    for prefixes in PREFIXES:
        assert C.chemins_inscrits_sous(tmp_path, I, prefixes) == _attendu_sous(tmp_path, prefixes), prefixes


@pytest.mark.parametrize("freres", [True, False])
def test_ramener_meme_bilan_memes_fichiers(tmp_path, compact, freres):
    pieces = {"a.tar": [f"data/t/a/{i}.gz" for i in range(5)], "b.tar": [f"data/t/b/{i}.gz" for i in range(4)],
              "c.tar": ["data/t/c/0.gz", "data/t/c/../x.gz"], "d.tar": ["data/t/d/0.gz", "data/t/d/1.gz"]}
    sorties = []
    for nom, module in (("ancien", A), ("nouveau", C)):
        racine, depot = tmp_path / nom / "r", tmp_path / nom / "depot"
        depot.mkdir(parents=True)
        _monter_coffre(racine, depot, pieces, abimer="data/t/d/1.gz")
        (racine / "data/t/a").mkdir(parents=True)
        (racine / "data/t/a/1.gz").write_bytes(_contenu("data/t/a/1.gz"))
        sorties.append(_ramener(module, racine, depot,
                                ["data/t/a/0.gz", "data/t/a/1.gz", "data/t/b/2.gz", "data/t/c/0.gz", "data/t/d/0.gz",
                                 "data/inconnu.gz"], freres=freres))
    assert sorties[0] == sorties[1]
    assert C._COMPACTS == {} or all(t is not None for _v, t in C._COMPACTS.values())


def test_ramener_ne_prend_ni_les_places_ni_la_lecture_complete(tmp_path, sans_repli):
    depot = tmp_path / "depot"
    depot.mkdir()
    _monter_coffre(tmp_path, depot, {"a.tar": ["data/t/a/0.gz", "data/t/a/1.gz"], "b.tar": ["data/t/b/0.gz"]})
    bilan, journal, fichiers = _ramener(C, tmp_path, depot, ["data/t/a/0.gz"])
    assert bilan["rendus"] == ["data/t/a/0.gz", "data/t/a/1.gz"] and journal == ["a.tar"]
    assert fichiers == ["data/t/a/0.gz", "data/t/a/1.gz"]


def test_assurer_presents_identique(tmp_path, compact):
    pieces = {"a.tar": [f"data/t/a/{i}.gz" for i in range(3)]}
    resultats = []
    for nom, module in (("ancien", A), ("nouveau", C)):
        racine, depot = tmp_path / nom / "r", tmp_path / nom / "depot"
        depot.mkdir(parents=True)
        _monter_coffre(racine, depot, pieces)
        vrai = module.telecharger_https
        module.telecharger_https = _telecharger(depot, [])
        try:
            encore = module.assurer_presents(racine, ["data/t/a/0.gz", "data/absent.gz"], index=I)
        finally:
            module.telecharger_https = vrai
        resultats.append((encore, sorted(p.name for p in (racine / "data/t/a").iterdir())))
    assert resultats[0] == resultats[1] == (["data/absent.gz"], ["0.gz", "1.gz", "2.gz"])


# ------------------------------------------------------------------- au moindre doute : le chemin d'avant, tel quel

CASSURES = [
    '{"tag": "t", "piece": "p"}',
    '{"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": "x"}',
    '{"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": [{"chemin": "a"}]}',
    '{"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": [{"chemin": "a", "sha256": "0", "octets": 1}]}',
    "pas du json",
    "[1, 2]",
]


@pytest.mark.parametrize("cassure", CASSURES)
def test_index_invalide_meme_reponse_qu_avant(tmp_path, compact, cassure):
    _ecrire_index(tmp_path, [_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"]), cassure])
    assert (C.ramener(tmp_path, ["data/t/a/0.gz"], index=I, telecharger=lambda *a: None, noter=False)
            == A.ramener(tmp_path, ["data/t/a/0.gz"], index=I, telecharger=lambda *a: None, noter=False))
    assert _reponse(lambda: C.inscrits_sous(tmp_path, "data/t/a", index=I)) == _reponse(
        lambda: A.inscrits_sous(tmp_path, "data/t/a", index=I))
    attendu = _reponse(lambda: sorted(A.lire_index(tmp_path, I)))
    assert _reponse(lambda: C.chemins_inscrits(tmp_path, I)) == attendu
    assert _reponse(lambda: C.chemins_inscrits_sous(tmp_path, I, "data/"))[:2] == attendu[:2]


@pytest.mark.parametrize("entre_lignes", [True, False])
@pytest.mark.parametrize("separateur", [" ", " ", "\x85", "\x0c", "\r", "\x0b", "\x1c"])
def test_separateurs_que_splitlines_coupe_meme_reponse(tmp_path, compact, separateur, entre_lignes):
    a = json.dumps(_piece("ticks-locaux-x", "a.tar", [f"data/t/a/x{separateur}y.gz", "data/t/a/0.gz"]), ensure_ascii=False)
    b = json.dumps(_piece("ticks-locaux-x", "b.tar", ["data/t/a/1.gz"]))
    _ecrire_index(tmp_path, [], brut=a + "\n" + b + (separateur + b if entre_lignes else "") + "\n")
    for appel in (lambda m: m.inscrits_sous(tmp_path, "data/t/a", index=I),
                  lambda m: m.ramener(tmp_path, ["data/t/a/1.gz"], index=I, telecharger=lambda *x: None, noter=False,
                                      dossier_tmp=tmp_path / "tmp")):
        assert _sans_temporaire(_reponse(lambda a=appel: a(C))) == _sans_temporaire(_reponse(lambda a=appel: a(A)))


def test_bom_et_chemin_non_texte_meme_reponse(tmp_path, compact):
    ligne = json.dumps(_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"]))
    (tmp_path / I).parent.mkdir(parents=True)
    (tmp_path / I).write_bytes(b"\xef\xbb\xbf" + ligne.encode() + b"\n")
    assert _reponse(lambda: C.inscrits_sous(tmp_path, "data/t/a", index=I)) == _reponse(
        lambda: A.inscrits_sous(tmp_path, "data/t/a", index=I))
    ligne = _piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"])
    ligne["fichiers"].append({"chemin": 5, "sha256": "0" * 64, "octets": 1})
    _ecrire_index(tmp_path, [ligne])
    C._COMPACTS.clear()
    assert _reponse(lambda: C.inscrits_sous(tmp_path, "data/t/a", index=I)) == _reponse(
        lambda: A.inscrits_sous(tmp_path, "data/t/a", index=I))


def test_sans_numpy_le_chemin_d_avant(tmp_path, compact, monkeypatch):
    _ecrire_index(tmp_path, _index_aleatoire(2))
    monkeypatch.setitem(sys.modules, "numpy", None)
    assert C.inscrits_sous(tmp_path, "data/ticks/book/2026-12-02/C1", index=I) == A.inscrits_sous(
        tmp_path, "data/ticks/book/2026-12-02/C1", index=I)
    assert C.chemins_inscrits(tmp_path, I) == sorted(A.lire_index(tmp_path, I))


def test_empreintes_partagees_ne_trompent_jamais(tmp_path, sans_repli, monkeypatch):
    """Toutes les empreintes égales (ou presque) : la ligne relue ne contient pas le chemin, son dossier le retrouve."""
    _ecrire_index(tmp_path, _avec_non_simples(5))
    complet = A.lire_index(tmp_path, I)
    voulus = sorted(complet)[::3] + ["data/ticks/inconnu.gz", "rien"]
    for empreinte in (lambda rel: 7, lambda rel: len(rel) % 3):
        monkeypatch.setattr(C, "_empreinte_compacte", empreinte)
        C._COMPACTS.clear()
        vue = C._index_pour(tmp_path, I, voulus, freres=True)
        attendu = {rel: complet[rel] for rel in voulus if rel in complet}
        for rel in list(attendu):
            for f in complet[rel]["fichiers"]:
                attendu[f["chemin"]] = complet[f["chemin"]]
        assert vue == attendu


# ----------------------------------------------------------------- un index qui bouge, le cache, les petits index

def test_un_index_qui_change_pendant_la_reponse_est_relu(tmp_path, compact, monkeypatch):
    _ecrire_index(tmp_path, [_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"])])
    vrai, fois = C._relire, []

    def relire(h, debut):
        if not fois:
            fois.append(1)
            with open(tmp_path / I, "a", encoding="utf-8") as f:
                f.write(json.dumps(_piece("ticks-locaux-x", "b.tar", ["data/t/a/1.gz", "data/t/a/0.gz"])) + "\n")
        return vrai(h, debut)

    monkeypatch.setattr(C, "_relire", relire)
    monkeypatch.setattr(C, "_places", lambda *a, **k: pytest.fail("places"))
    assert C.inscrits_sous(tmp_path, "data/t/a", index=I) == ["data/t/a/0.gz", "data/t/a/1.gz"]
    assert C._index_pour(tmp_path, I, ["data/t/a/0.gz"], freres=False) == {
        "data/t/a/0.gz": A.lire_index(tmp_path, I)["data/t/a/0.gz"]}


def test_un_index_qui_change_sans_cesse_reprend_le_chemin_d_avant(tmp_path, compact, monkeypatch):
    _ecrire_index(tmp_path, [_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"])])
    vrai, n = C._relire, []

    def relire(h, debut):
        n.append(1)
        with open(tmp_path / I, "a", encoding="utf-8") as f:
            f.write(json.dumps(_piece("ticks-locaux-x", f"b{len(n)}.tar", [f"data/t/a/{len(n)}.gz"])) + "\n")
        return vrai(h, debut)

    monkeypatch.setattr(C, "_relire", relire)
    vrai_batir, baties = C._TableCompacte.batir, []
    monkeypatch.setattr(C._TableCompacte, "batir", classmethod(lambda cls, *a: baties.append(1) or vrai_batir(*a)))
    assert C.inscrits_sous(tmp_path, "data/t/a", index=I) == A.inscrits_sous(tmp_path, "data/t/a", index=I)
    assert len(baties) == C._ESSAIS_COMPACT, "un nombre borné d'essais, puis le chemin d'avant"


def test_la_table_est_batie_une_fois_par_version(tmp_path, compact, monkeypatch):
    _ecrire_index(tmp_path, _index_aleatoire(1))
    _vieillir(tmp_path)
    vrai, baties = C._TableCompacte.batir, []
    monkeypatch.setattr(C._TableCompacte, "batir", classmethod(lambda cls, *a: baties.append(1) or vrai(*a)))
    d = "data/ticks/book/2026-12-02/C1"
    for _ in range(3):
        assert C.inscrits_sous(tmp_path, d, index=I) == A.inscrits_sous(tmp_path, d, index=I)
    assert len(baties) == 1 and len(C._COMPACTS) == 1 and C._PLACES == {}
    with open(tmp_path / I, "a", encoding="utf-8") as f:
        f.write(json.dumps(_piece("ticks-locaux-x", "z.tar", [f"{d}/neuf.gz"])) + "\n")
    _vieillir(tmp_path)
    assert f"{d}/neuf.gz" in C.inscrits_sous(tmp_path, d, index=I)
    assert len(baties) == 2


def test_un_index_modifie_a_l_instant_n_est_pas_garde(tmp_path, compact):
    _ecrire_index(tmp_path, [_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"])])
    assert C.inscrits_sous(tmp_path, "data/t/a", index=I) == ["data/t/a/0.gz"]
    assert C._COMPACTS == {}
    _vieillir(tmp_path)
    assert C.inscrits_sous(tmp_path, "data/t/a", index=I) == ["data/t/a/0.gz"]
    assert len(C._COMPACTS) == 1


def test_les_petits_index_gardent_les_places(tmp_path):
    assert C.PLACES_COMPACTES_DES_OCTETS == 256 << 20
    _ecrire_index(tmp_path, _index_aleatoire(3))
    _vieillir(tmp_path)
    assert C.inscrits_sous(tmp_path, "data/t/a", index=I) == A.inscrits_sous(tmp_path, "data/t/a", index=I)
    assert len(C._PLACES) == 1 and C._COMPACTS == {}


def test_la_table_garde_bien_moins_que_les_places(tmp_path, monkeypatch):
    """200 000 chemins : ce qui reste en mémoire (le cache) et le pic d'une demande, places contre table compacte."""
    lignes = [_piece("ticks-locaux-x", f"p{p}.tar", [f"runtime/data/market_ticks/v/c/S{p % 40}/shards/ticks.{p}-{j}.jsonl.gz"
                                                    for j in range(500)]) for p in range(400)]
    _ecrire_index(tmp_path, lignes)
    _vieillir(tmp_path)
    voulu = ["runtime/data/market_ticks/v/c/S3/shards/ticks.3-7.jsonl.gz"]
    mesures = {}
    for mode, seuil in (("places", 1 << 40), ("compacte", 0)):
        monkeypatch.setattr(C, "PLACES_COMPACTES_DES_OCTETS", seuil)
        C._PLACES.clear()
        C._COMPACTS.clear()
        tracemalloc.start()
        try:
            vue = C._index_pour(tmp_path, I, voulu, freres=False)
            garde, pic = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert vue == {voulu[0]: A.lire_index(tmp_path, I)[voulu[0]]}
        mesures[mode] = (garde, pic)
    assert len(C._COMPACTS) == 1
    assert mesures["compacte"][0] * 4 < mesures["places"][0], mesures
    assert mesures["compacte"][1] < mesures["places"][1], mesures


# -------------------------------------------------------------------------------------------- la porte des ticks

T = "runtime/data/market_ticks"
TICKS = [f"{T}/bin/bbo/BTC/shards/{i}.jsonl.gz" for i in range(4)] + [
    f"{T}/bin/bbo/ETH/shards/0.jsonl.gz", f"{T}/byb/trades/SOL/shards/0.jsonl.gz", f"{T}/byb/trades/SOL/shards/1.json",
    f"{T}\\byb\\trades\\SOL\\shards\\2.jsonl.gz", f"./{T}/bin/bbo/ETH/shards/1.jsonl.gz", "runtime/autre/x.gz"]


def _index_ticks(racine):
    _ecrire_index(racine, [_piece("ticks-locaux-bin", "a.tar", TICKS[:5]),
                           _piece("ticks-locaux-byb", "b.tar", TICKS[5:]),
                           _piece("ticks-locaux-bin", "c.tar", [TICKS[1]])])


@pytest.mark.parametrize("dossier", [T, f"{T}/bin", f"{T}/byb/trades/SOL/shards", f"{T}/inconnu", "runtime"])
@pytest.mark.parametrize("motifs", [("*",), ("*.jsonl.gz",), ("0.*", "2.*")])
def test_la_porte_liste_la_meme_chose(tmp_path, sans_repli, dossier, motifs):
    _index_ticks(tmp_path)
    assert P.ticks_inscrits(tmp_path, dossier=dossier, motifs=motifs, module=C) == P.ticks_inscrits(
        tmp_path, dossier=dossier, motifs=motifs, module=A)


@pytest.mark.parametrize("strict", [False, True])
def test_ramener_si_ticks_meme_reponse_et_seuls_les_dossiers_utiles(tmp_path, compact, monkeypatch, strict):
    _index_ticks(tmp_path)
    demandes = [f"{T}/bin/bbo/BTC/shards/1.jsonl.gz", f"{T}/byb/trades/SOL/shards/2.jsonl.gz",
                f"{T}/bin/bbo/ETH/shards/1.jsonl.gz", f"{T}/bin/bbo/ETH/shards/9.jsonl.gz", "runtime/autre/x.gz"]
    reponses = []
    for module in (A, C):
        ramenes = []

        def assurer(racine, chemins, *, index, _r=ramenes):
            _r.append(sorted(chemins))
            return list(chemins)                      # rien ne revient : la porte doit refuser pareil

        monkeypatch.setattr(module, "assurer_presents", assurer)
        prefixes = []
        if module is C:
            vrai = C.chemins_inscrits_sous
            monkeypatch.setattr(C, "chemins_inscrits_sous",
                                lambda r, i, p, _vus=prefixes, _vrai=vrai: _vus.append(p) or _vrai(r, i, p))
            monkeypatch.setattr(C, "chemins_inscrits", lambda *a, **k: pytest.fail("toutes les clés"))
        reponses.append((_reponse(lambda m=module: P.ramener_si_ticks(tmp_path, demandes, module=m,
                                                                      strict_unlisted=strict)), ramenes))
        if module is C:
            assert prefixes == [(f"{T}/bin/bbo/BTC/shards/", f"{T}/bin/bbo/ETH/shards/", f"{T}/byb/trades/SOL/shards/")]
    assert reponses[0] == reponses[1]
    assert reponses[1][0][0] == "erreur"


def test_la_porte_sert_encore_un_module_sans_liste_par_dossier(tmp_path):
    _index_ticks(tmp_path)
    assert not hasattr(A, "chemins_inscrits_sous")
    assert P.ticks_inscrits(tmp_path, dossier=f"{T}/bin", module=A) == sorted(
        [c for c in TICKS[:5]] + [f"{T}/bin/bbo/ETH/shards/1.jsonl.gz"])


# ------------------------------------------------------- mutations survivantes du 17/12 18:0x : trois cas non couverts

SEULES = sorted(set(NON_SIMPLES + [TICKS[7], TICKS[8]]))


@pytest.mark.parametrize("cle", SEULES)
def test_chaque_cle_non_simple_seule_dans_sa_ligne(tmp_path, sans_repli, cle):
    """Une clé « \\ » ou « ./ » SEULE dans sa ligne (aucune autre clé n'y marque la ligne) est trouvée comme avant."""
    _ecrire_index(tmp_path, [*_index_aleatoire(3), _piece("ticks-locaux-x", "seule.tar", [cle]),
                             _piece("ticks-locaux-x", "simple.tar", ["data/ticks/book/w.gz", f"{T}/bin/bbo/W/0.gz"])])
    for prefixes in [*PREFIXES, T + "/", (T + "/bin/", "data/ticks/")]:
        assert C.chemins_inscrits_sous(tmp_path, I, prefixes) == _attendu_sous(tmp_path, prefixes), (cle, prefixes)
    for d in ("data/ticks", "data/ticks/book", "data", f"{T}/byb/trades/SOL/shards", f"{T}/bin/bbo/ETH/shards"):
        assert C.inscrits_sous(tmp_path, d, index=I) == A.inscrits_sous(tmp_path, d, index=I), (cle, d)
    for d in (T, f"{T}/bin", f"{T}/byb/trades/SOL/shards"):
        assert P.ticks_inscrits(tmp_path, dossier=d, module=C) == P.ticks_inscrits(tmp_path, dossier=d, module=A), (cle, d)


def test_un_chemin_ecrit_deux_fois_dans_sa_ligne_le_dernier_gagne(tmp_path, sans_repli):
    """Deux entrées du même chemin dans UNE ligne, d'empreintes différentes : la dernière gagne, comme avant."""
    ligne = _piece("ticks-locaux-x", "d.tar", ["data/t/d/0.gz", "data/t/d/1.gz", "data/t/d/0.gz"])
    ligne["fichiers"][0] = {**ligne["fichiers"][0], "sha256": "a" * 64, "octets": 1}
    _ecrire_index(tmp_path, [*_index_aleatoire(2), ligne])
    complet = A.lire_index(tmp_path, I)
    assert complet["data/t/d/0.gz"]["sha256"] != "a" * 64
    for freres in (False, True):
        vue = C._index_pour(tmp_path, I, ["data/t/d/0.gz"], freres=freres)
        assert vue["data/t/d/0.gz"] == complet["data/t/d/0.gz"]


def test_un_index_qui_bouge_pendant_la_construction_est_relu_par_la_table(tmp_path, sans_repli, monkeypatch):
    """Changé pendant la construction : la table est rejetée (``_BOUGE``) puis rebâtie ; jamais le chemin d'avant
    (sur l'index des ticks, il garderait 9,5 M de chemins)."""
    _ecrire_index(tmp_path, [_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"])])
    vrai, baties = C._TableCompacte.batir, []

    def batir(cls, *a):
        table = vrai(*a)
        if not baties:
            with open(tmp_path / I, "a", encoding="utf-8") as f:
                f.write(json.dumps(_piece("ticks-locaux-x", "b.tar", ["data/t/a/1.gz"])) + "\n")
        baties.append(1)
        return table

    monkeypatch.setattr(C._TableCompacte, "batir", classmethod(batir))
    assert C._compact(tmp_path, I) is C._BOUGE
    baties.clear()
    vu = C.inscrits_sous(tmp_path, "data/t/a", index=I)       # 1re construction rejetée (l'index a bougé), 2e servie
    assert vu == A.inscrits_sous(tmp_path, "data/t/a", index=I) == ["data/t/a/0.gz", "data/t/a/1.gz"]
    assert len(baties) == 2
