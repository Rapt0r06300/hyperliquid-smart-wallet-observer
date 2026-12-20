"""Disponibilité observée sur des tranches exploratoires explicitement figées.

Ces observations servent uniquement à ordonner les recherches. Elles ne prouvent
ni l'admission SAFE, ni la continuité d'un replay, ni une rentabilité.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any

from hl_observer.collection.forward_poll_fills import TELECHARGE_RECU_EXTERNE_SOURCE, is_local_forward_source


def _profondeur_prouvee(resultat: dict) -> bool:
    try:
        valeurs = [Decimal(str(resultat.get(c))) for c in (
            "entry_executable_quote_depth_exact_decimal", "exit_executable_base_depth_exact_decimal")]
    except (InvalidOperation, ValueError):
        return False
    return all(v.is_finite() and v > 0 for v in valeurs)


def _fill_observe(ordre: dict[str, Any], *, externe: bool = False) -> bool:
    if not isinstance(ordre, dict):
        return False
    ts = ordre.get("signal_ts_ms")
    source_valide = (lambda s: s == TELECHARGE_RECU_EXTERNE_SOURCE) if externe else is_local_forward_source
    base = "EXTERNAL_RECEIPT_WITH_MARGIN" if externe else "LOCAL_RECEIPT"
    if (type(ts) is not int or ts <= 0 or ordre.get("causal_forward_eligible") is not True
            or ordre.get("signal_time_basis") != base or not source_valide(ordre.get("signal_source"))):
        return False
    premier = ordre.get("first_event_id")
    membres = ordre.get("member_events")
    if not isinstance(premier, str) or not premier or not isinstance(membres, list):
        return False
    # Les membres postérieurs peuvent figurer dans l'audit du groupe. Seuls
    # les identifiants explicitement disponibles à la décision sont requis.
    ids = ordre.get("member_event_ids_at_signal", [premier])
    if (not isinstance(ids, list) or not ids or any(not isinstance(i, str) or not i for i in ids)
            or len(set(ids)) != len(ids) or premier not in ids):
        return False
    nombre = ordre.get("confirmation_fill_count")
    if nombre is not None and (type(nombre) is not int or nombre != len(ids)):
        return False
    recherches = set(ids)
    trouves: dict[str, int] = {}
    for m in membres:
        if not isinstance(m, dict):
            return False
        identite = m.get("event_id")
        if not isinstance(identite, str) or identite not in recherches:
            continue
        if (identite in trouves or m.get("causal_forward_eligible") is not True
                or not source_valide(m.get("source"))
                or type(m.get("ts_ms")) is not int or type(m.get("local_receipt_at_ms")) is not int
                or not 0 < m["ts_ms"] <= m["local_receipt_at_ms"] <= ts):
            return False
        if identite == premier and m.get("source") != ordre.get("signal_source"):
            return False
        trouves[identite] = m["local_receipt_at_ms"]
    return len(trouves) == len(ids) and all(
        trouves[a] <= trouves[b] for a, b in zip(ids, ids[1:], strict=False)
    )


def _bbo_observe(row: dict[str, Any], coin: str, *, externe: bool = False) -> bool:
    from hl_observer.normalization.l2_book import validate_l2_book_sides

    if not isinstance(row, dict) or not isinstance(coin, str) or not coin:
        return False
    ts, recu, exchange = row.get("ts_ms"), row.get("received_at_ms"), row.get("exchange_ts_ms")
    origine_valide = (row.get("data_origin") == "REAL_OBSERVED_EXTERNAL"
                      and row.get("source") == "CRYPTOHFTDATA_L2_WS"
                      and row.get("connection_id") == f"cryptohftdata-l2:{coin}") if externe else (
                          row.get("data_origin") == "REAL_OBSERVED"
                          and row.get("source") in {"HYPERLIQUID_L2_WS", "HYPERLIQUID_INFO_L2BOOK_CAUSAL_CHECKPOINT"})
    if (row.get("coin") != coin or row.get("causal_observation") is not True or not origine_valide
            or not all(type(t) is int for t in (ts, recu, exchange)) or not 0 < exchange <= recu == ts
            or not isinstance(row.get("connection_id"), str) or not row["connection_id"]
            or type(row.get("l2_gap_epoch")) is not int or row["l2_gap_epoch"] < 0):
        return False
    return validate_l2_book_sides(row.get("bids5"), row.get("asks5"), bid=row.get("bid"), ask=row.get("ask"))[1] is None


def sonder_tranches(racine: Path, reference: Path, *, rejouabilite: bool = False) -> dict[str, Any]:
    """Vérifie les manifestes et compte les observations admissibles du seul échantillon fourni."""
    from hl_observer.backtesting.copy_vault_labo_deux_phases import (
        TranchePreparéeInvalide,
        _identite_source_tranche,
        verifier_tranche_preparee,
    )

    brut = reference.read_bytes()
    contenu = json.loads(brut)
    tranches = contenu.get("tranches") if isinstance(contenu, dict) else None
    if not isinstance(tranches, list) or not 1 <= len(tranches) <= 32:
        raise ValueError("référence sans tranches")
    comptes: Counter[str] = Counter({"user-fills": 0, "hl-bbo": 0})
    preuves = []
    vus = set()
    source_corpus = None
    regles_externes = None
    empreintes_sources: dict[str, str] = {}
    replays: dict[str, Counter[str]] = {
        "immediate": Counter(), "lag-250ms": Counter()
    }
    for tranche in tranches:
        nom = tranche.get("tranche") if isinstance(tranche, dict) else None
        if (not isinstance(nom, str) or Path(nom).name != nom or "/" in nom or "\\" in nom
                or not nom.startswith("t") or nom in vus):
            raise ValueError("identité de tranche invalide ou dupliquée")
        vus.add(nom)
        dossier = racine / nom
        if dossier.resolve().parent != racine.resolve():
            raise ValueError("tranche hors du dossier autorisé")
        manifeste = verifier_tranche_preparee(dossier)
        source = manifeste.get("source_du_corpus", "COFFRE")
        if source not in {"COFFRE", "TELECHARGEMENTS"} or (source_corpus is not None and source != source_corpus):
            raise ValueError("sources de corpus mélangées ou inconnues")
        source_corpus = source
        externe = source == "TELECHARGEMENTS"
        if externe:
            from hl_observer.backtesting.copy_vault_telechargements_vers_labo import REGLES_DU_PONT

            try:
                _identite_source_tranche(dossier, manifeste, empreintes_sources=empreintes_sources)
            except TranchePreparéeInvalide as exc:
                raise ValueError(str(exc)) from exc
            provenance = json.loads((dossier / "PROVENANCE_TELECHARGEMENTS.json").read_text(encoding="utf-8"))
            if provenance.get("regles_du_pont") != REGLES_DU_PONT:
                raise ValueError("règles du pont externe incompatibles")
            if regles_externes is not None and regles_externes != provenance["regles_du_pont"]:
                raise ValueError("règles du pont externe mélangées")
            regles_externes = provenance["regles_du_pont"]
            if rejouabilite:
                raise ValueError("sondage de forward local interdit sur les téléchargements")
        empreintes = {k: manifeste.get(k) for k in ("sha256_metaordres", "sha256_carnets")}
        if any(not v or tranche.get(k) != v for k, v in empreintes.items()):
            raise ValueError("tranche différente de la référence")
        ordres = []
        with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                if not ligne.strip():
                    continue
                ordre = json.loads(ligne)
                if not isinstance(ordre, dict):
                    raise ValueError("métaordre invalide")
                if _fill_observe(ordre, externe=externe):
                    comptes["user-fills"] += 1
                    if rejouabilite and ordre.get("action") == "ADD":
                        ordres.append(ordre)
                        if len(ordres) > 250_000:
                            raise ValueError("budget de signaux de sondage dépassé")
        livres = {}
        nombre_carnets = 0
        with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                bloc = json.loads(ligne)
                if not isinstance(bloc, dict) or not isinstance(bloc.get("carnets"), list):
                    raise ValueError("bloc de carnets invalide")
                coin = bloc["coin"]
                comptes["hl-bbo"] += sum(_bbo_observe(row, coin, externe=externe) for row in bloc["carnets"])
                if rejouabilite:
                    from hl_observer.backtesting.copy_vault_book_index import figer_carnets

                    nombre_carnets += len(bloc["carnets"])
                    if nombre_carnets > 500_000:
                        raise ValueError("budget de carnets de sondage dépassé")
                    if coin in livres or any(row.get("coin") != coin for row in bloc["carnets"]):
                        raise ValueError("identité de carnet incohérente")
                    livres[coin] = figer_carnets(bloc["carnets"])
        if rejouabilite:
            from hl_observer.backtesting.copy_vault_book_index import oublier_les_index
            from hl_observer.backtesting.copy_vault_executable import execute_metaorder

            try:
                for nom_delai, delai in (("immediate", 0), ("lag-250ms", 250)):
                    for ordre in ordres:
                        resultat, raison = execute_metaorder(
                            ordre, livres.get(ordre.get("coin"), []), horizon_ms=120_000,
                            copy_delay_ms=delai, require_causal_books=True,
                        )
                        if resultat is not None:
                            raison = "EPISODE_ADMIS" if _profondeur_prouvee(resultat) else "PROFONDEUR_NON_PROUVEE"
                        replays[nom_delai][raison or "MOTIF_INCONNU"] += 1
            finally:
                oublier_les_index()
        if verifier_tranche_preparee(dossier) != manifeste:
            raise ValueError("tranche modifiée pendant le sondage")
        preuves.append({"tranche": nom, **empreintes})
    if reference.read_bytes() != brut:
        raise ValueError("référence modifiée pendant le sondage")
    resultat = {"scope": "EXTERNAL_EXPLORATORY_SAMPLE" if source_corpus == "TELECHARGEMENTS" else "LOCAL_EXPLORATORY_SAMPLE",
            "reference_sha256": hashlib.sha256(brut).hexdigest(),
            "tranches": preuves, "observed_counts": dict(comptes), "checked_surfaces": ["user-fills", "hl-bbo"],
            "safe_certified": False, "replay_coverage_proven": False}
    if rejouabilite:
        resultat["replay_feasibility"] = {
            "schema": "copy_vault_episode_probe.v1", "event": "leader-add", "target": "leader-follow-markout",
            "execution": "paper-depth-aware", "horizon_ms": 120_000,
            "certifying": False, "by_temporal_operator": {k: dict(v) for k, v in replays.items()},
        }
    return resultat


def signal_rejouabilite(sondage: Mapping[str, Any], plan: Mapping[str, Any]) -> dict[str, Any] | None:
    """Signal de planification pour les seuls paramètres sondés, sans preuve de portefeuille."""
    if (sondage.get("schema") != "copy_vault_episode_probe.v1" or sondage.get("certifying") is not False
            or sondage.get("horizon_ms") != 120_000 or sondage.get("target") != "leader-follow-markout"
            or sondage.get("event") != "leader-add" or plan.get("event") != sondage.get("event")
            or sondage.get("execution") != "paper-depth-aware" or plan.get("target") != sondage.get("target")
            or plan.get("execution") != sondage.get("execution")
            or plan.get("data_surface") not in {"user-fills", "hl-bbo"}):
        return None
    par_delai = sondage.get("by_temporal_operator")
    if not isinstance(par_delai, Mapping):
        raise ValueError("sondage de rejouabilité invalide")
    comptes = par_delai.get(plan.get("temporal_operator"))
    if comptes is None:
        return None
    if not isinstance(comptes, Mapping) or any(
        not isinstance(k, str) or type(v) is not int or v < 0 for k, v in comptes.items()
    ):
        raise ValueError("comptes de rejouabilité invalides")
    total = sum(comptes.values())
    admis = comptes.get("EPISODE_ADMIS", 0)
    # Une paire rejouable fournit davantage d'information de planification que
    # la seule présence des deux surfaces. Le taux reste descriptif du sondage.
    signal = (0.75 + 0.25 * admis / total if admis else 0.25) if total else 0.5
    return {"status": "EPISODES_OBSERVES" if admis else
            "AUCUN_EPISODE_ADMIS" if total else "AUCUN_EPISODE_TESTE",
            "admis": admis, "total": total,
            "horizon_ms": 120_000, "scheduling_only": True,
            "rank_signal": signal}


@lru_cache(maxsize=16)
def _sondage_recalcule(racine: str, reference: str, liaison: tuple, avec_rejeu: bool) -> str:
    """Mémoïse les comptes après vérification des empreintes physiques par l'appelant."""
    # La liaison inclut les empreintes des rubans et de leur provenance, ainsi que
    # celles du pont. Un changement impose un nouveau comptage.
    resultat = sonder_tranches(Path(racine), Path(reference), rejouabilite=avec_rejeu)
    cles = ("scope", "reference_sha256", "tranches", "observed_counts", "checked_surfaces")
    if avec_rejeu:
        cles += ("replay_feasibility",)
    return json.dumps({k: resultat[k] for k in cles}, sort_keys=True)


