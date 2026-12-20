"""19/12/2026 — ``CacheDedup.neuf`` ne recopie plus tout le cache à chaque clé neuve.

Mesuré dans le BBO vivant (piles lues sans le toucher) : 5 % de son calcul sur UNE ligne, ``list(self._vus)[...]`` :
une fois plein (100 000 clés), chaque clé neuve recopiait les 100 000 clés pour n'en retirer qu'une. Le cache reste
le même : mêmes réponses, mêmes clés gardées dans le même ordre (comparé à l'ancien code, gardé mot pour mot).
"""
from __future__ import annotations

import random
import time

from hl_observer.collection.collecte_fiable import CacheDedup


class AncienCache:
    def __init__(self, maximum: int = 100_000) -> None:
        self.maximum = int(maximum)
        self._vus: dict[str, None] = {}

    def neuf(self, cle: str) -> bool:
        if cle in self._vus:
            return False
        self._vus[cle] = None
        if len(self._vus) > self.maximum:
            for vieux in list(self._vus)[: len(self._vus) - self.maximum]:
                self._vus.pop(vieux, None)
        return True


def test_le_cache_rapide_repond_et_garde_exactement_comme_l_ancien() -> None:
    for maximum in (0, 1, 2, 7, 50, -3):
        alea = random.Random(maximum)
        rapide, ancien = CacheDedup(maximum), AncienCache(maximum)
        for _ in range(3_000):
            cle = f"k{alea.randint(0, 120)}"
            assert rapide.neuf(cle) is ancien.neuf(cle)
            assert list(rapide._vus) == list(ancien._vus)


def test_une_cle_neuve_dans_un_cache_plein_ne_recopie_pas_tout_le_cache() -> None:
    cache = CacheDedup(100_000)
    for i in range(100_000):
        cache.neuf(f"plein-{i}")
    debut = time.perf_counter()
    for i in range(2_000):
        assert cache.neuf(f"neuve-{i}") is True
    duree = time.perf_counter() - debut
    assert len(cache._vus) == 100_000
    assert duree < 0.2, f"{duree:.3f} s pour 2 000 clés neuves (l'ancien code : ~1 ms par clé)"
