r"""NOS DONNÉES -> RELEASES GITHUB (15/12/2026) : le coffre LOCAL et nos ticks natifs, qui n'existent nulle part
ailleurs, partent en paquets vérifiés dans les releases du dépôt, pour que le labo les reprenne à la demande.

    tools\python\python.exe tools\donnees_vers_releases.py                    (plan : ne touche à rien)
    tools\python\python.exe tools\donnees_vers_releases.py --faire            (emballe, envoie, vérifie, indexe)
    tools\python\python.exe tools\donnees_vers_releases.py --faire --seulement coffre

Florent, 15/12/2026 : « Il faut réussir à tout télécharger, même les tics […] sans les garder définitivement pour la
place du disque » ; à « J'envoie nos ticks et notre coffre dans les releases publiques du dépôt GitHub, avant de les
retirer du disque une fois vérifiés ? », il a répondu « 2 » (oui à cet envoi).

* Paquet = un tar NON compressé (les fichiers le sont déjà) de fichiers triés, métadonnées fixes : les mêmes fichiers
  donnent les mêmes octets, donc la même empreinte.
  - coffre : release ``coffre-local-<famille>``, pièce ``<famille>__<jour>__p<k>.tar`` (jour UTC de ``ts_min_ms``) ;
  - ticks : release ``ticks-locaux-<place>``, pièce ``<canal>__<jour>__p<k>.tar`` (jour lu dans ``ticks.<min>-…``).
  Une partie ne dépasse pas ``LIMITE_OCTETS`` (GitHub refuse plus de 2 Gio par pièce).
* Après l'envoi, l'empreinte que GitHub publie pour la pièce doit être celle du paquet ; sinon rien n'entre à l'index.
* L'index ``runtime/donnees_en_ligne/EN_LIGNE.ndjson`` dit, pour chaque fichier, sa pièce et son sha256.
* CET OUTIL NE RETIRE RIEN du disque. Le retrait est une étape à part, après une relecture d'essai.
* Jamais un nom qui ressemble à un secret (``env``, ``token``, ``api_key``…).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import functools
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tarfile
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "tools") not in sys.path:
    sys.path.insert(0, str(RACINE / "tools"))

LIMITE_OCTETS = 1_500_000_000
LIMITE_MORCEAU = 1_900_000_000                     # GitHub refuse une pièce de plus de 2 Gio
INDEX = Path("runtime") / "donnees_en_ligne" / "EN_LIGNE.ndjson"
VERIFICATIONS = Path("runtime") / "donnees_en_ligne" / "VERIFICATIONS.ndjson"
RETIRES = Path("runtime") / "donnees_en_ligne" / "RETIRES.ndjson"
#: familles du coffre que le labo relit (corpus, rejeu) : elles restent sur le disque par défaut (≈ 8 Go)
FAMILLES_GARDEES = ("fills_forward", "position", "book_l2", "liquidation")
PART_ECHANTILLON_MIN = 0.01                     # au moins 1 % des pièces retéléchargées et relues
INDEX_TAG = "donnees-en-ligne-index"             # l'index lui-même, pour ne pas dépendre du PC
COFFRE_INDEX = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"
TICKS = Path("runtime") / "data" / "market_ticks"
SECRET = re.compile(r"(^|[._-])(env|secret|token|credential|private|mnemonic|seed|api[_-]?key|password)([._-]|$)",
                    re.IGNORECASE)
JOUR_DES_TICKS = re.compile(r"^ticks\.(\d{12,14})-")
REFUS_DE_RYTHME = re.compile(r"rate limit|abuse detection|retry-after", re.IGNORECASE)
PIECES_PAR_RELEASE_MAX = 1000                     # limite de GitHub
NOTES = ("Copie de NOS données (collecte locale, introuvables ailleurs) pour que le labo les reprenne à la demande sans "
         "les garder sur le PC. Pièce = tar non compressé et reproductible ; empreinte vérifiée après l'envoi ; index "
         "runtime/donnees_en_ligne/EN_LIGNE.ndjson. PAPER / lecture seule.")


class PieceRefusee(RuntimeError):
    """Une pièce ou un fichier repris de GitHub ne correspond pas à son empreinte inscrite."""


def _sha256_fichier(chemin: Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


@dataclass
class Paquet:
    tag: str
    nom: str
    fichiers: list[str] = field(default_factory=list)
    octets: int = 0


def _jour(ms: float) -> str:
    return dt.datetime.fromtimestamp(float(ms) / 1000.0, dt.timezone.utc).strftime("%Y-%m-%d")


def _couper(tag: str, prefixe: str, fichiers: list[tuple[str, int]], limite: int) -> list[Paquet]:
    paquets: list[Paquet] = []
    courant = Paquet(tag, f"{prefixe}__p1.tar")
    for rel, taille in sorted(fichiers):
        if courant.fichiers and courant.octets + taille > limite:
            paquets.append(courant)
            courant = Paquet(tag, f"{prefixe}__p{len(paquets) + 1}.tar")
        courant.fichiers.append(rel)
        courant.octets += taille
    if courant.fichiers:
        paquets.append(courant)
    return paquets


def paquets_du_coffre(root: Path, *, limite_octets: int = LIMITE_OCTETS) -> list[Paquet]:
    """Les shards du coffre LOCAL présents sur le disque, par (famille, jour UTC de leur début)."""
    root = Path(root)
    index = json.loads((root / COFFRE_INDEX).read_text(encoding="utf-8"))
    groupes: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    for s in index.get("shards", []):
        rel = str(s["shard"]).replace("\\", "/")
        chemin = root / rel
        if SECRET.search(Path(rel).name) or not chemin.is_file():
            continue
        jour = _jour(s["ts_min_ms"]) if s.get("ts_min_ms") else ((s.get("jours") or ["sans-date"])[0])
        groupes[(str(s["famille"]), jour)].append((rel, chemin.stat().st_size))
    return [p for (fam, jour), fs in sorted(groupes.items())
            for p in _couper(f"coffre-local-{fam}", f"{fam}__{jour}", fs, limite_octets)]


def paquets_des_ticks(root: Path, *, limite_octets: int = LIMITE_OCTETS) -> list[Paquet]:
    """Les fichiers de ``market_ticks``, par (place, canal, jour UTC lu dans le nom ``ticks.<min>-…``)."""
    root = Path(root)
    base = root / TICKS
    groupes: dict[tuple[str, str, str], list[tuple[str, int]]] = defaultdict(list)
    if not base.is_dir():
        return []
    for dossier, _sous, noms in os.walk(base):
        rel_dossier = Path(dossier).relative_to(root).as_posix()
        morceaux = Path(dossier).relative_to(base).parts
        if len(morceaux) < 2:
            continue
        place, canal = morceaux[0], morceaux[1]
        for nom in noms:
            if SECRET.search(nom):
                continue
            m = JOUR_DES_TICKS.match(nom)
            jour = _jour(int(m.group(1))) if m else "sans-date"
            groupes[(place, canal, jour)].append((f"{rel_dossier}/{nom}", os.path.getsize(os.path.join(dossier, nom))))
    return [p for (place, canal, jour), fs in sorted(groupes.items())
            for p in _couper(f"ticks-locaux-{place}", f"{canal}__{jour}", fs, limite_octets)]


def emballer(root: Path, paquet: Paquet, sortie: Path) -> dict[str, Any]:
    """Écrit le tar reproductible du paquet ; rend son sha256 et l'empreinte de chaque fichier."""
    root, sortie = Path(root), Path(sortie)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    fichiers: list[dict[str, Any]] = []
    with tarfile.open(sortie, "w", format=tarfile.PAX_FORMAT) as tar:
        for rel in paquet.fichiers:
            chemin = root / rel
            st = chemin.stat()
            info = tarfile.TarInfo(rel)
            info.size, info.mtime, info.mode = st.st_size, int(st.st_mtime), 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            h = hashlib.sha256()
            with open(chemin, "rb") as f:
                for bloc in iter(lambda: f.read(1 << 20), b""):
                    h.update(bloc)
            with open(chemin, "rb") as f:
                tar.addfile(info, f)
            fichiers.append({"chemin": rel, "octets": st.st_size, "sha256": h.hexdigest()})
    return {"sha256": _sha256_fichier(sortie), "taille": sortie.stat().st_size, "fichiers": fichiers}


