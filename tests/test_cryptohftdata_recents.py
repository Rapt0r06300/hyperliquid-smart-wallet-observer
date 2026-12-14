"""CryptoHFTData sans clé : jours qui manquent au labo (carnets, trades, prix de marque, intérêt ouvert)."""
from __future__ import annotations

import datetime as dt
import io
import json
import sys
import zipfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RACINE / "src"), str(RACINE / "tools")]

import coffre_externe_telechargements as CE  # noqa: E402
import cryptohftdata_compacteur as COMP  # noqa: E402
import cryptohftdata_recents as CR  # noqa: E402
import telecharger_donnees as TD  # noqa: E402
from cryptohftdata_reseau import ErreurFichier  # noqa: E402

CATALOGUE = {"orderbook": ["BTC", "XYZ:NVDA", "KPEPE", "ETH"], "trades": ["BTC", "XYZ:NVDA", "KPEPE", "ETH"],
             "mark_price": ["BTC", "XYZ:NVDA", "KPEPE", "ETH"], "open_interest": ["BTC", "XYZ:NVDA", "KPEPE", "ETH"]}
MIDI = dt.datetime(2026, 12, 13, 12, 0, tzinfo=dt.timezone.utc)


def _racine(tmp_path: Path, coins=("BTC", "xyz:NVDA", "kPEPE", "@107")) -> Path:
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "copy_vault_coins.json").write_text(json.dumps({"coins": list(coins)}), encoding="utf-8")
    return tmp_path


def _lecteur(appels: list[str], *, contenu=b"PAR1-donnees", absent=lambda cle: False, erreur=lambda cle: False):
    def lire(cle: str):
        appels.append(cle)
        if erreur(cle):
            raise ErreurFichier(f"{cle} : HTTP 500")
        return None if absent(cle) else contenu + cle.encode()
    return lire


def _tout_couvert(*jours: str) -> dict[str, set[str]]:
    return {b: set(jours) for b in ("carnets_l2", "trades_marche", "contexte_actif")}


def test_plan_jours_recents_d_abord_seulement_les_trous_et_tout_apres_l_arret_de_la_collecte(tmp_path):
    root = _racine(tmp_path)
    couverts = {"carnets_l2": {"2026-12-11", "2026-12-12"}, "trades_marche": {"2026-12-10", "2026-12-11", "2026-12-12"},
                "contexte_actif": {"2026-12-09", "2026-12-10", "2026-12-11", "2026-12-12"}}
    plan = CR.plan(root, debut="2026-12-09", maintenant=dt.datetime(2026, 12, 14, 3, 0, tzinfo=dt.timezone.utc),
                   couverts=couverts, types=CATALOGUE)
    # le 13/12 (collecte arrêtée en cours de journée) est TOUJOURS demandé ; ensuite les seuls trous, récents d'abord.
    # 14/12 : et les prix de marque depuis le 3/12 (juges du portage, voir JUGES_EXTERNES), même couverts par le coffre.
    assert plan == [("2026-12-13", "orderbook"), ("2026-12-13", "trades"), ("2026-12-13", "mark_price"),
                    ("2026-12-13", "open_interest"), ("2026-12-12", "mark_price"), ("2026-12-11", "mark_price"),
                    ("2026-12-10", "orderbook"), ("2026-12-10", "mark_price"), ("2026-12-09", "orderbook"),
                    ("2026-12-09", "trades"), ("2026-12-09", "mark_price")]


def test_un_jour_n_est_demande_que_publie_en_entier(tmp_path):
    root = _racine(tmp_path)
    tot = CR.plan(root, debut="2026-12-12", maintenant=dt.datetime(2026, 12, 14, 1, 0, tzinfo=dt.timezone.utc),
                  couverts=_tout_couvert(), types={"orderbook": ["BTC"]})
    assert tot == [("2026-12-12", "orderbook")]               # le 13/12 n'est pas fini d'être publié à 01:00
    tard = CR.plan(root, debut="2026-12-12", maintenant=dt.datetime(2026, 12, 14, 2, 30, tzinfo=dt.timezone.utc),
                   couverts=_tout_couvert(), types={"orderbook": ["BTC"]})
    assert tard[0] == ("2026-12-13", "orderbook")


