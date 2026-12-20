"""Étape zstd du Certificateur : le coffre passe du gzip au zstd, SANS PERTE (4/12/2026, n° 270).

DEMANDE DE FLORENT, le 4/12/2026 : « pour le ztd ou un truc comme ça pour la compression je suis ok », puis
« met le dans le certificateur ».

Ce que fait l'étape, sous le verrou du Certificateur (``runtime/data/coffre_certificateur.lock``, le même que le
scellement et le dédoublonnage) et sur le modèle du dédoublonnage du 24/11 :
  1. pour chaque fragment actif « .jsonl.gz » de ``LOCAL_INDEX.json`` : écrit le « .jsonl.zst » À CÔTÉ, le relit et
     compare le contenu décompressé (SHA-256, lignes, octets) — ``flux_compresse.convertir_en_zstd`` ;
  2. inscrit le remplaçant dans l'index (même entrée : lot, famille, coins, jours, dépôts…, plus un bloc
     « compression ») ; l'entrée d'origine passe, complète, dans ``shards_remplaces`` (``motif_code`` =
     « conversion_zstd », ``remplace_par``) ; une ligne par fragment dans ``CONVERSIONS_ZSTD.jsonl`` ;
  3. retire le gzip seulement APRÈS l'inscription, et seulement s'il est encore celui de l'index (SHA-256).

Jamais touchés : un fragment d'un passage inachevé (la reprise du scellement le relit), un fragment de moins de 2 jours,
un fragment différent de son index, un fragment des doublons connus (déclarés immuables), un « .zst » déjà présent et
différent. Un arrêt à n'importe quel moment se reprend au passage suivant : un zstd déjà écrit et identique est
adopté ; un gzip déjà remplacé est retiré si son remplaçant est intact, gardé sinon.

L'étape REFUSE de convertir tant qu'un module qui lit le coffre l'ouvre encore avec ``gzip.open`` ou le cherche par
« .gz » (``lecteurs_pas_prets``) : il planterait, ou pire, manquerait des fragments sans rien dire. Une ligne de code
justifiée par un commentaire « zstd-ok: <raison> » est acceptée (ex. : un rapport écrit, jamais un fragment lu).

PAPER / READ-ONLY vis-à-vis des marchés : aucune requête réseau, aucun ordre.
"""
from __future__ import annotations

import ast
import contextlib
import json
import os
import time
import uuid
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hl_observer.datasets import flux_compresse as F

INDEX = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"
MANIFESTES = Path("runtime") / "coffre_certifie" / "local" / "manifests"
DOUBLONS_CONNUS = Path("runtime") / "coffre_certifie" / "DOUBLONS_CONNUS.json"
JOURNAL = Path("runtime") / "coffre_certifie" / "CONVERSIONS_ZSTD.jsonl"
VERROU = Path("runtime") / "data" / "coffre_certificateur.lock"
#: Un fragment plus jeune peut encore être repris par un passage du scellement : on attend.
AGE_MIN_S = 2 * 86_400
#: Mesure du 4/12 (un fichier témoin par famille, pondéré) : voir ``docs/audit/AVANCEMENT_OBJECTIF.md``.
NIVEAU = 9
#: L'index (≈ 35 Mo) est réécrit après ce nombre de fragments, ou ce délai : ~2 s par écriture.
INSCRIRE_TOUS = 50
INSCRIRE_TOUTES_LES_S = 120.0
MOTIF_CODE = "conversion_zstd"

# ---------------------------------------------------------------------------------------------- lecteurs du coffre
MARQUES_DU_COFFRE = ("coffre_certifie", "LOCAL_INDEX", "COFFRE_INDEX", "CATALOGUE_LABO", "local/shards")
EXEMPTION = "zstd-ok:"
PORTES = frozenset({"src/hl_observer/datasets/flux_compresse.py", "src/hl_observer/datasets/coffre_zstd.py",
                    "tools/coffre_zstd.py"})


