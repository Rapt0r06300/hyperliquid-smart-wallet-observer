"""Couverture du labo jour par jour (13/12/2026, Florent : « couvrir absolument 100 % des données nécessaires au labo
en les téléchargeant »). Ce que le coffre et les téléchargements validés couvrent, les trous, et le secours de chaque
besoin. LECTURE SEULE : aucune donnée n'est lue, seulement les index et les manifestes."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import couverture_labo as CL  # noqa: E402


def _ecrire(p: Path, donnees) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(donnees), encoding="utf-8")


def _racine(tmp_path: Path) -> Path:
    coffre = tmp_path / "runtime" / "coffre_certifie"
    _ecrire(coffre / "LOCAL_INDEX.json", {"shards": [
        {"famille": "fills_forward", "shard": "fills_forward/a.jsonl.gz", "jours": ["2026-12-10", "2026-12-11"]},
        {"famille": "fills_forward", "shard": "fills_forward/b.jsonl.gz", "jours": ["2026-12-12"]},
        # un shard EXTERNE n'est jamais compté comme une donnée d'Alina
        {"famille": "fills_forward", "shard": "fills_forward/externe_x.jsonl.gz", "jours": ["2026-12-01"]},
    ]})
    tele = tmp_path / "runtime" / "history" / "telechargements"
    _ecrire(tele / "hydromancer_fills" / "MANIFESTE.json", {"fichiers": {
        "comptes_du_labo/hyperliquid/2026-12-05.parquet": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-05"},
        "comptes_du_labo/xyz/2026-12-06.parquet": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-06"},
        "comptes_du_labo/hyperliquid/2026-12-07.parquet": {"statut": "EXTERNAL_REJECTED", "jour": "2026-12-07"},
        "resume_comptes/hyperliquid/2026-12-08.parquet": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-08"},
    }})
    _ecrire(tele / "probioticfarmer_fills" / "MANIFESTE.json", {"fichiers": {
        "comptes_du_labo/tous/2026-12-04.parquet": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-04"},
    }})
    _ecrire(tmp_path / "config" / "sources_donnees.json", {"familles": {"fills_comptes": {
        "principale": {"id": "api_hyperliquid_fills", "statut": "BRANCHE"},
        "secours": [{"id": "hypurrscan_api", "statut": "CANDIDAT"}], "perte_connue": "rien"}}})
    return tmp_path


def test_jours_couverts_par_source_trous_en_plages_et_secours_du_registre(tmp_path):
    root = _racine(tmp_path)
    r = CL.mesurer(root, debut="2026-12-03", aujourdhui="2026-12-13")
    b = r["besoins"]["fills_comptes"]
    assert b["jours_cibles"] == 10                                    # du 03 au 12 : aujourd'hui n'est pas fini
    # Alina 10, 11, 12 ; Hydromancer 05, 06 (le rejeté et le résumé ne comptent pas) ; ProbioticFarmer 04
    assert b["jours_couverts"] == 6
    assert b["trous"] == [["2026-12-03", "2026-12-03"], ["2026-12-07", "2026-12-09"]]
    assert b["pourcentage"] == 60.0
    s = b["sources"]
    assert s["alina:fills_forward"]["jours"] == 3 and s["alina:fills_forward"]["dernier"] == "2026-12-12"
    assert s["alina_externe:fills_forward"]["jours"] == 1          # visible, rangé à part
    assert s["telechargement:hydromancer_fills"]["jours"] == 2
    assert s["telechargement:hydromancer_fills"]["ou"] == "TRANSIT"  # validé, pas encore admis au coffre
    assert [x["id"] for x in b["secours"]] == ["api_hyperliquid_fills", "hypurrscan_api"]
    assert b["perte_connue"] == "rien"


def test_une_source_admise_au_tiroir_externe_est_dite_au_coffre(tmp_path):
    root = _racine(tmp_path)
    _ecrire(root / "runtime" / "coffre_certifie" / "EXTERNE_INDEX.json", {"sources": {"hydromancer_fills": {"jeux": {}}}})
    s = CL.mesurer(root, debut="2026-12-03", aujourdhui="2026-12-13")["besoins"]["fills_comptes"]["sources"]
    assert s["telechargement:hydromancer_fills"]["ou"] == "COFFRE"


def test_les_jours_cryptohftdata_sont_lus_dans_le_tiroir_externe_et_le_brut(tmp_path):
    root = _racine(tmp_path)
    d = root / "runtime" / "coffre_certifie" / "externe" / "cryptohftdata" / "hyperliquid_futures" / "trades"
    d.mkdir(parents=True)
    for n in ("2026-12-10.parquet", "2026-12-10.manifeste.json.gz", "2026-12-11.parquet"):
        (d / n).write_bytes(b"x")
    brut = root / CL.BRUT_CRYPTOHFTDATA / "hyperliquid_futures" / "trades"
    brut.mkdir(parents=True)
    (brut / "2026-12-12.zip").write_bytes(b"x")
    b = CL.mesurer(root, debut="2026-12-10", aujourdhui="2026-12-13")["besoins"]["trades_marche"]
    assert b["sources"]["cryptohftdata:hyperliquid_futures/trades"]["jours"] == 3
    assert b["trous"] == [] and b["pourcentage"] == 100.0


def test_les_fills_sqd_et_leurs_complements_comptent_pour_les_fills_du_labo(tmp_path):
    root = _racine(tmp_path)
    _ecrire(root / "runtime" / "history" / "telechargements" / "sqd_fills" / "MANIFESTE.json", {"fichiers": {
        "comptes_du_labo/2026-12-03.parquet": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-03"},
        "comptes_du_labo/2026-12-07+abcdef123456.parquet": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-07"},
    }})
    b = CL.mesurer(root, debut="2026-12-03", aujourdhui="2026-12-13")["besoins"]["fills_comptes"]
    assert b["sources"]["telechargement:sqd_fills"]["jours"] == 2
    assert b["trous"] == [["2026-12-08", "2026-12-09"]]


def test_un_fichier_mensuel_couvre_son_mois_sans_depasser_la_fin_de_la_copie_figee(tmp_path):
    root = _racine(tmp_path)
    _ecrire(root / "runtime" / "history" / "hydromancer" / "MANIFESTE.json", {"fichiers": {
        "liquidations/liquidations_2026-10.parquet": {"statut": "EXTERNAL_VALIDATED"},
        "liquidations/liquidations_2026-11.parquet": {"statut": "EXTERNAL_VALIDATED"},   # copie figée au 17/11/2026
    }})
    b = CL.mesurer(root, debut="2026-10-01", aujourdhui="2026-12-01")["besoins"]["liquidations"]
    s = b["sources"]["telechargement:hydromancer/liquidations"]
    assert s["jours"] == 31 + 17 and s["premier"] == "2026-10-01" and s["dernier"] == "2026-11-17"
    assert b["trous"] == [["2026-11-18", "2026-11-30"]]


def test_main_ecrit_le_rapport_en_transit_et_rend_zero(tmp_path, capsys):
    root = _racine(tmp_path)
    assert CL.main(["--racine", str(root), "--debut", "2026-12-03", "--aujourdhui", "2026-12-13"]) == 0
    rapport = json.loads((root / CL.RAPPORT).read_text(encoding="utf-8"))
    assert rapport["besoins"]["fills_comptes"]["jours_couverts"] == 6
    sortie = capsys.readouterr().out
    assert "fills_comptes" in sortie and "60,0 %" in sortie and "03/12/2026" in sortie


def test_les_jours_cryptohftdata_sans_cle_comptent_pour_carnets_trades_et_contexte(tmp_path):
    root = _racine(tmp_path)
    _ecrire(root / "runtime/history/telechargements/cryptohftdata_sans_cle/MANIFESTE.json", {"fichiers": {
        "hyperliquid_futures/orderbook/2026-12-09.zip": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-09"},
        "hyperliquid_futures/trades/2026-12-10.zip": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-10"},
        "hyperliquid_futures/mark_price/2026-12-11.zip": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-11"},
        "hyperliquid_futures/orderbook/2026-12-12.rejete.x.zip": {"statut": "EXTERNAL_REJECTED", "jour": "2026-12-12"},
    }})
    r = CL.mesurer(root, debut="2026-12-09", aujourdhui="2026-12-13")
    b = r["besoins"]
    assert b["carnets_l2"]["sources"]["telechargement:cryptohftdata_sans_cle/orderbook"]["jours"] == 1
    assert b["trades_marche"]["sources"]["telechargement:cryptohftdata_sans_cle/trades"]["jours"] == 1
    assert b["contexte_actif"]["sources"]["telechargement:cryptohftdata_sans_cle/mark_price"]["jours"] == 1


def test_les_positions_reconstruites_comptent_pour_les_positions(tmp_path):
    root = _racine(tmp_path)
    _ecrire(root / "runtime/history/telechargements/positions_depuis_fills/MANIFESTE.json", {"fichiers": {
        "jours/2026-12-09.parquet": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-09"}}})
    r = CL.mesurer(root, debut="2026-12-09", aujourdhui="2026-12-13")
    assert r["besoins"]["positions"]["sources"]["telechargement:positions_depuis_fills"]["jours"] == 1


def test_les_contextes_d_actif_probioticfarmer_comptent_pour_le_contexte(tmp_path):
    # 13/12 : asset_ctxs de ProbioticFarmer (MIT, un CSV lz4 par jour, 20/05/2023 -> 13/10/2026) comble le contexte
    # d'actif du 28/07 au 28/09/2025 (avant CryptoHFTData)
    root = _racine(tmp_path)
    _ecrire(root / "runtime/history/telechargements/probioticfarmer/MANIFESTE.json", {"fichiers": {
        "asset_ctxs/20250728.csv.lz4": {"statut": "EXTERNAL_VALIDATED", "jour": "2025-07-28"}}})
    r = CL.mesurer(root, debut="2025-07-28", aujourdhui="2025-07-30")
    assert r["besoins"]["contexte_actif"]["sources"]["telechargement:probioticfarmer/asset_ctxs"]["jours"] == 1


def test_carnets_gionuibk_comptent_seulement_les_jours_complets(tmp_path):
    # 13/12 : un fichier source gionuibk mélange plusieurs jours ; un jour ne compte que quand TOUS ses objets indexés
    # sont extraits et relus (JOURS.json écrit par gionuibk_carnets)
    root = _racine(tmp_path)
    _ecrire(root / "runtime/history/telechargements/gionuibk_carnets/JOURS.json", {"jours": {
        "2025-07-28": {"attendus": 4800, "extraits": 4800, "complet": True},
        "2025-07-29": {"attendus": 4800, "extraits": 4799, "complet": False}}})
    r = CL.mesurer(root, debut="2025-07-28", aujourdhui="2025-07-30")
    s = r["besoins"]["carnets_l2"]["sources"]["telechargement:gionuibk_carnets"]
    assert s["jours"] == 1 and s["premier"] == "2025-07-28" and s["ou"] == "TRANSIT"


def test_la_photo_des_positions_par_l_api_compte_pour_les_positions(tmp_path):
    root = _racine(tmp_path)
    _ecrire(root / "runtime/history/telechargements/photo_positions_api/MANIFESTE.json", {"fichiers": {
        "photos/2026-12-13/positions_1797190000000.parquet": {"statut": "EXTERNAL_VALIDATED", "jour": "2026-12-13"}}})
    r = CL.mesurer(root, debut="2026-12-09", aujourdhui="2026-12-14")
    assert r["besoins"]["positions"]["sources"]["telechargement:photo_positions_api"]["jours"] == 1
