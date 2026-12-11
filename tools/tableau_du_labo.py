"""TABLEAU DU LABO — 9/12/2026, Florent : « il y avait un UI pour le labo où je voyais tout, refais-le afin de tout voir
(rouge et vert pour perte et gain), beau et très explicatif », puis « simple à comprendre et voir les améliorations en
direct ».

Une page HTML autonome (aucun accès réseau externe, aucune bibliothèque externe) construite à partir des VRAIS fichiers du labo :
``runtime/labo_autonome`` (état, journal, verrou du pilote, améliorations gelées) et ``docs/labo`` (mémoire du cerveau,
registre des stratégies). Lancée par ``TABLEAU-DU-LABO.cmd`` : la page est réécrite environ chaque seconde tant que sa fenêtre
reste ouverte; le navigateur reçoit les captures par un serveur éphémère limité à 127.0.0.1, sans recharger la page. Elle dit EN ROUGE quand plus personne ne la met à jour (« aucun écran ne doit
bug » : jamais de chiffres périmés montrés comme actuels). Une valeur absente s'écrit « pas encore disponible », jamais 0.

LECTURE SEULE : rien n'est écrit ailleurs que dans ``runtime/tableau_du_labo``. PAPER, aucun ordre réel.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import html
import json
import math
import os
import re
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

ICI = Path(__file__).resolve().parent
for _chemin in (ICI, ICI.parent / "src"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

try:  # les mêmes mots que le carnet et le bilan du labo
    from labo_cerveau_textes import LIBELLES, NOMS_DES_SOURCES, dire_plage
except Exception:  # noqa: BLE001 - le tableau s'affiche même si un module du labo est abîmé
    LIBELLES, NOMS_DES_SOURCES, dire_plage = {}, {}, None
try:
    from labo_autonome_textes import NOMS_DES_JUGES, mesures_hors_moteur
except Exception:  # noqa: BLE001
    NOMS_DES_JUGES, mesures_hors_moteur = {}, None

NOUVEAU_S = 6 * 3600  # une amélioration de moins de 6 h porte le badge NOUVEAU
PERIME_S = 5  # au-delà, l'absence de nouvelle page est visible immédiatement
RECHARGE_S = 1
INTERVALLE_MIN_S = 0.25
MOINS = "−"
FINE = " "
FLECHES = {"gain": "▲", "perte": "▼", "neutre": "•", "attente": "⏳"}
COULEUR_FOND = {"gain": "#0aac23", "perte": "#dc3c3d", "neutre": "#9c9c9c", "attente": "#fbb315"}

ACTIONS = {
    "EXPLORER": ("🔬", "Essaie un lot de réglages"),
    "JUGER_EN_AVANT": ("⚖️", "Fait rejuger les réglages gelés sur des jours neufs"),
    "ATTENDRE": ("⏸️", "Attend"),
    "PREPARER_CORPUS": ("📦", "Prépare un corpus neuf"),
    "BANC_DES_HYPOTHESES": ("🧪", "Banc des hypothèses"),
    "SUIVI_QUOTIDIEN_LANCE": ("📅", "Lance le suivi quotidien"),
}
CATEGORIES = (
    ("confirmee", "Confirmée", "gain"),
    ("prometteuse", "Prometteuse, puis échouée en confirmation", "attente"),
    ("perd", "Rien de solide (perd, pas mieux que le hasard, ou réfutée)", "perte"),
    ("donnees", "Pas assez de données pour juger", "neutre"),
    ("autre", "Autre", "neutre"),
)


# ============================================================================================ petits outils
def _json(chemin: Path) -> Any:
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001 - absent ou en cours d'écriture : « pas encore disponible »
        return None


def _nombre(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def _nombre_fr(texte: Any) -> float | None:
    if not isinstance(texte, str) or not texte.strip():
        return None
    with contextlib.suppress(ValueError):
        return float(texte.strip().replace(FINE, "").replace("\xa0", "").replace(" ", "").replace(",", "."))
    return None


def _ms_iso(texte: Any) -> int | None:
    if not isinstance(texte, str):
        return None
    with contextlib.suppress(ValueError):
        return int(datetime.strptime(texte, "%Y-%m-%dT%H:%M:%S%z").timestamp() * 1000)
    with contextlib.suppress(ValueError):
        return int(datetime.fromisoformat(texte).timestamp() * 1000)
    return None


def _mtime_ms(chemin: Path) -> int | None:
    try:
        return int(chemin.stat().st_mtime * 1000)
    except OSError:
        return None


def fr(x: float, dec: int = 2) -> str:
    return f"{abs(x):,.{dec}f}".replace(",", " ").replace(".", ",").replace(" ", FINE)


def signe(x: float, dec: int = 2) -> str:
    v = round(x, dec)
    return ("+" if v > 0 else MOINS if v < 0 else "") + fr(x, dec)


def ton(x: Any, dec: int = 2) -> str:
    v = _nombre(x)
    if v is None or round(v, dec) == 0:
        return "neutre"
    return "gain" if v > 0 else "perte"


def chiffre(x: Any, dec: int = 2, unite: str = " $", vide: str = "pas encore disponible") -> str:
    """Un montant signé, coloré ET fléché (jamais la couleur seule) ; absent = « pas encore disponible »."""
    v = _nombre(x)
    if v is None:
        return f'<span class="vide">{vide}</span>'
    t = ton(v, dec)
    return f'<span class="chiffre {t}">{FLECHES[t]} {signe(v, dec)}{unite}</span>'


def il_y_a(secondes: float | None) -> str:
    if secondes is None:
        return "date inconnue"
    s = max(0.0, secondes)
    if s < 60:
        valeur = f"{s:.1f}".replace(".", ",") if s < 10 else str(int(s))
        return f"il y a {valeur} s"
    if s < 3600:
        return f"il y a {int(s // 60)} min"
    if s < 86400:
        return f"il y a {int(s // 3600)} h {int(s % 3600 // 60):02d}"
    return f"il y a {int(s // 86400)} j"


def _age(ms: int | None, maintenant_ms: int) -> str:
    if ms is None:
        return '<span class="vide">date inconnue</span>'
    return f'<span class="age" data-ms="{int(ms)}">{il_y_a((maintenant_ms - ms) / 1000)}</span>'


def _quand(ms: int | None) -> str:
    return time.strftime("%d/%m à %H:%M", time.localtime(ms / 1000)) if ms else "?"


def _e(texte: Any) -> str:
    return html.escape(str(texte), quote=True)


def _plage(nom: str, valeurs: list[Any]) -> str:
    if dire_plage is not None:
        with contextlib.suppress(Exception):
            return dire_plage(nom, valeurs)
    return " à ".join(str(v) for v in valeurs)


def _badge(texte: str, genre: str) -> str:
    return f'<span class="badge b-{genre}">{_e(texte)}</span>'


def _nouveau(ms: int | None, maintenant_ms: int) -> str:
    return '<span class="badge nouveau">NOUVEAU</span>' if ms and 0 <= (maintenant_ms - ms) / 1000 < NOUVEAU_S else ""


# ============================================================================================ lecture
def _pilote(labo: Path) -> dict[str, Any]:
    """Le pilote du labo tourne-t-il ? Lu sur son verrou ET sur le processus lui-même (un verrou seul peut mentir)."""
    verrou = _json(labo / "VERROU.json")
    pid = verrou.get("pid") if isinstance(verrou, dict) else None
    vivant: bool | None = False
    if isinstance(pid, int) and pid > 0:
        try:
            import psutil

            vivant = any("labo_autonome.py" in str(x) for x in psutil.Process(pid).cmdline())
        except ImportError:
            vivant = None
        except Exception as exc:  # noqa: BLE001
            vivant = None if type(exc).__name__ == "AccessDenied" else False
    return {"vivant": vivant, "pid": pid, "depuis_ms": _ms_iso(verrou.get("pris_le")) if isinstance(verrou, dict) else None,
            "arret_demande": (labo / "ARRET.txt").exists()}


_TITRE = re.compile(r"^[A-ZÀÂÇÉÈÊËÎÏÔÛÙÜŸ][A-ZÀÂÇÉÈÊËÎÏÔÛÙÜŸ0-9' -]{3,}?(?=\s*(?:\(|—|$))")


def sections_du_bilan(texte: str) -> dict[str, list[str]]:
    """Les rubriques de ``OU_EN_EST_LE_LABO.txt`` (titre en capitales, lignes en retrait dessous)."""
    sections: dict[str, list[str]] = {}
    courant: str | None = None
    for ligne in texte.splitlines():
        m = None if ligne.startswith(" ") else _TITRE.match(ligne)
        if m:
            courant = m.group(0).strip()
            sections[courant] = []
        elif courant is not None and ligne.startswith(" ") and ligne.strip():
            sections[courant].append(ligne.strip())
    return sections


def _journal(chemin: Path, n: int) -> list[dict[str, Any]]:
    try:
        with open(chemin, "rb") as f:
            f.seek(0, 2)
            taille = f.tell()
            f.seek(max(0, taille - 131_072))
            brut = f.read()
    except OSError:
        return []
    lignes = brut.decode("utf-8", "replace").splitlines()
    if taille > 131_072:
        lignes = lignes[1:]  # la première ligne peut être coupée
    sortie = []
    for ligne in reversed(lignes):
        with contextlib.suppress(ValueError):
            d = json.loads(ligne)
            if isinstance(d, dict):
                resultat = d.get("resultat") if isinstance(d.get("resultat"), dict) else {}
                sortie.append({"ms": _ms_iso(d.get("a")), "action": str(d.get("action") or "?"),
                               "pourquoi": str(d.get("pourquoi") or ""), "code": resultat.get("code")})
        if len(sortie) >= n:
            break
    return sortie


def _lots(memoire: Any) -> tuple[list[dict[str, Any]], dict | None]:
    """Tous les lots conclus par le cerveau, tous corpus confondus, dans l'ordre du temps."""
    lots: list[dict[str, Any]] = []
    campagnes = memoire.get("campagnes") if isinstance(memoire, dict) else None
    for campagne in (campagnes.values() if isinstance(campagnes, dict) else []):
        if not isinstance(campagne, dict):
            continue
        for lot in campagne.get("lots") or []:
            if isinstance(lot, dict):
                lots.append({"corpus": str(campagne.get("corpus") or "?"), "lot": lot.get("lot"),
                             "conclu_ms": _ms_iso(lot.get("conclu_le")), "essais": lot.get("essais_du_lot"),
                             "mediane": _nombre(lot.get("mediane_pb_du_lot")),
                             "meilleur_du_lot": _nombre(lot.get("meilleur_pb_du_lot")),
                             "record": _nombre(lot.get("meilleur_pb")), "par_source": lot.get("par_source")})
    lots.sort(key=lambda x: x["conclu_ms"] or 0)
    return lots, (lots[-1]["par_source"] if lots and isinstance(lots[-1]["par_source"], dict) else None)


