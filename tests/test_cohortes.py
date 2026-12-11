"""Moteur INLINE deux-cohortes (rectif Flo 23/07) : le fill WS ouvre dans le même flux. On prouve :
agrégation OPEN/ADD en $, admission→L2→open inline avec latence, dédup isSnapshot/hash, sortie sur
REDUCE/CLOSE du leader, auto-KILL sur expectancy live négative, isolation ALPHA/PROBE. Aucun réseau."""
from __future__ import annotations

import json
import time

from hl_observer.experimental import cohortes as CO

# 9/12/2026 : depuis D40/D41 (commit ff61be2b), une table d'edge n'est admise que datée, de source de prix connue et
# de moins de 3 jours (horloge réelle) ; la table gelée porte aussi sa provenance de gel. Les fixtures suivent ce contrat.
_MAINTENANT_MS = time.time_ns() // 1_000_000
_DATEE = {"source_prix": "candles_5m", "maj_ms": _MAINTENANT_MS}
_GELEE = {"source_prix": "candles_5m", "version": "v1", "gele_le_ms": _MAINTENANT_MS,
          "source_maj_ms": _MAINTENANT_MS - 60_000}


def _setup(root):
    (root / "runtime" / "data").mkdir(parents=True, exist_ok=True)
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "frais_venues.json").write_text(json.dumps({"hl_taker_bps": 3.5, "bin_taker_bps": 4.5}))
    (root / "runtime" / "data" / "vaults_scores.json").write_text(json.dumps({
        "retenus": ["0xV"], "classement": [{"vault": "0xV", "retenu": True, "score": 100.0, "facteurs": {}}]}))
    (root / "runtime" / "data" / "copy_prelim_gele_v1.json").write_text(json.dumps(
        {**_GELEE, "table": {"SOL": {"edge_brut_bps": 60.0, "net_bps": 48.0, "horizon_ms": 3_600_000.0,
                                     "stop_bps": 35.0, "take_profit_bps": 54.0}}}))


def _l2(coin, *, received_ts_ms=1_000_000_000_000, exchange_ts_ms=None):
    exchange_ts_ms = received_ts_ms if exchange_ts_ms is None else exchange_ts_ms
    return {
        "hl_bid": 149.98,
        "hl_ask": 150.02,
        "depth_usd": 5000.0,
        "age_ms": 50,
        "received_ts_ms": received_ts_ms,
        "exchange_ts_ms": exchange_ts_ms,
        "received_ts_unit": "ms_since_unix_epoch",
        "bids": [[149.98, 100.0], [149.95, 100.0]],
        "asks": [[150.02, 100.0], [150.05, 100.0]],
        "source": "test:recorded-real-l2",
        "data_origin": "RECORDED_REAL",
    }


def _l2_at(now_ms):
    timestamp = int(now_ms)
    return lambda coin: _l2(coin, received_ts_ms=timestamp, exchange_ts_ms=timestamp)


def _fill(**kw):
    d = {"vault": "0xV", "coin": "SOL", "px": 150.0, "sz": 20.0, "signe": 1, "dir": "Open Long",
         "ts_ms": 1_000_000_000_000, "hash": "h1", "isSnapshot": False, "source": "LIVE_WS"}
    d.update(kw)
    return d


