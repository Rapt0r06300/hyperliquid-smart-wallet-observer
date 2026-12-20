"""Télécharger au lieu de collecter (13/12/2026) — Florent : « il faut que on arrive à télécharger le maximum de données,
mais attention, il faudra aussi les faire passer au certificateur », « pour chaque donnée, on doit quand même avoir une
alternative au cas où »."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

import httpx
import pytest

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import coffre_externe_telechargements as ADM  # noqa: E402
import hydromancer_fills as HF  # noqa: E402
import telecharger_donnees as TD  # noqa: E402

JOUR = "2026-12-12"


def _client(routes: dict[str, object], vus: list[str] | None = None) -> httpx.Client:
    """Faux réseau : URL exacte (sans la requête) -> octets, dict JSON, ou code d'erreur (int)."""
    def repondre(requete: httpx.Request) -> httpx.Response:
        url = str(requete.url)
        if vus is not None:
            vus.append(url)
        cle = url if url in routes else url.split("?")[0]
        r = routes.get(cle)
        if r is None:
            return httpx.Response(404)
        if isinstance(r, int):
            return httpx.Response(r)
        if isinstance(r, (dict, list)):
            return httpx.Response(200, json=r)
        return httpx.Response(200, content=r)
    return httpx.Client(transport=httpx.MockTransport(repondre))


# --------------------------------------------------------------------------- registre : une alternative par donnée

def test_le_registre_donne_une_source_principale_et_au_moins_un_secours_a_chaque_famille_telechargeable():
    registre = TD.charger_registre(RACINE)
    familles = registre["familles"]
    assert {"fills_comptes", "positions", "carnets_l2", "funding", "vaults", "classement_comptes"} <= set(familles)
    for nom, f in familles.items():
        assert f["principale"]["statut"] in TD.STATUTS, nom
        if f["principale"]["statut"] != "AUCUNE":
            assert f["secours"], f"{nom} : aucune alternative"
        for s in f["secours"]:
            assert s["statut"] in TD.STATUTS, (nom, s["id"])


def test_le_secours_prend_le_relais_quand_la_principale_echoue_et_tout_est_journalise():
    registre = {"familles": {"x": {"principale": {"id": "a", "statut": "BRANCHE"},
                                   "secours": [{"id": "b", "statut": "A_BRANCHER"}, {"id": "c", "statut": "BRANCHE"}]}}}

    def a():
        raise OSError("site en panne")

    r = TD.essayer(registre, "x", {"a": a, "c": lambda: 42})
    assert r["etat"] == "OK" and r["source"] == "c" and r["resultat"] == 42
    assert [j["source"] for j in r["journal"]] == ["a", "b"]
    assert r["journal"][0]["etat"] == "ECHEC" and "site en panne" in r["journal"][0]["erreur"]
    assert r["journal"][1]["etat"] == "NON_BRANCHEE"
    tout_echoue = TD.essayer(registre, "x", {"a": a})
    assert tout_echoue["etat"] == "ECHEC" and tout_echoue["source"] is None


# --------------------------------------------------------------------------- versement : empreinte et reprise

def test_un_versement_est_atomique_empreinte_au_manifeste_et_deja_la_ne_retelecharge_pas(tmp_path):
    m = TD.verser(tmp_path, "src", "jeu", "a.json.gz", b"abc", {"url": "u", "lignes": 3})
    f = tmp_path / TD.DOSSIER / "src" / "jeu" / "a.json.gz"
    assert f.read_bytes() == b"abc" and not list(f.parent.glob("*.tmp"))
    assert m["sha256"] == hashlib.sha256(b"abc").hexdigest() and m["statut"] == TD.VALIDE
    man = json.loads((tmp_path / TD.DOSSIER / "src" / "MANIFESTE.json").read_text(encoding="utf-8"))
    assert man["fichiers"]["jeu/a.json.gz"]["sha256"] == m["sha256"]
    assert TD.deja_la(tmp_path, "src", "jeu", "a.json.gz")
    f.write_bytes(b"abd")                                   # fichier abîmé : il doit être refait
    assert not TD.deja_la(tmp_path, "src", "jeu", "a.json.gz")


def test_un_versement_rejete_est_garde_a_part_et_nommé_jamais_admis(tmp_path):
    m = TD.verser(tmp_path, "src", "jeu", "b.json.gz", b"x", {"motifs": ["trop court"]})
    assert m["statut"] == TD.REJETE and m["motifs"] == ["trop court"]
    assert not TD.deja_la(tmp_path, "src", "jeu", "b.json.gz")


# --------------------------------------------------------------------------- statistiques publiques d'Hyperliquid

def _classement(n: int) -> dict:
    return {"leaderboardRows": [{"ethAddress": f"0x{i:040x}", "accountValue": "1", "windowPerformances": []}
                                for i in range(n)]}


def test_stats_hyperliquid_une_photo_par_jour_compressee_et_validee(tmp_path):
    routes = {TD.URL_CLASSEMENT: _classement(TD.CLASSEMENT_MIN), TD.URL_VAULTS: [{"summary": {"vaultAddress": "0x1"}}] * TD.VAULTS_MIN}
    vus: list[str] = []
    with _client(routes, vus) as c:
        r = TD.job_stats_hyperliquid(tmp_path, c, JOUR)
        assert r == {"leaderboard": "VERSE", "vaults": "VERSE"}
        assert TD.job_stats_hyperliquid(tmp_path, c, JOUR) == {"leaderboard": "DEJA_LA", "vaults": "DEJA_LA"}
    assert len(vus) == 2                                    # le 2e passage du jour ne retélécharge rien
    f = tmp_path / TD.DOSSIER / "stats_hyperliquid" / "leaderboard" / f"{JOUR}.json.gz"
    assert len(json.loads(gzip.decompress(f.read_bytes()))["leaderboardRows"]) == TD.CLASSEMENT_MIN


def test_stats_hyperliquid_un_classement_trop_court_est_rejete_pas_admis(tmp_path):
    routes = {TD.URL_CLASSEMENT: _classement(3), TD.URL_VAULTS: 503}
    with _client(routes) as c:
        r = TD.job_stats_hyperliquid(tmp_path, c, JOUR)
    assert r["leaderboard"] == "REJETE" and r["vaults"].startswith("ECHEC")


# --------------------------------------------------------------------------- contexte de marché

