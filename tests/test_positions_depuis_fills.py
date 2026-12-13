"""Positions des jours sans photo : chaîne exacte des fills entre deux photos téléchargées (double preuve)."""
from __future__ import annotations

import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

RACINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RACINE / "src"), str(RACINE / "tools")]

import hydromancer_fills as HF  # noqa: E402
import positions_depuis_fills as PDF  # noqa: E402
import sqd_fills as SQ  # noqa: E402
import telecharger_donnees as TD  # noqa: E402

DEC = pa.decimal128(20, 10)
A, B, C, D = "0xaaa", "0xbbb", "0xccc", "0xddd"


def _ms(jour: str, h: int = 0, m: int = 0, s: int = 0) -> int:
    return int(dt.datetime.fromisoformat(jour).replace(hour=h, minute=m, second=s, tzinfo=dt.timezone.utc).timestamp() * 1000)


def _photo(root: Path, jour: str, ts: int, lignes: list[tuple[str, str, float]]) -> None:
    rel = f"snapshots_perp/date={jour}/{ts // 1000}_{ts}.parquet"
    f = root / TD.DOSSIER / "probioticfarmer" / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({"user": [x[0] for x in lignes], "market": [x[1] for x in lignes],
                             "size": pa.array([x[2] for x in lignes], pa.float64())}), f)
    TD.inscrire(root, "probioticfarmer", rel, TD.sha256_fichier(f), f.stat().st_size, {"jour": jour})


def _liste(root: Path, source: str, adresses) -> str:
    """Liste des comptes sur laquelle un fichier de fills a été filtré au téléchargement (empreinte au manifeste)."""
    sha = SQ._empreinte(set(adresses))
    HF._enregistrer_liste(root, sha, set(adresses), source)
    return sha


def _fills(root: Path, jour: str, fills: list[tuple], adresses=(A, B, C)) -> None:
    rel = f"comptes_du_labo/tous/{jour}.parquet"
    f = root / TD.DOSSIER / "probioticfarmer_fills" / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({
        "coin": [x[1] for x in fills], "asset_class": ["perp"] * len(fills),
        "size": pa.array([Decimal(x[4]) for x in fills], DEC), "side": [x[3] for x in fills],
        "timestamp": pa.array([x[2] for x in fills], pa.timestamp("ms", tz="UTC")),
        "trade_id": pa.array([x[5] for x in fills], pa.uint64()), "address": [x[0] for x in fills],
        "start_position": pa.array([Decimal(x[6]) for x in fills], DEC)}), f)
    TD.inscrire(root, "probioticfarmer_fills", rel, TD.sha256_fichier(f), f.stat().st_size,
                {"jour": jour, "adresses_sha256": _liste(root, "probioticfarmer_fills", adresses)})


def _monde(tmp_path: Path) -> Path:
    t0, t1 = _ms("2025-07-31", 0, 9), _ms("2025-08-02", 0, 9)
    _photo(tmp_path, "2025-07-31", t0, [(A, "BTC", 1.0), (A, "ETH", 2.0), (C, "SOL", 5.0)])
    _photo(tmp_path, "2025-08-02", t1, [(A, "ETH", 2.0), (B, "BTC", 2.0), (C, "SOL", 3.0)])
    _fills(tmp_path, "2025-07-31", [])
    _fills(tmp_path, "2025-08-01", [
        (A, "BTC", _ms("2025-08-01", 10), "buy", "0.5", 11, "1"),
        (A, "BTC", _ms("2025-08-01", 12), "sell", "1.5", 12, "1.5"),
        (B, "BTC", _ms("2025-08-01", 9), "buy", "1", 13, "0"),              # B : la photo d'après dit 2 -> rejeté
        # C : même milliseconde, trade_id dans l'ordre INVERSE de la chaîne -> rattrapé par la chaîne
        (C, "SOL", _ms("2025-08-01", 15), "sell", "1", 21, "4"),
        (C, "SOL", _ms("2025-08-01", 15), "sell", "1", 22, "5")])
    _fills(tmp_path, "2025-08-02", [])
    return tmp_path


def _lire_jour(root: Path, jour: str) -> list[dict]:
    t = pq.read_table(root / TD.DOSSIER / PDF.SOURCE / "jours" / f"{jour}.parquet")
    return sorted(t.to_pylist(), key=lambda r: (r["user"], r["coin"], r["ts_ms"], r["genre"]))