def test_coins_du_labo_ramenes_au_nom_du_catalogue(tmp_path):
    root = _racine(tmp_path)
    coins, hors = CR.symboles(root, "2026-12-12", CATALOGUE["orderbook"])
    assert coins == ["BTC", "KPEPE", "XYZ:NVDA"]               # casse du catalogue ; spot « @107 » écarté
    assert hors == ["@107"]


def test_jour_ecrit_en_zip_verifie_et_inscrit_valide(tmp_path):
    root = _racine(tmp_path)
    appels: list[str] = []
    r = CR.executer(root, lire=_lecteur(appels, absent=lambda c: "/03/" in c), catalogue={"orderbook": CATALOGUE["orderbook"]},
                    couverts=_tout_couvert(), debut="2026-12-12", maintenant=MIDI)
    assert r["jours_ecrits"] == 1 and r["a_reparer"] == 0
    assert len(appels) == 3 * 24
    rel = "hyperliquid_futures/orderbook/2026-12-12.zip"
    m = TD.manifeste(root, CR.SOURCE)["fichiers"][rel]
    assert m["statut"] == "EXTERNAL_VALIDATED" and m["jour"] == "2026-12-12" and m["symboles"] == 3
    assert m["fichiers_horaires"] == 3 * 23 and m["heures_absentes"] == 3
    with zipfile.ZipFile(root / TD.DOSSIER / CR.SOURCE / rel) as z:
        assert json.loads(z.read("MANIFESTE.json"))["jour"] == "2026-12-12"
    assert m["sha256"] == TD.sha256_fichier(root / TD.DOSSIER / CR.SOURCE / rel)
    r2 = CR.executer(root, lire=_lecteur(appels), catalogue={"orderbook": CATALOGUE["orderbook"]},
                     couverts=_tout_couvert(), debut="2026-12-12", maintenant=MIDI)
    assert r2["deja_faits"] == 1 and len(appels) == 3 * 24      # rien de redemandé


def test_heures_en_erreur_non_inscrites_puis_seules_elles_sont_redemandees(tmp_path):
    root = _racine(tmp_path)
    appels: list[str] = []
    cat = {"orderbook": ["BTC"]}
    r = CR.executer(root, lire=_lecteur(appels, erreur=lambda c: "/05/" in c), catalogue=cat,
                    couverts=_tout_couvert(), debut="2026-12-12", maintenant=MIDI)
    assert r["a_reparer"] == 1 and r["jours_ecrits"] == 0
    assert "hyperliquid_futures/orderbook/2026-12-12.zip" not in TD.manifeste(root, CR.SOURCE)["fichiers"]
    appels.clear()
    r2 = CR.executer(root, lire=_lecteur(appels), catalogue=cat, couverts=_tout_couvert(),
                     debut="2026-12-12", maintenant=MIDI)
    assert r2["jours_ecrits"] == 1 and appels == ["hyperliquid_futures/2026-12-12/05/BTC_orderbook.parquet"]


def test_jour_vide_mis_de_cote_et_redemande(tmp_path):
    root = _racine(tmp_path)
    appels: list[str] = []
    cat = {"orderbook": ["BTC"]}
    r = CR.executer(root, lire=_lecteur(appels, absent=lambda c: True), catalogue=cat,
                    couverts=_tout_couvert(), debut="2026-12-12", maintenant=MIDI)
    assert r["vides"] == 1 and r["jours_ecrits"] == 0
    dossier = root / TD.DOSSIER / CR.SOURCE / "hyperliquid_futures" / "orderbook"
    assert not (dossier / "2026-12-12.zip").exists() and len(list(dossier.glob("2026-12-12.vide.*.zip"))) == 1
    appels.clear()
    r2 = CR.executer(root, lire=_lecteur(appels), catalogue=cat, couverts=_tout_couvert(),
                     debut="2026-12-12", maintenant=MIDI)
    assert r2["jours_ecrits"] == 1 and len(appels) == 24


