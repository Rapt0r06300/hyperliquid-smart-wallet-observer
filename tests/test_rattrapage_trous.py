"""Reboucher les trous du coffre avec la vraie source, à la seconde (5/12/2026) — Florent : « reproduire les données
à la seconde », « aucun trou dans aucune donnée »."""
from __future__ import annotations

import gzip
import json
import sys
import time
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import rattrapage_trous as R  # noqa: E402

H = 3_600_000
BASE_H = 499_000                     # heure n° (≈ 2026-12)
NOW = (BASE_H + 100) * H


def _carte() -> dict:
    return {"familles": {
        "funding_history": {"nature": "PAS_FIXE", "trous_coins_min": {"BTC|1h": [[BASE_H + 3, BASE_H + 4]]}},
        "candle": {"nature": "PAS_FIXE", "trous_coins_min": {"ETH|5m": [[BASE_H * 12 + 1, BASE_H * 12 + 1]],
                                                             "ETH|1m": [[5, 6]]}},
        "trades_marche": {"nature": "CONTINUE", "trous_coins_min": {"SOL": [[BASE_H * 60 + 10, BASE_H * 60 + 12]]}},
        "bbo": {"nature": "CONTINUE", "trous_coins_min": {"BTC": [[1, 9]]}},
    }}


def test_le_plan_donne_la_fenetre_exacte_de_chaque_trou_et_rien_pour_les_familles_sans_source() -> None:
    taches = R.plan(_carte())
    assert [t["famille"] for t in taches] == ["candle", "funding_history", "trades_marche"], \
        "les prix d'abord, le funding ensuite (il se lit contre un prix) ; bbo et 1m n'ont pas de tâche ici"
    c, f, t = taches
    assert (f["coin"], f["debut_ms"], f["fin_ms"]) == ("BTC", (BASE_H + 3) * H, (BASE_H + 5) * H - 1)
    assert (c["coin"], c["intervalle"], c["debut_ms"], c["fin_ms"]) == ("ETH", "5m", (BASE_H * 12 + 1) * 300_000,
                                                                        (BASE_H * 12 + 2) * 300_000 - 1)
    assert (t["coin"], t["debut_ms"], t["fin_ms"]) == ("SOL", (BASE_H * 60 + 10) * 60_000, (BASE_H * 60 + 13) * 60_000 - 1)
    assert R.REGISTRE["bbo"]["etat"] == "TELECHARGEE_EXTERNE", "carnets externes des heures coupées"
    assert R.REGISTRE["venue_book"]["etat"] == "SANS_SOURCE_GRATUITE", "dit tel quel, jamais caché"


def test_le_funding_rebouche_ne_garde_que_la_fenetre_du_trou(tmp_path: Path) -> None:
    t = R.plan(_carte())[1]
    demandes = []

    def tirer(coin, a, b):
        demandes.append((coin, a, b))
        return [{"coin": coin, "ts_ms": (BASE_H + k) * H + 7, "funding": 1e-5, "interval": "1h",
                 "source": "REST_FUNDING_HISTORY"} for k in (2, 3, 4, 5)], False, None

    assert R.reboucher_funding(t, tmp_path, tirer=tirer, now_ms=NOW) == ("COMBLE", 2)
    assert demandes == [("BTC", t["debut_ms"], t["fin_ms"])], "la fenêtre EXACTE du trou est demandée"
    lignes = [json.loads(x) for x in (tmp_path / R.SORTIE_FUNDING).read_text(encoding="utf-8").splitlines()]
    assert [x["ts_ms"] for x in lignes] == [(BASE_H + 3) * H + 7, (BASE_H + 4) * H + 7]
    assert all(x["rattrapage_trou"] and x["recv_ms"] == NOW for x in lignes)
    assert R.reboucher_funding(t, tmp_path, tirer=lambda *_: ([], False, None), now_ms=NOW) == ("PARTIEL_SOURCE", 0)
    assert R.reboucher_funding(t, tmp_path, tirer=lambda *_: ([], False, "LIMITE_DEBIT"), now_ms=NOW) == ("ECHEC", 0)


def test_funding_ne_solde_pas_une_fenetre_si_un_pas_sur_trois_manque(tmp_path: Path) -> None:
    pas = H
    t = {"famille": "funding_history", "coin": "BTC", "intervalle": "1h",
         "debut_ms": 10 * pas, "fin_ms": 13 * pas - 1}
    appels = []

    def partiel(coin, a, b):
        appels.append((coin, a, b))
        return [{"coin": coin, "ts_ms": 10 * pas + 7, "funding": 0.0001}], False, None

    assert R.reboucher_funding(t, tmp_path, tirer=partiel, now_ms=NOW) == ("PARTIEL_SOURCE", 0)
    assert appels == [("BTC", 10 * pas, 13 * pas - 1)]
    assert "PAS_ATTENDUS_ABSENTS=2" in t["_diagnostic_rattrapage"]
    assert not (tmp_path / R.SORTIE_FUNDING).exists(), "aucun sous-ensemble ne doit être publié comme complet"

    def complet(coin, a, b):
        return ([{"coin": coin, "ts_ms": h * pas + 7, "funding": 0.0001}
                 for h in range(10, 13)], False, None)

    assert R.reboucher_funding(t, tmp_path / "complete", tirer=complet, now_ms=NOW) == ("COMBLE", 3)


def test_candles_coupe_le_prefixe_hors_retention_et_garde_la_frontiere(tmp_path: Path) -> None:
    pas = H
    now = 6000 * pas + 123
    plus_ancien = 1000 * pas
    demandes = []

    def tirer(coin, intervalle, a, b, *, now_ms):
        demandes.append((coin, intervalle, a, b))
        return ([{"coin": coin, "interval": intervalle, "t_ms": ts, "c": "1"}
                 for ts in (plus_ancien, plus_ancien + pas)], False, None)

    t = {"famille": "candle", "coin": "BTC", "intervalle": "1h",
         "debut_ms": plus_ancien - pas, "fin_ms": plus_ancien + 2 * pas - 1}
    assert R.reboucher_bougies(t, tmp_path, tirer=tirer, now_ms=now) == ("HORS_PORTEE_PARTIELLE", 2)
    assert demandes == [("BTC", "1h", plus_ancien, plus_ancien + pas)]
    assert t["_diagnostic_rattrapage"] == "PREFIXE_HORS_PORTEE=1"
    lignes = [json.loads(x) for x in (tmp_path / R.SORTIES_BOUGIES["1h"]).read_text(encoding="utf-8").splitlines()]
    assert [x["t_ms"] for x in lignes] == [plus_ancien, plus_ancien + pas]

    for fonction, dossier in ((R.reboucher_bougies, tmp_path / "exact"),
                              (R.reboucher_bougies_comptant, tmp_path / "spot")):
        demande = []

        def exact(coin, intervalle, a, b, *, now_ms, demande=demande):
            demande.append((a, b))
            return ([{"coin": coin, "interval": intervalle, "t_ms": ts, "c": "1"}
                     for ts in (plus_ancien, plus_ancien + pas)], False, None)

        exacte = {"famille": "candle_comptant" if fonction is R.reboucher_bougies_comptant else "candle",
                  "coin": "BTC", "intervalle": "1h", "debut_ms": plus_ancien,
                  "fin_ms": plus_ancien + 2 * pas - 1}
        if fonction is R.reboucher_bougies_comptant:
            resultat = fonction(exacte, dossier, tirer=exact, paires={"BTC": "BTC/USDC"}, now_ms=now)
        else:
            resultat = fonction(exacte, dossier, tirer=exact, now_ms=now)
        assert resultat == ("COMBLE", 2)
        assert demande == [(plus_ancien, plus_ancien + pas)]


