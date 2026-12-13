r"""Compaction SANS PERTE des jours CryptoHFTData et lecture par le labo (1/12/2026). SOURCE EXTERNE, jamais SAFE.

Demandes de Florent (1/12) : « tout ca doit etre compresse et lisible », « compresser au maximum sans degrader les
donnees », « les ranger correctement afin que le laboratoire puisse les lire », « il ne faut casser aucun fichier, les
donnees doivent etre parfaites », « pas limiter la taille mais compresser ».

MESURES (1/12, sur des jours reels) : les fichiers horaires du site sont deja des Parquet compresses (zstd). Les reunir
en UN Parquet par jour et recompresser au niveau 19 divise la place par 8,6 un jour recent de prix de marque (petits
fichiers : leurs en-tetes dominaient), par 1,8 le plus gros jour du comptant, et ne gagne rien (x0,99) sur le plus gros
jour du perpetuel. Carnets : x1,22 (niveau 9), x1,30 (15), x1,32 (19, trois fois plus lent que 15). Le niveau 22 ne fait
pas mieux que 19. Les encodages « par differences » de Parquet compressent MOINS bien ici que dictionnaire + zstd.

POUR CHAQUE JOUR BRUT ``brut/<marche>/<type>/<jour>.zip`` :
  1. verification d'abord (celle du certificateur EXTERNE) : CRC du ZIP, empreinte SHA-256 et taille de chaque fichier
     selon le manifeste, lecture Parquet ; un jour avec des heures en erreur de telechargement n'est PAS compacte (le
     telechargeur le reparera), un fichier a l'empreinte fausse ou illisible non plus ;
  2. UN Parquet ``certifie/<marche>/<type>/<jour>.parquet`` : les fichiers horaires bout a bout dans l'ordre (symbole,
     heure) ; lignes, colonnes, types, textes des prix et ordre des lignes INCHANGES, plus la colonne ``heure_fichier``
     (heure du fichier d'origine de chaque ligne) ; groupes de lignes ~64 Mo, tries par symbole (le labo ne lit que les
     symboles voulus) ; zstd niveau 19 (15 pour les carnets : 19 y coute trois fois plus de calcul pour 1 % de mieux) ;
  3. RELECTURE : chaque tranche relue doit etre IDENTIQUE a sa table d'origine (meme schema, memes valeurs, bit a bit
     pour les flottants) ;
  4. seulement alors : renommage atomique, manifeste d'origine garde a cote (empreintes du site, gzip), ligne d'index,
     certification consignee, puis retrait du ZIP brut. Si le Parquet n'est pas plus petit que le ZIP, on garde le ZIP.
Le labo lit avec ``charger(...)`` : meme resultat, que le jour soit compacte ou encore brut (``brut``).
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import io
import json
import os
import sys
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from hl_observer.ops import remplacement_patient

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import collecter_cryptohftdata as C  # noqa: E402

BRUT = C.DOSSIER / "brut"                      # zone de telechargement (ZIP bruts tels que le site les donne)
#: 1/12 : les jours certifies et compresses sont RANGES DANS LE COFFRE (demande de Florent : le coffre est la source
#: unique du labo), tiroir EXTERNE, a part des donnees d'Alina : jamais SAFE, jamais un historique recu par Alina.
CERTIFIE = Path("runtime") / "coffre_certifie" / "externe" / "cryptohftdata"
#: ancien emplacement (avant le 1/12, 16 h) : deplace dans le coffre par ``ranger_dans_le_coffre``
ANCIEN_CERTIFIE = C.DOSSIER / "certifie"
INDEX = "INDEX.ndjson"
VERROU = "COMPACTEUR.verrou"
COLONNE_HEURE = "heure_fichier"
NIVEAU_DEFAUT = 19
NIVEAUX = {"orderbook": 15}
#: 1/12 : groupes de lignes plus grands = meilleure compression (le plus gros jour du perpetuel : x0,99 en groupes de
#: 1 M lignes, x1,10 en un seul groupe) ; 256 Mo en memoire par groupe reste raisonnable a 3 jours en parallele.
GROUPE_OCTETS = 256 << 20
#: Version du reglage, notee dans l'index : un jour juge (« original deja le plus compact ») avec un AUTRE reglage est
#: retente. v2 (1/12) : dictionnaire seulement sur les colonnes texte tres repetitives (mesure : transactions x1,03 ->
#: x1,46, carnets x1,32 -> x1,45, prix de marque inchanges ; chaque essai relu identique).
CONFIG = "v2-dico-repetitives-groupes-256Mo"
INTEGRITE = ("EMPREINTE_DIFFERENTE", "ILLISIBLE")


def _plus_petit(octets_parquet: int, octets_zip: int) -> bool:
    """Le Parquet ne remplace le ZIP que s'il est STRICTEMENT plus petit (« compresser au maximum »)."""
    return octets_parquet < octets_zip


class PerteDetectee(RuntimeError):
    """La relecture ne redonne pas exactement les donnees d'origine : rien n'est retire, rien n'est garde."""


# --------------------------------------------------------------------------- chemins et processus

