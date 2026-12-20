"""PISTE LIBRE « funding entre places » (11/12/2026) — PAPER, lecture seule, le COFFRE seulement.

L'IDÉE (source externe, lue AVANT toute mesure) : Lau, « The Funding Carry and a Cross-Venue Spread on Perpetual
Futures » (SSRN 6993978, juin 2026) mesure que le funding d'Hyperliquid dépasse durablement celui de Binance et Bybit
sur les MÊMES actifs (~7 %/an, t HAC 4 à 8, cinq plis en marche avant). Position statique et neutre au marché : vendre
le contrat Hyperliquid, acheter le même contrat sur Binance, encaisser l'écart de funding.

LES DONNÉES : famille ``venue_dispersion`` du coffre (relevés d'environ une minute, 9/11 → 8/12/2026) : funding horaire
des deux places et prix des deux contrats. Notre seul regard antérieur : 90 h descriptives le 14/11 (moyenne de l'écart
NÉGATIVE, −3,36 %/an), avec l'erreur d'unité ci-dessous.

LES RÈGLES, FIXÉES AVANT LA MESURE (protocole déclaré par ``tools/piste_libre.py declarer``) :
  * un « trade » = une pièce × un jour UTC entier de détention, décidé à 00:00 UTC ; sens +1 = vendre Hyperliquid,
    acheter Binance ; aucune pièce n'est choisie : toutes celles présentes sur les deux places ;
  * funding du jour = moyenne des heures relevées (chaque heure = moyenne de ses relevés) × 24 ; un jour n'est compté
    que si au moins 20 heures sont relevées ;
  * ERREUR D'UNITÉ DU COLLECTEUR : la valeur Binance stockée est toujours « taux ÷ 8 », or beaucoup de contrats Binance
    paient toutes les 4 h ou toutes les heures. La période se déduit du plancher d'intérêt de Binance (0,03 %/jour
    réparti sur les règlements) : stocké 0,125 pb/h → 8 h (×1), 0,0625 → 4 h (×2), 0,015625 → 1 h (×8). Le plancher le
    plus fréquent du jour (au moins 20 % des relevés du jour) donne le facteur ; sans plancher reconnaissable, le jour de
    la pièce n'est pas compté ;
  * prix : premier relevé dans les 10 minutes après 00:00 UTC, au début et à la fin du jour ; gain de prix =
    −rendement du contrat Hyperliquid + rendement du contrat Binance ; une pièce dont les deux prix d'entrée diffèrent
    de plus de 2 % n'est pas comptée ce jour-là (actif différent ou cotation cassée : connu au moment de décider) ;
  * coût : 22 pb l'aller-retour (4 jambes, protocole du 19/07/2026) étalé sur une détention prévue de 30 jours, soit
    22/30 pb par jour ;
  * rien n'est rogné ni lissé ; un relevé illisible est ignoré (jamais remplacé).

    python tools/piste_funding_entre_places.py SORTIE.jsonl

Écrit une ligne par trade {coin, minute, sens, net_pb, funding_pb, prix_pb, facteur_binance} et n'imprime que des
comptes (aucun rendement : la mesure est faite UNE fois par ``piste_libre.py mesurer``).
"""
from __future__ import annotations

import argparse
import calendar
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.datasets.flux_compresse import lister_rubans_complets, ouvrir_lecture  # noqa: E402

FAMILLE = Path("runtime") / "coffre_certifie" / "local" / "shards" / "venue_dispersion"
PREMIER_JOUR, DERNIER_JOUR = "2026-11-10", "2026-12-07"
HEURES_MIN = 20
PLANCHERS = {0.125: 1, 0.0625: 2, 0.015625: 8}
PART_PLANCHER_MIN = 0.20
FENETRE_PRIX_S = 600
ECART_PRIX_MAX = 0.02
COUT_ALLER_RETOUR_PB, DETENTION_PREVUE_JOURS = 22.0, 30
JOUR_S = 86_400


