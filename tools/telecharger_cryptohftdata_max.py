r"""Telechargement MAXIMAL de CryptoHFTData pour Hyperliquid (30/11/2026 ; reseau reecrit le 1/12). SOURCE EXTERNE,
lecture seule.

Demande de Florent : « le max de donnees, n'oublie aucune donnee que ce site peut fournir », destine ensuite au
certificateur ; puis le 1/12 : « plus rapide et robuste », « ca doit etre parfait ». D'apres leur documentation (lue le
30/11 et le 1/12) : Hyperliquid perpetuels (``hyperliquid_futures`` : carnets L2, transactions, prix de marque, interet
ouvert) et spot (``hyperliquid_spot``), depuis le 29/09/2025 ; le compte gratuit n'a aucune limite de debit. Hyperliquid
n'a ni « ticker » 24 h ni flux public de liquidations : le site ne les publie pas. Les types reellement disponibles sont
relus sur leur liste publique des symboles (gardee 24 h).

POURQUOI LE PREMIER LANCEMENT S'ARRETAIT (30/11, 22 h 20) : l'API repond 302 vers un lien signe du stockage (Cloudflare
R2). urllib recopiait l'en-tete Authorization (le jeton) en suivant la redirection, et R2 refuse une requete authentifiee
deux fois (HTTP 400). Avec la cle, CHAQUE fichier present echouait ; seuls les absents (404) repondaient. Verifie le 1/12
sans la cle : le lien signe lu sans en-tete -> 200 ; le meme avec un en-tete Authorization -> 400.

RESEAU
  * la redirection est suivie a la main et le stockage est lu SANS jeton ; connexions gardees ouvertes (une session par
    fil d'execution, un seul groupe de fils pour toute une etape) ;
  * l'API met ~0,9 s a preparer chaque lien (mesure du 1/12) : la vitesse vient du nombre de requetes en parallele,
    regle tout seul par le ``Regulateur`` : depart a 16, montee tant que le site suit (jusqu'a ``--parallele``),
    division par 2 et pause commune a la moindre saturation (429, 5xx, delai, coupure), en-tetes RateLimit et
    Retry-After respectes, ralentissement si le site devient lent ;
  * chaque erreur est notee dans ``brut/ERREURS_RESEAU.ndjson`` ; seul un vrai refus de l'API (401 apres renouvellement
    du jeton, 403, 418) arrete tout, le reste est reessaye.

REGLES
  * fichiers gardes OCTET POUR OCTET (aucune conversion), un ZIP par (marche, type, jour) : ``brut/<marche>/<type>/<jour>.zip``,
    avec dedans ``MANIFESTE.json`` (chaque fichier : symbole, heure, taille, SHA-256 ; heures absentes ; erreurs) ;
  * ordre : du plus utile au plus lourd (prix de marque, interet ouvert, transactions, carnets ; spot ensuite), et des
    jours les plus RECENTS aux plus anciens : un arret laisse le plus utile ;
  * periode de cotation de chaque symbole trouvee par dichotomie (sondes sur 4 heures du jour), sur le premier type
    qui le publie, et enregistree SEULEMENT si sa recherche n'a eu aucune erreur ;
  * reprise : un jour deja ecrit n'est jamais retelecharge ; un jour ecrit AVEC des heures en erreur est repare au
    lancement suivant (fichiers recopies du zip existant, seules les heures manquantes sont redemandees) ; ecriture
    atomique (fichier temporaire puis renommage) ;
  * 16/12/2026 : une periode de cotation est PROLONGEE jusqu'au dernier jour demande quand le symbole cotait encore au
    dernier jour verifie (``brut/FENETRES_VERIFIEES.json``). Avant, elle restait arretee au jour ou elle avait ete
    trouvee (29/11 pour 691 symboles sur 839) : aucun jour plus recent n'entrait plus jamais au plan, sans un mot. La
    periode d'un symbole neuf est cherchee sur TOUTE l'archive, quels que soient les jours demandes ;
  * 16/12/2026 : ``--types`` / ``--marches`` : le labo ne demande que ce dont il a besoin
    (``cryptohftdata_au_besoin.py``) ; sans eux, tout, comme avant (le .cmd ne change pas) ;
  * 16/12/2026 (Florent : « Il faut trouver un moyen aussi de récupérer les ticks ») : les ticks de nos AUTRES places
    (Binance, Bybit, Bitget ; collecte arrêtée le 13/12) avec ``--marches <place> --types ... --symboles ...`` : seulement
    les symboles que suivaient nos collecteurs, jamais toute une place, jamais mêlée à Hyperliquid dans un lancement ; la
    liste publique d'Hyperliquid (``CATALOGUE_SYMBOLES.json``) n'est ni lue ni touchée. Sans ``--marches``, rien ne change ;
  * garde disque : arret propre si l'espace libre passe sous ``--reserve-go`` (120 Go par defaut) ;
  * la cle est lue dans le fichier de Florent (jamais affichee, jamais ecrite) ;
  * SOURCE EXTERNE : validation separee, jamais SAFE automatiquement, jamais comptee comme un historique recu par Alina.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from concurrent.futures import Executor, ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import collecter_cryptohftdata as C  # noqa: E402
from collecter_binance_funding import Refus  # noqa: E402
from cryptohftdata_affichage import Progression, barre, duree_lisible, nombre  # noqa: E402,F401 -- reexportes
from cryptohftdata_compacteur import (  # noqa: E402,F401
    autre_telechargement_en_cours,
    chemin_compacte,
    compacteur_en_cours,
)
from cryptohftdata_reseau import (  # noqa: E402,F401 -- reexportes : tests, certificateur
    PARALLELE_DEPART,
    PARALLELE_MAX,
    REFUS_DEFINITIFS,
    SATURATION,
    ClientCHD,
    ErreurFichier,
    Regulateur,
    _code_http,
    _entier,
    _est_un_delai,
    _secondes,
    lecteur_robuste,
)

SYMBOLES_URL = "https://api.cryptohftdata.com/v1/symbols"
DEBUT_ARCHIVE = dt.date(2025, 9, 29)
BRUT = C.DOSSIER / "brut"
#: ordre de priorite ; tout autre type decouvert sur leur liste passe a la fin
HYPERLIQUID = ("hyperliquid_futures", "hyperliquid_spot")
#: 16/12/2026 : nos autres places, chez CryptoHFTData (liste publique lue le 16/12 : les six types pour chacune)
PLACES = {"binance_futures": "Binance", "bybit": "Bybit", "bitget_futures": "Bitget"}
SYMBOLE_SUR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}")      # il entre dans l'adresse et le nom du fichier
PRIORITE = {
    "hyperliquid_futures": ("mark_price", "open_interest", "trades", "orderbook"),
    "hyperliquid_spot": ("mark_price", "open_interest", "trades", "orderbook"),
    **{m: ("mark_price", "open_interest", "liquidations", "ticker", "trades", "orderbook") for m in PLACES},
}
TYPES_CONNUS = ("orderbook", "trades", "ticker", "mark_price", "open_interest", "liquidations")
SONDES_HEURES = (0, 6, 12, 18)
NOMS_TYPES = {"mark_price": "prix de marque", "open_interest": "interet ouvert", "trades": "transactions",
              "orderbook": "carnets d'ordres", "ticker": "ticker", "liquidations": "liquidations"}
NOMS_MARCHES = {"hyperliquid_futures": "perpetuels", "hyperliquid_spot": "comptant", **PLACES}


# --------------------------------------------------------------------------- liste des symboles

def lire_json(url: str, *, essais: int = 2, timeout_s: float = 20.0) -> dict | None:
    for i in range(essais):
        req = urllib.request.Request(url, headers={"User-Agent": "recherche-lecture-seule", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404):
                return None
            if i == essais - 1:
                raise Refus(f"HTTP {exc.code} sur la liste des symboles") from exc
        except (OSError, ValueError):
            if i == essais - 1:
                return None
        time.sleep(2.0 * (i + 1))
    return None


def catalogue(lire: Callable[[str], dict | None] = lire_json) -> dict[str, dict[str, list[str]]]:
    """{marche: {type: [symboles]}} d'apres leur liste publique (types sans symbole omis). Les 12 lectures partent en
    meme temps (1/12 : les types qui n'existent pas font attendre le site ~40 s chacun ; en serie, 2 a 3 minutes)."""
    demandes = [(m, t) for m in HYPERLIQUID for t in TYPES_CONNUS]     # 16/12 : jamais les places (des milliers)
    sortie: dict[str, dict[str, list[str]]] = {m: {} for m in HYPERLIQUID}
    with ThreadPoolExecutor(max_workers=len(demandes)) as pool:
        futurs = {pool.submit(lire, SYMBOLES_URL + "?" + urllib.parse.urlencode({"exchange": m, "data_type": t})): (m, t)
                  for m, t in demandes}
        for f in as_completed(futurs):
            m, t = futurs[f]
            j = f.result()
            if j and j.get("symbols"):
                sortie[m][t] = sorted(str(s) for s in j["symbols"])
                print(f"   lu : {m:20s} {t:14s} {len(sortie[m][t]):4d} symboles", flush=True)
            else:
                print(f"   lu : {m:20s} {t:14s} non publie (Hyperliquid n'a pas ce flux)", flush=True)
    return {m: {t: sortie[m][t] for t in TYPES_CONNUS if t in sortie[m]} for m in sortie}


def catalogue_recent(chemin: Path, *, maintenant: float | None = None, max_age_s: float = 24 * 3600) -> tuple[dict, float] | None:
    """(catalogue, age en s) si la liste enregistree a moins de ``max_age_s`` ; sinon None (il faut la relire).
    1/12 : une relance ne refait plus les 12 lectures."""
    try:
        enr = json.loads(chemin.read_text(encoding="utf-8"))
        age = (time.time() if maintenant is None else maintenant) - float(enr.get("lu_a") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    marches = enr.get("marches") if isinstance(enr, dict) else None
    return (marches, age) if marches and 0 <= age < max_age_s else None


def ordre_des_types(marche: str, types: list[str]) -> list[str]:
    connus = [t for t in PRIORITE.get(marche, ()) if t in types]
    return connus + sorted(t for t in types if t not in connus)


def cle_fichier(marche: str, jour: str, heure: int, symbole: str, type_: str) -> str:
    return f"{marche}/{jour}/{heure:02d}/{symbole}_{type_}.parquet"


def nom_membre(heure: int, symbole: str, type_: str) -> str:
    """Nom dans le ZIP : le symbole peut contenir « : » (marches HIP-3) ; on le remplace, le vrai nom est au manifeste."""
    return f"{heure:02d}/{symbole.replace(':', '__').replace('/', '_')}_{type_}.parquet"


# --------------------------------------------------------------------------- etape 2 : periodes de cotation

def jour_a_des_donnees(lire: Callable[[str], bytes | None], marche: str, type_: str, symbole: str, jour: dt.date) -> bool:
    for h in SONDES_HEURES:
        try:
            if lire(cle_fichier(marche, jour.isoformat(), h, symbole, type_)):
                return True
        except ErreurFichier:
            continue                              # sonde illisible apres plusieurs essais : on regarde l'heure suivante
    return False


def fenetre_de_cotation(lire, marche: str, type_: str, symbole: str, debut: dt.date, fin: dt.date) -> tuple[str, str] | None:
    """Premier et dernier jour avec des donnees (dichotomie). None si rien entre ``debut`` et ``fin``."""
    existe = lambda d: jour_a_des_donnees(lire, marche, type_, symbole, d)  # noqa: E731
    if existe(fin):
        dernier = fin
    else:
        bas, haut = debut, fin                      # dernier jour avec des donnees : recherche depuis la fin
        if not existe(bas):
            # ni au debut ni a la fin : on cherche un jour avec des donnees par pas de 30 jours
            d, trouve = bas, None
            while d <= haut:
                if existe(d):
                    trouve = d
                    break
                d += dt.timedelta(days=30)
            if trouve is None:
                return None
            bas = trouve
        while (haut - bas).days > 1:
            milieu = bas + dt.timedelta(days=(haut - bas).days // 2)
            bas, haut = (milieu, haut) if existe(milieu) else (bas, milieu)
        dernier = bas
    bas, haut = debut, dernier                      # premier jour avec des donnees
    if existe(bas):
        return debut.isoformat(), dernier.isoformat()
    while (haut - bas).days > 1:
        milieu = bas + dt.timedelta(days=(haut - bas).days // 2)
        bas, haut = (bas, milieu) if existe(milieu) else (milieu, haut)
    return haut.isoformat(), dernier.isoformat()


def situer(lire, marche: str, type_: str, symbole: str, debut: dt.date, fin: dt.date) -> tuple[tuple[str, str] | None, int]:
    """(periode de cotation, nombre de sondes en erreur). Avec la moindre erreur, la periode n'est PAS fiable (une sonde
    illisible ressemble a un jour sans donnees) : l'appelant ne l'enregistre pas, elle sera recherchee au lancement
    suivant."""
    erreurs = 0

    def lire_et_compter(cle: str):
        nonlocal erreurs
        try:
            return lire(cle)
        except ErreurFichier:
            erreurs += 1
            raise

    return fenetre_de_cotation(lire_et_compter, marche, type_, symbole, debut, fin), erreurs


def situer_sur_l_archive(lire, marche: str, type_: str, symbole: str, debut: dt.date,
                         fin: dt.date) -> tuple[tuple[str, str] | None, int]:
    """16/12/2026 : la periode sur les jours demandes, prolongee vers le passe jusqu'au debut de l'archive si le symbole
    cotait deja au premier jour demande. La periode gardee ne depend donc pas des jours demandes (sinon les jours plus
    anciens d'un symbole trouve pendant une demande bornee du labo ne seraient jamais pris)."""
    fen, erreurs = situer(lire, marche, type_, symbole, debut, fin)
    if fen and not erreurs and fen[0] == debut.isoformat() and debut > DEBUT_ARCHIVE:
        avant, erreurs = situer(lire, marche, type_, symbole, DEBUT_ARCHIVE, debut)
        if avant:
            fen = (avant[0], fen[1])
    return fen, erreurs


def a_situer(cat: dict, fenetres: dict) -> list[tuple[str, str, str]]:
    """(marche, type sonde, symbole) restant a situer. Chaque symbole est sonde sur le PREMIER type qui le publie
    (1/12 : la 1re version sondait tout le marche sur un seul type ; un symbole absent de ce type n'aurait jamais ete
    telecharge)."""
    sortie = []
    for marche, types in cat.items():
        ordre = ordre_des_types(marche, list(types))
        for s in (sorted(set().union(*types.values())) if types else ()):
            if f"{marche}|{s}" not in fenetres:
                sortie.append((marche, next(t for t in ordre if s in types[t]), s))
    return sortie


#: 16/12/2026 : cle des periodes trouvees avant le correctif (FENETRES.json sans date de verification) : leur dernier jour
#: le plus recent, c'est-a-dire le ``fin`` du lancement qui les a trouvees.
VERIFIEES_AVANT = "*"


def filtrer(cat: dict, *, types: list[str] | None = None, marches: list[str] | None = None) -> dict:
    """16/12/2026 : le catalogue reduit aux types et marches demandes (``None`` : tout)."""
    return {m: {t: s for t, s in ts.items() if types is None or t in types}
            for m, ts in cat.items() if marches is None or m in marches}


def fenetres_a_prolonger(cat: dict, fenetres: dict, verifiees: dict, fin: dt.date) -> list[tuple[str, str, str, dt.date]]:
    """16/12/2026 : (marche, type sonde, symbole, depuis) des periodes a prolonger jusqu'a ``fin`` : le symbole cotait
    encore au dernier jour VERIFIE de sa periode (ou n'avait encore aucune donnee : cotation plus recente). Un symbole
    dont la cotation s'est arretee avant ce jour n'est jamais re-sonde."""
    sortie = []
    for marche, types in cat.items():
        ordre = ordre_des_types(marche, list(types))
        for s in (sorted(set().union(*types.values())) if types else ()):
            cle = f"{marche}|{s}"
            if cle not in fenetres:
                continue                                    # jamais situe : c'est l'etape 2 qui s'en charge
            verifie, fen = verifiees.get(cle, verifiees.get(VERIFIEES_AVANT)), fenetres[cle]
            if not verifie or verifie >= fin.isoformat() or (fen and fen[1] != verifie):
                continue
            sortie.append((marche, next(t for t in ordre if s in types[t]), s, dt.date.fromisoformat(fen[1] if fen else verifie)))
    return sortie


# --------------------------------------------------------------------------- etape 3 : les jours

def ecrire_jour(dossier: Path, marche: str, type_: str, jour: str, symboles: list[str], lire, *, en_parallele: int = 8,
                garde_disque: Callable[[], None] = lambda: None, suivi: Progression | None = None,
                pool: Executor | None = None) -> dict:
    """Telecharge les 24 heures de chaque symbole et ecrit UN zip (atomique).

    Reparation (1/12) : si le zip existe deja (jour ecrit avec des heures en erreur), ses fichiers (empreinte verifiee) et
    ses heures absentes sont repris tels quels ; seules les autres heures sont redemandees."""
    cible = dossier / marche / type_ / f"{jour}.zip"
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_name(f"{jour}.{os.getpid()}.tmp.zip")
    manifeste = {"source": C.BASE, "origine": "SOURCE EXTERNE CryptoHFTData", "marche": marche, "type": type_, "jour": jour,
                 "fichiers": [], "absents": [], "erreurs": [], "debut": time.time()}
    detail = f"{NOMS_TYPES.get(type_, type_)} {jour[8:10]}/{jour[5:7]}/{jour[:4]}"

    def une(symbole: str, heure: int):
        cle = cle_fichier(marche, jour, heure, symbole, type_)
        derniere = ""
        for essai in range(4):
            try:
                return symbole, heure, cle, lire(cle), None
            except Refus:
                raise
            except ErreurFichier as exc:          # deja reessaye par le lecteur robuste : consigne tout de suite
                return symbole, heure, cle, None, f"ErreurFichier: {str(exc)[:200]}"
            except Exception as exc:  # noqa: BLE001 -- lecteur simple : on reessaie, puis on consigne
                derniere = f"{type(exc).__name__}: {str(exc)[:120]}"
                time.sleep(2.0 * (essai + 1))
        return symbole, heure, cle, None, derniere

    octets_total = 0
    try:
        with contextlib.ExitStack() as pile:
            ancien, m0 = None, {}
            if cible.is_file():
                try:
                    ancien = pile.enter_context(zipfile.ZipFile(cible))
                    m0 = json.loads(ancien.read("MANIFESTE.json"))
                except (OSError, KeyError, ValueError, zipfile.BadZipFile):
                    ancien, m0 = None, {}
            z = pile.enter_context(zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED, allowZip64=True))
            faits: set[tuple[str, int]] = set()
            if ancien is not None:
                repris = 0
                for f in m0.get("fichiers", []):
                    try:
                        o = ancien.read(f["membre"])
                    except (KeyError, OSError, zipfile.BadZipFile):
                        continue
                    if hashlib.sha256(o).hexdigest() != f.get("sha256"):
                        continue
                    z.writestr(f["membre"], o)
                    manifeste["fichiers"].append(f)
                    faits.add((f["symbole"], int(f["heure"])))
                    octets_total += len(o)
                    repris += 1
                    if suivi is not None:
                        suivi.avancer(1, octets=len(o), detail=detail)
                for a in m0.get("absents", []):
                    k = (a["symbole"], int(a["heure"]))
                    if k not in faits:
                        manifeste["absents"].append({"symbole": k[0], "heure": k[1]})
                        faits.add(k)
                        if suivi is not None:
                            suivi.avancer(1, absent=True, detail=detail)
                manifeste["repare_le"], manifeste["repris_du_zip_precedent"] = time.time(), repris
            restants = [(s, h) for s in symboles for h in range(24) if (s, h) not in faits]
            executeur = pool if pool is not None else pile.enter_context(
                ThreadPoolExecutor(max_workers=max(1, min(en_parallele, len(restants) or 1))))
            taches = [executeur.submit(une, s, h) for s, h in restants]
            try:
                for n, f in enumerate(as_completed(taches), start=1):
                    symbole, heure, cle, octets, erreur = f.result()
                    if suivi is not None:
                        suivi.avancer(1, octets=len(octets) if octets else 0, absent=(octets is None and not erreur),
                                      erreur=bool(erreur), detail=detail)
                    if erreur:
                        manifeste["erreurs"].append({"symbole": symbole, "heure": heure, "cle": cle, "erreur": erreur})
                    elif octets is None:
                        manifeste["absents"].append({"symbole": symbole, "heure": heure})
                    else:
                        membre = nom_membre(heure, symbole, type_)
                        z.writestr(membre, octets)
                        manifeste["fichiers"].append({"membre": membre, "symbole": symbole, "heure": heure, "cle": cle,
                                                      "octets": len(octets), "sha256": hashlib.sha256(octets).hexdigest(),
                                                      "format": "parquet" if octets[:4] == b"PAR1" else (
                                                          "zstd" if octets[:4] == b"\x28\xb5\x2f\xfd" else "inconnu")})
                        octets_total += len(octets)
                    if n % 1000 == 0:
                        garde_disque()
            except BaseException:
                for t in taches:
                    t.cancel()
                raise
            manifeste["fin"] = time.time()
            manifeste["fichiers"].sort(key=lambda x: (x["symbole"], x["heure"]))
            manifeste["absents"].sort(key=lambda x: (x["symbole"], x["heure"]))
            z.writestr("MANIFESTE.json", json.dumps(manifeste, ensure_ascii=False, indent=1))
        os.replace(tmp, cible)                    # apres fermeture des deux zips (Windows refuse de remplacer un ouvert)
    finally:
        if tmp.exists():
            tmp.unlink()
    h = hashlib.sha256(cible.read_bytes()).hexdigest()
    return {"marche": marche, "type": type_, "jour": jour, "fichiers": len(manifeste["fichiers"]),
            "absents": len(manifeste["absents"]), "erreurs": len(manifeste["erreurs"]), "octets": octets_total,
            "zip": cible.relative_to(dossier).as_posix(), "zip_sha256": h, "a": time.time()}


class DisquePlein(RuntimeError):
    pass


def garde(dossier: Path, reserve_go: float) -> Callable[[], None]:
    def verifier() -> None:
        libre = shutil.disk_usage(dossier).free / 1e9
        if libre < reserve_go:
            raise DisquePlein(f"{libre:.0f} Go libres < reserve de {reserve_go:.0f} Go : arret propre (rien de perdu)")
    return verifier


def jours_incomplets(journal: Path) -> set[str]:
    """Zips dont la DERNIERE ecriture a eu des heures en erreur (d'apres ``JOURNAL.ndjson``) : a reparer."""
    dernier: dict[str, int] = {}
    try:
        lignes = journal.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    for ligne in lignes:
        try:
            d = json.loads(ligne)
            dernier[str(d["zip"])] = int(d.get("erreurs") or 0)
        except (ValueError, KeyError, TypeError):
            continue
    return {z for z, e in dernier.items() if e}


def plan_des_jours(cat: dict, fenetres: dict, debut: dt.date, fin: dt.date, dossier: Path,
                   incomplets: set[str] | None = None) -> list[tuple[str, str, str, list[str]]]:
    """(marche, type, jour, symboles actifs) restant a telecharger, dans l'ordre : type le plus utile d'abord, jours
    du plus recent au plus ancien. Les jours deja ecrits sont exclus, sauf ceux a reparer (``incomplets``)."""
    jours = (fin - debut).days + 1
    incomplets = incomplets or set()
    plan = []
    racine = dossier.parents[len(BRUT.parts) - 1] if tuple(dossier.parts[-len(BRUT.parts):]) == BRUT.parts and len(dossier.parents) >= len(BRUT.parts) else None
    for marche, types in cat.items():
        for type_ in ordre_des_types(marche, list(types)):
            # 17/12 : un jour compacte envoye au depot prive puis retire du PC reste fait (il revient par
            # coffre_en_ligne.ramener) ; sans cela, toute periode demandee le retelechargeait.
            en_ligne: set[str] = set()
            if racine is not None:
                import presence_en_ligne as PEL

                en_ligne = PEL.noms_en_ligne(racine, chemin_compacte(racine, marche, type_, "x").parent, ".parquet")
            for k in range(jours):
                jour = (fin - dt.timedelta(days=k)).isoformat()
                rel = f"{marche}/{type_}/{jour}.zip"
                if (dossier / rel).is_file() and rel not in incomplets:
                    continue
                # 1/12 : un jour compacte (verifie, ZIP brut retire, range dans le coffre) est fait : jamais retelecharge
                if racine is not None and (jour in en_ligne or chemin_compacte(racine, marche, type_, jour).is_file()):
                    continue
                actifs = [s for s in types[type_] if fenetres.get(f"{marche}|{s}")
                          and fenetres[f"{marche}|{s}"][0] <= jour <= fenetres[f"{marche}|{s}"][1]]
                if actifs:
                    plan.append((marche, type_, jour, actifs))
    return plan


def ordonner_plan(plan: list, moyennes: dict | None = None) -> list:
    """Ordre final : par TYPE d'abord (prix de marque, interet ouvert, transactions, carnets, puis le reste), les deux
    marches ensemble ; a type egal, le groupe le plus LEGER d'abord ; jours recents d'abord dans chaque groupe.

    1/12 : avant, tout le perpetuel passait avant le comptant. Le disque (~420 Go utilisables pour ~690 Go estimes) se
    serait rempli pendant les carnets du perpetuel, et AUCUNE donnee du comptant n'aurait ete prise."""
    rang = {t: i for i, t in enumerate(("mark_price", "open_interest", "trades", "orderbook"))}
    volumes: collections.Counter = collections.Counter()
    for marche, type_, _jour, actifs in plan:
        volumes[(marche, type_)] += len(actifs) * 24 * ((moyennes or {}).get((marche, type_)) or 0)
    ordre_marches = {m: i for i, m in enumerate(dict.fromkeys(x[0] for x in plan))}
    return sorted(plan, key=lambda x: (rang.get(x[1], len(rang)), volumes[(x[0], x[1])], ordre_marches[x[0]]))


def nettoyer_temporaires(dossier: Path) -> int:
    """Zips temporaires laisses par une fenetre fermee en pleine ecriture (``<jour>.<pid>.tmp.zip``) : incomplets et
    illisibles, retires si leur processus n'existe plus (jamais ceux d'un telechargement encore en cours)."""
    try:
        import psutil
    except ImportError:
        return 0
    retires = 0
    for f in dossier.rglob("*.tmp.zip"):
        morceaux = f.name.split(".")
        if len(morceaux) >= 4 and morceaux[-3].isdigit() and not psutil.pid_exists(int(morceaux[-3])):
            with contextlib.suppress(OSError):
                f.unlink()
                retires += 1
    return retires


def mesurer_tailles(taille: Callable[[str], int | None], plan: list, *, par_groupe: int = 12,
                    en_parallele: int = 16) -> dict[tuple[str, str], float | None]:
    """Taille moyenne d'un fichier horaire (heures absentes comptees a 0) par (marche, type) : ``par_groupe`` fichiers
    du jour le plus recent a faire, symboles repartis sur toute la liste, heures variees ; 1 octet lu par fichier."""
    echantillons: list[tuple[tuple[str, str], str]] = []
    groupes: list[tuple[str, str]] = []
    for marche, type_, jour, actifs in plan:
        if (marche, type_) in groupes:
            continue
        groupes.append((marche, type_))
        for i, s in enumerate(actifs[::max(1, len(actifs) // par_groupe)][:par_groupe]):
            echantillons.append(((marche, type_), cle_fichier(marche, jour, (3 + 7 * i) % 24, s, type_)))

    def sure(cle: str) -> int | None:
        try:
            return taille(cle) or 0
        except ErreurFichier:
            return None

    mesures: dict[tuple[str, str], list[int]] = collections.defaultdict(list)
    with ThreadPoolExecutor(max_workers=max(1, en_parallele)) as pool:
        for (groupe, _), t in zip(echantillons, pool.map(sure, [c for _, c in echantillons]), strict=True):
            if t is not None:
                mesures[groupe].append(t)
    return {g: (sum(mesures[g]) / len(mesures[g]) if mesures.get(g) else None) for g in groupes}


# --------------------------------------------------------------------------- programme

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--fichier-cle", default=None)
    ap.add_argument("--debut", default=DEBUT_ARCHIVE.isoformat())
    ap.add_argument("--fin", default=None, help="dernier jour (defaut : hier, UTC)")
    ap.add_argument("--reserve-go", type=float, default=120.0)
    ap.add_argument("--parallele", type=int, default=PARALLELE_MAX, help="nombre MAXIMAL de requetes en parallele")
    ap.add_argument("--plan", action="store_true", help="affiche le plan (liste publique des symboles seulement), ne telecharge rien")
    ap.add_argument("--hors-ligne", action="store_true", help="avec --plan : relit le catalogue deja enregistre, aucun reseau")
    ap.add_argument("--sans-compression", action="store_true",
                    help="ne lance pas la compression sans perte en parallele (tests)")
    ap.add_argument("--relire-liste", action="store_true",
                    help="relit la liste publique des symboles meme si celle enregistree a moins de 24 h")
    ap.add_argument("--types", nargs="+", choices=TYPES_CONNUS, default=None,
                    help="seulement ces types (16/12 : le labo demande ce dont il a besoin ; defaut : tous)")
    ap.add_argument("--marches", nargs="+", choices=tuple(NOMS_MARCHES), default=None,
                    help="seulement ces marches (defaut : Hyperliquid, tous ses marches)")
    ap.add_argument("--symboles", nargs="+", default=None,
                    help="16/12 : pour une place (Binance, Bybit, Bitget) : les symboles voulus, obligatoires")
    a = ap.parse_args(argv)
    places = [m for m in (a.marches or ()) if m in PLACES]
    if places and (len(places) != len(a.marches) or not a.types or not a.symboles
                   or not all(SYMBOLE_SUR.fullmatch(s) for s in a.symboles)):
        print("Places (Binance, Bybit, Bitget) : --types et --symboles obligatoires, symboles simples, sans marche "
              "Hyperliquid dans le meme lancement (jamais toute une place d'office). Rien n'est demande.", flush=True)
        return 2
    root = Path(a.root)
    dossier = root / BRUT
    dossier.mkdir(parents=True, exist_ok=True)
    etat = dossier / "ETAT_TELECHARGEMENT.json"
    debut = dt.date.fromisoformat(a.debut)
    fin = dt.date.fromisoformat(a.fin) if a.fin else (dt.datetime.now(dt.UTC).date() - dt.timedelta(days=1))
    print("=" * 78, flush=True)
    vers = (", ".join(PLACES[m] for m in places) + " (les ticks de nos places)") if places else "Hyperliquid"
    print(f" CryptoHFTData -> {vers} : tout l'historique publie, du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}", flush=True)
    print(" 3 etapes : (1) liste des symboles  (2) periode de cotation de chaque symbole  (3) telechargement", flush=True)
    print(" Tu peux fermer la fenetre a tout moment : au prochain lancement, tout reprend ou ca s'etait arrete.", flush=True)
    print("=" * 78, flush=True)
    cat_p = dossier / "CATALOGUE_SYMBOLES.json"
    if places:
        cat = {m: {t: sorted(set(a.symboles)) for t in a.types} for m in places}
        print(f"ETAPE 1/3 - liste des symboles : les {len(set(a.symboles))} que suivaient nos collecteurs (la liste "
              "publique d'Hyperliquid n'est pas lue).", flush=True)
    elif a.hors_ligne:
        if not cat_p.is_file():
            print("catalogue absent : lancer une fois sans --hors-ligne", flush=True)
            return 0
        cat = json.loads(cat_p.read_text(encoding="utf-8"))["marches"]
        print("ETAPE 1/3 - liste des symboles : relue depuis le catalogue enregistre (hors ligne).", flush=True)
    else:
        recent = catalogue_recent(cat_p) if not a.relire_liste else None
        if recent is not None:
            cat, age = recent
            print(f"ETAPE 1/3 - liste des symboles : celle lue il y a {duree_lisible(age)} (moins de 24 h) est reprise.",
                  flush=True)
        else:
            print("ETAPE 1/3 - liste des symboles : 12 lectures en meme temps (~40 s ; le site fait attendre sur les "
                  "types absents)...", flush=True)
            cat = catalogue()
            cat_p.write_bytes(json.dumps({"lu_a": time.time(), "marches": cat}, ensure_ascii=False, indent=1).encode("utf-8"))
    cat_plan = filtrer(cat, types=a.types, marches=a.marches)
    if a.types or a.marches:
        print(f"   demande du labo : types {', '.join(a.types or ['tous'])} ; marches {', '.join(a.marches or ['tous'])}.",
              flush=True)
    for marche, types in cat_plan.items():
        for type_ in ordre_des_types(marche, list(types)):
            print(f"   {marche:20s} {type_:14s} {len(types[type_]):4d} symboles", flush=True)
    if a.plan:
        print("PLAN SEULEMENT : rien n'a ete telecharge.", flush=True)
        return 0
    if not a.fichier_cle or not Path(a.fichier_cle).is_file():
        print(f"fichier de cle introuvable : {a.fichier_cle}", flush=True)
        return 2
    acces = C.Acces(Path(a.fichier_cle))
    try:
        acces.entetes()
    except Refus as exc:
        print(f"le service refuse la cle ({exc}) : genere une nouvelle cle et remplace le contenu du fichier", flush=True)
        return 2
    maximum = max(1, a.parallele)
    regulateur = Regulateur(depart=min(PARALLELE_DEPART, maximum), maximum=maximum)
    client = ClientCHD(acces, regulateur=regulateur, journal=dossier / "ERREURS_RESEAU.ndjson")
    print(f"   cle acceptee (compte gratuit, sans limite). Parallelisme regle seul : {regulateur.limite} au depart, "
          f"jusqu'a {maximum}.", flush=True)
    verifier = garde(dossier, a.reserve_go)
    fen_p = dossier / "FENETRES.json"
    fenetres = json.loads(fen_p.read_text(encoding="utf-8")) if fen_p.is_file() else {}
    verif_p = dossier / "FENETRES_VERIFIEES.json"
    verifiees = json.loads(verif_p.read_text(encoding="utf-8")) if verif_p.is_file() else {}
    if VERIFIEES_AVANT not in verifiees and any(fenetres.values()):
        verifiees[VERIFIEES_AVANT] = max(v[1] for v in fenetres.values() if v)
    journal = dossier / "JOURNAL.ndjson"

    def enregistrer_fenetres() -> None:
        for chemin, contenu in ((fen_p, fenetres), (verif_p, verifiees)):
            tmp = chemin.with_suffix(".tmp")
            tmp.write_bytes(json.dumps(contenu, ensure_ascii=False, indent=1).encode("utf-8"))
            os.replace(tmp, chemin)

    def sonder(travaux: list[tuple[str, str, str, dt.date]], garder: Callable[[str, object], None],
               chercher: Callable = situer) -> int:
        """Cherche la periode de chaque (marche, type sonde, symbole, depuis) jusqu'a ``fin`` ; ``garder`` recoit chaque
        periode trouvee SANS erreur (la verification est alors notee a ``fin``). Rend le nombre de symboles a refaire."""
        erreurs = 0
        suivi = Progression("ETAPE 2/3", len(travaux), "symboles", etat=etat, disque=dossier,
                            regulateur=regulateur).demarrer()
        pool = ThreadPoolExecutor(max_workers=maximum, thread_name_prefix="situer")
        futurs = {pool.submit(chercher, client.lire, m, sonde, s, depuis, fin): (m, s) for m, sonde, s, depuis in travaux}
        try:
            for n, f in enumerate(as_completed(futurs), start=1):
                m, s = futurs[f]
                fen, nb_erreurs = f.result()
                if nb_erreurs:
                    erreurs += 1
                else:
                    garder(f"{m}|{s}", fen)
                    verifiees[f"{m}|{s}"] = fin.isoformat()
                suivi.avancer(1, erreur=bool(nb_erreurs), detail=f"{NOMS_MARCHES.get(m, m)} {s}")
                if n % 20 == 0:
                    enregistrer_fenetres()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
            enregistrer_fenetres()
        suivi.terminer()
        return erreurs

    def prolonger_periode(cle: str, fen: object) -> None:
        if fen:
            ancien = fenetres.get(cle)
            fenetres[cle] = [ancien[0] if ancien else fen[0], fen[1]]

    a_refaire = incomplets_apres = 0
    try:
        verifier()
        restant = a_situer(cat, fenetres)
        print(f"ETAPE 2/3 - periode de cotation : {len(fenetres)} symbole(s) deja situe(s), {len(restant)} a situer.",
              flush=True)
        if restant:
            print("   (quelques sondes par symbole : on ne demandera rien les jours ou il n'existait pas)", flush=True)
            a_refaire += sonder([(m, sonde, s, debut) for m, sonde, s in restant], fenetres.__setitem__,
                                situer_sur_l_archive)
            avec = sum(1 for v in fenetres.values() if v)
            print(f"   {len(fenetres)} symboles situes : {avec} avec des donnees, {len(fenetres) - avec} sans aucune donnee "
                  "sur la periode" + (f" ; {a_refaire} a refaire au prochain lancement (erreurs reseau)" if a_refaire else "")
                  + ".", flush=True)
        prolonger = fenetres_a_prolonger(cat_plan, fenetres, verifiees, fin)
        if prolonger:
            print(f"   {len(prolonger)} symbole(s) encore cote(s) au dernier jour verifie : periode prolongee jusqu'au "
                  f"{fin:%d/%m/%Y} (une ou deux sondes chacun).", flush=True)
            a_refaire += sonder(prolonger, prolonger_periode)
        nettoyer_temporaires(dossier)
        incomplets = jours_incomplets(journal)
        plan = plan_des_jours(cat_plan, fenetres, debut, fin, dossier, incomplets)
        total_fichiers = sum(len(actifs) * 24 for *_, actifs in plan)
        print(f"ETAPE 3/3 - telechargement : {nombre(total_fichiers)} fichiers horaires a demander ({len(plan)} jours x type"
              + (f", dont {len(incomplets)} jours a reparer" if incomplets else "") + ").", flush=True)
        if plan:
            print("   estimation du volume (12 fichiers mesures par type, 1 octet lu chacun)...", flush=True)
            moyennes = mesurer_tailles(client.taille, plan, en_parallele=regulateur.limite)
            plan = ordonner_plan(plan, moyennes)
            volume = 0.0
            par_groupe: dict[tuple[str, str], list[int]] = {}
            for marche, type_, _jour, actifs in plan:
                g = par_groupe.setdefault((marche, type_), [0, 0])
                g[0], g[1] = g[0] + 1, g[1] + len(actifs) * 24
            for (marche, type_), (n_jours, n_fichiers) in par_groupe.items():
                moy = moyennes.get((marche, type_))
                estim = None if moy is None else n_fichiers * moy
                volume += estim or 0.0
                print(f"     {NOMS_MARCHES.get(marche, marche):10s} {NOMS_TYPES.get(type_, type_):16s} "
                      f"{n_jours:4d} jours {nombre(n_fichiers):>12s} fichiers   "
                      + (f"~ {estim / 1e9:7.1f} Go" if estim is not None else "  volume inconnu"), flush=True)
            utilisable = shutil.disk_usage(dossier).free / 1e9 - a.reserve_go
            print(f"     TOTAL estime : ~ {volume / 1e9:.0f} Go ; place utilisable sur le disque : {utilisable:.0f} Go "
                  f"(on garde {a.reserve_go:.0f} Go libres).", flush=True)
            if volume > 0 and volume / 1e9 > utilisable:
                print(f"   ATTENTION : le disque ne suffira pas pour tout : arret propre vers ~{100 * utilisable * 1e9 / volume:.0f} %,"
                      " le plus utile d'abord.", flush=True)
            print("   ordre (ci-dessus) : par type, les 2 marches ensemble, le plus leger d'abord ; jours recents d'abord.",
                  flush=True)
            if not a.sans_compression and os.name == "nt" and not compacteur_en_cours(root):
                # 1/12 : compression SANS PERTE en parallele (sa propre fenetre, priorite basse) : chaque jour fini
                # est verifie, compresse, relu et compare avant le retrait du brut ; la place se libere en marchant.
                import subprocess
                subprocess.Popen([sys.executable, "-I", "-X", "utf8", "-W", "ignore",
                                  str(Path(__file__).with_name("cryptohftdata_compacteur.py")), "--root", str(root),
                                  "--continu"], creationflags=subprocess.CREATE_NEW_CONSOLE | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
                print("   compression sans perte lancee en parallele (fenetre « Compression CryptoHFTData »).", flush=True)
            suivi3 = Progression("ETAPE 3/3", total_fichiers, "fichiers", etat=etat, disque=dossier,
                                 regulateur=regulateur).demarrer()
            groupe = None
            with ThreadPoolExecutor(max_workers=maximum, thread_name_prefix="fichier") as pool:
                for marche, type_, jour, actifs in plan:
                    if (marche, type_) != groupe:
                        groupe = (marche, type_)
                        n_jours, n_fichiers = par_groupe[groupe]
                        suivi3.annoncer(f"   -> {NOMS_MARCHES.get(marche, marche)} / {NOMS_TYPES.get(type_, type_)} : "
                                        f"{n_jours} jours, {nombre(n_fichiers)} fichiers")
                    verifier()
                    ligne = ecrire_jour(dossier, marche, type_, jour, actifs, client.lire, en_parallele=maximum,
                                        garde_disque=verifier, suivi=suivi3, pool=pool)
                    incomplets_apres += bool(ligne["erreurs"])
                    with journal.open("a", encoding="utf-8", newline="\n") as h:
                        h.write(json.dumps(ligne, ensure_ascii=False) + "\n")
            suivi3.terminer()
    except DisquePlein as exc:
        print(f"\nARRET DISQUE : {exc}", flush=True)
        return 3
    except Refus as exc:
        print(f"\nARRET : la source refuse ({exc}). Relancer plus tard : rien n'est perdu.", flush=True)
        return 2
    except KeyboardInterrupt:
        print("\nARRET DEMANDE : tout ce qui est fini est garde ; relance ce fichier pour continuer.", flush=True)
        return 130
    if a_refaire or incomplets_apres:
        print(f"\nPRESQUE TERMINE : {a_refaire} symbole(s) a situer et {incomplets_apres} jour(s) avec des heures en erreur "
              "(detail : brut\\ERREURS_RESEAU.ndjson). Relance ce fichier : seules les parties manquantes seront "
              "redemandees.", flush=True)
        return 0
    print("\nTERMINE : tout ce que le site publie pour Hyperliquid est telecharge.", flush=True)
    return 0


if __name__ == "__main__":
    # 1/12 : un seul telechargement a la fois (sinon deux fenetres -- lanceur racine et lanceur du Bureau -- ecrivent
    # les memes jours). ``--plan`` ne telecharge rien : toujours permis.
    if "--plan" not in sys.argv:
        _deja = autre_telechargement_en_cours()
        if _deja:
            print(f"Un telechargement CryptoHFTData tourne deja (processus {_deja}, dans une autre fenetre) : un seul a la "
                  "fois, rien n'a ete lance ici. La certification se fera a la fin de celui-la.", flush=True)
            raise SystemExit(0)
    raise SystemExit(main())
