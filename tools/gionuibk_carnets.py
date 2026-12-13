"""Carnets L2 OFFICIELS d'Hyperliquid du 28/07 au 28/09/2025 : la seule source gratuite de ces jours.

Source : Hugging Face ``gionuibk/hyperliquidL2Book-v2`` = copie du S3 ``hyperliquid-archive``
(``market_data/AAAAMMJJ/H/l2Book/COIN.lz4``, une photo du carnet par ligne JSON), rangée en 5 597 Parquet de 1 000
objets (``key``, ``blob``), jours mélangés d'un fichier à l'autre. CryptoHFTData ne commence que le 29/09/2025.
Accord de Florent le 13/12/2026 (« il faut tout avoir, il faut les compresser en amont ») ; licence NON indiquée sur
Hugging Face : écrit au registre et à chaque entrée du manifeste. PAPER / LECTURE SEULE, rien de payant.

1. INDEX : le pied de chaque Parquet (statistiques min/max de ``key``), puis la SEULE colonne ``key`` des fichiers qui
   recoupent la fenêtre (requêtes de plage) : on sait exactement quels objets existent pour chaque jour, sans
   télécharger un seul blob. Gardé avec l'empreinte de chaque fichier : relancer ne relit rien.
2. EXTRACTION, un fichier source à la fois : empreinte publiée (LFS) vérifiée au fil de l'eau ; chaque objet de la
   fenêtre est décompressé (le JSON exact du S3), recompressé zstd 15 longue distance (13/12, mesuré sur des carnets
   vivants : 68 % du lz4 d'origine ; colonnes Parquet : 68 % aussi, donc le JSON exact est gardé), et relu identique
   (SHA-256 du JSON). Un Parquet par fichier source (écrit à part puis renommé), relu EN ENTIER avant que le fichier
   source téléchargé soit retiré ; ses objets hors fenêtre restent sur Hugging Face. L'empreinte du lz4 d'origine
   (l'objet S3) est gardée avec chaque objet.
3. COUVERTURE : un jour est complet quand TOUS ses objets indexés sont extraits et relus (``JOURS.json``).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import shutil
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

sys.path[:0] = [str(Path(__file__).resolve().parent)]
import telecharger_donnees as TD  # noqa: E402

SOURCE = "gionuibk_carnets"
DEPOT = "gionuibk/hyperliquidL2Book-v2"
PREFIXE = "data/market_data"
DEBUT, FIN = "2025-07-28", "2025-09-28"
NIVEAU, FENETRE_LOG = 15, 27            # 2^27 = 128 Mo : la plus grande fenêtre que tout lecteur zstd ouvre d'office
RESERVE_GO = 30.0
LICENCE = ("licence non indiquée sur Hugging Face ; téléchargé avec l'accord de Florent du 13/12/2026 "
           "(« il faut tout avoir ») pour la seule fenêtre sans autre source gratuite")
INDEX, JOURS = "INDEX.json", "JOURS.json"
SCHEMA = pa.schema([("cle", pa.string()), ("jour", pa.string()), ("heure", pa.int8()), ("coin", pa.string()),
                    ("sha256_lz4", pa.string()), ("octets_lz4", pa.int64()), ("sha256_json", pa.string()),
                    ("octets_json", pa.int64()), ("json_zstd", pa.binary())])


def decouper_cle(cle: str) -> tuple[str, int, str, str] | None:
    """``market_data/20250814/11/l2Book/ME.lz4`` -> (``2025-08-14``, 11, ``l2Book``, ``ME``) ; ``None`` sinon."""
    p = str(cle).split("/")
    if len(p) < 5 or p[0] != "market_data" or len(p[1]) != 8 or not p[1].isdigit() or not p[2].isdigit() \
            or not p[-1].endswith(".lz4"):
        return None
    return f"{p[1][:4]}-{p[1][4:6]}-{p[1][6:]}", int(p[2]), p[3], "/".join(p[4:])[:-4]


def dans_fenetre(cle: str, debut: str, fin: str) -> bool:
    d = decouper_cle(cle)
    return d is not None and debut <= d[0] <= fin


class _Distant(io.RawIOBase):
    """Fichier distant lu par plages : pyarrow n'en demande que le pied et les colonnes voulues."""

    def __init__(self, lire: Callable[[int, int], bytes], taille: int):
        self.lire, self.taille, self.pos = lire, taille, 0

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, off: int, whence: int = 0) -> int:
        self.pos = off if whence == 0 else (self.pos + off if whence == 1 else self.taille + off)
        return self.pos

    def readinto(self, b: Any) -> int:
        n = min(len(b), self.taille - self.pos)
        if n <= 0:
            return 0
        d = self.lire(self.pos, self.pos + n - 1)
        b[: len(d)] = d
        self.pos += len(d)
        return len(d)


