"""⛔ 10/12/2026 — PONT DU LABO ABANDONNÉ (Florent : « laisse tomber l'idée du pont, revient à la normale »). Plus
branché sur ``coffre_tranches.flux`` ni produit par le Certificateur ; le labo relit les lots du coffre comme avant.
Le branchement retiré est gardé dans ``docs/audit/PONT_DU_LABO_ABANDONNE_20261210.patch``. Ce module reste, inerte.

PONT DU LABO : les lots du coffre rangés par (marché, heure), pour que le labo ne lise que ce qu'il garde (9/12/2026).

DEMANDE DE FLORENT, 9/12/2026 : « au démarrage du labo, le démarrage et la récup des données est vraiment lente, il
faudrait créer un vrai pont avec un flux ultra rapide entre le labo et le coffre fort ».

MESURE DU 9/12 (plan du labo, 79 tranches) : la phase 1 décode 2,56 milliards de lignes pour en garder une petite part ;
une tranche d'une heure prend déjà 1,5 minute, car chaque lot qui la croise est décompressé et décodé EN ENTIER, tous
marchés et toutes heures confondus, et les mêmes lots sont relus d'une tranche à l'autre (fills_forward 6,6 fois,
fills_backfill 12,8 fois, book_l2 6,2 fois).

LE PONT. Pour chaque lot source (identifié par son SHA-256), deux fichiers dans ``derives/pont_du_labo/<famille>/`` :

* ``<sha>.pont`` : des trames zstd indépendantes, une par (marché, heure, segment) ; chacune porte les lignes
  ORIGINALES du lot, octet pour octet, et leur rang dans le lot ;
* ``<sha>.json`` : la table des trames, écrite EN DERNIER (une table présente = un pont complet), avec son contrôle.

La lecture (``preparer``, appelée par ``coffre_tranches.flux``) rend EXACTEMENT ce que ``flux`` rendrait en relisant
le lot : mêmes lignes, même ordre (fusion sur le rang d'origine), mêmes compteurs. Une case d'un marché non voulu est
comptée « hors coin » sans être lue ; une case hors fenêtre, « hors fenêtre » ; une case sans horloge, « sans
horloge ». Les lignes vides ou qui ne sont pas un objet JSON ne sont ni rendues ni comptées par ``flux`` : le pont ne
les range pas.

REFUSER PLUTÔT QUE SE TROMPER. Le pont n'est pas construit si la lecture texte de ``flux`` ne peut pas être reproduite
à l'octet (retour chariot, UTF-8 invalide) ou si le SHA du lot ne correspond pas à l'index. Il n'est pas lu si sa
table est douteuse (schéma, famille, SHA source, contrôle) ou si une trame ne correspond pas à son SHA-256 : ``flux``
relit alors le lot source, comme avant, AVANT d'avoir rendu la moindre ligne. Le pont ne remplace jamais la
vérification du lot lui-même : ``flux`` vérifie toujours le SHA du lot avant de consulter son pont.

Dérivé et reconstructible : seul le Certificateur le dépose (étape 3ter, ``tools/coffre_derives.py``), sous son verrou ;
le labo ne fait que le lire. Rien n'est jamais effacé ; un pont absent ne change que la vitesse, jamais le résultat.
PAPER / lecture seule.
"""
from __future__ import annotations

import functools
import hashlib
import heapq
import json
import os
import sys
import time
from array import array
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from hl_observer.backtesting import coffre_tranches as ct
from hl_observer.datasets.flux_compresse import _charger_zstd, ouvrir_lecture

SCHEMA = "hypersmart.pont_du_labo.v1"
DOSSIER = Path("runtime") / "coffre_certifie" / "derives" / "pont_du_labo"
INDEX_LOCAL = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"
#: Les familles que la phase 1 du labo lit (positions, fills, carnets) : celles qui gagnent à être rangées.
FAMILLES_DU_PONT = ("bbo", "book_l2", "micro_bbo", "micro_l2", "venue_book", "fills_forward", "fills_backfill",
                    "position")
