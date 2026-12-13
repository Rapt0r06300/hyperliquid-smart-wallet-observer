"""Helpers PARTAGÉS des plugins de la vague 1. Lecture SEULE : les plugins lisent le bbo_tape du main
(runtime/data, jamais écrit) et la data isolée du labo (runtime/research_lab/data). Format de signal commun.

Tout est PUR/déterministe pour être testable. Aucun réseau, aucun /exchange.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from hl_observer.research_parallel import isolation as ISO


class JsonlIntegrityError(ValueError):
    """Une source JSONL est illisible ou invalide; aucun sous-ensemble invalide n'est exploitable."""


class LabJsonlIntegrityError(JsonlIntegrityError):
    """Erreur d'intégrité localisée dans un flux isolé du laboratoire."""


def _rejeter_constante_json(value: str) -> None:
    raise ValueError(f"constante JSON non standard: {value}")


def _contient_nombre_non_fini(value: object) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(_contient_nombre_non_fini(item) for item in value.values())
    if isinstance(value, list):
        return any(_contient_nombre_non_fini(item) for item in value)
    return False


def _nombre_fini(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def _checksum_valide(row: dict) -> bool:
    checksum = row.get("checksum")
    if checksum is None:
        return True
    if (
        not isinstance(checksum, str)
        or len(checksum) not in {12, 64}
        or any(char not in "0123456789abcdef" for char in checksum)
    ):
        return False
    body = {key: value for key, value in row.items() if key != "checksum"}
    expected = hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[: len(checksum)]
    return checksum == expected


def _lire_lignes_finales(path: Path, limite: int, *, taille_bloc: int = 64 * 1024) -> list[str]:
    """Lit les dernières lignes en mémoire bornée, sans parcourir ni garder le préfixe du fichier."""
    if isinstance(limite, bool) or not isinstance(limite, int) or limite < 0:
        raise ValueError("limite doit être un entier positif ou nul")
    if isinstance(taille_bloc, bool) or not isinstance(taille_bloc, int) or taille_bloc <= 0:
        raise ValueError("taille_bloc doit être un entier strictement positif")
    if limite == 0:
        return []
    blocs: list[bytes] = []
    position = 0
    nombre_sauts = 0
    with path.open("rb") as source:
        source.seek(0, 2)
        position = source.tell()
        while position > 0 and nombre_sauts <= limite:
            taille = min(taille_bloc, position)
            position -= taille
            source.seek(position)
            bloc = source.read(taille)
            blocs.append(bloc)
            nombre_sauts += bloc.count(b"\n")
    contenu = b"".join(reversed(blocs))
    if position > 0:
        debut_ligne = contenu.find(b"\n")
        if debut_ligne < 0:
            return []
        contenu = contenu[debut_ligne + 1 :]
    lignes = contenu.decode("utf-8").splitlines()
    return lignes[-limite:]


def _valider_lignes_lab(p: Path, lignes, *, fenetre: bool) -> list[dict]:
    out: list[dict] = []
    decoder = json.JSONDecoder(parse_constant=_rejeter_constante_json)
    for line_number, line in lignes:
        if not line.strip():
            continue
        emplacement = f"ligne fenêtre {line_number}" if fenetre else f"ligne {line_number}"
        try:
            row = decoder.decode(line)
        except ValueError as exc:
            raise LabJsonlIntegrityError(f"{p}: JSON invalide {emplacement}") from exc
        if not isinstance(row, dict):
            raise LabJsonlIntegrityError(f"{p}: objet JSON attendu {emplacement}")
        if _contient_nombre_non_fini(row):
            raise LabJsonlIntegrityError(f"{p}: nombre non fini {emplacement}")
        if not _checksum_valide(row):
            raise LabJsonlIntegrityError(f"{p}: checksum invalide {emplacement}")
        out.append(row)
    return out


def signal(ts_ms, coin, sens, variante, **extra) -> dict:
    """Ligne de signal SHADOW (jamais un ordre). sens +1 = biais long, −1 = biais short."""
    return {"kind": "SIGNAL_SHADOW", "ts_ms": int(ts_ms), "coin": str(coin), "sens": int(sens),
            "variante": variante, "real_execution": False, **extra}


def charger_lab_jsonl(root: Path, flux: str, *, limite: int | None = 20000) -> list[dict]:
    """Lit une fenêtre JSONL bornée ou le fichier complet; absent -> [] (deny-by-default).

    La fenêtre bornée ne scanne pas le préfixe. Chaque ligne sélectionnée est validée intégralement;
    ``limite=None`` vérifie tout le fichier. Une ligne invalide ne produit jamais de liste partielle.
    """
    if limite is not None and (
        isinstance(limite, bool) or not isinstance(limite, int) or limite < 0
    ):
        raise ValueError("limite doit être un entier positif, nul ou None")
    p = ISO.lab_root(root) / "data" / f"{flux}.jsonl"
    try:
        if limite is None:
            with p.open(encoding="utf-8") as source:
                return _valider_lignes_lab(p, enumerate(source, start=1), fenetre=False)
        lignes = _lire_lignes_finales(p, limite)
        return _valider_lignes_lab(p, enumerate(lignes, start=1), fenetre=True)
    except FileNotFoundError:
        return []
    except UnicodeDecodeError as exc:
        raise LabJsonlIntegrityError(f"{p}: encodage UTF-8 invalide") from exc
    except OSError as exc:
        raise LabJsonlIntegrityError(f"{p}: lecture impossible ({exc})") from exc


def series_par_coin(recs: list[dict], champ: str, *, ts_champ: str = "ts_wall_ms") -> dict:
    """{coin: [(ts, valeur)] trié}; ignore les valeurs absentes, non numériques ou non finies."""
    out: dict[str, list] = {}
    for r in recs:
        c = r.get("coin")
        v = r.get(champ)
        t = r.get(ts_champ)
        if c is None or v is None or t is None:
            continue
        try:
            timestamp, value = float(t), float(v)
        except (TypeError, ValueError, OverflowError):
            continue
        if isinstance(t, bool) or isinstance(v, bool) or not math.isfinite(timestamp) or not math.isfinite(value):
            continue
        out.setdefault(str(c), []).append((timestamp, value))
    for c in out:
        out[c].sort()
    return out


def prix_bbo_hl(root: Path, coins, *, ds_ms: float = 5000.0, limite_lignes: int = 400000) -> dict:
    """{coin: [(ts_wall_ms, bid, ask)] trié} depuis le bbo_tape HL du main (LECTURE SEULE, jamais écrit).
    Lit la fenêtre la plus récente; ligne illisible/non finie dans cette fenêtre => refus complet.
    Downsample 1/ds_ms. Vide si le tape est absent."""
    p = Path(root) / "runtime" / "data" / "bbo_tape.jsonl"
    coins = tuple(coins)
    cible = set(coins)
    bucketed: dict[str, dict[int, tuple[float, float, float]]] = {c: {} for c in coins}
    largeur = _nombre_fini(ds_ms)
    if largeur is None or largeur <= 0:
        raise ValueError("ds_ms doit être fini et strictement positif")
    if isinstance(limite_lignes, bool) or not isinstance(limite_lignes, int) or limite_lignes < 0:
        raise ValueError("limite_lignes doit être un entier positif ou nul")
    try:
        decoder = json.JSONDecoder(parse_constant=_rejeter_constante_json)
        lignes = _lire_lignes_finales(p, limite_lignes)
        for line_number, line in enumerate(lignes, start=1):
            try:
                q = decoder.decode(line)
            except ValueError as exc:
                raise JsonlIntegrityError(f"{p}: JSON invalide ligne fenêtre {line_number}") from exc
            if not isinstance(q, dict):
                raise JsonlIntegrityError(f"{p}: objet JSON attendu ligne fenêtre {line_number}")
            if q.get("venue") != "HL":
                continue
            c = q.get("coin")
            if not isinstance(c, str):
                raise JsonlIntegrityError(f"{p}: coin invalide ligne fenêtre {line_number}")
            if c not in cible:
                continue
            ts = _nombre_fini(q.get("ts_wall_ms"))
            bid = _nombre_fini(q.get("bid"))
            ask = _nombre_fini(q.get("ask"))
            if ts is None or bid is None or ask is None:
                raise JsonlIntegrityError(f"{p}: timestamp/prix invalide ligne fenêtre {line_number}")
            if bid <= 0 or ask <= bid:
                continue
            bucket = int(ts // largeur)
            previous = bucketed[c].get(bucket)
            if previous is None or ts < previous[0]:
                bucketed[c][bucket] = (ts, bid, ask)
    except FileNotFoundError:
        return {c: [] for c in coins}
    except UnicodeDecodeError as exc:
        raise JsonlIntegrityError(f"{p}: encodage UTF-8 invalide") from exc
    except OSError as exc:
        raise JsonlIntegrityError(f"{p}: lecture impossible ({exc})") from exc
    return {coin: sorted(rows.values(), key=lambda row: row[0]) for coin, rows in bucketed.items()}


def regime_courant(root: Path) -> dict:
    """Régime écrit par REGIME_ROUTER. Absent -> régime permissif par défaut (aucun plugin bloqué),
    mais deny-by-default sur la QUALITÉ : sans mesure, un plugin doit lui-même s'abstenir si sa data manque."""
    p = ISO.lab_root(root) / "data" / "regime.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"autorises": None}          # None = pas de filtre (le routeur n'a pas encore tourné)


def autorise(regime: dict, plugin_id: str) -> bool:
    aut = regime.get("autorises")
    return True if aut is None else (plugin_id in aut)


__all__ = [
    "signal",
    "JsonlIntegrityError",
    "LabJsonlIntegrityError",
    "charger_lab_jsonl",
    "series_par_coin",
    "prix_bbo_hl",
    "regime_courant",
    "autorise",
]
