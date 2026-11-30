r"""Telechargement MAXIMAL de CryptoHFTData pour Hyperliquid (30/11/2026). SOURCE EXTERNE, lecture seule.

Demande de Florent : « le max de donnees, n'oublie aucune donnee que ce site peut fournir », destine ensuite au
certificateur. D'apres leur documentation (lue le 30/11) : Hyperliquid perpetuels (``hyperliquid_futures`` : carnets L2,
transactions, prix de marque/funding/oracle, interet ouvert) et spot (``hyperliquid_spot``), depuis le 29/09/2025.
Hyperliquid n'a ni « ticker » 24 h ni flux public de liquidations : le site ne les publie pas. Les types reellement
disponibles sont relus a chaque lancement sur leur liste publique des symboles.

REGLES
  * fichiers gardes OCTET POUR OCTET (aucune conversion), un ZIP par (marche, type, jour) : ``brut/<marche>/<type>/<jour>.zip``,
    avec dedans ``MANIFESTE.json`` (chaque fichier : symbole, heure, taille, SHA-256 ; heures absentes ; erreurs) ;
  * ordre : du plus utile au plus lourd (prix de marque et funding, interet ouvert, transactions, carnets ; spot ensuite),
    et des jours les plus RECENTS aux plus anciens : un arret laisse le plus utile ;
  * fenetre de cotation de chaque symbole trouvee par dichotomie (sondes sur 4 heures du jour) : aucune requete pour
    des jours ou le symbole n'existait pas ;
  * reprise : un jour deja ecrit n'est jamais retelecharge ; ecriture atomique (fichier temporaire puis renommage) ;
  * garde disque : arret propre si l'espace libre passe sous ``--reserve-go`` (120 Go par defaut) ;
  * la cle est lue dans le fichier de Florent (jamais affichee, jamais ecrite) ; un refus de la source arrete tout.
  * SOURCE EXTERNE : validation separee, jamais SAFE automatiquement, jamais comptee comme un historique recu par Alina.
"""
from __future__ import annotations

import argparse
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
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import collecter_cryptohftdata as C  # noqa: E402
from collecter_binance_funding import Refus  # noqa: E402

SYMBOLES_URL = "https://api.cryptohftdata.com/v1/symbols"
DEBUT_ARCHIVE = dt.date(2025, 9, 29)
BRUT = C.DOSSIER / "brut"
#: ordre de priorite ; tout autre type decouvert sur leur liste passe a la fin
PRIORITE = {
    "hyperliquid_futures": ("mark_price", "open_interest", "trades", "orderbook"),
    "hyperliquid_spot": ("mark_price", "open_interest", "trades", "orderbook"),
}
TYPES_CONNUS = ("orderbook", "trades", "ticker", "mark_price", "open_interest", "liquidations")
SONDES_HEURES = (0, 6, 12, 18)


def duree_lisible(secondes: float | None) -> str:
    """« 45 s », « 12 min », « 3 h 05 », « 2 j 4 h » ; « ? » tant qu'on ne peut pas estimer."""
    if secondes is None or secondes != secondes or secondes < 0:
        return "?"
    s = int(secondes)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        return f"{s // 3600} h {s % 3600 // 60:02d}"
    return f"{s // 86400} j {s % 86400 // 3600} h"


def barre(fraction: float, largeur: int = 24) -> str:
    plein = int(max(0.0, min(1.0, fraction)) * largeur)
    return "[" + "#" * plein + "-" * (largeur - plein) + "]"


