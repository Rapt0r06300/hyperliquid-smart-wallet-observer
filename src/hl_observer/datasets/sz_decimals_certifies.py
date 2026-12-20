"""szDecimals CERTIFIÉS de chaque marché Hyperliquid, lus au coffre (10/12/2026). Lecture seule, aucun réseau.

POURQUOI. La réplication lente Copy-Vault (``copy_vault_replication_paper.run_replication``) refuse tout ordre sans
précision de taille certifiée : sans elle, 176 leaders sur 178 étaient « non mesurables » (verdict corrigé en
UNMEASURABLE le 10/12). Ces précisions EXISTENT au coffre : le collecteur de carnets enregistre telle quelle la réponse
de la lecture publique ``meta`` d'Hyperliquid (canal ``instrument_metadata`` du magasin de ticks, réponse brute et son
empreinte), et le Certificateur vérifie ces lots EN PLACE (``tools/verifier_store_ticks.py`` → ``ticks_verifies.sqlite3`` :
statut ``OK``, SHA-256 du fichier comparé à son manifeste).

RÈGLES (testées, ``tests/test_sz_decimals_certifies.py``) :
  * seul un lot présent, au statut ``OK`` ET dont le fichier a encore l'empreinte certifiée est lu ;
  * la RÉPONSE BRUTE (``raw_payload``) fait foi ; son nom doit être le marché du dossier, et le résumé doit concorder ;
  * provenance exigée : lecture publique ``meta``, ``read_only``, non authentifiée ;
  * deux relevés contradictoires pour un marché l'écartent (on ne choisit pas) ; un marché sans relevé n'a rien.
Rien n'est deviné : un marché absent reste absent, et la réplication le déclare non mesurable."""
from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

ETAT = Path("runtime") / "coffre_certifie" / "ticks_verifies.sqlite3"
DOSSIER = Path("runtime") / "data" / "market_ticks" / "hyperliquid_public_rest" / "instrument_metadata"
MAX_DECIMALS = 8


def _provenance_conforme(p: Any) -> bool:
    return (isinstance(p, dict) and p.get("request_type") == "meta" and p.get("access") == "read_only"
            and p.get("authenticated") is False)


def _lots_presents_ou_en_ligne(racine: Path, lignes: list) -> list[tuple[str, str]]:
    """Audit E (tache M) : un lot retire du disque apres sa mise en ligne (``present=0`` au Certificateur) reste un lot
    certifie. On le RAMENE par la porte des ticks avant de le lire ; si la porte ne peut pas le ramener, elle leve
    ``TicksIncomplets`` (jamais une table amputee en silence). Sans index en ligne : exactement ``present=1``."""
    absents = [chemin for chemin, _empreinte, present in lignes if present != 1]
    en_ligne: set[str] = set()
    if absents:
        from hl_observer.datasets.porte_ticks import ramener_si_ticks, ticks_inscrits

        inscrits = set(ticks_inscrits(racine, dossier=DOSSIER.as_posix()))
        en_ligne = {c for c in absents if str(c).replace("\\", "/") in inscrits}
        if en_ligne:
            ramener_si_ticks(racine, sorted(en_ligne))
    return [(chemin, empreinte) for chemin, empreinte, present in lignes if present == 1 or chemin in en_ligne]


def lire(racine: Path, *, disponible_avant_ms: int | None = None) -> tuple[dict[str, int], dict[str, Any]]:
    """Lit les lots certifiés, éventuellement limités aux réceptions déjà observées.

    Le mode avec cutoff exclut les réponses sans réception locale prouvée. Il ne
    prouve pas qu'une règle est restée inchangée depuis sa dernière observation.
    """
    table, rapport, _ = _lire(racine, disponible_avant_ms=disponible_avant_ms)
    return table, rapport


def lire_historique(racine: Path) -> tuple[dict[str, tuple[tuple[int, int], ...]], dict[str, Any]]:
    """Retourne les observations certifiées (réception locale, précision) par marché."""
    _, rapport, observations = _lire(racine, historique=True)
    return observations, rapport


def precision_a(observations: dict[str, tuple[tuple[int, int], ...]], marche: str, instant_ms: int) -> int | None:
    """Précision connue à cet instant, absente si les observations alors connues divergent."""
    if type(instant_ms) is not int or instant_ms <= 0:
        return None
    valeurs = {sz for reception, sz in observations.get(marche, ()) if reception <= instant_ms}
    return next(iter(valeurs)) if len(valeurs) == 1 else None


