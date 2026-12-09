"""Admission commune des tables exploratoires PAPER (D40/D41)."""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

TABLE_MAX_AGE_MS = 3 * 86_400_000
_FROZEN = "copy_prelim_gele_v1.json"
_SOURCES = {"candles_5m", "candles_1m", "allmids"}
_NUMERIC = ("edge_brut_bps", "horizon_ms", "net_bps", "stop_bps", "take_profit_bps")


def _objet_sans_doublons(paires: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for cle, valeur in paires:
        if cle in result:
            raise ValueError(f"CLE_DUPLIQUEE:{cle}")
        result[cle] = valeur
    return result


def _constante_invalide(valeur: str) -> None:
    raise ValueError(f"NOMBRE_NON_FINI:{valeur}")


def _nombre_fini(valeur: object) -> bool:
    try:
        return type(valeur) in (int, float) and math.isfinite(valeur)
    except OverflowError:
        return False


def lire_table_paper(chemin: Path, *, maintenant_ms: int | None = None) -> tuple[dict[str, dict], str, int | None]:
    """Renvoie table, verdict et âge. Seul ABSENTE permet de passer au repli."""
    try:
        d = json.loads(chemin.read_text(encoding="utf-8"), object_pairs_hook=_objet_sans_doublons,
                       parse_constant=_constante_invalide)
    except FileNotFoundError:
        return {}, "ABSENTE", None
    except (OSError, ValueError, RecursionError):
        return {}, "ILLISIBLE", None
    if not isinstance(d, dict) or not isinstance(d.get("table"), dict):
        return {}, "SCHEMA_INVALIDE", None
    if not isinstance(d.get("source_prix"), str) or d["source_prix"] not in _SOURCES:
        return {}, "SOURCE_INCONNUE", None
    if chemin.name == _FROZEN:
        gel, produit = d.get("gele_le_ms"), d.get("source_maj_ms")
        if d.get("version") != "v1" or type(gel) is not int or type(produit) is not int or not 0 < produit <= gel:
            return {}, "PROVENANCE_GEL_INCOMPLETE", None
    else:
        produit = d.get("maj_ms")
    now = time.time_ns() // 1_000_000 if maintenant_ms is None else maintenant_ms
    if type(produit) is not int or not 0 < produit <= now:
        return {}, "DATE_INVALIDE", None
    if chemin.name == _FROZEN and gel > now:
        return {}, "DATE_INVALIDE", None
    age = now - produit
    if age > TABLE_MAX_AGE_MS:
        return {}, "PERIMEE", age

    table = {}
    for coin, ligne in d["table"].items():
        if not coin or coin.strip() != coin or not isinstance(ligne, dict):
            return {}, "LIGNE_INVALIDE", age
        cle = coin.upper()
        if cle in table:
            return {}, "IDENTITES_AMBIGUES", age
        for champ in _NUMERIC:
            valeur = ligne.get(champ)
            if champ in ("edge_brut_bps", "horizon_ms") or valeur is not None:
                if not _nombre_fini(valeur):
                    return {}, "LIGNE_INVALIDE", age
        if ligne["horizon_ms"] <= 0 or any(
            ligne.get(champ) is not None and ligne[champ] <= 0 for champ in ("stop_bps", "take_profit_bps")
        ):
            return {}, "LIGNE_INVALIDE", age
        table[cle] = ligne
    return (table, "ADMIS", age) if table else ({}, "VIDE", age)


def charger_table_paper(chemins, *, maintenant_ms: int | None = None) -> dict[str, dict]:
    for chemin in chemins:
        table, verdict, _age = lire_table_paper(chemin, maintenant_ms=maintenant_ms)
        if verdict != "ABSENTE":
            return table
    return {}