def _lecons(memoire: Any, n: int = 8) -> list[dict[str, Any]]:
    """Pour chaque réglage : le groupe de valeurs qui perd le moins et celui qui perd le plus (médiane par trade)."""
    lecons = memoire.get("lecons") if isinstance(memoire, dict) else None
    sortie = []
    for nom, lecon in (lecons.items() if isinstance(lecons, dict) else []):
        groupes = [g for g in (lecon.get("groupes") or []) if isinstance(g, dict)
                   and _nombre(g.get("mediane")) is not None and (g.get("essais") or 0) >= 10]
        if len(groupes) < 2:
            continue
        bon = max(groupes, key=lambda g: g["mediane"])
        mauvais = min(groupes, key=lambda g: g["mediane"])
        sortie.append({"nom": nom, "libelle": LIBELLES.get(nom, nom), "bon": _plage(nom, list(bon.get("valeurs") or [])),
                       "bon_pb": bon["mediane"], "mauvais": _plage(nom, list(mauvais.get("valeurs") or [])),
                       "mauvais_pb": mauvais["mediane"], "ecart": bon["mediane"] - mauvais["mediane"]})
    sortie.sort(key=lambda x: -x["ecart"])
    return sortie[:n]


def _gels(chemin: Path) -> list[dict[str, Any]]:
    gels = []
    try:
        lignes = chemin.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for ligne in lignes:
        with contextlib.suppress(ValueError):
            d = json.loads(ligne)
            if isinstance(d, dict):
                gels.append(d)
    gels.sort(key=lambda g: -(g.get("gel_ms") or 0))
    return gels


def categorie(verdict: str) -> str:
    v = verdict.strip().lower()
    if v.startswith("confirm"):
        return "confirmee"
    if v.startswith("passe la découverte"):
        return "prometteuse"
    if v.startswith(("rien", "réfut")):
        return "perd"
    if v.startswith(("trop peu", "insuffisant")):
        return "donnees"
    return "autre"


def _registre(chemin: Path) -> dict[str, Any] | None:
    try:
        with open(chemin, encoding="utf-8-sig", newline="") as f:
            lignes = list(csv.DictReader(f, delimiter=";"))
    except OSError:
        return None
    comptes = {cle: 0 for cle, _, _ in CATEGORIES}
    vus, meilleures, confirmees = set(), [], []
    for ligne in lignes:
        cle = categorie(str(ligne.get("verdict") or ""))
        comptes[cle] += 1
        texte = str(ligne.get("stratégie") or "")
        if cle == "confirmee":
            confirmees.append(texte)
        # 9/12/2026 : seules les idées qui ont PASSÉ la découverte sont classées par leur confirmation ; classer les
        # autres d'après la confirmation reviendrait à choisir sur le jeu de confirmation (le biais interdit).
        if cle not in ("confirmee", "prometteuse"):
            continue
        usd = _nombre_fr(ligne.get("$/jour pour 100 $ (confirmation)"))
        pb = _nombre_fr(ligne.get("confirmation net pb/trade"))
        if usd is not None and pb is not None and texte not in vus:
            vus.add(texte)
            trades = _nombre_fr(ligne.get("confirmation trades"))
            meilleures.append({"strategie": texte, "usd": usd, "pb": pb, "verdict": str(ligne.get("verdict") or ""),
                               "famille": str(ligne.get("famille") or ""),
                               "trades": int(trades) if trades is not None else None,
                               "borne": _nombre_fr(ligne.get("confirmation borne basse pb"))})
    meilleures.sort(key=lambda x: -x["usd"])
    return {"total": len(lignes), "comptes": comptes, "meilleures": meilleures[:8], "confirmees": confirmees,
            "passees": comptes["prometteuse"] + comptes["confirmee"]}


LIBELLE_CATEGORIE = {cle: libelle for cle, libelle, _ in CATEGORIES}
GENRE_CATEGORIE = {cle: genre for cle, _, genre in CATEGORIES}
_USD = re.compile(r"\(([+-]\d+(?:[.,]\d+)?) USD")
_NET = re.compile(r"NET\s+([+-]?\d+(?:[.,]\d+)?)\s*%")
_ATTENTE = ("TROP TOT", "TROP_TOT", "EN_ATTENTE", "EN ATTENTE", "MORE_DATA", "TROP_COURT")


def classer_juge(texte: str) -> dict[str, Any]:
    """La dernière ligne d'un juge, en clair : en attente ou mesuré, et le signe du chiffre qu'il donne (s'il en donne)."""
    texte = texte or ""
    if "DISABLED" in texte.upper():  # 9/12/2026 : désactivé par le périmètre (Copy-Vault seul) ≠ « trop tôt »
        return {"statut": "hors_perimetre", "ton": "neutre", "valeur": None, "unite": ""}
    statut = "attente" if any(m in texte.upper() for m in _ATTENTE) else "mesure"
    valeur, unite = None, ""
    m = _USD.search(texte)
    if m:
        valeur, unite = float(m.group(1).replace(",", ".")), " $"
    else:
        m = _NET.search(texte)
        if m:
            valeur, unite = float(m.group(1).replace(",", ".")), " % du capital"
    return {"statut": statut, "ton": ton(valeur, 4), "valeur": valeur, "unite": unite}


def collecter(racine: Path, *, maintenant_ms: int | None = None) -> dict[str, Any]:
    racine = Path(racine)
    maintenant_ms = int(time.time() * 1000) if maintenant_ms is None else int(maintenant_ms)
    labo, docs = racine / "runtime" / "labo_autonome", racine / "docs" / "labo"
    fichiers = {"état du labo": labo / "ETAT.json", "journal du pilote": labo / "JOURNAL.ndjson",
                "bilan en clair": labo / "OU_EN_EST_LE_LABO.txt", "mémoire du cerveau": docs / "MEMOIRE_DU_LABO.json",
                "améliorations gelées": labo / "cerveau" / "GELS_POSITIFS.jsonl",
                "registre des stratégies": docs / "REGISTRE_DES_STRATEGIES.csv"}
    try:
        bilan = sections_du_bilan(fichiers["bilan en clair"].read_text(encoding="utf-8"))
    except OSError:
        bilan = {}
    etat = _json(fichiers["état du labo"])
    etat = etat if isinstance(etat, dict) else None
    memoire = _json(fichiers["mémoire du cerveau"])
    lots, sources = _lots(memoire)
    juges = []
    for nom, juge in ((etat or {}).get("juges") or {}).items():
        if isinstance(juge, dict):
            ligne = str(juge.get("derniere_ligne") or "")
            juges.append({"nom": nom, "libelle": NOMS_DES_JUGES.get(nom, nom), "ligne": ligne, **classer_juge(ligne)})
    hors_moteur: list[str] = []
    if mesures_hors_moteur is not None:
        with contextlib.suppress(Exception):
            hors_moteur = [x.lstrip("- ").strip() for x in mesures_hors_moteur(racine)]
    return {"genere_ms": maintenant_ms, "pilote": _pilote(labo), "maintenant": bilan.get("EN CE MOMENT", []),
            "coffre": bilan.get("LE COFFRE", []), "bilan_ms": _mtime_ms(fichiers["bilan en clair"]),
            "journal": _journal(fichiers["journal du pilote"], 14), "etat": etat, "lots": lots,
            "sources_dernier_lot": sources, "lecons": _lecons(memoire), "gels": _gels(fichiers["améliorations gelées"]),
            "registre": _registre(fichiers["registre des stratégies"]), "juges": juges,
            "juges_le": (etat or {}).get("jugements_en_avant_le"), "hors_moteur": hors_moteur,
            "fichiers": [(nom, _mtime_ms(chemin)) for nom, chemin in fichiers.items()]}