class Progression:
    """Suivi d'une etape : fait / total, debit glissant (2 dernieres minutes), temps restant, ligne vivante.

    Dans une console, la ligne se met a jour sur place ; sinon une ligne toutes les 15 s. L'etat est aussi ecrit dans
    ``ETAT_TELECHARGEMENT.json`` (lisible sans voir la fenetre)."""

    def __init__(self, etape: str, total: int, unite: str, *, etat: Path | None = None, disque: Path | None = None,
                 horloge: Callable[[], float] = time.time, sortie=None, en_direct: bool | None = None) -> None:
        self.etape, self.total, self.unite, self.etat, self.disque = etape, max(0, int(total)), unite, etat, disque
        self.horloge, self.sortie = horloge, (sortie or sys.stdout)
        self.en_direct = (self.sortie.isatty() if hasattr(self.sortie, "isatty") else False) if en_direct is None else en_direct
        self.fait = self.octets = self.absents = self.erreurs = 0
        self.debut = self.horloge()
        self.points: list[tuple[float, int]] = [(self.debut, 0)]
        self.dernier_affichage = 0.0
        self.detail = ""

    def avancer(self, n: int = 1, *, octets: int = 0, absent: bool = False, erreur: bool = False, detail: str | None = None) -> None:
        self.fait += n
        self.octets += octets
        self.absents += int(absent)
        self.erreurs += int(erreur)
        if detail is not None:
            self.detail = detail
        maintenant = self.horloge()
        self.points.append((maintenant, self.fait))
        while len(self.points) > 2 and maintenant - self.points[0][0] > 120:
            self.points.pop(0)
        if maintenant - self.dernier_affichage >= (1.0 if self.en_direct else 15.0):
            self.montrer()

    def debit(self) -> float | None:
        (t0, f0), (t1, f1) = self.points[0], self.points[-1]
        return (f1 - f0) / (t1 - t0) if t1 - t0 >= 3 and f1 > f0 else None

    def restant_s(self) -> float | None:
        d = self.debit()
        return (self.total - self.fait) / d if d and self.total else None

    def ligne(self) -> str:
        frac = self.fait / self.total if self.total else 0.0
        morceaux = [f"{self.etape} {barre(frac)} {100 * frac:5.1f} %",
                    f"{self.fait:,}/{self.total:,} {self.unite}".replace(",", " ")]
        if self.octets:
            morceaux.append(f"{self.octets / 1e9:.2f} Go")
        d = self.debit()
        morceaux.append(f"{d:.1f} {self.unite}/s" if d else "debit en mesure...")
        morceaux.append(f"reste ~ {duree_lisible(self.restant_s())}")
        if self.disque is not None:
            try:
                morceaux.append(f"disque libre {shutil.disk_usage(self.disque).free / 1e9:.0f} Go")
            except OSError:
                pass
        if self.erreurs:
            morceaux.append(f"{self.erreurs} erreur(s) notee(s)")
        if self.detail:
            morceaux.append(self.detail)
        return " | ".join(morceaux)

    def montrer(self, *, fin: bool = False) -> None:
        self.dernier_affichage = self.horloge()
        texte = self.ligne()
        if self.en_direct and not fin:
            self.sortie.write("\r" + texte[:200].ljust(200))
        else:
            self.sortie.write(("\r" if self.en_direct else "") + texte + "\n")
        self.sortie.flush()
        if self.etat is not None:
            try:
                self.etat.write_bytes(json.dumps({
                    "etape": self.etape, "fait": self.fait, "total": self.total, "unite": self.unite,
                    "pourcentage": round(100 * self.fait / self.total, 2) if self.total else None,
                    "octets": self.octets, "debit_par_s": self.debit(), "reste_s": self.restant_s(),
                    "reste_lisible": duree_lisible(self.restant_s()), "erreurs": self.erreurs, "detail": self.detail,
                    "mis_a_jour": self.horloge()}, ensure_ascii=False, indent=1).encode("utf-8"))
            except OSError:
                pass

    def terminer(self) -> None:
        self.montrer(fin=True)


class ErreurFichier(RuntimeError):
    """Un fichier n'a pas pu etre lu apres plusieurs essais (erreur passagere du site) : consigne, n'arrete rien."""


#: 30/11/2026 : la 1re version arretait TOUT le telechargement a la moindre erreur HTTP autre que 404 (un 500 ou un
#: 400 sur une seule sonde suffisait). Seuls ces codes sont de vrais refus ; 401 = jeton expire, renouvele une fois.
REFUS_DEFINITIFS = {401, 403, 418}


