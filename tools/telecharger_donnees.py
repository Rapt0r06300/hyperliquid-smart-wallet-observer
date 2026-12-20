r"""TÉLÉCHARGER AU LIEU DE COLLECTER (13/12/2026). Sources gratuites, empreintes vérifiées, puis le Certificateur.

    tools\python\python.exe tools\telecharger_donnees.py              tout ce qui manque (reprend où il s'était arrêté)
    tools\python\python.exe tools\telecharger_donnees.py --jobs stats contexte

DEMANDE DE FLORENT (13/12) : « J'aimerais vraiment qu'on arrête cette collecte qui fait que bugger et qui prend toute la
RAM », « il faut que on arrive à télécharger le maximum de données, mais attention, il faudra aussi les faire passer au
certificateur », « pour chaque donnée, on doit quand même avoir une alternative au cas où ».

CE QUE FAIT CE MODULE :
1. Le registre ``config/sources_donnees.json`` donne, famille par famille, la source principale puis ses secours ;
   ``essayer`` passe au secours suivant quand une source échoue, et journalise chaque essai.
2. Chaque fichier est écrit sous un nom temporaire puis renommé, avec son SHA-256 au manifeste de sa source
   (``runtime/history/telechargements/<source>/MANIFESTE.json``). Une empreinte publiée par la source (Hugging Face LFS,
   ``.CHECKSUM`` de Binance) est vérifiée ; un fichier qui ne la respecte pas est REJETÉ, jamais admis.
3. Rien n'entre au coffre ici : ``tools/coffre_externe_telechargements.py`` (étape du Certificateur) revérifie chaque
   empreinte et range les fichiers valides dans le tiroir EXTERNE. Une source externe n'est jamais SAFE et ne se fait
   jamais passer pour une donnée reçue par Alina.
LECTURE SEULE : aucun ordre, aucune clé, aucun compte, rien de payant. Un refus de la source (403, 418, 429) arrête le
travail de cette source sans le contourner.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

DOSSIER = Path("runtime") / "history" / "telechargements"
REGISTRE = Path("config") / "sources_donnees.json"
VALIDE, REJETE = "EXTERNAL_VALIDATED", "EXTERNAL_REJECTED"
#: 13/12 : fichier VALIDÉ puis compacté SANS PERTE (relu identique) directement dans un tiroir EXTERNE du coffre ;
#: l'original n'est plus dans le transit. L'entrée garde son empreinte d'origine et pointe le compacté.
COMPACTE_AU_COFFRE = "COMPACTE_AU_COFFRE"
VERROU_CRYPTOHFTDATA = "EN_COURS_cryptohftdata.lock"
VERROU_GIONUIBK = "EN_COURS_gionuibk.lock"
#: 13/12 : les longs téléchargements ont chacun leur verrou (job -> fichier) : ils tournent côte à côte et à côté
#: d'un lancement normal, chacun ne touchant que son manifeste.
VERROU_OXARCHIVE = "EN_COURS_oxarchive.lock"
VERROUS_A_PART = {"cryptohftdata": VERROU_CRYPTOHFTDATA, "gionuibk": VERROU_GIONUIBK, "oxarchive": VERROU_OXARCHIVE}
#: 13/12 (Florent : « il faut les compresser en amont ») : ce que NOUS écrivons (fills filtrés, positions) sort en
#: zstd 19, dictionnaire seulement sur les colonnes très répétitives. Mesuré sur un jour de fills Hydromancer :
#: 87 % de la place du réglage par défaut (zstd 1, dictionnaire partout), relu identique ; SQD : 90 % (niveau 15).
NIVEAU_ZSTD = 19


def colonnes_repetitives(t: Any) -> list[str]:
    """Colonnes texte très répétitives (coin, côté, sens...) : seules elles gagnent au dictionnaire ; les adresses,
    empreintes, prix en texte compressent mieux sans (même règle que le compacteur CryptoHFTData)."""
    import pyarrow as pa
    import pyarrow.compute as pc

    choix = []
    for f in t.schema:
        if pa.types.is_string(f.type) or pa.types.is_large_string(f.type):
            col = t.column(f.name)
            remplies = len(col) - col.null_count
            distincts = pc.count_distinct(col).as_py()
            if remplies == 0 or (distincts <= 1000 and distincts * 20 <= remplies):
                choix.append(f.name)
    return choix


def reglage_parquet(t: Any = None) -> dict[str, Any]:
    """Arguments d'écriture Parquet (``pq.write_table``/``ParquetWriter``) : zstd fort, dictionnaire choisi sur ``t``."""
    return {"compression": "zstd", "compression_level": NIVEAU_ZSTD,
            "use_dictionary": colonnes_repetitives(t) if t is not None else False}


class EcrivainParquet:
    """``ParquetWriter`` ouvert au PREMIER lot (dictionnaire choisi sur les vraies données) ; sans aucun lot, le
    fichier est quand même écrit, vide et valide."""

    def __init__(self, chemin: Path, schema: Any) -> None:
        self.chemin, self.schema, self.w = Path(chemin), schema, None

    def write_table(self, t: Any) -> None:
        import pyarrow.parquet as pq

        if self.w is None:
            self.w = pq.ParquetWriter(self.chemin, self.schema, **reglage_parquet(t))
        self.w.write_table(t)

    def close(self) -> None:
        import pyarrow.parquet as pq

        if self.w is None:
            self.w = pq.ParquetWriter(self.chemin, self.schema, **reglage_parquet(None))
        self.w.close()

    def __enter__(self) -> EcrivainParquet:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
STATUTS = ("BRANCHE", "DEJA_TELECHARGE", "A_BRANCHER", "MANUEL", "COMPTE_REQUIS", "PAYANT_AU_TRANSFERT", "CANDIDAT", "AUCUNE")
ENTETES = {"User-Agent": "recherche-lecture-seule"}
REFUS = (401, 403, 418, 429, 451)

