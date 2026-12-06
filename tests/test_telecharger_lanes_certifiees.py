"""AlinaSync : les lanes cloud « marché » et « contexte » sont rapatriées, validées par le certificateur."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
sys.path.insert(0, str(RACINE / "tools"))

import telecharger_lanes_certifiees_github as T  # noqa: E402

from hl_observer.datasets import coffre_certifie as C  # noqa: E402

NOW = 1_800_000_000_000
VAULT = "0xca230e816bdb34a46960c2f978a30a563d1ae9e0"


def _trade(tid: int, *, price: float = 100.0, coin: str = "xyz:XYZ100") -> dict:
    return {"schema_version": "hypersmart.copy_vault_trades.v1", "coin": coin, "exchange_ts_ms": NOW - 5_000 + tid,
            "received_at_ms": NOW - 4_000 + tid, "price": price, "size": 1.5, "aggressor_side": "BUY",
            "hash": f"0x{tid:064x}", "tid": tid, "source": "HYPERLIQUID_TRADES_WS", "data_origin": "REAL_OBSERVED"}


def _position(szi: float, recu: int) -> dict:
    return {"schema_version": "hypersmart.copy_vault_positions.v1", "vault": VAULT, "coin": "kPEPE", "szi": szi,
            "received_at_ms": recu, "source": "CLEARINGHOUSE_WS"}


def _ecrire(path: Path, lignes: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join((ligne if isinstance(ligne, str) else json.dumps(ligne)) + "\n"
                             for ligne in lignes), encoding="utf-8")


def _sortie_runs(runs: list[dict]) -> str:
    return "\n".join("\t".join((str(run.get("databaseId", "")), str(run.get("status", "")),
                              str(run.get("conclusion") or ""))) for run in runs)


def test_chaque_lane_cloud_a_un_rapatriement_et_chaque_ruban_une_famille_certifiable():
    workflows = {p.name for p in (RACINE / ".github" / "workflows").glob("*.yml")}
    for lane, (workflow, rubans) in T.LANES.items():
        assert workflow in workflows, lane
        texte = (RACINE / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
        for ruban in rubans:
            assert f"runtime/data/{ruban}" in texte           # le workflow publie bien ce ruban en artefact
            assert C.detecter_famille(ruban) is not None      # et le certificateur sait le juger
    lanceur = (RACINE / "ALINA_SYNC_COMPLETE.cmd").read_text(encoding="utf-8", errors="replace")
    assert "telecharger_lanes_certifiees_github.py" in lanceur


def test_inventaire_runs_est_pagine_et_ne_tronque_pas_aux_runs_demandes(tmp_path):
    appels = []

    def faux_gh(args, cwd):
        appels.append(args)
        sortie = "101\tcompleted\tsuccess\n100\tcompleted\tfailure\n99\tin_progress\t\n98\tcompleted\tcancelled\n"
        return subprocess.CompletedProcess(args, 0, sortie, "")

    ids, erreur = T.lister_runs_detail(faux_gh, tmp_path, T.LANES["market"][0], limite=1)
    assert erreur is None
    assert ids == ["101", "100", "98"]
    assert len(appels) == 1
    assert appels[0][:2] == ["api", "--paginate"]
    assert appels[0][-1] == (
        "repos/Rapt0r06300/hyperliquid-smart-wallet-observer/actions/workflows/"
        "copy-vault-market-lanes.yml/runs?per_page=100"
    )


def test_inventaire_runs_pagine_invalide_est_refuse_en_entier(tmp_path):
    def faux_gh(args, cwd):
        return subprocess.CompletedProcess(args, 0, "101\tcompleted\tsuccess\nligne invalide\n", "")

    ids, erreur = T.lister_runs_detail(faux_gh, tmp_path, T.LANES["market"][0], limite=1)
    assert ids == []
    assert erreur == "RUN_LIST_INVALID_ROW"


def test_seules_les_lignes_certifiables_et_nouvelles_sont_ajoutees_sans_reecrire_le_ruban(tmp_path):
    local = tmp_path / "runtime" / "data" / "copy_vault_trades_lane.jsonl"
    brut_local = json.dumps(_trade(1))
    _ecrire(local, [brut_local])
    artefacts = tmp_path / "artefacts"
    brut_2 = json.dumps(_trade(2), separators=(",", ":"))                       # mise en forme d'origine de la lane
    _ecrire(artefacts / "run-1" / "market-shard-0" / "copy_vault_trades_lane.jsonl",
            [_trade(1), brut_2, _trade(3, price=0.0), "pas du json"])
    _ecrire(artefacts / "run-1" / "market-shard-1" / "copy_vault_trades_lane.jsonl", [brut_2, _trade(4)])

    bilan = T.fusionner_ruban(tmp_path, artefacts, "copy_vault_trades_lane.jsonl", now_ms=NOW)

    lignes = local.read_text(encoding="utf-8").splitlines()
    assert lignes[0] == brut_local and lignes[1] == brut_2                       # ajout seul, ligne conservée telle quelle
    assert [json.loads(ligne)["tid"] for ligne in lignes] == [1, 2, 4]
    assert bilan["ajoutees"] == 2 and bilan["doublons"] == 2 and bilan["rejetees"] == 2
    assert bilan["raisons_rejet"]["px_invalide"] == 1 and bilan["raisons_rejet"]["json_invalide"] == 1
    # rejouer le rapatriement n'ajoute rien
    assert T.fusionner_ruban(tmp_path, artefacts, "copy_vault_trades_lane.jsonl", now_ms=NOW)["ajoutees"] == 0
    assert len(local.read_text(encoding="utf-8").splitlines()) == 3


def test_les_positions_des_leaders_arrivent_jusqu_au_coffre(tmp_path):
    """Chaîne complète : artefact de lane → ruban local → certification → index du coffre."""
    import sceller_coffre_local as scl

    artefacts = tmp_path / "artefacts"
    _ecrire(artefacts / "run-9" / "contexte-shard-0" / "copy_vault_positions_lane.jsonl",
            [_position(10.0, NOW - 60_000), _position(12.0, NOW - 30_000), _position(float("nan"), NOW - 10_000),
             _position(5.0, NOW + 3_600_000)])                                   # NaN et horodatage futur : refusés
    bilan = T.fusionner_ruban(tmp_path, artefacts, "copy_vault_positions_lane.jsonl", now_ms=NOW)
    assert bilan["ajoutees"] == 2 and bilan["famille"] == C.FAMILLE_POSITION and bilan["rejetees"] == 2, bilan

    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    index = json.loads((tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    positions = [s for s in index["shards"] if s["famille"] == C.FAMILLE_POSITION]
    assert len(positions) == 1 and positions[0]["deposes"] == 2 and positions[0]["coins"] == ["kPEPE"]


def test_rapatriement_complet_avec_un_gh_simule_et_sans_gh(tmp_path):
    appels: list[list[str]] = []

    def faux_gh(args, cwd):
        appels.append(args)
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "gh 2", "")
        if args[:2] == ["api", "--paginate"]:
            runs = [{"databaseId": 7, "status": "completed", "conclusion": "success"},
                    {"databaseId": 8, "status": "completed", "conclusion": "failure"},
                    {"databaseId": 9, "status": "in_progress", "conclusion": None}]
            return subprocess.CompletedProcess(args, 0, _sortie_runs(runs), "")
        if args[:2] == ["run", "download"]:
            dest = Path(args[args.index("-D") + 1])
            _ecrire(dest / "market-shard-0" / "copy_vault_trades_lane.jsonl", [_trade(11), _trade(12)])
            (dest / "market-shard-0" / "copy_vault_candle_lane.jsonl").write_bytes(b"")
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "inconnu")

    res = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, now_ms=NOW)
    assert res["statut"] == "OK" and res["runs"] == 2, res
    assert {r["ruban"]: r["ajoutees"] for r in res["rubans"]} == {
        "copy_vault_trades_lane.jsonl": 2, "copy_vault_candle_lane.jsonl": 0}
    assert [a[2] for a in appels if a[:2] == ["run", "download"]] == ["7", "8"]
    assert res["runs_demandes"] == res["runs_importes"] == ["7", "8"]
    assert not res["runs_manquants"]

    def sans_gh(args, cwd):
        raise OSError("gh absent")

    avant = (tmp_path / "runtime" / "data" / "copy_vault_trades_lane.jsonl").read_text(encoding="utf-8")
    assert T.telecharger_et_fusionner(tmp_path, "market", gh=sans_gh)["statut"] == "gh_indisponible"
    assert (tmp_path / "runtime" / "data" / "copy_vault_trades_lane.jsonl").read_text(encoding="utf-8") == avant


def test_ruban_attendu_absent_est_distinct_d_un_fichier_vide_valide(tmp_path):
    artefacts = tmp_path / "run"
    absent = T.fusionner_ruban(tmp_path, artefacts, "copy_vault_trades_lane.jsonl", now_ms=NOW)
    assert absent["statut"] == "RUBAN_ABSENT"
    assert absent["fichiers_artefact"] == 0
    assert not (tmp_path / "runtime" / "data" / "copy_vault_trades_lane.jsonl").exists()

    vide = artefacts / "market-shard-0" / "copy_vault_trades_lane.jsonl"
    vide.parent.mkdir(parents=True)
    vide.write_bytes(b"")
    atteste = T.fusionner_ruban(tmp_path, artefacts, "copy_vault_trades_lane.jsonl", now_ms=NOW)
    assert atteste["statut"] == "OK" and atteste["fichiers_artefact"] == 1
    assert atteste["lues"] == atteste["ajoutees"] == 0
    assert atteste["artefacts"][0]["octets"] == 0
    assert len(atteste["artefacts"][0]["sha256"]) == 64


def test_erreur_de_lecture_d_un_artefact_n_emet_aucune_ligne_partielle(tmp_path, monkeypatch):
    artefacts = tmp_path / "artefacts"
    bon = artefacts / "a" / "copy_vault_trades_lane.jsonl"
    illisible = artefacts / "b" / "copy_vault_trades_lane.jsonl"
    _ecrire(bon, [_trade(21)])
    _ecrire(illisible, [_trade(22)])
    open_original = Path.open

    def open_refuse(path, *args, **kwargs):
        if path == illisible:
            raise PermissionError("fixture: lecture refusée")
        return open_original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_refuse)
    bilan = T.fusionner_ruban(tmp_path, artefacts, "copy_vault_trades_lane.jsonl", now_ms=NOW)
    assert bilan["statut"] == "LECTURE_INCOMPLETE"
    assert bilan["ajoutees"] == 0
    assert not (tmp_path / "runtime" / "data" / "copy_vault_trades_lane.jsonl").exists()
    assert bilan["erreurs_lecture"]


def test_ruban_local_present_mais_illisible_bloque_la_fusion(tmp_path, monkeypatch):
    artefacts = tmp_path / "artefacts"
    _ecrire(artefacts / "run" / "copy_vault_trades_lane.jsonl", [_trade(31)])
    local = tmp_path / "runtime" / "data" / "copy_vault_trades_lane.jsonl"
    _ecrire(local, [_trade(30)])
    avant = local.read_bytes()
    open_original = Path.open

    def open_refuse(path, *args, **kwargs):
        if path == local and (not args or args[0] in {"r", "rb"}):
            raise PermissionError("fixture: lecture locale refusée")
        return open_original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_refuse)
    bilan = T.fusionner_ruban(tmp_path, artefacts, "copy_vault_trades_lane.jsonl", now_ms=NOW)
    assert bilan["statut"] == "LOCAL_ILLISIBLE"
    assert bilan["ajoutees"] == 0
    with open_original(local, "rb") as handle:
        assert handle.read() == avant


def test_conflit_de_version_trade_meme_identite_native_est_isole(tmp_path):
    artefacts = tmp_path / "artefacts"
    _ecrire(artefacts / "run" / "copy_vault_trades_lane.jsonl", [
        _trade(41, price=100.0), _trade(41, price=101.0),
    ])
    bilan = T.fusionner_ruban(tmp_path, artefacts, "copy_vault_trades_lane.jsonl", now_ms=NOW)
    assert bilan["statut"] == "CONFLIT_IDENTITE_NATIVE"
    assert bilan["conflits_identite_natif"] == 1
    assert bilan["ajoutees"] == 0
    assert bilan["raisons_rejet"]["conflit_identite_natif"] == 2
    assert not (tmp_path / "runtime" / "data" / "copy_vault_trades_lane.jsonl").exists()


def test_telechargement_rapporte_chaque_run_et_les_shas_importes(tmp_path):
    appels = []

    def faux_gh(args, cwd):
        appels.append(args)
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "gh 2", "")
        if args[:2] == ["api", "--paginate"]:
            runs = [{"databaseId": 7, "status": "completed", "conclusion": "success"},
                    {"databaseId": 8, "status": "completed", "conclusion": "failure"},
                    {"databaseId": 9, "status": "completed", "conclusion": "success"}]
            return subprocess.CompletedProcess(args, 0, _sortie_runs(runs), "")
        if args[:2] == ["run", "download"]:
            run_id = args[2]
            dest = Path(args[args.index("-D") + 1])
            if run_id == "8":
                return subprocess.CompletedProcess(args, 1, "", "download failed")
            if run_id == "7":
                _ecrire(dest / "market-shard-0" / "copy_vault_trades_lane.jsonl", [_trade(51)])
                (dest / "market-shard-0" / "copy_vault_candle_lane.jsonl").write_bytes(b"")
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "unknown")

    bilan = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, limite_runs=3, now_ms=NOW)
    assert bilan["statut"] == "PARTIEL"
    assert bilan["runs_demandes"] == ["7", "8", "9"]
    details = {run["run_id"]: run for run in bilan["details_runs"]}
    assert details["7"]["statut"] == "IMPORTED"
    assert details["8"]["statut"] == "DOWNLOAD_FAILED"
    assert details["9"]["statut"] == "RUBANS_ABSENTS"
    artefacts_importes = details["7"]["artefacts"]
    assert {a["ruban"] for a in artefacts_importes} == {
        "copy_vault_trades_lane.jsonl", "copy_vault_candle_lane.jsonl"}
    assert all(len(a["sha256"]) == 64 and a["octets"] >= 0 for a in artefacts_importes)


def test_cli_expose_les_runs_partiels_et_leur_motif(monkeypatch, capsys):
    resultat = {
        "lane": "market", "statut": "PARTIEL", "runs": 1,
        "runs_demandes": ["7", "8", "9"], "runs_importes": ["7"],
        "runs_manquants": [
            {"run_id": "8", "motif": "DOWNLOAD_FAILED"},
            {"run_id": "9", "motif": "RUBANS_ABSENTS"},
        ], "rubans": [], "details_runs": [{
            "run_id": "7", "github_run_url": "https://github.com/Rapt0r06300/hyperliquid-smart-wallet-observer/actions/runs/7",
            "statut": "IMPORTED", "artefacts": [{"ruban": "copy_vault_trades_lane.jsonl",
                "chemin": "market-shard-0/copy_vault_trades_lane.jsonl", "octets": 10, "sha256": "a" * 64}],
            "rubans": [{"ruban": "copy_vault_trades_lane.jsonl", "statut": "OK", "ajoutees": 1,
                        "rejetees": 0, "raisons_rejet": {}}],
        }],
    }
    monkeypatch.setattr(T, "telecharger_et_fusionner", lambda *args, **kwargs: resultat)
    assert T.main(["--lane", "market"]) == 6
    sortie = capsys.readouterr().out
    assert "1/3" in sortie and "8: DOWNLOAD_FAILED" in sortie and "9: RUBANS_ABSENTS" in sortie
    assert "[lanes-json]" in sortie and "a" * 64 in sortie and "/actions/runs/7" in sortie


def test_run_manquant_est_persistant_et_retente_meme_hors_liste_recente(tmp_path):
    appels_download = []
    essais = 0

    def faux_gh(args, cwd):
        nonlocal essais
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "gh 2", "")
        if args[:2] == ["api", "--paginate"]:
            essais += 1
            runs = ([{"databaseId": 88, "status": "completed", "conclusion": "success"}]
                    if essais == 1 else [])
            return subprocess.CompletedProcess(args, 0, _sortie_runs(runs), "")
        if args[:2] == ["run", "download"]:
            run_id = args[2]
            appels_download.append(run_id)
            if len(appels_download) == 1:
                return subprocess.CompletedProcess(args, 1, "", "artifact temporarily unavailable")
            dest = Path(args[args.index("-D") + 1])
            _ecrire(dest / "market-shard-0" / "copy_vault_trades_lane.jsonl", [_trade(88)])
            (dest / "market-shard-0" / "copy_vault_candle_lane.jsonl").write_bytes(b"")
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "unknown")

    premier = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, limite_runs=1, now_ms=NOW)
    assert premier["statut"] == "PARTIEL"
    assert premier["runs_manquants"] == [{"run_id": "88", "motif": "DOWNLOAD_FAILED"}]
    etat_path = tmp_path / "runtime" / "locks" / "alina_lanes_pending_runs.json"
    etat = json.loads(etat_path.read_text(encoding="utf-8"))
    assert etat["pending_by_lane"]["market"][0]["run_id"] == "88"

    second = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, limite_runs=1, now_ms=NOW)
    assert second["statut"] == "OK"
    assert second["runs_demandes"] == second["runs_importes"] == ["88"]
    assert second["runs_manquants"] == []
    assert appels_download == ["88", "88"]
    etat = json.loads(etat_path.read_text(encoding="utf-8"))
    assert etat["pending_by_lane"]["market"] == []


def test_etat_reprise_corrompu_bloque_sans_remplacer_la_preuve(tmp_path):
    etat_path = tmp_path / "runtime" / "locks" / "alina_lanes_pending_runs.json"
    etat_path.parent.mkdir(parents=True)
    octets = b"{etat tronque"
    etat_path.write_bytes(octets)
    appels = []

    def faux_gh(args, cwd):
        appels.append(args)
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "gh 2", "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    bilan = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, now_ms=NOW)
    assert bilan["statut"] == "pending_state_invalid"
    assert etat_path.read_bytes() == octets
    assert appels == [["--version"]]


def test_reprise_prioritaire_respecte_le_budget_et_conserve_le_run_differe(tmp_path):
    etat_path = tmp_path / "runtime" / "locks" / "alina_lanes_pending_runs.json"
    etat_path.parent.mkdir(parents=True)
    T._save_pending_state(etat_path, {
        "schema": T._PENDING_SCHEMA,
        "pending_by_lane": {
            "market": [{"run_id": "50", "workflow": T.LANES["market"][0], "first_seen_ms": NOW,
                         "last_attempt_ms": 0, "attempt_count": 1, "last_status": "DOWNLOAD_FAILED"}],
            "contexte": [],
        },
    })
    calls = []
    listings = 0

    def faux_gh(args, cwd):
        nonlocal listings
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "gh 2", "")
        if args[:2] == ["api", "--paginate"]:
            listings += 1
            data = ([{"databaseId": 51, "status": "completed", "conclusion": "success"}]
                    if listings == 1 else [])
            return subprocess.CompletedProcess(args, 0, _sortie_runs(data), "")
        if args[:2] == ["run", "download"]:
            run_id = args[2]
            calls.append(run_id)
            dest = Path(args[args.index("-D") + 1])
            _ecrire(dest / "market-shard-0" / "copy_vault_trades_lane.jsonl", [_trade(int(run_id))])
            (dest / "market-shard-0" / "copy_vault_candle_lane.jsonl").write_bytes(b"")
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    premier = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, limite_runs=1, now_ms=NOW)
    assert premier["statut"] == "PARTIEL"
    assert premier["runs_demandes"] == ["50"]
    assert premier["runs_importes"] == ["50"]
    assert premier["runs_manquants"] == [{"run_id": "51", "motif": "BUDGET_LIMIT"}]
    assert premier["pending_runs"] == ["51"]

    second = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, limite_runs=1, now_ms=NOW)
    assert second["statut"] == "OK"
    assert second["runs_demandes"] == ["51"]
    assert calls == ["50", "51"]


def test_verrou_existant_refuse_une_seconde_reprise(tmp_path):
    lock_path = tmp_path / "runtime" / "locks" / "alina_lanes_pending_runs.lock"
    lock = T.SingleWriterFileLock(lock_path)
    lock.acquire()
    appels = []

    def faux_gh(args, cwd):
        appels.append(args)
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "gh 2", "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    try:
        bilan = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, now_ms=NOW)
    finally:
        lock.release()
    assert bilan["statut"] == "reprise_occupee"
    assert appels == [["--version"]]


def test_cli_signale_le_verrou_et_l_etat_de_reprise_invalides(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(T, "telecharger_et_fusionner", lambda *a, **k: {
        "lane": "market", "statut": "reprise_occupee", "runs": 0, "rubans": [],
        "runs_demandes": [], "runs_importes": [], "runs_manquants": [], "details_runs": [],
    })
    assert T.main(["--root", str(tmp_path), "--lane", "market"]) == 6
    sortie = capsys.readouterr().out
    assert "détient le verrou" in sortie
    assert "n'a rien modifié" in sortie

    monkeypatch.setattr(T, "telecharger_et_fusionner", lambda *a, **k: {
        "lane": "market", "statut": "pending_state_invalid", "erreur": "PENDING_STATE_UNREADABLE",
        "runs": 0, "rubans": [], "runs_demandes": [], "runs_importes": [],
        "runs_manquants": [], "details_runs": [],
    })
    assert T.main(["--root", str(tmp_path), "--lane", "market"]) == 6
    sortie = capsys.readouterr().out
    assert "reprise locale non sûre" in sortie
    assert "état conservé" in sortie


def test_run_deja_importe_n_est_pas_retelecharge(tmp_path):
    telechargements = []

    def faux_gh(args, cwd):
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "gh 2", "")
        if args[:2] == ["api", "--paginate"]:
            runs = [{"databaseId": 88, "status": "completed", "conclusion": "success"}]
            return subprocess.CompletedProcess(args, 0, _sortie_runs(runs), "")
        if args[:2] == ["run", "download"]:
            run_id = args[2]
            telechargements.append(run_id)
            dest = Path(args[args.index("-D") + 1])
            _ecrire(dest / "market-shard-0" / "copy_vault_trades_lane.jsonl", [_trade(88)])
            (dest / "market-shard-0" / "copy_vault_candle_lane.jsonl").write_bytes(b"")
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    premier = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, now_ms=NOW)
    second = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, now_ms=NOW)
    assert premier["statut"] == "OK"
    assert second["statut"] == "aucun_run"
    assert telechargements == ["88"]
    etat = json.loads((tmp_path / "runtime" / "locks" / "alina_lanes_pending_runs.json").read_text())
    assert etat["completed_by_lane"]["market"] == ["88"]


def test_echec_en_file_ne_bloque_pas_les_runs_plus_recents(tmp_path):
    etat_path = tmp_path / "runtime" / "locks" / "alina_lanes_pending_runs.json"
    etat_path.parent.mkdir(parents=True)
    workflow = T.LANES["market"][0]
    T._save_pending_state(etat_path, {
        "schema": T._PENDING_SCHEMA,
        "pending_by_lane": {
            "market": [{"run_id": run_id, "workflow": workflow, "first_seen_ms": NOW,
                         "last_attempt_ms": 0, "attempt_count": 0, "last_status": "QUEUED"}
                        for run_id in ("10", "20", "30")],
            "contexte": [],
        },
    })
    telechargements = []

    def faux_gh(args, cwd):
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "gh 2", "")
        if args[:2] == ["api", "--paginate"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[:2] == ["run", "download"]:
            run_id = args[2]
            telechargements.append(run_id)
            if run_id == "10":
                return subprocess.CompletedProcess(args, 1, "", "temporarily unavailable")
            dest = Path(args[args.index("-D") + 1])
            _ecrire(dest / "market-shard-0" / "copy_vault_trades_lane.jsonl", [_trade(int(run_id))])
            (dest / "market-shard-0" / "copy_vault_candle_lane.jsonl").write_bytes(b"")
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    premier = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, limite_runs=1, now_ms=NOW)
    second = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, limite_runs=1, now_ms=NOW)
    assert premier["runs_demandes"] == ["10"]
    assert premier["runs_manquants"] == [
        {"run_id": "10", "motif": "DOWNLOAD_FAILED"},
        {"run_id": "20", "motif": "BUDGET_LIMIT"},
        {"run_id": "30", "motif": "BUDGET_LIMIT"},
    ]
    assert second["runs_demandes"] == ["20"]
    assert second["runs_importes"] == ["20"]
    assert telechargements == ["10", "20"]


def test_reprise_apres_append_et_echec_de_validation_etat_reste_idempotente(tmp_path, monkeypatch):
    telechargements = 0

    def faux_gh(args, cwd):
        nonlocal telechargements
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "gh 2", "")
        if args[:2] == ["api", "--paginate"]:
            return subprocess.CompletedProcess(args, 0, "88\tcompleted\tsuccess\n", "")
        if args[:2] == ["run", "download"]:
            telechargements += 1
            dest = Path(args[args.index("-D") + 1])
            _ecrire(dest / "market-shard-0" / "copy_vault_trades_lane.jsonl", [_trade(88)])
            (dest / "market-shard-0" / "copy_vault_candle_lane.jsonl").write_bytes(b"")
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    save_original = T._save_pending_state
    ecritures = 0

    def echouer_apres_import(path, state):
        nonlocal ecritures
        ecritures += 1
        if ecritures == 3:
            raise OSError("simulation interruption après append")
        save_original(path, state)

    monkeypatch.setattr(T, "_save_pending_state", echouer_apres_import)
    interrompu = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, now_ms=NOW)
    assert interrompu["statut"] == "PARTIEL"
    assert interrompu["runs_manquants"] == [{"run_id": "88", "motif": "PENDING_STATE_WRITE_FAILED"}]

    monkeypatch.setattr(T, "_save_pending_state", save_original)
    repris = T.telecharger_et_fusionner(tmp_path, "market", gh=faux_gh, now_ms=NOW)
    local = tmp_path / "runtime" / "data" / "copy_vault_trades_lane.jsonl"
    assert repris["statut"] == "OK"
    assert repris["runs_importes"] == ["88"]
    assert repris["rubans"][0]["ajoutees"] == 0
    assert len(local.read_text(encoding="utf-8").splitlines()) == 1
    assert telechargements == 2
