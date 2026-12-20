"""L'outil du moteur de decouverte, de bout en bout sur un faux coffre (27/11/2026) : ce qu'il lit, ce qu'il ecrit."""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import decouverte_copyvault as T  # noqa: E402

from hl_observer.backtesting import copy_vault_decouverte as D  # noqa: E402
from hl_observer.experimental import registre_essais as RE  # noqa: E402

H, J = D.HEURE_MS, D.JOUR_MS
J0 = 20_000


@pytest.fixture
def tmp_path():
    """9/12/2026 : un dossier de travail COURT. Sous xdist, le `tmp_path` habituel (…\\pytest-of-flo\\pytest-N\\popen-gwN\\
    <nom du test>\\) plus les noms de cache de l'outil (jusqu'à 162 caractères, plus le nom temporaire) dépassait la limite
    Windows de 260 caractères : 10 tests échouaient dans la suite et passaient seuls. En production le chemin le plus long
    fait ~197 caractères (racine du projet 34) : l'outil n'est pas en cause, seul le dossier de test l'était."""
    import shutil
    import tempfile

    dossier = Path(tempfile.mkdtemp(prefix="dcv"))
    yield dossier
    shutil.rmtree(dossier, ignore_errors=True)


def _shard(root: Path, famille: str, nom: str, lignes: list[dict]) -> dict:
    rel = Path("runtime/coffre_certifie/local/shards") / famille / nom
    chemin = root / rel
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(chemin, "wt", encoding="utf-8") as h:
        for r in lignes:
            h.write(json.dumps(r) + "\n")
    return {"famille": famille, "shard": rel.as_posix(), "sha256": hashlib.sha256(chemin.read_bytes()).hexdigest()}


def _faux_coffre(root: Path, *, jours: int = 70) -> None:
    rng = np.random.default_rng(3)
    episodes, i = [], 0
    for d in range(jours):
        for v in range(5):
            for k in range(3):
                i += 1
                episodes.append({"fill_id": f"f{i}", "vault": f"0x{v:040x}", "coin": ["BTC", "ETH", "EXT"][k],
                                 "action": "OPEN", "ts_ms": (J0 + d) * J + (2 + 6 * k) * H + v * 60_000,
                                 "fill_sign": int(rng.choice([1, -1])), "taille_usd": 5_000.0})
    bougies = []
    for coin in ("BTC", "ETH"):
        px = 100.0 * np.exp(np.cumsum(rng.normal(0, 0.004, (jours + 3) * 24)))
        bougies += [{"coin": coin, "interval": "1h", "open_ts_ms": J0 * J + k * H, "close": float(p),
                     "source": "REST_BACKFILL_1H"} for k, p in enumerate(px)]
    externe = [{"coin": "EXT", "interval": "1h", "open_ts_ms": J0 * J + k * H, "close": 1.0, "source": "IRONFLOW_HF"}
               for k in range((jours + 3) * 24)]
    funding = [{"coin": c, "ts_ms": J0 * J + k * H, "funding": 1e-5} for c in ("BTC", "ETH") for k in range((jours + 3) * 24)]
    index = {"shards": [
        _shard(root, "fills_backfill", "a__vault_episodes.jsonl.gz", episodes),
        _shard(root, "candle", "a__candles_1h.jsonl.gz", bougies),
        _shard(root, "candle", "b__externe_ironflow_candles_1h_1.jsonl.gz", externe),
        _shard(root, "funding_history", "a__funding_history.jsonl.gz", funding)]}
    (root / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps(index), encoding="utf-8")
    dates = {f"0x{v:040x}": (J0 + 40) * J for v in range(5)}       # sans Git : le cache des dates d'entree
    (root / T.ETAT_DIR).mkdir(parents=True, exist_ok=True)
    (root / T.ETAT_DIR / "entree_suivi.json").write_text(json.dumps(dates), encoding="utf-8")


