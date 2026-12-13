"""Magasin de barres à la minute : chaque shard lu une fois, rien d'inventé, minutes à cheval additionnées."""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import collecter_lab_microstructure as MIC  # noqa: E402
import magasin_barres as M  # noqa: E402

MIN = 60_000


def _t(coin, ts, prix, taille, cote):
    return json.dumps({"coin": coin, "exchange_ts_ms": ts, "price": prix, "size": taille, "aggressor_side": cote})


def test_les_barres_separent_achats_et_ventes_et_comptent_les_lignes_illisibles():
    lignes = [_t("BTC", 10 * MIN + 5, 100.0, 2.0, "BUY"), _t("BTC", 10 * MIN + 9, 101.0, 1.0, "SELL"),
              _t("BTC", 11 * MIN + 1, 102.0, 3.0, "BUY"), _t("ETH", 10 * MIN + 2, 10.0, 5.0, "SELL"),
              _t("ETH", 10 * MIN + 3, 10.0, 5.0, "INCONNU"), "{pas du json", _t("ETH", 10 * MIN + 4, 0.0, 5.0, "BUY")]
    b = M.barres_flux_d_un_shard(lignes)
    assert int(b["rejets"][0]) == 3                                   # côté inconnu, ligne illisible, prix nul
    cle = {(b["coins"][c], int(m)): i for i, (c, m) in enumerate(zip(b["coin"], b["minute"]))}
    i = cle[("BTC", 10)]
    assert (b["achat_usd"][i], b["vente_usd"][i], b["n"][i], b["dernier_prix"][i], b["plus_gros_usd"][i]) == (200.0, 101.0, 2, 101.0, 200.0)
    assert b["achat_usd"][cle[("BTC", 11)]] == 306.0 and b["vente_usd"][cle[("ETH", 10)]] == 50.0


def test_un_shard_deja_traite_n_est_pas_relu_et_une_minute_a_cheval_s_additionne(tmp_path, monkeypatch):
    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    shards = []
    for nom, contenu in (("a", [_t("BTC", 10 * MIN + 5, 100.0, 1.0, "BUY")]), ("b", [_t("BTC", 10 * MIN + 50, 110.0, 1.0, "SELL")])):
        chemin = coffre / f"{nom}.jsonl.gz"
        with gzip.open(chemin, "wt", encoding="utf-8") as h:
            h.write("\n".join(contenu) + "\n")
        shards.append({"famille": "trades_marche", "shard": str(chemin.relative_to(tmp_path)).replace("\\", "/"),
                       "sha256": nom * 64})
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")
    import types
    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(available=8e9)))
    b1 = M.produire_flux(tmp_path)
    assert (b1["shards"], b1["nouveaux"], b1["deja_faits"], b1["barres"]) == (2, 2, 0, 2)
    b2 = M.produire_flux(tmp_path)
    assert (b2["nouveaux"], b2["deja_faits"]) == (0, 2)               # rien n'est relu
    d = M.charger_flux(tmp_path)
    assert len(d) == 1 and d.iloc[0]["coin"] == "BTC"                 # la même minute, vue dans deux shards
    assert (d.iloc[0]["achat_usd"], d.iloc[0]["vente_usd"], d.iloc[0]["n"], d.iloc[0]["dernier_prix"]) == (100.0, 110.0, 2, 110.0)
    assert len(M.charger_flux(tmp_path, pas_minutes=60)) == 1
    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(available=0.5e9)))
    (tmp_path / M.MAGASIN / "flux" / ("b" * 64 + ".npz")).unlink()
    b3 = M.produire_flux(tmp_path)
    assert b3["nouveaux"] == 0 and "memoire" in b3["arret"]           # mémoire basse : il s'arrête, sans rien écrire


def _q(place, coin, ts, bid, ask, bsz=1.0, asz=1.0):
    return json.dumps({"venue": place, "coin": coin, "ts_wall_ms": ts, "bid": bid, "ask": ask, "bid_sz": bsz, "ask_sz": asz})


