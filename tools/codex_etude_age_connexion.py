"""Teste la stabilité L2 observée avant le signal, en PAPER uniquement."""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_portefeuille_delai import portefeuille  # noqa: E402
from codex_portefeuille_fenetre_funding import sources as sources_portefeuille  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import figer_carnets, oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_executable import execute_metaorder  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.copy_vault_protocol import MAX_REFERENCE_LAG_MS  # noqa: E402
from hl_observer.research.semantic_availability import (  # noqa: E402
    _bbo_observe,
    _fill_observe,
    _profondeur_prouvee,
)

DELAI_MS = 250
HORIZON_MS = 120_000


def sources() -> dict:
    return {"portefeuille": sources_portefeuille(), "outil": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def chronologie(lignes: list[dict], coin: str) -> tuple[list[int], list[int | None]]:
    """Durée observée de la connexion courante, remise à zéro après toute rupture."""
    temps, durees = [], []
    identite = debut = precedent = None
    for ligne in lignes:
        if ligne.get("checkpoint_id"):
            continue
        ts = ligne.get("ts_ms")
        if type(ts) is not int or ts <= 0 or (precedent is not None and ts < precedent):
            raise ValueError("horodatage de carnet invalide ou désordonné")
        connexion = ligne.get("connection_id")
        epoch = ligne.get("l2_gap_epoch")
        valide = (ligne.get("source") == "HYPERLIQUID_L2_WS" and _bbo_observe(ligne, coin)
                  and isinstance(connexion, str)
                  and not connexion.startswith("chaine:") and type(epoch) is int)
        if not valide:
            identite = debut = None
            duree = None
        else:
            cle = (connexion, epoch)
            # Deux identités au même instant ne prouvent pas la continuité.
            if precedent == ts and identite is not None and cle != identite:
                identite = debut = None
                duree = None
            else:
                if cle != identite or precedent is None or ts - precedent > MAX_REFERENCE_LAG_MS:
                    debut = ts
                identite = cle
                duree = ts - debut
        temps.append(ts)
        durees.append(duree)
        precedent = ts
    return temps, durees


def classe(signal_ms: object, serie: tuple[list[int], list[int | None]] | None) -> str:
    if type(signal_ms) is not int or signal_ms <= 0 or serie is None:
        return "INCONNUE"
    temps, durees = serie
    i = bisect.bisect_right(temps, signal_ms) - 1
    if i < 0 or signal_ms - temps[i] > MAX_REFERENCE_LAG_MS or durees[i] is None:
        return "INCONNUE"
    return "STABLE_OBSERVEE" if durees[i] >= HORIZON_MS else "RECENTE"


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    coins = {o.get("coin") for o in ordres if _fill_observe(o) and o.get("action") == "ADD"}
    livres, series = {}, {}
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(row.get("coin") != coin for row in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = figer_carnets(bloc["carnets"])
            if coin in coins:
                series[coin] = chronologie(livres[coin], coin)
    comptes = {k: Counter() for k in ("STABLE_OBSERVEE", "RECENTE", "INCONNUE")}
    try:
        retenus = []
        for ordre in ordres:
            if not (_fill_observe(ordre) and ordre.get("action") == "ADD"):
                retenus.append(ordre)
                continue
            coin = ordre.get("coin")
            groupe = classe(ordre.get("signal_ts_ms"), series.get(coin))
            resultat, raison = execute_metaorder(ordre, livres.get(coin, []), horizon_ms=HORIZON_MS,
                copy_delay_ms=DELAI_MS, require_causal_books=True)
            admis = resultat is not None and _profondeur_prouvee(resultat)
            comptes[groupe]["admis" if admis else "refus_" + (raison or "PROFONDEUR_NON_PROUVEE")] += 1
            if groupe == "STABLE_OBSERVEE":
                retenus.append(ordre)
        temoin = portefeuille(ordres, livres, delai=DELAI_MS, horizon=HORIZON_MS)
        stable = portefeuille(retenus, livres, delai=DELAI_MS, horizon=HORIZON_MS)
    finally:
        oublier_les_index()
    if manifeste != verifier_tranche_preparee(tranche):
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "groupes": comptes,
            "temoin": temoin, "stable": stable}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("racine", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, code = a.predeclaration.read_bytes(), sources()
    c = json.loads(pre)
    if (c["sources"] != code or (c["delai_ms"], c["horizon_ms"], c["age_min_ms"], c["fraicheur_max_ms"])
            != (DELAI_MS, HORIZON_MS, HORIZON_MS, MAX_REFERENCE_LAG_MS)):
        raise ValueError("prédéclaration incompatible")
    tranches = c["tranches"]
    if not isinstance(tranches, list) or not 1 <= len(tranches) <= 3:
        raise ValueError("budget de tranches invalide")
    resultats, vus = [], set()
    for t in tranches:
        nom = t["tranche"]
        if (not isinstance(nom, str) or not nom.startswith("t") or "/" in nom or "\\" in nom or nom in vus
                or (a.racine / nom).resolve().parent != a.racine.resolve()):
            raise ValueError("tranche invalide")
        vus.add(nom)
        r = etudier(a.racine / nom)
        if any(r[k] != t[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente de la prédéclaration")
        resultats.append(r)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if code != sources() or pre != a.predeclaration.read_bytes():
        raise ValueError("entrées modifiées")
    rapport = {"statut": "PAPER_EXPLORATOIRE", "preuve_economique": False, "resultats": resultats,
               "sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
               "limite": "La durée observée ne prouve pas une continuité future. Capital réinitialisé par tranche."}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
