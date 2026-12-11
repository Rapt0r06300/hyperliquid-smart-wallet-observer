#!/usr/bin/env python3
"""SUIVI COFFRE — écran en lecture seule pour le Certificateur et RATTRAPAGE.

Lit le statut du Certificateur, la progression et le registre atomique des tâches
de rattrapage, ainsi que le dernier rapport de couverture. Affiche les compteurs
réellement observés; les ETA sont omises quand le total ou un débit fiable sont
inconnus. Ne démarre ni n'arrête aucun processus. Appuyer sur q pour quitter.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import ctypes.wintypes
import json
import os
import stat
import time
from collections import Counter, deque
from functools import lru_cache
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
STATUT = RACINE / "runtime" / "coffre_certifie" / "SUIVI_COFFRE.json"
COUVERTURE = Path("runtime") / "coffre_certifie" / "COUVERTURE_PROJET.json"
PROGRESSION_RATTRAPAGE = Path("runtime") / "data" / "rattrapage_progression.json"
ETAT_TACHES_RATTRAPAGE = Path("runtime") / "data" / "rattrapage_trous_etat.json"
PERIME_S = 20.0  # suivi sans battement; l'état du PID verrouillé prime sur cette ancienneté
#: 7/12/2026 (« Aucun écran ne doit bug ») : processus actif mais rien publié depuis plus longtemps → les anciens
#: chiffres sont masqués (une partie sans compteur, jamais des chiffres d'avant présentés comme actuels).
MUET_APRES_S = 120.0
SORTIE_TACHE_PERIMEE_S = 15.0
VERROU_CERTIFICATEUR = Path("runtime") / "data" / "coffre_certificateur.lock"


def _fmt_duree(secondes: float) -> str:
    s = int(max(0, secondes))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{(s % 3600) // 60:02d}m"


def _fmt_mo(octets: float) -> str:
    return f"{octets / 1048576:.1f} Mo"


def _fmt_volume(octets: float) -> str:
    valeur = max(0.0, float(octets or 0.0))
    if valeur >= 1024**3:
        return f"{valeur / 1024**3:.2f} Go"
    return _fmt_mo(valeur)


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.wintypes.DWORD),
                ("dwHighDateTime", ctypes.wintypes.DWORD)]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong)]


def _inspecter_processus_verrou(racine: Path) -> tuple[bool | None, dict | None]:
    """Vérifie le PID du verrou, sa date de création et son activité E/S sous Windows.

    Le statut JSON est un instantané écrit entre fichiers. Sa fraîcheur seule ne permet
    donc pas d'affirmer que le certificateur est inactif. ``None`` signifie que le
    processus n'a pas pu être vérifié ; dans ce cas l'écran n'annonce pas un arrêt.
    """
    chemin = Path(racine) / VERROU_CERTIFICATEUR
    try:
        verrou = json.loads(chemin.read_text(encoding="utf-8"))
        pid = int(verrou["pid"])
        verrou_ts = float(verrou["ts"])
        if pid <= 0 or verrou_ts <= 0:
            return None, None
    except FileNotFoundError:
        return False, None
    except (OSError, ValueError, TypeError, KeyError):
        return None, None

    if os.name != "nt":
        # Sans heure de création du processus, on ne peut exclure un PID réutilisé.
        return None, {"pid": pid}

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL,
                                         ctypes.wintypes.DWORD]
        kernel32.OpenProcess.restype = ctypes.wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
        kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
        kernel32.GetExitCodeProcess.argtypes = [ctypes.wintypes.HANDLE,
                                                 ctypes.POINTER(ctypes.wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = ctypes.wintypes.BOOL
        kernel32.GetProcessTimes.argtypes = [ctypes.wintypes.HANDLE,
                                             ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME),
                                             ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME)]
        kernel32.GetProcessTimes.restype = ctypes.wintypes.BOOL
        kernel32.GetProcessIoCounters.argtypes = [ctypes.wintypes.HANDLE,
                                                   ctypes.POINTER(_IO_COUNTERS)]
        kernel32.GetProcessIoCounters.restype = ctypes.wintypes.BOOL
        handle = kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)
        if not handle:
            # ERROR_INVALID_PARAMETER signifie que le PID n'existe pas. Access denied,
            # erreur transitoire ou droits insuffisants restent INCONNUS, jamais INACTIFS.
            return (False, None) if ctypes.get_last_error() == 87 else (None, {"pid": pid})
        try:
            exit_code = ctypes.wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return None, {"pid": pid}
            if exit_code.value != 259:  # STILL_ACTIVE
                return False, None
            creation, _exit, _kernel, _user = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
            if not kernel32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(_exit),
                                            ctypes.byref(_kernel), ctypes.byref(_user)):
                return None, {"pid": pid}
            ticks = (int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime)
            creation_unix = ticks / 10_000_000 - 11_644_473_600
            if abs(creation_unix - verrou_ts) > 120.0:
                return False, None  # PID réutilisé ou verrou d'une autre exécution
            counters = _IO_COUNTERS()
            io_ok = bool(kernel32.GetProcessIoCounters(handle, ctypes.byref(counters)))
            info = {"pid": pid, "started_unix": creation_unix}
            if io_ok:
                info["read_bytes"] = int(counters.ReadTransferCount)
                info["write_bytes"] = int(counters.WriteTransferCount)
                info["process_count"] = 1
                info["io_scope"] = "certificateur"
                # La compression utilise des workers enfants. Les compter évite d'afficher
                # artificiellement 0 Mo/s alors que ces workers lisent les rubans.
                try:
                    import psutil
                    parent = psutil.Process(pid)
                    if abs(parent.create_time() - creation_unix) <= 2.0:
                        descendants = parent.children(recursive=True)
                        total_lu, total_ecrit, comptes = info["read_bytes"], info["write_bytes"], 1
                        cpu_s = parent.cpu_times().user + parent.cpu_times().system
                        for enfant in descendants:
                            try:
                                io = enfant.io_counters()
                                temps_cpu = enfant.cpu_times()
                            except (psutil.Error, OSError):
                                continue
                            total_lu += int(io.read_bytes)
                            total_ecrit += int(io.write_bytes)
                            cpu_s += float(temps_cpu.user + temps_cpu.system)
                            comptes += 1
                        info.update(read_bytes=total_lu, write_bytes=total_ecrit,
                                    cpu_seconds=cpu_s, process_count=comptes,
                                    io_scope="certificateur + workers")
                except Exception:  # noqa: BLE001 — le compteur optionnel ne doit pas casser l'écran
                    pass  # les compteurs du PID principal restent une mesure valide
            return True, info
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError, TypeError, ValueError):
        return None, {"pid": pid}


class _SondeDebitLecture:
    """Débit de lecture Windows du processus certifié, lissé sur une fenêtre courte."""

    def __init__(self, fenetre_s: float = 5.0) -> None:
        self.fenetre_s = max(1.0, float(fenetre_s))
        self.pid: int | None = None
        self.samples: deque[tuple[float, int]] = deque()
        self.cpu_samples: deque[tuple[float, float]] = deque()

    def actualiser(self, info: dict | None, maintenant: float | None = None) -> dict | None:
        if not isinstance(info, dict) or "read_bytes" not in info:
            self.pid = None
            self.samples.clear()
            self.cpu_samples.clear()
            return None
        pid, lus = int(info["pid"]), int(info["read_bytes"])
        instant = time.monotonic() if maintenant is None else float(maintenant)
        if pid != self.pid or (self.samples and lus < self.samples[-1][1]):
            self.samples.clear()
            self.cpu_samples.clear()
        self.pid = pid
        self.samples.append((instant, lus))
        while len(self.samples) > 2 and instant - self.samples[0][0] > self.fenetre_s:
            self.samples.popleft()
        resultat = dict(info)
        if len(self.samples) >= 2:
            debut_t, debut_b = self.samples[0]
            delta_t = instant - debut_t
            resultat["read_mo_s"] = max(0.0, (lus - debut_b) / delta_t / 1048576) if delta_t > 0 else 0.0
            resultat["window_s"] = delta_t
        cpu_s = info.get("cpu_seconds")
        if isinstance(cpu_s, (int, float)):
            if self.cpu_samples and float(cpu_s) < self.cpu_samples[-1][1]:
                self.cpu_samples.clear()  # un worker a quitté le groupe observé
            self.cpu_samples.append((instant, float(cpu_s)))
            while len(self.cpu_samples) > 2 and instant - self.cpu_samples[0][0] > self.fenetre_s:
                self.cpu_samples.popleft()
            if len(self.cpu_samples) >= 2:
                debut_t, debut_cpu = self.cpu_samples[0]
                delta_t = instant - debut_t
                if delta_t > 0:
                    resultat["cpu_percent"] = max(0.0, (float(cpu_s) - debut_cpu) / delta_t * 100.0)
                    resultat["cpu_window_s"] = delta_t
        return resultat


class _SondeAvancementStatut:
    """Mesure les octets terminés réellement annoncés par le certificateur sur une fenêtre glissante."""

    def __init__(self, fenetre_s: float = 10.0) -> None:
        self.fenetre_s = max(2.0, float(fenetre_s))
        self.cle: tuple[str, str] | None = None
        self.samples: deque[tuple[float, int]] = deque()

    def actualiser(self, statut: dict | None, maintenant: float | None = None) -> dict | None:
        if not isinstance(statut, dict) or statut.get("termine"):
            self.cle = None
            self.samples.clear()
            return None
        stage = str(statut.get("stage") or "")
        if stage == "CERTIFICATION":
            octets = int(statut.get("octets_faits") or 0)
        elif stage.startswith("COMPRESSION"):
            octets = int(statut.get("compression_octets_traites") or 0)
        else:
            self.cle = None
            self.samples.clear()
            return None
        cle = (str(statut.get("batch_id") or ""), stage)
        instant = time.monotonic() if maintenant is None else float(maintenant)
        if cle != self.cle or (self.samples and octets < self.samples[-1][1]):
            self.samples.clear()
        self.cle = cle
        self.samples.append((instant, octets))
        while len(self.samples) > 2 and instant - self.samples[0][0] > self.fenetre_s:
            self.samples.popleft()
        if len(self.samples) < 2:
            return None
        debut, octets_debut = self.samples[0]
        duree = instant - debut
        if duree <= 0:
            return None
        nouveaux = max(0, octets - octets_debut)
        return {"nouveaux_octets": nouveaux, "mo_s": nouveaux / duree / 1048576,
                "window_s": duree, "stage": stage}


def barre(pct: float, largeur: int = 32) -> str:
    pct = max(0.0, min(100.0, float(pct or 0.0)))
    plein = int(round(pct / 100.0 * largeur))
    return "[" + "#" * plein + "-" * (largeur - plein) + "]"


def lire_statut(chemin: Path) -> dict | None:
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def lire_couverture(racine: Path) -> dict | None:
    chemin = Path(racine) / COUVERTURE
    try:
        if chemin.is_symlink():
            return None
        rapport = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(rapport, dict):
        return None
    genere_ms = rapport.get("genere_ms")
    if type(genere_ms) is not int or genere_ms <= 0 or genere_ms > int(time.time() * 1000) + 60_000:
        rapport["fraicheur_recensement"] = {"statut": "INCONNUE", "sources_modifiees": []}
        return rapport

    catalogue = rapport.get("catalogue_safe")
    catalogue = catalogue if isinstance(catalogue, dict) else {}
    alinasync = rapport.get("alinasync")
    alinasync = alinasync if isinstance(alinasync, dict) else {}
    expect_receipts = any(
        isinstance(alinasync.get(key), str) and alinasync.get(key)
        for key in ("sha256_restore_report", "sha256_unpack_report", "sha256_sync_report")
    ) or alinasync.get("statut") in {
        "ALINASYNC_IDENTITES_PAR_SHARD_RECONCILIEES",
        "ALINASYNC_IDENTITES_PAR_SHARD_NON_VERIFIEES",
    }
    inputs = (
        ("DATA_INDEX", Path(racine) / "catalog" / "DATA_INDEX.json",
         bool(catalogue.get("sha256_data_index"))),
        ("RESTORE_REPORT", Path(racine) / "runtime" / "recovery" / "full" / "RESTORE_REPORT.json",
         expect_receipts),
        ("UNPACK_REPORT", Path(racine) / "runtime" / "recovery" / "full" / "UNPACK_REPORT.json",
         expect_receipts),
        ("SYNC_REPORT", Path(racine) / "runtime" / "recovery" / "full" / "SYNC_REPORT.json",
         expect_receipts),
    )
    scan_cutoff_ns = genere_ms * 1_000_000 + 1_000_000_000
    changed: list[str] = []
    for label, source, expected in inputs:
        try:
            source_stat = source.lstat()
        except FileNotFoundError:
            if expected:
                changed.append(label + " absent")
            continue
        except OSError:
            changed.append(label + " illisible")
            continue
        if (stat.S_ISLNK(source_stat.st_mode) or not stat.S_ISREG(source_stat.st_mode)
                or source_stat.st_mtime_ns > scan_cutoff_ns
                or source_stat.st_ctime_ns > scan_cutoff_ns):
            changed.append(label)
    rapport["fraicheur_recensement"] = {
        "statut": "PERIME" if changed else "AUCUN_CHANGEMENT_DETECTE",
        "sources_modifiees": changed,
        "methode": "comparaison des dates système du dernier scan et de ses entrées",
    }
    return rapport


def lire_rattrapage_progression(racine: Path) -> dict | None:
    """Lit le battement du rattrapage sans accepter un reçu substitué ou mal formé."""
    chemin = Path(racine) / PROGRESSION_RATTRAPAGE
    try:
        if chemin.is_symlink():
            return None
        progression = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(progression, dict) or \
            progression.get("schema") != "hypersmart.rattrapage_progression.v1" or \
            type(progression.get("active")) is not bool or \
            type(progression.get("updated_ms")) is not int or progression["updated_ms"] <= 0 or \
            not isinstance(progression.get("stage"), str):
        return None
    return progression


@lru_cache(maxsize=8)
def _charger_resume_taches_rattrapage(chemin: str, mtime_ns: int, ctime_ns: int,
                                      taille: int, inode: int) -> dict | None:
    """Analyse une version immuable du registre; le cache est invalidé par tout remplacement."""
    del mtime_ns, ctime_ns, taille, inode  # identité de cache, pas une preuve de fraîcheur scientifique
    try:
        registre = json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    taches = registre.get("taches") if isinstance(registre, dict) else None
    if not isinstance(taches, dict):
        return None

    statuts: Counter[str] = Counter()
    derniere_tache: tuple[int, str, str] | None = None
    for cle, ligne in taches.items():
        if not isinstance(ligne, dict):
            statuts["INCONNU"] += 1
            continue
        statut = ligne.get("statut")
        statuts[statut if isinstance(statut, str) and statut else "INCONNU"] += 1
        ms = ligne.get("ms")
        if type(ms) is int and ms > 0 and (derniere_tache is None or ms > derniere_tache[0]):
            derniere_tache = (ms, str(cle), str(statut or "INCONNU"))

    return {
        "taches_total": len(taches),
        "statuts": dict(statuts),
        "derniere_tache_ms": derniere_tache[0] if derniere_tache else None,
        "derniere_tache": derniere_tache[1] if derniere_tache else None,
        "dernier_statut": derniere_tache[2] if derniere_tache else None,
    }


def _processus_rattrapage_vivant(racine: Path, pid: object) -> bool:
    """Confirme uniquement le PID dont la ligne de commande désigne ce dépôt précis."""
    if type(pid) is not int or pid <= 0:
        return False
    attendu = str(Path(racine).resolve() / "tools" / "rattrapage_complet.py").replace("/", "\\").casefold()
    try:
        import psutil

        commande = psutil.Process(pid).cmdline()
    except Exception:  # noqa: BLE001 - incertitude sur le processus = non confirmé
        return False
    return any(str(argument).strip('"').replace("/", "\\").casefold() == attendu
               for argument in commande)


def lire_etat_taches_rattrapage(racine: Path, *, pid_rattrapage: object = None) -> dict | None:
    """Lit le registre de tâches atomique et confirme le PID par son chemin de script exact.

    Ce registre décrit les résultats du rattrapage; il n'atteste jamais SAFE ni une certification.
    Le décodage JSON est mis en cache jusqu'au prochain changement de métadonnées du fichier.
    """
    chemin = Path(racine) / ETAT_TACHES_RATTRAPAGE
    try:
        info = chemin.lstat()
        processus_confirme = _processus_rattrapage_vivant(racine, pid_rattrapage)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            return None
        if info.st_size > 32 * 1024 * 1024:
            return {"illisible": "TAILLE_MAXIMALE", "taille_octets": info.st_size,
                    "pid": pid_rattrapage, "processus_confirme": processus_confirme}
        resume = _charger_resume_taches_rattrapage(
            str(chemin), info.st_mtime_ns, info.st_ctime_ns, info.st_size,
            int(getattr(info, "st_ino", 0)),
        )
    except FileNotFoundError:
        # Le long audit démarre avant l'inventaire des tâches : le registre peut ne pas
        # exister alors que le PID confirmé, enregistré dans le battement, vit toujours.
        processus_confirme = _processus_rattrapage_vivant(racine, pid_rattrapage)
        if processus_confirme:
            return {"registre_absent": True, "pid": pid_rattrapage,
                    "processus_confirme": True}
        return None
    except OSError:
        return None
    if resume is None:
        return {"illisible": "REGISTRE_INVALIDE", "pid": pid_rattrapage,
                "processus_confirme": processus_confirme}
    return {**resume, "pid": pid_rattrapage, "processus_confirme": processus_confirme}


def lignes_etat_taches_rattrapage(etat: dict | None, maintenant_ms: float) -> list[str]:
    """Expose les écritures de tâches réellement persistées, sans les confondre avec des reçus SAFE."""
    if not isinstance(etat, dict):
        return []
    if etat.get("registre_absent") is True:
        if etat.get("processus_confirme") is True:
            return [
                "  Registre rattrapage : pas encore créé ; processus de ce dépôt vérifié vivant",
                "  Aucun résultat de tâche enregistré ; activité métier non prouvée pour l'instant",
            ]
        return ["  Registre rattrapage : absent ; processus actif non confirmé"]
    if etat.get("illisible") == "TAILLE_MAXIMALE":
        statut_processus = ("processus actif vérifié" if etat.get("processus_confirme") is True
                            else "processus actif non confirmé")
        return [
            f"  Registre rattrapage : {statut_processus} ; fichier trop volumineux "
            f"pour le suivi ({_fmt_volume(etat.get('taille_octets', 0))})",
            "  Les statuts détaillés ne sont pas disponibles ; aucun pourcentage/ETA inventé.",
        ]
    if etat.get("illisible") == "REGISTRE_INVALIDE":
        return ["  Registre rattrapage : fichier illisible ou schéma inconnu ; aucune progression affirmée."]

    def nombre(valeur: object) -> int:
        return max(0, valeur) if type(valeur) is int else 0

    if etat.get("processus_confirme") is True:
        lignes = ["  Registre local du rattrapage : résultats de tâches enregistrés"]
    else:
        lignes = ["  Registre local du rattrapage : résultats enregistrés ; processus actif non confirmé"]
    statuts = etat.get("statuts") if isinstance(etat.get("statuts"), dict) else {}
    ordre = ("COMBLE", "HORS_PORTEE", "SOURCE_VIDE", "ECHEC", "INCONNU")
    comptes = [f"{cle} {nombre(statuts.get(cle)):,}".replace(",", " ") for cle in ordre
               if nombre(statuts.get(cle))]
    lignes.append(f"  Tâches enregistrées : {nombre(etat.get('taches_total')):,}"
                  + (" | " + " | ".join(comptes) if comptes else " | aucun résultat enregistré"))
    derniere_ms = etat.get("derniere_tache_ms")
    if type(derniere_ms) is int and 0 < derniere_ms <= maintenant_ms:
        age_s = (maintenant_ms - derniere_ms) / 1000.0
        cle = str(etat.get("derniere_tache") or "clé inconnue")
        statut = str(etat.get("dernier_statut") or "INCONNU")
        lignes.append(f"  Dernier résultat de tâche : {cle} ({statut}), il y a {_fmt_duree(age_s)}")
        if age_s > 120:
            lignes.append("  Aucun résultat de tâche récent ; attente en cours possible, activité métier non prouvée")
    lignes.append("  Ce registre local décrit le rattrapage ; ce n’est pas une preuve de certification SAFE")
    return lignes


def lignes_progression_rattrapage(progression: dict | None, maintenant_ms: float,
                                   etat_taches: dict | None = None) -> list[str]:
    """Rend les compteurs réellement observés, sans ETA extrapolée."""
    if not isinstance(progression, dict) or \
            progression.get("schema") != "hypersmart.rattrapage_progression.v1" or \
            type(progression.get("active")) is not bool or \
            type(progression.get("updated_ms")) is not int:
        return []

    age_s = (maintenant_ms - progression["updated_ms"]) / 1000.0
    stage = progression.get("stage")
    sous_etape = progression.get("sous_etape")
    stage_detail = (sous_etape if stage == "RATTRAPAGE_TROUS" and isinstance(sous_etape, str)
                    else stage)
    if age_s < -5:
        etat = "RATTRAPAGE — horloge incohérente, activité non confirmée"
    elif progression["active"] and stage_detail == "TACHE_RATTRAPAGE" and age_s <= PERIME_S:
        sortie_ms = progression.get("derniere_sortie_ms")
        age_sortie = ((maintenant_ms - sortie_ms) / 1000.0
                      if type(sortie_ms) is int and sortie_ms <= maintenant_ms else float("inf"))
        if age_sortie > SORTIE_TACHE_PERIMEE_S:
            etat = ("PROCESSUS DE RATTRAPAGE VIVANT — SANS SORTIE RÉCENTE, "
                    "activité métier non confirmée")
        else:
            etat = "PROCESSUS DE RATTRAPAGE VIVANT — sortie récente"
    elif progression["active"] and age_s <= PERIME_S:
        etat = "RATTRAPAGE EN COURS — battement récent"
    elif isinstance(etat_taches, dict) and etat_taches.get("processus_confirme") is True:
        pid = etat_taches.get("pid")
        pid_texte = str(pid) if type(pid) is int and pid > 0 else "inconnu"
        etat = f"RATTRAPAGE EN COURS — processus vérifié vivant (PID {pid_texte})"
    elif progression["active"]:
        etat = f"RATTRAPAGE SANS BATTEMENT RÉCENT — activité non confirmée ({_fmt_duree(age_s)})"
    elif stage == "AUDIT_TERMINE":
        etat = "DERNIER AUDIT DU COFFRE TERMINÉ"
    elif stage == "AUDIT_INTERROMPU":
        etat = "DERNIER AUDIT DU COFFRE INTERROMPU"
    elif stage == "TACHE_TERMINEE":
        etat = "DERNIÈRE TÂCHE DU RATTRAPAGE TERMINÉE"
    else:
        etat = "DERNIER ÉTAT DU RATTRAPAGE — aucun processus déclaré actif"

    def compteur(nom: str) -> int:
        valeur = progression.get(nom)
        return max(0, valeur) if type(valeur) is int else 0

    def chemin_court(valeur: object) -> str:
        chemin = str(valeur or ".")
        return chemin if len(chemin) <= 88 else "…" + chemin[-87:]

    L = [f"  {etat}"]
    if stage_detail == "PARCOURS_PROJET":
        L.append("  Étape : inventaire du dépôt local")
        L.append(f"  Parcours observé : {compteur('entrees_vues'):,} entrées ; "
                 f"{compteur('fichiers_de_donnees'):,} fichiers de données ; "
                 f"{compteur('dossiers_vus'):,} dossiers".replace(",", " "))
        L.append(f"  Fichiers de contrôle séparés : {compteur('fichiers_de_controle'):,} ; "
                 f"liens non suivis : {compteur('liens_symboliques_non_suivis'):,}".replace(",", " "))
        L.append(f"  Dossier en cours : {chemin_court(progression.get('chemin'))}")
        L.append("  ETA non calculée : total d’entrées inconnu avant la fin du parcours")
    elif stage_detail == "CATALOGUE_SAFE":
        L.append("  Étape : vérification des partitions du catalogue SAFE")
        L.append(f"  Avancement vérifié : {compteur('partitions_faites'):,}/"
                 f"{compteur('partitions_total'):,} partitions, "
                 f"{compteur('lignes_verifiees'):,} lignes".replace(",", " "))
        L.append("  ETA non calculée : aucun débit stable de vérification n’est établi")
    elif stage_detail == "PARCOURS_MAGASINS":
        magasin = str(progression.get("magasin") or "magasin de données")
        L.append(f"  Étape : inventaire physique de {magasin}")
        L.append(f"  Parcours observé : {compteur('fichiers'):,} fichiers, "
                 f"{compteur('dossiers'):,} dossiers".replace(",", " "))
        L.append(f"  Élément en cours : {chemin_court(progression.get('chemin') or magasin)}")
        L.append("  ETA non calculée : total de fichiers inconnu")
    elif stage_detail in {"CHARGEMENT_INDEX_TROUS", "LECTURE_FRAGMENTS_TROUS", "ASSEMBLAGE_CARTE_TROUS"}:
        libelle = {
            "CHARGEMENT_INDEX_TROUS": "chargement de l'index du coffre",
            "LECTURE_FRAGMENTS_TROUS": "lecture des fragments pour reperer les trous",
            "ASSEMBLAGE_CARTE_TROUS": "assemblage de la carte des trous",
        }
        L.append(f"  Etape : {libelle[stage_detail]}")
        if stage_detail != "CHARGEMENT_INDEX_TROUS":
            L.append(f"  Fragments traites : {compteur('fragments_traites')}/{compteur('fragments_a_lire')} ; "
                     f"cache : {compteur('fragments_cache')} ; absents : {compteur('fragments_absents')} ; "
                     f"illisibles : {compteur('fragments_illisibles')} ; lignes lues : {compteur('lignes_lues')}")
        if type(progression.get("fragments_workers_termines")) is int:
            L.append(f"  Analyses rendues par les processus : {compteur('fragments_workers_termines')}")
        if stage_detail == "LECTURE_FRAGMENTS_TROUS" and compteur("workers_observes"):
            L.append(f"  Activite OS : {compteur('workers_observes')} processus, "
                     f"{compteur('workers_octets_lus')/1024**2:.1f} Mio lus ; distinct des fragments verifies")
        if stage_detail == "LECTURE_FRAGMENTS_TROUS" and progression.get("fragment_courant"):
            L.append(f"  Fragment suivi : {chemin_court(progression['fragment_courant'])}")
    elif stage_detail in {"CARTE_CACHE", "CARTE_INVENTAIRE", "CARTE_LECTURE", "CARTE_ASSEMBLAGE", "CARTE_TERMINEE"}:
        libelle = {
            "CARTE_CACHE": "lecture du cache de la carte",
            "CARTE_INVENTAIRE": "inventaire des fragments",
            "CARTE_LECTURE": "lecture des fragments",
            "CARTE_ASSEMBLAGE": "assemblage de la carte",
            "CARTE_TERMINEE": "carte assemblée",
        }[stage_detail]
        L.append(f"  Étape : {libelle}")
        L.append(f"  Fragments : {compteur('fragments_total'):,} répertoriés ; "
                 f"{compteur('fragments_lus'):,} lus ; {compteur('fragments_cache'):,} repris du cache".replace(",", " "))
        L.append(f"  État : {compteur('fragments_en_cours'):,} lectures en cours ; "
                 f"{compteur('fragments_reportes'):,} reportés ; {compteur('fragments_absents'):,} absents ; "
                 f"{compteur('fragments_illisibles'):,} illisibles ; {compteur('fragments_vides'):,} vides"
                 .replace(",", " "))
        if progression.get("chemin"):
            L.append(f"  Dernier fragment signalé : {chemin_court(progression['chemin'])}")
        L.append("  ETA non calculée : les fragments n’ont pas tous la même taille")
    elif stage_detail == "TACHE_RATTRAPAGE":
        nom = str(progression.get("tache") or "rattrapage")
        rang, total = compteur("rang"), compteur("total")
        lignes = compteur("lignes_sortie")
        rang_formate = f"{rang:,}/{total:,}".replace(",", " ")
        L.append(f"  Étape : tâche de collecte publique {rang_formate} — {nom}")
        pid = compteur("pid_tache")
        confiance = ("confirmé au dernier battement" if progression["active"] and age_s <= PERIME_S
                     else "activité non confirmée")
        L.append(f"  Sous-processus : {'PID ' + str(pid) if pid else 'identité non disponible'} ; {confiance}")
        L.append(f"  Sortie observée : {lignes:,} ligne(s) reçue(s)".replace(",", " "))
        derniere_sortie = progression.get("derniere_sortie_ms")
        if type(derniere_sortie) is int and 0 < derniere_sortie <= maintenant_ms:
            age_sortie = (maintenant_ms - derniere_sortie) / 1000.0
            if lignes:
                L.append(f"  Dernière ligne reçue : il y a {_fmt_duree(age_sortie)}")
            else:
                L.append("  En attente de la première ligne de sortie")
        L.append("  ETA non calculée : l’attente/réponse de l’API ne fournit pas de débit fiable")
    elif stage_detail == "TACHE_TERMINEE":
        nom = str(progression.get("tache") or "rattrapage")
        code = progression.get("code")
        L.append(f"  Dernière tâche terminée : {nom} (code {code if type(code) is int else 'inconnu'})")
        L.append(f"  Sortie observée : {compteur('lignes_sortie'):,} ligne(s) reçue(s)".replace(",", " "))
    elif stage_detail == "RATTRAPAGE_TERMINE":
        L.append(f"  Tâches réussies pendant ce passage : {compteur('taches_reussies')}")
    elif stage_detail == "AUDIT_TERMINE":
        L.append(f"  Résultat du dernier audit : {compteur('entrees_vues'):,} entrées ; "
                 f"{compteur('fichiers_de_donnees'):,} fichiers de données".replace(",", " "))
        verdict = "PROUVÉ" if progression.get("cent_pour_cent_global") is True else "NON PROUVÉ"
        L.append(f"  Couverture globale de ce dernier audit : {verdict}")
    else:
        libelles = {
            "INVENTAIRE_TROUS": "inventaire des trous et de leurs sources",
            "PLAN_TROUS_PRET": "plan de rattrapage prêt",
            "REPARATION_TROUS": "réparation des trous détectés",
            "REPARATION_TROUS_TERMINEE": "réparation de cette passe terminée",
            "RATTRAPAGE_TROUS_ECHEC": "échec de la phase de rattrapage",
            "RATTRAPAGE_TROUS_INTERRUPPU": "phase de rattrapage interrompue",
            "RATTRAPAGE_TROUS_TERMINE": "phase de rattrapage terminée",
        }
        L.append(f"  Étape : {libelles.get(stage_detail, stage_detail or 'inconnue')}")
        if stage_detail == "PLAN_TROUS_PRET":
            L.append(f"  Tâches planifiées : {compteur('taches_total'):,}".replace(",", " "))
            L.append(f"  Familles incomplètes : {compteur('familles_incompletes')}")
        elif stage_detail in {"REPARATION_TROUS", "REPARATION_TROUS_TERMINEE"}:
            L.append(f"  Tâches prévues pour cette passe : {compteur('taches_total'):,}"
                     .replace(",", " "))

    suite = progression.get("suite")
    if suite == "SCELLEMENT_DANS_CE_LANCEMENT":
        L.append("  Suite prévue : le scellement continue dans ce lancement manuel du Certificateur")
    elif suite == "CERTIFICATION_MANUELLE_APRES_RATTRAPAGE":
        L.append("  Suite : lancement manuel du Certificateur requis pour examiner les données")
    if age_s >= 0:
        if stage == "AUDIT_TERMINE" and progression["active"] is False:
            libelle_battement = "Dernier battement de l’audit terminé"
        elif progression["active"]:
            libelle_battement = "Dernier battement du rattrapage"
        else:
            libelle_battement = "Dernière mise à jour connue du rattrapage"
        L.append(f"  {libelle_battement} : il y a {_fmt_duree(age_s)}")
    if progression["active"] and age_s <= PERIME_S and type(progression.get("started_ms")) is int:
        duree = max(0.0, (maintenant_ms - progression["started_ms"]) / 1000.0)
        L.append(f"  Durée observée depuis le début : {_fmt_duree(duree)}")
    return L


def lignes_couverture(rapport: dict | None, maintenant_ms: float, *, passage_en_cours: bool = False) -> list[str]:
    if not rapport:
        return ["  Couverture des données : rapport absent ou illisible"]
    if rapport.get("schema") != "hypersmart.recensement_donnees.v2":
        return ["  Couverture des données : ancien rapport, périmètre global inconnu"]
    n = rapport.get("fichiers_de_donnees")
    pct = rapport.get("couverture_pct")
    totaux = rapport.get("totaux")
    # 9/12/2026 : sans aucun fichier « à prouver », le recensement n'écrit plus la rubrique : absente = 0, pas une incohérence
    a_prouver = totaux.get("A_PROUVER", {"fichiers": 0}) if isinstance(totaux, dict) else None
    a_prouver = a_prouver.get("fichiers") if isinstance(a_prouver, dict) else None
    non_relus = rapport.get("preuves_non_relues")
    magasins = rapport.get("magasins_non_verifies")
    if type(n) is not int or n < 0 or type(pct) not in (int, float) or not 0 <= pct <= 100 or \
            type(a_prouver) is not int or a_prouver < 0 or type(non_relus) is not int or non_relus < 0 or \
            not isinstance(magasins, dict):
        return ["  Couverture des données : rapport incomplet ou incohérent"]
    genere = rapport.get("genere_ms")
    age = (f"il y a {_fmt_duree((maintenant_ms - genere) / 1000)}"
           if type(genere) is int and 0 < genere <= maintenant_ms else "date inconnue")
    fraicheur = rapport.get("fraicheur_recensement")
    fraicheur = fraicheur if isinstance(fraicheur, dict) else {}
    fraicheur_statut = fraicheur.get("statut")
    global_prouve = (rapport.get("cent_pour_cent") is True and rapport.get("complet") is True
                    and n > 0 and pct == 100 and a_prouver == 0 and not magasins and non_relus == 0
                    and fraicheur_statut == "AUCUN_CHANGEMENT_DETECTE")
    lignes = [
        f"  Données parcourues : {pct:.3f} % de {n:,} fichiers ({age})".replace(",", " "),
        f"  À prouver : {a_prouver:,} fichiers ; reçus non relus : {non_relus:,}".replace(",", " "),
        f"  Magasins séparés : {len(magasins)} ; global : {'PROUVÉ' if global_prouve else 'NON PROUVÉ'}",
    ]
    if fraicheur_statut == "PERIME":
        lignes[0] += " — RAPPORT PÉRIMÉ"
        sources = fraicheur.get("sources_modifiees")
        sources = sources if isinstance(sources, list) else []
        detail = ", ".join(str(source) for source in sources[:4]) or "source de données"
        # 7/12/2026 : pendant un passage, ce conseil était faux — le passage en cours refait le recensement.
        suite = ("le passage en cours le refait à sa fin" if passage_en_cours
                 else "relancez le Certificateur manuellement")
        lignes.append(f"  Mise à jour après le scan : {detail} ; {suite}")
    elif fraicheur_statut != "AUCUN_CHANGEMENT_DETECTE":
        lignes[0] += " — fraîcheur non vérifiée"
    alinasync = rapport.get("alinasync")
    if not isinstance(alinasync, dict):
        if fraicheur_statut == "PERIME":
            lignes.append("  AlinaSync : reçus modifiés depuis le scan ; certification à actualiser")
        else:
            lignes.append("  AlinaSync : preuve par shard indisponible")
        return lignes
    identity = alinasync.get("reconciliation_identites_par_shard")
    identity = identity if isinstance(identity, dict) else {}
    verified = identity.get("shards_identites_reconciliees")
    expected = identity.get("shards_attendus")
    if type(verified) is int and verified >= 0 and type(expected) is int and expected >= 0:
        compte = f"{verified:,}/{expected:,} shards SAFE".replace(",", " ")
    else:
        compte = "nombre inconnu"
    scope = identity.get("selection_scope")
    scope_label = {
        "ALL_SAFE_REPLAYABLE": "tous les SAFE rejouables",
        "COPY_VAULT_ONLY": "Copy-Vault seulement",
    }.get(scope, "périmètre inconnu")
    status = alinasync.get("statut")
    if status == "ALINASYNC_IDENTITES_PAR_SHARD_RECONCILIEES":
        verdict = "preuve vérifiée au dernier scan"
    elif status == "ALINASYNC_IDENTITES_PAR_SHARD_NON_VERIFIEES":
        verdict = "preuve à revérifier"
    else:
        verdict = "état non vérifié"
    if fraicheur_statut == "PERIME":
        verdict = "données modifiées après le scan"
    elif fraicheur_statut != "AUCUN_CHANGEMENT_DETECTE":
        verdict = "fraîcheur du scan inconnue"
    lignes.append(f"  AlinaSync : {compte} | {scope_label} | {verdict}")
    return lignes


#: Le plan ecrit par le certificateur apres chaque scellement reussi.
CHEMIN_PLAN = ("runtime", "reports", "plan_tranches.json")


def lire_le_plan(racine: Path) -> dict | None:
    """Le dernier plan de tranches connu, ou ``None``.

    Un plan absent ou illisible ne doit RIEN casser : le suivi affiche alors une ligne qui le dit
    et continue. Un ecran de suivi qui planterait sur un JSON tronque serait pire qu'un ecran sans
    plan -- et un JSON tronque arrive, puisque le certificateur l'ecrit pendant qu'on le lit.
    """
    chemin = Path(racine).joinpath(*CHEMIN_PLAN)
    try:
        charge = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return charge if isinstance(charge, dict) else None


def lignes_du_plan(plan: dict | None) -> list[str]:
    """Les deux ou trois lignes du decoupage — FONCTION PURE elle aussi."""
    if not plan:
        return ["  Plan labo : aucun (il sera ecrit a la fin de la prochaine certification)"]
    tranches = plan.get("tranches")
    if not isinstance(tranches, list) or not tranches:
        return ["  Plan labo : illisible — la certification reste valide"]
    couv = plan.get("couverture") if isinstance(plan.get("couverture"), dict) else {}
    heures = float(couv.get("etendue_ms") or 0) / 3_600_000
    continu = "continu" if couv.get("continue") else "DISCONTINU"
    au_plus = " au plus" if str(plan.get("borne") or "").upper() == "HAUTE" else ""
    lignes = [f"  Plan labo : {len(tranches)} tranche(s){au_plus}  |  {heures:.0f} h  |  {continu}"]
    mesure = plan.get("mesure") if isinstance(plan.get("mesure"), dict) else {}
    fills = mesure.get("lignes")
    if isinstance(fills, int):
        lignes.append(f"              {fills:,} fills dans la fenetre du labo".replace(",", " "))
    if au_plus:
        lignes.append("              (borne haute : fills BRUTS du coffre, doublons et non-causaux"
                      " seront ecartes)")
    return lignes


def rendre(st: dict | None, *, maintenant_ms: float, plan: dict | None = None,
           certificateur_actif: bool | None = None,
           lecture_processus: dict | None = None,
           progression_lot: dict | None = None, couverture: dict | None = None,
           rattrapage_progression: dict | None = None,
           rattrapage_taches: dict | None = None,
           etape_en_cours: dict | None = None, passage_fini: bool = False) -> list[str]:
    """Construit les lignes de l'écran — FONCTION PURE (testable).

    ``plan`` est PASSE, jamais lu ici : c'est ce qui garde cette fonction testable sans fichier.
    """
    L: list[str] = []
    passage_en_cours = isinstance(etape_en_cours, dict)
    L.append("=" * 64)
    L.append("  ALINA - SUIVI COFFRE : certification -> coffre (temps reel)")
    L.append("=" * 64)
    progression_rattrapage = lignes_progression_rattrapage(
        rattrapage_progression, maintenant_ms, rattrapage_taches)
    progression_taches = lignes_etat_taches_rattrapage(rattrapage_taches, maintenant_ms)
    horodatage_rattrapage = (rattrapage_progression.get("updated_ms")
                             if isinstance(rattrapage_progression, dict) else None)
    rattrapage_frais = (
        isinstance(rattrapage_progression, dict)
        and bool(progression_rattrapage)
        and rattrapage_progression.get("active") is True
        and type(horodatage_rattrapage) is int
        and -5 <= (maintenant_ms - horodatage_rattrapage) / 1000.0 <= PERIME_S
    )
    if rattrapage_frais:
        L.extend(progression_rattrapage)
        L.extend(progression_taches)
        L.extend(lignes_couverture(couverture, maintenant_ms, passage_en_cours=passage_en_cours))
        L.extend(lignes_du_plan(plan))
        L.append("=" * 64)
        L.append("  q = quitter")
        return L
    if not st:
        if progression_rattrapage:
            L.extend(progression_rattrapage)
        if progression_taches:
            L.extend(progression_taches)
        elif certificateur_actif is True:
            L.append("  CERTIFICATEUR ACTIF — initialisation du premier suivi")
        else:
            L.append("  En attente d'une certification...")
        if not progression_rattrapage:
            L.append("  Pour démarrer manuellement : double-cliquer sur Certificateur Coffre Fort.cmd")
        L.append("  " + "-" * 60)
        L.extend(lignes_couverture(couverture, maintenant_ms, passage_en_cours=passage_en_cours))
        L.extend(lignes_du_plan(plan))
        L.append("=" * 64)
        return L
    age_s = max(0.0, (maintenant_ms - float(st.get("updated_ms") or 0)) / 1000.0)
    termine = bool(st.get("termine"))
    stage = str(st.get("stage") or "?")
    if passage_fini and termine and certificateur_actif is not True and not isinstance(etape_en_cours, dict):
        # 9/12/2026 (Florent : « c'est pour un test ? Car c'est pas fini encore ») : douze heures après la fin, l'écran
        # montrait encore « Avancement 0,0 % », « le scellement continue » et le rattrapage d'il y a 19 h. Passage fini
        # = on le DIT, avec le bilan, et rien d'autre.
        fin_ms = st.get("updated_ms")
        quand = (f"{time.strftime('%d/%m à %H:%M', time.localtime(fin_ms / 1000))} (il y a {_fmt_duree(age_s)})"
                 if isinstance(fin_ms, (int, float)) and fin_ms > 0 else "heure inconnue")
        L.append(f"  Etat   : PASSAGE TERMINÉ (code {st.get('code')}) — dernier état publié le {quand}")
        L.append("  Plus aucune étape ne tourne : cette fenêtre peut être fermée (elle se ferme d'elle-même).")
        resume = st.get("resume")
        if isinstance(resume, dict):
            L.append("  " + "-" * 60)
            L.append(f"  Gardees coffre : {resume.get('deposes', resume.get('entrees', '?'))}"
                     f"  |  ecartees : {resume.get('quarantaine', '?')}"
                     f"  |  doublons : {resume.get('doublons', '?')}")
        L.append("  " + "-" * 60)
        L.extend(lignes_couverture(couverture, maintenant_ms, passage_en_cours=False))
        L.extend(lignes_du_plan(plan))
        L.append("=" * 64)
        L.append("  q = quitter")
        return L
    debut_rattrapage = (rattrapage_progression.get("started_ms")
                        if isinstance(rattrapage_progression, dict) else None)
    statut_ms = st.get("updated_ms")
    statut_precede_rattrapage_vivant = (
        isinstance(rattrapage_taches, dict)
        and rattrapage_taches.get("processus_confirme") is True
        and isinstance(rattrapage_progression, dict)
        and rattrapage_progression.get("suite") == "SCELLEMENT_DANS_CE_LANCEMENT"
        and type(debut_rattrapage) is int
        and type(statut_ms) is int
        and debut_rattrapage > statut_ms
    )
    # 7/12/2026 (Florent : « Aucun écran ne doit bug ») : l'étape RÉELLE du Certificateur (processus lancé par sa
    # console). Une étape qui ne publie rien (quarantaine, preuves, AlinaSync…) commencée APRÈS le dernier état
    # publié : ces chiffres sont antérieurs, ils sont masqués au lieu d'être montrés comme actuels.
    etape_vivante = etape_en_cours if isinstance(etape_en_cours, dict) else None
    depuis_etape = etape_vivante.get("depuis_ms") if etape_vivante else None
    statut_precede_etape = (
        etape_vivante is not None and not statut_precede_rattrapage_vivant
        and etape_vivante.get("script") not in PUBLIENT_LEUR_ETAT
        and isinstance(depuis_etape, (int, float)) and isinstance(statut_ms, (int, float))
        and statut_ms < depuis_etape
    )
    pct_confirme = float(st.get("pct_confirme", st.get("pct", 0.0)) or 0.0)
    pct_estime = st.get("pct_estime")
    pct = float(pct_estime if isinstance(pct_estime, (int, float)) else st.get("pct") or 0.0)
    i, n = int(st.get("i") or 0), int(st.get("n") or 0)
    compression = stage.startswith("COMPRESSION")
    if statut_precede_rattrapage_vivant:
        etat = "RATTRAPAGE EN COURS — le dernier état Certificateur précède cette passe"
    elif statut_precede_etape:
        etat = f"EN COURS — étape « {etape_vivante.get('libelle') or etape_vivante.get('script')} »"
    elif termine and certificateur_actif is True:
        etat = "ÉTAPE CERTIFICATION TERMINÉE — processus toujours actif (post-traitement)"
    elif termine:
        etat = f"TERMINE (code {st.get('code')})"
    elif age_s > PERIME_S:
        if certificateur_actif is True:
            etat = f"EN COURS — processus vérifié actif, dernier battement il y a {_fmt_duree(age_s)}"
        elif certificateur_actif is False:
            etat = f"INACTIF — processus arrêté/absent, suivi daté de {_fmt_duree(age_s)}"
        else:
            etat = f"SUIVI PÉRIMÉ — activité non vérifiée ({_fmt_duree(age_s)})"
    else:
        etat = "EN COURS"
    L.append(f"  Etat   : {etat}")
    if etape_vivante is not None and isinstance(depuis_etape, (int, float)):
        L.append(f"  Étape du Certificateur : {etape_vivante.get('libelle') or etape_vivante.get('script')} — "
                 f"processus actif depuis {time.strftime('%H:%M', time.localtime(depuis_etape / 1000))} "
                 f"({_fmt_duree(max(0.0, (maintenant_ms - depuis_etape) / 1000.0))})")
    muet = (not termine and certificateur_actif is True and age_s > MUET_APRES_S
            and not statut_precede_rattrapage_vivant and not statut_precede_etape)
    if muet:
        L.append(f"  Le processus travaille mais rien publié depuis {_fmt_duree(age_s)} : partie sans compteur.")
        L.append(f"  Dernier état publié ({stage}) : ancien — pourcentage, volume et ETA masqués.")
        # ce qui est MESURÉ maintenant sur le processus : la preuve qu'il travaille
        if lecture_processus and isinstance(lecture_processus.get("read_mo_s"), (int, float)):
            L.append(f"  Lecture disque ({lecture_processus.get('io_scope', 'certificateur')}) : "
                     f"{lecture_processus['read_mo_s']:.1f} Mo/s (fenêtre {lecture_processus.get('window_s', 0):.0f}s)")
        if lecture_processus and isinstance(lecture_processus.get("cpu_percent"), (int, float)):
            L.append(f"  Activité CPU observée : {lecture_processus['cpu_percent']:.0f}% d'un cœur"
                     f" (fenêtre {lecture_processus.get('cpu_window_s', 0):.0f}s)")
        L.append("  " + "-" * 60)
        L.extend(lignes_couverture(couverture, maintenant_ms, passage_en_cours=passage_en_cours))
        L.extend(lignes_du_plan(plan))
        L.append("=" * 64)
        L.append("  q = quitter")
        return L
    if statut_precede_etape:
        L.append("  Cette étape ne publie pas encore de compteur : son processus est suivi tant qu'il tourne.")
        L.append(f"  Dernier état publié par le scelleur ({stage}) : antérieur à cette étape — pourcentage, volume "
                 "et ETA masqués.")
        L.append("  " + "-" * 60)
        L.extend(lignes_couverture(couverture, maintenant_ms, passage_en_cours=passage_en_cours))
        L.extend(lignes_du_plan(plan))
        L.append("=" * 64)
        L.append("  q = quitter")
        return L
    if statut_precede_rattrapage_vivant:
        L.append(f"  Dernier état Certificateur (avant cette passe) : {stage}")
    else:
        L.append(f"  Etape  : {stage}")
    if progression_rattrapage:
        L.extend(progression_rattrapage)
    if progression_taches:
        L.extend(progression_taches)
    if statut_precede_rattrapage_vivant:
        L.append("  Certification de cette passe : aucune mesure disponible pour l’instant.")
        L.append("  Ancien pourcentage, volume et ETA masqués pour éviter des chiffres périmés.")
        L.append("  " + "-" * 60)
        L.extend(lignes_couverture(couverture, maintenant_ms, passage_en_cours=passage_en_cours))
        L.extend(lignes_du_plan(plan))
        L.append("=" * 64)
        L.append("  q = quitter")
        return L
    if stage == "SCAN":
        entrees = int(st.get("scan_entrees_vues") or 0)
        donnees = int(st.get("scan_donnees_trouvees") or 0)
        dossiers = int(st.get("scan_dossiers_vus") or 0)
        L.append(f"  Inventaire des données : {donnees:,} fichier(s) trouvé(s) parmi "
                 f"{entrees:,} entrées, {dossiers:,} dossier(s)".replace(",", " "))
        L.append("  ETA : calculée après l'inventaire (le total de fichiers est encore inconnu)")
    elif stage == "VERIFICATION_TICKS":
        # 7/12/2026 (« L'écran est bug je crois ») : l'étape 3/3 ne publiait rien, l'écran restait figé des heures.
        faits = int(st.get("ticks_dossiers_faits") or 0)
        connus = int(st.get("ticks_dossiers_connus") or 0)
        controles = int(st.get("ticks_controles") or 0)
        anomalies = int(st.get("ticks_anomalies") or 0)
        dossier = str(st.get("ticks_dossier") or "")
        L.append("  Étape 3/3 : vérification en place du magasin de ticks natifs "
                 "(chaque morceau relu et comparé à son manifeste)")
        L.append(f"  {faits:,} dossier(s) parcouru(s) sur ~{connus:,} connus ; {controles:,} morceau(x) vérifié(s) "
                 f"à ce passage ; {anomalies:,} anomalie(s)".replace(",", " "))
        if dossier:
            L.append(f"  Dossier en cours : {dossier if len(dossier) <= 88 else '…' + dossier[-87:]}")
        L.append("  ETA non calculée : le nombre de morceaux à relire n'est connu qu'à la fin du parcours")
    elif stage == "COMPRESSION_SCAN":
        scannes = int(st.get("compression_scannes") or 0)
        candidats = int(st.get("compression_candidats") or 0)
        L.append(f"  Inventaire : {scannes:,} fichier(s) examinés, {candidats:,} candidat(s) figé(s)".replace(",", " "))
        L.append("  Pourcentage et ETA : disponibles après la fin de l'inventaire (total encore inconnu)")
    elif stage == "AUDIT_CATALOGUE_SAFE":
        fait = int(st.get("scan_catalog_partitions_faites") or 0)
        total = int(st.get("scan_catalog_partitions_total") or 0)
        lignes = int(st.get("scan_catalog_lignes") or 0)
        L.append(f"  Vérification du catalogue SAFE : {fait:,}/{total:,} partitions ; "
                 f"{lignes:,} lignes validées".replace(",", " "))
        L.append("  Chaque partition et l'empreinte globale sont contrôlées en flux ; aucune promotion de donnée.")
    elif stage == "AUDIT_MAGASINS":
        magasin = str(st.get("scan_magasin") or "magasin de données")
        fichiers = int(st.get("scan_magasin_fichiers") or 0)
        dossiers = int(st.get("scan_magasin_dossiers") or 0)
        L.append(f"  Inventaire physique : {magasin}")
        L.append(f"  {fichiers:,} fichier(s) et {dossiers:,} dossier(s) parcourus".replace(",", " "))
        if magasin.endswith("/local"):
            L.append("  Rapprochement des shards du coffre avec tous les index et tailles")
    elif compression and not termine:
        pct_comp = st.get("compression_pct_estime")
        if isinstance(pct_comp, (int, float)):
            L.append(f"  Progression compression + vérification : {barre(pct_comp)} {pct_comp:5.1f}% estimés")
        else:
            L.append("  Progression compression + vérification : mesure des premiers fichiers")
        faits = int(st.get("compression_faits") or 0)
        total_fichiers = int(st.get("compression_candidats") or 0)
        L.append(f"  Compression : {faits:,}/{total_fichiers:,} fichiers terminés".replace(",", " "))
        traites = int(st.get("compression_octets_traites") or 0)
        total_comp = int(st.get("compression_octets_total") or 0)
        if total_comp:
            L.append(f"  Volume source traité : {_fmt_volume(traites)} / {_fmt_volume(total_comp)}"
                     " (fichiers terminés)")
        compresse = int(st.get("compression_octets_compressees") or 0)
        if compresse:
            L.append(f"  Volume compressé confirmé et vérifié : {_fmt_volume(compresse)}")
        actifs = st.get("compression_actifs")
        if isinstance(actifs, list) and actifs:
            apercu = ", ".join(str(x) for x in actifs[:3])
            suffixe = f" (+{len(actifs) - 3})" if len(actifs) > 3 else ""
            L.append(f"  Fichiers actifs : {apercu}{suffixe}")
        en_traitement = int(st.get("compression_en_traitement") or 0)
        L.append(f"  Fichiers actuellement traités : {en_traitement}")
        debit_comp = st.get("compression_debit_mo_s")
        if isinstance(debit_comp, (int, float)):
            L.append(f"  Débit de travail estimé : {float(debit_comp):.1f} Mo-traitement/s")
    elif stage == "AUDIT_RECENSEMENT_LOCAL":
        entrees = int(st.get("scan_entrees_vues") or 0)
        donnees = int(st.get("scan_donnees_trouvees") or 0)
        dossiers = int(st.get("scan_dossiers_vus") or 0)
        controles = int(st.get("scan_fichiers_controle") or 0)
        liens = int(st.get("scan_liens_non_suivis") or 0)
        chemin = str(st.get("scan_chemin") or ".")
        L.append("  Étape : inventaire du dépôt local")
        L.append(f"  Parcours observé : {entrees:,} entrées ; {donnees:,} fichiers de données ; "
                 f"{dossiers:,} dossiers".replace(",", " "))
        L.append(f"  Fichiers de contrôle séparés : {controles:,} ; liens non suivis : {liens:,}".
                 replace(",", " "))
        L.append(f"  Dossier en cours : {chemin if len(chemin) <= 88 else '…' + chemin[-87:]}")
        L.append("  ETA non calculée : total d’entrées inconnu avant la fin du parcours")
    elif stage == "SCAN":
        pass  # le volume total est inconnu jusqu'à la fin de l'inventaire
    else:
        pct_lot = pct_confirme if stage == "CERTIFICATION" else pct
        nom_avancement = "Progression confirmée du lot" if stage == "CERTIFICATION" else "Avancement"
        L.append(f"  {nom_avancement} : {barre(pct_lot)} {pct_lot:5.1f}%")
        pct_fichier = st.get("fichier_pct")
        if stage == "CERTIFICATION" and isinstance(pct_fichier, (int, float)):
            L.append(f"  Fichier courant : {barre(pct_fichier, 20)} {float(pct_fichier):4.1f}% "
                     f"({st.get('fichier_phase') or 'phase en cours'})")
    # 7/12/2026 : fichiers, volumes et fichier courant appartiennent au scellement des fichiers ; pendant
    # l'étape des ticks ce sont des restes du statut fusionné, jamais affichés comme actuels.
    if stage != "VERIFICATION_TICKS":
        if n:
            L.append(f"  Fichiers : {i}/{n}")
        fich = str(st.get("fichier") or "")
        if fich and not termine:
            L.append(f"  En cours : {fich}")
        of, ot = float(st.get("octets_faits") or 0), float(st.get("octets_total") or 0)
        if ot and not compression:
            L.append(f"  Volume source confirmé : {_fmt_volume(of)} / {_fmt_volume(ot)}"
                     " (fichiers terminés)")
        octets_estimes = st.get("octets_estimes_faits")
        if isinstance(octets_estimes, (int, float)) and ot:
            L.append(f"  Volume estimé avec fichier courant : {_fmt_volume(octets_estimes)} / {_fmt_volume(ot)}")
        fichier_lus = st.get("fichier_octets_lus")
        fichier_total = st.get("fichier_octets_total")
        if isinstance(fichier_lus, (int, float)):
            detail = f"  Fichier courant lu : {_fmt_volume(fichier_lus)}"
            if isinstance(fichier_total, (int, float)) and fichier_total > 0:
                detail += f" / {_fmt_volume(fichier_total)} ({min(100.0, fichier_lus / fichier_total * 100):.1f}%)"
            phase_fichier = str(st.get("fichier_phase") or "").strip()
            if phase_fichier:
                detail += f" — {phase_fichier}"
            L.append(detail)
    if lecture_processus and isinstance(lecture_processus.get("read_mo_s"), (int, float)):
        L.append(f"  Lecture disque ({lecture_processus.get('io_scope', 'certificateur')}) : "
                 f"{lecture_processus['read_mo_s']:.1f} Mo/s"
                 f" (fenêtre {lecture_processus.get('window_s', 0):.0f}s, PID {lecture_processus.get('pid')})")
        L.append(f"  Compteur E/S des processus actifs : {_fmt_volume(lecture_processus.get('read_bytes', 0))}")
    if lecture_processus and isinstance(lecture_processus.get("cpu_percent"), (int, float)):
        L.append(f"  Activité CPU observée : {lecture_processus['cpu_percent']:.0f}% d'un cœur"
                 f" (fenêtre {lecture_processus.get('cpu_window_s', 0):.0f}s, "
                 f"{lecture_processus.get('process_count', 1)} processus)")
    if lecture_processus and isinstance(lecture_processus.get("started_unix"), (int, float)):
        duree_processus = max(0.0, maintenant_ms / 1000.0 - lecture_processus["started_unix"])
        L.append(f"  Durée du processus : {_fmt_duree(duree_processus)}")
    debit_fichier = st.get("fichier_debit_mo_s")
    if isinstance(debit_fichier, (int, float)) and not termine:
        L.append(f"  Débit JSONL du fichier courant : {float(debit_fichier):.1f} Mo/s"
                 " (octets décompressés lus)")
    if progression_lot and isinstance(progression_lot.get("mo_s"), (int, float)):
        debit_confirme = float(progression_lot["mo_s"])
        fenetre = float(progression_lot.get("window_s") or 0.0)
        if progression_lot.get("stage") == "CERTIFICATION":
            L.append(f"  Débit confirmé des fichiers terminés : {debit_confirme:.1f} Mo/s "
                     f"(fenêtre {fenetre:.0f}s)")
        else:
            L.append(f"  Débit confirmé des fichiers compressés/traités : {debit_confirme:.1f} Mo/s "
                     f"(fenêtre {fenetre:.0f}s)")
        if int(progression_lot.get("nouveaux_octets") or 0) == 0:
            L.append("  Aucun fichier terminé dans cette fenêtre; le travail CPU/disque reste affiché séparément.")
    lignes_fichier = st.get("fichier_lignes_lues")
    # 7/12/2026 : le statut live est FUSIONNÉ ; pendant les ticks, les restes du scellement (débit, ETA, mémoire,
    # lignes, dernière progression) ne sont jamais affichés comme s'ils étaient d'aujourd'hui.
    ticks = stage == "VERIFICATION_TICKS"
    if isinstance(lignes_fichier, int) and not termine and not ticks:
        L.append(f"  Lignes lues dans le fichier courant : {lignes_fichier:,}".replace(",", " "))
    # 3/12/2026 : le certificateur a pris 25 Go sans que rien ne le montre. Il publie désormais ce que ses deux listes
    # anti-doublons occupent (bornées : elles cèdent la mémoire à la machine) ; on le dit pendant la certification.
    memoire_identites, memoire_contenus = st.get("memoire_identites_mo"), st.get("memoire_contenus_mo")
    if (not termine and not ticks and isinstance(memoire_identites, (int, float)) and isinstance(memoire_contenus, (int, float))
            and not isinstance(memoire_identites, bool) and not isinstance(memoire_contenus, bool)):
        L.append(f"  Mémoire de ses listes anti-doublons : {memoire_identites + memoire_contenus:.0f} Mo "
                 f"(identités {memoire_identites:.0f} Mo, contenus du coffre {memoire_contenus:.0f} Mo)")
    deb = float(st.get("debit_mo_s") or 0.0)
    if deb and not termine and not ticks:
        L.append(f"  Débit moyen estimé du lot : {deb:.1f} Mo/s")
    if not termine:
        eta_brut = max(0.0, float(st.get("eta_s") or 0.0))
        eta_mesure_ms = st.get("eta_updated_ms")
        age_eta = (max(0.0, (maintenant_ms - float(eta_mesure_ms)) / 1000.0)
                   if isinstance(eta_mesure_ms, (int, float)) else age_s)
        eta_restant = max(0.0, eta_brut - age_eta)
        if not (certificateur_actif is True or age_s <= PERIME_S):
            L.append("  ETA estimée : indisponible (certificateur non actif ou état non vérifié)")
        elif ticks:
            pass  # ETA déjà dite inconnue avec les compteurs des ticks
        elif eta_brut:
            if eta_brut and age_eta >= eta_brut:
                L.append("  ETA estimée : projection dépassée — attente de la prochaine mesure")
            else:
                L.append(f"  ETA estimée : ~{_fmt_duree(eta_restant)} (décompte depuis la dernière mesure)")
        elif stage == "AUDIT_RECENSEMENT_LOCAL":
            pass  # ETA inconnue déjà indiquée avec les compteurs du parcours
        elif stage in ("SCAN", "COMPRESSION_SCAN"):
            L.append("  ETA estimée : indisponible pendant l'inventaire (volume total inconnu)")
        else:
            L.append("  ETA estimée : en attente d'une mesure de débit")
        progression_ms = st.get("progression_ms")
        if isinstance(progression_ms, (int, float)) and not ticks:
            age_progression = max(0.0, (maintenant_ms - float(progression_ms)) / 1000.0)
            L.append(f"  Dernière progression mesurée : il y a {_fmt_duree(age_progression)}")
        elif isinstance(st.get("updated_ms"), (int, float)) and not termine:
            age_statut = max(0.0, (maintenant_ms - float(st["updated_ms"])) / 1000.0)
            L.append(f"  Dernier point enregistré par cette version : il y a {_fmt_duree(age_statut)}")
        L.append(f"  Dernier battement du suivi : il y a {_fmt_duree(age_s)}")
    resume = st.get("resume")
    if termine and isinstance(resume, dict):
        L.append("  " + "-" * 60)
        gard = resume.get("deposes")
        if callable(gard):  # robustesse si jamais un objet non sérialisé
            gard = None
        L.append(f"  Gardees coffre : {resume.get('deposes', resume.get('entrees', '?'))}"
                 f"  |  ecartees : {resume.get('quarantaine', '?')}"
                 f"  |  doublons : {resume.get('doublons', '?')}")
    L.append("  " + "-" * 60)
    L.extend(lignes_couverture(couverture, maintenant_ms, passage_en_cours=passage_en_cours))
    L.extend(lignes_du_plan(plan))
    L.append("=" * 64)
    L.append("  q = quitter")
    return L


#: 9/12/2026 : la console du Certificateur reste ouverte sur son « Appuyez sur une touche » ; la fenêtre conclut au
#: passage fini après UNE MINUTE sans aucune étape (jamais pendant le court temps entre deux étapes).
CALME_FIN_S = 60.0


def compter_calme(calme: int, *, st: dict | None, certificateur_actif: bool | None, etape: dict | None) -> int:
    """Cycles consécutifs où le dernier état est terminé, le Certificateur inactif et aucune étape ne tourne."""
    if isinstance(st, dict) and st.get("termine") and certificateur_actif is not True and etape is None:
        return calme + 1
    return 0


def passage_fini_pour_la_fenetre(calme: int, *, intervalle: float) -> bool:
    return calme * max(0.2, float(intervalle)) >= CALME_FIN_S


def _console_occupee(pid: int | None) -> bool:
    """La console suivie a-t-elle un descendant au travail (autre que les consoles et cette fenêtre de suivi) ?
    Une étape lancée plus profondément qu'un enfant direct compte aussi. En cas de doute : occupée."""
    if pid is None:
        return False
    try:
        import psutil

        moi = psutil.Process()
        a_ignorer = {moi.pid, *(a.pid for a in moi.parents())}
        for d in psutil.Process(int(pid)).children(recursive=True):
            with contextlib.suppress(Exception):
                if d.pid not in a_ignorer and d.name().lower() != "conhost.exe":
                    return True
        return False
    except Exception:  # noqa: BLE001 - sans moyen de le savoir, on ne conclut pas à la fin
        return True


