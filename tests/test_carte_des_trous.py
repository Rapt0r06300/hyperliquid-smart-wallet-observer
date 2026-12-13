"""Carte des trous du coffre, à la seconde (5/12/2026) — Florent : « il ne vérifie pas les données du coffre »,
« reproduire les données à la seconde », « aucun trou dans aucune donnée »."""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import carte_des_trous as C  # noqa: E402

T0 = 1_796_000_000           # secondes, multiple de 60 non requis


def test_les_intervalles_se_calculent_a_la_seconde() -> None:
    assert C.en_intervalles([5, 1, 2, 3, 3, 9]) == [[1, 3], [5, 5], [9, 9]]
    assert C.union([[[1, 3], [10, 12]], [[4, 5], [20, 20]]]) == [[1, 5], [10, 12], [20, 20]]
    assert C.trous([[0, 10], [72, 80], [90, 100]], seuil=60) == [[11, 71]], "61 s vides : un trou ; 9 s : non"
    assert C.trous([[0, 10], [70, 80]], seuil=60) == [], "59 s vides : pas encore un trou"
    assert C.longueur([[11, 71], [100, 100]]) == 62


def _fragment(dossier: Path, nom: str, lignes: list[dict | str]) -> Path:
    chemin = dossier / nom
    chemin.parent.mkdir(parents=True, exist_ok=True)
    texte = "\n".join(x if isinstance(x, str) else json.dumps(x) for x in lignes) + "\n"
    chemin.write_bytes(gzip.compress(texte.encode("utf-8")))
    return chemin


def _bbo(s: float, coin: str = "BTC") -> dict:
    return {"coin": coin, "recv_wall_ts_ms": int(s * 1000), "bid_px": 1.0, "ask_px": 1.1}