def test_contexte_peur_cupidite_stablecoins_et_dvol_avec_pagination(tmp_path):
    fng = {"data": [{"value": "7", "timestamp": "1797120000"}] * 30}
    stables = [{"date": "1797120000", "totalCirculatingUSD": {"peggedUSD": 1}}] * 30
    page1 = {"result": {"data": [[1_000 + i, 1, 2, 0.5, 1.5] for i in range(3)], "continuation": 500}}
    page2 = {"result": {"data": [[400, 1, 2, 0.5, 1.5]], "continuation": None}}
    appels: list[str] = []

    def repondre(requete: httpx.Request) -> httpx.Response:
        url = str(requete.url)
        appels.append(url)
        if url.startswith(TD.URL_PEUR):
            return httpx.Response(200, json=fng)
        if url.startswith(TD.URL_STABLES_TOTAL) or url.startswith(TD.URL_STABLES_HL):
            return httpx.Response(200, json=stables)
        if url.startswith(TD.URL_DVOL):
            return httpx.Response(200, json=page2 if "end_timestamp=500" in url else page1)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(repondre)) as c:
        r = TD.job_contexte(tmp_path, c, JOUR, debut_dvol_ms=0, fin_dvol_ms=2_000)
    assert r["peur_cupidite"] == "VERSE" and r["stablecoins_total"] == "VERSE" and r["stablecoins_hyperliquid"] == "VERSE"
    assert r["dvol_BTC"] == "VERSE" and r["dvol_ETH"] == "VERSE"
    f = tmp_path / TD.DOSSIER / "contexte_marche" / "dvol_BTC" / f"{JOUR}.json.gz"
    assert len(json.loads(gzip.decompress(f.read_bytes()))) == 4   # les deux pages, rien de perdu


# --------------------------------------------------------------------------- archive publique de Binance

def _zip(nom: str, texte: str) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(nom, texte)
    return b.getvalue()


def test_binance_metrics_empreinte_publiee_verifiee_et_mauvaise_empreinte_rejetee(tmp_path):
    bon = _zip("BTCUSDT-metrics-2026-12-12.csv", "create_time,symbol,sum_open_interest\n2026-12-12 00:05:00,BTCUSDT,1\n")
    url = TD.url_binance("metrics", "BTCUSDT", JOUR)
    routes = {url: bon, url + ".CHECKSUM": f"{hashlib.sha256(bon).hexdigest()}  BTCUSDT-metrics-2026-12-12.zip".encode(),
              TD.url_binance("metrics", "ETHUSDT", JOUR): bon,
              TD.url_binance("metrics", "ETHUSDT", JOUR) + ".CHECKSUM": b"0" * 64 + b"  x.zip"}
    with _client(routes) as c:
        r = TD.job_binance(tmp_path, c, "metrics", ["BTC", "ETH", "xyz:TSLA", "NOPE"], [JOUR], en_parallele=2)
    assert r["VERSE"] == 1 and r["REJETE"] == 1 and r["ABSENT"] == 1
    assert TD.deja_la(tmp_path, "binance_vision", "metrics", f"BTCUSDT/{JOUR}.zip")
    with _client({}) as c:                                    # deuxième passage : rien à refaire pour BTC
        r2 = TD.job_binance(tmp_path, c, "metrics", ["BTC"], [JOUR], en_parallele=1)
    assert r2["DEJA_LA"] == 1


def test_un_lot_n_ecrit_le_manifeste_qu_a_la_fin_et_voit_ses_propres_inscriptions(tmp_path, monkeypatch):
    ecritures: list[str] = []
    vraie = TD._ecrire_atomique

    def compter(cible, octets):
        if cible.name == "MANIFESTE.json":
            ecritures.append(cible.name)
        vraie(cible, octets)

    monkeypatch.setattr(TD, "_ecrire_atomique", compter)
    with TD.lot(tmp_path, "src"):
        for i in range(50):
            TD.verser(tmp_path, "src", "jeu", f"{i}.bin", bytes([i]), {})
        assert TD.deja_la(tmp_path, "src", "jeu", "7.bin")      # vu avant même d'être écrit sur le disque
    assert len(ecritures) == 1
    assert len(json.loads(TD.chemin_manifeste(tmp_path, "src").read_text(encoding="utf-8"))["fichiers"]) == 50


def test_binance_un_jour_absent_ancien_n_est_pas_redemande_a_chaque_passage(tmp_path):
    vieux, recent = "2026-11-01", JOUR
    vus: list[str] = []
    with _client({}, vus) as c:
        r = TD.job_binance(tmp_path, c, "metrics", ["NEW"], [vieux, recent], en_parallele=1, aujourdhui="2026-12-13")
    assert r["ABSENT"] == 2
    vus.clear()
    with _client({}, vus) as c:
        r2 = TD.job_binance(tmp_path, c, "metrics", ["NEW"], [vieux, recent], en_parallele=1, aujourdhui="2026-12-13")
    assert r2["ABSENT_CONNU"] == 1 and r2["ABSENT"] == 1          # le jour récent peut encore arriver (J+1)
    assert vus == [TD.url_binance("metrics", "NEWUSDT", recent)]


# --------------------------------------------------------------------------- jeux Hugging Face (Chainticks...)

def _petit_parquet(n: int) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    sortie = io.BytesIO()
    pq.write_table(pa.table({"x": list(range(n))}), sortie)
    return sortie.getvalue()


def test_hugging_face_empreinte_lfs_verifiee_budget_respecte_et_reprise(tmp_path):
    a, b = _petit_parquet(1), _petit_parquet(2)
    arbre = [{"type": "file", "path": "p/funding/date=2023-05-20/part-0000.parquet", "size": len(a),
              "lfs": {"oid": hashlib.sha256(a).hexdigest(), "size": len(a)}},
             {"type": "file", "path": "p/funding/date=2023-05-21/part-0000.parquet", "size": len(b),
              "lfs": {"oid": "f" * 64, "size": len(b)}}]
    routes = {TD.url_arbre_hf("depot/x", "p/funding"): arbre,
              TD.url_fichier_hf("depot/x", arbre[0]["path"]): a, TD.url_fichier_hf("depot/x", arbre[1]["path"]): b}
    with _client(routes) as c:
        r = TD.job_hugging_face(tmp_path, c, "chainticks", "depot/x", {"funding": "p/funding"}, budget_octets=10_000)
    assert r["funding"] == {"VERSE": 1, "REJETE": 1, "DEJA_LA": 0, "BUDGET": 0}
    with _client(routes) as c:
        r2 = TD.job_hugging_face(tmp_path, c, "chainticks", "depot/x", {"funding": "p/funding"}, budget_octets=0)
    assert r2["funding"]["DEJA_LA"] == 1 and r2["funding"]["BUDGET"] == 1


