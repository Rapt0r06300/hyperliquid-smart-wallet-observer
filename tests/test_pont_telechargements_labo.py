"""Le pont branché sur le CHEMIN RÉEL de la phase 1 : `fills_du_coffre` / `carnets_du_coffre` / `cluster_metaorders`.

Sans `lire_lignes`, rien ne change (le coffre reste lu comme avant) ; avec, les lignes téléchargées passent EXACTEMENT
les mêmes portes que celles du coffre : libellé, position déclarée, doublons, ancres, réception, identité de connexion.
"""
from __future__ import annotations

from decimal import Decimal

from hl_observer.backtesting import copy_vault_executable as cv
from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL
from hl_observer.backtesting.copy_vault_coffre_vers_labo import carnets_du_coffre, fills_du_coffre

NS = 1_000_000
T0 = 1_795_608_000_000
LEADER = "0x" + "1" * 40


def _ligne(tid, t, sp, cote="B", libelle="Open Long", sz="1"):
    f = {"user": LEADER, "coin": "BTC", "px": Decimal("100"), "sz": Decimal(sz), "side": cote, "time": t,
         "startPosition": Decimal(sp), "dir": libelle, "closedPnl": Decimal("0"), "hash": f"0x{tid:064x}", "oid": tid,
         "crossed": True, "fee": Decimal("0"), "tid": tid, "feeToken": "USDC", "twapId": None}
    ligne, motif = TL.ligne_de_fill(f, {tid: ("BTC", t, (t + 400) * NS)})
    assert motif is None
    return ligne


def test_sans_lecteur_le_coffre_absent_reste_dit(tmp_path):
    entrees, audit = fills_du_coffre(tmp_path, debut_ms=T0, fin_ms=T0 + 1)
    assert entrees == [] and audit["status"] == "COFFRE_ABSENT"
    carnets, audit = carnets_du_coffre(tmp_path, coins=["BTC"], debut_ms=T0, fin_ms=T0 + 1)
    assert carnets == {} and audit["status"] == "COFFRE_ABSENT"


def test_les_fills_telecharges_passent_les_portes_du_coffre_et_deviennent_des_renforcements(tmp_path):
    lignes = [_ligne(1, T0 + 1_000, "0"), _ligne(2, T0 + 2_000, "1"), _ligne(3, T0 + 3_000, "2", "A", "Close Long")]
    vu = []
    entrees, audit = fills_du_coffre(tmp_path, debut_ms=T0, fin_ms=T0 + 10_000,
                                     lire_lignes=lambda a, b: vu.append((a, b)) or iter(lignes))
    assert vu == [(T0, T0 + 10_000)]
    assert [e["action"] for e in entrees] == ["OPEN", "ADD", "CLOSE"]
    assert all(e["received_at_ms"] == e["ts_ms"] + 400 + TL.MARGE_FILL_MS for e in entrees)
    assert audit["familles"] == {"telechargements": {"shards": 0, "lus": 3, "rendus": 3}}


def test_un_renforcement_telecharge_est_un_signal_causal_date_par_sa_reception(tmp_path):
    lignes = [_ligne(1, T0 + 1_000, "1"), _ligne(2, T0 + 1_500, "2")]
    entrees, _ = fills_du_coffre(tmp_path, debut_ms=T0, fin_ms=T0 + 10_000, lire_lignes=lambda a, b: iter(lignes))
    metaordres, _ = cv.cluster_metaorders(entrees)
    assert len(metaordres) == 1
    m = metaordres[0]
    assert m["causal_forward_eligible"] is True
    # le métaordre est daté par la réception (observée + marge) de son PREMIER fill, jamais avant
    assert m["signal_ts_ms"] == T0 + 1_000 + 400 + TL.MARGE_FILL_MS


def _carnets_btc(debut, n, pas=12_400):
    rendus = []
    for k in range(n):
        evt = debut + k * pas
        lignes = [{"received_time": (evt + 900) * NS, "event_time": evt, "symbol": "BTC", "side": c,
                   "price": p, "quantity": "5"} for c, p in (("bid", "100"), ("ask", "101"))]
        rendus.append(lignes)
    carnets, _ = TL.carnets_depuis_instantanes([x for lot in rendus for x in lot], coin="BTC")
    return carnets


def test_les_carnets_telecharges_sont_gardes_autour_des_signaux(tmp_path):
    carnets = _carnets_btc(T0, 600)                       # ~2 h de carnets
    demandes = []

    def lire(coins, a, b):
        demandes.append((tuple(coins), a, b))
        return iter([c for c in carnets if a - 60_000 <= c["exchange_ts_ms"] <= b])

    signal = T0 + 600_000
    gardes, audit = carnets_du_coffre(tmp_path, coins=["BTC"], debut_ms=T0, fin_ms=T0 + 3_600_000,
                                      instants_par_coin={"BTC": [signal]}, lire_lignes=lire)
    assert len(demandes) == 1 and demandes[0][0] == ("BTC",)
    assert audit["familles"]["book_l2"]["lus"] > 0 and audit["carnets_gardes"] > 0
    assert audit["non_explique"] == 0
    btc = gardes["BTC"]
    assert all(c["connection_id"] == "cryptohftdata-l2:BTC" and c["causal_observation"] is True for c in btc)
    assert all(c["ts_ms"] == c["received_at_ms"] for c in btc)  # le rejeu date un carnet par sa réception
    assert min(c["ts_ms"] for c in btc) <= signal               # un carnet de référence avant le signal


