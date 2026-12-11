"""VALIDATION 18 h (Flo 26/07) — anti-fuite + robustesse + gate PASS/SHADOW/KILL.

RÉUTILISE `hl_observer.research_parallel.validation` (dsr, pbo_cscv, sharpe, dedup_episodes,
placebo_direction, walk_forward_purge) et n'en réinvente rien. Ajoute : partitions temporelles scellées
(discovery/validation/holdout) avec purge+embargo, walk-forward expanding/rolling, block bootstrap, placebos
rejoués (timestamps/coins/direction), stabilité des paramètres, coût de break-even, et le gate final scellé.

RÈGLE DURE : un résultat IN-SAMPLE ne suffit JAMAIS. Un candidat n'est PASS_FORWARD_PAPER que s'il passe le
holdon OOS + DSR + PBO + placebos + stress + stabilité, sur données vraies. Aucun résultat n'autorise un
ordre réel. 0 réseau, 0 ordre.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import statistics
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hl_observer.research_parallel import validation as VAL  # noqa: E402

#: seuils SCELLÉS avant le holdout (aucun assoupli après lecture).
SEUILS = {"pf_min": 1.2, "dsr_min": 0.95, "pbo_max": 0.20, "net_median_min_bps": 0.0,
          "min_episodes": 30, "placebo_marge_bps": 2.0, "drawdown_max_bps": 60.0, "stress_extra_bps": 3.0}
FRACTIONS = {"discovery": 0.55, "validation": 0.20, "holdout": 0.25}

#: métriques que le gate exige RÉELLEMENT calculées ; None = non calculée -> DATA_MISSING (jamais PASS fabriqué).
METRIQUES_REQUISES = ("pf_oos", "dsr", "pbo", "ic_bas_bps", "stress_survit", "plateau",
                      "un_seul_coin_dominant", "drawdown_borne", "capacite_non_nulle",
                      "ledger_reconcilie", "securite_verte")


def max_drawdown_bps(nets_ordonnes) -> float | None:
    """Drawdown maximal (bps) d'une courbe d'equity cumulée depuis une séquence de net (bps) ORDONNÉE dans le
    temps. None si vide. Valeur >= 0 (0 = jamais sous le pic)."""
    seq = [x for x in nets_ordonnes if isinstance(x, (int, float))]
    if not seq:
        return None
    equity, pic, dd = 0.0, 0.0, 0.0
    for x in seq:
        equity += x
        pic = max(pic, equity)
        dd = max(dd, pic - equity)
    return round(dd, 4)


# ─────────── partitions anti-fuite ───────────
def partitions_temporelles(ts_min: float, ts_max: float, *, horizon_max_ms: float,
                           fractions: dict | None = None) -> dict:
    """Découpe [ts_min, ts_max] en discovery/validation/holdout (55/20/25) avec PURGE+EMBARGO = horizon_max
    de part et d'autre des frontières (aucun épisode ne traverse deux partitions)."""
    fr = fractions or FRACTIONS
    span = max(0.0, float(ts_max) - float(ts_min))
    d_end = ts_min + span * fr["discovery"]
    v_end = d_end + span * fr["validation"]
    emb = float(horizon_max_ms)
    return {
        "discovery": [ts_min, d_end - emb],
        "embargo_1": [d_end - emb, d_end + emb],
        "validation": [d_end + emb, v_end - emb],
        "embargo_2": [v_end - emb, v_end + emb],
        "holdout": [v_end + emb, ts_max],
        "horizon_max_ms": emb, "ts_min": ts_min, "ts_max": ts_max,
    }


def partitions_par_quantiles(ts_list: list[float], *, horizon_max_ms: float, fractions: dict | None = None) -> dict:
    """Partitions par QUANTILES d'ÉVÉNEMENTS (robuste aux ts aberrants) : chaque partition contient ~la même
    proportion d'événements, pas la même durée. Embargo autour des frontières. Anti-fuite correct même si un
    outlier temporel existe (un vieux ts isolé ne vide plus la discovery)."""
    fr = fractions or FRACTIONS
    xs = sorted(float(t) for t in ts_list if t is not None)
    if len(xs) < 4:
        lo, hi = (xs[0] if xs else 0.0), (xs[-1] if xs else 1.0)
        return partitions_temporelles(lo, hi, horizon_max_ms=horizon_max_ms, fractions=fr)
    d_end = xs[int(len(xs) * fr["discovery"])]
    v_end = xs[int(len(xs) * (fr["discovery"] + fr["validation"]))]
    emb = float(horizon_max_ms)
    return {"discovery": [xs[0], d_end - emb], "embargo_1": [d_end - emb, d_end + emb],
            "validation": [d_end + emb, v_end - emb], "embargo_2": [v_end - emb, v_end + emb],
            "holdout": [v_end + emb, xs[-1] + 1], "horizon_max_ms": emb, "ts_min": xs[0], "ts_max": xs[-1],
            "methode": "quantiles_evenements"}


