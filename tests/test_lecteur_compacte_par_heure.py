"""15/12/2026 : un jour COMPACTÉ de trades n'est plus relu en entier pour chaque coin et chaque heure.

Mesure sur la vraie tranche 49 du 9/12 (échantillonneur injecté dans la phase 1) : 97 % du temps dans
`_depuis_le_compacte` -> `read_table`. Le compacté des trades (90 Mo, 6,3 M de lignes) n'a que 2 blocs : chaque lecture
filtrée par coin en décompressait la moitié (0,73 s), contre 0,32 s pour tout lire une fois. Désormais : UNE lecture par
heure, puis le coin choisi en mémoire. Les gros compactés triés par coin (carnets : 2,3 Go, 613 blocs) gardent la lecture
filtrée, qui n'ouvre que quelques blocs. Rendu IDENTIQUE à l'ancienne lecture (mêmes lignes, même ordre, mêmes types)."""
from __future__ import annotations

import gzip
import hashlib
import json
import random

import pyarrow as pa
import pyarrow.parquet as pq

from hl_observer.backtesting import lecteur_telechargements as LT
from hl_observer.backtesting.lecteur_telechargements import LecteurTelechargements, noms_du_site
from tests.test_lecteur_telechargements import JOUR, LEADER, T0

HEURE = 3_600_000
SYMBOLES_DU_SITE = ("BTC", "ETH", "KPEPE", "kpepe", "xyz:TSLA", "SOL")
DEMANDES = ("BTC", "ETH", "kPEPE", "xyz:TSLA", "SOL", "DOGE")      # DOGE : absent du compacté


def _compacte(racine):
    rng = random.Random(7)
    lignes = []
    for i in range(6_000):
        s = rng.choice(SYMBOLES_DU_SITE)
        h = rng.choice((10, 12, 13, 17, 23))
        t = T0 + (h - 12) * HEURE + rng.randrange(HEURE)
        lignes.append({"received_time": t + 400, "event_time": t, "symbol": s, "trade_id": i, "price": f"{rng.random():.6f}",
                       "quantity": "1", "trade_time": t, "is_buyer_maker": bool(i % 2), "order_type": "limit",
                       "heure_fichier": h})
    table = pa.Table.from_pylist(lignes).cast(pa.schema([
        ("received_time", pa.int64()), ("event_time", pa.int64()), ("symbol", pa.string()), ("trade_id", pa.int64()),
        ("price", pa.string()), ("quantity", pa.string()), ("trade_time", pa.int64()), ("is_buyer_maker", pa.bool_()),
        ("order_type", pa.string()), ("heure_fichier", pa.int8())]))
    dossier = racine / LT.COMPACTE / "trades"
    dossier.mkdir(parents=True)
    fichier = dossier / f"{JOUR}.parquet"
    pq.write_table(table, fichier, row_group_size=1_000)            # plusieurs blocs, NON triés
    preuve = {"palier": "EXTERNE", "jamais_safe": True, "octets_parquet": fichier.stat().st_size,
              "parquet_sha256": hashlib.sha256(fichier.read_bytes()).hexdigest()}
    fichier.with_suffix(".manifeste.json.gz").write_bytes(gzip.compress(json.dumps(preuve).encode()))
    return fichier


def _ancienne_lecture(fichier, heure, symbole):
    h = heure - T0 // HEURE + 12
    noms = sorted({*noms_du_site(symbole), symbole.lower()})
    t = pq.read_table(fichier, filters=[("symbol", "in", noms), ("heure_fichier", "==", int(h))])
    return t if t.num_rows else None


def _compter_les_lectures(monkeypatch):
    lectures = []
    vraie = LT.pq.read_table

    def compter(*a, **k):
        lectures.append(k.get("filters"))
        return vraie(*a, **k)

    monkeypatch.setattr(LT.pq, "read_table", compter)
    return lectures