def _code_http(exc: Exception) -> int | None:
    m = re.search(r"HTTP (\d+)", str(exc))
    return int(m.group(1)) if m else None


def lecteur_robuste(lire_brut: Callable[[str], bytes | None], *, acces=None, dormir: Callable[[float], None] = time.sleep,
                    essais: int = 4) -> Callable[[str], bytes | None]:
    """``lire`` qui ne s'arrete que sur un vrai refus. 401 : jeton renouvele une fois. 429 : attente puis reprise.
    Autre erreur (5xx, 400, delai, coupure reseau) : nouveaux essais, puis ``ErreurFichier`` (consignee par l'appelant)."""
    def lire(cle: str) -> bytes | None:
        jeton_renouvele = False
        for essai in range(essais):
            try:
                return lire_brut(cle)
            except Refus as exc:
                code = _code_http(exc)
                if code == 401 and acces is not None and not jeton_renouvele:
                    acces._jeton, jeton_renouvele = None, True
                    continue
                if code in REFUS_DEFINITIFS:
                    raise
                dormir(30.0 * (essai + 1) if code == 429 else 2.0 * (essai + 1))
            except OSError:
                dormir(2.0 * (essai + 1))
        raise ErreurFichier(cle)
    return lire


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
    """{marche: {type: [symboles]}} d'apres leur liste publique (types sans symbole omis)."""
    sortie: dict[str, dict[str, list[str]]] = {}
    for marche in PRIORITE:
        sortie[marche] = {}
        for type_ in TYPES_CONNUS:
            # 30/11/2026 : cette etape etait MUETTE (2 a 3 min : les types inexistants font attendre le site) et Florent a
            # cru le lanceur bloque. On dit ce qu'on lit, ligne par ligne, et ce qu'on trouve.
            print(f"  lecture : {marche} / {type_} ...", end="", flush=True)
            j = lire(SYMBOLES_URL + "?" + urllib.parse.urlencode({"exchange": marche, "data_type": type_}))
            if j and j.get("symbols"):
                sortie[marche][type_] = sorted(str(s) for s in j["symbols"])
                print(f" {len(sortie[marche][type_])} symboles", flush=True)
            else:
                print(" non publie (Hyperliquid n'a pas ce flux)", flush=True)
            time.sleep(0.3)
    return sortie


def ordre_des_types(marche: str, types: list[str]) -> list[str]:
    connus = [t for t in PRIORITE.get(marche, ()) if t in types]
    return connus + sorted(t for t in types if t not in connus)


def cle_fichier(marche: str, jour: str, heure: int, symbole: str, type_: str) -> str:
    return f"{marche}/{jour}/{heure:02d}/{symbole}_{type_}.parquet"


def nom_membre(heure: int, symbole: str, type_: str) -> str:
    """Nom dans le ZIP : le symbole peut contenir « : » (marches HIP-3) ; on le remplace, le vrai nom est au manifeste."""
    return f"{heure:02d}/{symbole.replace(':', '__').replace('/', '_')}_{type_}.parquet"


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


