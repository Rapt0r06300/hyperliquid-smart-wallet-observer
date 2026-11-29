"""Garde OVERSHOOT *live* pour le moteur paper (dernier fil du cliquet labo->moteur).

Relie le champion gelé par le labo (son ``overshoot_seuil_bps``) au flux de marché
RÉEL écrit par le collecteur asset_ctx (``runtime/data/asset_ctx_tape.jsonl`` :
une ligne par coin/snapshot, champs ``mark``/``oracle``). Au moment d'ouvrir une
copie, le moteur demande au garde si le coin est en débordement ; si oui, l'ouverture
est refusée.

GARDE-FOUS (identiques au reste du système paper) :
- Read-only : aucun ordre, aucune clé, aucune signature. Ne lit que des fichiers locaux.
- OFF par défaut : si le moteur n'a pas opté (``HL_APPLY_CHAMPION=1``) ou si aucun
  champion n'est déployé, le garde est INERTE et NE LIT MÊME PAS la tape (coût nul).
- Causal : réutilise ``overshoot_signal`` (dernier snapshot ``<= ts``, zéro look-ahead).
- Fail-open : toute erreur (fichier absent, corrompu) => garde inerte, jamais de blocage
  fantôme ni d'exception dans le chemin de décision.
"""
from __future__ import annotations

import json
import math
import time
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hl_observer.backtesting.copy_vault_local_lab import seuil_overshoot_champion
from hl_observer.backtesting.overshoot_signal import (
    OVERSHOOT_BPS_PLAUSIBLE_MAX,
    build_overshoot_index,
    copie_bloquee,
    overshoot_bps_at,
)

TAPE_REL = ("runtime", "data", "asset_ctx_tape.jsonl")
#: nb de lignes de queue à lire : >= nb de coins d'un snapshot (~235) pour couvrir
#: au moins le dernier snapshot complet. Marge large.
DERNIERES_LIGNES = 600
#: on ne reconstruit l'index qu'au plus toutes les N secondes (poll collecteur = 30 s).
TTL_S = 20.0
# Deux cycles du collecteur asset_ctx par défaut (30 s chacun). Au-delà, la mesure
# est trop ancienne pour autoriser une nouvelle entrée PAPER avec un garde actif.
MAX_CONTEXT_AGE_MS = 2 * 30_000
# Limite mémoire/d'E/S pour une queue anormalement volumineuse ou une ligne corrompue.
TAIL_CHUNK_BYTES = 64 * 1024
MAX_TAIL_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class GardeOvershootLive:
    """Décision overshoot live, immuable. ``seuil_bps is None`` => inerte."""

    seuil_bps: float | None = None
    index: dict[str, tuple[list[int], list[float]]] = field(default_factory=dict)

    def actif(self) -> bool:
        return self.seuil_bps is not None

    def bloque(self, coin: Any, ts_ms: int) -> tuple[bool, float | None]:
        """Renvoie (refus?, overshoot causal); une preuve manquante refuse l'entrée.

        Le garde inactif reste neutre. Quand il est activé par un champion vérifié,
        une mesure absente, invalide ou trop ancienne ne peut pas autoriser l'entrée.
        """
        if self.seuil_bps is None:
            return (False, None)
        try:
            if (not isinstance(ts_ms, int) or isinstance(ts_ms, bool) or ts_ms < 0
                    or not math.isfinite(float(self.seuil_bps)) or self.seuil_bps < 0):
                return (True, None)
            entry = self.index.get(str(coin or "").upper())
            if not entry:
                return (True, None)
            tss, _ovs = entry
            i = bisect_right(tss, ts_ms) - 1
            if i < 0 or i >= len(tss):
                return (True, None)
            age_ms = ts_ms - tss[i]
            if age_ms < 0 or age_ms > MAX_CONTEXT_AGE_MS:
                return (True, None)
            ov = overshoot_bps_at(self.index, coin, ts_ms)
            if ov is None or not math.isfinite(float(ov)):
                return (True, None)
            bloquer = copie_bloquee(self.index, coin, ts_ms, seuil_bps=self.seuil_bps)
            return (bool(bloquer), ov)
        except Exception:
            return (True, None)


_INERTE = GardeOvershootLive(seuil_bps=None, index={})
# cache module-level : racine_resolue -> (expire_monotonic_s, garde)
_cache: dict[str, tuple[float, GardeOvershootLive]] = {}


