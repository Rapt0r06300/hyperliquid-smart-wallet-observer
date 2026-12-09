"""Famille ``position_rattrapee`` : positions des vaults RATTRAPÉES depuis les fills de la source (8/12/2026).

Florent, 8/12/2026 : « Il ne faut pas de trou ! » puis « on invente pas on rattrape ! ». Produites par
``tools/rattraper_positions.py`` seulement quand la DOUBLE PREUVE tient (chaîne ``startPosition`` des fills + photos
observées avant ET après, coin par coin). Elles ne sont pas une reconstruction libre : la garde
``SOURCES_NON_CERTIFIABLES`` (« RECONSTRUIT », « INFERRED », « ESTIM »…) reste entière pour tout le reste. Une ligne
n'entre que si elle porte sa preuve, sa source exacte et AUCUNE heure de réception (on ne l'a pas reçue).
"""
from __future__ import annotations

from typing import Any

from hl_observer.datasets.coffre_socle import (
    _FUTUR_TOLERANCE_MS,
    PASS,
    QUARANTAINE,
    _canonical_coin,
    _entier_positif,
    _nombre_fini,
)

FAMILLE_POSITION_RATTRAPEE = "position_rattrapee"
SOURCE_RATTRAPAGE_FILLS = "RATTRAPAGE_FILLS"
SCHEMA_POSITION_RATTRAPEE = "hypersmart.copy_vault_positions_rattrapees.v1"
CONTROLE_RATTRAPAGE = "chaine_startPosition_et_ancres_observees"


def certifier_position_rattrapee(record: Any, *, source: str, now_ms: int,
                                 ) -> tuple[dict[str, Any] | None, str, str]:
    """Valide si : source exacte, compte, coin, taille finie, instant causal STRICTEMENT entre ses deux ancres
    observées, contrôle déclaré, aucune heure de réception, jamais éligible au causal."""
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    if record.get("source") != SOURCE_RATTRAPAGE_FILLS:
        return None, QUARANTAINE, "source_inattendue"
    if record.get("received_at_ms") is not None:
        return None, QUARANTAINE, "heure_de_reception_inventee"
    if record.get("causal_forward_eligible") is not False:
        return None, QUARANTAINE, "rattrapee_jamais_causale"
    compte = str(record.get("vault") or "").strip().lower()
    if not (compte.startswith("0x") and len(compte) == 42):
        return None, QUARANTAINE, "compte_absent"
    coin = _canonical_coin(record.get("coin"))
    if not coin:
        return None, QUARANTAINE, "coin_absent"
    if _nombre_fini(record.get("szi")) is None:
        return None, QUARANTAINE, "taille_invalide"
    ts = _entier_positif(record.get("ts_ms"))
    if ts is None:
        return None, QUARANTAINE, "timestamp_absent"
    if ts > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    preuve = record.get("preuve")
    if not isinstance(preuve, dict) or preuve.get("controle") != CONTROLE_RATTRAPAGE:
        return None, QUARANTAINE, "preuve_absente"
    avant, apres = _entier_positif(preuve.get("ancre_avant_ms")), _entier_positif(preuve.get("ancre_apres_ms"))
    if avant is None or apres is None or not (avant < ts < apres):
        return None, QUARANTAINE, "hors_de_ses_ancres"
    out = dict(record)
    out["coin"] = coin
    return out, PASS, ""


def identite_position_rattrapee(record: dict[str, Any]) -> tuple[Any, ...]:
    return ("position_rattrapee", record.get("vault"), record.get("coin"), record.get("ts_ms"), record.get("rang"),
            record.get("szi"))


__all__ = ["CONTROLE_RATTRAPAGE", "FAMILLE_POSITION_RATTRAPEE", "SCHEMA_POSITION_RATTRAPEE",
           "SOURCE_RATTRAPAGE_FILLS", "certifier_position_rattrapee", "identite_position_rattrapee"]