def test_campagne_et_suivi_ecrivent_registre_memoire_et_recommandation(tmp_path, capsys):
    _faux_coffre(tmp_path)
    assert T.main(["--root", str(tmp_path), "--campagne", "--suivi", "--sans-ecarts-mesures"]) == 0
    sortie = capsys.readouterr().out
    assert "[campagne 1]" in sortie and "champion économique : AUCUN_TRADE" in sortie
    essais = [json.loads(x) for x in (tmp_path / "runtime/data/registre_essais.jsonl").read_text(encoding="utf-8").splitlines()]
    prereg = [e for e in essais if e["phase"] == "preregistration"]
    resultats = [e for e in essais if e["phase"] == "resultat"]
    assert prereg and len(prereg) == len(resultats)                 # chaque cellule inscrite AVANT, jugee APRES
    assert essais.index(prereg[-1]) < essais.index(resultats[0])
    resultats_par_variante = {e["variant"]: e for e in resultats}
    assert all(e["parameter_hash"] == resultats_par_variante[e["variant"]]["parameter_hash"] for e in prereg)
    ledger = [json.loads(x) for x in (tmp_path / "runtime/reports/copy_vault_quant_lab/copiabilite/EXPERIENCES.ndjson")
              .read_text(encoding="utf-8").splitlines()]
    assert ledger[-1]["hypotheses_tested"] == [D.HYPOTHESE] and ledger[-1]["verdicts"][0]["status"] == "MORE_DATA"
    etat = json.loads((tmp_path / T.ETAT_DIR / "CHAMPION_CHALLENGER.json").read_text(encoding="utf-8"))
    assert etat["recommandation_paper"]["applique_au_moteur"] is False
    memoire = json.loads((tmp_path / T.ETAT_DIR / "MEMOIRE_SCIENTIFIQUE.json").read_text(encoding="utf-8"))
    assert len(memoire["campagnes"]) == 1
    rapports = list((tmp_path / T.RAPPORTS).glob("*/RAPPORT.md"))
    assert len(rapports) == 1 and "Hypotheses declarees" in rapports[0].read_text(encoding="utf-8")
    # memes donnees, meme methode, meme juge : rien de neuf -> aucun essai de plus, rien d'ecrit
    n_essais = len(essais)
    assert T.main(["--root", str(tmp_path), "--campagne", "--sans-ecarts-mesures"]) == 0
    assert "rien de neuf" in capsys.readouterr().out
    assert len((tmp_path / "runtime/data/registre_essais.jsonl").read_text(encoding="utf-8").splitlines()) == n_essais
    # Une tentative est identifiable par cellule, donnees et methode, pas seulement par l'ID de cellule.
    n1 = ledger[-1]["inputs"]["cellules"]
    assert T._essais_anterieurs(tmp_path)[0] == n1


def test_multiplicite_compte_les_reevaluations_et_preregistrations_inachevees(tmp_path):
    base = {
        "family": D.FAMILLE,
        "variant": "same-cell",
        "universe": "dataset",
        "horizon": 24,
        "cost_model_version": T.COST_MODEL,
        "execution_model_version": T.EXEC_MODEL,
    }
    for cutoff, method, sharpe in ((100, "v1", 0.1), (200, "v1", 0.2), (200, "v2", 0.3)):
        params = {"threshold": 1, "method": method, "judge": D.JUGE_VERSION}
        RE.enregistrer_plusieurs(
            tmp_path,
            [
                {**base, "params": params, "data_cutoff": cutoff, "phase": "preregistration"},
                {**base, "params": params, "data_cutoff": cutoff, "phase": "resultat", "result": "MORE_DATA",
                 "pass_kill": False, "sharpe": sharpe},
            ],
        )
    # Une campagne interrompue après préenregistrement reste un essai déclaré.
    RE.enregistrer(tmp_path, {**base, "params": {"threshold": 2, "method": "v2"}, "data_cutoff": 300,
                              "phase": "preregistration"})

    count, sharpes = T._essais_anterieurs(tmp_path)
    assert count == 4
    assert sharpes == [0.1, 0.2, 0.3]
    # Une réécriture identique est dédupliquée et ne compte pas comme une nouvelle recherche.
    params = {"threshold": 1, "method": "v1", "judge": D.JUGE_VERSION}
    RE.enregistrer_plusieurs(
        tmp_path,
        [
            {**base, "params": params, "data_cutoff": 100, "phase": "preregistration"},
            {**base, "params": params, "data_cutoff": 100, "phase": "resultat", "result": "MORE_DATA",
             "pass_kill": False, "sharpe": 0.1},
        ],
    )
    assert T._essais_anterieurs(tmp_path) == (4, [0.1, 0.2, 0.3])


