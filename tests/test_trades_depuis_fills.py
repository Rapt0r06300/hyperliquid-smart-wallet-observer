"""Trades de TOUT le marché déduits EXACTEMENT des fills de tous les comptes (14/12/2026, Florent : « Il faut que le labo
soit 100% couvert cherche partout sur internet »).

Preuve sur la journée entière du 10/10/2025 (17 629 682 fills) : chaque trade_id a exactement 2 fills, dont un seul
preneur (crossed). Le fill preneur EST le trade ; l'autre donne le teneur. Tout ce qui ne suit pas la règle est écarté
avec son motif et le jour est REJETÉ (jamais admis au coffre) : on rattrape, on n'invente pas."""
from __future__ import annotations

import decimal
import hashlib
import json
import sys
from pathlib import Path

import httpx

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import coffre_externe_telechargements as ADM  # noqa: E402
import couverture_labo as CL  # noqa: E402
import telecharger_donnees as TD  # noqa: E402
import trades_depuis_fills as TF  # noqa: E402

D = decimal.Decimal


def _client(routes: dict[str, object], vus: list[str] | None = None) -> httpx.Client:
    def repondre(requete: httpx.Request) -> httpx.Response:
        url = str(requete.url)
        if vus is not None:
            vus.append(url)
        r = routes.get(url if url in routes else url.split("?")[0])
        if r is None:
            return httpx.Response(404)
        if isinstance(r, (dict, list)):
            return httpx.Response(200, json=r)
        return httpx.Response(200, content=r)
    return httpx.Client(transport=httpx.MockTransport(repondre))


#: (trade_id, adresse, côté, preneur, prix, taille, horodatage ms)
BONS = [
    (1, "0xaaa", "buy", True, "10.5", "2", 1_754_006_400_000), (1, "0xbbb", "sell", False, "10.5", "2", 1_754_006_400_000),
    (2, "0xccc", "sell", True, "11", "1", 1_754_006_401_000),
    # ---- frontière de groupe (3 lignes par groupe) : la paire 2 est coupée en deux
    (2, "0xddd", "buy", False, "11", "1", 1_754_006_401_000),
    (3, "0xeee", "buy", False, "12", "3", 1_754_006_402_000), (3, "0xfff", "sell", True, "12", "3", 1_754_006_402_000),
]
MAUVAIS = [
    (4, "0x111", "buy", True, "9", "1", 1_754_006_403_000),                                         # fill seul
    (5, "0x222", "buy", True, "9", "1", 1_754_006_404_000), (5, "0x333", "sell", False, "9", "1", 1_754_006_404_000),
    (5, "0x444", "sell", False, "9", "1", 1_754_006_404_000),                                       # 3 fills
    (6, "0x555", "buy", True, "9", "1", 1_754_006_405_000), (6, "0x666", "sell", True, "9", "1", 1_754_006_405_000),
    (7, "0x777", "buy", True, "9", "1", 1_754_006_406_000), (7, "0x888", "sell", False, "8", "1", 1_754_006_406_000),
]


def _fills(chemin: Path, lignes: list[tuple]) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    dec = pa.decimal128(20, 10)
    t = pa.table({
        "coin": ["BTC"] * len(lignes), "dex": ["hyperliquid"] * len(lignes),
        "price": pa.array([D(x[4]) for x in lignes], dec), "size": pa.array([D(x[5]) for x in lignes], dec),
        "side": [x[2] for x in lignes], "timestamp": pa.array([x[6] for x in lignes], pa.timestamp("ms", tz="UTC")),
        "trade_id": pa.array([x[0] for x in lignes], pa.uint64()), "tx_hash": [f"0x{x[0]:064x}" for x in lignes],
        "address": [x[1] for x in lignes], "crossed": [x[3] for x in lignes],
        "fee": pa.array([D("0.1")] * len(lignes), dec), "is_liquidation": [False] * len(lignes)})
    pq.write_table(t, chemin, row_group_size=3)


