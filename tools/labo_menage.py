r"""MÉNAGE DU LABO (14/12/2026) : le périmé est compressé SANS PERTE, ce qui ne peut plus servir est retiré.

    tools\python\python.exe tools\labo_menage.py                     (plan : dit ce qui serait fait, ne touche à rien)
    tools\python\python.exe tools\labo_menage.py --faire [--budget-go N]

Florent, 14/12/2026 : « il faut vraiment faire de la place dans le dossier » ; « le reste, on le compacte au maximum,
même s'il peut toujours le lire » ; « il doit aussi y avoir des données périmées » ; « on ne doit pas dégrader les
résultats. Et l'IA doit toujours faire son travail » ; « que ça soit resupprimé aussi quand on n'en a plus besoin ».

Trois sortes de périmé, rien d'autre :
  1. COPIES D'ENTRÉE DES SÉANCES FINIES : ``runtime/reports/copy_vault_quant_lab/<séance>/workspace`` et
     ``runtime/labo_tranches_*/workspace``. Ce sont des copies des données du coffre au moment de la séance ; la
     séance est finie quand AUCUN de ses fichiers n'a bougé depuis ``AGE_MIN_JOURS``. Ses ``*.jsonl`` sont compressés.
  2. SAUVEGARDES DE FUSIONS TERMINÉES : ``runtime/data/*.avant-fusion.bak``, ``*.polluted.bak``, ``*.fusion.tmp``.
     Compressées aussi : la preuve reste, en 10 fois moins de place.
  4. CACHE DES TÉLÉCHARGEMENTS À LA DEMANDE (``runtime/labo_a_la_demande``, 14/12/2026) : les fichiers horaires que le
     pont du labo a lus au site (carnets, trades), dont le JOUR (dans le chemin) est plus vieux que
     ``GARDE_A_LA_DEMANDE_JOURS`` : sorti de la fenêtre du moteur (21 jours) et de sa marge, plus aucun corpus ne le
     relit. Retirés après admission EXTERNE par le Certificateur ; les fichiers d'une tranche terminée dont le reçu
     attend encore le Certificateur sont conservés. Le site pourrait les redonner (Florent : « que ça soit resupprimé
     aussi quand on n'en a plus besoin »). Jamais d'après la date du fichier : une lecture ne la change pas, et le site
     n'en donne que 60 par minute.
  3. CACHE MORT DES ÉTUDES (``copiabilite_cache``) : une entrée qu'aucun calcul ne peut plus relire (version du
     lecteur dépassée, format ancien, ou fichier source qui n'est plus au coffre). Retirée : le calcul la referait à
     l'identique depuis le coffre s'il en avait besoin. Sans empreinte du lecteur NI index du coffre lisibles : rien.

Compression : ``flux_compresse.convertir_en_zstd`` écrit à côté (``<nom>.zst``), RELIT, compare l'empreinte du
contenu ; l'original n'est retiré qu'APRÈS cette relecture identique et son inscription au registre
(``REGISTRE``, une ligne JSON par fichier). Une ``.zst`` déjà là d'un passage interrompu n'est acceptée que si elle
relit le même contenu ; sinon RIEN n'est retiré et le refus est nommé. Lecture : ``flux_compresse.ouvrir_lecture``.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import stat
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.datasets import flux_compresse as flux  # noqa: E402

AGE_MIN_JOURS = 7.0
SEUIL_OCTETS = 1 << 20
#: niveau mesuré le 14/12 sur une séance du 18/11 : 0,086 du clair, 3,8 s pour 150 Mo (un cœur)
NIVEAU = 12
FILS = 4
REGISTRE = Path("runtime") / "reports" / "labo_menage" / "MENAGE.ndjson"
SEANCES = Path("runtime") / "reports" / "copy_vault_quant_lab"
DATA = Path("runtime") / "data"
SAUVEGARDES = (".avant-fusion.bak", ".polluted.bak", ".fusion.tmp")
CACHE_COPIABILITE = Path("runtime") / "research_lab" / "data" / "copiabilite_cache"
CACHE_A_LA_DEMANDE = Path("runtime") / "labo_a_la_demande"
#: chaque corpus neuf relit les 21 derniers jours (fenêtre du moteur) : un jour reste tant qu'il peut y entrer, plus 3
GARDE_A_LA_DEMANDE_JOURS = 24
_JOUR_DANS_LE_CHEMIN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SCHEMA_CACHE = "copy-vault-fills-parser.v2"
INDEX_LOCAL = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"
_NOM_CACHE = re.compile(r"^fills-v1-(?:(?P<fp>[0-9a-f]{16})(?:-lag\d+)?-)?(?P<sha>[0-9a-f]{64})$")


def _plus_recent(dossier: Path) -> float:
    plus = 0.0
    for d, _sous, fichiers in os.walk(dossier):
        for nom in fichiers:
            try:
                plus = max(plus, os.stat(os.path.join(d, nom)).st_mtime)
            except OSError:
                continue
    return plus


def _jsonl_de(dossier: Path, seuil: int) -> list[Path]:
    return sorted(p for p in dossier.rglob("*.jsonl") if p.is_file() and p.stat().st_size >= seuil)


def candidats(root: Path, *, maintenant: float, age_min_s: float, seuil_octets: int) -> list[Path]:
    """Fichiers périmés à compresser (sortes 1 et 2), du plus ancien au plus récent."""
    limite = maintenant - age_min_s
    trouves: list[Path] = []
    seances = sorted(p for p in (root / SEANCES).glob("*") if (p / "workspace").is_dir())
    seances += sorted(p for p in (root / "runtime").glob("labo_tranches_*") if (p / "workspace").is_dir())
    for seance in seances:
        if _plus_recent(seance) < limite:
            trouves += _jsonl_de(seance / "workspace", seuil_octets)
    if (root / DATA).is_dir():
        for e in os.scandir(root / DATA):
            if e.is_file() and e.name.endswith(SAUVEGARDES):
                st = e.stat()
                if st.st_mtime < limite and st.st_size >= seuil_octets:
                    trouves.append(Path(e.path))
    return trouves


def _inscrire(root: Path, ligne: dict[str, Any]) -> None:
    cible = root / REGISTRE
    cible.parent.mkdir(parents=True, exist_ok=True)
    with open(cible, "a", encoding="utf-8", newline="\n") as h:
        h.write(json.dumps(ligne, ensure_ascii=False, sort_keys=True) + "\n")
        h.flush()
        os.fsync(h.fileno())


def _retirer(p: Path) -> None:
    with contextlib.suppress(OSError):
        os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
    p.unlink()


def compresser(root: Path, source: Path, *, niveau: int, fils: int, maintenant: float) -> dict[str, Any]:
    """Compresse ``source`` à côté, relue identique, l'inscrit, PUIS retire l'original. Lève en cas de doute."""
    zst = source.with_name(source.name + ".zst")
    if zst.exists():
        attendu = flux._empreinte_du_contenu(source)
        relu = flux._empreinte_du_contenu(zst)
        if relu != attendu:
            raise flux.ConversionNonIdentique(f"{zst} existe et ne relit pas {source.name} à l'identique")
        info = {"sha256_contenu": attendu[0], "lignes": attendu[1], "octets_contenu": attendu[2],
                "octets_source": source.stat().st_size, "octets_zstd": zst.stat().st_size, "reprise": True}
    else:
        info = flux.convertir_en_zstd(source, zst, niveau=niveau, fils=fils)
    ligne = {"action": "COMPRESSE", "fichier": str(source), "zst": str(zst), "sha256_contenu": info["sha256_contenu"],
             "lignes": info["lignes"], "octets_source": info["octets_source"], "octets_zstd": info["octets_zstd"],
             "le": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(maintenant))}
    _inscrire(root, ligne)
    _retirer(source)
    return ligne


def empreinte_cache_actuelle() -> str | None:
    """L'empreinte que le calcul RÉEL de ``etude_copiabilite`` donne à son cache (None si illisible)."""
    try:
        import etude_copiabilite as EC
        return EC._fills_parser_fingerprint(EC.PARSER_VERSION, EC.np.__version__, EC.pd.__version__,
                                            tuple(sys.version_info[:2]))
    except Exception:  # noqa: BLE001 - sans empreinte sûre, aucun cache n'est retiré
        return None