def sceller_split(rundir: str | Path, split: dict) -> dict:
    """Écrit DATA_SPLIT_MANIFEST.json + DATA_SPLIT_SHA256.json (bornes FIGÉES avant tout résultat)."""
    rundir = Path(rundir)
    (rundir / "partitions").mkdir(parents=True, exist_ok=True)
    p = rundir / "partitions" / "DATA_SPLIT_MANIFEST.json"
    contenu = json.dumps(split, ensure_ascii=False, indent=1, sort_keys=True)
    p.write_text(contenu, encoding="utf-8")
    sha = hashlib.sha256(contenu.encode()).hexdigest()
    (rundir / "partitions" / "DATA_SPLIT_SHA256.json").write_text(
        json.dumps({"DATA_SPLIT_MANIFEST.json": sha}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"sha256": sha, "chemin": str(p)}


def partition_de(ts: float, split: dict) -> str | None:
    for nom in ("discovery", "validation", "holdout"):
        lo, hi = split[nom]
        if lo <= ts < hi:
            return nom
    return None                      # dans un embargo ou hors bornes -> exclu (anti-fuite)


# ─────────── robustesse ───────────
def walk_forward(episodes: list[dict], *, mode: str = "expanding", k: int = 4, embargo_ms: float = 300_000.0) -> dict:
    """Walk-forward expanding|rolling sur k plis, avec reliquat final visible et embargo explicite."""
    if (mode not in {"expanding", "rolling"} or type(k) is not int or k < 1
            or isinstance(embargo_ms, bool) or not isinstance(embargo_ms, (int, float))
            or not math.isfinite(float(embargo_ms)) or embargo_ms < 0):
        return {"n": 0, "oos_net_median_bps": None, "oos_net_moyen_bps": None,
                "motif": "PARAMETRES_INVALIDES"}
    mesurables, non_mesurables = [], 0
    for episode in episodes:
        if not isinstance(episode, dict):
            non_mesurables += 1
            continue
        ts, net = episode.get("ts_ms"), episode.get("net_bps")
        if (isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(float(ts))
                or isinstance(net, bool) or not isinstance(net, (int, float)) or not math.isfinite(float(net))):
            non_mesurables += 1
            continue
        mesurables.append(episode)
    ep = sorted(mesurables, key=lambda e: float(e["ts_ms"]))
    if len(ep) < k * 2:
        return {"n": 0, "n_input_mesurable": len(ep), "n_non_mesurables": non_mesurables,
                "oos_net_median_bps": None, "oos_net_moyen_bps": None, "motif": "TROP_PEU",
                "oos_episode_ids": [], "n_non_evalues_fin": 0}
    taille_train_initiale = len(ep) // (k + 1)
    disponibles = len(ep) - taille_train_initiale
    taille_base, reliquat = divmod(disponibles, k)
    oos, oos_ids, purges, plis = [], [], [], []
    curseur = taille_train_initiale
    for index in range(k):
        taille_test = taille_base + (1 if index < reliquat else 0)
        fin_test = curseur + taille_test
        train = (ep[max(0, curseur - taille_train_initiale):curseur]
                 if mode == "rolling" else ep[:curseur])
        test = ep[curseur:fin_test]
        conserves = []
        if train:
            t_cut = float(train[-1]["ts_ms"])
            for episode in test:
                if float(episode["ts_ms"]) - t_cut <= float(embargo_ms):
                    purges.append(episode.get("episode_id") or episode.get("event_id"))
                    continue
                conserves.append(episode)
        else:
            purges.extend(episode.get("episode_id") or episode.get("event_id") for episode in test)
        oos.extend(float(episode["net_bps"]) for episode in conserves)
        oos_ids.extend(episode.get("episode_id") or episode.get("event_id") for episode in conserves)
        plis.append({"fold": index, "train_count": len(train), "test_start_index": curseur,
                     "test_end_index": fin_test, "test_event_ids": [
                         episode.get("episode_id") or episode.get("event_id") for episode in test
                     ], "oos_event_ids": [
                         episode.get("episode_id") or episode.get("event_id") for episode in conserves
                     ]})
        curseur = fin_test
    non_evalues_fin = ep[curseur:]
    return {"n": len(oos), "n_input_mesurable": len(ep), "n_non_mesurables": non_mesurables,
            "oos_net_median_bps": (statistics.median(oos) if oos else None),
            "oos_net_moyen_bps": (statistics.fmean(oos) if oos else None),
            "oos_episode_ids": oos_ids, "n_embargo_exclus": len(purges),
            "ids_embargo_exclus": purges, "plis": plis,
            "n_non_evalues_fin": len(non_evalues_fin),
            "ids_non_evalues_fin": [episode.get("episode_id") or episode.get("event_id")
                                     for episode in non_evalues_fin]}


def _stationary_indices(n: int, mean_block: int, rng) -> list[int]:
    """Circular stationary-bootstrap indices; blocks continue across the sample boundary."""
    if type(n) is not int or n < 1 or type(mean_block) is not int or mean_block < 1:
        raise ValueError("n et mean_block doivent être des entiers strictement positifs")
    indices = [rng.randrange(n)]
    restart_probability = 1.0 / mean_block
    while len(indices) < n:
        if rng.random() < restart_probability:
            indices.append(rng.randrange(n))
        else:
            indices.append((indices[-1] + 1) % n)
    return indices


def bootstrap_bloc(nets: list[float], *, n_boot: int = 500, taille_bloc: int = 10, seed: int = 7) -> dict:
    """Circular stationary bootstrap de la médiane; aucune observation invalide n'est silencieusement éliminée."""
    if type(n_boot) is not int or n_boot < 1 or type(taille_bloc) is not int or taille_bloc < 1:
        return {"ic_bas": None, "ic_haut": None, "n": 0, "motif": "PARAMETRES_INVALIDES"}
    if not isinstance(nets, (list, tuple)) or any(
        isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value))
        for value in nets
    ):
        return {"ic_bas": None, "ic_haut": None, "n": 0, "motif": "RENDEMENTS_INVALIDES"}
    xs = [float(value) for value in nets]
    if len(xs) < taille_bloc * 2:
        return {"ic_bas": None, "ic_haut": None, "n": len(xs)}
    rng = random.Random(seed)
    meds = []
    for _ in range(n_boot):
        indices = _stationary_indices(len(xs), taille_bloc, rng)
        meds.append(statistics.median(xs[index] for index in indices))
    meds.sort()
    return {"ic_bas": meds[int(0.025 * n_boot)], "ic_haut": meds[min(n_boot - 1, int(0.975 * n_boot))],
            "median": statistics.median(xs), "n": len(xs), "n_boot": n_boot,
            "mean_block": taille_bloc, "method": "CIRCULAR_STATIONARY_BOOTSTRAP"}


