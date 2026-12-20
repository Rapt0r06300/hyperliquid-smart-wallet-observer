"""Le LECTEUR des téléchargements : lit ce qui est déjà là, télécharge à la demande ce qui manque, rien de plus."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL
from hl_observer.backtesting.lecteur_telechargements import CACHE, SQD, LecteurTelechargements

NS = 1_000_000
T0 = 1_795_608_000_000  # 25/11/2026 12:00 UTC
JOUR = "2026-11-25"
LEADER = "0x" + "1" * 40
AUTRE = "0x" + "2" * 40


def _sqd(racine, lignes):
    d = racine / "runtime/history/telechargements/sqd_fills/comptes_du_labo"
    d.mkdir(parents=True, exist_ok=True)
    dec = pa.decimal128(38, 18)
    t = pa.table({
        "block_number": pa.array([1] * len(lignes), pa.int64()),
        "fillIndex": pa.array(list(range(len(lignes))), pa.int64()),
        "user": [x["user"] for x in lignes], "coin": [x["coin"] for x in lignes],
        "px": pa.array([Decimal(x["px"]) for x in lignes], dec), "sz": pa.array([Decimal("1")] * len(lignes), dec),
        "side": [x.get("side", "B") for x in lignes],
        "time": pa.array([dt.datetime.fromtimestamp(x["t"] / 1000, dt.UTC) for x in lignes], pa.timestamp("ms", tz="UTC")),
        "startPosition": pa.array([Decimal(x.get("sp", "0")) for x in lignes], dec),
        "dir": [x.get("dir", "Open Long") for x in lignes],
        "closedPnl": pa.array([Decimal("0")] * len(lignes), dec), "hash": ["0x" + "a" * 64] * len(lignes),
        "oid": pa.array([1] * len(lignes), pa.uint64()), "crossed": [True] * len(lignes),
        "fee": pa.array([Decimal("0")] * len(lignes), dec), "tid": pa.array([x["tid"] for x in lignes], pa.uint64()),
        "feeToken": ["USDC"] * len(lignes), "twapId": pa.array([None] * len(lignes), pa.uint64()),
    })
    fichier = d / f"{JOUR}.parquet"
    pq.write_table(t, fichier)
    preuve = {"statut": "EXTERNAL_VALIDATED", "octets": fichier.stat().st_size,
              "sha256": hashlib.sha256(fichier.read_bytes()).hexdigest()}
    (d.parent / "MANIFESTE.json").write_text(json.dumps({
        "fichiers": {f"comptes_du_labo/{JOUR}.parquet": preuve}
    }), encoding="utf-8")


def _parquet(table):
    b = io.BytesIO()
    pq.write_table(table, b)
    return b.getvalue()


def _trades(coin, lignes):
    return _parquet(pa.table({
        "received_time": pa.array([r * NS for _, _, r in lignes], pa.int64()),
        "event_time": pa.array([e for _, e, _ in lignes], pa.int64()), "symbol": [coin] * len(lignes),
        "trade_id": pa.array([t for t, _, _ in lignes], pa.int64()), "price": ["1"] * len(lignes),
        "quantity": ["1"] * len(lignes), "trade_time": pa.array([e for _, e, _ in lignes], pa.int64()),
        "is_buyer_maker": [True] * len(lignes), "order_type": ["market"] * len(lignes)}))


def _carnets(coin, instants):
    rec, evt, sym, typ, cote, px, q = [], [], [], [], [], [], []
    for e in instants:
        for c, p in (("bid", "100"), ("ask", "101")):
            rec.append((e + 900) * NS)
            evt.append(e)
            sym.append(coin)
            typ.append("snapshot")
            cote.append(c)
            px.append(p)
            q.append("2")
    return _parquet(pa.table({"received_time": pa.array(rec, pa.int64()), "event_time": pa.array(evt, pa.int64()),
                              "symbol": sym, "event_type": typ, "side": cote, "price": px, "quantity": q}))


class FauxSite:
    def __init__(self, fichiers):
        self.fichiers, self.demandes = fichiers, []

    def __call__(self, cle):
        self.demandes.append(cle)
        return self.fichiers.get(cle)


def test_les_fills_du_leader_sont_dates_par_le_trade_observe(tmp_path):
    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5},
                    {"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 2_000, "tid": 6},
                    {"user": AUTRE, "coin": "ETH", "px": "100", "t": T0 + 1_000, "tid": 7}])
    site = FauxSite({f"hyperliquid_futures/{JOUR}/12/BTC_trades.parquet": _trades("BTC", [(5, T0 + 1_000, T0 + 1_400)])})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    lignes = list(lecteur.lignes_fills(T0, T0 + 3_600_000 - 1))
    assert [x["tid"] for x in lignes] == [5]
    assert lignes[0]["received_at_ms"] == T0 + 1_400 + TL.MARGE_FILL_MS
    assert lecteur.audit["fills"]["SANS_RECEPTION_OBSERVEE"] == 1
    assert site.demandes == [f"hyperliquid_futures/{JOUR}/12/BTC_trades.parquet"]      # ETH : pas un leader


def test_un_fichier_deja_telecharge_n_est_jamais_redemande(tmp_path):
    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5}])
    site = FauxSite({f"hyperliquid_futures/{JOUR}/12/BTC_trades.parquet": _trades("BTC", [(5, T0 + 1_000, T0 + 1_400)])})
    LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    for _ in range(2):
        lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
        assert len(list(lecteur.lignes_fills(T0, T0 + 3_600_000 - 1))) == 1
    assert len(site.demandes) == 1


def test_une_heure_absente_du_site_est_notee_et_pas_redemandee(tmp_path):
    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5}])
    site = FauxSite({})
    for _ in range(2):
        lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
        assert list(lecteur.lignes_fills(T0, T0 + 3_600_000 - 1)) == []
    assert len(site.demandes) == 1
    assert lecteur.audit["fills"]["SANS_RECEPTION_OBSERVEE"] == 1


def test_les_fills_hors_fenetre_ne_sont_pas_rendus(tmp_path):
    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 - 1, "tid": 4},
                    {"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5}])
    site = FauxSite({f"hyperliquid_futures/{JOUR}/12/BTC_trades.parquet": _trades("BTC", [(5, T0 + 1_000, T0 + 1_400)])})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    assert [x["tid"] for x in lecteur.lignes_fills(T0, T0 + 3_600_000 - 1)] == [5]


def test_un_jour_sans_fichier_sqd_est_dit(tmp_path):
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=FauxSite({}), pause_s=0)
    assert list(lecteur.lignes_fills(T0, T0 + 3_600_000 - 1)) == []
    assert lecteur.audit["jours_sans_fills"] == [JOUR]


def test_audit_par_tranche_isole_les_nouveaux_compteurs_et_jours(tmp_path):
    lecteur = LecteurTelechargements(tmp_path, vaults=[])
    lecteur.audit["jours_sans_fills"].append("2026-12-14")
    lecteur.audit["fichiers"]["cache"] = 2
    avant = lecteur.instantane_audit()

    lecteur.audit["jours_sans_fills"].append("2026-12-15")
    lecteur.audit["fichiers"]["cache"] += 3
    lecteur.audit["fichiers"]["telecharges"] += 1
    delta = lecteur.audit_depuis(avant)

    assert delta["jours_sans_fills"] == ["2026-12-15"]
    assert delta["fichiers"] == {
        "compacte": 0,
        "cache": 3,
        "telecharges": 1,
        "absents": 0,
        "pas_encore_publies": 0,
    }
    assert lecteur.audit["fichiers"]["cache"] == 5


def test_audit_par_tranche_refuse_un_compteur_non_monotone(tmp_path):
    lecteur = LecteurTelechargements(tmp_path, vaults=[])
    lecteur.audit["fills_rendus"] = 1
    instantane = lecteur.instantane_audit()
    lecteur.audit["fills_rendus"] = 0

    with pytest.raises(ValueError, match="AUDIT_LECTEUR_NON_MONOTONE"):
        lecteur.audit_depuis(instantane)


def test_les_carnets_ne_sont_telecharges_qu_autour_des_signaux(tmp_path):
    instants = [T0 + k * 12_400 for k in range(400)]           # ~1 h 22 de carnets toutes les 12,4 s
    fichiers = {}
    for h in (11, 12, 13, 14, 15):
        a, b = T0 + (h - 12) * 3_600_000, T0 + (h - 11) * 3_600_000
        fichiers[f"hyperliquid_futures/{JOUR}/{h:02d}/BTC_orderbook.parquet"] = _carnets("BTC", [e for e in instants if a <= e < b])
    site = FauxSite(fichiers)
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    lignes = list(lecteur.lignes_carnets(["BTC"], T0, T0 + 3_600_000 - 1, instants_par_coin={"BTC": [T0 + 600_000]}))
    heures = sorted(c.split("/")[2] for c in site.demandes)
    assert heures == ["12", "13"]                               # signal 12:10 -> carnets de 12:09 à 13:11
    assert lignes and all(x["coin"] == "BTC" and x["causal_observation"] is True for x in lignes)
    assert min(x["exchange_ts_ms"] for x in lignes) >= T0 and max(x["exchange_ts_ms"] for x in lignes) < T0 + 7_200_000
    assert len({x["l2_gap_epoch"] for x in lignes}) == 1


def test_sans_signal_aucun_carnet_n_est_demande(tmp_path):
    site = FauxSite({})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    assert list(lecteur.lignes_carnets(["BTC"], T0, T0 + 3_600_000 - 1, instants_par_coin={})) == []
    assert site.demandes == []


def test_un_fill_de_la_derniere_seconde_trouve_son_trade_dans_le_fichier_de_l_heure_suivante(tmp_path):
    t = T0 + 3_600_000 - 500                                    # 12:59:59.500, trade reçu à 13:00:00.100
    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": t, "tid": 9}])
    site = FauxSite({f"hyperliquid_futures/{JOUR}/13/BTC_trades.parquet": _trades("BTC", [(9, t, t + 600)])})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    assert [x["tid"] for x in lecteur.lignes_fills(T0, T0 + 3_600_000 - 1)] == [9]


# 14/12/2026 : le site écrit KPEPE ce que Hyperliquid appelle kPEPE (kBONK, kSHIB, kFLOKI, kLUNC, kNEIRO aussi). Lu sous le
# seul nom Hyperliquid, chaque fill de ces coins était écarté « sans réception observée » : une perte, pas une prudence.
def test_un_coin_k_est_lu_sous_le_nom_du_site_en_majuscules(tmp_path):
    _sqd(tmp_path, [{"user": LEADER, "coin": "kPEPE", "px": "0.01", "t": T0 + 1_000, "tid": 5}])
    site = FauxSite({f"hyperliquid_futures/{JOUR}/12/KPEPE_trades.parquet": _trades("KPEPE", [(5, T0 + 1_000, T0 + 1_400)])})
    for _ in range(2):
        lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
        (ligne,) = list(lecteur.lignes_fills(T0, T0 + 3_600_000 - 1))
        assert ligne["coin"] == "kPEPE" and ligne["received_at_ms"] == T0 + 1_400 + TL.MARGE_FILL_MS
    assert site.demandes == [f"hyperliquid_futures/{JOUR}/12/kPEPE_trades.parquet",
                             f"hyperliquid_futures/{JOUR}/12/KPEPE_trades.parquet"], "le second passage lit le cache"


def test_le_jour_compacte_est_lu_sans_tenir_compte_des_majuscules(tmp_path):
    _sqd(tmp_path, [{"user": LEADER, "coin": "kPEPE", "px": "0.01", "t": T0 + 1_000, "tid": 5}])
    dossier = tmp_path / "runtime/coffre_certifie/externe/cryptohftdata/hyperliquid_futures/trades"
    dossier.mkdir(parents=True)
    t = pq.read_table(io.BytesIO(_trades("KPEPE", [(5, T0 + 1_000, T0 + 1_400)])))
    fichier = dossier / f"{JOUR}.parquet"
    pq.write_table(t.append_column("heure_fichier", pa.array([12] * t.num_rows, pa.int8())), fichier)
    import gzip
    import json
    preuve = {"palier": "EXTERNE", "jamais_safe": True, "octets_parquet": fichier.stat().st_size,
              "parquet_sha256": hashlib.sha256(fichier.read_bytes()).hexdigest()}
    fichier.with_suffix(".manifeste.json.gz").write_bytes(gzip.compress(json.dumps(preuve).encode()))
    site = FauxSite({})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    assert [x["tid"] for x in lecteur.lignes_fills(T0, T0 + 3_600_000 - 1)] == [5] and site.demandes == []


def test_les_carnets_d_un_coin_k_sont_lus_sous_le_nom_du_site_et_rendus_sous_son_nom_hyperliquid(tmp_path):
    instants = list(range(T0 + 540_000, T0 + 660_000, 10_000))
    site = FauxSite({f"hyperliquid_futures/{JOUR}/12/KPEPE_orderbook.parquet": _carnets("KPEPE", instants)})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    lignes = list(lecteur.lignes_carnets(["kPEPE"], T0, T0 + 3_600_000 - 1, instants_par_coin={"kPEPE": [T0 + 600_000]}))
    assert lignes and all(x["coin"] == "kPEPE" and x["connection_id"] == "cryptohftdata-l2:kPEPE" for x in lignes)


def test_un_coin_absent_sous_tous_ses_noms_n_est_plus_redemande(tmp_path):
    _sqd(tmp_path, [{"user": LEADER, "coin": "kPEPE", "px": "0.01", "t": T0 + 1_000, "tid": 5}])
    site = FauxSite({})
    for _ in range(2):
        lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
        assert list(lecteur.lignes_fills(T0, T0 + 3_600_000 - 1)) == []
    assert len(site.demandes) == 2, "kPEPE puis KPEPE, une seule fois"


def test_un_coin_trouve_sous_son_nom_hyperliquid_n_est_pas_redemande_sous_un_autre(tmp_path):
    _sqd(tmp_path, [{"user": LEADER, "coin": "kPEPE", "px": "0.01", "t": T0 + 1_000, "tid": 5}])
    site = FauxSite({f"hyperliquid_futures/{JOUR}/12/kPEPE_trades.parquet": _trades("kPEPE", [(5, T0 + 1_000, T0 + 1_400)])})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    assert [x["tid"] for x in lecteur.lignes_fills(T0, T0 + 3_600_000 - 1)] == [5] and len(site.demandes) == 1


# 15/12/2026 — contre-audit de Grok Bot -------------------------------------------------------------------------------
FIN_DE_L_HEURE_S = (T0 + 3_600_000) / 1000
CLE_BTC = f"hyperliquid_futures/{JOUR}/12/BTC_trades.parquet"


def test_une_heure_recente_absente_du_site_est_redemandee_plus_tard(tmp_path):
    """n° 4 : un 404 sur une heure récente peut venir d'une publication en retard. Pas de témoin « introuvable »
    avant 48 h après la fin de l'heure : sinon ses fills tombaient pour toujours en SANS_RECEPTION_OBSERVEE."""
    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5}])
    site = FauxSite({})
    for _ in range(2):
        lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0,
                                         horloge=lambda: FIN_DE_L_HEURE_S + 3_600)
        assert list(lecteur.lignes_fills(T0, T0 + 3_600_000 - 1)) == []
    assert len(site.demandes) == 2 and lecteur.audit["fichiers"]["pas_encore_publies"] == 1
    site.fichiers[CLE_BTC] = _trades("BTC", [(5, T0 + 1_000, T0 + 1_400)])
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0,
                                     horloge=lambda: FIN_DE_L_HEURE_S + 3 * 3_600)
    assert [x["tid"] for x in lecteur.lignes_fills(T0, T0 + 3_600_000 - 1)] == [5]


