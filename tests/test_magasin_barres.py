"""Magasin de barres à la minute : chaque shard lu une fois, rien d'inventé, minutes à cheval additionnées."""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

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
        shards.append({"famille": "trades_marche", "shard": str(chemin.relative_to(tmp_path)).replace("\\", "/"), "sha256": nom * 8})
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
    (tmp_path / M.MAGASIN / "flux" / ("b" * 8 + ".npz")).unlink()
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
    assert b["seconde"].tolist() == [10, 12] and b["bid"].tolist() == [100.0, 101.0]
    bid, ask = M.cotation_a(b["seconde"], b["bid"], b["ask"], np.array([9, 10, 11, 12, 40, 50]), perimee_s=30)
    assert np.isnan(bid[0]) and bid[1:5].tolist() == [100.0, 100.0, 101.0, 101.0]    # jamais une cotation du futur
    assert np.isnan(bid[5]) and ask[3] == 101.1                                      # plus de 30 s : périmée, inconnue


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


def test_les_evenements_se_rangent_une_ligne_par_evenement_sans_zero_invente(tmp_path, monkeypatch):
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
        shards[famille] = [{"shard": f.name, "sha256": famille * 2, "famille": famille}]
    monkeypatch.setattr(MB, "_shards", lambda root, famille, externes=False: shards.get(famille, []))
    for b in MB.EVENEMENTS:
        r = MB.produire_evenements(tmp_path, b)
        assert r["nouveaux"] == 1 and r["rejets"] == 1
        assert MB.produire_evenements(tmp_path, b)["deja_faits"] == 1                 # jamais relu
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
    conversion = convertir_en_zstd(gz, coffre / "a.jsonl.zst")
    converti = {**entree, "shard": "runtime/coffre_certifie/a.jsonl.zst", "sha256": conversion["sha256_fichier_zstd"],
                "compression": {"format": "zstd", "sha256_depuis": entree["sha256"]}}
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [converti]}), encoding="utf-8")
    b = M.produire_flux(tmp_path)
    assert (b["nouveaux"], b["deja_faits"]) == (0, 1), "le shard converti est reconnu, pas relu"
    assert float(M.charger_flux(tmp_path).iloc[0]["achat_usd"]) == 100.0, "jamais compté deux fois"
