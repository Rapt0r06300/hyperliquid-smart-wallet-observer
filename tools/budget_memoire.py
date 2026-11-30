r"""Budget memoire declare et verifie par etude (« Labo » 33, 30/11/2026).

Chaque etude declare combien de memoire elle s'autorise. Un fil de surveillance releve le pic reel du processus toutes
les ``periode_s`` secondes. Si le pic depasse le budget, OU si la machine passe sous ``reserve_go`` de memoire libre
(les collecteurs passent avant), l'etude est arretee proprement : exception ``BudgetDepasse`` levee dans le fil
principal au prochain point de controle, jamais un fichier a moitie ecrit. Le pic est rendu pour etre ecrit dans le
resultat de l'etude.
"""
from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager


class BudgetDepasse(RuntimeError):
    pass


class Surveillance:
    def __init__(self, budget_go: float, reserve_go: float, periode_s: float, mesurer_rss, mesurer_libre):
        self.budget_go, self.reserve_go, self.periode_s = budget_go, reserve_go, periode_s
        self._rss, self._libre = mesurer_rss, mesurer_libre
        self.pic_go, self.motif = 0.0, None
        self._fin = threading.Event()
        self._fil = threading.Thread(target=self._veiller, daemon=True, name="budget-memoire")

    def _veiller(self) -> None:
        while not self._fin.is_set():
            rss, libre = self._rss(), self._libre()
            self.pic_go = max(self.pic_go, rss)
            if self.motif is None and rss > self.budget_go:
                self.motif = f"pic {rss:.2f} Go > budget declare {self.budget_go:.2f} Go"
            elif self.motif is None and libre < self.reserve_go:
                self.motif = f"plus que {libre:.2f} Go libres < reserve {self.reserve_go:.2f} Go (les collecteurs passent avant)"
            self._fin.wait(self.periode_s)

    def controle(self) -> None:
        """A appeler entre deux etapes de l'etude : leve ``BudgetDepasse`` si la surveillance a vu un depassement."""
        if self.motif:
            raise BudgetDepasse(self.motif)

    def bilan(self) -> dict:
        return {"budget_go": self.budget_go, "pic_go": round(self.pic_go, 3), "depasse": self.motif}


def _rss_go() -> float:
    import psutil

    return psutil.Process(os.getpid()).memory_info().rss / 1e9


def _libre_go() -> float:
    import psutil

    return psutil.virtual_memory().available / 1e9


@contextmanager
def budget(budget_go: float, *, reserve_go: float = 1.5, periode_s: float = 0.5, mesurer_rss=_rss_go, mesurer_libre=_libre_go):
    s = Surveillance(budget_go, reserve_go, periode_s, mesurer_rss, mesurer_libre)
    s._fil.start()
    try:
        yield s
        time.sleep(0)
        s.controle()
    finally:
        s._fin.set()
        s._fil.join(timeout=2 * periode_s + 1)