def test_les_barres_de_carnet_gardent_la_derniere_cotation_par_place_et_separent_binance():
    lignes = [_q("HL", "BTC", 10 * MIN + 1, 99.0, 101.0, 2.0, 2.0), _q("HL", "BTC", 10 * MIN + 30, 100.0, 100.2, 3.0, 1.0),
              _q("BIN", "BTC", 10 * MIN + 31, 100.1, 100.15), _q("HL", "BTC", 11 * MIN + 2, 100.5, 100.6),
              json.dumps({"venue": "BIN_TRADE", "coin": "BTC", "ts_wall_ms": 10 * MIN + 5, "px": 100.0, "sz": 2.0, "side": "BUY"}),
              json.dumps({"venue": "BIN_TRADE", "coin": "BTC", "ts_wall_ms": 10 * MIN + 6, "px": 100.0, "sz": 1.0, "side": "SELL"}),
              _q("HL", "ETH", 10 * MIN + 3, 0.0, 10.0), "{illisible", json.dumps({"venue": "HL", "coin": "X", "bid": 1, "ask": 2})]
    b = M.barres_carnet_d_un_shard(lignes)
    assert int(b["rejets"][0]) == 3                                   # prix nul, ligne illisible, ligne sans instant
    cle = {(b["q_places"][p], b["q_coins"][c], int(m)): i for i, (p, c, m) in enumerate(zip(b["q_place"], b["q_coin"], b["q_minute"]))}
    i = cle[("HL", "BTC", 10)]
    assert (b["q_bid_fin"][i], b["q_ask_fin"][i], b["q_ts_fin"][i], b["q_n"][i]) == (100.0, 100.2, 10 * MIN + 30, 2)
    np.testing.assert_allclose(b["q_ecart_bps"][i], (200.0 + 0.2 / 100.1 * 1e4) / 2)        # moyenne des deux écarts
    np.testing.assert_allclose(b["q_desequilibre"][i], (0.0 + 0.5) / 2)
    assert ("BIN", "BTC", 10) in cle and ("HL", "BTC", 11) in cle
    assert (b["t_achat_usd"][0], b["t_vente_usd"][0], b["t_n"][0]) == (200.0, 100.0, 2)     # transactions Binance à part


def test_les_etats_gardent_le_dernier_releve_de_chaque_minute_et_tolerent_un_champ_absent():
    lignes = [json.dumps({"ts_ms": 5 * MIN + 1, "coin": "BTC", "oi": 10.0, "premium_bps": 1.0}),
              json.dumps({"ts_ms": 5 * MIN + 40, "coin": "BTC", "oi": 12.0, "premium_bps": None}),
              json.dumps({"ts_ms": 6 * MIN + 2, "coin": "BTC", "oi": 13.0, "premium_bps": -2.0}),
              json.dumps({"ts_ms": 5 * MIN + 9, "coin": "ETH", "oi": 7.0}), "{illisible", json.dumps({"coin": "SOL", "oi": 1.0})]
    b = M.etats_d_un_shard(lignes, ("oi", "premium_bps"))
    assert int(b["rejets"][0]) == 2
    cle = {(b["coins"][c], int(m)): i for i, (c, m) in enumerate(zip(b["coin"], b["minute"]))}
    i = cle[("BTC", 5)]
    assert (b["oi"][i], b["ts"][i]) == (12.0, 5 * MIN + 40)           # le DERNIER relevé de la minute
    assert b["premium_bps"][i] == 1.0                                 # champ absent du dernier relevé : sa dernière valeur lisible, jamais un zéro
    assert b["premium_bps"][cle[("BTC", 6)]] == -2.0 and np.isnan(b["premium_bps"][cle[("ETH", 5)]])