HEURE_MS = 3_600_000
#: Niveau zstd des trames. Mesure du 9/12 sur de vrais lots : à 3, rangées par marché, les trames pèsent 0,74 à 0,92
#: fois le lot source compressé à 9 (les lignes d'un même marché se ressemblent) ; la construction reste rapide.
NIVEAU = 3
#: Mémoire bornée : au-delà, les plus grosses cases partent en trames (plusieurs trames par case sont permises).
OCTETS_EN_ATTENTE_MAX = 192 << 20
#: Ordre des champs d'une trame dans la table (listes plutôt que dictionnaires : table plus petite, lue plus vite).
CHAMPS_CADRE = ("coin", "heure", "t_min", "t_max", "n", "debut", "longueur", "sha256", "brut")
_COIN, _HEURE, _TMIN, _TMAX, _N, _DEBUT, _LONGUEUR, _SHA, _BRUT = range(len(CHAMPS_CADRE))
#: ``flux`` lisait ligne à ligne, mémoire plate ; le pont lit et vérifie ses trames AVANT la première ligne rendue (pour
#: qu'un repli ne rende jamais une ligne deux fois). Au-delà de ce volume décompressé pour UN lot, on garde la lecture
#: en flux du lot source : même résultat, même mémoire qu'avant. Les tranches du labo en sont très loin.
PLAFOND_OCTETS_LUS = 256 << 20
_BLOC = 8 << 20
#: Tables gardées en mémoire dans un processus (les tranches voisines relisent les mêmes lots).
MAX_TABLES_EN_CACHE = 256
MEMOIRE_PAR_TRAVAILLEUR_GO = 1.0

_TABLES: OrderedDict[tuple[str, int, int], dict[str, Any] | None] = OrderedDict()
_STATS: Counter[str] = Counter()


# ───────────────────────────── règles d'horloge sous lesquelles un pont est rangé (10/12/2026) ──────────────────────────
# Le pont décide SANS les lire qu'une case est « hors fenêtre » ou « sans horloge », avec les horloges du jour du
# rangement. Si les règles du coffre changent (horloge primaire, replis, ``_entier``, ``instant_de``), un vieux pont
# rendrait autre chose que la lecture directe (mesuré en test : une liste vide au lieu de milliers de lignes). Chaque
# table porte donc ses règles ; une table rangée sous d'autres règles que celles d'aujourd'hui n'est plus lue (relecture
# du lot source) et elle est rangée à nouveau au passage suivant du Certificateur.
@functools.lru_cache(maxsize=64)
def _empreinte_source(fonction: Callable[..., Any]) -> str:
    import inspect

    return hashlib.sha256(inspect.getsource(fonction).encode("utf-8")).hexdigest()


def regles_d_horloge(famille: str) -> dict[str, Any]:
    return {"horloge": ct.horloge_de(famille), "replis": list(ct.HORLOGES_DE_REPLI.get(str(famille), ())),
            "entier": _empreinte_source(ct._entier), "instant_de": _empreinte_source(ct.instant_de)}


#: Les règles des 9-10/12/2026, figées : les tables rangées avant le champ ``regles`` l'ont été sous elles.
_ENTIER_10_12 = "c3ef5f2c2b9fc599ff955025e7b1acfa03bf14983f4db169a0dc15c28e0d5f7e"
_INSTANT_DE_10_12 = "19a9c06dd2f28d7554454b6a288a38bf512c0b247ccbfbc2bb23df8178d0e450"
REGLES_SANS_CHAMP: dict[str, dict[str, Any]] = {
    famille: {"horloge": horloge, "replis": [], "entier": _ENTIER_10_12, "instant_de": _INSTANT_DE_10_12}
    for famille, horloge in (("bbo", "recv_wall_ts_ms"), ("book_l2", "exchange_ts_ms"), ("micro_bbo", "ts_ms"),
                             ("micro_l2", "ts_ms"), ("venue_book", "snapshot_ts_ms"), ("fills_forward", "ts_ms"),
                             ("fills_backfill", "ts_ms"), ("position", "received_at_ms"))
}


def _regles_a_jour(contenu: Mapping[str, Any], famille: str) -> bool:
    return contenu.get("regles", REGLES_SANS_CHAMP.get(famille)) == regles_d_horloge(famille)


