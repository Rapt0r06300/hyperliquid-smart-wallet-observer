"""Carnets externes : une photo = meilleurs prix et profondeur ; reprise par coin-jour ; refus = arrêt."""
from __future__ import annotations

import io
import sys
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import collecter_cryptohftdata as C  # noqa: E402


def _table(photos_brutes) -> bytes:
    lignes = [(t, cote, str(p), str(q)) for t, niveaux in photos_brutes for cote, p, q in niveaux]
    tampon = io.BytesIO()
    pq.write_table(pa.table({"event_time": [l[0] for l in lignes], "side": [l[1] for l in lignes],
                             "price": [l[2] for l in lignes], "quantity": [l[3] for l in lignes]}), tampon)
    return tampon.getvalue()


def test_une_photo_donne_les_meilleurs_prix_et_la_profondeur_sur_cinq_niveaux():
    carnet = [("bid", 99.0, 2.0), ("bid", 100.0, 1.0), ("bid", 98.0, 5.0), ("ask", 101.0, 3.0), ("ask", 100.5, 4.0)]
    p = C.photos(_table([(2000, carnet), (1000, [("bid", 50.0, 1.0), ("ask", 51.0, 2.0)]), (3000, [("bid", 10.0, 1.0)]),
                         (4000, [("bid", 20.0, 1.0), ("ask", 19.0, 1.0)])]))
    assert p["ts"].tolist() == [1000, 2000]                          # triées ; photo sans vendeur et carnet croisé écartés
    assert (p["bid"][1], p["ask"][1], p["bid_qte"][1], p["ask_qte"][1]) == (100.0, 100.5, 1.0, 4.0)
    np.testing.assert_allclose(p["prof_achat_usd"][1], 100.0 * 1 + 99.0 * 2 + 98.0 * 5)
    np.testing.assert_allclose(p["prof_vente_usd"][1], 100.5 * 4 + 101.0 * 3)


def test_la_collecte_ecrit_par_coin_et_par_jour_reprend_sans_relire_et_s_arrete_au_refus(tmp_path):
    demandes = []

    def lire(fichier):
        demandes.append(fichier)
        if "/03/" in fichier:
            return None                                               # une heure absente : notée, pas inventée
        return _table([(1000 + len(demandes), [("bid", 10.0, 1.0), ("ask", 10.1, 1.0)])])

    b = C.collecter(tmp_path, ["2026-10-01"], ["BTC", "ETH"], lire=lire, dormir=lambda s: None)
    assert (b["coin_jours_ecrits"], b["fichiers_lus"], b["heures_absentes"], b["photos"]) == (2, 46, 2, 46)
    z = np.load(tmp_path / C.DOSSIER / "carnets" / "2026-10-01" / "BTC.npz")
    assert z["ts"].size == 23 and z["heures_absentes"].tolist() == [3] and z["bid"][0] == 10.0
    n = len(demandes)
    assert C.collecter(tmp_path, ["2026-10-01"], ["BTC", "ETH"], lire=lire, dormir=lambda s: None)["deja_faits"] == 2 and len(demandes) == n

    def refuser(fichier):
        raise C.Refus("HTTP 429")

    b = C.collecter(tmp_path, ["2026-10-02"], ["BTC"], lire=refuser, dormir=lambda s: None)
    assert "arret" in b and b["coin_jours_ecrits"] == 0 and not (tmp_path / C.DOSSIER / "carnets" / "2026-10-02" / "BTC.npz").exists()


def test_la_cle_n_apparait_jamais_dans_une_adresse_et_le_jeton_se_renouvelle(tmp_path):
    fichier = tmp_path / "cle.txt"
    fichier.write_text("﻿CLE-DE-TEST-0123\n", encoding="utf-8")       # avec la marque du Bloc-notes et un retour à la ligne
    demandes, maintenant = [], [1000.0]

    def demander(cle):
        demandes.append(cle)
        return f"jeton-{len(demandes)}"

    acces = C.Acces(fichier, demander=demander, horloge=lambda: maintenant[0])
    assert acces.avec_compte and acces.entetes()["Authorization"] == "Bearer jeton-1" and demandes == ["CLE-DE-TEST-0123"]
    assert acces.entetes()["Authorization"] == "Bearer jeton-1" and len(demandes) == 1          # pas redemandé à chaque fichier
    maintenant[0] += C.JETON_DUREE_S + 1
    assert acces.entetes()["Authorization"] == "Bearer jeton-2"                                # renouvelé avant d'expirer
    assert "CLE-DE-TEST" not in C.BASE and "CLE-DE-TEST" not in C.JETON_URL
    anonyme = C.Acces(None)
    assert not anonyme.avec_compte and "Authorization" not in anonyme.entetes()
    (tmp_path / "vide.txt").write_text("  \n", encoding="utf-8")
    try:
        C.Acces(tmp_path / "vide.txt")
        raise AssertionError("un fichier de clé vide doit être refusé")
    except SystemExit:
        pass


def test_la_collecte_a_plusieurs_donne_le_meme_resultat_que_seule(tmp_path):
    def lire(fichier):
        heure = int(fichier.split("/")[2])
        return None if heure == 5 else _table([(heure * 1000, [("bid", 10.0 + heure, 1.0), ("ask", 10.5 + heure, 1.0)])])

    C.collecter(tmp_path / "a", ["2026-10-01"], ["BTC"], lire=lire, dormir=lambda s: None)
    C.collecter(tmp_path / "b", ["2026-10-01"], ["BTC"], lire=lire, dormir=lambda s: None, pause_s=0.0, en_parallele=4)
    za, zb = (np.load(tmp_path / x / C.DOSSIER / "carnets" / "2026-10-01" / "BTC.npz") for x in ("a", "b"))
    assert za["ts"].tolist() == zb["ts"].tolist() and za["bid"].tolist() == zb["bid"].tolist() and zb["heures_absentes"].tolist() == [5]