def test_fenetres_entre_photos_qui_laissent_des_jours_sans_photo(tmp_path):
    root = _monde(tmp_path)
    photos = PDF.photos(root)
    assert [p["jour"] for p in photos] == ["2025-07-31", "2025-08-02"]
    f = PDF.fenetres(photos)
    assert len(f) == 1 and f[0]["jours"] == ["2025-08-01"]


def test_jour_sans_photo_reconstruit_exactement_et_compte_contredit_rejete(tmp_path):
    root = _monde(tmp_path)
    r = PDF.executer(root, adresses={A, B, C})
    assert r["jours_ecrits"] == 1
    lignes = _lire_jour(root, "2025-08-01")
    a = [(x["coin"], x["genre"], x["szi"]) for x in lignes if x["user"] == A]
    assert a == [("BTC", "etat_00h_utc", Decimal("1")), ("BTC", "apres_instant", Decimal("1.5")),
                 ("BTC", "apres_instant", Decimal("0")), ("ETH", "etat_00h_utc", Decimal("2"))]
    assert not [x for x in lignes if x["user"] == B]                  # jamais deviné
    # deux fills de la même milliseconde (même bloc) : leur ordre est inconnu, la position À LA FIN de l'instant est
    # exacte quel que soit cet ordre -> une ligne par instant
    c = [(x["genre"], x["szi"], x["fills"]) for x in lignes if x["user"] == C]
    assert c == [("etat_00h_utc", Decimal("5"), 0), ("apres_instant", Decimal("3"), 2)]
    m = TD.manifeste(root, PDF.SOURCE)["fichiers"]["jours/2025-08-01.parquet"]
    assert m["statut"] == TD.VALIDE and m["comptes_prouves"] == 2 and m["comptes_rejetes"] == 1
    assert m["ancre_avant"]["ts_ms"] == _ms("2025-07-31", 0, 9) and m["ancre_apres"]["jour"] == "2025-08-02"
    r2 = PDF.executer(root, adresses={A, B, C})
    assert r2["jours_ecrits"] == 0 and r2["deja_faits"] == 1


def test_fill_juste_apres_la_photo_deja_compte_dedans(tmp_path):
    root = tmp_path
    t0, t1 = _ms("2025-07-31", 0, 9), _ms("2025-08-02", 0, 9)
    _photo(root, "2025-07-31", t0, [(A, "BTC", 2.0)])                  # la photo voit déjà le fill d'une seconde après
    _photo(root, "2025-08-02", t1, [(A, "BTC", 2.0)])
    _fills(root, "2025-07-31", [(A, "BTC", t0 + 1000, "buy", "1", 1, "1")])
    _fills(root, "2025-08-01", [])
    _fills(root, "2025-08-02", [])
    r = PDF.executer(root, adresses={A})
    assert r["jours_ecrits"] == 1
    assert [(x["genre"], x["szi"]) for x in _lire_jour(root, "2025-08-01")] == [("etat_00h_utc", Decimal("2"))]


def test_jour_de_fills_absent_la_fenetre_attend(tmp_path):
    root = tmp_path
    _photo(root, "2025-07-31", _ms("2025-07-31", 0, 9), [(A, "BTC", 1.0)])
    _photo(root, "2025-08-02", _ms("2025-08-02", 0, 9), [(A, "BTC", 1.0)])
    _fills(root, "2025-07-31", [])
    _fills(root, "2025-08-02", [])
    r = PDF.executer(root, adresses={A})
    assert r["jours_ecrits"] == 0 and r["fenetres_en_attente"] == 1
    assert not (root / TD.DOSSIER / PDF.SOURCE / "jours").exists()


def test_job_positions_de_telecharger_donnees(tmp_path, monkeypatch):
    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    vus = []
    monkeypatch.setattr(PDF, "executer", lambda root, **k: vus.append(root) or {"jours_ecrits": 0})
    assert TD.main(["--racine", str(tmp_path), "--jobs", "positions"]) == 0
    assert vus == [Path(tmp_path)]
    assert json.loads((tmp_path / TD.DOSSIER / "RAPPORT.json").read_text(encoding="utf-8"))


def _deux_photos(root: Path, avant: list, apres: list) -> None:
    _photo(root, "2025-07-31", _ms("2025-07-31", 0, 9), avant)
    _photo(root, "2025-08-02", _ms("2025-08-02", 0, 9), apres)
    _fills(root, "2025-07-31", [])
    _fills(root, "2025-08-02", [])


