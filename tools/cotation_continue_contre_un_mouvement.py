"""Ordre passif RÉAJUSTÉ CHAQUE SECONDE contre un mouvement rapide, simulé transaction par transaction (4/12/2026).

PAPER, lecture seule, aucun ordre. DEMANDE DE FLORENT, le 4/12/2026 : « Continue » (chantier n° 334, exécution passive).

POURQUOI. L'épreuve « fin de file » (``fin_de_file_frais_reduits.py``) posait UN ordre à la fin de la minute du mouvement :
−5,0 puis −4,3 pb. Le registre des lois laisse une seule porte : « un simulateur de cotation continue (transactions et
cotations une à une) montrant un net positif pour un ordre recoté chaque seconde, PUIS un test en avant ». L'idée : en
suivant le prix seconde par seconde, l'ordre est servi plus loin dans le mouvement, donc plus près de son retour.

L'ÉPREUVE, ÉCRITE AVANT DE LA FAIRE (``PROTOCOLE``, gelé par ``--preenregistrer``).
  * Marchés à frais réduits (``io:``, ``xyz:``) ayant cotations ET transactions au coffre.
  * Déclencheur : à une seconde ronde, le milieu de fourchette a bougé d'au moins 10 (ou 20) pb sur les 300 secondes
    d'avant, l'écart acheteur-vendeur vaut au plus 3 pb ; ensuite 300 s sans nouveau déclencheur sur ce marché.
  * Ordre de 350 USD du côté qui S'OPPOSE au mouvement, au meilleur prix de ce côté (vendeur après une hausse,
    acheteur après une baisse), RÉAJUSTÉ à chaque seconde pendant 60 s, et repassant en fin de file à chaque fois.
  * SERVI, à son prix, seulement si dans la seconde les agresseurs ont traité STRICTEMENT au-delà de son prix pour au
    moins 350 USD (le niveau entier a été consommé, dernier de la file compris). Sinon, rien (ni gain ni coût).
  * Sortie au marché 5, 30 ou 60 minutes après : rachat au prix vendeur / revente au prix acheteur coté à ce moment
    (cotation de moins de 30 s, sinon la ligne est écartée). Frais : 0,3 pb (posé) + 0,9 pb (preneur).
  * Jours de découverte 13 → 22/11, de confirmation 23 → 29/11 ; 2 seuils × 3 durées = 6 tests. RETENU si la borne basse
    à 99 % du net moyen (grappes marché × heure) est positive en découverte ET le net moyen positif en confirmation ;
    retenu reste une PISTE, à geler pour un test en avant sur des jours jamais regardés.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import statistics
import sys
import time
from array import array
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "marches_frais_reduits" / "cotation_continue"
PROTOCOLE: dict[str, Any] = {
    "prefixes": ["io", "xyz"],
    "fenetre_s": 300, "pause_s": 300, "ecart_max_pb": 3.0, "seuils_pb": [10.0, 20.0],
    "taille_usd": 350.0, "attente_s": 60, "durees_s": [300, 1800, 3600], "cotation_max_age_s": 30,
    "frais_pb": 1.2, "niveau": 0.99,
    "decouverte": ["2026-11-13", "2026-11-22"], "confirmation": ["2026-11-23", "2026-11-29"],
}


@dataclass(frozen=True)
class Declencheur:
    coin: str
    seconde_ms: int
    sens_du_mouvement: int          # +1 hausse, −1 baisse


@dataclass(frozen=True)
class Service:
    coin: str
    sens_du_mouvement: int
    prix: float
    instant_ms: int


class Marche:
    """Cotations (instant, acheteur, vendeur) et transactions (instant, prix, notionnel USD, +1 achat / −1 vente) d'un
    marché, triées par instant. Aucune lecture ne regarde au-delà de l'instant demandé."""

    def __init__(self, coin: str = "X") -> None:
        self.coin = coin
        self.t_cot, self.bid, self.ask = array("q"), array("d"), array("d")
        self.t_tr, self.px, self.usd, self.cote = array("q"), array("d"), array("d"), array("b")

    @classmethod
    def depuis(cls, cotations: Iterable[Sequence[float]], transactions: Iterable[Sequence[float]], coin: str = "X") -> Marche:
        m = cls(coin)
        for t, b, a in sorted(cotations):
            m.t_cot.append(int(t)); m.bid.append(float(b)); m.ask.append(float(a))  # noqa: E702
        for t, p, u, c in sorted(transactions):
            m.t_tr.append(int(t)); m.px.append(float(p)); m.usd.append(float(u)); m.cote.append(int(c))  # noqa: E702
        return m

    def cotation_au_plus_tard(self, instant_ms: int, *, age_max_ms: int | None = None) -> tuple[float, float] | None:
        i = bisect.bisect_right(self.t_cot, int(instant_ms)) - 1
        if i < 0 or (age_max_ms is not None and instant_ms - self.t_cot[i] > age_max_ms):
            return None
        return self.bid[i], self.ask[i]


