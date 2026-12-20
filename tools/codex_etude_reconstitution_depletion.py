"""Étude PAPER exploratoire de la profondeur après une baisse observée au même prix."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_audit_couverture_mouvement import PARAMETRES as ECHANTILLON  # noqa: E402
from codex_audit_couverture_mouvement import echantillon  # noqa: E402
from codex_etude_reconstitution_l2 import _reference, indexer  # noqa: E402
from codex_etude_rejeu_telechargements import charger_livres  # noqa: E402
from codex_etude_taille_portefeuille import rejouer  # noqa: E402
from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.normalization.l2_book import normalize_l2_levels  # noqa: E402
from hl_observer.research.semantic_availability import _bbo_observe, _fill_observe  # noqa: E402

PARAMETRES = {"avant_ms": 10_000, "creux_ms": 5_000, "retard_max_ms": 2_500,
              "baisse_min": "0.20", "recup_min": "0.50"}
EXECUTION = {"taille_usd": 50, "delai_ms": 250, "horizon_ms": 300_000}
GROUPES = ("RECUPERE", "NON_RECUPERE", "SANS_DEPLETION")


def sources() -> dict[str, Any]:
    noms = ("codex_etude_reconstitution_depletion.py", "codex_audit_couverture_mouvement.py",
            "codex_etude_reconstitution_l2.py", "codex_etude_rejeu_telechargements.py",
            "codex_etude_taille_portefeuille.py", "codex_etude_mouvement_precedent.py",
            "codex_diagnostic_tfi_copyvault.py", "codex_portefeuille_delai.py")
    return {"replay": _sources(), "outils": {n: hashlib.sha256((RACINE / "tools" / n).read_bytes()).hexdigest()
                                            for n in noms},
            "admission": hashlib.sha256((RACINE / "src/hl_observer/research/semantic_availability.py")
                                         .read_bytes()).hexdigest()}


def classer(ordre: dict, index: tuple[list[int], list[dict]]) -> str:
    """Trois observations déjà reçues, au même meilleur prix opposé, sans rupture L2."""
    signal, sens, coin = ordre.get("signal_ts_ms"), ordre.get("direction"), ordre.get("coin")
    if (ordre.get("action") != "ADD" or not _fill_observe(ordre, externe=True)
            or type(signal) is not int or signal <= PARAMETRES["avant_ms"]
            or type(sens) is not int or sens not in (-1, 1) or not isinstance(coin, str) or not coin):
        return "SIGNAL_INCONNU"
    cibles = (signal - PARAMETRES["avant_ms"], signal - PARAMETRES["creux_ms"], signal)
    observations = [_reference(index, t, PARAMETRES["retard_max_ms"]) for t in cibles]
    if any(r is None for r in observations):
        return "CARNET_INSUFFISANT"
    if not all(_bbo_observe(r, coin, externe=True) and not r.get("checkpoint_id") for r in observations):
        return "CARNET_INVALIDE"
    if any(a["received_at_ms"] >= b["received_at_ms"] or a["exchange_ts_ms"] >= b["exchange_ts_ms"]
           for a, b in zip(observations, observations[1:], strict=False)):
        return "CARNET_NON_CHRONOLOGIQUE"
    if len({(r["connection_id"], r["l2_gap_epoch"]) for r in observations}) != 1:
        return "RUPTURE_L2"
    niveaux = [normalize_l2_levels(r["asks5"] if sens == 1 else r["bids5"],
                                   side="ask" if sens == 1 else "bid") for r in observations]
    if any(n is None for n in niveaux):
        return "CARNET_INVALIDE"
    if len({n[0][0] for n in niveaux}) != 1:
        return "PRIX_DEPLACE"
    avant, creux, actuel = (Decimal(str(n[0][1])) for n in niveaux)
    if creux >= avant or (avant - creux) / avant < Decimal(PARAMETRES["baisse_min"]):
        return "SANS_DEPLETION"
    recuperation = (actuel - creux) / (avant - creux)
    return "RECUPERE" if recuperation >= Decimal(PARAMETRES["recup_min"]) else "NON_RECUPERE"


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"], ECHANTILLON)
    livres = charger_livres(tranche, {r["coin"] for r in ordres})
    index = {coin: indexer(rs) for coin, rs in livres.items()}
    comptes: Counter[str] = Counter()
    groupes: dict[str, list[dict]] = {nom: [] for nom in GROUPES}
    temoin = []
    for ordre in ordres:
        groupe = classer(ordre, index.get(ordre["coin"], ([], [])))
        comptes[groupe] += 1
        if groupe in groupes:
            groupes[groupe].append(ordre)
            temoin.append(ordre)
    selections = {"TEMOIN_ADMISSIBLE": temoin, **groupes}
    resultats = {nom: (rejouer(rows, livres, taille=EXECUTION["taille_usd"],
                              delai=EXECUTION["delai_ms"], horizon=EXECUTION["horizon_ms"])
                       if rows else None) for nom, rows in selections.items()}
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": manifeste["identite"], "echantillon": len(ordres), "groupes": dict(comptes),
            "replays": resultats, "preuve_economique": False,
            "limites": ["Échantillon externe déjà exploré, sans OOS indépendant.",
                        "Quantités affichées aux trois instants, pas des flux d’ordres identifiés.",
                        "Capital réinitialisé par groupe, coûts ou sorties inconnus non imputés."]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, ref = a.predeclaration.read_bytes(), a.reference.read_bytes()
    config, code = json.loads(brut), sources()
    manifeste = verifier_tranche_preparee(a.tranche)
    correspondances = [t for t in json.loads(ref)["tranches"] if t.get("tranche") == a.tranche.name]
    if (config.get("sources") != code or config.get("parametres") != PARAMETRES
            or config.get("execution") != EXECUTION or config.get("echantillon") != ECHANTILLON
            or config.get("tranche") != a.tranche.name or len(correspondances) != 1
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest()
            or any(config.get(k) != manifeste.get(k) or correspondances[0].get(k) != manifeste.get(k)
                   for k in ("sha256_metaordres", "sha256_carnets"))):
        raise ValueError("préengagement ou référence incompatible")
    resultat = etudier(a.tranche)
    if code != sources() or brut != a.predeclaration.read_bytes() or ref != a.reference.read_bytes():
        raise ValueError("sources ou préengagement modifiés")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(brut).hexdigest()})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"groupes": resultat["groupes"], "preuve_economique": False}))


if __name__ == "__main__":
    main()