# ============================================================================================ graphique
def _pas(etendue: float) -> float:
    brut = max(etendue, 1e-9) / 6
    puissance = 10 ** math.floor(math.log10(brut))
    return next(m * puissance for m in (1, 2, 5, 10) if m * puissance >= brut)


def graphique_des_lots(lots: list[dict[str, Any]]) -> str:
    """Le record du labo (bleu), l'essai typique (gris pointillé) et le meilleur essai de chaque lot (point vert ▲ au-
    dessus de 0, rouge ▼ en dessous), lot après lot, en points de base par trade après frais."""
    if not lots:
        return '<p class="vide">pas encore disponible — aucun lot conclu par le cerveau</p>'
    larg, haut, g, d, h, b = 1000, 330, 62, 178, 22, 58
    pw, ph = larg - g - d, haut - h - b
    valeurs = [v for x in lots for v in (x["mediane"], x["meilleur_du_lot"], x["record"]) if v is not None] + [0.0]
    pas = _pas(max(valeurs) - min(valeurs))
    bas, hautv = math.floor(min(valeurs) / pas) * pas, math.ceil(max(valeurs) / pas) * pas
    hautv = max(hautv, pas)
    bas = min(bas, -pas)

    def y(v: float) -> float:
        return h + (hautv - v) / (hautv - bas) * ph

    n = len(lots)
    cw = pw / n

    def x(i: int) -> float:
        return g + (i + 0.5) * cw

    p: list[str] = []
    y0 = y(0.0)
    p.append(f'<rect x="{g}" y="{h}" width="{pw}" height="{y0 - h:.1f}" fill="rgba(10,172,35,0.09)"/>')
    p.append(f'<rect x="{g}" y="{y0:.1f}" width="{pw}" height="{h + ph - y0:.1f}" fill="rgba(220,60,61,0.08)"/>')
    v = bas
    while v <= hautv + 1e-9:
        yy = y(v)
        if abs(v) > 1e-9:
            p.append(f'<line x1="{g}" x2="{g + pw}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="#303030" stroke-width="1"/>')
        p.append(f'<text x="{g - 8}" y="{yy + 4:.1f}" text-anchor="end" fill="#9c9c9c" font-size="12">'
                 f'{_e(signe(v, 0 if pas >= 1 else 1))} pb</text>')
        v += pas
    p.append(f'<text x="{g + 8}" y="{h + 15}" fill="#53c556" font-size="12">▲ zone de gain (après frais)</text>')
    p.append(f'<text x="{g + 8}" y="{h + ph - 8}" fill="#eb6263" font-size="12">▼ zone de perte</text>')
    p.append(f'<line x1="{g}" x2="{g + pw}" y1="{y0:.1f}" y2="{y0:.1f}" stroke="#c2c2c2" stroke-width="1.5"/>')
    p.append(f'<text x="{g + 8}" y="{y0 - 6:.1f}" fill="#efefef" font-size="12">'
             '0 = ni gain ni perte après frais</text>')
    # les corpus : un groupe de lots par corpus
    groupes: list[tuple[int, int, str]] = []
    for i, lot in enumerate(lots):
        if groupes and groupes[-1][2] == lot["corpus"]:
            groupes[-1] = (groupes[-1][0], i, lot["corpus"])
        else:
            groupes.append((i, i, lot["corpus"]))
    dernier_progres = None
    for debut, fin, corpus in groupes:
        if debut > 0:
            xs = g + debut * cw
            p.append(f'<line x1="{xs:.1f}" x2="{xs:.1f}" y1="{h}" y2="{h + ph + 40}" stroke="#474747" '
                     'stroke-dasharray="4 4"/>')
        p.append(f'<text x="{(x(debut) + x(fin)) / 2:.1f}" y="{h + ph + 42}" text-anchor="middle" fill="#9c9c9c" '
                 f'font-size="12">corpus {_e(corpus)}</text>')
        med = [(x(i), y(lots[i]["mediane"])) for i in range(debut, fin + 1) if lots[i]["mediane"] is not None]
        if len(med) > 1:
            p.append('<polyline fill="none" stroke="#9c9c9c" stroke-width="2" stroke-dasharray="6 5" points="'
                     + " ".join(f"{a:.1f},{c:.1f}" for a, c in med) + '"/>')
        marches = []
        precedent = None
        for i in range(debut, fin + 1):
            r = lots[i]["record"]
            if r is None:
                continue
            marches += [(x(i) - cw / 2 + 4, y(r)), (x(i) + cw / 2 - 4, y(r))]
            if precedent is not None and r > precedent + 1e-9:
                dernier_progres = i
                p.append(f'<text x="{x(i):.1f}" y="{y(r) - 9:.1f}" text-anchor="middle" fill="#efefef" '
                         'font-size="13">★</text>')
            precedent = r
        if marches:
            p.append('<polyline fill="none" stroke="#338ced" stroke-width="2.5" points="'
                     + " ".join(f"{a:.1f},{c:.1f}" for a, c in marches) + '"/>')
    for i, lot in enumerate(lots):
        p.append(f'<text x="{x(i):.1f}" y="{h + ph + 18}" text-anchor="middle" fill="#9c9c9c" font-size="11">'
                 f'lot {_e(lot["lot"])}</text>')
        v = lot["meilleur_du_lot"]
        if v is None:
            continue
        t = ton(v, 1)
        bulle = (f"Lot {lot['lot']} — corpus {lot['corpus']}\nconclu le {_quand(lot['conclu_ms'])}\n"
                 f"meilleur essai du lot : {signe(v, 1)} pb par trade\n"
                 + (f"essai typique : {signe(lot['mediane'], 1)} pb\n" if lot["mediane"] is not None else "")
                 + (f"record du labo : {signe(lot['record'], 1)} pb" if lot["record"] is not None else ""))
        p.append(f'<g class="point-lot {t}"><title>{_e(bulle)}</title>'
                 f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="13" fill="transparent"/>'
                 f'<circle class="marque" cx="{x(i):.1f}" cy="{y(v):.1f}" r="5.5" fill="{COULEUR_FOND[t]}" '
                 'stroke="#191919" stroke-width="2"/></g>')
    if dernier_progres is not None:
        r = lots[dernier_progres]["record"]
        a_droite = x(dernier_progres) + 10 + 165 <= g + pw
        p.append(f'<text x="{x(dernier_progres) + (10 if a_droite else -10):.1f}" y="{y(r) - 22:.1f}" '
                 f'text-anchor="{"start" if a_droite else "end"}" fill="#efefef" font-size="12" '
                 f'font-weight="700">★ dernier record : {_e(signe(r, 1))} pb</text>')
    # étiquettes directes au bout des courbes
    dernier = lots[-1]
    etiquettes = []
    if dernier["record"] is not None:
        etiquettes.append([y(dernier["record"]), "#338ced", "Record du labo", f"{signe(dernier['record'], 1)} pb"])
    if dernier["mediane"] is not None:
        etiquettes.append([y(dernier["mediane"]), "#9c9c9c", "Essai typique", f"{signe(dernier['mediane'], 1)} pb"])
    if len(etiquettes) == 2 and abs(etiquettes[0][0] - etiquettes[1][0]) < 34:
        etiquettes[1][0] = etiquettes[0][0] + 34
    for yy, couleur, nom, valeur in etiquettes:
        p.append(f'<line x1="{g + pw + 8}" x2="{g + pw + 22}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="{couleur}" '
                 'stroke-width="3"/>')
        p.append(f'<text x="{g + pw + 28}" y="{yy - 2:.1f}" fill="#efefef" font-size="12.5" font-weight="700">'
                 f'{_e(nom)}</text>')
        p.append(f'<text x="{g + pw + 28}" y="{yy + 13:.1f}" fill="#9c9c9c" font-size="12">{_e(valeur)} / trade</text>')
    return (f'<svg class="graphique" viewBox="0 0 {larg} {haut}" role="img" aria-label="Progression du labo lot après '
            f'lot, en points de base par trade après frais">{"".join(p)}</svg>')