def chemin_compacte(root: Path, marche: str, type_: str, jour: str) -> Path:
    return Path(root) / CERTIFIE / marche / type_ / f"{jour}.parquet"


def chemin_manifeste(root: Path, marche: str, type_: str, jour: str) -> Path:
    return Path(root) / CERTIFIE / marche / type_ / f"{jour}.manifeste.json.gz"  # zstd-ok: manifeste du tiroir EXTERNE


def chemin_brut(root: Path, marche: str, type_: str, jour: str) -> Path:
    return Path(root) / BRUT / marche / type_ / f"{jour}.zip"


def _processus_avec_script(nom_script: str, root: Path | None = None) -> int | None:
    """PID d'un AUTRE Python dont un argument est exactement ``nom_script`` (jamais un test : ``test_<nom>``). Avec
    ``root`` : seulement s'il travaille sur CE dossier (1/12 : la vraie compression bloquait celle d'un test)."""
    try:
        import psutil
    except ImportError:
        return None
    moi = os.getpid()
    cible = None if root is None else os.path.normcase(str(Path(root).resolve()))
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if p.info["pid"] == moi or not (p.info["name"] or "").lower().startswith("python"):
                continue
            args = [str(x) for x in (p.info["cmdline"] or [])]
            if not any(x.replace("\\", "/").rsplit("/", 1)[-1] == nom_script for x in args):
                continue
            if cible is not None:
                autre = args[args.index("--root") + 1] if "--root" in args[:-1] else str(ROOT)
                if os.path.normcase(str(Path(autre).resolve())) != cible:
                    continue
            return int(p.info["pid"])
        except (psutil.Error, OSError, ValueError, TypeError):
            continue
    return None


def autre_telechargement_en_cours() -> int | None:
    """PID d'un AUTRE telechargement en cours, sinon None. Les tests ne comptent pas (22/11 : des tests pris pour des
    collecteurs avaient fait refuser un lancement)."""
    return _processus_avec_script("telecharger_cryptohftdata_max.py")


def compacteur_en_cours(root: Path | None = None) -> int | None:
    return _processus_avec_script("cryptohftdata_compacteur.py", root)


# --------------------------------------------------------------------------- lecture et comparaison

def lire_fichier(octets: bytes) -> pa.Table:
    """Table d'un fichier horaire tel que le site le donne (Parquet, ou Parquet dans du zstd avant le 19/08/2026)."""
    if octets[:4] == b"\x28\xb5\x2f\xfd":
        octets = pa.input_stream(pa.BufferReader(octets), compression="zstd").read()
    return pq.read_table(io.BytesIO(octets))


def _colonnes_identiques(x: pa.ChunkedArray, y: pa.ChunkedArray) -> bool:
    if not x.type.equals(y.type) or len(x) != len(y):
        return False
    if pa.types.is_floating(x.type):                       # bit a bit : NaN compris
        a, b = x.combine_chunks(), y.combine_chunks()
        if not a.is_null().equals(b.is_null()):
            return False
        largeur = {16: np.uint16, 32: np.uint32, 64: np.uint64}[x.type.bit_width]
        va = a.fill_null(0).to_numpy(zero_copy_only=False).view(largeur)
        vb = b.fill_null(0).to_numpy(zero_copy_only=False).view(largeur)
        return bool(np.array_equal(va, vb))
    return x.equals(y)


def tables_identiques(a: pa.Table, b: pa.Table) -> bool:
    """Meme schema (noms, types, nullabilite) et memes valeurs, colonne par colonne."""
    if a.num_rows != b.num_rows or not a.schema.equals(b.schema, check_metadata=False):
        return False
    return all(_colonnes_identiques(a.column(i), b.column(i)) for i in range(a.num_columns))


def colonnes_dictionnaire(t: pa.Table) -> list[str]:
    """Colonnes texte tres repetitives (symbole, cote, type d'evenement...) : seules elles gagnent au dictionnaire.
    Les prix et quantites (textes tres varies) compressent bien mieux sans (mesure du 1/12, relue identique)."""
    choix = []
    for f in t.schema:
        if pa.types.is_string(f.type) or pa.types.is_large_string(f.type):
            col = t.column(f.name)
            remplies = len(col) - col.null_count
            distincts = pc.count_distinct(col).as_py()
            if remplies == 0 or (distincts <= 1000 and distincts * 20 <= remplies):
                choix.append(f.name)
    return choix