def _quitter_demande(duree: float) -> bool:
    try:
        import msvcrt
    except ImportError:
        time.sleep(duree)
        return False
    fin = time.time() + duree
    while time.time() < fin:
        if msvcrt.kbhit() and msvcrt.getch() in (b"q", b"Q"):
            return True
        time.sleep(0.05)
    return False


def _processus_vivant(pid: int) -> bool:
    try:
        import psutil

        return psutil.pid_exists(int(pid))
    except Exception:  # noqa: BLE001 - sans moyen de le savoir, on le croit vivant (la fenêtre reste, « q » la ferme)
        return True


#: 7/12/2026 (« Aucun écran ne doit bug ») : nom lisible de chaque programme lancé par la console du Certificateur.
LIBELLES_ETAPES = {
    "rattrapage_complet.py": "Rattrapage (réparations)",
    "coffre_donnees_externes.py": "Données externes",
    "reparer_quarantaine.py": "Réparation de la quarantaine",
    "prouver_scellement.py": "Preuves de scellement",
    "certif_publication.py": "Publication : gardes",
    "alina_git_code_sync.py": "Publication du code",
    "sync_complete_clone.py": "AlinaSync : synchronisation du clone",
    "telecharger_fills_lanes_github.py": "AlinaSync : fills du cloud",
    "telecharger_l2_lanes_github.py": "AlinaSync : carnets du cloud",
    "telecharger_explorer_github.py": "AlinaSync : explorateur du cloud",
    "telecharger_lanes_certifiees_github.py": "AlinaSync : lanes certifiées du cloud",
    "enrichir_fills.py": "AlinaSync : enrichissement des fills",
    "copy_vault_safe_bridge.py": "AlinaSync : pont SAFE vers le labo",
    "sceller_coffre_local.py": "Scellement",
    "archiver_tapes.py": "Archivage et compression des sessions",
    "bilan_certificateur.py": "Bilan du passage",
}
#: Ces étapes publient leur propre avancement (SUIVI_COFFRE.json, rattrapage_progression.json).
PUBLIENT_LEUR_ETAT = frozenset({"sceller_coffre_local.py", "rattrapage_complet.py"})