def test_identite_d_essai_inclut_methode_configuration_et_corpus():
    cellule = {"direction": "suivre", "horizon_h": 24, "predicats": []}
    methode = D.Methode()
    config = D.DecouverteConfig()
    base = T._parametres_essai(cellule, methode, config, "dataset-a")
    assert base["methode"] == methode.as_dict()
    assert base["config"] == config.as_dict()
    assert base["juge_version"] == D.JUGE_VERSION
    assert RE.parameter_hash(base) != RE.parameter_hash(T._parametres_essai(cellule, D.Methode(version=2), config, "dataset-a"))
    assert RE.parameter_hash(base) != RE.parameter_hash(T._parametres_essai(cellule, methode, D.DecouverteConfig(gap_ms=1), "dataset-a"))
    assert RE.parameter_hash(base) != RE.parameter_hash(T._parametres_essai(cellule, methode, config, "dataset-b"))


def test_sharpes_historiques_non_finis_ou_booleens_ne_deviennent_pas_des_nombres():
    assert RE.sharpes_tous_essais(
        [
            {"family": D.FAMILLE, "sharpe": 0.25},
            {"family": D.FAMILLE, "sharpe": True},
            {"family": D.FAMILLE, "sharpe": float("nan")},
            {"family": D.FAMILLE, "sharpe": float("inf")},
        ],
        family=D.FAMILLE,
    ) == [0.25]


def test_sharpe_non_fini_est_enregistre_comme_absent_pas_comme_zero():
    assert T._sharpe_fini_ou_inconnu(0.5) == 0.5
    assert T._sharpe_fini_ou_inconnu(float("nan")) is None
    assert T._sharpe_fini_ou_inconnu(float("inf")) is None
    assert T._sharpe_fini_ou_inconnu(True) is None


def test_multiplicite_compte_le_nombre_de_cellules_des_autres_etudes(tmp_path):
    path = tmp_path / T.E.REPORT_DIR / "EXPERIENCES.ndjson"
    T.E.append_ledger(path, {"hypotheses_tested": [D.HYPOTHESE]})
    T.E.append_ledger(path, {"hypotheses_tested": ["hyp-a", "hyp-b"]})
    T.E.append_ledger(path, {"hypotheses_tested": 3})

    assert T._essais_anterieurs(tmp_path) == (5, [])


def test_multiplicite_refuse_un_registre_externe_corrompu(tmp_path):
    path = tmp_path / T.E.REPORT_DIR / "EXPERIENCES.ndjson"
    T.E.append_ledger(path, {"hypotheses_tested": 1})
    path.write_text(path.read_text(encoding="utf-8").replace('"hypotheses_tested": 1', '"hypotheses_tested": 8'),
                    encoding="utf-8")

    import pytest

    with pytest.raises(ValueError, match="EXPERIENCES.ndjson"):
        T._essais_anterieurs(tmp_path)


def test_les_bougies_externes_ne_donnent_jamais_de_prix(tmp_path):
    _faux_coffre(tmp_path, jours=45)
    table, meta = T.construire_table(tmp_path, config=D.DecouverteConfig(), ecarts_mesures=False)
    assert "EXT" not in set(table["coin"]) and meta["rejets"]["coin_sans_prix"] > 0
    assert set(table["population"]) <= {"exploration", "validation", "exclue"}


def test_banc_ecrit_une_methode_dans_les_garde_fous(tmp_path):
    _faux_coffre(tmp_path, jours=60)
    assert T.main(["--root", str(tmp_path), "--banc", "--mondes", "1", "--sans-ecarts-mesures"]) == 0
    m = json.loads((tmp_path / T.ETAT_DIR / "METHODE_COURANTE.json").read_text(encoding="utf-8"))
    assert D.Methode(**m).respecte_les_garde_fous()
    assert len((tmp_path / T.ETAT_DIR / "METHODES.ndjson").read_text(encoding="utf-8").splitlines()) == 1


