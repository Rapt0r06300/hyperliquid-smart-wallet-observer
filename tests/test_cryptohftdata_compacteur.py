"""Compaction sans perte CryptoHFTData : identique au brut, brut retire seulement apres relecture, rien de casse."""
from __future__ import annotations

import gzip
import io
import json
import sys
import zipfile
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import cryptohftdata_compacteur as M  # noqa: E402
import telecharger_cryptohftdata_max as X  # noqa: E402

MARCHE, TYPE, JOUR = "hyperliquid_futures", "trades", "2026-11-29"


def _octets_d_une_heure(cle: str, *, colonne_en_plus: bool = False) -> bytes | None:
    _m, jour, heure, reste = cle.split("/")
    symbole = reste[: -len("_trades.parquet")]
    h = int(heure)
    if h == 13:
        return None                                               # heure absente chez le site
    n = 150 + 7 * h
    base = int(datetime.fromisoformat(f"{jour}T00:00:00+00:00").timestamp() * 1000) + h * 3_600_000
    t = pa.table({
        "received_time": pa.array([(base + i * 997) * 1_000_000 + i for i in range(n)], pa.int64()),
        "event_time": pa.array([base + i * 997 for i in range(n)], pa.int64()),
        "symbol": pa.array([symbole] * n, pa.string()),
        "price": pa.array([f"{60000 + (i * 37) % 500}.{i % 10}" for i in range(n)], pa.string()),
        "quantity": pa.array([None if i % 11 == 0 else f"0.{i:04d}" for i in range(n)], pa.string()),
        "is_buyer_maker": pa.array([i % 3 == 0 for i in range(n)], pa.bool_()),
    })
    if colonne_en_plus and h == 5:
        t = t.append_column("nouvelle", pa.array([1] * n, pa.int64()))
    buf = io.BytesIO()
    pq.write_table(t, buf, compression="snappy")
    octets = buf.getvalue()
    if h == 7:                                                    # objet ancien : Parquet dans du zstd
        sortie = pa.BufferOutputStream()                          # (un BytesIO serait referme par pyarrow)
        with pa.CompressedOutputStream(sortie, "zstd") as z:
            z.write(octets)
        octets = sortie.getvalue().to_pybytes()
    return octets


def _jour(root: Path, lire=None, jour: str = JOUR) -> Path:
    ligne = X.ecrire_jour(root / M.BRUT, MARCHE, TYPE, jour, ["BTC", "xyz:TSLA"], lire or _octets_d_une_heure,
                          en_parallele=2)
    return root / M.BRUT / ligne["zip"]


def test_un_jour_compacte_redonne_exactement_le_brut_et_le_brut_n_est_retire_qu_apres(tmp_path):
    zip_brut = _jour(tmp_path)
    avant = M.charger(tmp_path, MARCHE, TYPE)
    assert avant.num_rows == 2 * sum(150 + 7 * h for h in range(24) if h != 13)
    r = M.compacter_zip(zip_brut, tmp_path)
    ligne = r["index"]
    assert ligne["verdict"] == "COMPACTE" and ligne["verifie"] and ligne["brut_retire"], ligne
    assert not zip_brut.exists() and M.chemin_compacte(tmp_path, MARCHE, TYPE, JOUR).is_file()
    assert r["certification"]["verdict"] == "CERTIFIE_EXTERNE" and r["certification"]["jamais_safe"] is True
    apres = M.charger(tmp_path, MARCHE, TYPE)
    assert M.tables_identiques(avant, apres)                      # memes lignes, memes colonnes, meme ordre
    manifeste = json.loads(gzip.decompress(M.chemin_manifeste(tmp_path, MARCHE, TYPE, JOUR).read_bytes()))
    assert manifeste["zip_sha256"] == ligne["zip_sha256"] and len(manifeste["manifeste_d_origine"]["fichiers"]) == 46
    assert manifeste["palier"] == "EXTERNE" and manifeste["jamais_safe"] is True
    tsla = M.charger(tmp_path, MARCHE, TYPE, symboles=["xyz:TSLA"], colonnes=["symbol", "price", "heure_fichier"])
    assert set(tsla.column("symbol").to_pylist()) == {"xyz:TSLA"} and tsla.num_rows == avant.num_rows // 2
    assert not list(tmp_path.rglob("*.tmp*"))


def test_une_perte_a_la_relecture_ne_retire_rien_et_ne_garde_rien(tmp_path, monkeypatch):
    zip_brut = _jour(tmp_path)
    octets = zip_brut.read_bytes()
    monkeypatch.setattr(M, "tables_identiques", lambda a, b: False)
    r = M.compacter_zip(zip_brut, tmp_path)
    assert r["index"]["verdict"] == "PERTE_DETECTEE_RIEN_RETIRE"
    assert zip_brut.read_bytes() == octets and not M.chemin_compacte(tmp_path, MARCHE, TYPE, JOUR).exists()
    assert not list(tmp_path.rglob("*.tmp*"))


