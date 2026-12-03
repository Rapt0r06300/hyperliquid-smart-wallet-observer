"""CE QUE LE PILOTE DU LABO LIT DU COFFRE (lecture seule) : est-il pret pour un corpus neuf, ou en est le certificateur,
jusqu'ou vont les donnees. Separe de ``labo_autonome.py`` le 2/12/2026.

Le pilote ne scelle rien, ne telecharge rien et ne touche jamais au certificateur : il regarde l'index du coffre, la date
de ses fichiers et le fichier d'avancement que le certificateur ecrit lui-meme.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

#: Ce que la preparation d'un corpus lit VRAIMENT dans le coffre. Mesure du 2/12/2026 sur une tranche reelle : les
#: 2 496 carnets gardes viennent tous de ``book_l2`` ; ``bbo``, ``micro_bbo``, ``micro_l2`` et ``venue_book`` sont
#: abandonnees apres 200 lignes, faute de champs de carnet. Le certificateur peut passer des jours sur les ``bbo``
#: (un fichier toutes les cinq a six minutes) : le corpus n'a pas a l'attendre.
FAMILLES_UTILES = ("fills_forward", "position", "book_l2")
#: Sans scellement d'une famille utile depuis ce delai, le certificateur travaille ailleurs : le corpus peut se preparer.
STABILITE_MIN_S = 1_800.0
#: Les prix externes que lit l'etude du portage : il faut les deux jambes (comptant et contrat).
MARCHES_EXTERNES = ("hyperliquid_spot", "hyperliquid_futures")


def _lire_json(chemin: Path) -> Any:
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def dernier_scellement_utile(racine: Path) -> float | None:
    """L'instant du dernier fichier scelle parmi les familles que le corpus lit (``FAMILLES_UTILES``), d'apres l'index du
    coffre et la date de ses fichiers. ``None`` si l'index est absent ou illisible a cet instant : on ne conclut rien.
    Lecture seule."""
    index = _lire_json(Path(racine) / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json")
    if not isinstance(index, dict) or not isinstance(index.get("shards"), list):
        return None
    dernier: float | None = None
    for shard in index["shards"]:
        if not isinstance(shard, dict) or shard.get("famille") not in FAMILLES_UTILES:
            continue
        try:
            instant = (Path(racine) / str(shard.get("shard") or "")).stat().st_mtime
        except OSError:
            continue
        if dernier is None or instant > dernier:
            dernier = instant
    return dernier


def fraicheur_des_donnees(racine: Path) -> dict[str, str | None]:
    """Jusqu'ou vont les donnees dont dependent les verdicts, en jours UTC « AAAA-MM-JJ » : le coffre (la famille utile la
    MOINS avancee) et les prix externes (le marche le moins avance). ``None`` quand ce n'est pas lisible : rien n'est
    suppose. Lecture seule ; le labo ne scelle ni ne telecharge rien a la place de Florent."""
    coffre = Path(racine) / "runtime" / "coffre_certifie"
    index = _lire_json(coffre / "LOCAL_INDEX.json")
    fins: dict[str, float] = {}
    if isinstance(index, dict) and isinstance(index.get("shards"), list):
        for shard in index["shards"]:
            if not isinstance(shard, dict) or shard.get("famille") not in FAMILLES_UTILES:
                continue
            instant = shard.get("ts_max_ms")
            if isinstance(instant, (int, float)) and not isinstance(instant, bool):
                fins[shard["famille"]] = max(fins.get(shard["famille"], 0.0), float(instant))
    jusqu_au = (datetime.fromtimestamp(min(fins.values()) / 1000.0, UTC).strftime("%Y-%m-%d")
                if len(fins) == len(FAMILLES_UTILES) else None)
    derniers: list[str] = []
    for marche in MARCHES_EXTERNES:
        try:
            jours = sorted(p.stem for p in (coffre / "externe" / "cryptohftdata" / marche / "mark_price").glob("*.parquet")
                           if len(p.stem) == 10)
        except OSError:
            jours = []
        if jours:
            derniers.append(jours[-1])
    return {"coffre_jusqu_au": jusqu_au, "externe_jusqu_au": min(derniers) if len(derniers) == len(MARCHES_EXTERNES) else None}


def coffre_utile_stable(dernier_scellement: float | None, maintenant: float) -> bool:
    """Vrai si ce que le corpus lit n'a plus ete scelle depuis ``STABILITE_MIN_S`` ; jamais vrai sans instant connu."""
    return dernier_scellement is not None and maintenant - float(dernier_scellement) >= STABILITE_MIN_S


def avancement_du_coffre(racine: Path) -> float | None:
    """Le pourcentage que le certificateur ecrit lui-meme pendant qu'il remplit le coffre ; ``None`` s'il ne tourne pas
    ou si son fichier ne le dit pas. Lecture seule : le pilote ne touche jamais au certificateur."""
    suivi = _lire_json(Path(racine) / "runtime" / "coffre_certifie" / "SUIVI_COFFRE.json")
    if not isinstance(suivi, dict) or suivi.get("termine") is True or suivi.get("active") is False:
        return None
    fait = suivi.get("pct")
    return float(fait) if isinstance(fait, (int, float)) and not isinstance(fait, bool) else None


def jours_neufs(plan_du_corpus: Mapping[str, Any] | None, plan_du_coffre: Mapping[str, Any] | None) -> float | None:
    """De combien de jours le coffre depasse le corpus (fin du plan du coffre moins fin du plan du corpus)."""
    try:
        ancien = float(plan_du_corpus["couverture"]["dernier_ms"])      # type: ignore[index]
        neuf = float(plan_du_coffre["couverture"]["dernier_ms"])        # type: ignore[index]
    except (TypeError, KeyError, ValueError):
        return None
    return round((neuf - ancien) / 86_400_000.0, 2)
