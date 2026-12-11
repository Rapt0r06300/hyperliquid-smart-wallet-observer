"""Lignes du rattrapage écrites directement en TEXTE (6/12/2026).

Mesuré en passe réelle : 38 trous/s, ~400 lignes par trou, chacune bâtie en dictionnaire (une ligne de table Arrow
convertie en dictionnaire, puis un second dictionnaire de 17 clés) puis passée à ``json.dumps``. Florent : « Même si on
arrive à gagner des centimes à droite et à gauche je prends ». Ici les colonnes de la fenêtre sont lues d'un coup et
chaque ligne est écrite sur un modèle dont la partie fixe est fabriquée par ``json.dumps`` lui-même ; les nombres sont
écrits comme ``json`` les écrit (``float.__repr__``, NaN, Infinity). Exigence : EXACTEMENT les mêmes octets que
``json.dumps(ligne, ensure_ascii=False) + "\\n"`` sur les lignes de ``contextes_externes`` / ``trades_externes`` (test).
Mêmes réponses aussi : None (jour ou coin absent), False (le chemin d'avant décide).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import rattrapage_trous as RT

_NAN, _INF = float("nan"), float("inf")
_VENTE, _ACHAT = json.dumps("SELL"), json.dumps("BUY")
_SCHEMA_TRADES = json.dumps("hypersmart.copy_vault_trades.v1")


def _f(v: float | None) -> str:
    """Un nombre écrit exactement comme ``json.dumps`` l'écrit (règle de ``json.encoder.floatstr``)."""
    if v is None:
        return "null"
    if v != v:
        return "NaN"
    if v == _INF:
        return "Infinity"
    if v == -_INF:
        return "-Infinity"
    return float.__repr__(v)


def _fin(jeu: str, jour: str, *, contextes: bool) -> str:
    """La fin FIXE de chaque ligne de ce jour, fabriquée par json.dumps (mêmes clés, même ordre que le code d'avant)."""
    fixes = ({"premium_bps": None, "vol24h": None, "impact_bid": None, "impact_ask": None} if contextes else {})
    fixes.update({"source": RT.SOURCE_TRADES, **RT.PROVENANCE, "rattrapage_trou": True,
                  "fichier_source": f"externe/cryptohftdata/hyperliquid_futures/{jeu}/{jour}.parquet"})
    return ", " + json.dumps(fixes, ensure_ascii=False)[1:] + "\n"


def _colonnes(entree: dict, du_coin: tuple, debut_ms: int, fin_ms: int) -> tuple[dict, list[int]]:
    choisis, temps = RT._selection(du_coin, debut_ms, fin_ms)
    if len(choisis) == 0:
        return {}, []
    return entree["table"].take(choisis).to_pydict(), temps.tolist()


def _signature_jour(root: Path, jeu: str, jour: str) -> dict[str, int | str] | None:
    import cryptohftdata_compacteur as CH

    for chemin in (CH.chemin_compacte(root, "hyperliquid_futures", jeu, jour),
                   CH.chemin_brut(root, "hyperliquid_futures", jeu, jour)):
        try:
            stat = chemin.stat()
        except OSError:
            continue
        if chemin.is_file():
            return {"path": chemin.relative_to(root).as_posix(), "size": stat.st_size,
                    "mtime_ns": stat.st_mtime_ns, "ctime_ns": stat.st_ctime_ns,
                    "inode": int(getattr(stat, "st_ino", 0))}
    return None