def shas_du_coffre(root: Path) -> set[str] | None:
    try:
        from hl_observer.datasets.index_local import shards_de_l_index
        shas = {str(s.get("sha256")) for s in shards_de_l_index(root / INDEX_LOCAL) if isinstance(s, dict)}
    except Exception:  # noqa: BLE001 - index illisible : aucun cache n'est retiré pour « source partie »
        return None
    return shas or None


def caches_morts(root: Path, *, empreinte: str | None, shas_vivants: set[str] | None, maintenant: float,
                 age_min_s: float) -> list[Path]:
    """Les ``.pkl`` du cache des fills qu'aucun calcul ne peut plus relire (leur ``.json`` part avec eux)."""
    if empreinte is None or shas_vivants is None:
        return []
    dossier = root / CACHE_COPIABILITE
    if not dossier.is_dir():
        return []
    morts: list[Path] = []
    for e in os.scandir(dossier):
        if not (e.is_file() and e.name.endswith(".pkl")):
            continue
        m = _NOM_CACHE.match(e.name[:-4])
        if not m or e.stat().st_mtime >= maintenant - age_min_s:
            continue
        meta = Path(e.path).with_suffix(".json")
        try:
            info = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        lisible = (m.group("fp") == empreinte[:16] and info.get("schema") == SCHEMA_CACHE
                   and info.get("fingerprint") == empreinte)
        if not lisible or m.group("sha") not in shas_vivants:
            morts.append(Path(e.path))
    return sorted(morts)


