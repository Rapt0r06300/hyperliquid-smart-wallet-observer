"""Catalogue du labo : chaque famille rangee (tiroir, origine, ou, format, lecteur) ; tiroir EXTERNE sans toucher au reste."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import catalogue_labo as L  # noqa: E402


def _coffre(tmp_path: Path) -> Path:
    c = tmp_path / L.COFFRE
    c.mkdir(parents=True)
    (c / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"famille": "bbo", "shard": "runtime/coffre_certifie/local/shards/bbo/a__bbo_tape.jsonl.gz", "octets": 100,
         "deposes": 10, "coins": ["BTC", "ETH"], "ts_min_ms": 1794144389178, "ts_max_ms": 1794146827421},
        {"famille": "bbo", "shard": "runtime/coffre_certifie/local/shards/bbo/b__bbo_tape.jsonl.gz", "octets": 50,
         "deposes": 5, "coins": ["BTC"], "ts_min_ms": 1794244389178, "ts_max_ms": 1794246827421},
        {"famille": "trades_marche", "shard": "runtime/coffre_certifie/local/shards/trades_marche/x__ironflow_externe.jsonl.gz",
         "octets": 7, "deposes": 1, "coins": ["SOL"]},
    ]}), encoding="utf-8")
    (c / "COFFRE_INDEX.json").write_text(json.dumps({"schema": "x", "tiers": {
        "SAFE_CLOUD": {"catalogue_safe_par_famille": {"activeAssetCtx": {"shards": 3, "octets": 300}}},
        "LOCAL": {"deposes": 16},
        "MARKET_TICKS_STORE": {"shards_verifies": 9, "octets_verifies": 90, "complet": True}}}), encoding="utf-8")
    (c / "EXTERNE_INDEX.json").write_text(json.dumps({"sources": {"cryptohftdata": {
        "emplacement": "E", "format": "F", "lecteur": "Lct", "remarques": ["r"],
        "jeux": {"hyperliquid_futures/trades": {"jours_compactes": 2, "jours_bruts": 1, "octets": 30,
                                                "premier_jour": "2026-11-27", "dernier_jour": "2026-11-29"}}}}}),
        encoding="utf-8")
    return c


def test_chaque_famille_a_son_tiroir_son_origine_et_son_lecteur(tmp_path):
    _coffre(tmp_path)
    cat = L.construire(tmp_path)
    par = {(e["tiroir"], e["famille"], e["origine"]): e for e in cat["familles"]}
    bbo = par[("LOCAL", "bbo", "ALINA")]
    assert (bbo["shards"], bbo["octets"], bbo["lignes"], bbo["coins"]) == (2, 150, 15, 2)
    assert bbo["premier_jour"] <= bbo["dernier_jour"]
    assert ("LOCAL", "trades_marche", "EXTERNE") in par                       # jamais compte avec Alina
    assert ("LOCAL", "trades_marche", "ALINA") not in par
    assert par[("SAFE_CLOUD", "activeAssetCtx", "ALINA")]["lecteur"].endswith("materialize_safe_workspace")
    assert par[("MARKET_TICKS_STORE", "ticks_marche", "ALINA")]["shards"] == 9
    ext = par[("EXTERNE", "cryptohftdata/hyperliquid_futures/trades", "EXTERNE")]
    assert ext["lecteur"] == "Lct" and ext["jours_compactes"] == 2
    assert all(e.get("lecteur") and e.get("ou") for e in cat["familles"])


def test_le_tiroir_externe_est_inscrit_sans_toucher_aux_autres(tmp_path, capsys):
    c = _coffre(tmp_path)
    avant = json.loads((c / "COFFRE_INDEX.json").read_text(encoding="utf-8"))
    assert L.main(["--root", str(tmp_path)]) == 2, "un catalogue sans preuve DERIVES ne doit pas autoriser le labo"
    apres = json.loads((c / "COFFRE_INDEX.json").read_text(encoding="utf-8"))
    for t in ("SAFE_CLOUD", "LOCAL", "MARKET_TICKS_STORE"):
        assert apres["tiers"][t] == avant["tiers"][t]
    assert apres["schema"] == "x"
    assert apres["tiers"]["EXTERNE"]["jamais_safe"] is True
    assert apres["tiers"]["EXTERNE"]["sources"]["cryptohftdata"]["jours_compactes"] == 2
    assert [e["famille"] for e in L.ou_est(tmp_path, "cryptohftdata")] == ["cryptohftdata/hyperliquid_futures/trades"]
    assert json.loads((c / "CATALOGUE_LABO.json").read_text(encoding="utf-8"))["schema"] == L.SCHEMA
    assert "CATALOGUE DU LABO" in capsys.readouterr().out
    assert json.loads((c / "CATALOGUE_LABO.json").read_text(encoding="utf-8"))["admission_labo_derives"] == "BLOQUEE"
    assert not list(c.glob("*.tmp"))


def test_sans_index_externe_rien_n_est_inscrit_et_rien_ne_casse(tmp_path):
    c = _coffre(tmp_path)
    (c / "EXTERNE_INDEX.json").unlink()
    avant = (c / "COFFRE_INDEX.json").read_bytes()
    assert L.inscrire_tiroir_externe(tmp_path) is False and (c / "COFFRE_INDEX.json").read_bytes() == avant
    assert all(e["tiroir"] != "EXTERNE" for e in L.construire(tmp_path)["familles"])


def test_les_familles_locales_ne_lisent_de_l_index_que_la_liste_des_shards(tmp_path):
    """12/12/2026 : LOCAL_INDEX.json pèse 2,7 Go, dont 37 Mo de shards ; la suite (historique du dédoublonnage) n'est
    jamais lue : ici elle est illisible, le décompte ne change pas."""
    c = tmp_path / L.COFFRE
    c.mkdir(parents=True)
    texte = json.dumps({"schema": "v1", "shards": [
        {"famille": "bbo", "shard": "s/bbo/a.jsonl.gz", "octets": 10, "deposes": 3},
        {"famille": "bbo", "shard": "s/bbo/b_externe.jsonl.gz", "octets": 5, "deposes": 1}],
        "historique_dedoublonnage": [{"lot": 1}]}, indent=2).encode()
    coupe = texte.index(b'"historique_dedoublonnage"')
    (c / "LOCAL_INDEX.json").write_bytes(texte[:coupe] + b"\x00" * 32)
    familles = L.familles_locales(tmp_path)
    assert familles[("bbo", False)]["shards"] == 1 and familles[("bbo", False)]["lignes"] == 3
    assert familles[("bbo", True)]["shards"] == 1
    (c / "LOCAL_INDEX.json").unlink()
    assert L.familles_locales(tmp_path) == {}
