"""Régressions de la carte diagnostique, sans lancer le Certificateur."""
import concurrent.futures
import json
import os
import sys
import types
from pathlib import Path

import pytest

# 13/12/2026 : tests/ est un paquet (tests/__init__.py) ; l'import du voisin ne marchait que si un autre fichier du même
# ouvrier avait déjà mis tests/ dans le chemin (rouge seul ou en morceau). Même règle que les autres voisins.
_TESTS = str(Path(__file__).resolve().parent)
if _TESTS not in sys.path:
    sys.path.insert(0, _TESTS)

from test_carte_des_trous import T0, C, _bbo, _coffre, _fragment  # noqa: E402

INDEX = Path("runtime/coffre_certifie/LOCAL_INDEX.json")


def _index(root, *rows):
    p = root / INDEX
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"shards": rows}), encoding="utf-8")


def _cache(root, *rows):
    p = root / C.CACHE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"".join(row if isinstance(row, bytes) else (json.dumps(row) + "\n").encode() for row in rows))
    return p


def _result(f="bbo", s=T0):
    return {"famille": f, "lignes": 1, "sans_horodatage": 0, "illisibles": 0,
            "secondes": [[s, s]], "coins": {"BTC": [[s // 60, s // 60]]}}


def _carte(root, **kw):
    return C.construire(root, journal=lambda _: None, **kw)


def test_01_cache_ancien_format_ignore(tmp_path):
    p = _cache(tmp_path, {"cle": "ancienne", "resultat": _result()})
    assert C._lire_cache(p) == {}


def test_02_cle_distincte_pour_les_familles(tmp_path):
    p = _fragment(tmp_path, "coin.gz", [_bbo(T0)])
    assert C._cle(p, "bbo") != C._cle(p, "bbo_comptant")


def test_03_remplacement_meme_taille_et_date_invalide_le_cache(tmp_path):
    p = tmp_path / "fragment"
    autre = tmp_path / "remplacement"
    p.write_bytes(b"abc")
    autre.write_bytes(b"def")
    st = p.stat()
    os.utime(autre, ns=(st.st_atime_ns, st.st_mtime_ns))
    cle = C._cle(p, "bbo")
    os.replace(autre, p)
    assert p.stat().st_mtime_ns == st.st_mtime_ns
    assert C._cle(p, "bbo") != cle


def test_04_ligne_cache_utf8_abimee_ne_masque_pas_la_suivante(tmp_path):
    p = _fragment(tmp_path, "coin.gz", [_bbo(T0)])
    cle = C._cle(p, "bbo")
    assert C._lire_cache(_cache(tmp_path, b"\xff\n", {"cle": cle, "resultat": _result()})) == {cle: _result()}


def test_05_resultat_cache_incoherent_force_relecture(tmp_path):
    _coffre(tmp_path, {"a.gz": ("bbo", [_bbo(T0)])})
    p = C.fragments_du_coffre(tmp_path)[0][0]
    _cache(tmp_path, {"cle": C._cle(p, "bbo"), "resultat": {**_result(), "secondes": [[T0 + 1, T0]]}})
    assert _carte(tmp_path)["familles"]["bbo"]["premiere_s"] == T0


def test_06_deux_resultats_cache_contradictoires_ne_font_pas_foi(tmp_path):
    p = _fragment(tmp_path, "coin.gz", [_bbo(T0)])
    cle = C._cle(p, "bbo")
    p = _cache(tmp_path, *({"cle": cle, "resultat": _result(s=s)} for s in [T0, T0 + 7, T0]))
    assert C._lire_cache(p) == {}


def test_07_index_sans_inventaire_refuse(tmp_path):
    _index(tmp_path)
    (tmp_path / INDEX).write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="liste"):
        _carte(tmp_path)


def test_08_entree_index_invalide_non_ignoree(tmp_path):
    _index(tmp_path, {"famille": "bbo"})
    with pytest.raises(ValueError, match="rang"):
        _carte(tmp_path)


def test_09_meme_fragment_indexe_deux_fois_compte_une_fois(tmp_path):
    _coffre(tmp_path, {"a.gz": ("bbo", [_bbo(T0)])})
    p = C.fragments_du_coffre(tmp_path)[0][0].relative_to(tmp_path).as_posix()
    _index(tmp_path, {"shard": p, "famille": "bbo"}, {"shard": "./" + p, "famille": "bbo"})
    assert _carte(tmp_path)["familles"]["bbo"]["lignes"] == 1


def test_10_fragment_declare_dans_deux_familles_refuse(tmp_path):
    _index(tmp_path, {"shard": "a.gz", "famille": "bbo"}, {"shard": "a.gz", "famille": "book_l2"})
    with pytest.raises(ValueError, match="familles"):
        _carte(tmp_path)


def test_11_famille_demandee_absente_reste_incomplete(tmp_path):
    _index(tmp_path)
    assert _carte(tmp_path, familles={"bbo"})["familles_incompletes"] == ["bbo"]


def test_12_non_objet_classe_illisible(tmp_path):
    p = _fragment(tmp_path, "coin.gz", ['[{"coin":"BTC"}]'])
    r = C.analyser_fragment((str(p), "bbo"))
    assert (r["illisibles"], r["sans_horodatage"]) == (1, 0)
    assert not r["secondes"]


def test_13_pas_fixe_sans_coin_ne_couvre_pas_une_serie(tmp_path):
    p = _fragment(tmp_path, "coin.gz", [{"open_ts_ms": T0 * 1000, "interval": "1m"}])
    r = C.analyser_fragment((str(p), "candle"))
    assert r["illisibles"] == 1 and not r["coins"] and not r["secondes"]


def test_14_fragment_vide_non_complet_y_compris_apres_cache(tmp_path):
    _coffre(tmp_path, {"a.gz": ("bbo", [])})
    for _ in range(2):
        carte = _carte(tmp_path)
        assert carte["fragments_vides_par_famille"] == {"bbo": 1}
        assert carte["familles_incompletes"] == ["bbo"]


def test_15_intervalle_inconnu_ne_couvre_pas_la_seconde(tmp_path):
    p = _fragment(tmp_path, "coin.gz", [{"coin": "BTC", "open_ts_ms": T0 * 1000, "interval": "?"}])
    r = C.analyser_fragment((str(p), "candle"))
    assert r["sans_horodatage"] == 1 and not r["secondes"]


def test_16_fichier_change_pendant_la_lecture_non_retenu(tmp_path, monkeypatch):
    _coffre(tmp_path, {"a.gz": ("bbo", [_bbo(T0)])})

    def lire(arg):
        Path(arg[0]).write_bytes(b"autres octets")
        return _result()

    monkeypatch.setattr(C, "analyser_fragment", lire)
    carte = _carte(tmp_path)
    assert carte["fragments_illisibles_par_famille"] == {"bbo": 1}
    assert "bbo" not in carte["familles"]
    assert not C._lire_cache(tmp_path / C.CACHE)


def test_17_budget_stoppe_les_soumissions_et_compte_les_reports(tmp_path, monkeypatch):
    _coffre(tmp_path, {f"{i}.gz": ("bbo", [_bbo(T0)]) for i in range(5)})
    temps = [0]
    soumis = []

    def submit(*_):
        soumis.append(1)
        temps[0] = 100
        f = concurrent.futures.Future()
        f.set_result(_result())
        return f

    pool = types.SimpleNamespace(submit=submit, shutdown=lambda **_: None)
    monkeypatch.setitem(sys.modules, "scellement_parallele", types.SimpleNamespace(ouvrir=lambda _: pool))
    monkeypatch.setattr(C.time, "monotonic", lambda: temps[0])
    carte = _carte(tmp_path, budget_s=10, travailleurs=2)
    assert len(soumis) == 1 and carte["fragments_reportes_par_famille"] == {"bbo": 4}


def test_18_fragment_rapide_ne_bloque_pas_derriere_le_premier(tmp_path, monkeypatch):
    _coffre(tmp_path, {f"{i}.gz": ("bbo", [_bbo(T0)]) for i in range(3)})
    futures = []

    def submit(*_):
        f = concurrent.futures.Future()
        futures.append(f)
        if len(futures) > 1:
            f.set_result(_result())
        if len(futures) == 3:
            futures[0].set_result(_result())
        return f

    def attendre(actifs, *, timeout, return_when):
        assert return_when == concurrent.futures.FIRST_COMPLETED
        finis, reste = concurrent.futures.wait(actifs, timeout=timeout, return_when=return_when)
        assert finis, "une lecture terminée doit permettre de soumettre la suivante"
        assert len(actifs) <= 2
        return finis, reste

    pool = types.SimpleNamespace(submit=submit, shutdown=lambda **_: None)
    monkeypatch.setitem(sys.modules, "scellement_parallele", types.SimpleNamespace(ouvrir=lambda _: pool))
    monkeypatch.setattr(C, "wait", attendre)
    assert _carte(tmp_path, travailleurs=2)["familles"]["bbo"]["lignes"] == 3


def test_19_compteurs_reels_visibles_jusqu_a_la_carte_terminee(tmp_path):
    from suivi_coffre import lignes_progression_rattrapage

    _coffre(tmp_path, {"a.gz": ("bbo", [_bbo(T0)])})
    evenements = []
    _carte(tmp_path, progression_callback=evenements.append)
    assert [r["stage"] for r in evenements] == [
        "CARTE_CACHE", "CARTE_INVENTAIRE", "CARTE_LECTURE", "CARTE_ASSEMBLAGE", "CARTE_TERMINEE"]
    assert evenements[-1]["fragments_lus"] == 1 and evenements[-1]["fragments_cache"] == 0
    dernier = {**evenements[-1], "schema": "hypersmart.rattrapage_progression.v1", "active": True, "updated_ms": 1000}
    assert "1 lus" in "\n".join(lignes_progression_rattrapage(dernier, 1100))


def test_20_ecriture_echouee_conserve_la_carte_et_nettoie_le_temporaire(tmp_path, monkeypatch):
    from hl_observer.ops import remplacement_patient

    p = tmp_path / "carte.json"
    p.write_text("ancienne", encoding="utf-8")
    provisoires = []

    def echouer(source, destination):
        assert destination == p and source != p and source.exists()
        provisoires.append(source)
        raise OSError("disque indisponible")

    monkeypatch.setattr(remplacement_patient, "remplacer", echouer)
    for _ in range(2):
        with pytest.raises(OSError):
            C.ecrire(tmp_path, {"test": 1}, sortie=p)
    assert p.read_text(encoding="utf-8") == "ancienne"
    assert len(set(provisoires)) == 2 and list(tmp_path.iterdir()) == [p]
