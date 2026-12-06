#!/usr/bin/env python3
"""Reset de session SANS perte : archive les tapes de `runtime/data` -> `runtime/archive/`.

Apres le depot dans le coffre certifie (sealer), on DEPLACE (jamais on ne supprime) toutes
les tapes `.jsonl` de `runtime/data` vers `runtime/archive/session_<horodate>/`. Resultat :
`runtime/data` repart vide (l'ecran affiche 0), et rien n'est perdu — tout est soit certifie
dans le coffre, soit archive brut. Les fichiers operationnels (verrous, PID, drapeaux, HTML,
etats .json) sont conserves en place. PAPER / lecture seule vis-a-vis du reseau.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.datasets.coffre_certifie import motif_non_certifie  # noqa: E402

ETAT_COFFRE = Path("runtime") / "coffre_certifie" / "SOURCES_TRAITEES.json"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for bloc in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()


def _etat_coffre(root: Path) -> dict:
    try:
        etat = json.loads((root / ETAT_COFFRE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return etat if isinstance(etat, dict) else {}


def passe_par_le_certificateur(root: Path, tape: Path, etat: dict) -> tuple[bool, str]:
    """Ce ruban peut-il quitter ``runtime/data`` ? Seulement s'il est passé par le certificateur.

    * écarté PAR CONCEPTION (inférence, dérivé, diagnostic...) : le certificateur l'a recensé
      avec son motif, il peut être archivé ;
    * certifié : l'état du coffre connaît ce chemin avec EXACTEMENT ce contenu (même SHA-256) ;
    * sinon — jamais certifié, modifié depuis, ou flux inconnu du certificateur — il RESTE en
      place : le déplacer le ferait sortir du champ de la certification sans jamais y être passé.
    """
    motif = motif_non_certifie(tape.name)
    if motif is not None:
        return True, f"ecarte_par_conception:{motif[0]}"
    try:
        relatif = tape.relative_to(root)
    except ValueError:
        return False, "hors_du_projet"
    entree = etat.get(str(relatif)) or etat.get(relatif.as_posix())
    if not isinstance(entree, dict) or not entree.get("sha256"):
        return False, "jamais_certifie"
    if entree["sha256"] != _sha256(tape):
        return False, "modifie_depuis_la_certification"
    return True, "certifie"

#: 6/12/2026 (Florent : « Fais la compression », « Sans perdre de données ») : la sortie du rattrapage
#: (`runtime/history`) n'était jamais compressée — 21 Go en clair mesurés, 230 à 480 Go à venir pour 249 Go libres.
#: SEULS ces fichiers (un seul écrivain, `tools/rattrapage_trous.py`, qui ne fait qu'ajouter ; aucun lecteur hormis le
#: certificateur) quittent `runtime/history`, et seulement scellés JUSQU'AU DERNIER OCTET (voir
#: ``scelle_jusqu_au_bout``) ; la compression éprouvée des archives (relecture intégrale vérifiée) les traite ensuite.
SORTIES_DU_RATTRAPAGE = ("externe_cryptohftdata_asset_ctx.jsonl", "externe_cryptohftdata_trades.jsonl")


def scelle_jusqu_au_bout(root: Path, sortie: Path, etat: dict) -> tuple[bool, str]:
    """La règle de ``passe_par_le_certificateur`` (contenu certifié, même SHA-256), PLUS : le préfixe scellé couvre
    TOUT le fichier et sa dernière ligne est complète. Rien de ce qui n'est pas au coffre ne quitte sa place."""
    autorise, raison = passe_par_le_certificateur(root, sortie, etat)
    if not autorise or raison != "certifie":
        return False, raison if not autorise else "pas_une_certification"
    relatif = sortie.relative_to(root)
    entree = etat.get(str(relatif)) or etat.get(relatif.as_posix()) or {}
    taille = sortie.stat().st_size
    try:
        scelle = int(entree.get("prefixe_octets") or 0)
    except (TypeError, ValueError):
        scelle = 0
    if scelle != taille:
        return False, "pas_scelle_jusqu_au_bout"
    with sortie.open("rb") as flux:
        flux.seek(taille - 1)
        if flux.read(1) != b"\n":
            return False, "derniere_ligne_incomplete"
    return True, "certifie_jusqu_au_bout"


# Fichiers .jsonl a NE PAS archiver (etats operationnels, pas des tapes de donnees).
GARDER = {
    "economic_collection_pids.jsonl",
    # 5/12/2026 : cache de travail de la carte des trous (recalculable, mais 18 865 fragments à relire)
    "rattrapage_carte_cache.jsonl",
}


