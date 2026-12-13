"""Un plan de tranches écrit HORS de runtime/reports reste lié au catalogue du coffre (12/12/2026).

Mesure du 12/12/2026 08:27 : le labo autonome a préparé son corpus trois fois et trois fois la phase 1 a refusé
son plan : « PLAN_PERIME_OU_NON_LIE:COFFRE_INDEX.json ». Le fabricant du plan ne notait l'empreinte du catalogue
que pour `runtime/reports/plan_tranches.json` ; le labo écrit le sien dans son propre dossier, l'empreinte valait
None, et le vérificateur (durci le 9/12) exige les deux empreintes. Chaque corpus du labo était donc refusé.
Le plan doit porter les deux empreintes partout où il est écrit, et être vérifié avant d'être écrit.
"""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from tools import conduire_labo_par_tranches as CD

HEURE = 3_600_000


def _coffre(racine, *, avec_catalogue=True):
    coffre = racine / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    shard = {"famille": "fills_forward", "ts_min_ms": HEURE + 10, "ts_max_ms": HEURE + 20, "deposes": 500,
             "shard": "s.jsonl.gz", "sha256": "a" * 64}
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"schema": "x", "tier": "LOCAL", "shards": [shard]}),
                                             encoding="utf-8")
    if avec_catalogue:
        (coffre / "COFFRE_INDEX.json").write_text('{"catalogue": "v1"}', encoding="utf-8")
    return coffre


def test_le_plan_du_labo_porte_l_empreinte_du_catalogue_et_passe_la_verification(tmp_path, monkeypatch):
    coffre = _coffre(tmp_path)
    monkeypatch.setattr(CD, "RACINE", tmp_path)
    destination = tmp_path / "runtime" / "labo_deux_phases_x" / "plan_tranches.json"

    code = CD._plan_depuis_le_coffre(SimpleNamespace(sortie=str(destination), budget=500_000, depuis_utc=""), HEURE)

    assert code == 0
    plan = json.loads(destination.read_text(encoding="utf-8"))
    assert plan["catalogue_coffre_sha256"] == hashlib.sha256((coffre / "COFFRE_INDEX.json").read_bytes()).hexdigest()
    assert CD.verifier_plan_coffre(plan, tmp_path) is None


def test_sans_catalogue_lisible_aucun_plan_n_est_ecrit(tmp_path, monkeypatch):
    _coffre(tmp_path, avec_catalogue=False)
    monkeypatch.setattr(CD, "RACINE", tmp_path)
    destination = tmp_path / "runtime" / "labo_deux_phases_x" / "plan_tranches.json"

    code = CD._plan_depuis_le_coffre(SimpleNamespace(sortie=str(destination), budget=500_000, depuis_utc=""), HEURE)

    assert code == 2
    assert not destination.exists()
