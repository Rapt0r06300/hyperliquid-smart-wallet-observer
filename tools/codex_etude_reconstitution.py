"""Mesure exploratoire de la profondeur passée sur une tranche locale vérifiée.

Le markout médian est descriptif. Il ne constitue pas un PnL PAPER et ne
remplace ni le replay exécutable ni une validation SAFE indépendante.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting.copy_vault_executable import _observed_book_epoch_rejection  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.normalization.l2_book import normalize_l2_levels  # noqa: E402
from hl_observer.research.book_resiliency import fraction_restauree_depuis_creux  # noqa: E402

FENETRE_MS = 5_000
HORIZON_MS = 60_000
RETARD_MAX_MS = 10_000


def _mesure_carnet(row: dict[str, Any]) -> tuple[float, float, float] | None:
    """Retourne les profondeurs bid/ask en USD et le milieu d'un carnet valide."""
    if row.get("causal_observation") is not True:
        return None
    t, reception = row.get("ts_ms"), row.get("received_at_ms")
    if type(t) is not int or type(reception) is not int or not 0 < t <= reception:
        return None
    bids = normalize_l2_levels(row.get("bids5"), side="bid")
    asks = normalize_l2_levels(row.get("asks5"), side="ask")
    if bids is None or asks is None or bids[0][0] >= asks[0][0]:
        return None
    bid = sum(p * q for p, q in bids)
    ask = sum(p * q for p, q in asks)
    milieu = (bids[0][0] + asks[0][0]) / 2
    return (bid, ask, milieu) if all(math.isfinite(x) and x > 0 for x in (bid, ask, milieu)) else None


def mesurer(ordre: dict[str, Any], livres: list[dict[str, Any]], temps: list[int], *,
           fenetre_ms: int = FENETRE_MS, horizon_ms: int = HORIZON_MS,
           retard_max_ms: int = RETARD_MAX_MS) -> tuple[str, float | None]:
    """Classe la récupération connue au signal et mesure séparément le markout futur."""
    if any(type(x) is not int or x <= 0 for x in (fenetre_ms, horizon_ms, retard_max_ms)):
        raise ValueError("durées strictement positives requises")
    signal, direction = ordre.get("signal_ts_ms"), ordre.get("direction")
    if type(signal) is not int or signal <= 0 or type(direction) is not int or direction not in (-1, 1):
        return "SIGNAL_INVALIDE", None
    if ordre.get("causal_forward_eligible") is not True or ordre.get("signal_time_basis") != "LOCAL_RECEIPT":
        return "SIGNAL_NON_OBSERVE", None
    debut = bisect.bisect_right(temps, signal - fenetre_ms) - 1
    fin = bisect.bisect_right(temps, signal) - 1
    futur = bisect.bisect_left(temps, signal + horizon_ms)
    if debut < 0 or fin <= debut or futur >= len(livres):
        return "COUVERTURE_INSUFFISANTE", None
    if signal - temps[fin] > retard_max_ms or signal - fenetre_ms - temps[debut] > retard_max_ms:
        return "REFERENCE_PERIMEE", None
    if temps[futur] - (signal + horizon_ms) > retard_max_ms:
        return "SORTIE_TROP_TARDIVE", None
    passe = livres[debut:fin + 1]
    reference, sortie = livres[fin], livres[futur]
    # La caractéristique exige un flux continu jusqu'au signal. Le label est
    # un markout entre deux milieux observés, sans hypothèse sur le trajet :
    # une reconnexion après le signal ne rend pas à elle seule ce prix inconnu.
    if (_observed_book_epoch_rejection((passe[0], reference, reference), require_proven_identity=True)
            or _observed_book_epoch_rejection((sortie, sortie, sortie), require_proven_identity=True)):
        return "CONNEXION_OU_GAP", None
    mesures = [_mesure_carnet(row) for row in passe]
    mesure_sortie = _mesure_carnet(sortie)
    if (any(m is None for m in mesures) or mesure_sortie is None
            or any(row["received_at_ms"] > signal for row in passe)
            or sortie["received_at_ms"] > signal + horizon_ms + retard_max_ms):
        return "CARNET_NON_CAUSAL_OU_INVALIDE", None
    if any(_observed_book_epoch_rejection((passe[0], row, reference), require_proven_identity=True)
           for row in passe):
        return "CONNEXION_OU_GAP", None
    if any(b - a > retard_max_ms for a, b in zip(temps[debut:fin], temps[debut + 1:fin + 1], strict=True)):
        return "LACUNE_DANS_LA_FENETRE", None
    cote = 1 if direction == 1 else 0  # côté consommé à l'entrée
    profondeurs = [m[cote] for m in mesures if m is not None]
    fraction = fraction_restauree_depuis_creux(profondeurs)
    if fraction is None:
        return "AUCUNE_DEPLETION_OBSERVEE", None
    groupe = "RECUPERATION_AU_MOINS_MOITIE" if fraction >= 0.5 else "RECUPERATION_MOINS_MOITIE"
    milieu = mesures[-1][2]
    markout = direction * (mesure_sortie[2] / milieu - 1) * 10_000
    return groupe, markout


