"""Coût d'un aller-retour posé, file d'attente observée (12/12/2026) : lecture du coffre, mesure et verdict."""
from __future__ import annotations

import gzip
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import cout_passif_file_observee as C  # noqa: E402

MINI = {**C.PROTOCOLE, "premier_jour": "2026-11-20", "dernier_jour": "2026-11-21", "attentes_s": [10, 60]}
JOUR0 = int(np.datetime64("2026-11-20", "D").astype(np.int64)) * C.JOUR_MS


def test_l_instant_se_lit_sans_decoder_la_ligne():
    assert C.instant_de('{"coin":"BTC","exchange_ts_ms":1796699213895,"x":1}') == 1796699213895
    assert C.instant_de('{"coin": "BTC", "exchange_ts_ms": 17, "x": 1}') == 17
    assert C.instant_de('{"coin":"BTC","ts_ex":17}') is None


def test_seules_les_lignes_autour_des_decisions_sont_gardees():
    pas = 900_000
    assert C.utile(JOUR0, MINI) and C.utile(JOUR0 + 60_600, MINI) and C.utile(JOUR0 - 10_000, MINI)
    assert not C.utile(JOUR0 + 60_601, MINI) and not C.utile(JOUR0 - 10_001, MINI)
    assert C.utile(JOUR0 + pas + 300_600) and not C.utile(JOUR0 + pas + 300_601)


def test_les_classes_et_les_frais_viennent_de_la_table_mesuree():
    reduits = C.reduits_de_la_table({"table": {"xyz:NVDA": {"reduit": True, "multiplicateur": 0.2},
                                               "xyz:GOLD": {"reduit": False, "multiplicateur": 2.0}}})
    assert reduits == {"xyz:NVDA": 0.2}
    assert [C.classe_de(c, reduits) for c in ("BTC", "xyz:NVDA", "xyz:GOLD")] == ["crypto", "frais_reduits", None]
    assert C.multiplicateur("BTC", reduits) == 1.0 and C.multiplicateur("xyz:NVDA", reduits) == 0.2


def test_une_transaction_rejouee_ne_compte_qu_une_fois():
    s = C.Seaux()
    for _ in range(2):
        s.transaction("BTC", JOUR0 + 5, 100.0, 1.0, -1, 42)
    s.transaction("BTC", JOUR0 + 6, 100.0, 1.0, -1, None)
    s.transaction("BTC", JOUR0 + 6, 100.0, 1.0, -1, None)
    jour = JOUR0 // C.JOUR_MS
    tr, doublons = C.transactions_de(s, "BTC", [jour], jour_compte=jour)
    assert (len(tr), doublons) == (3, 1)
    assert C.transactions_de(s, "BTC", [jour], jour_compte=jour + 1)[1] == 0


def test_la_borne_haute_prend_le_groupement_le_plus_large():
    v = np.array([1.0, 1.0, 3.0, 3.0])
    serre = C.borne_haute(v, {"a": np.array([0, 1, 2, 3])}, niveau=0.975)
    large = C.borne_haute(v, {"a": np.array([0, 1, 2, 3]), "b": np.array([0, 0, 1, 1])}, niveau=0.975)
    assert serre["moyenne_pb"] == 2.0 and large["groupement_le_plus_large"] == "b"
    assert large["borne_haute_pb"] > serre["borne_haute_pb"] > 2.0
    attendu = 2.0 + 1.959964 * math.sqrt(4 * 4 / 3) / 4
    assert serre["borne_haute_pb"] == pytest.approx(attendu, abs=1e-3)
    assert C.borne_haute(np.array([]), {}, niveau=0.99)["n"] == 0