def test_le_magasin_ne_melange_jamais_une_source_externe_avec_nos_enregistrements(tmp_path):
    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    shards = [{"famille": "trades_marche", "shard": "a/20261108__copy_vault_trades_lane.jsonl.gz", "sha256": "aa"},
              {"famille": "trades_marche", "shard": "a/20261101__externe_ironflow_trades_1.jsonl.gz", "sha256": "bb"},
              {"famille": "asset_ctx", "shard": "a/20261101__EXTERNE_ironflow_asset_ctx_1.jsonl.gz", "sha256": "cc"}]
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")
    assert [s["sha256"] for s in M._shards(tmp_path, "trades_marche")] == ["aa"]                    # défaut : les nôtres seulement
    assert [s["sha256"] for s in M._shards(tmp_path, "trades_marche", externes=True)] == ["bb"]     # externes : à part, sur demande
    assert M._shards(tmp_path, "asset_ctx") == []
    flux = tmp_path / M.MAGASIN / "flux"
    flux.mkdir(parents=True)
    for nom in ("aa", "bb"):
        np.savez_compressed(flux / f"{nom}.npz", x=np.array([1]))
    assert M.ranger_les_externes(tmp_path) == {"flux": 1}
    assert sorted(f.name for f in flux.glob("*.npz")) == ["aa.npz"]
    assert (tmp_path / M.MAGASIN / "flux_externe" / "bb.npz").is_file()                             # déplacé, jamais effacé
    assert M.ranger_les_externes(tmp_path) == {}                                                    # rejouable sans effet


def test_les_cotations_a_la_seconde_gardent_la_derniere_et_ne_servent_jamais_une_cotation_perimee():
    lignes = [json.dumps({"coin": "ETH", "ts_wall_ms": 10_100, "bid": 99.0, "ask": 99.5}),
              json.dumps({"coin": "ETH", "ts_wall_ms": 10_900, "bid": 100.0, "ask": 100.2}),
              json.dumps({"coin": "ETH", "ts_wall_ms": 12_050, "bid": 101.0, "ask": 101.1}),
              json.dumps({"coin": "ETH", "ts_wall_ms": 13_000, "bid": 102.0, "ask": 101.0}), "{illisible"]
    b = M.secondes_d_un_shard(lignes)
    assert int(b["rejets"][0]) == 2                                   # vendeur sous acheteur, ligne illisible
    assert b["seconde"].tolist() == [11, 13] and b["bid"].tolist() == [100.0, 101.0]
    bid, ask = M.cotation_a(b["seconde"], b["bid"], b["ask"], np.array([9, 10, 11, 12, 40, 50]), perimee_s=30)
    assert np.isnan(bid[0]) and np.isnan(bid[1]) and bid[2:5].tolist() == [100.0, 100.0, 101.0]
    assert np.isnan(bid[5]) and ask[4] == 101.1                                      # réception et péremption respectées


def test_micro_bbo_preserve_la_reception_et_n_est_pas_visible_avant_sa_reception():
    lignes = [
        json.dumps({"coin": "ETH", "ts_wall_ms": 1_010, "bid": 99.0, "ask": 100.0, "bid_sz": 2.0, "ask_sz": 3.0}),
        json.dumps({"coin": "ETH", "ts_wall_ms": 1_999, "bid": 100.0, "ask": 100.2, "bid_sz": 4.0, "ask_sz": 5.0}),
    ]
    barres = M.secondes_d_un_shard(lignes)

    assert barres["ts_ms"].tolist() == [1_999]
    assert barres["seconde"].tolist() == [2], "la barre n'est disponible qu'à la seconde entière suivante"
    assert barres["bid_sz"].tolist() == [4.0] and barres["ask_sz"].tolist() == [5.0]
    bid, ask = M.cotation_a_ms(barres["ts_ms"], barres["bid"], barres["ask"], np.array([1_100, 2_000]))
    assert np.isnan(bid[0]) and bid[1] == 100.0 and ask[1] == 100.2


def test_micro_bbo_sans_tailles_ne_fabrique_pas_une_profondeur_nulle():
    barres = M.secondes_d_un_shard([json.dumps({"coin": "ETH", "ts_wall_ms": 1_000, "bid": 99.0, "ask": 100.0})])

    assert np.isnan(barres["bid_sz"][0]) and np.isnan(barres["ask_sz"][0])


