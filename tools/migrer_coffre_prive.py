r"""NOS ANCIENNES PIÈCES DU COFFRE : DÉPÔT PUBLIC -> DÉPÔT PRIVÉ (18/12/2026).

    tools\python\python.exe tools\migrer_coffre_prive.py                  (plan : ce qui reste, ne touche à rien)
    tools\python\python.exe tools\migrer_coffre_prive.py --faire          (copie, vérifie, écrit un reçu par pièce)
    tools\python\python.exe tools\migrer_coffre_prive.py --faire --relire (puis relit 1 % des pièces depuis le privé)

Florent, 18/12/2026 : « Oui » à « je copie aussi au dépôt privé les 30 anciennes releases ``coffre-local`` du dépôt
public, en vérifiant chaque empreinte, sans rien supprimer du public ». Le but, redit le même jour : « remplir le dépôt
privé GitHub avec chaque seconde chaque tick chaque bougie chaque donnée ».

* Chaque pièce que l'index du coffre (``runtime/donnees_en_ligne/EN_LIGNE.ndjson``) dit au dépôt PUBLIC est recopiée au
  dépôt PRIVÉ, sous le MÊME nom, dans « <release>.prive » (« .prive.suiteN » pour une suite) : là où l'envoi du labo
  met désormais les nouvelles, au nom que ``CEL.depot_du_tag`` lit au privé.
* Trois vérifications avant le reçu : l'empreinte publique est celle de l'index ; les octets téléchargés sont ceux de
  l'index ; l'empreinte que GitHub publie au privé est celle de l'index. Un nom déjà pris au privé par un autre contenu
  n'est jamais écrasé ; une pièce déjà reçue à l'identique est inscrite sans renvoi.
* Le dépôt privé est vérifié avant tout téléchargement (privé, à Florent, sans fork ni autre accès) ; sinon rien ne part.
* Reçus : ``runtime/donnees_en_ligne/MIGRATION_COFFRE_PRIVE.ndjson`` (une ligne par pièce copiée) ; une relance
  reprend là où elle s'est arrêtée. Relectures : ``MIGRATION_COFFRE_PRIVE_RELECTURES.ndjson``.
* RIEN n'est supprimé du dépôt public, rien n'est retiré du disque, l'index n'est PAS modifié : le labo relit ces
  pièces au public comme avant. Basculer l'index vers le privé, puis supprimer au public, sont des étapes à part,
  qui demandent le « oui » de Florent.
* Une seule copie à la fois (verrou ``MIGRATION_COFFRE_PRIVE.lock``) ; deux envois séparés d'au moins ``--pause``
  secondes ; arrêt net au premier refus de rythme de GitHub ; arrêt si le disque n'a plus la place d'une pièce.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import random
import shutil
import sys
import time
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import donnees_vers_releases as DV  # noqa: E402

CEL = DV.CEL
PREFIXE = "coffre-local-"
RECUS = Path("runtime") / "donnees_en_ligne" / "MIGRATION_COFFRE_PRIVE.ndjson"
RELECTURES = Path("runtime") / "donnees_en_ligne" / "MIGRATION_COFFRE_PRIVE_RELECTURES.ndjson"
VERROU = Path("runtime") / "donnees_en_ligne" / "MIGRATION_COFFRE_PRIVE.lock"
DOSSIER_TMP = Path("runtime") / "donnees_en_ligne" / "tmp_migration_coffre"
PAUSE_S = 12.0                                   # même rythme que l'envoi du labo (labo_envoi_github.PAUSE_S)
MARGE_DISQUE = 20_000_000_000                    # place gardée libre en plus de la pièce téléchargée
CODE_DEJA_EN_COURS = 4


def tag_prive_de(tag: str) -> str:
    """« coffre-local-x » -> « coffre-local-x.prive » ; « coffre-local-x.suiteN » -> « coffre-local-x.prive.suiteN »."""
    if CEL.depot_du_tag(tag) != CEL.DEPOT:
        raise ValueError(f"{tag} : pas une release du dépôt public")
    base = DV.tag_de_base(tag)
    if not base.startswith(PREFIXE):
        raise ValueError(f"{tag} : pas une release du coffre")
    m = DV.SUITE_DE_RELEASE.match(tag)
    return DV.tag_de_rang(base, int(m.group("n")) if m else 1, prive=True)


def plan(root: Path, index: Path = DV.INDEX) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Les pièces GitHub (morceaux compris) que l'index dit au dépôt public, et les problèmes de l'index."""
    vues: dict[tuple[str, str], dict[str, Any]] = {}
    problemes: list[dict[str, Any]] = []
    for ligne in DV._lignes_index_en_flux(Path(root), index):
        tag = str(ligne["tag"])
        if CEL.depot_du_tag(tag) != CEL.DEPOT:
            continue                                   # déjà au dépôt privé
        try:
            dst = tag_prive_de(tag)
        except ValueError as exc:
            problemes.append({"piece": f"{tag}/{ligne.get('piece')}", "raison": "RELEASE_INATTENDUE", "detail": str(exc)})
            continue
        for m in CEL.morceaux_de(ligne):
            x = {"tag_source": tag, "tag_prive": dst, "nom": str(m["nom"]), "sha256": str(m["sha256"]),
                 "taille": int(m["taille"])}
            deja = vues.get((tag, x["nom"]))
            if deja is None:
                vues[(tag, x["nom"])] = x
            elif (deja["sha256"], deja["taille"]) != (x["sha256"], x["taille"]) and not deja.get("contradictoire"):
                deja["contradictoire"] = True
                problemes.append({"piece": f"{tag}/{x['nom']}", "raison": "INDEX_CONTRADICTOIRE"})
    return [x for x in vues.values() if not x.get("contradictoire")], problemes