def _nom_de_module(rel: str) -> str:
    chemin = rel[:-3]
    if chemin.startswith("src/"):
        chemin = chemin[4:]
    elif chemin.startswith("tools/"):
        chemin = chemin[6:]
    if chemin.endswith("/__init__"):
        chemin = chemin[: -len("/__init__")]
    return chemin.replace("/", ".")


def _imports(arbre: ast.AST) -> set[str]:
    noms: set[str] = set()
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Import):
            noms.update(a.name for a in noeud.names)
        elif isinstance(noeud, ast.ImportFrom) and noeud.module and not noeud.level:
            noms.add(noeud.module)
            noms.update(f"{noeud.module}.{a.name}" for a in noeud.names)
    return noms


def _texte_constant(noeud: ast.AST) -> str | None:
    return noeud.value if isinstance(noeud, ast.Constant) and isinstance(noeud.value, str) else None


def _est_gzip(attribut: ast.AST, noms: frozenset[str] = frozenset({"gzip"})) -> bool:
    return (isinstance(attribut, ast.Attribute) and attribut.attr in ("open", "GzipFile")
            and isinstance(attribut.value, ast.Name) and attribut.value.id in noms)


def _motifs(arbre: ast.AST) -> list[tuple[int, str]]:
    trouves: list[tuple[int, str]] = []
    # 15/12/2026 : « import gzip as _gzip » échappait au contrôle (copy_vault_tier_local rejetait ainsi tout le zstd).
    noms = frozenset({"gzip"} | {a.asname for n in ast.walk(arbre) if isinstance(n, ast.Import)
                                 for a in n.names if a.name == "gzip" and a.asname})
    docstrings = {id(n.body[0].value) for n in ast.walk(arbre)
                  if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body
                  and isinstance(n.body[0], ast.Expr) and _texte_constant(n.body[0].value) is not None}
    appeles: set[int] = set()
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Call) and _est_gzip(noeud.func, noms):
            appeles.add(id(noeud.func))
            mode = noeud.args[1] if len(noeud.args) > 1 else next((k.value for k in noeud.keywords if k.arg == "mode"), None)
            if mode is None:
                trouves.append((noeud.lineno, "gzip_lecture"))
            elif _texte_constant(mode) is not None:
                if not any(c in mode.value for c in "wax"):
                    trouves.append((noeud.lineno, "gzip_lecture"))
            else:
                trouves.append((noeud.lineno, "gzip_mode_inconnu"))
        elif isinstance(noeud, ast.ImportFrom) and noeud.module == "gzip":
            if any(a.name in ("open", "GzipFile", "*") for a in noeud.names):
                trouves.append((noeud.lineno, "gzip_import_direct"))
        elif isinstance(noeud, ast.Call) and isinstance(noeud.func, ast.Attribute) and noeud.func.attr in (
                "decompress", "decompressobj") and isinstance(noeud.func.value, ast.Name) and noeud.func.value.id == "zlib":
            bits = [a for a in noeud.args[1:2]] + [k.value for k in noeud.keywords if k.arg == "wbits"]
            if any(isinstance(b, ast.Constant) and b.value in (31, 47) for b in bits):
                trouves.append((noeud.lineno, "zlib_gzip"))
    for noeud in ast.walk(arbre):
        if _est_gzip(noeud, noms) and id(noeud) not in appeles:
            trouves.append((noeud.lineno, "gzip_open_reference"))
        texte = _texte_constant(noeud)
        if texte is not None and ".gz" in texte and id(noeud) not in docstrings:
            trouves.append((noeud.lineno, "motif_gz"))
    return trouves


