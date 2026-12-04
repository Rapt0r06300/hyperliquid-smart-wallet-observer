"""Univers officiel des paires AU COMPTANT Hyperliquid (4/12/2026). Lecture seule.

POURQUOI (demande de Florent du 4/12/2026 : enregistrer les cotations du comptant). Sur le WebSocket, UN SEUL abonnement
à un nom inconnu fait fermer TOUTE la connexion (``univers_perps``) ; or les paires au comptant ne sont pas dans l'univers
des contrats : elles ont leurs propres noms (``PURR/USDC`` pour la paire canonique, ``@107``… pour les autres). Ce module
lit la liste officielle (``spotMeta``), la met en cache (6 h), et rend aussi le jeton de base de chaque paire (``@107`` →
``HYPE``, ``@142`` → ``UBTC``). Réseau et cache indisponibles : ``None`` — jamais un univers vide.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from hl_observer.collection.univers_perps import CACHE_MAX_AGE_S, poster_info
from hl_observer.instrument_identity import preserve_native_instrument_symbol
from hl_observer.ops.echec_silencieux import noter as _noter_echec

CACHE_COMPTANT = Path("runtime") / "data" / "hl_univers_comptant.json"
SCHEMA = "hypersmart.hl_univers_comptant.v1"


def noms_depuis_spot_meta(spot_meta: Any) -> dict[str, str]:
    """``{nom de la paire: jeton de base}`` d'une réponse ``spotMeta``."""
    if not isinstance(spot_meta, Mapping):
        return {}
    jetons = {t.get("index"): str(t.get("name")) for t in spot_meta.get("tokens") or () if isinstance(t, Mapping)}
    sortie: dict[str, str] = {}
    for paire in spot_meta.get("universe") or ():
        if not isinstance(paire, Mapping):
            continue
        nom = preserve_native_instrument_symbol(paire.get("name"))
        composants = paire.get("tokens") or []
        if nom and composants:
            sortie[nom] = jetons.get(composants[0], "?")
    return sortie


def charger_univers_comptant(root: str | Path, *, post: Callable[[Mapping[str, Any]], Any] = poster_info,
                             now: float | None = None, max_age_s: float = CACHE_MAX_AGE_S,
                             cache: Path = CACHE_COMPTANT) -> set[str] | None:
    """Les noms officiels des paires au comptant, depuis le cache s'il est récent, sinon depuis l'API ; à défaut le
    dernier cache connu ; ni l'un ni l'autre : ``None``."""
    t = time.time() if now is None else now
    chemin = Path(root) / cache
    ancien: dict[str, Any] | None = None
    try:
        lu = json.loads(chemin.read_text(encoding="utf-8"))
        if isinstance(lu, dict) and lu.get("schema") == SCHEMA and isinstance(lu.get("paires"), dict):
            ancien = lu
    except (OSError, ValueError):
        ancien = None
    if ancien is not None and t * 1000 - float(ancien.get("maj_ms") or 0) <= max_age_s * 1000:
        return set(ancien["paires"])
    try:
        paires = noms_depuis_spot_meta(post({"type": "spotMeta"}))
    except (OSError, ValueError):
        paires = {}
    if paires:
        try:
            chemin.parent.mkdir(parents=True, exist_ok=True)
            temporaire = chemin.with_name(chemin.name + ".partial")
            temporaire.write_text(json.dumps({"schema": SCHEMA, "maj_ms": int(t * 1000), "paires": paires,
                                              "source": "hyperliquid:/info:spotMeta", "read_only": True},
                                             ensure_ascii=False), encoding="utf-8")
            temporaire.replace(chemin)
        except OSError as exc:
            _noter_echec("collection/univers_comptant.py:ecriture_du_cache", exc)
        return set(paires)
    if ancien is not None:
        return set(ancien["paires"])
    return None


__all__ = ["CACHE_COMPTANT", "charger_univers_comptant", "noms_depuis_spot_meta"]
