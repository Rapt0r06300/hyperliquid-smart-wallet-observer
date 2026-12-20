"""Le meilleur prix des places (Binance, Bybit, Bitget) dérivé des carnets CryptoHFTData compactés du coffre EXTERNE
(17/12/2026, Florent : « il faut que le labo télécharge les ticks », « pas de données à la fin sauf sur github »).
Petits fichiers écrits ici, aucun réseau."""
from __future__ import annotations

import gzip
import hashlib
import json
from decimal import Decimal as D
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from tools import meilleur_prix_carnet as M
from tools import meilleur_prix_des_places as P

SCHEMA = pa.schema([("received_time", pa.int64(), False), ("event_time", pa.int64(), False),
                    ("transaction_time", pa.int64()), ("symbol", pa.string(), False),
                    ("event_type", pa.string(), False), ("first_update_id", pa.int64()),
                    ("final_update_id", pa.int64()), ("prev_final_update_id", pa.int64()),
                    ("last_update_id", pa.int64()), ("side", pa.string(), False), ("price", pa.string(), False),
                    ("quantity", pa.string(), False), ("order_count", pa.int64()), ("heure_fichier", pa.int8())])
PHOTO = [("bid", "100.0", "1"), ("bid", "99.0", "2"), ("ask", "101.0", "3"), ("ask", "102.0", "4")]


def _lignes(symbole, heure, messages):
    """messages : (type, premier, final, precedent, last, t, [(side, prix, qte), ...])."""
    sortie = []
    for typ, premier, final, prec, last, t, niveaux in messages:
        for side, prix, qte in niveaux:
            sortie.append({"received_time": t * 1_000_000, "event_time": t, "transaction_time": t, "symbol": symbole,
                           "event_type": typ, "first_update_id": premier, "final_update_id": final,
                           "prev_final_update_id": prec, "last_update_id": last, "side": side, "price": prix,
                           "quantity": qte, "order_count": None, "heure_fichier": heure})
    return sortie


def _jour(racine: Path, place, jour, lignes, *, empreinte=None):
    dossier = racine / P.SOURCE / place / "orderbook"
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"{jour}.parquet"
    pq.write_table(pa.Table.from_pylist(lignes, schema=SCHEMA), chemin, row_group_size=3)
    brut = chemin.read_bytes()
    preuve = {"palier": "EXTERNE", "jamais_safe": True, "octets_parquet": len(brut),
              "parquet_sha256": empreinte or hashlib.sha256(brut).hexdigest()}
    with gzip.open(dossier / f"{jour}.manifeste.json.gz", "wt", encoding="utf-8") as h:
        json.dump(preuve, h)
    return chemin


BTC = [("snapshot", None, 10, None, 10, 1, PHOTO),
       ("update", 9, 12, 10, None, 2, [("bid", "100.0", "0")]),
       ("update", 13, 15, 12, None, 3, [("ask", "100.50", "7"), ("bid", "99.00", "5")])]
ETH = [("snapshot", None, 50, None, 50, 1, [("bid", "10.0", "1"), ("ask", "11.0", "1")]),
       ("update", 51, 52, 50, None, 2, [("ask", "10.5", "2")]),
       ("update", 60, 61, 58, None, 3, [("bid", "10.2", "3")]),           # précédent faux : un trou
       ("snapshot", None, 70, None, 70, 4, [("bid", "10.1", "1"), ("ask", "10.4", "1")])]


def _seul(messages, place, symbole):
    """Les états du symbole reconstruits SEUL, par le chemin d'origine (messages_du_fichier puis etats_meilleur_prix)."""
    table = pa.Table.from_pylist(_lignes(symbole, 0, messages), schema=SCHEMA)
    b = M.Bilan()
    return list(M.etats_meilleur_prix(M._messages_des_lignes(table.to_pylist(), place), place, b)), b


# ------------------------------------------------------------------ le reconstructeur « poussé »
def test_le_reconstructeur_pousse_rend_les_memes_etats_et_le_meme_bilan_que_le_chemin_d_origine():
    attendus, b_attendu = _seul(ETH, "binance_futures", "ETHUSDT")
    r = M.Reconstructeur("binance_futures")
    obtenus = []
    for ligne in _lignes("ETHUSDT", 0, ETH):
        obtenus += r.ligne(ligne)
    obtenus += r.finir()
    assert obtenus == attendus and len(obtenus) == 3
    assert (r.bilan.messages, r.bilan.etats, r.bilan.trous) == (b_attendu.messages, b_attendu.etats, b_attendu.trous) == (4, 3, 1)


def test_le_tas_d_un_cote_reste_borne_sur_une_longue_journee():
    c = M._Cote(True)
    c.poser(D(1000), D(1))                       # meilleur achat tenu toute la journée : rien ne vide le tas par le haut
    for i in range(20_000):                      # des niveaux plus bas qui disparaissent et reviennent sans cesse
        c.poser(D(100 + i % 7), D(1))
        c.poser(D(100 + i % 7), D(0))
    assert len(c._tas) < 2_000
    assert c.meilleur() == D(1000)
    c.poser(D(1000), D(0))
    c.poser(D(99), D(1))
    assert c.meilleur() == D(99)