# ============================================================================================ page
CSS = """
:root{--page:#0b0b0b;--carte:#191919;--bord:rgba(255,255,255,.10);--texte:#efefef;--texte2:#9c9c9c;--grille:#303030;
--axe:#474747;--gain:#53c556;--perte:#eb6263;--attente:#fbb315;--gain-fond:#0aac23;--perte-fond:#dc3c3d;--bleu:#338ced}
*{box-sizing:border-box}
html{color-scheme:dark}
body{margin:0;background:var(--page);color:var(--texte);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
font-variant-numeric:tabular-nums}
.conteneur{max-width:1240px;margin:0 auto;padding:22px 24px 56px}
header{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px 20px;margin-bottom:18px}
h1{font-size:27px;margin:0;letter-spacing:.2px}
.sous-titre{color:var(--texte2);font-size:13.5px}
.droite{display:flex;flex-direction:column;align-items:flex-end;gap:6px}
.pilote{display:inline-flex;align-items:center;gap:9px;padding:6px 15px;border-radius:999px;border:1px solid var(--bord);
font-weight:800;font-size:13px;letter-spacing:.6px;background:var(--carte)}
.pilote .pastille{width:10px;height:10px;border-radius:50%}
.pilote.marche .pastille{background:var(--gain-fond);animation:pouls 1.8s infinite}
.pilote.arret .pastille{background:var(--perte-fond)}
.pilote.inconnu .pastille{background:var(--attente)}
@keyframes pouls{0%{box-shadow:0 0 0 0 rgba(10,172,35,.6)}70%{box-shadow:0 0 0 11px rgba(10,172,35,0)}
100%{box-shadow:0 0 0 0 rgba(10,172,35,0)}}
.maj{color:var(--texte2);font-size:12.5px}
.carte{background:var(--carte);border:1px solid var(--bord);border-radius:14px;padding:18px 20px;margin-bottom:16px}
h2{font-size:17.5px;margin:0 0 4px}
.aide{color:var(--texte2);font-size:13.5px;margin:0 0 12px;max-width:900px}
.maintenant{border-left:5px solid var(--bleu)}
.maintenant .phrase{font-size:17px;font-weight:600;margin:4px 0}
.verdict{font-size:18px;font-weight:650;border-left:5px solid var(--axe)}
.verdict.perte{border-left-color:var(--perte-fond)}
.verdict.gain{border-left-color:var(--gain-fond)}
.verdict .detail{display:block;font-size:14.5px;font-weight:400;color:var(--texte2);margin-top:4px}
.tuiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(215px,1fr));gap:14px;margin-bottom:16px}
.tuile{background:var(--carte);border:1px solid var(--bord);border-radius:14px;padding:16px 18px}
.tuile .libelle{color:var(--texte2);font-size:12px;text-transform:uppercase;letter-spacing:.7px;font-weight:700}
.tuile .grand{font-size:29px;font-weight:800;line-height:1.25;margin:6px 0 4px}
.tuile .grand .vide{font-size:16px;font-weight:500}
.tuile .sous{color:var(--texte2);font-size:13px}
.chiffre{font-weight:750;white-space:nowrap}
.gain{color:var(--gain)}.perte{color:var(--perte)}.attente{color:var(--attente)}.neutre{color:var(--texte)}
.vide{color:var(--texte2);font-style:italic}
.badge{display:inline-block;font-size:11px;font-weight:800;letter-spacing:.5px;padding:2px 9px;border-radius:999px;
margin-left:6px;vertical-align:middle;white-space:nowrap}
.badge.nouveau{background:var(--gain-fond);color:#fff;animation:clignote 2.4s infinite}
@keyframes clignote{50%{opacity:.55}}
.b-gain{background:rgba(10,172,35,.17);color:var(--gain)}.b-perte{background:rgba(220,60,61,.17);color:var(--perte)}
.b-attente{background:rgba(251,179,21,.15);color:var(--attente)}.b-neutre{background:rgba(255,255,255,.08);color:var(--texte2)}
.barre{display:flex;gap:2px;height:12px;border-radius:6px;overflow:hidden;margin:10px 0 6px}
.barre span{display:block;height:100%}
table{width:100%;border-collapse:collapse;font-size:14px}
th{color:var(--texte2);font-weight:650;font-size:12.5px;text-align:left;padding:6px 10px;border-bottom:1px solid var(--axe)}
td{padding:8px 10px;border-bottom:1px solid var(--grille);vertical-align:top}
tr.recent td{background:rgba(10,172,35,.07)}
td.num,th.num{text-align:right}
.deux{display:grid;grid-template-columns:repeat(auto-fit,minmax(470px,1fr));gap:16px}
.deux>.carte{margin-bottom:0}
.pile{display:flex;flex-direction:column;gap:16px;margin-bottom:16px}
.legende{display:flex;flex-wrap:wrap;gap:6px 20px;color:var(--texte2);font-size:13px;margin:2px 0 8px}
.legende .trait{display:inline-block;width:22px;border-top:3px solid var(--bleu);vertical-align:middle;margin-right:6px}
.legende .pointille{display:inline-block;width:22px;border-top:2px dashed #9c9c9c;vertical-align:middle;margin-right:6px}
.legende .rond{display:inline-block;width:10px;height:10px;border-radius:50%;vertical-align:middle;margin:0 3px 0 0}
.graphique{width:100%;height:auto;display:block}
.point-lot{cursor:help}.point-lot:hover .marque{r:8}
.juges{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}
.juge{border:1px solid var(--bord);border-radius:12px;padding:12px 14px;background:#151515}
.juge .nom{font-weight:700;margin-bottom:4px}
.juge .ligne{color:var(--texte2);font-size:12.5px;margin-top:6px;word-break:break-word}
ul.liste{margin:0;padding-left:20px}ul.liste li{margin:4px 0}
ol.journal{list-style:none;margin:0;padding:0}
ol.journal li{display:grid;grid-template-columns:118px 30px 1fr;gap:8px;padding:8px 0;border-bottom:1px solid var(--grille)}
ol.journal .heure{color:var(--texte2);font-size:13px}
ol.journal .pourquoi{color:var(--texte2);font-size:13.5px}
details{margin-top:6px}summary{cursor:pointer;color:var(--texte2);font-size:13.5px}
details.lexique dl{display:grid;grid-template-columns:200px 1fr;gap:6px 16px;margin:12px 0 0}
details.lexique dt{font-weight:700}details.lexique dd{margin:0;color:var(--texte2)}
.bandeau-perime{position:sticky;top:0;z-index:5;background:var(--perte-fond);color:#fff;font-weight:700;padding:11px 24px;
text-align:center}
footer{color:var(--texte2);font-size:12.5px;margin-top:22px}
footer span.f{margin-right:16px;white-space:nowrap}
.strategie{max-width:620px;font-size:13px}
"""

