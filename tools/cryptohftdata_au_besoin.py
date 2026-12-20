r"""LE « TOUT CRYPTOHFTDATA » DANS LE LABO, EN CAS DE BESOIN (16/12/2026).

Florent, 16/12/2026 : « TELECHARGER_TOUT_CRYPTOHFTDATA doit être aussi dans le labo en cas de besoin ! » (après « le labo
doit tout faire sauf être le moteur » et « Il doit être entièrement autonome »).

Le travail lancé par le labo : 1. le téléchargement (la clé du compte gratuit est lue par le téléchargeur seul : jamais
affichée, copiée ni journalisée) ; 2. puis ``certifier_externe_cryptohftdata.py`` (certification EXTERNE : jamais SAFE,
jamais un historique d'Alina), même après un téléchargement incomplet, comme le .cmd. La compression sans perte se fait
ensuite dans le passage du Certificateur que le labo lance aussi (étape 3, ``cryptohftdata_compacteur.py``).
16/12/2026 : retiré par Codex à 07:34 (ancienne règle « Certificateur manuel »), remis à 13:4x (Florent : « le labo doit
certifier aussi », puis « comme tu veux »).

EN CAS DE BESOIN SEULEMENT : jamais les carnets d'office (2,3 Go par jour compacté, ~1 To pour l'archive ; le pont du
labo les lit heure par heure, à la demande) :
  * besoin AUTOMATIQUE, « AUCUN TROU » (Florent, 16/12/2026 vers 03:30 : « Il ne faut aucun trou ») : chaque série
    publiée SAUF le carnet (perpétuels : trades, prix de marque, intérêt ouvert ; comptant : trades, prix de marque),
    de la première cotation de ses symboles (``FENETRES.json`` du téléchargeur ; sans elle : le 1er jour publié)
    jusqu'au dernier jour publié en entier ; tout jour absent du disque (ni brut, ni compacté) est demandé. Un jour
    que le site n'a pas est écrit par le téléchargeur avec ses heures « absentes » : demandé une seule fois.
    PÉRIMÉ : avant 03:30 le 16/12, seuls les types légers des 30 derniers jours étaient surveillés (mesure de 03:50 :
    trades perpétuels absents du 01/10/2025 au 31/01/2026 et du 30/11 au 14/12, comptant du 30/11 au 14/12) ;
  * LES TICKS DE NOS AUTRES PLACES (Florent, 16/12/2026 : « Il faut trouver un moyen aussi de récupérer les ticks ») :
    nos collecteurs de Binance, Bybit et Bitget se sont arrêtés le 13/12 ; CryptoHFTData les archive. Pour chaque place,
    les symboles que suivaient nos collecteurs (``config/ticks_des_places.json``, figé le 16/12), chaque jour depuis le
    13/12 des types légers (prix de marque avec le funding, intérêt ouvert, liquidations, ticker 24 h, trades) ; le
    carnet (d'où se reconstruit le meilleur prix) à la demande seulement. Avant le 13/12 : nos propres ticks ;
  * besoin DEMANDÉ : toute partie du labo peut écrire un besoin (``demander`` : marchés, types, du … au …, pourquoi). Il
    est servi au tour suivant, puis rayé quand plus rien ne lui manque sur le disque, ou après 3 passages complets sans
    erreur (le site n'a rien de plus).

GARDES : au plus un lancement toutes les 6 h ; jamais deux téléchargements CryptoHFTData (ni pendant le .cmd) ; jamais
pendant un passage du Certificateur ni pendant une poussée GitHub ; mémoire disponible >= 8 Gio ; place libre >= 120 Go
(la réserve du .cmd) ; clé absente : rien ne part. Un jour n'est demandé qu'une fois publié EN ENTIER (2 h après sa
fin) : jamais un jour partiel inscrit comme complet. Le témoin n'est écrit qu'APRÈS un lancement réussi.

PAPER / LECTURE SEULE : données de marché publiques, aucun ordre, aucune signature, aucun transfert.

    python tools/cryptohftdata_au_besoin.py --etat                 # ce qui manque et ce qui partirait (sans réseau)
    python tools/cryptohftdata_au_besoin.py --demander --types trades --debut 2026-01-10 --fin 2026-01-12 --pourquoi "..."
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
OUTILS = RACINE / "tools"
for _chemin in (RACINE / "src", OUTILS):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

#: mêmes chemins que ``cryptohftdata_compacteur`` (vérifié par les tests) ; recopiés pour ne pas charger pyarrow dans le
#: pilote à chaque tour.
BRUT = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "externe_cryptohftdata" / "brut"
CERTIFIE = Path("runtime") / "coffre_certifie" / "externe" / "cryptohftdata"
DOSSIER = Path("runtime") / "labo_autonome"
LANCEMENT = DOSSIER / "TOUT_CRYPTOHFTDATA_LANCE.json"
TRAVAIL = DOSSIER / "TOUT_CRYPTOHFTDATA_TRAVAIL.json"
REFUS = DOSSIER / "TOUT_CRYPTOHFTDATA_REFUSE.json"
BESOINS = DOSSIER / "BESOINS_CRYPTOHFTDATA.json"
RESULTATS = DOSSIER / "TOUT_CRYPTOHFTDATA_RESULTATS.ndjson"
JOURNAL = Path("runtime") / "logs" / "labo-cryptohftdata-tout.log"
#: le fichier de Florent, celui du .cmd et de ``labo_deux_phases.CLE_CRYPTOHFTDATA`` ; jamais ouvert ici
CLE = Path.home() / ".alina_secrets" / "cryptohftdata_cle.txt"

DEBUT_ARCHIVE = dt.date(2025, 9, 29)              # premier jour publié par le site (``telecharger_cryptohftdata_max``)
MARCHES = ("hyperliquid_futures", "hyperliquid_spot")
TYPES = ("orderbook", "trades", "ticker", "mark_price", "open_interest", "liquidations")
TYPES_LEGERS = ("mark_price", "open_interest")      # sans la liste publique des symboles : au moins ceux-là
TYPES_A_LA_DEMANDE = ("orderbook",)                   # jamais d'office : lu heure par heure par le pont du labo
#: 16/12/2026 : nos autres places (le carnet : à la demande ; liste publique lue le 16/12 : les six types pour chacune)
PLACES = {"binance_futures": "Binance", "bybit": "Bybit", "bitget_futures": "Bitget"}
TYPES_PLACES = ("mark_price", "open_interest", "liquidations", "ticker", "trades")
DEBUT_PLACES = dt.date(2026, 12, 13)               # dernier jour (partiel) de nos collecteurs ; avant : nos ticks à nous
SYMBOLES_PLACES = Path("config") / "ticks_des_places.json"
DELAI_PUBLICATION_H = 2                            # le site publie chaque heure ~1 h après ; marge d'une heure
AGE_MIN_H = 6.0
RESERVE_GO = 120.0                                 # la réserve du .cmd (``--reserve-go`` par défaut)
SEUIL_MEMOIRE_O = 8 << 30
PASSAGES_MAX = 3
_SCRIPTS = ("telecharger_cryptohftdata_max.py", "certifier_externe_cryptohftdata.py")


def _heure() -> str:
    return time.strftime("%H:%M:%S")


def dernier_jour_publie(maintenant: float | None = None) -> dt.date:
    """Le dernier jour publié EN ENTIER : sa fin a au moins ``DELAI_PUBLICATION_H`` heures."""
    t = dt.datetime.fromtimestamp(time.time() if maintenant is None else maintenant, dt.UTC)
    return (t - dt.timedelta(hours=DELAI_PUBLICATION_H)).date() - dt.timedelta(days=1)


def _jours(debut: str, fin: str) -> list[str]:
    d, f = dt.date.fromisoformat(debut), dt.date.fromisoformat(fin)
    return [(d + dt.timedelta(days=k)).isoformat() for k in range((f - d).days + 1)]


def _catalogue(root: Path) -> dict[str, dict[str, list[str]]] | None:
    try:
        cat = json.loads((root / BRUT / "CATALOGUE_SYMBOLES.json").read_text(encoding="utf-8"))["marches"]
        return {m: {t: list(s) for t, s in types.items() if s} for m, types in cat.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _types_publies(root: Path) -> dict[str, list[str]]:
    """Types de chaque marché d'après la liste publique gardée par le téléchargeur ; sans elle, les types légers. Les
    places publient les six types (liste publique lue le 16/12/2026)."""
    cat = _catalogue(root)
    publies = {m: list(types) for m, types in cat.items()} if cat is not None else {m: list(TYPES_LEGERS) for m in MARCHES}
    return {**publies, **{m: list(TYPES) for m in PLACES}}


def _symboles_des_places(root: Path) -> dict[str, list[str]]:
    """Les symboles que suivaient nos collecteurs, place par place ; sans la liste : aucun (jamais toute une place)."""
    try:
        marches = json.loads((Path(root) / SYMBOLES_PLACES).read_text(encoding="utf-8"))["marches"]
        return {m: sorted({str(s) for s in marches.get(m) or ()}) for m in PLACES}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _debut_de_la_serie(root: Path, marche: str, type_: str) -> dt.date:
    """Première cotation d'un symbole de CE type sur ce marché (périodes du téléchargeur) ; sans elle : le 1er jour."""
    try:
        fenetres = json.loads((root / BRUT / "FENETRES.json").read_text(encoding="utf-8"))
        symboles = (_catalogue(root) or {}).get(marche, {}).get(type_, [])
        debuts = [dt.date.fromisoformat(f[0]) for s in symboles if (f := fenetres.get(f"{marche}|{s}"))]
    except (OSError, ValueError, TypeError, AttributeError, IndexError):
        return DEBUT_ARCHIVE
    return max(DEBUT_ARCHIVE, min(debuts)) if debuts else DEBUT_ARCHIVE