def test_un_temoin_introuvable_pose_trop_tot_n_est_pas_cru(tmp_path):
    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5}])
    dossier = tmp_path / CACHE / "trades" / JOUR / "12"
    dossier.mkdir(parents=True)
    temoin = dossier / "BTC.introuvable"
    temoin.write_text("ancien témoin\n", encoding="utf-8")
    os.utime(temoin, (FIN_DE_L_HEURE_S + 60, FIN_DE_L_HEURE_S + 60))
    site = FauxSite({CLE_BTC: _trades("BTC", [(5, T0 + 1_000, T0 + 1_400)])})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0,
                                     horloge=lambda: FIN_DE_L_HEURE_S + 72 * 3_600)
    assert [x["tid"] for x in lecteur.lignes_fills(T0, T0 + 3_600_000 - 1)] == [5] and site.demandes == [CLE_BTC]


def test_chaque_fichier_lu_laisse_son_empreinte_pour_rejouer_a_l_identique(tmp_path):
    """n° 7 : le cache est retiré après 24 jours et le site peut corriger un fichier : sans empreinte, un rejeu
    donnerait un autre résultat sans que personne le voie."""
    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5}])
    brut = _trades("BTC", [(5, T0 + 1_000, T0 + 1_400)])
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=FauxSite({CLE_BTC: brut}), pause_s=0)
    list(lecteur.lignes_fills(T0, T0 + 3_600_000 - 1))
    empreintes = lecteur.prendre_les_empreintes()
    jour_sqd = tmp_path / SQD / f"{JOUR}.parquet"
    assert empreintes == {f"cryptohftdata/trades/{JOUR}/12/BTC": hashlib.sha256(brut).hexdigest(),
                          f"sqd/{JOUR}.parquet": hashlib.sha256(jour_sqd.read_bytes()).hexdigest()}
    assert lecteur.prendre_les_empreintes() == {}, "une tranche à la fois"
    list(lecteur.lignes_fills(T0, T0 + 3_600_000 - 1))                     # relu depuis le cache : même empreinte
    assert lecteur.prendre_les_empreintes() == empreintes


