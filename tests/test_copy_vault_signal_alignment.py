"""Signaux évaluables : la découpe temporelle du labo ne porte que sur ce qui peut être mesuré."""
from __future__ import annotations

import pytest

from hl_observer.backtesting import copy_vault_local_lab as lab
from hl_observer.backtesting.copy_vault_signal_alignment import AvailabilityClocks, evaluable_signals

DAY = 86_400_000


def _mo(coin: str, ts: int, action: str = "OPEN") -> dict:
    return {"coin": coin, "signal_ts_ms": ts, "action": action}


def _book(ts: int, **extra) -> dict:
    return {"ts_ms": ts, "availability_ts_ms": ts, **extra}


def test_un_signal_sans_carnet_causal_recent_n_est_pas_evaluable():
    books = {"BTC": [_book(1_000), _book(50_000)]}
    metaorders = [
        _mo("BTC", 900),                 # avant tout carnet
        _mo("BTC", 1_000, "ADD"),        # carnet reçu au même instant : causal
        _mo("BTC", 31_001),              # dernier carnet vieux de 30,001 s : trop ancien
        _mo("BTC", 49_999),              # le carnet de 50 000 est POSTÉRIEUR : jamais utilisé
        _mo("BTC", 60_000, "ADD"),
        _mo("ETH", 60_000),              # aucun carnet pour ce coin
    ]

    resultat = evaluable_signals(metaorders, books, min_signals_per_day=1)

    assert resultat["timestamps"] == [1_000, 60_000]
    assert resultat["aligned_adds"] == 2
    assert resultat["summary"]["evaluable_by_action"] == {"ADD": 2}
    assert resultat["summary"]["signals"] == 6
    # règle par défaut : un jour avec 2 signaux évaluables est trop clairsemé pour porter la découpe
    defaut = evaluable_signals(metaorders, books)
    assert defaut["timestamps"] == [] and defaut["aligned_adds"] == 2
    assert defaut["summary"]["evaluable_utc_days"] == 0
    assert defaut["summary"]["sparse_utc_days_excluded_from_split"] == 1


def test_carnets_non_tries_et_gros_volumes_restent_exacts():
    books = {"BTC": [_book(t) for t in (5_000, 1_000, 3_000)]}
    metaorders = [_mo("BTC", t) for t in range(0, 40_000, 7)]
    resultat = evaluable_signals(metaorders, books, min_signals_per_day=1)
    attendu = [t for t in range(0, 40_000, 7) if 1_000 <= t <= 35_000]
    assert resultat["timestamps"] == attendu


def test_la_decoupe_ignore_les_jours_sans_carnet():
    """Régression du 2026-11-10 : 768 jours de signaux sans carnet plaçaient TRAIN dans le vide."""
    historiques = [_mo("BTC", jour * DAY + 1_000) for jour in range(1, 701)]
    recents = [_mo("BTC", (800 + jour) * DAY + 1_000 + k * 60_000)
               for jour in range(10) for k in range(12)]
    # quelques signaux isolés AVEC carnet, étalés sur d'anciens jours : ils ne doivent pas porter la découpe
    isoles = [_mo("BTC", (700 + jour) * DAY + 1_000) for jour in range(0, 60, 4)]
    books = {"BTC": [_book((800 + jour) * DAY + 500 + k * 60_000)
                     for jour in range(10) for k in range(12)]
                    + [_book((700 + jour) * DAY + 500) for jour in range(0, 60, 4)]}

    alignement = evaluable_signals(historiques + isoles + recents, books)
    bornes = lab._bounds(alignement["timestamps"])
    tous = lab._bounds([row["signal_ts_ms"] for row in historiques + isoles + recents])

    assert alignement["summary"]["evaluable_utc_days"] == 10
    assert alignement["summary"]["sparse_utc_days_excluded_from_split"] == 15
    assert bornes is not None and tous is not None
    # la découpe sur tous les signaux ferme TRAIN bien avant le premier carnet : aucun trade possible
    assert tous["train_end_ms"] < 800 * DAY
    # la découpe sur les signaux évaluables place TRAIN là où des carnets existent
    assert bornes["train_start_ms"] >= 800 * DAY
    evaluables_train = [t for t in alignement["timestamps"]
                        if bornes["train_start_ms"] <= t <= bornes["train_end_ms"]]
    assert len(evaluables_train) >= 5


def test_l_evaluabilite_ne_depend_pas_des_donnees_futures():
    """Ajouter des carnets ou des signaux POSTÉRIEURS ne change pas le statut des signaux passés."""
    books = {"BTC": [_book(1_000)]}
    passe = [_mo("BTC", 1_500), _mo("BTC", 40_000)]
    avant = evaluable_signals(passe, books, min_signals_per_day=1)
    apres = evaluable_signals(
        passe + [_mo("BTC", 90_000)], {"BTC": [_book(1_000), _book(89_000)]}, min_signals_per_day=1)
    assert avant["timestamps"] == [1_500]
    assert apres["timestamps"][:1] == [1_500] and 40_000 not in apres["timestamps"]