def _lire(racine: Path, *, disponible_avant_ms: int | None = None, historique: bool = False
          ) -> tuple[dict[str, int], dict[str, Any], dict[str, tuple[tuple[int, int], ...]]]:
    if disponible_avant_ms is not None and (type(disponible_avant_ms) is not int or disponible_avant_ms <= 0):
        raise ValueError("cutoff de réception invalide")
    rapport: dict[str, Any] = {"base_absente": False, "lots_certifies": 0, "lots_lus": 0, "lots_refuses": {},
                               "releves": 0, "releves_refuses": {}, "marches_contradictoires": {}}
    if disponible_avant_ms is not None:
        rapport["disponible_avant_ms"] = disponible_avant_ms
    base = Path(racine) / ETAT
    if not base.is_file():
        rapport["base_absente"] = True
        return {}, rapport, {}
    cnx = sqlite3.connect(f"file:{base.as_posix()}?mode=ro", uri=True)
    try:
        lignes = cnx.execute("SELECT chemin, sha256, present FROM shards WHERE source='hyperliquid_public_rest' "
                             "AND canal='instrument_metadata' AND statut='OK' ORDER BY chemin").fetchall()
    finally:
        cnx.close()
    lots = _lots_presents_ou_en_ligne(Path(racine), lignes)
    rapport["lots_certifies"] = len(lots)
    # 15/12/2026 (audit D de Grok Bot, D4) : un lot de ticks parti sur GitHub n'est plus sur le disque ; il était compté
    # « FICHIER_ILLISIBLE » et la table perdait le marché. La porte des ticks le ramène d'abord, identique à son
    # empreinte, ou refuse (TicksIncomplets). Jamais mis en ligne : refusé comme avant.
    from hl_observer.datasets.porte_ticks import ramener_si_ticks

    ramener_si_ticks(racine, [chemin for chemin, _ in lots])
    refus_lots: Counter = Counter()
    refus: Counter = Counter()
    vus: dict[str, set[int]] = defaultdict(set)
    observations: dict[str, set[tuple[int, int]]] = defaultdict(set)
    for chemin, empreinte in lots:
        fichier = Path(racine) / chemin
        try:
            octets = fichier.read_bytes()
        except OSError:
            refus_lots["FICHIER_ILLISIBLE"] += 1
            continue
        if hashlib.sha256(octets).hexdigest() != empreinte:
            refus_lots["EMPREINTE_DIFFERENTE"] += 1
            continue
        marche = Path(chemin).parts[-3]
        try:
            texte = gzip.decompress(octets).decode("utf-8")
        except (OSError, EOFError, UnicodeDecodeError):
            refus_lots["DECOMPRESSION_IMPOSSIBLE"] += 1
            continue
        rapport["lots_lus"] += 1
        for ligne in texte.splitlines():
            if not ligne.strip():
                continue
            try:
                x = json.loads(ligne)
                brut = json.loads(x["raw_payload"])
                sz = brut["szDecimals"]
            except (ValueError, KeyError, TypeError):
                refus["RELEVE_ILLISIBLE"] += 1
                continue
            if not isinstance(x, dict) or not isinstance(brut, dict):
                refus["RELEVE_ILLISIBLE"] += 1
                continue
            if disponible_avant_ms is not None or historique:
                reception = x.get("received_ts_ms")
                if type(reception) is not int or reception <= 0:
                    refus["RECEPTION_NON_PROUVEE"] += 1
                    continue
                if disponible_avant_ms is not None and reception > disponible_avant_ms:
                    refus["RECEPTION_POSTERIEURE_AU_CUTOFF"] += 1
                    continue
                provenance = x.get("provenance")
                if (not _provenance_conforme(provenance) or provenance.get("network") != "mainnet"
                        or provenance.get("transport") != "https"
                        or provenance.get("url") != "https://api.hyperliquid.xyz/info"):
                    refus["PROVENANCE_CAUSALE_NON_CONFORME"] += 1
                    continue
            if x.get("channel") != "instrument_metadata" or x.get("instrument") != marche:
                refus["CANAL_OU_MARCHE_INATTENDU"] += 1
            elif not _provenance_conforme(x.get("provenance")):
                refus["PROVENANCE_NON_CONFORME"] += 1
            elif brut.get("name") != marche:
                refus["NOM_DIFFERENT_DU_MARCHE"] += 1
            elif type(sz) is not int or not 0 <= sz <= MAX_DECIMALS:
                refus["PRECISION_INVALIDE"] += 1
            elif (not isinstance(x.get("parsed_summary"), dict)
                  or x["parsed_summary"].get("sz_decimals") != sz):
                refus["RESUME_DIFFERENT_DE_LA_REPONSE"] += 1
            else:
                rapport["releves"] += 1
                vus[marche].add(sz)
                if historique:
                    observations[marche].add((reception, sz))
    table = {m: next(iter(v)) for m, v in sorted(vus.items()) if len(v) == 1}
    rapport["marches_contradictoires"] = {m: sorted(v) for m, v in sorted(vus.items()) if len(v) > 1}
    rapport["lots_refuses"] = dict(refus_lots)
    rapport["releves_refuses"] = dict(refus)
    rapport["marches"] = len(table)
    return table, rapport, {m: tuple(sorted(v)) for m, v in sorted(observations.items())}