def _fini(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf")


def lire(racine: Path):
    """Les relevés du coffre, sans doublon (même seconde, même pièce)."""
    vus: set[tuple[int, str]] = set()
    # 15/12/2026 - audit D de Grok Bot, P9 : les fragments partis sur GitHub reviennent d'abord ; s'il en manque un,
    # la piste refuse (CoffreIncomplet) au lieu de mesurer moins. La liste lue reste celle d'avant (clair compris).
    lister_rubans_complets(racine / FAMILLE)
    for fichier in sorted((racine / FAMILLE).iterdir()):
        if not fichier.is_file() or ".jsonl" not in fichier.name:
            continue
        with ouvrir_lecture(fichier, "rt", encoding="utf-8") as h:
            for brut in h:
                brut = brut.strip()
                if not brut:
                    continue
                try:
                    r = json.loads(brut)
                except ValueError:
                    continue
                ts, coin = r.get("ts"), r.get("coin")
                if not _fini(ts) or not isinstance(coin, str) or not coin:
                    continue
                cle = (int(round(float(ts) * 1000)), coin)
                if cle in vus:
                    continue
                vus.add(cle)
                yield float(ts), coin, r


def trades(racine: Path) -> tuple[list[dict], dict[str, int]]:
    heures: dict[tuple[str, int, int], list[float]] = defaultdict(lambda: [0.0, 0.0, 0])   # (coin, jour, heure)
    planchers: dict[tuple[str, int], dict[float, int]] = defaultdict(lambda: defaultdict(int))
    releves_jour: dict[tuple[str, int], int] = defaultdict(int)
    prix: dict[tuple[str, int], tuple[float, float, float]] = {}                             # premier relevé après 00:00
    comptes = {"releves": 0, "releves_illisibles": 0}
    for ts, coin, r in lire(racine):
        hl, bn = r.get("hl_bps_h"), r.get("bin_bps_h")
        if not (_fini(hl) and _fini(bn)):
            comptes["releves_illisibles"] += 1
            continue
        comptes["releves"] += 1
        j = int(ts // JOUR_S)
        h = int((ts - j * JOUR_S) // 3600)
        case = heures[(coin, j, h)]
        case[0] += float(hl)
        case[1] += float(bn)
        case[2] += 1
        releves_jour[(coin, j)] += 1
        arrondi = round(float(bn), 6)
        if arrondi in PLANCHERS:
            planchers[(coin, j)][arrondi] += 1
        if ts - j * JOUR_S < FENETRE_PRIX_S:
            px_hl, px_bn = r.get("hl_px"), r.get("bin_px")
            if _fini(px_hl) and _fini(px_bn) and px_hl > 0 and px_bn > 0:
                deja = prix.get((coin, j))
                if deja is None or ts < deja[0]:
                    prix[(coin, j)] = (ts, float(px_hl), float(px_bn))
    par_jour: dict[tuple[str, int], list[tuple[float, float]]] = defaultdict(list)
    for (coin, j, _h), (s_hl, s_bn, n) in heures.items():
        par_jour[(coin, j)].append((s_hl / n, s_bn / n))
    premier = calendar.timegm(time.strptime(PREMIER_JOUR, "%Y-%m-%d")) // JOUR_S
    dernier = calendar.timegm(time.strptime(DERNIER_JOUR, "%Y-%m-%d")) // JOUR_S
    sortie: list[dict] = []
    refus = defaultdict(int)
    cout_jour = COUT_ALLER_RETOUR_PB / DETENTION_PREVUE_JOURS
    for (coin, j), hs in sorted(par_jour.items()):
        if not premier <= j <= dernier:
            continue
        if len(hs) < HEURES_MIN:
            refus["moins_de_20_heures"] += 1
            continue
        comptes_planchers = planchers.get((coin, j)) or {}
        if not comptes_planchers:
            refus["periode_binance_inconnue"] += 1
            continue
        plancher, n_plancher = max(comptes_planchers.items(), key=lambda kv: (kv[1], kv[0]))
        if n_plancher < PART_PLANCHER_MIN * releves_jour[(coin, j)]:
            refus["periode_binance_inconnue"] += 1
            continue
        facteur = PLANCHERS[plancher]
        debut, fin = prix.get((coin, j)), prix.get((coin, j + 1))
        if debut is None or fin is None:
            refus["prix_absent_au_debut_ou_a_la_fin"] += 1
            continue
        if abs(debut[1] / debut[2] - 1.0) > ECART_PRIX_MAX:
            refus["prix_trop_differents_a_l_entree"] += 1
            continue
        funding_pb = sum(hl - bn * facteur for hl, bn in hs) / len(hs) * 24.0
        prix_pb = (-(fin[1] / debut[1] - 1.0) + (fin[2] / debut[2] - 1.0)) * 1e4
        sortie.append({"coin": coin, "minute": j * 1440, "sens": 1, "net_pb": round(funding_pb + prix_pb - cout_jour, 6),
                       "funding_pb": round(funding_pb, 6), "prix_pb": round(prix_pb, 6), "facteur_binance": facteur})
    comptes.update({"trades": len(sortie), "pieces": len({t["coin"] for t in sortie}),
                    "jours": len({t["minute"] for t in sortie}), **{f"refus_{k}": v for k, v in sorted(refus.items())},
                    "facteur_x1": sum(1 for t in sortie if t["facteur_binance"] == 1),
                    "facteur_x2": sum(1 for t in sortie if t["facteur_binance"] == 2),
                    "facteur_x8": sum(1 for t in sortie if t["facteur_binance"] == 8)})
    return sortie, comptes


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Piste libre : funding entre places (PAPER, lecture seule).")
    p.add_argument("sortie")
    a = p.parse_args(argv)
    lignes, comptes = trades(RACINE)
    chemin = Path(a.sortie)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with open(chemin, "w", encoding="utf-8", newline="\n") as h:
        for t in lignes:
            h.write(json.dumps(t, ensure_ascii=False) + "\n")
    print(json.dumps(comptes, ensure_ascii=False))
    return 0 if lignes else 3


if __name__ == "__main__":
    sys.exit(main())