def test_sans_coffre_le_labo_continue(tmp_path, capsys):
    assert T.main(["--root", str(tmp_path)]) == 0
    assert "UNMEASURABLE" in capsys.readouterr().out


def test_memoire_insuffisante_pour_les_ecarts_rien_n_est_ecrit(tmp_path, capsys, monkeypatch):
    _faux_coffre(tmp_path, jours=45)

    def plein(*_a, **_k):
        raise MemoryError

    monkeypatch.setattr(T.E, "load_half_spreads", plein)
    assert T.main(["--root", str(tmp_path), "--campagne"]) == 0
    assert "memoire insuffisante" in capsys.readouterr().out
    assert not (tmp_path / "runtime/data/registre_essais.jsonl").exists()


def test_une_erreur_imprevue_ne_bloque_pas_le_labo(tmp_path, capsys, monkeypatch):
    _faux_coffre(tmp_path, jours=45)

    def casse(*_a, **_k):
        raise RuntimeError("panne simulee")

    monkeypatch.setattr(T, "construire_table", casse)
    assert T.main(["--root", str(tmp_path)]) == 0
    assert "[ERREUR]" in capsys.readouterr().out
    assert "panne simulee" in (tmp_path / T.ETAT_DIR / "DERNIERE_ERREUR.txt").read_text(encoding="utf-8")



def test_hypothese_declaree_inscrite_une_fois_et_suivie(tmp_path):
    _faux_coffre(tmp_path)
    assert T.main(["--root", str(tmp_path), "--campagne", "--suivi", "--sans-ecarts-mesures"]) == 0
    etat = json.loads((tmp_path / T.ETAT_DIR / "CHAMPION_CHALLENGER.json").read_text(encoding="utf-8"))
    declarees = [c for c in etat["challengers"].values() if c.get("palier") == "HYPOTHESE_DECLAREE"]
    assert len(declarees) == len(T.HYPOTHESES_DECLAREES) and declarees[0]["etat"] in ("GELE", "SUIVI")


def test_gel_reprend_la_configuration_effective_de_la_campagne(tmp_path):
    config = D.DecouverteConfig(horizons_h=(24,), fenetre_inversion_ms=120_000)
    T.faire_campagne(tmp_path, pd.DataFrame(), {"cle": "fixture", "shards_detail": {}}, config=config, write=True)
    etat = json.loads((tmp_path / T.ETAT_DIR / "CHAMPION_CHALLENGER.json").read_text(encoding="utf-8"))
    (declaree,) = (c for c in etat["challengers"].values() if c.get("palier") == "HYPOTHESE_DECLAREE")
    assert declaree["configuration_gel"]["horizons_h"] == [24]
    assert declaree["configuration_gel"]["fenetre_inversion_ms"] == 120_000


def test_la_boucle_du_labo_relance_le_moteur_seulement_quand_il_faut(tmp_path):
    sys.path.insert(0, str(RACINE / "tools"))
    import alina_quant_lab_console as LAB

    appels = []
    (tmp_path / "runtime/coffre_certifie").mkdir(parents=True)
    index = tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index.write_text("{}", encoding="utf-8")
    lancer = lambda cmd: appels.append(cmd) or 0                                   # noqa: E731
    assert LAB._decouverte_periodique(tmp_path, maintenant=10_000.0, lancer=lancer)["lance"] is True
    assert LAB._decouverte_periodique(tmp_path, maintenant=10_600.0, lancer=lancer)["lance"] is False   # rien de neuf
    index.write_text('{"a": 1}', encoding="utf-8")
    assert LAB._decouverte_periodique(tmp_path, maintenant=10_900.0, lancer=lancer)["lance"] is False   # trop tot
    assert LAB._decouverte_periodique(tmp_path, maintenant=12_000.0, lancer=lancer)["lance"] is True    # neuf, 30 min
    assert LAB._decouverte_periodique(tmp_path, maintenant=12_000.0 + 6 * 3600, lancer=lancer)["lance"] is True
    assert len(appels) == 3 and appels[0][-1] == str(tmp_path)

    def casse(_cmd):
        raise OSError("panne")

    assert LAB._decouverte_periodique(tmp_path, maintenant=99_999_999.0, lancer=casse)["lance"] is True  # jamais d'exception



