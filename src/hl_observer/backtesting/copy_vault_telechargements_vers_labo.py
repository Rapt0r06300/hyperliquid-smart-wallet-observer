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


#: Tâche J : un texte « strict » (chiffres, un point au plus, 15 caractères au plus, donc 15 chiffres significatifs au
#: plus) a la MÊME valeur flottante par float() et par float(Decimal()), et deux tels textes se comparent pareil en
#: float et en Decimal (15 chiffres = DBL_DIG : la conversion est injective et croissante). Il est fini et valide.
_STRICT = r"^[0-9]+(\.[0-9]+)?$"
_STRICT_MAX = 15


def _strict(colonne: Any) -> list[bool]:
    import pyarrow as pa
    import pyarrow.compute as pc

    if not pa.types.is_string(colonne.type) and not pa.types.is_large_string(colonne.type):
        return [False] * len(colonne)
    ok = pc.and_(pc.match_substring_regex(colonne, _STRICT), pc.less_equal(pc.utf8_length(colonne), _STRICT_MAX))
    return pc.fill_null(ok, False).to_pylist()


def _carnets_depuis_table_j1(table: Any, *, coin: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Tâche J (15/12/2026) : EXACTEMENT ``carnets_depuis_instantanes(table.to_pylist(), coin=coin)``, en plus rapide.

    Même algorithme, ligne par ligne et dans le même ordre ; seules changent les briques :
    * les colonnes sont lues une fois (pas un dict par ligne) ;
    * un prix ou une quantité au texte « strict » (voir ``_STRICT``) est compté valide sans passer par Decimal, et
      un carnet dont TOUS les niveaux retenus sont stricts est construit en float (``_carnet_rapide``), avec le même
      résultat que ``_carnet`` ; tout autre carnet passe par ``_decimal`` et ``_carnet``, inchangés ;
    * un symbole étranger, une colonne manquante ou en double : on rend la main à l'ancienne fonction, qui lève ou
      répond à l'identique."""
    noms = list(table.column_names)
    voulues = ("symbol", "event_time", "received_time", "price", "quantity", "side")
    if any(noms.count(c) != 1 for c in voulues):
        return carnets_depuis_instantanes(table.to_pylist(), coin=coin)
    attendu = coin.lower()
    if any(str(x).lower() != attendu for x in set(table.column("symbol").to_pylist())):
        return carnets_depuis_instantanes(table.to_pylist(), coin=coin)
    evts = table.column("event_time").to_pylist()
    recus = table.column("received_time").to_pylist()
    prixs = table.column("price").to_pylist()
    quantites = table.column("quantity").to_pylist()
    cotes = table.column("side").to_pylist()
    stricts_p = _strict(table.column("price"))
    stricts_q = _strict(table.column("quantity"))
    deja: dict[Any, Decimal | None] = {}

    def dec(valeur: Any) -> Decimal | None:
        if type(valeur) is str:
            d = deja.get(valeur, deja)
            if d is deja:
                d = deja[valeur] = _decimal(valeur)
            return d  # type: ignore[return-value]
        return _decimal(valeur)

    par_instant: dict[Any, dict[str, Any]] = {}
    for evt, recu_ns, p, q, cote, sp, sq in zip(evts, recus, prixs, quantites, cotes, stricts_p, stricts_q):  # noqa: B905
        bloc = par_instant.get(evt)
        if bloc is None:
            bloc = par_instant[evt] = {"recus": {}, "invalide": False}
        if (type(evt) is not int or type(recu_ns) is not int or (not sp and dec(p) is None)
                or (not sq and dec(q) is None)):
            bloc["invalide"] = True
            continue
        niveaux = bloc["recus"].get(recu_ns)
        if niveaux is None:
            niveaux = bloc["recus"][recu_ns] = {"bid": [], "ask": [], "strict": True}
        if cote not in ("bid", "ask"):
            bloc["invalide"] = True
            continue
        niveaux[cote].append((p, q))
        if not (sp and sq):
            niveaux["strict"] = False
    del evts, recus, prixs, quantites, cotes, stricts_p, stricts_q

    def carnet(coin_: str, evt: int, recu_ns: int, niveaux: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
        if niveaux["strict"]:
            return _carnet_rapide(coin_, evt, recu_ns, [(float(p), float(q)) for p, q in niveaux["bid"]],
                                  [(float(p), float(q)) for p, q in niveaux["ask"]])
        return _carnet(coin_, evt, recu_ns, [(dec(p), dec(q)) for p, q in niveaux["bid"]],
                       [(dec(p), dec(q)) for p, q in niveaux["ask"]])

    return _carnets_des_blocs(par_instant, coin, carnet)


def _carnet_rapide(coin: str, evt: int, recu_ns: int, bids: list[tuple[float, float]],
                   asks: list[tuple[float, float]]) -> tuple[dict[str, Any] | None, str | None]:
    """``_carnet`` sur des niveaux aux textes stricts déjà en float : mêmes tests, même ordre, mêmes valeurs."""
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
    b5 = [[p, q] for p, q in bids]
    a5 = [[p, q] for p, q in asks]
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


def _carnets_des_blocs(par_instant: Mapping[Any, Mapping[str, Any]], coin: str, carnet: Any
                       ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """La seconde moitié de ``carnets_depuis_instantanes``, recopiée telle quelle (époques, écarts, doublons)."""
    doublons = 0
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
        rendu, motif = carnet(coin, evt, recu_ns, bloc["recus"][recu_ns])
        if rendu is None:
            ecartes[motif] = ecartes.get(motif, 0) + 1
            rompu = True
            continue
        if precedent is not None and (rompu or evt - precedent > TROU_MAX_MS):
            epoque += 1
        rendu["l2_gap_epoch"] = epoque
        carnets.append(rendu)
        precedent, rompu = evt, False
    return carnets, {"carnets": len(carnets), "doublons": doublons, "ecartes": ecartes,
                     "epoques": (epoque + 1) if carnets else 0}


def _issue_par_instant(table: Any, coin: str) -> tuple[str, Any, int]:
    """Tâche J2 : le chemin J (ligne par ligne) sur les SEULES lignes d'un instant -> (genre, valeur, doublons).

    genre « carnet » : valeur = le carnet rendu ; genre « motif » : valeur = le motif d'écart. Sur un seul instant, J
    compte au plus un carnet ou un écart, et ses doublons sont ceux de cet instant."""
    carnets, audit = _carnets_depuis_table_j1(table, coin=coin)
    if carnets:
        return "carnet", carnets[0], audit["doublons"]
    (motif,) = audit["ecartes"]
    return "motif", motif, audit["doublons"]


def carnets_depuis_table(
    table: Any, *, coin: str, _issues_seulement: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]] | dict[int, tuple[str, Any, int]]:
    """Tâche J2 (16/12/2026) : EXACTEMENT ``_carnets_depuis_table_j1(table)`` (donc ``carnets_depuis_instantanes``),
    en colonnes.

    Un instant est « propre » si TOUTES ses lignes ont une réception entière, un prix et une quantité au texte strict
    (voir ``_STRICT``) et un côté « bid » ou « ask ». Pour lui, tout se fait en colonnes (numpy) : première réception
    (le plus petit ``received_time``), doublons (réceptions distinctes moins une), côté vide, niveau <= 0 parmi TOUS les
    niveaux de cette réception, puis les ``NIVEAUX`` premiers par côté par un tri stable (prix, puis rang de ligne :
    exactement le ``sorted`` de ``_carnet``). Python ne fait que les carnets rendus, par ``_carnet_rapide`` sur ces
    niveaux, relus en ``float()`` depuis leur texte.
    Tout autre instant passe, seul, par le chemin J. Type de colonne inattendu, colonne manquante, symbole étranger,
    ou le moindre désaccord entre la conversion Arrow et ``float()`` : tout repasse par le chemin J."""
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc

    noms = list(table.column_names)
    voulues = ("symbol", "event_time", "received_time", "price", "quantity", "side")
    if any(noms.count(c) != 1 for c in voulues):
        return _carnets_depuis_table_j1(table, coin=coin)
    attendu = coin.lower()
    if any(str(x).lower() != attendu for x in pc.unique(table.column("symbol")).to_pylist()):  # mêmes valeurs que set()
        return _carnets_depuis_table_j1(table, coin=coin)
    t = table.select(list(voulues)).combine_chunks()
    c_evt, c_recu, c_prix, c_qte, c_cote = (t.column(n).chunk(0) if t.num_rows else None for n in voulues[1:])
    textes = (pa.types.is_string, pa.types.is_large_string)
    if (t.num_rows == 0 or not pa.types.is_int64(c_evt.type) or not pa.types.is_int64(c_recu.type)
            or not any(f(c_cote.type) for f in textes) or not any(f(c_prix.type) for f in textes)
            or not any(f(c_qte.type) for f in textes)):
        return _carnets_depuis_table_j1(table, coin=coin)

    def strict(col: Any) -> Any:
        ok = pc.and_(pc.match_substring_regex(col, _STRICT), pc.less_equal(pc.utf8_length(col), _STRICT_MAX))
        return pc.fill_null(ok, False).to_numpy(zero_copy_only=False)

    evt_ok = c_evt.is_valid().to_numpy(zero_copy_only=False)
    est_bid = pc.fill_null(pc.equal(c_cote, "bid"), False).to_numpy(zero_copy_only=False)
    est_ask = pc.fill_null(pc.equal(c_cote, "ask"), False).to_numpy(zero_copy_only=False)
    propre = (evt_ok & c_recu.is_valid().to_numpy(zero_copy_only=False) & strict(c_prix) & strict(c_qte)
              & (est_bid | est_ask))
    evt = pc.fill_null(c_evt, 0).to_numpy(zero_copy_only=False)
    sales = np.unique(evt[evt_ok & ~propre])
    dans_sale = evt_ok & np.isin(evt, sales)
    issues: dict[int, tuple[str, Any, int]] = {}

    # Instants « sales » : chacun, seul, par le chemin J (lignes gardées dans leur ordre).
    i_sales = np.nonzero(dans_sale)[0]
    if i_sales.size:
        i_sales = i_sales[np.argsort(evt[i_sales], kind="stable")]
        coupes = np.nonzero(np.diff(evt[i_sales]))[0] + 1
        for groupe in np.split(i_sales, coupes):
            issues[int(evt[groupe[0]])] = _issue_par_instant(table.take(pa.array(groupe)), coin)

    # Instants propres : en colonnes.
    i_p = np.nonzero(evt_ok & ~dans_sale)[0]
    if i_p.size:
        e = evt[i_p]
        r = pc.fill_null(c_recu, 0).to_numpy(zero_copy_only=False)[i_p]
        ordre = np.lexsort((i_p, r, e))                      # instant, réception, rang de ligne
        e, r, i_p = e[ordre], r[ordre], i_p[ordre]
        debut = np.ones(e.size, dtype=bool)
        debut[1:] = e[1:] != e[:-1]
        tete = np.flatnonzero(debut)
        groupe = np.cumsum(debut) - 1                        # numéro d'instant, 0..n-1, dans l'ordre des instants
        instants = e[tete].tolist()
        premieres = r[tete].tolist()                         # première réception de chaque instant
        nouvelle = np.ones(e.size, dtype=bool)
        nouvelle[1:] = debut[1:] | (r[1:] != r[:-1])
        doublons = (np.add.reduceat(nouvelle.astype(np.int64), tete) - 1).tolist()
        garde = r == r[tete][groupe]
        i_p, groupe = i_p[garde], groupe[garde]
        prix = pc.cast(c_prix.take(pa.array(i_p)), pa.float64()).to_numpy(zero_copy_only=False)
        qte = pc.cast(c_qte.take(pa.array(i_p)), pa.float64()).to_numpy(zero_copy_only=False)
        bid = est_bid[i_p]
        n = tete.size
        n_bid = np.bincount(groupe, weights=bid, minlength=n)
        n_ask = np.bincount(groupe, weights=~bid, minlength=n)
        non_positif = np.bincount(groupe, weights=(prix <= 0) | (qte <= 0), minlength=n) > 0
        cotes: list[tuple[list[tuple[float, float]], list[int], list[int]]] = []
        for cote_bid in (True, False):
            m = np.flatnonzero(bid == cote_bid)
            cle = -prix[m] if cote_bid else prix[m]
            o = m[np.lexsort((i_p[m], cle, groupe[m]))]          # instant, prix (sens du côté), rang de ligne
            g = groupe[o]
            d = np.ones(g.size, dtype=bool)
            d[1:] = g[1:] != g[:-1]
            rang = np.arange(g.size) - np.flatnonzero(d)[np.cumsum(d) - 1]
            o = o[rang < NIVEAUX]
            g = groupe[o]
            txt_p = c_prix.take(pa.array(i_p[o])).to_pylist()
            txt_q = c_qte.take(pa.array(i_p[o])).to_pylist()
            valeurs = [(float(a), float(b)) for a, b in zip(txt_p, txt_q)]  # noqa: B905
            if valeurs != list(zip(prix[o].tolist(), qte[o].tolist())):  # noqa: B905
                return _carnets_depuis_table_j1(table, coin=coin)   # Arrow et float() en désaccord : prudence
            bornes = np.arange(n + 1)
            cotes.append((valeurs, np.searchsorted(g, bornes[:-1]).tolist(), np.searchsorted(g, bornes[1:]).tolist()))
        (v_b, d_b, f_b), (v_a, d_a, f_a) = cotes
        for gg in range(n):
            instant, dbl = instants[gg], doublons[gg]
            if n_bid[gg] == 0 or n_ask[gg] == 0:
                issues[instant] = ("motif", "cote_vide", dbl)
            elif non_positif[gg]:
                issues[instant] = ("motif", "niveau_invalide", dbl)
            else:
                rendu, motif = _carnet_rapide(coin, instant, premieres[gg], v_b[d_b[gg]:f_b[gg]], v_a[d_a[gg]:f_a[gg]])
                issues[instant] = ("carnet", rendu, dbl) if rendu is not None else ("motif", motif, dbl)
    return issues if _issues_seulement else _carnets_des_issues(issues)


def _carnets_des_issues(issues: Mapping[int, tuple[str, Any, int]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """La fin de ``_carnets_des_blocs`` (époques, écarts, doublons), instant par instant dans l'ordre."""
    doublons = 0
    carnets: list[dict[str, Any]] = []
    ecartes: dict[str, int] = {}
    epoque, precedent, rompu = 0, None, False
    for evt in sorted(issues):
        genre, valeur, dbl = issues[evt]
        doublons += dbl
        if genre == "motif":
            ecartes[valeur] = ecartes.get(valeur, 0) + 1
            rompu = True
            continue
        if precedent is not None and (rompu or evt - precedent > TROU_MAX_MS):
            epoque += 1
        valeur["l2_gap_epoch"] = epoque
        carnets.append(valeur)
        precedent, rompu = evt, False
    return carnets, {"carnets": len(carnets), "doublons": doublons, "ecartes": ecartes,
                     "epoques": (epoque + 1) if carnets else 0}


class CacheCarnetsHoraires:
    """Réutilise les résultats avant calcul des époques, pour des octets horaires identiques.

    Une preuve absente ou un format hors du chemin en colonnes reprend exactement
    le chemin précédent. Les instantanés répétés entre fichiers sont reconstruits
    à partir de toutes leurs lignes originales, dans l'ordre des fichiers.
    """

    def __init__(self, *, max_octets: int = 192 << 20) -> None:
        from collections import OrderedDict

        self.max_octets = max(0, max_octets)
        self.octets = self.reutilisations = 0
        self._entrees: OrderedDict[
            tuple[str, str], tuple[bytes, int]
        ] = OrderedDict()

    def _faire_place(self, nouveau: int) -> None:
        while self._entrees and self.octets + nouveau > self.max_octets:
            _, (_, poids) = self._entrees.popitem(last=False)
            self.octets -= poids

    def reconstruire(
        self, fichiers: list[tuple[str | None, Any]], *, coin: str,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        import pyarrow as pa
        import pyarrow.compute as pc
        import marshal
        import zlib

        tables = [t for _, t in fichiers]

        def direct() -> tuple[list[dict[str, Any]], dict[str, Any]]:
            return carnets_depuis_table(pa.concat_tables(tables), coin=coin)

        self._faire_place(0)
        if not self.max_octets or not fichiers or any(
            not isinstance(sha, str) or len(sha) != 64 or not t.num_rows
            or not t.schema.equals(tables[0].schema)
            for sha, t in fichiers
        ):
            return direct()

        ensemble: dict[int, tuple[str, Any, int]] = {}
        communs: set[int] = set()
        for sha, t in fichiers:
            cle = coin, sha
            if cle in self._entrees:
                self._entrees.move_to_end(cle)
                issues = marshal.loads(zlib.decompress(self._entrees[cle][0]))
                self.reutilisations += 1
            else:
                issues = carnets_depuis_table(t, coin=coin, _issues_seulement=True)
                if not isinstance(issues, dict):
                    return direct()
                # Ces octets sont fabriqués par ce processus et ne sortent jamais de sa RAM.
                # Ne pas charger de données marshal depuis un fichier ou le réseau.
                if len(issues) * 3072 <= self.max_octets:
                    charge = zlib.compress(marshal.dumps(issues), level=1)
                    poids = len(charge) + 4096
                    if poids <= self.max_octets:
                        self._faire_place(poids)
                        self._entrees[cle] = charge, poids
                        self.octets += poids
            communs.update(ensemble.keys() & issues.keys())
            ensemble.update(issues)
        if communs:
            ids = pa.array(sorted(communs), type=pa.int64())
            bords = [t.filter(pc.is_in(t.column("event_time"), value_set=ids)) for t in tables]
            issues = carnets_depuis_table(pa.concat_tables(bords), coin=coin, _issues_seulement=True)
            if not isinstance(issues, dict) or issues.keys() != communs:
                return direct()
            ensemble.update(issues)

        # Le cache contient des octets : chaque résultat reconstruit possède ses propres objets.
        return _carnets_des_issues(ensemble)


__all__ = ["MARGE_CARNET_MS", "MARGE_FILL_MS", "REGLES_DU_PONT", "SOURCE_FILL", "SOURCE_L2", "TROU_MAX_MS", "carnets_depuis_instantanes",
           "carnets_depuis_table", "ligne_de_fill", "reception_ms"]