def test_fusion_de_secondes_choisit_la_reception_la_plus_recente_independamment_du_nom(tmp_path):
    dossier = tmp_path / M.MAGASIN / "seconde_micro_bbo"
    dossier.mkdir(parents=True)
    np.savez_compressed(dossier / "a.npz", coins=np.array(["BTC"]), coin=np.array([0]), seconde=np.array([2]),
                        ts_ms=np.array([1_999]), bid=np.array([102.0]), ask=np.array([103.0]),
                        bid_sz=np.array([3.0]), ask_sz=np.array([4.0]))
    np.savez_compressed(dossier / "z.npz", coins=np.array(["BTC"]), coin=np.array([0]), seconde=np.array([2]),
                        ts_ms=np.array([1_010]), bid=np.array([99.0]), ask=np.array([100.0]),
                        bid_sz=np.array([1.0]), ask_sz=np.array([2.0]))

    actual = M.charger_secondes(tmp_path)["BTC"]

    assert actual[1].tolist() == [102.0], "l'ordre lexicographique des archives ne détermine pas la dernière cotation"


def test_fusion_de_secondes_refuse_un_conflit_sans_ordre_temporel(tmp_path):
    dossier = tmp_path / M.MAGASIN / "seconde_micro_bbo"
    dossier.mkdir(parents=True)
    for nom, bid in (("a.npz", 102.0), ("z.npz", 99.0)):
        np.savez_compressed(dossier / nom, coins=np.array(["BTC"]), coin=np.array([0]), seconde=np.array([2]),
                            bid=np.array([bid]), ask=np.array([bid + 1]))

    with pytest.raises(ValueError, match="ORDRE_BBO_INCONNU"):
        M.charger_secondes(tmp_path)


def test_sequence_locale_est_independante_par_flux_et_ne_promet_pas_une_continuite_source(tmp_path):
    seqs: dict = {}
    MIC.ecrire_micro(tmp_path, "bbo", [{"coin": "BTC", "ts_ex": 100, "bid": 1, "ask": 2}], seqs=seqs)
    MIC.ecrire_micro(tmp_path, "trades", [{"coin": "BTC", "ts_ex": 110, "px": 1.5}], seqs=seqs)
    MIC.ecrire_micro(tmp_path, "bbo", [{"coin": "BTC", "ts_ex": 120, "bid": 1, "ask": 2}], seqs=seqs)
    dossier = tmp_path / "runtime" / "research_lab" / "data"
    bbo = [json.loads(l) for l in (dossier / "micro_bbo.jsonl").read_text(encoding="utf-8").splitlines()]
    trades = [json.loads(l) for l in (dossier / "micro_trades.jsonl").read_text(encoding="utf-8").splitlines()]

    assert [l["seq"] for l in bbo] == [1, 2] and all(l["seq_scope"] == "bbo" for l in bbo)
    assert trades[0]["seq"] == 1 and trades[0]["seq_scope"] == "trades"
    assert all(l["source_seq"] is None and l["sequence_guarantee"] == "LOCAL_WRITE_ORDER_ONLY" for l in bbo + trades)


def test_une_famille_nouvelle_ou_non_lue_ne_reste_jamais_ignoree_en_silence(tmp_path):
    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    shards = [{"famille": "bbo", "shard": "a/1__bbo_tape.jsonl.gz", "sha256": "a", "octets": 3_000_000_000, "jours": ["2026-11-08", "2026-11-09"]},
              {"famille": "micro_l2", "shard": "a/2__micro_l2book.jsonl.gz", "sha256": "b", "octets": 1_000_000_000, "jours": ["2026-11-10"]},
              {"famille": "famille_inventee", "shard": "a/3__x.jsonl.gz", "sha256": "c", "octets": 500_000_000, "jours": ["2026-11-11"]},
              {"famille": "bbo", "shard": "a/4__externe_ironflow_bbo.jsonl.gz", "sha256": "d", "octets": 1_000_000_000, "jours": ["2026-05-01"]}]
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")
    c = M.couverture_du_coffre(tmp_path)
    assert c["non_lues"] == ["micro_l2", "famille_inventee"] and c["go_non_lus"] == 1.5 and c["go_total"] == 5.5
    assert c["familles"]["famille_inventee"]["lu_par"].startswith("INCONNUE")
    b = c["familles"]["bbo"]
    assert (b["shards"], b["shards_externes"], b["nos_jours"], b["du"]) == (2, 1, 2, "2026-11-08")    # les jours externes ne comptent pas comme les nôtres