def test_meme_instant_aller_retour_n_est_plus_ambigu(tmp_path):
    # 0 -> 1 -> 0 -> 1 dans le même bloc : deux fills partent de 0 ; l'ancienne règle (regard de 10 s) rejetait le
    # compte (« ordre ambigu »), alors que la position à la fin de l'instant (1) ne dépend pas de l'ordre
    root = tmp_path
    _deux_photos(root, [], [(A, "BTC", 1.0)])
    t = _ms("2025-08-01", 10)
    _fills(root, "2025-08-01", [(A, "BTC", t, "buy", "1", 1, "0"), (A, "BTC", t, "sell", "1", 2, "1"),
                                (A, "BTC", t, "buy", "1", 3, "0")])
    r = PDF.executer(root, adresses={A})
    assert r["comptes_prouves"] == 1 and r["comptes_rejetes"] == 0
    assert [(x["genre"], x["szi"], x["fills"]) for x in _lire_jour(root, "2025-08-01")] == [("apres_instant", Decimal("1"), 3)]


def test_heure_du_bloc_fait_foi_un_fill_plus_tard_ne_peut_pas_passer_avant(tmp_path):
    # l'heure d'un fill téléchargé est celle de son bloc : à 10:00:00 la position de départ est 1, donc un fill
    # manque avant ; celui de 10:00:05 ne peut pas être remonté avant lui -> compte rejeté, jamais deviné
    root = tmp_path
    _deux_photos(root, [], [(A, "BTC", 2.0)])
    _fills(root, "2025-08-01", [(A, "BTC", _ms("2025-08-01", 10, 0, 0), "buy", "1", 1, "1"),
                                (A, "BTC", _ms("2025-08-01", 10, 0, 5), "buy", "1", 2, "0")])
    r = PDF.executer(root, adresses={A})
    assert r["comptes_prouves"] == 0 and r["comptes_rejetes"] == 1


def test_bloc_dont_les_fills_ne_forment_aucune_chaine_rejete(tmp_path):
    root = tmp_path
    _deux_photos(root, [], [(A, "BTC", 2.0)])
    t = _ms("2025-08-01", 10)
    _fills(root, "2025-08-01", [(A, "BTC", t, "buy", "1", 1, "0"), (A, "BTC", t, "buy", "1", 2, "0")])
    r = PDF.executer(root, adresses={A})
    assert r["comptes_rejetes"] == 1


def test_bruit_de_virgule_flottante_de_la_source_ramene_sur_la_grille_des_tailles(tmp_path):
    # 13/12 (mesuré sur le 01/08/2025) : la source a fait passer start_position par un float :
    # -3124444.2000000002 au lieu de -3124444.2. Les tailles sont des multiples de 0,00001 : un écart dans la borne
    # d'erreur d'un float est ramené sur la grille ; un écart plus grand ne l'est JAMAIS (preuve refusée).
    assert PDF._q(Decimal("-3124444.2000000002")) == Decimal("-3124444.2")
    assert PDF._q(Decimal("1062588.8999999999")) == Decimal("1062588.9")
    assert PDF._q(Decimal("0.1274600000")) == Decimal("0.12746")
    assert PDF._q(Decimal("1.0000010000")) != Decimal("1")            # 1e-6 : pas du bruit de float
    root = tmp_path
    _deux_photos(root, [(A, "W", -3124444.2)], [(A, "W", -3123898.4)])
    _fills(root, "2025-08-01", [(A, "W", _ms("2025-08-01", 10), "buy", "545.8", 1, "-3124444.2000000002")])
    r = PDF.executer(root, adresses={A})
    assert r["comptes_prouves"] == 1 and r["comptes_rejetes"] == 0