def test_la_phase_1_prepare_une_tranche_depuis_les_telechargements_sans_lire_le_coffre(
    tmp_path, monkeypatch, capsys, publication_en_attente=False, source_indisponible=False,
):
    import importlib.util
    import json
    from pathlib import Path

    racine = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("outil_ldp_pont", racine / "tools" / "labo_deux_phases.py")
    outil = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(outil)
    monkeypatch.setattr(outil, "_memoire_libre_go", lambda: 32.0)

    def interdit(*_a, **_k):
        raise AssertionError("le coffre ne doit pas être lu pour un jour téléchargé")

    monkeypatch.setattr(outil, "positions_du_coffre", interdit)
    monkeypatch.setattr(outil, "positions_depuis_les_fills", interdit)
    carnets = _carnets_btc(T0, 600)

    class Lecteur:
        def __init__(self, attente=False):
            self.audit = {"fichiers": {"telecharges": 2, "pas_encore_publies": int(attente)}, "fills": {}}
            self.appels = [0]
            self.source_indisponible = attente and source_indisponible

        def instantane_audit(self):
            return dict(self.audit)

        def audit_depuis(self, instantane):
            return {**self.audit, "jours_sans_fills": []}

        def prendre_les_empreintes(self):                 # 1er appel : remise à zéro avant la tranche
            self.appels[0] += 1
            return {"sqd/2026-11-25.parquet": "ab" * 32, "cryptohftdata/trades/fixture": "cd" * 32,
                    "cryptohftdata/orderbook/fixture": "ef" * 32} if self.appels[0] == 2 else {}

        def lignes_fills(self, a, b):
            if self.source_indisponible:
                from hl_observer.backtesting.lecteur_telechargements import SourceTelechargeeEnAttente

                raise SourceTelechargeeEnAttente("dépôt privé et fournisseur temporairement indisponibles")
            return iter([_ligne(1, T0 + 600_000, "1"), _ligne(2, T0 + 600_500, "2")])

        def lignes_carnets(self, coins, a, b, *, instants_par_coin=None):
            assert instants_par_coin == {"BTC": [T0 + 600_000 + 400 + TL.MARGE_FILL_MS]}
            return iter([c for c in carnets if a - 60_000 <= c["exchange_ts_ms"] <= b])

    sortie = tmp_path / "phase1"
    tranches = [(T0, T0 + 3_600_000 - 1)]
    if publication_en_attente:
        attente = outil.phase_1(tmp_path, tranches, sortie, lecteur_telechargements=Lecteur(attente=True))
        assert attente["motif_arret"] == "SOURCE_TELECHARGEMENTS_EN_ATTENTE"
        assert attente["tranches_preparees"] == 0
        assert not list(sortie.iterdir())             # aucune tranche partielle n'a été publiée
    bilan = outil.phase_1(tmp_path, tranches, sortie, lecteur_telechargements=Lecteur())
    assert bilan["tranches_preparees"] == 1 and bilan["metaordres"] == 1 and bilan["carnets_gardes"] > 0
    (dossier,) = list(sortie.iterdir())
    provenance = json.loads((dossier / outil.PROVENANCE_TELECHARGEMENTS).read_text(encoding="utf-8"))
    assert provenance["schema"] == "hypersmart.tranche_telechargee.v2"
    # 15/12/2026, contre-audit de Grok Bot (n° 7) : chaque tranche garde l'empreinte des fichiers lus et les règles du
    # pont sous lesquelles elle a été faite, pour rejouer à l'identique ou voir qu'un fichier a changé.
    assert provenance["empreintes"]["sqd/2026-11-25.parquet"] == "ab" * 32
    assert provenance["regles_du_pont"] == TL.REGLES_DU_PONT
    assert "[TELECHARGEMENTS]" in capsys.readouterr().out


def test_la_tranche_est_reprise_apres_publication(tmp_path, monkeypatch, capsys):
    test_la_phase_1_prepare_une_tranche_depuis_les_telechargements_sans_lire_le_coffre(
        tmp_path, monkeypatch, capsys, publication_en_attente=True,
    )


def test_la_tranche_est_reprise_apres_indisponibilite_du_depot_et_du_fournisseur(tmp_path, monkeypatch, capsys):
    test_la_phase_1_prepare_une_tranche_depuis_les_telechargements_sans_lire_le_coffre(
        tmp_path, monkeypatch, capsys, publication_en_attente=True, source_indisponible=True,
    )