def test_les_fills_ecartes_sont_comptes_par_coin_et_par_vault(tmp_path):
    """n° 5 : ~3 % des fills sans trade vu, probablement pas au hasard : la répartition doit se lire."""
    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5},
                    {"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 2_000, "tid": 6}])
    site = FauxSite({CLE_BTC: _trades("BTC", [(5, T0 + 1_000, T0 + 1_400)])})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    list(lecteur.lignes_fills(T0, T0 + 3_600_000 - 1))
    assert lecteur.audit["fills_ecartes_par_coin"] == {"BTC": {"SANS_RECEPTION_OBSERVEE": 1}}
    assert lecteur.audit["fills_ecartes_par_vault"] == {LEADER: {"SANS_RECEPTION_OBSERVEE": 1}}
    assert lecteur.audit["fills_rendus_par_coin"] == {"BTC": 1}


def _carnets_recus(coin, couples):
    """Carnets « un niveau par ligne » avec, pour chaque instantané, SA réception : [(instant ms, réception ms)]."""
    lignes = [(e, r, c, p) for e, r in couples for c, p in (("bid", "100"), ("ask", "101"))]
    return _parquet(pa.table({"received_time": pa.array([r * NS for _, r, _, _ in lignes], pa.int64()),
                              "event_time": pa.array([e for e, _, _, _ in lignes], pa.int64()),
                              "symbol": [coin] * len(lignes), "event_type": ["snapshot"] * len(lignes),
                              "side": [c for _, _, c, _ in lignes], "price": [p for _, _, _, p in lignes],
                              "quantity": ["2"] * len(lignes)}))


def test_les_carnets_des_deux_heures_sont_rendus_et_l_instantane_repris_en_tete_garde_sa_premiere_reception(tmp_path):
    """15/12/2026 (trou vu par Grok Bot, tâche J) : aucun test n'exigeait les carnets de la SECONDE heure ; un lecteur
    qui n'aurait gardé qu'un fichier par coin passait. Le dernier instantané de 12 h, repris en tête du fichier de 13 h
    (reçu plus tard), compte UN doublon et garde sa première réception, la vraie."""
    instants = [T0 + k * 12_400 for k in range(400)]
    a_12h = [e for e in instants if e < T0 + 3_600_000]
    a_13h = [e for e in instants if e >= T0 + 3_600_000]
    repris = a_12h[-1]
    site = FauxSite({
        f"hyperliquid_futures/{JOUR}/12/BTC_orderbook.parquet": _carnets_recus("BTC", [(e, e + 900) for e in a_12h]),
        f"hyperliquid_futures/{JOUR}/13/BTC_orderbook.parquet": _carnets_recus(
            "BTC", [(repris, repris + 5_000)] + [(e, e + 900) for e in a_13h]),
    })
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0)
    lignes = list(lecteur.lignes_carnets(["BTC"], T0, T0 + 3_600_000 - 1, instants_par_coin={"BTC": [T0 + 600_000]}))
    assert [x["exchange_ts_ms"] for x in lignes] == instants          # les deux heures, chaque instant une fois
    assert lecteur.audit["carnets"]["doublons"] == 1
    vu = next(x for x in lignes if x["exchange_ts_ms"] == repris)
    assert vu["received_at_ms"] == TL.reception_ms((repris + 900) * NS, TL.MARGE_CARNET_MS)
    assert {x["l2_gap_epoch"] for x in lignes} == {0}                 # 12,4 s d'écart : une seule époque


