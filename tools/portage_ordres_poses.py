"""PORTAGE COUVERT EN ORDRES POSÉS — combien coûte un passage de la jambe « contrat » ? (4/12/2026). PAPER, lecture seule.

DEMANDE DE FLORENT, le 4/12/2026 : idées « 2 + 4 » (portage intelligent en ordres posés) — « Oui ». Le portage couvert
gelé compte 27 pb l'aller-retour (comptant 7 pb, contrat 4,5 pb, écart 2 pb, à l'entrée et à la sortie) ; ses passages
sont rares et ses deux jambes se couvrent : un ordre posé n'y risque pas le « servi au pire moment » qui a réfuté le posé
sur les mouvements rapides. La seule question est le COÛT d'un passage. Seule la jambe CONTRAT est mesurable : le coffre
n'a pas encore de cotations du comptant (elles arrivent : rattrapage et collecte du 4/12).

L'ÉPREUVE, ÉCRITE AVANT DE LA FAIRE (``PROTOCOLE``, gelé par ``--preenregistrer``) :
  * marchés BTC, ETH, SOL, XRP (cotations et transactions à la seconde du coffre : familles micro_bbo et micro_trades) ;
  * à chaque heure pile où une cotation fraîche existe, un achat ET une vente de 100 USD ;
  * TRAVERSER : au prix d'en face tout de suite, frais de preneur 4,5 pb ;
  * POSER : au meilleur prix de son côté, réajusté chaque seconde, servi à son prix seulement si des agresseurs traitent
    STRICTEMENT au-delà pour au moins 100 USD ; frais de teneur 1,5 pb ; pas servi après 1, 5, 15 ou 60 minutes : on
    traverse alors (preneur), et le mouvement subi pendant l'attente est COMPTÉ ;
  * coût d'un passage = écart au milieu coté de l'instant de décision + frais, en pb ; économie = traverser − poser ;
  * jours de découverte 7 → 22/11, de confirmation 23/11 → 4/12 ; RETENU si la borne basse à 99 % (grappes marché ×
    jour) de l'économie est positive en découverte ET l'économie moyenne positive en confirmation (4 attentes).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
import time
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import cotation_continue_contre_un_mouvement as C  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "portage_ordres_poses"
PROTOCOLE: dict[str, Any] = {
    "coins": ["BTC", "ETH", "SOL", "XRP"], "taille_usd": 100.0, "attentes_s": [60, 300, 900, 3600],
    "frais_preneur_pb": 4.5, "frais_teneur_pb": 1.5, "cotation_max_age_s": 30, "niveau": 0.99,
    "decouverte": ["2026-11-07", "2026-11-22"], "confirmation": ["2026-11-23", "2026-12-04"],
    "cotations": "la derniere de chaque seconde (toutes les lectures se font aux secondes rondes : resultat identique)",
}
HEURE_MS = 3_600_000


def _cotation(m: C.Marche, t: int) -> tuple[float, float] | None:
    return m.cotation_au_plus_tard(t, age_max_ms=PROTOCOLE["cotation_max_age_s"] * 1000)


def derniere_de_chaque_seconde(t: Any, b: Any, a: Any) -> tuple[Any, Any, Any]:
    """Triées par instant, réduites à la dernière cotation de chaque seconde ``]s − 1 s ; s]`` : une lecture « au plus
    tard » à une seconde ronde rend exactement la même cotation, et la mémoire reste bornée (≤ 1 par seconde)."""
    import numpy as np

    t, b, a = np.asarray(t, dtype="i8"), np.asarray(b, dtype="f8"), np.asarray(a, dtype="f8")
    ordre = np.argsort(t, kind="stable")
    t, b, a = t[ordre], b[ordre], a[ordre]
    seau = -(-t // 1000)
    garde = np.ones(len(t), dtype=bool)
    if len(t) > 1:
        garde[:-1] = seau[1:] != seau[:-1]
    return t[garde], b[garde], a[garde]


def construire(coin: str, t_cot: Any, bid: Any, ask: Any, t_tr: Any, px: Any, usd: Any, cote: Any) -> C.Marche:
    """Un ``Marche`` trié par instant, sans passer par des listes Python (des millions de lignes)."""
    import numpy as np

    m = C.Marche(coin)
    t = np.asarray(t_cot, dtype="i8")
    o = np.argsort(t, kind="stable")
    m.t_cot = array("q", t[o].tobytes())
    m.bid, m.ask = array("d", np.asarray(bid, dtype="f8")[o].tobytes()), array("d", np.asarray(ask, dtype="f8")[o].tobytes())
    t2 = np.asarray(t_tr, dtype="i8")
    o2 = np.argsort(t2, kind="stable")
    m.t_tr, m.px = array("q", t2[o2].tobytes()), array("d", np.asarray(px, dtype="f8")[o2].tobytes())
    m.usd, m.cote = array("d", np.asarray(usd, dtype="f8")[o2].tobytes()), array("b", np.asarray(cote, dtype="i1")[o2].tobytes())
    return m


def instants(m: C.Marche) -> list[int]:
    """Les heures pile (ms) où une cotation fraîche existe."""
    if not m.t_cot:
        return []
    premiere = -(-m.t_cot[0] // HEURE_MS) * HEURE_MS
    return [h for h in range(premiere, m.t_cot[-1] + 1, HEURE_MS) if _cotation(m, h) is not None]


def cout_preneur(m: C.Marche, t: int, *, achat: bool, frais_pb: float = PROTOCOLE["frais_preneur_pb"]) -> float:
    bid, ask = _cotation(m, t)
    milieu = (bid + ask) / 2.0
    return ((ask - milieu) if achat else (milieu - bid)) / milieu * 1e4 + frais_pb


def cout_pose(m: C.Marche, t: int, *, achat: bool, attente_s: int, preneur_pb: float = PROTOCOLE["frais_preneur_pb"],
              pose_pb: float = PROTOCOLE["frais_teneur_pb"]) -> tuple[float | None, bool, int | None]:
    """``(coût en pb, servi ?, attente en s)`` : posé et réajusté chaque seconde ; pas servi à temps, on traverse."""
    bid, ask = _cotation(m, t)
    milieu = (bid + ask) / 2.0
    service = C.servir(m, C.Declencheur(m.coin, t, -1 if achat else 1), taille_usd=PROTOCOLE["taille_usd"], attente_s=attente_s)
    if service is not None:
        ecart = (service.prix - milieu) if achat else (milieu - service.prix)
        return ecart / milieu * 1e4 + pose_pb, True, (service.instant_ms - t) // 1000
    tard = _cotation(m, t + attente_s * 1000)
    if tard is None:
        return None, False, None
    ecart = (tard[1] - milieu) if achat else (milieu - tard[0])
    return ecart / milieu * 1e4 + preneur_pb, False, None


def _borne(valeurs: list[tuple[str, int, float]], niveau: float) -> dict[str, Any]:
    grappes: dict[tuple[str, int], list[float]] = {}
    for coin, instant, v in valeurs:
        grappes.setdefault((coin, instant // 86_400_000), []).append(v)
    moyennes = [statistics.fmean(x) for x in grappes.values()]
    if len(moyennes) < 3:
        return {"passages": len(valeurs), "grappes": len(moyennes), "moyenne_pb": None, "borne_basse_pb": None}
    m = statistics.fmean(moyennes)
    z = statistics.NormalDist().inv_cdf(niveau)
    return {"passages": len(valeurs), "grappes": len(moyennes), "moyenne_pb": round(statistics.fmean(v for *_, v in valeurs), 3),
            "borne_basse_pb": round(m - z * statistics.stdev(moyennes) / math.sqrt(len(moyennes)), 3)}


def mesurer(marches: dict[str, C.Marche]) -> dict[str, Any]:
    def jour(ms: int) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(ms / 1000))

    resultats: dict[str, Any] = {}
    for attente in PROTOCOLE["attentes_s"]:
        periodes: dict[str, list[tuple[str, int, float]]] = {"decouverte": [], "confirmation": []}
        servis = total = 0
        couts_preneur, couts_pose = [], []
        for marche in marches.values():
            for t in instants(marche):
                for achat in (True, False):
                    pose, servi, _attente = cout_pose(marche, t, achat=achat, attente_s=attente)
                    if pose is None:
                        continue
                    preneur = cout_preneur(marche, t, achat=achat)
                    total += 1
                    servis += int(servi)
                    couts_preneur.append(preneur)
                    couts_pose.append(pose)
                    j = jour(t)
                    for nom, (a, b) in (("decouverte", PROTOCOLE["decouverte"]), ("confirmation", PROTOCOLE["confirmation"])):
                        if a <= j <= b:
                            periodes[nom].append((marche.coin, t, preneur - pose))
        dec, conf = _borne(periodes["decouverte"], PROTOCOLE["niveau"]), _borne(periodes["confirmation"], 0.95)
        resultats[f"{attente // 60}min"] = {
            "passages": total, "servis_pct": round(100.0 * servis / total, 1) if total else None,
            "cout_moyen_traverser_pb": round(statistics.fmean(couts_preneur), 3) if couts_preneur else None,
            "cout_moyen_poser_pb": round(statistics.fmean(couts_pose), 3) if couts_pose else None,
            "economie_decouverte": dec, "economie_confirmation": conf,
            "retenu": bool((dec["borne_basse_pb"] or -1) > 0 and (conf["moyenne_pb"] or -1) > 0)}
    return resultats


def _compacter(reduit: tuple[Any, Any, Any] | None, attente: tuple[array, array, array]) -> tuple[Any, Any, Any]:
    """5/12/2026 : ce qui est déjà réduit (lu AVANT) suivi de l'attente (lue après), réduit à la dernière cotation de
    chaque seconde. Le tri stable garde l'ordre de lecture à instant égal : le résultat est EXACTEMENT celui d'une seule
    réduction de tout à la fin (le survivant d'une seconde domine tout ce qu'il a écarté)."""
    import numpy as np

    t, b, a = (np.frombuffer(x, dtype=d) for x, d in zip(attente, ("i8", "f8", "f8"), strict=True))
    if reduit is not None:
        t, b, a = np.concatenate([reduit[0], t]), np.concatenate([reduit[1], b]), np.concatenate([reduit[2], a])
    return derniere_de_chaque_seconde(t, b, a)


def _ceder_la_memoire(seuil_go: float, attente_max_s: float, dire: Callable[[str], None]) -> None:
    """5/12/2026 (« adapte-toi à ma RAM », collecteurs d'abord) : sous ``seuil_go`` libres, l'étude ATTEND que la mémoire
    revienne au lieu de mourir ; au-delà de ``attente_max_s``, arrêt propre (rien n'est mesuré)."""
    import psutil

    debut = time.monotonic()
    annonce = False
    while psutil.virtual_memory().available / 1e9 < seuil_go:
        if time.monotonic() - debut > attente_max_s:
            raise MemoryError(f"moins de {seuil_go} Go libres depuis {attente_max_s:.0f} s : arrêt pour protéger la "
                              "collecte (rien n'est mesuré)")
        if not annonce:
            dire(f"   mémoire libre sous {seuil_go} Go : la mesure attend, les collecteurs passent d'abord")
            annonce = True
        time.sleep(10)


def charger(racine: Path, debut: str, fin: str, dire: Callable[[str], None] = print, *,
            compacter_tous: int = 1_000_000, seuil_pause_go: float = 4.0,
            attente_max_s: float = 3600.0) -> dict[str, C.Marche]:
    """Cotations et transactions du coffre (micro_bbo, micro_trades) des marchés du protocole ; des cotations, seule la
    dernière de chaque seconde est gardée (voir ``derniere_de_chaque_seconde``).

    5/12/2026 (Florent : « le plus intelligent », après deux arrêts par manque de mémoire) : les cotations lues sont
    RÉDUITES par paquets de ``compacter_tous`` (au plus une par seconde et par marché reste en mémoire, quel que soit
    l'ordre ou le recouvrement des fragments ; même résultat qu'une réduction unique, test à l'appui), et la lecture
    CÈDE la mémoire aux collecteurs (pause sous ``seuil_pause_go`` libres) au lieu de mourir."""
    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    index = json.loads((racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    voulus = set(PROTOCOLE["coins"])
    cles = tuple(f'"coin":{e}"{c}"' for c in voulus for e in ("", " "))
    cot = {c: (array("q"), array("d"), array("d")) for c in voulus}
    reduites: dict[str, tuple[Any, Any, Any] | None] = {c: None for c in voulus}
    tr = {c: (array("q"), array("d"), array("d"), array("b")) for c in voulus}
    dernier_seau: dict[str, int] = {}
    for famille in ("micro_bbo", "micro_trades"):
        fragments = [s for s in index["shards"] if s.get("famille") == famille and voulus & set(s.get("coins") or [])
                     and any(debut <= j <= fin for j in s.get("jours") or [])]
        dire(f"{famille} : {len(fragments)} fragments à lire")
        for rang, s in enumerate(fragments, 1):
            _ceder_la_memoire(seuil_pause_go, attente_max_s, dire)
            for coin in voulus:
                if len(cot[coin][0]) >= compacter_tous:
                    reduites[coin] = _compacter(reduites[coin], cot[coin])
                    cot[coin] = (array("q"), array("d"), array("d"))
                    dernier_seau.pop(coin, None)
            with ouvrir_lecture(racine / s["shard"], "rt", encoding="utf-8", errors="replace") as flux:
                for ligne in flux:
                    if not any(k in ligne for k in cles):
                        continue
                    d = json.loads(ligne)
                    coin, t = d.get("coin"), d.get("exchange_ts_ms") or d.get("ts_ex")
                    if coin not in voulus or not isinstance(t, int):
                        continue
                    if famille == "micro_bbo":
                        b, a = d.get("bid"), d.get("ask")
                        if not b or not a:
                            continue
                        tt, bb, aa = cot[coin]
                        seau = -(-t // 1000)
                        if dernier_seau.get(coin) == seau and t >= tt[-1]:     # même seconde, plus tard : remplace
                            tt[-1], bb[-1], aa[-1] = t, float(b), float(a)
                        else:
                            tt.append(t); bb.append(float(b)); aa.append(float(a))  # noqa: E702
                            dernier_seau[coin] = seau
                    else:
                        px, sz, cote = d.get("px"), d.get("sz"), d.get("side")
                        if not px or not sz or cote not in (1, -1):
                            continue
                        tt, pp, uu, cc = tr[coin]
                        tt.append(t); pp.append(float(px)); uu.append(float(px) * float(sz)); cc.append(int(cote))  # noqa: E702
            if rang % 100 == 0:
                dire(f"   {famille} : {rang}/{len(fragments)} fragments lus")
    marches = {}
    for coin in sorted(voulus):
        tt, bb, aa = _compacter(reduites.pop(coin), cot.pop(coin))
        marches[coin] = construire(coin, tt, bb, aa, *tr.pop(coin))
    return marches


def _empreinte(objet: Any) -> str:
    return hashlib.sha256(json.dumps(objet, sort_keys=True).encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Portage couvert : coût d'un passage de la jambe contrat, posé ou traversé (PAPER).")
    groupe = p.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--preenregistrer", action="store_true")
    groupe.add_argument("--mesurer", action="store_true")
    args = p.parse_args(argv)
    dossier = RACINE / SORTIE
    dossier.mkdir(parents=True, exist_ok=True)
    pre, res = dossier / "PORTAGE_ORDRES_POSES_PREENREGISTREMENT.json", dossier / "PORTAGE_ORDRES_POSES_RESULTAT.json"
    if args.preenregistrer:
        if pre.exists():
            print(f"[REFUS] déjà pré-enregistré : {pre}")
            return 2
        pre.write_text(json.dumps({"protocole": PROTOCOLE, "empreinte": _empreinte(PROTOCOLE), "ecrit_le": time.strftime(
            "%Y-%m-%dT%H:%M:%S%z"), "paper_read_only": True}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"pré-enregistré : {pre}")
        return 0
    if res.exists():
        print(f"[REFUS] déjà mesuré une fois : {res}")
        return 2
    gele = json.loads(pre.read_text(encoding="utf-8")) if pre.exists() else {}
    if gele.get("empreinte") != _empreinte(PROTOCOLE):
        print("[REFUS] pas de pré-enregistrement, ou protocole modifié : rien n'est mesuré.")
        return 2
    try:                                   # les collecteurs d'abord : la mesure passe après eux
        import psutil

        psutil.Process().nice(getattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS", 10))
    except Exception:  # noqa: BLE001
        pass
    debut = time.time()
    marches = charger(RACINE, PROTOCOLE["decouverte"][0], PROTOCOLE["confirmation"][1], dire=lambda t: print(t, flush=True))
    print(" ; ".join(f"{c} : {len(m.t_cot):,} cotations, {len(m.t_tr):,} transactions" for c, m in marches.items())
          .replace(",", " "), flush=True)
    resultats = mesurer(marches)
    for cle, r in resultats.items():
        d, c = r["economie_decouverte"], r["economie_confirmation"]
        print(f"{cle:>6} : servis {r['servis_pct']} % | traverser {r['cout_moyen_traverser_pb']} pb, poser {r['cout_moyen_poser_pb']} pb"
              f" | économie découverte {d['moyenne_pb']} (borne {d['borne_basse_pb']}), confirmation {c['moyenne_pb']}"
              f" -> {'RETENU' if r['retenu'] else 'non retenu'}", flush=True)
    res.write_text(json.dumps({"empreinte": gele["empreinte"], "resultats": resultats, "duree_s": round(time.time() - debut),
                               "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
