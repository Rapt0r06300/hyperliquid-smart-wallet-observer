r"""Certification EXTERNE des fichiers CryptoHFTData telecharges (30/11/2026). Lecture seule sur les ZIP.

POURQUOI. Florent veut faire passer ces donnees au certificateur. Regle du projet : une source externe se valide A PART,
n'est jamais SAFE automatiquement et n'est jamais comptee comme un historique recu par Alina. Cet outil donne donc a
chaque jour telecharge un verdict EXTERNE (« CERTIFIE_EXTERNE » ou « ANOMALIES »), sans toucher au coffre d'Alina.

CE QUI EST VERIFIE, pour chaque ZIP ``brut/<marche>/<type>/<jour>.zip`` :
  1. le ZIP est intact (CRC de chaque membre) et contient son ``MANIFESTE.json`` ;
  2. chaque fichier a EXACTEMENT l'empreinte SHA-256 et la taille notees au telechargement ;
  3. chaque fichier se lit comme du Parquet (directement, ou apres decompression zstd pour les anciens objets) ;
  4. ses horodatages (``received_time``, sinon ``timestamp``/``event_time``) tombent dans son heure (5 min de marge),
     l'unite etant reconnue a l'ordre de grandeur (s, ms, us, ns : leur pipeline a change d'unite en octobre 2026) ;
  5. la colonne ``symbol``, si elle existe, ne contient que le symbole du fichier ;
  6. le schema (noms de colonnes) est consigne par (marche, type) : une derive est signalee, pas cachee.
Reprise : un ZIP deja certifie avec la meme empreinte n'est pas relu. Sortie : ``brut/CERTIFICATION_EXTERNE.ndjson``.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import sys
import time
import zipfile
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import cryptohftdata_compacteur as X  # noqa: E402 -- BRUT et detection ; jamais le telechargeur (boucle)

SORTIE = "CERTIFICATION_EXTERNE.ndjson"
COLONNES_TEMPS = ("received_time", "timestamp", "event_time")
MARGE_MS = 5 * 60_000


def en_millisecondes(valeur: int) -> int:
    """Unite reconnue a l'ordre de grandeur (epoch 2025-2027) : s, ms, us ou ns."""
    v = abs(int(valeur))
    if v < 10**11:
        return int(valeur) * 1000
    if v < 10**14:
        return int(valeur)
    if v < 10**17:
        return int(valeur) // 1000
    return int(valeur) // 1_000_000


def parquet_de(octets: bytes) -> bytes:
    if octets[:4] == b"PAR1":
        return octets
    if octets[:4] == b"\x28\xb5\x2f\xfd":                    # zstd (objets anterieurs au 19/08/2026)
        return pa.input_stream(pa.BufferReader(octets), compression="zstd").read()
    raise ValueError("ni Parquet ni zstd")


def verifier_fichier(octets: bytes, entree: dict, jour: str, *, garder_table: bool = False):
    """(anomalies, colonnes) d'un fichier horaire ; avec ``garder_table`` : (anomalies, colonnes, table ou None),
    pour que le compacteur ne relise pas deux fois le meme fichier."""
    resultat = _verifier_fichier(octets, entree, jour)
    return resultat if garder_table else resultat[:2]


def lire_parquet_entree(octets: bytes, entree: dict):
    """Table d'un fichier horaire, apres controle de son empreinte (relecture du compacteur)."""
    if len(octets) != entree.get("octets") or hashlib.sha256(octets).hexdigest() != entree.get("sha256"):
        raise ValueError(f"EMPREINTE_DIFFERENTE:{entree.get('membre')}")
    return pq.read_table(io.BytesIO(parquet_de(octets)))


def _verifier_fichier(octets: bytes, entree: dict, jour: str):
    anomalies: list[str] = []
    if len(octets) != entree.get("octets") or hashlib.sha256(octets).hexdigest() != entree.get("sha256"):
        return ["EMPREINTE_DIFFERENTE"], [], None
    try:
        table = pq.read_table(io.BytesIO(parquet_de(octets)))
    except Exception as exc:  # noqa: BLE001 -- un fichier illisible est une anomalie consignee, jamais ignoree
        return [f"ILLISIBLE:{type(exc).__name__}"], [], None
    colonnes = list(table.column_names)
    if table.num_rows == 0:
        anomalies.append("VIDE")
        return anomalies, colonnes, table
    tcol = next((c for c in COLONNES_TEMPS if c in colonnes), None)
    if tcol is None:
        anomalies.append("SANS_HORODATAGE")
    else:
        col = pc.cast(table[tcol], pa.int64(), safe=False) if not pa.types.is_integer(table[tcol].type) else table[tcol]
        mini, maxi = pc.min_max(col).values()
        if mini.is_valid and maxi.is_valid:
            h0 = int(dt.datetime.fromisoformat(f"{jour}T{int(entree['heure']):02d}:00:00+00:00").timestamp() * 1000)
            a, b = en_millisecondes(mini.as_py()), en_millisecondes(maxi.as_py())
            if a < h0 - MARGE_MS or b > h0 + 3_600_000 + MARGE_MS:
                anomalies.append(f"HORS_DE_L_HEURE:{tcol}")
    if "symbol" in colonnes:
        # 1/12 : la liste du site ecrit KPEPE / XYZ:TSLA, les donnees portent le vrai nom kPEPE / xyz:TSLA. Une simple
        # difference de majuscules n'est PAS une anomalie ; un autre symbole (ETH dans le fichier BTC) en reste une.
        valeurs = {str(v).lower() for v in pc.unique(table["symbol"]).to_pylist() if v is not None}
        if valeurs - {entree["symbole"].lower()}:
            anomalies.append("SYMBOLE_INATTENDU")
    return anomalies, colonnes, table