JS = """
let GENERE_MS = __GENERE_MS__;
const PERIME_S = __PERIME_S__, RECHARGE_S = __RECHARGE_S__;
const LIVE_POLL_MS = 250;
function ilYA(s) {
  s = Math.max(0, s);
  if (s < 60) return "il y a " + (s < 10 ? s.toFixed(1).replace(".", ",") : Math.floor(s)) + " s";
  if (s < 3600) return "il y a " + Math.floor(s / 60) + " min";
  if (s < 86400) return "il y a " + Math.floor(s / 3600) + " h " + String(Math.floor(s % 3600 / 60)).padStart(2, "0");
  return "il y a " + Math.floor(s / 86400) + " j";
}
function duree(s) { return s < 60 ? (s < 10 ? s.toFixed(1).replace(".", ",") : Math.floor(s)) + " s" : ilYA(s).replace("il y a ", ""); }
function tic() {
  const maintenant = Date.now();
  document.querySelectorAll(".age[data-ms]").forEach(e => { e.textContent = ilYA((maintenant - Number(e.dataset.ms)) / 1000); });
  const age = (maintenant - GENERE_MS) / 1000, bandeau = document.getElementById("perime");
  const actualisation = document.getElementById("rafraichissement");
  if (actualisation) actualisation.textContent = "Capture " + new Date(GENERE_MS).toLocaleTimeString("fr-FR")
    + " · âge " + duree(age) + " · nouvelle lecture ~1 s";
  if (age > PERIME_S) {
    bandeau.hidden = false;
    bandeau.textContent = "⚠ Aucune nouvelle capture depuis " + duree(age) + " : le tableau est périmé. "
      + "Les valeurs affichées ne sont pas en direct.";
  } else { bandeau.hidden = true; }
}
function lireSession(cle) { try { return sessionStorage.getItem(cle); } catch (_) { return null; } }
function ecrireSession(cle, valeur) { try { sessionStorage.setItem(cle, valeur); } catch (_) {} }
function sauverPosition() {
  ecrireSession("tableau-scroll", JSON.stringify({x: window.scrollX, y: window.scrollY}));
}
function restaurerPosition() {
  const brut = lireSession("tableau-scroll");
  if (!brut) return;
  try {
    const position = JSON.parse(brut);
    sessionStorage.removeItem("tableau-scroll");
    if (Number.isFinite(position.x) && Number.isFinite(position.y)) {
      requestAnimationFrame(() => window.scrollTo(position.x, position.y));
    }
  } catch (_) {}
}
function memoriserDetails(racine) {
  return new Map(Array.from(racine.querySelectorAll("details[id]"), d => [d.id, d.open]));
}
function brancherDetails(racine, etats = new Map()) {
  racine.querySelectorAll("details[id]").forEach(d => {
    d.open = etats.has(d.id) ? etats.get(d.id) : lireSession("ouvert-" + d.id) === "1";
    d.addEventListener("toggle", () => ecrireSession("ouvert-" + d.id, d.open ? "1" : "0"));
  });
}
let captureEnCours = false;
async function actualiserCapture() {
  if (captureEnCours || location.protocol !== "http:" || location.hostname !== "127.0.0.1") return;
  captureEnCours = true;
  try {
    const reponse = await fetch("/snapshot?since=" + GENERE_MS + "&ts=" + Date.now(), {cache: "no-store"});
    if (reponse.status === 204) return;
    if (!reponse.ok) return;
    const texte = await reponse.text();
    const prochainePage = new DOMParser().parseFromString(texte, "text/html");
    const meta = prochainePage.querySelector('meta[name="capture-ms"]');
    const capture = Number(meta && meta.content);
    const prochainConteneur = prochainePage.querySelector(".conteneur");
    const conteneur = document.querySelector(".conteneur");
    if (!Number.isFinite(capture) || capture === GENERE_MS || !prochainConteneur || !conteneur) return;
    const details = memoriserDetails(conteneur);
    const position = {x: window.scrollX, y: window.scrollY};
    conteneur.innerHTML = prochainConteneur.innerHTML;
    GENERE_MS = capture;
    brancherDetails(conteneur, details);
    tic();
    requestAnimationFrame(() => window.scrollTo(position.x, position.y));
  } catch (_) {
    // Garder le dernier instantané visible; l'âge continue d'avancer et déclenche l'alerte périmée.
  } finally {
    captureEnCours = false;
  }
}
setInterval(tic, LIVE_POLL_MS); tic(); restaurerPosition();
brancherDetails(document);
if (location.protocol === "http:" && location.hostname === "127.0.0.1") {
  setInterval(actualiserCapture, LIVE_POLL_MS);
} else if (location.protocol === "file:") {
  // Ouverture manuelle du fichier : mode autonome de secours, avec rechargement périodique.
  setTimeout(() => { sauverPosition(); location.reload(); }, RECHARGE_S * 1000);
  window.addEventListener("pagehide", sauverPosition);
}
"""


def _entete(d: dict[str, Any], maintenant_ms: int) -> str:
    pilote = d["pilote"]
    if pilote["vivant"] is True:
        genre, mot = "marche", "EN MARCHE"
        if pilote["arret_demande"]:
            mot = "EN MARCHE — arrêt demandé"
    elif pilote["vivant"] is None:
        genre, mot = "inconnu", "ÉTAT INCONNU"
    else:
        genre, mot = "arret", "ARRÊTÉ"
    depuis = (f' · depuis le {_quand(pilote["depuis_ms"])}' if pilote["vivant"] and pilote["depuis_ms"] else "")
    return (f'<header><div><h1>🧪 Le labo — tableau de bord</h1><div class="sous-titre">PAPER : aucun ordre réel, aucune clé, '
            f'aucun argent engagé. Tout est lu dans les fichiers du labo.</div></div>'
            f'<div class="droite"><span class="pilote {genre}"><span class="pastille"></span>{_e(mot)}{_e(depuis)}</span>'
            f'<span class="maj" id="rafraichissement">Capture à '
            f'{time.strftime("%H:%M:%S", time.localtime(maintenant_ms / 1000))} · âge calculé en direct · '
            f'relecture ~{RECHARGE_S} s</span></div></header>')


def _bloc_maintenant(d: dict[str, Any], maintenant_ms: int) -> str:
    lignes = d["maintenant"]
    if d["pilote"]["vivant"] is False:
        phrase = ("Le pilote du labo est arrêté. Pour le relancer : double-clic sur LANCER_LAB_QUANT_COPY_VAULT.cmd "
                  "(à la racine du projet).")
    else:
        phrase = " ".join(lignes) if lignes else "pas encore disponible"
    dernier = d["journal"][0] if d["journal"] else None
    action = ""
    if dernier:
        icone, mot = ACTIONS.get(dernier["action"], ("•", dernier["action"]))
        action = (f'<div class="aide">Dernière action du pilote : {icone} {_e(mot)} — {_age(dernier["ms"], maintenant_ms)}'
                  f'</div>')
    ecrit = f'<div class="aide">Bilan écrit par le labo {_age(d["bilan_ms"], maintenant_ms)}.</div>' if d["bilan_ms"] else ""
    return (f'<section class="carte maintenant"><h2>En ce moment</h2><p class="phrase">{_e(phrase)}</p>{action}{ecrit}'
            '</section>')


def _bloc_verdict(d: dict[str, Any]) -> str:
    expl = (d["etat"] or {}).get("exploration")
    meilleur = expl.get("meilleur") if isinstance(expl, dict) else None
    usd = _nombre((meilleur or {}).get("usd_par_jour"))
    prudente = _nombre((meilleur or {}).get("estimation_prudente"))
    if usd is None:
        return ('<section class="carte verdict"><span>Le labo n\'a pas encore de résultat à montrer.</span>'
                '<span class="detail">Les chiffres apparaîtront ici dès son premier lot conclu.</span></section>')
    if prudente is not None and prudente > 0:
        return ('<section class="carte verdict gain"><span>▲ Une piste passe l\'estimation prudente : à confirmer sur des '
                'jours jamais vus avant d\'y croire.</span>'
                f'<span class="detail">Meilleure stratégie : {chiffre(usd)} par jour ; estimation prudente : '
                f'{chiffre(prudente)} par jour.</span></section>')
    return ('<section class="carte verdict perte"><span>▼ Pas encore de stratégie rentable prouvée.</span>'
            f'<span class="detail">Le meilleur essai gagne {chiffre(usd)} par jour sur les jours d\'apprentissage, mais une '
            f'fois la part de chance retirée il {"perdrait" if (prudente or 0) < 0 else "ferait"} '
            f'{chiffre(prudente)} par jour. Le labo continue de chercher.</span></section>')


def _tuile(libelle: str, grand: str, sous: str) -> str:
    return f'<div class="tuile"><div class="libelle">{_e(libelle)}</div><div class="grand">{grand}</div>' \
           f'<div class="sous">{sous}</div></div>'


def _bloc_tuiles(d: dict[str, Any], maintenant_ms: int) -> str:
    expl = (d["etat"] or {}).get("exploration")
    expl = expl if isinstance(expl, dict) else {}
    meilleur = expl.get("meilleur") if isinstance(expl.get("meilleur"), dict) else {}
    details = []
    if meilleur.get("numero") is not None:
        details.append(f"essai n° {_e(meilleur['numero'])}")
    if meilleur.get("trades") is not None and meilleur.get("jours") is not None:
        details.append(f"{_e(meilleur['trades'])} trades en {_e(meilleur['jours'])} jours")
    if _nombre(meilleur.get("duree_ms")) is not None:
        details.append(f"tenus {_e(_plage('horizon_ms', [meilleur['duree_ms']]))}")
    if _nombre(meilleur.get("mise_usd")) is not None:
        details.append(f"mise {fr(meilleur['mise_usd'], 0)} $")
    t1 = _tuile("Meilleure stratégie", chiffre(meilleur.get("usd_par_jour")) + ' <span class="sous">/ jour</span>',
                " · ".join(details) + "<br>mesuré sur les jours d'apprentissage : pas une preuve")
    t2 = _tuile("Estimation prudente", chiffre(meilleur.get("estimation_prudente")) + ' <span class="sous">/ jour</span>',
                "ce qu'il resterait une fois la part de chance retirée")
    essais, comptes, positifs = (expl.get(k) for k in ("essais", "comptes", "positifs"))
    if all(isinstance(v, int) for v in (essais, comptes, positifs)) and essais:
        pertes, sans = max(0, comptes - positifs), max(0, essais - comptes)
        segments = "".join(f'<span style="flex:{max(v, essais * 0.012):.2f};background:{c}" title="{_e(t)}"></span>'
                           for v, c, t in ((positifs, "#0aac23", f"{positifs} en gain"),
                                           (pertes, "#dc3c3d", f"{pertes} en perte"),
                                           (sans, "#474747", f"{sans} sans résultat")) if v)
        t3 = _tuile(f"Essais du corpus {expl.get('du', '?')} → {expl.get('au', '?')}",
                    f'{fr(essais, 0)}',
                    f'<div class="barre">{segments}</div><span class="gain">▲ {positifs} en gain</span> · '
                    f'<span class="perte">▼ {pertes} en perte</span> · {sans} sans résultat')
    else:
        t3 = _tuile("Essais", '<span class="vide">pas encore disponible</span>', "")
    cerveau = expl.get("cerveau") if isinstance(expl.get("cerveau"), dict) else {}
    record = cerveau.get("meilleur_pb", d["lots"][-1]["record"] if d["lots"] else None)
    typique = cerveau.get("mediane_pb_du_lot", d["lots"][-1]["mediane"] if d["lots"] else None)
    t4 = _tuile("Record par trade, après frais", chiffre(record, 1, " pb"),
                f"un trade typique : {chiffre(typique, 1, ' pb')}<br>pour gagner, il faut dépasser 0")
    gels = d["gels"]
    dernier_gel = gels[0].get("gel_ms") if gels else None
    t5 = _tuile("Dernière amélioration", _age(dernier_gel, maintenant_ms) if dernier_gel else
                '<span class="vide">pas encore disponible</span>',
                f"{len(gels)} réglage(s) gelé(s) au total · {len(d['lots'])} lot(s) conclus")
    return f'<section class="tuiles">{t1}{t2}{t3}{t4}{t5}</section>'