def test_hugging_face_un_fichier_republie_est_repris_et_l_ancienne_version_gardee_a_part(tmp_path):
    # les fichiers mensuels (HIP-4, TWAP, liquidations) sont republiés tant que le mois court : même nom, autre empreinte
    v1, v2 = _petit_parquet(1), _petit_parquet(3)
    chemin = "p/twap/twap_fills_2026-11.parquet"

    def routes(octets: bytes) -> dict[str, object]:
        arbre = [{"type": "file", "path": chemin, "size": len(octets),
                  "lfs": {"oid": hashlib.sha256(octets).hexdigest(), "size": len(octets)}}]
        return {TD.url_arbre_hf("depot/x", "p/twap"): arbre, TD.url_fichier_hf("depot/x", chemin): octets}

    with _client(routes(v1)) as c:
        TD.job_hugging_face(tmp_path, c, "src", "depot/x", {"twap": "p/twap"}, budget_octets=1e9)
    with _client(routes(v2)) as c:
        r = TD.job_hugging_face(tmp_path, c, "src", "depot/x", {"twap": "p/twap"}, budget_octets=1e9)
    assert r["twap"]["VERSE"] == 1 and r["twap"]["REPUBLIE"] == 1
    base = tmp_path / TD.DOSSIER / "src" / "twap"
    assert (base / "twap_fills_2026-11.parquet").read_bytes() == v2
    ancien = f"versions/{hashlib.sha256(v1).hexdigest()[:12]}/twap_fills_2026-11.parquet"
    assert (base / ancien).read_bytes() == v1
    man = TD.manifeste(tmp_path, "src")["fichiers"]
    assert man[f"twap/{ancien}"]["sha256"] == hashlib.sha256(v1).hexdigest()
    assert man["twap/twap_fills_2026-11.parquet"]["sha256"] == hashlib.sha256(v2).hexdigest()
    with _client(routes(v2)) as c:
        r3 = TD.job_hugging_face(tmp_path, c, "src", "depot/x", {"twap": "p/twap"}, budget_octets=1e9)
    assert r3["twap"]["DEJA_LA"] == 1 and r3["twap"]["VERSE"] == 0


def test_un_second_lancement_simultane_est_refuse_et_un_verrou_mort_est_repris(tmp_path, monkeypatch):
    import os

    appels: list[str] = []
    monkeypatch.setattr(TD, "job_stats_hyperliquid", lambda root, client, jour: appels.append(jour) or {"ok": 1})
    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    verrou = tmp_path / TD.DOSSIER / "EN_COURS.lock"
    verrou.parent.mkdir(parents=True)
    verrou.write_text(json.dumps({"pid": os.getpid()}))          # un lancement vivant tient le verrou
    assert TD.main(["--racine", str(tmp_path), "--jobs", "stats"]) == 2 and not appels
    verrou.write_text(json.dumps({"pid": 999_999_999}))          # processus mort : verrou repris
    assert TD.main(["--racine", str(tmp_path), "--jobs", "stats"]) == 0 and len(appels) == 1
    assert not verrou.exists()                                    # rendu à la fin


def test_cryptohftdata_a_son_propre_verrou_et_tourne_a_cote_des_autres(tmp_path, monkeypatch):
    """13/12 : le site sans compte donne 60 fichiers par minute, les carnets manquants prennent des jours. Ce long
    téléchargement a son verrou : il tourne à côté d'un lancement normal, qui fait tout le reste sans le relancer."""
    import os

    import cryptohftdata_recents as CR

    appels: list[str] = []
    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    monkeypatch.setattr(TD, "job_stats_hyperliquid", lambda root, client, jour: appels.append("stats") or {"ok": 1})
    monkeypatch.setattr(CR, "executer", lambda root, **k: appels.append("chd") or {"jours_ecrits": 0})
    chd = tmp_path / TD.DOSSIER / "EN_COURS_cryptohftdata.lock"
    chd.parent.mkdir(parents=True)
    chd.write_text(json.dumps({"pid": os.getpid()}))             # un long téléchargement CryptoHFTData tourne
    assert TD.main(["--racine", str(tmp_path), "--jobs", "stats", "cryptohftdata"]) == 0
    assert appels == ["stats"]                                    # tout le reste, pas une 2e fois CryptoHFTData
    assert TD.main(["--racine", str(tmp_path), "--jobs", "cryptohftdata"]) == 2 and appels == ["stats"]
    chd.unlink()
    principal = tmp_path / TD.DOSSIER / "EN_COURS.lock"
    principal.write_text(json.dumps({"pid": os.getpid()}))       # un lancement normal tourne
    assert TD.main(["--racine", str(tmp_path), "--jobs", "cryptohftdata"]) == 0
    assert appels == ["stats", "chd"]
    assert principal.exists() and not chd.exists()               # le verrou des autres intact, le sien rendu
    assert (tmp_path / TD.DOSSIER / "RAPPORT_cryptohftdata.json").is_file()  # ne réécrit pas RAPPORT.json
    assert not (tmp_path / TD.DOSSIER / "RAPPORT.json").exists() or appels[0] == "stats"


def test_photo_des_positions_par_l_api_prise_avant_la_reconstruction(tmp_path, monkeypatch):
    """13/12 : sans collecte, la photo du jour par l'API est l'ancre de fin des positions reconstruites depuis les
    fills : elle passe AVANT la reconstruction, dans un lancement normal."""
    import photo_positions_api as PA
    import positions_depuis_fills as PDF

    appels: list[str] = []
    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    monkeypatch.setattr(PA, "lancer", lambda root, client, **k: appels.append("photo") or {"comptes": 1})
    monkeypatch.setattr(PDF, "executer", lambda root, **k: appels.append("positions") or {"jours_ecrits": 0})
    assert TD.main(["--racine", str(tmp_path), "--jobs", "positions", "positions_api"]) == 0
    assert appels == ["photo", "positions"]


def test_gionuibk_a_son_propre_verrou_et_tourne_a_cote_des_autres(tmp_path, monkeypatch):
    """13/12 : les carnets officiels du 28/07 au 28/09/2025 (gionuibk : ~500 fichiers de 370 Mo, des heures de calcul)
    ont leur verrou, comme CryptoHFTData : les trois longs téléchargements tournent côte à côte."""
    import os

    import gionuibk_carnets as G

    appels: list[str] = []
    vus: dict[str, object] = {}
    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    monkeypatch.setattr(G, "lancer", lambda root, client, **k: appels.append("gionuibk") or vus.update(k) or {"refuses": 0})
    chd = tmp_path / TD.DOSSIER / TD.VERROU_CRYPTOHFTDATA
    chd.parent.mkdir(parents=True)
    chd.write_text(json.dumps({"pid": os.getpid()}))             # CryptoHFTData tourne
    principal = tmp_path / TD.DOSSIER / "EN_COURS.lock"
    principal.write_text(json.dumps({"pid": os.getpid()}))       # un lancement normal tourne
    assert TD.main(["--racine", str(tmp_path), "--jobs", "gionuibk", "--max-heures-gionuibk", "12"]) == 0
    assert appels == ["gionuibk"] and vus["budget_s"] == 12 * 3600
    assert principal.exists() and chd.exists() and not (tmp_path / TD.DOSSIER / TD.VERROU_GIONUIBK).exists()
    assert (tmp_path / TD.DOSSIER / "RAPPORT_gionuibk.json").is_file()
    (tmp_path / TD.DOSSIER / TD.VERROU_GIONUIBK).write_text(json.dumps({"pid": os.getpid()}))
    assert TD.main(["--racine", str(tmp_path), "--jobs", "gionuibk"]) == 2 and appels == ["gionuibk"]


