"""La phase de rattrapage du coffre doit rester visible pendant les opérations silencieuses."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for candidate in (ROOT / "src", ROOT / "tools"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import rattrapage_complet as RC  # noqa: E402
import rattrapage_trous as RT  # noqa: E402


def test_le_battement_reste_actif_pendant_une_phase_silencieuse(tmp_path: Path) -> None:
    progression = RC.ProgressionRattrapage(tmp_path, intervalle_s=0.01)
    progression.demarrer(stage="INVENTAIRE_TROUS", suite="SCELLEMENT_DANS_CE_LANCEMENT")
    try:
        chemin = tmp_path / RC.PROGRESSION_LIVE
        depart = json.loads(chemin.read_text(encoding="utf-8"))
        # A fsync and a scheduled thread can exceed 40 ms on a busy Windows host.
        # Require a genuine heartbeat, with a bounded deadline instead of a race.
        limite = time.monotonic() + 1.0
        pendant = depart
        while pendant["updated_ms"] <= depart["updated_ms"] and time.monotonic() < limite:
            time.sleep(0.01)
            pendant = json.loads(chemin.read_text(encoding="utf-8"))
        assert pendant["active"] is True
        assert pendant["stage"] == "INVENTAIRE_TROUS"
        assert pendant["updated_ms"] > depart["updated_ms"]

        progression.mettre_a_jour(stage="RATTRAPAGE_TROUS", tache="asset_ctx|BTC")
        time.sleep(0.02)
        pendant = json.loads(chemin.read_text(encoding="utf-8"))
        assert pendant["active"] is True
        assert pendant["stage"] == "RATTRAPAGE_TROUS"
        assert pendant["tache"] == "asset_ctx|BTC"
    finally:
        progression.terminer(stage="RATTRAPAGE_TROUS_TERMINE", etat="FAIT")

    final = json.loads((tmp_path / RC.PROGRESSION_LIVE).read_text(encoding="utf-8"))
    assert final["active"] is False
    assert final["stage"] == "RATTRAPAGE_TROUS_TERMINE"
    assert final["etat"] == "FAIT"


def test_phase_silencieuse_est_cablee_au_battement(tmp_path: Path, monkeypatch) -> None:
    def phase_silencieuse(root, *, budget_s, plan_seul, progression_callback):
        chemin = root / RC.PROGRESSION_LIVE
        depart = json.loads(chemin.read_text(encoding="utf-8"))
        assert depart["active"] is True
        progression_callback({"active": True, "stage": "TACHE_RATTRAPAGE",
                              "tache": "asset_ctx|BTC", "rang": 1, "total": 1})
        time.sleep(0.04)
        pendant = json.loads(chemin.read_text(encoding="utf-8"))
        assert pendant["active"] is True
        assert pendant["stage"] == "RATTRAPAGE_TROUS"
        assert pendant["sous_etape"] == "TACHE_RATTRAPAGE"
        assert pendant["tache"] == "asset_ctx|BTC"
        assert pendant["updated_ms"] > depart["updated_ms"]
        return {"etat": "FAIT"}

    monkeypatch.setattr(RC, "phase_trous", phase_silencieuse)
    resultat = RC.phase_trous_avec_progression(
        tmp_path, budget_s=1, plan_seul=False, suite="SCELLEMENT_DANS_CE_LANCEMENT"
    )

    final = json.loads((tmp_path / RC.PROGRESSION_LIVE).read_text(encoding="utf-8"))
    assert resultat["etat"] == "FAIT"
    assert final["active"] is False
    assert final["stage"] == "RATTRAPAGE_TROUS_TERMINE"
    assert final["etat"] == "FAIT"


def test_phase_trous_transmet_le_callback_aux_taches(tmp_path: Path, monkeypatch) -> None:
    import carnets_externes as CE
    import carte_des_trous as CT
    import verifier_fills as VF

    (tmp_path / "runtime" / "coffre_certifie").mkdir(parents=True)
    (tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(
        '{"shards": []}', encoding="utf-8")
    carte = {"familles": {}, "familles_incompletes": []}
    tache = {"cle": "asset_ctx|BTC", "famille": "asset_ctx", "coin": "BTC",
             "debut_ms": 1, "fin_ms": 2}
    evenements: list[dict] = []

    def construire_carte(*_args, journal=None, progression_callback=None, **_kwargs):
        assert callable(journal), "le journal de l'inventaire doit rester visible"
        assert progression_callback is not None, "la progression de l'inventaire doit être transmise"
        journal("journal inventaire transmis")
        progression_callback({"active": True, "stage": "CARTE_TROUS_TEST"})
        return carte

    monkeypatch.setattr(CT, "construire", construire_carte)
    monkeypatch.setattr(CT, "afficher", lambda *_a, **_k: None)
    monkeypatch.setattr(CT, "ecrire", lambda *_a, **_k: tmp_path / "carte.json")
    monkeypatch.setattr(CE, "heures_a_chercher", lambda *_a, **_k: [])
    monkeypatch.setattr(CE, "symboles_du_site", lambda *_a, **_k: [])
    # 9/12/2026 : depuis 5edd984e, un passage dont l'étape des carnets ne rend RIEN est PARTIEL (voulu, fail-closed) ;
    # ici les carnets rendent le bilan réel d'un passage complet (format de carnets_externes.executer).
    monkeypatch.setattr(CE, "executer", lambda *_a, **_k: {
        "heures_trouees": 0, "deja_faites": 0, "COMBLE": 0, "SOURCE_VIDE": 0, "SOURCE_VIDE_EN_ATTENTE": 0,
        "heures_a_reprendre": 0, "ECHEC": 0, "arret": None})
    monkeypatch.setattr(VF, "vaults_suivis", lambda *_a, **_k: [])
    monkeypatch.setattr(VF, "executer", lambda *_a, **_k: {})
    monkeypatch.setattr(VF, "executer_ledger", lambda *_a, **_k: {})
    monkeypatch.setattr(RT, "plan", lambda _carte: [tache])
    monkeypatch.setattr(RT, "inventaire", lambda *_a, **_k: {"familles": {}})
    monkeypatch.setattr(RT, "afficher_inventaire", lambda *_a, **_k: None)
    monkeypatch.setattr(RT, "ecrire_inventaire", lambda *_a, **_k: tmp_path / "inventaire.json")
    monkeypatch.setattr(RT, "afficher_registre", lambda *_a, **_k: None)
    def executer_taches(*_args, progression_callback=None, **_kwargs):
        assert progression_callback is not None
        progression_callback({"active": True, "stage": "TACHE_RATTRAPAGE", "tache": tache["cle"]})
        return {"asset_ctx": {"COMBLE": 1}}
    monkeypatch.setattr(RT, "executer", executer_taches)
    monkeypatch.setattr(RC, "prendre_le_verrou", lambda _root: (True, ""))
    monkeypatch.setattr(RC, "rendre_le_verrou", lambda _root: None)

    resultat = RC.phase_trous(tmp_path, budget_s=1, progression_callback=evenements.append)

    assert resultat["etat"] == "FAIT"
    assert any(e.get("stage") == "INVENTAIRE_TROUS" for e in evenements)
    assert any(e.get("stage") == "CARTE_TROUS_TEST" for e in evenements)
    assert any(e.get("stage") == "REPARATION_TROUS" for e in evenements)
    assert any(e.get("stage") == "TACHE_RATTRAPAGE" and e.get("tache") == tache["cle"]
               for e in evenements)



def test_executer_publie_la_tache_et_son_verdict(tmp_path: Path) -> None:
    heure = 499_100
    carte = {"familles": {"candle": {"nature": "PAS_FIXE",
                                      "trous_coins_min": {"BTC|5m": [[heure, heure]]}}}}
    (tache,) = RT.plan(carte)
    evenements: list[dict] = []

    bilan = RT.executer(
        tmp_path, [tache], budget_s=3600, journal=lambda _ligne: None,
        fonctions={"candle": lambda _t, _root, *, now_ms: ("COMBLE", 1)},
        progression_callback=evenements.append,
        maintenant=lambda: 1_800_000_000.0,
    )

    assert bilan["candle"]["COMBLE"] == 1
    assert any(e.get("stage") == "TACHE_RATTRAPAGE" and e.get("tache") == tache["cle"]
               for e in evenements)
    assert any(e.get("stage") == "TACHE_TERMINEE" and e.get("statut") == "COMBLE"
               for e in evenements)