def cache_a_la_demande_perime(root: Path, *, maintenant: float, garde_jours: int = GARDE_A_LA_DEMANDE_JOURS
                              ) -> list[Path]:
    """Les fichiers du cache des téléchargements à la demande dont le jour est sorti de la fenêtre (``garde_jours``).
    Un fichier sans jour lisible dans son chemin n'est jamais retenu."""
    import datetime as dt
    dossier = Path(root) / CACHE_A_LA_DEMANDE
    if not dossier.is_dir():
        return []
    limite = (dt.datetime.fromtimestamp(maintenant, dt.timezone.utc) - dt.timedelta(days=garde_jours)).strftime("%Y-%m-%d")
    vieux: list[Path] = []
    borne = dossier.resolve()
    for base, _dossiers, fichiers in os.walk(dossier):
        rep = Path(base)
        jours = [p for p in rep.relative_to(dossier).parts if _JOUR_DANS_LE_CHEMIN.match(p)]
        if len(jours) != 1 or jours[0] >= limite or not rep.resolve().is_relative_to(borne):
            continue
        for nom in fichiers:
            fichier = rep / nom
            # Le lecteur publie par renommage depuis des .tmp ; le ménage ne possède pas ces écritures.
            if fichier.suffix in {".parquet", ".introuvable", ".absent"} and not fichier.is_symlink():
                vieux.append(fichier)
    return sorted(vieux)