def test_le_chargeur_de_carnets_fusionne_deux_shards_et_garde_la_cotation_la_plus_recente(tmp_path):
    dossier = tmp_path / M.MAGASIN / "carnet_bbo"
    dossier.mkdir(parents=True)
    a = M.barres_carnet_d_un_shard([_q("HL", "BTC", 10 * MIN + 5, 100.0, 100.1), _q("BIN", "ETH", 10 * MIN + 6, 50.0, 50.05)])
    b = M.barres_carnet_d_un_shard([_q("HL", "BTC", 10 * MIN + 40, 101.0, 101.2), _q("HL", "BTC", 10 * MIN + 50, 102.0, 102.1),
                                    _q("HL", "AAVE", 11 * MIN + 1, 9.0, 9.01)])
    np.savez_compressed(dossier / "a.npz", **a)
    np.savez_compressed(dossier / "b.npz", **b)
    d = M.charger_carnet(tmp_path)
    assert sorted(zip(d["place"], d["coin"], d["minute"])) == [("BIN", "ETH", 10), ("HL", "AAVE", 11), ("HL", "BTC", 10)]
    btc = d[(d["place"] == "HL") & (d["coin"] == "BTC")].iloc[0]
    assert (btc["bid_fin"], btc["ask_fin"], btc["n"]) == (102.0, 102.1, 3)       # cotation la plus récente des deux shards, 3 mises à jour
    ecarts = [(0.1 / 100.05), (0.2 / 101.1), (0.1 / 102.05)]
    np.testing.assert_allclose(btc["ecart_bps"], np.mean(ecarts) * 1e4)          # moyenne pondérée par le nombre de mises à jour
    assert M.charger_carnet(tmp_path, places=("BIN",))["coin"].tolist() == ["ETH"]


def test_les_evenements_se_rangent_une_ligne_par_evenement_sans_zero_invente(tmp_path_factory, monkeypatch):
    # 10/12/2026 : dossier COURT. Sous pytest parallèle (popen-gwN) + ce nom de test, le reçu du dérivé dépassait
    # 260 caractères (chemins longs désactivés sous Windows) -> FileNotFoundError. Le vrai coffre fait ~194 caractères.
    tmp_path = tmp_path_factory.mktemp("mb")
    import gzip
    import json

    import magasin_barres as MB

    lignes = {"book_l2": [{"coin": "BTC", "vault": "0xa", "exchange_ts_ms": 5, "signal_ts_ms": 1, "signal_action": "ADD", "direction": 1,
                           "bid": 100.0, "ask": 101.0, "bids5": [[100.0, 2.0], [99.0, 1.0]], "asks5": [[101.0, 1.0]], "capacity_usd": 50.0}],
              "leader_orders": [{"vault": "0xa", "ts_ms": 7, "n_orders": 3, "notionnel_par_coin": {"ETH": {"B": 10.0}, "SOL": {"A": 4.0}}}],
              "snapshot": [{"vault": "0xb", "ts_ms": 9, "nav_usd": 1000.0, "levier": 2.0, "positions": [{"coin": "BTC", "szi": -0.1, "entryPx": 60000.0}]}],
              "vault_ledger": [{"vault": "0xc", "ts_ms": 11, "type": "vaultWithdraw", "delta_usd": 5.0, "est_retrait": True, "montant_connu": False,
                                "hash": "0x1"}]}
    shards = {}
    for famille, rows in lignes.items():
        f = tmp_path / f"{famille}.jsonl.gz"
        with gzip.open(f, "wt", encoding="utf-8") as h:
            for r in rows:
                h.write(json.dumps(r) + "\n")
            h.write("pas du json\n")
        shards[famille] = [{"shard": f.name, "sha256": hashlib.sha256(famille.encode()).hexdigest(), "famille": famille}]
    monkeypatch.setattr(MB, "_shards", lambda root, famille, externes=False: shards.get(famille, []))
    for b in MB.EVENEMENTS:
        r = MB.produire_evenements(tmp_path, b)
        assert r["nouveaux"] == 1 and r["rejets"] == 1
        famille_source = MB.EVENEMENTS[b][0]
        parquet = tmp_path / MB.MAGASIN / f"evenements_{b}" / (hashlib.sha256(famille_source.encode()).hexdigest() + ".parquet")
        assert MB._chemin_recu(parquet).is_file()
        assert MB.produire_evenements(tmp_path, b)["deja_faits"] == 1                 # jamais relu
    carnet = tmp_path / MB.MAGASIN / "evenements_carnet_signal" / (
        hashlib.sha256(MB.EVENEMENTS["carnet_signal"][0].encode()).hexdigest() + ".parquet")
    carnet.write_bytes(b"")
    reprise = MB.produire_evenements(tmp_path, "carnet_signal")
    assert reprise["recus_invalides"] == 1 and reprise["reconstruits"] == 1
    assert reprise["nouveaux"] == 1 and MB.produire_evenements(tmp_path, "carnet_signal")["deja_faits"] == 1
    c = MB.charger_evenements(tmp_path, "carnet_signal")
    assert c.loc[0, "prof_achat_usd"] == 299.0 and c.loc[0, "prof_vente_usd"] == 101.0
    o = MB.charger_evenements(tmp_path, "ordres_leaders").set_index("coin")
    assert o.loc["ETH", "achat_usd"] == 10.0 and o.loc["ETH", "vente_usd"] != o.loc["ETH", "vente_usd"]   # absent -> vide, pas 0
    assert MB.charger_evenements(tmp_path, "positions_vaults").loc[0, "levier_vault"] == 2.0
    m = MB.charger_evenements(tmp_path, "mouvements_vaults")
    assert m.loc[0, "retrait"] and m.loc[0, "delta_usd"] != m.loc[0, "delta_usd"]                    # montant inconnu -> vide


