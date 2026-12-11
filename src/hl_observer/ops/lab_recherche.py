"""[LAB α] RECHERCHE intelligente du meilleur PnL NET CopyVault. Chaque candidat est rejoué par le CHEMIN
CANONIQUE UNIQUE (MegaCablage) — jamais un moteur parallèle. Stratégie : grille LARGE d'abord, élimination rapide,
approfondissement des zones prometteuses, CACHE déterministe (aucune reconfig retestée), REPRISE via checkpoint
(un run interrompu ne recommence pas). Pour chaque candidat : IS/OOS/FORWARD, stress ADVERSE_P95/P99 (coûts
majorés), PLACEBO (signaux inversés
→ doit ~s'annuler), puis métriques + gate de promotion dur. Aucune donnée synthétique n'entre dans le verdict
(le caller passe des événements RÉELS). 0 réseau, 0 ordre réel.
"""
from __future__ import annotations

import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD, PAPER_EQUITY_USD
from hl_observer.mega_cablage.pipeline import MegaCablage
from hl_observer.mega_cablage.replay_driver import separer_par_episodes
from hl_observer.mega_cablage.runner import _EquityMap
from hl_observer.ops import lab_metriques as M
from hl_observer.paper_trading import latency_truth as _LT
from hl_observer.research import search_space as _espace_versionne  # AUD-088 : hachage VERSIONNÉ de l'espace

ESPACE_DEFAUT = {
    "notional_max": [25.0, 50.0, 100.0],
    "fee_bps": [2.5, 4.5],
    "min_fill_ratio": [0.5, 0.85],
}
_COPY_VAULT_SEARCH_KEYS = frozenset(ESPACE_DEFAUT)
_PAUSED_SEARCH_KEYS = frozenset({"seuil_edge_cross_venue_bps", "module"})
# item 12 : sévérité de QUEUE croissante (P95 = queue modérée, P99 = queue extrême). Ce n'est PAS un
# multiplicateur de fee_bps : il pondère les composantes de MARCHÉ (spread/latence/slippage/adverse).
_SEVERITE_ADVERSE = {"ADVERSE_P95": 1.0, "ADVERSE_P99": 1.9}

# AUD-093 : modèle de STRESS latence (paramètres de COÛT du sur-coût adverse). Centralisé ici pour être
# à la fois (a) l'unique source de vérité de `cout_adverse_bps` et (b) intégré à la CLÉ DE CACHE — ainsi
# tout changement de ce modèle de latence PÉRIME le cache au lieu de resservir un résultat obsolète.
_LATENCE_STRESS = {"delai_sec": 1.0, "coeff_bps_per_sec": 0.20, "cap_bps": 15.0}
_CACHE_SCHEMA_VERSION = "lab-alpha-cache-v3"


def _json_canonique(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                          allow_nan=False)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("identite de cache non canonique") from exc


@lru_cache(maxsize=1)
def _empreinte_code_recherche() -> str:
    """Bind cached decisions to the code that can change their economic meaning."""
    package = Path(__file__).resolve().parents[1]
    relative_paths = (
        Path(__file__).resolve(),
        package / "contrat_paper.py",
        package / "strategies" / "active_scope.py",
        package / "mega_cablage" / "pipeline.py",
        package / "mega_cablage" / "copy_stage.py",
        package / "mega_cablage" / "event_admission.py",
        package / "mega_cablage" / "netting_routing_stage.py",
        package / "mega_cablage" / "risk_stage.py",
        package / "mega_cablage" / "fill_ledger_stage.py",
        package / "mega_cablage" / "replay_driver.py",
        package / "simulation" / "orderbook_execution_simulator.py",
        package / "simulation" / "paper_ledger.py",
        package / "simulation" / "fee_model.py",
        package / "ops" / "lab_metriques.py",
    )
    digest = hashlib.sha256(_CACHE_SCHEMA_VERSION.encode("ascii"))
    for path in relative_paths:
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise RuntimeError(f"DEPENDANCE_CACHE_INLISIBLE:{path.name}") from exc
        digest.update(path.name.encode("utf-8"))
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def empreinte_espace_defaut(espace: dict[str, list] | None = None) -> str:
    """AUD-088 : IDENTITÉ VERSIONNÉE de l'espace de recherche du moteur adaptatif. Empreinte STABLE et
    DÉTERMINISTE (clés ET valeurs triées) qui CHANGE dès que l'espace change. Réutilise le hachage
    versionné de `search_space` (l'espace adaptatif est un espace d'EXÉCUTION : notional/fee/fill/seuil),
    ce qui câble ce module jusqu'ici orphelin et donne une identité inter-modules stable."""
    espace = _espace_copy_vault(ESPACE_DEFAUT if espace is None else espace)
    jetons = [f"{k}={','.join(sorted(str(x) for x in espace[k]))}" for k in sorted(espace)]
    return _espace_versionne.hash_espace({"execution": jetons})