def _enfants_python(pid: int) -> list[tuple[int, list[str], float]]:
    import psutil

    enfants = []
    for e in psutil.Process(int(pid)).children(recursive=False):
        with contextlib.suppress(Exception):
            if e.name().lower() == "python.exe":
                enfants.append((e.pid, e.cmdline(), e.create_time()))
    return enfants


def etape_du_passage(pid: int | None, *, enfants: list | None = None) -> dict | None:
    """Le dernier programme Python lancé par la console du Certificateur ``pid`` : son script, depuis quand. Un
    programme inconnu est montré par son nom, jamais caché. None si rien ne tourne ou si on ne peut pas le savoir."""
    if pid is None:
        return None
    try:
        liste = enfants if enfants is not None else _enfants_python(pid)
    except Exception:  # noqa: BLE001 - sans moyen de le savoir : l'écran garde son affichage habituel
        return None
    candidats = []
    for p, ligne, cree in liste:
        script = next((Path(str(x)).name for x in ligne if str(x).lower().endswith(".py")), None)
        if script and script != "suivi_coffre.py":
            candidats.append((float(cree), int(p), script))
    if not candidats:
        return None
    cree, p, script = max(candidats)
    return {"script": script, "pid": p, "depuis_ms": int(cree * 1000), "libelle": LIBELLES_ETAPES.get(script, script)}


