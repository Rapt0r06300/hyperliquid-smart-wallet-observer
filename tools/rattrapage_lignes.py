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


def contextes_texte(root: Path, coin: str, debut_ms: int, fin_ms: int) -> tuple[str, int] | None | bool:
    morceaux: list[str] = []
    c = json.dumps(coin, ensure_ascii=False)
    nombre = RT._nombre
    for jour in RT._jours(debut_ms, fin_ms):
        entree = RT._jour_du_magasin(root, "mark_price", jour, RT.COLONNES_MARQUES, "event_time")
        if entree is None or entree is False:
            return entree
        du_coin = RT._MagasinDesJours.coin(entree, coin)
        if du_coin is None:
            return None
        oi = RT._oi_du_coin(root, jour, coin)
        if oi is None:
            return False
        cols, temps = _colonnes(entree, du_coin, debut_ms, fin_ms)
        if not temps:
            continue
        fin = _fin("mark_price", jour, contextes=True)
        for ts, m, o, fr, valeur_oi in zip(temps, cols["mark_price"], cols["index_price"], cols["funding_rate"],
                                           RT._valeurs_oi(oi, temps), strict=True):
            mark, oracle = nombre(m), nombre(o)
            if not ((mark or 0) > 0 or (oracle or 0) > 0):
                continue                               # ni mark ni oracle : rien à dater, jamais réparé
            v = _f(valeur_oi)
            morceaux.append(f'{{"coin": {c}, "ts_ms": {ts}, "mark": {_f(mark)}, "oracle": {_f(oracle)}, '
                            f'"funding": {_f(nombre(fr))}, "oi": {v}, "open_interest": {v}{fin}')
    return "".join(morceaux), len(morceaux)


def trades_texte(root: Path, coin: str, debut_ms: int, fin_ms: int) -> tuple[str, int] | None | bool:
    morceaux: list[str] = []
    c = json.dumps(coin, ensure_ascii=False)
    for jour in RT._jours(debut_ms, fin_ms):
        entree = RT._jour_du_magasin(root, "trades", jour, RT.COLONNES_TRADES, "trade_time")
        if entree is None or entree is False:
            return entree
        du_coin = RT._MagasinDesJours.coin(entree, coin)
        if du_coin is None:
            return None
        cols, temps = _colonnes(entree, du_coin, debut_ms, fin_ms)
        if not temps:
            continue
        fin = _fin("trades", jour, contextes=False)
        for ts, p, q, vend, tid in zip(temps, cols["price"], cols["quantity"], cols["is_buyer_maker"],
                                       cols["trade_id"], strict=True):
            morceaux.append(f'{{"schema_version": {_SCHEMA_TRADES}, "coin": {c}, "exchange_ts_ms": {ts}, '
                            f'"price": {_f(float(p))}, "size": {_f(float(q))}, '
                            f'"aggressor_side": {_VENTE if vend else _ACHAT}, "tid": {int(tid)}{fin}')
    return "".join(morceaux), len(morceaux)
