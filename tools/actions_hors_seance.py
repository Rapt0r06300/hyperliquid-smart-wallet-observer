"""ACTIONS HORS SÉANCE — le mouvement d'un contrat « xyz: » pendant que Wall Street est fermée se recolle-t-il ? (4/12/2026)

DEMANDE DE FLORENT, le 4/12/2026 : idée 7 (« les actions sur Hyperliquid quand Wall Street est fermée ») — « Oui ». Les
contrats d'actions d'Hyperliquid se traitent jour et nuit ; leur référence ne cote que pendant la séance de New York.
Si le contrat s'égare pendant la fermeture, l'ouverture devrait le ramener (contrer) ; s'il anticipe bien, il continue
(suivre). PAPER, lecture seule ; données du coffre seulement (bougies 1 h, funding, cotations).

L'ÉPREUVE, ÉCRITE AVANT DE LA FAIRE (``PROTOCOLE``, gelé par ``--preenregistrer``) :
  * marchés : les actions et fonds cotés à New York de la liste ``ACTIONS_US`` (ni matières premières, ni devises, ni
    indices, ni sociétés non cotées, ni actions cotées hors des États-Unis) ;
  * séances de New York (heure d'été comprise), jours fériés et demi-journées de 2026 ; une fermeture de plus de 24 h
    (week-end, jour férié) est un « week-end », sinon une « nuit » ;
  * mouvement de la fermeture = dernier prix de l'heure qui finit à la clôture → dernier prix de l'heure qui finit
    30 min avant l'ouverture ; décision à cet instant ; entrée au premier prix de l'heure suivante ; sortie au dernier
    prix de l'heure qui finit 1, 2 ou 7 h après la décision (7 h = la clôture) ; une heure sans transaction, ou une bougie
    reçue avant la fin de son heure : pas de prix, pas de trade (jamais deviné) ;
  * coûts : frais d'un aller-retour au preneur du marché (table mesurée ``TABLE_DES_FRAIS.json``), demi-écart médian
    observé dans les cotations du coffre entre 45 et 15 min avant l'ouverture (entrée) et pendant la séance (sortie),
    funding payé ou reçu à chaque heure pleine tenue ;
  * 24 cases : nuit / week-end × contrer / suivre × 1, 2, 7 h × tous les mouvements / mouvements d'au moins 100 pb ;
  * fermetures closes jusqu'au 14/08 : DÉCOUVERTE ; à partir du 17/08 : CONFIRMATION ; grappes = une fermeture (toutes
    les actions bougent ensemble) ; RETENU si la borne basse de découverte (unilatérale, 1 % partagé par Bonferroni sur
    les 24 cases) ET la borne basse de confirmation (unilatérale 95 %) sont positives.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import statistics
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

H = 3_600_000
NEW_YORK = ZoneInfo("America/New_York")
SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "actions_hors_seance"
TABLE_DES_FRAIS = Path("runtime") / "reports" / "copy_vault_quant_lab" / "marches_frais_reduits" / "TABLE_DES_FRAIS.json"
#: Jours fériés et demi-journées (clôture à 13 h) de la Bourse de New York, avril → décembre 2026.
FERIES = frozenset({"2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25"})
DEMI_JOURNEES = frozenset({"2026-11-27", "2026-12-24"})
ACTIONS_US = ["AAOI", "AAPL", "AMAT", "AMD", "AMZN", "ARM", "ASML", "AVGO", "BABA", "BB", "BE", "BIRD", "BMNR", "BX", "COIN", "COST", "CRCL", "CRWD", "CRWV", "CVX", "DELL", "DKNG", "EBAY", "EWJ", "EWT", "EWY", "EWZ", "GEV", "GLW", "GME", "GOOGL", "HIMS", "HOOD", "IBM", "ICE", "INTC", "IREN", "KORU", "LITE", "LLY", "LRCX", "MAGS", "MRNA", "MRVL", "MSFT", "MSTR", "MU", "MUU", "NBIS", "NET", "NFLX", "NOK", "NOW", "NVDA", "ORCL", "PANW", "PLTR", "QCOM", "RDDT", "RIVN", "RKLB", "SMH", "SNDK", "SOXL", "SOXS", "STRC", "TLT", "TQQQ", "TSLA", "TSM", "TTWO", "TWST", "UMC", "URNM", "USAR", "WDC", "XBI", "XLE", "ZM"]
PROTOCOLE: dict[str, Any] = {
    "marches": [f"xyz:{c}" for c in ACTIONS_US], "decision_avant_ouverture_min": 30, "tenues_h": [1, 2, 7],
    "seuils_pb": [0, 100], "sens": ["contrer", "suivre"], "types": ["nuit", "week-end"],
    "debut": "2026-04-01", "fin": "2026-12-04", "decouverte_jusqu_au": "2026-08-14", "confirmation_des": "2026-08-17",
    "fenetre_ecart_avant_min": [45, 15], "cotations_min_par_phase": 30, "risque_total": 0.01, "niveau_confirmation": 0.95,
    "feries": sorted(FERIES), "demi_journees": sorted(DEMI_JOURNEES), "capital_usd": 100.0,
}


# ----------------------------------------------------------------------------------------------- le calendrier
def _ms(jour: dt.date, heure: int, minute: int) -> int:
    return int(dt.datetime(jour.year, jour.month, jour.day, heure, minute, tzinfo=NEW_YORK).timestamp() * 1000)


def seances(debut: str, fin: str) -> list[tuple[str, int, int]]:
    """Les séances de New York entre deux jours (compris) : ``(jour, ouverture_ms, cloture_ms)`` en UTC."""
    jour, dernier, sortie = dt.date.fromisoformat(debut), dt.date.fromisoformat(fin), []
    while jour <= dernier:
        nom = jour.isoformat()
        if jour.weekday() < 5 and nom not in FERIES:
            sortie.append((nom, _ms(jour, 9, 30), _ms(jour, 13, 0) if nom in DEMI_JOURNEES else _ms(jour, 16, 0)))
        jour += dt.timedelta(days=1)
    return sortie


def fermetures(liste: list[tuple[str, int, int]]) -> list[tuple[str, int, int, str]]:
    """Entre deux séances qui se suivent : ``(jour de clôture, clôture_ms, ouverture_ms, "nuit" | "week-end")``."""
    return [(j, c, o2, "week-end" if o2 - c > 24 * H else "nuit")
            for (j, _o, c), (_j2, o2, _c2) in zip(liste, liste[1:], strict=False)]


# -------------------------------------------------------------------------------------------------- les prix
class Bougies:
    """Bougies 1 h d'un marché. Seule compte une bougie reçue APRÈS la fin de son heure (la plus tardive) ; une heure
    sans transaction n'a pas de prix."""

    def __init__(self) -> None:
        self._b: dict[int, tuple[int, float, float, float]] = {}

    @classmethod
    def depuis(cls, lignes: Iterable[Mapping[str, Any]]) -> Bougies:
        b = cls()
        for d in lignes:
            b.ajouter(d)
        return b

    def ajouter(self, d: Mapping[str, Any]) -> None:
        t, recu = d.get("open_ts_ms"), d.get("recv_ms")
        o, c, v = d.get("o", d.get("open")), d.get("c", d.get("close")), d.get("v", d.get("volume"))
        if not isinstance(t, int) or not isinstance(recu, int) or recu < t + H or o is None or c is None or v is None:
            return
        deja = self._b.get(t)
        if deja is None or recu >= deja[0]:
            self._b[t] = (recu, float(o), float(c), float(v))

    def _ligne(self, t: int) -> tuple[int, float, float, float] | None:
        ligne = self._b.get(t)
        return ligne if ligne is not None and ligne[3] > 0 and ligne[1] > 0 and ligne[2] > 0 else None

    def cloture(self, t: int) -> float | None:
        ligne = self._ligne(t)
        return ligne[2] if ligne else None

    def ouverture(self, t: int) -> float | None:
        ligne = self._ligne(t)
        return ligne[1] if ligne else None