def _lignes_index(root: Path) -> list[dict[str, Any]]:
    try:
        texte = (Path(root) / INDEX).read_text(encoding="utf-8")
    except OSError:
        return []
    return [json.loads(x) for x in texte.splitlines() if x.strip()]


def lire_index(root: Path) -> dict[str, dict[str, Any]]:
    """Chemin d'un fichier -> sa pièce en ligne (la dernière inscrite gagne)."""
    sortie: dict[str, dict[str, Any]] = {}
    for ligne in _lignes_index(root):
        for f in ligne["fichiers"]:
            sortie[f["chemin"]] = {"tag": ligne["tag"], "piece": ligne["piece"], "sha256": f["sha256"],
                                   "octets": f["octets"], "sha256_piece": ligne["sha256_piece"],
                                   "morceaux": _morceaux(ligne)}
    return sortie


def _morceaux(ligne: dict[str, Any]) -> list[dict[str, Any]]:
    """Les pièces GitHub d'un paquet : une seule, ou des morceaux « .001 », « .002 »… quand il dépasse la limite."""
    return ligne.get("morceaux") or [{"nom": ligne["piece"], "sha256": ligne["sha256_piece"], "taille": ligne["taille_piece"]}]


def _couper_en_morceaux(sortie: Path, limite: int) -> list[dict[str, Any]]:
    """Coupe le tar en morceaux de ``limite`` octets au plus (sans rien changer aux octets) ; le tar est retiré."""
    morceaux: list[dict[str, Any]] = []
    with open(sortie, "rb") as f:
        while True:
            nom = f"{sortie.name}.{len(morceaux) + 1:03d}"
            chemin = sortie.with_name(nom)
            h, taille = hashlib.sha256(), 0
            with open(chemin, "wb") as m:
                while taille < limite:
                    bloc = f.read(min(1 << 20, limite - taille))
                    if not bloc:
                        break
                    h.update(bloc)
                    m.write(bloc)
                    taille += len(bloc)
            if not taille:
                chemin.unlink()
                break
            morceaux.append({"nom": nom, "sha256": h.hexdigest(), "taille": taille})
    sortie.unlink()
    return morceaux


