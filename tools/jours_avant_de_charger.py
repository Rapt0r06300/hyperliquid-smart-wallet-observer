"""AVANT DE CHARGER LE CORPUS : un juge a-t-il assez de jours ? (Grok Bot, tâche F, 15/12/2026)

PAPER / lecture seule : ne lit que les MANIFESTES des tranches préparées (et, par défaut, vérifie leurs empreintes
comme la phase 2 le ferait), jamais une ligne de métaordre, jamais une bougie, jamais un carnet en mémoire.

Le principe est un PLAFOND, pas une estimation :
- chaque tranche préparée écrit dans son manifeste ``signal_ts_min_ms`` et ``signal_ts_max_ms`` (tous ses métaordres,
  donc un sur-ensemble des signaux causaux que le juge retient) ;
- le « jour » d'une ligne de juge est ``_jour(entree_ms)``, et l'entrée tombe toujours dans
  [signal + délai de copie ; signal + délai + retard maximal] (le code des mesures refuse au-delà) ;
- donc l'ensemble des jours réellement mesurés est INCLUS dans l'union, tranche par tranche, des jours UTC couverts
  par [min + délai ; max + délai + retard]. Son cardinal (borné par ``au_plus`` comme dans le juge) est un plafond.
Si ce plafond est sous le minimum, le juge AURAIT répondu TROP TOT : c'est certain, on le dit sans rien charger.
Sinon on ne conclut rien et le juge calcule exactement comme avant.

Tout ce qui sort de l'ordinaire (pas de tranche, manifeste sans bornes, bornes non entières) rend ``None`` : on ne
conclut pas, le chemin d'avant décide (et lève ses propres refus).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

JOUR_MS = 86_400_000
#: Une étape plus longue que ceci affiche une ligne de vie (étape, avancement, RAM), puis une toutes les N secondes.
LIGNE_DE_VIE_S = 20.0
#: Vérifier les empreintes des deux rubans de chaque tranche, comme ``charger_tranches_preparees`` : un corpus modifié
#: lève alors la même ``TranchePreparéeInvalide`` qu'avant au lieu d'être déclaré TROP TOT. Coût : lire les fichiers
#: pour les hacher (entrées-sorties), sans rien garder en mémoire.
VERIFIER_LES_EMPREINTES = True


def _jour(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%d")


def jours_couverts(debut_ms: int, fin_ms: int) -> list[str]:
    """Les jours UTC touchés par l'intervalle fermé [debut_ms ; fin_ms]."""
    if fin_ms < debut_ms:
        return []
    premier, dernier = debut_ms // JOUR_MS, fin_ms // JOUR_MS
    return [_jour(j * JOUR_MS) for j in range(premier, dernier + 1)]


def plafond_des_jours(corpus: Path, *, a_partir_du: str, au_plus: int, entree_apres_signal_ms: tuple[int, int],
                      verifier: bool | None = None, dire: Callable[[str], None] | None = None) -> dict[str, Any] | None:
    """Plafond du nombre de jours de test que le juge pourrait trouver dans ``corpus``, lu dans les manifestes.

    ``entree_apres_signal_ms`` = (délai de copie, délai + retard maximal de l'entrée). Rend ``None`` quand on ne peut
    rien affirmer (le juge calcule alors comme avant)."""
    from hl_observer.backtesting import copy_vault_labo_deux_phases as P

    verifier = VERIFIER_LES_EMPREINTES if verifier is None else verifier
    if not corpus.is_dir():
        return None
    dossiers = sorted(p for p in corpus.iterdir() if p.is_dir())
    if not dossiers:
        return None
    avant, apres = entree_apres_signal_ms
    jours: set[str] = set()
    with ligne_de_vie("plafond des jours (manifestes)", total=len(dossiers)) as vie:
        for rang, dossier in enumerate(dossiers, 1):
            manifeste = (P.verifier_tranche_preparee(dossier) if verifier
                         else P._manifeste_de_tranche(dossier / P.MANIFESTE))
            n, bas, haut = manifeste.get("metaordres"), manifeste.get("signal_ts_min_ms"), manifeste.get("signal_ts_max_ms")
            if type(n) is not int:
                return None
            if n == 0:
                vie.avancer(rang)
                continue
            if type(bas) is not int or type(haut) is not int or haut < bas:
                return None
            jours.update(j for j in jours_couverts(bas + avant, haut + apres) if j >= a_partir_du)
            vie.avancer(rang)
    retenus = sorted(jours)[:int(au_plus)]
    if dire is not None:
        dire(f"plafond lu dans {len(dossiers)} manifestes : au plus {len(retenus)} jour(s) de test a partir du {a_partir_du}")
    return {"plafond": len(retenus), "jours_possibles": retenus, "tranches": len(dossiers)}


def trop_tot_certain(corpus: Path, *, minimum: int, **options: Any) -> dict[str, Any] | None:
    """Le plafond si, à coup sûr, le juge répondrait TROP TOT ; ``None`` s'il faut calculer."""
    plafond = plafond_des_jours(corpus, **options)
    return plafond if plafond is not None and plafond["plafond"] < int(minimum) else None


# ----------------------------------------------------------------------------------------------- ligne de vie

def memoire_go(pid: int | None = None) -> float | None:
    """Mémoire résidente du processus (Go), ou None si on ne sait pas la lire. psutil, sinon /proc."""
    with contextlib.suppress(Exception):
        import psutil

        return psutil.Process(pid or os.getpid()).memory_info().rss / 1e9
    with contextlib.suppress(Exception):
        for ligne in Path(f"/proc/{pid or os.getpid()}/status").read_text().splitlines():
            if ligne.startswith("VmRSS:"):
                return int(ligne.split()[1]) * 1024 / 1e9
    return None


class _Vie:
    def __init__(self, etape: str, total: int | None, periode_s: float, ecrire: Callable[[str], None]) -> None:
        self.etape, self.total, self.fait = etape, total, 0
        self.debut = time.monotonic()
        self._periode, self._ecrire, self._fin = periode_s, ecrire, threading.Event()
        self.lignes = 0

    def avancer(self, fait: int, total: int | None = None) -> None:
        self.fait = fait
        if total is not None:
            self.total = total

    def texte(self) -> str:
        avancement = f"{self.fait:,}" + (f"/{self.total:,} ({self.fait / self.total:.0%})" if self.total else "")
        ram = memoire_go()
        return (f"  [vie {time.strftime('%H:%M:%S')}] {self.etape} : {avancement} | {time.monotonic() - self.debut:.0f} s"
                f" | RAM {'?' if ram is None else f'{ram:.2f} Go'}")

    def _battre(self) -> None:
        while not self._fin.wait(self._periode):
            with contextlib.suppress(Exception):   # une ligne de vie n'arrête jamais le calcul
                self._ecrire(self.texte())
                self.lignes += 1


@contextlib.contextmanager
def ligne_de_vie(etape: str, *, total: int | None = None, periode_s: float | None = None,
                 ecrire: Callable[[str], None] | None = None):
    """Pendant le bloc, toutes les ``periode_s`` (20 s par défaut) : une ligne « étape, avancement, durée, RAM ».
    Une étape de moins de 20 s n'écrit rien. N'influence aucun résultat (fil séparé, lecture seule)."""
    vie = _Vie(etape, total, LIGNE_DE_VIE_S if periode_s is None else periode_s,
               ecrire or (lambda texte: print(texte, file=sys.stdout, flush=True)))
    fil = threading.Thread(target=vie._battre, name=f"vie:{etape}", daemon=True)
    fil.start()
    try:
        yield vie
    finally:
        vie._fin.set()
        fil.join(timeout=1.0)