def _espace_copy_vault(espace: dict[str, list]) -> dict[str, list]:
    inconnues = set(espace) - _COPY_VAULT_SEARCH_KEYS - _PAUSED_SEARCH_KEYS
    if inconnues:
        raise ValueError(f"parametres de recherche CopyVault inconnus: {sorted(inconnues)}")
    actif = {key: list(espace[key]) for key in _COPY_VAULT_SEARCH_KEYS if key in espace}
    manquantes = _COPY_VAULT_SEARCH_KEYS - set(actif)
    if manquantes:
        raise ValueError(f"parametres de recherche CopyVault manquants: {sorted(manquantes)}")
    for key, valeurs in actif.items():
        if not valeurs:
            raise ValueError(f"espace de recherche vide: {key}")
        if any(isinstance(value, bool) for value in valeurs):
            raise ValueError(f"booléen interdit dans l'espace {key}")
        try:
            numeriques = [float(value) for value in valeurs]
        except (TypeError, ValueError) as exc:
            raise ValueError(f"valeur non numérique dans l'espace {key}") from exc
        if any(not math.isfinite(value) for value in numeriques):
            raise ValueError(f"valeur non finie dans l'espace {key}")
        if key == "notional_max" and any(not 0 < value <= MAX_GROSS_EXPOSURE_USD for value in numeriques):
            raise ValueError(f"notional_max doit rester dans ]0, {MAX_GROSS_EXPOSURE_USD:.2f}] USD")
        if key == "fee_bps" and any(value < 0 for value in numeriques):
            raise ValueError("fee_bps doit être non négatif")
        if key == "min_fill_ratio" and any(not 0 < value <= 1 for value in numeriques):
            raise ValueError("min_fill_ratio doit rester dans ]0, 1]")
    return actif


def _config_copy_vault(config: dict[str, Any]) -> dict[str, Any]:
    try:
        actif = {key: config[key] for key in sorted(_COPY_VAULT_SEARCH_KEYS)}
    except KeyError as exc:
        raise ValueError(f"parametre CopyVault manquant: {exc.args[0]}") from exc
    for key, value in actif.items():
        if isinstance(value, bool):
            raise ValueError(f"booléen interdit dans le paramètre {key}")
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"parametre CopyVault non numérique: {key}") from exc
        if not math.isfinite(number):
            raise ValueError(f"parametre CopyVault non fini: {key}")
        if key == "notional_max" and not 0 < number <= MAX_GROSS_EXPOSURE_USD:
            raise ValueError(f"notional_max doit rester dans ]0, {MAX_GROSS_EXPOSURE_USD:.2f}] USD")
        if key == "fee_bps" and number < 0:
            raise ValueError("fee_bps doit être non négatif")
        if key == "min_fill_ratio" and not 0 < number <= 1:
            raise ValueError("min_fill_ratio doit rester dans ]0, 1]")
    return actif


