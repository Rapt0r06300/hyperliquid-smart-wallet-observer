"""Un résultat négatif de rattrapage doit être réévalué quand sa source change."""
from __future__ import annotations

import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT / "src", ROOT / "tools"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import rattrapage_trous as R  # noqa: E402


def _tache_asset_ctx() -> dict:
    debut = int(datetime(2026, 1, 2, tzinfo=UTC).timestamp() * 1000)
    return {
        "famille": "asset_ctx",
        "coin": "BTC",
        "intervalle": "",
        "debut_ms": debut,
        "fin_ms": debut + 59_999,
        "cle": "asset_ctx|BTC|2026-01-02T00:00Z",
    }


def _source_mark(root: Path) -> Path:
    day = datetime(2026, 1, 2, tzinfo=UTC).date().isoformat()
    path = root / "runtime/coffre_certifie/externe/cryptohftdata" / "hyperliquid_futures" / "mark_price" / f"{day}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_hors_portee_legacy_est_rejoue_apres_arrivee_du_fichier_source(tmp_path: Path) -> None:
    task = _tache_asset_ctx()
    R.sauver_etat(tmp_path, {"taches": {task["cle"]: {"statut": "HORS_PORTEE", "lignes": 0, "ms": 1}}})
    source = _source_mark(tmp_path)
    source.write_bytes(b"new archive placeholder")
    calls: list[str] = []

    result = R.executer(
        tmp_path,
        [task],
        budget_s=60,
        journal=lambda _line: None,
        fonctions={"asset_ctx": lambda *_args, **_kwargs: (calls.append("asset_ctx") or "COMBLE", 1)},
    )

    assert calls == ["asset_ctx"]
    assert result["asset_ctx"]["COMBLE"] == 1


def test_source_arrivee_avec_mtime_ancien_invalide_le_resultat_legacy(tmp_path: Path) -> None:
    task = _tache_asset_ctx()
    status_ms = int(time.time() * 1000) - 24 * 60 * 60_000
    R.sauver_etat(tmp_path, {"taches": {task["cle"]: {
        "statut": "HORS_PORTEE", "lignes": 0, "ms": status_ms,
    }}})
    source = _source_mark(tmp_path)
    source.write_bytes(b"arrived recently, preserved original mtime")
    old_mtime_ns = (status_ms - 60_000) * 1_000_000
    os.utime(source, ns=(old_mtime_ns, old_mtime_ns))
    assert source.stat().st_ctime_ns > status_ms * 1_000_000

    calls: list[str] = []
    result = R.executer(
        tmp_path,
        [task],
        budget_s=60,
        journal=lambda _line: None,
        fonctions={"asset_ctx": lambda *_args, **_kwargs: (calls.append("asset_ctx") or "COMBLE", 1)},
    )

    assert calls == ["asset_ctx"]
    assert result["asset_ctx"]["COMBLE"] == 1


def test_resultat_negatif_est_saute_si_source_identique_puis_rejoue_si_modifie(tmp_path: Path) -> None:
    task = _tache_asset_ctx()
    source = _source_mark(tmp_path)
    source.write_bytes(b"initial archive")
    calls: list[str] = []

    def unavailable(*_args, **_kwargs):
        calls.append("called")
        return "HORS_PORTEE", 0

    R.executer(tmp_path, [task], budget_s=60, journal=lambda _line: None,
               fonctions={"asset_ctx": unavailable})
    R.executer(tmp_path, [task], budget_s=60, journal=lambda _line: None,
               fonctions={"asset_ctx": unavailable})
    assert len(calls) == 1, "une source inchangée ne doit pas provoquer un nouveau scan inutile"

    source.write_bytes(b"archive updated with additional rows")
    later_ns = (int(time.time() * 1000) + 10_000) * 1_000_000
    os.utime(source, ns=(later_ns, later_ns))
    R.executer(tmp_path, [task], budget_s=60, journal=lambda _line: None,
               fonctions={"asset_ctx": unavailable})
    assert len(calls) == 2, "une nouvelle version de la source doit invalider le résultat négatif"


def test_le_code_erreur_de_la_source_est_conserve_dans_le_checkpoint(tmp_path: Path) -> None:
    now_ms = int(time.time() * 1000)
    # 10/12/2026 : fenêtre ALIGNÉE sur une heure pile (comme les tâches de la carte des trous). Avant, elle partait de
    # « maintenant − 2 h » : une fenêtre d'une minute ne contenait une bougie 1 h attendue qu'à la 59e minute de
    # l'heure ; le reste du temps l'outil répondait HORS_PORTEE et le test échouait selon l'heure de lancement.
    heure_ms = 60 * 60_000
    debut_ms = (now_ms // heure_ms - 2) * heure_ms
    task = {
        "famille": "candle",
        "coin": "BTC",
        "intervalle": "1h",
        "debut_ms": debut_ms,
        "fin_ms": debut_ms + 59_999,
        "cle": "candle|BTC|1h|failure-test",
    }

    def reject(task_data, root, *, now_ms):
        return R.reboucher_bougies(
            task_data,
            root,
            tirer=lambda *_args, **_kwargs: ([], False, "LIMITE_DEBIT"),
            now_ms=now_ms,
        )

    R.executer(tmp_path, [task], budget_s=60, journal=lambda _line: None, fonctions={"candle": reject})
    stored = R.charger_etat(tmp_path)["taches"][task["cle"]]
    assert stored["statut"] == "ECHEC"
    assert stored["diagnostic"] == "LIMITE_DEBIT"