def _coffre(racine: Path, fragments: dict[str, tuple[str, list]]) -> None:
    shards = []
    for nom, (famille, lignes) in fragments.items():
        chemin = _fragment(racine / "runtime/coffre_certifie/local/shards" / famille, nom, lignes)
        shards.append({"shard": chemin.relative_to(racine).as_posix(), "famille": famille})
    (racine / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")


def test_un_fragment_est_lu_ligne_a_ligne_avec_l_horloge_du_certificateur(tmp_path: Path) -> None:
    chemin = _fragment(tmp_path, "f.jsonl.gz", [_bbo(T0), _bbo(T0 + 0.4), _bbo(T0 + 1, "ETH"), "pas du json",
                                               {"coin": "BTC"}, _bbo(T0 + 200)])
    r = C.analyser_fragment((str(chemin), "bbo"))
    assert r["lignes"] == 6 and r["illisibles"] == 1 and r["sans_horodatage"] == 1
    assert r["secondes"] == [[T0, T0 + 1], [T0 + 200, T0 + 200]], "deux lignes dans la même seconde = une seconde"
    assert r["coins"]["ETH"] == [[(T0 + 1) // 60, (T0 + 1) // 60]]


def test_la_carte_voit_un_trou_au_milieu_que_les_bornes_cachent(tmp_path: Path) -> None:
    """Le défaut d'avant : premier et dernier présents, trou au milieu invisible."""
    _coffre(tmp_path, {
        "a.jsonl.gz": ("bbo", [_bbo(T0 + k) for k in range(0, 100)]),
        "b.jsonl.gz": ("bbo", [_bbo(T0 + k) for k in range(400, 500)] + [_bbo(T0 + k, "ETH") for k in range(0, 500)]),
        "c.jsonl.gz": ("fills_forward", [{"coin": "BTC", "ts_ms": (T0 + 7) * 1000}, {"coin": "BTC", "ts_ms": (T0 + 9000) * 1000}]),
    })
    carte = C.construire(tmp_path, journal=lambda _t: None)
    bbo = carte["familles"]["bbo"]
    assert bbo["trous_s"] == [], "ETH comble la famille entière : aucune seconde sans donnée"
    assert bbo["trous_coins_min"]["BTC"], "mais BTC, lui, a un trou de 300 s"
    assert carte["familles"]["fills_forward"]["nature"] == "EVENEMENTS"
    assert carte["familles"]["fills_forward"]["trous_s"] == [], "un silence d'événements n'est pas un trou"


def test_un_trou_de_famille_est_donne_a_la_seconde_pres(tmp_path: Path) -> None:
    _coffre(tmp_path, {"a.jsonl.gz": ("book_l2", [{"coin": "BTC", "exchange_ts_ms": (T0 + k) * 1000}
                                                  for k in [*range(0, 30), *range(95, 120)]])})
    carte = C.construire(tmp_path, journal=lambda _t: None)
    assert carte["familles"]["book_l2"]["trous_s"] == [[T0 + 30, T0 + 94]], "65 secondes vides, bornes exactes"
    assert carte["familles"]["book_l2"]["secondes_en_trou"] == 65


def test_un_fragment_deja_lu_n_est_pas_relu(tmp_path: Path, monkeypatch) -> None:
    _coffre(tmp_path, {"a.jsonl.gz": ("bbo", [_bbo(T0 + k) for k in range(10)])})
    premiere = C.construire(tmp_path, journal=lambda _t: None)
    lus = []
    vrai = C.analyser_fragment
    monkeypatch.setattr(C, "analyser_fragment", lambda arg: lus.append(arg) or vrai(arg))
    seconde = C.construire(tmp_path, journal=lambda _t: None)
    assert lus == [], "fragment scellé inchangé : repris du cache"
    assert seconde["familles"] == premiere["familles"]
    chemin = tmp_path / json.loads((tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text())["shards"][0]["shard"]
    chemin.write_bytes(gzip.compress((json.dumps(_bbo(T0)) + "\n").encode()))
    C.construire(tmp_path, journal=lambda _t: None)
    assert len(lus) == 1, "fragment changé (taille/date) : relu"


def test_lire_en_parallele_donne_la_meme_carte(tmp_path: Path, monkeypatch) -> None:
    import scellement_parallele as SP

    from hl_observer.ops import budget_cpu_certificateur as BC

    monkeypatch.setattr(BC, "borner_ce_processus", lambda: {"simule": True})   # jamais sur le processus de pytest
    _coffre(tmp_path / "un", {f"{k}.jsonl.gz": ("bbo", [_bbo(T0 + 1000 * k + j) for j in range(50)]) for k in range(6)})
    _coffre(tmp_path / "deux", {f"{k}.jsonl.gz": ("bbo", [_bbo(T0 + 1000 * k + j) for j in range(50)]) for k in range(6)})
    un = C.construire(tmp_path / "un", travailleurs=0, journal=lambda _t: None)
    deux = C.construire(tmp_path / "deux", travailleurs=2, journal=lambda _t: None)
    assert SP is not None
    assert un["familles"] == deux["familles"]
    assert len(un["familles"]["bbo"]["trous_s"]) == 5


def test_une_serie_a_pas_fixe_est_verifiee_pas_par_pas(tmp_path: Path) -> None:
    h = 3_600_000
    base = (T0 * 1000 // h) * h
    _coffre(tmp_path, {
        "f.jsonl.gz": ("funding_history", [{"coin": "BTC", "ts_ms": base + k * h + 15, "interval": "1h"}
                                           for k in (0, 1, 2, 4, 5)]),
        "c.jsonl.gz": ("candle", [{"coin": "ETH", "open_ts_ms": base + k * 300_000, "interval": "5m"} for k in range(6)]
                       + [{"coin": "ETH", "open_ts_ms": base + k * h, "interval": "1h"} for k in (0, 3)]),
    })
    carte = C.construire(tmp_path, journal=lambda _t: None)
    f = carte["familles"]["funding_history"]
    assert f["nature"] == "PAS_FIXE" and f["pas_manquants"] == 1, "l'heure 3 manque, à 15 ms près dans l'heure"
    assert f["trous_coins_min"] == {"BTC|1h": [[base // h + 3, base // h + 3]]}
    c = carte["familles"]["candle"]
    assert c["trous_coins_min"] == {"ETH|1h": [[base // h + 1, base // h + 2]]}, "ETH 5m complète ; ETH 1h : 2 pas"
    assert c["pas_manquants"] == 2


def test_une_carte_partielle_le_dit_et_reprend_au_passage_suivant(tmp_path: Path) -> None:
    _coffre(tmp_path, {f"{k}.jsonl.gz": ("bbo", [_bbo(T0 + 1000 * k + j) for j in range(5)]) for k in range(4)})
    partielle = C.construire(tmp_path, journal=lambda _t: None, budget_s=0.0)
    assert partielle["familles_incompletes"] == ["bbo"], "rien lu : la famille est dite incomplète"
    complete = C.construire(tmp_path, journal=lambda _t: None)
    assert complete["familles_incompletes"] == [] and complete["familles"]["bbo"]["fragments"] == 4


def test_la_cle_du_cache_ne_depend_pas_de_l_ecriture_de_la_racine(tmp_path: Path) -> None:
    """Le Certificateur passe la racine avec un « . » final : le même fragment doit garder la même clé."""
    _coffre(tmp_path, {"a.jsonl.gz": ("bbo", [_bbo(T0)])})
    chemin = next((tmp_path / "runtime/coffre_certifie/local/shards/bbo").iterdir())
    detour = tmp_path / "." / "runtime" / "coffre_certifie" / "local" / "shards" / "bbo" / chemin.name
    assert C._cle(detour, "bbo") == C._cle(chemin, "bbo")


def test_le_cache_de_la_carte_est_declare_au_certificateur_comme_fichier_de_travail() -> None:
    """5/12 : le scelleur l'a signalé « INCONNU — flux à apprendre » (446 Mo). Ce n'est pas une donnée de marché."""
    from hl_observer.datasets import couverture_donnees as CD
    from hl_observer.datasets.coffre_registre_fichiers import FICHIERS_NON_CERTIFIES

    nom = C.CACHE.name
    assert nom in FICHIERS_NON_CERTIFIES and FICHIERS_NON_CERTIFIES[nom][0] == "DIAGNOSTIC"
    assert any(f.fichier == nom for f in CD.FLUX), "la couverture du projet doit le connaître aussi"


def test_fragment_absent_ou_illisible_ne_devient_pas_une_carte_complete(tmp_path: Path, monkeypatch) -> None:
    _coffre(tmp_path, {
        "absent.jsonl.gz": ("micro_l2", [_bbo(T0)]),
        "illisible.jsonl.gz": ("book_l2", [_bbo(T0)]),
        "intact.jsonl.gz": ("bbo", [_bbo(T0)]),
    })
    base = tmp_path / "runtime/coffre_certifie/local/shards"
    (base / "micro_l2/absent.jsonl.gz").unlink()
    (base / "book_l2/illisible.jsonl.gz").write_bytes(b"corrompu")

    def analyser(argument):
        chemin, famille = argument
        if Path(chemin).name == "illisible.jsonl.gz":
            raise EOFError("simulation de fichier tronqué")
        return {"famille": famille, "lignes": 1, "sans_horodatage": 0, "illisibles": 0,
                "secondes": [[T0, T0]], "coins": {"BTC": [[T0 // 60, T0 // 60]]}}

    monkeypatch.setattr(C, "analyser_fragment", analyser)
    carte = C.construire(tmp_path, journal=lambda _msg: None)
    assert carte["familles_incompletes"] == ["book_l2", "micro_l2"]
    assert carte["fragments_absents_par_famille"] == {"micro_l2": 1}
    assert carte["fragments_illisibles_par_famille"] == {"book_l2": 1}
    assert carte["familles"]["bbo"]["fragments"] == 1


def test_progression_inventaire_distingue_cache_lectures_et_fusion(tmp_path):
    _coffre(tmp_path, {
        'a.jsonl.gz': ('bbo', [_bbo(T0)]),
        'b.jsonl.gz': ('bbo', [_bbo(T0 + 1)]),
    })
    events = []
    baseline = C.construire(tmp_path, journal=lambda _: None, cache=tmp_path/'temoin.jsonl')
    result = C.construire(tmp_path, journal=lambda _: None, progression_callback=events.append)
    assert {k:v for k,v in result.items() if k != "genere_ms"} == {k:v for k,v in baseline.items() if k != "genere_ms"}
    assert any(e['stage'] == 'CARTE_LECTURE' and e['fragments_total'] == 2 for e in events)
    assert events[-1]['stage'] == 'CARTE_TERMINEE'
    assert events[-1]['fragments_lus'] == 2
    cached = []
    sortie_cache = C.construire(tmp_path, journal=lambda _: None, progression_callback=cached.append)
    assert {k:v for k,v in sortie_cache.items() if k != "genere_ms"} == {k:v for k,v in baseline.items() if k != "genere_ms"}
    assert cached[-1]['fragments_cache'] == 2
    assert cached[-1]['fragments_lus'] == 0


def test_attente_du_premier_fragment_affiche_les_autres_analyses(tmp_path, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor

    import scellement_parallele as sp
    _coffre(tmp_path, {'a.gz': ('bbo', [_bbo(T0)]), 'b.gz': ('bbo', [_bbo(T0 + 1)])})

    original = C.analyser_fragment

    def analyser(argument):
        if Path(argument[0]).name == 'a.gz':
            time.sleep(0.15)
        return original(argument)

    monkeypatch.setattr(C, 'analyser_fragment', analyser)
    monkeypatch.setattr(sp, 'ouvrir', lambda _: ThreadPoolExecutor(max_workers=2))
    events, console = [], []
    C.construire(tmp_path, travailleurs=2, journal=console.append, progression_callback=events.append)
    assert any(e['stage'] == 'CARTE_LECTURE' and e['fragments_lus'] == 1
               and e['fragments_en_cours'] == 1 for e in events)
    assert events[-1]['fragments_lus'] == 2
    assert any('2 lus' in ligne for ligne in console)


def test_l_historique_profond_rendu_par_la_source_compte_et_ne_rend_pas_la_famille_incomplete(tmp_path: Path) -> None:
    # 13/12/2026 — mesuré sur le vrai coffre : 52 049 bougies et 78 919 funding de 2020-2023, rendus par la source
    # quand le rattrapage creuse, étaient comptés « sans horodatage » (plancher 2024) ; candle et funding_history
    # étaient dites INCOMPLÈTES à chaque passage, donc aucun trou de ces familles n'était jamais rebouché.
    j, h = 86_400_000, 3_600_000
    bougie_2021 = 1_618_704_000_000          # 18/04/2021 : vraie bougie 1d d'ETC rendue par candleSnapshot
    funding_2023 = 1_699_722_000_069         # 11/11/2023 : vrai funding horaire de TRB rendu par fundingHistory
    _coffre(tmp_path, {
        "c.jsonl.gz": ("candle", [{"coin": "ETC", "t_ms": bougie_2021 + k * j, "open_ts_ms": bougie_2021 + k * j,
                                   "interval": "1d"} for k in (0, 1, 3)]),
        "f.jsonl.gz": ("funding_history", [{"coin": "TRB", "ts_ms": funding_2023 + k * h, "interval": "1h"}
                                           for k in range(3)]),
        "b.jsonl.gz": ("bbo", [_bbo(T0), _bbo(bougie_2021 / 1000)]),
    })
    carte = C.construire(tmp_path, journal=lambda _t: None)
    assert "candle" not in carte["familles_incompletes"] and "funding_history" not in carte["familles_incompletes"]
    assert carte["familles"]["candle"]["trous_coins_min"] == {"ETC|1d": [[bougie_2021 // j + 2, bougie_2021 // j + 2]]}, \
        "le jour manquant de 2021 est un vrai trou, que la source peut rendre"
    assert carte["familles"]["funding_history"]["pas_manquants"] == 0
    assert carte["familles_incompletes"] == ["bbo"], "nos propres rubans de 2021 n'existent pas : la ligne reste suspecte"


def test_le_cache_d_avant_le_plancher_historique_est_relu_pour_ces_familles_seulement(tmp_path: Path) -> None:
    chemin = _fragment(tmp_path, "x.jsonl.gz", [_bbo(T0)])
    assert json.loads(C._cle(chemin, "bbo"))[0] == C.CACHE_EPOQUE, "les autres familles gardent leur cache (relire coûte des heures)"
    for famille in ("candle", "candle_comptant", "funding_history", "fills_backfill", "vault_ledger"):
        assert json.loads(C._cle(chemin, famille))[0] != C.CACHE_EPOQUE, f"{famille} : ancien résultat (2024+) à relire"