def _qui_tient(chemin: Path) -> str:
    """Quels processus tiennent ce fichier ? (Windows, gestionnaire de redémarrage, lecture seule) ; "" sinon."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        rm = ctypes.WinDLL("rstrtmgr")

        class _Unique(ctypes.Structure):
            _fields_ = [("pid", wintypes.DWORD), ("debut", wintypes.FILETIME)]

        class _Info(ctypes.Structure):
            _fields_ = [("proc", _Unique), ("nom", wintypes.WCHAR * 256), ("service", wintypes.WCHAR * 64),
                        ("type", ctypes.c_int), ("etat", wintypes.ULONG), ("session", wintypes.DWORD),
                        ("relancable", wintypes.BOOL)]

        session, cle = wintypes.DWORD(), ctypes.create_unicode_buffer(33)
        if rm.RmStartSession(ctypes.byref(session), 0, cle) != 0:
            return ""
        try:
            rm.RmRegisterResources(session, 1, (wintypes.LPCWSTR * 1)(str(chemin)), 0, None, 0, None)
            besoin, n, raison = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD()
            rm.RmGetList(session, ctypes.byref(besoin), ctypes.byref(n), None, ctypes.byref(raison))
            infos = (_Info * max(1, besoin.value))()
            n = wintypes.UINT(besoin.value)
            if rm.RmGetList(session, ctypes.byref(besoin), ctypes.byref(n), infos, ctypes.byref(raison)) != 0:
                return ""
            return ", ".join(f"processus {infos[i].proc.pid} ({infos[i].nom})" for i in range(n.value))
        finally:
            rm.RmEndSession(session)
    except Exception:  # noqa: BLE001 — un diagnostic manquant ne bloque jamais l'archivage
        return ""


def archiver(root: Path, *, now: datetime.datetime | None = None, figes_seulement: bool = False,
             age_min_s: float = 600.0) -> dict:
    """Déplace vers ``runtime/archive/session_<horodate>/`` les rubans de ``runtime/data`` déjà passés par le
    certificateur (même contenu exact).

    ``figes_seulement`` (5/12/2026, appel par le Certificateur PENDANT la collecte) : en plus, seulement les rubans
    non vides non modifiés depuis ``age_min_s`` secondes, revérifiés (taille, date) juste avant le déplacement ; un
    ruban tenu ouvert reste en place et le bilan dit par qui. Le mode d'origine (collecteurs arrêtés, lancé par
    LANCER_COLLECTEURS) ne change pas."""
    root = Path(root).resolve()
    data = root / "runtime" / "data"
    candidats = [p for p in sorted(data.glob("*.jsonl"))
                 if p.is_file() and not p.is_symlink() and p.name not in GARDER] if data.is_dir() else []
    sorties_du_rattrapage: set[Path] = set()
    if figes_seulement:                           # 6/12/2026 : par le Certificateur seulement, après le scellement
        histoire = root / "runtime" / "history"
        sorties_du_rattrapage = {histoire / nom for nom in SORTIES_DU_RATTRAPAGE
                                 if (histoire / nom).is_file() and not (histoire / nom).is_symlink()}
        candidats += sorted(sorties_du_rattrapage)
    if not candidats:
        return {"deplaces": 0, "dest": None, "restants": 0, "retenus": [], "octets_deplaces": 0}
    # RÈGLE : aucun ruban ne sort de runtime/data sans être passé par le certificateur.
    etat = _etat_coffre(root)
    tapes: list[tuple[Path, tuple[int, int] | None]] = []
    retenus: list[dict] = []
    maintenant = time.time()
    for p in candidats:
        st = p.stat()
        if st.st_size == 0:
            if not figes_seulement:
                tapes.append((p, None))           # ruban vide : rien à certifier
            continue
        if figes_seulement and maintenant - st.st_mtime < age_min_s:
            retenus.append({"fichier": p.name, "raison": "ecrit_recemment"})
            continue
        if p in sorties_du_rattrapage:
            autorise, raison = scelle_jusqu_au_bout(root, p, etat)
        else:
            autorise, raison = passe_par_le_certificateur(root, p, etat)
        if not autorise:
            retenus.append({"fichier": p.name, "raison": raison})
            continue
        if figes_seulement:
            st2 = p.stat()
            if (st2.st_size, st2.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
                retenus.append({"fichier": p.name, "raison": "modifie_pendant_la_verification"})
                continue
        tapes.append((p, (st.st_size, st.st_mtime_ns) if figes_seulement else None))
    if not tapes:
        return {"deplaces": 0, "dest": None, "restants": 0, "retenus": retenus, "octets_deplaces": 0}
    ts = (now or datetime.datetime.now()).strftime("%Y%m%d_%H%M%S")
    dest = root / "runtime" / "archive" / f"session_{ts}"
    dest.mkdir(parents=True, exist_ok=True)
    deplaces = 0
    restants = 0
    octets = 0
    for p, signature in tapes:
        cible = dest / p.name
        if cible.exists():               # collision horodate -> suffixe
            cible = dest / f"{p.stem}_{deplaces}{p.suffix}"
        if signature is not None:
            try:
                st3 = p.stat()
            except OSError:
                continue
            if (st3.st_size, st3.st_mtime_ns) != signature:
                retenus.append({"fichier": p.name, "raison": "modifie_pendant_la_verification"})
                continue
        try:
            shutil.move(str(p), str(cible))
            deplaces += 1
            octets += cible.stat().st_size
        except OSError:                  # fichier verrouille/ouvert -> on laisse en place
            restants += 1
            if figes_seulement:
                retenus.append({"fichier": p.name, "raison": "tenu_ouvert", "par": _qui_tient(p)})
    if deplaces == 0:
        try:
            dest.rmdir()
        except OSError:
            pass
        dest = None
    return {"deplaces": deplaces, "dest": str(dest) if dest else None, "restants": restants,
            "retenus": retenus, "octets_deplaces": octets}


def compresser_les_archives(root: Path, *, age_min_s: float) -> int:
    """5/12/2026 (« remplir le coffre de données compressées sans pertes ») : APRÈS le scellement, les rubans de session
    mis de côté sont compressés dans le MÊME passage, par la fonction éprouvée du certificateur (gzip par blocs, relecture
    intégrale vérifiée avant de retirer le clair ; un ruban non vérifié reste en clair, dit)."""
    import sceller_coffre_local as S

    # 6/12/2026 (vitesse de toutes les étapes) : autant de processus que la règle mémoire du scelleur le permet
    # (jusqu'à 6, 6 Go gardés aux collecteurs) ; sinon 3 comme avant. Le fichier compressé ne dépend pas de ce nombre.
    try:
        import scellement_parallele as SP

        travailleurs = int(SP.travailleurs_conseilles()) or 3
    except Exception:  # noqa: BLE001 - jamais bloquant : le réglage d'avant
        travailleurs = 3
    bilan = S.compresser_rubans_figes(root, age_min_s=age_min_s, travailleurs=travailleurs)
    gagne = int(bilan.get("octets_avant") or 0) - int(bilan.get("octets_apres") or 0)
    print(f"[archive] compression sans perte : {bilan.get('compresses', 0)} ruban(s) compressé(s) sur "
          f"{bilan.get('candidats', 0)} ; {gagne / 1e9:.2f} Go rendus au disque.", flush=True)
    for r in bilan.get("conserves_en_clair") or []:
        print(f"   - gardé en clair (non vérifié, rien n'est perdu) : {r.get('chemin') or r}", flush=True)
    return 1 if bilan.get("conserves_en_clair") else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Archive les tapes runtime/data (reset de session sans perte).")
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--figes-seulement", action="store_true",
                   help="appel par le Certificateur, collecte en marche : seulement les rubans figés déjà scellés")
    p.add_argument("--age-min-s", type=float, default=600.0, help="« figé » = non modifié depuis ce nombre de secondes")
    p.add_argument("--compresser", action="store_true",
                   help="puis compresser SANS PERTE (gzip par blocs, relu et vérifié) les rubans figés des archives")
    args = p.parse_args(argv)
    if args.figes_seulement:
        rap = archiver(Path(args.root), figes_seulement=True, age_min_s=args.age_min_s)
        print(f"[archive] rubans figés déjà scellés mis de côté : {rap['deplaces']} "
              f"({rap['octets_deplaces'] / 1e9:.2f} Go) -> {rap['dest'] or 'aucun'} ; le scellement les compresse "
              "ensuite sans perte.", flush=True)
        for ligne in rap["retenus"]:
            if ligne["raison"] in ("tenu_ouvert", "modifie_pendant_la_verification"):
                print(f"   - {ligne['fichier']} laissé en place : {ligne['raison']}"
                      + (f" par {ligne['par']}" if ligne.get("par") else ""), flush=True)
        autres = sum(1 for x in rap["retenus"] if x["raison"] not in ("tenu_ouvert", "modifie_pendant_la_verification"))
        print(f"   ({autres} autre(s) ruban(s) restent en place : écrits récemment ou pas encore scellés)", flush=True)
        if args.compresser:
            return compresser_les_archives(Path(args.root), age_min_s=args.age_min_s)
        return 0
    rap = archiver(Path(args.root))
    if rap["deplaces"]:
        print(f"[archive] {rap['deplaces']} tape(s) archivee(s) -> {rap['dest']} "
              f"(runtime/data repart a zero).", flush=True)
    else:
        print("[archive] aucune tape a archiver (runtime/data deja vide).", flush=True)
    if rap["restants"]:
        print(f"[archive] {rap['restants']} fichier(s) encore verrouilles, laisses en place.", flush=True)
    if rap["retenus"]:
        print(f"[archive] {len(rap['retenus'])} ruban(s) LAISSES EN PLACE : pas encore passes par le "
              f"certificateur (ils seront certifies au prochain passage, puis archives) :", flush=True)
        for ligne in rap["retenus"]:
            print(f"   - {ligne['fichier']} : {ligne['raison']}", flush=True)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
