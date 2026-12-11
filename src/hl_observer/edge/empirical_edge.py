"""UN EDGE EST UN MOUVEMENT DE PRIX ATTENDU — pas un score de vote (2026-07-11).

LA CAUSE RACINE DU PnL NÉGATIF.

`fusion_paper_engine_adapter._consensus_edge_remaining_bps` calculait l'« edge » qui autorise
CHAQUE entrée de copie comme ceci :

    dominance    = |long_score - short_score| / total      # un score de VOTE entre wallets
    gross_signal = dominance * 45.0 + bonus                # <- 45. D'ou vient 45 ? De nulle part.
    edge         = gross_signal - 18.0

**Ce nombre n'a JAMAIS touche un prix.** Ce n'est pas un mouvement attendu, ce n'est pas une
mesure : c'est un score de consensus converti en points de base par une formule inventee.

Le code l'avoue lui-meme :

    "edge_source": "CONSENSUS_VOTE_PROXY_NOT_EMPIRICAL",
    "edge_is_empirical": False,

Consequence : le seuil `min_edge` comparait une VALEUR INVENTEE a un plancher. Tous les reglages de
ce seuil -- les miens, ceux de Codex -- portaient sur un chiffre qui ne decrit pas le marche. C'est
pourquoi aucun n'a jamais rien change. Et c'est pourquoi le bot ouvrait des positions que
l'`opportunity_report` (qui, lui, mesure un edge REEL) refusait au meme instant.

CE MODULE POSE LA REGLE :

    Un edge est soit MESURE sur des prix reels, soit il n'existe pas.
    Pas de mesure -> pas d'edge -> NO_TRADE.

Il ne fabrique aucun chiffre. Il ne promet aucun PnL. Il rend `is_empirical=False` quand la mesure
manque -- et le gate refuse. **Deny-by-default.**

⚠️ CONSEQUENCE ASSUMEE : tant qu'aucun edge empirique n'est calibre, le moteur de copie
**n'ouvrira plus rien**. C'est le resultat HONNETE : on a mesure (24 133 signaux, hors echantillon)
que le copy-trading n'a pas d'edge -- meme a cout zero. Un bot qui refuse de trader sans edge n'est
pas casse : il est enfin lucide.

PUR, sans I/O reseau. Aucun ordre reel.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

# Deny-by-default : exiger un edge EMPIRIQUE. Mettre "0" retablit l'ancien proxy (A/B seulement).
ENV_REQUIRE_EMPIRICAL = "HYPERSMART_REQUIRE_EMPIRICAL_EDGE"
# Table de calibration mesuree hors echantillon (produite par la recherche, jamais a la main).
ENV_CALIBRATION_PATH = "HYPERSMART_EDGE_CALIBRATION_PATH"
DEFAUT_CALIBRATION = "runtime/calibration/empirical_edge.json"

REFUS_NON_EMPIRIQUE = "EDGE_NOT_EMPIRICAL_NO_TRADE"
REFUS_CALIBRATION_ABSENTE = "EDGE_CALIBRATION_MISSING_NO_TRADE"
REFUS_ECHANTILLON_TROP_PETIT = "EDGE_CALIBRATION_SAMPLE_TOO_SMALL_NO_TRADE"

HORIZON_EDGE_MS = 30_000
REFUS_CALIBRATION_INVALIDE = "EDGE_CALIBRATION_INVALID_NO_TRADE"

# Sous ce nombre d'observations, une "mesure" est du bruit deguise en science.
MIN_ECHANTILLON = 200


def _vrai(nom: str, defaut: str = "1") -> bool:
    return str(os.environ.get(nom, defaut)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class EmpiricalEdge:
    """Un edge, et la VERITE sur son origine. `is_empirical=False` => on ne trade pas."""

    value_bps: float
    is_empirical: bool
    source: str
    sample_size: int = 0
    horizon_ms: int = 0
    measured_at: str = ""
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "edge_remaining_bps": round(self.value_bps, 6),
            "edge_is_empirical": self.is_empirical,
            "edge_source": self.source,
            "edge_sample_size": self.sample_size,
            "edge_horizon_ms": self.horizon_ms,
            "edge_measured_at": self.measured_at,
            "edge_note": self.note,
        }


def no_empirical_edge(raison: str, *, note: str = "") -> EmpiricalEdge:
    """Aucun edge mesurable. On le DIT, on n'invente pas un chiffre a la place."""
    return EmpiricalEdge(
        value_bps=0.0,
        is_empirical=False,
        source=raison,
        note=note or "aucune mesure disponible : on ne fabrique pas un edge",
    )


