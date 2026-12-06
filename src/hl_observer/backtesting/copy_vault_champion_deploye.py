"""LE CLIQUET LABO -> MOTEUR : un champion vérifié, jamais appliqué tout seul.

POURQUOI CE MODULE EXISTE A PART. Ces trois fonctions vivaient dans `copy_vault_local_lab.py`, que
la protection du champion par tranche a reporte au-dessus de son plafond de lignes. Elles forment
un ensemble : ce qui ECRIT le champion, ce qui le RELIT, et le raccourci qui en tire un seuil.

CE QU'IL FAUT SAVOIR AVANT D'Y TOUCHER :

* un résultat TRAIN ou un replay historique n'est pas un champion : l'écriture exige le reçu
  courant, chaîné et vérifié, ainsi qu'un reçu forward PAPER observé directement après gel ;
* l'écriture est ATOMIQUE et fail-closed : temporaire, `fsync`, puis `os.replace`. Une preuve
  absente, périmée ou incompatible n'écrit rien ;
* le moteur ne l'applique QUE s'il opte explicitement. L'opt-in est une porte supplémentaire,
  jamais un substitut aux preuves économiques.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hl_observer.alerts.durability import SingleWriterFileLock

#: Le fichier du cliquet, relatif a la racine du depot. Chemin UNIQUE : voir l'avertissement
#: ci-dessus sur les campagnes qui ne couvrent qu'une tranche.
CHEMIN_CHAMPION_DEPLOYE = ("runtime", "champion_deploye.json")
_SCHEMA_DEPLOY = "hypersmart.copy_vault_champion_deploy.v2"


def _canonical_sha256(value: object) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _record_proves_current_champion_unlocked(
    root: Path, best: Mapping[str, Any], proof: Mapping[str, Any]
) -> bool:
    """Validate the champion while the caller owns the registry writer lock."""
    try:
        candidate_id = str(best.get("candidate_id") or "")
        candidate_params = best.get("candidate")
        candidate_hash = best.get("parameters_sha256")
        if not isinstance(candidate_params, Mapping):
            return False
        if (
            proof.get("schema_version") != "hypersmart.copy_vault_local_improvement.v2"
            or proof.get("lifecycle_status") != "CHAMPION_VERIFIED"
            or proof.get("classification") != "ECONOMICALLY_PROVEN_IMPROVEMENT"
            or proof.get("family") != "copy_vault"
            or proof.get("candidate_id") != candidate_id
            or proof.get("candidate_status") != "PROVEN"
            or proof.get("economically_proven") is not True
            or proof.get("heldout_evaluated") is not True
            or proof.get("data_complete") is not True
            or proof.get("paper_read_only") is not True
            or proof.get("real_execution") is not False
        ):
            return False
        frozen = proof.get("candidate")
        frozen = frozen.get("freeze") if isinstance(frozen, Mapping) else None
        frozen_params = frozen.get("parameters") if isinstance(frozen, Mapping) else None
        if (
            not isinstance(frozen_params, Mapping)
            or dict(frozen_params) != dict(candidate_params)
            or frozen.get("parameters_sha256") != candidate_hash
            or not isinstance(candidate_hash, str)
            or len(candidate_hash) != 64
        ):
            return False
        proof_view = dict(proof)
        proof_view["selected_candidate"] = proof.get("candidate")
        proof_view["status"] = proof.get("candidate_status")
        from hl_observer.backtesting.copy_vault_local_lab import (
            _campaign_engine_source_sha256,
            _has_complete_economic_proof,
            _load_improvement_history_unlocked,
            _load_pipeline,
        )

        if (
            not _has_complete_economic_proof(proof_view, root=root)
            or proof.get("engine_source_sha256")
            != _campaign_engine_source_sha256(_load_pipeline())
        ):
            return False
        registry = root / "runtime" / "codex_research" / "copy_vault_improvements"
        current_path = registry / "CURRENT_CHAMPION.json"
        history_path = registry / "HISTORY.jsonl"
        lock_path = registry / ".HISTORY.lock"
        if any(path.is_symlink() for path in (registry, current_path, history_path, lock_path)):
            return False
        def current_record_is_proven() -> bool:
            current = json.loads(current_path.read_text(encoding="utf-8"))
            if not isinstance(current, Mapping) or dict(current) != dict(proof):
                return False
            history = _load_improvement_history_unlocked(root)
            return any(row == dict(current) for row in history)

        return current_record_is_proven()
    except Exception:
        return False


def _record_proves_current_champion(
    root: Path, best: Mapping[str, Any], proof: Mapping[str, Any]
) -> bool:
    """Accept only the current, hash-chained champion with a direct live-forward receipt."""
    try:
        root = Path(root)
        registry = root / "runtime" / "codex_research" / "copy_vault_improvements"
        current_path = registry / "CURRENT_CHAMPION.json"
        history_path = registry / "HISTORY.jsonl"
        lock_path = registry / ".HISTORY.lock"
        if any(path.is_symlink() for path in (registry, current_path, history_path, lock_path)):
            return False
        with SingleWriterFileLock(lock_path):
            return _record_proves_current_champion_unlocked(root, best, proof)
    except Exception:
        return False


def _ecrire_champion_deploye(
    root: str | Path,
    best: Mapping[str, Any],
    *,
    verification: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> Path | None:
    """Écrit uniquement un champion courant muni de preuves OOS et forward directes.

    Une sélection TRAIN, un opt-in, ou un forward reconstruit ne satisfont pas ce contrat.
    L'écriture échoue en mode fermé si la preuve n'est pas le champion courant du registre
    append-only et si son reçu ne décrit pas des observations PAPER directement observées.
    """
    descriptor: int | None = None
    temp_path: Path | None = None
    try:
        if not isinstance(best, Mapping) or not isinstance(verification, Mapping):
            return None
        params = best.get("candidate")
        if not isinstance(params, Mapping):
            return None
        root = Path(root)
        registry = root / "runtime" / "codex_research" / "copy_vault_improvements"
        current_path = registry / "CURRENT_CHAMPION.json"
        history_path = registry / "HISTORY.jsonl"
        lock_path = registry / ".HISTORY.lock"
        if (
            not registry.is_dir()
            or not current_path.is_file()
            or not history_path.is_file()
            or any(path.is_symlink() for path in (registry, current_path, history_path, lock_path))
        ):
            return None
        # Le reçu doit rester courant jusqu'à la publication atomique. Garder le même verrou
        # que le registre empêche une promotion concurrente de se glisser entre ces deux actes.
        with SingleWriterFileLock(lock_path):
            if not _record_proves_current_champion_unlocked(root, best, verification):
                return None
            runtime_dir = root / CHEMIN_CHAMPION_DEPLOYE[0]
            if runtime_dir.is_symlink():
                return None
            runtime_dir.mkdir(parents=True, exist_ok=True)
            if runtime_dir.is_symlink():
                return None
            cible = runtime_dir / CHEMIN_CHAMPION_DEPLOYE[1]
            if cible.is_symlink():
                raise OSError("CHAMPION_DEPLOYE_SYMLINKED")
            payload: dict[str, Any] = {
                "schema_version": _SCHEMA_DEPLOY,
                "lifecycle_status": "CHAMPION_VERIFIED",
                "ecrit_le_utc": datetime.now(UTC).isoformat(),
                "candidate_id": best.get("candidate_id"),
                "params": dict(params),
                "parameters_sha256": best.get("parameters_sha256"),
                "overshoot_seuil_bps": params.get("overshoot_seuil_bps"),
                "score_usd_per_active_day": best.get("score_usd_per_active_day"),
                "train_daily_mean_net_pnl_usd": (
                    best.get("train", {}).get("daily_mean_net_pnl_usd")
                    if isinstance(best.get("train"), Mapping) else None
                ),
                "trial_number": best.get("trial_number"),
                "paper_read_only": True,
                "real_execution": False,
                "applique_par_defaut": False,
                "verification": dict(verification),
                "verification_sha256": _canonical_sha256(verification),
                "note": (
                    "Champion prouvé par le registre courant et un reçu forward PAPER direct. "
                    "Le moteur ne l'applique QUE si HL_APPLY_CHAMPION=1."
                ),
            }
            if extra:
                for cle, valeur in extra.items():
                    payload.setdefault(str(cle), valeur)
            texte = json.dumps(
                payload, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2
            )
            descriptor, temp_name = tempfile.mkstemp(
                prefix=f".{cible.name}.", suffix=".tmp", dir=cible.parent
            )
            temp_path = Path(temp_name)
            handle = os.fdopen(descriptor, "w", encoding="utf-8", newline="\n")
            descriptor = None
            with handle:
                handle.write(texte)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, cible)
            temp_path = None
            return cible
    except Exception:  # fail-soft : jamais bloquer la campagne pour un fichier annexe
        return None
    finally:
        if descriptor is not None:
            with contextlib.suppress(OSError):
                os.close(descriptor)
        if temp_path is not None:
            with contextlib.suppress(FileNotFoundError):
                temp_path.unlink()

def charger_champion_deploye(
    root: str | Path,
    *,
    respecter_opt_in: bool = True,
) -> dict[str, Any] | None:
    """Lit le champion déployé par le labo (côté moteur). Read-only, fail-soft.

    Par défaut, ne renvoie quelque chose QUE si le moteur a opté explicitement via
    ``HL_APPLY_CHAMPION=1`` (garde-fou : rien n'est appliqué sans décision humaine).
    Renvoie le payload (dont ``overshoot_seuil_bps``) ou ``None``.
    """
    try:
        if respecter_opt_in and os.environ.get("HL_APPLY_CHAMPION") != "1":
            return None
        cible = Path(root).joinpath(*CHEMIN_CHAMPION_DEPLOYE)
        if cible.is_symlink() or not cible.is_file():
            return None
        payload = json.loads(cible.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        if payload.get("schema_version") != _SCHEMA_DEPLOY:
            return None
        if (
            payload.get("lifecycle_status") != "CHAMPION_VERIFIED"
            or payload.get("paper_read_only") is not True
            or payload.get("real_execution") is not False
            or payload.get("applique_par_defaut") is not False
            or not isinstance(payload.get("params"), Mapping)
            or payload.get("overshoot_seuil_bps")
            != payload.get("params", {}).get("overshoot_seuil_bps")
        ):
            return None
        verification = payload.get("verification")
        if (
            not isinstance(verification, Mapping)
            or payload.get("verification_sha256") != _canonical_sha256(verification)
            or not _record_proves_current_champion(
                Path(root),
                {
                    "candidate_id": payload.get("candidate_id"),
                    "candidate": payload.get("params"),
                    "parameters_sha256": payload.get("parameters_sha256"),
                },
                verification,
            )
        ):
            return None
        return payload
    except Exception:
        return None

def seuil_overshoot_champion(
    root: str | Path,
    *,
    respecter_opt_in: bool = True,
) -> float | None:
    """Raccourci : le seuil overshoot du champion déployé, ou ``None`` (porte off)."""
    payload = charger_champion_deploye(root, respecter_opt_in=respecter_opt_in)
    if not payload:
        return None
    seuil = payload.get("overshoot_seuil_bps")
    try:
        seuil = float(seuil) if seuil is not None else None
    except (TypeError, ValueError, OverflowError):
        return None
    # Valeur « off » conventionnelle du labo (très grande) -> porte désactivée.
    if seuil is None or not math.isfinite(seuil) or seuil < 0.0 or seuil >= 1_000_000.0:
        return None
    return seuil


__all__ = ["CHEMIN_CHAMPION_DEPLOYE", "_ecrire_champion_deploye", "charger_champion_deploye", "seuil_overshoot_champion"]