def declencheurs(marche: Marche, *, seuil_pb: float, fenetre_s: int = PROTOCOLE["fenetre_s"], pause_s: int = PROTOCOLE["pause_s"],
                 ecart_max_pb: float = PROTOCOLE["ecart_max_pb"]) -> list[Declencheur]:
    """Secondes rondes où le milieu a bougé d'au moins ``seuil_pb`` sur ``fenetre_s`` avec un écart serré."""
    if not marche.t_cot:
        return []
    sortie: list[Declencheur] = []
    debut = (marche.t_cot[0] // 1000 + fenetre_s) * 1000
    fin = marche.t_cot[-1] // 1000 * 1000
    prochaine = debut
    for seconde in range(debut, fin + 1, 1000):
        if seconde < prochaine:
            continue
        maintenant = marche.cotation_au_plus_tard(seconde, age_max_ms=fenetre_s * 1000)
        avant = marche.cotation_au_plus_tard(seconde - fenetre_s * 1000, age_max_ms=fenetre_s * 1000)
        if maintenant is None or avant is None:
            continue
        mid, mid0 = (maintenant[0] + maintenant[1]) / 2.0, (avant[0] + avant[1]) / 2.0
        if mid <= 0 or mid0 <= 0 or (maintenant[1] - maintenant[0]) / mid * 1e4 > ecart_max_pb:
            continue
        mouvement = (mid / mid0 - 1.0) * 1e4
        if abs(mouvement) >= seuil_pb:
            sortie.append(Declencheur(marche.coin, seconde, 1 if mouvement > 0 else -1))
            prochaine = seconde + pause_s * 1000
    return sortie


def servir(marche: Marche, declencheur: Declencheur, *, taille_usd: float = PROTOCOLE["taille_usd"],
           attente_s: int = PROTOCOLE["attente_s"]) -> Service | None:
    """L'ordre suit le meilleur prix de son côté à chaque seconde ; servi, à son prix, quand les agresseurs traitent
    STRICTEMENT au-delà pour au moins ``taille_usd`` dans la seconde qui suit le réajustement."""
    vend = declencheur.sens_du_mouvement > 0             # après une hausse on vend au prix vendeur
    for k in range(int(attente_s)):
        t = declencheur.seconde_ms + k * 1000
        cot = marche.cotation_au_plus_tard(t, age_max_ms=PROTOCOLE["cotation_max_age_s"] * 1000)
        if cot is None:
            continue
        prix = cot[1] if vend else cot[0]
        i, j = bisect.bisect_right(marche.t_tr, t), bisect.bisect_right(marche.t_tr, t + 1000)
        traverse = sum(marche.usd[x] for x in range(i, j)
                       if (vend and marche.cote[x] > 0 and marche.px[x] > prix) or (not vend and marche.cote[x] < 0 and marche.px[x] < prix))
        if traverse >= taille_usd:
            return Service(declencheur.coin, declencheur.sens_du_mouvement, prix, t + 1000)
    return None


def net_apres(marche: Marche, service: Service, *, duree_s: int, frais_pb: float = PROTOCOLE["frais_pb"]) -> float | None:
    """Net en pb : sortie au marché ``duree_s`` après le service, au vrai prix coté (moins de 30 s), frais compris."""
    cot = marche.cotation_au_plus_tard(service.instant_ms + duree_s * 1000, age_max_ms=PROTOCOLE["cotation_max_age_s"] * 1000)
    if cot is None:
        return None
    if service.sens_du_mouvement > 0:                     # vendu : on rachète au prix vendeur
        return (service.prix - cot[1]) / service.prix * 1e4 - frais_pb
    return (cot[0] - service.prix) / service.prix * 1e4 - frais_pb


def _borne(lignes: Sequence[tuple[str, int, float]], niveau: float) -> dict[str, Any]:
    grappes: dict[tuple[str, int], list[float]] = {}
    for coin, instant, net in lignes:
        grappes.setdefault((coin, instant // 3_600_000), []).append(net)
    moyennes = [statistics.mean(v) for v in grappes.values()]
    if len(moyennes) < 3:
        return {"servis": len(lignes), "grappes": len(moyennes), "net_moyen_pb": None, "borne_basse_pb": None}
    z = statistics.NormalDist().inv_cdf(niveau)
    m = statistics.mean(moyennes)
    return {"servis": len(lignes), "grappes": len(moyennes), "net_moyen_pb": round(m, 3),
            "borne_basse_pb": round(m - z * statistics.stdev(moyennes) / math.sqrt(len(moyennes)), 3)}


# ====================================================================================== lecture du coffre et mesure
#: La collecte passe d'abord : sous ce seuil de mémoire libre, la lecture s'arrête proprement (rien n'est mesuré).
MEMOIRE_LIBRE_MIN_GO = 2.0


class MemoireInsuffisante(RuntimeError):
    """La machine manque de mémoire : la mesure s'arrête pour protéger les collecteurs."""


def _memoire_libre_go() -> float:
    import psutil

    return psutil.virtual_memory().available / 1e9


def charger(racine: Path, debut: str, fin: str, dire: Callable[[str], None] = print,
            memoire_libre: Callable[[], float] = _memoire_libre_go) -> dict[str, Marche]:
    """Une lecture des fragments de cotations et de transactions qui portent des marchés à frais réduits sur ces jours.
    Économe : tableaux compacts, une cotation identique à la précédente du même marché n'est pas gardée deux fois."""
    import numpy as np

    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    index = json.loads((racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    # 4/12/2026 : les fragments récents écrivent le JSON COMPACT (« "coin":"xyz:CL" ») ; ne chercher que la forme
    # espacée sautait tous les jours de confirmation (première mesure invalidée, gardée sous un nom explicite).
    cles = tuple(f'"coin":{espace}"{p}:' for p in PROTOCOLE["prefixes"] for espace in ("", " "))
    cot: dict[str, tuple[array, array, array]] = {}
    tr: dict[str, tuple[array, array, array, array]] = {}
    dernier: dict[str, tuple[float, float]] = {}
    for famille in ("bbo", "trades_marche"):
        fragments = [s for s in index["shards"] if s.get("famille") == famille
                     and any(":" in str(c) for c in s.get("coins") or [])
                     and any(debut <= j <= fin for j in s.get("jours") or [])]
        dire(f"{famille} : {len(fragments)} fragments à lire")
        for rang, s in enumerate(fragments, 1):
            if memoire_libre() < MEMOIRE_LIBRE_MIN_GO:
                raise MemoireInsuffisante(f"moins de {MEMOIRE_LIBRE_MIN_GO} Go libres : arrêt pour protéger la collecte")
            with ouvrir_lecture(racine / s["shard"], "rt", encoding="utf-8", errors="replace") as flux:
                for ligne in flux:
                    if not any(c in ligne for c in cles):
                        continue
                    d = json.loads(ligne)
                    t, coin = d.get("exchange_ts_ms"), str(d.get("coin"))
                    if not isinstance(t, int):
                        continue
                    if famille == "bbo" and d.get("bid_px") and d.get("ask_px"):
                        b, a = float(d["bid_px"]), float(d["ask_px"])
                        if dernier.get(coin) == (b, a):
                            continue
                        dernier[coin] = (b, a)
                        tt, bb, aa = cot.setdefault(coin, (array("q"), array("d"), array("d")))
                        tt.append(t); bb.append(b); aa.append(a)  # noqa: E702
                    elif famille == "trades_marche" and d.get("price") and d.get("size"):
                        cote = 1 if d.get("aggressor_side") == "BUY" else -1 if d.get("aggressor_side") == "SELL" else 0
                        if cote:
                            tt, pp, uu, cc = tr.setdefault(coin, (array("q"), array("d"), array("d"), array("b")))
                            p = float(d["price"])
                            tt.append(t); pp.append(p); uu.append(p * float(d["size"])); cc.append(cote)  # noqa: E702
            if rang % 50 == 0:
                dire(f"   {famille} : {rang}/{len(fragments)} fragments lus ; {_memoire_libre_go():.1f} Go libres")
    marches: dict[str, Marche] = {}
    for coin in sorted(set(cot) & set(tr)):
        m = Marche(coin)
        tt, bb, aa = (np.frombuffer(x, dtype=d) for x, d in zip(cot.pop(coin), ("i8", "f8", "f8"), strict=True))
        ordre = np.argsort(tt, kind="stable")
        m.t_cot, m.bid, m.ask = array("q", tt[ordre].tolist()), array("d", bb[ordre].tolist()), array("d", aa[ordre].tolist())
        t2, p2, u2, c2 = (np.frombuffer(x, dtype=d) for x, d in zip(tr.pop(coin), ("i8", "f8", "f8", "i1"), strict=True))
        ordre = np.argsort(t2, kind="stable")
        m.t_tr, m.px = array("q", t2[ordre].tolist()), array("d", p2[ordre].tolist())
        m.usd, m.cote = array("d", u2[ordre].tolist()), array("b", c2[ordre].tolist())
        marches[coin] = m
    return marches


def mesurer(marches: dict[str, Marche]) -> dict[str, Any]:
    from datetime import datetime, timezone

    def jour(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")

    niveau = PROTOCOLE["niveau"]
    resultats: dict[str, Any] = {}
    for seuil in PROTOCOLE["seuils_pb"]:
        services = []
        declenches = 0
        for marche in marches.values():
            for d in declencheurs(marche, seuil_pb=seuil):
                declenches += 1
                s = servir(marche, d)
                if s is not None:
                    services.append((marche, s))
        for duree in PROTOCOLE["durees_s"]:
            periodes: dict[str, list[tuple[str, int, float]]] = {"decouverte": [], "confirmation": []}
            for marche, s in services:
                net = net_apres(marche, s, duree_s=duree)
                if net is None:
                    continue
                j = jour(s.instant_ms)
                for nom, (a, b) in (("decouverte", PROTOCOLE["decouverte"]), ("confirmation", PROTOCOLE["confirmation"])):
                    if a <= j <= b:
                        periodes[nom].append((s.coin, s.instant_ms, net))
            dec, conf = _borne(periodes["decouverte"], niveau), _borne(periodes["confirmation"], niveau)
            retenu = bool((dec["borne_basse_pb"] or -1) > 0 and (conf["net_moyen_pb"] or -1) > 0)
            resultats[f"{int(seuil)}pb_{duree // 60}min"] = {"declencheurs": declenches, "servis_total": len(services),
                                                            "decouverte": dec, "confirmation": conf, "retenu": retenu}
    return resultats


def _empreinte(objet: Any) -> str:
    return hashlib.sha256(json.dumps(objet, sort_keys=True).encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Ordre passif réajusté chaque seconde contre un mouvement rapide (PAPER).")
    groupe = p.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--preenregistrer", action="store_true")
    groupe.add_argument("--mesurer", action="store_true")
    args = p.parse_args(argv)
    dossier = RACINE / SORTIE
    dossier.mkdir(parents=True, exist_ok=True)
    pre, res = dossier / "COTATION_CONTINUE_PREENREGISTREMENT.json", dossier / "COTATION_CONTINUE_RESULTAT.json"
    if args.preenregistrer:
        if pre.exists():
            print(f"[REFUS] déjà pré-enregistré : {pre}")
            return 2
        pre.write_text(json.dumps({"protocole": PROTOCOLE, "empreinte": _empreinte(PROTOCOLE),
                                   "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "paper_read_only": True},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"pré-enregistré : {pre}")
        return 0
    if res.exists():
        print(f"[REFUS] déjà mesuré une fois : {res}")
        return 2
    gele = json.loads(pre.read_text(encoding="utf-8")) if pre.exists() else {}
    if gele.get("empreinte") != _empreinte(PROTOCOLE):
        print("[REFUS] pas de pré-enregistrement, ou protocole modifié : rien n'est mesuré.")
        return 2
    debut = time.time()
    marches = charger(RACINE, PROTOCOLE["decouverte"][0], PROTOCOLE["confirmation"][1], dire=lambda t: print(t, flush=True))
    print(f"{len(marches)} marchés avec cotations et transactions ; mesure…", flush=True)
    resultats = mesurer(marches)
    for cle, r in resultats.items():
        d, c = r["decouverte"], r["confirmation"]
        print(f"{cle:>10} : servis {d['servis']}+{c['servis']} | découverte net {d['net_moyen_pb']} pb, borne basse "
              f"{d['borne_basse_pb']} | confirmation net {c['net_moyen_pb']} pb -> {'RETENU (piste)' if r['retenu'] else 'non retenu'}")
    res.write_text(json.dumps({"empreinte": gele["empreinte"], "marches": len(marches), "resultats": resultats,
                               "duree_s": round(time.time() - debut), "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z")},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