def lecteurs_pas_prets(root: str | Path) -> list[dict[str, Any]]:
    """Chaque lecture gzip ou motif « .gz » d'un module qui touche au coffre (directement, ou en important un module
    qui y touche), hors ligne justifiée « zstd-ok: ». Vide : tous les lecteurs savent lire le zstd."""
    root = Path(root)
    fichiers: dict[str, tuple[str, ast.AST | None]] = {}
    for base in ("src", "tools"):
        dossier = root / base
        if not dossier.is_dir():
            continue
        for chemin in dossier.rglob("*.py"):
            if "__pycache__" in chemin.parts:
                continue
            rel = chemin.relative_to(root).as_posix()
            texte = chemin.read_text(encoding="utf-8", errors="replace")
            try:
                arbre: ast.AST | None = ast.parse(texte)
            except SyntaxError:
                arbre = None
            fichiers[rel] = (texte, arbre)
    marques = {rel for rel, (texte, _) in fichiers.items() if any(m in texte for m in MARQUES_DU_COFFRE)}
    modules_marques = {_nom_de_module(rel) for rel in marques}
    resultat: list[dict[str, Any]] = []
    for rel, (texte, arbre) in sorted(fichiers.items()):
        if rel in PORTES:
            continue
        if arbre is None:
            if rel in marques:
                resultat.append({"fichier": rel, "ligne": 0, "motif": "code_illisible", "extrait": ""})
            continue
        if rel not in marques and not (_imports(arbre) & modules_marques):
            continue
        lignes = texte.splitlines()
        for ligne, motif in sorted(set(_motifs(arbre))):
            source = lignes[ligne - 1] if 0 < ligne <= len(lignes) else ""
            if EXEMPTION in source:
                continue
            resultat.append({"fichier": rel, "ligne": ligne, "motif": motif, "extrait": source.strip()[:160]})
    return resultat


# ---------------------------------------------------------------------------------------------- conversion
def _lire_json(chemin: Path) -> Any:
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _ecrire_index(chemin: Path, index: dict[str, Any]) -> None:
    """Comme le scellement (``_ecrire_json_atomique``) : indent=2, UTF-8, fichier « .partial » puis renommage."""
    tmp = chemin.with_suffix(chemin.suffix + ".partial")
    tmp.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    for essai in range(8):
        try:
            os.replace(tmp, chemin)
            return
        except PermissionError:          # Windows : antivirus ou indexeur qui tient le fichier un instant
            if essai == 7:
                raise
            time.sleep(0.25 * (essai + 1))


def _passages_inacheves(root: Path) -> set[str]:
    dossier = root / MANIFESTES
    lots: set[str] = set()
    if dossier.is_dir():
        for chemin in dossier.glob("*.json"):
            manifeste = _lire_json(chemin)
            if isinstance(manifeste, dict) and manifeste.get("en_cours"):
                lots.add(str(manifeste.get("batch_id") or chemin.stem))
    return lots


def _noms_des_doublons_connus(root: Path) -> set[str]:
    noms: set[str] = set()

    def parcourir(objet: Any) -> None:
        if isinstance(objet, dict):
            for valeur in objet.values():
                parcourir(valeur)
        elif isinstance(objet, list):
            for valeur in objet:
                parcourir(valeur)
        elif isinstance(objet, str) and F.est_un_ruban_compresse(objet):
            noms.add(objet.replace("\\", "/").rsplit("/", 1)[-1])

    parcourir(_lire_json(root / DOUBLONS_CONNUS))
    return noms


def _retirer_l_original(chemin: Path, sha_attendu: str) -> bool:
    """Retire le gzip remplacé, seulement s'il est encore exactement celui de l'index. Vrai s'il est retiré."""
    try:
        if F._sha256_fichier(chemin) != sha_attendu:
            return False
        for essai in range(8):
            try:
                chemin.unlink()
                return True
            except PermissionError:
                if essai == 7:
                    return False
                time.sleep(0.25 * (essai + 1))
    except OSError:
        return False
    return False


def _rel(root: Path, chemin: Path) -> str:
    return chemin.relative_to(root).as_posix()


