"""Champion / challenger PAPER du moteur de decouverte (27/11/2026) : promotion, derive, invalidation, retour arriere.

Le champion par defaut est ``AUCUN_TRADE`` : ne rien faire est la reference a battre, jamais une absence de reference.
Un candidat GELE par une campagne n'est juge QUE sur des decisions posterieures a son gel (le suivi), d'un leader deja
suivi a cet instant, et denouees au moment de l'evaluation. Regles fixees ici, avant toute mesure :

  * INVALIDE si, apres au moins 10 jours de suivi, la borne haute de l'IC95 du net journalier est < 0 ;
  * INVALIDE si le test de Page-Hinkley detecte une DERIVE (le net de suivi decroche de la moyenne qui a fait geler) ;
  * PROMU si au moins 30 jours de suivi, borne basse de l'IC95 > 0, retenu par Benjamini-Hochberg (q = 0,10) parmi
    TOUS les challengers actifs, et meilleur que le champion en place sur les memes jours (ecart journalier apparie) ;
  * un champion invalide revient a ``AUCUN_TRADE``; un precedent n'est jamais restaure sans revalidation courante.

Rien n'est jamais applique au moteur : la sortie est une RECOMMANDATION PAPER ; le cliquet labo -> moteur reste
``copy_vault_champion_deploye`` et la main de Florent.

Les recus du depot sont EMIS, pas reecrits : ``forward_freeze_receipt`` (aucune decision de suivi anterieure au gel)
et ``champion_drift_receipt`` (moyenne de suivi contre la moyenne qui a fait geler), de ``copy_vault_scientific_controls``.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

from hl_observer.backtesting import copy_vault_decouverte as D
from hl_observer.backtesting.copy_vault_scientific_controls import (
    champion_drift_receipt,
    forward_freeze_receipt,
)

SCHEMA_LEGACY = "hypersmart.copy_vault_champion_challenger.v1"
SCHEMA = "hypersmart.copy_vault_champion_challenger.v2"
AUCUN_TRADE = "AUCUN_TRADE"
INVALIDE_APRES_JOURS = 10
PH_DELTA_ECARTS = 0.25          # marge toleree, en ecarts-types de reference
PH_LAMBDA_ECARTS = 5.0          # seuil d'alarme, en ecarts-types de reference


def etat_initial() -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "champion": AUCUN_TRADE,
        "research_leader": None,
        "pile_champions": [],
        "challengers": {},
        "journal": [],
    }


def _normaliser_etat(etat: Mapping[str, Any], *, ts_ms: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Migrate old statistical champions to research-only status; executable champion stays no-trade."""
    nouvel = json.loads(json.dumps(etat))
    if nouvel.get("schema") not in (SCHEMA_LEGACY, SCHEMA):
        raise ValueError("unsupported Copy-Vault challenger state schema")
    if not isinstance(nouvel.get("challengers"), dict) or not isinstance(nouvel.get("journal"), list):
        raise ValueError("invalid Copy-Vault challenger state")
    nouvel.setdefault("pile_champions", [])
    nouvel.setdefault("research_leader", None)
    if not isinstance(nouvel["pile_champions"], list):
        raise ValueError("invalid Copy-Vault champion history")

    events: list[dict[str, Any]] = []
    current = nouvel.get("champion", AUCUN_TRADE)
    legacy_ids = {
        key for key, candidate in nouvel["challengers"].items()
        if isinstance(candidate, dict) and candidate.get("etat") == "CHAMPION"
    }
    if isinstance(current, str) and current != AUCUN_TRADE:
        legacy_ids.add(current)
    for candidate_id in sorted(legacy_ids):
        candidate = nouvel["challengers"].get(candidate_id)
        if isinstance(candidate, dict):
            if candidate.get("etat") == "CHAMPION":
                candidate["etat"] = "SUIVI"
            candidate["economic_validation"] = {
                "verdict": "MORE_DATA",
                "economically_proven": False,
                "reason": "EXECUTABLE_100_USD_REPLAY_REQUIRED",
            }
            nouvel["research_leader"] = candidate_id
        events.append({
            "ts_ms": int(ts_ms),
            "evenement": "CHAMPION_RECLASSIFIED_RESEARCH_ONLY",
            "id": candidate_id,
            "economic_verdict": "MORE_DATA",
            "raison": "EXECUTABLE_100_USD_REPLAY_REQUIRED",
        })
    nouvel["champion"] = AUCUN_TRADE
    nouvel["schema"] = SCHEMA
    return nouvel, events