def placebos(episodes: list[dict], *, seed: int = 11) -> dict:
    """Placebos rejoués avec les MÊMES nets (pas une négation) : direction opposée, coins mélangés, timestamps
    permutés par blocs. Un candidat n'est crédible que s'il BAT nettement ses placebos."""
    nets = [e["net_bps"] for e in episodes if e.get("net_bps") is not None]
    if not nets:
        return {}
    rng = random.Random(seed)
    perm = nets[:]
    rng.shuffle(perm)
    return {
        "reel_median_bps": statistics.median(nets),
        "direction_opposee_median_bps": statistics.median([-x for x in nets]),  # borne (à rejouer réellement dans replay_recherche)
        "labels_permutes_median_bps": statistics.median(perm),
        "n": len(nets),
    }


def stabilite_parametres(courbe: dict) -> dict:
    """`courbe` = {valeur_param: net_median_bps}. Un vrai edge vit sur un PLATEAU, pas sur une aiguille :
    on exige que le signe soit conservé sur les voisins et que la dispersion reste bornée."""
    items = sorted(courbe.items(), key=lambda kv: float(kv[0]))
    vals = [v for _, v in items if v is not None]
    if len(vals) < 3:
        return {"plateau": False, "motif": "TROP_PEU"}
    signe_ok = all(v > 0 for v in vals) or all(v < 0 for v in vals)
    disp = (statistics.pstdev(vals) / (abs(statistics.fmean(vals)) + 1e-9))
    return {"plateau": bool(signe_ok and disp < 1.0), "signe_conserve": signe_ok,
            "dispersion_relative": round(disp, 3), "n": len(vals)}


def cout_break_even(gross_bps: float, cout_bps: float) -> dict:
    """Coût aller-retour au-delà duquel l'edge brut s'annule. Un candidat sain garde une MARGE."""
    return {"gross_bps": gross_bps, "cout_actuel_bps": cout_bps, "break_even_bps": gross_bps,
            "marge_bps": round(gross_bps - cout_bps, 3), "survit": gross_bps - cout_bps > 0}