def couverture(m: dict) -> dict:
    """Inventaire horaire externe : chaque (marché, heure UTC) ne compte qu'une fois."""
    heures: dict[str, set[int]] = {}
    demandes: set[str] = set()
    doublons = invalides = 0
    absences = m.get("absents", [])
    erreurs = m.get("erreurs", [])
    for cle in ("fichiers", "absents", "erreurs"):
        valeurs = m.get(cle, [])
        if not isinstance(valeurs, list):
            invalides += 1
            continue
        for f in valeurs:
            symbole = f.get("symbole") if isinstance(f, dict) else None
            heure = f.get("heure") if isinstance(f, dict) else None
            if type(heure) is str and heure.isascii() and len(heure) <= 2 and heure.isdecimal():
                heure = int(heure)
            if not isinstance(symbole, str) or not symbole.strip() or type(heure) is not int or not 0 <= heure < 24:
                invalides += 1
                continue
            symbole = symbole.strip().casefold()
            demandes.add(symbole)
            if cle == "fichiers":
                vues = heures.setdefault(symbole, set())
                if heure in vues:
                    doublons += 1
                vues.add(heure)
    complets = sum(len(v) == 24 for v in heures.values())
    complet = bool(demandes) and complets == len(demandes) and not (absences or erreurs or doublons or invalides)
    return {
        "symboles": len(heures),
        "symboles_24h_sur_24": complets,
        "heures_absentes_chez_le_site": len(absences) if isinstance(absences, list) else 0,
        "heures_dupliquees": doublons,
        "entrees_invalides": invalides,
        "symboles_demandes_dans_le_manifeste": len(demandes),
        "completude_fichiers_du_manifeste": "COMPLETE" if complet else "PARTIELLE",
    }


def _avec_heure(t: pa.Table, heure: int) -> pa.Table:
    return t.append_column(COLONNE_HEURE, pa.array(np.full(t.num_rows, heure, dtype=np.int8), type=pa.int8()))


# --------------------------------------------------------------------------- compaction d'un jour

def _ecrire_atomique(cible: Path, octets: bytes) -> None:
    tmp = cible.with_name(cible.name + f".{os.getpid()}.tmp")
    tmp.write_bytes(octets)
    remplacement_patient.remplacer(tmp, cible)


