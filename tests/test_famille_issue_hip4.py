"""10/12/2026 — famille ``issue_hip4`` : issues des marchés à issue HIP-4 réglés (``settledOutcome``, API publique).

Collecte UNIQUE autorisée par Florent le 10/12 (« Oui, collecte unique », puis « Tu as toutes les autorisations »),
lecture seule, par ``tools/collecter_issues_hip4.py`` dans ``runtime/data/issues_hip4_reglees.jsonl``. Une issue réglée ne
change plus : l'identité est le numéro du marché, relu plus tard = la même issue. Le coffre ne gardait que les
règlements GAGNANTS (le lecteur de fills jette les règlements à prix 0) : cette famille porte les deux.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import collecter_issues_hip4 as COL  # noqa: E402
import magasin_barres as MB  # noqa: E402
import sceller_coffre_local as SC  # noqa: E402

from hl_observer.backtesting.copy_vault_tier_local import FAMILLES_EXCLUES_DU_REPLAY  # noqa: E402
from hl_observer.datasets import coffre_certifie as CC  # noqa: E402

MAINTENANT = 1_796_700_000_000
FAMILLE, SOURCE = "issue_hip4", "REST_SETTLED_OUTCOME"
SPEC = {"outcome": 2583, "name": "template:binaryPrice",
        "description": "perp:BTC|priceDescription:BTC-USDC perp mark|seconds:60|threshold:77303|time:20260911-2130",
        "sideSpecs": [{"name": "template:Yes"}, {"name": "template:No"}], "quoteToken": "USDC"}
ISSUE = {"source": "settledOutcome", "outcome": 2583, "classe_liste": "court", "http": 200,
         "recu_ms": 1_796_600_000_000, "reponse": {"spec": SPEC, "settleFraction": "1.0", "details": "template"}}


def _certifier(rec: dict):
    return CC.certifier_record(rec, famille=FAMILLE, source=SOURCE, now_ms=MAINTENANT)


def test_la_famille_est_reconnue_par_le_nom_et_par_le_contenu() -> None:
    assert CC.detecter_famille("issues_hip4_reglees.jsonl") == (FAMILLE, SOURCE)
    assert CC.sniffer_famille(ISSUE) == (FAMILLE, SOURCE)


def test_une_issue_valide_passe_datee_par_sa_reception_et_une_issue_douteuse_va_en_quarantaine() -> None:
    norm, decision, raison = _certifier(ISSUE)
    assert decision == CC.PASS, raison
    assert SC._ts_primaire(norm, FAMILLE) == ISSUE["recu_ms"]
    assert norm["causal_observation"] is False, "rattrapée après coup : jamais une observation en direct"
    perdante = {**ISSUE, "reponse": {**ISSUE["reponse"], "settleFraction": "0.0"}}
    assert _certifier(perdante)[1] == CC.PASS, "une issue PERDANTE (0) est une vraie issue : elle entre au coffre"
    for defaut in ({"http": 500}, {"reponse": None}, {"recu_ms": None}, {"recu_ms": MAINTENANT + 86_400_000},
                   {"outcome": 9999}, {"reponse": {**ISSUE["reponse"], "settleFraction": "abc"}},
                   {"reponse": {**ISSUE["reponse"], "settleFraction": "1.5"}},
                   {"reponse": {**ISSUE["reponse"], "spec": None}}):
        assert _certifier({**ISSUE, **defaut})[1] == CC.QUARANTAINE, defaut


def test_l_identite_est_l_instant_de_reception_et_le_numero_du_marche() -> None:
    """L'index des identités range chaque famille par son instant (`tests/test_identites_bornees.py`) : l'identité porte
    donc l'heure de réception. La même ligne scellée deux fois = une ; la collecte est unique et sa reprise ne refait
    jamais un marché déjà écrit."""
    norm = _certifier(ISSUE)[0]
    base = CC.identite(norm, FAMILLE)
    assert base == (FAMILLE, ISSUE["recu_ms"], 2583)
    assert CC.identite(_certifier(dict(ISSUE))[0], FAMILLE) == base
    assert CC.identite({**norm, "outcome": 2584}, FAMILLE) != base


def test_le_scelleur_trouve_le_fichier_dans_runtime_data(tmp_path: Path) -> None:
    f = tmp_path / "runtime" / "data" / "issues_hip4_reglees.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps(ISSUE) + "\n", encoding="utf-8")
    trouves = {chemin.name: famille for chemin, famille, _s in SC.collecter_fichiers(tmp_path, tout=False)}
    assert trouves.get("issues_hip4_reglees.jsonl") == FAMILLE


def test_la_famille_a_un_etat_declare_hors_du_rejeu_copy_vault() -> None:
    assert FAMILLE in FAMILLES_EXCLUES_DU_REPLAY
    assert FAMILLE in MB.LECTEURS


def test_le_collecteur_ecrit_des_lignes_certifiables_et_reprend_sans_doublon(tmp_path: Path) -> None:
    sortie = tmp_path / "issues.jsonl"
    reponses = {2583: (200, ISSUE["reponse"]), 2584: (500, None)}
    n = COL.collecter([2583, 2584], sortie, demander=lambda o: reponses[o], pause_s=0.0, horloge_ms=lambda: 1_796_600_000_000)
    assert n == 2
    lignes = [json.loads(x) for x in sortie.read_text(encoding="utf-8").splitlines()]
    assert _certifier(lignes[0])[1] == CC.PASS and _certifier(lignes[1])[1] == CC.QUARANTAINE
    assert COL.collecter([2583, 2584], sortie, demander=lambda o: reponses[o], pause_s=0.0) == 0, "reprise : rien de refait"