def _coffre(racine: Path, *, doublon: bool = True) -> None:
    """Deux jours de BTC (carnet 100 / 100,1, des ventes à 100 et des achats à 100,1 toutes les 10 s), 1 h avant à 3 h
    après minuit, en deux fragments du coffre."""
    shards = racine / "runtime" / "coffre_certifie" / "local" / "shards"
    (shards / "book_l2").mkdir(parents=True)
    (shards / "trades_marche").mkdir(parents=True)
    carnets, transactions, tid = [], [], 0
    for jour in (JOUR0, JOUR0 + C.JOUR_MS):
        for t in range(jour - 3_600_000, jour + 3 * 3_600_000, 5_000):
            carnets.append({"coin": "BTC", "exchange_ts_ms": t, "bids5": [[100.0, 5.0]], "asks5": [[100.1, 5.0]]})
            tid += 1
            vente = (t // 5_000) % 2 == 0
            transactions.append({"coin": "BTC", "exchange_ts_ms": t, "price": 100.0 if vente else 100.1, "size": 50.0,
                                 "aggressor_side": "SELL" if vente else "BUY", "tid": tid})
    if doublon:
        transactions.append(dict(transactions[722]))     # minuit + 10 s : dans une fenêtre gardée
    index = []
    for famille, nom, lignes in (("book_l2", "X__copy_vault_l2_lane.jsonl.gz", carnets),
                                 ("trades_marche", "X__copy_vault_trades_lane.jsonl.gz", transactions)):
        chemin = shards / famille / nom
        with gzip.open(chemin, "wt", encoding="utf-8") as h:
            for x in lignes:
                h.write(json.dumps(x, separators=(",", ":")) + "\n")
        index.append({"famille": famille, "shard": chemin.relative_to(racine).as_posix(),
                      "jours": ["2026-11-19", "2026-11-20", "2026-11-21"], "ts_min_ms": JOUR0 - 3_600_000})
    (racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(
        json.dumps({"lots": [], "shards": index}, indent=2), encoding="utf-8")


def test_la_mesure_de_bout_en_bout_sur_un_petit_coffre(tmp_path):
    _coffre(tmp_path)
    piste = tmp_path / "piste.jsonl"
    bilan = C.mesurer_tout(tmp_path, {}, dire=lambda _t: None, protocole=MINI, memoire_libre=lambda: 99.0,
                           piste=piste)
    assert bilan["jours_decouverte"] == ["2026-11-20"] and bilan["jours_confirmation"] == ["2026-11-21"]
    assert bilan["comptes"]["doublons_retires"] == 1
    assert bilan["comptes"]["decisions"] > 0 and bilan["marches"] == {"crypto": 1, "frais_reduits": 0}
    crypto = bilan["verdict"]["crypto"]
    demi = 0.05 / 100.05 * 1e4
    assert crypto["decouverte"]["preneur"]["cout_moyen_pb"] == pytest.approx(2 * demi + 9.0, abs=1e-3)
    assert crypto["decouverte"]["pose_10s"]["part_posee"] == 1.0
    assert crypto["attente_retenue_s"] in (10, 60)
    tous = crypto["confirmation"]["tous"]
    assert tous["pose"]["moyenne_pb"] == pytest.approx(-2 * demi + 3.0, abs=1e-3)
    assert tous["preneur"]["moyenne_pb"] == pytest.approx(2 * demi + 9.0, abs=1e-3)
    assert tous["sous_2pb"] is False                       # une seule journée : la borne de Student reste infinie
    lignes = [json.loads(x) for x in piste.read_text(encoding="utf-8").splitlines()]
    assert lignes and {x["sens"] for x in lignes} == {1, -1}
    assert all(x["net_pb"] == pytest.approx(0.1 / 100.0 * 1e4 - 3.0, abs=1e-6) for x in lignes if x["sens"] == 1)


def test_la_mesure_s_arrete_sans_rien_ecrire_si_la_memoire_manque(tmp_path):
    _coffre(tmp_path)
    with pytest.raises(C.MemoireInsuffisante):
        C.mesurer_tout(tmp_path, {}, dire=lambda _t: None, protocole=MINI, memoire_libre=lambda: 1.0)


def _racine_vide(tmp_path, monkeypatch):
    table = tmp_path / C.TABLE_DES_FRAIS
    table.parent.mkdir(parents=True)
    table.write_text(json.dumps({"empreinte_sha256": C.PROTOCOLE["table_des_frais_empreinte"], "table": {}}),
                     encoding="utf-8")
    monkeypatch.setattr(C, "RACINE", tmp_path)


def test_rien_n_est_mesure_sans_pre_enregistrement_et_on_ne_pre_enregistre_qu_une_fois(tmp_path, monkeypatch):
    _racine_vide(tmp_path, monkeypatch)
    assert C.main(["--mesurer"]) == 2
    assert C.main(["--preenregistrer"]) == 0
    assert C.main(["--preenregistrer"]) == 2
    gele = json.loads((tmp_path / C.SORTIE / "PREENREGISTREMENT.json").read_text(encoding="utf-8"))
    assert gele["empreinte"] == C._empreinte(C.PROTOCOLE) and set(gele["code"]) == {"outil", "simulateur"}


def test_un_code_modifie_apres_le_pre_enregistrement_fait_refuser_la_mesure(tmp_path, monkeypatch):
    _racine_vide(tmp_path, monkeypatch)
    assert C.main(["--preenregistrer"]) == 0
    monkeypatch.setattr(C, "_empreintes_du_code", lambda: {"outil": "autre", "simulateur": "autre"})
    assert C.main(["--mesurer"]) == 2


def test_une_table_des_frais_changee_fait_tout_refuser(tmp_path, monkeypatch):
    _racine_vide(tmp_path, monkeypatch)
    (tmp_path / C.TABLE_DES_FRAIS).write_text(json.dumps({"empreinte_sha256": "autre"}), encoding="utf-8")
    assert C.main(["--preenregistrer"]) == 2