def perimer_challengers(etat: Mapping[str, Any], *, sources: str, ts_ms: int) -> dict[str, Any]:
    """Un challenger gele sur d'AUTRES sources (autre table de decisions, autre regle d'entree) n'est plus le meme
    candidat : ses references ne valent plus. Il est GARDE sous ``<id>@<anciennes sources>`` avec l'etat
    ``PERIME_SOURCES`` (rien n'est efface) et sa place est liberee pour un nouveau gel. Le champion n'est pas touche."""
    nouvel, migration_events = _normaliser_etat(etat, ts_ms=ts_ms)
    nouvel["journal"].extend(migration_events)
    for cle, c in list(nouvel["challengers"].items()):
        if c.get("etat") in ("GELE", "SUIVI") and c.get("sources") != sources:
            c["etat"], c["raison"] = "PERIME_SOURCES", f"gele sur {c.get('sources') or 'sources-v1'}, sources actuelles {sources}"
            nouvel["challengers"][f"{cle}@{c.get('sources') or 'sources-v1'}"] = nouvel["challengers"].pop(cle)
            nouvel["journal"].append({"ts_ms": int(ts_ms), "evenement": "PERIME_SOURCES", "id": cle,
                                      "jours_juges": c.get("suivi", {}).get("n_jours", 0)})
    return nouvel


def enregistrer_geles(etat: Mapping[str, Any], geles: Sequence[Mapping[str, Any]], *, gel_ms: int,
                      campagne: str, methode_version: int, palier: str = "CANDIDAT",
                      sources: str | None = None) -> dict[str, Any]:
    """Ajoute les nouveaux gels. Un candidat DEJA gele garde sa date d'origine (son suivi ne repart jamais de zero)."""
    nouvel, migration_events = _normaliser_etat(etat, ts_ms=gel_ms)
    nouvel["journal"].extend(migration_events)
    for g in geles:
        if g["id"] in nouvel["challengers"]:
            continue
        e = g.get("selection") or g.get("exploration") or {}
        nouvel["challengers"][g["id"]] = {
            "id": g["id"], "direction": g["direction"], "horizon_h": int(g["horizon_h"]),
            "predicats": [list(p) for p in g["predicats"]], "gel_ms": int(gel_ms), "campagne": campagne,
            "methode_version": int(methode_version), "etat": "GELE",
            "reference_moyenne_bps": e.get("moyenne_bps"), "reference_ecart_bps": e.get("ecart_bps"),
            "dsr_au_gel": g.get("dsr"), "palier": palier, "sources": sources}
        nouvel["journal"].append({"ts_ms": int(gel_ms), "evenement": "GEL", "id": g["id"], "campagne": campagne,
                                  "palier": palier})
    return nouvel


def page_hinkley(x: Sequence[float], *, reference: float, ecart: float) -> dict[str, Any]:
    """Alarme de baisse de moyenne : m_t = somme(x - reference + delta), alarme si max(m) - m_t > lambda."""
    if not x or not (isinstance(ecart, (int, float)) and math.isfinite(ecart) and ecart > 0) or reference is None:
        return {"alarme": False, "statistique": None}
    delta, lam = PH_DELTA_ECARTS * ecart, PH_LAMBDA_ECARTS * ecart
    m, haut, stat, jour_alarme = 0.0, 0.0, 0.0, None
    for i, v in enumerate(x):
        m += float(v) - float(reference) + delta
        haut = max(haut, m)
        stat = haut - m
        if stat > lam and jour_alarme is None:
            jour_alarme = i
    return {"alarme": jour_alarme is not None, "statistique": stat, "jour_alarme": jour_alarme, "seuil": lam}


def masque_de_suivi(table: pd.DataFrame, challenger: Mapping[str, Any], *, now_ms: int) -> np.ndarray:
    """Décisions observées après gel; un agrégat est daté à sa disponibilité, pas à son premier fill."""
    if not len(table):
        return np.zeros(0, dtype=bool)
    h = int(challenger["horizon_h"])
    t_decision = D.temps_disponibilite_ms(table)
    suivi = table["entree_suivi"].to_numpy(dtype=np.int64)
    sortie = table["entree"].to_numpy(dtype=np.int64) + h * D.HEURE_MS
    valeurs = table[f"net_{challenger['direction']}_{h}h"].to_numpy(dtype=float)
    direct = D.masque_observation_directe(table)
    return (D.masque_cellule(table, challenger) & (t_decision > int(challenger["gel_ms"])) & (suivi > 0)
            & (t_decision >= suivi)
            & (sortie <= int(now_ms)) & np.isfinite(valeurs) & direct)


def serie_de_suivi(table: pd.DataFrame, challenger: Mapping[str, Any], *, now_ms: int) -> tuple[np.ndarray, np.ndarray]:
    """Net journalier du challenger sur ses decisions de SUIVI."""
    if not len(table):
        return np.array([], dtype=np.int64), np.array([])
    m = masque_de_suivi(table, challenger, now_ms=now_ms)
    valeurs = table[f"net_{challenger['direction']}_{int(challenger['horizon_h'])}h"].to_numpy(dtype=float)
    return D.serie_journaliere(valeurs, table["jour"].to_numpy(dtype=np.int64), pd.factorize(table["unit"])[0], m)


