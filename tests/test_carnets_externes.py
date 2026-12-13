"""Carnets des heures où la collecte était coupée, depuis CryptoHFTData, sans clé (5/12/2026) — Florent : « Il faudra
que rattrapage répare tout », « Quand je lance le certificateur », « Tu as tous les droits »."""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import carnets_externes as CE  # noqa: E402

JOUR_S = 86_400
H0 = 1_796_000_400                 # 2026-12-01 ≈ 01:00 UTC (multiple de 3600)
NOW_MS = (H0 + 3 * JOUR_S) * 1000


def _catalogue(racine: Path, symboles: list[str]) -> None:
    p = racine / CE.CATALOGUE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"marches": {CE.MARCHE: {CE.TYPE: symboles}}}), encoding="utf-8")


def _parquet() -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    sortie = io.BytesIO()
    pq.write_table(pa.table({"event_time": [1, 1], "side": ["bid", "ask"], "price": ["1.0", "1.1"],
                             "quantity": ["2", "3"]}), sortie)
    return sortie.getvalue()


def _carte(trous: list[list[int]], coins: list[str]) -> dict:
    return {"familles": {"bbo": {"nature": "CONTINUE", "trous_s": trous, "coins_noms": coins},
                         "book_l2": {"nature": "CONTINUE", "trous_s": trous, "coins_noms": coins}}}


