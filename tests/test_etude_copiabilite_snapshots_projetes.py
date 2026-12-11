"""Chargeur BORNÉ des instantanés de portefeuille (9/12/2026, chantier n° 354 : la réplication lente prenait 9-12 Go).

Un instantané porte une vingtaine de champs, chaque position cinq ; la fusion des portefeuilles n'en lit que cinq et deux.
Le chargeur projeté ne garde que ceux-là. Verrouille : sortie IDENTIQUE (portefeuilles, instantanés complets ET rejets),
cas limites compris, et les deux études de portefeuilles le branchent."""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import etude_copiabilite as E  # noqa: E402

V = "0xabc"


# un vrai petit panneau : les études en tirent la fenêtre utile du funding (9/12/2026)
_PANNEAU = E.cop.PricePanel(ts=E.np.array([1_795_000_000_000], dtype=E.np.int64), px=E.np.ones((1, 1)),
                            coins=("BTC",), provenance="test", stale_ms=120_000)


def _ligne(ts, positions, **extra):
    return {"vault": V, "ts_ms": ts, "nav_usd": 1000.0, "positions": positions, "schema_version": 3, "tier": "LOCAL",
            "levier": 2.1, "expo_brute_usd": 900.0, "pnl_latent_usd": 4.0, "read_only": True, **extra}


def _pos(coin, szi, **extra):
    return {"coin": coin, "szi": szi, "entryPx": 10.0, "uPnl": 1.5, "levier": 3, **extra}


def _lot(tmp_path: Path) -> list[dict]:
    lignes = [
        _ligne(1_000_000, [_pos("BTC", 0.1), _pos("ETH", -2.0)]),
        _ligne(1_060_000, [_pos("BTC", 0.2)]),
        _ligne(1_060_000, [_pos("BTC", 9.9)]),                               # même instant : le premier gagne
        _ligne(1_090_000, [_pos("xyz:TSLA", 3.0)], dex="xyz"),                # dex HIP-3 qui entre dans le suivi
        _ligne(1_120_000, [_pos("BTC", 0.3)]),
        _ligne(1_150_000, [{"coin": "BTC", "entryPx": 1.0}]),                 # sans taille : illisible
        _ligne(1_160_000, [["BTC", 1.0]]),                                    # position qui n'est pas un objet
        _ligne(1_170_000, [_pos("", 1.0)]),                                   # coin vide
        _ligne(1_180_000, None),                                              # positions absentes
        {k: v for k, v in _ligne(1_190_000, [_pos("BTC", 0.4)]).items() if k != "positions"},
        {k: v for k, v in _ligne(1_200_000, [_pos("BTC", 0.5)]).items() if k != "nav_usd"},
        _ligne(1_210_000, [_pos("BTC", 0.6)], nav_usd=True),                  # valeur booléenne : inconnue
        _ligne(1_220_000, [_pos("SOL", 5.0)], vault="0xDEF"),                 # autre compte
        _ligne(1_230_000, [_pos("BTC", "0.7")]),                              # taille en texte (lisible par float)
    ]
    chemin = tmp_path / "snapshot.jsonl"
    chemin.write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    return [{"path": str(chemin)}]


def test_le_chargeur_projete_rend_exactement_les_memes_portefeuilles(tmp_path: Path) -> None:
    lots = _lot(tmp_path)
    assert E.replication.portefeuilles_depuis_instantanes(E.load_snapshots(lots)) == \
        E.replication.portefeuilles_depuis_instantanes(E.load_snapshots_portefeuille(lots))
    assert E.replication.instantanes_complets(E.load_snapshots(lots)) == \
        E.replication.instantanes_complets(E.load_snapshots_portefeuille(lots))
    complets, rejets = E.replication.instantanes_complets(E.load_snapshots_portefeuille(lots))
    assert complets and rejets, "le lot d'essai produit des portefeuilles ET des rejets"


def test_le_chargeur_projete_ne_garde_que_les_champs_lus(tmp_path: Path) -> None:
    lignes = list(E.load_snapshots_portefeuille(_lot(tmp_path)))
    assert all(set(x) <= set(E.CHAMPS_PORTEFEUILLE) for x in lignes)
    assert {cle for x in lignes for p in (x.get("positions") or []) if isinstance(p, dict) for cle in p} == {"coin", "szi"}


def test_les_deux_etudes_de_portefeuilles_chargent_projete() -> None:
    # 10/12/2026 : les études de réplication lisent leurs entrées par ``_entrees_de_replication`` (partagée avec l'étude
    # « garde x1 ») ; c'est elle qui doit brancher le chargeur projeté, et chaque étude doit passer par elle.
    for etude in (E.run_positions, E._entrees_de_replication):
        assert 'load_snapshots_portefeuille(shards["snapshot"])' in inspect.getsource(etude)
    for etude in (E.run_replication_paper, E.run_replication_garde_x1):
        assert "_entrees_de_replication(" in inspect.getsource(etude)


