"""Garde du morcellement des rubans de collecte (5/12/2026).

MESURE DU 5/12 : ``copy_vault_trades_lane.jsonl`` (14,4 Go) était éparpillé en 1 650 747 morceaux sur le disque,
``copy_vault_l2_lane.jsonl`` (12,9 Go) en 1 777 801. NTFS refuse alors d'agrandir le fichier (WinError 665,
« limitation du système de fichiers ») : le collecteur « marché » n'écrivait plus rien depuis le 1/12 10:05, le
collecteur « L2 des leaders » depuis le 3/12 20:21, chacun sous un bilan « vide » ou « rien à signaler » (l'erreur
d'écriture était prise pour une coupure du réseau). Cause : chaque ligne est ajoutée seule, entre les ajouts de
dizaines d'autres fichiers ; le disque place chaque petit ajout ailleurs.

LA GARDE : compter les morceaux de chaque gros ruban (une seconde, par FSCTL_GET_RETRIEVAL_POINTERS, au lieu des
2 min 20 de ``fsutil``) et, au-dessus du seuil, refaire le fichier D'UN SEUL TENANT :
  1. copie des octets, puis même date de modification (le Certificateur reconnaît un fichier inchangé à
     taille + date : il ne le relit pas) ;
  2. empreintes SHA-256 de l'original et de la copie égales, original inchangé pendant la copie ;
  3. attente qu'aucun lecteur ne tienne le fichier sans partage (sinon l'échange échouerait) ;
  4. échange atomique (``os.replace`` : le nom ne manque jamais aux collecteurs, qui ouvrent le fichier à chaque
     ajout) ; PAS d'archive de l'ancien, ses octets étant identiques (décision de Florent du 5/12, disque presque
     plein) : il faut au plus une taille de fichier de libre en plus, rendue à la fin ;
  5. relecture : taille, date et empreinte du nouveau fichier.
Toute anomalie abandonne SANS rien changer à l'original, et sans laisser de copie.

Usage : ``garde_morcellement.py [--reparer]`` (sans ``--reparer`` : le rapport seul).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
DATA = Path("runtime") / "data"
#: les deux pannes du 5/12 étaient à 1,65 M et 1,78 M morceaux ; le ruban BBO écrivait encore à 1,12 M
SEUIL_MORCEAUX = 1_000_000
SEUIL_ALERTE = 700_000
TAILLE_MIN = 256 * 1024 * 1024         # en dessous, un fichier ne peut pas atteindre la limite
PATIENCE_S = 600.0
#: INCIDENT DU 5/12/2026, 16:20-16:25 : sur un ruban arrivé à la limite de NTFS (1,78 M morceaux), l'échange
#: (``os.replace``) a été REFUSÉ… après que Windows eut libéré la FIN de l'ancien fichier : copy_vault_l2_lane.jsonl est
#: passé de 13,50 à ~11,6 Go et copy_vault_bbo_lane.jsonl de 7,35 à ~4,6 Go, en gardant leur nom (les octets coupés
#: étaient scellés au coffre, empreinte vérifiée). Tant qu'une méthode sans ce risque n'est pas prouvée, la garde
#: MESURE et ALERTE seulement : elle ne tente plus aucun échange, même avec ``--reparer``.
REPARATION_SUSPENDUE = True
MOTIF_SUSPENSION = ("réparation automatique suspendue après l'incident du 5/12 (un échange refusé par Windows "
                    "avait coupé la fin du fichier) ; mesure et alerte seulement")
MARGE_DISQUE = 2 * 1024 ** 3

Journal = Callable[[str], Any]


def compter_morceaux(chemin: Path | str) -> int | None:
    """Nombre de morceaux (extents) du fichier sur le disque ; ``None`` si on ne peut pas le savoir."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    k.DeviceIoControl.restype = wintypes.BOOL
    k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                  ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    # FILE_READ_ATTRIBUTES, partage total : ne gêne aucun collecteur
    h = k.CreateFileW(str(chemin), 0x80, 0x1 | 0x2 | 0x4, None, 3, 0, None)
    if h is None or h == wintypes.HANDLE(-1).value:
        return None
    try:
        n, vcn = 0, ctypes.c_longlong(0)
        taille = 1 << 20
        sortie = ctypes.create_string_buffer(taille)
        lus = wintypes.DWORD()
        while True:
            ok = k.DeviceIoControl(h, 0x00090073, ctypes.byref(vcn), 8, sortie, taille, ctypes.byref(lus), None)
            err = ctypes.get_last_error()
            if not ok and err == 38:            # ERROR_HANDLE_EOF : fichier vide ou résident
                return n
            if not ok and err != 234:           # 234 = ERROR_MORE_DATA : la suite au prochain appel
                return None
            nb = ctypes.c_uint32.from_buffer(sortie, 0).value
            n += nb
            if ok or nb == 0:
                return n
            # RETRIEVAL_POINTERS_BUFFER : ExtentCount (4) + bourrage (4) + StartingVcn (8), puis 16 octets/morceau
            vcn = ctypes.c_longlong(ctypes.c_longlong.from_buffer(sortie, 16 + (nb - 1) * 16).value)
    finally:
        k.CloseHandle(h)