def _bloc_progression(d: dict[str, Any]) -> str:
    lots = d["lots"]
    lignes = "".join(
        f'<tr><td>{_e(x["corpus"])}</td><td>lot {_e(x["lot"])}</td><td>{_quand(x["conclu_ms"])}</td>'
        f'<td class="num">{chiffre(x["meilleur_du_lot"], 1, " pb")}</td><td class="num">{chiffre(x["mediane"], 1, " pb")}'
        f'</td><td class="num">{chiffre(x["record"], 1, " pb")}</td></tr>' for x in reversed(lots))
    table = ('<details id="chiffres-lots"><summary>Voir les chiffres de chaque lot</summary><table><tr><th>Corpus</th>'
             '<th>Lot</th><th>Conclu le</th><th class="num">Meilleur essai</th><th class="num">Essai typique</th>'
             f'<th class="num">Record</th></tr>{lignes}</table></details>') if lots else ""
    return ('<section class="carte"><h2>📈 Les améliorations, lot après lot</h2>'
            '<p class="aide">Chaque lot = 64 essais de réglages ; le cerveau choisit le lot suivant d\'après les précédents. '
            'Le chiffre est le gain moyen d\'un trade après frais, en points de base (1 pb = 0,01 %). Au-dessus de la ligne '
            '0, le trade rapporte ; en dessous, il perd. Une étoile ★ = nouveau record. Survole un point pour le détail.</p>'
            '<div class="legende"><span><span class="trait"></span>Record du labo (meilleur réglage trouvé jusque-là)</span>'
            '<span><span class="pointille"></span>Essai typique du lot (médiane)</span>'
            '<span>Meilleur essai du lot : <span class="rond" style="background:#0aac23"></span>▲ gain '
            '<span class="rond" style="background:#dc3c3d;margin-left:8px"></span>▼ perte</span></div>'
            f'{graphique_des_lots(lots)}{table}</section>')


def _bloc_gels(d: dict[str, Any], maintenant_ms: int) -> str:
    gels = d["gels"]
    if not gels:
        corps = '<p class="vide">pas encore disponible — aucun réglage gelé</p>'
    else:
        lignes = []
        for gel in gels[:10]:
            ms = gel.get("gel_ms")
            params = gel.get("parameters") if isinstance(gel.get("parameters"), dict) else {}
            reglages = " · ".join(f"{LIBELLES.get(nom, nom)} {_plage(nom, [params[nom]])}"
                                  for nom in ("horizon_ms", "core_notional_usd", "vault_daily_limit") if nom in params)
            classe = ' class="recent"' if _nouveau(ms, maintenant_ms) else ""
            lignes.append(f'<tr{classe}><td>{_quand(ms)}{_nouveau(ms, maintenant_ms)}<br>'
                          f'{_age(ms, maintenant_ms)}</td><td class="num">{chiffre(gel.get("usd_par_jour"))}</td>'
                          f'<td class="num">{chiffre(gel.get("estimation_prudente_usd_par_jour"))}</td>'
                          f'<td class="num">{_e(gel.get("trades", "?"))}</td><td class="num">{_e(gel.get("jours_actifs", "?"))}'
                          f'</td><td>{_e(reglages)}</td></tr>')
        corps = ('<table><tr><th>Gelé le</th><th class="num">Gain par jour (apprentissage)</th>'
                 '<th class="num">Estimation prudente</th><th class="num">Trades</th><th class="num">Jours</th>'
                 f'<th>Réglages principaux</th></tr>{"".join(lignes)}</table>')
    return ('<section class="carte"><h2>🧊 Les améliorations gelées</h2>'
            '<p class="aide">Quand le labo trouve un réglage qui gagne sur les jours d\'apprentissage, il le gèle tel quel '
            'pour le rejuger plus tard sur des jours qu\'il n\'a jamais vus. Gagner ici n\'est pas une preuve : l\'estimation '
            f'prudente retire la part de chance. Les 10 plus récentes sur {len(gels)} ; NOUVEAU = moins de 6 h.</p>'
            f'{corps}</section>')


def _bloc_lecons(d: dict[str, Any]) -> str:
    lecons = d["lecons"]
    if not lecons:
        corps = '<p class="vide">pas encore disponible</p>'
    else:
        lignes = "".join(f'<tr><td>{_e(x["libelle"])}</td><td>{_e(x["bon"])}<br>{chiffre(x["bon_pb"], 1, " pb")}</td>'
                         f'<td>{_e(x["mauvais"])}<br>{chiffre(x["mauvais_pb"], 1, " pb")}</td></tr>' for x in lecons)
        corps = f'<table><tr><th>Réglage</th><th>Perd le moins avec</th><th>Perd le plus avec</th></tr>{lignes}</table>'
    sources = d["sources_dernier_lot"]
    qui = ""
    if isinstance(sources, dict) and sources:
        morceaux = [f"{_e(NOMS_DES_SOURCES.get(nom, nom))} {_e(s.get('dans_le_meilleur_quart', '?'))} sur "
                    f"{_e(s.get('essais', '?'))}" for nom, s in sources.items() if isinstance(s, dict)]
        qui = ('<p class="aide" style="margin-top:10px">Qui propose les meilleurs essais (dans le meilleur quart, dernier '
               f'lot) : {" · ".join(morceaux)}.</p>')
    return ('<section class="carte"><h2>🧠 Ce que le labo a appris</h2><p class="aide">Pour chaque réglage, les valeurs avec '
            'lesquelles un trade typique perd le moins, et le plus (médiane par trade après frais). Les réglages qui '
            f'changent le plus le résultat sont en haut.</p>{corps}{qui}</section>')