def test_un_seul_passage_a_la_fois(tmp_path, capsys):
    import os

    _faux_coffre(tmp_path, jours=45)
    verrou = tmp_path / T.ETAT_DIR / "decouverte.lock"
    verrou.write_text(json.dumps({"pid": os.getpid(), "ts": __import__("time").time()}), encoding="utf-8")
    assert T.main(["--root", str(tmp_path), "--campagne", "--sans-ecarts-mesures"]) == 0
    assert "[OCCUPE]" in capsys.readouterr().out
    assert not (tmp_path / "runtime/data/registre_essais.jsonl").exists()



def test_les_attentes_du_labo_relancent_aussi_le_moteur():
    import inspect

    sys.path.insert(0, str(RACINE / "tools"))
    import alina_quant_lab_console as LAB

    source = inspect.getsource(LAB)
    attentes = source.count("time.sleep(10)")
    assert attentes >= 3 and source.count("_decouverte_pendant_l_attente(ROOT)") == attentes



def test_pas_de_passage_si_la_memoire_manque(tmp_path, monkeypatch):
    import types

    (tmp_path / "runtime/coffre_certifie").mkdir(parents=True)
    (tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text("{}", encoding="utf-8")
    faux = types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(available=0.5 * 1024 ** 3))
    monkeypatch.setitem(sys.modules, "psutil", faux)
    r = T.periodique(tmp_path, maintenant=10_000.0)
    assert r["lance"] is False and "memoire basse" in r["raison"]
    assert not (tmp_path / T.ETAT_DIR / "BOUCLE_LABO.json").exists()       # rien d'ecrit : il reessaiera



def _fills_en_direct(root: Path, *, jours: int = 70) -> None:
    """Ajoute au faux coffre un shard de fills OBSERVES par les collecteurs (2 vaults, apres leur entree dans la liste)."""
    rng = np.random.default_rng(5)
    lignes, tid = [], 0
    for d in range(42, jours):
        for v in (0, 1):
            for k in range(4):
                tid += 1
                t = (J0 + d) * J + (1 + 5 * k) * H + v * 120_000
                lignes.append({"vault": f"0x{v:040x}", "coin": "BTC", "px": 100.0, "sz": 30.0, "side": "B" if k % 2 else "A",
                               "time": t, "observed_at_ms": t + 1500 if k != 3 else t + 2 * H, "dir": "Open Long" if k % 2 else "Open Short",
                               "startPosition": "0.0", "closedPnl": "0", "crossed": bool(rng.integers(0, 2)), "fee": "0.1",
                               "tid": tid, "oid": tid, "isSnapshot": False})
    index_path = root / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    entree = _shard(root, "fills_forward", "c__vault_fills_live.jsonl.gz", lignes)
    entree["ts_max_ms"] = max(r["time"] for r in lignes)
    index["shards"].append(entree)
    index_path.write_text(json.dumps(index), encoding="utf-8")


def test_les_fills_directs_sans_cloture_agregee_ne_donnent_pas_de_preuve_forward(tmp_path):
    _faux_coffre(tmp_path)
    _fills_en_direct(tmp_path)
    table, meta = T.construire_table(tmp_path, config=D.DecouverteConfig(), ecarts_mesures=False)
    assert meta["cache"] == "CALCULE" and meta["shards_de_fills"] == 1 and meta["sources"] == T.SOURCES_VERSION
    valid = table[table["population"] == "validation"]
    assert valid.empty and meta["post_entree_observees_en_direct"] == 0
    assert meta["post_entree_agregats_sans_cloture_observee"] > 0
    assert meta["post_entree_non_observees_en_direct_exclues"] > 0            # reçus directs ≠ agrégat finalisé
    assert (table[table["observe_en_direct"]]["entree"] >= table[table["observe_en_direct"]]["obs"]).all()
    assert list((tmp_path / T.CACHE_DIR).glob(f"{T.S.VERSION_COMPACT}-*.npz"))   # cache compact par shard
    relu, meta2 = T.construire_table(tmp_path, config=D.DecouverteConfig(), ecarts_mesures=False)
    assert meta2["cache"] == "RELU" and len(relu) == len(table)


