"""STRATÉGIES LENTES SUR LES MARCHÉS À FRAIS RÉDUITS — le coût y mange-t-il encore tout ? (9/12/2026). PAPER, lecture seule.

DEMANDE DE FLORENT (chantier n° 352, « Recherche : stratégies mathématiques là où le coût ne mange pas tout ») ; le
9/12 : « tu l'as pas fait ça ». Les six mesures du 2-4/12 sur les contrats d'actions, d'indices et de matières premières
en mode « growth » (``xyz:``, 0,9 pb de frais par jambe, 2,7 pb l'aller-retour tout compris) étaient toutes de 5 à 60
minutes : là, le mouvement attendu (1 à 6 pb) est de l'ordre du coût. À l'horizon QUOTIDIEN, un contrat bouge de ~100 pb
par jour pour 2,7 pb l'aller-retour : c'est la zone où le coût ne mange PAS tout, jamais mesurée (le labo des facteurs
du 26-29/11 avait exclu ``xyz:`` ; ses deux regards hors échantillon sur les cryptos sont consommés).

L'ÉPREUVE, ÉCRITE AVANT DE REGARDER UN SEUL RENDEMENT (``PROTOCOLE``, gelé par ``--preenregistrer``) :
  * marchés : tous les contrats ``xyz:`` ayant des bougies quotidiennes REST au coffre (lots ``candles_1d``, famille
    ``candle``) ; une bougie n'entre que si elle était CLOSE quand elle a été reçue (sinon sa « clôture » est un prix
    du jour) ;
  * décision à la clôture du jour D (00:00 UTC de D+1) avec les seules clôtures <= D ; position tenue pendant D+1 ;
  * cinq cellules déclarées d'avance : retour à la moyenne à 1 et 5 jours, élan à 20 et 60 jours (sans le dernier
    jour), en COUPE (long le tiers du haut, court le tiers du bas, poids inverses de la volatilité 20 j, neutre en
    dollars, brut 1) ; tendance à 20 jours marché par marché (signe, inverse de la volatilité, brut 1) ;
  * net d'un jour = rendement − funding payé heure par heure pendant D+1 (famille ``funding_history``, 24 heures
    exigées) − 1,35 pb par unité de rotation (2,7 pb l'aller-retour) ; un jour dont un marché tenu n'a pas sa clôture
    ou ses 24 funding du lendemain est ÉCARTÉ (compté), jamais complété ;
  * découverte : jours tenus jusqu'au 30/06/2026 ; confirmation : 1/07 → 7/12/2026 ;
  * RETENU si la borne basse à 99 % (Newey-West, 5 retards) du net quotidien est positive en découverte ET le net
    moyen positif en confirmation ; le net à coût DOUBLÉ est rapporté à côté ;
  * puissance, dite avant : ~200 jours de découverte, écart-type quotidien d'un portefeuille ~50 pb → seul un effet
    d'au moins ~8 pb par jour peut passer la borne à 99 %. Un « non retenu » ne prouve pas l'absence d'un petit effet.

    tools\\python\\python.exe tools\\strategies_lentes_frais_reduits.py --preenregistrer   gèle le protocole
    tools\\python\\python.exe tools\\strategies_lentes_frais_reduits.py --mesurer          le seul regard

LE SUIVI EN AVANT (ajouté le 9/12/2026, après le regard unique et AVANT tout jour neuf) : la seule cellule positive deux
fois (retour à 1 jour, « LIMITE ») n'est jugée que sur les jours tenus APRÈS la confirmation (dès le 8/12/2026), avec
la règle gelée telle quelle (``SUIVI_REGLE``, figée par ``--preenregistrer-suivi`` avec l'empreinte du protocole). Le
verdict tombe sur les ``jours_minimum`` PREMIERS jours en avant, jamais sur une rallonge ; avant, « trop tôt ». PAPER,
lecture seule du coffre ; ``--suivre`` se refait à chaque jour neuf scellé par le Certificateur.

    tools\\python\\python.exe tools\\strategies_lentes_frais_reduits.py --preenregistrer-suivi   gèle la règle du suivi
    tools\\python\\python.exe tools\\strategies_lentes_frais_reduits.py --suivre                 recalcule le suivi
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

JOUR_MS = 86_400_000
HEURE_MS = 3_600_000
SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "strategies_lentes_frais_reduits"
PREENREGISTREMENT = "STRATEGIES_LENTES_PREENREGISTREMENT.json"
RESULTAT = "STRATEGIES_LENTES_RESULTAT.json"
SUIVI_PREENREGISTREMENT = "STRATEGIES_LENTES_SUIVI_PREENREGISTREMENT.json"
SUIVI = "STRATEGIES_LENTES_SUIVI_EN_AVANT.json"
INDEX = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"     # l'index des lots du coffre (comme les preuves)

PROTOCOLE: dict[str, Any] = {
    "marches": "contrats xyz: ayant des bougies 1 j REST au coffre (lots candles_1d, famille candle), close à la réception",
    "decision": "clôture du jour D avec les seules clôtures <= D ; tenu pendant D+1 (00:00 -> 24:00 UTC)",
    "cellules": {
        "retour_1j": {"type": "coupe", "regard_j": 1, "saut_j": 0, "sens": -1},
        "retour_5j": {"type": "coupe", "regard_j": 5, "saut_j": 0, "sens": -1},
        "elan_20j": {"type": "coupe", "regard_j": 20, "saut_j": 1, "sens": 1},
        "elan_60j": {"type": "coupe", "regard_j": 60, "saut_j": 1, "sens": 1},
        "tendance_20j": {"type": "tendance", "regard_j": 20, "saut_j": 0, "sens": 1},
    },
    "volatilite_j": 20,
    "min_marches_par_jour": 10,
    "part_par_cote": "un tiers (au moins 1)",
    "cout_aller_retour_pb": 2.7,
    "funding": "somme des 24 taux horaires du jour tenu ; long paie un taux positif ; 24 heures exigées",
    "decouverte": ["debut", "2026-06-30"],
    "confirmation": ["2026-07-01", "2026-12-07"],
    "newey_west_retards": 5,
    "z_decouverte": 2.326,
    "z_confirmation": 1.645,
    "regle": "RETENU si borne basse à 99 % > 0 en découverte ET net moyen > 0 en confirmation (coût mesuré) ; "
             "net à coût doublé rapporté",
}


# 9/12/2026, écrit avant tout jour en avant : ~400 jours pour qu'un effet de 12 pb par jour (écart-type ~110 pb)
# sorte du bruit à 95 % (loi retour_a_la_moyenne_quotidien_frais_reduits).
SUIVI_REGLE: dict[str, Any] = {
    "cellule": "retour_1j",
    "premier_jour_tenu": "2026-12-08",
    "jours_minimum": 400,
    "z": 1.645,
    "regle": "verdict sur les 400 PREMIERS jours tenus en avant : PROUVE si borne basse à 95 % (Newey-West, 5 retards) "
             "> 0 ; REFUTE si net moyen <= 0 ; sinon NON_TRANCHE ; avant 400 jours : TROP_TOT",
}


def _jour_iso(jour: int) -> str:
    return datetime.fromtimestamp(jour * JOUR_MS / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def _jour_de(iso: str) -> int:
    return int(datetime.strptime(iso, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) // JOUR_MS


# ------------------------------------------------------------------ données (lecture seule du coffre)

def clotures(lignes: Iterable[dict]) -> dict[str, dict[int, float]]:
    """(coin -> {jour: clôture}) des seules bougies quotidiennes ``xyz:`` CLOSES à leur réception ; d'une bougie reçue
    plusieurs fois, la dernière version close."""
    meilleure: dict[tuple[str, int], tuple[int, float]] = {}
    for r in lignes:
        coin = str(r.get("coin") or "")
        if not coin.startswith("xyz:") or r.get("interval") != "1d":
            continue
        ouverture, recu = r.get("open_ts_ms", r.get("t_ms")), r.get("recv_ms")
        close = r.get("close", r.get("c"))
        try:
            ouverture, recu, close = int(ouverture), int(recu), float(close)
        except (TypeError, ValueError):
            continue
        if ouverture % JOUR_MS or ouverture + JOUR_MS > recu or not (close > 0 and math.isfinite(close)):
            continue
        cle = (coin, ouverture // JOUR_MS)
        if cle not in meilleure or recu >= meilleure[cle][0]:
            meilleure[cle] = (recu, close)
    sortie: dict[str, dict[int, float]] = defaultdict(dict)
    for (coin, jour), (_recu, close) in meilleure.items():
        sortie[coin][jour] = close
    return dict(sortie)


def funding_par_jour(lignes: Iterable[dict]) -> dict[str, dict[int, float]]:
    """(coin -> {jour: somme des taux horaires}) des seuls jours aux 24 heures présentes (une heure comptée une fois)."""
    taux: dict[tuple[str, int], float] = {}
    for r in lignes:
        coin = str(r.get("coin") or "")
        if not coin.startswith("xyz:"):
            continue
        try:
            heure, f = int(r["ts_ms"]) // HEURE_MS, float(r["funding"])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(f):
            taux[(coin, heure)] = f
    somme: dict[tuple[str, int], float] = defaultdict(float)
    nombre: dict[tuple[str, int], int] = defaultdict(int)
    for (coin, heure), f in taux.items():
        cle = (coin, heure * HEURE_MS // JOUR_MS)
        somme[cle] += f
        nombre[cle] += 1
    sortie: dict[str, dict[int, float]] = defaultdict(dict)
    for (coin, jour), n in nombre.items():
        if n == 24:
            sortie[coin][jour] = somme[(coin, jour)]
    return dict(sortie)


# ------------------------------------------------------------------ signaux (causaux) et portefeuilles

def score(cellule: str, serie: dict[int, float], d: int) -> float | None:
    regle = PROTOCOLE["cellules"][cellule]
    fin = d - regle["saut_j"]
    debut = fin - regle["regard_j"]
    if fin not in serie or debut not in serie:
        return None
    r = serie[fin] / serie[debut] - 1.0
    if regle["type"] == "tendance":
        return float((r > 0) - (r < 0))
    return regle["sens"] * r


def volatilite(serie: dict[int, float], d: int) -> float | None:
    n = PROTOCOLE["volatilite_j"]
    if any(k not in serie for k in range(d - n, d + 1)):
        return None
    rendements = [serie[k] / serie[k - 1] - 1.0 for k in range(d - n + 1, d + 1)]
    v = statistics.stdev(rendements)
    return v if v > 0 else None


def _eligible(cellule: str, serie: dict[int, float], d: int) -> bool:
    """Toutes les clôtures de la fenêtre utile présentes (aucun trou comblé)."""
    regle = PROTOCOLE["cellules"][cellule]
    profondeur = max(regle["regard_j"] + regle["saut_j"], PROTOCOLE["volatilite_j"])
    return all(k in serie for k in range(d - profondeur, d + 1))


def poids_du_jour(cellule: str, closes: dict[str, dict[int, float]], d: int) -> dict[str, float]:
    """Poids décidés à la clôture de D, avec les seules clôtures <= D. Vide s'il y a trop peu de marchés."""
    lignes = []
    for coin in sorted(closes):
        serie = closes[coin]
        if not _eligible(cellule, serie, d):
            continue
        s, v = score(cellule, serie, d), volatilite(serie, d)
        if s is not None and v is not None:
            lignes.append((s, coin, v))
    if len(lignes) < PROTOCOLE["min_marches_par_jour"]:
        return {}
    if PROTOCOLE["cellules"][cellule]["type"] == "tendance":
        brut = {coin: s / v for s, coin, v in lignes if s != 0}
        total = sum(abs(x) for x in brut.values())
        return {c: x / total for c, x in brut.items()} if total > 0 else {}
    lignes.sort()
    k = max(1, len(lignes) // 3)
    poids: dict[str, float] = {}
    for cote, signe in ((lignes[-k:], 1.0), (lignes[:k], -1.0)):
        inverse = {coin: 1.0 / v for _s, coin, v in cote}
        total = sum(inverse.values())
        for coin, x in inverse.items():
            poids[coin] = signe * 0.5 * x / total
    return poids


def journee(w: dict[str, float], w_prec: dict[str, float], closes: dict[str, dict[int, float]],
            funding: dict[str, dict[int, float]], d: int, *, cout_jambe_pb: float) -> dict[str, Any] | None:
    """Le jour tenu D+1 d'un portefeuille décidé à D. ``None`` si un marché tenu n'a pas sa clôture de D, de D+1 ou ses
    24 funding de D+1 : le jour est écarté, jamais complété."""
    brut = paye = 0.0
    for coin, x in w.items():
        serie, f = closes.get(coin, {}), funding.get(coin, {})
        if d not in serie or d + 1 not in serie or d + 1 not in f:
            return None
        brut += x * (serie[d + 1] / serie[d] - 1.0)
        paye += x * f[d + 1]
    rotation = sum(abs(w.get(c, 0.0) - w_prec.get(c, 0.0)) for c in set(w) | set(w_prec))
    cout = cout_jambe_pb * rotation
    return {"jour": d + 1, "brut_pb": brut * 1e4, "funding_pb": paye * 1e4, "cout_pb": cout,
            "net_pb": brut * 1e4 - paye * 1e4 - cout, "n": len(w), "expo_nette": sum(w.values())}


def borne_basse(x: list[float], *, z: float, retards: int | None = None) -> tuple[float, float, float]:
    """(moyenne, erreur type Newey-West, moyenne − z × erreur)."""
    retards = PROTOCOLE["newey_west_retards"] if retards is None else retards
    n = len(x)
    if n < 2:
        return (statistics.fmean(x) if x else 0.0), math.inf, -math.inf
    m = statistics.fmean(x)
    e = [v - m for v in x]
    s = sum(v * v for v in e) / n
    for lag in range(1, min(retards, n - 1) + 1):
        s += 2.0 * (1.0 - lag / (retards + 1)) * sum(e[i] * e[i - lag] for i in range(lag, n)) / n
    erreur = math.sqrt(max(s, 0.0) / n)
    return m, erreur, m - z * erreur


def mesurer_cellule(cellule: str, closes: dict[str, dict[int, float]], funding: dict[str, dict[int, float]],
                    jours: Iterable[int]) -> tuple[list[dict[str, Any]], int]:
    cout_jambe = PROTOCOLE["cout_aller_retour_pb"] / 2.0
    w_prec: dict[str, float] = {}
    tenus, ecartes = [], 0
    for d in jours:
        w = poids_du_jour(cellule, closes, d)
        if w:
            j = journee(w, w_prec, closes, funding, d, cout_jambe_pb=cout_jambe)
            if j is None:
                ecartes += 1
            else:
                tenus.append(j)
        w_prec = w
    return tenus, ecartes


def _resume(tenus: list[dict[str, Any]], z: float) -> dict[str, Any]:
    if not tenus:
        return {"jours": 0}
    net = [j["net_pb"] for j in tenus]
    m, erreur, borne = borne_basse(net, z=z)
    moy = lambda cle: round(statistics.fmean(j[cle] for j in tenus), 3)  # noqa: E731
    return {"jours": len(tenus), "du": _jour_iso(tenus[0]["jour"]), "au": _jour_iso(tenus[-1]["jour"]),
            "net_moyen_pb": round(m, 3), "erreur_type_pb": round(erreur, 3), "borne_basse_pb": round(borne, 3),
            "brut_moyen_pb": moy("brut_pb"), "funding_moyen_pb": moy("funding_pb"), "cout_moyen_pb": moy("cout_pb"),
            "net_moyen_cout_double_pb": round(m - statistics.fmean(j["cout_pb"] for j in tenus), 3),
            "marches_moyens": round(statistics.fmean(j["n"] for j in tenus), 1), "expo_nette_moyenne": moy("expo_nette"),
            "ecart_type_quotidien_pb": round(statistics.pstdev(net), 2)}


# ------------------------------------------------------------------ lecture du coffre et mesure

def _lire(racine: Path, famille: str, garder: Callable[[str], bool], dire: Callable[[str], None]) -> Iterable[dict]:
    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    index = json.loads((racine / INDEX).read_text(encoding="utf-8"))
    lots = [s for s in index["shards"] if s.get("famille") == famille and garder(s["shard"])
            and any(str(c).startswith("xyz:") for c in (s.get("coins") or []))]
    dire(f"{famille} : {len(lots)} lot(s) à lire")
    for s in lots:
        with ouvrir_lecture(racine / s["shard"], "rt", encoding="utf-8") as g:
            for ligne in g:
                if "xyz:" in ligne:
                    yield json.loads(ligne)


def mesurer(racine: Path, dire: Callable[[str], None]) -> dict[str, Any]:
    closes = clotures(_lire(racine, "candle", lambda nom: "candles_1d" in nom, dire))
    funding = funding_par_jour(_lire(racine, "funding_history", lambda nom: True, dire))
    tous = sorted({d for s in closes.values() for d in s})
    dire(f"{len(closes)} marchés, {len(tous)} jours de clôtures ({_jour_iso(tous[0])} -> {_jour_iso(tous[-1])}) ; "
         f"funding complet pour {len(funding)} marchés")
    fin_dec = _jour_de(PROTOCOLE["decouverte"][1])
    deb_conf, fin_conf = _jour_de(PROTOCOLE["confirmation"][0]), _jour_de(PROTOCOLE["confirmation"][1])
    resultats: dict[str, Any] = {"donnees": {"marches": len(closes), "premier_jour": _jour_iso(tous[0]),
                                             "dernier_jour": _jour_iso(tous[-1]),
                                             "marches_avec_funding_complet": len(funding)}}
    for cellule in PROTOCOLE["cellules"]:
        tenus, ecartes = mesurer_cellule(cellule, closes, funding, range(tous[0], fin_conf))
        dec = _resume([j for j in tenus if j["jour"] <= fin_dec], PROTOCOLE["z_decouverte"])
        conf = _resume([j for j in tenus if deb_conf <= j["jour"] <= fin_conf], PROTOCOLE["z_confirmation"])
        retenu = bool(dec.get("jours") and conf.get("jours") and dec["borne_basse_pb"] > 0 and conf["net_moyen_pb"] > 0)
        resultats[cellule] = {"decouverte": dec, "confirmation": conf, "jours_ecartes": ecartes, "retenu": retenu}
        dire(f"{cellule:>13} : découverte {dec.get('net_moyen_pb')} pb/j (borne 99 % {dec.get('borne_basse_pb')}, "
             f"{dec.get('jours')} j) | confirmation {conf.get('net_moyen_pb')} pb/j ({conf.get('jours')} j, coût doublé "
             f"{conf.get('net_moyen_cout_double_pb')}) | écartés {ecartes} -> {'RETENU' if retenu else 'non retenu'}")
    return resultats


def resume_en_avant(tenus: list[dict[str, Any]]) -> dict[str, Any]:
    """Les jours tenus en avant (après la confirmation) et le verdict, rendu sur les ``jours_minimum`` premiers."""
    debut, minimum = _jour_de(SUIVI_REGLE["premier_jour_tenu"]), int(SUIVI_REGLE["jours_minimum"])
    avant = sorted((j for j in tenus if j["jour"] >= debut), key=lambda j: j["jour"])
    resume = _resume(avant, SUIVI_REGLE["z"])
    if len(avant) < minimum:
        return {**resume, "verdict": "TROP_TOT", "verdict_sur_jours": 0, "jours_manquants": minimum - len(avant)}
    juges = _resume(avant[:minimum], SUIVI_REGLE["z"])
    verdict = ("PROUVE" if juges["borne_basse_pb"] > 0 else "REFUTE" if juges["net_moyen_pb"] <= 0 else "NON_TRANCHE")
    return {**resume, "verdict": verdict, "verdict_sur_jours": minimum, "juge": juges}


def suivre(racine: Path, dire: Callable[[str], None]) -> dict[str, Any]:
    closes = clotures(_lire(racine, "candle", lambda nom: "candles_1d" in nom, dire))
    funding = funding_par_jour(_lire(racine, "funding_history", lambda nom: True, dire))
    tous = sorted({d for s in closes.values() for d in s})
    tenus, ecartes = mesurer_cellule(SUIVI_REGLE["cellule"], closes, funding, range(tous[0], tous[-1]))
    resume = resume_en_avant(tenus)
    dire(f"suivi en avant de {SUIVI_REGLE['cellule']} : {resume.get('jours', 0)} jour(s) tenu(s) depuis le "
         f"{SUIVI_REGLE['premier_jour_tenu']} (dernière clôture au coffre : {_jour_iso(tous[-1])}), net moyen "
         f"{resume.get('net_moyen_pb')} pb/j, borne basse 95 % {resume.get('borne_basse_pb')} -> {resume['verdict']}")
    return {"suivi": resume, "jours_ecartes_total": ecartes, "derniere_cloture": _jour_iso(tous[-1])}


def _empreinte(objet: Any) -> str:
    return hashlib.sha256(json.dumps(objet, sort_keys=True).encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        try:  # noqa: SIM105
            flux.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description="Stratégies lentes sur les marchés à frais réduits xyz: (PAPER).")
    groupe = p.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--preenregistrer", action="store_true")
    groupe.add_argument("--mesurer", action="store_true")
    groupe.add_argument("--preenregistrer-suivi", action="store_true")
    groupe.add_argument("--suivre", action="store_true")
    args = p.parse_args(argv)
    dossier = RACINE / SORTIE
    dossier.mkdir(parents=True, exist_ok=True)
    pre, res = dossier / PREENREGISTREMENT, dossier / RESULTAT
    if args.preenregistrer_suivi or args.suivre:
        return _suivi(dossier, preenregistrer=args.preenregistrer_suivi)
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
    resultats = mesurer(RACINE, lambda t: print(t, flush=True))
    res.write_text(json.dumps({"empreinte": gele["empreinte"], "resultats": resultats, "duree_s": round(time.time() - debut),
                               "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "paper_read_only": True},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"résultat : {res}")
    return 0


def _suivi(dossier: Path, *, preenregistrer: bool) -> int:
    gele, sortie, origine = dossier / SUIVI_PREENREGISTREMENT, dossier / SUIVI, dossier / PREENREGISTREMENT
    if (json.loads(origine.read_text(encoding="utf-8")) if origine.exists() else {}).get("empreinte") != _empreinte(PROTOCOLE):
        print("[REFUS] le protocole d'origine n'est pas gelé tel quel : pas de suivi.")
        return 2
    empreinte = _empreinte({"protocole": PROTOCOLE, "suivi": SUIVI_REGLE})
    if preenregistrer:
        if gele.exists():
            print(f"[REFUS] règle du suivi déjà gelée : {gele}")
            return 2
        gele.write_text(json.dumps({"protocole": PROTOCOLE, "suivi": SUIVI_REGLE, "empreinte": empreinte, "ecrit_le":
                                    time.strftime("%Y-%m-%dT%H:%M:%S%z"), "paper_read_only": True},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"règle du suivi gelée : {gele}")
        return 0
    regle = json.loads(gele.read_text(encoding="utf-8")) if gele.exists() else {}
    if regle.get("empreinte") != empreinte:
        print("[REFUS] pas de règle de suivi gelée, ou règle modifiée après coup : rien n'est calculé.")
        return 2
    resultats = suivre(RACINE, lambda t: print(t, flush=True))
    nouveau = sortie.with_name(sortie.name + ".nouveau")
    nouveau.write_text(json.dumps({"empreinte": empreinte, "resultats": resultats, "calcule_le":
                                   time.strftime("%Y-%m-%dT%H:%M:%S%z"), "paper_read_only": True},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
    nouveau.replace(sortie)
    print(f"suivi : {sortie}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