def verifier_liaison_sondage(racine_depot: Path, sondage: Mapping[str, Any]) -> None:
    """Vérifie les entrées physiques liées au sondage, sans certifier ses comptes."""
    from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee

    base = racine_depot.resolve()

    def chemin_local(valeur: Any) -> Path:
        if not isinstance(valeur, str) or not valeur or Path(valeur).is_absolute():
            raise ValueError("chemin de sondage invalide")
        chemin = (base / valeur).resolve()
        if not chemin.is_relative_to(base):
            raise ValueError("sondage hors du dépôt")
        return chemin

    liaison = sondage.get("source_binding")
    scope = sondage.get("scope")
    if (scope not in {"LOCAL_EXPLORATORY_SAMPLE", "EXTERNAL_EXPLORATORY_SAMPLE"}
            or sondage.get("safe_certified") is not False
            or sondage.get("replay_coverage_proven") is not False
            or sondage.get("checked_surfaces") != ["user-fills", "hl-bbo"]
            or not isinstance(liaison, Mapping)):
        raise ValueError("contrat de sondage invalide")
    comptes = sondage.get("observed_counts")
    if (not isinstance(comptes, Mapping) or set(comptes) != {"user-fills", "hl-bbo"}
            or any(type(v) is not int or v < 0 for v in comptes.values())):
        raise ValueError("comptes de sondage invalides")
    reference = chemin_local(liaison.get("reference"))
    racine = chemin_local(liaison.get("root"))
    if reference.stat().st_size > 8 * 1024**2:
        raise ValueError("référence de sondage trop volumineuse")
    brut = reference.read_bytes()
    if hashlib.sha256(brut).hexdigest() != sondage.get("reference_sha256"):
        raise ValueError("référence de sondage modifiée")
    contenu = json.loads(brut)
    tranches = contenu.get("tranches") if isinstance(contenu, dict) else None
    preuves = sondage.get("tranches")
    if (not isinstance(tranches, list) or not isinstance(preuves, list)
            or not 1 <= len(tranches) <= 32 or len(tranches) != len(preuves)):
        raise ValueError("liste des tranches invalide")
    vus: set[str] = set()
    taille = 0
    dossiers = []
    for tranche, preuve in zip(tranches, preuves, strict=True):
        nom = tranche.get("tranche") if isinstance(tranche, dict) else None
        if (not isinstance(nom, str) or not nom.startswith("t") or "/" in nom
                or "\\" in nom or nom in vus or not isinstance(preuve, Mapping)
                or preuve.get("tranche") != nom):
            raise ValueError("identité de tranche invalide")
        vus.add(nom)
        dossier = (racine / nom).resolve()
        if dossier.parent != racine:
            raise ValueError("tranche hors de la racine")
        for fichier in ("MANIFESTE.json", "metaordres.jsonl", "carnets.jsonl",
                        "PROVENANCE_TELECHARGEMENTS.json"):
            chemin = dossier / fichier
            if not chemin.resolve().is_relative_to(dossier):
                raise ValueError("fichier de tranche hors du dossier")
            if chemin.exists():
                taille += chemin.stat().st_size
        if taille > 2 * 1024**3:
            raise ValueError("budget de vérification du sondage dépassé")
        dossiers.append((dossier, tranche, preuve))
    liaisons = []
    for dossier, tranche, preuve in dossiers:
        manifeste = verifier_tranche_preparee(dossier)
        source_attendue = "TELECHARGEMENTS" if scope == "EXTERNAL_EXPLORATORY_SAMPLE" else "COFFRE"
        if manifeste.get("source_du_corpus", "COFFRE") != source_attendue:
            raise ValueError("source du sondage incompatible")
        for cle in ("sha256_metaordres", "sha256_carnets"):
            if not manifeste.get(cle) or not manifeste[cle] == tranche.get(cle) == preuve.get(cle):
                raise ValueError("empreinte de tranche incohérente")
        liaisons.append((manifeste.get("sha256_metaordres"), manifeste.get("sha256_carnets"),
                         manifeste.get("sha256_provenance_telechargements")))
    if scope == "EXTERNAL_EXPLORATORY_SAMPLE" and sondage.get("replay_feasibility") is not None:
        raise ValueError("forward local interdit sur le sondage externe")
    probe = sondage.get("replay_feasibility")
    if probe is not None:
        if (not isinstance(probe, Mapping) or probe.get("schema") != "copy_vault_episode_probe.v1"
                or probe.get("event") != "leader-add" or probe.get("target") != "leader-follow-markout"
                or probe.get("execution") != "paper-depth-aware" or probe.get("horizon_ms") != 120_000
                or probe.get("certifying") is not False):
            raise ValueError("sondage de rejouabilité invalide")
        operateurs = probe.get("by_temporal_operator")
        if not isinstance(operateurs, Mapping) or set(operateurs) != {"immediate", "lag-250ms"}:
            raise ValueError("opérateurs de sondage invalides")
        for motifs in operateurs.values():
            if (not isinstance(motifs, Mapping) or any(
                    not isinstance(k, str) or type(v) is not int or v < 0 for k, v in motifs.items())
                    or sum(motifs.values()) > comptes["user-fills"]):
                raise ValueError("comptes de rejouabilité invalides")
    # Un reçu local peut lui aussi contenir des comptes inventés. Les empreintes
    # des fichiers seuls ne prouvent pas les comptes ni les épisodes annoncés.
    from hl_observer.research.research_context import SEMANTIC_CODE_INPUTS

    depot = Path(__file__).resolve().parents[3]
    code = tuple((nom, hashlib.sha256((depot / chemin).read_bytes()).hexdigest())
                 for nom, chemin in sorted(SEMANTIC_CODE_INPUTS.items()))
    liaison = (hashlib.sha256(brut).hexdigest(), tuple(liaisons), code)
    recalcule = json.loads(_sondage_recalcule(str(racine), str(reference), liaison, probe is not None))
    for cle, valeur in recalcule.items():
        if valeur != sondage.get(cle):
            raise ValueError(f"comptes ou provenance du sondage incohérents : {cle}")