def test_cache_table_est_invalide_si_modele_de_cout_change(tmp_path, monkeypatch):
    _faux_coffre(tmp_path, jours=45)
    config = D.DecouverteConfig()
    _, initial = T.construire_table(tmp_path, config=config, ecarts_mesures=False)
    monkeypatch.setattr(T, "COST_MODEL", f"{T.COST_MODEL}-revision-test")

    _, apres_changement = T.construire_table(tmp_path, config=config, ecarts_mesures=False)

    assert apres_changement["cache"] == "CALCULE"
    assert apres_changement["cle"] != initial["cle"]


def test_cache_table_corrompu_est_reconstruit_sans_modifier_les_sources(tmp_path):
    _faux_coffre(tmp_path, jours=45)
    config = D.DecouverteConfig()
    attendu, initial = T.construire_table(tmp_path, config=config, ecarts_mesures=False)
    cache = tmp_path / T.CACHE_DIR / f"table_{initial['cle']}.parquet"
    cache.write_bytes(cache.read_bytes()[:32])

    reconstruit, meta = T.construire_table(tmp_path, config=config, ecarts_mesures=False)

    assert meta["cache"] == "CALCULE"
    pd.testing.assert_frame_equal(reconstruit, attendu)


def test_cache_compact_fills_corrompu_est_reconstruit(tmp_path):
    _faux_coffre(tmp_path)
    _fills_en_direct(tmp_path)
    shards, exclus = T.E.select_shards(tmp_path, {"fills_forward": "vault_fills"})
    assert not exclus and len(shards["fills_forward"]) == 1
    item = shards["fills_forward"][0]
    cache = T._compact_du_shard(tmp_path, item)
    with np.load(cache, allow_pickle=False) as archive:
        attendu = {name: archive[name].copy() for name in archive.files}
    cache.write_bytes(b"npz corrompu")

    reparsed = T._compact_du_shard(tmp_path, item)

    with np.load(reparsed, allow_pickle=False) as archive:
        for name, values in attendu.items():
            actual = archive[name]
            if np.issubdtype(values.dtype, np.inexact):
                assert np.array_equal(actual, values, equal_nan=True)
            else:
                assert np.array_equal(actual, values)


def test_memoire_basse_pendant_la_construction_rien_n_est_ecrit(tmp_path, capsys, monkeypatch):
    _faux_coffre(tmp_path, jours=45)

    def plein(*_a, **_k):
        raise MemoryError("0.4 Go libres < 1.0 Go")

    monkeypatch.setattr(T, "_garde_ram", plein)
    assert T.main(["--root", str(tmp_path), "--campagne", "--sans-ecarts-mesures"]) == 0
    assert "memoire insuffisante" in capsys.readouterr().out
    assert not (tmp_path / "runtime/data/registre_essais.jsonl").exists()



def test_le_banc_ne_tourne_qu_une_fois_par_24_h_dans_un_passage_complet(tmp_path):
    _faux_coffre(tmp_path, jours=60)
    assert T.banc_du(tmp_path) is True
    assert T.main(["--root", str(tmp_path), "--banc", "--mondes", "1", "--sans-ecarts-mesures"]) == 0
    journal = tmp_path / T.ETAT_DIR / "METHODES.ndjson"
    assert len(journal.read_text(encoding="utf-8").splitlines()) == 1 and T.banc_du(tmp_path) is False
    assert T.main(["--root", str(tmp_path), "--mondes", "1", "--sans-ecarts-mesures"]) == 0      # passage complet
    assert len(journal.read_text(encoding="utf-8").splitlines()) == 1                             # pas de 2e banc
    assert T.banc_du(tmp_path, maintenant=__import__("time").time() + 25 * 3600) is True