def test_contenu_qui_n_est_pas_un_fichier_de_donnees_rejete(tmp_path):
    root = _racine(tmp_path)
    r = CR.executer(root, lire=_lecteur([], contenu=b"<html>erreur"), catalogue={"orderbook": ["BTC"]},
                    couverts=_tout_couvert(), debut="2026-12-12", maintenant=MIDI)
    assert r["rejetes"] == 1
    man = TD.manifeste(root, CR.SOURCE)["fichiers"]
    rej = {k: v for k, v in man.items() if k.startswith("hyperliquid_futures/orderbook/2026-12-12.rejete.")}
    assert len(rej) == 1 and all(v["statut"] == "EXTERNAL_REJECTED" and v["motifs"] for v in rej.values())
    # mis de côté : le lancement suivant repart de zéro (jamais de page d'erreur reprise comme donnée)
    assert not (root / TD.DOSSIER / CR.SOURCE / "hyperliquid_futures/orderbook/2026-12-12.zip").exists()


def test_budget_de_temps_arrete_proprement_entre_deux_jours(tmp_path):
    root = _racine(tmp_path)
    temps = iter([0.0, 10.0, 99_999.0, 99_999.0, 99_999.0])
    r = CR.executer(root, lire=_lecteur([]), catalogue={"orderbook": ["BTC"]}, couverts=_tout_couvert(),
                    debut="2026-12-11", maintenant=MIDI, budget_s=60.0, horloge=lambda: next(temps))
    assert r["jours_ecrits"] == 1 and "budget" in r["arret"]


def test_rythme_public_une_demande_par_pause(tmp_path):
    instants: list[float] = []
    horloge = [0.0]

    def dormir(s: float) -> None:
        horloge[0] += s

    lire = CR.au_rythme(lambda cle: instants.append(horloge[0]) or b"PAR1", pause_s=1.05,
                        horloge=lambda: horloge[0], dormir=dormir)
    for k in range(3):
        lire(str(k))
    assert instants == pytest.approx([0.0, 1.05, 2.10])


def test_job_cryptohftdata_de_telecharger_donnees(tmp_path, monkeypatch):
    monkeypatch.setattr(TD, "_priorite_basse", lambda: None)
    vus = {}
    monkeypatch.setattr(CR, "executer", lambda root, **k: vus.update(k) or {"jours_ecrits": 0})
    assert TD.main(["--racine", str(tmp_path), "--jobs", "cryptohftdata", "--max-heures-chd", "2"]) == 0
    assert vus["budget_s"] == 2 * 3600


# --------------------------------------------------------------------------- 13/12 : compacter dès le téléchargement
# Florent (13/12) : « il faut tout avoir, il faut les compresser en amont ». Chaque jour validé est compacté SANS PERTE
# dans le tiroir EXTERNE du coffre (même chemin et même lecteur que les jours de l'outil avec clé), relu identique fichier
# par fichier ; le ZIP n'est retiré qu'ensuite (règle du compacteur validée par Florent le 1/12).

def _vrai_horaire(cle: str) -> bytes:
    """Un vrai Parquet horaire du site : nom RÉEL du symbole dans les données, instants dans l'heure du fichier."""
    _, jour, heure, nom = cle.split("/")
    coin = nom.rsplit("_", 1)[0]
    reel = {"XYZ:NVDA": "xyz:NVDA", "KPEPE": "kPEPE"}.get(coin, coin)
    h0 = int(dt.datetime.fromisoformat(f"{jour}T{heure}:00:00+00:00").timestamp() * 1000)
    t = pa.table({"received_time": pa.array([h0 + 10, h0 + 20, h0 + 30], pa.int64()), "symbol": [reel] * 3,
                  "side": ["bid", "ask", "bid"], "price": ["101.5", "101.60", f"{int(heure)}.25"],
                  "quantity": ["0.10", "2", "3.000"]})
    out = io.BytesIO()
    pq.write_table(t, out, compression="zstd")
    return out.getvalue()