def test_un_trade_par_paire_le_preneur_donne_le_trade_le_teneur_est_garde_rien_d_arrondi(tmp_path):
    import pyarrow.parquet as pq

    _fills(tmp_path / "f.parquet", BONS)
    r = TF.trades_du_jour(tmp_path / "f.parquet", tmp_path / "t.parquet")
    assert r["fills_lus"] == 6 and r["trades"] == 3 and r["ecartes"] == {}
    t = pq.read_table(tmp_path / "t.parquet")
    src = pq.read_schema(tmp_path / "f.parquet")
    for c in ("coin", "dex", "price", "size", "side", "timestamp", "trade_id", "tx_hash"):
        assert t.schema.field(c).type == src.field(c).type            # mêmes types : rien d'arrondi
    assert "address" not in t.column_names and "crossed" not in t.column_names and "fee" not in t.column_names
    par = {x["trade_id"]: x for x in t.to_pylist()}
    assert (par[1]["preneur"], par[1]["teneur"], par[1]["side"]) == ("0xaaa", "0xbbb", "buy")
    assert (par[2]["preneur"], par[2]["teneur"], par[2]["side"]) == ("0xccc", "0xddd", "sell")   # coupée entre 2 groupes
    assert (par[3]["preneur"], par[3]["teneur"], par[3]["side"]) == ("0xfff", "0xeee", "sell")   # preneur en 2e ligne
    assert par[1]["price"] == D("10.5") and par[3]["size"] == D("3")
    assert r["premier_ms"] == 1_754_006_400_000 and r["dernier_ms"] == 1_754_006_402_000


def test_tout_ce_qui_ne_suit_pas_la_regle_est_ecarte_avec_son_motif_et_compte_en_fills(tmp_path):
    _fills(tmp_path / "f.parquet", BONS + MAUVAIS)
    r = TF.trades_du_jour(tmp_path / "f.parquet", tmp_path / "t.parquet")
    assert r["trades"] == 3
    assert r["ecartes"] == {"fill_sans_paire": 1, "plus_de_deux_fills": 3, "pas_un_seul_preneur": 2,
                            "paire_incoherente": 2}
    assert r["fills_lus"] == 2 * r["trades"] + sum(r["ecartes"].values())


def _arbre(octets: bytes, jours: list[str], sha: str | None = None) -> list[dict]:
    sha = sha or hashlib.sha256(octets).hexdigest()
    return [{"type": "file", "path": f"perp_fills_all/date={j}/fills.parquet", "size": len(octets),
             "lfs": {"oid": sha, "size": len(octets)}} for j in jours]


def test_bout_en_bout_seuls_les_jours_troues_verifies_inscrits_puis_brut_retire_et_reprise(tmp_path):
    _fills(tmp_path / "src.parquet", BONS)
    octets = (tmp_path / "src.parquet").read_bytes()
    jours = ["2025-08-01", "2025-08-02", "2025-08-03"]
    routes = {TD.url_arbre_hf(TF.DEPOT, TF.PREFIXE): _arbre(octets, jours),
              **{TD.url_fichier_hf(TF.DEPOT, f"perp_fills_all/date={j}/fills.parquet"): octets for j in jours}}
    vus: list[str] = []
    with _client(routes, vus) as c:
        r = TF.executer(tmp_path, c, budget_octets=1e9, trous={"2025-08-01", "2025-08-03"}, carnets_manquants=0,
                        disque_libre=lambda: 500e9)
    assert r["jours_traites"] == 2 and r["trades"] == 6 and r["deja_couverts"] == 1
    telecharges = [u for u in vus if u.endswith(".parquet")]
    assert len(telecharges) == 2 and "2025-08-03" in telecharges[0]            # le plus récent d'abord
    man = TD.manifeste(tmp_path, TF.SOURCE)["fichiers"]
    assert set(man) == {"trades/2025-08-01.parquet", "trades/2025-08-03.parquet"}
    m = man["trades/2025-08-01.parquet"]
    assert m["statut"] == TD.VALIDE and m["jour"] == "2025-08-01" and m["lignes"] == 3
    assert m["source_sha256"] == hashlib.sha256(octets).hexdigest() and "MIT" in m["licence"]
    assert m["url"] == TD.url_fichier_hf(TF.DEPOT, "perp_fills_all/date=2025-08-01/fills.parquet")
    assert not list((tmp_path / TF.TAMPON).rglob("*.parquet"))                  # brut retiré (retéléchargeable)
    vus.clear()
    with _client(routes, vus) as c:
        r2 = TF.executer(tmp_path, c, budget_octets=1e9, trous={"2025-08-01", "2025-08-03"}, carnets_manquants=0,
                         disque_libre=lambda: 500e9)
    assert r2["jours_traites"] == 0 and r2["deja_faits"] == 2 and not [u for u in vus if u.endswith(".parquet")]