def test_le_chien_de_garde_coupe_si_la_memoire_manque_mais_jamais_pendant_une_ecriture(monkeypatch):
    import threading
    import time
    import types

    libre = {"go": 8.0}
    faux = types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(available=libre["go"] * 1024 ** 3))
    monkeypatch.setitem(sys.modules, "psutil", faux)
    assert T._memoire_basse(0.7) is None
    libre["go"] = 0.4
    assert abs(T._memoire_basse(0.7) - 0.4) < 1e-9
    sorties: list[int] = []
    fini = threading.Event()

    def sortir(code: int) -> None:
        sorties.append(code)
        fini.set()

    libre["go"] = 8.0
    fil = T.chien_de_garde(seuil_go=0.7, periode_s=0.01, sortir=sortir)
    time.sleep(0.1)
    assert sorties == [] and fil.is_alive()                       # assez de memoire : il ne fait rien
    with T._ECRITURE:                                             # une ecriture est en cours
        libre["go"] = 0.4
        time.sleep(0.15)
        assert sorties == []                                      # il attend la fin de l'ecriture
    assert fini.wait(2.0) and sorties == [0]                      # puis il coupe, code 0 (le labo continue)


def test_contexte_funding_du_coffre_est_lu_et_lie_au_cache(tmp_path):
    _faux_coffre(tmp_path, jours=45)
    index_path = tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    t0 = J0 * J + 2 * H
    contexte = {"coin": "BTC", "ts_ms": t0 - 1000, "received_at_ms": t0 - 500,
               "funding": 0.0002, "source": "metaAndAssetCtxs", "read_only": True, "real_execution": False}
    shard = _shard(tmp_path, "asset_ctx", "a__asset_ctx_tape.jsonl.gz", [contexte])
    index["shards"].append(shard)
    index_path.write_text(json.dumps(index), encoding="utf-8")
    config = D.DecouverteConfig()
    table, meta = T.construire_table(tmp_path, config=config, ecarts_mesures=False)
    lignes = table[(table["coin"] == "BTC") & (table["t0"] == t0)]
    assert len(lignes) and (lignes["funding"] != "inconnu").all()
    assert (lignes["funding_taux_contexte"] == 0.0002).all()
    assert meta["contextes_funding_utilisables"] and meta["contextes_funding_shards"] == 1
    # Une révision change le SHA et interdit de réutiliser la table précédente.
    shard2 = _shard(tmp_path, "asset_ctx", "a__asset_ctx_tape.jsonl.gz", [{**contexte, "funding": -0.0003}])
    index["shards"][-1] = shard2
    index_path.write_text(json.dumps(index), encoding="utf-8")
    revisee, nouvelle_meta = T.construire_table(tmp_path, config=config, ecarts_mesures=False)
    assert nouvelle_meta["cle"] != meta["cle"] and nouvelle_meta["cache"] == "CALCULE"
    assert (revisee.loc[(revisee["coin"] == "BTC") & (revisee["t0"] == t0), "funding_taux_contexte"] == -0.0003).all()
    # Une corruption empêche d'utiliser un sous-ensemble comme contexte complet.
    (tmp_path / shard2["shard"]).write_bytes(b"corrompu")
    degradee, meta_degradee = T.construire_table(tmp_path, config=config, ecarts_mesures=False)
    assert not meta_degradee["contextes_funding_utilisables"]
    assert (degradee["funding"] == "inconnu").all()


def test_lecture_contexte_funding_refuse_un_shard_illisible(tmp_path):
    chemin = tmp_path / "ctx.jsonl.gz"
    with gzip.open(chemin, "wt", encoding="utf-8") as handle:
        handle.write('{"coin":"BTC"}\n{invalide\n')
    with pytest.raises(ValueError, match="ligne 2"):
        list(T._lire_contextes_funding([{"path": str(chemin), "shard": "ctx"}]))