def test_le_manifeste_d_un_corpus_telecharge_dit_d_ou_il_vient(tmp_path, monkeypatch, capsys):
    from hl_observer.backtesting.copy_vault_labo_deux_phases import manifeste_de_provenance_locale

    test_la_phase_1_prepare_une_tranche_depuis_les_telechargements_sans_lire_le_coffre(tmp_path, monkeypatch, capsys)
    espace = tmp_path / "espace"
    espace.mkdir()
    m = manifeste_de_provenance_locale(tmp_path, corpus=tmp_path / "phase1", sortie=espace / "SAFE_INPUT_MANIFEST.json")
    assert m["source_du_corpus"] == "TELECHARGEMENTS" and m["champion_eligible"] is False and m["exploratory_only"] is True
    note = m["provenance_note"]
    assert "TÉLÉCHARGEMENTS" in note and "depuis le coffre" not in note and "EXPLORATOIRE" in note


def test_les_juges_8h_preparent_sans_carnets_depuis_les_telechargements(tmp_path, monkeypatch, capsys):
    """14/12/2026 : les juges « gros ordres 8 h » (coffre figé) préparent leurs signaux depuis les jours téléchargés,
    SANS carnets : aucun carnet n'est demandé au site, les signaux restent datés par leur réception."""
    import importlib.util
    import json
    from pathlib import Path

    racine = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("outil_ldp_pont_juges", racine / "tools" / "labo_deux_phases.py")
    outil = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(outil)
    monkeypatch.setattr(outil, "_memoire_libre_go", lambda: 32.0)

    def interdit(*_a, **_k):
        raise AssertionError("ni le coffre ni les carnets ne sont lus pour les juges 8 h")

    monkeypatch.setattr(outil, "positions_du_coffre", interdit)
    monkeypatch.setattr(outil, "positions_depuis_les_fills", interdit)

    class Lecteur:
        audit = {"fichiers": {"telecharges": 1}, "fills": {}}

        def instantane_audit(self):
            return dict(self.audit)

        def audit_depuis(self, instantane):
            return {**self.audit, "jours_sans_fills": []}

        def prendre_les_empreintes(self):
            return {"sqd/fixture.parquet": "ab" * 32, "cryptohftdata/trades/fixture": "cd" * 32}

        def lignes_fills(self, a, b):
            return iter([_ligne(1, T0 + 600_000, "1"), _ligne(2, T0 + 600_500, "2")])

        lignes_carnets = interdit

    sortie = tmp_path / "phase1"
    bilan = outil.phase_1(tmp_path, [(T0, T0 + 3 * 3_600_000 - 1)], sortie, lecteur_telechargements=Lecteur(),
                          sans_carnets=True)
    assert bilan["tranches_preparees"] == 1 and bilan["metaordres"] == 1
    (dossier,) = list(sortie.iterdir())
    assert (dossier / outil.MARQUE_SANS_CARNETS).exists() and (dossier / outil.PROVENANCE_TELECHARGEMENTS).exists()
    (ligne,) = [json.loads(x) for x in (dossier / "metaordres.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert ligne.get("coin") == "BTC"


def test_le_pont_lit_le_site_au_rythme_commun_du_labo(tmp_path, monkeypatch):
    """14/12/2026 : le téléchargement des prix de marque lit le même site en même temps ; le pont prend son tour dans
    le rythme COMMUN (cryptohftdata_rythme) au lieu de sa pause à lui."""
    import importlib.util
    import sys
    from pathlib import Path

    racine = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("outil_ldp_pont_rythme", racine / "tools" / "labo_deux_phases.py")
    outil = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(outil)
    import cryptohftdata_reseau
    import cryptohftdata_rythme as RY
    import hydromancer_fills

    class Client:
        def __init__(self, *_a, **_k):
            self.lire = lambda cle: b"x"

    monkeypatch.setattr(cryptohftdata_reseau, "ClientCHD", Client)
    monkeypatch.setattr(hydromancer_fills, "adresses_du_labo", lambda _w: ["0xabc"])
    dormis: list[float] = []
    monkeypatch.setattr(RY.time, "sleep", dormis.append)
    lecteur = outil.lecteur_des_telechargements(tmp_path)
    assert lecteur.pause_s == 0.0
    assert lecteur.lire_chd("a") == b"x" and lecteur.lire_chd("b") == b"x"
    assert (tmp_path / RY.FICHIER).is_file() and len(dormis) == 1
    assert "cryptohftdata_rythme" in sys.modules


def test_la_provenance_ne_valide_pas_une_heure_pas_encore_publiee():
    import pytest

    from hl_observer.backtesting.copy_vault_labo_deux_phases import _verifier_provenance_directe

    preuve = {
        "schema": "hypersmart.tranche_telechargee.v2",
        "tranche": [1, 2],
        "regles_du_pont": {"version": "test"},
        "audit_lecteur": {"jours_sans_fills": [], "fichiers": {"pas_encore_publies": 1}},
        "audit_fills": {}, "audit_carnets": {}, "empreintes": {"sqd/jour.parquet": "a" * 64},
    }
    with pytest.raises(ValueError, match="pas encore publi"):
        _verifier_provenance_directe(preuve, [1, 2], metaordres=0, carnets=0)
    preuve["audit_lecteur"]["fichiers"]["pas_encore_publies"] = 0
    _verifier_provenance_directe(preuve, [1, 2], metaordres=0, carnets=0)