def convertir_le_coffre(root: str | Path, *, budget_s: float | None, niveau: int = NIVEAU, fils: int = 0,
                        age_min_s: float = AGE_MIN_S, dire: Callable[[str], None] | None = None,
                        travailleurs: int = 1) -> dict[str, Any]:
    """Convertit en zstd les fragments gzip éligibles du coffre, dans la limite de ``budget_s`` secondes
    (``None`` : jusqu'au bout). ``travailleurs`` > 1 : le travail propre à chaque fragment (lecture, compression,
    relecture) est réparti sur autant de fils ; l'index et le retrait des gzip restent dans ce fil-ci, dans l'ordre."""
    from hl_observer.ops import verrou_pid

    root, dire = Path(root), dire or (lambda _texte: None)
    bilan: dict[str, Any] = {"statut": "", "convertis": 0, "octets_avant": 0, "octets_apres": 0, "restants": 0,
                             "ecartes": Counter(), "repris": Counter(), "niveau": niveau, "lecteurs_pas_prets": 0,
                             "travailleurs": max(1, int(travailleurs))}
    pas_prets = lecteurs_pas_prets(root)
    if pas_prets:
        bilan.update(statut="REFUS_LECTEURS", lecteurs_pas_prets=len(pas_prets), exemples=pas_prets[:12])
        return _bilan_lisible(bilan)
    obtenu, explication = verrou_pid.prendre(root / VERROU, quoi="le certificateur (étape zstd)")
    if not obtenu:
        bilan.update(statut="VERROU_PRIS", explication=explication)
        return _bilan_lisible(bilan)
    try:
        _convertir_sous_verrou(root, bilan, budget_s=float("inf") if budget_s is None else float(budget_s),
                               niveau=niveau, fils=fils, age_min_s=age_min_s, dire=dire,
                               travailleurs=bilan["travailleurs"])
    finally:
        verrou_pid.rendre(root / VERROU)
    return _bilan_lisible(bilan)


def _bilan_lisible(bilan: dict[str, Any]) -> dict[str, Any]:
    bilan["ecartes"] = dict(bilan["ecartes"])
    bilan["repris"] = dict(bilan["repris"])
    return bilan


def _preparer(root: Path, entree: dict[str, Any], *, inacheves: set[str], doublons: set[str], age_min_s: float,
              niveau: int, fils: int) -> dict[str, Any]:
    """Le travail propre à UN fragment (vérifications, conversion, relecture identique) ; rien n'est écrit dans
    l'index ici et aucun gzip n'est retiré. Peut tourner dans un fil de travail : il ne touche qu'à SON fragment."""
    source = root / str(entree["shard"])
    destination = source.with_name(F.nom_sans_compression(source.name) + ".zst")
    raison = None
    if str(entree.get("batch_id") or "") in inacheves:
        raison = "passage_inacheve"
    elif source.name in doublons:
        raison = "doublons_connus"
    elif not source.is_file():
        raison = "absent"
    elif time.time() - source.stat().st_mtime < age_min_s:
        raison = "trop_recent"
    elif F._sha256_fichier(source) != entree.get("sha256"):
        raison = "different_de_l_index"
    if raison:
        return {"ecarte": raison}
    if destination.exists():
        sha_contenu, lignes, octets = F._empreinte_du_contenu(source)
        try:
            identique = F.format_de(destination) == "zstd" and F._empreinte_du_contenu(destination) == (sha_contenu, lignes, octets)
        except Exception:  # noqa: BLE001 - un zstd illisible n'est pas adopté, et rien n'est effacé
            identique = False
        if not identique:
            return {"ecarte": "zstd_present_different",
                    "message": f"   [!] {destination.name} existe déjà et diffère de {source.name} : ni adopté ni effacé."}
        conversion = {"sha256_contenu": sha_contenu, "lignes": lignes, "octets_contenu": octets,
                      "sha256_fichier_source": entree.get("sha256"), "octets_zstd": destination.stat().st_size,
                      "sha256_fichier_zstd": F._sha256_fichier(destination), "niveau": None}
        return {"conversion": conversion, "source": source, "destination": destination, "repris": "zstd_deja_ecrit_adopte"}
    try:
        conversion = F.convertir_en_zstd(source, destination, niveau=niveau, fils=fils)
    except (F.ConversionNonIdentique, OSError, ValueError) as exc:
        # Ce fragment seul est écarté ; convertir_en_zstd n'a rien laissé derrière lui, le gzip reste.
        return {"ecarte": "conversion_echouee",
                "message": f"   [!] {source.name} : conversion abandonnée ({type(exc).__name__}: {exc}) ; le gzip reste intact."}
    if conversion["sha256_fichier_source"] != entree.get("sha256"):
        destination.unlink(missing_ok=True)
        return {"ecarte": "different_de_l_index"}
    return {"conversion": conversion, "source": source, "destination": destination}