def test_un_jour_qui_ne_tient_pas_la_preuve_est_rejete_jamais_compte_ni_admis(tmp_path):
    _fills(tmp_path / "src.parquet", BONS + MAUVAIS)
    octets = (tmp_path / "src.parquet").read_bytes()
    routes = {TD.url_arbre_hf(TF.DEPOT, TF.PREFIXE): _arbre(octets, ["2025-08-01"]),
              TD.url_fichier_hf(TF.DEPOT, "perp_fills_all/date=2025-08-01/fills.parquet"): octets}
    with _client(routes) as c:
        r = TF.executer(tmp_path, c, budget_octets=1e9, trous={"2025-08-01"}, carnets_manquants=0,
                        disque_libre=lambda: 500e9)
    assert r["jours_rejetes"] == 1
    m = TD.manifeste(tmp_path, TF.SOURCE)["fichiers"]["trades/2025-08-01.parquet"]
    assert m["statut"] == TD.REJETE and m["motifs"] and m["ecartes"]["fill_sans_paire"] == 1
    c = CL.mesurer(tmp_path, debut="2025-08-01", aujourdhui="2025-08-02")["besoins"]["trades_marche"]
    assert c["sources"][f"telechargement:{TF.SOURCE}"]["jours"] == 0


def test_une_empreinte_differente_de_celle_publiee_n_est_jamais_lue_ni_inscrite(tmp_path):
    _fills(tmp_path / "src.parquet", BONS)
    octets = (tmp_path / "src.parquet").read_bytes()
    routes = {TD.url_arbre_hf(TF.DEPOT, TF.PREFIXE): _arbre(octets, ["2025-08-01"], sha="f" * 64),
              TD.url_fichier_hf(TF.DEPOT, "perp_fills_all/date=2025-08-01/fills.parquet"): octets}
    with _client(routes) as c:
        r = TF.executer(tmp_path, c, budget_octets=1e9, trous={"2025-08-01"}, carnets_manquants=0,
                        disque_libre=lambda: 500e9)
    assert r["empreintes_fausses"] == 1 and TD.manifeste(tmp_path, TF.SOURCE)["fichiers"] == {}


def test_les_carnets_du_coeur_d_abord_les_trades_ne_prennent_jamais_leur_place_sur_le_disque(tmp_path):
    # 14/12 : un jour de carnet compacté = 2,31 Go (CryptoHFTData, 10/12/2026) ; 10 jours de carnets manquent encore :
    # il faut garder 30 + 10 x 2,4 = 54 Go libres AVANT de télécharger le moindre jour de trades
    _fills(tmp_path / "src.parquet", BONS)
    octets = (tmp_path / "src.parquet").read_bytes()
    routes = {TD.url_arbre_hf(TF.DEPOT, TF.PREFIXE): _arbre(octets, ["2025-08-01"]),
              TD.url_fichier_hf(TF.DEPOT, "perp_fills_all/date=2025-08-01/fills.parquet"): octets}
    vus: list[str] = []
    with _client(routes, vus) as c:
        r = TF.executer(tmp_path, c, budget_octets=1e9, trous={"2025-08-01"}, carnets_manquants=10,
                        disque_libre=lambda: 50e9)
    assert r["jours_traites"] == 0 and "carnets" in r["arret"] and "54" in r["arret"]
    assert not [u for u in vus if u.endswith(".parquet")]
    with _client(routes) as c:
        r = TF.executer(tmp_path, c, budget_octets=1e9, trous={"2025-08-01"}, carnets_manquants=10,
                        disque_libre=lambda: 60e9)
    assert r["jours_traites"] == 1


def test_les_trades_derives_valides_comptent_pour_les_trades_du_labo_et_entrent_au_coffre_decrits(tmp_path):
    assert ("telechargement:" + TF.SOURCE, "telechargement", TF.SOURCE, "trades/") in CL.BESOINS["trades_marche"]
    assert "DÉRIVÉE EXACTE" in ADM.DESCRIPTIONS[TF.SOURCE]
    p = tmp_path / TD.DOSSIER / TF.SOURCE / "MANIFESTE.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"fichiers": {"trades/2025-08-01.parquet": {"statut": TD.VALIDE, "jour": "2025-08-01"}}}),
                 encoding="utf-8")
    c = CL.mesurer(tmp_path, debut="2025-08-01", aujourdhui="2025-08-03")["besoins"]["trades_marche"]
    assert c["sources"][f"telechargement:{TF.SOURCE}"]["jours"] == 1 and c["jours_couverts"] == 1


def test_job_trades_branche_dans_le_telechargeur_avec_son_budget(tmp_path, monkeypatch):
    vus: dict[str, object] = {}
    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    monkeypatch.setattr(TF, "executer", lambda root, client, **k: vus.update(k) or {"jours_traites": 0})
    assert TD.main(["--racine", str(tmp_path), "--jobs", "trades", "--max-go-trades", "7"]) == 0
    assert vus["budget_octets"] == 7e9
    assert "trades" in json.dumps(json.loads((tmp_path / TD.DOSSIER / "RAPPORT.json").read_text(encoding="utf-8")))