def test_jour_fait_sous_une_regle_plus_ancienne_range_perime_et_refait(tmp_path):
    root = _monde(tmp_path)
    PDF.executer(root, adresses={A, B, C})
    man = TD.manifeste(root, PDF.SOURCE)
    man["fichiers"]["jours/2025-08-01.parquet"]["version_regle"] = PDF.VERSION_REGLE - 1
    TD._ecrire_manifeste(root, PDF.SOURCE, man)
    r = PDF.executer(root, adresses={A, B, C})
    assert r["jours_ecrits"] == 1 and r["perimes"] == 1
    fichiers = TD.manifeste(root, PDF.SOURCE)["fichiers"]
    vieux = [k for k, v in fichiers.items() if v.get("statut") == "PERIME"]
    assert len(vieux) == 1 and vieux[0].startswith("jours/versions/")
    assert (root / TD.DOSSIER / PDF.SOURCE / vieux[0]).is_file()                 # rien de supprimé
    assert fichiers["jours/2025-08-01.parquet"]["version_regle"] == PDF.VERSION_REGLE


def test_fill_du_bloc_de_la_photo_pas_encore_compte_dedans(tmp_path):
    # 13/12 (mesuré : 2 comptes du 01/08/2025) : un fill horodaté à l'instant même de la photo part de la position
    # de la photo (elle ne le compte pas encore) ; la chaîne complète retombe sur la photo d'après -> prouvé
    root = tmp_path
    t0, t1 = _ms("2025-07-31", 0, 9), _ms("2025-08-02", 0, 9)
    _photo(root, "2025-07-31", t0, [(A, "BTC", 5.0)])
    _photo(root, "2025-08-02", t1, [(A, "BTC", 3.0)])
    _fills(root, "2025-07-31", [(A, "BTC", t0, "sell", "2", 1, "5")])
    _fills(root, "2025-08-01", [])
    _fills(root, "2025-08-02", [])
    r = PDF.executer(root, adresses={A})
    assert r["comptes_prouves"] == 1 and r["comptes_rejetes"] == 0
    assert [(x["genre"], x["szi"]) for x in _lire_jour(root, "2025-08-01")] == [("etat_00h_utc", Decimal("3"))]


def _photo_mensuelle(root: Path, jour: str, lignes: list[tuple[str, str, float]]) -> None:
    """Photo mensuelle Hydromancer : mêmes colonnes, AUCUNE heure (ni dans le nom, ni dans le fichier)."""
    rel = f"snapshots/positions_{jour}.parquet"
    f = root / PDF.DOSSIER_MENSUELLES / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({"user": [x[0] for x in lignes], "market": [x[1] for x in lignes],
                             "size": pa.array([x[2] for x in lignes], pa.float64())}), f)
    m = root / PDF.DOSSIER_MENSUELLES / "MANIFESTE.json"
    man = json.loads(m.read_text(encoding="utf-8")) if m.is_file() else {"source": "hydromancer", "fichiers": {}}
    man["fichiers"][rel] = {"statut": TD.VALIDE, "sha256": TD.sha256_fichier(f), "octets": f.stat().st_size}
    m.write_text(json.dumps(man), encoding="utf-8")


def _monde_mensuel(tmp_path: Path, taille_btc_photo: float) -> Path:
    _photo(tmp_path, "2025-07-31", _ms("2025-07-31", 0, 9), [(A, "BTC", 1.0), (B, "ETH", 3.0)])
    _photo_mensuelle(tmp_path, "2025-08-02", [(A, "BTC", taille_btc_photo), (B, "ETH", 3.0), (B, "xyz:TSLA", 4.0)])
    _fills(tmp_path, "2025-07-31", [])
    _fills(tmp_path, "2025-08-01", [(A, "BTC", _ms("2025-08-01", 10), "buy", "0.5", 11, "1")])
    _fills(tmp_path, "2025-08-02", [(A, "BTC", _ms("2025-08-02", 0, 0, 30), "buy", "0.5", 12, "1.5"),
                                     (A, "BTC", _ms("2025-08-02", 0, 5), "buy", "1", 13, "2")])
    return tmp_path


