"""COHORTE EXPLORATORY_PAPER (décision Flo 23/07) — apprendre MAINTENANT, sans attendre une validation
OOS parfaite, mais SANS jamais tricher.

Différence avec l'allocateur strict (EXPERIMENTAL_PAPER, qui exige une config MESURÉE+GELÉE en OOS) :
la cohorte exploratoire OUVRE dès qu'un VRAI mouvement LIVE d'un vault RETENU est détecté ET que le coin
a un edge PRÉLIMINAIRE positif (descriptif, mesuré sur candles, PAS OOS), avec L2 <1 s, VWAP/profondeur,
coûts complets et sortie définie. Isolée : petit budget, notionals bornés par la profondeur, MAX 3
positions, PERTES PLAFONNÉES. Aucun signal synthétique, aucun trade forcé, aucune exécution réelle.

Ledger/budget/positions SÉPARÉS de tout le reste. Le PnL exploratoire ne se mélange jamais au live.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from hl_observer.contrat_paper import PAPER_EQUITY_USD
from hl_observer.experimental import moteur_paper as MP
from hl_observer.experimental.signaux import (
    _allmids,
    _carnet_l2_frais,
    _l2_pour_coin,
    _snapshots_bbo,
    signaux_vaults,
)
from hl_observer.strategies.active_scope import strategy_can_materialize

MODE = "EXPLORATORY_PAPER"
VERSION = "v1"
STORE_SCHEMA = "hypersmart.exploratory_paper_store.v2"
LEDGER_RELPATH = Path("runtime") / "data" / "exploratory_paper_ledger.jsonl"
POSITIONS_RELPATH = Path("runtime") / "data" / "exploratory_paper_positions.json"
STATUS_RELPATH = Path("runtime") / "data" / "exploratory_paper_status.json"
PRELIM_GELE_RELPATH = Path("runtime") / "data" / "copy_prelim_gele_v1.json"   # table GELÉE versionnée (prioritaire)
PRELIM_RELPATH = Path("runtime") / "data" / "copy_prelim_edge.json"          # table live (repli d'amorçage)

BUDGET_TOTAL_USD = PAPER_EQUITY_USD
MAX_GROSS_EXPOSURE_USD = PAPER_EQUITY_USD
MAX_POSITIONS = 3                 # au plus 3 positions ouvertes
NOTIONAL_CIBLE_USD = 60.0         # cible par position (bornée ensuite par la profondeur du L2)
STOP_BPS_DEFAUT = 20.0            # stop de repli (bps) si le coin n'a pas de risque calibré — JAMAIS 150 bps
HOLD_MAX_H_DEFAUT = 1.0           # sortie au plus tard après l'horizon (défini)
SEUIL_MOVE_EXPLO = 0.02           # exploratoire : seuil NAV plus bas (2 %) pour APPRENDRE de plus de moves live
N_CORE = 2                        # 2 vaults CORE (retenus stricts)
N_CHALLENGERS = 6                 # + jusqu'à 6 CHALLENGERS (bar plus souple, notional réduit)
NOTIONAL_CHALLENGER_FACTOR = 0.5  # les challengers ouvrent en plus PETIT (on apprend en risquant moins)
SCORES_RELPATH = Path("runtime") / "data" / "vaults_scores.json"


def tiers(root: Path) -> tuple[set[str], set[str]]:
    """(CORE, CHALLENGERS) depuis vaults_scores : CORE = retenus stricts (top 2) ; CHALLENGERS = suivants
    par composite passant une barre de SÉCURITÉ (âge/drawdown/copyabilité), jamais tout-venant. DENY-BY-
    DEFAULT reste : sans score, les deux ensembles sont vides."""
    try:
        d = json.loads((root / SCORES_RELPATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set(), set()
    classement = d.get("classement") or []
    core = [c["vault"] for c in classement if c.get("retenu")][:N_CORE]
    challengers: list[str] = []
    for c in classement:
        if c["vault"] in core:
            continue
        f = c.get("facteurs", {})
        if (float(f.get("anciennete_j") or 0) >= 45 and float(f.get("drawdown_pct") or 100) <= 45
                and float(f.get("copyabilite") or 0) >= 0.5):     # sécurité minimale (deny-by-default conservé)
            challengers.append(c["vault"])
        if len(challengers) >= N_CHALLENGERS:
            break
    return set(core), set(challengers)


def charger_table_prelim(root: Path) -> dict[str, dict]:
    """{coin: {edge_brut_bps, horizon_ms, net_bps, stop_bps, take_profit_bps}} — edge PRÉLIMINAIRE positif
    par coin, avec risque calibré. Priorité à la table GELÉE VERSIONNÉE (anti-réoptimisation : le forward
    ne se réoptimise jamais après coup) ; repli sur la table live seulement pour l'amorçage. Vide → la
    cohorte n'ouvre RIEN (deny-by-default, jamais forcé)."""
    for rel in (PRELIM_GELE_RELPATH, PRELIM_RELPATH):
        try:
            d = json.loads((root / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        t = {str(k).upper(): v for k, v in (d.get("table") or d).items() if isinstance(v, dict)}
        if t:
            return t
    return {}


def charger_store(root: Path) -> dict:
    path = root / POSITIONS_RELPATH
    if not path.exists():
        return {
            "schema": STORE_SCHEMA,
            "starting_capital_usd": BUDGET_TOTAL_USD,
            "max_gross_exposure_usd": MAX_GROSS_EXPOSURE_USD,
            "cash": BUDGET_TOTAL_USD,
            "ouvertes": {},
            "realise_total_usd": 0.0,
            "_capital_contract_verified": True,
        }
    try:
        store = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {"_state_error": "STORE_CORRUPT"}
    if not isinstance(store, dict):
        return {"_state_error": "STORE_SCHEMA_INVALID"}
    cash = store.get("cash")
    realized = store.get("realise_total_usd")
    opened = store.get("ouvertes")
    if (
        isinstance(cash, bool) or not isinstance(cash, (int, float)) or not math.isfinite(float(cash)) or cash < 0
        or isinstance(realized, bool) or not isinstance(realized, (int, float)) or not math.isfinite(float(realized))
        or not isinstance(opened, dict)
    ):
        return {"_state_error": "STORE_SCHEMA_INVALID"}
    store["_capital_contract_verified"] = (
        store.get("schema") == STORE_SCHEMA
        and store.get("starting_capital_usd") == BUDGET_TOTAL_USD
        and store.get("max_gross_exposure_usd") == MAX_GROSS_EXPOSURE_USD
    )
    if not store["_capital_contract_verified"]:
        store["_capital_contract_error"] = "CAPITAL_CONTRACT_UNVERIFIED"
        return store
    gross_open = 0.0
    for key, position in opened.items():
        if not isinstance(position, dict):
            return {"_state_error": "STORE_POSITION_SCHEMA_INVALID"}
        coin = position.get("coin")
        if (
            not isinstance(coin, str) or not coin.strip() or str(key).upper() != coin.upper()
            or position.get("moteur") != "copy_vault_explo"
            or position.get("type_pnl") != "directional"
            or isinstance(position.get("sens"), bool)
            or position.get("sens") not in (-1, 1)
            or not _fini(position.get("notional_usd")) or float(position["notional_usd"]) <= 0
            or not _fini(position.get("prix_entree")) or float(position["prix_entree"]) <= 0
            or not _fini(position.get("cout_entree_bps")) or float(position["cout_entree_bps"]) < 0
            or not _fini(position.get("edge_estime_bps"))
            or not _fini(position.get("ts_ouverture_ms")) or float(position["ts_ouverture_ms"]) < 0
            or not _fini(position.get("hold_h")) or float(position["hold_h"]) <= 0
            or not isinstance(position.get("meta"), dict)
        ):
            return {"_state_error": "STORE_POSITION_SCHEMA_INVALID"}
        gross_open += float(position["notional_usd"])
    if gross_open > MAX_GROSS_EXPOSURE_USD + 1e-9:
        return {"_state_error": "GROSS_EXPOSURE_CAP_BREACH"}
    return store


def _sauver(root: Path, store: dict) -> None:
    p = root / POSITIONS_RELPATH
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    durable_fields = {key: value for key, value in store.items() if not key.startswith("_")}
    tmp.write_text(json.dumps(durable_fields, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    tmp.replace(p)


def _ledger(root: Path, evt: dict) -> None:
    p = root / LEDGER_RELPATH
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**evt, "mode": MODE, "real_execution": False}, ensure_ascii=False) + "\n")


def _fini(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def admettre(
    sig: MP.Signal,
    store: dict,
    *,
    root: Path | None = None,
    now_ms: float | None = None,
) -> tuple[bool, str | None]:
    """Barème EXPLORATOIRE (apprendre) : edge net PRÉLIMINAIRE > 0, notional utile, 1 marché = 1 position,
    MAX 3 positions, budget. Pas de barre MIN_EDGE stricte (on apprend), mais JAMAIS un edge négatif."""
    if store.get("_state_error"):
        return False, str(store["_state_error"])
    if store.get("_capital_contract_verified") is not True:
        return False, str(store.get("_capital_contract_error") or "CAPITAL_CONTRACT_UNVERIFIED")
    if sig.moteur not in MP.STRATEGIE_PAR_MOTEUR:
        return False, "STRATEGY_UNKNOWN"
    family = MP.STRATEGIE_PAR_MOTEUR[sig.moteur]
    if not strategy_can_materialize(family):
        return False, f"DISABLED_BY_SCOPE:{family}"
    if sig.moteur != "copy_vault":
        return False, f"DISABLED_BY_SCOPE:{family}"
    if (
        not _fini(sig.notional_usd) or not _fini(sig.prix_entree)
        or float(sig.prix_entree) <= 0
        or not _fini(sig.cout_entree_bps) or float(sig.cout_entree_bps) < 0
        or not _fini(sig.edge_estime_bps) or not _fini(sig.sens)
        or sig.sens not in (-1, 1)
    ):
        return False, "SIGNAL_NON_MESURABLE"
    if sig.edge_estime_bps <= 0:
        return False, "EDGE_PRELIM_NON_POSITIF"
    if sig.notional_usd < 20.0:
        return False, "LIQUIDITE_INSUFFISANTE"
    if not _fini(store.get("cash")) or not _fini(store.get("realise_total_usd")):
        return False, "CAPITAL_STATE_UNMEASURABLE"
    opened = store.get("ouvertes")
    if not isinstance(opened, dict):
        return False, "CAPITAL_STATE_UNMEASURABLE"
    if sig.coin in store["ouvertes"]:
        return False, "DEJA_OUVERT"
    if len(opened) >= MAX_POSITIONS:
        return False, "LIMITE_3_POSITIONS"
    open_gross = 0.0
    open_entry_costs = 0.0
    open_unrealized = 0.0
    for position in opened.values():
        if not isinstance(position, dict):
            return False, "CAPITAL_POSITION_UNTRUSTED"
        notional = position.get("notional_usd")
        entry_cost_bps = position.get("cout_entree_bps")
        if (
            not _fini(notional) or float(notional) <= 0
            or not _fini(entry_cost_bps) or float(entry_cost_bps) < 0
        ):
            return False, "CAPITAL_POSITION_UNTRUSTED"
        open_gross += float(notional)
        open_entry_costs += float(notional) * float(entry_cost_bps) / 10_000.0
        if root is None or now_ms is None or not _fini(now_ms):
            return False, "POSITION_MARK_CONTEXT_REQUIRED"
        mark = _mark(root, str(position.get("coin") or ""), now_ms=float(now_ms))
        if not _fini(mark) or float(mark) <= 0:
            return False, "POSITION_MARK_UNAVAILABLE"
        mark_pnl = MP.pnl_courant_usd(position, mark=float(mark), now_ms=float(now_ms))
        if not _fini(mark_pnl):
            return False, "POSITION_PNL_UNMEASURABLE"
        open_unrealized += float(mark_pnl)
    incoming_cost = float(sig.notional_usd) * float(sig.cout_entree_bps) / 10_000.0
    current_equity = float(store["cash"]) + open_gross + open_unrealized
    exposure_budget = min(MAX_GROSS_EXPOSURE_USD, max(0.0, current_equity))
    remaining_exposure = exposure_budget - open_gross
    available_cash = float(store["cash"]) - open_entry_costs
    required_funds = float(sig.notional_usd) + incoming_cost
    if required_funds > available_cash + 1e-9 or required_funds > remaining_exposure + 1e-9:
        return False, "BUDGET_EPUISE"
    return True, None


def ouvrir(sig: MP.Signal, store: dict, root: Path, *, now_ms: float) -> dict:
    accepted, reason = admettre(sig, store, root=root, now_ms=now_ms)
    if not accepted:
        raise ValueError(f"EXPLORATORY_PAPER_ADMISSION_REFUSED:{reason or 'UNKNOWN'}")
    pos = {"coin": sig.coin, "moteur": "copy_vault_explo", "sens": sig.sens, "type_pnl": "directional",
           "notional_usd": sig.notional_usd, "prix_entree": sig.prix_entree, "ts_ouverture_ms": now_ms,
           "cout_entree_bps": sig.cout_entree_bps, "edge_estime_bps": sig.edge_estime_bps,
           "spread_bps": sig.spread_bps, "frais_bps": sig.frais_bps, "slippage_bps": sig.slippage_bps,
           "hold_h": sig.hold_h or HOLD_MAX_H_DEFAUT, "meta": dict(sig.meta)}
    store["ouvertes"][sig.coin] = pos
    store["cash"] = round(store["cash"] - sig.notional_usd, 6)
    _ledger(root, {"evt": "OPEN", "ts_ms": now_ms, **{k: pos[k] for k in
            ("coin", "sens", "notional_usd", "prix_entree", "cout_entree_bps", "edge_estime_bps")},
            "motif": sig.meta.get("note", "copy_vault_exploratoire"), "vault": sig.meta.get("vault")})
    _sauver(root, store)
    return pos


def sortir(pos: dict, store: dict, root: Path, *, prix_sortie: float, cout_sortie_bps: float,
           raison: str, now_ms: float, mae_bps: float | None = None, mfe_bps: float | None = None) -> dict:
    if not _fini(prix_sortie) or float(prix_sortie) <= 0:
        raise ValueError("EXPLORATORY_EXIT_PRICE_UNMEASURABLE")
    if not _fini(cout_sortie_bps) or float(cout_sortie_bps) < 0:
        raise ValueError("EXPLORATORY_EXIT_COST_UNMEASURABLE")
    realized = MP.pnl_courant_usd(pos, mark=prix_sortie, now_ms=now_ms) - cout_sortie_bps / 1e4 * pos["notional_usd"]
    realized = round(realized, 6)
    duree_ms = now_ms - float(pos.get("ts_ouverture_ms") or now_ms)
    store["ouvertes"].pop(pos["coin"], None)
    store["cash"] = round(store["cash"] + pos["notional_usd"] + realized, 6)
    store["realise_total_usd"] = round(store.get("realise_total_usd", 0.0) + realized, 6)
    _ledger(root, {"evt": "CLOSE", "ts_ms": now_ms, "coin": pos["coin"], "sens": pos["sens"],
                   "notional_usd": pos["notional_usd"], "prix_entree": pos["prix_entree"],
                   "prix_sortie": prix_sortie, "realized_usd": realized, "raison": raison,
                   "duree_ms": round(duree_ms), "mae_bps": mae_bps, "mfe_bps": mfe_bps,
                   "delai_detection_ms": pos.get("meta", {}).get("delai_detection_ms"),
                   "vault": pos.get("meta", {}).get("vault")})
    _sauver(root, store)
    return {"coin": pos["coin"], "realized_usd": realized, "raison": raison, "mae_bps": mae_bps, "mfe_bps": mfe_bps}


def _mark(root: Path, coin: str, *, now_ms: float, lecteur_l2=None) -> float | None:
    """Prix courant pour marquer/sortir : L2 <1 s (mid) prioritaire, sinon allMids frais."""
    l2 = _l2_pour_coin(coin, lecteur_l2=lecteur_l2, bbo=_snapshots_bbo(root),
                       carnet=_carnet_l2_frais(root, now_ms=now_ms), now_ms=now_ms)
    if l2:
        return (l2["hl_bid"] + l2["hl_ask"]) / 2.0
    return _allmids(root, now_ms=now_ms).get(coin)


def _raison_sortie(pos: dict, root: Path, *, now_ms: float, mark: float | None) -> tuple[str | None, float]:
    """Sortie DÉFINIE avec risque CALIBRÉ (rectif Flo : plus de stop fixe démesuré). (1) le LEADER a
    réduit/clos ; (2) STOP calibré = MAE_p75 du coin (excursion adverse en bps) ; (3) TAKE-PROFIT calibré
    = MFE_p50 ; (4) horizon. Le stop/TP sont en bps (proportionnés à l'edge), jamais un forfait absurde."""
    from hl_observer.experimental.runner import _etat_leader
    meta = pos.get("meta") or {}
    cout_sortie = float(pos.get("spread_bps") or 0.0) / 2.0 + float(pos.get("frais_bps") or 0.0) + float(pos.get("slippage_bps") or 0.0)
    # LOT14 P1/P2/P3 : _etat_leader classe le changement du leader depuis un snapshot COMPLET/FRAIS/postérieur.
    et = _etat_leader(pos, root, now_ms=now_ms)
    if et["action"] in ("REDUCE", "CLOSE", "FLIP_LONG_SHORT", "FLIP_SHORT_LONG"):
        return f"LEADER_{et['action']}", cout_sortie
    if mark is not None and pos.get("prix_entree"):
        # excursion BRUTE courante dans le sens de la position (bps)
        excursion_bps = pos["sens"] * (mark - pos["prix_entree"]) / pos["prix_entree"] * 1e4
        stop_bps = float(meta.get("stop_bps") or STOP_BPS_DEFAUT)
        tp_bps = meta.get("take_profit_bps")
        if excursion_bps <= -stop_bps:
            return "STOP_PERTE", cout_sortie
        if tp_bps and excursion_bps >= float(tp_bps):
            return "TAKE_PROFIT", cout_sortie
    horizon_ms = float(pos.get("hold_h") or HOLD_MAX_H_DEFAUT) * 3_600_000.0
    if (now_ms - float(pos.get("ts_ouverture_ms") or now_ms)) >= horizon_ms:
        return "HORIZON_ATTEINT", cout_sortie
    return None, cout_sortie


def _expectancy(root: Path) -> dict:
    """Expectancy des trades CLÔTURÉS (depuis le ledger) : n, winrate, gain/perte moyens, expectancy $ par
    trade, MAE/MFE moyens, délai fill→copie moyen. Vide si aucun trade clos."""
    try:
        closes = [
            json.loads(line)
            for line in (root / LEDGER_RELPATH).read_text(encoding="utf-8", errors="ignore").splitlines()
            if line.strip()
        ]
    except OSError:
        return {"n_trades": 0}
    closes = [c for c in closes if c.get("evt") == "CLOSE"]
    if not closes:
        return {"n_trades": 0}
    pnls = [float(c.get("realized_usd") or 0.0) for c in closes]
    gains = [p for p in pnls if p > 0]
    pertes = [p for p in pnls if p < 0]
    maes = [float(c["mae_bps"]) for c in closes if c.get("mae_bps") is not None]
    mfes = [float(c["mfe_bps"]) for c in closes if c.get("mfe_bps") is not None]
    delais = [float(c["delai_detection_ms"]) for c in closes if c.get("delai_detection_ms") is not None]
    n = len(pnls)
    return {"n_trades": n, "winrate_pct": round(len(gains) / n * 100, 1),
            "gain_moyen_usd": round(sum(gains) / len(gains), 4) if gains else 0.0,
            "perte_moyenne_usd": round(sum(pertes) / len(pertes), 4) if pertes else 0.0,
            "expectancy_usd_par_trade": round(sum(pnls) / n, 4),
            "mae_moyen_bps": round(sum(maes) / len(maes), 2) if maes else None,
            "mfe_moyen_bps": round(sum(mfes) / len(mfes), 2) if mfes else None,
            "delai_fill_copie_moyen_ms": round(sum(delais) / len(delais)) if delais else None}


def tick(root: str | Path = ".", *, now_ms: float | None = None, lecteur_l2=None) -> dict[str, Any]:
    """Un cycle EXPLORATOIRE : gère les sorties (leader/stop/horizon), détecte les mouvements LIVE des
    vaults retenus avec edge préliminaire positif, admet sous les limites (max 3, budget, stop) et OUVRE."""
    import time
    root = Path(root)
    now = float(now_ms if now_ms is not None else time.time() * 1000)
    store = charger_store(root)
    state_error = store.get("_state_error")
    if state_error or store.get("_capital_contract_verified") is not True:
        reason = str(state_error or store.get("_capital_contract_error") or "CAPITAL_CONTRACT_UNVERIFIED")
        status = {
            "mode": MODE,
            "version": VERSION,
            "tick_status": (
                "BLOCKED_CAPITAL_CONTRACT_UNVERIFIED" if not state_error
                else "BLOCKED_STORE_CORRUPT" if str(state_error).startswith("STORE_")
                else "BLOCKED_STORE_INVARIANT"
            ),
            "strategy_scope": "COPY_VAULT_ONLY",
            "economic_proof_allowed": False,
            "real_execution": False,
            "ts_ms": int(now),
            "budget_total_usd": BUDGET_TOTAL_USD,
            "positions_ouvertes": None,
            "open_positions": None,
            "realise_total_usd": None,
            "non_realise_usd": None,
            "equity_usd": None,
            "roi_cumulatif_pct": None,
            "n_coins_prelim_positifs": None,
            "refus_par_motif": {reason: 1},
            "fail_closed": True,
        }
        status_path = root / STATUS_RELPATH
        status_path.parent.mkdir(parents=True, exist_ok=True)
        status_path.write_text(json.dumps(status, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        return {"ouvertures": [], "fermetures": [], "refus_par_motif": {reason: 1}, "statut": status}
    table = charger_table_prelim(root)
    fermetures: list[dict] = []
    refus_sortie: list[dict[str, str]] = []
    for pos in list(store["ouvertes"].values()):
        mark = _mark(root, pos["coin"], now_ms=now, lecteur_l2=lecteur_l2)
        if mark is not None and pos.get("prix_entree"):           # MAE/MFE suivis en continu (rectif Flo)
            exc = pos["sens"] * (mark - pos["prix_entree"]) / pos["prix_entree"] * 1e4
            pos["mae_bps"] = round(min(pos.get("mae_bps", 0.0), exc), 3)
            pos["mfe_bps"] = round(max(pos.get("mfe_bps", 0.0), exc), 3)
        raison, cout = _raison_sortie(pos, root, now_ms=now, mark=mark)
        if raison:
            if not _fini(mark) or float(mark) <= 0:
                refus_sortie.append({"coin": str(pos.get("coin") or ""), "motif": "SORTIE_PRIX_NON_OBSERVE"})
                continue
            fermetures.append(sortir(pos, store, root, prix_sortie=float(mark), cout_sortie_bps=cout,
                                     raison=raison, now_ms=now, mae_bps=pos.get("mae_bps"),
                                     mfe_bps=pos.get("mfe_bps")))
    _sauver(root, store)                                           # persiste les MAE/MFE mis à jour
    core, challengers = tiers(root)                               # CORE (2) + CHALLENGERS (≤6)
    sigs, refus = signaux_vaults(root, now_ms=now, lecteur_l2=lecteur_l2, edge_par_coin=table,
                                 seuil_move=SEUIL_MOVE_EXPLO, retenus=core | challengers)
    ouvertures: list[dict] = []
    from collections import Counter
    motifs = Counter(r["motif"] for r in refus)
    motifs.update(r["motif"] for r in refus_sortie)
    for sig in sigs:
        vault = sig.meta.get("vault")
        tier = "CORE" if vault in core else ("CHALLENGER" if vault in challengers else "?")
        if tier == "CHALLENGER":                                  # challengers : notional PLUS PETIT (on apprend)
            sig.notional_usd = round(sig.notional_usd * NOTIONAL_CHALLENGER_FACTOR, 2)
            sig.pnl_attendu_usd = round(sig.pnl_attendu_usd * NOTIONAL_CHALLENGER_FACTOR, 4)
        sig.meta["tier"] = tier
        ok, motif = admettre(sig, store, root=root, now_ms=now)
        if ok:
            ouvertures.append(ouvrir(sig, store, root, now_ms=now))
        else:
            motifs[motif] += 1
    # PnL/equity liquidable maintenant
    non_realise_total = 0.0
    non_realise_mesurable = True
    for pos in store["ouvertes"].values():
        mark = _mark(root, pos["coin"], now_ms=now, lecteur_l2=lecteur_l2)
        if _fini(mark) and float(mark) > 0:
            non_realise_total += MP.pnl_courant_usd(pos, mark=float(mark), now_ms=now)
        else:
            non_realise_mesurable = False
    gross_open = sum(float(p["notional_usd"]) for p in store["ouvertes"].values())
    non_realise = round(non_realise_total, 4) if non_realise_mesurable else None
    equity = (
        round(float(store["cash"]) + gross_open + non_realise_total, 4)
        if non_realise_mesurable else None
    )
    st = {"mode": MODE, "version": VERSION, "real_execution": False, "ts_ms": int(now),
          "strategy_scope": "COPY_VAULT_ONLY", "economic_proof_allowed": False,
          "budget_total_usd": BUDGET_TOTAL_USD, "cash": store["cash"], "positions_ouvertes": len(store["ouvertes"]),
          "realise_total_usd": store.get("realise_total_usd", 0.0), "non_realise_usd": non_realise,
          "equity_usd": equity,
          "roi_cumulatif_pct": round((equity - BUDGET_TOTAL_USD) / BUDGET_TOTAL_USD * 100, 3)
          if equity is not None else None,
          "equity_status": "MEASURED" if equity is not None else "UNMEASURABLE_MISSING_POSITION_MARK",
          "ouvertures_ce_tick": len(ouvertures), "n_coins_prelim_positifs": len(table),
          "expectancy": _expectancy(root), "refus_par_motif": dict(motifs),
          "positions": [{"coin": p["coin"], "sens": p["sens"], "notional_usd": p["notional_usd"],
                         "prix_entree": p["prix_entree"], "vault": p.get("meta", {}).get("vault"),
                         "edge_prelim_bps": p["edge_estime_bps"], "mae_bps": p.get("mae_bps"),
                         "mfe_bps": p.get("mfe_bps"), "delai_detection_ms": p.get("meta", {}).get("delai_detection_ms")}
                        for p in store["ouvertes"].values()]}
    p = root / STATUS_RELPATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ouvertures": ouvertures, "fermetures": fermetures, "refus_par_motif": dict(motifs), "statut": st}


__all__ = ["tick", "admettre", "ouvrir", "sortir", "charger_store", "charger_table_prelim",
           "BUDGET_TOTAL_USD", "MAX_POSITIONS", "STOP_BPS_DEFAUT", "MODE"]