def ecrire_jour(dossier: Path, marche: str, type_: str, jour: str, symboles: list[str], lire, *, en_parallele: int = 8,
                garde_disque: Callable[[], None] = lambda: None, suivi: Progression | None = None) -> dict:
    """Telecharge les 24 heures de chaque symbole et ecrit UN zip (atomique). Les erreurs reseau sont reessayees."""
    cible = dossier / marche / type_ / f"{jour}.zip"
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_name(f"{jour}.{os.getpid()}.tmp.zip")
    manifeste = {"source": C.BASE, "origine": "SOURCE EXTERNE CryptoHFTData", "marche": marche, "type": type_, "jour": jour,
                 "fichiers": [], "absents": [], "erreurs": [], "debut": time.time()}

    def une(symbole: str, heure: int):
        cle = cle_fichier(marche, jour, heure, symbole, type_)
        for essai in range(4):
            try:
                return symbole, heure, cle, lire(cle), None
            except Refus:
                raise
            except Exception as exc:  # noqa: BLE001 -- reseau : on reessaie, puis on consigne
                derniere = f"{type(exc).__name__}: {str(exc)[:120]}"
                time.sleep(2.0 * (essai + 1))
        return symbole, heure, cle, None, derniere

    octets_total = 0
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as z, \
                ThreadPoolExecutor(max_workers=max(1, en_parallele)) as pool:
            taches = [pool.submit(une, s, h) for s in symboles for h in range(24)]
            for n, f in enumerate(as_completed(taches), start=1):
                symbole, heure, cle, octets, erreur = f.result()
                if suivi is not None:
                    suivi.avancer(1, octets=len(octets) if octets else 0, absent=(octets is None and not erreur),
                                  erreur=bool(erreur), detail=f"{type_} {jour}")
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
            manifeste["fin"] = time.time()
            manifeste["fichiers"].sort(key=lambda x: (x["symbole"], x["heure"]))
            z.writestr("MANIFESTE.json", json.dumps(manifeste, ensure_ascii=False, indent=1))
        os.replace(tmp, cible)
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