def test_un_fichier_a_l_empreinte_fausse_n_est_jamais_compacte(tmp_path):
    zip_brut = _jour(tmp_path)
    abime = zip_brut.with_name("abime.zip")
    with zipfile.ZipFile(zip_brut) as src, zipfile.ZipFile(abime, "w", zipfile.ZIP_STORED) as dst:
        for info in src.infolist():
            octets = src.read(info.filename)
            if info.filename.startswith("04/BTC"):
                octets = octets + b"x"                            # le manifeste garde l'ancienne empreinte
            dst.writestr(info.filename, octets)
    abime.replace(zip_brut)
    octets = zip_brut.read_bytes()
    r = M.compacter_zip(zip_brut, tmp_path)
    assert r["index"]["verdict"] == "NON_COMPACTE" and "INTEGRITE" in r["index"]["raison"]
    assert zip_brut.read_bytes() == octets and not M.chemin_compacte(tmp_path, MARCHE, TYPE, JOUR).exists()


def test_un_jour_incomplet_est_laisse_au_telechargeur(tmp_path, monkeypatch):
    monkeypatch.setattr(X.time, "sleep", lambda _s: None)

    def en_panne(cle):
        if "/03/" in cle:
            raise TimeoutError("lent")
        return _octets_d_une_heure(cle)

    zip_brut = _jour(tmp_path, en_panne)
    r = M.compacter_zip(zip_brut, tmp_path)
    assert r["index"]["verdict"] == "NON_COMPACTE" and "INCOMPLET" in r["index"]["raison"] and r["certification"] == {}
    assert zip_brut.exists() and not M.chemin_compacte(tmp_path, MARCHE, TYPE, JOUR).exists()


def test_si_le_parquet_n_est_pas_plus_petit_le_brut_est_garde(tmp_path, monkeypatch):
    zip_brut = _jour(tmp_path)
    monkeypatch.setattr(M, "_plus_petit", lambda a, b: False)
    r = M.compacter_zip(zip_brut, tmp_path)
    assert r["index"]["verdict"] == "BRUT_PLUS_PETIT" and r["index"]["verifie"] is True
    assert zip_brut.exists() and not M.chemin_compacte(tmp_path, MARCHE, TYPE, JOUR).exists()
    assert not list(tmp_path.rglob("*.tmp*"))


def test_des_schemas_differents_gardent_le_brut(tmp_path):
    zip_brut = _jour(tmp_path, lambda c: _octets_d_une_heure(c, colonne_en_plus=True))
    r = M.compacter_zip(zip_brut, tmp_path)
    assert r["index"]["verdict"] == "NON_COMPACTE" and "SCHEMAS_VARIES" in r["index"]["raison"]
    assert zip_brut.exists()


def test_un_brut_reste_apres_un_arret_n_est_retire_que_s_il_correspond(tmp_path):
    zip_brut = _jour(tmp_path)
    assert M.compacter_zip(zip_brut, tmp_path, retirer_brut=False)["index"]["verdict"] == "COMPACTE"
    assert zip_brut.exists()
    copie = zip_brut.read_bytes()
    zip_brut.write_bytes(copie + b"\x00")                        # plus le meme ZIP : jamais retire
    assert M.retirer_bruts_deja_compactes(tmp_path) == 0 and zip_brut.exists()
    zip_brut.write_bytes(copie)
    assert M.retirer_bruts_deja_compactes(tmp_path) == 1 and not zip_brut.exists()


def test_le_telechargeur_ne_retelecharge_jamais_un_jour_compacte(tmp_path):
    p = M.chemin_compacte(tmp_path, MARCHE, TYPE, JOUR)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"PAR1")
    cat = {MARCHE: {TYPE: ["BTC"]}}
    plan = X.plan_des_jours(cat, {f"{MARCHE}|BTC": ["2026-11-28", JOUR]}, X.dt.date(2026, 11, 28),
                            X.dt.date(2026, 11, 29), tmp_path / M.BRUT)
    assert [j for _, _, j, _ in plan] == ["2026-11-28"]