def test_seules_les_heures_ou_la_collecte_etait_coupee_sont_demandees() -> None:
    symboles = {"kpepe": "KPEPE", "btc": "BTC"}
    carte = _carte([[H0 + 100, H0 + 3600 + 5]], ["kPEPE", "BTC", "XYZ_INCONNU"])
    voulues = CE.heures_a_chercher(carte, now_ms=NOW_MS, symboles=symboles)
    assert len(voulues) == 4, "2 heures touchées × 2 coins connus du site ; bbo et book_l2 ne doublent rien"
    assert voulues[0][1] > voulues[-1][1], "les plus récentes d'abord"
    assert {v[2] for v in voulues} == {"KPEPE", "BTC"}, "nom du SITE (KPEPE), jamais une invention de casse"
    aujourd_hui = (NOW_MS // 86_400_000) * 86_400
    assert CE.heures_a_chercher(_carte([[aujourd_hui + 10, aujourd_hui + 20]], ["BTC"]), now_ms=NOW_MS,
                                symboles=symboles) == [], "le site n'archive pas encore aujourd'hui"
    assert CE.heures_a_chercher(_carte([[1_700_000_000, 1_700_000_100]], ["BTC"]), now_ms=NOW_MS,
                                symboles=symboles) == [], "avant le 29/09/2025 : le site n'a rien"
    incomplete = _carte([[H0, H0 + 10]], ["BTC"])
    incomplete["familles_incompletes"] = ["bbo", "book_l2"]
    assert CE.heures_a_chercher(incomplete, now_ms=NOW_MS, symboles=symboles) == []


def test_les_octets_du_site_sont_gardes_a_l_identique_sans_cle_et_reprise(tmp_path: Path) -> None:
    _catalogue(tmp_path, ["BTC"])
    octets, demandes = _parquet(), []

    def telecharger(fichier: str):
        demandes.append(fichier)
        return None if "/02/" in fichier else octets

    carte = _carte([[H0, H0 + 2 * 3600 - 1]], ["BTC"])
    jour, h1 = CE.heures_a_chercher(carte, now_ms=NOW_MS, symboles={"btc": "BTC"})[-1][:2]
    bilan = CE.executer(tmp_path, carte, budget_s=60, telecharger=telecharger, dormir=lambda _s: None,
                        maintenant=lambda: NOW_MS / 1000, journal=lambda _t: None)
    assert bilan["COMBLE"] + bilan["SOURCE_VIDE"] == 2
    p = CE.chemin(tmp_path, jour, h1, "BTC")
    if bilan["COMBLE"]:
        garde = next((tmp_path / CE.DOSSIER).rglob("*.parquet"))
        assert garde.read_bytes() == octets, "octets du site, à l'identique"
        (m,) = [json.loads(x) for x in (tmp_path / CE.MANIFESTE).read_text(encoding="utf-8").splitlines()]
        assert m["avec_compte"] is False and len(m["sha256"]) == 64 and m["data_origin"] == "EXTERNAL_HISTORICAL"
    assert p.parent.parent.parent.name == CE.TYPE
    demandes.clear()
    CE.executer(tmp_path, carte, budget_s=60, telecharger=telecharger, dormir=lambda _s: None,
                maintenant=lambda: NOW_MS / 1000, journal=lambda _t: None)
    assert demandes == [], "octets intacts ou absence récente : pas de nouvelle requête"


def test_un_refus_du_site_arrete_proprement_et_un_fichier_illisible_n_est_pas_garde(tmp_path: Path) -> None:
    from collecter_cryptohftdata import Refus

    _catalogue(tmp_path, ["BTC", "ETH"])
    carte = _carte([[H0, H0 + 10]], ["BTC", "ETH"])

    def refuse(_f):
        raise Refus("HTTP 429")

    bilan = CE.executer(tmp_path, carte, budget_s=60, telecharger=refuse, dormir=lambda _s: None,
                        maintenant=lambda: NOW_MS / 1000, journal=lambda _t: None)
    assert bilan["arret"].startswith("REFUS_DU_SITE") and bilan["COMBLE"] == 0
    bilan = CE.executer(tmp_path, carte, budget_s=60, telecharger=lambda _f: b"pas du parquet", dormir=lambda _s: None,
                        maintenant=lambda: NOW_MS / 1000, journal=lambda _t: None)
    assert bilan["ECHEC"] == 2 and not list((tmp_path / CE.DOSSIER).rglob("*.parquet")), "illisible : rien d'écrit"


def test_le_rythme_sans_compte_est_respecte(tmp_path: Path) -> None:
    _catalogue(tmp_path, ["A", "B", "C"])
    carte = _carte([[H0, H0 + 10]], ["A", "B", "C"])
    pauses = []
    CE.executer(tmp_path, carte, budget_s=60, telecharger=lambda _f: None, dormir=pauses.append,
                maintenant=lambda: NOW_MS / 1000, journal=lambda _t: None)
    assert len(pauses) == 2 and all(abs(p - CE.INTERVALLE_S) < 1e-9 for p in pauses), "60 fichiers par minute au plus"


def test_les_carnets_s_arretent_proprement_avant_de_remplir_le_disque(tmp_path: Path, monkeypatch) -> None:
    """6/12/2026 : la phase des carnets n'avait pas la garde du disque des trous (120 Go libres), alors qu'elle passe
    juste après eux, quand la réserve est atteinte. Sous la réserve : arrêt propre, la suite au passage suivant ; rien
    de ce qui est rapatrié n'est perdu."""
    import rattrapage_trous as RT

    _catalogue(tmp_path, ["BTC", "ETH", "SOL"])
    carte = _carte([[H0, H0 + 3 * 3600 - 1]], ["BTC", "ETH", "SOL"])
    libre = {"octets": RT.RESERVE_DISQUE_OCTETS + 3 * 2**20}
    monkeypatch.setattr(RT, "_espace_libre", lambda root: libre["octets"])
    octets = _parquet()

    def telecharger(fichier: str):
        libre["octets"] -= 2**20                    # chaque heure rapatriée « prend » 1 Mo
        return octets

    bilan = CE.executer(tmp_path, carte, budget_s=3600, telecharger=telecharger, dormir=lambda _s: None,
                        maintenant=lambda: NOW_MS / 1000, journal=lambda _t: None)
    assert bilan["arret"] == "DISQUE" and 0 < bilan["COMBLE"] <= 4, "arrêt dès que l'espace passe sous la réserve"
    gardes = list((tmp_path / CE.DOSSIER).rglob("*.parquet"))
    assert len(gardes) == bilan["COMBLE"], "chaque heure notée rapatriée est bien sur le disque"


def test_un_arret_demande_finit_le_fichier_en_cours_puis_s_arrete(tmp_path: Path) -> None:
    """7/12/2026 : les carnets tournent pendant les réparations locales ; si celles-ci tombent en panne, l'arrêt est
    demandé et les carnets s'arrêtent avant le fichier suivant, jamais au milieu d'une écriture."""
    import threading

    _catalogue(tmp_path, ["BTC", "ETH", "SOL"])
    carte = _carte([[H0, H0 + 3 * 3600 - 1]], ["BTC", "ETH", "SOL"])
    arret, octets = threading.Event(), _parquet()

    def telecharger(fichier: str):
        arret.set()                                   # l'arrêt arrive PENDANT le premier fichier
        return octets

    bilan = CE.executer(tmp_path, carte, budget_s=3600, telecharger=telecharger, dormir=lambda _s: None,
                        maintenant=lambda: NOW_MS / 1000, journal=lambda _t: None, arret=arret)
    assert bilan["arret"] == "ARRET_DEMANDE" and bilan["COMBLE"] == 1, "le fichier en cours est fini et gardé"
    assert len(list((tmp_path / CE.DOSSIER).rglob("*.parquet"))) == 1


def test_carnet_perdu_ou_modifie_est_repare_au_passage_suivant(tmp_path: Path, monkeypatch) -> None:
    _catalogue(tmp_path, ["BTC"])
    carte = _carte([[H0, H0 + 1]], ["BTC"])
    demandes = []
    data = b"fixture-carnet-verifie"

    def ranger(root, jour, heure, symbole, octets, now_ms):
        cible = CE.chemin(root, jour, heure, symbole)
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_bytes(octets)
        return 2

    def telecharger(nom):
        demandes.append(nom)
        return data

    monkeypatch.setattr(CE, "_ranger", ranger)

    def passage():
        return CE.executer(tmp_path, carte, budget_s=60, telecharger=telecharger, dormir=lambda _s: None,
                           maintenant=lambda: NOW_MS / 1000, journal=lambda _m: None)

    assert passage()["COMBLE"] == 1
    assert passage()["COMBLE"] == 0
    jour, heure, symbole = CE.heures_a_chercher(carte, now_ms=NOW_MS, symboles={"btc": "BTC"})[0]
    cible = CE.chemin(tmp_path, jour, heure, symbole)
    cible.write_bytes(b"X" * len(data))
    assert passage()["COMBLE"] == 1
    assert cible.read_bytes() == data
    cible.unlink()
    assert passage()["COMBLE"] == 1
    assert cible.read_bytes() == data
    assert len(demandes) == 3


def test_source_vide_est_reinterrogee_apres_delai(tmp_path: Path) -> None:
    _catalogue(tmp_path, ["BTC"])
    carte = _carte([[H0, H0 + 1]], ["BTC"])
    demandes = []

    def telecharger(nom):
        demandes.append(nom)
        return None

    def passage(jours):
        CE.executer(tmp_path, carte, budget_s=60, telecharger=telecharger, dormir=lambda _s: None,
                    maintenant=lambda: NOW_MS / 1000 + jours * JOUR_S, journal=lambda _m: None)

    passage(0)
    passage(0)
    assert len(demandes) == 1
    passage(2)
    assert len(demandes) == 2


def test_ancien_recu_reutilise_les_octets_sans_redemander(tmp_path: Path) -> None:
    import hashlib

    _catalogue(tmp_path, ["BTC"])
    carte = _carte([[H0, H0 + 1]], ["BTC"])
    jour, heure, symbole = CE.heures_a_chercher(carte, now_ms=NOW_MS, symboles={"btc": "BTC"})[0]
    cible = CE.chemin(tmp_path, jour, heure, symbole)
    cible.parent.mkdir(parents=True, exist_ok=True)
    data = b"fixture-carnet-original"
    cible.write_bytes(data)
    cle = "|".join((jour, heure, symbole))
    CE.sauver_etat(tmp_path, {"heures": {cle: {"statut": "COMBLE", "lignes": 2}}})
    (tmp_path / CE.MANIFESTE).write_text(json.dumps({
        "fichier": cible.relative_to(tmp_path).as_posix(), "octets": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }) + "\n", encoding="utf-8")
    demandes = []
    bilan = CE.executer(tmp_path, carte, budget_s=60, telecharger=demandes.append,
                        dormir=lambda _s: None, maintenant=lambda: NOW_MS / 1000, journal=lambda _m: None)
    assert bilan["deja_faites"] == 1
    assert demandes == []
    assert CE.charger_etat(tmp_path)["heures"][cle]["sha256"] == hashlib.sha256(data).hexdigest()


def test_le_rattrapage_cible_eth_si_btc_masque_son_trou(tmp_path: Path, monkeypatch) -> None:
    import carte_des_trous as CT

    m = H0 // 60
    # Trou ETH sur la dernière minute de 01 h et la première de 02 h.
    # BTC tient la famille couverte et ne doit déclencher aucun téléchargement.
    fragment = {"famille": "book_l2", "lignes": 100, "sans_horodatage": 0, "illisibles": 0,
                "secondes": [[H0, H0 + 7200]],
                "coins": {"BTC": [[m, m + 120]], "ETH": [[m, m + 58], [m + 61, m + 120]]}}
    carte = CT.assembler([fragment])
    assert carte["familles"]["book_l2"]["trous_s"] == []
    _catalogue(tmp_path, ["BTC", "ETH"])
    demandes = []
    data = b"fixture-carnet-ETH"

    def telecharger(nom):
        demandes.append(nom)
        return data

    def ranger(root, jour, heure, symbole, octets, now_ms):
        cible = CE.chemin(root, jour, heure, symbole)
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_bytes(octets)
        return 2

    monkeypatch.setattr(CE, "_ranger", ranger)
    bilan = CE.executer(tmp_path, carte, budget_s=60, telecharger=telecharger, dormir=lambda _s: None,
                        maintenant=lambda: NOW_MS / 1000, journal=lambda _m: None)
    assert bilan["COMBLE"] == 2
    assert {nom.split("/")[-2] for nom in demandes} == {"01", "02"}
    assert all(nom.endswith("/ETH_orderbook.parquet") for nom in demandes)
    carte["familles_incompletes"] = ["book_l2"]
    assert CE.heures_a_chercher(carte, now_ms=NOW_MS, symboles={"btc": "BTC", "eth": "ETH"}) == []


def test_fichier_externe_vide_ne_comble_jamais_une_heure(tmp_path: Path, monkeypatch) -> None:
    _catalogue(tmp_path, ["BTC"])
    carte = _carte([[H0, H0 + 1]], ["BTC"])
    monkeypatch.setattr(CE, "_ranger", lambda *_args: 0)

    def passage():
        return CE.executer(tmp_path, carte, budget_s=60, telecharger=lambda _f: b"parquet-sans-ligne",
                           dormir=lambda _s: None, maintenant=lambda: NOW_MS / 1000, journal=lambda _m: None)

    premier = passage()
    assert premier["COMBLE"] == 0
    assert premier["SOURCE_VIDE"] == 1
    assert premier["heures_a_reprendre"] == 1
    second = passage()
    assert second["SOURCE_VIDE_EN_ATTENTE"] == 1
    assert second["heures_a_reprendre"] == 1


def test_pilote_repare_journee_utc_y_compris_les_heures_sans_observation(tmp_path: Path, monkeypatch) -> None:
    _catalogue(tmp_path, ["BTC", "ETH"])
    jour = "2026-10-17"
    cible = (jour, ("BTC",))
    heures = CE.heures_du_pilote_utc(jour, ("btc", "BTC"), now_ms=NOW_MS, symboles={"btc": "BTC"})
    assert heures == [(jour, f"{h:02d}", "BTC") for h in range(24)]
    appels = []

    def ranger(root, date, heure, symbole, octets, now_ms):
        path = CE.chemin(root, date, heure, symbole)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(octets)
        return 2

    def telecharger(nom):
        appels.append(nom)
        return None if "/23/" in nom else b"archive-fixture"

    monkeypatch.setattr(CE, "_ranger", ranger)
    bilan = CE.executer(tmp_path, {}, budget_s=60, telecharger=telecharger, dormir=lambda _s: None,
                        maintenant=lambda: NOW_MS / 1000, journal=lambda _m: None, pilote_utc=cible)
    assert len(appels) == 24 and all(x.endswith("/BTC_orderbook.parquet") for x in appels)
    assert bilan["COMBLE"] == 23
    assert bilan["heures_a_reprendre_detail"] == [(jour, "23", "BTC")]
    assert bilan["couverture_continue_prouvee"] is False
    appels.clear()
    reprise = CE.executer(tmp_path, {}, budget_s=60, telecharger=telecharger, dormir=lambda _s: None,
                         maintenant=lambda: NOW_MS / 1000, journal=lambda _m: None, pilote_utc=cible)
    assert not appels
    assert reprise["heures_a_reprendre_detail"] == [(jour, "23", "BTC")]


def test_pilote_refuse_date_non_archivee_ou_marche_non_identifie():
    for jour, marches in (("20261017", ("BTC",)), ("2025-09-28", ("BTC",)),
                          ("2027-01-01", ("BTC",)), ("2026-10-17", ("BTC", "INCONNU"))):
        try:
            CE.heures_du_pilote_utc(jour, marches, now_ms=NOW_MS, symboles={"btc": "BTC"})
        except ValueError:
            pass
        else:
            raise AssertionError((jour, marches))


def test_les_contrats_d_actions_hip3_au_deux_points_sont_gardes_sous_windows(tmp_path: Path) -> None:
    """13/12/2026 : 5 249 heures-coins « XYZ:… » téléchargées puis PERDUES (WinError 87 : « : » interdit dans un nom
    de fichier Windows ; il ne restait qu'un fichier vide « XYZ »), et redemandées à chaque passage (~92 min du quota
    de 60/min). Le site garde son nom ; seul le nom du fichier local remplace « : »."""
    _catalogue(tmp_path, ["XYZ:TSLA"])
    octets, demandes = _parquet(), []

    def telecharger(fichier: str):
        demandes.append(fichier)
        return octets

    carte = _carte([[H0, H0 + 3600 - 1]], ["xyz:TSLA"])
    bilan = CE.executer(tmp_path, carte, budget_s=60, telecharger=telecharger, dormir=lambda _s: None,
                        maintenant=lambda: NOW_MS / 1000, journal=lambda _t: None)
    assert bilan["COMBLE"] == 1 and bilan["ECHEC"] == 0, bilan
    assert demandes and all("/XYZ:TSLA_orderbook.parquet" in d for d in demandes), "le nom du SITE ne change pas"
    (garde,) = list((tmp_path / CE.DOSSIER).rglob("*.parquet"))
    assert ":" not in garde.name and garde.read_bytes() == octets
    jour, heure = garde.parent.parent.name, garde.parent.name
    assert CE.lire_heure(tmp_path, jour, heure, "xyz:TSLA") is not None, "le labo relit l'heure rapatriée"
    demandes.clear()
    CE.executer(tmp_path, carte, budget_s=60, telecharger=telecharger, dormir=lambda _s: None,
                maintenant=lambda: NOW_MS / 1000, journal=lambda _t: None)
    assert demandes == [], "gardée une fois : plus jamais redemandée"


def test_les_coins_des_vaults_suivis_passent_d_abord_puis_les_plus_recents() -> None:
    """13/12/2026 (Florent : « rattrape absolument toutes les données qu'on a besoin pour le labo […] ultra
    rapidement ») : 2 h de carnets par passage, au rythme du site ; les coins que les vaults suivis détiennent (famille
    position) d'abord. Même total, même contenu : seul l'ordre change."""
    symboles = {"kpepe": "KPEPE", "btc": "BTC"}
    carte = _carte([[H0, H0 + 2 * 3600 - 1]], ["BTC", "kPEPE"])
    carte["familles"]["position"] = {"nature": "CONTINUE", "coins_noms": ["kPEPE"]}
    voulues = CE.heures_a_chercher(carte, now_ms=NOW_MS, symboles=symboles)
    assert [v[2] for v in voulues] == ["KPEPE", "KPEPE", "BTC", "BTC"]
    assert voulues[0][1] > voulues[1][1] and voulues[2][1] > voulues[3][1], "puis les plus récentes d'abord"
    sans = _carte([[H0, H0 + 2 * 3600 - 1]], ["BTC", "kPEPE"])
    assert sorted(CE.heures_a_chercher(sans, now_ms=NOW_MS, symboles=symboles)) == sorted(voulues)