class PontRefuse(Exception):
    """Ce lot ne peut pas être rangé (ou relu) à l'identique : on garde la lecture du lot source."""


def statistiques() -> dict[str, int]:
    """Ce que le pont a servi dans ce processus (lots lus par le pont, trames lues et sautées, refus)."""
    return {"lots_lus_par_le_pont": 0, "trames_lues": 0, "trames_sautees": 0, "ponts_ignores": 0,
            "lots_trop_gros_pour_le_pont": 0, **_STATS}


def remettre_les_statistiques() -> None:
    _STATS.clear()


def oublier() -> None:
    """Vide le cache des tables de ce processus (après une reconstruction, ou dans les tests)."""
    _TABLES.clear()


def chemins(racine: str | Path, famille: str, source_sha256: str) -> tuple[Path, Path]:
    base = Path(racine) / DOSSIER / str(famille)
    return base / f"{source_sha256}.pont", base / f"{source_sha256}.json"


# ─────────────────────────────── zstd (bibliothèque standard, ou zstandard avant 3.14) ───────────────────────────────
def _compresser(donnees: bytes) -> bytes:
    zstd, standard = _charger_zstd()
    if standard:
        return zstd.compress(donnees, level=NIVEAU)
    return zstd.ZstdCompressor(level=NIVEAU).compress(donnees)


def _decompresser(donnees: bytes) -> bytes:
    zstd, standard = _charger_zstd()
    if standard:
        return zstd.decompress(donnees)
    return zstd.ZstdDecompressor().decompress(donnees)


def _rangs_en_octets(rangs: list[int]) -> bytes:
    a = array("Q", rangs)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def _rangs_depuis_octets(donnees: bytes) -> array:
    a = array("Q")
    a.frombytes(donnees)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def _controle(contenu: Mapping[str, Any]) -> str:
    sans = {k: v for k, v in contenu.items() if k != "controle"}
    return hashlib.sha256(json.dumps(sans, sort_keys=True, ensure_ascii=True).encode("ascii")).hexdigest()