def recus(root: Path) -> dict[tuple[str, str], dict[str, Any]]:
    chemin = Path(root) / RECUS
    if not chemin.exists():
        return {}
    faits = {}
    with open(chemin, encoding="utf-8") as f:
        for brut in f:
            if brut.strip():
                r = json.loads(brut)
                faits[(r["tag_source"], r["nom"])] = r
    return faits


def _ajouter(root: Path, rel: Path, ligne: dict[str, Any]) -> None:
    chemin = Path(root) / rel
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with open(chemin, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _lu(chemin: Path) -> tuple[int, str]:
    h, n = hashlib.sha256(), 0
    with open(chemin, "rb") as f:
        while bloc := f.read(1 << 20):
            h.update(bloc)
            n += len(bloc)
    return n, h.hexdigest()


def _maintenant() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def copier(gh: Any, root: Path, dossier_tmp: Path, *, faire: bool = True, limite: int | None = None,
           pause_s: float = PAUSE_S, dormir: Any = time.sleep, horloge: Any = time.monotonic,
           libre: Any = None, dire: Any = None) -> dict[str, Any]:
    """Copie au privé chaque pièce publique du coffre qui n'a pas encore de reçu. ``gh`` : ``DV.GitHubDeuxDepots``
    (lit chaque pièce dans le dépôt que dit son nom, n'écrit qu'au privé)."""
    root, dossier_tmp = Path(root), Path(dossier_tmp)
    libre = libre or (lambda p: shutil.disk_usage(p).free)
    morceaux, problemes = plan(root)
    faits = recus(root)
    restants = [m for m in morceaux if (m["tag_source"], m["nom"]) not in faits]
    bilan: dict[str, Any] = {"morceaux": len(morceaux), "deja": len(morceaux) - len(restants), "a_copier": len(restants),
                             "copies": 0, "repris": 0, "octets": 0, "problemes": problemes, "arrete": None}
    if not faire or not restants:
        return bilan
    dossier_tmp.mkdir(parents=True, exist_ok=True)
    try:
        gh._ecriture()               # même contrôle que l'envoi (verifier_depot_prive), AVANT tout téléchargement
    except Exception as exc:  # noqa: BLE001
        bilan["arrete"] = f"dépôt privé non confirmé : {exc}"[:300]
        return bilan
    publics: dict[str, Any] = {}
    prives: dict[str, Any] = {}
    dernier_envoi: float | None = None
    for i, m in enumerate(restants, 1):
        if bilan["arrete"] or (limite is not None and bilan["copies"] + bilan["repris"] >= limite):
            break
        src, dst, nom, attendu = m["tag_source"], m["tag_prive"], m["nom"], "sha256:" + m["sha256"]
        piece = f"{src}/{nom}"
        chemin = dossier_tmp / nom
        try:
            if dst not in prives:
                prives[dst] = gh.pieces(dst)
            deja = (prives[dst] or {}).get(nom)
            if deja is not None:
                if deja.get("digest") == attendu and deja.get("taille") == m["taille"]:
                    _ajouter(root, RECUS, {**m, "id_public": None, "id_prive": deja.get("id"), "copie_le": _maintenant(),
                                           "deja_recue_au_prive": True, "public_supprime": False})
                    bilan["repris"] += 1
                    if dire:
                        dire(f"[{i}/{len(restants)}] {dst}/{nom} : déjà reçue au privé à l'identique, inscrite")
                else:
                    problemes.append({"piece": piece, "raison": "NOM_PRIS_AU_PRIVE_PAR_UN_AUTRE_CONTENU"})
                continue
            if src not in publics:
                publics[src] = gh.pieces(src)
            source = (publics[src] or {}).get(nom)
            if source is None or source.get("digest") != attendu or source.get("taille") != m["taille"]:
                problemes.append({"piece": piece, "raison": "PUBLIC_DIFFERENT_DE_L_INDEX"})
                continue
            if len(prives[dst] or {}) >= DV.PIECES_PAR_RELEASE_PLEINE:
                bilan["arrete"] = f"{dst} est pleine ({len(prives[dst])} pièces) : rien de plus n'y part"
                break
            if libre(dossier_tmp) < m["taille"] + MARGE_DISQUE:
                bilan["arrete"] = f"disque : pas la place de {m['taille'] / 1e9:.2f} Go plus {MARGE_DISQUE / 1e9:.0f} Go gardés libres"
                break
            chemin.unlink(missing_ok=True)
            gh.telecharger_piece(src, nom, chemin)
            if _lu(chemin) != (m["taille"], m["sha256"]):
                problemes.append({"piece": piece, "raison": "TELECHARGEMENT_DIFFERENT_DE_L_INDEX"})
                continue
            if prives[dst] is None:
                gh.creer_release(dst, dst, DV.NOTES)
                prives[dst] = {}
            if pause_s and dernier_envoi is not None:
                attente = pause_s - (horloge() - dernier_envoi)
                if attente > 0:
                    dormir(attente)
            dernier_envoi = horloge()
            gh.envoyer(dst, chemin)
            prives[dst] = gh.pieces(dst)
            recu = (prives[dst] or {}).get(nom) or {}
            if recu.get("digest") != attendu or recu.get("taille") != m["taille"]:
                problemes.append({"piece": piece, "raison": "EMPREINTE_DIFFERENTE_AU_PRIVE"})
                continue
            _ajouter(root, RECUS, {**m, "id_public": source.get("id"), "id_prive": recu.get("id"),
                                   "copie_le": _maintenant(), "public_supprime": False})
            bilan["copies"] += 1
            bilan["octets"] += m["taille"]
            if dire:
                dire(f"[{i}/{len(restants)}] {dst}/{nom} : {m['taille'] / 1e6:.0f} Mo copiés au privé, empreinte vérifiée")
        except Exception as exc:  # noqa: BLE001 — une pièce en panne ne bloque pas les autres
            problemes.append({"piece": piece, "raison": f"ERREUR: {exc}"[:300]})
            if DV.REFUS_DE_RYTHME.search(str(exc)):
                bilan["arrete"] = f"GitHub refuse pour le rythme : {exc}"[:300]
            if isinstance(exc, DV.DepotPasPrive):
                bilan["arrete"] = str(exc)[:300]
        finally:
            chemin.unlink(missing_ok=True)       # seulement la copie de travail de cette pièce
    return bilan


def relire(gh: Any, root: Path, dossier_tmp: Path, *, part: float = DV.PART_ECHANTILLON_MIN, tirage: Any = None,
           dire: Any = None) -> dict[str, Any]:
    """Retélécharge depuis le PRIVÉ au moins ``part`` des pièces copiées (au moins une) et les relit."""
    root, dossier_tmp = Path(root), Path(dossier_tmp)
    faits = list(recus(root).values())
    bilan: dict[str, Any] = {"pieces": len(faits), "relus": 0, "ecarts": []}
    if not faits:
        return bilan
    dossier_tmp.mkdir(parents=True, exist_ok=True)
    choix = (tirage or random.SystemRandom()).sample(faits, max(1, math.ceil(len(faits) * part)))
    for r in choix:
        chemin = dossier_tmp / r["nom"]
        identique = False
        try:
            chemin.unlink(missing_ok=True)
            gh.telecharger_piece(r["tag_prive"], r["nom"], chemin)
            identique = _lu(chemin) == (r["taille"], r["sha256"])
            if not identique:
                bilan["ecarts"].append({"piece": f"{r['tag_prive']}/{r['nom']}", "raison": "OCTETS_DIFFERENTS"})
        except Exception as exc:  # noqa: BLE001
            bilan["ecarts"].append({"piece": f"{r['tag_prive']}/{r['nom']}", "raison": f"ERREUR: {exc}"[:300]})
        finally:
            chemin.unlink(missing_ok=True)
        bilan["relus"] += 1
        _ajouter(root, RELECTURES, {"tag_prive": r["tag_prive"], "nom": r["nom"], "sha256": r["sha256"],
                                    "taille": r["taille"], "identique": identique, "relu_le": _maintenant()})
        if dire:
            dire(f"relu depuis le privé : {r['tag_prive']}/{r['nom']} : {'identique' if identique else 'ÉCART'}")
    return bilan


#: 19/12/2026 : le verrou de l'envoi du labo (``labo_envoi_github.VERROU``, même délai) : l'envoi ajoute ses pièces à ce
#: même index ; la bascule ne l'écrit jamais en même temps que lui.
VERROU_ENVOI = Path("runtime") / "donnees_en_ligne" / "ENVOI_EN_COURS.json"
VERROU_ENVOI_PERIME_S = 24 * 3600.0


class BasculeRefusee(RuntimeError):
    """La bascule n'a rien écrit ; la raison est dite."""


def _recu_identique(ligne: dict[str, Any], faits: dict[tuple[str, str], dict[str, Any]]) -> bool:
    """Chaque morceau de la pièce a un reçu au même nom, à la même empreinte et à la même taille, dans SA release privée."""
    tag, prive = str(ligne["tag"]), tag_prive_de(str(ligne["tag"]))
    for m in CEL.morceaux_de(ligne):
        r = faits.get((tag, str(m["nom"])))
        if r is None or r.get("tag_prive") != prive or r.get("sha256") != m["sha256"] or int(r.get("taille", -1)) != int(m["taille"]):
            return False
    return True


def _effectif(lignes: list[dict[str, Any]]) -> dict[str, tuple[str, str, str, str]]:
    """Ce que ``CEL.lire_index`` rend pour chaque fichier (la dernière inscrite gagne) : release, pièce, empreintes."""
    sortie = {}
    for ligne in lignes:
        for f in ligne["fichiers"]:
            sortie[f["chemin"]] = (str(ligne["tag"]), str(ligne["piece"]), str(f["sha256"]), str(ligne["sha256_piece"]))
    return sortie


def _bascule_calculee(root: Path, index: Path, maintenant: str) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    texte = (Path(root) / index).read_text(encoding="utf-8")
    if texte and not texte.endswith("\n"):
        raise BasculeRefusee("la dernière ligne de l'index est incomplète : rien n'est ajouté derrière")
    lignes = [json.loads(x) for x in texte.splitlines() if x.strip()]
    dernier = {f["chemin"]: i for i, ligne in enumerate(lignes) for f in ligne["fichiers"]}
    faits = recus(root)
    bilan = {"lignes": len(lignes), "basculees": 0, "sans_recu": 0, "remplacees": 0, "deja_privees": 0, "autres": 0}
    neuves: list[dict[str, Any]] = []
    for i, ligne in enumerate(lignes):
        tag = str(ligne["tag"])
        if CEL.depot_du_tag(tag) != CEL.DEPOT:
            bilan["deja_privees"] += 1
            continue
        try:
            prive = tag_prive_de(tag)
        except ValueError:
            bilan["autres"] += 1
            continue
        if any(dernier[f["chemin"]] != i for f in ligne["fichiers"]):
            bilan["remplacees"] += 1           # un fichier est réinscrit plus loin : basculer ramènerait l'ancien contenu
            continue
        if not _recu_identique(ligne, faits):
            bilan["sans_recu"] += 1
            continue
        neuves.append({**ligne, "tag": prive, "bascule_de": tag, "bascule_le": maintenant})
    bilan["basculees"] = len(neuves)
    attendu = _effectif(lignes)
    bascules = {f["chemin"] for x in neuves for f in x["fichiers"]}
    for chemin in bascules:
        tag, piece, sha, sha_piece = attendu[chemin]
        attendu[chemin] = (tag_prive_de(tag), piece, sha, sha_piece)
    simule = _effectif(lignes + neuves)
    if simule != attendu:
        raise BasculeRefusee("la simulation ne rend pas exactement les mêmes fichiers au dépôt privé : rien n'est écrit")
    bilan["fichiers_bascules"] = len(bascules)
    return texte, neuves, {**bilan, "attendu": attendu}


def basculer(root: Path, *, faire: bool, index: Path = DV.INDEX, maintenant: str | None = None) -> dict[str, Any]:
    """19/12/2026 (Florent : « il doit aller se servir là-bas ») : fait LIRE le labo au dépôt privé.

    Pour chaque inscription de l'index dont TOUS les morceaux ont un reçu identique (``MIGRATION_COFFRE_PRIVE.ndjson``),
    la même inscription est AJOUTÉE sous le nom privé ; ``CEL.lire_index`` garde la dernière : chaque fichier est lu au
    privé, même pièce, même empreinte. Rien n'est retiré de l'index ; une inscription déjà remplacée plus loin ne bascule
    pas (elle ramènerait un contenu plus ancien). Le résultat est simulé avant d'écrire, puis relu après. Écrit sous le
    verrou de l'envoi du labo, jamais en même temps que lui."""
    from hl_observer.ops import verrou_pid

    root = Path(root)
    maintenant = maintenant or _maintenant()
    if not faire:
        _, neuves, bilan = _bascule_calculee(root, index, maintenant)
        bilan.pop("attendu")
        return {**bilan, "ecrit": False}
    obtenu, explication = verrou_pid.prendre(root / VERROU_ENVOI, perime_s=VERROU_ENVOI_PERIME_S,
                                             quoi="un envoi vers GitHub (il écrit dans l'index)")
    if not obtenu:
        raise BasculeRefusee(f"index NON basculé : {explication}")
    try:
        texte, neuves, bilan = _bascule_calculee(root, index, maintenant)
        attendu = bilan.pop("attendu")
        if neuves:
            with open(root / index, "a", encoding="utf-8", newline="\n") as f:
                f.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in neuves))
                f.flush()
                os.fsync(f.fileno())
            relu = {c: (v["tag"], v["piece"], v["sha256"], v["sha256_piece"]) for c, v in CEL.lire_index(root, index).items()}
            if relu != attendu:
                raise BasculeRefusee("l'index relu ne rend pas ce qui était simulé : à examiner (rien n'a été retiré)")
        return {**bilan, "ecrit": bool(neuves)}
    finally:
        verrou_pid.rendre(root / VERROU_ENVOI)