def test_jour_valide_compacte_au_coffre_relu_identique_zip_retire_et_plus_redemande(tmp_path):
    root = _racine(tmp_path)
    appels: list[str] = []

    def lire(cle: str):
        appels.append(cle)
        return _vrai_horaire(cle)

    cat = {"orderbook": CATALOGUE["orderbook"]}
    r = CR.executer(root, lire=lire, catalogue=cat, couverts=_tout_couvert(), debut="2026-12-12", maintenant=MIDI)
    assert r["jours_ecrits"] == 1 and r["compactes"] == 1 and r["octets_gagnes"] > 0
    rel = "hyperliquid_futures/orderbook/2026-12-12.zip"
    assert not (root / TD.DOSSIER / CR.SOURCE / rel).exists()          # retiré SEULEMENT après relecture identique
    cible = COMP.chemin_compacte(root, "hyperliquid_futures", "orderbook", "2026-12-12")
    m = TD.manifeste(root, CR.SOURCE)["fichiers"][rel]
    assert m["statut"] == CR.COMPACTE_AU_COFFRE
    assert m["parquet"] == cible.relative_to(root).as_posix() and m["parquet_sha256"] == TD.sha256_fichier(cible)
    assert m["sha256"]                                                    # empreinte du ZIP d'origine gardée
    lignes = [json.loads(x) for x in (root / COMP.CERTIFIE / COMP.INDEX).read_text(encoding="utf-8").splitlines()]
    assert lignes[-1]["verdict"] == "COMPACTE" and lignes[-1]["zip"] == f"{CR.SOURCE}/{rel}"
    assert lignes[-1]["verifie"] is True
    # 13/12 : les carnets restent au niveau choisi par le compacteur (15) ; 19 y coûte ~2 h de calcul par jour réel
    # (mesuré sur le 10/12), plus que les 72 min du téléchargement : les zips s'empileraient sur le disque
    assert lignes[-1]["niveau_zstd"] == COMP.NIVEAUX["orderbook"] == 15
    # le labo relit EXACTEMENT les fichiers horaires d'origine (ordre symbole puis heure, + heure du fichier)
    attendu = pa.concat_tables([
        pq.read_table(io.BytesIO(_vrai_horaire(f"hyperliquid_futures/2026-12-12/{h:02d}/{c}_orderbook.parquet")))
        .append_column(COMP.COLONNE_HEURE, pa.array([h] * 3, pa.int8())).replace_schema_metadata(None)
        for c in ("BTC", "KPEPE", "XYZ:NVDA") for h in range(24)])
    lu = COMP.charger(root, "hyperliquid_futures", "orderbook")
    assert lu.num_rows == 3 * 24 * 3
    assert lu.equals(attendu)
    # relancé : jour déjà au coffre, rien de redemandé au site
    n = len(appels)
    r2 = CR.executer(root, lire=lire, catalogue=cat, couverts=_tout_couvert(), debut="2026-12-12", maintenant=MIDI)
    assert r2["deja_faits"] == 1 and len(appels) == n


def test_compaction_impossible_le_zip_reste_intact_et_valide(tmp_path):
    root = _racine(tmp_path)
    r = CR.executer(root, lire=_lecteur([]), catalogue={"orderbook": ["BTC"]}, couverts=_tout_couvert(),
                    debut="2026-12-12", maintenant=MIDI)                  # contenu qui n'est pas un vrai Parquet
    assert r["jours_ecrits"] == 1 and r["compactes"] == 0 and r["non_compactes"] == 1
    rel = "hyperliquid_futures/orderbook/2026-12-12.zip"
    assert (root / TD.DOSSIER / CR.SOURCE / rel).is_file()
    m = TD.manifeste(root, CR.SOURCE)["fichiers"][rel]
    assert m["statut"] == "EXTERNAL_VALIDATED" and m["sha256"] == TD.sha256_fichier(root / TD.DOSSIER / CR.SOURCE / rel)
    assert not COMP.chemin_compacte(root, "hyperliquid_futures", "orderbook", "2026-12-12").exists()


def test_admission_compte_les_jours_deja_compactes_au_coffre_a_part(tmp_path):
    root = _racine(tmp_path)
    CR.executer(root, lire=_vrai_horaire, catalogue={"orderbook": ["BTC"]}, couverts=_tout_couvert(),
                debut="2026-12-12", maintenant=MIDI)
    c, _ = CE.admettre_source(root, CR.SOURCE, TD.DOSSIER / CR.SOURCE)
    assert c["DEJA_AU_COFFRE"] == 1 and c["REJETE_A_LA_SOURCE"] == 0 and c["REFUSE"] == 0