def test_un_shard_converti_en_zstd_garde_sa_cle_et_n_est_jamais_compte_deux_fois(tmp_path, monkeypatch):
    """4/12/2026 : la conversion zstd change l'empreinte du FICHIER dans l'index (``sha256``) et garde l'ancienne dans
    ``compression.sha256_depuis``. Le magasin range ses barres par empreinte : sans clé d'origine, il relisait le shard
    converti comme neuf et ADDITIONNAIT deux fois son flux d'ordres (une minute vue dans deux fichiers s'additionne)."""
    import types

    from hl_observer.datasets.flux_compresse import convertir_en_zstd

    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    gz = coffre / "a.jsonl.gz"
    with gzip.open(gz, "wt", encoding="utf-8") as h:
        h.write(_t("BTC", 10 * MIN + 5, 100.0, 1.0, "BUY") + "\n")
    entree = {"famille": "trades_marche", "shard": "runtime/coffre_certifie/a.jsonl.gz", "sha256": "a" * 64}
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [entree]}), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(available=8e9)))
    assert M.produire_flux(tmp_path)["nouveaux"] == 1
    sortie = tmp_path / M.MAGASIN / "flux" / ("a" * 64 + ".npz")
    assert M._chemin_recu(sortie).is_file()
    conversion = convertir_en_zstd(gz, coffre / "a.jsonl.zst")
    converti = {**entree, "shard": "runtime/coffre_certifie/a.jsonl.zst", "sha256": conversion["sha256_fichier_zstd"],
                "compression": {"format": "zstd", "sha256_depuis": entree["sha256"]}}
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [converti]}), encoding="utf-8")
    monkeypatch.setattr(M, "ouvrir_lecture", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("source relue malgré un reçu valide")))
    b = M.produire_flux(tmp_path)
    assert (b["nouveaux"], b["deja_faits"]) == (0, 1), "le shard converti est reconnu, pas relu"
    assert float(M.charger_flux(tmp_path).iloc[0]["achat_usd"]) == 100.0, "jamais compté deux fois"