def test_une_bougie_trop_ancienne_pour_l_api_est_dite_hors_portee(tmp_path: Path) -> None:
    t = R.plan(_carte())[0]
    assert R.reboucher_bougies(t, tmp_path, tirer=lambda *a, **k: ([], False, None),
                               now_ms=t["debut_ms"] + 6000 * 300_000) == ("HORS_PORTEE", 0)
    ok = R.reboucher_bougies(t, tmp_path, now_ms=NOW, tirer=lambda c, i, a, b, now_ms: (
        [{"coin": c, "t_ms": a, "interval": i, "open_ts_ms": a, "source": "REST_BACKFILL_5M"}], False, None))
    assert ok == ("COMBLE", 1)
    assert (tmp_path / R.SORTIES_BOUGIES["5m"]).is_file()


class _Table(list):
    def to_pylist(self):
        return list(self)


def _charger_externe(lignes):
    def charger(root, marche, type_, *, debut, fin, symboles, colonnes):
        assert (marche, type_) == ("hyperliquid_futures", "trades") and debut == fin
        return _Table(r for r in lignes if r["symbol"].lower() in {s.lower() for s in symboles})
    return charger


def test_les_trades_externes_ne_rebouchent_que_les_minutes_vides(tmp_path: Path) -> None:
    t = R.plan(_carte())[2]
    dedans, avant = t["debut_ms"] + 1500, t["debut_ms"] - 1
    externe = [{"symbol": "SOL", "trade_id": 11, "price": "150.5", "quantity": "2.0", "trade_time": dedans,
                "is_buyer_maker": True},
               {"symbol": "SOL", "trade_id": 12, "price": "150.6", "quantity": "1.0", "trade_time": avant * 1_000_000,
                "is_buyer_maker": False},                                    # en ns, et hors de la fenêtre
               {"symbol": "ETH", "trade_id": 13, "price": "3000", "quantity": "1", "trade_time": dedans,
                "is_buyer_maker": False}]
    assert R.reboucher_trades(t, tmp_path, charger=_charger_externe(externe), now_ms=NOW) == ("COMBLE", 1)
    (ligne,) = [json.loads(x) for x in (tmp_path / R.SORTIE_TRADES).read_text(encoding="utf-8").splitlines()]
    assert (ligne["coin"], ligne["tid"], ligne["exchange_ts_ms"], ligne["aggressor_side"]) == ("SOL", 11, dedans, "SELL")
    assert ligne["data_origin"] == "EXTERNAL_HISTORICAL" and ligne["causal_observation"] is False
    assert "received_at_ms" not in ligne, "pas une observation d'Alina : jamais d'heure de réception"
    assert R.reboucher_trades(t, tmp_path, charger=lambda *a, **k: None, now_ms=NOW) == ("HORS_PORTEE", 0)


def test_l_execution_reprend_ou_elle_s_est_arretee_et_retente_les_echecs(tmp_path: Path) -> None:
    taches = R.plan(_carte())
    appels = []

    def faux(statut):
        def f(t, root, *, now_ms):
            appels.append(t["famille"])
            return statut(t), 1
        return f

    reponses = {"funding_history": lambda t: "COMBLE", "candle": lambda t: "ECHEC", "trades_marche": lambda t: "SOURCE_VIDE"}
    fonctions = {k: faux(v) for k, v in reponses.items()}
    bilan = R.executer(tmp_path, taches, budget_s=3600, journal=lambda _t: None, fonctions=fonctions)
    assert bilan["funding_history"]["COMBLE"] == 1 and bilan["candle"]["ECHEC"] == 1
    appels.clear()
    R.executer(tmp_path, taches, budget_s=3600, journal=lambda _t: None, fonctions=fonctions)
    assert appels == ["candle"], "COMBLE et SOURCE_VIDE ne sont pas refaits ; l'ÉCHEC est retenté"


def test_le_budget_arrete_proprement(tmp_path: Path) -> None:
    horloge = iter([0.0, 0.0, 0.0, 5000.0, 5000.0, 5000.0, 5000.0])
    lignes = []
    R.executer(tmp_path, R.plan(_carte()), budget_s=60, journal=lignes.append,
               fonctions={k: (lambda t, root, *, now_ms: ("COMBLE", 1)) for k in ("funding_history", "candle", "trades_marche")},
               maintenant=lambda: next(horloge))
    assert any("budget" in x for x in lignes)
    assert len(R.charger_etat(tmp_path)["taches"]) == 1


