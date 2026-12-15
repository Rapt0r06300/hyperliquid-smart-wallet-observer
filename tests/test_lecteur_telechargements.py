"""Le LECTEUR des téléchargements : lit ce qui est déjà là, télécharge à la demande ce qui manque, rien de plus."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import os
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq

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
    pq.write_table(t, d / f"{JOUR}.parquet")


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
    pq.write_table(t.append_column("heure_fichier", pa.array([12] * t.num_rows, pa.int8())), dossier / f"{JOUR}.parquet")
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
