"""La réplication lente reçoit la précision de taille CERTIFIÉE (10/12/2026).

Avant : ``run_replication_paper`` n'envoyait aucun ``sz_decimals_by_coin`` à ``run_replication`` → aucun ordre simulé,
176 leaders sur 178 « non mesurables ». Désormais l'étude lit les szDecimals exacts (réponse ``meta`` certifiée du
magasin de ticks) et, pour les autres marchés, la borne prouvée par les positions certifiées (contrôlée sur les marchés
communs). Ces tests verrouillent : la table arrive à la réplique de CHAQUE leader et aux répliques placebo, et le
rapport dit d'où vient chaque précision."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import etude_copiabilite as E  # noqa: E402

_PANNEAU = E.cop.PricePanel(ts=E.np.array([1_795_000_000_000, 1_795_000_060_000], dtype=E.np.int64),
                            px=E.np.ones((2, 1)), coins=("BTC",), provenance="test", stale_ms=120_000)
_PORTEFEUILLE = [(1_795_000_000_000 + i, 100.0, {"BTC": 0.01402, "PENDLE": 12.5}) for i in range(3)]


def _monter(monkeypatch, vus: list) -> None:
    monkeypatch.setattr(E, "select_shards", lambda *_a, **_k: ({"snapshot": [{"path": "a"}], "book_l2": []}, []))
    monkeypatch.setattr(E, "experiment_identity", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "inclure_sources_dans_identite", lambda identite, _sources: identite)
    monkeypatch.setattr(E, "_panneau_de_prix", lambda *_a, **_k: (_PANNEAU, "tier", None))
    monkeypatch.setattr(E, "load_half_spreads", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "load_funding", lambda *_a, **_k: [])
    monkeypatch.setattr(E.cop, "build_funding_rates", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "load_snapshots_portefeuille", lambda _lots: iter(()))
    monkeypatch.setattr(E.replication, "portefeuilles_depuis_instantanes", lambda _f: ({"0xa": _PORTEFEUILLE}, {}))
    monkeypatch.setattr(E.PRECISION, "lire", lambda _racine: ({"BTC": 5}, {"lots_lus": 1}))
    monkeypatch.setattr(E, "capacite_de_la_fenetre", lambda *_a, **_k: {})          # lecture du coffre
    monkeypatch.setattr(E, "resumer_la_capacite", lambda *_a, **_k: {"part_volume_coins_etroits": 0,
                                                                   "part_volume_capacite_inconnue": 0})

    def decomposer(_p, _panel, _ecarts, _config, *, funding_rates, sz_decimals_by_coin=None):
        vus.append(("leader", dict(sz_decimals_by_coin or {})))
        return {"full": {"net_usd_per_day": 0.5, "complete_days": 1, "days_utc": [0]}, "cost_usd_per_day": {}}

    def repliquer(_p, _panel, _ecarts, _config, *, funding_rates, sz_decimals_by_coin=None, **_k):
        vus.append(("placebo", dict(sz_decimals_by_coin or {})))
        return {"net_usd_per_day": 0.1, "complete_days": 1, "days_utc": [0]}

    monkeypatch.setattr(E.replication, "decomposer_les_pertes", decomposer)
    monkeypatch.setattr(E.replication, "run_replication", repliquer)
    monkeypatch.setattr(E.replication, "synthese_replication",
                        lambda *_a, **_k: {"status": "MORE_DATA", "reason": "test", "hypothesis": "h", "leader_days": 1,
                                           "distinct_days": 1, "interval_95": None})


def test_la_table_de_precision_arrive_a_chaque_replique(monkeypatch):
    vus: list = []
    _monter(monkeypatch, vus)
    E.run_replication_paper(Path("."), price="mids", write=False, min_snapshots=2, placebos=True, workers=1)
    attendu = {"BTC": 5, "PENDLE": 1}          # BTC exact (meta certifiée) ; PENDLE borne prouvée par les positions
    assert vus[0] == ("leader", attendu)
    placebos = [t for genre, t in vus if genre == "placebo"]
    assert placebos and all(t == attendu for t in placebos)


def test_le_rapport_dit_d_ou_vient_chaque_precision(monkeypatch):
    _monter(monkeypatch, [])
    rapport = E.run_replication_paper(Path("."), price="mids", write=False, min_snapshots=2, placebos=False,
                                      workers=1)["report"]
    precision = rapport["inputs"]["precision_des_tailles"]
    assert precision["sources"] == {"EXACTE_META_CERTIFIEE": 1, "BORNE_PROUVEE_POSITIONS": 1}
    assert precision["bornes_retenues"] is True
    assert precision["marches_par_source"] == {"BTC": "EXACTE_META_CERTIFIEE", "PENDLE": "BORNE_PROUVEE_POSITIONS"}
    assert not any("arrondi de lot n'est pas modélisé" in c for c in rapport["caveats"])