def main(argv: list[str] | None = None, *, fabrique: Any = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--faire", action="store_true", help="copier ce qui manque (sinon : plan seulement)")
    p.add_argument("--relire", action="store_true", help="retélécharger 1 %% des pièces copiées depuis le privé")
    p.add_argument("--limite", type=int, default=None, help="au plus ce nombre de pièces copiées par ce passage")
    p.add_argument("--pause", type=float, default=PAUSE_S, help="secondes entre deux envois")
    p.add_argument("--basculer", action="store_true",
                   help="19/12/2026 : faire lire au dépôt privé les pièces copiées à l'identique (index ajouté, rien retiré)")
    a = p.parse_args(argv)
    root = Path(a.racine)

    def dire(texte: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {texte}", flush=True)

    if a.basculer:
        try:
            bilan = basculer(root, faire=True)
        except BasculeRefusee as exc:
            dire(str(exc))
            return CODE_DEJA_EN_COURS
        dire(f"bascule : {bilan['basculees']} inscription(s) basculée(s) au dépôt privé ({bilan['fichiers_bascules']} "
             f"fichiers) ; {bilan['sans_recu']} sans reçu identique, {bilan['remplacees']} remplacée(s) plus loin, "
             f"{bilan['deja_privees']} déjà au privé ; rien retiré de l'index, rien supprimé au public")
        print(json.dumps(bilan, ensure_ascii=False), flush=True)
        return 0

    if not a.faire and not a.relire:
        bilan = copier(None, root, root / DOSSIER_TMP, faire=False)
        dire(f"plan : {bilan['morceaux']} pièces publiques du coffre, {bilan['deja']} déjà copiées au privé, "
             f"{bilan['a_copier']} à copier ; {len(bilan['problemes'])} problème(s) dans l'index")
        print(json.dumps(bilan, ensure_ascii=False), flush=True)
        return 0
    from hl_observer.ops import verrou_pid

    obtenu, explication = verrou_pid.prendre(root / VERROU, quoi="une copie du coffre vers le dépôt privé")
    if not obtenu:
        dire(f"copie NON lancée : {explication}")
        return CODE_DEJA_EN_COURS
    if explication:
        dire(explication)
    code = 0
    try:
        gh = DV.client_github(None, fabrique=fabrique)
        if a.faire:
            bilan = copier(gh, root, root / DOSSIER_TMP, limite=a.limite, pause_s=a.pause, dire=dire)
            dire(f"copie : {bilan['copies']} pièces copiées ({bilan['octets'] / 1e9:.2f} Go), {bilan['repris']} déjà "
                 f"reçues, {bilan['deja']} copiées avant ; {len(bilan['problemes'])} problème(s)"
                 f"{' ; ARRÊT : ' + bilan['arrete'] if bilan['arrete'] else ''}")
            print(json.dumps(bilan, ensure_ascii=False), flush=True)
            code = 2 if bilan["arrete"] else (1 if bilan["problemes"] else 0)
        if a.relire:
            b = relire(gh, root, root / DOSSIER_TMP, dire=dire)
            dire(f"relecture : {b['relus']} pièces relues depuis le privé sur {b['pieces']}, {len(b['ecarts'])} écart(s)")
            print(json.dumps(b, ensure_ascii=False), flush=True)
            code = max(code, 1 if b["ecarts"] else 0)
    finally:
        verrou_pid.rendre(root / VERROU)
    return code


if __name__ == "__main__":
    sys.exit(main())