def _bloc_juges(d: dict[str, Any], maintenant_ms: int) -> str:
    juges = d["juges"]
    if not juges:
        corps = '<p class="vide">pas encore disponible</p>'
    else:
        cartes = []
        for j in juges:
            if j["statut"] == "hors_perimetre":
                badge = _badge("• hors périmètre", "neutre")
            elif j["statut"] == "attente":
                badge = _badge("⏳ trop tôt pour juger", "attente")
            elif j["ton"] == "gain":
                badge = _badge("▲ en gain", "gain")
            elif j["ton"] == "perte":
                badge = _badge("▼ en perte", "perte")
            else:
                badge = _badge("• mesuré", "neutre")
            valeur = (f'<div>{chiffre(j["valeur"], 4 if j["unite"] != " $" else 2, j["unite"])}</div>'
                      if j["valeur"] is not None else "")
            cartes.append(f'<div class="juge"><div class="nom">{_e(j["libelle"][:1].upper() + j["libelle"][1:])}'
                          f'{badge}</div>{valeur}<div class="ligne">{_e(j["ligne"])}</div></div>')
        corps = f'<div class="juges">{"".join(cartes)}</div>'
    # 9/12/2026 : l'heure vient du journal du pilote ; sans elle, la date seule (jamais une heure inventée).
    le = d["juges_le"]
    passage = next((x["ms"] for x in d["journal"] if x["action"] == "JUGER_EN_AVANT" and x["ms"]), None)
    quand = ""
    if passage:
        quand = f" Dernier passage des juges : le {_quand(passage)} ({_age(passage, maintenant_ms)})."
    elif isinstance(le, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", le):
        quand = f" Dernier passage des juges : le {le[8:10]}/{le[5:7]}."
    elif isinstance(le, str):
        quand = f" Dernier passage des juges : {_e(le)}."
    return ('<section class="carte"><h2>⚖️ Les juges (réglages gelés rejugés sur des jours neufs)</h2>'
            '<p class="aide">Seul juge qui compte : des jours postérieurs au gel, jamais vus par le labo. « Trop tôt » = il '
            "manque encore des jours ; rien n’est mesuré avant. « Hors périmètre » = piste hors Copy-Vault, son historique "
            f'est gardé mais elle ne compte plus.{quand}</p>{corps}</section>')


def _bloc_registre(d: dict[str, Any]) -> str:
    reg = d["registre"]
    if not reg:
        return '<section class="carte"><h2>📚 Toutes les stratégies essayées</h2><p class="vide">pas encore disponible</p></section>'
    total = reg["total"] or 1
    segments, legende = [], []
    for cle, libelle, genre in CATEGORIES:
        n = reg["comptes"].get(cle, 0)
        if not n:
            continue
        segments.append(f'<span style="flex:{max(n, total * 0.006):.2f};background:{COULEUR_FOND[genre] if genre != "neutre" else "#474747"}"'
                        f' title="{_e(libelle)} : {n}"></span>')
        legende.append(f'<span><span class="rond" style="background:{COULEUR_FOND[genre] if genre != "neutre" else "#474747"}">'
                       f'</span>{_e(libelle)} : <b>{fr(n, 0)}</b></span>')
    lignes = "".join(
        f'<tr><td class="strategie">{_e(x["strategie"])}</td>'
        f'<td class="num">{chiffre(x["usd"])}</td><td class="num">{chiffre(x["pb"], 1, " pb")}</td>'
        f'<td class="num">{chiffre(x["borne"], 1, " pb", vide="?")}</td>'
        f'<td class="num">{_e(x["trades"]) if x["trades"] is not None else "?"}</td>'
        f'<td>{_badge(LIBELLE_CATEGORIE[categorie(x["verdict"])], GENRE_CATEGORIE[categorie(x["verdict"])])}'
        f'</td></tr>' for x in reg["meilleures"])
    meilleures = ('<h3 style="font-size:15px;margin:16px 0 4px">Celles qui ont passé la 1re épreuve (découverte), '
                  "et ce qu’elles ont donné ensuite en confirmation</h3><p class=\"aide\">Seules ces idées sont classées : "
                  "classer les autres d’après la confirmation reviendrait à choisir sur les jours de contrôle. "
                  "« Échouée » même avec un chiffre vert : son pire cas plausible (borne basse) reste sous 0, ce gain "
                  "peut n’être que du hasard. Pour être confirmée, le pire cas doit lui aussi être vert.</p>"
                  '<table><tr><th>Stratégie</th><th class="num">$ par jour pour 100 $</th><th class="num">Par trade</th>'
                  '<th class="num">Pire cas plausible</th>'
                  f'<th class="num">Trades</th><th>Verdict</th></tr>{lignes}</table>') if lignes else ""
    confirmees = reg.get("confirmees") or []
    seules = (f'<p style="margin:12px 0 0">✅ Confirmée{"s" if len(confirmees) > 1 else ""} : '
              + " · ".join(f'<b class="gain">{_e(c)}</b>' for c in confirmees) + "</p>") if confirmees else ""
    return (f'<section class="carte"><h2>📚 Toutes les stratégies essayées : {fr(reg["total"], 0)}</h2>'
            '<p class="aide">Chaque idée est d\'abord essayée sur des jours de découverte, puis confirmée sur des jours mis de '
            'côté. Le registre complet : docs/labo/REGISTRE_DES_STRATEGIES.md.</p>'
            f'<div class="barre" style="height:16px">{"".join(segments)}</div><div class="legende">{"".join(legende)}</div>'
            f'{seules}{meilleures}</section>')


def _bloc_corpus(d: dict[str, Any]) -> str:
    etat = d["etat"] or {}
    lignes = []
    expl = etat.get("exploration")
    tous = ([(expl, True)] if isinstance(expl, dict) else []) + [(h, False) for h in reversed(etat.get("historique") or [])
                                                                   if isinstance(h, dict)]
    for c, actuel in tous:
        m = c.get("meilleur") if isinstance(c.get("meilleur"), dict) else {}
        lignes.append(f'<tr><td>du {_e(c.get("du", "?"))} au {_e(c.get("au", "?"))}'
                      f'{_badge("le plus récent", "neutre") if actuel else ""}</td><td class="num">{_e(c.get("lots", "?"))}</td>'
                      f'<td class="num">{_e(c.get("essais", "?"))}</td><td class="num">{_e(c.get("positifs", "?"))}</td>'
                      f'<td class="num">{chiffre(m.get("usd_par_jour"))}</td>'
                      f'<td class="num">{chiffre(m.get("estimation_prudente"))}</td></tr>')
    corps = ('<table><tr><th>Corpus</th><th class="num">Lots</th><th class="num">Essais</th><th class="num">En gain</th>'
             f'<th class="num">Meilleur / jour</th><th class="num">Prudente / jour</th></tr>{"".join(lignes)}</table>'
             if lignes else '<p class="vide">pas encore disponible</p>')
    coffre = (f'<p class="aide" style="margin-top:10px">🗄️ {_e(" ".join(d["coffre"]))}</p>' if d["coffre"] else "")
    return ('<section class="carte"><h2>🗂️ Les corpus étudiés</h2><p class="aide">Un corpus = une période de données du '
            f'coffre. Quand le coffre a assez de jours neufs, le labo en prépare un nouveau.</p>{corps}{coffre}</section>')


def _bloc_hors_moteur(d: dict[str, Any]) -> str:
    lignes = d["hors_moteur"]
    corps = ('<ul class="liste">' + "".join(f"<li>{_e(x)}</li>" for x in lignes) + "</ul>") if lignes else \
        '<p class="vide">pas encore disponible</p>'
    return ('<section class="carte"><h2>🔭 Mesuré à côté du moteur</h2><p class="aide">Protocole écrit d\'avance, un seul '
            f'regard par mesure.</p>{corps}</section>')


def _bloc_journal(d: dict[str, Any], maintenant_ms: int) -> str:
    if not d["journal"]:
        return '<section class="carte"><h2>📝 Journal du pilote</h2><p class="vide">pas encore disponible</p></section>'
    items = []
    for x in d["journal"]:
        icone, mot = ACTIONS.get(x["action"], ("•", x["action"]))
        code = f' <span class="badge b-neutre">code {_e(x["code"])}</span>' if x["code"] not in (None, 0) else ""
        items.append(f'<li><span class="heure">{_quand(x["ms"])}<br>{_age(x["ms"], maintenant_ms)}</span>'
                     f'<span>{icone}</span><span><b>{_e(mot)}</b>{code}{_nouveau(x["ms"], maintenant_ms)}'
                     f'{"<br><span class=pourquoi>" + _e(x["pourquoi"]) + "</span>" if x["pourquoi"] else ""}</span></li>')
    return ('<section class="carte"><h2>📝 Journal du pilote (en direct)</h2><p class="aide">Ses dernières décisions, la '
            f'plus récente en haut.</p><ol class="journal">{"".join(items)}</ol></section>')


LEXIQUE = (
    ("pb (point de base)", "0,01 %. Un trade à +3,5 pb rapporte 0,035 % de sa mise, frais déjà payés."),
    ("Après frais", "Les frais de la plateforme et l'écart entre prix d'achat et de vente sont déjà retirés."),
    ("Jours d'apprentissage", "Les jours sur lesquels le labo choisit ses réglages. Gagner dessus ne prouve rien."),
    ("Estimation prudente", "Le gain une fois retirée la part de chance : sur des centaines d'essais, le meilleur est "
                            "souvent juste chanceux."),
    ("Gel", "Un réglage mis de côté tel quel, pour être rejugé sur des jours jamais vus."),
    ("Juges", "Ils rejugent les réglages gelés sur les jours postérieurs au gel. « Trop tôt » = pas encore assez de jours."),
    ("Lot", "64 essais d'affilée ; le cerveau choisit le lot suivant d'après les précédents."),
    ("Couleurs", "Vert ▲ = gain, rouge ▼ = perte, orange ⏳ = en attente, gris = pas de résultat."),
)


def rendre_page(d: dict[str, Any], *, maintenant_ms: int) -> str:
    lexique = "".join(f"<dt>{_e(a)}</dt><dd>{_e(b)}</dd>" for a, b in LEXIQUE)
    fichiers = "".join(f'<span class="f">{_e(nom)} : {_age(ms, maintenant_ms) if ms else "absent"}</span>'
                       for nom, ms in d["fichiers"])
    js = (JS.replace("__GENERE_MS__", str(int(d["genere_ms"]))).replace("__PERIME_S__", str(PERIME_S))
          .replace("__RECHARGE_S__", str(RECHARGE_S)))
    return ("<!DOCTYPE html>\n<html lang=\"fr\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>Le labo — tableau de bord</title>"
            f"<meta name=\"capture-ms\" content=\"{int(d['genere_ms'])}\">"
            f"<style>{CSS}</style></head><body><div id=\"perime\" class=\"bandeau-perime\" hidden></div>"
            f"<div class=\"conteneur\">{_entete(d, maintenant_ms)}{_bloc_maintenant(d, maintenant_ms)}{_bloc_verdict(d)}"
            f"{_bloc_tuiles(d, maintenant_ms)}{_bloc_progression(d)}{_bloc_gels(d, maintenant_ms)}"
            f"<div class=\"deux\">{_bloc_lecons(d)}{_bloc_juges(d, maintenant_ms)}</div><div style=\"height:16px\"></div>"
            f"{_bloc_registre(d)}<div class=\"deux\">{_bloc_corpus(d)}{_bloc_hors_moteur(d)}</div>"
            f"<div style=\"height:16px\"></div>{_bloc_journal(d, maintenant_ms)}"
            f"<section class=\"carte\"><details class=\"lexique\" id=\"lexique\"><summary>📖 Comment lire ce tableau</summary>"
            f"<dl>{lexique}</dl></details></section>"
            f"<footer>Fichiers lus : {fichiers}<br>Ce tableau ne fait que lire : il n'écrit que sa propre page "
            f"(runtime/tableau_du_labo). Aucun ordre réel.</footer></div><script>{js}</script></body></html>\n")


def ecrire(racine: Path, sortie: Path, *, maintenant_ms: int | None = None) -> bool:
    """Écrit la page d'un coup (fichier voisin puis remplacement) : le navigateur ne lit jamais une page à moitié écrite.
    False si le remplacement est refusé (page ouverte au même instant) : on réessaiera au passage suivant."""
    maintenant_ms = int(time.time() * 1000) if maintenant_ms is None else int(maintenant_ms)
    donnees = collecter(racine, maintenant_ms=maintenant_ms)
    capture_ms = int(time.time() * 1000)
    donnees["genere_ms"] = capture_ms
    page = rendre_page(donnees, maintenant_ms=capture_ms)
    sortie = Path(sortie)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    tmp = sortie.with_name(sortie.name + ".nouveau")
    tmp.write_bytes(page.encode("utf-8"))
    for _ in range(5):
        try:
            os.replace(tmp, sortie)
            return True
        except PermissionError:
            time.sleep(0.2)
    return False


# ============================================================================================ fenêtre
def _deja_ouvert(verrou: Path) -> int | None:
    v = _json(verrou)
    pid = v.get("pid") if isinstance(v, dict) else None
    if not isinstance(pid, int) or pid == os.getpid():
        return None
    try:
        import psutil

        return pid if any("tableau_du_labo.py" in str(x) for x in psutil.Process(pid).cmdline()) else None
    except Exception:  # noqa: BLE001
        return None


def _ouvrir(page: Path | str) -> None:
    with contextlib.suppress(Exception):
        os.startfile(str(page))  # type: ignore[attr-defined]


def _serveur_local(sortie: Path) -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    """Serve the generated page on an ephemeral loopback port; expose read-only GET routes only."""
    page = Path(sortie).resolve()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - standard-library handler API
            parsed = urlsplit(self.path)
            if parsed.path not in {"/", "/snapshot"}:
                self.send_error(404)
                return
            try:
                contenu = page.read_bytes()
            except OSError:
                self.send_error(503, "dashboard snapshot not ready")
                return
            capture = re.search(rb'<meta name="capture-ms" content="([0-9]+)">', contenu)
            since = parse_qs(parsed.query).get("since", [None])[0]
            if parsed.path == "/snapshot" and capture and since == capture.group(1).decode("ascii"):
                self.send_response(204)
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(contenu)))
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(contenu)

        def log_message(self, _format: str, *_args: Any) -> None:
            return

    serveur = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    serveur.daemon_threads = True
    thread = threading.Thread(
        target=serveur.serve_forever,
        kwargs={"poll_interval": 0.2},
        name="alina-lab-dashboard-loopback",
        daemon=True,
    )
    thread.start()
    port = serveur.server_address[1]
    return serveur, thread, f"http://127.0.0.1:{port}/"