@pytest.mark.parametrize("defaut", ["recu_absent", "recu_obsolete", "recu_controle_altere", "sortie_corrompue"])
def test_une_sortie_presente_sans_preuve_valide_est_reconstruite(tmp_path, monkeypatch, defaut):
    import types

    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    source = coffre / "source.jsonl.gz"
    with gzip.open(source, "wt", encoding="utf-8") as flux:
        flux.write(_t("BTC", 10 * MIN + 5, 100.0, 2.0, "BUY") + "\n")
    entree = {"famille": "trades_marche", "shard": "runtime/coffre_certifie/source.jsonl.gz",
              "sha256": hashlib.sha256(b"logical-source").hexdigest()}
    index = coffre / "LOCAL_INDEX.json"
    index.write_text(json.dumps({"shards": [entree]}), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(available=8e9)))

    assert M.produire_flux(tmp_path)["nouveaux"] == 1
    cible = tmp_path / M.MAGASIN / "flux" / (entree["sha256"] + ".npz")
    recu = M._chemin_recu(cible)
    source_octets = source.read_bytes()
    if defaut == "recu_absent":
        recu.unlink()
    elif defaut == "recu_obsolete":
        donnees = json.loads(recu.read_text(encoding="utf-8"))
        donnees["producteur"]["version"] -= 1
        recu.write_text(json.dumps(donnees), encoding="utf-8")
    elif defaut == "recu_controle_altere":
        donnees = json.loads(recu.read_text(encoding="utf-8"))
        donnees["controles"]["rejets"] += 1
        recu.write_text(json.dumps(donnees), encoding="utf-8")
    else:
        cible.write_bytes(b"")

    bilan = M.produire_flux(tmp_path)
    assert bilan["recus_invalides"] == 1
    assert bilan["reconstruits"] == 1 and bilan["nouveaux"] == 1
    assert bilan["deja_faits"] == 0
    assert source.read_bytes() == source_octets, "la source certifiée reste inchangée"
    assert M._recu_derivatif_valide(tmp_path, cible, entree, "flux:trades_marche",
                                    M._empreinte_producteur("flux:trades_marche")) == (True, "valide")
    assert float(M.charger_flux(tmp_path).iloc[0]["achat_usd"]) == 200.0


def test_plafond_de_production_signale_un_reste_non_admis(tmp_path, monkeypatch):
    import types

    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    shards = []
    for lettre, prix in (("a", 100.0), ("b", 101.0)):
        nom = f"{lettre}.jsonl.gz"
        with gzip.open(coffre / nom, "wt", encoding="utf-8") as flux:
            flux.write(_t("BTC", 60_001, prix, 1.0, "BUY") + "\n")
        shards.append({"famille": "trades_marche", "shard": f"runtime/coffre_certifie/{nom}",
                       "sha256": lettre * 64})
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(available=8e9)))

    bilan = M.produire_flux(tmp_path, maximum=1)
    assert bilan["nouveaux"] == 1 and bilan["deja_faits"] == 0
    assert bilan["arret"].startswith("limite de dérivés atteinte")
    assert bilan["deja_faits"] + bilan["nouveaux"] < len(shards)


@pytest.mark.parametrize("producteur,famille,ligne", [
    ("carnet", "bbo", _q("HL", "BTC", MIN + 1, 99.0, 100.0)),
    ("seconde", "micro_bbo", json.dumps({"coin": "BTC", "ts_wall_ms": 1_001, "bid": 99.0, "ask": 100.0,
                                            "bid_sz": 2.0, "ask_sz": 3.0})),
    ("etat", "asset_ctx", json.dumps({"coin": "BTC", "ts_ms": MIN + 1, "oi": 10.0, "funding": 0.001})),
])
def test_chaque_producteur_du_certificateur_emet_un_recu_et_reutilise_une_sortie_verifiee(
        tmp_path, monkeypatch, producteur, famille, ligne):
    import types

    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    source = coffre / "source.jsonl.gz"
    with gzip.open(source, "wt", encoding="utf-8") as flux:
        flux.write(ligne + "\n")
    sha_source = hashlib.sha256(source.read_bytes()).hexdigest()
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [{
        "famille": famille, "shard": "runtime/coffre_certifie/source.jsonl.gz", "sha256": sha_source,
    }]}), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(available=8e9)))

    if producteur == "carnet":
        def run():
            return M.produire_carnet(tmp_path, famille=famille)

        dossier = tmp_path / M.MAGASIN / f"carnet_{famille}"
        identite_producteur = f"carnet:{famille}"
    elif producteur == "seconde":
        def run():
            return M.produire_secondes(tmp_path, famille=famille)

        dossier = tmp_path / M.MAGASIN / f"seconde_{famille}"
        identite_producteur = f"seconde:{famille}"
    else:
        def run():
            return M.produire_etats(tmp_path, famille)

        dossier = tmp_path / M.MAGASIN / f"etat_{famille}"
        identite_producteur = f"etat:{famille}:local"

    assert run()["nouveaux"] == 1
    cible = dossier / f"{sha_source}.npz"
    assert M._chemin_recu(cible).is_file()
    monkeypatch.setattr(M, "ouvrir_lecture", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("source relue")))
    bilan = run()
    assert bilan["deja_faits"] == 1 and bilan["nouveaux"] == 0
    assert M._recu_derivatif_valide(tmp_path, cible, M._shards(tmp_path, famille)[0], identite_producteur,
                                    M._empreinte_producteur(identite_producteur)) == (True, "valide")