def _convertir_sous_verrou(root: Path, bilan: dict[str, Any], *, budget_s: float, niveau: int, fils: int,
                           age_min_s: float, dire: Callable[[str], None], travailleurs: int = 1) -> None:
    import functools
    from collections import deque
    from concurrent.futures import ThreadPoolExecutor

    debut = time.monotonic()
    index = _lire_json(root / INDEX)                     # relu SOUS le verrou : la dernière version
    if not isinstance(index, dict) or not isinstance(index.get("shards"), list):
        bilan["statut"] = "INDEX_ILLISIBLE"
        return
    remplaces = index.setdefault("shards_remplaces", [])
    actifs_par_chemin = {e.get("shard"): e for e in index["shards"] if isinstance(e, dict)}
    lot = time.strftime("zstd_%Y%m%dT%H%M%SZ_", time.gmtime()) + uuid.uuid4().hex[:8]

    # Reprise : un gzip déjà remplacé dans l'index mais encore sur le disque (arrêt avant son retrait).
    for trace in remplaces:
        if not isinstance(trace, dict) or trace.get("motif_code") != MOTIF_CODE:
            continue
        original = root / str(trace.get("shard"))
        if not original.is_file():
            continue
        remplacant = actifs_par_chemin.get(trace.get("remplace_par"))
        intact = False
        if remplacant is not None:
            chemin = root / str(remplacant.get("shard"))
            with contextlib.suppress(Exception):
                intact = (chemin.is_file() and F._sha256_fichier(chemin) == remplacant.get("sha256")
                          and F._empreinte_du_contenu(chemin)[0] == trace.get("sha256_contenu"))
        if intact and _retirer_l_original(original, str(trace.get("sha256"))):
            bilan["repris"]["gzip_retire_apres_inscription"] += 1
        elif not intact:
            bilan["repris"]["remplacant_abime_gzip_garde"] += 1
            dire(f"   [!] {original.name} : son remplaçant zstd est absent ou abîmé ; le gzip, seule copie intacte, est gardé.")

    candidats = sorted((e for e in index["shards"] if isinstance(e, dict) and str(e.get("shard", "")).endswith(".jsonl.gz")),
                       key=lambda e: (str(e.get("batch_id") or ""), str(e.get("shard"))))
    preparer = functools.partial(_preparer, root, inacheves=_passages_inacheves(root),
                                 doublons=_noms_des_doublons_connus(root), age_min_s=age_min_s, niveau=niveau, fils=fils)
    en_attente: list[tuple[dict[str, Any], dict[str, Any], Path, dict[str, Any]]] = []
    derniere_inscription = time.monotonic()
    bilan["statut"] = "TERMINE"
    executeur = ThreadPoolExecutor(max_workers=travailleurs) if travailleurs > 1 else None
    en_vol: deque = deque()
    soumis = 0
    try:
        while soumis < len(candidats) or en_vol:
            # garder au plus 2 fragments en vol par fil ; le budget se vérifie AVANT chaque nouveau fragment
            while soumis < len(candidats) and len(en_vol) < (2 * travailleurs if executeur else 1):
                if time.monotonic() - debut >= budget_s:
                    bilan["statut"], bilan["restants"] = "BUDGET_ATTEINT", len(candidats) - soumis
                    soumis = len(candidats)
                    break
                entree = candidats[soumis]
                soumis += 1
                en_vol.append((entree, executeur.submit(preparer, entree) if executeur else preparer(entree)))
            if not en_vol:
                break
            entree, travail = en_vol.popleft()          # résultats pris DANS L'ORDRE des candidats
            resultat = travail.result() if executeur else travail
            if resultat.get("message"):
                dire(resultat["message"])
            if "ecarte" in resultat:
                bilan["ecartes"][resultat["ecarte"]] += 1
                continue
            if resultat.get("repris"):
                bilan["repris"][resultat["repris"]] += 1
            conversion, source, destination = resultat["conversion"], resultat["source"], resultat["destination"]
            nouvelle = dict(entree)
            nouvelle.update({"shard": _rel(root, destination), "sha256": conversion["sha256_fichier_zstd"],
                             "octets": conversion["octets_zstd"],
                             "compression": {"format": "zstd", "niveau": conversion.get("niveau"), "lot": lot,
                                             "converti_le_ms": int(time.time() * 1000), "depuis": entree["shard"],
                                             "sha256_depuis": entree.get("sha256"), "octets_depuis": entree.get("octets"),
                                             "sha256_contenu": conversion["sha256_contenu"], "lignes": conversion["lignes"],
                                             "octets_contenu": conversion["octets_contenu"]}})
            en_attente.append((entree, nouvelle, source, conversion))
            if len(en_attente) >= INSCRIRE_TOUS or time.monotonic() - derniere_inscription >= INSCRIRE_TOUTES_LES_S:
                _inscrire(root, index, en_attente, lot, bilan, dire)
                derniere_inscription = time.monotonic()
    finally:
        if executeur is not None:
            executeur.shutdown(wait=True)              # aucun fil ne reste derrière l'étape
    _inscrire(root, index, en_attente, lot, bilan, dire)