def _url_locale_du_verrou(verrou: Path, pid: int) -> str | None:
    contenu = _json(verrou)
    url = contenu.get("url") if isinstance(contenu, dict) and contenu.get("pid") == pid else None
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme == "http" and parsed.hostname == "127.0.0.1" and parsed.port:
            return url
    except ValueError:
        pass
    return None


def _attendre_cycle_suivant(echeance: float, intervalle_s: float) -> float:
    """Use a monotonic cadence; after a slow read, resume once without burst catch-up cycles."""
    prochaine = echeance + intervalle_s
    maintenant = time.monotonic()
    if prochaine < maintenant:
        prochaine = maintenant
    time.sleep(max(0.0, prochaine - time.monotonic()))
    return prochaine


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tableau du labo (lecture seule, PAPER).")
    parser.add_argument("--racine", default=str(ICI.parent))
    parser.add_argument("--sortie", default=None)
    parser.add_argument("--boucle", type=float, default=0.0, help="réécrire la page toutes les N secondes (0 = une fois)")
    parser.add_argument("--ouvrir", action="store_true", help="ouvrir la page dans le navigateur")
    parser.add_argument("--ne-pas-ouvrir", action="store_true",
                        help="ne jamais ouvrir le navigateur (harnais des .cmd : passe après le --ouvrir du lanceur)")
    args = parser.parse_args(argv)
    if args.ne_pas_ouvrir:
        args.ouvrir = False
    if not math.isfinite(args.boucle) or args.boucle < 0:
        parser.error("--boucle doit être un nombre fini positif ou nul")
    racine = Path(args.racine).resolve()
    sortie = Path(args.sortie) if args.sortie else racine / "runtime" / "tableau_du_labo" / "TABLEAU_DU_LABO.html"
    if args.boucle <= 0:
        ecrire(racine, sortie)
        if args.ouvrir:
            _ouvrir(sortie)
        print(f"Tableau écrit : {sortie}")
        return 0
    verrou = sortie.parent / "VERROU.json"
    autre = _deja_ouvert(verrou)
    if autre is not None:
        print(f"Le tableau est déjà mis à jour par une autre fenêtre (processus {autre}) : je l'ouvre seulement.")
        if args.ouvrir:
            _ouvrir(_url_locale_du_verrou(verrou, autre) or sortie)
        return 0
    sortie.parent.mkdir(parents=True, exist_ok=True)
    serveur: ThreadingHTTPServer | None = None
    serveur_thread: threading.Thread | None = None
    url_tableau: str | None = None
    if args.ouvrir:
        try:
            serveur, serveur_thread, url_tableau = _serveur_local(sortie)
        except OSError as exc:
            print(f"Serveur local indisponible ({type(exc).__name__}); ouverture du fichier autonome.")
    verrou.write_text(json.dumps({
        "pid": os.getpid(), "depuis": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "url": url_tableau,
    }), encoding="utf-8")
    print("TABLEAU DU LABO — lecture seule, PAPER")
    print(f"  Page : {sortie}")
    intervalle = max(INTERVALLE_MIN_S, args.boucle)
    print(f"  Nouvelle capture visée toutes les {intervalle:g} s tant que CETTE fenêtre reste ouverte.")
    if url_tableau:
        print("  Affichage continu sans navigation via un serveur local éphémère : " + url_tableau)
    print("  Fermer cette fenêtre = arrêt de la mise à jour (la page l'affichera en rouge).")
    print()
    premiere = True
    prochaine_echeance = time.monotonic()
    try:
        while True:
            try:
                ok = ecrire(racine, sortie)
                etat = "à jour" if ok else "page occupée, nouvel essai au prochain passage"
            except Exception as exc:  # noqa: BLE001 - un fichier du labo en cours d'écriture ne fait pas tomber la fenêtre
                etat = f"lecture impossible ce passage ({type(exc).__name__}), nouvel essai dans {intervalle:g} s"
            print(f"\r  {time.strftime('%H:%M:%S')} : {etat}" + " " * 20, end="", flush=True)
            if premiere and args.ouvrir:
                _ouvrir(url_tableau or sortie)
            premiere = False
            prochaine_echeance = _attendre_cycle_suivant(prochaine_echeance, intervalle)
    except KeyboardInterrupt:
        return 0
    finally:
        if serveur is not None:
            serveur.shutdown()
            serveur.server_close()
            if serveur_thread is not None:
                serveur_thread.join(timeout=2.0)
        with contextlib.suppress(OSError):
            verrou.write_text(json.dumps({"pid": None, "ferme_le": time.strftime("%Y-%m-%dT%H:%M:%S%z")}), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
