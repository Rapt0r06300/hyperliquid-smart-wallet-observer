"""Signal d'OVERSHOOT causal dérivé du contexte SAFE (asset_ctx : mark vs oracle).

POURQUOI
--------
Un *overshoot* = le prix ``mark`` s'écarte fortement de l'``oracle`` (pression de
liquidation / débordement). Copier un leader EN PLEIN débordement est risqué : le prix
revient souvent vers l'oracle (fade), donc l'entrée copiée se ferait à mauvais prix.
Ce module fournit un **filtre anti-copie** : quand |overshoot| dépasse un seuil, on ne
copie pas (on laisse passer le débordement).

INTÉGRITÉ (freeze-eligible)
---------------------------
- PUREMENT CAUSAL : à l'instant ``ts_ms`` d'une entrée, on ne lit QUE le dernier snapshot
  d'horodatage ``<= ts_ms`` (jamais de futur, aucune fuite look-ahead).
- Le ``mark`` et l'``oracle`` viennent du corpus **SAFE** (famille
  ``copy_vault_active_asset_ctx``) → une stratégie qui s'en sert reste *prouvable* et donc
  gelable. Aucune donnée LOCAL non prouvée n'est utilisée ici.

Module PUR (parsing + bisect) : testable sans réseau, sans état.
"""
from __future__ import annotations

import bisect
from collections.abc import Mapping, Sequence
from typing import Any

#: valeur hors de laquelle on considère que mark/oracle sont absurdes (bps). Garde-fou.
OVERSHOOT_BPS_PLAUSIBLE_MAX = 100_000.0
# Un contexte daté à sa réception reste utilisable pendant deux cadences du collecteur (30 s).
MAX_CONTEXT_AGE_MS = 2 * 30_000