URL_CLASSEMENT = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
URL_VAULTS = "https://stats-data.hyperliquid.xyz/Mainnet/vaults"
CLASSEMENT_MIN, VAULTS_MIN = 1_000, 100        # en dessous, la photo est tronquée : rejetée
URL_PEUR = "https://api.alternative.me/fng/"
URL_STABLES_TOTAL = "https://stablecoins.llama.fi/stablecoincharts/all"
URL_STABLES_HL = "https://stablecoins.llama.fi/stablecoincharts/Hyperliquid"
URL_DVOL = "https://www.deribit.com/api/v2/public/get_volatility_index_data"
DEBUT_DVOL_MS = int(dt.datetime(2021, 3, 24, tzinfo=dt.timezone.utc).timestamp() * 1000)
SERIE_MIN = 10
BINANCE = "https://data.binance.vision/data/futures/um/daily"
DEBUT_BINANCE = dt.date(2025, 9, 29)           # même début que l'historique Hyperliquid de CryptoHFTData
DEPOT_HYDROMANCER = "Hydromancer/hyperliquid-reservoir"
#: fills que le fichier des perpétuels ne porte pas : spot, marchés à issue HIP-4, TWAP, et la journée du krach du 10/10/2025
#: (petits : gardés ENTIERS, tous les comptes). Les plus petits d'abord.
HYDROMANCER_FILLS_ENTIERS = {"crash_fills": "crash_fills", "hip4_fills": "hip4_fills", "twap_fills": "twap_fills",
                             "fills_spot": "fills_spot"}
#: 13/12/2026 : ProbioticFarmer (Hugging Face, MIT), même schéma de fills qu'Hydromancer, mais dès le 28/07/2025 :
#: les fills d'AVANT Hydromancer (18/11/2025), filtrés de la même façon ; et les photos QUOTIDIENNES de tous les comptes
#: (positions, valeur des comptes ; Hydromancer n'en a qu'une par mois), et les liquidations, gardées entières.
DEPOT_PROBIOTIC = "ProbioticFarmer/hyperliquid-augmented-copytrading"
PROBIOTIC_FILLS_AVANT = "2025-11-18"
PROBIOTIC_ENTIERS = {"liquidations": "liquidations", "snapshots_perp": "snapshots_perp", "account_values": "account_values",
                     # 13/12 : contexte de chaque marché (mark, oracle, funding, intérêt ouvert), un CSV lz4 par jour
                     # depuis le 20/05/2023 (10,2 Go) : comble le contexte d'actif d'avant CryptoHFTData (29/09/2025)
                     "asset_ctxs": "asset_ctxs"}
CHAINTICKS = ("Chainticks/perp-data", {"funding": "hyperliquid_chain/funding", "markets": "hyperliquid_chain/markets",
                                       "open_interest": "hyperliquid_chain/open_interest",
                                       "liquidations": "hyperliquid_chain/liquidations"})


# --------------------------------------------------------------------------- registre et secours

def charger_registre(root: Path) -> dict[str, Any]:
    return json.loads((Path(root) / REGISTRE).read_text(encoding="utf-8"))


def essayer(registre: dict[str, Any], famille: str, essais: dict[str, Callable[[], Any]]) -> dict[str, Any]:
    """Source principale puis chaque secours, dans l'ordre du registre ; s'arrête à la première qui réussit."""
    f = registre["familles"][famille]
    journal: list[dict[str, Any]] = []
    for s in [f["principale"], *f.get("secours", [])]:
        essai = essais.get(s["id"])
        if essai is None:
            journal.append({"source": s["id"], "etat": "NON_BRANCHEE", "statut": s.get("statut")})
            continue
        try:
            return {"famille": famille, "source": s["id"], "etat": "OK", "resultat": essai(), "journal": journal}
        except Exception as e:  # noqa: BLE001 - toute panne d'une source passe au secours, et reste écrite
            journal.append({"source": s["id"], "etat": "ECHEC", "erreur": f"{type(e).__name__}: {e}"[:300]})
    return {"famille": famille, "source": None, "etat": "ECHEC", "resultat": None, "journal": journal}


# --------------------------------------------------------------------------- versement et manifeste

def _ecrire_atomique(cible: Path, octets: bytes) -> None:
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_name(cible.name + ".tmp")
    tmp.write_bytes(octets)
    for i in range(8):
        try:
            os.replace(tmp, cible)
            return
        except PermissionError:
            if i == 7:
                raise
            time.sleep(0.25 * (i + 1))


def chemin_manifeste(root: Path, source: str) -> Path:
    return Path(root) / DOSSIER / source / "MANIFESTE.json"


#: manifestes tenus en mémoire pendant un lot : (racine, source) -> {"man", "sales", "t"}
_LOTS: dict[tuple[str, str], dict[str, Any]] = {}
LOT_MAX, LOT_S = 500, 30.0


def _cle(root: Path, source: str) -> tuple[str, str]:
    return str(Path(root).resolve()), source


def _ecrire_manifeste(root: Path, source: str, man: dict[str, Any]) -> None:
    _ecrire_atomique(chemin_manifeste(root, source), json.dumps(man, ensure_ascii=False, indent=1).encode("utf-8"))


@contextlib.contextmanager
def lot(root: Path, source: str, *, limite_fichiers: int | None = LOT_MAX,
        limite_secondes: float | None = LOT_S):
    """Manifeste tenu en mémoire : écrit tous les 500 fichiers ou 30 s, et à la sortie (même sur erreur). Sans lot,
    chaque fichier réécrivait le manifeste entier : un coût qui grandit comme le carré du nombre de fichiers.

    Les limites par défaut préservent les lots des téléchargeurs. `None` désactive le flush intermédiaire pour un
    passage borné qui doit publier un manifeste atomique en une seule fois ; l'écriture finale reste garantie."""
    cle = _cle(root, source)
    if cle in _LOTS:
        yield
        return
    if limite_fichiers is not None and limite_fichiers < 1:
        raise ValueError("limite_fichiers doit être positive ou None")
    if limite_secondes is not None and limite_secondes <= 0:
        raise ValueError("limite_secondes doit être positive ou None")
    _LOTS[cle] = {"man": manifeste(root, source), "sales": 0, "t": time.time(),
                  "limite_fichiers": limite_fichiers, "limite_secondes": limite_secondes}
    try:
        yield
    finally:
        e = _LOTS.pop(cle)
        if e["sales"]:
            _ecrire_manifeste(root, source, e["man"])