def _passage_certificateur() -> int | None:
    """Fenêtre ouverte à la main : la console du Certificateur, si elle tourne."""
    try:
        import psutil

        for proc in psutil.process_iter(["name", "cmdline"]):
            with contextlib.suppress(Exception):
                if (proc.info["name"] or "").lower() == "cmd.exe" and \
                        "certificateur coffre fort.cmd" in " ".join(proc.info["cmdline"] or []).lower():
                    return int(proc.pid)
    except Exception:  # noqa: BLE001
        return None
    return None


def passage_a_suivre() -> int | None:
    """La console du lanceur qui a ouvert cette fenêtre : le premier ancêtre ``cmd.exe`` qui n'est pas celle du suivi
    lui-même. C'est le Certificateur, qu'il ait été lancé directement ou par un renvoi (RATTRAPAGE.cmd,
    COFFRE_DONNEES_EXTERNES.cmd, CERTIFIER_EN_CONTINU.cmd : même console). None si on ne peut pas le savoir."""
    try:
        import psutil

        for ancetre in psutil.Process().parents():
            with contextlib.suppress(Exception):
                if ancetre.name().lower() == "cmd.exe" and "suivi_coffre" not in " ".join(ancetre.cmdline()).lower():
                    return int(ancetre.pid)
    except Exception:  # noqa: BLE001 - sans psutil : suivi ordinaire
        return None
    return None