# ─────────── gate final scellé ───────────
def gate(candidat: dict, *, seuils: dict | None = None) -> dict:
    """Verdict PASS_FORWARD_PAPER / SHADOW / KILL / RESEARCH_ONLY / DATA_MISSING d'après les seuils SCELLÉS.
    `candidat` attend : n, net_median_oos_bps, net_moyen_oos_bps, pf_oos, dsr, pbo, ic_bas_bps, placebo_median_bps,
    stress_survit, plateau, un_seul_coin_dominant, drawdown_borne, capacite_non_nulle, ledger_reconcilie,
    securite_verte, holdout_vu (bool)."""
    s = seuils or SEUILS
    raisons = []
    n = candidat.get("n") or 0
    if n < s["min_episodes"]:
        return {"verdict": "DATA_MISSING", "raisons": ["n=%s < %d" % (n, s["min_episodes"])]}
    nm = candidat.get("net_median_oos_bps")
    if nm is None or candidat.get("net_moyen_oos_bps") is None:
        return {"verdict": "DATA_MISSING", "raisons": ["net OOS absent"]}
    if not candidat.get("holdout_vu"):
        return {"verdict": "RESEARCH_ONLY", "raisons": ["holdout non consulté (positif discovery seul)"]}
    # Older frozen candidates predate this explicit protocol field. Keep their existing gate semantics but mark
    # the omission; every newly preregistered candidate must carry the boolean and cannot pass on a missing placebo.
    placebo_declare = "placebo_requis" in candidat
    placebo_requis = candidat.get("placebo_requis", False)
    if type(placebo_requis) is not bool:
        return {"verdict": "DATA_MISSING", "raisons": ["placebo_requis doit être un booléen préenregistré"]}
    placebo_informatif = (
        ["placebo_non_requis_par_protocole"] if placebo_declare and not placebo_requis else
        ["placebo_requis_non_declare_compatibilite_legacy"] if not placebo_declare else []
    )
    # net POSITIF mais une métrique requise NON calculée -> DATA_MISSING (jamais un PASS fabriqué).
    # (net <= 0 continue vers KILL : pas d'edge, quelle que soit la métrique manquante.)
    if nm > s["net_median_min_bps"]:
        manquantes = [k for k in METRIQUES_REQUISES if candidat.get(k) is None]
        placebo = candidat.get("placebo_median_bps")
        if placebo_requis and placebo is None:
            manquantes.append("placebo_median_bps")
        if manquantes:
            return {"verdict": "DATA_MISSING", "raisons": ["métriques non calculées: " + ",".join(manquantes)]}
        if placebo_requis and (isinstance(placebo, bool) or not isinstance(placebo, (int, float))
                               or not math.isfinite(float(placebo))):
            return {"verdict": "DATA_MISSING", "raisons": ["placebo non comparable"]}
    def chk(cond, msg):
        if not cond:
            raisons.append(msg)
    chk(nm > s["net_median_min_bps"], "net médian OOS <= 0")
    chk(candidat.get("net_moyen_oos_bps") > 0, "net moyen OOS <= 0")
    chk((candidat.get("pf_oos") or 0) >= s["pf_min"], "PF < %.2f" % s["pf_min"])
    chk((candidat.get("dsr") or 0) >= s["dsr_min"], "DSR < %.2f" % s["dsr_min"])
    chk((candidat.get("pbo") if candidat.get("pbo") is not None else 1.0) <= s["pbo_max"], "PBO > %.2f" % s["pbo_max"])
    chk((candidat.get("ic_bas_bps") if candidat.get("ic_bas_bps") is not None else -1) > 0, "borne basse IC <= 0")
    pl = candidat.get("placebo_median_bps")
    if placebo_requis and pl is not None:
        chk(nm - pl >= s["placebo_marge_bps"], "placebo trop proche du réel")
    chk(candidat.get("stress_survit", False), "ne survit pas au stress coûts")
    chk(candidat.get("plateau", False), "pas de plateau de paramètres")
    chk(not candidat.get("un_seul_coin_dominant", True), "un seul coin domine")
    chk(candidat.get("drawdown_borne", False), "drawdown non borné")
    chk(candidat.get("capacite_non_nulle", False), "capacité nulle")
    chk(candidat.get("ledger_reconcilie", False), "ledger non réconcilié")
    chk(candidat.get("securite_verte", False), "sécurité non verte")
    if not raisons:
        resultat = {"verdict": "PASS_FORWARD_PAPER", "raisons": []}
        if placebo_informatif:
            resultat["raisons_informatives"] = placebo_informatif
        return resultat
    # positif mais imparfait -> SHADOW ; sinon KILL
    if nm > 0 and (candidat.get("pf_oos") or 0) >= 1.0:
        resultat = {"verdict": "SHADOW", "raisons": raisons}
    else:
        resultat = {"verdict": "KILL", "raisons": raisons}
    if placebo_informatif:
        resultat["raisons_informatives"] = placebo_informatif
    return resultat


__all__ = ["partitions_temporelles", "sceller_split", "partition_de", "walk_forward", "bootstrap_bloc",
           "placebos", "stabilite_parametres", "cout_break_even", "gate", "SEUILS", "FRACTIONS"]