def evaluer(etat: Mapping[str, Any], table: pd.DataFrame, *, now_ms: int,
            config: D.DecouverteConfig | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Update research surveillance; statistical event studies never create an economic champion."""
    config = config or D.DecouverteConfig()
    nouvel, evenements = _normaliser_etat(etat, ts_ms=now_ms)
    series: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    actifs = [c for c in nouvel["challengers"].values() if c["etat"] in ("GELE", "SUIVI", "CHAMPION")]
    for c in actifs:
        jours, x = serie_de_suivi(table, c, now_ms=now_ms)
        series[c["id"]] = (jours, x)
        c["suivi"] = D.resumer(x, config)
        c["derive"] = page_hinkley(x.tolist(), reference=c.get("reference_moyenne_bps"),
                                   ecart=c.get("reference_ecart_bps"))
        t_suivi = D.temps_disponibilite_ms(table)[masque_de_suivi(table, c, now_ms=now_ms)] if len(table) else []
        c["recus"] = {
            "forward_freeze": forward_freeze_receipt([{"signal_ts_ms": int(t)} for t in t_suivi],
                                                    freeze_ts_ms=int(c["gel_ms"])),
            "champion_drift": champion_drift_receipt([float(c["reference_moyenne_bps"])] if c.get("reference_moyenne_bps") is not None else [],
                                                      x.tolist()),
        }
        n, ic = c["suivi"].get("n_jours", 0), c["suivi"].get("ic95")
        raison = None
        if n >= INVALIDE_APRES_JOURS and ic and ic[1] < 0:
            raison = f"perd en suivi : IC95 [{ic[0]:+.1f} ; {ic[1]:+.1f}] bps sur {n} jours"
        elif n >= INVALIDE_APRES_JOURS and c["derive"]["alarme"]:
            raison = f"derive (Page-Hinkley) au jour {c['derive']['jour_alarme']} du suivi"
        if raison:
            c["etat"], c["raison"] = "INVALIDE", raison
            evenements.append({"ts_ms": int(now_ms), "evenement": "INVALIDATION", "id": c["id"], "raison": raison})
            if nouvel.get("research_leader") == c["id"]:
                nouvel["research_leader"] = None
                evenements.append({
                    "ts_ms": int(now_ms),
                    "evenement": "RESEARCH_LEADER_INVALIDATED",
                    "id": c["id"],
                    "economic_champion": AUCUN_TRADE,
                })
        elif c["etat"] == "GELE" and n > 0:
            c["etat"] = "SUIVI"
    # Forward event-study eligibility only queues a candidate for the canonical
    # executable replay. Its bps/day series is not a $100 portfolio result.
    candidats = [c for c in nouvel["challengers"].values() if c["etat"] in ("GELE", "SUIVI")]
    p = {c["id"]: c["suivi"]["p_un_cote"] for c in candidats if "p_un_cote" in c.get("suivi", {})}
    retenus = D.benjamini_hochberg(p, D.GARDE_FOUS["q_fdr"]) if p else set()
    eligibles = []
    for c in candidats:
        s = c.get("suivi", {})
        if (c["id"] in retenus and s.get("n_jours", 0) >= D.GARDE_FOUS["forward_min_jours"]
                and s.get("ic95") and s["ic95"][0] > 0
                and _bat_le_champion(c, nouvel, series, config)):
            eligibles.append(c)
    if eligibles:
        gagnant = max(eligibles, key=lambda c: (c["suivi"]["ic95"][0], c["id"]))
        nouvel["research_leader"] = gagnant["id"]
        gagnant["economic_validation"] = {
            "verdict": "MORE_DATA",
            "economically_proven": False,
            "reason": "EXECUTABLE_100_USD_REPLAY_REQUIRED",
            "forward_event_study_days": int(gagnant["suivi"].get("n_jours") or 0),
        }
        evenements.append({
            "ts_ms": int(now_ms),
            "evenement": "EXECUTABLE_REPLAY_REQUIRED",
            "id": gagnant["id"],
            "research_only": True,
            "economic_verdict": "MORE_DATA",
        })
    nouvel["journal"].extend(evenements)
    nouvel["recommandation_paper"] = {
        "champion": AUCUN_TRADE,
        "research_leader": nouvel.get("research_leader"),
        "economic_verdict": "MORE_DATA",
        "economically_proven": False,
        "applique_au_moteur": False,
        "raison": "Étude événementielle seulement : replay exécutable du portefeuille de 100 USD requis avant tout champion.",
        "evalue_a_ms": int(now_ms)}
    return nouvel, evenements


def _bat_le_champion(c: Mapping[str, Any], etat: Mapping[str, Any], series: Mapping[str, Any],
                     config: D.DecouverteConfig) -> bool:
    """Contre AUCUN_TRADE : la borne basse > 0 suffit. Contre un champion : ecart journalier APPARIE, borne basse > 0."""
    champion = etat["champion"]
    if champion == AUCUN_TRADE:
        return True
    if champion not in series:
        return False
    jc, xc = series[c["id"]]
    jh, xh = series[champion]
    communs, ic, ih = np.intersect1d(jc, jh, return_indices=True)
    if communs.size < D.GARDE_FOUS["forward_min_jours"]:
        return False
    r = D.resumer(xc[ic] - xh[ih], config)
    return bool(r.get("ic95") and r["ic95"][0] > 0)


__all__ = ["AUCUN_TRADE", "SCHEMA", "enregistrer_geles", "etat_initial", "evaluer", "masque_de_suivi", "page_hinkley",
           "perimer_challengers", "serie_de_suivi"]