def _tout_demander(lecteur):
    return {(s, k): lecteur._depuis_le_compacte("trades", T0 // HEURE + k, s) for k in (-2, 0, 1, 5) for s in DEMANDES}


def _identiques(rendu, fichier):
    for (s, k), t in rendu.items():
        attendu = _ancienne_lecture(fichier, T0 // HEURE + k, s)
        if attendu is None:
            assert t is None, (s, k)
        else:
            assert t is not None and t.schema == attendu.schema and t.equals(attendu), (s, k)


def test_un_jour_compacte_est_lu_une_fois_par_heure_et_rend_les_memes_lignes(tmp_path, monkeypatch):
    fichier = _compacte(tmp_path)
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=None, pause_s=0)
    lectures = _compter_les_lectures(monkeypatch)
    rendu = _tout_demander(lecteur)
    assert len(lectures) == 4, "une lecture par heure, pas une par coin et par heure"
    _identiques(rendu, fichier)
    assert sum(t is not None for t in rendu.values()) >= 15


def test_un_gros_compacte_garde_la_lecture_filtree_et_les_memes_lignes(tmp_path, monkeypatch):
    fichier = _compacte(tmp_path)
    monkeypatch.setattr(LT, "COMPACTE_EN_MEMOIRE_PAR_HEURE_MAX_OCTETS", 0)
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=None, pause_s=0)
    lectures = _compter_les_lectures(monkeypatch)
    rendu = _tout_demander(lecteur)
    assert len(lectures) == len(rendu)
    _identiques(rendu, fichier)


def test_les_heures_gardees_sont_rendues_a_la_fin_de_la_tranche(tmp_path, monkeypatch):
    _compacte(tmp_path)
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=None, pause_s=0)
    lectures = _compter_les_lectures(monkeypatch)
    lecteur._depuis_le_compacte("trades", T0 // HEURE, "BTC")
    lecteur.prendre_les_empreintes()
    lecteur._depuis_le_compacte("trades", T0 // HEURE, "ETH")
    assert len(lectures) == 2, "la mémoire d'une tranche ne passe pas à la suivante"


def test_un_coin_absent_du_jour_compacte_est_precharge_avec_les_autres(tmp_path):
    # Mesuré sur la phase 1 du 15/12 (19:29) : 33 % du temps à télécharger UN PAR UN les coins absents d'un jour
    # compacté, car le préchargement sautait tout le jour. Ils sont maintenant demandés en parallèle avec les autres ;
    # un coin présent dans le compacté n'est jamais demandé au site.
    from tests.test_lecteur_telechargements import FauxSite, _trades
    _compacte(tmp_path)
    cle_doge = f"hyperliquid_futures/{JOUR}/12/DOGE_trades.parquet"
    site = FauxSite({cle_doge: _trades("DOGE", [(1, T0 + 5, T0 + 9)])})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0, paralleles=8,
                                     horloge=lambda: T0 / 1000 + 30 * 86_400)
    heure = T0 // HEURE
    lecteur.precharger([("trades", heure, "BTC"), ("trades", heure, "DOGE")], etape="trades")
    assert site.demandes == [cle_doge]
    t = lecteur.fichier("trades", heure, "DOGE")
    assert t is not None and t.num_rows == 1 and lecteur.audit["fichiers"]["telecharges"] == 1
    assert lecteur.fichier("trades", heure, "BTC") is not None and lecteur.audit["fichiers"]["compacte"] == 1
    assert site.demandes == [cle_doge]


def test_le_coin_est_pris_par_un_index_de_l_heure_sans_filtre_repete(tmp_path, monkeypatch):
    # Profil de la vraie tranche du 10/12 : 1 610 `is_in` sur l'heure gardée = 6,4 s. Un index des coins par heure
    # (un tri stable, une fois) rend les mêmes lignes dans le même ordre, sans filtre répété.
    fichier = _compacte(tmp_path)
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=None, pause_s=0)
    filtres = []
    vrai = LT.pc.is_in
    monkeypatch.setattr(LT.pc, "is_in", lambda *a, **k: filtres.append(1) or vrai(*a, **k))
    rendu = _tout_demander(lecteur)
    assert filtres == []
    _identiques(rendu, fichier)
