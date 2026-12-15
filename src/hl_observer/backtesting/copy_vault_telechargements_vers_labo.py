"""TÉLÉCHARGEMENTS -> LABO : des lignes au format EXACT du coffre, avec une heure de réception OBSERVÉE.

POURQUOI (14/12/2026). La collecte en direct est arrêtée depuis le 13/12 : le coffre n'a plus de jours neufs, et
Florent veut que le labo « télécharge précisément ce dont il a besoin ». Les sites donnent tout le contenu (SQD : tous
les fills de nos comptes, avec `startPosition` ; CryptoHFTData : carnets et trades). Il manquait UNE chose, la plus
importante pour ne pas tricher : QUAND un observateur en direct aurait su. Le rejeu refuse tout ce qui n'a pas une
vraie heure de réception (`causal_observation`, `received_at_ms`), et il a raison.

CETTE HEURE EXISTE, ET ELLE EST OBSERVÉE. CryptoHFTData enregistre `received_time` (nanosecondes) : l'heure à
laquelle SON collecteur, branché en direct sur Hyperliquid, a reçu chaque trade et chaque carnet. Mesuré le 14/12 :

* trades, 25/11 12-13 h UTC : reçus 0,37 s après l'événement en médiane (p99 0,76 s) ; 97 % de nos fills retrouvés
  au tid près. Notre collecte, elle, recevait 97 % de ses fills par sondage, 151 s après en médiane ;
* carnets BTC/ETH/SOL même heure : CryptoHFTData les reçoit 0,91 s après (médiane), nous 0,23 s : il est PLUS LENT
  que nous dans 93 % des cas ; écart (nous - lui) p95 +0,95 s, p99 +2,9 s.

* notre WS sur 16 451 fills (8 heures de 6 jours, 13-29/11) : reçu 0,28 s après en médiane, mais avec une longue
  traîne ; (nous - lui) sur le même trade : médiane -0,2 s, p95 +6,9 s, p99 +19,2 s, p99,9 +38,7 s.

On prend donc son heure PLUS une marge, DIFFÉRENTE selon ce qu'elle protège :

* fills (le SIGNAL) : `MARGE_FILL_MS` = 40 s, au-delà du p99,9 mesuré (+38,7 s). Un signal connu plus tard = une
  entrée plus tard (signal + 60 s) : c'est le sens PRUDENT. 15/12/2026, contre-audit de Grok Bot : la marge de 20 s
  (au-delà du seul p99) laissait le labo voir 0,1 à 1 % des signaux AVANT notre propre collecte : une petite fuite
  temporelle, corrigée. Il reste au plus ~0,1 % de cas au-delà du p99,9 mesuré ;
* carnets (le PRIX) : `MARGE_CARNET_MS` = 1 s, juste au-delà du plus grand écart où il nous devançait (p1 -0,9 s).
  Surtout PAS plus : un carnet daté plus tard est un prix plus VIEUX, et un prix d'entrée vieux de 20 s flatterait une
  stratégie qui suit le leader (on entrerait au prix d'avant le mouvement). Le contenu reste celui qu'il a reçu. Rien n'est estimé : un fill dont le trade n'a pas été VU
(tid absent, autre coin, autre instant, reçu avant l'événement) est écarté et compté, jamais daté au hasard.

Les carnets reconstruits portent `connection_id = cryptohftdata-l2:<coin>` et une `l2_gap_epoch` qui avance à chaque
trou du flux (plus de `TROU_MAX_MS` sans instantané, ou instantané inexploitable) : le rejeu refuse déjà un épisode qui
traverse deux époques, exactement comme pour nos lanes.

PAPER / LECTURE SEULE : aucune requête, aucun ordre ; des fonctions pures sur des lignes déjà téléchargées.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from hl_observer.collection.forward_poll_fills import TELECHARGE_RECU_EXTERNE_SOURCE

SCHEMA_L2 = "hypersmart.copy_vault_l2.v1"
SOURCE_FILL = TELECHARGE_RECU_EXTERNE_SOURCE
SOURCE_L2 = "CRYPTOHFTDATA_L2_WS"
ORIGINE = "REAL_OBSERVED_EXTERNAL"

#: Marges ajoutées à l'heure de réception du collecteur externe (mesures du 14/12/2026, voir plus haut).
MARGE_FILL_MS = 40_000
MARGE_CARNET_MS = 1_000

#: Au-delà, le flux d'un coin a un trou : nouvelle époque. Hyperliquid publie un carnet toutes les ~12,4 s depuis le
#: 14/11/2026 ; 30 s = `MAX_TARGET_LAG_MS` du rejeu, le plus grand écart qu'il accepte entre une cible et un carnet.
TROU_MAX_MS = 30_000
#: Un carnet reçu plus de 30 s après sa date ne sert pas (même borne que le collecteur, `MAX_TARGET_LAG_MS`).
RETARD_MAX_MS = 30_000
NIVEAUX = 5
#: Les règles qui fixent CE QUE le pont rend (15/12/2026). Un corpus préparé sous d'autres règles n'est jamais repris ni
#: complété avec celles-ci : le pilote le déclare périmé et en recommence un (l'ancien reste sur le disque).
REGLES_DU_PONT = {"version": "pont.2026-12-15", "marge_fill_ms": MARGE_FILL_MS, "marge_carnet_ms": MARGE_CARNET_MS,
                  "trou_max_ms": TROU_MAX_MS, "retard_max_ms": RETARD_MAX_MS, "niveaux": NIVEAUX}
_NS_PAR_MS = 1_000_000


def reception_ms(recu_ns: int, marge_ms: int) -> int:
    """Heure de réception du collecteur externe, en ms ARRONDIE VERS LE HAUT, plus la marge."""
    return -(-int(recu_ns) // _NS_PAR_MS) + int(marge_ms)


def _ms(valeur: Any) -> int | None:
    if type(valeur) is int:
        return valeur
    if hasattr(valeur, "timestamp"):          # datetime (Parquet timestamp[ms, UTC])
        return int(round(valeur.timestamp() * 1000))
    return None


def _decimal(valeur: Any) -> Decimal | None:
    if valeur is None or isinstance(valeur, bool):
        return None
    try:
        d = valeur if isinstance(valeur, Decimal) else Decimal(str(valeur))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def _texte(d: Decimal | None) -> str | None:
    return None if d is None else str(d.normalize()) if d != 0 else "0.0"


def ligne_de_fill(fill: Mapping[str, Any], trades: Mapping[int, tuple[str, int, int]]
                  ) -> tuple[dict[str, Any] | None, str | None]:
    """Un fill SQD -> une ligne au format `fills_forward` du coffre, ou (None, motif).

    ``trades`` : tid -> (coin, instant de l'événement en ms, heure de réception du collecteur en ns)."""
    compte = str(fill.get("user") or "").strip().lower()
    coin = str(fill.get("coin") or "").strip()
    px, sz, debut = _decimal(fill.get("px")), _decimal(fill.get("sz")), _decimal(fill.get("startPosition"))
    ts = _ms(fill.get("time"))
    tid = fill.get("tid")
    cote = fill.get("side")
    if (not compte or not coin or px is None or px <= 0 or sz is None or sz <= 0 or debut is None or ts is None
            or ts <= 0 or type(tid) is not int or cote not in ("A", "B") or not str(fill.get("dir") or "").strip()):
        return None, "CHAMP_INVALIDE"
    vu = trades.get(tid)
    if vu is None:
        return None, "SANS_RECEPTION_OBSERVEE"
    coin_vu, instant_vu, recu_ns = vu
    if coin_vu != coin or instant_vu != ts:
        return None, "RECEPTION_D_UN_AUTRE_TRADE"
    if recu_ns < ts * _NS_PAR_MS:
        return None, "RECEPTION_AVANT_L_EVENEMENT"
    recu = reception_ms(recu_ns, MARGE_FILL_MS)
    ligne = {
        "coin": coin, "px": float(px), "sz": float(sz), "side": cote, "time": ts,
        "startPosition": _texte(debut), "start_position": float(debut), "dir": str(fill["dir"]),
        "closedPnl": _texte(_decimal(fill.get("closedPnl"))), "hash": fill.get("hash"), "oid": fill.get("oid"),
        "crossed": fill.get("crossed"), "fee": _texte(_decimal(fill.get("fee"))), "tid": tid,
        "feeToken": fill.get("feeToken"), "twapId": fill.get("twapId"), "vault": compte,
        "source": SOURCE_FILL, "isSnapshot": False, "is_snapshot": False,
        "observed_at_ms": recu, "received_at_ms": recu, "observation_transport": "cryptohftdata_trades_received_time",
        "source_id": "sqd_portal_fills", "ts_ms": ts, "signe": 1 if cote == "B" else -1,
        "data_origin": ORIGINE, "reception_marge_ms": MARGE_FILL_MS,
        "sqd_bloc": fill.get("block_number"), "sqd_fill_index": fill.get("fillIndex"),
    }
    return ligne, None


def _carnet(coin: str, evt: int, recu_ns: int, bids: list[tuple[Decimal, Decimal]],
            asks: list[tuple[Decimal, Decimal]]) -> tuple[dict[str, Any] | None, str | None]:
    if not bids or not asks:
        return None, "cote_vide"
    if any(p <= 0 or q <= 0 for p, q in bids + asks):
        return None, "niveau_invalide"
    bids = sorted(bids, key=lambda n: n[0], reverse=True)[:NIVEAUX]
    asks = sorted(asks, key=lambda n: n[0])[:NIVEAUX]
    if bids[0][0] >= asks[0][0]:
        return None, "carnet_croise"
    recu = reception_ms(recu_ns, MARGE_CARNET_MS)
    if recu_ns < evt * _NS_PAR_MS or recu - evt > RETARD_MAX_MS:
        return None, "reception_trop_tardive"
    b5 = [[float(p), float(q)] for p, q in bids]
    a5 = [[float(p), float(q)] for p, q in asks]
    capacite = min(sum(p * q for p, q in b5), sum(p * q for p, q in a5))
    if not math.isfinite(capacite) or capacite <= 0:
        return None, "niveau_invalide"
    return {
        "schema_version": SCHEMA_L2, "coin": coin, "ts_ms": evt, "received_at_ms": recu, "exchange_ts_ms": evt,
        "bid": b5[0][0], "ask": a5[0][0], "bids5": b5, "asks5": a5, "capacity_usd": capacite,
        "source": SOURCE_L2, "data_origin": ORIGINE, "causal_observation": True, "paper_read_only": True,
        "real_execution": False, "connection_id": f"cryptohftdata-l2:{coin}", "tier": "TELECHARGE",
        "reception_marge_ms": MARGE_CARNET_MS,
    }, None


def carnets_depuis_instantanes(lignes: Iterable[Mapping[str, Any]], *, coin: str
                               ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Les lignes « un niveau par ligne » de CryptoHFTData (un coin) -> carnets du coffre, triés, avec époques.

    Le même instantané peut figurer dans deux fichiers horaires (repris en tête du fichier suivant, daté de la
    frontière) : on garde sa PREMIÈRE réception, la vraie."""
    par_instant: dict[int, dict[str, Any]] = {}
    doublons = 0
    for ligne in lignes:
        if str(ligne.get("symbol")).lower() != coin.lower():     # le site écrit KPEPE ce que Hyperliquid nomme kPEPE
            raise ValueError(f"ligne de {ligne.get('symbol')!r} dans le flux de {coin!r}")
        evt, recu_ns = ligne.get("event_time"), ligne.get("received_time")
        prix, quantite = _decimal(ligne.get("price")), _decimal(ligne.get("quantity"))
        bloc = par_instant.setdefault(evt, {"recus": {}, "invalide": False})
        if type(evt) is not int or type(recu_ns) is not int or prix is None or quantite is None:
            bloc["invalide"] = True
            continue
        niveaux = bloc["recus"].setdefault(recu_ns, {"bid": [], "ask": []})
        cote = ligne.get("side")
        if cote not in ("bid", "ask"):
            bloc["invalide"] = True
            continue
        niveaux[cote].append((prix, quantite))
    carnets: list[dict[str, Any]] = []
    ecartes: dict[str, int] = {}
    epoque, precedent, rompu = 0, None, False
    for evt in sorted(k for k in par_instant if type(k) is int):
        bloc = par_instant[evt]
        if bloc["invalide"] or not bloc["recus"]:
            ecartes["niveau_invalide"] = ecartes.get("niveau_invalide", 0) + 1
            rompu = True
            continue
        doublons += len(bloc["recus"]) - 1
        recu_ns = min(bloc["recus"])
        carnet, motif = _carnet(coin, evt, recu_ns, bloc["recus"][recu_ns]["bid"], bloc["recus"][recu_ns]["ask"])
        if carnet is None:
            ecartes[motif] = ecartes.get(motif, 0) + 1
            rompu = True
            continue
        if precedent is not None and (rompu or evt - precedent > TROU_MAX_MS):
            epoque += 1
        carnet["l2_gap_epoch"] = epoque
        carnets.append(carnet)
        precedent, rompu = evt, False
    return carnets, {"carnets": len(carnets), "doublons": doublons, "ecartes": ecartes,
                     "epoques": (epoque + 1) if carnets else 0}


__all__ = ["MARGE_CARNET_MS", "MARGE_FILL_MS", "REGLES_DU_PONT", "SOURCE_FILL", "SOURCE_L2", "TROU_MAX_MS", "carnets_depuis_instantanes",
           "ligne_de_fill", "reception_ms"]