def test_les_autres_fills_hydromancer_sont_telecharges_entiers(tmp_path, monkeypatch):
    vus: dict[str, object] = {}
    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    monkeypatch.setattr(TD, "job_hugging_face",
                        lambda root, client, source, depot, jeux, budget_octets: vus.update(source=source, depot=depot,
                                                                                         jeux=jeux) or {})
    assert TD.main(["--racine", str(tmp_path), "--jobs", "fills_entiers"]) == 0
    assert vus["source"] == "hydromancer_fills_entiers" and vus["depot"] == HF.DEPOT
    assert set(vus["jeux"]) == {"fills_spot", "hip4_fills", "twap_fills", "crash_fills"}


# --------------------------------------------------------------------------- fills Hydromancer : comptes du labo + résumé

def _fills_parquet(chemin: Path) -> None:
    import decimal

    import pyarrow as pa
    import pyarrow.parquet as pq

    d = decimal.Decimal
    dec = pa.decimal128(20, 10)
    lignes = [  # adresse, prix, taille, pnl, frais, crossed, liquidation, horodatage
        ("0xaaa", "10", "2", "1", "0.1", True, False, 1_797_120_000_000),
        ("0xbbb", "10", "2", "-1", "0.1", False, False, 1_797_120_000_000),
        ("0xaaa", "20", "1", "0", "0.2", False, True, 1_797_123_600_000),
        ("0xccc", "5", "4", "2", "0.05", True, False, 1_797_127_200_000),
    ]
    t = pa.table({
        "coin": ["BTC"] * 4, "price": pa.array([d(x[1]) for x in lignes], dec), "size": pa.array([d(x[2]) for x in lignes], dec),
        "timestamp": pa.array([x[7] for x in lignes], pa.timestamp("ms", tz="UTC")),
        "realized_pnl": pa.array([d(x[3]) for x in lignes], dec), "trade_id": pa.array([1, 1, 2, 3], pa.uint64()),
        "fee": pa.array([d(x[4]) for x in lignes], dec), "address": [x[0] for x in lignes],
        "crossed": [x[5] for x in lignes], "is_liquidation": [x[6] for x in lignes]})
    pq.write_table(t, chemin, row_group_size=2)


def test_fills_hydromancer_garde_toutes_les_colonnes_des_comptes_du_labo_et_resume_tous_les_comptes(tmp_path):
    import pyarrow.parquet as pq

    brut = tmp_path / "f.parquet"
    _fills_parquet(brut)
    r = HF.filtrer_jour(brut, {"0xaaa", "0xccc"}, tmp_path / "labo.parquet", tmp_path / "resume.parquet")
    assert r["lignes_source"] == 4 and r["lignes_labo"] == 3 and r["comptes_resumes"] == 3
    labo = pq.read_table(tmp_path / "labo.parquet")
    assert labo.schema == pq.read_schema(brut)              # rien d'arrondi : mêmes colonnes, mêmes types
    assert sorted(labo.column("address").to_pylist()) == ["0xaaa", "0xaaa", "0xccc"]
    res = {x["address"]: x for x in pq.read_table(tmp_path / "resume.parquet").to_pylist()}
    a = res["0xaaa"]
    assert a["fills"] == 2 and a["fills_preneur"] == 1 and a["liquidations"] == 1
    assert a["notionnel_usd"] == pytest.approx(40.0) and a["pnl_realise"] == pytest.approx(1.0)
    assert a["frais"] == pytest.approx(0.3) and a["premier_ms"] == 1_797_120_000_000 and a["dernier_ms"] == 1_797_123_600_000
    assert sum(x["fills"] for x in res.values()) == r["lignes_source"]