def trades_d_une_fermeture(b: Bougies, funding: Mapping[int, float], *, cloture: int, ouverture: int,
                           couts: Mapping[str, float]) -> dict[str, Any] | None:
    decision = ouverture - PROTOCOLE["decision_avant_ouverture_min"] * 60_000
    p_cloture, p_avant, p_entree = b.cloture(cloture - H), b.cloture(decision - H), b.ouverture(decision)
    if p_cloture is None or p_avant is None or p_entree is None or p_avant == p_cloture:
        return None
    mouvement = (p_avant / p_cloture - 1.0) * 1e4
    signe = 1 if mouvement > 0 else -1
    fixes = (float(couts.get("frais_aller_retour_pb", 0.0)) + float(couts.get("demi_ecart_avant_pb", 0.0))
             + float(couts.get("demi_ecart_seance_pb", 0.0)))
    net: dict[tuple[str, int], float] = {}
    brut: dict[tuple[str, int], float] = {}
    for h in PROTOCOLE["tenues_h"]:
        p_sortie = b.cloture(decision + (h - 1) * H)
        if p_sortie is None:
            continue
        retour = (p_sortie / p_entree - 1.0) * 1e4
        paye_par_un_achat = sum(taux for heure, taux in funding.items() if decision < heure < decision + h * H) * 1e4
        for nom, s in (("contrer", -signe), ("suivre", signe)):
            brut[(nom, h)] = s * retour
            net[(nom, h)] = s * retour - fixes - s * paye_par_un_achat
    return {"mouvement_pb": mouvement, "net_pb": net, "brut_pb": brut}