def cout_adverse_bps(config: dict[str, Any], *, niveau: str, spread_bps: float | None = None,
                     delai_sec: float | None = None) -> dict[str, Any]:
    """Sur-coût adverse RÉEL (item 12), en bps, EN PLUS des frais de base — jamais un simple fee_bps×1.5.
    Compose des composantes DISTINCTES et mesurables/majorées : demi-spread, latence causale
    (latency_truth, STRESS_ONLY), slippage/profondeur, adverse selection. La sévérité de queue (P95<P99)
    pondère les composantes de marché. Missed/partial fills sont modélisés séparément (min_fill_ratio
    durci dans `_rejouer_adverse`). Gaps/reconnects/panne de venue : ajoutés depuis les métriques réelles
    du candidat quand elles existent (sinon documentés absents, jamais inventés).

    Le modèle de latence (delai/coeff/cap) provient de `_LATENCE_STRESS` — même source que la clé de cache."""
    fee = float(config.get("fee_bps", 2.5))
    demi_spread = float(spread_bps if spread_bps is not None else fee)     # défaut prudent ~ frais
    delai = float(_LATENCE_STRESS["delai_sec"] if delai_sec is None else delai_sec)
    lat = float(_LT.latence_scalaire_stress_bps(
        delai, coeff_bps_per_sec=float(_LATENCE_STRESS["coeff_bps_per_sec"]),
        cap_bps=float(_LATENCE_STRESS["cap_bps"])).get("latency_stress_bps") or 0.0)
    sev = _SEVERITE_ADVERSE.get(niveau, 1.0)
    slippage = 0.5 * fee * sev                     # slippage/profondeur croît avec la taille et la queue
    adverse_sel = 0.5 * demi_spread * sev          # sélection adverse (on se fait choisir aux pires prix)
    surcout = demi_spread * sev + lat * sev + slippage + adverse_sel
    return {"surcout_bps": round(surcout, 4), "fee_base_bps": round(fee, 4),
            "demi_spread_bps": round(demi_spread, 4), "latence_bps": round(lat, 4),
            "slippage_bps": round(slippage, 4), "adverse_selection_bps": round(adverse_sel, 4),
            "severite": sev, "niveau": niveau, "etiquette": "STRESS_ONLY"}


def _hash_donnees(evenements: list[dict[str, Any]]) -> str:
    """Hash every normalized replay input, including vault and availability provenance.

    List order is significant to the replay. Unsupported/non-finite values are rejected rather than
    collapsed into a printable representation that could collide with another causal input.
    """
    payload = _json_canonique(evenements)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _cle_cache(config: dict[str, Any], data_hash: str,
               latence: dict[str, Any] | None = None, *,
               leader_equity_defaut: Any = None,
               fractions: tuple[float, ...] = (0.6, 0.2, 0.2),
               min_episodes: int = 30,
               include_final_holdout: bool = True) -> str:
    """Key by all data, execution code, and evaluation choices that affect a verdict."""
    lat = _LATENCE_STRESS if latence is None else latence
    evaluation = {
        "cache_schema": _CACHE_SCHEMA_VERSION,
        "engine_sha256": _empreinte_code_recherche(),
        "config": _config_copy_vault(config),
        "data_sha256": data_hash,
        "latency_stress": lat,
        "leader_equity_default": leader_equity_defaut,
        "fractions": list(fractions),
        "min_episodes": min_episodes,
        "include_final_holdout": include_final_holdout,
    }
    return hashlib.sha256(_json_canonique(evaluation).encode("utf-8")).hexdigest()


def _nombre_fini(value: Any) -> bool:
    return (type(value) in (int, float)) and math.isfinite(float(value))


def _pire_resultat_stress(gauche: dict[str, Any], droite: dict[str, Any]) -> dict[str, Any]:
    """Choose the worse measurable stress result; never compare a status string to a number."""
    gauche_net = gauche.get("net")
    droite_net = droite.get("net")
    if not (_nombre_fini(gauche_net) and _nombre_fini(droite_net)):
        return {
            "net": M.UNMEASURABLE,
            "reconcilie": gauche.get("reconcilie") is True and droite.get("reconcilie") is True,
            "economic_evidence_complete": False,
        }
    return gauche if float(gauche_net) <= float(droite_net) else droite