@pytest.mark.parametrize("disponible", [True, False])
def test_un_refus_github_ne_bloque_pas_le_repli_horaire_mais_un_trou_reste_explicite(
    tmp_path, monkeypatch, disponible,
):
    from hl_observer.backtesting import lecteur_telechargements as LT

    restaurations = []

    def depot(*args, **kwargs):
        restaurations.append(1)
        return {"refuses": [{"raison": "archive indisponible"}]}

    monkeypatch.setattr(LT.CEL, "ramener", depot)
    cle = f"hyperliquid_futures/{JOUR}/12/BTC_orderbook.parquet"
    site = FauxSite({cle: _carnets("BTC", [T0 + 1_000])} if disponible else {})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0, paralleles=2)
    heure = T0 // 3_600_000
    lecteur.precharger([("orderbook", heure, "BTC")], etape="test")
    if disponible:
        assert lecteur.fichier("orderbook", heure, "BTC").num_rows == 2
        assert lecteur.audit["fichiers"]["telecharges"] == 1
        assert len(lecteur.prendre_les_empreintes()) == 1
    else:
        with pytest.raises(RuntimeError, match="dépôt privé.*CryptoHFTData"):
            lecteur.fichier("orderbook", heure, "BTC")
        assert lecteur.audit["fichiers"]["absents"] == 0
    assert site.demandes and len(restaurations) == 1


