"""Tâche R : ``_fusionner_accounting`` reprend n_en_ligne, octets_en_ligne et en_ligne_ticks du lot COURANT ;
sans ces clés, la sortie est identique à l'octet. Code testé : celui du projet ; référence : la sauvegarde du code d'avant R.
Données synthétiques uniquement."""
from __future__ import annotations

import copy
import importlib.util
import json
import random
from pathlib import Path

import pytest

ICI = Path(__file__).resolve().parent
PROJET = ICI.parent
SAUVEGARDE = PROJET / "runtime" / "sauvegardes_grokbot" / "U_20261216_045347"   # code d'avant la tache R


def _charger(nom: str, chemin: Path):
    spec = importlib.util.spec_from_file_location(nom, chemin)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


N = _charger("ci_r_cible", PROJET / "tools" / "corpus_incremental.py")
A = _charger("ci_r_ancien", SAUVEGARDE / "corpus_incremental.py")
CLES = ("n_en_ligne", "octets_en_ligne", "en_ligne_ticks")
CUMULS = ("n_batch_detected", "n_catalogued", "n_parsed", "n_unusable", "n_excluded", "n_pending", "errors", "octets", "events")


def _acc(h: random.Random, *, avec_total=True, extras=True) -> dict:
    d = {k: h.choice([h.randint(0, 50), None, 0, str(h.randint(0, 9))]) for k in h.sample(CUMULS, h.randint(0, len(CUMULS)))}
    if avec_total and h.random() < 0.7:
        d["n_total_detected"] = h.randint(0, 300)
    if extras:
        for k in h.sample(["completeness_ratio", "autre", "statuts", "n_flip"], h.randint(0, 3)):
            d[k] = h.choice([1, "x", {"a": 1}, [1, 2], None])
    return d


def _ticks(h: random.Random) -> dict:
    return {"ajoutes": h.randint(0, 9), "octets_ajoutes": h.randint(0, 10**9), "deja": h.randint(0, 5),
            "par_famille": {"book": h.randint(0, 3)}, "liste": [h.randint(0, 9) for _ in range(3)]}


# ------------------------------------------------------------------------------- sans les clés : identique à l'octet

@pytest.mark.parametrize("graine", range(200))
def test_sans_cles_identique_a_l_octet(graine):
    h = random.Random(graine)
    prec, cour = _acc(h), _acc(h)
    if h.random() < 0.3:                                       # le précédent les a déjà : l'ancien les garde, nous aussi
        for k in h.sample(CLES, h.randint(1, 3)):
            prec[k] = _ticks(h) if k == "en_ligne_ticks" else h.randint(0, 99)
    p1, c1, p2, c2 = copy.deepcopy(prec), copy.deepcopy(cour), copy.deepcopy(prec), copy.deepcopy(cour)
    ancien, nouveau = A._fusionner_accounting(p1, c1), N._fusionner_accounting(p2, c2)
    assert json.dumps(nouveau, ensure_ascii=False, indent=1) == json.dumps(ancien, ensure_ascii=False, indent=1)
    assert list(nouveau) == list(ancien)
    assert (p2, c2) == (prec, cour), "entrées non modifiées"


@pytest.mark.parametrize("prec", [{}, None])
def test_precedent_vide_ou_absent(prec):
    cour = {"n_parsed": 3, "n_batch_detected": 4, "n_total_detected": 9}
    attendu = _resultat(lambda: A._fusionner_accounting(prec, dict(cour)))
    assert _resultat(lambda: N._fusionner_accounting(prec, dict(cour))) == attendu


def _resultat(appel):
    try:
        return ("ok", json.dumps(appel(), indent=1))
    except Exception as e:  # noqa: BLE001
        return ("erreur", type(e).__name__, str(e))


# ---------------------------------------------------------------------------------- avec les clés : repris du courant

@pytest.mark.parametrize("graine", range(100))
def test_cles_reprises_du_lot_courant(graine):
    h = random.Random(graine)
    prec, cour = _acc(h), _acc(h)
    for k in CLES:
        prec[k] = _ticks(h) if k == "en_ligne_ticks" else h.randint(0, 99)
    presentes = h.sample(CLES, h.randint(1, 3))
    for k in presentes:
        cour[k] = _ticks(h) if k == "en_ligne_ticks" else h.choice([h.randint(0, 99), 0, None])
    sortie = N._fusionner_accounting(copy.deepcopy(prec), copy.deepcopy(cour))
    for k in CLES:
        assert sortie[k] == (cour[k] if k in presentes else prec[k]), k
    ancien = A._fusionner_accounting(copy.deepcopy(prec), copy.deepcopy(cour))
    assert {k: v for k, v in sortie.items() if k not in CLES} == {k: v for k, v in ancien.items() if k not in CLES}