def _admission_labo(root: Path) -> dict[str, list[tuple[str, dict[str, Any]]]]:
    """Mesure AI : les fichiers admis au coffre externe depuis le cache du labo ({} si illisible : rien n'est admis),
    regroupés par début de nom (``type/jour/heure/symbole__``) : une recherche directe par fichier du cache au lieu de
    parcourir toute l'admission à chaque fois (16/12/2026 : ≈ 100 000 fichiers × 8 000 entrées sinon)."""
    from coffre_externe_telechargements import COFFRE_EXTERNE, SOURCE_LABO, _json_sans_doublons

    p = Path(root) / COFFRE_EXTERNE / SOURCE_LABO / "ADMISSION.json"
    try:
        lu = _json_sans_doublons(p) if p.is_file() else {}
    except (OSError, ValueError):
        return {}
    fichiers = lu.get("fichiers", {}) if isinstance(lu, dict) else {}
    par_debut: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for rel, e in (fichiers.items() if isinstance(fichiers, dict) else ()):
        if isinstance(rel, str) and "__" in rel and isinstance(e, dict):
            par_debut[rel[:rel.rindex("__") + 2]].append((rel, e))
    return dict(par_debut)


def _admis_au_coffre(root: Path, f: Path, sha: str, octets: int,
                     admission: dict[str, list[tuple[str, dict[str, Any]]]]) -> bool:
    """Le même octet du cache est admis au coffre externe (copie ou lien) : ``type/jour/heure/symbole__<sha>``."""
    from coffre_externe_telechargements import COFFRE_EXTERNE, SOURCE_LABO

    try:
        type_, jour, heure, nom = f.relative_to(Path(root) / CACHE_A_LA_DEMANDE / "cryptohftdata").parts
    except ValueError:
        return False
    debut = f"{type_}/{jour}/{heure}/{nom.removesuffix('.parquet')}__"
    for rel, e in admission.get(debut, ()):
        if e.get("sha256") == sha and sha.startswith(rel[len(debut):].removesuffix(".parquet")):
            cible = Path(root) / COFFRE_EXTERNE / SOURCE_LABO / rel
            with contextlib.suppress(OSError):
                if cible.stat().st_size == octets:
                    return True
    return False


def _reste_ailleurs(root: Path, f: Path, admission: dict[str, list[tuple[str, dict[str, Any]]]] | None = None,
                   ) -> bool:
    """Mesure AI : vrai si le fichier du cache existe encore ailleurs à l'identique : au dépôt privé (même empreinte,
    même taille) ou admis au coffre externe. Un témoin (pas un ``.parquet``) n'est pas une donnée : il peut partir.
    Un fichier lié (n_link > 1) vit aussi au coffre externe."""
    import hashlib

    import presence_en_ligne as PEL

    if f.suffix != ".parquet":
        return True
    try:
        st = f.stat()
        if st.st_nlink > 1:
            return True
        with f.open("rb") as h:
            sha = hashlib.file_digest(h, "sha256").hexdigest()
    except OSError:
        return False
    return (PEL.en_ligne(Path(root), PEL.relatif(Path(root), f), sha256=sha, octets=st.st_size)
            or _admis_au_coffre(root, f, sha, st.st_size, admission or {}))