def contextes_texte_details(root: Path, coin: str, debut_ms: int, fin_ms: int,
                            signatures_precedentes: dict[str, Any] | None = None
                            ) -> tuple[str, int, dict[str, Any]] | None | bool:
    morceaux: list[str] = []
    c = json.dumps(coin, ensure_ascii=False)
    nombre = RT._nombre
    precedentes = signatures_precedentes or {}
    signatures = dict(precedentes)
    jours_absents: list[str] = []
    jours_coins_absents: list[str] = []
    jours_modifies: list[str] = []
    jours_illisibles: list[str] = []
    oi_absents = oi_ts_absents = oi_valeurs_absentes = 0
    oi_total = 0
    for jour in RT._jours(debut_ms, fin_ms):
        signature = _signature_jour(root, "mark_price", jour)
        if signature is None:
            jours_absents.append(f"mark_price:{jour}")
            continue
        ancienne = precedentes.get(f"mark_price:{jour}")
        oi_signature = _signature_jour(root, "open_interest", jour)
        ancienne_oi = precedentes.get(f"open_interest:{jour}")
        if ancienne is not None and ancienne != signature:
            jours_modifies.append(f"mark_price:{jour}")
            continue
        if ancienne == signature:
            if ancienne_oi != oi_signature:
                jours_modifies.append(f"open_interest:{jour}")
            continue
        entree = RT._jour_du_magasin(root, "mark_price", jour, RT.COLONNES_MARQUES, "event_time")
        if entree is False:
            return False                         # déléguer au lecteur historique (ZIP/non compacté)
        if entree is None:
            jours_illisibles.append(f"mark_price:{jour}")
            continue
        du_coin = RT._MagasinDesJours.coin(entree, coin)
        if du_coin is None:
            signatures[f"mark_price:{jour}"] = signature
            signatures[f"open_interest:{jour}"] = oi_signature
            jours_coins_absents.append(jour)
            continue
        if ancienne_oi is not None and ancienne_oi != oi_signature:
            jours_modifies.append(f"open_interest:{jour}")
            continue
        oi = RT._oi_du_coin(root, jour, coin)
        if oi is None:
            jours_illisibles.append(f"open_interest:{jour}")
            continue
        cols, temps = _colonnes(entree, du_coin, debut_ms, fin_ms)
        if not temps:
            signatures[f"mark_price:{jour}"] = signature
            signatures[f"open_interest:{jour}"] = oi_signature
            continue
        fin = _fin("mark_price", jour, contextes=True)
        oi_values = RT._valeurs_oi(oi, temps)
        oi_times = RT._horodatages_oi(oi, temps)
        sortie_jour: list[str] = []
        for ts, m, o, fr, valeur_oi, ts_oi in zip(temps, cols["mark_price"], cols["index_price"],
                                                  cols["funding_rate"], oi_values, oi_times, strict=True):
            mark, oracle = nombre(m), nombre(o)
            if not ((mark or 0) > 0 or (oracle or 0) > 0):
                continue                               # ni mark ni oracle : rien à dater, jamais réparé
            oi_total += 1
            if ts_oi is None:
                oi_ts_absents += 1
            if valeur_oi is None:
                oi_valeurs_absentes += 1
            if ts_oi is None or valeur_oi is None:
                oi_absents += 1
            v = _f(valeur_oi)
            sortie_jour.append(f'{{"coin": {c}, "ts_ms": {ts}, "mark": {_f(mark)}, "oracle": {_f(oracle)}, '
                               f'"funding": {_f(nombre(fr))}, "oi": {v}, "open_interest": {v}, '
                               f'"oi_ts_ms": {ts_oi if ts_oi is not None else "null"}{fin}')
        mark_apres = _signature_jour(root, "mark_price", jour)
        oi_apres = _signature_jour(root, "open_interest", jour)
        if mark_apres != signature:
            jours_modifies.append(f"mark_price:{jour}")
            continue
        if oi_apres != oi_signature:
            jours_modifies.append(f"open_interest:{jour}")
            continue
        morceaux.extend(sortie_jour)
        signatures[f"mark_price:{jour}"] = signature
        signatures[f"open_interest:{jour}"] = oi_signature
    details = {"source_signatures": signatures, "jours_absents": jours_absents,
               "jours_coins_absents": jours_coins_absents,
               "jours_modifies": jours_modifies, "jours_illisibles": jours_illisibles,
               "oi_absents": oi_absents, "oi_total": oi_total,
               "oi_ts_absents": oi_ts_absents, "oi_valeurs_absentes": oi_valeurs_absentes}
    return "".join(morceaux), len(morceaux), details


def contextes_texte(root: Path, coin: str, debut_ms: int, fin_ms: int) -> tuple[str, int] | None | bool:
    resultat = contextes_texte_details(root, coin, debut_ms, fin_ms)
    if resultat is None or resultat is False:
        return resultat
    if not resultat[1] and (resultat[2]["jours_absents"] or resultat[2]["jours_coins_absents"]):
        return None
    return resultat[0], resultat[1]


def trades_texte_details(root: Path, coin: str, debut_ms: int, fin_ms: int,
                         signatures_precedentes: dict[str, Any] | None = None
                         ) -> tuple[str, int, dict[str, Any]] | None | bool:
    morceaux: list[str] = []
    c = json.dumps(coin, ensure_ascii=False)
    precedentes = signatures_precedentes or {}
    signatures = dict(precedentes)
    jours_absents: list[str] = []
    jours_coins_absents: list[str] = []
    jours_modifies: list[str] = []
    jours_illisibles: list[str] = []
    for jour in RT._jours(debut_ms, fin_ms):
        signature = _signature_jour(root, "trades", jour)
        if signature is None:
            jours_absents.append(jour)
            continue
        ancienne = precedentes.get(jour)
        if ancienne is not None and ancienne != signature:
            jours_modifies.append(jour)
            continue
        if ancienne == signature:
            continue
        entree = RT._jour_du_magasin(root, "trades", jour, RT.COLONNES_TRADES, "trade_time")
        if entree is False:
            return False                         # déléguer au lecteur historique (ZIP/non compacté)
        if entree is None:
            jours_illisibles.append(jour)
            continue
        du_coin = RT._MagasinDesJours.coin(entree, coin)
        if du_coin is None:
            signatures[jour] = signature
            jours_coins_absents.append(jour)
            continue
        cols, temps = _colonnes(entree, du_coin, debut_ms, fin_ms)
        if not temps:
            signatures[jour] = signature
            continue
        fin = _fin("trades", jour, contextes=False)
        sortie_jour: list[str] = []
        for ts, p, q, vend, tid in zip(temps, cols["price"], cols["quantity"], cols["is_buyer_maker"],
                                       cols["trade_id"], strict=True):
            sortie_jour.append(f'{{"schema_version": {_SCHEMA_TRADES}, "coin": {c}, "exchange_ts_ms": {ts}, '
                               f'"price": {_f(float(p))}, "size": {_f(float(q))}, '
                               f'"aggressor_side": {_VENTE if vend else _ACHAT}, "tid": {int(tid)}{fin}')
        if _signature_jour(root, "trades", jour) != signature:
            jours_modifies.append(jour)
            continue
        morceaux.extend(sortie_jour)
        signatures[jour] = signature
    details = {"source_signatures": signatures, "jours_absents": jours_absents,
               "jours_coins_absents": jours_coins_absents,
               "jours_modifies": jours_modifies, "jours_illisibles": jours_illisibles}
    return "".join(morceaux), len(morceaux), details


def trades_texte(root: Path, coin: str, debut_ms: int, fin_ms: int) -> tuple[str, int] | None | bool:
    resultat = trades_texte_details(root, coin, debut_ms, fin_ms)
    if resultat is None or resultat is False:
        return resultat
    if not resultat[1] and (resultat[2]["jours_absents"] or resultat[2]["jours_coins_absents"]):
        return None
    return resultat[0], resultat[1]
