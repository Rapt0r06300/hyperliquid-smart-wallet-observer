#!/usr/bin/env python3
"""LES CARNETS DES HEURES OÙ LA COLLECTE ÉTAIT COUPÉE, DEPUIS CRYPTOHFTDATA, SANS CLÉ (5/12/2026).

Florent, le 5/12/2026 : « Il faudra que rattrapage répare tout », « Quand je lance le certificateur », « Tu as tous
les droits ». Hyperliquid ne garde pas l'historique des carnets ni des meilleurs prix ; CryptoHFTData, si : une photo
complète du carnet toutes les ~12 s, 20 niveaux, l'heure Hyperliquid à la milliseconde, depuis le 29/09/2025, GRATUIT
avec ou sans compte. Ce module le télécharge SANS COMPTE ni clé (60 fichiers par minute), et seulement ce qui manque :
* les heures où une famille de carnets (bbo, book_l2, micro_bbo, micro_l2) n'a AUCUNE donnée dans le coffre — la
  collecte était coupée ; un coin calme qui ne change pas de prix n'émet rien, ce silence-là n'est pas un trou ;
* pour les coins que cette famille suivait ; les heures les plus récentes d'abord ; jamais au-delà d'hier (le site
  archive à la journée).
Chaque fichier est gardé TEL QUE LE SITE LE DONNE (octets identiques, relus et vérifiés lisibles), avec son empreinte
SHA-256, dans le tiroir EXTERNE du coffre (`externe/cryptohftdata_heures/`). Jamais versé comme une observation
d'Alina : un carnet du coffre porte NOTRE heure de réception et le délai réel, qu'aucune source externe ne reproduit.
Un refus du site (403, 418, 429) arrête le passage proprement ; la suite reprend au passage suivant.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

DOSSIER = Path("runtime") / "coffre_certifie" / "externe" / "cryptohftdata_heures"
MANIFESTE = DOSSIER / "MANIFESTE.jsonl"
ETAT = Path("runtime") / "data" / "rattrapage_carnets_etat.json"
CATALOGUE = (Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "externe_cryptohftdata" / "brut"
             / "CATALOGUE_SYMBOLES.json")
MARCHE, TYPE = "hyperliquid_futures", "orderbook"
DEBUT_ARCHIVE_MS = int(dt.datetime(2025, 9, 29, tzinfo=dt.timezone.utc).timestamp() * 1000)
FAMILLES = ("bbo", "book_l2", "micro_bbo", "micro_l2")
INTERVALLE_S = 1.05                                   # 60 fichiers par minute sans compte
HEURE_S = 3600
REESSAI_SOURCE_VIDE_MS = 24 * HEURE_S * 1000


def _symbole_valide(s: object) -> bool:
    # Noms du catalogue Hyperliquid, y compris les espaces de noms HIP-3.
    return (isinstance(s, str) and bool(s) and len(s) <= 100
            and all(c.isascii() and (c.isalnum() or c in "@:_-.$") for c in s)
            and any(c.isalnum() for c in s))


def symboles_du_site(root: Path) -> dict[str, str]:
    """Catalogue local, sans attribut de casse arbitraire pour les alias ambigus."""
    with contextlib.suppress(FileNotFoundError, ValueError, KeyError, TypeError):
        c = json.loads((root / CATALOGUE).read_text(encoding="utf-8"))
        symboles = c["marches"][MARCHE][TYPE]
        if not isinstance(symboles, list):
            return {}
        valides: dict[str, str] = {}
        ambigus: set[str] = set()
        for symbole in symboles:
            if not _symbole_valide(symbole):
                continue
            cle = symbole.lower()
            if cle in valides and valides[cle] != symbole:
                ambigus.add(cle)
            valides[cle] = symbole
        return {cle: symbole for cle, symbole in valides.items() if cle not in ambigus}
    return {}


def heures_a_chercher(carte: dict[str, Any], *, now_ms: int, symboles: dict[str, str]) -> list[tuple[str, str, str]]:
    """(jour, heure, symbole du site) des heures trouées de chaque famille de carnets, les plus récentes d'abord."""
    fin_archive_s = (now_ms // 86_400_000) * 86_400                 # minuit UTC d'aujourd'hui : le site s'arrête à hier
    debut_archive_s = DEBUT_ARCHIVE_MS // 1000
    incompletes = set(carte.get("familles_incompletes") or ())
    voulues: set[tuple[str, str, str]] = set()
    def ajouter(intervalles, coins, *, unite_s: int):
        if not coins or not isinstance(intervalles, (list, tuple)):
            return
        for bornes in intervalles:
            if not isinstance(bornes, (list, tuple)) or len(bornes) != 2:
                continue
            a, b = bornes
            if type(a) is not int or type(b) is not int or not 0 <= a <= b:
                continue
            # Les intervalles sont fermés. Une dernière minute est donc
            # couverte jusqu'à sa dernière seconde, et non son premier tick.
            h = max(debut_archive_s, (a * unite_s // HEURE_S) * HEURE_S)
            fin = min((b + 1) * unite_s - 1, fin_archive_s - HEURE_S)
            while h <= fin:
                jour = time.strftime("%Y-%m-%d", time.gmtime(h))
                heure = time.strftime("%H", time.gmtime(h))
                voulues.update((jour, heure, s) for s in coins)
                h += HEURE_S

    for famille in FAMILLES:
        f = carte.get("familles", {}).get(famille)
        if not f or famille in incompletes:
            continue
        coins = [symboles[c.lower()] for c in f.get("coins_noms", []) if isinstance(c, str) and c.lower() in symboles]
        ajouter(f.get("trous_s", []), coins, unite_s=1)
        # Pour ces familles CONTINUE, les séries sont par marché en minutes.
        # Un autre marché peut couvrir la même seconde sans combler ce trou.
        trous_par_coin = f.get("trous_coins_min")
        if isinstance(trous_par_coin, dict):
            for coin, intervalles in trous_par_coin.items():
                symbole = symboles.get(coin.lower()) if isinstance(coin, str) else None
                if symbole is not None:
                    ajouter(intervalles, (symbole,), unite_s=60)
    ordre = sorted(voulues, key=lambda x: (x[0], x[1], x[2]), reverse=True)
    # 13/12/2026 (Florent : « rattrape absolument toutes les données qu'on a besoin pour le labo […] ultra rapidement »)
    # : les coins que les vaults suivis détiennent (famille position) d'abord, puis les autres ; tri stable, donc les
    # plus récentes d'abord dans chaque groupe. Même total, même contenu : seul l'ordre des 2 h par passage change.
    position = carte.get("familles", {}).get("position") or {}
    du_labo = {symboles[c.lower()] for c in position.get("coins_noms", []) or []
               if isinstance(c, str) and c.lower() in symboles}
    return sorted(ordre, key=lambda x: x[2] not in du_labo) if du_labo else ordre


def heures_du_pilote_utc(jour: str, marches: tuple[str, ...], *, now_ms: int,
                         symboles: dict[str, str]) -> list[tuple[str, str, str]]:
    """Plan borné d'archives historiques, jamais un reçu de continuité du marché."""
    date = dt.date.fromisoformat(jour)
    limite = dt.datetime.fromtimestamp(now_ms / 1000, tz=dt.timezone.utc).date()
    debut = dt.datetime.fromtimestamp(DEBUT_ARCHIVE_MS / 1000, tz=dt.timezone.utc).date()
    if date.isoformat() != jour or not debut <= date < limite:
        raise ValueError("jour UTC hors de la plage d'archive terminée (AAAA-MM-JJ)")
    noms = set()
    for marche in marches:
        symbole = symboles.get(marche.strip().lower())
        if not symbole:
            raise ValueError(f"marché absent du catalogue d'archives : {marche}")
        noms.add(symbole)
    if not noms:
        raise ValueError("aucun marché demandé pour le pilote UTC")
    # Sans preuve de continuité, on demande toutes les heures, même en dehors
    # de la première/dernière observation. Les fichiers déjà acquis sont repris.
    return [(jour, f"{heure:02d}", symbole)
            for heure in range(24) for symbole in sorted(noms)]


def chemin(root: Path, jour: str, heure: str, symbole: str) -> Path:
    # 13/12/2026 : « : » (contrats HIP-3 « XYZ:TSLA ») est interdit dans un nom de fichier Windows. Les 5 249 heures
    # « XYZ:… » étaient téléchargées puis perdues (WinError 87). Seul le nom LOCAL change (« %3A », jamais dans un
    # symbole valide) ; le site est toujours interrogé sous son propre nom.
    return Path(root) / DOSSIER / MARCHE / TYPE / jour / heure / f"{symbole.replace(':', '%3A')}_{TYPE}.parquet"


def charger_etat(root: Path) -> dict[str, Any]:
    with contextlib.suppress(FileNotFoundError, ValueError):
        etat = json.loads((root / ETAT).read_text(encoding="utf-8"))
        if isinstance(etat, dict) and isinstance(etat.get("heures"), dict):
            etat["heures"] = {cle: r for cle, r in etat["heures"].items() if isinstance(r, dict)}
            return etat
    return {"heures": {}}


def _ecrire_octets(cible: Path, octets: bytes, *, relire: bool = False) -> None:
    from hl_observer.ops import remplacement_patient

    cible.parent.mkdir(parents=True, exist_ok=True)
    provisoire = None
    try:
        with tempfile.NamedTemporaryFile(dir=cible.parent, prefix=cible.name + ".",
                                         suffix=".tmp", delete=False) as flux:
            provisoire = Path(flux.name)
            flux.write(octets)
            flux.flush()
            os.fsync(flux.fileno())
        if relire and provisoire.read_bytes() != octets:
            raise OSError("relecture différente des octets reçus")
        remplacement_patient.remplacer(provisoire, cible)
    finally:
        if provisoire is not None:
            with contextlib.suppress(OSError):
                provisoire.unlink()


def sauver_etat(root: Path, etat: dict[str, Any]) -> None:
    octets = json.dumps(etat, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    _ecrire_octets(root / ETAT, octets)


def _ranger(root: Path, jour: str, heure: str, symbole: str, octets: bytes, now_ms: int) -> int:
    """Conserve les octets intacts, sans confondre lisibilité et couverture certifiée."""
    import pyarrow.parquet as pq

    table = pq.read_table(io.BytesIO(octets))
    if table.num_rows == 0:
        return 0
    if not {"event_time", "side", "price", "quantity"}.issubset(table.column_names):
        raise ValueError("archive lisible mais schéma de carnet absent")
    cible = chemin(root, jour, heure, symbole)
    _ecrire_octets(cible, octets, relire=True)
    with (root / MANIFESTE).open("a", encoding="utf-8") as m:
        m.write(json.dumps({"fichier": cible.relative_to(root).as_posix(), "source": f"cryptohftdata:{MARCHE}/{jour}/"
                            f"{heure}/{symbole}_{TYPE}.parquet", "sha256": hashlib.sha256(octets).hexdigest(),
                            "octets": len(octets), "lignes": table.num_rows, "telecharge_ms": now_ms,
                            "data_origin": "EXTERNAL_HISTORICAL", "causal_observation": False,
                            "avec_compte": False}) + "\n")
    return table.num_rows


def _etat_du_fichier(path: Path) -> list[int] | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        stat = path.stat()
        return [stat.st_size, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns]
    except OSError:
        return None


def _sha_valide(v: object) -> bool:
    return isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v)


def _preuves_anciennes(root: Path) -> dict[str, dict[str, Any]]:
    """Migration des reçus publiés non contradictoires, pas de preuve du labo."""
    preuves: dict[str, dict[str, Any]] = {}
    ambigus: set[str] = set()
    try:
        with (root / MANIFESTE).open("rb") as lignes:
            for ligne in lignes:
                if not ligne.endswith(b"\n"):
                    break
                try:
                    row = json.loads(ligne)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                fichier, sha, taille = row.get("fichier"), row.get("sha256"), row.get("octets")
                if not isinstance(fichier, str) or not _sha_valide(sha) or type(taille) is not int or taille <= 0:
                    continue
                precedent = preuves.get(fichier)
                if precedent and (precedent["sha256"], precedent["octets"]) != (sha, taille):
                    ambigus.add(fichier)
                preuves[fichier] = row
    except FileNotFoundError:
        pass
    return {fichier: row for fichier, row in preuves.items() if fichier not in ambigus}


def _fichier_toujours_rapatrie(path: Path, recu: dict[str, Any]) -> bool:
    """Pour la reprise des téléchargements seulement, jamais une preuve du labo."""
    observed = _etat_du_fichier(path)
    sha = recu.get("sha256")
    size = recu.get("octets")
    if observed is None or type(size) is not int or size <= 0 or observed[0] != size or not _sha_valide(sha):
        return False
    identite = recu.get("identite_locale")
    if isinstance(identite, list) and all(type(v) is int for v in identite) and identite == observed:
        return True
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for bloc in iter(lambda: handle.read(4 * 1024 * 1024), b""):
                digest.update(bloc)
        if digest.hexdigest() != sha or _etat_du_fichier(path) != observed:
            return False
    except OSError:
        return False
    recu["identite_locale"] = observed
    return True


def executer(root: Path, carte: dict[str, Any], *, budget_s: float, telecharger: Callable[[str], bytes | None] | None = None,
             dormir: Callable[[float], Any] = time.sleep, maintenant: Callable[[], float] = time.time,
             journal: Callable[[str], Any] = print, arret: Any = None,
             pilote_utc: tuple[str, tuple[str, ...]] | None = None) -> dict[str, Any]:
    """Une heure-coin après l'autre, au rythme permis sans compte, dans le budget ; état sauvé après chacune.

    ``arret`` (7/12/2026) : les carnets tournent pendant les réparations locales ; un arrêt demandé laisse finir le
    fichier en cours, puis s'arrête avant le suivant (jamais au milieu d'une écriture)."""
    if telecharger is None:
        import collecter_cryptohftdata as CC

        telecharger = CC.telecharger                    # anonyme : acces=None, aucune clé
    from collecter_cryptohftdata import Refus

    now_ms = int(maintenant() * 1000)
    symboles = symboles_du_site(root)
    voulues = (
        heures_du_pilote_utc(*pilote_utc, now_ms=now_ms, symboles=symboles)
        if pilote_utc is not None
        else heures_a_chercher(carte, now_ms=now_ms, symboles=symboles)
    )
    restantes_pilote = set(voulues) if pilote_utc is not None else set()
    etat = charger_etat(root)
    faites = etat.setdefault("heures", {})
    a_faire = []
    source_vide_en_attente = 0
    preuves_anciennes = None
    etat_migre = False
    for jour, heure, symbole in voulues:
        cle = "|".join((jour, heure, symbole))
        recu = faites.get(cle, {})
        if recu.get("statut") == "SOURCE_VIDE":
            controle_ms = recu.get("controle_ms")
            if type(controle_ms) is int and 0 <= now_ms - controle_ms < REESSAI_SOURCE_VIDE_MS:
                source_vide_en_attente += 1
                continue
        elif recu.get("statut") == "COMBLE" and type(recu.get("lignes")) is int and recu["lignes"] > 0:
            cible = chemin(root, jour, heure, symbole)
            ancien = dict(recu)
            if "sha256" not in recu and _etat_du_fichier(cible) is not None:
                if preuves_anciennes is None:
                    preuves_anciennes = _preuves_anciennes(root)
                preuve = preuves_anciennes.get(cible.relative_to(root).as_posix(), {})
                recu = {**recu, "sha256": preuve.get("sha256"), "octets": preuve.get("octets")}
            if _fichier_toujours_rapatrie(cible, recu):
                if recu != ancien:
                    faites[cle] = recu
                    etat_migre = True
                restantes_pilote.discard((jour, heure, symbole))
                continue
        a_faire.append((jour, heure, symbole))
    if etat_migre:
        sauver_etat(root, etat)
    bilan = {"heures_trouees": len(voulues), "deja_faites": len(voulues) - len(a_faire) - source_vide_en_attente,
             "COMBLE": 0, "SOURCE_VIDE": 0, "SOURCE_VIDE_EN_ATTENTE": source_vide_en_attente,
             "heures_a_reprendre": len(a_faire) + source_vide_en_attente, "ECHEC": 0, "arret": None}
    if not symboles:
        bilan["arret"] = "CATALOGUE_ABSENT"
        journal("  [carnets] catalogue des symboles absent : rien à demander")
        return bilan
    journal(f"  [carnets] {len(voulues):,} heure(s)-coin(s) trouée(s), {len(a_faire):,} à chercher (sans clé, "
            f"60/min)".replace(",", " "))
    debut, dernier = maintenant(), 0.0
    import rattrapage_trous as RT  # 6/12/2026 : la même garde du disque que les trous (120 Go libres)

    for jour, heure, symbole in a_faire:
        if maintenant() - debut >= budget_s:
            bilan["arret"] = "BUDGET"
            break
        if arret is not None and arret.is_set():
            bilan["arret"] = "ARRET_DEMANDE"
            journal("  [carnets] arrêt demandé : le fichier en cours est fini, la suite au passage suivant")
            break
        if RT._espace_libre(root) < RT.RESERVE_DISQUE_OCTETS:
            bilan["arret"] = "DISQUE"
            journal(f"  [carnets] disque : moins de {RT.RESERVE_DISQUE_OCTETS / 2**30:.0f} Go libres ; arrêt propre, "
                    "la suite au passage suivant (après le scellement et la compression)")
            break
        attente = INTERVALLE_S - (maintenant() - dernier)
        if attente > 0:
            dormir(attente)
        dernier = maintenant()
        if dernier - debut >= budget_s:
            bilan["arret"] = "BUDGET"
            break
        if arret is not None and arret.is_set():
            bilan["arret"] = "ARRET_DEMANDE"
            break
        cle = "|".join((jour, heure, symbole))
        try:
            octets = telecharger(f"{MARCHE}/{jour}/{heure}/{symbole}_{TYPE}.parquet")
            lignes = 0 if octets is None else _ranger(root, jour, heure, symbole, octets, now_ms)
            if lignes <= 0:
                faites[cle] = {"statut": "SOURCE_VIDE", "controle_ms": int(maintenant() * 1000)}
            else:
                faites[cle] = {
                    "statut": "COMBLE", "lignes": lignes, "octets": len(octets),
                    "sha256": hashlib.sha256(octets).hexdigest(),
                    "identite_locale": _etat_du_fichier(chemin(root, jour, heure, symbole)),
                }
        except Refus as exc:
            bilan["arret"] = f"REFUS_DU_SITE ({exc})"
            journal(f"  [carnets] le site refuse ({exc}) : arrêt propre, la suite au passage suivant")
            break
        except Exception as exc:  # noqa: BLE001 — fichier illisible ou réseau : retenté au passage suivant
            faites[cle] = {"statut": "ECHEC", "erreur": type(exc).__name__}
        bilan[faites[cle]["statut"]] += 1
        if faites[cle]["statut"] == "COMBLE":
            restantes_pilote.discard((jour, heure, symbole))
        sauver_etat(root, etat)
    bilan["heures_a_reprendre"] -= bilan["COMBLE"]
    if pilote_utc is not None:
        bilan.update({
            "jour_utc": pilote_utc[0],
            "heures_a_reprendre_detail": sorted(restantes_pilote),
            "couverture_continue_prouvee": False,
        })
    journal(f"  [carnets] {bilan['COMBLE']} heure(s)-coin(s) rapatriée(s), {bilan['SOURCE_VIDE']} absente(s) chez le "
            f"site, {bilan['ECHEC']} échec(s){'' if not bilan['arret'] else ' — ' + bilan['arret']}")
    return bilan


def lire_heure(root: Path, jour: str, heure: str, coin: str) -> Any:
    """Le carnet brut d'une heure d'un coin (table), ou None. Le lecteur du labo pour ces heures-là."""
    import pyarrow.parquet as pq

    canonique = symboles_du_site(root).get(coin.lower())
    for symbole in dict.fromkeys((canonique, coin, coin.upper())):
        if not _symbole_valide(symbole):
            continue
        p = chemin(root, jour, heure, symbole)
        if p.is_file():
            return pq.read_table(p)
    return None


__all__ = ["executer", "heures_a_chercher", "lire_heure", "symboles_du_site"]