def boucle(chemin: Path, *, intervalle: float = 1.0, racine: Path | None = None, pid_suivi: int | None = None) -> int:
    """5/12/2026 (« jamais d'orphelin ») : ouverte par le Certificateur (``pid_suivi``), la fenêtre suit le PASSAGE entier
    et se ferme quelques secondes après sa fin ; un ancien « terminé » du scellement précédent ne la ferme plus pendant
    le rattrapage du passage en cours. Ouverte à la main, elle garde sa règle : fin du scellement, ou « q »."""
    fin_affichee = 0
    # La racine du depot : le plan de tranches y est relu a chaque rafraichissement. C'est un
    # petit JSON, et le relire a chaque cycle le montre des que le certificateur l'a ecrit --
    # sans quoi il faudrait quitter et relancer le suivi pour le voir apparaitre.
    racine = Path(racine) if racine is not None else Path(__file__).resolve().parents[1]
    sonde = _SondeDebitLecture()
    sonde_progression = _SondeAvancementStatut()
    calme = 0
    while True:
        st = lire_statut(chemin)
        plan = lire_le_plan(racine)
        couverture = lire_couverture(racine)
        rattrapage_progression = lire_rattrapage_progression(racine)
        rattrapage_taches = lire_etat_taches_rattrapage(
            racine, pid_rattrapage=(rattrapage_progression or {}).get("pid"))
        certificateur_actif, io_brut = _inspecter_processus_verrou(racine)
        console = pid_suivi if pid_suivi is not None else _passage_certificateur()
        etape = etape_du_passage(console)
        occupee = etape is not None or _console_occupee(console)
        calme = compter_calme(calme, st=st, certificateur_actif=certificateur_actif,
                              etape=etape if etape is not None else ({"script": "?"} if occupee else None))
        passage_fini = passage_fini_pour_la_fenetre(calme, intervalle=intervalle)
        lecture = sonde.actualiser(io_brut)
        progression = sonde_progression.actualiser(st)
        os.system("cls" if os.name == "nt" else "clear")
        print("\n".join(rendre(st, maintenant_ms=time.time() * 1000, plan=plan,
                              certificateur_actif=certificateur_actif,
                              lecture_processus=lecture, progression_lot=progression,
                              couverture=couverture,
                              rattrapage_progression=rattrapage_progression,
                              rattrapage_taches=rattrapage_taches,
                              etape_en_cours=etape, passage_fini=passage_fini)),
              flush=True)
        # Une fois terminé, on garde l'écran quelques cycles puis on sort.
        if pid_suivi is not None:
            if (not _processus_vivant(pid_suivi) or passage_fini) and certificateur_actif is not True:
                fin_affichee += 1
                if fin_affichee >= 3:
                    return 0
            else:
                fin_affichee = 0
        elif st and st.get("termine") and certificateur_actif is not True:
            fin_affichee += 1
            if fin_affichee >= 5:
                return 0
        else:
            fin_affichee = 0
        if _quitter_demande(intervalle):
            return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--statut", default=str(STATUT), help="chemin du SUIVI_COFFRE.json")
    ap.add_argument("--intervalle", type=float, default=1.0)
    ap.add_argument("--suivre-le-passage", action="store_true",
                    help="ouverte par le Certificateur : se ferme d'elle-même quand le passage est fini")
    a = ap.parse_args(argv)
    pid_suivi = passage_a_suivre() if a.suivre_le_passage else None
    try:
        if os.name == "nt":
            with contextlib.suppress(AttributeError, OSError):
                ctypes.windll.kernel32.SetConsoleTitleW("ALINA - SUIVI COFFRE EN DIRECT")
        return boucle(Path(a.statut), intervalle=max(0.2, a.intervalle), pid_suivi=pid_suivi)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