MAX_DECIMALS_PERP = 6          # plafond de la plateforme pour un contrat perpétuel (execution_constraints)
EXACTE = "EXACTE_META_CERTIFIEE"
BORNE = "BORNE_PROUVEE_POSITIONS"


def decimales(taille: float) -> int | None:
    """Décimales de la taille LUE (écriture décimale la plus courte du nombre, celle de la source). ``None`` pour une
    valeur non finie ou un artefact de calcul (plus de 6 décimales : jamais un pas de taille de contrat)."""
    try:
        x = float(taille)
    except (TypeError, ValueError):
        return None
    if x != x or x in (float("inf"), float("-inf")):
        return None
    d = max(0, -Decimal(repr(x)).normalize().as_tuple().exponent)
    return d if d <= MAX_DECIMALS_PERP else None


def bornes_des_portefeuilles(portefeuilles: Any) -> tuple[dict[str, int], dict[str, Any]]:
    """Borne PROUVÉE de szDecimals par marché depuis les tailles de position certifiées (``{compte: [(ts, valeur,
    {marché: taille})]}``). Une position est une somme d'ordres multiples de 10^-szDecimals : ses décimales ne
    dépassent jamais szDecimals, et un ordre arrondi à la borne est toujours un multiple du vrai pas (faisable)."""
    bornes: dict[str, int] = {}
    artefacts: Counter = Counter()
    lues = 0
    for portefeuille in portefeuilles.values():
        for _ts, _valeur, tailles in portefeuille:
            for marche, taille in tailles.items():
                d = decimales(taille)
                if d is None:
                    artefacts[marche] += 1
                    continue
                lues += 1
                if d > bornes.get(marche, -1):
                    bornes[marche] = d
    return dict(sorted(bornes.items())), {"tailles_lues": lues, "artefacts": dict(artefacts)}


def table_de_precision(exactes: dict[str, int], bornes: dict[str, int]) -> tuple[dict[str, int], dict[str, Any]]:
    """Exacte (réponse « meta » certifiée) d'abord ; borne prouvée pour les autres marchés, SEULEMENT si elle a été
    contrôlée sur des marchés dont la valeur exacte est connue et n'y dépasse jamais l'exacte (sinon la méthode n'est
    pas sûre : on ne garde que l'exact)."""
    communs = sorted(set(exactes) & set(bornes))
    dessus = [[m, bornes[m], exactes[m]] for m in communs if bornes[m] > exactes[m]]
    dessous = [[m, bornes[m], exactes[m]] for m in communs if bornes[m] < exactes[m]]
    retenues = bool(communs) and not dessus
    table = dict(exactes)
    if retenues:
        table.update({m: d for m, d in bornes.items() if m not in exactes})
    sources = Counter(EXACTE if m in exactes else BORNE for m in table)
    return dict(sorted(table.items())), {
        "sources": {k: sources[k] for k in (EXACTE, BORNE) if sources[k]},
        "controle_sur_marches_communs": {"egales": len(communs) - len(dessus) - len(dessous),
                                         "en_dessous": dessous, "au_dessus": dessus},
        "bornes_retenues": retenues,
        "marches_par_source": {m: (EXACTE if m in exactes else BORNE) for m in sorted(table)},
    }