def _caches_labo_en_attente_certificateur(root: Path) -> tuple[set[Path], bool, list[str]]:
    """Épingle les caches cités par un reçu de tranche tant que le Certificateur ne les a pas admis en EXTERNE.

    Une preuve illisible rend la décision incertaine : dans ce cas le ménage garde tous les caches périmés et le
    signale, plutôt que de supprimer une entrée dont la provenance ne peut pas être déterminée.
    """
    import telecharger_donnees as TD
    from coffre_externe_telechargements import COFFRE_EXTERNE, SOURCE_LABO, _json_sans_doublons

    root = Path(root).resolve()
    transit_path = TD.chemin_manifeste(root, SOURCE_LABO)
    admission_path = root / COFFRE_EXTERNE / SOURCE_LABO / "ADMISSION.json"
    problemes: list[str] = []
    proteger_tout = False
    try:
        transit = _json_sans_doublons(transit_path) if transit_path.is_file() else {"source": SOURCE_LABO, "fichiers": {}}
        admission = _json_sans_doublons(admission_path) if admission_path.is_file() else {"fichiers": {}}
        if (not isinstance(transit, dict) or transit.get("source") != SOURCE_LABO
                or not isinstance(transit.get("fichiers"), dict)
                or not isinstance(admission, dict) or not isinstance(admission.get("fichiers", {}), dict)):
            raise ValueError("manifeste de transit ou d'admission invalide")
    except (OSError, ValueError, TypeError) as exc:
        return set(), True, [f"preuves d'admission labo illisibles : {type(exc).__name__}"]

    admis: set[tuple[str, str, str, str, str]] = set()
    for rel, preuve in transit["fichiers"].items():
        if not isinstance(rel, str) or not isinstance(preuve, dict) or preuve.get("statut") != TD.VALIDE:
            continue
        sha = preuve.get("sha256")
        entree = admission["fichiers"].get(rel)
        cible = root / COFFRE_EXTERNE / SOURCE_LABO / rel
        if (not isinstance(sha, str) or len(sha) != 64 or not isinstance(entree, dict)
                or entree.get("sha256") != sha or not cible.is_file()):
            continue
        try:
            st = cible.stat()
            if st.st_size != entree.get("octets") or st.st_mtime_ns != entree.get("mtime_ns"):
                continue
        except OSError:
            continue
        morceaux = rel.split("/")
        if len(morceaux) != 4:
            continue
        type_, jour, heure, nom = morceaux
        prefixe, separateur, fin = nom.removesuffix(".parquet").rpartition("__")
        if (not separateur or len(fin) not in (16, 24, 32, 40, 48, 56, 64)
                or not sha.startswith(fin)):
            continue
        admis.add((type_, jour, heure, prefixe, sha))

    runtime = root / "runtime"
    sidecars = sorted(runtime.glob("labo_deux_phases_*/phase1/t*/PROVENANCE_TELECHARGEMENTS.json"))
    manifestes = sorted(runtime.glob("labo_deux_phases_*/phase1/t*/MANIFESTE.json"))
    sidecar_dirs = {p.parent for p in sidecars}
    for chemin_manifeste in manifestes:
        if chemin_manifeste.parent in sidecar_dirs:
            continue
        try:
            manifeste = _json_sans_doublons(chemin_manifeste)
        except (OSError, ValueError, TypeError):
            proteger_tout = True
            problemes.append(f"manifeste de tranche illisible : {chemin_manifeste.parent.name}")
            continue
        if isinstance(manifeste, dict) and manifeste.get("source_du_corpus") == "TELECHARGEMENTS":
            proteger_tout = True
            problemes.append(f"reçu téléchargé sans sidecar : {chemin_manifeste.parent.name}")

    caches: set[Path] = set()
    for sidecar in sidecars:
        try:
            provenance = _json_sans_doublons(sidecar)
            empreintes = provenance.get("empreintes") if isinstance(provenance, dict) else None
            if not isinstance(empreintes, dict):
                raise ValueError("empreintes absentes")
        except (OSError, ValueError, TypeError):
            proteger_tout = True
            problemes.append(f"sidecar de tranche illisible : {sidecar.parent.name}")
            continue

        manifeste_path = sidecar.with_name("MANIFESTE.json")
        if manifeste_path.is_file():
            try:
                manifeste = _json_sans_doublons(manifeste_path)
            except (OSError, ValueError, TypeError):
                proteger_tout = True
                problemes.append(f"manifeste de tranche illisible : {sidecar.parent.name}")
                manifeste = None
            if isinstance(manifeste, dict):
                try:
                    sha_sidecar = TD.sha256_fichier(sidecar)
                except OSError:
                    proteger_tout = True
                    problemes.append(f"sidecar de tranche illisible : {sidecar.parent.name}")
                    sha_sidecar = ""
                if (manifeste.get("source_du_corpus") != "TELECHARGEMENTS"
                        or manifeste.get("sha256_provenance_telechargements") != sha_sidecar):
                    problemes.append(f"provenance non liée au manifeste : {sidecar.parent.name}")

        for cle, sha in empreintes.items():
            if not isinstance(cle, str) or not cle.startswith("cryptohftdata/"):
                continue
            morceaux = cle.split("/")
            if (len(morceaux) != 5 or not re.fullmatch(r"[A-Za-z0-9_-]+", morceaux[1])
                    or not _JOUR_DANS_LE_CHEMIN.fullmatch(morceaux[2])
                    or not re.fullmatch(r"\d{2}", morceaux[3]) or int(morceaux[3]) > 23
                    or not re.fullmatch(r"[A-Za-z0-9_.%~-]+", morceaux[4])):
                proteger_tout = True
                problemes.append(f"clé de cache illisible : {sidecar.parent.name}")
                continue
            type_, jour, heure, symbole = morceaux[1:]
            try:
                import datetime as dt
                dt.date.fromisoformat(jour)
            except ValueError:
                proteger_tout = True
                problemes.append(f"date de cache illisible : {sidecar.parent.name}")
                continue
            cache = root / CACHE_A_LA_DEMANDE / "cryptohftdata" / type_ / jour / heure / f"{symbole}.parquet"
            if not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
                caches.add(cache)
                continue
            if (type_, jour, heure, symbole, sha) not in admis:
                caches.add(cache)

    if proteger_tout:
        problemes = list(dict.fromkeys(problemes))[:20]
    return caches, proteger_tout, problemes