def _finite_float(value: Any) -> float | None:
    """Convert a numeric input without allowing extreme integers to escape as OverflowError."""
    try:
        converted = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return converted if math.isfinite(converted) else None


def load_calibration(path: str | None = None) -> Mapping[str, Any] | None:
    """Charge la table d'edge MESURE (hors echantillon). Absente = etat vide honnete."""
    p = Path(path or os.environ.get(ENV_CALIBRATION_PATH, "") or DEFAUT_CALIBRATION)
    try:
        if not p.exists():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None                      # illisible = absente. On ne devine pas son contenu.
    return data if isinstance(data, dict) else None


def edge_from_calibration(
    *,
    signal_age_ms: float | None,
    calibration: Mapping[str, Any] | None = None,
) -> EmpiricalEdge:
    """Return only a point-in-time measurement from a valid, non-overlapping 30s table.

    Bands are sorted before lookup so file order cannot select a contradictory result. Gaps
    remain unmeasured and therefore never authorize extrapolation.
    """
    table = calibration if calibration is not None else load_calibration()
    if not isinstance(table, Mapping) or not table:
        return no_empirical_edge(
            REFUS_CALIBRATION_ABSENTE,
            note="aucune table d'edge mesuree : le bot refuse de trader sur un chiffre invente",
        )

    bands = table.get("bands")
    if not isinstance(bands, list) or not bands:
        return no_empirical_edge(REFUS_CALIBRATION_ABSENTE, note="table de calibration vide")

    table_horizon = table.get("horizon_ms")
    if type(table_horizon) is not int or table_horizon != HORIZON_EDGE_MS:
        return no_empirical_edge(REFUS_CALIBRATION_INVALIDE, note="horizon de calibration absent, invalide ou incompatible")
    source = table.get("source")
    measured_at = table.get("measured_at")
    if not isinstance(source, str) or not source.strip() or not isinstance(measured_at, str) or not measured_at.strip():
        return no_empirical_edge(REFUS_CALIBRATION_INVALIDE, note="provenance ou horodatage de calibration absent")

    age = None if isinstance(signal_age_ms, bool) else _finite_float(signal_age_ms)
    if not isinstance(signal_age_ms, (int, float)) or age is None or age < 0:
        return no_empirical_edge(
            REFUS_NON_EMPIRIQUE,
            note="age du signal invalide ou inconnu : sans fraicheur, l'edge n'est pas mesurable",
        )

    parsed: list[tuple[int, int, float, int, str]] = []
    for index, band in enumerate(bands):
        if not isinstance(band, Mapping):
            return no_empirical_edge(REFUS_CALIBRATION_INVALIDE, note=f"bande {index} invalide")
        age_min, age_max = band.get("age_min_ms"), band.get("age_max_ms")
        value, sample_size = band.get("edge_bps"), band.get("sample_size")
        band_horizon = band.get("horizon_ms", table_horizon)
        note = band.get("note", "")
        value_float = None if isinstance(value, bool) else _finite_float(value)
        if (type(age_min) is not int or type(age_max) is not int or age_min < 0 or age_max <= age_min
                or not isinstance(value, (int, float)) or value_float is None
                or type(sample_size) is not int or sample_size < 0
                or type(band_horizon) is not int or band_horizon != HORIZON_EDGE_MS
                or not isinstance(note, str)):
            return no_empirical_edge(REFUS_CALIBRATION_INVALIDE, note=f"champs invalides dans la bande {index}")
        parsed.append((age_min, age_max, value_float, sample_size, note))

    parsed.sort(key=lambda band: (band[0], band[1]))
    for previous, current in zip(parsed, parsed[1:]):
        if current[0] < previous[1]:
            return no_empirical_edge(REFUS_CALIBRATION_INVALIDE, note="bandes de calibration chevauchantes")

    for age_min, age_max, value, sample_size, note in parsed:
        if age_min <= age < age_max:
            if sample_size < MIN_ECHANTILLON:
                return no_empirical_edge(
                    REFUS_ECHANTILLON_TROP_PETIT,
                    note=f"bande mesuree sur {sample_size} observations (< {MIN_ECHANTILLON}) : c'est du bruit",
                )
            return EmpiricalEdge(
                value_bps=value,
                is_empirical=True,
                source=source.strip(),
                sample_size=sample_size,
                horizon_ms=HORIZON_EDGE_MS,
                measured_at=measured_at.strip(),
                note=note,
            )

    return no_empirical_edge(
        REFUS_NON_EMPIRIQUE,
        note=f"aucune bande mesuree ne couvre un signal de {age:.0f} ms",
    )

