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

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

from hl_observer.backtesting import copy_vault_decouverte as D
from hl_observer.backtesting.copy_vault_decouverte_causal_features import _temps_numeriques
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


def _empreinte_configuration(config: D.DecouverteConfig) -> tuple[dict[str, Any], str]:
    """Retourne la configuration canonique du gel et son identité stable."""
    valeurs = config.as_dict()
    contenu = json.dumps(valeurs, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return valeurs, hashlib.sha256(contenu.encode("utf-8")).hexdigest()


def _configuration_gel(challenger: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Vérifie que la configuration archivée est présente et correspond à son empreinte."""
    valeurs = challenger.get("configuration_gel")
    empreinte = challenger.get("configuration_gel_sha256")
    if not isinstance(valeurs, Mapping) or not isinstance(empreinte, str):
        return None, "CONFIGURATION_NON_VERIFIEE"
    try:
        contenu = json.dumps(valeurs, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return None, "CONFIGURATION_GEL_CORROMPUE"
    calculee = hashlib.sha256(contenu.encode("utf-8")).hexdigest()
    if calculee != empreinte:
        return None, "CONFIGURATION_GEL_CORROMPUE"
    return empreinte, None


def _empreinte_contrat_gel(contrat: Mapping[str, Any]) -> str:
    contenu = json.dumps(contrat, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()


def _politique_gel(candidat: Mapping[str, Any]) -> dict[str, Any] | None:
    """Normalise les paramètres qui déterminent les décisions du candidat."""
    cellule = candidat.get("id_cellule")
    direction = candidat.get("direction")
    horizon = candidat.get("horizon_h")
    predicats = candidat.get("predicats")
    if (not isinstance(cellule, str) or not cellule.strip() or direction not in D.DIRECTIONS
            or type(horizon) is not int or horizon <= 0 or not isinstance(predicats, (list, tuple))):
        return None
    normalises = []
    dimensions = set()
    for paire in predicats:
        if not isinstance(paire, (list, tuple)) or len(paire) != 2:
            return None
        dimension, valeur = paire
        if (not isinstance(dimension, str) or not isinstance(valeur, str) or dimension in dimensions
                or dimension not in D.DIMENSIONS or valeur not in D.DIMENSIONS[dimension][0]):
            return None
        dimensions.add(dimension)
        normalises.append([dimension, valeur])
    return {"id_cellule": cellule, "direction": direction, "horizon_h": horizon, "predicats": sorted(normalises)}


def _contrats_equivalents_hors_date(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """Un nouveau passage identique conserve la date du premier gel."""
    return {k: v for k, v in a.items() if k != "gel_ms"} == {k: v for k, v in b.items() if k != "gel_ms"}


def _contrat_gel(challenger: Mapping[str, Any]) -> tuple[str | None, str | None]:
    contrat = challenger.get("identite_gel")
    empreinte = challenger.get("identite_gel_sha256")
    if (not isinstance(contrat, Mapping) or contrat.get("version") != 2
            or not isinstance(empreinte, str)):
        return None, "IDENTITE_GEL_NON_VERIFIEE"
    try:
        calculee = _empreinte_contrat_gel(contrat)
    except (TypeError, ValueError):
        return None, "IDENTITE_GEL_CORROMPUE"
    references_coherentes = (
        contrat.get("reference_moyenne_bps") == _mesure_finie_ou_inconnue(challenger.get("reference_moyenne_bps"))
        and contrat.get("reference_ecart_bps") == _mesure_finie_ou_inconnue(challenger.get("reference_ecart_bps"))
        and contrat.get("dsr_au_gel") == _mesure_finie_ou_inconnue(challenger.get("dsr_au_gel"))
    )
    politique = _politique_gel(challenger)
    gel_ms = challenger.get("gel_ms")
    cellule_id = challenger.get("id_cellule")
    identifiant_valide = (isinstance(cellule_id, str)
                          and challenger.get("id") in (cellule_id, f"{cellule_id}@gel-{empreinte[:12]}"))
    champs_coherents = (
        identifiant_valide and politique is not None and contrat.get("politique") == politique
        and type(gel_ms) is int and gel_ms > 0 and contrat.get("gel_ms") == gel_ms
        and contrat.get("id_cellule") == challenger.get("id_cellule")
        and contrat.get("campagne") == challenger.get("campagne")
        and contrat.get("methode_version") == challenger.get("methode_version")
        and contrat.get("palier") == challenger.get("palier")
        and contrat.get("sources") == challenger.get("sources")
        and contrat.get("configuration_sha256") == challenger.get("configuration_gel_sha256")
        and references_coherentes
    )
    if calculee != empreinte or not champs_coherents:
        return None, "IDENTITE_GEL_CORROMPUE"
    return empreinte, None


def _mesure_finie_ou_inconnue(valeur: Any) -> float | None:
    if valeur is None or isinstance(valeur, bool):
        return None
    try:
        nombre = float(valeur)
    except (TypeError, ValueError, OverflowError):
        return None
    return nombre if math.isfinite(nombre) else None


def etat_initial() -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "champion": AUCUN_TRADE,
        "research_leader": None,
        "research_leader_historique": [],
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
    nouvel.setdefault("research_leader_historique", [])
    if not isinstance(nouvel["pile_champions"], list):
        raise ValueError("invalid Copy-Vault champion history")
    if not isinstance(nouvel["research_leader_historique"], list):
        raise ValueError("invalid Copy-Vault research leader history")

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
                      sources: str | None = None, config: D.DecouverteConfig | None = None) -> dict[str, Any]:
    """Ajoute les nouveaux gels. Un candidat DEJA gele garde sa date d'origine (son suivi ne repart jamais de zero)."""
    nouvel, migration_events = _normaliser_etat(etat, ts_ms=gel_ms)
    nouvel["journal"].extend(migration_events)
    config = config or D.DecouverteConfig()
    configuration_gel, empreinte_config = _empreinte_configuration(config)
    for g in geles:
        identifiant = str(g["id"])
        e = g.get("selection") or g.get("exploration") or {}
        politique = _politique_gel({**g, "id_cellule": g["id"]})
        if politique is None or type(gel_ms) is not int or gel_ms <= 0:
            raise ValueError("Politique ou date de gel invalide")
        contrat = {
            "version": 2,
            "id_cellule": str(g["id"]),
            "politique": politique,
            "gel_ms": gel_ms,
            "campagne": str(campagne),
            "methode_version": int(methode_version),
            "palier": str(palier),
            "sources": sources,
            "configuration_sha256": empreinte_config,
            "reference_moyenne_bps": _mesure_finie_ou_inconnue(e.get("moyenne_bps")),
            "reference_ecart_bps": _mesure_finie_ou_inconnue(e.get("ecart_bps")),
            "dsr_au_gel": _mesure_finie_ou_inconnue(g.get("dsr")),
        }
        empreinte_contrat = _empreinte_contrat_gel(contrat)
        precedent = nouvel["challengers"].get(identifiant)
        if isinstance(precedent, Mapping):
            empreinte_precedente, erreur_gel = _contrat_gel(precedent)
            if (not erreur_gel and empreinte_precedente
                    and _contrats_equivalents_hors_date(precedent["identite_gel"], contrat)):
                continue
            # Même cellule sous un autre gel = identité distincte; l'ancien reste archivé.
            identifiant = f"{identifiant}@gel-{empreinte_contrat[:12]}"
            precedent = nouvel["challengers"].get(identifiant)
            if isinstance(precedent, Mapping):
                empreinte_precedente, erreur_gel = _contrat_gel(precedent)
                if (not erreur_gel and empreinte_precedente
                        and _contrats_equivalents_hors_date(precedent["identite_gel"], contrat)):
                    continue
                raise ValueError("frozen contract digest collision for challenger")
        nouvel["challengers"][identifiant] = {
            "id": identifiant, "id_cellule": str(g["id"]), "direction": g["direction"],
            "horizon_h": int(g["horizon_h"]),
            "predicats": [list(p) for p in g["predicats"]], "gel_ms": int(gel_ms), "campagne": campagne,
            "methode_version": int(methode_version), "etat": "GELE",
            "reference_moyenne_bps": e.get("moyenne_bps"), "reference_ecart_bps": e.get("ecart_bps"),
            "dsr_au_gel": g.get("dsr"), "palier": palier, "sources": sources,
            "configuration_gel": dict(configuration_gel), "configuration_gel_sha256": empreinte_config,
            "identite_gel": contrat, "identite_gel_sha256": empreinte_contrat}
        if identifiant != g["id"]:
            nouvel["journal"].append({"ts_ms": int(gel_ms), "evenement": "GEL_IDENTITE_DISTINCTE",
                                      "id": identifiant, "id_cellule": g["id"],
                                      "identite_gel_sha256": empreinte_contrat})
        nouvel["journal"].append({"ts_ms": int(gel_ms), "evenement": "GEL", "id": identifiant, "campagne": campagne,
                                  "palier": palier, "configuration_gel_sha256": empreinte_config,
                                  "identite_gel_sha256": empreinte_contrat})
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


def masque_de_suivi(table: pd.DataFrame, challenger: Mapping[str, Any], *, now_ms: int,
                    config: D.DecouverteConfig | None = None) -> np.ndarray:
    """Décisions observées après gel, exécutables après disponibilité et réaction."""
    refus = np.zeros(len(table), dtype=bool)
    config = config or D.DecouverteConfig()
    h, gel = challenger.get("horizon_h"), challenger.get("gel_ms")
    direction = challenger.get("direction")
    if (not len(table) or type(h) is not int or h not in config.horizons_h or direction not in D.DIRECTIONS
            or type(gel) is not int or gel <= 0 or type(now_ms) is not int or not 0 < now_ms <= 2**53 - 1
            or type(config.reaction_ms) is not int or config.reaction_ms < 0):
        return refus
    colonne_net = f"net_{direction}_{h}h"
    requis = {"t0", "entree_suivi", "entree", colonne_net}
    if not requis.issubset(table.columns):
        return refus
    t0, t0_ok = _temps_numeriques(table["t0"])
    dernier, dernier_ok = _temps_numeriques(table["t_last"]) if "t_last" in table else (t0, t0_ok)
    positions = np.flatnonzero(t0_ok & dernier_ok & (dernier >= t0))
    if not positions.size:
        return refus
    donnees = table if positions.size == len(table) else table.iloc[positions]
    predicats = challenger.get("predicats")
    if not isinstance(predicats, (list, tuple)):
        return refus
    dimensions = set()
    for paire in predicats:
        if not isinstance(paire, (list, tuple)) or len(paire) != 2:
            return refus
        dim, valeur = paire
        if (not isinstance(dim, str) or not isinstance(valeur, str) or dim in dimensions
                or dim not in D.DIMENSIONS or valeur not in D.DIMENSIONS[dim][0]
                or (f"historique_{h}h" if dim == "historique" else dim) not in donnees):
            return refus
        dimensions.add(dim)
    t_decision = D.temps_disponibilite_ms(donnees, config)
    suivi, suivi_ok = _temps_numeriques(donnees["entree_suivi"])
    entree, entree_ok = _temps_numeriques(donnees["entree"])
    valeurs = pd.to_numeric(donnees[colonne_net], errors="coerce").to_numpy(dtype=float, na_value=np.nan)
    direct = D.masque_observation_directe(donnees, config)
    admissibles = (D.masque_cellule(donnees, challenger) & (t_decision > gel) & suivi_ok & entree_ok
                  & (t_decision >= suivi) & (entree >= t_decision.astype(float) + config.reaction_ms)
                  & (entree + h * D.HEURE_MS <= now_ms) & np.isfinite(valeurs) & direct)
    refus[positions] = admissibles
    return refus


def serie_de_suivi(table: pd.DataFrame, challenger: Mapping[str, Any], *, now_ms: int,
                   config: D.DecouverteConfig | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Net journalier du challenger sur ses decisions de SUIVI."""
    if not len(table):
        return np.array([], dtype=np.int64), np.array([])
    m = masque_de_suivi(table, challenger, now_ms=now_ms, config=config)
    valeurs = table[f"net_{challenger['direction']}_{int(challenger['horizon_h'])}h"].to_numpy(dtype=float)
    return D.serie_journaliere(valeurs, table["jour"].to_numpy(dtype=np.int64), pd.factorize(table["unit"])[0], m)


def evaluer(etat: Mapping[str, Any], table: pd.DataFrame, *, now_ms: int,
            config: D.DecouverteConfig | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Update research surveillance; statistical event studies never create an economic champion."""
    config = config or D.DecouverteConfig()
    _, empreinte_configuration_evaluation = _empreinte_configuration(config)
    nouvel, evenements = _normaliser_etat(etat, ts_ms=now_ms)
    leader_precedent = nouvel.get("research_leader")
    series: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    actifs = [(cle, c) for cle, c in nouvel["challengers"].items() if c["etat"] in ("GELE", "SUIVI", "CHAMPION")]
    for cle, c in actifs:
        empreinte_gel, erreur_config = _configuration_gel(c)
        identite_gel, erreur_identite = _contrat_gel(c)
        if cle != c.get("id"):
            erreur_identite = "IDENTITE_GEL_CORROMPUE"
        motif = (erreur_config or erreur_identite or
                 ("CONFIGURATION_DIFFERE_DU_GEL" if empreinte_gel != empreinte_configuration_evaluation else None))
        if motif:
            c["etat"] = ("CONFIGURATION_NON_VERIFIEE" if erreur_config else
                         "IDENTITE_GEL_NON_VERIFIEE" if erreur_identite else "PERIME_CONFIGURATION")
            c["suivi"] = {"verdict": "MORE_DATA", "raison": motif}
            evenements.append({"ts_ms": int(now_ms), "evenement": c["etat"], "id": c["id"],
                               "configuration_gel_sha256": c.get("configuration_gel_sha256"),
                               "identite_gel_sha256": c.get("identite_gel_sha256"),
                               "configuration_evaluation_sha256": empreinte_configuration_evaluation})
            if nouvel.get("research_leader") == c["id"]:
                nouvel["research_leader"] = None
            continue
        jours, x = serie_de_suivi(table, c, now_ms=now_ms, config=config)
        series[c["id"]] = (jours, x)
        c["suivi"] = D.resumer(x, config)
        c["derive"] = page_hinkley(x.tolist(), reference=c.get("reference_moyenne_bps"),
                                   ecart=c.get("reference_ecart_bps"))
        t_suivi = (D.temps_disponibilite_ms(table, config)[
            masque_de_suivi(table, c, now_ms=now_ms, config=config)
        ] if len(table) else [])
        c["recus"] = {
            "forward_freeze": forward_freeze_receipt([{"signal_ts_ms": int(t)} for t in t_suivi],
                                                    freeze_ts_ms=int(c["gel_ms"])),
            "champion_drift": champion_drift_receipt([float(c["reference_moyenne_bps"])] if c.get("reference_moyenne_bps") is not None else [],
                                                      x.tolist()),
        }
        c["recus"]["forward_freeze"]["configuration_gel_sha256"] = empreinte_gel
        c["recus"]["champion_drift"]["configuration_gel_sha256"] = empreinte_gel
        c["recus"]["forward_freeze"]["identite_gel_sha256"] = identite_gel
        c["recus"]["champion_drift"]["identite_gel_sha256"] = identite_gel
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
    leader_courant = nouvel.get("research_leader") if eligibles else None
    historique = nouvel["research_leader_historique"]
    if leader_precedent and leader_precedent != leader_courant and leader_precedent not in historique:
        historique.append(leader_precedent)
    nouvel["research_leader"] = leader_courant
    nouvel["journal"].extend(evenements)
    nouvel["recommandation_paper"] = {
        "champion": AUCUN_TRADE,
        "research_leader": leader_courant,
        "research_leader_historique": list(historique),
        "statut_recherche_courante": (
            "PREUVE_COURANTE_ADMISSIBLE_REPLAY_EXECUTABLE" if leader_courant
            else "INDISPONIBLE_AUCUNE_LIGNE_COURANTE" if not len(table)
            else "INDISPONIBLE_PREUVE_COURANTE_INSUFFISANTE"
        ),
        "jours_de_preuve_courante": int(
            nouvel["challengers"].get(leader_courant, {}).get("suivi", {}).get("n_jours", 0)
        ) if leader_courant else 0,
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