# 12/12/2026 — LOCAL_INDEX.json pèse 2,7 Go, dont 37 Mo de « shards » : le reste est l'historique du dédoublonnage.
# Chacun des 9 producteurs de l'étape 3ter le relisait en entier (plusieurs Go de mémoire à chaque fois) pour n'en
# garder que la liste des shards. Seule cette liste est lue désormais ; le résultat ne change pas.
def _index_local(tmp_path, contenu, *, indent=2):
    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True, exist_ok=True)
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps(contenu, indent=indent), encoding="utf-8")
    return coffre / "LOCAL_INDEX.json"


_SHARDS_TEST = [{"famille": "bbo", "shard": "s/bbo/20261203T0_a__bbo_tape.jsonl.gz", "sha256": "b1", "fichiers": ["x", "y"],
                 "meta": {"coins": ["BTC", "ETH"], "texte": "ligne 1\n  ]\n  \"shards\": ["}},
                {"famille": "trades_marche", "shard": "s/t/20261108__copy_vault_trades_lane.jsonl.gz", "sha256": "t1"},
                {"famille": "bbo", "shard": "s/bbo/20261101T0_b__bbo_tape.jsonl.gz", "sha256": "b2"}]


@pytest.mark.parametrize("ordre", ["shards_d_abord", "historique_d_abord"])
def test_la_liste_des_shards_est_la_meme_sans_lire_tout_l_index(tmp_path, ordre):
    historique = {"historique_dedoublonnage": [{"lot": i, "doublons": [f"h{i}-{k}" for k in range(5)]} for i in range(300)]}
    debut = {"schema": "hypersmart.coffre_certifie.local_index.v1", "tier": "LOCAL", "lots": [{"batch_id": "b", "total": {}}]}
    milieu = {"shards": _SHARDS_TEST, "shards_remplaces": [{"shard": "vieux"}]}
    contenu = {**debut, **milieu, **historique} if ordre == "shards_d_abord" else {**debut, **historique, **milieu}
    _index_local(tmp_path, contenu)
    assert [s["sha256"] for s in M._shards(tmp_path, "bbo")] == ["b2", "b1"]
    assert M._shards(tmp_path, "bbo") == sorted((s for s in _SHARDS_TEST if s["famille"] == "bbo"), key=lambda s: s["shard"])


def test_la_liste_des_shards_ne_lit_rien_au_dela_d_elle_meme(tmp_path):
    chemin = _index_local(tmp_path, {"schema": "v1", "shards": _SHARDS_TEST, "historique_dedoublonnage": [{"lot": 1}]})
    texte = chemin.read_bytes()
    coupe = texte.index(b'"historique_dedoublonnage"')
    chemin.write_bytes(texte[:coupe] + b"\x00" * 64)              # la suite illisible : jamais lue
    assert [s["sha256"] for s in M._shards(tmp_path, "trades_marche")] == ["t1"]


@pytest.mark.parametrize("contenu", [{"shards": _SHARDS_TEST}, {"shards": []}, {"autre": 1}])
def test_un_index_sans_mise_en_page_ou_sans_shards_se_lit_comme_avant(tmp_path, contenu):
    _index_local(tmp_path, contenu, indent=None)
    attendu = sorted((s for s in contenu.get("shards", []) if s["famille"] == "bbo"), key=lambda s: s["shard"])
    assert M._shards(tmp_path, "bbo") == attendu
    _index_local(tmp_path, contenu, indent=2)
    assert M._shards(tmp_path, "bbo") == attendu