def certifier_zip(chemin: Path) -> dict:
    ligne = {"zip": chemin.as_posix(), "zip_sha256": hashlib.sha256(chemin.read_bytes()).hexdigest(),
             "palier": "EXTERNE", "jamais_safe": True, "origine": "SOURCE EXTERNE CryptoHFTData", "a": time.time()}
    anomalies: dict[str, int] = {}
    schemas: dict[str, int] = {}
    try:
        with zipfile.ZipFile(chemin) as z:
            casse = z.testzip()
            if casse is not None:
                ligne.update(verdict="ANOMALIES", raison=f"ZIP_CORROMPU:{casse}")
                return ligne
            m = json.loads(z.read("MANIFESTE.json"))
            for entree in m["fichiers"]:
                anos, colonnes = verifier_fichier(z.read(entree["membre"]), entree, m["jour"])
                for a in anos:
                    anomalies[a] = anomalies.get(a, 0) + 1
                if colonnes:
                    cle = ",".join(colonnes)
                    schemas[cle] = schemas.get(cle, 0) + 1
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        ligne.update(verdict="ANOMALIES", raison=f"ZIP_ILLISIBLE:{type(exc).__name__}")
        return ligne
    ligne.update(marche=m["marche"], type=m["type"], jour=m["jour"], fichiers=len(m["fichiers"]),
                 absents=len(m["absents"]), erreurs_de_telechargement=len(m["erreurs"]), anomalies=anomalies,
                 schemas=schemas, couverture=X.couverture(m), couverture_continue_prouvee=False,
                 verdict="CERTIFIE_EXTERNE" if not anomalies and not m["erreurs"] else "ANOMALIES")
    return ligne


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--limite", type=int, default=0, help="nombre maximal de ZIP a certifier (0 = tous)")
    a = ap.parse_args(argv)
    dossier = Path(a.root) / X.BRUT
    sortie = dossier / SORTIE
    deja = set()
    if sortie.is_file():
        for l in sortie.read_text(encoding="utf-8").splitlines():
            try:
                deja.add(json.loads(l)["zip_sha256"])
            except (ValueError, KeyError):
                continue
    zips = sorted(p for p in dossier.rglob("*.zip") if not p.name.endswith(".tmp.zip"))
    faits = ok = 0
    for chemin in zips:
        if a.limite and faits >= a.limite:
            break
        try:
            if hashlib.sha256(chemin.read_bytes()).hexdigest() in deja:
                continue
        except FileNotFoundError:                          # compacte et retire entre-temps : rien a faire
            continue
        ligne = certifier_zip(chemin)
        ligne["zip"] = chemin.relative_to(dossier).as_posix()
        with sortie.open("a", encoding="utf-8", newline="\n") as h:
            h.write(json.dumps(ligne, ensure_ascii=False) + "\n")
        faits += 1
        ok += ligne["verdict"] == "CERTIFIE_EXTERNE"
        print(f"{ligne['verdict']:17s} {ligne['zip']}  {ligne.get('anomalies') or ligne.get('raison') or ''}", flush=True)
    print(f"CERTIFICATION EXTERNE : {faits} jour(s) verifie(s), {ok} sans anomalie ; jamais SAFE, palier EXTERNE.", flush=True)
    return 0


if __name__ == "__main__":
    # 1/12 : jamais pendant un telechargement (des zips s'ecrivent encore) ; le lanceur du telechargement en cours
    # certifiera tout a sa fin.
    _en_cours = X.autre_telechargement_en_cours() or X.compacteur_en_cours()
    if _en_cours:
        print(f"Certification reportee : un telechargement ou la compression tourne (processus {_en_cours}) ; la "
              "compression certifie chaque jour au passage.",
              flush=True)
        raise SystemExit(0)
    raise SystemExit(main())