def _texte(v: Any) -> str:
    return v.decode("utf-8") if isinstance(v, bytes) else str(v)


def _bornes_et_cles(lire: Callable[[int, int], bytes], taille: int, debut: str, fin: str) -> dict[str, Any]:
    pf = pq.ParquetFile(_Distant(lire, taille))             # sans tampon : chaque lecture = la plage exacte voulue
    i = pf.schema_arrow.get_field_index("key")
    mins, maxs = [], []
    for g in range(pf.metadata.num_row_groups):
        s = pf.metadata.row_group(g).column(i).statistics
        if s is None or not s.has_min_max:
            mins, maxs = ["market_data/00000000"], ["market_data/99999999"]   # sans statistiques : lire les clés
            break
        mins.append(_texte(s.min))
        maxs.append(_texte(s.max))
    bas, haut = min(mins), max(maxs)
    # bornes en AAAAMMJJ : la clé commence par market_data/AAAAMMJJ/
    recoupe = bas[12:20] <= fin.replace("-", "") and haut[12:20] >= debut.replace("-", "")
    cles = [c for c in pf.read(columns=["key"]).column("key").to_pylist() if dans_fenetre(c, debut, fin)] \
        if recoupe else []
    return {"min": bas, "max": haut, "objets": pf.metadata.num_rows, "cles": cles}


def _chemin(root: Path, *parts: str) -> Path:
    return Path(root) / TD.DOSSIER / SOURCE / Path(*parts)


def _lire_json(p: Path, defaut: Any) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaut


def _ecrire_json(p: Path, d: Any) -> None:
    TD._ecrire_atomique(p, json.dumps(d, ensure_ascii=False, indent=0).encode("utf-8"))


def indexer(root: Path, *, lister: Callable[[], list[dict[str, Any]]],
            ouvrir: Callable[[str, int], Callable[[int, int], bytes]], debut: str = DEBUT, fin: str = FIN,
            afficher: Callable[[str], None] = lambda s: None) -> dict[str, Any]:
    cible = _chemin(root, INDEX)
    index = _lire_json(cible, {})
    if index.get("debut") != debut or index.get("fin") != fin:
        index = {"debut": debut, "fin": fin, "fichiers": {}}
    fichiers = [f for f in lister() if str(f.get("path", "")).endswith(".parquet")]
    a_lire = [f for f in fichiers if (index["fichiers"].get(f["path"]) or {}).get("oid") != (f.get("lfs") or {}).get("oid")]
    t0, n = time.monotonic(), 0
    for f in a_lire:
        e = _bornes_et_cles(ouvrir(f["path"], int(f["size"])), int(f["size"]), debut, fin)
        index["fichiers"][f["path"]] = {"oid": (f.get("lfs") or {}).get("oid"), "taille": int(f["size"]), **e}
        n += 1
        if n % 100 == 0:
            _ecrire_json(cible, index)
            afficher(f"    index : {n}/{len(a_lire)} fichiers lus ({time.monotonic() - t0:.0f} s)")
    if a_lire or not cible.is_file():
        _ecrire_json(cible, index)
    return index