def _tenu_sans_partage(chemin: Path) -> bool:
    """Vrai si un lecteur tient le fichier ouvert sans permettre son remplacement (ex. ``open()`` de Python)."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.CreateFileW(str(chemin), 0x00010000, 0x1 | 0x2 | 0x4, None, 3, 0, None)   # DELETE, partage total
    if h is None or h == wintypes.HANDLE(-1).value:
        return ctypes.get_last_error() == 32                                       # ERROR_SHARING_VIOLATION
    k.CloseHandle(h)
    return False


def _empreinte(chemin: Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        while bloc := f.read(8 * 1024 * 1024):
            h.update(bloc)
    return h.hexdigest()


def _copier(source: Path, cible: Path) -> None:
    with open(source, "rb") as src, open(cible, "xb") as dst:
        while bloc := src.read(64 * 1024 * 1024):
            dst.write(bloc)
        dst.flush()
        os.fsync(dst.fileno())


def _retirer(chemin: Path) -> None:
    chemin.unlink(missing_ok=True)


def _pid_vivant(pid: int) -> bool:
    """Le processus ``pid`` tourne-t-il encore ? (sans jamais lui envoyer de signal)"""
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    import ctypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k.OpenProcess(0x1000, False, pid)                  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
    finally:
        k.CloseHandle(h)


def refaire_d_un_seul_tenant(ruban: Path, *, patience_s: float = PATIENCE_S, journal: Journal = print) -> dict[str, Any]:
    """Refait ``ruban`` d'un seul tenant, aux MÊMES OCTETS, à la place de l'ancien.

    DÉCISION DE FLORENT, 5/12 16:14 (« Malheur pourquoi ça copie j'ai presque plus de place sur l'ordi », puis « Les
    deux ») : pas d'archive de l'ancien. Ses octets sont identiques à ceux du nouveau (SHA-256 comparé avant ET après
    l'échange) ; garder une seconde copie coûtait ~36 Go pour rien. Il faut au plus UNE taille de fichier de libre en
    plus, rendue à la fin. (Un second nom par lien dur est de toute façon impossible : mesuré le 5/12 à 16:10, il
    échoue avec la même erreur 665 sur un fichier trop morcelé.)"""
    ruban = Path(ruban)
    provisoire = ruban.with_name(f"{ruban.name}.defrag.{os.getpid()}.tmp")
    for vieux in ruban.parent.glob(f"{ruban.name}.defrag*.tmp"):
        morceaux = vieux.name[len(ruban.name):].split(".")    # ["", "defrag", "<pid>", "tmp"] ou ["", "defrag", "tmp"]
        pid = int(morceaux[2]) if len(morceaux) == 4 and morceaux[2].isdigit() else 0
        if pid and _pid_vivant(pid):
            return {"etat": "REFUS_EN_COURS", "provisoire": str(vieux)}
        _retirer(vieux)                         # copie provisoire d'un passage arrêté (jamais une donnée)
    st0 = os.stat(ruban)
    libre = shutil.disk_usage(ruban.parent).free
    if libre < st0.st_size + MARGE_DISQUE:
        return {"etat": "ABANDON_DISQUE", "libre": libre, "taille": st0.st_size}
    debut = time.time()
    journal(f"  [morcellement] {ruban.name} : copie d'un seul tenant ({st0.st_size / 1e9:.2f} Go)…")
    try:
        _copier(ruban, provisoire)
        os.utime(provisoire, ns=(st0.st_atime_ns, st0.st_mtime_ns))
        st1 = os.stat(ruban)
        if (st1.st_size, st1.st_mtime_ns) != (st0.st_size, st0.st_mtime_ns):
            _retirer(provisoire)
            return {"etat": "ABANDON_ORIGINAL_A_GRANDI"}
        e_orig, e_copie = _empreinte(ruban), _empreinte(provisoire)
        stc = os.stat(provisoire)
        if e_orig != e_copie or stc.st_size != st0.st_size or stc.st_mtime_ns != st0.st_mtime_ns:
            _retirer(provisoire)
            return {"etat": "ABANDON_COPIE_DIFFERENTE", "sha_original": e_orig, "sha_copie": e_copie}
        journal(f"  [morcellement] {ruban.name} : copie identique (sha256 {e_orig[:16]}…), échange…")
        # 5/12 16:34 : les trois échanges réels ont été refusés d'un coup, sans motif ; un lecteur en direct (affichage
        # des collecteurs...) rouvre ces rubans sans cesse. On guette donc un instant libre, et on RETENTE l'échange
        # pendant tout le délai de patience, en gardant le motif exact du dernier refus.
        limite = time.time() + patience_s
        motif = "tenu ouvert sans partage par un lecteur"
        while True:
            if not _tenu_sans_partage(ruban):
                st2 = os.stat(ruban)
                if (st2.st_size, st2.st_mtime_ns) != (st0.st_size, st0.st_mtime_ns):
                    _retirer(provisoire)
                    return {"etat": "ABANDON_ORIGINAL_A_GRANDI"}
                try:
                    os.replace(provisoire, ruban)   # atomique : le nom ne manque jamais aux collecteurs
                    break
                except OSError as exc:
                    motif = f"{type(exc).__name__} [winerror {getattr(exc, 'winerror', None)}] {exc}"[:300]
            if time.time() >= limite:
                _retirer(provisoire)
                return {"etat": "ABANDON_FICHIER_TENU", "erreur": motif}
            time.sleep(0.2)
    except BaseException:
        _retirer(provisoire)
        raise
    stn = os.stat(ruban)
    if _empreinte(ruban) != e_orig or stn.st_mtime_ns != st0.st_mtime_ns or stn.st_size != st0.st_size:
        return {"etat": "ECHANGE_MAIS_RELU_DIFFERENT"}
    duree = time.time() - debut
    apres = compter_morceaux(ruban)
    journal(f"  [morcellement] {ruban.name} : refait d'un seul tenant, mêmes octets relus, en {duree:.0f} s"
            + (f" ; {apres:,} morceau(x) maintenant".replace(",", " ") if apres is not None else ""))
    return {"etat": "ECHANGE", "sha256": e_orig, "duree_s": round(duree, 1), "morceaux_apres": apres}


def ecritures_refusees(root: Path, *, depuis_s: float = 24 * 3600) -> list[dict[str, Any]]:
    """Les écritures refusées par le disque (alertes de ``ajouter_atomique``) des dernières ``depuis_s`` secondes."""
    import json

    limite_ms = (time.time() - depuis_s) * 1000
    alertes = []
    for f in sorted((Path(root) / "runtime" / "alertes_ecriture").glob("*.json")):
        try:
            a = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(a, dict) and int(a.get("derniere_ms") or 0) >= limite_ms:
            alertes.append(a)
    return alertes


def surveiller(root: Path, *, reparer: bool, seuil: int = SEUIL_MORCEAUX, taille_min: int = TAILLE_MIN,
               patience_s: float = PATIENCE_S, journal: Journal = print) -> list[dict[str, Any]]:
    """Compte les morceaux de chaque gros ruban de ``runtime/data`` ; refait ceux qui dépassent ``seuil``."""
    root = Path(root)
    rapport: list[dict[str, Any]] = []
    for p in sorted((root / DATA).glob("*.jsonl")):
        try:
            taille = p.stat().st_size
        except OSError:
            continue
        if taille < taille_min:
            continue
        n = compter_morceaux(p)
        r: dict[str, Any] = {"fichier": p.name, "taille": taille, "morceaux": n}
        if n is None:
            r["etat"] = "NON_MESURE"
        elif n < seuil:
            r["etat"] = "ALERTE" if n >= SEUIL_ALERTE else "SAIN"
        elif not reparer or REPARATION_SUSPENDUE:
            r["etat"] = "A_REFAIRE"
            if reparer:
                r["erreur"] = MOTIF_SUSPENSION
        else:
            r.update(refaire_d_un_seul_tenant(p, patience_s=patience_s, journal=journal))
        rapport.append(r)
    for r in rapport:
        if r["etat"] != "SAIN":
            n = r["morceaux"]
            journal(f"  [morcellement] {r['fichier']:<40} {r['taille'] / 1e9:6.2f} Go  "
                    f"{'?' if n is None else format(n, ',').replace(',', ' '):>10} morceaux  {r['etat']}"
                    + (f" — motif : {r['erreur']}" if r.get("erreur") else ""))
    for a in ecritures_refusees(root):
        journal(f"  [morcellement] ÉCRITURE REFUSÉE : {Path(str(a.get('fichier'))).name} — "
                f"{format(int(a.get('nombre') or 0), ',').replace(',', ' ')} fois depuis "
                f"{time.strftime('%d/%m %H:%M', time.localtime(int(a.get('premiere_ms') or 0) / 1000))}, "
                f"dernière il y a {(time.time() * 1000 - int(a.get('derniere_ms') or 0)) / 60000:.0f} min "
                f"({a.get('erreur')})")
    sains = sum(1 for r in rapport if r["etat"] == "SAIN")
    seuil_lisible = format(seuil, ",").replace(",", " ")
    journal(f"  [morcellement] {len(rapport)} gros ruban(s) mesuré(s), {sains} sain(s) (seuil de refonte : "
            f"{seuil_lisible} morceaux ; panne mesurée vers 1,65 M)")
    return rapport


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--reparer", action="store_true", help="refaire d'un seul tenant les rubans au-dessus du seuil")
    p.add_argument("--seuil", type=int, default=SEUIL_MORCEAUX)
    a = p.parse_args(argv)
    rapport = surveiller(Path(a.root), reparer=a.reparer, seuil=a.seuil)
    echecs = [r for r in rapport if r["etat"].startswith(("ABANDON", "ATTENTION", "ECHANGE_MAIS"))]
    return 1 if echecs else 0


if __name__ == "__main__":
    sys.exit(main())