def _capacite_historique(segments: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Report observed full-fill size only; historical holdout is never live-forward proof."""
    per_segment: dict[str, float] = {}
    snapshot_ids: dict[str, set[str]] = {}
    for label in ("OOS", "FORWARD"):
        candidates: list[tuple[float, str]] = []
        for row in segments.get(label, {}).get("execution_evidence", []):
            if not isinstance(row, dict) or row.get("execute") is not True or row.get("replay_safe") is not True:
                continue
            requested = row.get("requested_notional")
            filled = row.get("filled_notional")
            ratio = row.get("fill_ratio")
            snapshot_id = row.get("snapshot_id")
            if not (_nombre_fini(requested) and _nombre_fini(filled) and _nombre_fini(ratio)):
                continue
            requested_f, filled_f, ratio_f = float(requested), float(filled), float(ratio)
            if (requested_f <= 0 or filled_f <= 0 or ratio_f < 0.999999
                    or filled_f + 1e-8 < requested_f or not isinstance(snapshot_id, str) or not snapshot_id):
                continue
            candidates.append((requested_f, snapshot_id))
        if candidates:
            per_segment[label] = max(value for value, _ in candidates)
            snapshot_ids[label] = {identity for _, identity in candidates}
    enough_segments = set(per_segment) == {"OOS", "FORWARD"}
    independent_snapshots = (enough_segments
                             and not (snapshot_ids["OOS"] & snapshot_ids["FORWARD"]))
    historical_value = min(per_segment.values()) if enough_segments and independent_snapshots else M.UNMEASURABLE
    return {
        "capacity_usd": historical_value,
        "status": "HISTORICAL_ONLY" if historical_value != M.UNMEASURABLE else M.UNMEASURABLE,
        "segment_max_full_fill_usd": per_segment,
        "independent_snapshots": independent_snapshots,
        "forward_causal_verified": False,
        "reason": "NO_VERIFIED_LIVE_FORWARD_RECEIPT",
    }


def _episodes_portefeuille_clos(trace: list[dict[str, Any]], equity_depart: float) -> tuple[list[float], bool]:
    """Count one return per flat-to-flat portfolio cycle; equity marks are not episodes."""
    nets: list[float] = []
    previous_equity = equity_depart
    episode_start: float | None = None
    for tick in trace:
        if not isinstance(tick, dict):
            return nets, False
        exposure = tick.get("exposition_brute")
        pnl = tick.get("pnl")
        equity = pnl.get("equity") if isinstance(pnl, dict) else None
        if (not _nombre_fini(exposure) or float(exposure) < 0
                or not _nombre_fini(equity)):
            return nets, False
        exposure_f, equity_f = float(exposure), float(equity)
        if episode_start is None and exposure_f > 1e-9:
            episode_start = previous_equity
        elif episode_start is not None and exposure_f <= 1e-9:
            nets.append(round(equity_f - episode_start, 8))
            episode_start = None
        previous_equity = equity_f
    return nets, episode_start is None


def _rejouer_riche(evenements: list[dict[str, Any]], *, config: dict[str, Any],
                   leader_equity_defaut: Any) -> dict[str, Any]:
    """Replay through MegaCablage; count only closed portfolio episodes and preserve fill evidence."""
    depart = PAPER_EQUITY_USD
    active_config = _config_copy_vault(config)
    pipe = MegaCablage(
        notre_equity=depart,
        notional_max=active_config["notional_max"],
        fee_bps=active_config["fee_bps"],
        min_fill_ratio=active_config["min_fill_ratio"],
        cross_venue_paper=False,
    )
    if evenements:
        pipe.traiter_replay(list(evenements), leader_equity_par_vault=_EquityMap({}, leader_equity_defaut))
    courbe = [depart] + [t["pnl"]["equity"] for t in pipe.trace]
    nets, episodes_closed = _episodes_portefeuille_clos(pipe.trace, depart)
    fills = [f for t in pipe.trace for f in t.get("fills", []) if f.get("execute")]
    execution_evidence = [f["execution_evidence"] for t in pipe.trace for f in t.get("fills", [])
                          if isinstance(f.get("execution_evidence"), dict)]
    missed = sum(1 for t in pipe.trace for f in t.get("fills", [])
                 if f.get("raison") in ("MISSED_FILL", "MORE_DATA"))
    notional = sum(float(f.get("filled_notional") or 0.0) for f in fills)
    contrib: dict[str, float] = {}
    for f in fills:
        coin = str(f.get("cle", "")).split("/")[-1]
        contrib[coin] = contrib.get(coin, 0.0) + float(f.get("filled_notional") or 0.0)
    pnl = pipe.executeur.pnl()
    ledger_positions = getattr(getattr(pipe.executeur, "ledger", None), "positions", {})
    ends_flat = not ledger_positions and episodes_closed
    economic_ok = pnl.get("economic_pnl_eligible") is True and ends_flat
    return {"net": round(pnl["equity"] - depart, 8) if economic_ok else M.UNMEASURABLE,
            "roi": round((pnl["equity"] - depart) / depart, 8) if economic_ok else M.UNMEASURABLE,
            "equity": pnl["equity"], "reconcilie": bool(pnl["reconcilie"]),
            "economic_evidence_complete": economic_ok,
            "closed_episode_evidence_complete": episodes_closed,
            "open_portfolio_episode": not episodes_closed,
            "economic_status": pnl.get("economic_status"),
            "unmeasured_execution_costs": pnl.get("unmeasured_execution_costs", []),
            "fees": pnl["fees"], "fills": len(fills), "missed": missed,
            "courbe_equity": courbe if economic_ok else [depart], "nets": nets if economic_ok else [],
            "notional_traite": notional, "contributions": contrib,
            "execution_evidence": execution_evidence,
            # Backward-compatible diagnostic field. This must stay exactly zero
            # because the paused family is disabled at pipeline construction.
            "cross_venue": 0}


def _rejouer_adverse(evenements: list[dict[str, Any]], *, config: dict[str, Any], niveau: str,
                     leader_equity_defaut: Any) -> dict[str, Any]:
    """Rejoue un segment sous STRESS ADVERSE réel : frais + sur-coût adverse composé (spread/latence/
    slippage/adverse selection) AJOUTÉ aux fees, et min_fill_ratio DURCI (modélise missed/partial fills
    et sélection adverse). item 12 : un vrai stress mesuré, jamais fee_bps×1.5."""
    comp = cout_adverse_bps(config, niveau=niveau)
    durcissement = 0.15 if niveau == "ADVERSE_P99" else 0.08
    cfg = {**config,
           "fee_bps": round(float(config["fee_bps"]) + comp["surcout_bps"], 6),
           "min_fill_ratio": min(1.0, float(config["min_fill_ratio"]) + durcissement)}
    r = _rejouer_riche(evenements, config=cfg, leader_equity_defaut=leader_equity_defaut)
    r["cout_adverse"] = comp
    return r


def evaluer_config(evenements: list[dict[str, Any]], config: dict[str, Any], *,
                   leader_equity_defaut: Any = None, fractions: tuple[float, ...] = (0.6, 0.2, 0.2),
                   min_episodes: int = 30, include_final_holdout: bool = True) -> dict[str, Any]:
    """Évalue un candidat : IS/OOS/FORWARD + ADVERSE_P95/P99 RÉELS appliqués séparément sur OOS ET FORWARD
    (item 12) + PLACEBO (signes inversés → l'edge doit disparaître). Retourne {config, segments, metriques,
    verdict, placebo_net}."""
    # item 14 : découpage par ÉPISODES INDIVISIBLES — aucune position/métaordre/épisode à cheval sur IS/OOS.
    segs_ev = separer_par_episodes(evenements, fractions=fractions)
    segments: dict[str, dict[str, Any]] = {}
    riche_is = None
    labels_selection = ("IS", "OOS", "FORWARD") if include_final_holdout else ("IS", "OOS")
    for lab in labels_selection:
        r = _rejouer_riche(segs_ev[lab], config=config, leader_equity_defaut=leader_equity_defaut)
        segments[lab] = r
        if lab == "IS":
            riche_is = r
    if not include_final_holdout:
        segments["FORWARD"] = {
            "net": M.UNMEASURABLE, "roi": M.UNMEASURABLE, "reconcilie": False,
            "economic_evidence_complete": False, "closed_episode_evidence_complete": False,
            "economic_status": M.UNMEASURABLE, "fees": M.UNMEASURABLE, "fills": 0,
            "missed": 0, "courbe_equity": [PAPER_EQUITY_USD], "nets": [],
            "notional_traite": 0.0, "contributions": {}, "execution_evidence": [],
            "cross_venue": 0,
        }
    # item 12 : le stress adverse s'applique SÉPARÉMENT sur OOS ET FORWARD (pas seulement IS). Le net
    # ADVERSE retenu = le PIRE des deux (min) : un edge doit survivre au stress hors-échantillon ET forward.
    for niveau in ("ADVERSE_P95", "ADVERSE_P99"):
        a_oos = _rejouer_adverse(segs_ev["OOS"], config=config, niveau=niveau,
                                 leader_equity_defaut=leader_equity_defaut)
        a_fwd = (_rejouer_adverse(segs_ev["FORWARD"], config=config, niveau=niveau,
                                  leader_equity_defaut=leader_equity_defaut)
                 if include_final_holdout else {
                     "net": M.UNMEASURABLE, "reconcilie": False,
                     "economic_evidence_complete": False,
                 })
        pire = _pire_resultat_stress(a_oos, a_fwd)
        segments[niveau] = {**pire, "net_oos": a_oos["net"], "net_forward": a_fwd["net"],
                            "economic_evidence_complete": (
                                a_oos.get("economic_evidence_complete") is True
                                and a_fwd.get("economic_evidence_complete") is True
                            ), "cout_adverse": a_oos.get("cout_adverse")}
        segments[f"{niveau}_OOS"] = a_oos
        segments[f"{niveau}_FORWARD"] = a_fwd
    # placebo : signes inversés -> l'edge réel doit disparaître.
    placebo_evs = [{**ev, "signe": -(ev.get("signe") or 0)} for ev in segs_ev["IS"]]
    placebo = _rejouer_riche(placebo_evs, config=config, leader_equity_defaut=leader_equity_defaut)
    capacity_evidence = _capacite_historique(segments)
    # Current FORWARD is a historical holdout. Its observed depth is diagnostic only and cannot
    # satisfy the live-paper capacity/forward proof required for promotion.
    capacite = M.UNMEASURABLE
    metriques = M.metriques_candidat(
        segments={k: {field: v.get(field) for field in ("net", "roi", "net_oos", "net_forward")}
                  for k, v in segments.items()},
        nets_episodes=riche_is["nets"], courbe_equity=riche_is["courbe_equity"],
        notional_traite=riche_is["notional_traite"], equity_finale=riche_is["equity"],
        fees=riche_is["fees"], contributions_coin=riche_is["contributions"],
        capacite=capacite, reconcilie=all(segments[s]["reconcilie"] for s in ("IS", "OOS", "FORWARD")),
        placebo_net=placebo["net"], economic_evidence_complete=all(
            segments[s]["economic_evidence_complete"] for s in ("IS", "OOS", "FORWARD")),
        forward_evidence_verified=False, capacity_evidence_verified=False,
        closed_episode_evidence_complete=riche_is["closed_episode_evidence_complete"])
    verdict = M.verdict_promotion(metriques, min_episodes=min_episodes)
    return {"config": config,
            "segments": {k: {"net": v["net"], "roi": v.get("roi"), "fills": v.get("fills"),
                             "missed": v.get("missed"), "net_oos": v.get("net_oos"),
                             "net_forward": v.get("net_forward")} for k, v in segments.items()},
            "metriques": metriques, "verdict": verdict, "placebo_net": placebo["net"],
            "cross_venue": riche_is["cross_venue"],
            "forward_evidence_type": "HISTORICAL_HOLDOUT",
            "capacity_evidence": capacity_evidence}


def _grille(espace: dict[str, list]) -> list[dict[str, Any]]:
    espace = _espace_copy_vault(espace)
    cles = sorted(espace)
    combos: list[dict[str, Any]] = [{}]
    for c in cles:
        combos = [{**base, c: v} for base in combos for v in espace[c]]
    return combos


def rechercher(evenements: list[dict[str, Any]], *, espace: dict[str, list] | None = None,
               leader_equity_defaut: Any = None, budget: int = 64, checkpoint_path: str | Path | None = None,
               min_episodes: int = 30, fractions: tuple[float, ...] = (0.6, 0.2, 0.2),
               source: str = "REEL", on_eval: Any = None) -> dict[str, Any]:
    """Recherche large→fine avec cache/reprise. Élimine tôt les configs à net IS ≤ 0, approfondit les gagnantes.
    budget = nombre max d'évaluations. Retourne {evalues, caches, candidats(triés par net OOS+FORWARD), meilleur,
    verdict_global, source}. Aucun résultat fabriqué : source non-REELLE → verdict_global NON_ECONOMIQUE."""
    espace = espace or ESPACE_DEFAUT
    data_hash = _hash_donnees(evenements)
    cache: dict[str, dict[str, Any]] = {}
    if checkpoint_path and Path(checkpoint_path).is_file():
        for ligne in Path(checkpoint_path).read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(ligne)
                cache[row["cle"]] = row["res"]
            except (json.JSONDecodeError, KeyError):
                continue
    candidats: list[dict[str, Any]] = []
    evalues = 0
    caches = 0

    def _evaluer(cfg: dict[str, Any]) -> dict[str, Any]:
        nonlocal evalues, caches
        cle = _cle_cache(cfg, data_hash, leader_equity_defaut=leader_equity_defaut,
                         fractions=fractions, min_episodes=min_episodes,
                         include_final_holdout=False)
        if cle in cache:
            caches += 1
            return cache[cle]
        if evalues >= budget:
            return {"config": cfg, "verdict": "BUDGET_EPUISE", "segments": {}, "metriques": {}, "placebo_net": 0.0}
        res = evaluer_config(evenements, cfg, leader_equity_defaut=leader_equity_defaut,
                             min_episodes=min_episodes, fractions=fractions,
                             include_final_holdout=False)
        evalues += 1
        cache[cle] = res
        if checkpoint_path:
            with open(checkpoint_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"cle": cle, "res": res}) + "\n")
        return res

    coarse = _grille(espace)
    total_prevu = len(coarse)

    def _pousser(res: dict[str, Any]) -> None:
        candidats.append(res)
        if on_eval:
            on_eval({"res": res, "evalues": evalues, "caches": caches, "total_prevu": total_prevu,
                     "restantes": max(0, total_prevu - len(candidats))})

    prometteuses: list[dict[str, Any]] = []
    for cfg in coarse:
        if evalues >= budget:
            break
        res = _evaluer(cfg)
        _pousser(res)
        net_is = res.get("metriques", {}).get("net_pnl")
        if isinstance(net_is, (int, float)) and net_is > 0:
            prometteuses.append(cfg)                 # zone à approfondir
    # approfondissement : voisins de notional_max autour des configs gagnantes (borne au budget).
    for cfg in prometteuses:
        if evalues >= budget:
            break
        nm = float(cfg["notional_max"])
        voisins = [{**cfg, "notional_max": round(nm * facteur, 2)}
                   for facteur in (0.75, 1.25)
                   if 0 < nm * facteur <= MAX_GROSS_EXPOSURE_USD]
        total_prevu += len(voisins)
        for voisin in voisins:
            if evalues >= budget:
                break
            _pousser(_evaluer(voisin))

    candidats.sort(key=_score_selection, reverse=True)
    selected_for_holdout = candidats[0] if candidats and _score_selection(candidats[0]) > 0 else None
    if selected_for_holdout is not None:
        final_segments = separer_par_episodes(evenements, fractions=fractions)
        final_holdout = _rejouer_riche(
            final_segments["FORWARD"], config=selected_for_holdout["config"],
            leader_equity_defaut=leader_equity_defaut,
        )
        selected_for_holdout["historical_holdout"] = {
            "type": "HISTORICAL_HOLDOUT",
            "evaluated_after_selection": True,
            "used_for_selection": False,
            "net": final_holdout["net"],
            "roi": final_holdout["roi"],
            "fills": final_holdout["fills"],
            "economic_evidence_complete": final_holdout["economic_evidence_complete"],
        }
    promus = [c for c in candidats if c.get("verdict") == "PROMU"]
    meilleur = promus[0] if promus else (candidats[0] if candidats else None)
    if str(source).upper().startswith("SYNTH"):
        verdict_global = "NON_ECONOMIQUE_SYNTHETIQUE"
    elif promus:
        verdict_global = "POSITIF"
    elif any(isinstance(c.get("metriques", {}).get("net_pnl"), (int, float)) and
             c["metriques"]["net_pnl"] != 0 for c in candidats):
        verdict_global = "NEGATIF"
    else:
        verdict_global = "NON_MESURABLE"
    return {"evalues": evalues, "caches": caches, "n_candidats": len(candidats),
            "prometteuses": len(prometteuses), "candidats": candidats, "meilleur": meilleur,
            "verdict_global": verdict_global, "source": source, "data_hash": data_hash,
            "espace_hash": empreinte_espace_defaut(espace)}   # AUD-088 : identité versionnée de l'espace


__all__ = ["ESPACE_DEFAUT", "evaluer_config", "rechercher", "cout_adverse_bps", "empreinte_espace_defaut"]


def _score_selection(res: dict[str, Any]) -> float:
    """Rank on OOS only; never let the final historical holdout select its own winner."""
    metrics = res.get("metriques", {})
    oos = metrics.get("oos_net") if isinstance(metrics, dict) else None
    return float(oos) if _nombre_fini(oos) else -math.inf