def _fini(x: Any) -> float | None:
    """Flottant fini, sinon None."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return v


def build_overshoot_index(
    asset_ctx_rows: Sequence[Mapping[str, Any]] | None,
    *, timestamp_field: str = "ts_ms", unknown_timestamp_field: str = "ts_ms",
    diagnostics: dict[str, Any] | None = None,
) -> dict[str, tuple[list[int], list[float]]]:
    """Construit un index ``{coin: ([instants disponibles triés], [overshoot_bps])}``.

    ``overshoot_bps = (mark - oracle) / oracle * 1e4`` (signe conservé : positif = mark
    au-dessus de l'oracle). ``timestamp_field`` désigne l'instant auquel la ligne est réellement
    disponible pour la décision. Les lignes sans horloge exploitable sont exclues et, si fourni,
    ``diagnostics`` garde les coins dont la chronologie est devenue incertaine.
    """
    tmp: dict[str, list[tuple[int, float]]] = {}
    sans_horloge = 0
    coins_age_inconnu: set[str] = set()
    instants_sans_reception: dict[str, list[int]] = {}
    for r in asset_ctx_rows or ():
        if not isinstance(r, Mapping):
            continue
        coin = str(r.get("coin") or "").upper()
        mark = _fini(r.get("mark"))
        oracle = _fini(r.get("oracle"))
        if not coin or mark is None or oracle is None or oracle <= 0:
            continue
        ts = r.get(timestamp_field)
        if not isinstance(ts, int) or isinstance(ts, bool) or ts < 0:
            sans_horloge += 1
            instant_demande = r.get(unknown_timestamp_field)
            if (isinstance(instant_demande, int) and not isinstance(instant_demande, bool)
                    and instant_demande >= 0):
                instants_sans_reception.setdefault(coin, []).append(instant_demande)
            else:
                coins_age_inconnu.add(coin)
            continue
        ov = (mark - oracle) / oracle * 1e4
        if abs(ov) > OVERSHOOT_BPS_PLAUSIBLE_MAX:
            continue  # mark/oracle incohérents -> on n'invente pas de signal
        tmp.setdefault(coin, []).append((int(ts), ov))
    index: dict[str, tuple[list[int], list[float]]] = {}
    for coin, pts in tmp.items():
        pts.sort(key=lambda p: p[0])
        index[coin] = ([p[0] for p in pts], [p[1] for p in pts])
    if diagnostics is not None:
        diagnostics.clear()
        diagnostics.update({"lignes_sans_horloge_disponible": sans_horloge,
                            "coins_age_inconnu": sorted(coins_age_inconnu),
                            "instants_demande_sans_reception": {
                                coin: sorted(set(instants))
                                for coin, instants in sorted(instants_sans_reception.items())
                            }})
    return index


def overshoot_bps_at(
    index: Mapping[str, tuple[list[int], list[float]]], coin: Any, ts_ms: int,
) -> float | None:
    """Overshoot (bps, signé) au dernier snapshot ``<= ts_ms`` pour ``coin``.

    CAUSAL STRICT : ne renvoie jamais un snapshot de ``ts > ts_ms``. ``None`` si aucun
    snapshot causal disponible pour ce coin.
    """
    entry = index.get(str(coin or "").upper())
    if not entry:
        return None
    tss, ovs = entry
    try:
        cible = int(ts_ms)
    except (TypeError, ValueError):
        return None
    i = bisect.bisect_right(tss, cible) - 1
    if i < 0:
        return None
    return ovs[i]


def etat_overshoot_at(
    index: Mapping[str, tuple[list[int], list[float]]], coin: Any, ts_ms: Any, *, max_age_ms: int,
    age_unknown_coins: Sequence[str] = (),
    age_unknown_request_times: Mapping[str, Sequence[int]] | None = None,
) -> dict[str, Any]:
    """Classe la dernière mesure disponible : FRESH, EXPIRED, NO_OBSERVATION ou AGE_UNKNOWN.

    Une ligne future n'est jamais utilisée. Quand la fraîcheur est demandée, une horloge
    manquante ou une entrée d'index incohérente reste explicitement non mesurable.
    """
    if (type(ts_ms) is not int or ts_ms < 0 or type(max_age_ms) is not int or max_age_ms < 0):
        return {"status": "AGE_UNKNOWN", "overshoot_bps": None, "age_ms": None}
    cle = str(coin or "").upper()
    if not cle:
        return {"status": "AGE_UNKNOWN", "overshoot_bps": None, "age_ms": None}
    if cle in {str(x).upper() for x in age_unknown_coins}:
        return {"status": "AGE_UNKNOWN", "overshoot_bps": None, "age_ms": None}
    unknown_times = (age_unknown_request_times or {}).get(cle, ())
    try:
        unknown_index = bisect.bisect_right(unknown_times, ts_ms) - 1
        dernier_instant_inconnu = unknown_times[unknown_index] if unknown_index >= 0 else None
        if (dernier_instant_inconnu is not None
                and (type(dernier_instant_inconnu) is not int or dernier_instant_inconnu < 0)):
            raise ValueError("UNKNOWN_TIMESTAMP")
    except (TypeError, ValueError, IndexError, KeyError):
        return {"status": "AGE_UNKNOWN", "overshoot_bps": None, "age_ms": None}
    entry = index.get(cle)
    if not entry:
        status = "AGE_UNKNOWN" if dernier_instant_inconnu is not None else "NO_OBSERVATION"
        return {"status": status, "overshoot_bps": None, "age_ms": None}
    try:
        tss, ovs = entry
        if not isinstance(tss, list) or not isinstance(ovs, list) or len(tss) != len(ovs):
            raise ValueError("INDEX_SHAPE")
        i = bisect.bisect_right(tss, ts_ms) - 1
        if i < 0:
            return {"status": "NO_OBSERVATION", "overshoot_bps": None, "age_ms": None}
        observed_at = tss[i]
        value = _fini(ovs[i])
        if type(observed_at) is not int or observed_at < 0 or value is None:
            raise ValueError("INDEX_VALUE")
        age_ms = ts_ms - observed_at
        if age_ms < 0:
            raise ValueError("NEGATIVE_AGE")
    except (TypeError, ValueError, IndexError, KeyError):
        return {"status": "AGE_UNKNOWN", "overshoot_bps": None, "age_ms": None}
    if dernier_instant_inconnu is not None and observed_at <= dernier_instant_inconnu:
        return {"status": "AGE_UNKNOWN", "overshoot_bps": None, "age_ms": age_ms}
    return {"status": "EXPIRED" if age_ms > max_age_ms else "FRESH",
            "overshoot_bps": value, "age_ms": age_ms}


def copie_bloquee(
    index: Mapping[str, tuple[list[int], list[float]]], coin: Any, ts_ms: int,
    *, seuil_bps: float, max_age_ms: int | None = None, age_unknown_coins: Sequence[str] = (),
    age_unknown_request_times: Mapping[str, Sequence[int]] | None = None,
) -> bool:
    """``True`` si |overshoot causal| dépasse ``seuil_bps`` → NE PAS copier (débordement).

    ``False`` quand il n'y a pas de signal causal (on ne bloque jamais sur une absence
    d'information : fail-open côté filtre, l'intégrité économique reste jugée par ailleurs).
    """
    if max_age_ms is not None:
        observation = etat_overshoot_at(index, coin, ts_ms, max_age_ms=max_age_ms,
                                        age_unknown_coins=age_unknown_coins,
                                        age_unknown_request_times=age_unknown_request_times)
        if observation["status"] != "FRESH":
            return True
        ov = observation["overshoot_bps"]
    else:
        ov = overshoot_bps_at(index, coin, ts_ms)
    if ov is None:
        return False
    return abs(ov) > float(seuil_bps)


__all__ = [
    "OVERSHOOT_BPS_PLAUSIBLE_MAX",
    "MAX_CONTEXT_AGE_MS",
    "build_overshoot_index",
    "overshoot_bps_at",
    "etat_overshoot_at",
    "copie_bloquee",
]
