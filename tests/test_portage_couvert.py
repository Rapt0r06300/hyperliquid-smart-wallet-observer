"""Portage couvert sur funding (26/11/2026) : la regle figee, mesuree sans regarder le futur."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

from hl_observer.backtesting import copy_vault_research_planner as PLAN  # noqa: E402
from hl_observer.backtesting import portage_couvert as P  # noqa: E402

H, J = P.HEURE_MS, P.JOUR_MS
J0 = 20_000                                                     # un jour UTC quelconque


def _obs(coin: str, jours: range, taux) -> list[tuple]:
    """Une observation par heure ; ``taux`` peut dependre du jour (fonction) ou etre constant."""
    out = []
    for j in jours:
        for h in range(24):
            out.append((coin, (J0 + j) * J + h * H + 5, taux(j) if callable(taux) else taux))
    return out


def test_portage_desactive_avant_de_lire_des_donnees_ou_de_simuler():
    def observations_interdites():
        raise AssertionError("les observations d'une famille désactivée ne doivent pas être consommées")
        yield

    rapport = P.etudier(observations_interdites())

    assert rapport["verdicts"][0]["status"] == "DISABLED_BY_SCOPE"
    assert rapport["inputs"]["coins"] is None
    assert rapport["economically_proven"] is False
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE:carry"):
        P.simuler_portage({}, P.PortageConfig())


def test_une_heure_n_est_comptee_qu_une_fois_et_les_lignes_illisibles_sont_ignorees():
    obs = _obs("BTC", range(2), 1e-5) + _obs("BTC", range(1), 9e-5)            # doublons : premiere vue gardee
    obs += [("BTC", None, 1e-5), ("", J0 * J, 1e-5), ("ETH", J0 * J, "abc"), ("ETH", True, 1e-5)]
    fj = P.funding_journalier(obs)
    assert fj["coins"] == ["BTC"] and fj["heures"][0].tolist() == [24.0, 24.0]
    assert abs(fj["somme"][0, 0] - 24e-5) < 1e-12


@pytest.mark.parametrize("config", [P.PortageConfig(), P.PortageConfig(k=1), P.PortageConfig(k=2)])
def test_simulation_portage_est_bloquee_par_le_scope(config):
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE:carry"):
        P.simuler_portage({}, config)


def test_verdicts():
    rapport = P.etudier(())
    assert rapport["status"] == rapport["verdicts"][0]["status"] == "DISABLED_BY_SCOPE"
    assert rapport["hypotheses_tested"] == [] and rapport["economically_proven"] is False
    assert rapport["primary"]["net_moyen_bps_mois_notionnel"] is None


def test_le_planificateur_lit_le_portage():
    rapport = P.etudier(())
    record = {"verdicts": rapport["verdicts"], "primary": rapport["primary"], "config": rapport["config"]}
    plan = PLAN.build_plan([record])
    ligne = next(h for h in plan["hypotheses"] if h["hypothesis"] == P.HYPOTHESE)
    assert ligne["status"] == "DISABLED_BY_SCOPE" and ligne["effet"] is None
    assert ligne["hors_famille_copyvault"] is True and ligne["priorite"] == 0
    assert plan["prochaine_action"] != P.HYPOTHESE


def test_le_rapport_du_labo_se_lit():
    import etude_copiabilite as E

    rapport = P.etudier(())
    texte = E.render_portage_report(rapport, {"experiment_id": "x", "code_head": "y"})
    assert "funding_hedged_carry_majors" in texte and "DISABLED_BY_SCOPE" in texte


def test_sans_funding_le_labo_continue(tmp_path, monkeypatch):
    import etude_copiabilite as E

    # coffre PRESENT (sinon la garde commune « coffre LOCAL absent » repond 2 pour toutes les etudes), sans funding
    (tmp_path / "runtime" / "coffre_certifie").mkdir(parents=True)
    (tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text('{"shards": []}', encoding="utf-8")
    monkeypatch.setattr(E, "select_shards", lambda root, wanted, **_: ({"funding_history": []}, []))
    monkeypatch.setattr(sys, "argv", ["etude_copiabilite.py", "--root", str(tmp_path), "--portage"])
    assert E.main() == 0