def test_le_telechargeur_ne_retelecharge_jamais_un_jour_compacte_parti_au_depot_prive(tmp_path, monkeypatch):
    """17/12/2026 : une fois envoye au depot prive puis retire du PC (« pas de donnees a la fin sauf sur github »), un
    jour compacte n'est plus sur le disque ; il reste fait (il revient par coffre_en_ligne.ramener) : jamais redemande."""
    import presence_en_ligne as PEL

    vus = []

    def en_ligne(root, dossier, suffixe):
        vus.append((Path(root), Path(dossier), suffixe))
        return {JOUR} if Path(dossier) == Path(root) / M.CERTIFIE / MARCHE / TYPE and suffixe == ".parquet" else set()

    monkeypatch.setattr(PEL, "noms_en_ligne", en_ligne)
    cat = {MARCHE: {TYPE: ["BTC"]}}
    plan = X.plan_des_jours(cat, {f"{MARCHE}|BTC": ["2026-11-28", JOUR]}, X.dt.date(2026, 11, 28),
                            X.dt.date(2026, 11, 29), tmp_path / M.BRUT)
    assert [j for _, _, j, _ in plan] == ["2026-11-28"] and vus and vus[0][0] == tmp_path


def test_les_horodatages_sont_ramenes_en_millisecondes():
    ms = 1_795_000_000_123
    assert list(M.en_millisecondes([ms // 1000, ms, ms * 1000, ms * 1_000_000])) == [ms // 1000 * 1000, ms, ms, ms]


def test_la_compression_de_tous_les_jours_tient_son_index_et_sa_certification(tmp_path, capsys):
    _jour(tmp_path)
    _jour(tmp_path, jour="2026-11-28")
    assert M.main(["--root", str(tmp_path), "--travailleurs", "1"]) == 0
    lignes = [json.loads(x) for x in (tmp_path / M.CERTIFIE / M.INDEX).read_text(encoding="utf-8").splitlines()]
    assert sorted(x["jour"] for x in lignes) == ["2026-11-28", JOUR] and all(x["verdict"] == "COMPACTE" for x in lignes)
    certif = (tmp_path / M.BRUT / "CERTIFICATION_EXTERNE.ndjson").read_text(encoding="utf-8").splitlines()
    assert len(certif) == 2 and "COMPRESSION TERMINEE" in capsys.readouterr().out
    assert not list((tmp_path / M.BRUT).rglob("*.zip")) and not (tmp_path / M.CERTIFIE / M.VERROU).exists()
    with pytest.raises(FileNotFoundError):
        (tmp_path / M.BRUT / MARCHE / TYPE / f"{JOUR}.zip").read_bytes()


def test_le_nom_reel_et_le_nom_du_site_donnent_les_memes_lignes(tmp_path):
    """La liste du site ecrit KPEPE, les donnees portent kPEPE (vrai nom Hyperliquid) : meme resultat, brut ou compacte."""
    def lire(cle):
        return _octets_d_une_heure(cle.replace("KPEPE", "kPEPE"))

    ligne = X.ecrire_jour(tmp_path / M.BRUT, MARCHE, TYPE, JOUR, ["KPEPE", "BTC"], lire, en_parallele=2)
    zip_brut = tmp_path / M.BRUT / ligne["zip"]
    brut_reel = M.charger(tmp_path, MARCHE, TYPE, symboles=["kPEPE"])
    brut_site = M.charger(tmp_path, MARCHE, TYPE, symboles=["KPEPE"])
    assert brut_reel.num_rows > 0 and set(brut_reel.column("symbol").to_pylist()) == {"kPEPE"}
    assert M.tables_identiques(brut_reel, brut_site)
    r = M.compacter_zip(zip_brut, tmp_path)
    assert r["index"]["verdict"] == "COMPACTE" and r["certification"]["verdict"] == "CERTIFIE_EXTERNE"
    assert M.tables_identiques(M.charger(tmp_path, MARCHE, TYPE, symboles=["KPEPE"]), brut_reel)
    assert M.tables_identiques(M.charger(tmp_path, MARCHE, TYPE, symboles=["kpepe"]), brut_reel)
    assert M.charger(tmp_path, MARCHE, TYPE, symboles=["ETH"]) is None


def test_un_jour_deja_juge_n_est_pas_refait_tant_que_son_original_ne_change_pas(tmp_path, capsys):
    zip_brut = _jour(tmp_path)
    index = tmp_path / M.CERTIFIE / M.INDEX
    index.parent.mkdir(parents=True, exist_ok=True)
    rel = zip_brut.relative_to(tmp_path / M.BRUT).as_posix()
    index.write_text(json.dumps({"zip": rel, "verdict": "BRUT_PLUS_PETIT", "octets_zip": zip_brut.stat().st_size,
                                 "config": M.CONFIG}) + chr(10),
                     encoding="utf-8")
    assert M.main(["--root", str(tmp_path), "--travailleurs", "1"]) == 0
    assert len(index.read_text(encoding="utf-8").splitlines()) == 1          # rien refait
    assert zip_brut.exists() and not M.chemin_compacte(tmp_path, MARCHE, TYPE, JOUR).exists()
    index.write_text(json.dumps({"zip": rel, "verdict": "BRUT_PLUS_PETIT", "octets_zip": 1, "config": M.CONFIG})
                     + chr(10), encoding="utf-8")
    assert M.main(["--root", str(tmp_path), "--travailleurs", "1"]) == 0     # taille differente : on retente
    assert M.chemin_compacte(tmp_path, MARCHE, TYPE, JOUR).exists() and not zip_brut.exists()


def test_un_jugement_fait_avec_un_autre_reglage_est_retente(tmp_path):
    zip_brut = _jour(tmp_path)
    index = tmp_path / M.CERTIFIE / M.INDEX
    index.parent.mkdir(parents=True, exist_ok=True)
    rel = zip_brut.relative_to(tmp_path / M.BRUT).as_posix()
    index.write_text(json.dumps({"zip": rel, "verdict": "BRUT_PLUS_PETIT", "octets_zip": zip_brut.stat().st_size,
                                 "config": "v1"}) + chr(10), encoding="utf-8")
    assert M.main(["--root", str(tmp_path), "--travailleurs", "1"]) == 0
    assert M.chemin_compacte(tmp_path, MARCHE, TYPE, JOUR).exists() and not zip_brut.exists()
    derniere = json.loads(index.read_text(encoding="utf-8").splitlines()[-1])
    assert derniere["config"] == M.CONFIG and derniere["couverture"]["symboles_24h_sur_24"] == 0
    assert derniere["couverture"]["heures_absentes_chez_le_site"] == 2


def test_l_ancien_rangement_va_dans_le_coffre_sans_jamais_rien_ecraser(tmp_path):
    ancien, neuf = tmp_path / M.ANCIEN_CERTIFIE / MARCHE / TYPE, tmp_path / M.CERTIFIE / MARCHE / TYPE
    ancien.mkdir(parents=True)
    neuf.mkdir(parents=True)
    (ancien / f"{JOUR}.parquet").write_bytes(b"PAR1-a")
    (ancien / "2026-11-28.parquet").write_bytes(b"PAR1-b")
    (ancien / "2026-11-27.parquet").write_bytes(b"PAR1-c-ancien")
    (ancien / "2026-11-26.123.tmp.parquet").write_bytes(b"x")
    (neuf / "2026-11-28.parquet").write_bytes(b"PAR1-b")
    (neuf / "2026-11-27.parquet").write_bytes(b"PAR1-c-neuf")
    (tmp_path / M.ANCIEN_CERTIFIE / M.INDEX).write_text('{"l": 1}' + chr(10) + '{"l": 2}' + chr(10), encoding="utf-8")
    (tmp_path / M.CERTIFIE / M.INDEX).write_text('{"l": 2}' + chr(10) + '{"l": 3}' + chr(10), encoding="utf-8")
    assert M.ranger_dans_le_coffre(tmp_path) == 1
    assert (neuf / f"{JOUR}.parquet").read_bytes() == b"PAR1-a" and not (ancien / f"{JOUR}.parquet").exists()
    assert not (ancien / "2026-11-28.parquet").exists()                       # copie identique : l'ancienne retiree
    assert (ancien / "2026-11-27.parquet").read_bytes() == b"PAR1-c-ancien"   # differente : jamais ecrasee
    assert (neuf / "2026-11-27.parquet").read_bytes() == b"PAR1-c-neuf"
    assert (tmp_path / M.CERTIFIE / M.INDEX).read_text(encoding="utf-8").splitlines() == ['{"l": 2}', '{"l": 3}', '{"l": 1}']
    assert (ancien / "2026-11-26.123.tmp.parquet").exists()                    # temporaire : jamais deplace


def test_l_index_externe_du_coffre_dit_ce_qui_est_compacte_et_brut_et_le_lecteur(tmp_path):
    zip_brut = _jour(tmp_path)
    _jour(tmp_path, jour="2026-11-28")
    assert M.compacter_zip(zip_brut, tmp_path)["index"]["verdict"] == "COMPACTE"
    r = M.ecrire_index_externe(tmp_path)
    s = r["sources"]["cryptohftdata"]
    jeu = s["jeux"][f"{MARCHE}/{TYPE}"]
    assert (jeu["jours_compactes"], jeu["jours_bruts"]) == (1, 1)
    assert (jeu["premier_jour"], jeu["dernier_jour"]) == ("2026-11-28", JOUR)
    assert r["jamais_safe"] is True and "charger(" in s["lecteur"]
    assert json.loads((tmp_path / M.INDEX_EXTERNE).read_text(encoding="utf-8")) == r