def test_photo_mensuelle_sans_heure_datee_par_les_fills_sert_d_ancre(tmp_path, monkeypatch):
    # 13/12 : l'instant d'une photo sans heure se DÉDUIT des fills (la position de chaque (compte, coin) actif est
    # connue exactement entre deux de ses instants) ; une seule zone où TOUS concordent -> ancre ; à l'aveugle sur la
    # photo ProbioticFarmer du 13/10/2026, la zone déduite commence à l'instant exact de son nom
    monkeypatch.setattr(PDF, "MIN_CONCORDANTS", 1)
    root = _monde_mensuel(tmp_path, 2.0)
    inst, raison = PDF.instant_deduit(root, PDF.photos_sans_heure(root)[0], {A, B})
    assert raison == "" and (inst["de_ms"], inst["a_ms"]) == (_ms("2025-08-02", 0, 0, 30), _ms("2025-08-02", 0, 5))
    r = PDF.executer(root, adresses={A, B})
    assert r["jours_ecrits"] == 1 and r["comptes_prouves"] == 2 and r["photos_sans_heure"] == 1
    assert [(x["user"], x["coin"], x["genre"], x["szi"]) for x in _lire_jour(root, "2025-08-01")] == [
        (A, "BTC", "etat_00h_utc", Decimal("1")), (A, "BTC", "apres_instant", Decimal("1.5")),
        (B, "ETH", "etat_00h_utc", Decimal("3"))]
    m = TD.manifeste(root, PDF.SOURCE)["fichiers"]["jours/2025-08-01.parquet"]
    assert m["ancre_apres"]["ts_ms"] == _ms("2025-08-02", 0, 0, 30) and m["ancre_apres"]["source"] == "hydromancer"
    assert m["ancre_apres"]["instant_deduit"]["concordants"] == 1


def test_photo_mensuelle_contredite_par_les_fills_n_est_jamais_une_ancre(tmp_path, monkeypatch):
    monkeypatch.setattr(PDF, "MIN_CONCORDANTS", 1)
    root = _monde_mensuel(tmp_path, 7.0)                 # A n'a JAMAIS 7 BTC dans la fenêtre : aucune zone d'accord
    inst, raison = PDF.instant_deduit(root, PDF.photos_sans_heure(root)[0], {A, B})
    assert inst is None and "jamais d'accord" in raison
    r = PDF.executer(root, adresses={A, B})
    assert r["fenetres"] == 0 and r["jours_ecrits"] == 0 and r["photos_sans_heure_ecartees"] == 1


def test_photo_mensuelle_trop_peu_de_comptes_actifs_pour_la_dater_attend(tmp_path):
    root = _monde_mensuel(tmp_path, 2.0)                 # 1 seul (compte, coin) actif < MIN_CONCORDANTS
    inst, raison = PDF.instant_deduit(root, PDF.photos_sans_heure(root)[0], {A, B})
    assert inst is None and "trop peu" in raison


def test_aller_retour_dans_un_instant_ne_coupe_pas_la_zone_d_accord(tmp_path, monkeypatch):
    # la position revient à la valeur de la photo dans le même instant : les deux intervalles se touchent, une zone
    monkeypatch.setattr(PDF, "MIN_CONCORDANTS", 1)
    root = _monde_mensuel(tmp_path, 2.0)
    _fills(root, "2025-08-02", [(A, "BTC", _ms("2025-08-02", 0, 0, 30), "buy", "0.5", 12, "1.5"),
                                (A, "BTC", _ms("2025-08-02", 1), "buy", "1", 13, "2"),
                                (A, "BTC", _ms("2025-08-02", 1), "sell", "1", 14, "3"),
                                (A, "BTC", _ms("2025-08-02", 2), "buy", "1", 15, "2")])
    inst, raison = PDF.instant_deduit(root, PDF.photos_sans_heure(root)[0], {A, B})
    assert raison == "" and (inst["de_ms"], inst["a_ms"]) == (_ms("2025-08-02", 0, 0, 30), _ms("2025-08-02", 2))


def test_compte_absent_de_la_liste_filtree_n_est_jamais_prouve(tmp_path):
    # un compte ajouté au labo APRÈS le téléchargement n'a aucun fill dans les fichiers : « aucun fill » ne prouve rien
    root = _monde(tmp_path)
    _photo(root, "2025-07-31", _ms("2025-07-31", 0, 9), [(A, "BTC", 1.0), (A, "ETH", 2.0), (C, "SOL", 5.0), (D, "ETH", 1.0)])
    _photo(root, "2025-08-02", _ms("2025-08-02", 0, 9), [(A, "ETH", 2.0), (B, "BTC", 2.0), (C, "SOL", 3.0), (D, "ETH", 1.0)])
    r = PDF.executer(root, adresses={A, B, C, D})
    assert r["comptes_prouves"] == 2 and r["comptes_hors_liste"] == 1
    assert D not in {x["user"] for x in _lire_jour(root, "2025-08-01")}