# --------------------------------------------------------------------------- 13/12 23:20 : arrêt en pleine compaction
# Mesuré sur le vrai 10/12 (3 141 Mo) : le fil de compaction a relu le Parquet identique et retiré le ZIP ; l'inscription
# (index du coffre, manifeste du transit) n'arrive qu'au tour suivant de la boucle, après le jour suivant (~75 min). Un
# arrêt dans cet intervalle laissait un jour vérifié INVISIBLE au labo (pas de ligne d'index) et jamais redemandé.

def _jour_valide_non_compacte(root: Path) -> str:
    CR.executer(root, lire=_vrai_horaire, catalogue={"orderbook": ["BTC"]}, couverts=_tout_couvert(),
                debut="2026-12-12", maintenant=MIDI, compacter=False)
    return "hyperliquid_futures/orderbook/2026-12-12.zip"


def _lignes_index(root: Path) -> list[dict]:
    p = root / COMP.CERTIFIE / COMP.INDEX
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []


def _jamais(*_a, **_k):
    raise AssertionError("rien à recompacter ni à redemander")


def test_arret_entre_la_compaction_relue_identique_et_l_inscription_repris_au_relancement(tmp_path, monkeypatch):
    root = _racine(tmp_path)
    rel = _jour_valide_non_compacte(root)
    zip_ = root / TD.DOSSIER / CR.SOURCE / rel
    sha_zip = TD.sha256_fichier(zip_)
    COMP.compacter_zip(zip_, root, etiquette=f"{CR.SOURCE}/{rel}")       # relu identique, ZIP retiré...
    assert not zip_.exists() and _lignes_index(root) == []               # ... puis arrêt avant l'inscription
    monkeypatch.setattr(COMP, "compacter_zip", _jamais)
    r = CR.executer(root, lire=_jamais, catalogue={"orderbook": ["BTC"]}, couverts=_tout_couvert(),
                    debut="2026-12-12", maintenant=MIDI)
    assert r["reprises"] == 1 and r["reprises_refusees"] == 0
    cible = COMP.chemin_compacte(root, "hyperliquid_futures", "orderbook", "2026-12-12")
    m = TD.manifeste(root, CR.SOURCE)["fichiers"][rel]
    assert m["statut"] == CR.COMPACTE_AU_COFFRE and m["sha256"] == sha_zip
    assert m["parquet_sha256"] == TD.sha256_fichier(cible)
    lignes = [x for x in _lignes_index(root) if x.get("jour") == "2026-12-12"]
    assert len(lignes) == 1 and lignes[0]["verdict"] == "COMPACTE" and lignes[0]["zip_sha256"] == sha_zip
    assert lignes[0]["verifie"] is True and lignes[0]["reprise"]
    assert lignes[0]["lignes"] == pq.ParquetFile(cible).metadata.num_rows == 3 * 24
    certif = (root / COMP.BRUT / "CERTIFICATION_EXTERNE.ndjson").read_text(encoding="utf-8")
    assert sha_zip in certif                                             # la certification EXTERNE aussi
    assert COMP.charger(root, "hyperliquid_futures", "orderbook").num_rows == 3 * 24


def test_arret_apres_l_inscription_ni_doublon_d_index_ni_zip_oublie(tmp_path, monkeypatch):
    root = _racine(tmp_path)
    rel = _jour_valide_non_compacte(root)
    zip_ = root / TD.DOSSIER / CR.SOURCE / rel
    COMP.consigner(root, COMP.compacter_zip(zip_, root, etiquette=f"{CR.SOURCE}/{rel}", retirer_brut=False))
    assert zip_.is_file() and len(_lignes_index(root)) == 1              # inscrit, puis arrêt avant le manifeste
    monkeypatch.setattr(COMP, "compacter_zip", _jamais)
    r = CR.executer(root, lire=_jamais, catalogue={"orderbook": ["BTC"]}, couverts=_tout_couvert(),
                    debut="2026-12-12", maintenant=MIDI)
    assert r["reprises"] == 1
    assert len(_lignes_index(root)) == 1
    assert TD.manifeste(root, CR.SOURCE)["fichiers"][rel]["statut"] == CR.COMPACTE_AU_COFFRE
    assert not zip_.exists()                                             # même empreinte que le manifeste du Parquet


