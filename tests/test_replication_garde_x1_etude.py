"""Étude « réplication lente CONFORME x1 » : 6 variantes et règle de verdict PRÉ-ENREGISTRÉES (10/12/2026, 11:22).

docs/audit/AVANCEMENT_OBJECTIF.md : réalignement {1 h, 4 h, 24 h} × bande {2 %, 10 %}, cible 90 % du plafond, garde à
95 % ; PROMETTEUR seulement si la borne basse de l'intervalle bootstrap par jour à 1 - 0,05/6 (Bonferroni) est > 0 ET
le net moyen réel dépasse le net moyen de CHAQUE placebo (portefeuilles décalés) ; REJETÉ si la borne haute < 0 ;
sinon PLUS DE DONNÉES. Aucune variante ajoutée après coup : ces tests figent la liste et la règle."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tests"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import test_replication_examen_en_bloc as MONDES  # noqa: E402

from hl_observer.backtesting import copy_vault_replication_paper as R  # noqa: E402

_spec = importlib.util.spec_from_file_location("etude_copiabilite_garde", RACINE / "tools" / "etude_copiabilite.py")
E = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(E)

H = 3_600_000


def test_les_six_variantes_preenregistrees_et_rien_d_autre():
    variantes = dict(E.VARIANTES_GARDE_X1)
    assert len(E.VARIANTES_GARDE_X1) == 6 == len(variantes)
    reglages = {(c.rebalance_ms, c.band_fraction) for c in variantes.values()}
    assert reglages == {(h * H, b) for h in (1, 4, 24) for b in (0.02, 0.10)}
    defaut = R.ReplicationConfig()
    for config in variantes.values():
        assert config.marge_plafond == 0.10 and config.seuil_garde == 0.95
        for champ in ("capital_usd", "leverage_cap", "reaction_ms", "max_snapshot_age_ms", "min_order_usd",
                      "taker_fee_bps", "apply_spread", "apply_funding", "min_target_known_fraction"):
            assert getattr(config, champ) == getattr(defaut, champ), champ
    assert E.QUANTILES_BONFERRONI == (0.05 / 12, 1 - 0.05 / 12)


def _par_leader(nets_par_jour: dict[int, list[float]]) -> dict:
    par = {}
    for i in range(max(len(v) for v in nets_par_jour.values())):
        jours = [j for j, v in nets_par_jour.items() if i < len(v)]
        par[f"L{i}"] = {"full": {"status": "OK", "complete_days": len(jours), "days_utc": jours,
                                 "daily_net_usd": [nets_par_jour[j][i] for j in jours], "funding_coverage": 1.0},
                        "cost_usd_per_day": {}}
    return par


def test_l_intervalle_corrige_est_plus_large_et_le_defaut_ne_change_pas():
    rng = np.random.default_rng(3)
    par = _par_leader({j: list(rng.normal(0.05, 0.2, 5)) for j in range(25)})
    a = R.synthese_replication(par)
    b = R.synthese_replication(par)
    assert a == b and "interval_bonferroni" not in a
    c = R.synthese_replication(par, quantiles=E.QUANTILES_BONFERRONI, bootstrap_samples=20_000)
    assert c["interval_bonferroni"][0] < a["interval_95"][0] and c["interval_bonferroni"][1] > a["interval_95"][1]
    assert c["interval_quantiles"] == list(E.QUANTILES_BONFERRONI) and "interval_95" not in c


def test_le_statut_suit_l_intervalle_corrige():
    # 25 jours, moyenne 0,01, écart-type 0,0208 : moyenne / erreur type = 2,4 -> au-dessus de 1,96 (95 %), en dessous
    # de 2,64 (Bonferroni pour 6 variantes) : PROMISING sans correction, plus avec.
    z = np.random.default_rng(5).normal(size=25)
    z = (z - z.mean()) / z.std()
    par = _par_leader({j: [0.01 + 0.0208 * float(x)] for j, x in enumerate(z)})
    assert R.synthese_replication(par)["status"] == "PROMISING"
    assert R.synthese_replication(par, quantiles=E.QUANTILES_BONFERRONI, bootstrap_samples=20_000)["status"] != "PROMISING"


@pytest.mark.parametrize(("bonferroni", "placebos", "attendu"), [
    ({"status": "PROMISING", "net_usd_per_day": 0.30}, [0.10, -0.2, 0.29], "PROMISING"),
    ({"status": "PROMISING", "net_usd_per_day": 0.30}, [0.10, 0.31, 0.0], "MORE_DATA"),
    ({"status": "PROMISING", "net_usd_per_day": 0.30}, [0.10, None, 0.0], "MORE_DATA"),
    ({"status": "PROMISING", "net_usd_per_day": 0.30}, [], "MORE_DATA"),
    ({"status": "PROMISING", "net_usd_per_day": 0.30}, None, "MORE_DATA"),
    ({"status": "REJECTED", "net_usd_per_day": -0.5}, None, "REJECTED"),
    ({"status": "MORE_DATA", "net_usd_per_day": 0.1}, None, "MORE_DATA"),
    ({"status": "UNMEASURABLE", "net_usd_per_day": None}, None, "UNMEASURABLE"),
])
def test_regle_de_verdict(bonferroni, placebos, attendu):
    nets = None if placebos is None else [{"decalage_h": h, "net_usd_per_day": v}
                                          for h, v in zip((-72, -48, -24, 24, 48, 72), placebos, strict=False)]
    if nets is not None and len(nets) == 3:
        nets += [{"decalage_h": h, "net_usd_per_day": -1.0} for h in (24, 48, 72)]
    assert E.verdict_garde_x1(bonferroni, nets)["status"] == attendu


def _monde_propre(graine: int):
    """BTC et ETH cotés chaque minute pendant 3 jours (marche aléatoire), funding connu : des journées mesurables."""
    rng = np.random.default_rng(graine)
    debut = 1_794_000_000_000 - 1_794_000_000_000 % (24 * H)
    ts = debut + np.arange(0, 3 * 24 * 60 + 1, dtype=np.int64) * 60_000
    px = np.column_stack([100.0 * np.exp(np.cumsum(rng.normal(0, 0.002, len(ts)))),
                          50.0 * np.exp(np.cumsum(rng.normal(0, 0.003, len(ts))))])
    panel = MONDES.PricePanel(ts=ts, px=px, coins=("BTC", "ETH"), provenance="TEST", stale_ms=120_000)
    portefeuille = [(int(t) - 30_000, 1_000.0, {"BTC": float(4 + (i // 240) % 3), "ETH": -float(3 + (i // 360) % 2)})
                    for i, t in enumerate(ts)]
    funding = {c: np.full(len(ts), 1e-5) for c in ("BTC", "ETH")}
    return panel, portefeuille, {"BTC": 1.0, "ETH": 1.5}, funding, {"BTC": 4, "ETH": 3}


def test_placebo_sans_decalage_rend_le_net_reel():
    panel, portefeuille, spreads, funding, precision = _monde_propre(4)
    config = dict(E.VARIANTES_GARDE_X1)["1h_bande2"]
    reel = {"L": {"full": R.run_replication(portefeuille, panel, spreads, config, funding_rates=funding,
                                            sz_decimals_by_coin=precision), "cost_usd_per_day": {}}}
    attendu = R.synthese_replication(reel, config, min_days=1)["net_usd_per_day"]
    placebo = E.net_moyen_sous_placebo({"L": portefeuille}, panel, spreads, config, funding=funding,
                                       min_snapshots=1, sz_decimals=precision, decalage_h=0, min_days=1)
    assert attendu is not None and placebo["net_usd_per_day"] == attendu