def _sqd(root: Path, jour: str, fills: list[tuple], adresses=(A, B, C)) -> None:
    """Fichier SQD Portal : (compte, coin, instant, côté A/B, taille, tid, position avant), toutes places mêlées."""
    rel = f"comptes_du_labo/{jour}.parquet"
    f = root / TD.DOSSIER / SQ.SOURCE / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    lignes = [{"block_number": x[2] // 100, "block_time": x[2], "fillIndex": i, "user": x[0], "coin": x[1],
               "px": Decimal("1"), "sz": Decimal(x[4]), "side": x[3], "time": x[2], "startPosition": Decimal(x[6]),
               "dir": "Open Long", "tid": x[5]} for i, x in enumerate(fills)]
    pq.write_table(pa.Table.from_pylist(lignes, schema=SQ.SCHEMA), f)
    TD.inscrire(root, SQ.SOURCE, rel, TD.sha256_fichier(f), f.stat().st_size,
                {"jour": jour, "adresses_sha256": _liste(root, SQ.SOURCE, adresses)})


def test_fills_sqd_apres_hydromancer_place_principale_seulement(tmp_path, monkeypatch):
    # après le 17/11/2026 (fin d'Hydromancer), les fills viennent de SQD Portal : autres noms de colonnes, toutes les
    # places mêlées ; spot (@, /), HIP-3 (:) et issues HIP-4 (#) n'entrent jamais dans les positions de la place principale
    monkeypatch.setattr(PDF, "MIN_CONCORDANTS", 1)
    root = tmp_path
    _photo_mensuelle(root, "2026-11-20", [(A, "BTC", 2.0)])
    _photo_mensuelle(root, "2026-11-22", [(A, "BTC", 3.0)])
    _sqd(root, "2026-11-19", [])
    _sqd(root, "2026-11-20", [(A, "BTC", _ms("2026-11-20", 0, 0, 30), "B", "0.5", 1, "1.5"),
                              (A, "BTC", _ms("2026-11-20", 10), "B", "1", 2, "2")])
    _sqd(root, "2026-11-21", [(A, "BTC", _ms("2026-11-21", 12), "A", "0.5", 3, "3"),
                              (A, "@4", _ms("2026-11-21", 13), "A", "0.000000001", 0, "0.000000001"),
                              (A, "PURR/USDC", _ms("2026-11-21", 13), "B", "7", 4, "9"),
                              (A, "xyz:TSLA", _ms("2026-11-21", 13), "B", "1", 5, "4"),
                              (A, "#123", _ms("2026-11-21", 13), "B", "1", 6, "8")])
    _sqd(root, "2026-11-22", [(A, "BTC", _ms("2026-11-22", 0, 0, 40), "B", "0.5", 7, "2.5")])
    r = PDF.executer(root, adresses={A})
    assert r["photos_sans_heure"] == 2 and r["jours_ecrits"] == 1 and r["comptes_prouves"] == 1
    assert [(x["genre"], x["szi"]) for x in _lire_jour(root, "2026-11-21")] == [
        ("etat_00h_utc", Decimal("3")), ("apres_instant", Decimal("2.5"))]
    m = TD.manifeste(root, PDF.SOURCE)["fichiers"]["jours/2026-11-21.parquet"]
    assert m["sources_fills"] == [f"sqd_fills:comptes_du_labo/2026-11-{j}.parquet" for j in (20, 21, 22)]


def _photo_api(root: Path, etats: dict[str, tuple[int, list[tuple[str, str]]]], echecs=()) -> None:
    """Photo par l'API (photo_positions_api) : un instant PAR compte, la taille telle que l'API l'écrit ; un compte en
    échec n'y est pas."""
    import photo_positions_api as PA

    def demander(u):
        if u in echecs:
            raise OSError("coupure")
        t, pos = etats[u]
        return {"marginSummary": {"accountValue": "1"}, "time": t,
                "assetPositions": [{"type": "oneWay", "position": {"coin": c, "szi": s}} for c, s in pos]}
    debut = min(t for t, _ in etats.values()) - 1000
    PA.photo(root, set(etats) | set(echecs), demander=demander, maintenant_ms=lambda: debut, dormir=lambda s: None)