def _sha256_fichier(chemin: Path) -> str:
    h = hashlib.sha256()
    with chemin.open("rb") as fh:
        for bloc in iter(lambda: fh.read(4 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


# ─────────────────────────────────────────────── construction ───────────────────────────────────────────────
def _lignes_en_octets(chemin: Path) -> Iterator[bytes]:
    """Les lignes du lot, EXACTEMENT celles de la lecture texte de ``flux`` (``newline=None`` : fins de ligne
    universelles — « \\r\\n », « \\r » seul et « \\n » coupent la ligne, sans rester dedans).

    10/12/2026 : le premier rangement complet refusait 4 364 lots sur 12 431 (35 %), tous écrits avec des fins de ligne
    Windows. En UTF-8, ``\\r`` et ``\\n`` ne font jamais partie d'un caractère de plusieurs octets : traduire au niveau
    des octets (« \\r\\n » puis « \\r » en « \\n ») donne les mêmes lignes que le décodage texte. Un ``\\r`` en fin de bloc
    attend le bloc suivant (il peut être la moitié d'un « \\r\\n »)."""
    reste = b""
    with ouvrir_lecture(chemin, "rb") as fh:
        while True:
            bloc = fh.read(_BLOC)
            if not bloc:
                break
            bloc = reste + bloc
            suspendu = b""
            if bloc.endswith(b"\r"):
                bloc, suspendu = bloc[:-1], b"\r"
            if b"\r" in bloc:
                bloc = bloc.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            morceaux = bloc.split(b"\n")
            reste = morceaux.pop() + suspendu
            yield from morceaux
    if reste.endswith(b"\r"):           # un « \r » final termine la dernière ligne, comme en lecture texte
        yield reste[:-1]
    elif reste:
        yield reste


def _ranger(source: Path, famille: str, sortie_pont: Path) -> dict[str, Any]:
    """Écrit les trames dans ``sortie_pont`` ; rend la table (sans contrôle)."""
    cases: dict[tuple[str, int | None], tuple[list[int], list[bytes], list[int], list[int]]] = {}
    attente = 0
    cadres: list[list[Any]] = []
    total = vides = invalides = 0

    def ecrire(fh, cle: tuple[str, int | None]) -> None:
        nonlocal attente
        rangs, lignes, instants, taille = cases.pop(cle)
        brut = _rangs_en_octets(rangs) + b"\n".join(lignes)
        donnees = _compresser(brut)
        debut = fh.tell()
        fh.write(donnees)
        attente -= taille[0]
        cadres.append([cle[0], cle[1], min(instants) if instants else None, max(instants) if instants else None,
                       len(rangs), debut, len(donnees), hashlib.sha256(donnees).hexdigest(), len(brut)])

    with sortie_pont.open("wb") as fh:
        for rang, brut in enumerate(_lignes_en_octets(source)):
            total += 1
            try:
                texte = brut.decode("utf-8")
            except UnicodeDecodeError as erreur:
                raise PontRefuse(f"UTF-8 invalide à la ligne {rang} : flux échouerait aussi") from erreur
            if not texte.strip():
                vides += 1
                continue
            try:
                ligne = json.loads(texte)
            except ValueError:
                invalides += 1
                continue
            if not isinstance(ligne, dict):
                invalides += 1
                continue
            instant = ct.instant_de(ligne, famille)
            cle = (str(ligne.get("coin") or ""), None if instant is None else instant // HEURE_MS)
            case = cases.get(cle)
            if case is None:
                case = cases[cle] = ([], [], [], [0])
            case[0].append(rang)
            case[1].append(brut)
            if instant is not None:
                case[2].append(instant)
            case[3][0] += len(brut)
            attente += len(brut)
            if attente > OCTETS_EN_ATTENTE_MAX:
                for grosse in sorted(cases, key=lambda k: -cases[k][3][0])[: max(1, len(cases) // 4)]:
                    ecrire(fh, grosse)
        for cle in list(cases):
            ecrire(fh, cle)
        fh.flush()
        os.fsync(fh.fileno())
        octets = fh.tell()
    return {"schema": SCHEMA, "famille": famille, "heure_ms": HEURE_MS, "champs_cadre": list(CHAMPS_CADRE),
            "lignes": total, "vides": vides, "invalides": invalides, "rangees": total - vides - invalides,
            "pont_octets": octets, "cadres": cadres}


def construire(racine: str | Path, entree: Mapping[str, Any]) -> dict[str, Any]:
    """Construit le pont d'UN lot de l'index. Statuts : CONSTRUIT, DEJA_LA, REFUSE (avec motif), HORS_PONT."""
    racine = Path(racine)
    famille = str(entree.get("famille") or "")
    rel = str(entree.get("shard") or "")
    sha = entree.get("sha256")
    if famille not in FAMILLES_DU_PONT:
        return {"statut": "HORS_PONT", "shard": rel}
    if not isinstance(sha, str) or len(sha) != 64:
        return {"statut": "REFUSE", "shard": rel, "motif": "SHA absent de l'index"}
    pont, table = chemins(racine, famille, sha)
    if lire_table(racine, famille, sha, cache=False) is not None and pont.exists():
        return {"statut": "DEJA_LA", "shard": rel}
    source = (racine / rel).resolve()
    try:
        source.relative_to(racine.resolve())
    except ValueError:
        return {"statut": "REFUSE", "shard": rel, "motif": "lot hors du coffre"}
    if not source.is_file():
        return {"statut": "REFUSE", "shard": rel, "motif": "lot absent du disque"}
    debut = time.monotonic()
    avant = source.stat()
    if _sha256_fichier(source) != sha:
        return {"statut": "REFUSE", "shard": rel, "motif": "SHA du lot différent de l'index"}
    pont.parent.mkdir(parents=True, exist_ok=True)
    tmp_pont = pont.with_name(pont.name + ".tmp")
    tmp_table = table.with_name(table.name + ".tmp")
    try:
        contenu = _ranger(source, famille, tmp_pont)
        apres = source.stat()
        if (apres.st_mtime_ns, apres.st_size) != (avant.st_mtime_ns, avant.st_size):
            raise PontRefuse("le lot a changé pendant le rangement")
        contenu["source_sha256"] = sha
        contenu["source_shard"] = rel
        contenu["regles"] = regles_d_horloge(famille)
        contenu["construit_ms"] = int(time.time() * 1000)
        contenu["controle"] = _controle(contenu)
        os.replace(tmp_pont, pont)
        tmp_table.write_text(json.dumps(contenu, ensure_ascii=True, separators=(",", ":")), encoding="ascii")
        os.replace(tmp_table, table)
    except (PontRefuse, OSError, ValueError) as erreur:
        for t in (tmp_pont, tmp_table):          # nos propres fichiers inachevés, jamais une donnée du coffre
            t.unlink(missing_ok=True)
        return {"statut": "REFUSE", "shard": rel, "motif": f"{type(erreur).__name__}: {erreur}"}
    _TABLES.pop(_cle_cache(table), None)
    return {"statut": "CONSTRUIT", "shard": rel, "famille": famille, "lignes": contenu["rangees"],
            "trames": len(contenu["cadres"]), "octets_source": avant.st_size, "octets_pont": contenu["pont_octets"],
            "duree_s": round(time.monotonic() - debut, 2), "table": contenu}


def _construire_un(racine: str, entree: dict[str, Any]) -> dict[str, Any]:
    """Pour un processus travailleur : le bilan sans la table (rien de lourd ne repasse par le tube)."""
    bilan = construire(racine, entree)
    bilan.pop("table", None)
    return bilan


def _memoire_libre_go() -> float | None:
    try:
        import psutil
    except ImportError:
        return None
    return psutil.virtual_memory().available / 1024 ** 3


def construire_les_manquants(racine: str | Path, *, dire: Callable[[str], None] = print, travailleurs: int | None = None,
                             memoire_min_go: float = 3.0, budget_fin: float | None = None) -> dict[str, Any]:
    """Range tous les lots des familles du pont qui n'ont pas encore de pont valide (incrémental, mémoire d'abord)."""
    racine = Path(racine)
    bilan: dict[str, Any] = {"construits": 0, "deja_la": 0, "refuses": 0, "hors_pont": 0, "octets_source": 0,
                             "octets_pont": 0, "motifs_refus": {}, "arret": None}
    debut = time.monotonic()
    try:
        brut = json.loads((racine / INDEX_LOCAL).read_text(encoding="utf-8"))
    except (OSError, ValueError) as erreur:
        bilan["arret"] = f"index illisible : {erreur}"
        return bilan
    tous = brut.get("shards") or brut.get("entrees") or []
    if isinstance(tous, dict):
        tous = list(tous.values())
    a_faire: list[dict[str, Any]] = []
    for entree in tous:
        if not isinstance(entree, Mapping) or str(entree.get("famille") or "") not in FAMILLES_DU_PONT:
            bilan["hors_pont"] += 1
            continue
        sha = entree.get("sha256")
        if isinstance(sha, str) and len(sha) == 64 and lire_table(racine, str(entree["famille"]), sha, cache=False) \
                is not None and chemins(racine, str(entree["famille"]), sha)[0].exists():
            bilan["deja_la"] += 1
            continue
        a_faire.append(dict(entree))
    a_faire.sort(key=lambda e: -int(e.get("ts_max_ms") or 0))      # le plus récent d'abord : le labo le lit d'abord
    dire(f"   pont du labo : {bilan['deja_la']} lot(s) déjà rangé(s), {len(a_faire)} à ranger")
    motifs: Counter[str] = Counter()

    def compter(b: Mapping[str, Any]) -> None:
        if b["statut"] == "CONSTRUIT":
            bilan["construits"] += 1
            bilan["octets_source"] += int(b.get("octets_source") or 0)
            bilan["octets_pont"] += int(b.get("octets_pont") or 0)
        elif b["statut"] == "DEJA_LA":
            bilan["deja_la"] += 1
        elif b["statut"] == "HORS_PONT":
            bilan["hors_pont"] += 1
        else:
            bilan["refuses"] += 1
            motifs[str(b.get("motif") or "?").split(":")[0]] += 1

    def arreter() -> str | None:
        if budget_fin is not None and time.monotonic() > budget_fin:
            return "budget atteint : la suite au passage suivant"
        libre = _memoire_libre_go()
        if libre is not None and libre < memoire_min_go:
            return f"mémoire libre {libre:.1f} Go < {memoire_min_go} Go : la suite au passage suivant"
        return None

    libre = _memoire_libre_go()
    if travailleurs is None:
        par_coeurs = max(1, (os.cpu_count() or 2) // 2)
        par_memoire = max(1, int(((libre or 4.0) - memoire_min_go) // MEMOIRE_PAR_TRAVAILLEUR_GO))
        travailleurs = max(1, min(6, par_coeurs, par_memoire))
    faits = 0
    dernier_mot = time.monotonic()
    if travailleurs <= 1 or len(a_faire) <= 1:
        for entree in a_faire:
            if (raison := arreter()) is not None:
                bilan["arret"] = raison
                break
            compter(_construire_un(str(racine), entree))
            faits += 1
            if time.monotonic() - dernier_mot > 30:
                dernier_mot = time.monotonic()
                dire(f"   pont du labo : {faits}/{len(a_faire)} lot(s) traités")
    else:
        from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait

        restants = list(a_faire)
        with ProcessPoolExecutor(max_workers=travailleurs) as pool:
            en_cours = set()
            while restants or en_cours:
                while restants and len(en_cours) < travailleurs and bilan["arret"] is None:
                    if (raison := arreter()) is not None:
                        bilan["arret"] = raison
                        break
                    en_cours.add(pool.submit(_construire_un, str(racine), restants.pop(0)))
                if not en_cours:
                    break
                finis, en_cours = wait(en_cours, return_when=FIRST_COMPLETED)
                for f in finis:
                    try:
                        compter(f.result())
                    except Exception as erreur:  # noqa: BLE001 - un lot en échec n'arrête pas les autres
                        compter({"statut": "REFUSE", "motif": f"{type(erreur).__name__}: {erreur}"})
                    faits += 1
                if time.monotonic() - dernier_mot > 30:
                    dernier_mot = time.monotonic()
                    dire(f"   pont du labo : {faits}/{len(a_faire)} lot(s) traités ({travailleurs} travailleurs)")
                if bilan["arret"] is not None:
                    restants = []
    bilan["motifs_refus"] = dict(motifs)
    bilan["travailleurs"] = travailleurs
    bilan["duree_s"] = round(time.monotonic() - debut, 1)
    dire(f"   pont du labo : {bilan['construits']} lot(s) rangé(s), {bilan['deja_la']} déjà là, {bilan['refuses']} "
         f"refusé(s) (relus depuis la source, comme avant) en {bilan['duree_s']} s"
         + (f" ; {bilan['arret']}" if bilan["arret"] else ""))
    return bilan


# ─────────────────────────────────────────────── lecture ───────────────────────────────────────────────
def _cle_cache(table: Path) -> tuple[str, int, int]:
    try:
        st = table.stat()
    except OSError:
        return (str(table), -1, -1)
    return (str(table), st.st_mtime_ns, st.st_size)


def lire_table(racine: str | Path, famille: str, source_sha256: str, *, cache: bool = True) -> dict[str, Any] | None:
    """La table du pont de ce lot si elle est saine (schéma, famille, SHA source, contrôle), sinon None."""
    _pont, table = chemins(racine, famille, source_sha256)
    cle = _cle_cache(table)
    if cle[1] < 0:
        return None
    if cache and cle in _TABLES:
        _TABLES.move_to_end(cle)
        contenu = _TABLES[cle]
        return contenu if contenu is not None and _regles_a_jour(contenu, famille) else None
    try:
        contenu = json.loads(table.read_text(encoding="ascii"))
    except (OSError, ValueError):
        contenu = None
    if not (isinstance(contenu, dict) and contenu.get("schema") == SCHEMA and contenu.get("famille") == famille
            and contenu.get("source_sha256") == source_sha256 and contenu.get("heure_ms") == HEURE_MS
            and contenu.get("champs_cadre") == list(CHAMPS_CADRE) and isinstance(contenu.get("cadres"), list)
            and contenu.get("controle") == _controle(contenu)):
        contenu = None
    if cache:
        _TABLES[cle] = contenu
        while len(_TABLES) > MAX_TABLES_EN_CACHE:
            _TABLES.popitem(last=False)
    if contenu is not None and not _regles_a_jour(contenu, famille):
        return None
    return contenu


def preparer(racine: str | Path, famille: str, source_sha256: str, *, voulus: set[str] | None,
             debut_ms: int | None, fin_ms: int | None,
             ) -> tuple[dict[str, int], Callable[[dict[str, Any]], Iterator[dict[str, Any]]]] | None:
    """(compteurs à ajouter, générateur des lignes à rendre — il compte lui-même les lignes hors fenêtre des trames
    lues dans les compteurs qu'on lui passe) comme ``flux`` les produirait pour ce lot, ou None s'il faut relire le
    lot source (pas de pont, pont douteux, trame abîmée). Toutes les trames utiles sont lues et vérifiées ICI, avant
    qu'une seule ligne soit rendue : un repli ne rend jamais une ligne deux fois."""
    if famille not in FAMILLES_DU_PONT:
        return None
    contenu = lire_table(racine, famille, source_sha256)
    if contenu is None:
        if chemins(racine, famille, source_sha256)[1].exists():
            _STATS["ponts_ignores"] += 1
        return None
    debut = None if debut_ms is None else int(debut_ms)
    fin = None if fin_ms is None else int(fin_ms)
    plus = {"lignes_hors_coin": 0, "lignes_sans_horloge": 0, "lignes_hors_fenetre": 0}
    a_lire: list[list[Any]] = []
    for cadre in contenu["cadres"]:
        if voulus is not None and cadre[_COIN] not in voulus:
            plus["lignes_hors_coin"] += cadre[_N]
        elif cadre[_HEURE] is None:
            plus["lignes_sans_horloge"] += cadre[_N]
        elif (debut is not None and cadre[_TMAX] < debut) or (fin is not None and cadre[_TMIN] > fin):
            plus["lignes_hors_fenetre"] += cadre[_N]
        else:
            a_lire.append(cadre)
    if sum(cadre[_BRUT] for cadre in a_lire) > PLAFOND_OCTETS_LUS:
        _STATS["lots_trop_gros_pour_le_pont"] += 1
        return None
    a_lire.sort(key=lambda c: c[_DEBUT])
    suites = []
    pont = chemins(racine, famille, source_sha256)[0]
    try:
        with pont.open("rb") as fh:
            for cadre in a_lire:
                fh.seek(cadre[_DEBUT])
                donnees = fh.read(cadre[_LONGUEUR])
                if len(donnees) != cadre[_LONGUEUR] or hashlib.sha256(donnees).hexdigest() != cadre[_SHA]:
                    raise PontRefuse("trame abîmée")
                brut = _decompresser(donnees)
                if len(brut) != cadre[_BRUT]:
                    raise PontRefuse("trame incohérente")
                n = cadre[_N]
                rangs = _rangs_depuis_octets(brut[: 8 * n])
                lignes = brut[8 * n:].split(b"\n")
                if len(rangs) != n or len(lignes) != n:
                    raise PontRefuse("trame incohérente")
                suites.append(zip(rangs, lignes, strict=True))
    except Exception:  # noqa: BLE001 - toute surprise = relire le lot source, jamais une ligne fausse
        _STATS["ponts_ignores"] += 1
        return None
    _STATS["lots_lus_par_le_pont"] += 1
    _STATS["trames_lues"] += len(a_lire)
    _STATS["trames_sautees"] += len(contenu["cadres"]) - len(a_lire)

    def lignes(compteurs: dict[str, Any]) -> Iterator[dict[str, Any]]:
        for _rang, brut in heapq.merge(*suites):
            ligne = json.loads(brut.decode("utf-8"))
            instant = ct.instant_de(ligne, famille)
            if instant is None:              # impossible sous les mêmes règles ; compté comme ``flux`` le compterait
                compteurs["lignes_sans_horloge"] += 1
                continue
            if (debut is not None and instant < debut) or (fin is not None and instant > fin):
                compteurs["lignes_hors_fenetre"] += 1
                continue
            yield ligne

    return plus, lignes