@pytest.mark.parametrize("conforme", [True, False])
def test_sqd_revient_du_portail_si_github_ne_le_rend_pas(tmp_path, monkeypatch, conforme):
    from hl_observer.backtesting import lecteur_telechargements as LT

    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5}])
    cible = tmp_path / SQD / f"{JOUR}.parquet"
    octets = cible.read_bytes()
    cible.unlink()
    appels = []
    monkeypatch.setattr(LT.CEL, "ramener", lambda *a, **k: {"refuses": [{"raison": "indisponible"}]})

    def restaurer(jour):
        appels.append(jour)
        cible.write_bytes(octets if conforme else b"X" + octets[1:])

    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, restaurer_sqd=restaurer)
    if conforme:
        assert len(lecteur._fills_du_jour(JOUR, T0, T0 + 2_000)) == 1
        assert lecteur.prendre_les_empreintes()[f"sqd/{JOUR}.parquet"] == hashlib.sha256(octets).hexdigest()
    else:
        with pytest.raises(ValueError, match="Empreinte SQD"):
            lecteur._fills_du_jour(JOUR, T0, T0 + 2_000)
    assert appels == [JOUR]


def _ajouter_complement_sqd(root, *, conflict=False, j=JOUR):
    cible = root / SQD / f"{j}.parquet"
    t = pq.read_table(cible)
    t = t.set_column(t.schema.get_field_index("px"), "px", pa.array([Decimal("101")], t.schema.field("px").type))
    if not conflict:
        t = t.set_column(t.schema.get_field_index("fillIndex"), "fillIndex", pa.array([8], pa.int64()))
    autre = cible.with_name(f"{j}+123456789abc.parquet")
    pq.write_table(t, autre)
    m = cible.parent.parent / "MANIFESTE.json"
    d = json.loads(m.read_bytes())
    d["fichiers"][f"comptes_du_labo/{autre.name}"] = {
        "statut": "EXTERNAL_VALIDATED", "jour": j, "octets": autre.stat().st_size,
        "sha256": hashlib.sha256(autre.read_bytes()).hexdigest(),
    }
    m.write_text(json.dumps(d), encoding="utf-8")
    return autre


