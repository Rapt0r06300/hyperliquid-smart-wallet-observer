"""11/12/2026 — décision de Claude, déléguée par Florent (« Je te laisse choisir, mais il faudrait voir comment essayer
de faire en sorte de gagner de l'argent. Peut-être que copie volt ne suffit pas ») : les JUGES EN AVANT PAPER du portage
(carry) et de HLP repassent. Ce sont les deux seules pistes mesurées positives (loi ``carry_delta_neutre`` ; HLP, seul
suivi en avant qui gagne). Ils ne lisent et ne jugent que leurs suivis ÉCRITS D'AVANCE : aucune intention d'ordre, aucun
PnL du moteur, aucune ligne au tableau des scores. Le périmètre canonique reste Copy-Vault seul ; les autres entrées
(compte papier unique, gels d'études, segments d'étude de HLP) restent refusées."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "src", ROOT / "tools"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import goal2_hlp as hlp  # noqa: E402
import portage_marge_portefeuille_en_avant as portage_marge_avant  # noqa: E402
import portage_regle_gelee_en_avant as portage_regle  # noqa: E402
import portage_suivi_en_avant as portage_avant  # noqa: E402
from hl_observer.strategies import active_scope as S  # noqa: E402


def test_seuls_carry_et_hlp_ont_des_juges_en_avant_et_le_perimetre_reste_copy_vault() -> None:
    assert S.forward_paper_judge_allowed("carry") and S.forward_paper_judge_allowed("hlp")
    assert S.forward_paper_judge_allowed("copy_vault"), "la famille active garde ses juges"
    for famille in ("cross_venue_dislocation", "cross_venue_dislocation_v2", "lead_lag", "funding_carry", "market_making",
                    "triangular_arbitrage", "twap_metaorder", "external_github_profiles", "inconnue", ""):
        assert not S.forward_paper_judge_allowed(famille), famille
    assert S.active_strategy_families() == frozenset({"copy_vault"}), "le moteur reste Copy-Vault seul"
    assert not S.strategy_can_materialize("carry") and not S.strategy_can_materialize("hlp"), "aucun PnL du moteur"


class _Sentinelle(Exception):
    pass


@pytest.mark.parametrize("segment", ["papier", "prospectif"])
def test_le_juge_hlp_en_avant_passe_le_scope(segment: str, monkeypatch) -> None:
    def lire():
        raise _Sentinelle                         # atteint seulement APRÈS le contrôle de périmètre ; aucun réseau
    monkeypatch.setattr(hlp, "lire", lire)
    with pytest.raises(_Sentinelle):
        hlp.main(["--lire", "--segment", segment, "--sans-registre"])


@pytest.mark.parametrize("segment", ["exploration", "validation"])
def test_les_segments_d_etude_de_hlp_restent_refuses(segment: str, monkeypatch, capsys) -> None:
    appels: list[str] = []
    monkeypatch.setattr(hlp, "lire", lambda: appels.append("requête HLP"))
    assert hlp.main(["--lire", "--segment", segment]) == 3
    assert "DISABLED_BY_SCOPE" in capsys.readouterr().err and appels == []


@pytest.mark.parametrize("main, args", [
    (portage_avant.main, []),
    (portage_regle.main, ["--juger", "--cache-seulement"]),
    (portage_marge_avant.main, ["--juger", "--cache-seulement"]),
])
def test_les_juges_en_avant_du_portage_passent_le_scope(main, args, tmp_path: Path, capsys) -> None:
    main(["--root", str(tmp_path), *args])
    sortie = capsys.readouterr()
    assert "DISABLED_BY_SCOPE" not in sortie.err + sortie.out, sortie.err


def test_le_juge_de_la_regle_gelee_refuse_en_clair_sans_ses_entrees(tmp_path: Path, capsys) -> None:
    """Le refus de périmètre cachait un plantage : sans ses entrées, le juge levait FileNotFoundError."""
    assert portage_regle.main(["--root", str(tmp_path), "--juger", "--cache-seulement", "--memoire-min-go", "0"]) == 2
    sortie = capsys.readouterr().out
    assert "[REFUS] entrees du gel absentes" in sortie and "PAIRES_CANDIDATES.json" in sortie