def etudier(dossier: Path, *, fenetre_ms: int = FENETRE_MS, horizon_ms: int = HORIZON_MS,
            retard_max_ms: int = RETARD_MAX_MS) -> dict[str, Any]:
    manifeste = verifier_tranche_preparee(dossier)
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    livres: dict[str, list[dict[str, Any]]] = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres:
                raise ValueError("marché présent dans plusieurs blocs")
            if any(row.get("coin") != coin for row in bloc["carnets"]):
                raise ValueError("marché incompatible avec le bloc de carnets")
            livres[coin] = bloc["carnets"]
    temps = {coin: [r["ts_ms"] for r in rows] for coin, rows in livres.items()}
    if any(any(type(t) is not int or t <= 0 for t in ts) or ts != sorted(ts) for ts in temps.values()):
        raise ValueError("horodatages de carnet invalides ou désordonnés")
    comptes: Counter[str] = Counter()
    valeurs: dict[str, list[float]] = defaultdict(list)
    for ordre in ordres:
        coin = ordre.get("coin")
        groupe, markout = mesurer(ordre, livres.get(coin, []), temps.get(coin, []), fenetre_ms=fenetre_ms,
                                  horizon_ms=horizon_ms, retard_max_ms=retard_max_ms)
        comptes[groupe] += 1
        if markout is not None:
            valeurs[groupe].append(markout)
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("manifeste modifié pendant la lecture")
    dependances = ("src/hl_observer/research/book_resiliency.py", "src/hl_observer/normalization/l2_book.py",
                   "src/hl_observer/backtesting/copy_vault_executable.py",
                   "src/hl_observer/backtesting/copy_vault_labo_deux_phases.py")
    return {"schema": "alina.etude_reconstitution.v1", "statut": "EXPLORATOIRE_LOCAL",
            "tranche": dossier.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"],
            "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "dependances_sha256": {p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest() for p in dependances},
            "parametres": {"fenetre_ms": fenetre_ms, "horizon_ms": horizon_ms, "retard_max_ms": retard_max_ms,
                           "fraction_recuperation": 0.5}, "ordres": len(ordres), "comptes": dict(comptes),
            "markout_milieu_pb": {g: {"n": len(v), "moyenne": statistics.mean(v), "mediane": statistics.median(v)}
                                  for g, v in valeurs.items()},
            "limites": ["Tranche locale historique, provenance SAFE non établie.",
                        "Markout au milieu, sans frais, funding ni latence d'exécution.",
                        "Épisodes possiblement dépendants et sélectionnés par disponibilité des carnets.",
                        "Aucune preuve économique ni promotion."]}


def comparer_groupes(resultats: list[dict[str, Any]]) -> dict[str, Any]:
    """Écarts descriptifs par tranche, sans supposer les observations indépendantes."""
    ecarts = []
    for resultat in resultats:
        groupes = resultat["markout_milieu_pb"]
        a = groupes.get("RECUPERATION_AU_MOINS_MOITIE")
        b = groupes.get("RECUPERATION_MOINS_MOITIE")
        if a and b:
            ecarts.append({"tranche": resultat["tranche"], "n_recuperation": a["n"], "n_faible": b["n"],
                           "ecart_moyen_pb": a["moyenne"] - b["moyenne"]})
    return {"ecarts_par_tranche": ecarts, "tranches_comparables": len(ecarts),
            "ecarts_positifs": sum(e["ecart_moyen_pb"] > 0 for e in ecarts),
            "limite": "Comparaison descriptive non appariée, sans contrôle de multiplicité ni preuve économique."}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tranche", type=Path)
    parser.add_argument("--fenetre-ms", type=int, default=FENETRE_MS)
    parser.add_argument("--horizon-ms", type=int, default=HORIZON_MS)
    parser.add_argument("--retard-max-ms", type=int, default=RETARD_MAX_MS)
    parser.add_argument("--pas-tranches", type=int, help="Échantillonner une tranche sur ce pas dans le dossier")
    parser.add_argument("--premier-indice", type=int, default=0)
    args = parser.parse_args()
    parametres = {"fenetre_ms": args.fenetre_ms, "horizon_ms": args.horizon_ms, "retard_max_ms": args.retard_max_ms}
    if args.pas_tranches is None:
        rapport = etudier(args.tranche, **parametres)
    else:
        if args.pas_tranches <= 0 or args.premier_indice < 0:
            parser.error("pas positif et premier indice non négatif requis")
        tranches = sorted(p for p in args.tranche.glob("t*") if p.is_dir())
        indices = list(range(args.premier_indice, len(tranches), args.pas_tranches))
        if not indices:
            parser.error("aucune tranche sélectionnée")
        resultats = [etudier(tranches[i], **parametres) for i in indices]
        rapport = {"indices": indices, "nombre_tranches": len(tranches), "resultats": resultats,
                   "comparaison": comparer_groupes(resultats)}
    print(json.dumps(rapport, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