def borne(lignes: Iterable[tuple[Any, float]], *, niveau: float) -> dict[str, Any]:
    """Moyenne et borne basse unilatérale, une grappe par fermeture (toutes les actions y bougent ensemble)."""
    grappes: dict[Any, list[float]] = defaultdict(list)
    n = 0
    for cle, v in lignes:
        grappes[cle].append(v)
        n += 1
    moyennes = [statistics.fmean(x) for x in grappes.values()]
    r: dict[str, Any] = {"trades": n, "fermetures": len(moyennes), "moyenne_par_fermeture_pb": None, "borne_basse_pb": None}
    if moyennes:
        r["moyenne_par_fermeture_pb"] = statistics.fmean(moyennes)
    if len(moyennes) >= 3:
        z = statistics.NormalDist().inv_cdf(niveau)
        r["borne_basse_pb"] = r["moyenne_par_fermeture_pb"] - z * statistics.stdev(moyennes) / math.sqrt(len(moyennes))
    return r


# ------------------------------------------------------------------------------------------- lire le coffre
def _fragments(racine: Path, famille: str, coins: set[str]) -> list[dict[str, Any]]:
    index = json.loads((racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    return [s for s in index["shards"] if s.get("famille") == famille and coins & set(s.get("coins") or [])]


def _lire(racine: Path, famille: str, coins: set[str], dire: Callable[[str], None]) -> Iterable[dict[str, Any]]:
    import psutil

    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    fragments = _fragments(racine, famille, coins)
    dire(f"{famille} : {len(fragments)} fragments à lire")
    for rang, s in enumerate(fragments, 1):
        if psutil.virtual_memory().available / 1e9 < 2.0:
            raise MemoryError("moins de 2 Go libres : arrêt pour protéger la collecte (rien n'est mesuré)")
        with ouvrir_lecture(racine / s["shard"], "rt", encoding="utf-8", errors="replace") as flux:
            for ligne in flux:
                if '"xyz:' not in ligne:
                    continue
                d = json.loads(ligne)
                if d.get("coin") in coins:
                    yield d
        if rang % 100 == 0:
            dire(f"   {famille} : {rang}/{len(fragments)} fragments lus")


def charger_bougies(racine: Path, coins: set[str], dire: Callable[[str], None] = print) -> dict[str, Bougies]:
    sortie: dict[str, Bougies] = defaultdict(Bougies)
    for d in _lire(racine, "candle", coins, dire):
        if d.get("interval") == "1h":
            sortie[d["coin"]].ajouter(d)
    return dict(sortie)


def charger_funding(racine: Path, coins: set[str], dire: Callable[[str], None] = print) -> dict[str, dict[int, float]]:
    sortie: dict[str, dict[int, float]] = defaultdict(dict)
    for d in _lire(racine, "funding_history", coins, dire):
        t, taux = d.get("ts_ms") or d.get("time"), d.get("funding", d.get("fundingRate"))
        if isinstance(t, int) and taux is not None:
            sortie[d["coin"]][t // H * H] = float(taux)
    return dict(sortie)


def demi_ecarts(racine: Path, coins: set[str], liste: list[tuple[str, int, int]],
                dire: Callable[[str], None] = print) -> dict[str, dict[str, float]]:
    """Demi-écart médian (pb) par marché : « avant » = 45 à 15 min avant l'ouverture, « seance » = de 15 min après
    l'ouverture à la clôture. Un marché sans assez de cotations dans une phase n'a pas de coût : il est écarté."""
    par_jour = {o // 86_400_000: (o, c) for _j, o, c in liste}
    a, b = (m * 60_000 for m in PROTOCOLE["fenetre_ecart_avant_min"])
    hist: dict[tuple[str, str], Counter[int]] = defaultdict(Counter)
    for d in _lire(racine, "bbo", coins, dire):
        t = d.get("exchange_ts_ms") or d.get("ts_ex")
        bid, ask = d.get("bid_px", d.get("bid")), d.get("ask_px", d.get("ask"))
        if not isinstance(t, int) or not bid or not ask or ask < bid:
            continue
        seance = par_jour.get(t // 86_400_000)
        if seance is None:
            continue
        o, c = seance
        phase = "avant" if o - a <= t <= o - b else "seance" if o + 15 * 60_000 <= t <= c else None
        if phase:
            hist[(d["coin"], phase)][round((ask - bid) / (ask + bid) * 1e4 * 20)] += 1   # demi-écart, pas de 0,05 pb
    sortie: dict[str, dict[str, float]] = defaultdict(dict)
    for (coin, phase), h in hist.items():
        total = sum(h.values())
        if total < PROTOCOLE["cotations_min_par_phase"]:
            continue
        cumul = 0
        for valeur in sorted(h):
            cumul += h[valeur]
            if cumul * 2 >= total:
                sortie[coin][phase] = valeur / 20.0
                break
    return {c: v for c, v in sortie.items() if "avant" in v and "seance" in v}


def frais_aller_retour(racine: Path) -> dict[str, float]:
    import marches_frais_reduits as M

    table = json.loads((racine / TABLE_DES_FRAIS).read_text(encoding="utf-8"))["table"]
    base = float(M.PROTOCOLE["frais_preneur_de_base_pb"])
    return {c: 2.0 * base * float(ligne["multiplicateur"]) for c, ligne in table.items() if ligne.get("multiplicateur")}


# --------------------------------------------------------------------------------------------------- mesurer
def mesurer(bougies: Mapping[str, Bougies], funding: Mapping[str, Mapping[int, float]],
            couts: Mapping[str, Mapping[str, float]], liste: list[tuple[str, int, int]]) -> dict[str, Any]:
    cases: dict[tuple[str, str, int, int], dict[str, list[tuple[int, float]]]] = defaultdict(lambda: defaultdict(list))
    bruts: dict[tuple[str, str, int, int], list[float]] = defaultdict(list)
    comptes = Counter()
    for jour, cloture, ouverture, genre in fermetures(liste):
        periode = ("decouverte" if jour <= PROTOCOLE["decouverte_jusqu_au"] else
                   "confirmation" if jour >= PROTOCOLE["confirmation_des"] else None)
        if periode is None:
            continue
        for coin, b in bougies.items():
            if coin not in couts:
                comptes["sans_cout"] += 1
                continue
            t = trades_d_une_fermeture(b, funding.get(coin, {}), cloture=cloture, ouverture=ouverture, couts=couts[coin])
            if t is None:
                comptes["sans_prix"] += 1
                continue
            comptes[periode] += 1
            for (sens, h), v in t["net_pb"].items():
                for seuil in PROTOCOLE["seuils_pb"]:
                    if abs(t["mouvement_pb"]) >= seuil:
                        cases[(genre, sens, h, seuil)][periode].append((cloture, v))
                        bruts[(genre, sens, h, seuil)].append(t["brut_pb"][(sens, h)])
    n_cases = len(PROTOCOLE["types"]) * len(PROTOCOLE["sens"]) * len(PROTOCOLE["tenues_h"]) * len(PROTOCOLE["seuils_pb"])
    niveau_dec = 1.0 - PROTOCOLE["risque_total"] / n_cases
    jours = {p: (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days + 1 for p, (a, b) in
             {"decouverte": (PROTOCOLE["debut"], PROTOCOLE["decouverte_jusqu_au"]),
              "confirmation": (PROTOCOLE["confirmation_des"], PROTOCOLE["fin"])}.items()}
    resultats = []
    for (genre, sens, h, seuil), periodes in sorted(cases.items()):
        dec = borne(periodes.get("decouverte", []), niveau=niveau_dec)
        conf = borne(periodes.get("confirmation", []), niveau=PROTOCOLE["niveau_confirmation"])
        dollars = {}
        for p, lignes in periodes.items():
            par_fermeture: dict[int, list[float]] = defaultdict(list)
            for cle, v in lignes:
                par_fermeture[cle].append(v)
            dollars[p] = round(sum(statistics.fmean(x) for x in par_fermeture.values()) * PROTOCOLE["capital_usd"] / 1e4
                               / jours[p], 4)
        resultats.append({
            "case": f"{genre} | {sens} | {h} h | mouvement >= {seuil} pb", "decouverte": dec, "confirmation": conf,
            "brut_moyen_pb": round(statistics.fmean(bruts[(genre, sens, h, seuil)]), 3),
            "dollars_par_jour_pour_100": dollars,
            "retenu": bool((dec["borne_basse_pb"] or -1) > 0 and (conf["borne_basse_pb"] or -1) > 0)})
    return {"cases": resultats, "comptes": dict(comptes), "niveau_decouverte": niveau_dec}


def _empreinte(objet: Any) -> str:
    return hashlib.sha256(json.dumps(objet, sort_keys=True).encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Actions d'Hyperliquid hors séance de New York : se recollent-elles ? (PAPER)")
    groupe = p.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--preenregistrer", action="store_true")
    groupe.add_argument("--mesurer", action="store_true")
    args = p.parse_args(argv)
    dossier = RACINE / SORTIE
    dossier.mkdir(parents=True, exist_ok=True)
    pre, res = dossier / "ACTIONS_HORS_SEANCE_PREENREGISTREMENT.json", dossier / "ACTIONS_HORS_SEANCE_RESULTAT.json"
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
    coins = set(PROTOCOLE["marches"])
    liste = seances(PROTOCOLE["debut"], PROTOCOLE["fin"])
    dire = lambda t: print(t, flush=True)  # noqa: E731
    frais = frais_aller_retour(RACINE)
    ecarts = demi_ecarts(RACINE, coins, liste, dire)
    couts = {c: {"frais_aller_retour_pb": frais[c], "demi_ecart_avant_pb": ecarts[c]["avant"],
                 "demi_ecart_seance_pb": ecarts[c]["seance"]} for c in coins if c in frais and c in ecarts}
    print(f"{len(couts)} marchés chiffrés sur {len(coins)} (frais connus : {len(coins & set(frais))}, écarts mesurés : "
          f"{len(ecarts)})", flush=True)
    bougies = charger_bougies(RACINE, set(couts), dire)
    funding = charger_funding(RACINE, set(couts), dire)
    r = mesurer(bougies, funding, couts, liste)
    print(f"trades : {r['comptes']}", flush=True)
    for c in r["cases"]:
        d, f = c["decouverte"], c["confirmation"]
        print(f"{c['case']:42} brut {c['brut_moyen_pb']:+7.2f} pb | découverte {d['moyenne_par_fermeture_pb'] or 0:+7.2f} "
              f"(borne {d['borne_basse_pb'] if d['borne_basse_pb'] is None else round(d['borne_basse_pb'], 2)}, "
              f"{d['fermetures']} fermetures) | confirmation {f['moyenne_par_fermeture_pb'] or 0:+7.2f} (borne "
              f"{f['borne_basse_pb'] if f['borne_basse_pb'] is None else round(f['borne_basse_pb'], 2)}) | "
              f"$/jour {c['dollars_par_jour_pour_100']} -> {'RETENU' if c['retenu'] else 'non retenu'}", flush=True)
    res.write_text(json.dumps({"empreinte": gele["empreinte"], **r, "couts": couts, "duree_s": round(time.time() - debut),
                               "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