def empirical_edge_refusal(edge: EmpiricalEdge | None) -> str:
    """Le GATE. "" = on peut continuer. Sinon : le motif du refus.

    DENY-BY-DEFAULT : sans edge empirique, on ne trade pas. Le flag permet de retablir l'ancien
    proxy UNIQUEMENT pour une comparaison A/B -- jamais comme comportement par defaut.
    """
    require_empirical = _vrai(ENV_REQUIRE_EMPIRICAL, "1")
    if edge is None:
        return REFUS_NON_EMPIRIQUE if require_empirical else ""
    if not isinstance(edge, EmpiricalEdge):
        return REFUS_CALIBRATION_INVALIDE

    # This gate is also the last check before the PAPER adapter consumes value_bps. Do not rely
    # only on edge_from_calibration(): callers, stale adapters, or corrupted in-memory objects
    # can construct EmpiricalEdge directly. The explicit A/B switch may bypass the empirical
    # requirement, but never the integrity checks on a value that would enter the PAPER ledger.
    value = None if isinstance(edge.value_bps, bool) else _finite_float(edge.value_bps)
    if (type(edge.is_empirical) is not bool or value is None
            or type(edge.sample_size) is not int or edge.sample_size < 0
            or type(edge.horizon_ms) is not int or edge.horizon_ms < 0
            or not isinstance(edge.source, str) or not isinstance(edge.measured_at, str)
            or not isinstance(edge.note, str)):
        return REFUS_CALIBRATION_INVALIDE
    if edge.is_empirical and (
            edge.sample_size < MIN_ECHANTILLON
            or edge.horizon_ms != HORIZON_EDGE_MS
            or not edge.source.strip()
            or not edge.measured_at.strip()):
        return REFUS_CALIBRATION_INVALIDE

    if not require_empirical:
        return ""                        # mode A/B explicite, après validation de l'intégrité
    if not edge.is_empirical:
        return edge.source or REFUS_NON_EMPIRIQUE
    return ""


__all__ = [
    "DEFAUT_CALIBRATION",
    "ENV_CALIBRATION_PATH",
    "ENV_REQUIRE_EMPIRICAL",
    "MIN_ECHANTILLON",
    "HORIZON_EDGE_MS",
    "REFUS_CALIBRATION_ABSENTE",
    "REFUS_CALIBRATION_INVALIDE",
    "REFUS_ECHANTILLON_TROP_PETIT",
    "REFUS_NON_EMPIRIQUE",
    "EmpiricalEdge",
    "edge_from_calibration",
    "empirical_edge_refusal",
    "load_calibration",
    "no_empirical_edge",
]