def test_les_instantanes_fusionnes_sont_rendus_avant_de_charger_les_prix(monkeypatch) -> None:
    """9/12/2026 : une fois les changements de position extraits, la liste des instantanés ne sert plus ; la garder pendant
    le chargement des prix, des écarts et du funding additionnait les deux plus gros blocs de mémoire de l'étude."""
    import weakref

    import pandas as pd

    class Liste(list):                          # une list ordinaire n'accepte pas de référence faible
        pass

    tenue: list[weakref.ref] = []
    vue_au_chargement_des_prix: list[bool] = []

    def fusion(_flux):
        complets = Liste([{"vault": V, "ts_ms": 1, "nav_usd": 1.0, "perimetre_change": False, "positions": []}])
        tenue.append(weakref.ref(complets))
        return complets, {}

    def prix(*_a, **_k):
        vue_au_chargement_des_prix.append(tenue[0]() is not None)
        return None, None, {"status": "ARRET_DU_TEST"}

    monkeypatch.setattr(E, "select_shards", lambda *_a, **_k: ({"snapshot": [{"path": "x"}], "book_l2": []}, []))
    monkeypatch.setattr(E, "experiment_identity", lambda *_a, **_k: {})
    # 10/12/2026 : calcul compte par compte -> la fusion n'est appelée que s'il existe un compte : un instantané suffit
    monkeypatch.setattr(E, "load_snapshots_portefeuille", lambda _lots: iter([{"vault": V, "ts_ms": 1, "positions": []}]))
    monkeypatch.setattr(E.replication, "instantanes_complets", fusion)
    monkeypatch.setattr(E.cop, "position_events_from_snapshots", lambda _c: (pd.DataFrame(), {}, {}))
    monkeypatch.setattr(E, "_panneau_de_prix", prix)
    assert E.run_positions(Path("."), price="mids", write=False) == {"status": "ARRET_DU_TEST"}
    assert vue_au_chargement_des_prix == [False]


def test_les_etudes_de_portefeuilles_ne_sont_jamais_muettes_pendant_la_lecture(monkeypatch, capsys) -> None:
    """9/12/2026 (« aucun écran ne doit bug ») : la lecture des instantanés du coffre dure plusieurs minutes ; sans une ligne
    avant et après, la fenêtre semblait figée."""
    lots = {"snapshot": [{"path": "a"}, {"path": "b"}, {"path": "c"}], "book_l2": []}
    monkeypatch.setattr(E, "select_shards", lambda *_a, **_k: (lots, []))
    monkeypatch.setattr(E, "experiment_identity", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "inclure_sources_dans_identite", lambda identite, _sources: identite)
    monkeypatch.setattr(E, "load_snapshots_portefeuille", lambda _lots: iter(()))
    monkeypatch.setattr(E.replication, "portefeuilles_depuis_instantanes", lambda _f: ({"0xa": [], "0xb": []}, {}))
    monkeypatch.setattr(E.replication, "instantanes_complets", lambda _f: ([], {}))
    monkeypatch.setattr(E.cop, "position_events_from_snapshots", lambda _c: (E.pd.DataFrame(), {}, {}))
    monkeypatch.setattr(E, "_panneau_de_prix", lambda *_a, **_k: (None, None, {"status": "ARRET_DU_TEST"}))
    assert E.run_positions(Path("."), price="mids", write=False) == {"status": "ARRET_DU_TEST"}
    sortie = capsys.readouterr().out
    assert "lecture de 3 lots d'instantanés" in sortie and "0 instantanés complets" in sortie and "prix" in sortie
    # la réplication lit les portefeuilles APRÈS les prix, écarts et funding (test suivant) : ses lignes le disent
    monkeypatch.setattr(E, "_panneau_de_prix", lambda *_a, **_k: (_PANNEAU, "tier", None))
    monkeypatch.setattr(E, "load_half_spreads", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "load_funding", lambda *_a, **_k: [])
    monkeypatch.setattr(E.cop, "build_funding_rates", lambda *_a, **_k: {})
    monkeypatch.setattr(E.replication, "synthese_replication", lambda *_a, **_k: (_ for _ in ()).throw(_Arret()))
    with pytest.raises(_Arret):
        E.run_replication_paper(Path("."), price="mids", write=False)
    sortie = capsys.readouterr().out
    assert "prix, écarts et funding chargés ; lecture de 3 lots d'instantanés" in sortie
    assert "2 comptes lus ; réplication leader par leader" in sortie


class _Arret(Exception):
    pass


