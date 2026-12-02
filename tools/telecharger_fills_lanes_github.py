"""AlinaSync — télécharge les fills des lanes GitHub (workflow copy-vault-poll-lanes)
et les fusionne dans runtime/data/vault_fills_poll.jsonl.

Utilise la CLI ``gh`` (déjà utilisée par le projet) pour lister les runs terminés
puis télécharger leurs artefacts (poll-fills-shard-*). La fusion applique la
dédup + le gate de fraîcheur (via fusionner_fills_lanes). PAPER / lecture seule.

FAIL-SOFT : si ``gh`` est absent/non authentifié ou qu'aucun run n'est trouvé,
on log et on rend 0 — jamais d'échec bloquant pour AlinaSync.
"""
from __future__ import annotations

import argparse
import json
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
sys.path.insert(0, str(RACINE / "tools"))

from fusionner_fills_lanes import fusionner  # noqa: E402
from hl_observer.collection.copy_vault_checkpoint_socle import (  # noqa: E402
    FillSourceChanged,
    FillWriterBusy,
)

WORKFLOW = "copy-vault-poll-lanes.yml"


def _gh_reel(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["gh", *args], cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )


def gh_disponible(gh=_gh_reel, *, cwd: Path = RACINE) -> bool:
    try:
        res = gh(["--version"], cwd)
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def lister_runs_termines(gh, cwd: Path, limite: int, workflow: str = WORKFLOW) -> list[str]:
    """Runs terminés, y compris les lanes exploitables d\'un run partiellement échoué."""
    res = gh([
        "run", "list", "--workflow", workflow, "-L", str(min(1000, max(1, limite * 3))),
        "--json", "databaseId,status,conclusion",
    ], cwd)
    if res.returncode != 0:
        return []
    try:
        runs = json.loads(res.stdout or "[]")
    except (ValueError, TypeError):
        return []
    ids: list[str] = []
    for r in runs if isinstance(runs, list) else []:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("databaseId", ""))
        if r.get("status") == "completed" and r.get("conclusion") in {"success", "failure", "cancelled", "timed_out"} and rid.isdecimal() and rid not in ids:
            ids.append(rid)
        if len(ids) >= limite:
            break
    return ids


def lister_runs_reussis(gh, cwd: Path, limite: int) -> list[str]:
    """Compatibilité: les résultats partiels vérifiables ne sont plus écartés."""
    return lister_runs_termines(gh, cwd, limite)


_COVERAGE_DATA_PREFIX = {
    "l2": "l2-shard-", "userfills_ws": "ws-fills-shard-",
    "userfills_poll": "poll-fills-shard-", "market": "market-shard-",
    "context": "contexte-shard-",
}


def verifier_artefacts_recus(run_dir: Path, run_id: str) -> int:
    """Vérifie les octets annoncés par les reçus récents avant fusion.

    Les artefacts historiques sans reçu conservent leur validation par ligne.
    Un reçu invalide n'autorise jamais la fusion du dossier de données associé.
    """
    refus = 0
    for evidence in sorted(run_dir.glob("coverage-*-shard-*/cloud_lane_observation.json")):
        artifact_name = evidence.parent.name
        collector, sep, lane = artifact_name[len("coverage-"):].rpartition("-shard-")
        prefix = _COVERAGE_DATA_PREFIX.get(collector)
        if not sep or prefix is None or not lane.isdecimal():
            refus += 1
            continue
        target = run_dir / (prefix + lane)
        try:
            receipt = json.loads(evidence.read_text(encoding="utf-8"))
            if (receipt.get("schema") != "alina.cloud_lane_observation.v1"
                    or receipt.get("run_id") != run_id or receipt.get("collector") != collector
                    or type(receipt.get("lane")) is not int or receipt["lane"] != int(lane)
                    or not isinstance(receipt.get("files"), list)):
                raise ValueError("invalid run binding")
            listed: set[str] = set()
            for item in receipt["files"]:
                if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                    raise ValueError("invalid inventory")
                basename = Path(item["path"]).name
                if basename in listed:
                    raise ValueError("duplicate inventory")
                listed.add(basename)
                matches = list(target.rglob(basename)) if target.is_dir() else []
                if item.get("present") is False:
                    if matches:
                        raise ValueError("unexpected file")
                    continue
                if item.get("present") is not True or len(matches) != 1 or not matches[0].is_file():
                    raise ValueError("missing file")
                candidate = matches[0]
                with candidate.open("rb") as handle:
                    digest = hashlib.file_digest(handle, "sha256").hexdigest()
                if candidate.stat().st_size != item.get("bytes") or digest != item.get("sha256"):
                    raise ValueError("asset digest mismatch")
            if target.is_dir() and any(p.name not in listed for p in target.rglob("*") if p.is_file()):
                raise ValueError("unlisted data file")
        except (OSError, ValueError, TypeError, AttributeError):
            refus += 1
            if target.is_dir():
                shutil.rmtree(target)
            print(f"[lanes] integrity refusal: run {run_id}, {artifact_name}", flush=True)
    return refus