def mettre_en_ligne(gh: Any, root: Path, paquets: list[Paquet], dossier_tmp: Path, *, faire: bool = True,
                    dire: Any = None, limite_morceau: int = LIMITE_MORCEAU, pause_s: float = 0.0,
                    dormir: Any = time.sleep, horloge: Any = time.monotonic) -> dict[str, Any]:
    """Emballe, envoie et vérifie chaque paquet qui n'est pas déjà en ligne à l'identique ; n'efface rien du disque.
    Un paquet plus gros que ``limite_morceau`` part en morceaux, chacun vérifié. Deux débuts d'envoi sont séparés
    d'au moins ``pause_s`` (GitHub refuse au-delà d'environ 500 créations par heure)."""
    root, dossier_tmp = Path(root), Path(dossier_tmp)
    dossier_tmp.mkdir(parents=True, exist_ok=True)
    deja_inscrits = {(x["tag"], x["piece"]): x for x in _lignes_index(root)}
    bilan: dict[str, Any] = {"paquets": len(paquets), "deja": 0, "a_envoyer": 0, "envoyes": 0, "octets": 0,
                             "problemes": [], "arrete": None}
    par_tag: dict[str, int] = defaultdict(int)
    for p in paquets:
        par_tag[p.tag] += 1 + p.octets // max(1, limite_morceau)
    trop = {tag: n for tag, n in par_tag.items() if n > PIECES_PAR_RELEASE_MAX}
    if trop:
        bilan["arrete"] = f"plus de {PIECES_PAR_RELEASE_MAX} pièces dans une release : {trop}"
        return bilan
    distants: dict[str, dict[str, dict] | None] = {}
    dernier_envoi: float | None = None
    for i, p in enumerate(paquets, 1):
        if bilan["arrete"]:
            break
        if p.tag not in distants:
            distants[p.tag] = gh.pieces(p.tag)
        inscrit, en_ligne = deja_inscrits.get((p.tag, p.nom)), distants[p.tag] or {}
        if (inscrit and [f["chemin"] for f in inscrit["fichiers"]] == p.fichiers
                and all((en_ligne.get(m["nom"]) or {}).get("digest") == "sha256:" + m["sha256"] for m in _morceaux(inscrit))):
            bilan["deja"] += 1
            continue
        bilan["a_envoyer"] += 1
        if not faire:
            continue
        sortie = dossier_tmp / p.nom
        morceaux: list[dict[str, Any]] = []
        try:
            emballe = emballer(root, p, sortie)
            if emballe["taille"] > limite_morceau:
                morceaux = _couper_en_morceaux(sortie, limite_morceau)
            else:
                morceaux = [{"nom": p.nom, "sha256": emballe["sha256"], "taille": emballe["taille"]}]
            if distants[p.tag] is None:
                gh.creer_release(p.tag, p.tag, NOTES)
                distants[p.tag] = {}
            for m in morceaux:
                if pause_s and dernier_envoi is not None:
                    attente = pause_s - (horloge() - dernier_envoi)
                    if attente > 0:
                        dormir(attente)
                dernier_envoi = horloge()
                gh.envoyer(p.tag, dossier_tmp / m["nom"])
            distants[p.tag] = gh.pieces(p.tag)
            en_ligne = distants[p.tag] or {}
            faux = [m["nom"] for m in morceaux if (en_ligne.get(m["nom"]) or {}).get("digest") != "sha256:" + m["sha256"]]
            if faux:
                bilan["problemes"].append({"piece": f"{p.tag}/{p.nom}", "raison": "EMPREINTE_DIFFERENTE_SUR_GITHUB",
                                           "morceaux": faux})
                continue
            ligne = {"tag": p.tag, "piece": p.nom, "sha256_piece": emballe["sha256"], "taille_piece": emballe["taille"],
                     "fichiers": emballe["fichiers"], "envoye_a": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
            if len(morceaux) > 1:
                ligne["morceaux"] = morceaux
            (root / INDEX).parent.mkdir(parents=True, exist_ok=True)
            with open(root / INDEX, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
            bilan["envoyes"] += 1
            bilan["octets"] += emballe["taille"]
            if dire:
                dire(f"[{i}/{len(paquets)}] {p.tag}/{p.nom} : {emballe['taille'] / 1e6:.0f} Mo en ligne"
                     f"{f' ({len(morceaux)} morceaux)' if len(morceaux) > 1 else ''}, empreinte vérifiée")
        except Exception as exc:  # noqa: BLE001 — un paquet en panne ne bloque pas les autres
            bilan["problemes"].append({"piece": f"{p.tag}/{p.nom}", "raison": f"ERREUR: {exc}"[:300]})
            if REFUS_DE_RYTHME.search(str(exc)):
                bilan["arrete"] = f"GitHub refuse pour le rythme : {exc}"[:300]
        finally:
            for chemin in [sortie] + [dossier_tmp / m["nom"] for m in morceaux]:
                chemin.unlink(missing_ok=True)
    return bilan


def publier_index(gh: Any, root: Path) -> bool:
    """Publie l'index dans la release ``INDEX_TAG`` ; vrai seulement si GitHub le restitue à l'identique."""
    chemin = Path(root) / INDEX
    if gh.pieces(INDEX_TAG) is None:
        gh.creer_release(INDEX_TAG, INDEX_TAG, "Index de runtime/donnees_en_ligne : quel fichier est dans quelle pièce, "
                         "avec son sha256. PAPER / lecture seule.")
    gh.envoyer(INDEX_TAG, chemin)
    return ((gh.pieces(INDEX_TAG) or {}).get(chemin.name) or {}).get("digest") == "sha256:" + _sha256_fichier(chemin)


def _telecharger_tar(gh: Any, tag: str, piece: str, morceaux: list[dict[str, Any]], sha_piece: str,
                     chemin: Path) -> None:
    """Retélécharge une pièce (ses morceaux recollés) dans ``chemin`` ; lève ``PieceRefusee`` si un morceau ou le tout
    diffère de l'empreinte inscrite."""
    with open(chemin, "wb") as tar_entier:
        for m in morceaux:
            morceau = chemin.parent / m["nom"]
            try:
                gh.telecharger_piece(tag, m["nom"], morceau)
                if _sha256_fichier(morceau) != m["sha256"]:
                    raise PieceRefusee(f"{tag}/{m['nom']} : empreinte différente de celle inscrite")
                with open(morceau, "rb") as f:
                    shutil.copyfileobj(f, tar_entier, 1 << 20)
            finally:
                morceau.unlink(missing_ok=True)
    if _sha256_fichier(chemin) != sha_piece:
        raise PieceRefusee(f"{tag}/{piece} : empreinte différente de celle inscrite")


def restaurer(gh: Any, root: Path, chemins: list[str], dossier_tmp: Path) -> list[str]:
    """Remet sur le disque, depuis GitHub, chaque fichier demandé qui n'y est plus : la pièce doit avoir l'empreinte
    inscrite à l'index, chaque fichier aussi, sinon RIEN n'est rendu (``PieceRefusee``). Un fichier inconnu de l'index
    lève ``KeyError``. Rend la liste des fichiers remis."""
    root, dossier_tmp = Path(root), Path(dossier_tmp)
    index = lire_index(root)
    par_piece: dict[tuple[str, str, str], list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for rel in chemins:
        rel = str(rel).replace("\\", "/")
        entree = index[rel]
        if not (root / rel).is_file():
            par_piece[(entree["tag"], entree["piece"], entree["sha256_piece"])].append((rel, entree))
    rendus: list[str] = []
    dossier_tmp.mkdir(parents=True, exist_ok=True)
    for (tag, piece, sha_piece), liste in sorted(par_piece.items()):
        chemin = dossier_tmp / f"{piece}.entier"           # le tar recollé, à côté de ses morceaux
        try:
            _telecharger_tar(gh, tag, piece, liste[0][1]["morceaux"], sha_piece, chemin)
            voulus = dict(liste)
            with tarfile.open(chemin) as tar:
                for membre in tar:                             # une seule lecture ; nom exact, jamais en vrac
                    entree = voulus.pop(membre.name, None)
                    if entree is None:
                        continue
                    rel = membre.name
                    source = tar.extractfile(membre) if membre.isfile() else None
                    if source is None:
                        raise PieceRefusee(f"{tag}/{piece} : {rel} n'est pas un fichier")
                    cible = root / rel
                    cible.parent.mkdir(parents=True, exist_ok=True)
                    partiel = cible.with_name(cible.name + ".partiel")
                    h = hashlib.sha256()
                    with source, open(partiel, "wb") as sortie:
                        for bloc in iter(functools.partial(source.read, 1 << 20), b""):
                            h.update(bloc)
                            sortie.write(bloc)
                    if h.hexdigest() != entree["sha256"]:
                        partiel.unlink()
                        raise PieceRefusee(f"{tag}/{piece} : {rel} différent de son empreinte inscrite")
                    os.utime(partiel, (membre.mtime, membre.mtime))
                    os.replace(partiel, cible)
                    rendus.append(rel)
            if voulus:
                raise PieceRefusee(f"{tag}/{piece} : {len(voulus)} fichier(s) introuvable(s) dans la pièce")
        finally:
            chemin.unlink(missing_ok=True)
    return rendus


def cle_de_piece(tag: str, piece: str) -> tuple[str, str, str]:
    """(source, groupe, jour) d'une pièce : (« coffre », famille, jour) ou (« ticks », « place/canal », jour)."""
    morceaux = piece.split("__")
    jour = morceaux[1] if len(morceaux) > 2 else ""
    if tag.startswith("coffre-local-"):
        return ("coffre", tag[len("coffre-local-"):], jour)
    if tag.startswith("ticks-locaux-"):
        return ("ticks", f"{tag[len('ticks-locaux-'):]}/{morceaux[0]}", jour)
    return ("autre", tag, jour)


def _ajouter_ligne(root: Path, rel: Path, ligne: dict[str, Any]) -> None:
    cible = Path(root) / rel
    cible.parent.mkdir(parents=True, exist_ok=True)
    with open(cible, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _pieces_de_l_index(root: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """(tag, pièce) -> ses fichiers (chacun rangé dans SA dernière pièce inscrite), empreinte et morceaux."""
    pieces: dict[tuple[str, str], dict[str, Any]] = {}
    for rel, e in lire_index(root).items():
        p = pieces.setdefault((e["tag"], e["piece"]), {"sha256_piece": e["sha256_piece"], "morceaux": e["morceaux"],
                                                        "fichiers": []})
        p["fichiers"].append({"chemin": rel, "sha256": e["sha256"], "octets": e["octets"]})
    return pieces


def verifier_echantillon(gh: Any, root: Path, dossier_tmp: Path, *, part: float = PART_ECHANTILLON_MIN,
                         graine: int | None = None) -> dict[str, Any]:
    """Retélécharge ENTIÈRES des pièces tirées au hasard (au moins ``part`` d'entre elles, et une pièce en morceaux
    s'il y en a), relit chaque fichier contre son empreinte, et note le résultat dans ``VERIFICATIONS``."""
    import math
    import random

    root, dossier_tmp = Path(root), Path(dossier_tmp)
    dossier_tmp.mkdir(parents=True, exist_ok=True)
    pieces = _pieces_de_l_index(root)
    cles = sorted(pieces)
    n = min(len(cles), max(1, math.ceil(part * len(cles)))) if cles else 0
    tirage = random.Random(graine)
    choix = tirage.sample(cles, n)
    en_morceaux = [k for k in cles if len(pieces[k]["morceaux"]) > 1 and k not in choix]
    if en_morceaux and not any(len(pieces[k]["morceaux"]) > 1 for k in choix):
        choix.append(tirage.choice(en_morceaux))
    ecarts: list[dict[str, str]] = []
    for tag, piece in choix:
        p = pieces[(tag, piece)]
        chemin = dossier_tmp / f"{piece}.verif"
        try:
            _telecharger_tar(gh, tag, piece, p["morceaux"], p["sha256_piece"], chemin)
            attendus = {f["chemin"]: f for f in p["fichiers"]}
            with tarfile.open(chemin) as tar:
                for membre in tar:
                    f = attendus.pop(membre.name, None)
                    if f is None:
                        continue
                    source = tar.extractfile(membre) if membre.isfile() else None
                    if source is None:
                        raise PieceRefusee(f"{f['chemin']} n'est pas un fichier")
                    h = hashlib.sha256()
                    with source:
                        for bloc in iter(functools.partial(source.read, 1 << 20), b""):
                            h.update(bloc)
                    if h.hexdigest() != f["sha256"]:
                        raise PieceRefusee(f"{f['chemin']} différent de son empreinte inscrite")
            if attendus:
                raise PieceRefusee(f"{len(attendus)} fichier(s) introuvable(s) dans la pièce")
        except Exception as exc:  # noqa: BLE001 — l'écart est noté, il bloque tout retrait
            ecarts.append({"piece": f"{tag}/{piece}", "raison": str(exc)[:300]})
        finally:
            chemin.unlink(missing_ok=True)
    ligne = {"le": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "graine": graine, "part": part,
             "total_pieces": len(cles), "pieces": [f"{t}/{p}" for t, p in choix], "ecarts": ecarts}
    _ajouter_ligne(root, VERIFICATIONS, ligne)
    return {"verifiees": len(choix), "ecarts": ecarts, "total_pieces": len(cles)}


def derniere_verification(root: Path) -> dict[str, Any] | None:
    try:
        lignes = (Path(root) / VERIFICATIONS).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    lignes = [x for x in lignes if x.strip()]
    return json.loads(lignes[-1]) if lignes else None


def retirer(gh: Any, root: Path, *, faire: bool, garder: Any) -> dict[str, Any]:
    """Retire du disque les fichiers en ligne À L'IDENTIQUE dont ``garder(source, groupe, jour)`` est faux.
    Conditions, toutes revérifiées au moment même : un échantillon retéléchargé sans écart (``verifier_echantillon``,
    au moins 1 % des pièces) ; la pièce a encore sur GitHub l'empreinte inscrite ; le fichier est relu identique à son
    empreinte et n'a pas d'autre lien. La preuve (``RETIRES``) est écrite AVANT chaque retrait."""
    import math

    root = Path(root)
    bilan: dict[str, Any] = {"plan": [], "retires": 0, "octets": 0, "gardes": [], "arrete": None}
    pieces = _pieces_de_l_index(root)
    v = derniere_verification(root)
    minimum = max(1, math.ceil(PART_ECHANTILLON_MIN * len(pieces)))
    if not v or v.get("ecarts") or len(v.get("pieces") or []) < minimum:
        bilan["arrete"] = (f"pas d'échantillon retéléchargé sans écart sur au moins {minimum} pièce(s) : "
                           "rien ne part (lancer --verifier-echantillon)")
        return bilan
    distants: dict[str, dict[str, dict]] = {}
    for (tag, piece), p in sorted(pieces.items()):
        if garder(*cle_de_piece(tag, piece)):
            continue
        presents = [f for f in p["fichiers"] if (root / f["chemin"]).is_file()]
        if not presents:
            continue
        if tag not in distants:
            distants[tag] = gh.pieces(tag) or {}
        if not all((distants[tag].get(m["nom"]) or {}).get("digest") == "sha256:" + m["sha256"] for m in p["morceaux"]):
            bilan["gardes"] += [{"chemin": f["chemin"], "motif": "pièce absente ou différente sur GitHub"} for f in presents]
            continue
        for f in presents:
            chemin = root / f["chemin"]
            st = chemin.stat()
            if st.st_nlink > 1:
                bilan["gardes"].append({"chemin": f["chemin"], "motif": "lié ailleurs : le retirer ne libérerait rien"})
                continue
            if st.st_size != f["octets"] or _sha256_fichier(chemin) != f["sha256"]:
                bilan["gardes"].append({"chemin": f["chemin"], "motif": "différent de ce qui est en ligne"})
                continue
            bilan["plan"].append({"chemin": f["chemin"], "octets": st.st_size, "tag": tag, "piece": piece})
            if not faire:
                continue
            _ajouter_ligne(root, RETIRES, {"chemin": f["chemin"], "sha256": f["sha256"], "octets": f["octets"],
                                           "tag": tag, "piece": piece,
                                           "retire_le": dt.datetime.now().astimezone().isoformat(timespec="seconds")})
            with contextlib.suppress(OSError):          # un fichier en lecture seule part aussi
                os.chmod(chemin, stat.S_IWRITE | stat.S_IREAD)
            chemin.unlink()
            bilan["retires"] += 1
            bilan["octets"] += st.st_size
    return bilan


def ramener(gh: Any, root: Path, cles: list[tuple[str, str, str]], dossier_tmp: Path) -> list[str]:
    """Pour le labo : remet sur le disque tous les fichiers des (source, groupe, jour) demandés qui n'y sont plus."""
    voulues = set(map(tuple, cles))
    index = lire_index(root)
    chemins = [rel for rel, e in index.items() if cle_de_piece(e["tag"], e["piece"]) in voulues]
    return restaurer(gh, root, chemins, dossier_tmp)


def main(argv: list[str] | None = None) -> int:
    import collectes_cloud_vers_releases as CC

    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--faire", action="store_true")
    p.add_argument("--seulement", choices=("coffre", "ticks"))
    p.add_argument("--familles", help="familles du coffre, séparées par des virgules (défaut : toutes)")
    p.add_argument("--pause", type=float, default=30.0, help="secondes au moins entre deux débuts d'envoi")
    p.add_argument("--verifier-echantillon", action="store_true", help="retélécharger et relire 1 %% des pièces")
    p.add_argument("--part", type=float, default=PART_ECHANTILLON_MIN)
    p.add_argument("--retirer", action="store_true", help="retirer du disque ce qui est en ligne (plan sans --faire)")
    p.add_argument("--garder-familles", default=",".join(FAMILLES_GARDEES))
    p.add_argument("--ramener", nargs="+", metavar="SOURCE:GROUPE:JOUR",
                   help="ex. coffre:bbo:2026-11-18 ou ticks:okx_public_ws/bbo:2026-11-18")
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--tmp", default=str(RACINE / "runtime" / "donnees_en_ligne" / "tmp"))
    a = p.parse_args(argv)
    root = Path(a.racine)
    if a.verifier_echantillon:
        v = verifier_echantillon(CC.GitHubParGh(), root, Path(a.tmp), part=a.part)
        print(f"Échantillon : {v['verifiees']} pièces sur {v['total_pieces']} retéléchargées entières et relues ; "
              f"écarts : {len(v['ecarts'])}", flush=True)
        for e in v["ecarts"]:
            print(f"  ÉCART : {e['piece']} : {e['raison']}", flush=True)
        return 1 if v["ecarts"] else 0
    if a.ramener:
        cles = [tuple(x.split(":", 2)) for x in a.ramener]
        rendus = ramener(CC.GitHubParGh(), root, cles, Path(a.tmp))
        print(f"{len(rendus)} fichiers remis sur le disque, chacun identique à son empreinte.", flush=True)
        return 0
    if a.retirer:
        gardees = {x for x in a.garder_familles.split(",") if x}
        b = retirer(CC.GitHubParGh(), root, faire=a.faire,
                    garder=lambda source, groupe, jour: source == "coffre" and groupe in gardees)
        if b["arrete"]:
            print(f"RIEN NE PART : {b['arrete']}", flush=True)
            return 1
        total = sum(x["octets"] for x in b["plan"])
        print(f"{len(b['plan'])} fichiers en ligne à l'identique ({total / 1e9:.1f} Go) "
              f"{'retirés du disque, preuve dans ' + str(RETIRES) if a.faire else 'pourraient quitter le disque (PLAN SEUL)'} ; "
              f"gardés : {len(b['gardes'])}", flush=True)
        for g in b["gardes"][:20]:
            print(f"  GARDÉ : {g['chemin']} : {g['motif']}", flush=True)
        return 0
    familles = set(a.familles.split(",")) if a.familles else None
    paquets = ([] if a.seulement == "ticks" else [x for x in paquets_du_coffre(root)
                                                  if familles is None or x.tag[len("coffre-local-"):] in familles]) + \
              ([] if a.seulement == "coffre" else paquets_des_ticks(root))
    print(f"{len(paquets)} paquets, {sum(x.octets for x in paquets) / 1e9:.1f} Go", flush=True)
    bilan = mettre_en_ligne(CC.GitHubParGh(), root, paquets, Path(a.tmp), faire=a.faire,
                            dire=lambda s: print(s, flush=True), pause_s=a.pause)
    if a.faire and bilan["envoyes"]:
        bilan["index_publie"] = publier_index(CC.GitHubParGh(), root)
    print(json.dumps(bilan, ensure_ascii=False, indent=1)[:4000], flush=True)
    return 1 if bilan["problemes"] or bilan["arrete"] or bilan.get("index_publie") is False else 0


if __name__ == "__main__":
    sys.exit(main())