def plan_des_jours(cat: dict, fenetres: dict, debut: dt.date, fin: dt.date, dossier: Path) -> list[tuple[str, str, str, list[str]]]:
    """(marche, type, jour, symboles actifs) restant a telecharger, dans l'ordre : type le plus utile d'abord, jours
    du plus recent au plus ancien. Les jours deja ecrits sont exclus."""
    jours = (fin - debut).days + 1
    plan = []
    for marche, types in cat.items():
        for type_ in ordre_des_types(marche, list(types)):
            for k in range(jours):
                jour = (fin - dt.timedelta(days=k)).isoformat()
                if (dossier / marche / type_ / f"{jour}.zip").is_file():
                    continue
                actifs = [s for s in types[type_] if fenetres.get(f"{marche}|{s}")
                          and fenetres[f"{marche}|{s}"][0] <= jour <= fenetres[f"{marche}|{s}"][1]]
                if actifs:
                    plan.append((marche, type_, jour, actifs))
    return plan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--fichier-cle", default=None)
    ap.add_argument("--debut", default=DEBUT_ARCHIVE.isoformat())
    ap.add_argument("--fin", default=None, help="dernier jour (defaut : hier, UTC)")
    ap.add_argument("--reserve-go", type=float, default=120.0)
    ap.add_argument("--parallele", type=int, default=8)
    ap.add_argument("--plan", action="store_true", help="affiche le plan (liste publique des symboles seulement), ne telecharge rien")
    ap.add_argument("--hors-ligne", action="store_true", help="avec --plan : relit le catalogue deja enregistre, aucun reseau")
    a = ap.parse_args(argv)
    root = Path(a.root)
    dossier = root / BRUT
    dossier.mkdir(parents=True, exist_ok=True)
    etat = dossier / "ETAT_TELECHARGEMENT.json"
    debut = dt.date.fromisoformat(a.debut)
    fin = dt.date.fromisoformat(a.fin) if a.fin else (dt.datetime.now(dt.UTC).date() - dt.timedelta(days=1))
    print("=" * 78, flush=True)
    print(f" CryptoHFTData -> Hyperliquid : tout l'historique publie, du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}", flush=True)
    print(" 3 etapes : (1) liste des symboles  (2) periode de cotation de chaque symbole  (3) telechargement", flush=True)
    print(" Tu peux fermer la fenetre a tout moment : au prochain lancement, tout reprend ou ca s'etait arrete.", flush=True)
    print("=" * 78, flush=True)
    cat_p = dossier / "CATALOGUE_SYMBOLES.json"
    if a.hors_ligne:
        if not cat_p.is_file():
            print("catalogue absent : lancer une fois sans --hors-ligne", flush=True)
            return 0
        cat = json.loads(cat_p.read_text(encoding="utf-8"))["marches"]
        print("ETAPE 1/3 - liste des symboles : relue depuis le catalogue enregistre (hors ligne).", flush=True)
    else:
        print("ETAPE 1/3 - liste des symboles (12 lectures ; les types qui n'existent pas font attendre le site, "
              "2 a 3 minutes au total) :", flush=True)
        cat = catalogue()
        cat_p.write_bytes(json.dumps({"lu_a": time.time(), "marches": cat}, ensure_ascii=False, indent=1).encode("utf-8"))
    for marche, types in cat.items():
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
    print("   cle acceptee : compte gratuit, sans limite de debit.", flush=True)
    lire = lecteur_robuste(lambda f: C.telecharger(f, acces=acces), acces=acces)
    verifier = garde(dossier, a.reserve_go)
    fen_p = dossier / "FENETRES.json"
    fenetres = json.loads(fen_p.read_text(encoding="utf-8")) if fen_p.is_file() else {}
    journal = dossier / "JOURNAL.ndjson"
    try:
        verifier()
        a_situer = []
        for marche, types in cat.items():
            sonde = next((t for t in ("mark_price", "trades", "orderbook") if t in types), None)
            if sonde is not None:
                a_situer += [(marche, sonde, s) for s in sorted(set().union(*types.values())) if f"{marche}|{s}" not in fenetres]
        deja = len(fenetres)
        print(f"ETAPE 2/3 - periode de cotation : {deja} symbole(s) deja situe(s), {len(a_situer)} a situer "
              "(quelques sondes par symbole, pour ne rien demander les jours ou il n'existait pas).", flush=True)
        if a_situer:
            suivi2 = Progression("ETAPE 2/3", len(a_situer), "symboles", etat=etat, disque=dossier)
            with ThreadPoolExecutor(max_workers=max(1, a.parallele)) as pool:
                for n, ((marche, sonde, s), f) in enumerate(zip(a_situer, pool.map(
                        lambda x: fenetre_de_cotation(lire, x[0], x[1], x[2], debut, fin), a_situer)), start=1):
                    fenetres[f"{marche}|{s}"] = f
                    suivi2.avancer(1, detail=f"{marche.replace('hyperliquid_', '')} {s}")
                    if n % 20 == 0 or n == len(a_situer):
                        fen_p.write_bytes(json.dumps(fenetres, ensure_ascii=False, indent=1).encode("utf-8"))
            suivi2.terminer()
        plan = plan_des_jours(cat, fenetres, debut, fin, dossier)
        total_fichiers = sum(len(actifs) * 24 for *_, actifs in plan)
        faits = sum(1 for l in journal.read_text(encoding="utf-8").splitlines() if l.strip()) if journal.is_file() else 0
        print(f"ETAPE 3/3 - telechargement : {len(plan)} jour(s) x type a faire ({faits} deja faits), "
              f"{total_fichiers:,} fichiers horaires au plus".replace(",", " ")
              + f" ; arret propre sous {a.reserve_go:.0f} Go libres.", flush=True)
        print("   ordre : prix de marque et funding -> interet ouvert -> transactions -> carnets ; "
              "jours recents d'abord. Le temps restant s'affine en marchant.", flush=True)
        suivi3 = Progression("ETAPE 3/3", total_fichiers, "fichiers", etat=etat, disque=dossier)
        for marche, type_, jour, actifs in plan:
            verifier()
            ligne = ecrire_jour(dossier, marche, type_, jour, actifs, lire, en_parallele=a.parallele,
                                garde_disque=verifier, suivi=suivi3)
            with journal.open("a", encoding="utf-8", newline="\n") as h:
                h.write(json.dumps(ligne, ensure_ascii=False) + "\n")
        suivi3.terminer()
    except DisquePlein as exc:
        print(f"\nARRET DISQUE : {exc}", flush=True)
        return 3
    except Refus as exc:
        print(f"\nARRET : la source refuse ({exc}). Relancer plus tard : rien n'est perdu.", flush=True)
        return 2
    print("\nTERMINE : tout ce que le site publie pour Hyperliquid est telecharge.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