def passer(root: Path, *, faire: bool, maintenant: float | None = None, budget_octets: int | None = None,
           age_min_s: float = AGE_MIN_JOURS * 86400, seuil_octets: int = SEUIL_OCTETS, niveau: int = NIVEAU,
           fils: int = FILS, empreinte_cache: str | None = None, shas_vivants: set[str] | None = None) -> dict[str, Any]:
    """Un passage. ``faire=False`` : le plan seul, rien n'est touché."""
    t = time.time() if maintenant is None else maintenant
    bilan: dict[str, Any] = {"plan": [], "compresses": 0, "octets_avant": 0, "octets_apres": 0, "refus": [],
                             "caches_retires": 0, "octets_caches": 0, "telechargements_retires": 0, "octets_telechargements": 0,
                             "telechargements_proteges": 0, "octets_telechargements_proteges": 0,
                             "rendus_a_github": 0, "octets_rendus_a_github": 0}
    faits = 0
    for f in candidats(root, maintenant=t, age_min_s=age_min_s, seuil_octets=seuil_octets):
        taille = f.stat().st_size
        bilan["plan"].append({"fichier": str(f), "octets": taille, "action": "COMPRESSER"})
        if not faire or (budget_octets is not None and faits >= budget_octets):
            continue
        try:
            ligne = compresser(root, f, niveau=niveau, fils=fils, maintenant=t)
        except Exception as exc:  # noqa: BLE001 - chaque refus est nommé ; l'original reste
            bilan["refus"].append({"fichier": str(f), "motif": f"{type(exc).__name__}: {exc}"})
            continue
        faits += taille
        bilan["compresses"] += 1
        bilan["octets_avant"] += ligne["octets_source"]
        bilan["octets_apres"] += ligne["octets_zstd"]
    for pkl in caches_morts(root, empreinte=empreinte_cache, shas_vivants=shas_vivants, maintenant=t,
                            age_min_s=age_min_s):
        meta = pkl.with_suffix(".json")
        octets = pkl.stat().st_size + (meta.stat().st_size if meta.exists() else 0)
        bilan["plan"].append({"fichier": str(pkl), "octets": octets, "action": "RETIRER_CACHE_MORT"})
        if not faire:
            continue
        _inscrire(root, {"action": "RETIRE_CACHE_MORT", "fichier": str(pkl), "octets": octets,
                         "le": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t))})
        _retirer(pkl)
        if meta.exists():
            _retirer(meta)
        bilan["caches_retires"] += 1
        bilan["octets_caches"] += octets
    telechargements_proteges, proteger_tout, erreurs_preuves = _caches_labo_en_attente_certificateur(root)
    for erreur in erreurs_preuves:
        bilan["refus"].append({"fichier": "runtime/labo_deux_phases_*/phase1", "motif": erreur})
    admission_labo = _admission_labo(root)
    for f in cache_a_la_demande_perime(root, maintenant=t):
        try:
            octets = f.stat().st_size
        except FileNotFoundError:
            continue
        if proteger_tout or f.resolve() in telechargements_proteges:
            bilan["plan"].append({"fichier": str(f), "octets": octets,
                                   "action": "GARDER_JUSQU_AU_CERTIFICATEUR"})
            bilan["telechargements_proteges"] += 1
            bilan["octets_telechargements_proteges"] += octets
            continue
        if not _reste_ailleurs(root, f, admission_labo):
            # Mesure AI (Grok Bot) : une donnée du cache qui n'est NI au dépôt privé (même empreinte), NI liée au coffre
            # externe, n'existe plus qu'ici : la retirer, c'est la redemander au site (60/min) ou la perdre s'il ne
            # la publie plus. Gardée jusqu'à son envoi (donnees_vers_releases --seulement tiers).
            bilan["plan"].append({"fichier": str(f), "octets": octets, "action": "GARDER_PAS_ENCORE_EN_LIGNE"})
            bilan["telechargements_pas_en_ligne"] = bilan.get("telechargements_pas_en_ligne", 0) + 1
            continue
        bilan["plan"].append({"fichier": str(f), "octets": octets, "action": "RETIRER_TELECHARGEMENT_A_LA_DEMANDE"})
        if not faire:
            continue
        _inscrire(root, {"action": "RETIRE_TELECHARGEMENT_A_LA_DEMANDE", "fichier": str(f), "octets": octets,
                         "le": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t))})
        _retirer(f)
        bilan["telechargements_retires"] += 1
        bilan["octets_telechargements"] += octets
    # 15/12/2026 : le coffre vit sur GitHub. Ce qui en est revenu pour une lecture repart après 24 h, s'il est encore
    # en ligne sous la même empreinte et relu identique (le labo le reprend en 1 à 2 s s'il le redemande).
    from hl_observer.datasets import coffre_en_ligne
    for rel in coffre_en_ligne.ramenes_a_rendre(root, maintenant=t):
        f = Path(root) / rel
        octets = f.stat().st_size
        bilan["plan"].append({"fichier": str(f), "octets": octets, "action": "RENDRE_A_GITHUB"})
        if not faire:
            continue
        _inscrire(root, {"action": "RENDU_A_GITHUB", "fichier": rel, "octets": octets,
                         "le": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t))})
        _retirer(f)
        bilan["rendus_a_github"] += 1
        bilan["octets_rendus_a_github"] += octets
    return bilan