def _lire_tail_jsonl(chemin: Path, n: int) -> list[dict[str, Any]]:
    """Lit strictement la queue JSONL sans rescanner l'historique append-only.

    Une erreur ou une ligne invalide invalide toute la queue : le garde actif refusera
    alors l'entrée. La lecture arrière est bornée en mémoire et en octets.
    """
    if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
        return []
    try:
        if chemin.is_symlink() or not chemin.is_file():
            return []
        morceaux: list[bytes] = []
        taille_lue = 0
        with chemin.open("rb") as handle:
            position = handle.seek(0, 2)
            if position <= 0:
                return []
            nb_separateurs = 0
            while position > 0 and nb_separateurs <= n:
                debut = max(0, position - TAIL_CHUNK_BYTES)
                handle.seek(debut)
                morceau = handle.read(position - debut)
                if len(morceau) != position - debut:
                    return []
                morceaux.append(morceau)
                taille_lue += len(morceau)
                if taille_lue > MAX_TAIL_BYTES:
                    return []
                nb_separateurs += morceau.count(b"\n")
                position = debut

            brut = b"".join(reversed(morceaux))
            # Si la queue commence au milieu d'une ligne, cette ligne tronquée ne
            # constitue jamais une observation utilisable.
            if position > 0:
                frontiere = brut.find(b"\n")
                if frontiere < 0:
                    return []
                brut = brut[frontiere + 1:]
            lignes = [ligne for ligne in brut.splitlines() if ligne.strip()][-n:]
        out: list[dict[str, Any]] = []
        for ligne in lignes:
            try:
                rec = json.loads(ligne.decode("utf-8", errors="strict"))
            except (UnicodeDecodeError, ValueError, TypeError):
                return []
            if not isinstance(rec, dict):
                return []
            coin = rec.get("coin")
            ts_ms = rec.get("ts_ms")
            mark = rec.get("mark")
            oracle = rec.get("oracle")
            source = rec.get("source")
            try:
                mark_num = float(mark) if not isinstance(mark, bool) else math.nan
                oracle_num = float(oracle) if not isinstance(oracle, bool) else math.nan
            except (TypeError, ValueError, OverflowError):
                return []
            if (
                not isinstance(coin, str) or not coin.strip()
                or not isinstance(ts_ms, int) or isinstance(ts_ms, bool) or ts_ms < 0
                or not math.isfinite(mark_num) or mark_num <= 0
                or not math.isfinite(oracle_num) or oracle_num <= 0
                or (source is not None and source != "metaAndAssetCtxs")
                or abs((mark_num - oracle_num) / oracle_num * 10_000.0)
                > OVERSHOOT_BPS_PLAUSIBLE_MAX
            ):
                return []
            out.append(rec)
        return out
    except Exception:
        return []


def charger_garde(
    root: str | Path,
    *,
    respecter_opt_in: bool = True,
    maintenant_s: float | None = None,
) -> GardeOvershootLive:
    """Construit (ou réutilise via cache TTL) le garde overshoot live.

    Si non opt-in ou pas de champion => garde INERTE sans lire la tape.
    """
    try:
        racine = Path(root)
        cle = str(racine.resolve())
    except Exception:
        return _INERTE
    now = time.monotonic() if maintenant_s is None else float(maintenant_s)
    hit = _cache.get(cle)
    if hit is not None and now < hit[0]:
        return hit[1]

    # 1) Seuil du champion déployé (déjà gardé par HL_APPLY_CHAMPION dans le loader).
    seuil = seuil_overshoot_champion(racine, respecter_opt_in=respecter_opt_in)
    if seuil is None:
        _cache[cle] = (now + TTL_S, _INERTE)  # inerte : aucune lecture de tape
        return _INERTE

    # 2) Opt-in + champion avec seuil actif -> on lit le flux live et on indexe.
    rows = _lire_tail_jsonl(racine.joinpath(*TAPE_REL), DERNIERES_LIGNES)
    index = build_overshoot_index(rows)
    garde = GardeOvershootLive(seuil_bps=float(seuil), index=index)
    _cache[cle] = (now + TTL_S, garde)
    return garde


def vider_cache() -> None:
    """Pour les tests : force la reconstruction au prochain appel."""
    _cache.clear()


__all__ = [
    "DERNIERES_LIGNES",
    "MAX_CONTEXT_AGE_MS",
    "MAX_TAIL_BYTES",
    "TAIL_CHUNK_BYTES",
    "TTL_S",
    "TAPE_REL",
    "GardeOvershootLive",
    "charger_garde",
    "vider_cache",
]