def _un_objet(cle: str, blob: bytes) -> dict[str, Any]:
    import lz4.frame
    from compression import zstd
    try:
        brut = lz4.frame.decompress(blob)
    except Exception:  # noqa: BLE001 - objet illisible à la source : nommé, jamais inventé
        return {"cle": cle, "illisible": True}
    options = {zstd.CompressionParameter.compression_level: NIVEAU,
               zstd.CompressionParameter.enable_long_distance_matching: 1,
               zstd.CompressionParameter.window_log: FENETRE_LOG}
    comp = zstd.ZstdCompressor(options=options).compress(brut, mode=zstd.ZstdCompressor.FLUSH_FRAME)
    sha = hashlib.sha256(brut).hexdigest()
    if hashlib.sha256(zstd.decompress(comp)).hexdigest() != sha:
        raise ValueError(f"RECOMPRESSION_DIFFERENTE:{cle}")
    jour, heure, _, coin = decouper_cle(cle)
    return {"cle": cle, "jour": jour, "heure": heure, "coin": coin, "sha256_lz4": hashlib.sha256(blob).hexdigest(),
            "octets_lz4": len(blob), "sha256_json": sha, "octets_json": len(brut), "json_zstd": comp}


def _relire(chemin: Path, attendus: dict[str, str]) -> None:
    """Relit TOUT le Parquet écrit : mêmes clés, et chaque JSON décompressé a l'empreinte d'origine."""
    from compression import zstd
    vus: dict[str, str] = {}
    f = pq.ParquetFile(chemin)
    for g in range(f.metadata.num_row_groups):
        t = f.read_row_group(g, columns=["cle", "sha256_json", "json_zstd"])
        for cle, sha, blob in zip(t.column("cle").to_pylist(), t.column("sha256_json").to_pylist(),
                                  t.column("json_zstd").to_pylist()):
            if hashlib.sha256(zstd.decompress(blob)).hexdigest() != sha or attendus.get(cle) != sha:
                raise ValueError(f"RELU_DIFFERENT:{cle}")
            vus[cle] = sha
    if vus != attendus:
        raise ValueError(f"RELU_INCOMPLET:{len(vus)}/{len(attendus)}")


def extraire(source: Path, cles: list[str], sortie: Path, *, travailleurs: int = 4) -> dict[str, Any]:
    """Objets ``cles`` du Parquet ``source`` -> ``sortie`` (relu en entier). Rend le bilan, jamais de sortie partielle."""
    voulues = set(cles)
    f = pq.ParquetFile(source)
    lignes: list[dict[str, Any]] = []
    illisibles: list[str] = []
    with ThreadPoolExecutor(max_workers=max(1, travailleurs)) as pool:
        for g in range(f.metadata.num_row_groups):
            t = f.read_row_group(g, columns=["key", "blob"])
            k, b = t.column("key").to_pylist(), t.column("blob")
            pris = [(k[i], b[i].as_py()) for i in range(len(k)) if k[i] in voulues]
            del t, b
            for r in pool.map(lambda x: _un_objet(*x), pris):
                (illisibles.append(r["cle"]) if r.get("illisible") else lignes.append(r))
    lignes.sort(key=lambda r: (r["jour"], r["heure"], r["coin"]))
    tmp = sortie.with_name(sortie.name + ".tmp")
    sortie.parent.mkdir(parents=True, exist_ok=True)
    try:
        table = pa.Table.from_pylist(lignes, schema=SCHEMA)
        pq.write_table(table, tmp, compression={c: ("none" if c == "json_zstd" else "zstd") for c in SCHEMA.names},
                       use_dictionary=["jour", "coin"], row_group_size=256)
        del table
        _relire(tmp, {r["cle"]: r["sha256_json"] for r in lignes})
        os.replace(tmp, sortie)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()
    jours: dict[str, int] = {}
    for r in lignes:
        jours[r["jour"]] = jours.get(r["jour"], 0) + 1
    return {"objets": len(lignes), "illisibles": sorted(illisibles), "jours": dict(sorted(jours.items())),
            "octets_lz4": sum(r["octets_lz4"] for r in lignes), "octets_json": sum(r["octets_json"] for r in lignes)}