def test_le_zip_n_est_retire_qu_apres_l_inscription(tmp_path, monkeypatch):
    root = _racine(tmp_path)
    rel = "hyperliquid_futures/orderbook/2026-12-12.zip"
    present_a_l_inscription: list[bool] = []
    vrai = COMP.consigner

    def consigner(racine, r):
        present_a_l_inscription.append((root / TD.DOSSIER / CR.SOURCE / rel).is_file())
        return vrai(racine, r)

    monkeypatch.setattr(COMP, "consigner", consigner)
    r = CR.executer(root, lire=_vrai_horaire, catalogue={"orderbook": ["BTC"]}, couverts=_tout_couvert(),
                    debut="2026-12-12", maintenant=MIDI)
    assert r["compactes"] == 1 and present_a_l_inscription == [True]
    assert not (root / TD.DOSSIER / CR.SOURCE / rel).exists()


def test_parquet_abime_jamais_inscrit_par_la_reprise_il_est_refait_depuis_le_zip(tmp_path):
    root = _racine(tmp_path)
    rel = _jour_valide_non_compacte(root)
    zip_ = root / TD.DOSSIER / CR.SOURCE / rel
    COMP.compacter_zip(zip_, root, etiquette=f"{CR.SOURCE}/{rel}", retirer_brut=False)
    cible = COMP.chemin_compacte(root, "hyperliquid_futures", "orderbook", "2026-12-12")
    cible.write_bytes(cible.read_bytes()[:-12] + b"abime-abime!")
    r = CR.executer(root, lire=_vrai_horaire, catalogue={"orderbook": ["BTC"]}, couverts=_tout_couvert(),
                    debut="2026-12-12", maintenant=MIDI)
    assert r["reprises"] == 0 and r["reprises_refusees"] == 1 and r["compactes"] == 1
    lignes = [x for x in _lignes_index(root) if x.get("verdict") == "COMPACTE"]
    assert [x["parquet_sha256"] for x in lignes] == [TD.sha256_fichier(cible)]
    assert COMP.charger(root, "hyperliquid_futures", "orderbook").num_rows == 3 * 24


# 14/12/2026 : les juges EN AVANT du portage (règle gelée, marge de portefeuille) ne lisent que les PRIX DE MARQUE du
# site (protocole écrit d'avance : « CryptoHFTData, EXTERNE »). Le coffre couvrait ces jours-là par son propre contexte :
# le site n'était donc jamais interrogé, et ces juges attendaient sans fin. Depuis leur premier jour, toujours demandés.
def test_les_prix_de_marque_des_juges_du_portage_sont_demandes_meme_quand_le_coffre_couvre_le_jour(tmp_path):
    root = _racine(tmp_path)
    couverts = _tout_couvert("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05")
    plan = CR.plan(root, debut="2026-12-01", maintenant=dt.datetime(2026, 12, 6, 3, 0, tzinfo=dt.timezone.utc),
                   couverts=couverts, types=CATALOGUE)
    assert plan == [("2026-12-05", "mark_price"), ("2026-12-04", "mark_price"), ("2026-12-03", "mark_price")]
    assert CR.JUGES_EXTERNES == {"mark_price": "2026-12-03"}


def test_le_telechargement_peut_se_borner_aux_prix_de_marque(tmp_path):
    root = _racine(tmp_path)
    appels: list[str] = []
    r = CR.executer(root, lire=_lecteur(appels), catalogue=CATALOGUE, couverts=_tout_couvert(), debut="2026-12-12",
                    maintenant=MIDI, types=("mark_price",), compacter=False)
    assert r["plan"] == 1 and appels and all("mark_price" in c for c in appels)


def test_le_telechargement_lit_le_site_au_rythme_commun_du_labo(tmp_path, monkeypatch):
    """14/12/2026 : le pont du labo lit le même site en même temps ; le rythme est COMMUN (cryptohftdata_rythme)."""
    import cryptohftdata_rythme as RY

    class Client:
        def __init__(self, *_a, **_k):
            self.lire = lambda cle: b"x"

    monkeypatch.setattr(CR, "ClientCHD", Client)
    dormis: list[float] = []
    monkeypatch.setattr(RY.time, "sleep", dormis.append)
    lire = CR.lecteur_du_site(tmp_path, tmp_path / "journal")
    assert lire("a") == b"x" and lire("b") == b"x"
    assert (tmp_path / RY.FICHIER).is_file() and len(dormis) == 1