def test_pas_de_cumul_et_valeur_nulle_reprise():
    prec = {"n_en_ligne": 7, "octets_en_ligne": 70, "en_ligne_ticks": {"ajoutes": 7}}
    cour = {"n_en_ligne": 0, "octets_en_ligne": 5, "en_ligne_ticks": {}}
    s = N._fusionner_accounting(prec, cour)
    assert (s["n_en_ligne"], s["octets_en_ligne"], s["en_ligne_ticks"]) == (0, 5, {})


def test_courant_mapping_non_dict():
    from types import MappingProxyType
    cour = MappingProxyType({"n_parsed": 1, "n_batch_detected": 1, "n_en_ligne": 3})
    assert N._fusionner_accounting({}, cour)["n_en_ligne"] == 3


# ----------------------------------------------------------------------- de bout en bout : preparer_historique

def _faux(n_sources: int, par_lot: int, en_ligne_final: dict | None):
    plan = [f"s{i:03d}.csv" for i in range(n_sources)]

    def cataloguer(root, rundir, *, source_offset=0, max_sources=256, max_batch_bytes=0, source_paths=None,
                   progress_callback=None, stop_event=None):
        lot = plan[source_offset:source_offset + par_lot]
        suivant = source_offset + len(lot)
        acc = {"n_total_detected": n_sources, "n_batch_detected": len(lot), "n_catalogued": len(lot),
               "n_parsed": len(lot) - (1 if lot else 0), "n_unusable": 1 if lot else 0, "octets": 100 * len(lot),
               "events": 10 * len(lot), "errors": 0}
        if suivant >= n_sources and en_ligne_final is not None:
            acc.update(copy.deepcopy(en_ligne_final))
        return {"sources": [{"chemin": c} for c in lot], "source_plan": plan, "accounting": acc,
                "next_source_offset": suivant}

    def construire(sources, *, root=None, max_par_source=None, progress_callback=None, stop_event=None):
        return {"episodes": [{"coin": "BTC", "ts_ms": 1000 + i, "bid": 1.0, "ask": 1.5, "src": s["chemin"]}
                             for i, s in enumerate(sources)]}
    return cataloguer, construire


def _passer(module, racine: Path, n_sources, par_lot, en_ligne_final):
    run = racine / "run"
    run.mkdir(parents=True)
    cat, cons = _faux(n_sources, par_lot, en_ligne_final)
    manifestes = []
    for _ in range(n_sources // par_lot + 3):
        r = module.preparer_historique(racine, run, cataloguer=cat, construire=cons)
        manifestes.append(r["manifest"])
        if r["bootstrap_complete"]:
            break
    sortie = {}
    for p in sorted((run / "historique").iterdir()):
        donnees = p.read_bytes().replace(str(run).encode(), b"<RUN>")
        # Sous Windows, le chemin est ecrit echappe dans le JSON (barres doublees) : on le neutralise aussi.
        sortie[p.name] = donnees.replace(str(run).replace("\\", "\\\\").encode(), b"<RUN>")
    return manifestes, sortie


@pytest.mark.parametrize("n_sources,par_lot", [(7, 3), (6, 3), (1, 1), (10, 10)])
def test_bout_en_bout_sans_cles_fichiers_identiques(tmp_path, n_sources, par_lot):
    ma, fa = _passer(A, tmp_path / "a", n_sources, par_lot, None)
    mn, fn = _passer(N, tmp_path / "n", n_sources, par_lot, None)
    assert fn == fa and mn == ma


@pytest.mark.parametrize("n_sources,par_lot", [(7, 3), (1, 1)])
def test_bout_en_bout_le_lot_final_porte_les_cles(tmp_path, n_sources, par_lot):
    final = {"n_en_ligne": 4, "octets_en_ligne": 123456, "en_ligne_ticks": {"ajoutes": 4, "octets_ajoutes": 123456}}
    _ma, fa = _passer(A, tmp_path / "a", n_sources, par_lot, final)
    mn, fn = _passer(N, tmp_path / "n", n_sources, par_lot, final)
    manifeste = json.loads(fn["manifest.json"])
    for k, v in final.items():
        assert manifeste["accounting"][k] == v
    assert all(k not in m.get("accounting", {}) for m in mn[:-1] for k in final), "rien avant le lot final"
    sans = {k: v for k, v in manifeste["accounting"].items() if k not in final}
    assert sans == json.loads(fa["manifest.json"])["accounting"]
    assert {k: v for k, v in fn.items() if k != "manifest.json"} == {k: v for k, v in fa.items() if k != "manifest.json"}
