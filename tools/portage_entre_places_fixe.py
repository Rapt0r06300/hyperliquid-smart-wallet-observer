r"""Ecart de funding Hyperliquid - Binance en position FIXE sur les grandes cryptos (30/11/2026). PAPER, lecture seule.

Idee tiree de la veille du 30/11 (Lau, SSRN 6993978) et demandee par Florent (« Fini tous les chantiers ») : le funding
d'Hyperliquid depasserait STRUCTURELLEMENT celui des places centralisees sur les memes actifs (~7 %/an), capte en
position fixe -- contrat VENDU sur Hyperliquid, contrat ACHETE sur Binance -- sans rotation. C'est different de l'idee 83
(rotation hebdomadaire sur 5 petits coins, close : les frais mangeaient le gain).

Univers FIGE avant la mesure (grandes capitalisations presentes sur les deux places) : BTC, ETH, SOL, XRP, DOGE, BNB,
ADA, LINK, AVAX, LTC. Parts egales entre les coins connus de la semaine ; frais (4,5 bps Hyperliquid + 5 bps Binance +
deux demi-ecarts) seulement quand un coin entre ou sort. Donnees et calculs : ceux de ``portage_entre_places_long``.
Robustesse declaree : BTC + ETH seuls ; tous les coins communs (ecart de prix <= 10 % a l'entree).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import facteurs_marche as T  # noqa: E402
import portage_entre_places_long as L  # noqa: E402
from hl_observer.strategies.active_scope import strategy_can_materialize  # noqa: E402

SORTIE = T.RAPPORTS / "PORTAGE_ENTRE_PLACES_FIXE.json"
GRANDES = ("BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "ADA", "LINK", "AVAX", "LTC")


def rejouer_fixe(diff: np.ndarray, base: np.ndarray, cout_bps: np.ndarray, colonnes: list[int], *, bloc: int = L.BLOC,
                 base_max: float = L.ECART_DE_PRIX_MAX) -> list[dict]:
    """Toujours vendeur sur Hyperliquid, acheteur sur Binance, sur ``colonnes``. Un coin est tenu une semaine si son ecart
    de prix est connu et <= ``base_max`` a l'entree ; frais seulement a l'entree et a la sortie d'un coin. Memes lignes
    que ``L.rejouer`` (bps du notionnel total)."""
    n_w = diff.shape[0]
    tenus: set[int] = set()
    semaines = []
    for b in range(bloc, n_w - bloc + 1, bloc):
        entree = base[b - 1]
        cible = {c for c in colonnes if np.isfinite(entree[c]) and abs(entree[c]) <= base_max
                 and np.isfinite(diff[b:b + bloc, c]).mean() >= 0.8}
        frais = sum(cout_bps[c] for c in cible ^ tenus)
        funding = prix = pire = 0.0
        par_coin = {}
        for c in cible:
            f = float(np.nansum(diff[b:b + bloc, c])) * 1e4
            xb = base[b:b + bloc, c]
            connus = xb[np.isfinite(xb)]
            p = -float((connus[-1] if connus.size else entree[c]) - entree[c]) * 1e4
            if connus.size:
                pire = min(pire, float((-(connus - entree[c]) * 1e4).min()))
            funding, prix = funding + f, prix + p
            par_coin[c] = f + p
        parts = max(len(cible), 1)
        semaines.append({"fenetre": int(b), "positions": len(cible), "funding_bps": funding / parts, "prix_bps": prix / parts,
                         "frais_bps": float(frais) / parts, "net_bps": (funding + prix - float(frais)) / parts,
                         "pire_ecart_de_prix_bps": pire, "par_coin": par_coin})
        tenus = cible
    return semaines


def mesurer(root: Path, *, ecrire: bool) -> dict:
    coins, w0, diff, base = L.charger(root)
    demi = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8")).get("demi_ecarts_bps") or {}
    cout = np.array([L.FRAIS_FIXES_BPS + 2.0 * float(demi.get(c, L.DEMI_ECART_DEFAUT_BPS)) for c in coins])
    rang = {c: i for i, c in enumerate(coins)}
    jour = lambda w: T._jour((w0 + w + 1) * L.FENETRE_H // 24)                                        # noqa: E731

    def bloc_de(colonnes: list[int]) -> dict:
        s = rejouer_fixe(diff, base, cout, colonnes)
        par_an: dict[str, list] = {}
        gains: dict[int, float] = {}
        for x in s:
            par_an.setdefault(jour(x["fenetre"])[:4], []).append(x)
            for c, g in x["par_coin"].items():
                gains[c] = gains.get(c, 0.0) + g / max(x["positions"], 1)
        total = sum(gains.values())
        gros = sorted(gains.items(), key=lambda kv: -abs(kv[1]))[:3]
        return {"resume": L.resumer(s), "par_annee": {a: L.resumer(v) for a, v in sorted(par_an.items())},
                "coins_qui_pesent_le_plus (bps cumules)": {coins[c]: round(g) for c, g in gros},
                "part_du_premier_coin": round(abs(gros[0][1]) / abs(total), 2) if gros and total else None,
                "premiere_semaine_investie": next((jour(x["fenetre"]) for x in s if x["positions"]), None)}

    presentes = [c for c in GRANDES if c in rang]
    sortie = {"grandes_presentes_des_deux_cotes": presentes,
              "REGLE_DIX_GRANDES": bloc_de([rang[c] for c in presentes]),
              "ROBUSTESSE_BTC_ETH": bloc_de([rang[c] for c in ("BTC", "ETH") if c in rang]),
              "ROBUSTESSE_tous_les_coins_communs": bloc_de(list(range(len(coins)))),
              "capital": "a 2x de levier par jambe, le capital immobilise vaut le notionnel d'une jambe : rendement sur le capital ~ rendement sur le notionnel",
              "a_100_usdc": "10 coins x 10 USDC par jambe = 100 USDC de notionnel par jambe, tout le compte ; BTC + ETH seuls : 20 USDC",
              "prudences": "il faut un compte Binance (contrats) en plus d'Hyperliquid : disponibilite pour un particulier en France a verifier ; "
                           "deux marges a surveiller ; une place peut plafonner le funding ou fermer d'office ; Binance externe, rangee a part",
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        T._ecrire(root / SORTIE, sortie)
    return sortie


GEL = T.RAPPORTS / "PORTAGE_ENTRE_PLACES_FIXE_GEL.json"
SUIVI = T.RAPPORTS / "SUIVI_PORTAGE_ENTRE_PLACES_FIXE.json"


def geler(root: Path, *, now: float | None = None) -> dict:
    """Ecrit la regle UNE SEULE FOIS (critere declare passe le 30/11 : t 5,42 sur 116 semaines). Jamais reecrit."""
    chemin = root / GEL
    if chemin.is_file():
        return json.loads(chemin.read_text(encoding="utf-8"))
    demi = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8")).get("demi_ecarts_bps") or {}
    gel = {"gele_a": time.time() if now is None else now, "univers": list(GRANDES),
           "regle": "vendeur du contrat Hyperliquid, acheteur du contrat Binance, parts egales, position fixe",
           "frais_entree_bps": {c: round(L.FRAIS_FIXES_BPS + 2.0 * float(demi.get(c, L.DEMI_ECART_DEFAUT_BPS)), 2) for c in GRANDES},
           "frais_sortie": "les memes, provisionnes des l'entree (on compte la position comme si on la fermait chaque jour)",
           "source": "nos releves venue_dispersion (funding horaire des deux places, prix des deux places), PAS l'archive externe",
           "attendu": "+6,7 bps par semaine sur l'historique (2024-2026), +2,1 en 2026",
           "critere": "apres 30 jours au moins : sequence de confiance a 95 % sur le net quotidien ; aucune promotion sans decision de Florent",
           "note": "ecrit une seule fois ; jamais modifie", "paper_read_only": True, "real_execution": False}
    chemin.write_text(json.dumps(gel, ensure_ascii=False, indent=1), encoding="utf-8")
    return gel


def net_depuis_le_gel(heures: dict[str, list[tuple[int, float, float]]], frais_bps: dict[str, float]) -> dict:
    """``heures[coin]`` = [(heure, ecart de funding en bps sur l'heure, ecart de prix en bps)] apres le gel, dans l'ordre.
    Net par coin = funding encaisse - variation de l'ecart de prix (vendeur sur Hyperliquid) - frais d'entree et de sortie."""
    par_coin = {}
    for c, lignes in heures.items():
        if not lignes:
            continue
        funding = float(sum(x[1] for x in lignes if np.isfinite(x[1])))
        prix = [x[2] for x in lignes if np.isfinite(x[2])]
        variation = -(prix[-1] - prix[0]) if len(prix) >= 2 else 0.0
        par_coin[c] = round(funding + variation - 2.0 * float(frais_bps.get(c, 0.0)), 3)
    net = float(np.mean(list(par_coin.values()))) if par_coin else None
    return {"net_bps_du_notionnel": None if net is None else round(net, 3), "par_coin_bps": par_coin}


def suivre(root: Path, *, ecrire: bool, now: float | None = None) -> dict:
    import magasin_barres as M

    gel = json.loads((root / GEL).read_text(encoding="utf-8"))
    h0 = int(float(gel["gele_a"]) // 3600) + 1
    d = M.charger_etats(root, "venue_dispersion", 60)
    d = d[d["coin"].isin(gel["univers"]) & (d["periode"] >= h0)].sort_values("periode")
    heures = {c: [(int(r.periode), float(r.hl_bps_h) - float(r.bin_bps_h), float(r.ecart_prix_bps))
                  for r in g.itertuples()] for c, g in d.groupby("coin")}
    r = net_depuis_le_gel(heures, gel["frais_entree_bps"])
    derniere = int(d["periode"].max()) if len(d) else None
    sortie = {"gele_le": T._jour(int(float(gel["gele_a"]) // 86_400)), "heures_suivies": int(d["periode"].nunique()) if len(d) else 0,
              "derniere_heure": None if derniere is None else T._jour(derniere // 24), **r,
              "sur_100_usdc_usdc": None if r["net_bps_du_notionnel"] is None else round(r["net_bps_du_notionnel"] / 1e4 * 100, 4),
              "calcule_a": time.time() if now is None else now, "paper_read_only": True, "real_execution": False}
    if ecrire:
        (root / SUIVI).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    ap.add_argument("--geler", action="store_true", help="ecrit la regle une seule fois (critere declare passe)")
    ap.add_argument("--suivre", action="store_true", help="suivi PAPER depuis le gel, sur nos releves")
    a = ap.parse_args(argv)
    if not strategy_can_materialize("carry"):
        print("DISABLED_BY_SCOPE: carry", file=sys.stderr)
        return 3
    if a.geler or a.suivre:
        if a.geler:
            print(json.dumps(geler(Path(a.root)), ensure_ascii=False, indent=1))
        if a.suivre:
            print(json.dumps(suivre(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False, indent=1))
        return 0
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    for k, v in s.items():
        if isinstance(v, dict) and "resume" in v:
            print(f"== {k} : {v['resume']}")
            for an, x in v["par_annee"].items():
                print(f"     {an} : {x}")
            print(f"     coins : {v['coins_qui_pesent_le_plus (bps cumules)']} ; premier coin {v['part_du_premier_coin']} ; depuis {v['premiere_semaine_investie']}")
        else:
            print(f"  {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