def _ecrire_jours(root: Path, index: dict[str, Any]) -> dict[str, Any]:
    attendus: dict[str, int] = {}
    for e in index["fichiers"].values():
        for c in e.get("cles") or []:
            j = decouper_cle(c)[0]
            attendus[j] = attendus.get(j, 0) + 1
    extraits: dict[str, int] = {}
    for m in TD.manifeste(root, SOURCE)["fichiers"].values():
        if m.get("statut") == TD.VALIDE:
            for j, n in (m.get("jours") or {}).items():
                extraits[j] = extraits.get(j, 0) + int(n)
    jours = {j: {"attendus": n, "extraits": extraits.get(j, 0), "complet": extraits.get(j, 0) == n}
             for j, n in sorted(attendus.items())}
    d = {"debut": index["debut"], "fin": index["fin"], "jours": jours,
         "maj_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    _ecrire_json(_chemin(root, JOURS), d)
    return d


def jours_complets(root: Path) -> set[str]:
    d = _lire_json(_chemin(root, JOURS), {})
    return {j for j, e in (d.get("jours") or {}).items() if e.get("complet") and e.get("attendus")}


def executer(root: Path, *, lister: Callable[[], list[dict[str, Any]]],
             ouvrir: Callable[[str, int], Callable[[int, int], bytes]],
             telecharger: Callable[[str, Path], tuple[str, int]], disque_libre: Callable[[], float],
             debut: str = DEBUT, fin: str = FIN, reserve_go: float = RESERVE_GO, max_fichiers: int | None = None,
             budget_s: float | None = None, travailleurs: int = 4,
             afficher: Callable[[str], None] = lambda s: None) -> dict[str, Any]:
    root = Path(root)
    t0 = time.monotonic()
    compte = {"fichiers_extraits": 0, "objets_extraits": 0, "refuses": 0, "deja_faits": 0, "octets_lz4": 0,
              "octets_gardes": 0, "arret": None}
    for f in _chemin(root, "sources").glob("*"):                   # restes d'une fenêtre fermée en plein travail
        with contextlib.suppress(OSError):
            f.unlink()
    index = indexer(root, lister=lister, ouvrir=ouvrir, debut=debut, fin=fin, afficher=afficher)
    man = TD.manifeste(root, SOURCE)["fichiers"]
    a_faire = []
    for chemin, e in index["fichiers"].items():
        if not e.get("cles"):
            continue
        rel = f"extraits/{Path(chemin).stem}.parquet"
        m = man.get(rel) or {}
        if m.get("statut") == TD.VALIDE and m.get("source_sha256") == e.get("oid"):
            compte["deja_faits"] += 1
            continue
        a_faire.append((chemin, e, rel))
    a_faire.sort(key=lambda x: (-len(x[1]["cles"]), x[0]))           # le plus d'objets de la fenêtre d'abord
    afficher(f"  {len(a_faire)} fichiers source à extraire ({sum(len(x[1]['cles']) for x in a_faire)} objets) ; "
             f"{compte['deja_faits']} déjà faits")
    for chemin, e, rel in a_faire:
        if max_fichiers is not None and compte["fichiers_extraits"] + compte["refuses"] >= max_fichiers:
            compte["arret"] = "MAX_FICHIERS"
            break
        if budget_s is not None and time.monotonic() - t0 > budget_s:
            compte["arret"] = "BUDGET"
            break
        libre = disque_libre()
        if libre < reserve_go + 2 * e["taille"] / 1e9:
            compte["arret"] = f"DISQUE : {libre:.0f} Go libres < réserve de {reserve_go:.0f} Go (rien de perdu)"
            break
        brut = _chemin(root, "sources", Path(chemin).name + ".source")
        try:
            sha, n = telecharger(chemin, brut)
            if sha != e.get("oid") or n != e["taille"]:
                raise ValueError(f"EMPREINTE_PUBLIEE_DIFFERENTE:{chemin}")
            sortie = _chemin(root, rel)
            r = extraire(brut, e["cles"], sortie, travailleurs=travailleurs)
            if r["objets"] + len(r["illisibles"]) != len(e["cles"]):
                raise ValueError(f"OBJETS_MANQUANTS:{r['objets']}+{len(r['illisibles'])}/{len(e['cles'])}")
            TD.inscrire(root, SOURCE, rel, TD.sha256_fichier(sortie), sortie.stat().st_size, {
                "fichier_source": chemin, "source_sha256": e["oid"], "source_octets": e["taille"],
                "depot": DEPOT, "licence": LICENCE, "niveau_zstd": NIVEAU, "fenetre_zstd_log": FENETRE_LOG,
                **r})
            compte["fichiers_extraits"] += 1
            compte["objets_extraits"] += r["objets"]
            compte["octets_lz4"] += r["octets_lz4"]
            compte["octets_gardes"] += sortie.stat().st_size
            afficher(f"    {Path(chemin).name:42s} {r['objets']:5d} objets  {r['octets_lz4'] / 1e6:7.1f} Mo lz4 -> "
                     f"{sortie.stat().st_size / 1e6:7.1f} Mo gardés, relus identiques  ({len(r['illisibles'])} illisibles)")
        except Exception as x:  # noqa: BLE001 - un fichier refusé n'arrête pas les autres ; rien de partiel gardé
            compte["refuses"] += 1
            afficher(f"    REFUSÉ {chemin} : {type(x).__name__}: {str(x)[:160]}")
        finally:
            with contextlib.suppress(OSError):
                brut.unlink()
            _ecrire_jours(root, index)
    jours = _ecrire_jours(root, index)["jours"]
    compte["jours_complets"] = sum(1 for e in jours.values() if e["complet"])
    compte["jours_attendus"] = len(jours)
    return compte


# --------------------------------------------------------------------------- réseau (Hugging Face)

class Rythme:
    """Au plus ``par_s`` requêtes par seconde vers Hugging Face ; 429 = attente annoncée (ou 30 s), puis on reprend."""

    def __init__(self, par_s: float = 3.0):
        self.pause, self.dernier = 1.0 / par_s, 0.0

    def attendre(self) -> None:
        d = self.dernier + self.pause - time.monotonic()
        if d > 0:
            time.sleep(d)
        self.dernier = time.monotonic()


def _reseau(client: Any, rythme: Rythme):
    import httpx

    def plage(url: str, a: int, b: int) -> bytes:
        """Octets ``a..b`` (inclus) ; une réponse qui n'est pas une plage (206) est refusée SANS lire son corps."""
        for essai in range(8):
            rythme.attendre()
            try:
                with client.stream("GET", url, headers={**TD.ENTETES, "Range": f"bytes={a}-{b}"}, timeout=120,
                                   follow_redirects=True) as r:
                    if r.status_code == 429 or r.status_code >= 500:
                        time.sleep(float(r.headers.get("retry-after") or 30))
                        continue
                    if r.status_code in TD.REFUS:
                        raise PermissionError(f"refus de Hugging Face ({r.status_code}) : {url}")
                    if r.status_code != 206:
                        raise ValueError(f"PAS_UNE_PLAGE ({r.status_code}) : {url}")
                    d = r.read()
            except httpx.TransportError:                           # coupure réseau : on réessaie
                time.sleep(5 * (essai + 1))
                continue
            if len(d) != b - a + 1:
                raise ValueError(f"PLAGE_TRONQUEE {len(d)}/{b - a + 1} : {url}")
            return d
        raise RuntimeError(f"Hugging Face ne répond pas : {url}")

    def lister() -> list[dict[str, Any]]:
        return [f for f in TD.lister_hf(client, DEPOT, PREFIXE) if f["path"].endswith(".parquet")]

    def ouvrir(chemin: str, taille: int) -> Callable[[int, int], bytes]:
        url = TD.url_fichier_hf(DEPOT, chemin)
        return lambda a, b: plage(url, a, b)

    def telecharger(chemin: str, cible: Path) -> tuple[str, int]:
        rythme.attendre()
        return TD._telecharger_fichier(client, TD.url_fichier_hf(DEPOT, chemin), cible)
    return lister, ouvrir, telecharger


def lancer(root: Path, client: Any, *, budget_s: float | None = None, travailleurs: int = 4,
           afficher: Callable[[str], None] = print) -> dict[str, Any]:
    lister, ouvrir, telecharger = _reseau(client, Rythme())
    return executer(root, lister=lister, ouvrir=ouvrir, telecharger=telecharger,
                    disque_libre=lambda: shutil.disk_usage(Path(root)).free / 1e9, budget_s=budget_s,
                    travailleurs=travailleurs, afficher=afficher)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--racine", default=str(TD.RACINE))
    p.add_argument("--max-heures", type=float, default=None)
    a = p.parse_args(argv)
    import httpx
    with httpx.Client() as c:
        r = lancer(Path(a.racine), c, budget_s=None if a.max_heures is None else a.max_heures * 3600)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if not r["refuses"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