#: le pilote du labo demande le ménage à chaque tour ; il ne passe qu'une fois par ``INTERVALLE_S``, borné à ``BUDGET_DU_JOUR``
INTERVALLE_S = 20 * 3600.0
BUDGET_DU_JOUR = 25 * 10**9
DERNIER = Path("runtime") / "reports" / "labo_menage" / "DERNIER_PASSAGE.json"


def phrase(bilan: dict[str, Any]) -> str:
    if not (bilan["compresses"] or bilan["caches_retires"] or bilan["refus"]
            or bilan.get("telechargements_retires") or bilan.get("telechargements_proteges")):
        return "Ménage du labo : rien de périmé."
    texte = (f"Ménage du labo : {bilan['compresses']} fichiers périmés compressés ({bilan['octets_avant'] / 1e9:.1f} Go -> "
             f"{bilan['octets_apres'] / 1e9:.1f} Go, relus identiques avant le retrait de l'original), "
             f"{bilan['caches_retires']} entrées de cache mortes retirées ({bilan['octets_caches'] / 1e9:.1f} Go)"
             + (f", {bilan['telechargements_retires']} téléchargements à la demande devenus inutiles retirés "
                f"({bilan['octets_telechargements'] / 1e9:.1f} Go)" if bilan.get("telechargements_retires") else "") + ".")
    if bilan["refus"]:
        texte += f" {len(bilan['refus'])} fichiers gardés tels quels (voir {REGISTRE.parent})."
    if bilan.get("telechargements_proteges"):
        texte += (f" {bilan['telechargements_proteges']} téléchargement(s) à la demande conservé(s) jusqu'au "
                  "passage manuel du Certificateur.")
    return texte