@pytest.mark.parametrize("conflit", [False, True])
def test_sqd_lit_les_complements_et_ne_melange_pas_deux_fills_contradictoires(tmp_path, conflit):
    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5}])
    autre = _ajouter_complement_sqd(tmp_path, conflict=conflit)
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER})
    if conflit:
        with pytest.raises(ValueError, match="fill SQD contradictoire"):
            lecteur._fills_du_jour(JOUR, T0, T0 + 2_000)
    else:
        fills = lecteur._fills_du_jour(JOUR, T0, T0 + 2_000)
        assert sorted(f["fillIndex"] for f in fills) == [0, 8]
        assert lecteur.prendre_les_empreintes()[f"sqd/{autre.name}"] == hashlib.sha256(autre.read_bytes()).hexdigest()


def test_un_complement_connu_mais_introuvable_ne_disparait_pas_du_rejeu(tmp_path, monkeypatch):
    from hl_observer.backtesting import lecteur_telechargements as LT

    _sqd(tmp_path, [{"user": LEADER, "coin": "BTC", "px": "100", "t": T0 + 1_000, "tid": 5}])
    autre = _ajouter_complement_sqd(tmp_path)
    autre.unlink()
    monkeypatch.setattr(LT.CEL, "ramener", lambda *a, **k: {"refuses": [{"raison": "indisponible"}]})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER})
    with pytest.raises(RuntimeError, match="SQD.*123456789abc"):
        lecteur._fills_du_jour(JOUR, T0, T0 + 2_000)


def test_catalogue_sqd_ne_perime_que_la_tranche_du_jour_avec_un_complement():
    from hl_observer.backtesting.lecteur_telechargements import verifier_sqd_actuel

    base = f"{JOUR}.parquet"
    complement = f"{JOUR}+123456789abc.parquet"
    lendemain = "2026-11-26.parquet"
    catalogue = {
        f"comptes_du_labo/{nom}": {"statut": "EXTERNAL_VALIDATED", "sha256": sha}
        for nom, sha in ((base, "a" * 64), (complement, "b" * 64), (lendemain, "c" * 64))
    }
    vieux = {f"sqd/{base}": "a" * 64}
    with pytest.raises(ValueError, match=complement.replace("+", r"\+")):
        verifier_sqd_actuel(catalogue, (T0, T0 + 1), vieux)
    verifier_sqd_actuel(catalogue, (T0, T0 + 1), {**vieux, f"sqd/{complement}": "b" * 64})
    verifier_sqd_actuel(catalogue, (T0 + 86_400_000, T0 + 86_400_001), {f"sqd/{lendemain}": "c" * 64})