def _jours_presents(root: Path, marche: str, type_: str) -> set[str]:
    """Les jours sur le disque (brut ``.zip`` ou compacté ``.parquet``) : une lecture de dossier, pas une par jour."""
    jours: set[str] = set()
    for dossier, ext in ((root / BRUT / marche / type_, ".zip"), (root / CERTIFIE / marche / type_, ".parquet")):
        with contextlib.suppress(OSError):              # dossier absent : aucun jour
            jours.update(n[: -len(ext)] for n in os.listdir(dossier) if n.endswith(ext))
    # Mesure AI (Grok Bot) : un jour compacté retiré du disque mais inscrit au dépôt privé est présent (il revient
    # par coffre_en_ligne.ramener) ; sans cela il était redemandé au site, 24 fichiers horaires par coin.
    import presence_en_ligne as PEL
    jours |= PEL.noms_en_ligne(root, CERTIFIE / marche / type_, ".parquet")
    return jours


def _manquants(root: Path, marches: Iterable[str], types: Iterable[str], debut: str, fin: str,
               publies: dict[str, list[str]]) -> list[tuple[str, str, str]]:
    manque = []
    for m in marches:
        for t in types:
            if t in publies.get(m, ()):
                presents = _jours_presents(root, m, t)
                manque += [(m, t, j) for j in _jours(debut, fin) if j not in presents]
    return manque