def _inscrire(root: Path, index: dict[str, Any], en_attente: list, lot: str, bilan: dict[str, Any],
              dire: Callable[[str], None]) -> None:
    """Inscrit les remplaçants dans l'index (une écriture), puis journalise et retire les gzip remplacés."""
    if not en_attente:
        return
    maintenant_ms = int(time.time() * 1000)
    positions = {e.get("shard"): i for i, e in enumerate(index["shards"]) if isinstance(e, dict)}
    for ancienne, nouvelle, _source, conversion in en_attente:
        index["shards"][positions[ancienne["shard"]]] = nouvelle
        trace = dict(ancienne)
        trace.update({"remplace_par": nouvelle["shard"], "retire_de_l_index_ms": maintenant_ms, "retire_par_lot": lot,
                      "motif_code": MOTIF_CODE, "sha256_contenu": conversion["sha256_contenu"],
                      "motif": "conversion zstd sans perte : contenu décompressé identique (SHA-256, lignes, octets) ; "
                               "le gzip est retiré après cette inscription"})
        index["shards_remplaces"].append(trace)
    _ecrire_index(root / INDEX, index)
    journal = root / JOURNAL
    journal.parent.mkdir(parents=True, exist_ok=True)
    with journal.open("a", encoding="utf-8") as flux:
        for ancienne, nouvelle, source, conversion in en_attente:
            flux.write(json.dumps({"lot": lot, "a_ms": maintenant_ms, "depuis": ancienne["shard"], "vers": nouvelle["shard"],
                                   "sha256_depuis": ancienne.get("sha256"), "sha256_vers": nouvelle["sha256"],
                                   "sha256_contenu": conversion["sha256_contenu"], "lignes": conversion["lignes"],
                                   "octets_depuis": ancienne.get("octets"), "octets_vers": nouvelle["octets"],
                                   "niveau": conversion.get("niveau")}, ensure_ascii=False) + "\n")
            bilan["convertis"] += 1
            bilan["octets_avant"] += int(ancienne.get("octets") or 0)
            bilan["octets_apres"] += int(nouvelle["octets"] or 0)
            if not _retirer_l_original(source, str(ancienne.get("sha256"))):
                bilan["repris"]["gzip_a_retirer_au_prochain_passage"] += 1
    dire(f"   {bilan['convertis']:,} fragment(s) convertis ; {(bilan['octets_avant'] - bilan['octets_apres']) / 1e9:.2f} Go "
         "gagnés jusqu'ici".replace(",", " "))
    en_attente.clear()


__all__ = ["AGE_MIN_S", "DOUBLONS_CONNUS", "EXEMPTION", "INDEX", "JOURNAL", "MANIFESTES", "MOTIF_CODE", "NIVEAU", "VERROU",
           "convertir_le_coffre", "lecteurs_pas_prets"]