# ------------------------------------------------------------------ un jour compacté
def test_un_jour_compacte_deux_symboles_entrelaces_donne_le_meilleur_prix_de_chacun(tmp_path):
    lignes_btc, lignes_eth = _lignes("BTCUSDT", 0, BTC), _lignes("ETHUSDT", 0, ETH)
    melange = [x for paire in zip(lignes_btc, lignes_eth, strict=False) for x in paire]
    melange += lignes_btc[len(lignes_eth):] + lignes_eth[len(lignes_btc):]
    source = _jour(tmp_path, "binance_futures", "2026-12-13", melange)

    bilan = P.produire(tmp_path, dire=lambda _t: None)

    assert bilan["nouveaux"] == 1 and not bilan.get("arret")
    sortie = tmp_path / P.SORTIE / "binance_futures" / "2026-12-13.parquet"
    t = pq.read_table(sortie).to_pylist()
    for symbole, messages in (("BTCUSDT", BTC), ("ETHUSDT", ETH)):
        attendus, _ = _seul(messages, "binance_futures", symbole)
        lus = [x for x in t if x["symbol"] == symbole]
        assert [(x["numero"], D(x["achat"]), D(x["taille_achat"]), D(x["vente"]), D(x["taille_vente"]))
                for x in lus] == [(e.numero, e.achat, e.taille_achat, e.vente, e.taille_vente) for e in attendus]
    fiche = json.loads((tmp_path / P.SORTIE / "binance_futures" / "2026-12-13.json").read_text(encoding="utf-8"))
    assert fiche["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert fiche["sortie_sha256"] == hashlib.sha256(sortie.read_bytes()).hexdigest()
    assert fiche["par_symbole"]["ETHUSDT"]["trous"] == 1 and fiche["etats"] == len(t)
    assert fiche["paper_read_only"] is True and "EXTERNE" in fiche["origine"]


def test_une_heure_rend_la_suite_du_carnet_de_l_heure_d_avant(tmp_path):
    lignes = _lignes("BTCUSDT", 0, BTC[:2]) + _lignes("BTCUSDT", 1, BTC[2:])
    _jour(tmp_path, "binance_futures", "2026-12-13", lignes)
    P.produire(tmp_path, dire=lambda _t: None)
    t = pq.read_table(tmp_path / P.SORTIE / "binance_futures" / "2026-12-13.parquet").to_pylist()
    assert [x["numero"] for x in t] == [10, 12, 15]


def test_un_jour_deja_derive_de_la_meme_source_n_est_pas_refait(tmp_path):
    _jour(tmp_path, "bybit", "2026-12-13", _lignes("BTCUSDT", 0, [("snapshot", None, 5, None, 1, 1, PHOTO)]))
    assert P.produire(tmp_path, dire=lambda _t: None)["nouveaux"] == 1
    fiche = tmp_path / P.SORTIE / "bybit" / "2026-12-13.json"
    avant = fiche.stat().st_mtime_ns
    second = P.produire(tmp_path, dire=lambda _t: None)
    assert (second["nouveaux"], second["deja_faits"]) == (0, 1) and fiche.stat().st_mtime_ns == avant


def test_une_source_qui_ne_suit_pas_son_manifeste_n_est_jamais_derivee(tmp_path):
    _jour(tmp_path, "bitget_futures", "2026-12-13", _lignes("BTCUSDT", 0, BTC), empreinte="0" * 64)
    bilan = P.produire(tmp_path, dire=lambda _t: None)
    assert bilan["nouveaux"] == 0 and bilan["arret"] and "2026-12-13" in str(bilan["refus"])
    assert not (tmp_path / P.SORTIE / "bitget_futures").exists() or not any((tmp_path / P.SORTIE / "bitget_futures").iterdir())


def test_les_heures_d_un_symbole_dans_le_desordre_arretent_le_jour_sans_rien_ecrire(tmp_path):
    lignes = _lignes("BTCUSDT", 1, BTC[:1]) + _lignes("BTCUSDT", 0, BTC[1:])
    _jour(tmp_path, "binance_futures", "2026-12-13", lignes)
    bilan = P.produire(tmp_path, dire=lambda _t: None)
    assert bilan["nouveaux"] == 0 and bilan["arret"]
    assert not (tmp_path / P.SORTIE / "binance_futures" / "2026-12-13.json").exists()
    assert not (tmp_path / P.SORTIE / "binance_futures" / "2026-12-13.parquet").exists()


# ------------------------------------------------------------------ branchement
def test_le_meilleur_prix_est_rendu_par_le_certificateur_et_ne_part_qu_au_depot_prive():
    from tools import coffre_derives as CD
    from tools import donnees_vers_releases as DV

    noms = [nom for nom, _f in CD.producteurs_du_certificateur(float("inf"))]
    assert "meilleur prix des places (carnets CryptoHFTData)" in noms
    externe = Path(DV.COFFRE_EXTERNE).parts
    assert Path(P.SORTIE).parts[:len(externe)] == externe            # dossier des tiers : dépôt PRIVÉ seulement
    assert any(Path(base).parts == externe for base, _g in DV.DONNEES_TIERCES)


def test_place_inconnue_refusee():
    with pytest.raises(ValueError):
        M.Reconstructeur("okx")


@pytest.mark.parametrize("perte", ["absent", "alteré"])
def test_sortie_manquante_ou_alteree_est_reconstruite(tmp_path, perte):
    jour, place = "2026-12-13", "bybit"
    _jour(tmp_path, place, jour, _lignes("BTCUSDT", 0, BTC))
    assert P.produire(tmp_path, dire=lambda _: None)["nouveaux"] == 1
    sortie = tmp_path / P.SORTIE / place / f"{jour}.parquet"
    original = sortie.read_bytes()
    if perte == "absent":
        sortie.unlink()
    else:
        sortie.write_bytes(b"X" + original[1:])
    assert P.produire(tmp_path, dire=lambda _: None)["nouveaux"] == 1
    assert sortie.read_bytes() == original