def test_ouvre_inline_sur_open_add_significatif(tmp_path):
    _setup(tmp_path)
    now = 1_000_000_000_500.0
    etat = CO.etat_initial(CO.ALPHA, tmp_path)
    r = CO.traiter_fill(CO.ALPHA, etat, _fill(), tmp_path, now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"])   # 20×150 = 3000$ ≥ 2000
    assert r and r.get("ouverture") and r["ouverture"]["coin"] == "SOL"
    assert r["ouverture"]["prix_entree"] > 150.02 and r["paire"] == "SOL"                   # prix effectif all-in, clé paire = coin
    assert r["latence_ws_open_ms"] is not None                                             # latence MONOTONE locale
    st = CO.statut(CO.ALPHA, tmp_path, now_ms=now)
    assert st["positions_ouvertes"] == 1 and st["cohorte"] == "ALPHA_PAPER" and st["real_execution"] is False


def test_raw_probe_sans_edge_reste_shadow_sans_pnl(tmp_path):
    """RAW_PROBE may observe a pair, but never creates economic PnL without measurable edge."""
    _setup(tmp_path)
    now = 1_000_000_000_500.0
    etat = CO.etat_initial(CO.RAW_PROBE, tmp_path)
    fill = _fill(coin="DOGE", sz=2, px=150.0)
    r = CO.traiter_fill(CO.RAW_PROBE, etat, fill, tmp_path, now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"])
    assert r and r.get("refus") == "EDGE_UNMEASURABLE"
    assert "EDGE_UNMEASURABLE" in r["raisons"]
    assert etat["store"]["ouvertes"] == {}
    assert etat["store"]["realise_total_usd"] == 0.0


def test_gate_age_refuse_fill_catchup(tmp_path):
    """Un fill de CATCH-UP (vieux de > AGE_MAX_OPEN_MS) ne doit JAMAIS ouvrir : REFUS FILL_TROP_VIEUX_OPEN."""
    _setup(tmp_path)
    now = 1_000_000_000_000 + CO.AGE_MAX_OPEN_MS + 60_000            # fill à ts 1e12, décision 65 s plus tard
    etat = CO.etat_initial(CO.RAW_PROBE, tmp_path)
    r = CO.traiter_fill(CO.RAW_PROBE, etat, _fill(coin="DOGE", sz=2, px=150.0), tmp_path,
                        now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"])
    assert r and r.get("refus") == "FILL_TROP_VIEUX_OPEN"           # trop vieux -> aucune ouverture


def test_declencheur_relatif_au_vault(tmp_path):
    """Seuil RELATIF au TVL du vault (remplace le fixe) : TVL 1 M$ -> seuil 0.2 % = 2 000 $. 1 999 $ ne
    déclenche pas ; 2 001 $ déclenche. Coins distincts pour éviter l'agrégation."""
    _setup(tmp_path)
    (tmp_path / "runtime" / "data" / "vaults_scores.json").write_text(json.dumps({
        "retenus": ["0xV"], "classement": [{"vault": "0xV", "retenu": True,
                                            "score": 100.0, "facteurs": {"tvl_usd": 1_000_000.0}}]}))
    now = 1_000_000_000_500.0
    etat = CO.etat_initial(CO.RAW_PROBE, tmp_path)
    sous = CO.traiter_fill(CO.RAW_PROBE, etat, _fill(coin="DOGE", px=1.0, sz=1999.0), tmp_path,
                           now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"])
    assert sous is None                                             # 1 999 $ < 0.2 % de 1 M$ -> pas significatif
    sur = CO.traiter_fill(CO.RAW_PROBE, etat, _fill(coin="PEPE", px=1.0, sz=2001.0, hash="h2"), tmp_path,
                          now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"])
    assert sur and sur.get("refus") == "EDGE_UNMEASURABLE"
    assert etat["store"]["ouvertes"] == {}


def test_declencheur_plafonne_ne_bloque_pas_les_grands_vaults(tmp_path):
    """PLAFOND RAW : TVL 100 M$ -> 0.2 % = 200 k$ serait infranchissable ; clampé à 2 000 $ -> un fill de
    2 001 $ ouvre quand même. Un très gros vault n'est jamais bloqué."""
    _setup(tmp_path)
    (tmp_path / "runtime" / "data" / "vaults_scores.json").write_text(json.dumps({
        "retenus": ["0xV"], "classement": [{"vault": "0xV", "retenu": True,
                                            "score": 100.0, "facteurs": {"tvl_usd": 100_000_000.0}}]}))
    now = 1_000_000_000_500.0
    etat = CO.etat_initial(CO.RAW_PROBE, tmp_path)
    r = CO.traiter_fill(CO.RAW_PROBE, etat, _fill(coin="DOGE", px=1.0, sz=2001.0), tmp_path,
                        now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"])
    assert r and r.get("refus") == "EDGE_UNMEASURABLE"
    assert etat["store"]["ouvertes"] == {}


def test_close_canonique_retire_position_et_desabonne(tmp_path):
    """A canonical ALPHA close removes the position and its active L2 subscription."""
    _setup(tmp_path)
    now = 1_000_000_000_500.0
    etat = CO.etat_initial(CO.ALPHA, tmp_path)
    o = CO.traiter_fill(CO.ALPHA, etat, _fill(coin="SOL", sz=20, px=150.0), tmp_path,
                        now_ms=now, lecteur_l2=_l2, token=etat["token"])
    assert o and o.get("ouverture") and "SOL" in etat["store"]["ouvertes"]
    actifs = json.loads((tmp_path / "runtime" / "data" / "raw_coins_actifs.json").read_text())["coins"]
    assert "SOL" in actifs
    c = CO.traiter_fill(CO.ALPHA, etat, _fill(coin="SOL", sz=20, px=150.0, signe=-1, dir="Close Long",
                        start_position=20.0, hash="c1"), tmp_path, now_ms=now + 1000, lecteur_l2=_l2_at(now + 1000), token=etat["token"])
    assert c and c.get("fermeture")
    assert "SOL" not in etat["store"]["ouvertes"]
    actifs2 = json.loads((tmp_path / "runtime" / "data" / "raw_coins_actifs.json").read_text())["coins"]
    assert "SOL" not in actifs2


def test_agrege_plusieurs_petits_open(tmp_path):
    _setup(tmp_path)
    now = 1_000_000_000_500.0
    etat = CO.etat_initial(CO.ALPHA, tmp_path)
    assert CO.traiter_fill(CO.ALPHA, etat, _fill(sz=7, hash="a"), tmp_path, now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"]) is None  # 1050 < 2000
    r = CO.traiter_fill(CO.ALPHA, etat, _fill(sz=7, hash="b"), tmp_path, now_ms=now + 1000, lecteur_l2=_l2_at(now + 1000), token=etat["token"])      # cumul 2100
    assert r and r.get("ouverture")                                                        # agrégé -> ouvre


def test_refuse_sans_token_valide(tmp_path):
    """PROVENANCE HORS PAYLOAD : sans le token EN MÉMOIRE (créé par le collecteur), un fill fabriqué est
    REFUSÉ — impossible de le connaître depuis le payload."""
    _setup(tmp_path)
    etat = CO.etat_initial(CO.ALPHA, tmp_path, run_id="run-test")
    assert CO.traiter_fill(CO.ALPHA, etat, _fill(), tmp_path, now_ms=1e12, lecteur_l2=_l2_at(1e12))["refus"] == "PROVENANCE_NON_AUTORISEE"  # sans token
    assert CO.traiter_fill(CO.ALPHA, etat, _fill(), tmp_path, now_ms=1e12, lecteur_l2=_l2_at(1e12), token="faux")["refus"] == "PROVENANCE_NON_AUTORISEE"  # mauvais token
    # avec le bon token (celui de la cohorte en mémoire) -> ça passe
    assert CO.traiter_fill(CO.ALPHA, etat, _fill(), tmp_path, now_ms=1e12, lecteur_l2=_l2_at(1e12), token=etat["token"]).get("ouverture")


def test_pytest_ne_peut_pas_ecrire_runtime(tmp_path, monkeypatch):
    """ISOLATION PROUVÉE : une racine MARQUÉE runtime, sans autorisation du collecteur, REFUSE toute
    écriture (aucun pytest ne peut polluer le vrai RUNTIME_ROOT)."""
    import pytest
    monkeypatch.setattr(CO, "_RUNTIME_AUTORISE", None)             # comme un pytest : jamais autorisé
    (tmp_path / "runtime" / "data").mkdir(parents=True)
    (tmp_path / CO.MARQUEUR_RUNTIME).write_text("runtime")         # cette racine EST un runtime marqué
    assert CO._ecriture_permise(tmp_path) is False
    with pytest.raises(PermissionError):
        CO._sauver(CO.ALPHA, tmp_path, {"cash": 300, "ouvertes": {}, "realise_total_usd": 0.0})
    # après autorisation (ce que SEUL le collecteur fait), l'écriture est permise
    CO.autoriser_runtime("tok")
    assert CO._ecriture_permise(tmp_path) is True


def test_charger_store_initializes_only_for_a_missing_file(tmp_path, monkeypatch):
    import json
    import pytest
    from pathlib import Path

    _setup(tmp_path)
    path = CO._p(CO.ALPHA, tmp_path, "positions.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"cash": 100, "ouvertes": {"SOL": {"notional_usd": 20}}}', encoding="utf-8")
    original_read_text = Path.read_text

    def deny_positions_read(candidate, *args, **kwargs):
        if candidate == path:
            raise PermissionError(13, "Access is denied", str(path))
        return original_read_text(candidate, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", deny_positions_read)
    with pytest.raises(PermissionError):
        CO.charger_store(CO.ALPHA, tmp_path)
    monkeypatch.setattr(Path, "read_text", original_read_text)

    path.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        CO.charger_store(CO.ALPHA, tmp_path)


def test_charger_store_still_initializes_on_first_run(tmp_path):
    _setup(tmp_path)

    store = CO.charger_store(CO.ALPHA, tmp_path)

    assert store["cash"] == CO.ALPHA.budget_usd
    assert store["ouvertes"] == {}
    assert store["realise_total_usd"] == 0.0


def test_run_id_et_provenance_dans_ledger(tmp_path):
    _setup(tmp_path)
    etat = CO.etat_initial(CO.ALPHA, tmp_path, run_id="run-abc123")
    CO.traiter_fill(CO.ALPHA, etat, _fill(), tmp_path, now_ms=1e12, lecteur_l2=_l2_at(1e12), token=etat["token"])   # ouvre (LIVE_WS)
    import json as _j
    ligne = _j.loads((tmp_path / "runtime" / "data" / "exploratory_paper_ledger.jsonl").read_text().splitlines()[0])
    assert ligne["run_id"] == "run-abc123" and ligne["source"] == "LIVE_WS" and ligne["evt"] == "OPEN"


def test_dedup_snapshot_et_hash(tmp_path):
    _setup(tmp_path)
    etat = CO.etat_initial(CO.ALPHA, tmp_path)
    assert CO.traiter_fill(CO.ALPHA, etat, _fill(isSnapshot=True), tmp_path, lecteur_l2=_l2, token=etat["token"]) is None   # snapshot ignoré
    CO.traiter_fill(CO.ALPHA, etat, _fill(hash="x"), tmp_path, now_ms=1e12, lecteur_l2=_l2_at(1e12), token=etat["token"])
    assert CO.traiter_fill(CO.ALPHA, etat, _fill(hash="x"), tmp_path, now_ms=1e12, lecteur_l2=_l2_at(1e12), token=etat["token"]) is None  # hash déjà vu


def test_fill_sans_statut_snapshot_ne_peut_pas_ouvrir_de_position(tmp_path):
    _setup(tmp_path)
    etat = CO.etat_initial(CO.ALPHA, tmp_path)
    assert CO.traiter_fill(
        CO.ALPHA,
        etat,
        _fill(isSnapshot=None),
        tmp_path,
        now_ms=1e12,
        lecteur_l2=_l2,
        token=etat["token"],
    ) is None
    assert etat["store"]["ouvertes"] == {}


def test_leader_close_sort_inline(tmp_path):
    _setup(tmp_path)
    now = 1_000_000_000_500.0
    etat = CO.etat_initial(CO.ALPHA, tmp_path)
    CO.traiter_fill(CO.ALPHA, etat, _fill(), tmp_path, now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"])          # ouvre SOL
    r = CO.traiter_fill(CO.ALPHA, etat, _fill(dir="Close Long", signe=-1, hash="c2"),
                        tmp_path, now_ms=now + 5000, lecteur_l2=_l2_at(now + 5000), token=etat["token"])                        # leader clôt (start absent)
    assert r and r.get("fermeture") and r["fermeture"]["raison"] == "LEADER_A_CLOS"
    assert CO.charger_store(CO.ALPHA, tmp_path)["ouvertes"] == {}


def test_reduce_proportionnel_close_total_flip(tmp_path):
    _setup(tmp_path)
    now = 1_000_000_000_500.0
    etat = CO.etat_initial(CO.ALPHA, tmp_path)
    CO.traiter_fill(CO.ALPHA, etat, _fill(sz=20), tmp_path, now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"])   # ouvre SOL (leader long 20)
    notional0 = CO.charger_store(CO.ALPHA, tmp_path)["ouvertes"]["SOL"]["notional_usd"]
    # REDUCE : le leader vend 5 sur 20 (start=20) -> réduit la copie de 25 %
    r = CO.traiter_fill(CO.ALPHA, etat, _fill(dir="Close Long", signe=-1, sz=5, start_position=20.0, hash="r1"),
                        tmp_path, now_ms=now + 1000, lecteur_l2=_l2_at(now + 1000), token=etat["token"])
    assert r["reduction"]["raison"] == "LEADER_A_REDUIT" and round(r["reduction"]["fraction"], 2) == 0.25
    notional1 = CO.charger_store(CO.ALPHA, tmp_path)["ouvertes"]["SOL"]["notional_usd"]
    assert notional1 < notional0                                    # copie réduite proportionnellement
    # CLOSE : le leader vend le reste (15 sur 15) -> ferme tout
    r2 = CO.traiter_fill(CO.ALPHA, etat, _fill(dir="Close Long", signe=-1, sz=15, start_position=15.0, hash="c1"),
                         tmp_path, now_ms=now + 2000, lecteur_l2=_l2_at(now + 2000), token=etat["token"])
    assert r2["fermeture"]["raison"] == "LEADER_A_CLOS" and CO.charger_store(CO.ALPHA, tmp_path)["ouvertes"] == {}


def test_flip_ferme_et_reamorce(tmp_path):
    _setup(tmp_path)
    now = 1_000_000_000_500.0
    etat = CO.etat_initial(CO.ALPHA, tmp_path)
    CO.traiter_fill(CO.ALPHA, etat, _fill(sz=20), tmp_path, now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"])   # long 20
    # FLIP : le leader vend 30 (start=20) -> passe short 10 -> ferme la copie + réamorce l'agrégation
    r = CO.traiter_fill(CO.ALPHA, etat, _fill(dir="Close Long", signe=-1, sz=30, start_position=20.0, hash="f1"),
                        tmp_path, now_ms=now + 1000, lecteur_l2=_l2_at(now + 1000), token=etat["token"])
    assert r["fermeture"]["raison"] == "LEADER_A_FLIP" and r.get("flip") is True
    assert ("0xV", "SOL") in etat["agg"] and etat["agg"][("0xV", "SOL")]["sens"] == -1   # résidu short réamorcé


def test_probe_exclut_les_coins_alpha(tmp_path):
    _setup(tmp_path)
    # SOL est dans ALPHA (gelé) ; on le met AUSSI dans la table PROBE -> il doit être EXCLU côté PROBE
    (tmp_path / "runtime" / "data" / "copy_prelim_probe.json").write_text(json.dumps(
        {**_DATEE, "table": {"SOL": {"edge_brut_bps": 40.0, "horizon_ms": 3.6e6, "stop_bps": 40.0},
                   "DOT": {"edge_brut_bps": 40.0, "horizon_ms": 3.6e6, "stop_bps": 40.0}}}))
    tp = CO.charger_table(CO.PROBE, tmp_path)
    assert "SOL" not in tp and "DOT" in tp                          # anti-double-comptage : SOL réservé à ALPHA


def test_auto_kill_expectancy_negative(tmp_path):
    _setup(tmp_path)
    etat = CO.etat_initial(CO.ALPHA, tmp_path)
    ch = CO.config_hash_courant(CO.ALPHA, tmp_path)
    # 10 CLOSE perdants SOUS LA CONFIG COURANTE (config_hash courant) -> auto-KILL de la config courante
    led = tmp_path / "runtime" / "data" / "exploratory_paper_ledger.jsonl"
    led.write_text("\n".join(json.dumps({"evt": "CLOSE", "realized_usd": -0.5, "notional_usd": 60.0,
                                          "config_hash": ch, "trigger_version": "v1"}) for _ in range(10)))
    assert CO.cohorte_active(CO.ALPHA, tmp_path, config_hash=ch) is False
    r = CO.traiter_fill(CO.ALPHA, etat, _fill(), tmp_path, now_ms=1e12, lecteur_l2=_l2_at(1e12), token=etat["token"])
    assert r and r.get("refus") == "COHORTE_EN_PAUSE_AUTO_KILL"


def test_legacy_cross_run_exclu_des_stats_courantes(tmp_path):
    """Les trades d'un ANCIEN run (ou autre trigger_version) sont LEGACY_CROSS_RUN : ils n'entrent PAS dans
    l'expectancy de la config courante et ne peuvent pas la mettre en pause."""
    _setup(tmp_path)
    led = tmp_path / "runtime" / "data" / "exploratory_paper_ledger.jsonl"
    # 10 perdants LEGACY (run ancien) + 0 courant -> config courante NON tuée (n_trades courant = 0)
    led.write_text("\n".join(json.dumps({"evt": "CLOSE", "realized_usd": -0.5, "notional_usd": 5.0,
                                          "run_id": "run-ANCIEN", "trigger_version": "v0"}) for _ in range(10)))
    ex = CO._expectancy(CO.ALPHA, tmp_path, run_id="run-COURANT", trigger_version="v1")
    assert ex["n_trades"] == 0 and ex["n_legacy_cross_run"] == 10                 # legacy (v0) compté à part, exclu
    assert CO.cohorte_active(CO.ALPHA, tmp_path, run_id="run-COURANT", trigger_version="v1") is True   # pas tuée par le legacy


def test_cycle_valide_traverse_un_redemarrage(tmp_path):
    """VALIDITÉ RUN-AGNOSTIQUE : un cycle OUVERT sous un run et FERMÉ sous un AUTRE (redémarrage) reste
    VALIDE — la validité tient à la trigger_version de l'OPEN, pas au processus. Les 2 run_id sont juste
    enregistrés pour l'audit."""
    _setup(tmp_path)
    led = tmp_path / "runtime" / "data" / "exploratory_paper_ledger.jsonl"
    led.write_text("\n".join(json.dumps({"evt": "CLOSE", "realized_usd": 0.02, "notional_usd": 10.0,
                                          "trigger_version": "v1", "cycle_id": f"cyc-{i}",
                                          "open_run_id": "run-A", "close_run_id": "run-B"}) for i in range(3)))
    ex = CO._expectancy(CO.ALPHA, tmp_path, trigger_version="v1")                  # aucun gate run_id
    assert ex["n_trades"] == 3 and ex["n_legacy_cross_run"] == 0                   # comptés malgré open_run != close_run
    assert ex["pnl_cumule_usd"] == 0.06


def test_entree_trop_tardive_refusee(tmp_path, monkeypatch):
    """ENTRÉE refusée si le délai TOTAL (fill->exécution paper) dépasse le plafond, même si l'âge à la
    décision passe le gate catch-up. (On rend le plafond minuscule pour le prouver.)"""
    _setup(tmp_path)
    monkeypatch.setattr(CO, "AGE_MAX_PAPER_FILL_MS", 100.0)
    now = 1_000_000_000_500.0
    etat = CO.etat_initial(CO.RAW_PROBE, tmp_path)
    r = CO.traiter_fill(CO.RAW_PROBE, etat, _fill(coin="DOGE", sz=3, px=150.0, ts_ms=now - 300), tmp_path,
                        now_ms=now, lecteur_l2=_l2_at(now), token=etat["token"])
    assert r and r.get("refus") == "ENTREE_TROP_TARDIVE"          # 300 ms > plafond 100 ms


def test_trigger_version_et_placebo_au_cycle_canonique(tmp_path):
    """OPEN+CLOSE estampillés trigger_version ; âge total journalisé ; placebo marché (BTC) -> alpha calculé."""
    _setup(tmp_path)
    now1 = 1_000_000_000_500.0
    (tmp_path / "runtime" / "data" / "hl_allmids.json").write_text(json.dumps(
        {"ts_ms": now1, "mids": {"BTC": 60000.0, "SOL": 150.0}}))
    etat = CO.etat_initial(CO.ALPHA, tmp_path, git_commit="deadbeef1234", transport_version="tport_test")
    o = CO.traiter_fill(CO.ALPHA, etat, _fill(coin="SOL", sz=20, px=150.0), tmp_path,
                        now_ms=now1, lecteur_l2=_l2_at(now1), token=etat["token"])
    assert o and o.get("ouverture") and o["age_at_paper_fill_ms"] is not None
    cyc = o["ouverture"]["meta"]["cycle_id"]
    ch = o["ouverture"]["meta"]["config_hash"]
    assert o["ouverture"]["meta"]["trigger_version"] == "v1" and cyc.startswith("cyc-") and ch.startswith("cfg-")
    assert o["ouverture"]["meta"]["placebo"]["mid_marche_open"] == 60000.0
    led = [json.loads(x) for x in (tmp_path / "runtime" / "data" / "exploratory_paper_ledger.jsonl").read_text().splitlines()]
    opn = [e for e in led if e["evt"] == "OPEN"][0]
    assert opn["trigger_version"] == "v1" and opn["age_at_paper_fill_ms"] is not None and opn["cycle_id"] == cyc
    # clôture au HORIZON sous un AUTRE run (redémarrage) : BTC baisse 1 % -> ret_marche/placebo/alpha calculés
    now2 = now1 + 3_600_001
    (tmp_path / "runtime" / "data" / "hl_allmids.json").write_text(json.dumps(
        {"ts_ms": now2, "mids": {"BTC": 59400.0, "SOL": 150.0}}))
    assert CO.gerer_exits(CO.ALPHA, tmp_path, now_ms=now2, lecteur_l2=_l2_at(now2), close_run_id="run-CLOSE")
    led2 = [json.loads(x) for x in (tmp_path / "runtime" / "data" / "exploratory_paper_ledger.jsonl").read_text().splitlines()]
    clo = [e for e in led2 if e["evt"] == "CLOSE"][0]
    assert clo["trigger_version"] == "v1" and clo["ret_marche_bps"] is not None
    assert clo["placebo_marche_bps"] is not None and clo["alpha_vs_marche_bps"] is not None
    assert clo["cycle_id"] == cyc and clo["close_run_id"] == "run-CLOSE"          # cycle_id persistant, 2 run_id
    assert clo["open_run_id"] == opn["open_run_id"] and clo["open_run_id"] != clo["close_run_id"]
    assert opn["config_hash"] == ch and clo["config_hash"] == ch                  # config_hash stampé OPEN + recopié CLOSE
    assert ch.startswith("cfg-") and len(ch) == 4 + 64                            # SHA-256 COMPLET (64 hex) au ledger
    assert opn["git_commit"] == "deadbeef1234" and clo["git_commit"] == "deadbeef1234"   # commit git audité À PART
    assert opn["transport_version"] == "tport_test" and clo["transport_version"] == "tport_test"   # transport hors config_hash


def test_config_hash_stable_et_change_si_config_change(tmp_path):
    """config_hash = empreinte des VRAIES valeurs : stable à config égale, DIFFÉRENT si on édite raw_trigger
    (floor/frac/plafond) même en gardant la même trigger_version. C'est la vraie clé immuable."""
    _setup(tmp_path)
    h1 = CO.config_hash_courant(CO.RAW_PROBE, tmp_path)
    assert h1.startswith("cfg-") and CO.config_hash_courant(CO.RAW_PROBE, tmp_path) == h1     # stable
    # on change une valeur du déclencheur SANS changer la variante -> le hash DOIT changer
    (tmp_path / "runtime" / "data" / "raw_trigger.json").write_text(json.dumps(
        {"variante": "v1", "floor_usd": 300.0, "frac_tvl": 0.002, "plafond_usd": 2000.0}))
    h2 = CO.config_hash_courant(CO.RAW_PROBE, tmp_path)
    assert h2 != h1                                                                # config réellement différente


def test_stats_separees_par_config_hash_sans_reclassement(tmp_path):
    """Les stats sont séparées par config_hash ; une AUTRE config est LEGACY (comptée à part), jamais reclassée."""
    _setup(tmp_path)
    led = tmp_path / "runtime" / "data" / "exploratory_paper_ledger.jsonl"
    lignes = [{"evt": "CLOSE", "realized_usd": 0.03, "notional_usd": 10.0, "config_hash": "cfg-AAA"} for _ in range(4)]
    lignes += [{"evt": "CLOSE", "realized_usd": -0.10, "notional_usd": 5.0, "config_hash": "cfg-OLD"} for _ in range(6)]
    led.write_text("\n".join(json.dumps(x) for x in lignes))
    ex = CO._expectancy(CO.ALPHA, tmp_path, config_hash="cfg-AAA")
    assert ex["n_trades"] == 4 and ex["n_legacy_cross_run"] == 6 and ex["pnl_cumule_usd"] == 0.12   # cfg-OLD exclu


def test_isolation_alpha_probe(tmp_path):
    _setup(tmp_path)
    # PROBE trade un coin HORS ALPHA (DOT), ses propres fichiers -> pas de pollution croisée
    (tmp_path / "runtime" / "data" / "copy_prelim_probe.json").write_text(json.dumps(
        {**_DATEE, "table": {"DOT": {"edge_brut_bps": 40.0, "horizon_ms": 3_600_000.0, "stop_bps": 40.0,
                                     "take_profit_bps": 60.0}}}))
    etat = CO.etat_initial(CO.PROBE, tmp_path)
    r = CO.traiter_fill(CO.PROBE, etat, _fill(coin="DOT", sz=5), tmp_path, now_ms=1e12, lecteur_l2=_l2_at(1e12), token=etat["token"])  # 750 ≥ 500
    assert r and r.get("ouverture") and r["ouverture"]["notional_usd"] <= 15.0              # notional PROBE tout petit
    assert not (tmp_path / "runtime" / "data" / "exploratory_paper_positions.json").exists()  # ALPHA intact


def test_le_compte_alpha_prend_son_capital_a_la_source_unique_du_contrat(tmp_path):
    """29/11/2026 : ALPHA affichait 300 USD alors que le contrat paper est de 100. Le capital ne se recopie pas."""
    from hl_observer.contrat_paper import PAPER_EQUITY_USD

    assert CO.ALPHA.budget_usd == PAPER_EQUITY_USD
    assert CO.ALPHA.max_positions * CO.ALPHA.notional_usd <= CO.ALPHA.budget_usd      # jamais plus exposé que le capital
    assert CO.ALPHA.notional_usd >= 10.0                                              # ordre minimal d'Hyperliquid
    store = CO.charger_store(CO.ALPHA, tmp_path)
    assert store["cash"] == PAPER_EQUITY_USD and store["ouvertes"] == {}
    # un compte créé sous l'ancien budget, sans position ni gain, se relit au capital du contrat : rien à migrer
    (tmp_path / "runtime" / "data").mkdir(parents=True)
    (tmp_path / "runtime" / "data" / "exploratory_paper_positions.json").write_text(
        '{"cash": 300.0, "ouvertes": {}, "realise_total_usd": 0.0}', encoding="utf-8")
    assert CO.charger_store(CO.ALPHA, tmp_path)["cash"] == PAPER_EQUITY_USD