def faire_le_menage_si_du(root: Path, *, maintenant: float | None = None, **options: Any) -> str | None:
    """Un passage si le dernier date de plus de ``INTERVALLE_S`` ; rend la phrase à dire, ``None`` s'il n'était pas dû."""
    root = Path(root)
    t = time.time() if maintenant is None else maintenant
    try:
        dernier = float(json.loads((root / DERNIER).read_text(encoding="utf-8"))["le"])
    except (OSError, ValueError, KeyError, TypeError):
        dernier = None
    if dernier is not None and t - dernier < INTERVALLE_S:
        return None
    options.setdefault("budget_octets", BUDGET_DU_JOUR)
    if "empreinte_cache" not in options:
        options["empreinte_cache"] = empreinte_cache_actuelle()
    if "shas_vivants" not in options:
        options["shas_vivants"] = shas_du_coffre(root)
    bilan = passer(root, faire=True, maintenant=t, **options)
    texte = phrase(bilan)
    try:                                            # 14/12 : les téléchargements que personne ne demande, preuve gardée
        import donnees_a_la_demande as AD
        rangement = AD.ranger(root, faire=True, maintenant=t)
        if rangement["retires"]:
            texte += " " + AD.phrase(rangement)
        bilan["refus"] += rangement["refus"]
    except Exception as exc:  # noqa: BLE001 - dit, jamais une raison d'arrêter le ménage
        texte += f" Rangement à la demande impossible ({type(exc).__name__}: {exc})."
    cible = root / DERNIER
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_suffix(".tmp")
    tmp.write_text(json.dumps({"le": t, "phrase": texte, "refus": bilan["refus"][:20]}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, cible)
    return texte


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--faire", action="store_true", help="agir (sans : le plan seul)")
    p.add_argument("--budget-go", type=float, default=None, help="au plus N Go compressés par passage")
    a = p.parse_args(argv)
    root = Path(a.racine)
    budget = None if a.budget_go is None else int(a.budget_go * 1e9)
    bilan = passer(root, faire=a.faire, budget_octets=budget, empreinte_cache=empreinte_cache_actuelle(),
                   shas_vivants=shas_du_coffre(root))
    a_compresser = [x for x in bilan["plan"] if x["action"] == "COMPRESSER"]
    caches = [x for x in bilan["plan"] if x["action"] == "RETIRER_CACHE_MORT"]
    proteges = [x for x in bilan["plan"] if x["action"] == "GARDER_JUSQU_AU_CERTIFICATEUR"]
    print(f"MENAGE DU LABO : {len(a_compresser)} fichiers périmés ({sum(x['octets'] for x in a_compresser) / 1e9:.1f} Go)"
          f" ; {len(caches)} entrées de cache mortes ({sum(x['octets'] for x in caches) / 1e9:.1f} Go)"
          f" ; {len(proteges)} téléchargements gardés pour le Certificateur", flush=True)
    if not a.faire:
        print("PLAN SEUL : rien n'a été touché (ajouter --faire pour agir).", flush=True)
        return 0
    print(f"Compressés : {bilan['compresses']} ({bilan['octets_avant'] / 1e9:.1f} Go -> {bilan['octets_apres'] / 1e9:.1f} Go),"
          f" chacun relu identique AVANT le retrait de l'original ; caches morts retirés : {bilan['caches_retires']}"
          f" ({bilan['octets_caches'] / 1e9:.1f} Go). Registre : {REGISTRE}", flush=True)
    for r in bilan["refus"]:
        print(f"  GARDÉ TEL QUEL : {r['fichier']} : {r['motif']}", flush=True)
    return 0 if not bilan["refus"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