def manifeste(root: Path, source: str) -> dict[str, Any]:
    e = _LOTS.get(_cle(root, source))
    if e is not None:
        return e["man"]
    try:
        return json.loads(chemin_manifeste(root, source).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"source": source, "fichiers": {}}


def sha256_fichier(chemin: Path) -> str:
    h = hashlib.sha256()
    with Path(chemin).open("rb") as f:
        for bloc in iter(lambda: f.read(8 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def inscrire(root: Path, source: str, rel: str, sha: str, octets: int, meta: dict[str, Any]) -> dict[str, Any]:
    """Inscrit un fichier déjà écrit (atomiquement) au manifeste de sa source ; REJETÉ dès qu'un motif est donné."""
    man = manifeste(root, source)
    motifs = list(meta.get("motifs") or [])
    preuve = (man["fichiers"].get(rel) or {}).get("a_la_demande")
    if preuve and preuve.get("sha256") != sha:      # 14/12 : un fichier revenu doit être celui qui était parti
        motifs.append(f"différent du fichier retiré le {preuve.get('retire_le')} (preuve {str(preuve.get('sha256'))[:12]}, "
                      f"reçu {sha[:12]}) : rien de modifié ne se fait passer pour l'original")
    m = {**meta, "jeu": rel.split("/")[0], "sha256": sha, "octets": octets, "motifs": motifs,
         "statut": REJETE if motifs else VALIDE,
         "recupere_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    man["fichiers"][rel] = m
    e = _LOTS.get(_cle(root, source))
    if e is None:
        _ecrire_manifeste(root, source, man)
    else:
        e["sales"] += 1
        trop_de_fichiers = e["limite_fichiers"] is not None and e["sales"] >= e["limite_fichiers"]
        trop_long = e["limite_secondes"] is not None and time.time() - e["t"] > e["limite_secondes"]
        if trop_de_fichiers or trop_long:
            _ecrire_manifeste(root, source, man)
            e["sales"], e["t"] = 0, time.time()
    return m


def verser(root: Path, source: str, jeu: str, nom: str, octets: bytes, meta: dict[str, Any]) -> dict[str, Any]:
    rel = f"{jeu}/{nom}"
    _ecrire_atomique(Path(root) / DOSSIER / source / rel, octets)
    return inscrire(root, source, rel, hashlib.sha256(octets).hexdigest(), len(octets), meta)


def deja_la(root: Path, source: str, jeu: str, nom: str) -> bool:
    """Vrai si le fichier est au manifeste, VALIDÉ, et toujours intact sur le disque (taille et empreinte)."""
    m = manifeste(root, source)["fichiers"].get(f"{jeu}/{nom}")
    f = Path(root) / DOSSIER / source / jeu / nom
    if m and m.get("statut") == VALIDE and m.get("a_la_demande") and not f.exists():
        import donnees_a_la_demande as AD  # 14/12 : rangé hors du disque, il ne revient que si le labo le demande
        return not AD.voulu(root, m)
    # Mesure AI (Grok Bot) : retiré du disque par donnees_vers_releases mais inscrit au dépôt PRIVÉ sous la même
    # empreinte : déjà là (il revient par coffre_en_ligne.ramener), jamais retéléchargé chez le tiers.
    if m and m.get("statut") == VALIDE and not f.exists():
        import presence_en_ligne as PEL
        return PEL.en_ligne(root, (DOSSIER / source / jeu / nom), sha256=m.get("sha256"), octets=m.get("octets"))
    return bool(m and m.get("statut") == VALIDE and f.is_file() and f.stat().st_size == m.get("octets")
                and sha256_fichier(f) == m.get("sha256"))


def _get(client: httpx.Client, url: str, **kw: Any) -> httpx.Response:
    r = client.get(url, headers=ENTETES, timeout=kw.pop("timeout", 120), follow_redirects=True, **kw)
    if r.status_code in REFUS:
        raise PermissionError(f"refus de la source ({r.status_code}) : {url}")
    r.raise_for_status()
    return r


def _gz(octets: bytes) -> bytes:
    return gzip.compress(octets, compresslevel=9, mtime=0)


# --------------------------------------------------------------------------- statistiques publiques d'Hyperliquid

def job_stats_hyperliquid(root: Path, client: httpx.Client, jour: str) -> dict[str, str]:
    """Photo du jour du classement de TOUS les comptes et de TOUS les vaults (fichiers publics, sans clé)."""
    def nombre(jeu: str, d: Any) -> int:
        if jeu == "leaderboard":
            return len(d.get("leaderboardRows") or []) if isinstance(d, dict) else 0
        return len(d) if isinstance(d, list) else 0

    out: dict[str, str] = {}
    for jeu, url, minimum in (("leaderboard", URL_CLASSEMENT, CLASSEMENT_MIN), ("vaults", URL_VAULTS, VAULTS_MIN)):
        nom = f"{jour}.json.gz"  # zstd-ok: nom du fichier téléchargé (transit), jamais un fragment du coffre
        if deja_la(root, "stats_hyperliquid", jeu, nom):
            out[jeu] = "DEJA_LA"
            continue
        try:
            brut = _get(client, url).content
            n = nombre(jeu, json.loads(brut))
        except (httpx.HTTPError, PermissionError, ValueError) as e:
            out[jeu] = f"ECHEC: {type(e).__name__}: {e}"[:200]
            continue
        motifs = [] if n >= minimum else [f"{n} lignes seulement (minimum {minimum}) : photo tronquée"]
        m = verser(root, "stats_hyperliquid", jeu, nom, _gz(brut),
                   {"url": url, "lignes": n, "jour": jour, "motifs": motifs, "licence": "fichier public d'Hyperliquid"})
        out[jeu] = "VERSE" if m["statut"] == VALIDE else "REJETE"
    return out


# --------------------------------------------------------------------------- contexte de marché

def _dernier_ms(root: Path, source: str, jeu: str) -> int | None:
    vus = [int(m["dernier_ms"]) for r, m in manifeste(root, source)["fichiers"].items()
           if r.startswith(f"{jeu}/") and m.get("statut") == VALIDE and m.get("dernier_ms") is not None]
    return max(vus) if vus else None


def _dvol(client: httpx.Client, devise: str, debut_ms: int, fin_ms: int) -> list[list[float]]:
    """Toutes les heures de DVOL entre debut et fin : Deribit rend les plus récentes d'abord, puis une « continuation »."""
    lignes: list[list[float]] = []
    fin = fin_ms
    for _ in range(10_000):
        d = _get(client, f"{URL_DVOL}?currency={devise}&start_timestamp={debut_ms}&end_timestamp={fin}&resolution=3600").json()
        r = d.get("result") or {}
        lignes += r.get("data") or []
        suite = r.get("continuation")
        if not suite or int(suite) <= debut_ms or int(suite) >= fin:
            break
        fin = int(suite)
    return sorted({int(x[0]): x for x in lignes}.values())


def job_contexte(root: Path, client: httpx.Client, jour: str, *, debut_dvol_ms: int | None = None,
                 fin_dvol_ms: int | None = None) -> dict[str, str]:
    """Peur et cupidité, stablecoins (total et sur Hyperliquid) : la série entière du jour. DVOL : seulement le neuf."""
    out: dict[str, str] = {}
    series = (("peur_cupidite", f"{URL_PEUR}?limit=0&format=json", lambda d: (d or {}).get("data")),
              ("stablecoins_total", URL_STABLES_TOTAL, lambda d: d),
              ("stablecoins_hyperliquid", URL_STABLES_HL, lambda d: d))
    for jeu, url, extraire in series:
        nom = f"{jour}.json.gz"  # zstd-ok: nom du fichier téléchargé (transit), jamais un fragment du coffre
        if deja_la(root, "contexte_marche", jeu, nom):
            out[jeu] = "DEJA_LA"
            continue
        try:
            brut = _get(client, url).content
            n = len(extraire(json.loads(brut)) or [])
        except (httpx.HTTPError, PermissionError, ValueError, TypeError) as e:
            out[jeu] = f"ECHEC: {type(e).__name__}: {e}"[:200]
            continue
        motifs = [] if n >= SERIE_MIN else [f"{n} lignes seulement"]
        m = verser(root, "contexte_marche", jeu, nom, _gz(brut), {"url": url, "lignes": n, "jour": jour, "motifs": motifs})
        out[jeu] = "VERSE" if m["statut"] == VALIDE else "REJETE"
    fin = int(time.time() * 1000) if fin_dvol_ms is None else fin_dvol_ms
    for devise in ("BTC", "ETH"):
        jeu, nom = f"dvol_{devise}", f"{jour}.json.gz"  # zstd-ok: nom du fichier téléchargé (transit), jamais un fragment du coffre
        if deja_la(root, "contexte_marche", jeu, nom):
            out[jeu] = "DEJA_LA"
            continue
        debut = debut_dvol_ms if debut_dvol_ms is not None else (_dernier_ms(root, "contexte_marche", jeu) or DEBUT_DVOL_MS - 1) + 1
        try:
            lignes = _dvol(client, devise, debut, fin)
        except (httpx.HTTPError, PermissionError, ValueError, TypeError) as e:
            out[jeu] = f"ECHEC: {type(e).__name__}: {e}"[:200]
            continue
        if not lignes:
            out[jeu] = "RIEN_DE_NEUF"
            continue
        m = verser(root, "contexte_marche", jeu, nom, _gz(json.dumps(lignes).encode("utf-8")),
                   {"url": URL_DVOL, "lignes": len(lignes), "jour": jour, "premier_ms": int(lignes[0][0]),
                    "dernier_ms": int(lignes[-1][0]), "colonnes": ["ms", "ouverture", "haut", "bas", "cloture"]})
        out[jeu] = "VERSE" if m["statut"] == VALIDE else "REJETE"
    return out


# --------------------------------------------------------------------------- archive publique de Binance

def url_binance(jeu: str, symbole: str, jour: str) -> str:
    return f"{BINANCE}/{jeu}/{symbole}/{symbole}-{jeu}-{jour}.zip"


def jours_binance(debut: dt.date = DEBUT_BINANCE, aujourdhui: dt.date | None = None) -> list[str]:
    fin = (aujourdhui or dt.datetime.now(dt.timezone.utc).date()) - dt.timedelta(days=1)   # J+1 chez Binance
    return [(debut + dt.timedelta(days=i)).isoformat() for i in range((fin - debut).days + 1)]


def job_binance(root: Path, client: httpx.Client, jeu: str, coins: list[str], jours: list[str], *,
                en_parallele: int = 8, aujourdhui: str | None = None) -> Counter:
    """Un zip par (contrat, jour), vérifié contre le ``.CHECKSUM`` publié par Binance ; 404 = le contrat n'existait pas
    (ou pas encore ce jour-là). Un 404 de plus de 3 jours est retenu dans ``ABSENTS.json`` et n'est plus redemandé."""
    import collecter_binance_funding as B

    with lot(root, "binance_vision"):
        return _job_binance(root, client, jeu, coins, jours, en_parallele=en_parallele, aujourdhui=aujourdhui, B=B)


def _job_binance(root: Path, client: httpx.Client, jeu: str, coins: list[str], jours: list[str], *,
                 en_parallele: int, aujourdhui: str | None, B: Any) -> Counter:
    p_absents = Path(root) / DOSSIER / "binance_vision" / "ABSENTS.json"
    try:
        absents_connus: dict[str, list[str]] = json.loads(p_absents.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        absents_connus = {}
    connus = set(absents_connus.get(jeu, []))
    limite = (dt.date.fromisoformat(aujourdhui) if aujourdhui else dt.datetime.now(dt.timezone.utc).date()) - dt.timedelta(days=3)
    symboles = sorted({s for s in (B.symbole_binance(c) for c in coins) if s})
    compte: Counter = Counter()
    a_faire = []
    for s in symboles:
        for j in jours:
            if f"{s}/{j}" in connus:
                compte["ABSENT_CONNU"] += 1
            elif deja_la(root, "binance_vision", jeu, f"{s}/{j}.zip"):
                compte["DEJA_LA"] += 1
            else:
                a_faire.append((s, j))

    def un(sj: tuple[str, str]) -> tuple[str, str, bytes | None, list[str]]:
        s, j = sj
        r = client.get(url_binance(jeu, s, j), headers=ENTETES, timeout=120, follow_redirects=True)
        if r.status_code == 404:
            return s, j, None, []
        if r.status_code in REFUS:
            raise PermissionError(f"refus de Binance ({r.status_code})")
        r.raise_for_status()
        c = client.get(url_binance(jeu, s, j) + ".CHECKSUM", headers=ENTETES, timeout=60, follow_redirects=True)
        attendu = c.text.split()[0].lower() if c.status_code == 200 and c.text.split() else ""
        recu = hashlib.sha256(r.content).hexdigest()
        motifs = [] if attendu == recu else [f"empreinte publiée {attendu or 'absente'} != reçue {recu}"]
        return s, j, r.content, motifs

    with ThreadPoolExecutor(max_workers=max(1, en_parallele)) as pool:
        for s, j, octets, motifs in pool.map(un, a_faire):
            if octets is None:
                compte["ABSENT"] += 1
                if dt.date.fromisoformat(j) < limite:
                    connus.add(f"{s}/{j}")
                continue
            m = verser(root, "binance_vision", jeu, f"{s}/{j}.zip", octets,
                       {"url": url_binance(jeu, s, j), "jour": j, "symbole": s, "motifs": motifs,
                        "licence": "archive publique officielle de Binance (data.binance.vision)"})
            compte["VERSE" if m["statut"] == VALIDE else "REJETE"] += 1
    if connus != set(absents_connus.get(jeu, [])):
        absents_connus[jeu] = sorted(connus)
        _ecrire_atomique(p_absents, json.dumps(absents_connus, indent=0).encode("utf-8"))
    return compte


# --------------------------------------------------------------------------- jeux Hugging Face (Chainticks...)

def url_arbre_hf(depot: str, prefixe: str) -> str:
    return f"https://huggingface.co/api/datasets/{depot}/tree/main/{prefixe}?recursive=true"


def url_fichier_hf(depot: str, chemin: str) -> str:
    return f"https://huggingface.co/datasets/{depot}/resolve/main/{chemin}"


def lister_hf(client: httpx.Client, depot: str, prefixe: str) -> list[dict[str, Any]]:
    url: str | None = url_arbre_hf(depot, prefixe)
    out: list[dict[str, Any]] = []
    while url:
        r = _get(client, url, timeout=60)
        out += [x for x in r.json() if x.get("type") == "file"]
        m = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("link") or "")
        url = m.group(1) if m else None
    return out


def _telecharger_fichier(client: httpx.Client, url: str, cible: Path) -> tuple[str, int]:
    """Écrit ``cible`` (nom temporaire puis renommage) et rend (SHA-256, octets) calculés au fil de l'eau."""
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_name(cible.name + ".part")
    h, n = hashlib.sha256(), 0
    with client.stream("GET", url, headers=ENTETES, timeout=600, follow_redirects=True) as r:
        if r.status_code in REFUS:
            raise PermissionError(f"refus de la source ({r.status_code}) : {url}")
        r.raise_for_status()
        with tmp.open("wb") as f:
            for morceau in r.iter_bytes(1 << 20):
                f.write(morceau)
                h.update(morceau)
                n += len(morceau)
    os.replace(tmp, cible)
    return h.hexdigest(), n


def _ranger_version(root: Path, source: str, jeu: str, nom: str, ancien: dict[str, Any]) -> str:
    """Déplace la version déjà vérifiée d'un fichier republié sous ``<jeu>/versions/<sha12>/`` avec son entrée du
    manifeste : le fichier neuf prend sa place, l'ancien reste lisible et admissible au coffre."""
    rel = f"{jeu}/versions/{str(ancien['sha256'])[:12]}/{nom}"
    src, dst = Path(root) / DOSSIER / source / jeu / nom, Path(root) / DOSSIER / source / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src, dst)
    man = manifeste(root, source)
    man["fichiers"][rel] = {**ancien, "version_de": f"{jeu}/{nom}",
                            "remplace_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    _ecrire_manifeste(root, source, man)
    return rel


def _lignes_csv_lz4(f: Path) -> int:
    """Lignes de données d'un CSV compressé lz4 (en-tête exclu), lu en entier : prouve qu'il se décompresse."""
    import lz4.frame

    n, dernier = 0, b"\n"
    with lz4.frame.open(f, "rb") as flux:
        for bloc in iter(lambda: flux.read(1 << 22), b""):
            n += bloc.count(b"\n")
            dernier = bloc[-1:]
    return max(n + (dernier != b"\n") - 1, 0)


def job_hugging_face(root: Path, client: httpx.Client, source: str, depot: str, jeux: dict[str, str], *,
                     budget_octets: float) -> dict[str, Counter]:
    """Chaque fichier d'un jeu Hugging Face, vérifié contre son SHA-256 LFS officiel ; budget par exécution."""
    import pyarrow.parquet as pq

    with lot(root, source):
        return _job_hugging_face(root, client, source, depot, jeux, budget_octets=budget_octets, pq=pq)


def _job_hugging_face(root: Path, client: httpx.Client, source: str, depot: str, jeux: dict[str, str], *,
                      budget_octets: float, pq: Any) -> dict[str, Counter]:
    depense = 0
    out: dict[str, Counter] = {}
    for jeu, prefixe in jeux.items():
        c: Counter = Counter(VERSE=0, REJETE=0, DEJA_LA=0, BUDGET=0)
        for e in lister_hf(client, depot, prefixe):
            nom = e["path"][len(prefixe):].lstrip("/")
            if deja_la(root, source, jeu, nom):
                ancien = manifeste(root, source)["fichiers"].get(f"{jeu}/{nom}") or {}
                oid = (e.get("lfs") or {}).get("oid")
                if oid is None or ancien.get("sha256") == oid:
                    c["DEJA_LA"] += 1
                    continue
                if ancien.get("a_la_demande") and not (Path(root) / DOSSIER / source / jeu / nom).exists():
                    c["REPUBLIE_PENDANT_L_ABSENCE"] += 1     # la preuve reste : s'il est demandé, il sera rejeté et dit
                    continue
                _ranger_version(root, source, jeu, nom, ancien)   # republié (mois en cours) : rien n'est perdu
                c["REPUBLIE"] += 1
            taille = int((e.get("lfs") or {}).get("size") or e.get("size") or 0)
            if depense + taille > budget_octets:
                c["BUDGET"] += 1
                continue
            cible = Path(root) / DOSSIER / source / jeu / nom
            sha, n = _telecharger_fichier(client, url_fichier_hf(depot, e["path"]), cible)
            depense += n
            attendu = (e.get("lfs") or {}).get("oid")
            motifs = [] if attendu in (None, sha) else [f"empreinte LFS {attendu} != reçue {sha}"]
            lignes = None
            if not motifs and nom.endswith(".parquet"):
                try:
                    lignes = pq.ParquetFile(cible).metadata.num_rows
                except Exception as x:  # noqa: BLE001 - un Parquet illisible est rejeté, avec la raison
                    motifs.append(f"Parquet illisible : {type(x).__name__}")
            if not motifs and nom.endswith(".csv.lz4"):
                try:
                    lignes = _lignes_csv_lz4(cible)
                except Exception as x:  # noqa: BLE001 - un fichier qui ne se décompresse pas est rejeté
                    motifs.append(f"lz4 illisible : {type(x).__name__}")
            jour = re.search(r"(\d{4}-\d{2}-\d{2})", nom) or re.fullmatch(r"((\d{4})(\d{2})(\d{2}))\.csv\.lz4", nom)
            m = inscrire(root, source, f"{jeu}/{nom}", sha, n,
                         {"url": url_fichier_hf(depot, e["path"]), "depot": depot, "lignes": lignes, "motifs": motifs,
                          "jour": (jour.group(1) if jour.re.groups == 1 else f"{jour[2]}-{jour[3]}-{jour[4]}")
                          if jour else None, "licence": "voir la carte du jeu sur Hugging Face"})
            c["VERSE" if m["statut"] == VALIDE else "REJETE"] += 1
        out[jeu] = c
    return out


# --------------------------------------------------------------------------- orchestration

def _priorite_basse() -> None:
    try:
        import psutil

        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 10)
    except Exception:  # noqa: BLE001 - sans psutil, on tourne à la priorité normale
        pass


def _prendre_verrou(verrou: Path) -> dict[str, Any] | None:
    """Verrou exclusif ; un verrou laissé par un processus mort (ou un PID réutilisé) est repris. ``None`` si un
    lancement vivant le tient : deux lancements réécriraient les mêmes manifestes."""
    import psutil

    moi = psutil.Process()
    contenu = {"pid": moi.pid, "cree": moi.create_time(),
               "debut_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    verrou.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(verrou, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                tenu = json.loads(verrou.read_text(encoding="utf-8"))
                pid = int(tenu["pid"])
                vivant = psutil.pid_exists(pid) and ("cree" not in tenu or
                                                     abs(psutil.Process(pid).create_time() - float(tenu["cree"])) < 1)
            except (OSError, ValueError, KeyError, TypeError, psutil.Error):
                vivant = False
            if vivant:
                return None
            verrou.unlink(missing_ok=True)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(contenu, f)
        return contenu
    return None


JOBS_CONNUS = ("stats", "contexte", "binance", "chainticks", "hydromancer", "sqd", "bougies", "cryptohftdata", "fills",
               "fills_entiers", "probioticfarmer", "trades", "positions_api", "positions", "gionuibk", "oxarchive")
#: 14/12/2026 : durée d'un passage des bougies de 5 minutes. Mesuré le 14/12 à 18:37 : ~4,3 coins par minute (l'outil
#: ménage le débit de l'API), 326 coins -> ~77 min ; un passage doit les faire TOUS (fraîcheur des juges 8 h).
BUDGET_BOUGIES_S = 5_400
#: 19/12/2026 (Florent : « plus besoin de collecter, juste télécharger les données et les réparer ») : le funding horaire
#: et les bougies d'une heure ne sont tenus que par un lanceur de la collecte (``backfill-candles-vaults``, toutes les
#: 4 h, sous ce bail). Bail expiré = collecte arrêtée : le téléchargement du labo les prend lui-même. Seule l'échéance du
#: bail est lue.
BAIL_COLLECTE = Path("runtime") / "data" / "economic_collection_lease.json"
BUDGET_FUNDING_S = 3_600


def collecte_en_direct(root: Path, *, maintenant_ms: int | None = None) -> bool:
    """Vrai si le bail de la collecte en direct court encore (ses lanceurs tiennent alors funding et bougies 1 h)."""
    t = int(time.time() * 1000) if maintenant_ms is None else int(maintenant_ms)
    try:
        echeance = json.loads((Path(root) / BAIL_COLLECTE).read_text(encoding="utf-8"))["expires_at_ms"]
        return type(echeance) is int and echeance > t
    except (OSError, ValueError, KeyError, TypeError):
        return False


def commande_des_bougies(root: Path, *, maintenant_ms: int | None = None) -> list[str]:
    """Le passage des bougies de 5 minutes : le MÊME outil que celles du coffre (``backfill_candles_vaults``, source
    REST_BACKFILL_5M), qui allonge son ruban ``runtime/history/candles_5m.jsonl``. Le coffre est figé depuis le 14/12 :
    les juges « gros ordres 8 h » lisent ce ruban après sa fin. Lecture publique (``candleSnapshot``), aucune clé.
    19/12/2026 : sans collecte en direct, aussi le funding horaire et les bougies d'une heure (``collecte_en_direct``)."""
    base = [sys.executable, "-X", "utf8", str(RACINE / "tools" / "backfill_candles_vaults.py"), "--root", str(root)]
    if collecte_en_direct(root, maintenant_ms=maintenant_ms):
        return [*base, "--intervalles", "5m", "--sans-funding", "--budget-s", str(BUDGET_BOUGIES_S)]
    return [*base, "--intervalles", "5m,1h", "--budget-s", str(BUDGET_BOUGIES_S),
            "--budget-funding-s", str(BUDGET_FUNDING_S)]


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        try:  # noqa: SIM105
            flux.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    jobs_connus = JOBS_CONNUS
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--jobs", nargs="+", default=list(jobs_connus), choices=jobs_connus)
    p.add_argument("--max-go-hf", type=float, default=15.0, help="plafond Hugging Face (Chainticks, Hydromancer) par lancement")
    p.add_argument("--max-go-fills", type=float, default=60.0, help="plafond des fills Hydromancer lus par lancement")
    p.add_argument("--max-go-entiers", type=float, default=30.0,
                   help="plafond des jeux gardés entiers (fills Hydromancer, photos ProbioticFarmer), par jeu de jobs")
    p.add_argument("--types-chd", nargs="+", default=None, choices=("orderbook", "trades", "mark_price", "open_interest"),
                   help="types CryptoHFTData demandés (défaut : tous) ; le labo autonome ne prend que mark_price")
    p.add_argument("--max-heures-chd", type=float, default=3.0,
                   help="durée maximale du téléchargement CryptoHFTData sans clé par lancement (60 fichiers par minute)")
    p.add_argument("--max-heures-gionuibk", type=float, default=3.0,
                   help="durée maximale des carnets officiels du 28/07 au 28/09/2025 (gionuibk) par lancement")
    p.add_argument("--max-go-trades", type=float, default=30.0,
                   help="plafond des fills de tous les comptes lus pour en déduire les trades du marché, par lancement")
    a = p.parse_args(argv)
    root = Path(a.racine)
    # 13/12 : CryptoHFTData sans clé (60 fichiers par minute, des jours de téléchargement) et les carnets gionuibk
    # (~500 fichiers de 370 Mo, des heures de calcul) ont chacun SON verrou : ils ne touchent que leur manifeste ; un
    # lancement normal fait tout le reste à côté d'eux.
    autres = [j for j in a.jobs if j not in VERROUS_A_PART]
    verrous: list[Path] = []
    try:
        if autres:
            verrou = root / DOSSIER / "EN_COURS.lock"
            if _prendre_verrou(verrou) is None:
                print(f"  Un téléchargement est déjà en cours ({verrou.as_posix()}) : rien n'est lancé une deuxième "
                      "fois.", flush=True)
                return 2
            verrous.append(verrou)
        for job, nom in VERROUS_A_PART.items():
            if job not in a.jobs:
                continue
            verrou = root / DOSSIER / nom
            if _prendre_verrou(verrou) is None:
                print(f"  « {job} » se télécharge déjà dans un autre lancement ({verrou.as_posix()}) : pas une "
                      "deuxième fois.", flush=True)
                a.jobs = [j for j in a.jobs if j != job]
            else:
                verrous.append(verrou)
        if not a.jobs:
            return 2
        return _main(root, a)
    finally:
        for verrou in verrous:
            verrou.unlink(missing_ok=True)


def _main(root: Path, a: argparse.Namespace) -> int:
    _priorite_basse()
    jour = dt.datetime.now(dt.timezone.utc).date().isoformat()
    rapport: dict[str, Any] = {"debut_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "jobs": {}}
    codes: list[int] = []

    def etape(nom: str, titre: str, fonction: Callable[[], Any]) -> None:
        print(f"\n=== {titre} ===", flush=True)
        t0 = time.time()
        try:
            r = fonction()
            print(f"    {json.dumps(r, ensure_ascii=False, default=dict)[:900]}", flush=True)
            rapport["jobs"][nom] = {"etat": "OK", "resultat": r, "duree_s": round(time.time() - t0, 1)}
        except Exception as e:  # noqa: BLE001 - une source en panne n'arrête pas les autres
            print(f"    [ECHEC] {type(e).__name__}: {e}", flush=True)
            rapport["jobs"][nom] = {"etat": "ECHEC", "erreur": f"{type(e).__name__}: {e}"[:400]}
            codes.append(1)

    with httpx.Client(http2=False) as client:
        if "stats" in a.jobs:
            etape("stats", "Classement de tous les comptes et tous les vaults d'Hyperliquid",
                  lambda: job_stats_hyperliquid(root, client, jour))
        if "contexte" in a.jobs:
            etape("contexte", "Contexte : peur et cupidité, stablecoins, volatilité implicite (DVOL)",
                  lambda: job_contexte(root, client, jour))
        if "binance" in a.jobs:
            def binance() -> dict[str, Any]:
                coins = json.loads((root / "config" / "copy_vault_coins.json").read_text(encoding="utf-8"))["coins"]
                return dict(job_binance(root, client, "metrics", coins, jours_binance()))
            etape("binance", "Binance : intérêt ouvert 5 min et ratios long/short des coins du labo", binance)
        if "chainticks" in a.jobs:
            etape("chainticks", "Chainticks : funding, contextes, intérêt ouvert, liquidations depuis 2023",
                  lambda: {k: dict(v) for k, v in job_hugging_face(root, client, "chainticks", CHAINTICKS[0], CHAINTICKS[1],
                                                                   budget_octets=a.max_go_hf * 1e9).items()})
        if "hydromancer" in a.jobs:
            def reservoir() -> int:
                import ingerer_hydromancer as IH
                return IH.main(["--racine", str(root), "--max-go", str(a.max_go_hf)])
            etape("hydromancer", "Hydromancer : carnets, bougies, photos des comptes, liquidations (fichiers neufs)", reservoir)
        if "fills" in a.jobs:
            def fills() -> dict[str, Any]:
                import hydromancer_fills as HF
                return HF.executer(root, client, budget_octets=a.max_go_fills * 1e9)
            etape("fills", "Hydromancer : fills de TOUS les comptes -> comptes du labo + résumé de chaque compte", fills)
        if "fills_entiers" in a.jobs:
            etape("fills_entiers", "Hydromancer : fills spot, HIP-4, TWAP et journée du krach (entiers)",
                  lambda: {k: dict(v) for k, v in job_hugging_face(root, client, "hydromancer_fills_entiers",
                                                                   DEPOT_HYDROMANCER, HYDROMANCER_FILLS_ENTIERS,
                                                                   budget_octets=a.max_go_entiers * 1e9).items()})
        if "sqd" in a.jobs:     # 13/12/2026 : fills COMPLETS des comptes du labo après la copie figée d'Hydromancer
            def sqd() -> dict[str, Any]:
                import sqd_fills as SQ
                return SQ.executer(root, client, depuis=SQ.DEBUT)
            etape("sqd", "SQD Portal : fills complets des comptes du labo, chaque jour entier depuis le 18/11/2026", sqd)
        if "bougies" in a.jobs:         # 14/12/2026 : bougies de 5 minutes (juges en avant), coffre figé
            def bougies() -> dict[str, Any]:
                import subprocess
                return {"code": subprocess.run(commande_des_bougies(root), check=False).returncode}
            etape("bougies", "Bougies de 5 minutes (API publique d'Hyperliquid, même outil que le coffre)", bougies)
        if "cryptohftdata" in a.jobs:   # 13/12/2026 : carnets, trades et contexte des jours sans collecte
            def chd() -> dict[str, Any]:
                import cryptohftdata_recents as CR
                return CR.executer(root, budget_s=a.max_heures_chd * 3600, types=a.types_chd)
            etape("cryptohftdata", "CryptoHFTData sans clé : carnets, trades, prix de marque et intérêt ouvert des jours "
                  "qui manquent au labo (les plus récents d'abord)", chd)
        if "probioticfarmer" in a.jobs:
            def probiotic() -> dict[str, Any]:
                import hydromancer_fills as HF
                fills = HF.executer(root, client, budget_octets=a.max_go_fills * 1e9, source="probioticfarmer_fills",
                                    depot=DEPOT_PROBIOTIC, prefixe="perp_fills_all", avant=PROBIOTIC_FILLS_AVANT,
                                    licence="MIT (ProbioticFarmer/hyperliquid-augmented-copytrading)")
                entiers = job_hugging_face(root, client, "probioticfarmer", DEPOT_PROBIOTIC, PROBIOTIC_ENTIERS,
                                           budget_octets=a.max_go_entiers * 1e9)
                return {"fills_avant_hydromancer": fills, "entiers": {k: dict(v) for k, v in entiers.items()}}
            etape("probioticfarmer", "ProbioticFarmer : fills d'avant Hydromancer, positions et comptes de CHAQUE jour",
                  probiotic)
        if "trades" in a.jobs:          # 14/12/2026 : trades du marché des jours troués, dérivés exactement des fills
            def trades() -> dict[str, Any]:
                import trades_depuis_fills as TF
                return TF.executer(root, client, budget_octets=a.max_go_trades * 1e9)
            etape("trades", "Trades de tout le marché des jours troués : un par paire de fills (ProbioticFarmer), "
                  "jour rejeté si la règle ne tient pas", trades)
        if "positions_api" in a.jobs:   # 13/12/2026 : sans collecte, la photo du jour = l'ancre de fin des positions
            def photo_api() -> dict[str, Any]:
                import photo_positions_api as PA
                return PA.lancer(root, client)
            etape("positions_api", "Photo des positions de tous les comptes du labo par l'API publique (une par jour, "
                  "lecture seule, au rythme permis)", photo_api)
        if "positions" in a.jobs:       # 13/12/2026 : après les fills et les photos (il en dépend)
            def positions() -> dict[str, Any]:
                import positions_depuis_fills as PDF
                return PDF.executer(root)
            etape("positions", "Positions des jours sans photo : chaîne exacte des fills entre deux photos téléchargées",
                  positions)
        if "gionuibk" in a.jobs:        # 13/12/2026 : carnets officiels des jours d'avant CryptoHFTData (accord Florent)
            def gionuibk() -> dict[str, Any]:
                import gionuibk_carnets as G
                return G.lancer(root, client, budget_s=a.max_heures_gionuibk * 3600)
            etape("gionuibk", "Carnets L2 officiels du 28/07 au 28/09/2025 (copie du S3 Hyperliquid, seule source "
                  "gratuite) : extraits, recompressés, relus identiques", gionuibk)
        if "oxarchive" in a.jobs:       # 16/12/2026 : compte gratuit de Florent ; sans fichier de clé : rien ne part
            def oxarchive() -> dict[str, Any]:
                import oxarchive_liquidations as OX
                return OX.executer(root, client)
            etape("oxarchive", "0xArchive : liquidations Hyperliquid des 30 derniers jours (jours sans aucune source "
                  "d'abord), réponses brutes gardées, jour complet = tous ses symboles validés", oxarchive)
    rapport["fin_utc"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    nom = "RAPPORT.json" if any(j not in VERROUS_A_PART for j in a.jobs) else f"RAPPORT_{'_'.join(a.jobs)}.json"
    _ecrire_atomique(root / DOSSIER / nom, json.dumps(rapport, ensure_ascii=False, indent=1, default=dict).encode("utf-8"))
    print(f"\n  Rapport : {(DOSSIER / nom).as_posix()}", flush=True)
    # 13/12/2026 : chaque lancement finit par la couverture du labo jour par jour (trous et secours) ; lecture seule
    try:
        import couverture_labo as CL
        print("\n=== Couverture du labo jour par jour (coffre + téléchargements validés) ===", flush=True)
        CL.main(["--racine", str(root)])
    except Exception as e:  # noqa: BLE001 - la mesure ne fait jamais échouer les téléchargements
        print(f"  [ATTENTION] couverture non mesurée : {e}", flush=True)
    return 1 if codes else 0


if __name__ == "__main__":
    raise SystemExit(main())
