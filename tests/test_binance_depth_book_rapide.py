"""19/12/2026 (« Tout doit être ultra rapide, un code optimal ») : le carnet Binance du collecteur BBO, rendu rapide.

Mesure dans le processus vivant (piles lues sans le toucher, 45 s) : 30 % du temps de calcul du BBO dans
``binance_depth_book`` : à CHAQUE diff (≈ 450/s), ``publier`` triait tout le carnet deux fois et cherchait le meilleur
prix une dizaine de fois en parcourant tous les niveaux. Le BBO sature un cœur et jette des ticks.

Ce qui est vérifié ici : sur des milliers d'opérations au hasard (images, diffs, retraits du meilleur prix, DESYNC,
remplacement direct d'un côté), le carnet rapide rend EXACTEMENT ce que rendait l'ancien code, gardé ci-dessous mot
pour mot comme référence.
"""
from __future__ import annotations

import math
import random
from collections.abc import Iterable
from typing import Any

from hl_observer.collection import binance_depth_book as module
from hl_observer.collection.binance_depth_book import BinanceDepthBook


# ----------------------------------------------------------------- l'ancien code, mot pour mot (référence)
def _paires(niveaux: Iterable[Any]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for n in niveaux or ():
        try:
            p, q = float(n[0]), float(n[1])
        except (TypeError, ValueError, IndexError):
            continue
        if math.isfinite(p) and math.isfinite(q) and p > 0 and q >= 0:
            out.append((p, q))
    return out


class Reference:
    def __init__(self, *, futures: bool = False) -> None:
        self.futures = bool(futures)
        self.last_update_id: int | None = None
        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}
        self.desync: str | None = None
        self._diff_applique = False
        self.invalid_levels = 0

    def appliquer_snapshot(self, *, last_update_id: int, bids: Iterable[Any] = (), asks: Iterable[Any] = ()) -> None:
        self.last_update_id = int(last_update_id)
        raw_bids, raw_asks = list(bids or ()), list(asks or ())
        self.bids = {p: q for p, q in _paires(raw_bids) if q > 0}
        self.asks = {p: q for p, q in _paires(raw_asks) if q > 0}
        self.invalid_levels = (len(raw_bids) - len(self.bids)) + (len(raw_asks) - len(self.asks))
        self.desync = None
        self._diff_applique = False

    def appliquer_diff(self, *, U: int, u: int, pu: int | None = None,
                       bids: Iterable[Any] = (), asks: Iterable[Any] = ()) -> Any:
        if self.last_update_id is None:
            return (module.SNAPSHOT_REQUIS, None, None)
        if self.desync:
            return (module.DESYNC, self.desync, self.last_update_id)
        U, u = int(U), int(u)
        if u <= self.last_update_id:
            return (module.IGNORE_ANTERIEUR, None, self.last_update_id)
        if not self._diff_applique:
            if not (U <= self.last_update_id + 1 <= u):  # noqa: SIM300 (ancien code, mot pour mot)
                self.desync = f"PREMIER_HORS_BORNE U={U} u={u} snapshot={self.last_update_id}"
                return (module.DESYNC_PREMIER, self.desync, self.last_update_id)
        else:
            attendu = self.last_update_id + 1
            if self.futures and pu is not None:
                if int(pu) != self.last_update_id:
                    self.desync = f"PU_DISCONTINU pu={pu} u_precedent={self.last_update_id}"
                    return (module.DESYNC_GAP, self.desync, self.last_update_id)
            elif U != attendu:  # noqa: SIM300 (ancien code, mot pour mot)
                self.desync = f"GAP U={U} attendu={attendu}"
                return (module.DESYNC_GAP, self.desync, self.last_update_id)
        for cote, updates in ((self.bids, bids), (self.asks, asks)):
            for p, q in _paires(updates):
                if q == 0:
                    cote.pop(p, None)
                else:
                    cote[p] = q
        self.last_update_id = u
        self._diff_applique = True
        return (module.APPLIQUE, None, self.last_update_id)

    def best_bid(self) -> float | None:
        return max(self.bids) if (self.bids and not self.desync) else None

    def best_ask(self) -> float | None:
        return min(self.asks) if (self.asks and not self.desync) else None

    def mid(self) -> float | None:
        bb, ba = self.best_bid(), self.best_ask()
        return round((bb + ba) / 2.0, 12) if (bb is not None and ba is not None) else None

    def exploitable(self) -> bool:
        bid, ask = self.best_bid(), self.best_ask()
        return (self.last_update_id is not None and self.desync is None and bid is not None and ask is not None
                and bid < ask)

    def snapshot(self, depth: int = 10) -> dict[str, Any]:
        bids = sorted(self.bids.items(), key=lambda kv: kv[0], reverse=True)[:depth]
        asks = sorted(self.asks.items(), key=lambda kv: kv[0])[:depth]
        return {
            "schema_version": module.SCHEMA_VERSION,
            "exploitable": self.exploitable(),
            "desync": self.desync,
            "last_update_id": self.last_update_id,
            "bids": [[p, q] for p, q in bids],
            "asks": [[p, q] for p, q in asks],
            "invalid_levels": self.invalid_levels,
            "best_bid": self.best_bid(), "best_ask": self.best_ask(), "mid": self.mid(),
            "real_execution": False,
        }