def telecharger_runs(gh, cwd: Path, run_ids: list[str], dest: Path) -> int:
    """Télécharge les artefacts de chaque run dans dest/run-<id>/. Renvoie le nb OK."""
    ok = 0
    for rid in run_ids:
        cible = dest / f"run-{rid}"
        cible.mkdir(parents=True, exist_ok=True)
        try:
            res = gh(["run", "download", rid, "-D", str(cible)], cwd)
        except (OSError, subprocess.SubprocessError):
            shutil.rmtree(cible, ignore_errors=True)
            print(f"[lanes] download unavailable: run {rid}", flush=True)
            continue
        if res.returncode != 0:
            shutil.rmtree(cible, ignore_errors=True)
            print(f"[lanes] download incomplete: run {rid}", flush=True)
            continue
        verifier_artefacts_recus(cible, rid)
        if any(cible.rglob("*.jsonl")):
            ok += 1
    return ok


def telecharger_et_fusionner(
    root: Path, *, gh=_gh_reel, limite_runs: int = 3, max_lag_ms: int = 600_000,
) -> dict:
    if not gh_disponible(gh, cwd=root):
        return {"statut": "gh_indisponible", "runs": 0, "fusion": None}
    run_ids = lister_runs_reussis(gh, root, limite_runs)
    if not run_ids:
        return {"statut": "aucun_run", "runs": 0, "fusion": None}
    tmp = Path(tempfile.mkdtemp(prefix="alina_lanes_"))
    try:
        telecharges = telecharger_runs(gh, root, run_ids, tmp)
        if telecharges == 0:
            return {"statut": "telechargement_vide", "runs": 0, "fusion": None}
        try:
            rapport = fusionner(root, tmp, max_lag_ms)
        except (FillSourceChanged, FillWriterBusy):
            return {"statut": "deferred_live_append", "runs": telecharges, "fusion": None}
        return {"statut": "OK", "runs": telecharges, "fusion": rapport}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Telecharge+fusionne les fills des lanes GitHub (AlinaSync).")
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--runs", type=int, default=3, help="nb de runs recents a rapatrier")
    p.add_argument("--max-lag-ms", type=int, default=600_000)
    args = p.parse_args(argv)
    res = telecharger_et_fusionner(
        Path(args.root), limite_runs=max(1, args.runs), max_lag_ms=max(0, args.max_lag_ms))
    if res["statut"] == "gh_indisponible":
        print("[lanes] gh indisponible/non authentifie -> fills GitHub non rapatries (non bloquant).", flush=True)
        return 0
    if res["statut"] == "aucun_run":
        print("[lanes] aucun run termine du workflow copy-vault-poll-lanes -> rien a fusionner.", flush=True)
        return 0
    if res["statut"] == "telechargement_vide":
        print("[lanes] aucun artefact telecharge (expires ?) -> rien a fusionner.", flush=True)
        return 0
    if res["statut"] == "deferred_live_append":
        print("[lanes] fusion differee : le collecteur a ajoute des fills pendant la preparation. "
              "Aucun fill local n'a ete remplace ; les artefacts restent disponibles sur GitHub. "
              "Relancer la fusion lors d'une fenetre sans nouvelle ecriture.", flush=True)
        return 0
    f = res["fusion"]
    print(f"[lanes] {res['runs']} run(s) GitHub rapatrie(s) ; "
          f"total final {f['total_final']} fills "
          f"(doublons {f['doublons_retires']}, rejets qualite {f['rejets_qualite']}).", flush=True)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