def _lire_besoins(root: Path) -> list[dict[str, Any]]:
    try:
        demandes = json.loads((root / BESOINS).read_text(encoding="utf-8"))["demandes"]
        return [d for d in demandes if isinstance(d, dict)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _ecrire(chemin: Path, contenu: Any) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_name(chemin.name + ".tmp")
    tmp.write_text(json.dumps(contenu, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, chemin)


def besoins(root: Path, *, maintenant: float | None = None) -> list[dict[str, Any]]:
    """Les travaux dus : le besoin automatique (« aucun trou » : tout jour absent d'une série gardée, depuis la
    première cotation de ses symboles), puis chaque demande du labo à qui il manque encore quelque chose. Aucun réseau."""
    root = Path(root)
    fin = dernier_jour_publie(maintenant)
    publies = _types_publies(root)
    travaux = []
    symboles = _symboles_des_places(root)
    for m, nom in PLACES.items():                   # les plus légers d'abord : quelques minutes par jour
        if not symboles.get(m):
            continue
        manque_p = _manquants(root, [m], TYPES_PLACES, DEBUT_PLACES.isoformat(), fin.isoformat(), publies)
        if manque_p:
            types = [t for t in TYPES_PLACES if any(x[1] == t for x in manque_p)]
            debut = min(x[2] for x in manque_p)
            travaux.append({"id": f"ticks-{m}", "marches": [m], "types": types, "debut": debut, "fin": fin.isoformat(),
                            "symboles": symboles[m],
                            "pourquoi": f"ticks de {nom} : {len(manque_p)} jour(s) manquent depuis l'arrêt de nos "
                                        f"collecteurs ({len(symboles[m])} symboles suivis)"})
    # 17/12/2026 (Florent : « il faut que le labo télécharge les ticks ») : le meilleur prix (bbo) des places n'est
    # publié nulle part ; il se reconstruit depuis leurs carnets (tools/meilleur_prix_des_places.py, étape des dérivés
    # du Certificateur). Les carnets sont lourds : un travail à part, APRÈS tous les ticks légers, nos symboles seuls.
    for m, nom in PLACES.items():
        if not symboles.get(m):
            continue
        manque_c = _manquants(root, [m], ["orderbook"], DEBUT_PLACES.isoformat(), fin.isoformat(), publies)
        if manque_c:
            travaux.append({"id": f"carnets-{m}", "marches": [m], "types": ["orderbook"],
                            "debut": min(x[2] for x in manque_c), "fin": fin.isoformat(), "symboles": symboles[m],
                            "pourquoi": f"carnets de {nom} : {len(manque_c)} jour(s) manquent depuis l'arrêt de nos "
                                        f"collecteurs ; le meilleur prix (bbo) s'en reconstruit "
                                        f"({len(symboles[m])} symboles suivis)"})
    manque = []
    for m in MARCHES:
        for t in TYPES:
            if t not in TYPES_A_LA_DEMANDE and t in publies.get(m, ()):
                manque += _manquants(root, [m], [t], _debut_de_la_serie(root, m, t).isoformat(), fin.isoformat(),
                                     publies)
    if manque:
        types = [t for t in TYPES if any(x[1] == t for x in manque)]
        debut = min(x[2] for x in manque)
        travaux.append({"id": "automatique", "marches": [m for m in MARCHES if any(x[0] == m for x in manque)],
                        "types": types, "debut": debut, "fin": fin.isoformat(),
                        "pourquoi": f"aucun trou : {len(manque)} jour(s) manquent dans l'archive ({', '.join(types)}), "
                                    f"le premier le {dt.date.fromisoformat(debut):%d/%m/%Y}"})
    for d in _lire_besoins(root):
        if _manquants(root, d["marches"], d["types"], d["debut"], d["fin"], publies):
            travaux.append({**{k: d[k] for k in ("id", "marches", "types", "debut", "fin", "pourquoi")},
                            **({"symboles": d["symboles"]} if d.get("symboles") else {})})
    return travaux


def demander(root: Path, *, types: list[str], debut: str, fin: str, pourquoi: str,
             marches: list[str] | None = None, maintenant: float | None = None) -> dict[str, Any]:
    """Une partie du labo dit ce dont elle a besoin ; refusé s'il est impossible (type ou marché inconnu, jour hors de
    l'archive ou pas encore publié en entier, période à l'envers)."""
    marches = list(marches or MARCHES)
    if not types or any(t not in TYPES for t in types) or any(m not in (*MARCHES, *PLACES) for m in marches):
        raise ValueError(f"types {types} / marchés {marches} : inconnus de CryptoHFTData pour nos marchés")
    symboles: list[str] = []
    if any(m in PLACES for m in marches):
        symboles = _symboles_des_places(Path(root)).get(marches[0], []) if len(marches) == 1 else []
        if not symboles:
            raise ValueError(f"marchés {marches} : une place à la fois, jamais mêlée à Hyperliquid, et seulement pour "
                             f"les symboles que suivaient nos collecteurs ({SYMBOLES_PLACES})")
    d, f = dt.date.fromisoformat(debut), dt.date.fromisoformat(fin)
    if d > f or d < DEBUT_ARCHIVE or f > dernier_jour_publie(maintenant):
        raise ValueError(f"du {debut} au {fin} : hors de l'archive publiée en entier "
                         f"({DEBUT_ARCHIVE} -> {dernier_jour_publie(maintenant)})")
    t = time.time() if maintenant is None else maintenant
    demandes = _lire_besoins(Path(root))
    demande = {"id": f"{int(t)}-{len(demandes) + 1}", "ts": t, "marches": marches, "types": list(types),
               "debut": d.isoformat(), "fin": f.isoformat(), "pourquoi": str(pourquoi), "servie": 0,
               **({"symboles": symboles} if symboles else {})}
    _ecrire(Path(root) / BESOINS, {"demandes": [*demandes, demande]})
    return demande


# --------------------------------------------------------------------------- le lancement par le pilote

def telechargement_en_cours(processus: Iterable[tuple[str, str]]) -> bool:
    """Vrai si un téléchargement CryptoHFTData complet tourne déjà : le .cmd de Florent, le téléchargeur, sa
    certification EXTERNE, ou un travail lancé par le labo. Un ``--plan`` ou un terminal qui cite le nom n'en est pas un."""
    for nom, ligne in processus:
        nom, ligne = (nom or "").lower(), ligne or ""
        if nom.startswith("cmd") and "telecharger_tout_cryptohftdata.cmd" in ligne.lower():
            return True
        if not nom.startswith("python"):
            continue
        mots = [m.strip('"').replace("\\", "/").rsplit("/", 1)[-1].lower() for m in ligne.split()]
        # La phase 1 lit les téléchargements tranche par tranche. Même avec ``--plan``, elle peut
        # consommer des fichiers que le certificateur ou le téléchargeur modifierait.
        if "labo_deux_phases.py" in mots and "--telechargements" in mots:
            return True
        if "--plan" in mots:
            continue
        if any(s in mots for s in _SCRIPTS) or ("cryptohftdata_au_besoin.py" in mots and "--executer" in mots):
            return True
    return False


def _refuser(root: Path, t: float, raison: str, message: str, **detail: Any) -> bool:
    try:
        deja = json.loads((root / REFUS).read_text(encoding="utf-8")).get("raison")
    except (OSError, ValueError, AttributeError):
        deja = None
    _ecrire(root / REFUS, {"ts": t, "raison": raison, **detail})
    if deja != raison:                             # dit une fois, pas à chaque tour
        print(f"[{_heure()}] {message}", flush=True)
    return False


def lancer_si_besoin(root: Path, *, popen: Callable[..., Any] | None = None, maintenant: float | None = None,
                     processus: Callable[[], Iterable[tuple[str, str]]] | None = None,
                     memoire_disponible_o: int | None = None, poussee: Callable[[], bool] | None = None,
                     espace_libre: Callable[[Path], float] | None = None, cle: Path | None = None) -> bool:
    """Lance le travail du .cmd (détaché, sans fenêtre, priorité basse) s'il y a un besoin et que tout le permet. Vrai
    s'il vient de partir."""
    root = Path(root)
    t = time.time() if maintenant is None else float(maintenant)
    try:
        dernier = float(json.loads((root / LANCEMENT).read_text(encoding="utf-8"))["ts"])
    except (OSError, ValueError, KeyError, TypeError):
        dernier = None
    if dernier is not None and t - dernier < AGE_MIN_H * 3600:
        return False
    import coffre_a_jour_automatique as A

    if (poussee or A._poussee_en_cours)():
        return False
    vus = list((processus or A._processus_du_systeme)())
    if telechargement_en_cours(vus) or A.certificateur_en_cours(vus) or A.gardien_en_cours(vus):
        return False
    import labo_envoi_github as E

    if E.envoi_en_cours([{"nom": nom, "commande": ligne} for nom, ligne in vus], root):
        return False
    travaux = besoins(root, maintenant=t)
    if not travaux:
        return False
    if memoire_disponible_o is None:
        import psutil

        memoire_disponible_o = int(psutil.virtual_memory().available)
    if memoire_disponible_o < SEUIL_MEMOIRE_O:
        return False
    cle = CLE if cle is None else Path(cle)
    if not cle.is_file():                          # seule question posée au fichier : existe-t-il ?
        return _refuser(root, t, "CLE_ABSENTE", "CryptoHFTData complet NON lancé : le fichier de clé du compte gratuit "
                        "est absent (.alina_secrets). Rien n'est perdu : il repartira dès qu'il sera revenu.")
    libre_go = float((espace_libre or (lambda r: shutil.disk_usage(r).free))(root)) / 1e9
    if libre_go < RESERVE_GO:
        return _refuser(root, t, "PLACE_INSUFFISANTE", f"CryptoHFTData complet NON lancé : {libre_go:.0f} Go libres, il "
                        f"en faut {RESERVE_GO:.0f}. Rien n'est perdu : il repartira dès que la place sera revenue.",
                        libre_go=round(libre_go, 1), minimum_go=RESERVE_GO)
    _ecrire(root / TRAVAIL, {"ts": t, "travaux": travaux})
    (root / JOURNAL).parent.mkdir(parents=True, exist_ok=True)
    drapeaux = 0
    for nom in ("BELOW_NORMAL_PRIORITY_CLASS", "CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
        drapeaux |= int(getattr(subprocess, nom, 0))
    with (root / JOURNAL).open("ab") as sortie:
        (popen or subprocess.Popen)([sys.executable, "-X", "utf8", "-I", str(OUTILS / "cryptohftdata_au_besoin.py"),
                                     "--executer", "--root", str(root)],
                                    stdout=sortie, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    creationflags=drapeaux, cwd=str(root))
    _ecrire(root / LANCEMENT, {"ts": t, "travaux": [w["id"] for w in travaux]})
    (root / REFUS).unlink(missing_ok=True)
    return True


# --------------------------------------------------------------------------- le travail (processus détaché)

def executer(root: Path, *, run: Callable[..., Any] | None = None, cle: Path | None = None,
              maintenant: float | None = None) -> int:
    """Télécharge les travaux enregistrés, puis certifie en EXTERNE ce qui est arrivé (même incomplet, comme le .cmd)."""
    root = Path(root)
    run = run or subprocess.run
    cle = CLE if cle is None else Path(cle)
    travaux = json.loads((root / TRAVAIL).read_text(encoding="utf-8"))["travaux"]
    python = [sys.executable, "-I", "-X", "utf8", "-W", "ignore"]
    rc_telechargement = 0
    for w in travaux:
        print(f"[{_heure()}] CryptoHFTData pour le labo : {', '.join(w['types'])} ({', '.join(w['marches'])}) du "
              f"{w['debut']} au {w['fin']} - {w['pourquoi']}", flush=True)
        rc = run([*python, str(OUTILS / "telecharger_cryptohftdata_max.py"), "--root", str(root), "--debut", w["debut"],
                  "--fin", w["fin"], "--types", *w["types"], "--marches", *w["marches"], "--sans-compression",
                  "--fichier-cle", str(cle), *(["--symboles", *w["symboles"]] if w.get("symboles") else [])],
                 cwd=str(root)).returncode
        rc_telechargement = rc_telechargement or rc
        if rc in (2, 3):                           # source refusee ou disque plein : ne pas insister
            break
    print(f"[{_heure()}] Certification EXTERNE des fichiers reçus (jamais SAFE).", flush=True)
    rc_certification = run([*python, str(OUTILS / "certifier_externe_cryptohftdata.py"), "--root", str(root)],
                           cwd=str(root)).returncode
    telecharges = {w["id"] for w in travaux} if rc_telechargement == 0 and rc_certification == 0 else set()
    publies, gardees, rayees = _types_publies(root), [], []
    for d in _lire_besoins(root):
        if d.get("id") in telecharges:
            d["servie"] = int(d.get("servie", 0)) + 1
        if not _manquants(root, d["marches"], d["types"], d["debut"], d["fin"], publies):
            rayees.append({"id": d["id"], "motif": "PLUS_RIEN_NE_MANQUE"})
        elif d.get("servie", 0) >= PASSAGES_MAX:
            rayees.append({"id": d["id"], "motif": f"SERVIE_{PASSAGES_MAX}_FOIS"})
        else:
            gardees.append(d)
    if rayees or telecharges:
        _ecrire(root / BESOINS, {"demandes": gardees})
    (root / RESULTATS).parent.mkdir(parents=True, exist_ok=True)
    with (root / RESULTATS).open("a", encoding="utf-8", newline="\n") as h:
        h.write(json.dumps({"ts": time.time() if maintenant is None else maintenant, "travaux": travaux,
                            "rc_telechargement": rc_telechargement, "rc_certification": rc_certification,
                            "rayees": rayees}, ensure_ascii=False) + "\n")
    print(f"[{_heure()}] Fin : téléchargement {rc_telechargement}, certification EXTERNE {rc_certification}"
          + (f" ; demande(s) rayée(s) : {len(rayees)}" if rayees else "") + ".", flush=True)
    return rc_telechargement or rc_certification


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--root", type=Path, default=RACINE)
    quoi = p.add_mutually_exclusive_group(required=True)
    quoi.add_argument("--etat", action="store_true", help="ce qui manque et ce qui partirait (aucun réseau)")
    quoi.add_argument("--executer", action="store_true", help="(le pilote) fait le travail écrit dans TRAVAIL")
    quoi.add_argument("--demander", action="store_true", help="écrit un besoin du labo")
    p.add_argument("--types", nargs="+", default=None)
    p.add_argument("--marches", nargs="+", default=None)
    p.add_argument("--debut")
    p.add_argument("--fin")
    p.add_argument("--pourquoi", default="")
    a = p.parse_args(argv)
    if a.executer:
        return executer(a.root)
    if a.demander:
        try:
            d = demander(a.root, types=a.types or [], marches=a.marches, debut=a.debut or "", fin=a.fin or "",
                         pourquoi=a.pourquoi)
        except ValueError as erreur:
            print(f"Demande refusée : {erreur}")
            return 2
        print(f"Besoin noté ({d['id']}) : le labo le servira à son prochain tour.")
        return 0
    travaux = besoins(a.root)
    print(f"Dernier jour publié en entier : {dernier_jour_publie():%d/%m/%Y}.")
    for w in travaux or [{"id": "-", "pourquoi": "rien ne manque"}]:
        detail = (f" : {', '.join(w['types'])} ({', '.join(w['marches'])}) du {w['debut']} au {w['fin']}"
                  if "types" in w else "")
        print(f"  [{w['id']}] {w['pourquoi']}{detail}")
    print(f"Clé du compte gratuit présente : {'oui' if CLE.is_file() else 'NON'} (jamais ouverte ici).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