# ----------------------------------------------------------------------------------------------- l'épreuve
def _niveaux(alea: random.Random, centre: float, cote: str, n: int) -> list[list[Any]]:
    sortie: list[list[Any]] = []
    for _ in range(n):
        ecart = alea.randint(0, 60) * 0.5
        prix = centre - ecart if cote == "bid" else centre + ecart
        qte = alea.choice([0, 0, 1.5, 2.0, 0.001, 7.25, "3.5", "0", "x", float("nan"), -1.0])
        if alea.random() < 0.03:
            sortie.append(["bad"])
        else:
            sortie.append([f"{prix:.2f}" if alea.random() < 0.5 else prix, qte])
    return sortie


def _etat(livre: Any, profondeur: int) -> tuple:
    image = livre.snapshot(profondeur)
    return (livre.best_bid(), livre.best_ask(), livre.mid(), livre.exploitable(), list(image.items()),
            [type(v) for v in image.values()], livre.last_update_id, livre.desync, dict(livre.bids),
            dict(livre.asks), livre.invalid_levels)


def test_le_carnet_rapide_rend_exactement_ce_que_rendait_l_ancien_code() -> None:
    for graine in range(40):
        alea = random.Random(graine)
        futures = graine % 2 == 0
        rapide, ref = BinanceDepthBook(futures=futures), Reference(futures=futures)
        centre, u = 100.0, 1_000
        for _pas in range(400):
            choix = alea.random()
            if choix < 0.06:
                kw = dict(last_update_id=u, bids=_niveaux(alea, centre, "bid", 30), asks=_niveaux(alea, centre, "ask", 30))
                rapide.appliquer_snapshot(**kw)
                ref.appliquer_snapshot(**kw)
            elif choix < 0.08:                      # côté remplacé directement (identité changée)
                nouveau = {centre - 3.0: 1.0, centre - 1.5: 2.0}
                rapide.bids, ref.bids = dict(nouveau), dict(nouveau)
            else:
                saut = 1 if alea.random() > 0.02 else alea.choice([0, 2, -5])
                U = u + saut if alea.random() > 0.05 else u - 3
                u_fin = U + alea.randint(0, 3)
                pu = u if alea.random() > 0.02 else u - 1
                bids = _niveaux(alea, centre, "bid", alea.randint(0, 6))
                asks = _niveaux(alea, centre, "ask", alea.randint(0, 6))
                if alea.random() < 0.2 and rapide.bids:          # retirer le meilleur prix exprès
                    bids.append([max(rapide.bids), 0])
                if alea.random() < 0.2 and rapide.asks:
                    asks.append([min(rapide.asks), "0"])
                r = rapide.appliquer_diff(U=U, u=u_fin, pu=pu, bids=bids, asks=asks)
                attendu = ref.appliquer_diff(U=U, u=u_fin, pu=pu, bids=bids, asks=asks)
                assert (r.status, r.detail, r.last_update_id) == attendu
                if r.status == module.APPLIQUE:
                    u = u_fin
                centre += alea.choice([-0.5, 0.0, 0.5])
            for profondeur in (10, 1, 0, -1, 3, 500):
                assert _etat(rapide, profondeur) == _etat(ref, profondeur), (graine, _pas, profondeur)


class _CoteCompte(dict):
    """Un côté du carnet qui compte chaque parcours complet (itération, items, keys, values)."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.parcours = 0

    def __iter__(self):  # type: ignore[override]
        self.parcours += 1
        return super().__iter__()

    def items(self):  # type: ignore[override]
        self.parcours += 1
        return super().items()

    def keys(self):  # type: ignore[override]
        self.parcours += 1
        return super().keys()

    def values(self):  # type: ignore[override]
        self.parcours += 1
        return super().values()


def test_une_publication_ne_parcourt_chaque_cote_du_carnet_qu_une_seule_fois() -> None:
    from hl_observer.collection.binance_depth_orchestrator import BinanceDepthOrchestrator

    orch = BinanceDepthOrchestrator(futures=True)
    orch.sur_snapshot(last_update_id=1, bids=[[100 - i * 0.01, 1.0] for i in range(1000)],
                      asks=[[100.01 + i * 0.01, 1.0] for i in range(1000)])
    attendu = orch.publier(10)
    orch.book.bids, orch.book.asks = _CoteCompte(orch.book.bids), _CoteCompte(orch.book.asks)
    publication = orch.publier(10)
    assert list(publication.items()) == list(attendu.items())
    assert (orch.book.bids.parcours, orch.book.asks.parcours) == (1, 1)


def test_un_carnet_croise_publie_non_exploitable_et_demande_une_nouvelle_image() -> None:
    from hl_observer.collection.binance_depth_orchestrator import BinanceDepthOrchestrator

    for bids, asks in (([["101", "1"]], [["100", "1"]]), ([["100", "1"]], [["100", "1"]]), ([["99", "1"]], [])):
        orch = BinanceDepthOrchestrator(futures=True)
        orch.sur_snapshot(last_update_id=5, bids=bids, asks=asks)
        assert orch.needs_snapshot is False                   # l'image est posée, rien d'autre ne la redemande
        publication = orch.publier(10)
        assert publication["exploitable"] is False
        assert publication["quality"] == "DESYNC"
        assert publication["needs_resnapshot"] is True
        assert publication["needs_resnapshot"] == orch.besoin_resnapshot()


def test_un_carnet_vide_ou_desync_ne_publie_aucun_meilleur_prix() -> None:
    livre = BinanceDepthBook()
    assert livre.best_bid() is None and livre.best_ask() is None and not livre.exploitable()
    livre.appliquer_snapshot(last_update_id=10, bids=[["99", "1"]], asks=[["101", "1"]])
    assert livre.best_bid() == 99.0 and livre.best_ask() == 101.0 and livre.exploitable()
    livre.appliquer_diff(U=50, u=60)
    assert livre.desync and livre.best_bid() is None and livre.snapshot()["exploitable"] is False