def _sha256_fichier(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for bloc in iter(lambda: f.read(1 << 22), b""):
            h.update(bloc)
    return h.hexdigest()


def compacter_zip(zip_brut: str | Path, root: str | Path, *, niveau: int | None = None, retirer_brut: bool = True,
                  etiquette: str | None = None) -> dict:
    """Compacte UN jour brut, sans perte et verifie. Retourne {"index": ligne d'index, "certification": ligne}.
    ``etiquette`` : nom du ZIP dans l'index quand il n'est pas dans ``brut/`` (13/12 : jours telecharges SANS CLE,
    compactes des leur arrivee par ``cryptohftdata_recents``)."""
    import certifier_externe_cryptohftdata as K  # ici : jamais d'import circulaire au chargement

    zip_brut, root = Path(zip_brut), Path(root)
    debut = time.time()
    taille_zip = zip_brut.stat().st_size
    zip_sha = _sha256_fichier(zip_brut)
    resultat = {"zip": etiquette or zip_brut.relative_to(root / BRUT).as_posix(), "zip_sha256": zip_sha,
                "octets_zip": taille_zip,
                "palier": "EXTERNE", "jamais_safe": True, "a": time.time()}
    certif = {"zip": resultat["zip"], "zip_sha256": zip_sha, "palier": "EXTERNE", "jamais_safe": True,
              "origine": "SOURCE EXTERNE CryptoHFTData", "a": time.time(), "par": "compacteur"}
    tmp = None
    try:
        with zipfile.ZipFile(zip_brut) as z:
            m = json.loads(z.read("MANIFESTE.json"))
            marche, type_, jour = m["marche"], m["type"], m["jour"]
            resultat.update(marche=marche, type=type_, jour=jour, fichiers=len(m["fichiers"]), config=CONFIG,
                            couverture=couverture(m))
            certif.update(marche=marche, type=type_, jour=jour, fichiers=len(m["fichiers"]), absents=len(m["absents"]),
                          erreurs_de_telechargement=len(m["erreurs"]), couverture=resultat["couverture"],
                          couverture_continue_prouvee=False)
            if m["erreurs"]:
                # jour incomplet : le telechargeur le reparera (il relit ce ZIP) ; on le referme TOUT DE SUITE, sans rien
                # ecrire ni certifier (Windows refuse de remplacer un fichier ouvert)
                resultat.update(verdict="NON_COMPACTE", raison="INCOMPLET : heures en erreur, a reparer d'abord")
                return {"index": resultat, "certification": {}}
            entrees = sorted(m["fichiers"], key=lambda f: (f["symbole"], int(f["heure"])))
            metadonnees: set[str] = set()
            anomalies: dict[str, int] = {}
            schemas: dict[str, int] = {}
            niveau = niveau or NIVEAUX.get(type_, NIVEAU_DEFAUT)
            cible = chemin_compacte(root, marche, type_, jour)
            cible.parent.mkdir(parents=True, exist_ok=True)
            tmp = cible.with_name(f"{jour}.{os.getpid()}.tmp.parquet")
            groupes: list[list[tuple[dict, int]]] = []
            tampon: list[pa.Table] = []
            tampon_octets = 0                     # compteur cumule (1/12 : le recalcul a chaque fichier etait quadratique)
            tampon_entrees: list[tuple[dict, int]] = []
            ecrivain = None
            schema = None
            try:
                for e in entrees:                                         # 1-2 : verifier puis ecrire
                    anos, colonnes, table = K.verifier_fichier(z.read(e["membre"]), e, jour, garder_table=True)
                    for a in anos:
                        anomalies[a] = anomalies.get(a, 0) + 1
                    if colonnes:
                        schemas[",".join(colonnes)] = schemas.get(",".join(colonnes), 0) + 1
                    if any(a.split(":")[0] in INTEGRITE for a in anos) or table is None:
                        raise ValueError(f"INTEGRITE:{e['membre']}:{anos}")
                    if table.schema.metadata:                   # en-tetes propres au fichier : gardes au manifeste
                        metadonnees.add(json.dumps({k.decode("utf-8", "replace"): v.decode("utf-8", "replace")
                                                    for k, v in table.schema.metadata.items()}, sort_keys=True))
                    t = _avec_heure(table.replace_schema_metadata(None), int(e["heure"]))
                    if schema is None:
                        schema = t.schema
                    elif not t.schema.equals(schema, check_metadata=False):
                        raise ValueError("SCHEMAS_VARIES")
                    tampon.append(t)
                    tampon_entrees.append((e, t.num_rows))
                    tampon_octets += t.nbytes
                    if tampon_octets >= GROUPE_OCTETS:
                        bloc = pa.concat_tables(tampon)
                        if ecrivain is None:                  # reglage choisi sur les VRAIES donnees du jour
                            ecrivain = pq.ParquetWriter(tmp, schema, compression="zstd", compression_level=niveau,
                                                        use_dictionary=colonnes_dictionnaire(bloc), write_statistics=True)
                        ecrivain.write_table(bloc, row_group_size=1 << 40)
                        groupes.append(tampon_entrees)
                        tampon, tampon_entrees, tampon_octets = [], [], 0
                if tampon and sum(x.num_rows for x in tampon):
                    bloc = pa.concat_tables(tampon)
                    if ecrivain is None:
                        ecrivain = pq.ParquetWriter(tmp, schema, compression="zstd", compression_level=niveau,
                                                    use_dictionary=colonnes_dictionnaire(bloc), write_statistics=True)
                    ecrivain.write_table(bloc, row_group_size=1 << 40)
                    groupes.append(tampon_entrees)
            finally:
                if ecrivain is not None:
                    ecrivain.close()
            certif.update(anomalies=anomalies, schemas=schemas, verdict="CERTIFIE_EXTERNE" if not anomalies else "ANOMALIES")
            if schema is None or not groupes or not Path(tmp).is_file():
                raise ValueError("JOUR_VIDE")
            groupes = [g for g in groupes if sum(n for _, n in g)]
            fichier = pq.ParquetFile(tmp)                                  # 3 : relire et comparer
            try:
                if fichier.metadata.num_row_groups != len(groupes) or fichier.metadata.num_rows != sum(
                        n for g in groupes for _, n in g):
                    raise PerteDetectee("nombre de lignes ou de groupes different")
                for i, groupe in enumerate(groupes):
                    relu = fichier.read_row_group(i)
                    position = 0
                    for e, n in groupe:
                        tranche = relu.slice(position, n)
                        position += n
                        heures = tranche.column(COLONNE_HEURE).combine_chunks()
                        if n and (heures.null_count or set(np.unique(heures.to_numpy())) != {int(e["heure"])}):
                            raise PerteDetectee(f"heure_fichier fausse : {e['membre']}")
                        origine = K.lire_parquet_entree(z.read(e["membre"]), e).replace_schema_metadata(None)
                        if not tables_identiques(tranche.drop_columns([COLONNE_HEURE]), origine):
                            raise PerteDetectee(f"donnees differentes : {e['membre']}")
                    if position != relu.num_rows:
                        raise PerteDetectee(f"lignes en trop dans le groupe {i}")
            finally:
                fichier.close()                                            # Windows : sinon le temporaire reste verrouille
        taille_pq = tmp.stat().st_size
        resultat.update(octets_parquet=taille_pq, niveau_zstd=niveau, lignes=sum(n for g in groupes for _, n in g),
                        groupes=len(groupes), anomalies=anomalies, verifie=True,
                        duree_s=round(time.time() - debut, 1))
        if not _plus_petit(taille_pq, taille_zip):                         # le ZIP est deja le plus compact
            tmp.unlink()
            resultat.update(verdict="BRUT_PLUS_PETIT", gain_octets=0)
            return {"index": resultat, "certification": certif}
        pq_sha = _sha256_fichier(tmp)
        manifeste = {"manifeste_d_origine": m, "zip_sha256": zip_sha, "octets_zip": taille_zip, "parquet_sha256": pq_sha,
                     "octets_parquet": taille_pq, "niveau_zstd": niveau, "certification": certif,
                     "metadonnees_des_fichiers": sorted(metadonnees), "colonne_ajoutee": COLONNE_HEURE, "config": CONFIG,
                     "couverture": couverture(m),
                     "palier": "EXTERNE", "jamais_safe": True}
        _ecrire_atomique(chemin_manifeste(root, marche, type_, jour),
                         gzip.compress(json.dumps(manifeste, ensure_ascii=False).encode("utf-8"), 9))
        remplacement_patient.remplacer(tmp, cible)                                             # 4 : seulement maintenant
        tmp = None
        resultat.update(verdict="COMPACTE", parquet=cible.relative_to(root / CERTIFIE).as_posix(), parquet_sha256=pq_sha,
                        gain_octets=taille_zip - taille_pq, brut_retire=False)
        if retirer_brut:
            zip_brut.unlink()
            resultat["brut_retire"] = True
        return {"index": resultat, "certification": certif}
    except PerteDetectee as exc:
        resultat.update(verdict="PERTE_DETECTEE_RIEN_RETIRE", raison=str(exc)[:300])
        return {"index": resultat, "certification": certif}
    except (ValueError, KeyError, zipfile.BadZipFile, OSError) as exc:
        resultat.update(verdict="NON_COMPACTE", raison=f"{type(exc).__name__}: {str(exc)[:300]}")
        certif.setdefault("verdict", "ANOMALIES")
        certif.setdefault("raison", resultat["raison"])
        return {"index": resultat, "certification": certif}
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                Path(tmp).unlink()


def consigner(root: str | Path, r: dict) -> dict:
    """Ecrit la ligne d'index du jour juge (et sa certification EXTERNE) ; rend la ligne d'index."""
    root = Path(root)
    ligne = r["index"]
    index = root / CERTIFIE / INDEX
    index.parent.mkdir(parents=True, exist_ok=True)
    with index.open("a", encoding="utf-8", newline="\n") as h:
        h.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    if (r.get("certification") or {}).get("verdict"):
        certification = root / BRUT / "CERTIFICATION_EXTERNE.ndjson"
        certification.parent.mkdir(parents=True, exist_ok=True)
        with certification.open("a", encoding="utf-8", newline="\n") as h:
            h.write(json.dumps(r["certification"], ensure_ascii=False) + "\n")
    return ligne


# --------------------------------------------------------------------------- lecture par le labo

def jours_disponibles(root: Path, marche: str, type_: str) -> list[str]:
    jours = {p.name[:10] for p in (Path(root) / CERTIFIE / marche / type_).glob("*.parquet") if ".tmp" not in p.name}
    jours |= {p.stem for p in (Path(root) / BRUT / marche / type_).glob("*.zip") if ".tmp" not in p.name}
    return sorted(jours)


def _bas(noms) -> set[str]:
    return {str(n).lower() for n in noms}


def _lire_brut(zip_brut: Path, voulus: set[str] | None, colonnes: list[str] | None) -> pa.Table | None:
    with zipfile.ZipFile(zip_brut) as z:
        m = json.loads(z.read("MANIFESTE.json"))
        tables = [_avec_heure(lire_fichier(z.read(e["membre"])).replace_schema_metadata(None), int(e["heure"]))
                  for e in sorted(m["fichiers"], key=lambda f: (f["symbole"], int(f["heure"])))
                  if voulus is None or e["symbole"].lower() in voulus]
    if not tables:
        return None
    t = pa.concat_tables(tables)
    if voulus is not None:                                   # meme regle que le Parquet compacte : nom reel des donnees
        t = t.filter(pc.is_in(pc.utf8_lower(t.column("symbol")), value_set=pa.array(sorted(voulus))))
    return t.select(colonnes) if colonnes else t


def charger(root: Path, marche: str, type_: str, *, debut: str | None = None, fin: str | None = None,
            symboles: list[str] | None = None, colonnes: list[str] | None = None) -> pa.Table | None:
    """Lignes de (marche, type) entre ``debut`` et ``fin`` (jours AAAA-MM-JJ inclus), pour ``symboles`` (tous si None),
    ``colonnes`` choisies (toutes si None ; ``heure_fichier`` comprise). Meme resultat, compacte ou brut.

    Symboles : la colonne ``symbol`` porte le VRAI nom Hyperliquid (``kPEPE``, ``xyz:TSLA``) ; la liste du site l'ecrit
    parfois autrement (``KPEPE``, ``XYZ:TSLA``). La recherche ignore donc les majuscules. SOURCE EXTERNE : ne jamais la
    presenter comme un historique recu par Alina. Les horodatages changent d'unite selon l'epoque (le site a change
    son traitement en octobre 2026) : utiliser ``en_millisecondes``."""
    voulus = _bas(symboles) if symboles else None
    tables = []
    for jour in jours_disponibles(root, marche, type_):
        if (debut and jour < debut) or (fin and jour > fin):
            continue
        p = chemin_compacte(root, marche, type_, jour)
        if p.is_file():
            filtres = None
            if voulus is not None:
                presents = pc.unique(pq.read_table(p, columns=["symbol"]).column("symbol")).to_pylist()
                reels = sorted(s for s in presents if s is not None and s.lower() in voulus)
                if not reels:
                    continue
                filtres = [("symbol", "in", reels)]
            t = pq.read_table(p, columns=colonnes, filters=filtres)
        else:
            t = _lire_brut(chemin_brut(root, marche, type_, jour), voulus, colonnes)
        if t is not None and t.num_rows:
            tables.append(t.replace_schema_metadata(None))
    return pa.concat_tables(tables) if tables else None


def en_millisecondes(colonne) -> np.ndarray:
    """Horodatages en millisecondes, unite reconnue a l'ordre de grandeur (s, ms, us, ns ; epoque 2025-2027)."""
    v = np.asarray(colonne.to_numpy() if hasattr(colonne, "to_numpy") else colonne, dtype=np.int64)
    a = np.abs(v)
    return np.where(a < 10**11, v * 1000, np.where(a < 10**14, v, np.where(a < 10**17, v // 1000, v // 1_000_000)))


# --------------------------------------------------------------------------- index du coffre (tiroir EXTERNE)

INDEX_EXTERNE = Path("runtime") / "coffre_certifie" / "EXTERNE_INDEX.json"
LECTEUR = "tools/cryptohftdata_compacteur.py : charger(root, marche, type_, debut=, fin=, symboles=, colonnes=)"


def ecrire_index_externe(root: Path) -> dict:
    """Resume de la source EXTERNE CryptoHFTData pour le coffre et le labo : ou elle est, quels jeux, quels jours, quel
    volume, quelle couverture (jours entiers) et QUEL LECTEUR. Ecrit ``EXTERNE_INDEX.json`` (atomique) ; le catalogue du
    labo et le tiroir EXTERNE de ``COFFRE_INDEX.json`` le lisent."""
    root = Path(root)
    derniers: dict[str, dict] = {}
    p_index = root / CERTIFIE / INDEX
    if p_index.is_file():
        for x in p_index.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(x)
            except ValueError:
                continue
            if d.get("verdict") == "COMPACTE" and d.get("marche"):
                derniers[f"{d['marche']}/{d['type']}/{d['jour']}"] = d
    jeux: dict[str, dict] = {}
    for base, motif, sorte in ((root / CERTIFIE, "*/*/*.parquet", "jours_compactes"), (root / BRUT, "*/*/*.zip", "jours_bruts")):
        for f in base.glob(motif):
            if ".tmp" in f.name:
                continue
            marche, type_, jour = f.parent.parent.name, f.parent.name, f.name[:10]
            j = jeux.setdefault(f"{marche}/{type_}", {"jours_compactes": 0, "jours_bruts": 0, "octets": 0, "lignes_compactees": 0,
                                                       "premier_jour": jour, "dernier_jour": jour,
                                                       "symboles_jours_complets_24h": 0, "heures_absentes_chez_le_site": 0})
            j[sorte] += 1
            j["octets"] += f.stat().st_size
            j["premier_jour"], j["dernier_jour"] = min(j["premier_jour"], jour), max(j["dernier_jour"], jour)
            if sorte == "jours_compactes":
                d = derniers.get(f"{marche}/{type_}/{jour}") or {}
                cv = d.get("couverture") or {}
                j["lignes_compactees"] += int(d.get("lignes") or 0)
                j["symboles_jours_complets_24h"] += int(cv.get("symboles_24h_sur_24") or 0)
                j["heures_absentes_chez_le_site"] += int(cv.get("heures_absentes_chez_le_site") or 0)
    resume = {
        "schema": "hypersmart.coffre_externe.v1", "genere_ms": int(time.time() * 1000), "palier": "EXTERNE",
        "jamais_safe": True,
        "sources": {"cryptohftdata": {
            "origine": "SOURCE EXTERNE CryptoHFTData (cryptohftdata.com) : jamais un historique recu par Alina",
            "emplacement": f"{CERTIFIE.as_posix()}/<marche>/<type>/<jour>.parquet ; pas encore compacte : "
                           f"{BRUT.as_posix()}/<marche>/<type>/<jour>.zip (meme lecteur, meme resultat)",
            "format": "Parquet zstd, un fichier par (marche, type, jour) : colonnes du site inchangees + heure_fichier",
            "lecteur": LECTEUR,
            "remarques": ["noms : la liste du site ecrit KPEPE / XYZ:TSLA, les donnees portent kPEPE / xyz:TSLA (recherche sans casse)",
                          "horodatages : unite changee par le site en octobre 2026 ; utiliser en_millisecondes()",
                          "jours entiers : symboles_jours_complets_24h = (symbole, jour) aux 24 heures ; les heures absentes "
                          "chez le site ne peuvent pas etre inventees"],
            "jeux": dict(sorted(jeux.items())),
        }},
    }
    cible = root / INDEX_EXTERNE
    cible.parent.mkdir(parents=True, exist_ok=True)
    # 13/12/2026 : le tiroir EXTERNE porte aussi les sources telechargees et admises par le Certificateur
    # (tools/coffre_externe_telechargements.py) ; les reecrire a chaque passage les effacait de l'index.
    try:
        ancien = json.loads(cible.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        ancien = {}
    autres = {k: v for k, v in ((ancien.get("sources") or {}) if isinstance(ancien, dict) else {}).items() if k != "cryptohftdata"}
    resume["sources"] = {**autres, **resume["sources"]}
    _ecrire_atomique(cible, json.dumps(resume, ensure_ascii=False, indent=1).encode("utf-8"))
    return resume


# --------------------------------------------------------------------------- tous les jours

def a_compacter(root: Path) -> list[Path]:
    """ZIP bruts complets pas encore compactes (le plus petit d'abord : les gros gains rapides passent en premier)."""
    sortie = []
    for z in (Path(root) / BRUT).glob("*/*/*.zip"):
        if ".tmp" in z.name:
            continue
        marche, type_, jour = z.parent.parent.name, z.parent.name, z.stem
        if chemin_compacte(root, marche, type_, jour).is_file():
            continue
        sortie.append(z)
    return sorted(sortie, key=lambda p: p.stat().st_size)


def nettoyer_temporaires(root: Path) -> int:
    """Parquet temporaires d'un compacteur arrete en plein travail (``<jour>.<pid>.tmp.parquet``) : retires seulement si
    leur processus n'existe plus (jamais ceux d'un travail en cours). Ce ne sont jamais des donnees : l'original est intact."""
    try:
        import psutil
    except ImportError:
        return 0
    def vivant(pid: int) -> bool:                    # Windows reutilise les numeros : il faut que ce soit encore un Python
        try:
            return psutil.Process(pid).name().lower().startswith("python")
        except psutil.Error:
            return False

    n = 0
    for base in (CERTIFIE, ANCIEN_CERTIFIE):
        for f in (Path(root) / base).glob("*/*/*.tmp.parquet"):
            morceaux = f.name.split(".")
            if len(morceaux) >= 4 and morceaux[-3].isdigit() and not vivant(int(morceaux[-3])):
                with contextlib.suppress(OSError):
                    f.unlink()
                    n += 1
    return n


def ranger_dans_le_coffre(root: Path) -> int:
    """Deplace l'ancien rangement (``certifie/`` a cote des ZIP bruts) dans le coffre (``CERTIFIE``) : renommage sur le
    meme disque (rien n'est reecrit), taille verifiee apres. Un fichier deja present dans le coffre n'est JAMAIS ecrase :
    meme empreinte -> l'ancienne copie est retiree ; empreinte differente -> les deux restent (signale). L'index est
    fusionne ligne a ligne, sans en perdre une."""
    ancien, neuf = Path(root) / ANCIEN_CERTIFIE, Path(root) / CERTIFIE
    if not ancien.is_dir():
        return 0
    n = 0
    for src in sorted(p for p in ancien.rglob("*") if p.is_file()):
        if ".tmp" in src.name or src.name == VERROU:
            continue
        dst = neuf / src.relative_to(ancien)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            if src.name == INDEX:
                deja = set(dst.read_text(encoding="utf-8").splitlines())
                manquantes = [x for x in src.read_text(encoding="utf-8").splitlines() if x.strip() and x not in deja]
                with dst.open("a", encoding="utf-8", newline="\n") as h:
                    h.writelines(x + "\n" for x in manquantes)
                src.unlink()
            elif _sha256_fichier(dst) == _sha256_fichier(src):
                src.unlink()
            else:
                print(f"   [ATTENTION] deux versions differentes, les deux sont gardees : {src} / {dst}", flush=True)
            continue
        taille = src.stat().st_size
        remplacement_patient.remplacer(src, dst)
        if dst.stat().st_size != taille:
            raise RuntimeError(f"taille changee en rangeant {src} -> {dst}")
        n += 1
    return n


def retirer_bruts_deja_compactes(root: Path) -> int:
    """Un arret entre le renommage du Parquet et le retrait du ZIP laisse les deux : on retire le ZIP seulement si le
    manifeste garde a cote porte EXACTEMENT son empreinte."""
    n = 0
    for z in (Path(root) / BRUT).glob("*/*/*.zip"):
        marche, type_, jour = z.parent.parent.name, z.parent.name, z.stem
        pm = chemin_manifeste(root, marche, type_, jour)
        if ".tmp" in z.name or not chemin_compacte(root, marche, type_, jour).is_file() or not pm.is_file():
            continue
        try:
            if json.loads(gzip.decompress(pm.read_bytes()))["zip_sha256"] == _sha256_fichier(z):
                z.unlink()
                n += 1
        except (OSError, ValueError, KeyError):
            continue
    return n


def _priorite_basse() -> None:
    try:
        import psutil
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:  # noqa: BLE001 -- sans psutil : priorite normale
        pass


def _memoire_libre_go() -> float:
    try:
        import psutil
        return psutil.virtual_memory().available / 1e9
    except Exception:  # noqa: BLE001
        return 99.0


def _prendre_verrou(root: Path) -> bool:
    v = Path(root) / CERTIFIE / VERROU
    v.parent.mkdir(parents=True, exist_ok=True)
    autre = compacteur_en_cours(root)
    if autre:
        return False
    v.write_text(str(os.getpid()), encoding="utf-8")
    return True


def main(argv: list[str] | None = None) -> int:
    from cryptohftdata_affichage import Progression

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--travailleurs", type=int, default=3)
    ap.add_argument("--garder-brut", action="store_true", help="ne retire jamais le ZIP brut, meme verifie")
    ap.add_argument("--continu", action="store_true", help="tant qu'un telechargement tourne, attendre les nouveaux jours")
    ap.add_argument("--memoire-min-go", type=float, default=3.0)
    a = ap.parse_args(argv)
    root = Path(a.root)
    _priorite_basse()
    if not _prendre_verrou(root):
        print("Une compression CryptoHFTData tourne deja : rien a faire ici.", flush=True)
        return 0
    index = root / CERTIFIE / INDEX
    certification = root / BRUT / "CERTIFICATION_EXTERNE.ndjson"
    gain = faits = gardes = 0
    deja_vus: dict[Path, float] = {}             # jours non compactables (incomplets...) : pas retentes s'ils n'ont pas change
    # 1/12 : un jour deja juge (original deja le plus compact, schemas varies, empreinte fausse) n'est pas refait a chaque
    # lancement tant que son ZIP a la meme taille ; une perte detectee, elle, est toujours retentee.
    juges: dict[str, int] = {}
    if index.is_file():
        for x in index.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(x)
            except ValueError:
                continue
            if (d.get("verdict") in ("BRUT_PLUS_PETIT", "NON_COMPACTE") and "INCOMPLET" not in str(d.get("raison"))
                    and d.get("config") == CONFIG):                   # juge avec un AUTRE reglage : on retente
                juges[str(d.get("zip"))] = int(d.get("octets_zip") or -1)
            else:
                juges.pop(str(d.get("zip")), None)
    for z in a_compacter(root):
        rel = z.relative_to(root / BRUT).as_posix()
        if juges.get(rel) == z.stat().st_size:
            deja_vus[z] = z.stat().st_mtime
    print("=" * 78, flush=True)
    print(" Compression SANS PERTE de CryptoHFTData : chaque jour est verifie, compresse, RELU et compare a chaque", flush=True)
    print(" fichier d'origine ; l'original n'est retire qu'ensuite. Tu peux fermer cette fenetre : rien n'est perdu.", flush=True)
    print("=" * 78, flush=True)
    nettoyer_temporaires(root)
    ranges = ranger_dans_le_coffre(root)
    if ranges:
        print(f"   {ranges} fichier(s) ranges dans le coffre : {CERTIFIE}", flush=True)
    retires = retirer_bruts_deja_compactes(root)
    if retires:
        print(f"   {retires} ZIP deja compactes (verifies) retires.", flush=True)
    try:
        while True:
            liste = [z for z in a_compacter(root) if deja_vus.get(z) != z.stat().st_mtime]
            if not liste:
                if a.continu and autre_telechargement_en_cours():
                    time.sleep(60)
                    continue
                break
            octets_total = sum(z.stat().st_size for z in liste)
            print(f"{len(liste)} jour(s) a compresser ({octets_total / 1e9:.1f} Go bruts) ; {a.travailleurs} a la fois, "
                  "priorite basse.", flush=True)
            suivi = Progression("COMPRESSION", max(1, round(octets_total / 1e6)), "Mo bruts", disque=root / CERTIFIE).demarrer()
            with ProcessPoolExecutor(max_workers=max(1, a.travailleurs)) as pool:
                restant = list(liste)
                futurs: dict = {}

                def lancer(restant=restant, futurs=futurs, pool=pool) -> None:
                    while restant and len(futurs) < a.travailleurs * 2:
                        while _memoire_libre_go() < a.memoire_min_go:
                            time.sleep(10)
                        z = restant.pop(0)
                        futurs[pool.submit(compacter_zip, str(z), str(root), retirer_brut=not a.garder_brut)] = z

                lancer()
                while futurs:
                    f = next(as_completed(futurs))
                    z = futurs.pop(f)
                    ligne = consigner(root, f.result())
                    faits += 1
                    gain += int(ligne.get("gain_octets") or 0)
                    if ligne["verdict"] != "COMPACTE":
                        gardes += 1
                        with contextlib.suppress(OSError):
                            deja_vus[z] = z.stat().st_mtime
                        raison = {"BRUT_PLUS_PETIT": "il etait deja le plus compact",
                                  "PERTE_DETECTEE_RIEN_RETIRE": "relecture pas identique, rien retire"}.get(
                            ligne["verdict"], (ligne.get("raison") or ligne["verdict"]).split(" :")[0])
                        suivi.annoncer(f"   original garde INTACT ({raison}) : {ligne['zip']}"[:200])
                    suivi.avancer(round(int(ligne.get("octets_zip") or 0) / 1e6),
                                  detail=f"gagne {gain / 1e9:.2f} Go | {faits} jours, {gardes} originaux intacts | {ligne['zip']}")
                    lancer()
            suivi.terminer()
            with contextlib.suppress(OSError, ValueError):
                ecrire_index_externe(root)                     # le coffre et le labo savent ce qui est range
            if not a.continu:
                break
    finally:
        with contextlib.suppress(OSError, ValueError):
            ecrire_index_externe(root)
        with contextlib.suppress(OSError):
            (root / CERTIFIE / VERROU).unlink()
    print(f"\nCOMPRESSION TERMINEE : {faits} jour(s), {gain / 1e9:.2f} Go gagnes, {gardes} original(aux) garde(s) INTACT(S) "
          "(deja plus compact, incomplet ou anomalie : voir certifie\\INDEX.ndjson).", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
