r"""Portage couvert -- suivi PAPER avec les VRAIS prix des deux jambes (29/11/2026). Lecture seule, hors famille CopyVault.

Le portage couvert : tenir un coin au comptant et vendre autant de son contrat perpetuel ; le prix ne compte plus, on
encaisse le funding quand il est positif. L'etude du 26/11 l'estimait a ~7-8 % par an sur les gros coins, mais sur
l'historique seul et sans le prix de la jambe au comptant. Ici, la regle est GELEE une fois, puis mesuree en avant :
  gain = funding encaisse depuis le gel + variation de l'ecart contrat / comptant - frais d'entree et de sortie.

Regle (declaree avant mesure) : parmi les coins qui ont une paire au comptant liquide sur Hyperliquid (>= 1 M USD par
jour) ET un contrat perpetuel, les 3 dont le funding des 30 derniers jours est le plus haut, s'il est positif ; parts
egales ; aucune position si aucun funding n'est positif. Frais comptes : 27 bps aller-retour par position (comptant
7 bps, contrat 4,5 bps, 2 bps d'ecart, a l'entree et a la sortie). Le capital immobilise vaut deux fois le notionnel.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import collecter_spot_ctx as S  # noqa: E402
import facteurs_marche as T  # noqa: E402
from collecter_asset_ctx import parser_ctx_complet  # noqa: E402
from hl_observer.strategies.active_scope import strategy_can_materialize  # noqa: E402

GEL = T.RAPPORTS / "PORTAGE_COUVERT_GEL.json"
SUIVI = T.RAPPORTS / "SUIVI_PORTAGE_COUVERT.json"
K, VOLUME_MIN_USD, FRAIS_ALLER_RETOUR = 3, 1e6, 27e-4
STABLES = {"USDC", "USDT0", "USDE", "USDH", "FEUSD", "USDXL", "USR"}


def couvrables(spot: dict[str, dict], perps: dict[str, dict]) -> dict[str, dict]:
    """Coin perpetuel -> sa paire au comptant la plus traitee. Un jeton « UBTC » (pont Unit) couvre « BTC » ; un jeton
    du meme nom que le contrat le couvre aussi. Stables et paires peu traitees ecartes ; jamais de rapprochement devine."""
    sortie: dict[str, dict] = {}
    for paire, d in spot.items():
        base = d["base"]
        if d["cote"] != "USDC" or base in STABLES or d.get("mid") is None or d["vol24h"] < VOLUME_MIN_USD:
            continue
        coin = base if base in perps else (base[1:] if base.startswith("U") and base[1:] in perps else None)
        if coin and (coin not in sortie or d["vol24h"] > sortie[coin]["vol24h"]):
            sortie[coin] = {"paire": paire, "base": base, "spot": float(d["mid"]), "perp": float(perps[coin]["mark"]),
                            "vol24h": d["vol24h"]}
    return sortie


def funding_30j(funding: dict[str, Any], coins: list[str], dernier_jour: int) -> dict[str, float | None]:
    """Somme du funding des 30 derniers jours COMPLETS (au moins 20 heures chacun) ; None si moins de 25 jours lisibles."""
    sortie: dict[str, float | None] = {}
    j0, somme, heures = int(funding["jour0"]), np.asarray(funding["somme"]), np.asarray(funding["heures"])
    for coin in coins:
        if coin not in funding["coins"]:
            sortie[coin] = None
            continue
        i = funding["coins"].index(coin)
        a, b = dernier_jour - 29 - j0, dernier_jour - j0 + 1
        if a < 0 or b > somme.shape[1]:
            sortie[coin] = None
            continue
        ok = heures[i, a:b] >= 20
        sortie[coin] = float(somme[i, a:b][ok].sum() * 30 / ok.sum()) if ok.sum() >= 25 else None
    return sortie


def choisir(candidats: dict[str, dict], f30: dict[str, float | None], k: int = K) -> list[str]:
    positifs = sorted(((f30[c], c) for c in candidats if f30.get(c) is not None and f30[c] > 0), reverse=True)
    return [c for _, c in positifs[:k]]


def lire_marches(poster: Callable[..., Any]) -> tuple[dict[str, dict], dict[str, dict]]:
    """Deux lectures publiques au meme instant : comptant et contrats."""
    return S.parser_spot(poster({"type": "spotMetaAndAssetCtxs"})), parser_ctx_complet(poster({"type": "metaAndAssetCtxs"}))


def geler(root: Path, *, poster: Callable[..., Any] = S._post_info, now: float | None = None) -> dict:
    cible = root / GEL
    if cible.is_file():
        return json.loads(cible.read_text(encoding="utf-8"))
    t = now if now is not None else time.time()
    spot, perps = lire_marches(poster)
    candidats = couvrables(spot, perps)
    funding = T.funding(root)
    dernier_complet = int(t // 86_400) - 1
    f30 = funding_30j(funding, sorted(candidats), dernier_complet)
    choisis = choisir(candidats, f30)
    gel = {"gele_a": t, "jour_gel": int(t // 86_400), "regle": __doc__.split("Regle (declaree avant mesure) : ")[1].strip(),
           "candidats": {c: {**d, "funding_30j_pct": None if f30[c] is None else round(f30[c] * 100, 3)} for c, d in candidats.items()},
           "positions": {c: {"paire": candidats[c]["paire"], "spot_entree": candidats[c]["spot"], "perp_entree": candidats[c]["perp"]}
                         for c in choisis},
           "note": "ecrit une seule fois ; jamais modifie", "paper_read_only": True, "real_execution": False}
    T._ecrire(cible, gel)
    return gel


def suivre(root: Path, *, ecrire: bool, poster: Callable[..., Any] = S._post_info, now: float | None = None) -> dict:
    gel = json.loads((root / GEL).read_text(encoding="utf-8"))
    t = now if now is not None else time.time()
    sortie: dict[str, Any] = {"gele_le": T._jour(int(gel["jour_gel"])), "positions": {}, "calcule_a": t,
                              "paper_read_only": True, "real_execution": False}
    if not gel["positions"]:
        sortie["etat"] = "AUCUNE POSITION : aucun funding positif au gel"
    else:
        try:
            spot, perps = lire_marches(poster)
        except Exception as e:  # noqa: BLE001 -- sans prix frais, rien n'est mesure (jamais un prix suppose)
            sortie["etat"] = f"NON MESURE : lecture des prix impossible ({type(e).__name__})"
            spot, perps = {}, {}
        funding = T.funding(root)
        j0, somme, heures = int(funding["jour0"]), np.asarray(funding["somme"]), np.asarray(funding["heures"])
        nets = []
        for coin, p in gel["positions"].items():
            ligne: dict[str, Any] = {}
            if coin in funding["coins"]:
                i, a = funding["coins"].index(coin), int(gel["jour_gel"]) + 1 - j0          # jours STRICTEMENT apres le gel
                complets = heures[i, a:] >= 20 if 0 <= a < somme.shape[1] else np.array([], dtype=bool)
                ligne["jours_de_funding"] = int(complets.sum())
                ligne["funding_pct"] = round(float(somme[i, a:][complets].sum() * 100), 4) if complets.any() else 0.0
            if p["paire"] in spot and coin in perps and spot[p["paire"]].get("mid"):
                ecart = (spot[p["paire"]]["mid"] / p["spot_entree"] - 1.0) - (perps[coin]["mark"] / p["perp_entree"] - 1.0)
                ligne["ecart_pct"] = round(float(ecart * 100), 4)
            if "funding_pct" in ligne and "ecart_pct" in ligne:
                ligne["net_pct_du_notionnel"] = round(ligne["funding_pct"] + ligne["ecart_pct"] - FRAIS_ALLER_RETOUR * 100, 4)
                nets.append(ligne["net_pct_du_notionnel"])
            sortie["positions"][coin] = ligne
        if nets and len(nets) == len(gel["positions"]):
            sortie["net_pct_du_capital"] = round(float(np.mean(nets)) / 2.0, 4)             # capital = 2 x le notionnel
            sortie["etat"] = "MESURE"
        sortie.setdefault("etat", "PARTIEL : une jambe sans prix frais")
    if ecrire:
        T._ecrire(root / SUIVI, sortie)
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--geler", action="store_true", help="fige UNE fois la selection et les prix d'entree")
    ap.add_argument("--suivi", action="store_true")
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    if not strategy_can_materialize("carry"):
        print("DISABLED_BY_SCOPE: carry", file=sys.stderr)
        return 3
    if a.geler:
        g = geler(Path(a.root))
        print(json.dumps({"candidats": g["candidats"], "positions": g["positions"]}, ensure_ascii=False, indent=1))
    if a.suivi:
        print(json.dumps(suivre(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