def test_reglements_funding_contradictoires_ne_depend_ent_pas_de_l_ordre():
    heure = J0 * J
    flux = [("BTC", heure - 5, 0.0001), ("BTC", heure + 5, 0.0001),
            ("BTC", heure + H, 0.0002), ("BTC", heure + H + 10, -0.0002),
            ("BTC", heure + 2 * H, 0.0), ("BTC", heure + 3 * H, float("nan")),
            ("BTC", heure + 3 * H, 0.001), ("BTC", 2**62, 0.2)]
    attendu = {("BTC", heure // H): 0.0001, ("BTC", heure // H + 2): 0.0}
    a, compteurs = T._reconcilier_funding(flux, {"BTC"}, heure // H, heure // H + 3)
    b, _ = T._reconcilier_funding(reversed(flux), {"BTC"}, heure // H, heure // H + 3)
    assert a == b == attendu
    assert compteurs["contradictions"] == 2 and compteurs["taux_invalides"] == 1


def test_contexte_funding_absent_ne_declenche_pas_de_telechargement(tmp_path, monkeypatch):
    from hl_observer.datasets import coffre_en_ligne

    _faux_coffre(tmp_path, jours=45)
    index_path = tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    shard = _shard(tmp_path, "asset_ctx", "a__asset_ctx_tape.jsonl.gz", [])
    index["shards"].append(shard)
    index_path.write_text(json.dumps(index), encoding="utf-8")
    (tmp_path / shard["shard"]).unlink()  # uniquement le shard de la fixture

    def interdit(*args, **kwargs):
        pytest.fail("un contexte absent ne doit pas être téléchargé automatiquement")

    monkeypatch.setattr(coffre_en_ligne, "lire_index", interdit)
    monkeypatch.setattr(coffre_en_ligne, "assurer_presents", interdit)
    table, meta = T.construire_table(tmp_path, config=D.DecouverteConfig(), ecarts_mesures=False)
    assert not meta["contextes_funding_selection_complete"]
    assert meta["exclusions_contextes_funding"] == 1
    assert (table["funding"] == "inconnu").all()


def test_contextes_funding_bornes_inconnues_et_fenetres():
    lots = [{"shard": "ancien", "ts_min_ms": 10, "ts_max_ms": 19},
            {"shard": "utile", "ts_min_ms": 80, "ts_max_ms": 100},
            {"shard": "futur", "ts_min_ms": 110, "ts_max_ms": 120},
            {"shard": "inconnu", "ts_min_ms": None, "ts_max_ms": None}]
    assert [s["shard"] for s in T._contextes_pertinents(lots, np.array([100, 110]), 30)] == ["utile", "inconnu"]
    assert T._contextes_pertinents(lots, np.array([], dtype=np.int64), 30) == []


def test_table_sans_decisions_reste_non_mesurable_sans_ecriture(tmp_path, monkeypatch):
    _faux_coffre(tmp_path, jours=45)
    monkeypatch.setattr(T, "decisions_des_sources", lambda *a, **k: (pd.DataFrame(), {"rejets": {"illisible": 7}}))

    def interdit(*a, **k):
        pytest.fail("les prix ne doivent pas être lus sans décision")

    monkeypatch.setattr(T, "bougies_1h", interdit)
    table, meta = T.construire_table(tmp_path, config=D.DecouverteConfig(), ecarts_mesures=False)
    assert table.empty and meta["rejets"] == {"illisible": 7}
    assert "aucune décision" in meta["raison"]
    assert not list((tmp_path / T.CACHE_DIR).glob("table_*.parquet"))


def test_table_sans_prix_ne_fabrique_pas_de_population(tmp_path, monkeypatch):
    _faux_coffre(tmp_path, jours=45)
    monkeypatch.setattr(D, "enrichir", lambda *a, **k: (pd.DataFrame(), {"coin_sans_prix": 2}))
    table, meta = T.construire_table(tmp_path, config=D.DecouverteConfig(), ecarts_mesures=False)
    assert table.empty and meta["rejets"]["coin_sans_prix"] == 2
    assert "prix" in meta["raison"]
    assert not list((tmp_path / T.CACHE_DIR).glob("table_*.parquet"))


def test_lecture_contexte_funding_affiche_sa_progression(tmp_path, capsys):
    shard = _shard(tmp_path, "asset_ctx", "a__asset_ctx_tape.jsonl.gz", [{"coin": "BTC"}])
    lignes = list(T._lire_contextes_funding([{"path": str(tmp_path / shard["shard"]), "shard": shard["shard"]}]))
    sortie = capsys.readouterr().out
    assert lignes == [{"coin": "BTC"}]
    assert "0/1" in sortie and "1/1" in sortie