def test_les_trades_rebouches_passent_le_vrai_certificateur(tmp_path: Path, monkeypatch) -> None:
    """De bout en bout : le fichier écrit est reconnu, certifié et scellé dans la famille trades_marche."""
    import sceller_coffre_local as S

    monkeypatch.setenv("COFFRE_SANS_PARALLELE", "1")
    t = R.plan(_carte())[2]
    externe = [{"symbol": "SOL", "trade_id": 100 + k, "price": "150.5", "quantity": "2.0",
                "trade_time": t["debut_ms"] + 1000 * k, "is_buyer_maker": bool(k % 2)} for k in range(5)]
    assert R.reboucher_trades(t, tmp_path, charger=_charger_externe(externe), now_ms=NOW)[0] == "COMBLE"
    assert S.main(["--root", str(tmp_path), "--tout", "--now-ms", str(t["fin_ms"] + 10**7)]) == 0
    index = json.loads((tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text(encoding="utf-8"))
    (shard,) = [s for s in index["shards"] if s.get("famille") == "trades_marche"]
    assert shard["deposes"] == 5
    texte = gzip.decompress((tmp_path / shard["shard"]).read_bytes()).decode("utf-8")
    assert texte.count('"EXTERNE_CRYPTOHFTDATA"') == 5


def test_une_famille_incomplete_dans_la_carte_n_est_jamais_rebouchee() -> None:
    carte = _carte()
    carte["familles_incompletes"] = ["trades_marche"]
    assert [t["famille"] for t in R.plan(carte)] == ["candle", "funding_history"]


def test_les_bougies_du_comptant_gardent_leur_fichier_et_leur_paire(tmp_path: Path) -> None:
    h = 3_600_000
    carte = {"familles": {"candle_comptant": {"nature": "PAS_FIXE",
                                              "trous_coins_min": {"@107|1h": [[BASE_H + 2, BASE_H + 2]],
                                                                  "@107|5m": [[1, 2]]}}}}
    (t,) = R.plan(carte)
    assert (t["coin"], t["debut_ms"], t["fin_ms"]) == ("@107", (BASE_H + 2) * h, (BASE_H + 3) * h - 1)
    statut = R.reboucher_bougies_comptant(t, tmp_path, now_ms=NOW, paires={"@107": "HYPE"},
                                          tirer=lambda c, i, a, b, now_ms: ([{"coin": c, "t_ms": a, "interval": i,
                                                                              "open_ts_ms": a}], False, None))
    assert statut == ("COMBLE", 1)
    (ligne,) = [json.loads(x) for x in (tmp_path / R.SORTIE_BOUGIES_COMPTANT).read_text(encoding="utf-8").splitlines()]
    assert (ligne["paire_contrat"], ligne["marche"], ligne["source"]) == ("HYPE", "comptant", "REST_BACKFILL_COMPTANT_1H")


def test_chaque_famille_du_coffre_a_une_ligne_au_registre() -> None:
    connues = {"bbo", "book_l2", "micro_bbo", "trades_marche", "fills_forward", "explorer_tx", "micro_trades",
               "asset_ctx", "candle", "fills_backfill", "micro_l2", "venue_dispersion", "funding_history", "position",
               "snapshot", "liquidation", "venue_book", "overshoot", "allmids", "vault_portfolio", "candle_comptant",
               "leader_orders", "vault_ledger"}
    manquantes = connues - set(R.REGISTRE)
    assert not manquantes, f"une famille sans ligne au registre serait oubliée en silence : {manquantes}"
    assert all(r["etat"] != "A_ETUDIER" for r in R.REGISTRE.values())


def test_les_contextes_externes_ne_gardent_que_des_champs_reels(tmp_path: Path) -> None:
    carte = {"familles": {"asset_ctx": {"nature": "CONTINUE", "trous_coins_min": {"BTC": [[BASE_H * 60 + 1, BASE_H * 60 + 2]]}}}}
    (t,) = R.plan(carte)
    dedans = t["debut_ms"] + 30_000
    marques = [{"symbol": "BTC", "event_time": dedans, "mark_price": "51000.5", "index_price": "51010.0",
                "funding_rate": "0.0000125"},
               {"symbol": "BTC", "event_time": dedans + 30_000, "mark_price": None, "index_price": None,
                "funding_rate": "0.00001"}]                                       # ni mark ni oracle : écartée
    oi = [{"symbol": "BTC", "timestamp": dedans, "sum_open_interest": "43415.8"}]

    def charger(root, marche, type_, *, debut, fin, symboles, colonnes):
        return _Table(marques if type_ == "mark_price" else oi)

    assert R.reboucher_contextes(t, tmp_path, charger=charger, now_ms=NOW) == ("COMBLE", 1)
    (ligne,) = [json.loads(x) for x in (tmp_path / R.SORTIE_CONTEXTES).read_text(encoding="utf-8").splitlines()]
    assert (ligne["mark"], ligne["oracle"], ligne["funding"], ligne["oi"]) == (51000.5, 51010.0, 1.25e-05, 43415.8)
    assert ligne["vol24h"] is None and ligne["impact_bid"] is None, "absent à la source : vide, jamais inventé"
    assert ligne["data_origin"] == "EXTERNAL_HISTORICAL" and "received_at_ms" not in ligne


def test_les_contextes_rebouches_passent_le_vrai_certificateur(tmp_path: Path, monkeypatch) -> None:
    import sceller_coffre_local as S

    monkeypatch.setenv("COFFRE_SANS_PARALLELE", "1")
    carte = {"familles": {"asset_ctx": {"nature": "CONTINUE", "trous_coins_min": {"ETH": [[BASE_H * 60, BASE_H * 60]]}}}}
    (t,) = R.plan(carte)
    marques = [{"symbol": "ETH", "event_time": t["debut_ms"] + 1000 * k, "mark_price": "3000", "index_price": "3001",
                "funding_rate": "0.00001"} for k in range(3)]
    R.reboucher_contextes(t, tmp_path, now_ms=NOW,
                          charger=lambda root, marche, type_, **k: _Table(marques if type_ == "mark_price" else []))
    assert S.main(["--root", str(tmp_path), "--tout", "--now-ms", str(t["fin_ms"] + 10**7)]) == 0
    index = json.loads((tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text(encoding="utf-8"))
    (shard,) = [s for s in index["shards"] if s.get("famille") == "asset_ctx"]
    assert shard["deposes"] == 3


def test_l_inventaire_dit_ce_qu_on_a_ce_qui_manque_et_ce_qu_on_telecharge() -> None:
    carte = _carte()
    carte["familles"]["bbo"].update({"lignes": 10, "premiere_s": 0, "derniere_s": 99, "secondes_couvertes": 90,
                                     "trous_s": [[10, 19]], "secondes_en_trou": 10})
    inv = R.inventaire(carte, taches=R.plan(carte), heures_carnets=7, vaults_a_verifier=58)
    f = inv["familles"]
    assert f["bbo"]["couverture_pct"] == 90.0 and f["bbo"]["trous"] == 1 and f["bbo"]["a_telecharger"] == 7
    assert f["funding_history"]["a_telecharger"] == 1 and f["trades_marche"]["a_telecharger"] == 1
    assert f["bbo"]["etat_source"] == "TELECHARGEE_EXTERNE"
    lignes = []
    R.afficher_inventaire(inv, lignes.append)
    assert lignes[0].startswith("  INVENTAIRE") and any("bbo" in x and "à télécharger : 7" in x for x in lignes)


def test_l_ordre_est_logique_les_prix_avant_tout() -> None:
    carte = {"familles": {
        "trades_marche": {"trous_coins_min": {"SOL": [[10, 11]]}},
        "asset_ctx": {"trous_coins_min": {"SOL": [[10, 11]]}},
        "funding_history": {"trous_coins_min": {"SOL|1h": [[5, 5]]}},
        "candle_comptant": {"trous_coins_min": {"@1|1h": [[5, 5]]}},
        "candle": {"trous_coins_min": {"SOL|1h": [[5, 5]]}},
    }}
    assert [t["famille"] for t in R.plan(carte)] == ["candle", "candle_comptant", "funding_history", "asset_ctx",
                                                     "trades_marche"]


def test_un_jour_externe_n_est_lu_qu_une_fois_par_passage_et_le_resultat_est_identique(tmp_path, monkeypatch):
    """6/12/2026 (Florent : « Oui fait tout ») : la passe aurait duré 3 à 4 semaines ; chaque petit trou relisait le
    fichier du jour entier. Les MÊMES appels au tiroir externe sont gardés pour le passage : un seul lu par (jeu, jour,
    coin, colonnes), même résultat, ligne pour ligne."""
    import cryptohftdata_compacteur as CH
    import rattrapage_trous as RT2

    appels: list[tuple] = []
    jour_ms = 1_796_000_000_000 - 1_796_000_000_000 % 86_400_000

    def charger(root, marche, jeu, *, debut, fin, symboles, colonnes):
        appels.append((jeu, debut, tuple(symboles)))
        if jeu == "mark_price":
            return [{"symbol": symboles[0], "event_time": jour_ms + k * 30_000, "mark_price": 10.0 + k,
                     "index_price": 10.0, "funding_rate": 0.0001} for k in range(100)]
        return [{"symbol": symboles[0], "timestamp": jour_ms + k * 30_000, "sum_open_interest": 5.0} for k in range(100)]

    monkeypatch.setattr(CH, "charger", charger)
    RT2._charger_garde.cache_clear()
    premier = RT2.contextes_externes(tmp_path, "BTC", jour_ms + 30_000, jour_ms + 300_000)
    second = RT2.contextes_externes(tmp_path, "BTC", jour_ms + 600_000, jour_ms + 900_000)
    assert len(appels) == 2, "mark_price et open_interest : une lecture chacun pour tout le jour"
    sans_garde = RT2.contextes_externes(tmp_path, "BTC", jour_ms + 30_000, jour_ms + 300_000, charger=charger)
    assert premier == sans_garde and len(second) == 11
    RT2._charger_garde.cache_clear()


def _taches_bidon(n: int) -> list[dict]:
    return [{"cle": f"candle|BTC|1h|{k}|{k}", "famille": "candle", "coin": "BTC", "debut_ms": k, "fin_ms": k}
            for k in range(n)]


def test_l_etat_n_est_plus_reecrit_a_chaque_tache_mais_rien_n_est_perdu(tmp_path, monkeypatch):
    """6/12/2026 (« Améliore le à bloc pour la vitesse sans dégrader les données ») : l'état entier (1,7 Mo, 45 Mo à la
    fin du plan) était réécrit après CHAQUE tâche. Chaque résultat va désormais dans un journal (une ligne) ; l'état
    complet est réécrit au plus une fois par minute et à la fin ; relus ensemble, ils donnent le même état."""
    import rattrapage_trous as RT2

    ecritures: list[int] = []
    vrai = RT2.sauver_etat
    monkeypatch.setattr(RT2, "sauver_etat", lambda root, etat: (ecritures.append(len(etat["taches"])), vrai(root, etat)))
    RT2.executer(tmp_path, _taches_bidon(200), budget_s=1e9, journal=lambda *_: None,
                 fonctions={"candle": lambda t, root, now_ms: ("COMBLE", 1)})
    assert ecritures == [200], "une seule réécriture (la fin), pas 200"
    etat = RT2.charger_etat(tmp_path)
    assert len(etat["taches"]) == 200 and all(v["statut"] == "COMBLE" for v in etat["taches"].values())


def test_un_arret_brutal_ne_perd_aucune_tache_faite(tmp_path):
    import pytest
    import rattrapage_trous as RT2

    def fonction(t, root, now_ms):
        if t["debut_ms"] == 120:
            raise KeyboardInterrupt
        return ("HORS_PORTEE" if t["debut_ms"] % 2 else "COMBLE"), 0

    with pytest.raises(KeyboardInterrupt):
        RT2.executer(tmp_path, _taches_bidon(200), budget_s=1e9, journal=lambda *_: None,
                     fonctions={"candle": fonction})
    etat = RT2.charger_etat(tmp_path)
    assert sorted(int(k.split("|")[3]) for k in etat["taches"]) == list(range(120)), "les 120 faites, aucune autre"
    RT2.sauver_etat(tmp_path, etat)                      # la réécriture suivante absorbe le journal
    assert not (tmp_path / RT2.JOURNAL_ETAT).exists() and len(RT2.charger_etat(tmp_path)["taches"]) == 120


def _texte(x: float, k: int) -> str:
    """Les fichiers CryptoHFTData stockent les nombres en TEXTE (vérifié sur le vrai tiroir le 6/12) ; quelques
    écritures inhabituelles, que la règle d'avant (``_nombre``) lit à sa façon."""
    return {0: "nan", 5: "", 9: "1e3", 23: " 7.5 ", 31: "inf"}.get(k % 37, repr(x))


def _tiroir_externe(root: Path, jour_ms: int) -> tuple[str, str, str]:
    """Trois jeux du tiroir externe en vrais fichiers compactés : le 1er jour trié, le 2e NON trié, le 3e absent ;
    symboles en majuscules mêlées et un symbole vide, quelques horodatages en SECONDES (ancienne unité), un instant en
    double (mark et open interest, valeurs différentes), des lignes sans mark ni oracle, des valeurs vides."""
    import cryptohftdata_compacteur as CH
    import pyarrow as pa
    import pyarrow.parquet as pq

    jours = [time.strftime("%Y-%m-%d", time.gmtime((jour_ms + k * 86_400_000) / 1000)) for k in range(3)]
    noms = ["BTC", "btc", "ETH", "kPEPE", None, "xyz:TSLA"]
    n = 1200

    def temps(k: int, debut: int) -> int:
        ms = debut + (k // len(noms)) * 30_000
        return ms // 1000 if k % 7 == 3 else ms

    for rang_jour, jour in enumerate(jours[:2]):
        debut = jour_ms + rang_jour * 86_400_000
        ordre = list(range(n)) if rang_jour == 0 else [k ^ 6 for k in range(n)]        # le 2e jour : NON trié
        symboles = [noms[k % len(noms)] for k in ordre]
        instants = [temps(k, debut) if k != 12 else temps(6, debut) for k in ordre]   # un instant en double
        tables = {
            "mark_price": pa.table({"received_time": instants, "event_time": instants, "symbol": symboles,
                                    "mark_price": [None if k % 11 == 0 else _texte(100.0 + k, k) for k in ordre],
                                    "index_price": [None if k % 11 == 0 or k % 13 == 0 else _texte(99.5 + k, k) for k in ordre],
                                    "funding_rate": [_texte(0.0001 * (k % 3), k) if k % 4 else None for k in ordre]}),
            "open_interest": pa.table({"received_time": instants, "symbol": symboles,
                                       "sum_open_interest": [None if k % 17 == 0 else _texte(5.0 + k, k) for k in ordre],
                                       "timestamp": instants}),
            "trades": pa.table({"received_time": instants, "event_time": instants, "symbol": symboles,
                                "trade_id": [10_000 * rang_jour + k for k in ordre],
                                "price": [str(100.0 + k / 10) for k in ordre], "quantity": [str(0.5 + k) for k in ordre],
                                "trade_time": instants, "is_buyer_maker": [k % 2 == 0 for k in ordre]}),
        }
        for jeu, table in tables.items():
            chemin = CH.chemin_compacte(root, "hyperliquid_futures", jeu, jour)
            chemin.parent.mkdir(parents=True, exist_ok=True)
            pq.write_table(table, chemin, row_group_size=200)        # plusieurs groupes de lignes, comme le vrai
    return jours[0], jours[1], jours[2]


def _vider_les_gardes(RT2) -> None:
    for nom in ("_charger_garde", "_jours_du_tiroir", "_oi_par_le_lecteur"):
        getattr(RT2, nom).cache_clear()
    RT2._MAGASIN.vider()


def test_un_jour_externe_est_lu_une_fois_et_chaque_trou_rend_exactement_les_lignes_du_lecteur_d_origine(
        tmp_path, monkeypatch):
    """6/12/2026 (Florent : « Améliore la vitesse ! Il faut que ce soit ultra rapide ! », « Il ne faut pas baisser la
    qualité du certificateur ! ») — mesuré : 816 ms par trou (≈ 13 jours pour 1,42 million de trous). Le fichier
    compacté d'un (jeu, jour) est lu UNE fois, aucun horodatage n'est reconverti ligne à ligne, et chaque trou rend
    EXACTEMENT ce que rend le lecteur d'origine (CH.charger direct), au caractère près, dans le même ordre : jour trié,
    jour NON trié, jour absent, coin absent, fenêtre sur deux jours, unités mêlées, instants en double, valeurs vides."""
    import cryptohftdata_compacteur as CH
    import pyarrow.parquet as pq
    import rattrapage_trous as RT2

    jour_ms = 1_796_000_000_000 - 1_796_000_000_000 % 86_400_000
    _tiroir_externe(tmp_path, jour_ms)

    def origine(root, marche, jeu, *, debut, fin, symboles, colonnes):
        return CH.charger(root, marche, jeu, debut=debut, fin=fin, symboles=symboles, colonnes=colonnes)

    fenetres = [(jour_ms + a, jour_ms + b) for a, b in (
        (0, 60_000), (30_000, 300_000), (1_000, 1_000), (290_000, 2_000_000), (-50_000, -1),
        (86_400_000 - 400_000, 86_400_000 + 900_000), (86_400_000 + 5_000, 86_400_000 + 7_000_000),
        (2 * 86_400_000 - 1, 2 * 86_400_000 + 10), (0, 86_400_000 - 1))]
    coins = ["BTC", "ETH", "eth", "KPEPE", "xyz:TSLA", "DOGE"]
    _vider_les_gardes(RT2)
    monkeypatch.setattr(RT2, "_budget_magasin", lambda: 2**30)     # indépendant de la mémoire libre du moment
    lectures = {"n": 0}
    vraie_lecture = pq.read_table
    monkeypatch.setattr(pq, "read_table", lambda *a, **k: (lectures.__setitem__("n", lectures["n"] + 1),
                                                           vraie_lecture(*a, **k))[1])
    conversions = {"n": 0}
    vrai_en_ms = RT2._en_ms
    monkeypatch.setattr(RT2, "_en_ms", lambda v: (conversions.__setitem__("n", conversions["n"] + 1), vrai_en_ms(v))[1])
    nouveaux = [(RT2.contextes_externes(tmp_path, c, a, b), RT2.trades_externes(tmp_path, c, a, b))
                for c in coins for a, b in fenetres]
    assert lectures["n"] == 6, f"{lectures['n']} lectures : une par (jeu, jour) présent, pas une par coin et par trou"
    assert conversions["n"] == 0, "aucun horodatage reconverti ligne à ligne"
    monkeypatch.setattr(pq, "read_table", vraie_lecture)
    monkeypatch.setattr(RT2, "_en_ms", vrai_en_ms)
    davant = [(RT2.contextes_externes(tmp_path, c, a, b, charger=origine),
               RT2.trades_externes(tmp_path, c, a, b, charger=origine)) for c in coins for a, b in fenetres]
    assert nouveaux == davant, "exactement les mêmes lignes, dans le même ordre, que le lecteur d'origine"
    assert json.dumps(nouveaux) == json.dumps(davant), "au caractère près (ordre des champs compris)"
    contextes = [c for c, _ in nouveaux]
    assert sum(len(c or []) for c in contextes) > 200 and any(c is None for c in contextes)
    assert any(x.get("oi") is None for c in contextes for x in (c or [])), "un open interest vide reste vide"
    _vider_les_gardes(RT2)


def test_le_magasin_des_jours_reste_sous_son_budget_et_rend_les_memes_lignes(tmp_path, monkeypatch):
    """Mémoire d'abord (« Adapte-toi toujours à ma RAM ») : sans budget, seul le dernier jour de chaque jeu reste en
    mémoire ; les lignes rendues ne changent pas, seule la vitesse baisse."""
    import rattrapage_trous as RT2

    jour_ms = 1_796_000_000_000 - 1_796_000_000_000 % 86_400_000
    _tiroir_externe(tmp_path, jour_ms)
    fenetres = [(jour_ms + 86_400_000 * (k % 2) + 60_000 * k, jour_ms + 86_400_000 * (k % 2) + 60_000 * k + 400_000)
                for k in range(12)]
    _vider_les_gardes(RT2)
    large = [RT2.contextes_externes(tmp_path, "BTC", a, b) for a, b in fenetres]
    _vider_les_gardes(RT2)
    monkeypatch.setattr(RT2, "_budget_magasin", lambda: 0)
    serre = []
    for a, b in fenetres:
        serre.append(RT2.contextes_externes(tmp_path, "BTC", a, b))
        jeux = [cle[2] for cle in RT2._MAGASIN._jours]
        assert len(jeux) == len(set(jeux)), f"un seul jour gardé par jeu sans budget : {jeux}"
    assert serre == large and sum(len(x or []) for x in large) > 50
    _vider_les_gardes(RT2)


def test_les_sorties_et_le_journal_s_ecrivent_par_paquets_sans_jamais_noter_une_tache_avant_ses_lignes(
        tmp_path, monkeypatch):
    """6/12/2026 (« ultra rapide », « ne pas baisser la qualité ») : chaque tâche ouvrait et fermait DEUX fichiers
    (lignes + journal : 1,2 ms mesurées, ≈ 28 min sur le plan) et 1,4 million de petits ajouts morcellent un fichier
    (WinError 665 du 1/12). Les lignes et le journal s'écrivent par paquets : MÊMES octets qu'avant ; les lignes TOUJOURS
    avant le journal et avant l'état (une tâche notée faite a ses lignes sur le disque) ; un arrêt ne perd rien."""
    import rattrapage_trous as RT2

    import hl_observer.collection.collecte_fiable as CF

    sortie = tmp_path / "runtime" / "history" / "sortie.jsonl"
    attendu = tmp_path / "attendu.jsonl"

    def lignes_de(t):
        return [{"coin": t["coin"], "k": t["debut_ms"], "i": i, "texte": "é €"} for i in range(3)]

    def rebouche(t, root, *, now_ms, charger=None):
        lignes = lignes_de(t)
        RT2._ajouter(sortie, lignes)
        with attendu.open("a", encoding="utf-8") as h:            # l'écriture d'avant, ligne à ligne
            for x in lignes:
                h.write(json.dumps(x, ensure_ascii=False) + "\n")
        return "COMBLE", len(lignes)

    taches = [{"cle": f"asset_ctx|BTC|{k}|{k}", "famille": "asset_ctx", "coin": "BTC", "debut_ms": k, "fin_ms": k}
              for k in range(300)]
    ecritures_journal = {"n": 0}
    vrai = CF.ajouter_atomique
    monkeypatch.setattr(CF, "ajouter_atomique", lambda *a, **k: (ecritures_journal.__setitem__(
        "n", ecritures_journal["n"] + 1), vrai(*a, **k))[1])
    vrai_sauver = RT2.sauver_etat

    def sauver_en_verifiant(root, etat):
        ecrites = {json.loads(x)["k"] for x in sortie.read_text(encoding="utf-8").splitlines()} if sortie.exists() \
            else set()
        faites = {int(c.split("|")[2]) for c, r in etat.get("taches", {}).items() if r.get("statut") == "COMBLE"}
        assert faites <= ecrites, "une tâche notée faite AVANT que ses lignes soient sur le disque"
        vrai_sauver(root, etat)

    RT2.executer(tmp_path, taches, budget_s=3600, journal=lambda *_: None, fonctions={"asset_ctx": rebouche})
    assert sortie.read_bytes() == attendu.read_bytes(), "mêmes octets que l'écriture d'avant"
    assert ecritures_journal["n"] <= 10, f"{ecritures_journal['n']} écritures du journal pour 300 tâches"

    # l'état sauvé après CHAQUE tâche : jamais en avance sur les lignes
    racine = tmp_path / "etat_a_chaque_tache"
    sortie, attendu = racine / "runtime" / "history" / "sortie.jsonl", racine / "attendu.jsonl"
    racine.mkdir()
    monkeypatch.setattr(RT2, "sauver_etat", sauver_en_verifiant)
    monkeypatch.setattr(RT2, "INTERVALLE_SAUVEGARDE_S", 0.0)
    RT2.executer(racine, taches, budget_s=3600, journal=lambda *_: None, fonctions={"asset_ctx": rebouche})
    assert sortie.read_bytes() == attendu.read_bytes()

    # arrêt au milieu : chaque tâche faite garde ses lignes, aucune ligne sans sa tâche
    racine = tmp_path / "arret"
    sortie = racine / "runtime" / "history" / "sortie.jsonl"

    def rebouche_puis_arret(t, root, *, now_ms, charger=None):
        if t["debut_ms"] == 200:
            raise KeyboardInterrupt
        RT2._ajouter(sortie, lignes_de(t))
        return "COMBLE", 3

    monkeypatch.setattr(RT2, "sauver_etat", vrai_sauver)
    import contextlib

    with contextlib.suppress(KeyboardInterrupt):
        RT2.executer(racine, taches, budget_s=3600, journal=lambda *_: None, fonctions={"asset_ctx": rebouche_puis_arret})
    faites = {int(c.split("|")[2]) for c, r in RT2.charger_etat(racine)["taches"].items() if r["statut"] == "COMBLE"}
    ecrites = [json.loads(x)["k"] for x in sortie.read_text(encoding="utf-8").splitlines()]
    assert faites == set(range(200)) and sorted(set(ecrites)) == list(range(200)) and len(ecrites) == 600
    assert not RT2._PAQUETS.actif, "après l'arrêt, plus aucune écriture n'est retenue"


def test_un_open_interest_seulement_brut_ne_renvoie_pas_tout_le_trou_au_lecteur_lent(tmp_path, monkeypatch):
    """6/12/2026, mesuré sur le vrai tiroir : en avril 2026, l'open interest n'existe qu'en ZIP brut (non compacté) ;
    tout le trou repartait par le lecteur d'origine (≈ 600 ms par trou), mark_price compris. Le mark_price vient du
    magasin ; l'open interest de ce jour, du lecteur d'origine (une fois par coin et par jour) ; les lignes restent
    EXACTEMENT celles d'avant."""
    import cryptohftdata_compacteur as CH
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    import rattrapage_trous as RT2

    jour_ms = 1_796_000_000_000 - 1_796_000_000_000 % 86_400_000
    _j1, j2, _ = _tiroir_externe(tmp_path, jour_ms)
    chemin_oi = CH.chemin_compacte(tmp_path, "hyperliquid_futures", "open_interest", j2)
    table_oi = pq.read_table(chemin_oi)
    chemin_oi.unlink()                                             # ce jour-là : open interest en ZIP brut seulement
    vrai_charger, vrais_jours = CH.charger, CH.jours_disponibles

    def charger_avec_brut(root, marche, jeu, *, debut=None, fin=None, symboles=None, colonnes=None):
        if jeu == "open_interest" and debut == j2 == fin:
            voulus = pa.array(sorted({str(s).lower() for s in symboles}))
            t = table_oi.filter(pc.is_in(pc.utf8_lower(table_oi.column("symbol")), value_set=voulus))
            return t.select(list(colonnes)) if t.num_rows else None
        return vrai_charger(root, marche, jeu, debut=debut, fin=fin, symboles=symboles, colonnes=colonnes)

    monkeypatch.setattr(CH, "charger", charger_avec_brut)
    monkeypatch.setattr(CH, "jours_disponibles", lambda root, marche, jeu: sorted(
        set(vrais_jours(root, marche, jeu)) | ({j2} if jeu == "open_interest" else set())))
    _vider_les_gardes(RT2)
    monkeypatch.setattr(RT2, "_budget_magasin", lambda: 2**30)
    lent = {"n": 0}
    vrai_generique = RT2._charger_par_defaut
    monkeypatch.setattr(RT2, "_charger_par_defaut", lambda *a, **k: (lent.__setitem__("n", lent["n"] + 1),
                                                                     vrai_generique(*a, **k))[1])
    fenetres = [(jour_ms + 86_400_000 + a, jour_ms + 86_400_000 + b)
                for a, b in ((0, 600_000), (5_000, 7_000_000), (3_000_000, 3_400_000))]
    coins = ["BTC", "ETH", "KPEPE", "DOGE"]
    nouveaux = [RT2.contextes_externes(tmp_path, c, a, b) for c in coins for a, b in fenetres]
    assert lent["n"] == 0, f"{lent['n']} trous renvoyés en entier au lecteur lent"
    davant = [RT2.contextes_externes(tmp_path, c, a, b, charger=charger_avec_brut) for c in coins for a, b in fenetres]
    assert nouveaux == davant and json.dumps(nouveaux) == json.dumps(davant)
    assert any(x.get("oi") is not None for c in nouveaux for x in (c or [])), "l'open interest du ZIP est bien repris"
    _vider_les_gardes(RT2)


def test_le_rattrapage_s_arrete_proprement_avant_de_remplir_le_disque(tmp_path, monkeypatch):
    """6/12/2026, mesuré : 21 Go de contextes rebouchés pour 55 000 trous (838 lignes par trou) ; 1,36 million restent,
    soit 230 à 480 Go, pour 249 Go libres. Accéléré, le rattrapage remplirait le disque en une journée — et les
    collecteurs ne pourraient plus écrire. Sous la réserve, il s'arrête comme à la fin de son budget : chaque tâche
    faite garde ses lignes, aucune n'est perdue, la suite au passage suivant (après le scellement et la compression)."""
    import rattrapage_trous as RT2

    libre = {"octets": RT2.RESERVE_DISQUE_OCTETS + 10 * 2**20}
    monkeypatch.setattr(RT2, "_espace_libre", lambda root: libre["octets"])
    sortie = tmp_path / "runtime" / "history" / "sortie.jsonl"

    def rebouche(t, root, *, now_ms, charger=None):
        RT2._ajouter(sortie, [{"k": t["debut_ms"], "texte": "x" * 1000}])
        libre["octets"] -= 2**20                                    # chaque tâche « consomme » 1 Mo du disque
        return "COMBLE", 1

    taches = [{"cle": f"asset_ctx|BTC|{k}|{k}", "famille": "asset_ctx", "coin": "BTC", "debut_ms": k, "fin_ms": k}
              for k in range(100)]
    messages: list[str] = []
    monkeypatch.setattr(RT2._Paquets, "DELAI_MAX_S", 0.0)          # vérifié à chaque paquet
    RT2.executer(tmp_path, taches, budget_s=3600, journal=messages.append, fonctions={"asset_ctx": rebouche})
    faites = {int(c.split("|")[2]) for c, r in RT2.charger_etat(tmp_path)["taches"].items() if r["statut"] == "COMBLE"}
    ecrites = [json.loads(x)["k"] for x in sortie.read_text(encoding="utf-8").splitlines()]
    assert 0 < len(faites) <= 11, f"{len(faites)} tâches faites : l'arrêt vient trop tard"
    assert sorted(ecrites) == sorted(faites), "chaque tâche faite a ses lignes, aucune ligne sans sa tâche"
    assert any("disque" in m for m in messages), messages


def test_les_lignes_ecrites_directement_en_texte_sont_les_memes_octets_que_json_dumps(tmp_path, monkeypatch):
    """6/12/2026, mesuré en passe réelle : 38 trous/s, ~400 lignes par trou, chacune bâtie en dictionnaire puis passée
    à json.dumps. Florent : « Même si on arrive à gagner des centimes à droite et à gauche je prends ». Les lignes sont
    écrites en TEXTE sur un modèle que json.dumps fabrique lui-même : EXACTEMENT les mêmes octets dans le fichier, sur un
    jour trié, un jour NON trié, des valeurs en texte (« nan », vide, « 1e3 », « inf »), un jour absent, un coin absent."""
    import rattrapage_lignes as RL
    import rattrapage_trous as RT2

    jour_ms = 1_796_000_000_000 - 1_796_000_000_000 % 86_400_000
    _tiroir_externe(tmp_path, jour_ms)
    _vider_les_gardes(RT2)
    monkeypatch.setattr(RT2, "_budget_magasin", lambda: 2**30)
    fenetres = [(jour_ms + a, jour_ms + b) for a, b in (
        (0, 60_000), (30_000, 300_000), (1_000, 1_000), (-50_000, -1), (0, 86_400_000 - 1),
        (86_400_000 - 400_000, 86_400_000 + 900_000), (86_400_000 + 5_000, 86_400_000 + 7_000_000),
        (2 * 86_400_000 - 1, 2 * 86_400_000 + 10))]
    vus = 0
    for coin in ("BTC", "ETH", "eth", "KPEPE", "xyz:TSLA", "DOGE"):
        for a, b in fenetres:
            for texte, dicts in ((RL.contextes_texte(tmp_path, coin, a, b), RT2.contextes_externes(tmp_path, coin, a, b)),
                                 (RL.trades_texte(tmp_path, coin, a, b), RT2.trades_externes(tmp_path, coin, a, b))):
                if dicts is None:
                    assert texte is None
                    continue
                attendu = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in dicts)
                assert texte == (attendu, len(dicts)), f"{coin} {a}-{b} : octets différents"
                vus += len(dicts)
    assert vus > 500

    # de bout en bout : le fichier écrit par le rattrapage est le même, octet pour octet
    sorties = {}
    for nom, lecteur in (("rapide", None), ("avant", "origine")):
        racine = tmp_path / nom
        _tiroir_externe(racine, jour_ms)
        _vider_les_gardes(RT2)
        t = {"cle": "x", "famille": "asset_ctx", "coin": "BTC", "debut_ms": jour_ms,
             "fin_ms": jour_ms + 86_400_000 * 2 - 1}                  # les deux jours présents, pas le 3e (absent)
        import cryptohftdata_compacteur as CH

        def origine(root, marche, jeu, *, debut, fin, symboles, colonnes):
            return CH.charger(root, marche, jeu, debut=debut, fin=fin, symboles=symboles, colonnes=colonnes)

        assert RT2.reboucher_contextes(t, racine, now_ms=0, charger=None if lecteur is None else origine)[0] == "PARTIEL_OI"
        sorties[nom] = (racine / RT2.SORTIE_CONTEXTES).read_bytes()
    assert sorties["rapide"] == sorties["avant"] and len(sorties["avant"]) > 10_000
    _vider_les_gardes(RT2)


def test_rattrapage_trades_jours_partiels_reprend_sans_redupliquer(tmp_path, monkeypatch):
    import cryptohftdata_compacteur as CH
    import pyarrow as pa
    import pyarrow.parquet as pq
    import rattrapage_trous as RT2

    jour_ms = 1_796_000_000_000 - 1_796_000_000_000 % 86_400_000
    jours = _tiroir_externe(tmp_path, jour_ms)
    _vider_les_gardes(RT2)
    monkeypatch.setattr(RT2, "_espace_libre", lambda _root: (RT2.RESERVE_DISQUE_OCTETS + 1) * 2)
    t = {"cle": "trades|BTC|3j", "famille": "trades_marche", "coin": "BTC",
         "debut_ms": jour_ms, "fin_ms": jour_ms + 3 * 86_400_000 - 1}
    def maintenant():
        return 1_800_000_000

    premier = RT2.executer(tmp_path, [t], budget_s=60, journal=lambda *_: None, maintenant=maintenant)
    assert premier.get("trades_marche", {}).get("PARTIEL_ARCHIVE") == 1, premier
    etat = RT2.charger_etat(tmp_path)["taches"][t["cle"]]
    assert etat["statut"] == "PARTIEL_ARCHIVE" and len(etat["source_signatures"]) == 2
    sortie = tmp_path / RT2.SORTIE_TRADES
    avant = sortie.read_text(encoding="utf-8").splitlines()
    ids_avant = [json.loads(ligne)["tid"] for ligne in avant]
    assert len(avant) > 0 and len(ids_avant) == len(set(ids_avant))

    jour3 = jours[2]
    chemin = CH.chemin_compacte(tmp_path, "hyperliquid_futures", "trades", jour3)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    ts = jour_ms + 2 * 86_400_000 + 1_000
    table = pa.table({"received_time": [ts], "event_time": [ts], "symbol": ["BTC"],
                      "trade_id": [30_001], "price": ["101.25"], "quantity": ["0.75"],
                      "trade_time": [ts], "is_buyer_maker": [False]})
    pq.write_table(table, chemin)
    _vider_les_gardes(RT2)

    second = RT2.executer(tmp_path, [t], budget_s=60, journal=lambda *_: None, maintenant=maintenant)
    assert second["trades_marche"]["COMBLE"] == 1
    apres = sortie.read_text(encoding="utf-8").splitlines()
    ids_apres = [json.loads(ligne)["tid"] for ligne in apres]
    assert len(apres) == len(avant) + 1
    assert ids_apres[:-1] == ids_avant and ids_apres[-1] == 30_001
    assert len(ids_apres) == len(set(ids_apres)), "les deux jours déjà déposés ne sont jamais rejoués"


@pytest.mark.parametrize("decalage_ms", [0, -1, 1])
def test_rattrapage_contextes_expose_couverture_oi_et_ne_joint_pas_le_futur(tmp_path, monkeypatch, decalage_ms):
    import cryptohftdata_compacteur as CH
    import pyarrow as pa
    import pyarrow.parquet as pq
    import rattrapage_trous as RT2

    jour_ms = 1_796_000_000_000 - 1_796_000_000_000 % 86_400_000
    jour, _, _ = _tiroir_externe(tmp_path, jour_ms)
    chemin = CH.chemin_compacte(tmp_path, "hyperliquid_futures", "open_interest", jour)
    if decalage_ms:
        table = pq.read_table(chemin)
        colonnes = table.to_pydict()
        colonnes["timestamp"] = (CH.en_millisecondes(colonnes["timestamp"]) + decalage_ms).tolist()
        pq.write_table(pa.table(colonnes), chemin)
    _vider_les_gardes(RT2)
    t = {"cle": f"ctx|BTC|{decalage_ms}", "famille": "asset_ctx", "coin": "BTC",
         "debut_ms": jour_ms, "fin_ms": jour_ms + 300_000}

    statut, nombre = RT2.reboucher_contextes(t, tmp_path, now_ms=0)
    assert nombre > 0
    lignes = [json.loads(ligne) for ligne in (tmp_path / RT2.SORTIE_CONTEXTES).read_text(encoding="utf-8").splitlines()]
    if decalage_ms == 0:
        assert any(ligne["oi"] is not None for ligne in lignes)
        assert all(ligne["oi_ts_ms"] == ligne["ts_ms"] for ligne in lignes if ligne["oi"] is not None)
        assert statut == "PARTIEL_OI", "les valeurs nulles restent visibles dans la couverture du champ"
        assert "OI_TS_EXACT_ABSENT=" in t["_diagnostic_rattrapage"]
    else:
        assert statut == "PARTIEL_OI"
        assert all(ligne["oi"] is None and ligne["oi_ts_ms"] is None for ligne in lignes)
        assert "OI_TS_EXACT_ABSENT=" in t["_diagnostic_rattrapage"]


def test_rattrapage_contextes_oi_absent_reste_partiel_et_conserve_les_marques(tmp_path):
    import cryptohftdata_compacteur as CH
    import rattrapage_trous as RT2

    jour_ms = 1_796_000_000_000 - 1_796_000_000_000 % 86_400_000
    jour, _, _ = _tiroir_externe(tmp_path, jour_ms)
    CH.chemin_compacte(tmp_path, "hyperliquid_futures", "open_interest", jour).unlink()
    _vider_les_gardes(RT2)
    t = {"cle": "ctx|BTC|oi-absent", "famille": "asset_ctx", "coin": "BTC",
         "debut_ms": jour_ms, "fin_ms": jour_ms + 300_000}

    statut, nombre = RT2.reboucher_contextes(t, tmp_path, now_ms=0)
    assert statut == "PARTIEL_OI" and nombre > 0
    lignes = [json.loads(ligne) for ligne in (tmp_path / RT2.SORTIE_CONTEXTES).read_text(encoding="utf-8").splitlines()]
    assert all(ligne["oi"] is None and ligne["oi_ts_ms"] is None for ligne in lignes)
    assert "OI_TS_EXACT_ABSENT=" in t["_diagnostic_rattrapage"]


def test_sans_budget_le_jour_precedent_est_libere_avant_de_lire_le_suivant(tmp_path, monkeypatch):
    """6/12/2026, mesuré en passe réelle : 3,5 Go pour le rattrapage sur les gros jours d'avril (5,6 millions de lignes),
    la machine à 3,4 Go libres. Le magasin lisait le jour suivant PUIS relâchait le précédent : deux jours à la fois au
    passage. Sans budget, le précédent du même jeu est relâché AVANT la lecture (un jour à la fois) ; les lignes ne
    changent pas (un jour relâché se relit au besoin)."""
    import rattrapage_trous as RT2

    jour_ms = 1_796_000_000_000 - 1_796_000_000_000 % 86_400_000
    _tiroir_externe(tmp_path, jour_ms)
    _vider_les_gardes(RT2)
    fenetres = [(jour_ms + 60_000, jour_ms + 400_000), (jour_ms + 86_400_000 + 60_000, jour_ms + 86_400_000 + 400_000),
                (jour_ms + 120_000, jour_ms + 300_000)]
    large = [RT2.contextes_externes(tmp_path, "BTC", a, b) for a, b in fenetres]
    _vider_les_gardes(RT2)
    monkeypatch.setattr(RT2, "_budget_magasin", lambda: 0)
    vraie_lecture = RT2._MagasinDesJours._lire
    deja_la: list[list[str]] = []

    def lire(self, root, marche, jeu, jour, colonnes, colonne_ts):
        deja_la.append([k[3] for k in self._jours if k[2] == jeu])
        return vraie_lecture(self, root, marche, jeu, jour, colonnes, colonne_ts)

    monkeypatch.setattr(RT2._MagasinDesJours, "_lire", lire)
    serre = [RT2.contextes_externes(tmp_path, "BTC", a, b) for a, b in fenetres]
    assert serre == large, "mêmes lignes"
    assert all(not present for present in deja_la), f"un jour du même jeu encore en mémoire à la lecture : {deja_la}"
    _vider_les_gardes(RT2)


def test_la_table_du_jour_est_regroupee_et_l_open_interest_n_est_lu_qu_aux_instants_de_la_fenetre(tmp_path, monkeypatch):
    """6/12/2026, PROFIL sur un vrai jour d'avril (600 fenêtres) : 49 % du temps dans `take` — la table lue en 44
    morceaux par colonne recopiait toute la colonne à chaque fenêtre (28,4 ms ; regroupée une fois : 0,15 ms, même
    résultat) — et ~25 % à bâtir, pour chaque coin, le dictionnaire de TOUT son open interest du jour. Désormais : table
    regroupée au chargement ; open interest cherché seulement aux instants de la fenêtre (le dernier du fichier pour un
    même instant, comme avant). Mêmes lignes (les tests d'équivalence le gardent)."""
    import rattrapage_lignes as RL
    import rattrapage_trous as RT2

    jour_ms = 1_796_000_000_000 - 1_796_000_000_000 % 86_400_000
    _tiroir_externe(tmp_path, jour_ms)
    _vider_les_gardes(RT2)
    monkeypatch.setattr(RT2, "_budget_magasin", lambda: 2**30)
    avant = RT2.contextes_externes(tmp_path, "BTC", jour_ms + 60_000, jour_ms + 150_000)
    entree = RT2._jour_du_magasin(tmp_path, "mark_price", RT2._jours(jour_ms, jour_ms)[0], RT2.COLONNES_MARQUES,
                                  "event_time")
    assert all(colonne.num_chunks == 1 for colonne in entree["table"].columns), "regroupée une fois au chargement"
    conversions = {"n": 0}
    vrai = RT2._nombre
    monkeypatch.setattr(RT2, "_nombre", lambda v: (conversions.__setitem__("n", conversions["n"] + 1), vrai(v))[1])
    _vider_les_gardes(RT2)
    texte = RL.contextes_texte(tmp_path, "BTC", jour_ms + 60_000, jour_ms + 150_000)
    assert texte[0] == "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in avant)
    assert conversions["n"] <= 4 * max(1, texte[1]) + 8, f"{conversions['n']} conversions pour {texte[1]} lignes"
    _vider_les_gardes(RT2)