def test_ecrivain_parquet_compresse_fort_et_dictionnaire_seulement_sur_les_colonnes_repetitives(tmp_path):
    """13/12 (Florent : « il faut les compresser en amont ») : zstd 19, dictionnaire choisi sur les VRAIES données (mesuré
    sur un jour de fills : 87 % de la place du réglage par défaut), relu identique ; un fichier sans ligne reste valide."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    t = pa.table({"coin": ["BTC", "ETH"] * 50, "hash": [f"0x{i:064x}" for i in range(100)],
                  "px": pa.array([f"{i}.5" for i in range(100)]), "tid": pa.array(range(100), pa.int64())})
    with TD.EcrivainParquet(tmp_path / "a.parquet", t.schema) as w:
        w.write_table(t.slice(0, 60))
        w.write_table(t.slice(60))
    f = pq.ParquetFile(tmp_path / "a.parquet")
    assert f.read().equals(t)
    enc = {f.metadata.row_group(0).column(i).path_in_schema: f.metadata.row_group(0).column(i) for i in range(4)}
    assert all(c.compression == "ZSTD" for c in enc.values())
    assert "RLE_DICTIONARY" in enc["coin"].encodings
    assert not {"RLE_DICTIONARY", "PLAIN_DICTIONARY"} & set(enc["hash"].encodings + enc["px"].encodings + enc["tid"].encodings)
    with TD.EcrivainParquet(tmp_path / "vide.parquet", t.schema):
        pass
    assert pq.read_table(tmp_path / "vide.parquet").num_rows == 0
    assert TD.reglage_parquet(t)["compression_level"] == TD.NIVEAU_ZSTD == 19


def test_fills_hydromancer_et_sqd_ecrivent_avec_le_reglage_fort(tmp_path, monkeypatch):
    vus: list[int] = []
    vrai = TD.reglage_parquet
    monkeypatch.setattr(TD, "reglage_parquet", lambda t=None: vus.append(0 if t is None else t.num_rows) or vrai(t))
    brut = tmp_path / "f.parquet"
    _fills_parquet(brut)
    HF.filtrer_jour(brut, {"0xaaa", "0xccc"}, tmp_path / "labo.parquet", tmp_path / "resume.parquet")
    assert vus == [1, 3]                       # comptes du labo (premier lot gardé : 1 ligne) puis résumé (3 comptes)


def test_fills_hydromancer_bout_en_bout_un_jour_vise_verifie_inscrit_puis_brut_retire(tmp_path):
    import ingerer_hydromancer as IH

    brut = tmp_path / "src.parquet"
    _fills_parquet(brut)
    octets = brut.read_bytes()
    chemins = ["fills_perp/hyperliquid/fills_perp_hyperliquid_2026-11-17.parquet",
               "fills_perp/hyperliquid/fills_perp_hyperliquid_2026-11-16.parquet"]
    arbre = [{"type": "file", "path": p, "size": len(octets), "lfs": {"oid": hashlib.sha256(octets).hexdigest(),
                                                                       "size": len(octets)}} for p in chemins]
    routes = {TD.url_arbre_hf(HF.DEPOT, HF.PREFIXE): arbre, **{IH.FICHIER.format(chemin=p): octets for p in chemins}}
    with _client(routes) as c:
        r = HF.executer(tmp_path, c, budget_octets=1e9, adresses={"0xaaa"}, motif="2026-11-17")
    assert r["jours_traites"] == 1 and r["lignes_labo"] == 2
    man = TD.manifeste(tmp_path, HF.SOURCE)["fichiers"]
    assert set(man) == {"comptes_du_labo/hyperliquid/2026-11-17.parquet", "resume_comptes/hyperliquid/2026-11-17.parquet"}
    assert all(m["statut"] == TD.VALIDE and m["source_sha256"] == hashlib.sha256(octets).hexdigest() for m in man.values())
    assert not list((tmp_path / HF.TAMPON).rglob("*.parquet"))   # le brut (republié, empreinte notée) est retiré
    with _client(routes) as c:
        r2 = HF.executer(tmp_path, c, budget_octets=1e9, adresses={"0xaaa"}, motif="2026-11-17")
    assert r2["jours_traites"] == 0 and r2["deja_faits"] == 1
    # liste élargie d'un compte INACTIF ce jour-là (le résumé de tous les comptes le prouve) : rien à retélécharger
    vus: list[str] = []
    with _client(routes, vus) as c:
        r3 = HF.executer(tmp_path, c, budget_octets=1e9, adresses={"0xaaa", "0xzzz"}, motif="2026-11-17")
    assert r3["jours_traites"] == 0 and r3["deja_faits"] == 1 and not [u for u in vus if u.endswith(".parquet")]
    # liste élargie d'un compte ACTIF ce jour-là : le jour est refait, et ses fills arrivent
    with _client(routes) as c:
        r4 = HF.executer(tmp_path, c, budget_octets=1e9, adresses={"0xaaa", "0xzzz", "0xbbb"}, motif="2026-11-17")
    assert r4["jours_traites"] == 1 and r4["lignes_labo"] == 3


def test_fills_probioticfarmer_un_fichier_par_jour_toutes_places_et_seulement_avant_hydromancer(tmp_path):
    # 13/12 : ProbioticFarmer (MIT) a les MÊMES colonnes qu'Hydromancer, un fichier par jour pour toutes les places, et
    # commence le 28/07/2025 : seuls les jours d'avant Hydromancer (18/11/2025) sont pris.
    brut = tmp_path / "src.parquet"
    _fills_parquet(brut)
    octets = brut.read_bytes()
    depot = "ProbioticFarmer/x"
    chemins = ["perp_fills_all/date=2025-08-01/fills.parquet", "perp_fills_all/date=2025-11-20/fills.parquet"]
    arbre = [{"type": "file", "path": p, "size": len(octets), "lfs": {"oid": hashlib.sha256(octets).hexdigest(),
                                                                       "size": len(octets)}} for p in chemins]
    routes = {TD.url_arbre_hf(depot, "perp_fills_all"): arbre, **{TD.url_fichier_hf(depot, p): octets for p in chemins}}
    vus: list[str] = []
    with _client(routes, vus) as c:
        r = HF.executer(tmp_path, c, budget_octets=1e9, adresses={"0xaaa"}, source="pf_fills", depot=depot,
                        prefixe="perp_fills_all", avant="2025-11-18", licence="MIT")
    assert r["jours_traites"] == 1 and r["hors_periode"] == 1 and r["lignes_labo"] == 2
    assert not [u for u in vus if "2025-11-20" in u and u.endswith(".parquet")]
    man = TD.manifeste(tmp_path, "pf_fills")["fichiers"]
    assert set(man) == {"comptes_du_labo/tous/2025-08-01.parquet", "resume_comptes/tous/2025-08-01.parquet"}
    assert all(m["licence"] == "MIT" and m["url"] == TD.url_fichier_hf(depot, chemins[0]) for m in man.values())
    assert TD.manifeste(tmp_path, HF.SOURCE)["fichiers"] == {}          # rien d'écrit sous la source Hydromancer


def test_fills_un_brut_dont_l_empreinte_ne_correspond_pas_est_ecarte_jamais_inscrit(tmp_path):
    brut = tmp_path / "src.parquet"
    _fills_parquet(brut)
    octets = brut.read_bytes()
    chemin = "fills_perp/hyperliquid/fills_perp_hyperliquid_2026-11-17.parquet"
    arbre = [{"type": "file", "path": chemin, "size": len(octets), "lfs": {"oid": "f" * 64, "size": len(octets)}}]
    routes = {TD.url_arbre_hf(HF.DEPOT, HF.PREFIXE): arbre, TD.url_fichier_hf(HF.DEPOT, chemin): octets}
    with _client(routes) as c:
        r = HF.executer(tmp_path, c, budget_octets=1e9, adresses={"0xaaa"})
    assert r["jours_traites"] == 0 and r["empreintes_fausses"] == 1
    assert TD.manifeste(tmp_path, HF.SOURCE)["fichiers"] == {}
    assert list((tmp_path / HF.TAMPON).rglob("*.empreinte_fausse"))     # gardé à part, jamais lu, jamais inscrit


def test_probioticfarmer_fills_d_avant_hydromancer_et_photos_quotidiennes_entieres(tmp_path, monkeypatch):
    vus: dict[str, object] = {}
    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    monkeypatch.setattr(HF, "executer", lambda root, client, **k: vus.update(fills=k) or {"jours_traites": 0})
    monkeypatch.setattr(TD, "job_hugging_face",
                        lambda root, client, source, depot, jeux, budget_octets: vus.update(entiers=(source, depot, jeux))
                        or {})
    assert TD.main(["--racine", str(tmp_path), "--jobs", "probioticfarmer"]) == 0
    f = vus["fills"]
    assert f["depot"] == TD.DEPOT_PROBIOTIC and f["prefixe"] == "perp_fills_all" and f["avant"] == "2025-11-18"
    assert f["source"] == "probioticfarmer_fills" and "MIT" in f["licence"]
    source, depot, jeux = vus["entiers"]
    assert source == "probioticfarmer" and depot == TD.DEPOT_PROBIOTIC
    assert set(jeux) == {"snapshots_perp", "account_values", "liquidations", "asset_ctxs"}


def test_job_sqd_telecharge_les_fills_des_comptes_du_labo_depuis_la_fin_d_hydromancer(tmp_path, monkeypatch):
    import sqd_fills as SQ

    vus: dict[str, object] = {}
    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    monkeypatch.setattr(SQ, "executer", lambda root, client, **k: vus.update(k) or {"jours_traites": 0})
    assert TD.main(["--racine", str(tmp_path), "--jobs", "sqd"]) == 0
    assert vus["depuis"] == SQ.DEBUT == "2026-11-18"
    rapport = json.loads((tmp_path / TD.DOSSIER / "RAPPORT.json").read_text(encoding="utf-8"))
    assert "sqd" in json.dumps(rapport)


def test_fills_hydromancer_adresses_du_labo_lues_dans_la_config_en_minuscules(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "copy_vault_leaders.json").write_text(json.dumps({"vaults": [{"address": "0xAbC" + "0" * 37}]}))
    (tmp_path / "config" / "leaders_actifs_classement.json").write_text(json.dumps([{"user": "0x" + "1" * 40}]))
    assert HF.adresses_du_labo(tmp_path) == {"0xabc" + "0" * 37, "0x" + "1" * 40}
    # 13/12 : le recoupement du 17/11 a montré 26 096 fills de comptes suivis CE jour-là mais sortis de la config depuis.
    # Les listes des collecteurs (comptes déjà suivis) et TOUS les vaults publics entrent donc aussi dans la liste.
    (tmp_path / "runtime" / "data").mkdir(parents=True)
    (tmp_path / "runtime" / "data" / "userfills_poll_watermarks.json").write_text(json.dumps({"0x" + "2" * 40: 1}))
    TD.verser(tmp_path, "stats_hyperliquid", "vaults", "2026-12-13.json.gz",
              gzip.compress(json.dumps([{"summary": {"vaultAddress": "0x" + "3" * 40}}]).encode()), {})
    assert HF.adresses_du_labo(tmp_path) == {"0xabc" + "0" * 37, "0x" + "1" * 40, "0x" + "2" * 40, "0x" + "3" * 40}


# --------------------------------------------------------------------------- admission au coffre par le Certificateur

def _tranche_labo_prete(root: Path, *, nom: str = "t001_1797350400000_1797354000000") -> tuple[dict[str, Path], dict[str, str]]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    from hl_observer.backtesting.copy_vault_labo_deux_phases import (
        FICHIER_CARNETS,
        FICHIER_METAORDRES,
        FORMAT_VERSION,
        MANIFESTE,
    )
    from hl_observer.backtesting.lecteur_telechargements import CACHE

    dossier = root / "runtime" / "labo_deux_phases_20261215_200026" / "phase1" / nom
    dossier.mkdir(parents=True)
    fingerprints: dict[str, str] = {"sqd/2026-12-15.parquet": "a" * 64}
    caches: dict[str, Path] = {}
    for type_ in ("trades", "orderbook"):
        cle = f"cryptohftdata/{type_}/2026-12-15/17/BTC"
        cache = root / CACHE / type_ / "2026-12-15" / "17" / "BTC.parquet"
        cache.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.table({"symbol": ["BTC"], "price": [100.0]}), cache)
        fingerprints[cle] = hashlib.sha256(cache.read_bytes()).hexdigest()
        caches[cle] = cache

    meta = dossier / FICHIER_METAORDRES
    carnets = dossier / FICHIER_CARNETS
    meta.write_bytes(b'{"metaorder_id":"m1"}\n')
    carnets.write_bytes(b'{"coin":"BTC","carnets":[]}\n')
    provenance = {
        "schema": "hypersmart.tranche_telechargee.v2",
        "tranche": [1_797_350_400_000, 1_797_354_000_000],
        "fills": "SQD", "carnets": "CryptoHFTData",
        "regles_du_pont": {"version": "test-v1"},
        "audit_lecteur": {"jours_sans_fills": []}, "audit_fills": {}, "audit_carnets": {},
        "empreintes": fingerprints,
    }
    sidecar = dossier / "PROVENANCE_TELECHARGEMENTS.json"
    sidecar.write_text(json.dumps(provenance, ensure_ascii=False), encoding="utf-8")
    manifeste = {
        "format_version": FORMAT_VERSION, "identite": nom,
        "tranche_debut_ms": 1_797_350_400_000, "tranche_fin_ms": 1_797_354_000_000,
        "source_du_corpus": "TELECHARGEMENTS", "metaordres": 1, "lignes_carnets": 1,
        "sha256_metaordres": hashlib.sha256(meta.read_bytes()).hexdigest(),
        "sha256_carnets": hashlib.sha256(carnets.read_bytes()).hexdigest(),
        "sha256_provenance_telechargements": hashlib.sha256(sidecar.read_bytes()).hexdigest(),
    }
    (dossier / MANIFESTE).write_text(json.dumps(manifeste, ensure_ascii=False), encoding="utf-8")
    return {"dossier": dossier, "sidecar": sidecar}, caches

def test_admission_verifie_l_empreinte_lie_au_coffre_et_inscrit_le_tiroir_externe_sans_effacer_les_autres(tmp_path):
    TD.verser(tmp_path, "stats_hyperliquid", "vaults", f"{JOUR}.json.gz", gzip.compress(b"[1]"), {"lignes": 1})
    TD.verser(tmp_path, "stats_hyperliquid", "vaults", "2026-12-11.json.gz", b"x", {"motifs": ["vide"]})
    coffre = tmp_path / ADM.INDEX_EXTERNE
    coffre.parent.mkdir(parents=True, exist_ok=True)
    coffre.write_text(json.dumps({"schema": "hypersmart.coffre_externe.v1", "sources": {"cryptohftdata": {"jeux": {"a/b": {}}}}}))
    r = ADM.admettre(tmp_path)
    assert r["stats_hyperliquid"]["ADMIS"] == 1 and r["stats_hyperliquid"]["REFUSE"] == 0
    dans_le_coffre = tmp_path / ADM.COFFRE_EXTERNE / "stats_hyperliquid" / "vaults" / f"{JOUR}.json.gz"
    assert gzip.decompress(dans_le_coffre.read_bytes()) == b"[1]"
    assert not (tmp_path / ADM.COFFRE_EXTERNE / "stats_hyperliquid" / "vaults" / "2026-12-11.json.gz").exists()
    index = json.loads(coffre.read_text(encoding="utf-8"))
    assert "cryptohftdata" in index["sources"]                 # le compacteur n'est pas effacé
    jeu = index["sources"]["stats_hyperliquid"]["jeux"]["vaults"]
    assert jeu["fichiers"] == 1 and jeu["premier_jour"] == JOUR and jeu["dernier_jour"] == JOUR
    assert ADM.admettre(tmp_path)["stats_hyperliquid"]["DEJA_ADMIS"] == 1


def test_admission_refuse_un_fichier_modifie_apres_son_telechargement(tmp_path):
    TD.verser(tmp_path, "contexte_marche", "peur_cupidite", f"{JOUR}.json.gz", b"vrai", {})
    (tmp_path / TD.DOSSIER / "contexte_marche" / "peur_cupidite" / f"{JOUR}.json.gz").write_bytes(b"faux")
    r = ADM.admettre(tmp_path)
    assert r["contexte_marche"]["REFUSE"] == 1 and r["contexte_marche"]["ADMIS"] == 0
    assert not (tmp_path / ADM.COFFRE_EXTERNE / "contexte_marche" / "peur_cupidite" / f"{JOUR}.json.gz").exists()


def test_certificateur_reprend_les_fichiers_lus_dans_les_recus_sha_lies_et_admet_en_externe(tmp_path):
    import os

    _preuves, caches = _tranche_labo_prete(tmp_path)
    bilan = ADM.admettre(tmp_path, sources={ADM.SOURCE_LABO})
    entree = bilan[ADM.SOURCE_LABO]

    assert entree["TRANCHES_LUES"] == 1 and entree["REFERENCES_DIRECTES"] == 2
    assert entree["FICHIERS_STAGES"] == 2 and entree["ERREURS_PROVENANCE"] == 0
    manifeste = TD.manifeste(tmp_path, ADM.SOURCE_LABO)
    assert len(manifeste["fichiers"]) == 2
    for cle, cache in caches.items():
        sha = hashlib.sha256(cache.read_bytes()).hexdigest()
        type_, jour, heure, symbole = cle.split("/")[1:]
        prefixe = f"{type_}/{jour}/{heure}/{symbole}__"
        rel, preuve = next((rel, m) for rel, m in manifeste["fichiers"].items()
                           if rel.startswith(prefixe) and m["sha256"] == sha)
        assert preuve["statut"] == TD.VALIDE and preuve["palier"] == "EXTERNE_UNIQUEMENT"
        assert preuve["recu_tranche"]["sha256_provenance"]
        transit = tmp_path / TD.DOSSIER / ADM.SOURCE_LABO / rel
        assert os.path.samefile(transit, cache)
        coffre = ADM.chemin(tmp_path, ADM.SOURCE_LABO, rel)
        assert TD.sha256_fichier(coffre) == sha

    assert ADM.admettre(tmp_path, sources={ADM.SOURCE_LABO})[ADM.SOURCE_LABO]["DEJA_ADMIS"] == 2
    index = json.loads((tmp_path / ADM.INDEX_EXTERNE).read_text(encoding="utf-8"))
    assert index["palier"] == "EXTERNE" and index["jamais_safe"] is True
    assert ADM.SOURCE_LABO in index["sources"]


def test_recu_labo_dont_le_sha_sidecar_ne_correspond_pas_n_est_pas_admis(tmp_path):
    preuves, _caches = _tranche_labo_prete(tmp_path)
    preuves["sidecar"].write_text('{"empreintes":{}}', encoding="utf-8")

    bilan = ADM.admettre(tmp_path, sources={ADM.SOURCE_LABO})[ADM.SOURCE_LABO]

    assert bilan["ERREURS_PROVENANCE"] == 1
    assert any("SHA_PROVENANCE_NON_LIE_AU_MANIFESTE" in e["motif"] for e in bilan["ERREURS_DETAIL"])
    assert not TD.chemin_manifeste(tmp_path, ADM.SOURCE_LABO).exists()
    assert not (tmp_path / ADM.COFFRE_EXTERNE / ADM.SOURCE_LABO).exists()


def test_fichier_cache_modifie_apres_la_tranche_est_refuse_avant_le_transit(tmp_path):
    _preuves, caches = _tranche_labo_prete(tmp_path)
    cle, cache = next((cle, chemin) for cle, chemin in caches.items() if "/trades/" in cle)
    cache.write_bytes(b"modifie apres la tranche")

    resultat = ADM.stager_tranches_labo(tmp_path)

    assert any(e["cle"] == cle and "SHA_CACHE_DIFFERENT_DU_RECU_TRANCHE" in e["motif"]
               for e in resultat["erreurs"])
    manifeste = TD.manifeste(tmp_path, ADM.SOURCE_LABO)
    assert not any(rel.startswith("trades/") for rel in manifeste["fichiers"])


def test_erreurs_de_provenance_comptabilisees_sans_liste_sans_borne(tmp_path):
    preuves, _caches = _tranche_labo_prete(tmp_path)
    provenance = json.loads(preuves["sidecar"].read_text(encoding="utf-8"))
    for i in range(125):
        provenance["empreintes"][f"cryptohftdata/orderbook/2026-12-15/17/MISSING{i}"] = f"{i:064x}"
    preuves["sidecar"].write_text(json.dumps(provenance, ensure_ascii=False), encoding="utf-8")
    manifeste_path = preuves["dossier"] / "MANIFESTE.json"
    manifeste = json.loads(manifeste_path.read_text(encoding="utf-8"))
    manifeste["sha256_provenance_telechargements"] = hashlib.sha256(preuves["sidecar"].read_bytes()).hexdigest()
    manifeste_path.write_text(json.dumps(manifeste, ensure_ascii=False), encoding="utf-8")

    resultat = ADM.stager_tranches_labo(tmp_path)

    assert resultat["erreurs_total"] == 125
    assert len(resultat["erreurs"]) == ADM.MAX_ERREURS_DETAIL_LABO


def test_recu_labo_sans_manifeste_est_signale_en_attente_sans_lire_ni_admettre(tmp_path):
    dossier = tmp_path / "runtime" / "labo_deux_phases_run" / "phase1" / "t002_1_2"
    dossier.mkdir(parents=True)
    (dossier / "PROVENANCE_TELECHARGEMENTS.json").write_text("{}", encoding="utf-8")

    bilan = ADM.admettre(tmp_path, sources={ADM.SOURCE_LABO})[ADM.SOURCE_LABO]

    assert bilan["RECUS_EN_COURS"] == 1
    assert bilan["TRANCHES_LUES"] == 0 and bilan["ERREURS_PROVENANCE"] == 0
    assert not TD.chemin_manifeste(tmp_path, ADM.SOURCE_LABO).exists()


def test_manifest_transit_labo_corrompu_est_preserve_et_bloque_sans_reinitialisation(tmp_path):
    _tranche_labo_prete(tmp_path)
    chemin = TD.chemin_manifeste(tmp_path, ADM.SOURCE_LABO)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(b"not-json")

    resultat = ADM.stager_tranches_labo(tmp_path)

    assert resultat["erreurs"]
    assert chemin.read_bytes() == b"not-json"


def test_lot_de_reprise_peut_ecrire_un_seul_manifeste_sans_flush_intermediaire(tmp_path, monkeypatch):
    ecritures: list[Path] = []
    vraie = TD._ecrire_atomique

    def compter(cible, octets):
        if cible.name == "MANIFESTE.json":
            ecritures.append(cible)
        vraie(cible, octets)

    monkeypatch.setattr(TD, "_ecrire_atomique", compter)
    with TD.lot(tmp_path, "reprise", limite_fichiers=None, limite_secondes=None):
        for i in range(TD.LOT_MAX + 1):
            TD.inscrire(tmp_path, "reprise", f"jeu/{i}.bin", f"{i:064x}", i, {})

    assert len(ecritures) == 1


def test_certificateur_appelle_l_admission_des_recus_labo_avant_le_scellage():
    commande = (RACINE / "Certificateur Coffre Fort.cmd").read_text(encoding="utf-8", errors="replace")
    appel = commande.index("tools\\coffre_externe_telechargements.py")
    scellage = commande.index("tools\\sceller_coffre_local.py\" --root")
    assert "--source cryptohftdata_labo_a_la_demande --source sqd_fills" in commande[appel:appel + 500]
    assert appel < scellage
    assert "--plan" in commande[:appel]


def test_le_compacteur_cryptohftdata_ne_supprime_plus_les_autres_sources_du_tiroir_externe(tmp_path):
    import cryptohftdata_compacteur as CC

    cible = tmp_path / CC.INDEX_EXTERNE
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_text(json.dumps({"sources": {"stats_hyperliquid": {"jeux": {"vaults": {"fichiers": 1}}}}}))
    CC.ecrire_index_externe(tmp_path)
    sources = json.loads(cible.read_text(encoding="utf-8"))["sources"]
    assert set(sources) == {"cryptohftdata", "stats_hyperliquid"}


def test_chaque_lancement_finit_par_la_couverture_du_labo_jour_par_jour(tmp_path, monkeypatch, capsys):
    import couverture_labo as CL
    import sqd_fills as SQ

    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    monkeypatch.setattr(SQ, "executer", lambda root, client, **k: {"jours_traites": 0})
    assert TD.main(["--racine", str(tmp_path), "--jobs", "sqd"]) == 0
    r = json.loads((tmp_path / CL.RAPPORT).read_text(encoding="utf-8"))
    assert "fills_comptes" in r["besoins"]
    assert "Jours complets pour le labo" in capsys.readouterr().out


def test_fills_hydromancer_jour_le_plus_recent_d_abord_et_place_principale_en_tete(tmp_path):
    # 13/12 : le tri par chemin décroissant faisait passer TOUS les jours de « xyz » avant la place principale (où
    # sont la plupart des fills du labo) : un budget épuisé laissait les jours récents de la place principale.
    import ingerer_hydromancer as IH

    brut = tmp_path / "src.parquet"
    _fills_parquet(brut)
    octets = brut.read_bytes()
    chemins = ["fills_perp/xyz/fills_perp_xyz_2026-11-16.parquet",
               "fills_perp/hyperliquid/fills_perp_hyperliquid_2026-11-15.parquet",
               "fills_perp/cash/fills_perp_cash_2026-11-16.parquet",
               "fills_perp/hyperliquid/fills_perp_hyperliquid_2026-11-16.parquet"]
    arbre = [{"type": "file", "path": p, "size": len(octets), "lfs": {"oid": hashlib.sha256(octets).hexdigest(),
                                                                       "size": len(octets)}} for p in chemins]
    routes = {TD.url_arbre_hf(HF.DEPOT, HF.PREFIXE): arbre, **{IH.FICHIER.format(chemin=p): octets for p in chemins}}
    vus: list[str] = []
    with _client(routes, vus) as c:
        HF.executer(tmp_path, c, budget_octets=1e9, adresses={"0xaaa"})
    ordre = [u.rsplit("/", 1)[1] for u in vus if u.endswith(".parquet")]
    assert ordre == ["fills_perp_hyperliquid_2026-11-16.parquet", "fills_perp_xyz_2026-11-16.parquet",
                     "fills_perp_cash_2026-11-16.parquet", "fills_perp_hyperliquid_2026-11-15.parquet"]


def test_hugging_face_csv_lz4_date_aaaammjj_lignes_comptees_et_fichier_illisible_rejete(tmp_path):
    # 13/12 : ProbioticFarmer asset_ctxs = un CSV compressé lz4 par jour, nommé 20250728.csv.lz4 (format s3 d'Hyperliquid)
    import lz4.frame

    bon = lz4.frame.compress(b"time,coin,funding,open_interest,mark_px\n2025-07-28T00:00:00Z,BTC,0.0000125,1.5,118000\n"
                             b"2025-07-28T00:00:00Z,ETH,0.0000100,20,3800\n")
    casse = b"pas du lz4 du tout"
    arbre = [{"type": "file", "path": f"p/asset_ctxs/{nom}", "size": len(x), "lfs": {"oid": hashlib.sha256(x).hexdigest(),
              "size": len(x)}} for nom, x in (("20250728.csv.lz4", bon), ("20250729.csv.lz4", casse))]
    routes = {TD.url_arbre_hf("depot/x", "p/asset_ctxs"): arbre,
              **{TD.url_fichier_hf("depot/x", e["path"]): x for e, x in zip(arbre, (bon, casse), strict=True)}}
    with _client(routes) as c:
        r = TD.job_hugging_face(tmp_path, c, "probioticfarmer", "depot/x", {"asset_ctxs": "p/asset_ctxs"},
                                budget_octets=1e9)
    assert r["asset_ctxs"]["VERSE"] == 1 and r["asset_ctxs"]["REJETE"] == 1
    man = TD.manifeste(tmp_path, "probioticfarmer")["fichiers"]
    assert man["asset_ctxs/20250728.csv.lz4"]["jour"] == "2025-07-28" and man["asset_ctxs/20250728.csv.lz4"]["lignes"] == 2
    assert man["asset_ctxs/20250729.csv.lz4"]["statut"] == TD.REJETE
    assert any("lz4" in m for m in man["asset_ctxs/20250729.csv.lz4"]["motifs"])


def test_chaque_source_telechargee_est_decrite_au_coffre_avec_son_lecteur():
    # au tiroir EXTERNE, chaque source dit ce qu'elle est (jamais un simple nom technique) et comment la lire
    sources = {"hydromancer", "hydromancer_fills", "hydromancer_fills_entiers", "stats_hyperliquid", "contexte_marche",
               "binance_vision", "chainticks", "probioticfarmer", "probioticfarmer_fills", "sqd_fills",
               "cryptohftdata_sans_cle", "cryptohftdata_labo_a_la_demande", "positions_depuis_fills"}
    assert sources <= set(ADM.DESCRIPTIONS)
    assert ".csv.lz4" in ADM.LECTEUR