def test_photo_api_un_instant_par_compte_sert_d_ancre_de_fin(tmp_path):
    # 13/12 : sans collecte, la photo de fin vient de l'API, un compte après l'autre (~20 min) : chaque compte est
    # prouvé jusqu'à SON instant. Un seul instant pour tous rejetterait A (avec le plus tard) ou B (avec le plus tôt).
    root = tmp_path
    _photo(root, "2026-11-20", _ms("2026-11-20", 0, 9), [(A, "BTC", 1.0), (B, "ETH", 2.0), (C, "SOL", 5.0)])
    _photo_api(root, {A: (_ms("2026-11-22", 0, 1), [("BTC", "1.5")]), B: (_ms("2026-11-22", 0, 20), [("ETH", "3")])},
               echecs={C})
    _sqd(root, "2026-11-20", [])
    _sqd(root, "2026-11-21", [(A, "BTC", _ms("2026-11-21", 12), "B", "0.5", 1, "1"),
                              (B, "ETH", _ms("2026-11-21", 13), "B", "0.5", 2, "2"),
                              (C, "SOL", _ms("2026-11-21", 10), "A", "5", 5, "5")])
    _sqd(root, "2026-11-22", [(B, "ETH", _ms("2026-11-22", 0, 10), "B", "0.5", 3, "2.5"),      # avant l'instant de B
                              (A, "BTC", _ms("2026-11-22", 0, 10), "A", "1.5", 4, "1.5")])     # après celui de A
    r = PDF.executer(root, adresses={A, B, C})
    assert r["jours_ecrits"] == 1 and r["comptes_prouves"] == 2 and r["photos_api"] == 1
    # C n'a pas répondu : sa photo manque, « aucune position » ne serait pas une preuve, jamais prouvé
    assert [(x["user"], x["genre"], x["szi"]) for x in _lire_jour(root, "2026-11-21")] == [
        (A, "etat_00h_utc", Decimal("1")), (A, "apres_instant", Decimal("1.5")),
        (B, "etat_00h_utc", Decimal("2")), (B, "apres_instant", Decimal("2.5"))]
    m = TD.manifeste(root, PDF.SOURCE)["fichiers"]["jours/2026-11-21.parquet"]
    assert m["ancre_apres"]["source"] == "photo_positions_api" and m["ancre_apres"]["instant"] == "PAR_COMPTE"
    assert m["comptes_hors_photo"] == 1


def test_photo_api_sert_aussi_d_ancre_de_depart(tmp_path):
    # deux photos par l'API avec un jour manqué entre elles : B a un fill entre l'instant de A et le sien, déjà compté
    # dans SA photo de départ ; il ne doit pas être rejoué une seconde fois
    root = tmp_path
    _photo_api(root, {A: (_ms("2026-12-13", 20, 46), [("BTC", "1")]), B: (_ms("2026-12-13", 21, 5), [("ETH", "3")])})
    _photo_api(root, {A: (_ms("2026-12-15", 20, 46), [("BTC", "2")]), B: (_ms("2026-12-15", 21, 5), [("ETH", "3")])})
    _sqd(root, "2026-12-13", [(B, "ETH", _ms("2026-12-13", 20, 50), "B", "0.5", 1, "2.5")])
    _sqd(root, "2026-12-14", [(A, "BTC", _ms("2026-12-14", 9), "B", "1", 2, "1")])
    _sqd(root, "2026-12-15", [])
    r = PDF.executer(root, adresses={A, B})
    assert r["jours_ecrits"] == 1 and r["comptes_prouves"] == 2 and r["comptes_rejetes"] == 0
    assert [(x["user"], x["genre"], x["szi"]) for x in _lire_jour(root, "2026-12-14")] == [
        (A, "etat_00h_utc", Decimal("1")), (A, "apres_instant", Decimal("2")), (B, "etat_00h_utc", Decimal("3"))]


def test_photo_api_qui_passe_minuit_son_second_jour_n_est_pas_un_jour_sans_photo(tmp_path):
    # B photographié à 00:10 le 14/12 : au 00:00 UTC du 14/12, sa position n'est prouvée par rien -> pas un jour écrit
    _photo_api(tmp_path, {A: (_ms("2026-12-13", 23, 50), []), B: (_ms("2026-12-14", 0, 10), [])})
    _photo_api(tmp_path, {A: (_ms("2026-12-16", 20), []), B: (_ms("2026-12-16", 20, 5), [])})
    liste, compte = PDF.toutes_les_photos(tmp_path, {A, B}, dire=lambda s: None)
    assert compte["photos_api"] == 2
    assert [f["jours"] for f in PDF.fenetres(liste)] == [["2026-12-15"]]
