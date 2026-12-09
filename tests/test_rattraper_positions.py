"""8/12/2026 — Florent : « Il ne faut pas de trou ! » puis « on invente pas on rattrape ! ». Les positions des vaults
d'une fenêtre sans photo se RATTRAPENT depuis les fills de la source : chaque fill porte la position d'AVANT lui, donc
la position d'après est exacte, et un seul fill manquant casse la chaîne. Double preuve exigée : la chaîne part de la
photo observée avant le trou et retombe EXACTEMENT sur celle d'après, coin par coin. Sinon la fenêtre est rejetée."""
from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import rattraper_positions as RP  # noqa: E402

from hl_observer.datasets import coffre_certifie as CC  # noqa: E402

T0, T1 = 1_795_200_000_000, 1_795_210_000_000
V = "0x1e37a337ed460039d1b15bd3bc489de789768d5e"


def _f(ts: int, avant: str, signe: int, taille: str) -> tuple[int, Decimal, Decimal]:
    return (ts, Decimal(avant), Decimal(avant) + signe * Decimal(taille))


def test_une_fenetre_juste_est_rattrapee_fill_par_fill() -> None:
    fills = [_f(T0 + 1_000_000, "1", +1, "2"), _f(T0 + 2_000_000, "3", -1, "3")]
    ok, evenements, raison = RP.enchainer(Decimal("1"), Decimal("0"), fills, T0, T1)
    assert ok, raison
    assert evenements == [(T0 + 1_000_000, Decimal("3")), (T0 + 2_000_000, Decimal("0"))]


def test_un_fill_manquant_casse_la_chaine_et_la_fenetre_est_rejetee() -> None:
    fills = [_f(T0 + 1_000_000, "1", +1, "2"), _f(T0 + 2_000_000, "5", -1, "5")]   # 3 → 5 : un fill manque
    ok, _e, raison = RP.enchainer(Decimal("1"), Decimal("0"), fills, T0, T1)
    assert not ok and "chaîne" in raison


def test_une_ancre_d_apres_contredite_rejette_la_fenetre() -> None:
    fills = [_f(T0 + 1_000_000, "1", +1, "2")]
    assert not RP.enchainer(Decimal("1"), Decimal("4"), fills, T0, T1)[0]


def test_une_position_qui_change_sans_aucun_fill_rejette_la_fenetre() -> None:
    assert not RP.enchainer(Decimal("1"), Decimal("2"), [], T0, T1)[0]
    assert RP.enchainer(Decimal("1"), Decimal("1"), [], T0, T1) == (True, [], "")


def test_un_fill_deja_compte_dans_la_photo_d_avant_est_reconnu() -> None:
    fills = [_f(T0 - 500, "0", +1, "1"),                     # juste avant la photo : déjà dedans
             _f(T0 + 1_000_000, "1", +1, "1")]
    ok, evenements, raison = RP.enchainer(Decimal("1"), Decimal("2"), fills, T0, T1)
    assert ok, raison
    assert evenements == [(T0 + 1_000_000, Decimal("2"))]


def test_un_ordre_d_execution_decale_de_quelques_secondes_est_resolu() -> None:
    fills = [_f(T0 + 1_000_000, "3", +1, "1"),               # horodaté avant, exécuté après
             _f(T0 + 1_003_000, "1", +1, "2")]
    ok, evenements, raison = RP.enchainer(Decimal("1"), Decimal("4"), fills, T0, T1)
    assert ok, raison
    assert [p for _t, p in evenements] == [Decimal("3"), Decimal("4")]
    assert [t for t, _p in evenements] == sorted(t for t, _p in evenements), "instants croissants"


def test_une_fenetre_rejette_tout_le_vault_si_un_seul_coin_echoue() -> None:
    etat0 = {"BTC": Decimal("1"), "ETH": Decimal("2")}
    etat1 = {"BTC": Decimal("3"), "ETH": Decimal("5")}                         # ETH change sans fill
    fills = {"BTC": [_f(T0 + 1_000_000, "1", +1, "2")]}
    ok, lignes, raisons = RP.rattraper_fenetre(V, etat0, etat1, fills, T0, T1)
    assert not ok and lignes == [] and "ETH" in raisons


def test_les_lignes_rattrapees_sont_etiquetees_et_passent_la_vraie_certification() -> None:
    etat0, etat1 = {"BTC": Decimal("1")}, {"BTC": Decimal("3")}
    ok, lignes, _r = RP.rattraper_fenetre(V, etat0, etat1, {"BTC": [_f(T0 + 1_000_000, "1", +1, "2")]}, T0, T1)
    assert ok and len(lignes) == 1
    (ligne,) = lignes
    assert ligne["szi"] == 3.0 and ligne["source"] == RP.SOURCE and ligne["received_at_ms"] is None
    assert ligne["causal_forward_eligible"] is False and ligne["preuve"]["ancre_avant_ms"] == T0
    assert CC.detecter_famille(RP.SORTIE.name) == ("position_rattrapee", RP.SOURCE)
    norm, decision, raison = CC.certifier_record(json.loads(json.dumps(ligne)), famille="position_rattrapee",
                                                 source=RP.SOURCE, now_ms=T1 + 1)
    assert decision == CC.PASS, raison
    assert CC.identite(norm, "position_rattrapee")[0] == "position_rattrapee"
    for defaut in ({"received_at_ms": T0 + 5}, {"preuve": None}, {"source": "RECONSTRUIT"},
                   {"ts_ms": T1 + 5_000_000}):
        assert CC.certifier_record({**ligne, **defaut}, famille="position_rattrapee", source=RP.SOURCE,
                                   now_ms=T1 + 1)[1] == CC.QUARANTAINE, defaut
