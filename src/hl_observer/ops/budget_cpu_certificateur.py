"""Budget CPU du CERTIFICATEUR (5/12/2026) — pas celui des collecteurs (voir `budget_cpu.py`, inchangé).

DEMANDE DE FLORENT, le 5/12/2026 : « 6/8 cœur autorisé à hauteur de 60% de leur puissance », « Ça ne concerne pas
le collecteur seulement le certificateur », « Je pense que ça accélèrera le certificateur ».

MACHINE : Ryzen 7 5800X, 8 cœurs physiques, 16 processeurs logiques (2 par cœur).

CE QUE WINDOWS IMPOSE (un « job object », hérité par chaque processus de travail que le Certificateur ouvre) :
* **6 cœurs sur 8** — une affinité sur les processeurs logiques de 6 cœurs physiques, pris en HAUT (comme
  `budget_cpu.coeurs_autorises`) : les cœurs 0 et 1, que l'opérateur sent en premier, restent libres ;
* **100 % de leur puissance** (60 % jusqu au 5/12 19 h 46) — un plafond DUR : 6 cœurs = 75 % du processeur entier. Windows
  ne laisse jamais l'ensemble du Certificateur le dépasser, même un instant de pointe.

FAIL-CLOSED : si ce budget ne peut pas être posé (autre système, droit refusé…), l'appelant renonce au parallèle et
reprend le chemin d'avant, sur un seul cœur — jamais au-dessus de la limite.
"""
from __future__ import annotations

import ctypes
import os
import sys
from typing import Any

#: Florent, 5/12/2026 : 6 cœurs physiques sur 8, à 60 % de leur puissance.
#: Florent, 5/12/2026 à 19 h 46 : « Accélère tout », puis « 6 cœurs à 100 % » (machine mesurée inoccupée à 60 %) :
#: les 6 cœurs du haut à pleine puissance = 75 % de la machine ; les cœurs 0 et 1 restent libres (opérateur, collecteurs).
COEURS_AUTORISES = 6
PUISSANCE_AUTORISEE = 1.0

_JobObjectBasicLimitInformation = 2
_JobObjectCpuRateControlInformation = 15
_JOB_OBJECT_LIMIT_AFFINITY = 0x00000010
_JOB_OBJECT_CPU_RATE_CONTROL_ENABLE = 0x1
_JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP = 0x4
_RelationProcessorCore = 0

_etat: dict[str, Any] | None = None           # posé une fois par processus (le job ne se quitte pas)


def masques_des_coeurs_physiques() -> list[int]:
    """Le masque des processeurs logiques de chaque cœur PHYSIQUE, dans l'ordre de Windows."""
    if sys.platform != "win32":
        raise OSError("budget CPU du Certificateur : Windows seulement")

    class _Info(ctypes.Structure):
        _fields_ = [("ProcessorMask", ctypes.c_size_t), ("Relationship", ctypes.c_int),
                    ("Reserve", ctypes.c_ulonglong * 2)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    taille = ctypes.c_ulong(0)
    k32.GetLogicalProcessorInformation(None, ctypes.byref(taille))
    n = taille.value // ctypes.sizeof(_Info)
    if n <= 0:
        raise OSError(ctypes.get_last_error(), "GetLogicalProcessorInformation : taille")
    tableau = (_Info * n)()
    if not k32.GetLogicalProcessorInformation(tableau, ctypes.byref(taille)):
        raise OSError(ctypes.get_last_error(), "GetLogicalProcessorInformation")
    return [int(e.ProcessorMask) for e in tableau if e.Relationship == _RelationProcessorCore]


def plan(masques: list[int], *, total_logiques: int, coeurs: int = COEURS_AUTORISES,
         puissance: float = PUISSANCE_AUTORISEE) -> tuple[int, int]:
    """(masque d'affinité, plafond en centièmes de pour cent du processeur ENTIER) — calcul pur, testé à part."""
    if not masques or total_logiques <= 0:
        raise ValueError("aucun cœur décrit")
    retenus = sorted(masques, reverse=True)[: max(1, min(int(coeurs), len(masques)))]     # les cœurs du HAUT
    masque = 0
    for m in retenus:
        masque |= int(m)
    logiques = bin(masque).count("1")
    taux = int(round(10_000 * float(puissance) * logiques / int(total_logiques)))
    if not 1 <= taux <= 10_000:
        raise ValueError(f"plafond hors bornes : {taux}")
    return masque, taux


def borner_ce_processus() -> dict[str, Any]:
    """Place le processus courant (et tout ce qu'il lancera) dans un job : 6 cœurs, 60 %. Idempotent.
    Lève OSError si Windows refuse : l'appelant reste alors sur un seul cœur."""
    global _etat
    if _etat is not None:
        return dict(_etat)
    masques = masques_des_coeurs_physiques()
    total = sum(bin(m).count("1") for m in masques) or (os.cpu_count() or 1)
    masque, taux = plan(masques, total_logiques=total)

    class _Base(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", ctypes.c_ulong), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_ulong),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_ulong),
                    ("SchedulingClass", ctypes.c_ulong)]

    class _Taux(ctypes.Structure):
        _fields_ = [("ControlFlags", ctypes.c_ulong), ("CpuRate", ctypes.c_ulong)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = ctypes.c_void_p
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObject")
    base = _Base(LimitFlags=_JOB_OBJECT_LIMIT_AFFINITY, Affinity=masque)
    if not k32.SetInformationJobObject(job, _JobObjectBasicLimitInformation, ctypes.byref(base), ctypes.sizeof(base)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject (affinité)")
    plafond = _Taux(ControlFlags=_JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | _JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP,
                    CpuRate=taux)
    if not k32.SetInformationJobObject(job, _JobObjectCpuRateControlInformation, ctypes.byref(plafond),
                                       ctypes.sizeof(plafond)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject (plafond)")
    if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")
    _etat = {"job": int(job), "masque": masque, "processeurs_logiques": bin(masque).count("1"),
             "plafond_pour_cent_machine": taux / 100.0, "coeurs": COEURS_AUTORISES, "puissance": PUISSANCE_AUTORISEE}
    return dict(_etat)


__all__ = ["COEURS_AUTORISES", "PUISSANCE_AUTORISEE", "borner_ce_processus", "masques_des_coeurs_physiques", "plan"]