def test_densite_compte_les_signaux_uniques_et_exclut_les_copies_exactes():
    duplicate = {**_mo("BTC", 1_000, "ADD"), "metaorder_id": "same"}
    result = evaluable_signals(
        [dict(duplicate) for _ in range(10)],
        {"BTC": [_book(1_000)]},
    )
    assert result["timestamps"] == []
    assert result["aligned_adds"] == 1
    assert result["summary"]["signals"] == 10
    assert result["summary"]["unique_signal_count"] == 1
    assert result["summary"]["duplicate_signal_rows"] == 9
    assert result["summary"]["evaluable_utc_days"] == 0


def test_signaux_distincts_au_meme_instant_restent_distincts():
    rows = [
        {**_mo("BTC", 1_000, "ADD"), "metaorder_id": f"signal-{index}"}
        for index in range(10)
    ]
    result = evaluable_signals(rows, {"BTC": [_book(1_000)]})
    assert result["timestamps"] == [1_000] * 10
    assert result["summary"]["unique_signal_count"] == 10
    assert result["summary"]["duplicate_signal_rows"] == 0


def test_identite_native_en_conflit_est_exclue_de_la_densite():
    rows = [
        {**_mo("BTC", 1_000, "ADD"), "metaorder_id": "same", "direction": 1},
        {**_mo("BTC", 1_000, "ADD"), "metaorder_id": "same", "direction": -1},
        *[
            {**_mo("BTC", 1_000, "ADD"), "metaorder_id": f"ok-{index}"}
            for index in range(10)
        ],
    ]
    result = evaluable_signals(rows, {"BTC": [_book(1_000)]})
    assert len(result["timestamps"]) == 10
    assert result["summary"]["unique_signal_count"] == 10
    assert result["summary"]["identity_conflict_count"] == 1


def test_un_carnet_n_est_disponible_qu_a_son_heure_de_reception():
    result = evaluable_signals(
        [_mo("BTC", 1_000, "ADD")],
        {"BTC": [{"ts_ms": 900, "exchange_ts_ms": 900, "received_at_ms": 1_200}]},
        min_signals_per_day=1,
    )
    assert result["timestamps"] == []
    assert result["aligned_adds"] == 0


def test_un_ts_de_marche_sans_horloge_de_disponibilite_est_refuse():
    result = evaluable_signals(
        [_mo("BTC", 1_000, "ADD")], {"BTC": [{"ts_ms": 900}]},
        min_signals_per_day=1,
    )
    assert result["timestamps"] == []
    assert result["summary"]["availability_clock_missing_rows"] == 1


def test_disponibilite_declaree_avant_reception_ne_cree_pas_de_signal():
    result = evaluable_signals(
        [_mo("BTC", 1000, "ADD")],
        {"BTC": [{"ts_ms": 800, "availability_ts_ms": 900, "received_at_ms": 1200}]},
        min_signals_per_day=1,
    )
    assert result["timestamps"] == []
    assert result["summary"]["availability_clock_conflicting_rows"] == 1


def test_horloge_reception_invalide_ne_peut_pas_etre_masquee_par_disponibilite():
    result = evaluable_signals(
        [_mo("BTC", 1000, "ADD")],
        {"BTC": [{"availability_ts_ms": 900, "received_at_ms": True}]},
        min_signals_per_day=1,
    )
    assert result["timestamps"] == []
    assert result["summary"]["availability_clock_missing_rows"] == 1


def test_horloges_compactes_sans_attestation_de_disponibilite_sont_refusees():
    import pytest

    with pytest.raises(ValueError, match="AVAILABILITY_CLOCK_UNVERIFIED"):
        evaluable_signals([_mo("BTC", 1_000, "ADD")], horloges={"BTC": [900]})


@pytest.mark.parametrize("stamp", [None, True, 999.9, "1000", 0, -1])
def test_horodatage_signal_invalide_ne_cree_pas_un_signal_evaluable(stamp):
    row = {"coin": "BTC", "signal_ts_ms": stamp, "action": "ADD"}
    result = evaluable_signals([row], {"BTC": [_book(900)]}, min_signals_per_day=1)
    assert result["timestamps"] == []
    assert result["summary"]["invalid_signal_timestamps"] == 1


@pytest.mark.parametrize("stamps", [[1000, 900], [True], [900.5], ["900"], [0]])
def test_horloge_compacte_invalide_ne_peut_pas_aligner_de_signaux(stamps):
    clocks = AvailabilityClocks({"BTC": stamps}, basis="RECEIVED_OR_OBSERVED_AT_MS")
    with pytest.raises(ValueError, match="AVAILABILITY_CLOCK_INVALID_OR_UNSORTED"):
        evaluable_signals([_mo("BTC", 1000)], horloges=clocks, min_signals_per_day=1)


@pytest.mark.parametrize("kwargs", [{"min_signals_per_day": 0}, {"max_book_age_ms": -1},
                                    {"min_signals_per_day": True}, {"max_book_age_ms": 1.5}])
def test_seuils_alignement_invalides_refuses(kwargs):
    with pytest.raises(ValueError):
        evaluable_signals([_mo("BTC", 1000)], {"BTC": [_book(900)]}, **kwargs)