def test_la_replication_lit_les_portefeuilles_apres_les_prix_les_ecarts_et_le_funding(monkeypatch) -> None:
    """9/12/2026, 21:38 : la garde mémoire a coupé la réplication à 10,1 Go. Les portefeuilles (~5,5 Go) restaient en
    mémoire pendant la lecture du funding (jusqu'à 2,4 Go par processus). Prix, écarts et funding n'en dépendent pas :
    ils passent avant, et un refus des prix rend la main sans lire un seul portefeuille."""
    ordre: list[str] = []
    monkeypatch.setattr(E, "select_shards", lambda *_a, **_k: ({"snapshot": [{"path": "a"}], "book_l2": []}, []))
    monkeypatch.setattr(E, "experiment_identity", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "inclure_sources_dans_identite", lambda identite, _sources: identite)
    monkeypatch.setattr(E, "_panneau_de_prix", lambda *_a, **_k: ordre.append("prix") or (_PANNEAU, "tier", None))
    monkeypatch.setattr(E, "load_half_spreads", lambda *_a, **_k: ordre.append("ecarts") or {})
    monkeypatch.setattr(E, "load_funding", lambda *_a, **_k: ordre.append("funding") or [])
    monkeypatch.setattr(E.cop, "build_funding_rates", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "load_snapshots_portefeuille", lambda _lots: ordre.append("portefeuilles") or iter(()))
    monkeypatch.setattr(E.replication, "portefeuilles_depuis_instantanes", lambda _f: ({}, {}))
    monkeypatch.setattr(E.replication, "synthese_replication", lambda *_a, **_k: (_ for _ in ()).throw(_Arret()))
    with pytest.raises(_Arret):
        E.run_replication_paper(Path("."), price="mids", write=False)
    assert ordre == ["prix", "ecarts", "funding", "portefeuilles"]
    ordre.clear()
    monkeypatch.setattr(E, "_panneau_de_prix", lambda *_a, **_k: ordre.append("prix") or (None, None, {"status": "REFUS"}))
    assert E.run_replication_paper(Path("."), price="mids", write=False) == {"status": "REFUS"}
    assert ordre == ["prix"]


def test_une_synthese_non_mesurable_ne_lance_ni_capacite_ni_placebos(monkeypatch, capsys) -> None:
    """10/12/2026 : sans précision de taille certifiée, aucun ordre n'est simulé. La capacité (20 min de lecture du
    coffre) et les placebos (6 × 178 répliques) tournaient quand même ; les placebos rendaient même un second verdict
    sur les 2 leaders qui n'avaient rien à copier. Une synthèse NON MESURABLE s'arrête là et le dit."""
    panneau = E.cop.PricePanel(ts=E.np.array([1_795_000_000_000, 1_795_000_060_000], dtype=E.np.int64),
                               px=E.np.ones((2, 1)), coins=("BTC",), provenance="test", stale_ms=120_000)
    monkeypatch.setattr(E, "select_shards", lambda *_a, **_k: ({"snapshot": [{"path": "a"}], "book_l2": []}, []))
    monkeypatch.setattr(E, "experiment_identity", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "inclure_sources_dans_identite", lambda identite, _sources: identite)
    monkeypatch.setattr(E, "_panneau_de_prix", lambda *_a, **_k: (panneau, "tier", None))
    monkeypatch.setattr(E, "load_half_spreads", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "load_funding", lambda *_a, **_k: [])
    monkeypatch.setattr(E.cop, "build_funding_rates", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "load_snapshots_portefeuille", lambda _lots: iter(()))
    monkeypatch.setattr(E.replication, "portefeuilles_depuis_instantanes",
                        lambda _f: ({"0xa": [(0, 1.0, {})] * 60, "0xb": [(0, 1.0, {})] * 60}, {}))
    full = {"status": "UNMEASURABLE_ORDER_SIZE", "complete_days": 0, "net_usd_per_day": None}
    monkeypatch.setattr(E.replication, "decomposer_les_pertes",
                        lambda *_a, **_k: {"full": dict(full), "cost_usd_per_day": {}, "net_usd_per_day": {}})

    def interdit(*_a, **_k):
        raise AssertionError("étape lancée sur une synthèse non mesurable")

    monkeypatch.setattr(E, "capacite_de_la_fenetre", interdit)
    monkeypatch.setattr(E, "borne_du_hasard_replication", interdit)
    resultat = E.run_replication_paper(Path("."), price="mids", write=False)
    assert resultat["report"]["summary"]["status"] == "UNMEASURABLE"
    assert resultat["report"]["verdicts"][0]["status"] == "UNMEASURABLE"
    sortie = capsys.readouterr().out
    assert "capacité et placebos sautés" in sortie and "szDecimals" in sortie
