"""Contrôle la séparation entre observations disponibles et résultat futur."""

import json

import pytest

from hl_observer.research.book_resiliency import fraction_restauree_depuis_creux
from tools import codex_etude_reconstitution as etude


def carnet(t, quantite, *, milieu=100.0):
    return {"ts_ms": t, "received_at_ms": t, "causal_observation": True,
            "connection_id": "connexion", "l2_gap_epoch": 0,
            "bids5": [[milieu - 1, 10]], "asks5": [[milieu + 1, quantite]]}


def exemple():
    livres = [carnet(105_000, 10), carnet(107_000, 2), carnet(110_000, 8),
              carnet(170_000, 10, milieu=101)]
    ordre = {"signal_ts_ms": 110_000, "direction": 1, "causal_forward_eligible": True,
             "signal_time_basis": "LOCAL_RECEIPT"}
    return ordre, livres, [r["ts_ms"] for r in livres]


def test_le_futur_modifie_le_markout_pas_la_classe():
    ordre, livres, temps = exemple()
    groupe, rendement = etude.mesurer(ordre, livres, temps)
    assert groupe == "RECUPERATION_AU_MOINS_MOITIE"
    assert rendement is not None and rendement > 0
    livres[-1] = carnet(170_000, 10, milieu=90)
    autre_groupe, autre_rendement = etude.mesurer(ordre, livres, temps)
    assert autre_groupe == groupe and autre_rendement < 0


def test_refuse_un_carnet_recu_apres_le_signal_ou_un_gap():
    ordre, livres, temps = exemple()
    livres[1]["received_at_ms"] = 110_001
    assert etude.mesurer(ordre, livres, temps)[1] is None
    livres[1]["received_at_ms"] = 107_000
    livres[1]["l2_gap_epoch"] = 1
    assert etude.mesurer(ordre, livres, temps) == ("CONNEXION_OU_GAP", None)


def test_un_markout_aux_extremites_ne_suppose_pas_un_flux_continu_apres_signal():
    ordre, livres, temps = exemple()
    livres[-1]["connection_id"] = "nouvelle_connexion"
    livres[-1]["l2_gap_epoch"] = 1
    groupe, rendement = etude.mesurer(ordre, livres, temps)
    assert groupe == "RECUPERATION_AU_MOINS_MOITIE" and rendement > 0


def test_refuse_les_signaux_reconstruits_et_absence_de_depletion():
    ordre, livres, temps = exemple()
    ordre["causal_forward_eligible"] = False
    assert etude.mesurer(ordre, livres, temps) == ("SIGNAL_NON_OBSERVE", None)
    ordre["causal_forward_eligible"] = True
    livres[1] = carnet(107_000, 10)
    livres[2] = carnet(110_000, 12)
    assert etude.mesurer(ordre, livres, temps) == ("AUCUNE_DEPLETION_OBSERVEE", None)


def test_durees_configurables_et_strictement_positives():
    ordre, livres, temps = exemple()
    assert etude.mesurer(ordre, livres, temps, fenetre_ms=5_000, horizon_ms=60_000,
                         retard_max_ms=10_000)[1] > 0
    with pytest.raises(ValueError):
        etude.mesurer(ordre, livres, temps, fenetre_ms=True)
    with pytest.raises(ValueError):
        etude.mesurer(ordre, livres, temps, horizon_ms=0)


def test_fraction_restauree_depuis_le_creux():
    assert fraction_restauree_depuis_creux([10, 2, 6]) == 0.5
    assert fraction_restauree_depuis_creux([10, 2, 12]) == 1.25
    for valeurs in ([], [10, 10], [0, 0], [10, float("nan")], [10, -1], [True, 1]):
        assert fraction_restauree_depuis_creux(valeurs) is None


def test_comparaison_ne_remplace_pas_un_groupe_absent_par_zero():
    resultats = [
        {"tranche": "a", "markout_milieu_pb": {"RECUPERATION_AU_MOINS_MOITIE": {"n": 2, "moyenne": 4},
                                                "RECUPERATION_MOINS_MOITIE": {"n": 3, "moyenne": 1}}},
        {"tranche": "b", "markout_milieu_pb": {"RECUPERATION_AU_MOINS_MOITIE": {"n": 2, "moyenne": 5}}},
    ]
    comparaison = etude.comparer_groupes(resultats)
    assert comparaison["tranches_comparables"] == 1
    assert comparaison["ecarts_positifs"] == 1
    assert comparaison["ecarts_par_tranche"][0]["ecart_moyen_pb"] == 3


def test_etude_charge_tous_les_marches_et_refuse_un_bloc_mal_etiquete(tmp_path, monkeypatch):
    ordre, livres, _ = exemple()
    manifeste = {"sha256_metaordres": "a" * 64, "sha256_carnets": "b" * 64}
    monkeypatch.setattr(etude, "verifier_tranche_preparee", lambda _: manifeste)
    ordres = [{**ordre, "coin": coin} for coin in ("BTC", "ETH")]
    blocs = [{"coin": coin, "carnets": [{**r, "coin": coin} for r in livres]}
             for coin in ("BTC", "ETH")]
    (tmp_path / "metaordres.jsonl").write_text("".join(json.dumps(r) + "\n" for r in ordres), encoding="utf-8")
    chemin = tmp_path / "carnets.jsonl"
    chemin.write_text("".join(json.dumps(r) + "\n" for r in blocs), encoding="utf-8")
    resultat = etude.etudier(tmp_path)
    assert resultat["markout_milieu_pb"]["RECUPERATION_AU_MOINS_MOITIE"]["n"] == 2
    blocs[0]["carnets"][0]["coin"] = "ETH"
    chemin.write_text("".join(json.dumps(r) + "\n" for r in blocs), encoding="utf-8")
    with pytest.raises(ValueError, match="marché incompatible"):
        etude.etudier(tmp_path)
