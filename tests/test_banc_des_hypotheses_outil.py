"""Banc des hypothèses : l'outil (cache, passage, registre). Chaque choix est écrit AVANT sa mesure, une hypothèse
n'est jamais mesurée deux fois, ce qui passe est gelé, et le registre lisible est réécrit à chaque passage."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import banc_des_hypotheses as O  # noqa: E402

from hl_observer.research import banc_hypotheses as B  # noqa: E402

JOUR0 = 1440 * 20139                     # minute du 21/02/2025 00:00 UTC : une journée commence pile


def _carnet(dossier: Path, nom: str, lignes: list[tuple[str, str, int, float, float, float]]) -> None:
    places, coins = np.array(["BIN", "HL"]), np.array(sorted({x[1] for x in lignes}))
    dossier.mkdir(parents=True, exist_ok=True)
    np.savez(dossier / f"{nom}.npz", q_places=places, q_coins=coins,
             q_place=np.array([list(places).index(x[0]) for x in lignes]), q_coin=np.array([list(coins).index(x[1]) for x in lignes]),
             q_minute=np.array([x[2] for x in lignes], dtype=np.int64), q_bid_fin=np.array([x[3] for x in lignes]),
             q_ask_fin=np.array([x[4] for x in lignes]), q_ts_fin=np.array([x[5] for x in lignes]))


def _flux(dossier: Path, nom: str, lignes: list[tuple[str, int, float, float, float]]) -> None:
    coins = np.array(sorted({x[0] for x in lignes}))
    dossier.mkdir(parents=True, exist_ok=True)
    np.savez(dossier / f"{nom}.npz", coins=coins, coin=np.array([list(coins).index(x[0]) for x in lignes]),
             minute=np.array([x[1] for x in lignes], dtype=np.int64), achat_usd=np.array([x[2] for x in lignes]),
             vente_usd=np.array([x[3] for x in lignes]), plus_gros_usd=np.array([x[4] for x in lignes]))


def test_le_cache_garde_hyperliquid_la_cotation_la_plus_recente_et_additionne_le_flux(tmp_path: Path) -> None:
    carnet, flux = tmp_path / O.MAGASIN / "carnet_bbo", tmp_path / O.MAGASIN / "flux"
    _carnet(carnet, "a", [("HL", "AAA", 10, 1.0, 1.1, 100.0), ("BIN", "AAA", 10, 5.0, 5.1, 300.0)])
    _carnet(carnet, "b", [("HL", "AAA", 10, 2.0, 2.1, 200.0), ("HL", "AAA", 11, 3.0, 3.1, 250.0)])
    _flux(flux, "a", [("AAA", 10, 100.0, 50.0, 70.0)])
    _flux(flux, "b", [("AAA", 10, 10.0, 5.0, 90.0)])
    chemin = O.construire_le_cache(tmp_path, dire=lambda _t: None)
    c = O.charger_le_cache(tmp_path)
    assert list(c["q_minute"]) == [10, 11] and list(c["q_bid"]) == [2.0, 3.0], "Binance écartée, la plus récente gardée"
    assert (c["f_achat"][0], c["f_vente"][0], c["f_gros"][0]) == (110.0, 55.0, 90.0)
    avant = chemin.stat().st_mtime_ns
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    assert chemin.stat().st_mtime_ns == avant, "rien de neuf au magasin : le cache n'est pas refait"


def _marche_qui_continue(tmp_path: Path, jours: int = 30) -> B.Hypothese:
    """Un marché où chaque hausse brusque de 60 pb continue de 200 pb dans les 10 minutes : « suivre » doit passer."""
    n = jours * 1440
    prix = np.full(n, 100.0)
    for k in range(1500, n - 200, 120):
        prix[k:k + 10] = 100.6
        prix[k + 10:k + 60] = 102.6
    minutes = JOUR0 + np.arange(n)
    _carnet(tmp_path / O.MAGASIN / "carnet_bbo", "m", [("HL", "AAA", int(m), float(p) - 0.005, float(p) + 0.005, float(m))
                                                       for m, p in zip(minutes, prix, strict=True)])
    _flux(tmp_path / O.MAGASIN / "flux", "m", [("AAA", int(m), 1000.0, 1000.0, 50.0) for m in minutes])
    return B.Hypothese("crypto", "mouvement", 50.0, 5, "suivre", 15, "aucun")


def test_un_passage_ecrit_ses_choix_avant_de_mesurer_gele_ce_qui_passe_et_ne_remesure_jamais(tmp_path: Path) -> None:
    h = _marche_qui_continue(tmp_path)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)          # ce que dépose le Certificateur (étape 3ter)
    assert O.passage(tmp_path, imposees=[h], ia=False, maj_magasin=False, dire=lambda _t: None) == 0
    lignes = O.lire_le_registre(tmp_path)
    types = [x["type"] for x in lignes]
    assert types.index("CHOIX") < types.index("MESURE"), "le choix est écrit avant la mesure"
    mesure = next(x for x in lignes if x["type"] == "MESURE")
    assert mesure["ident"] == h.ident and mesure["bilan"]["verdict"] == "RETENUE_POUR_L_AVANT"
    assert mesure["bilan"]["decouverte"]["net_moyen_pb"] > 50 and mesure["dollars_par_jour_100"]["confirmation"] > 0
    assert any(x["type"] == "GEL" and x["ident"] == h.ident for x in lignes)
    O.passage(tmp_path, imposees=[h], ia=False, maj_magasin=False, dire=lambda _t: None)
    assert sum(1 for x in O.lire_le_registre(tmp_path) if x["type"] == "MESURE") == 1, "jamais mesurée deux fois"
    assert any(x["type"] == "EN_AVANT" for x in O.lire_le_registre(tmp_path)), "la gelée est rejugée en avant"
    texte = (tmp_path / "docs" / "labo" / "REGISTRE_DES_STRATEGIES.md").read_text(encoding="utf-8")
    assert h.en_clair() in texte


def test_les_propositions_de_l_ia_sont_mesurees_avec_leur_raison_et_la_suite_complete_le_lot(tmp_path: Path) -> None:
    _marche_qui_continue(tmp_path, jours=12)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    voulue = B.Hypothese("crypto", "pic_volume", 5.0, 30, "contrer", 60, "ecart_serre")
    recu = []

    def demander(messages, schema):
        recu.append(messages[-1]["content"])
        return {"propositions": [{**voulue.en_dict(), "pourquoi": "les pics de volume s'essoufflent"},
                                 {"univers": "crypto", "declencheur": "mouvement", "seuil": 33, "fenetre_min": 5,
                                  "sens": "suivre", "duree_min": 15, "filtre": "aucun", "pourquoi": "seuil hors grammaire"}]}

    assert O.passage(tmp_path, combien=4, ia=True, demander=demander, maj_magasin=False, dire=lambda _t: None) == 0
    assert "GRAMMAIRE" in recu[0] and "Ne promets aucun gain" in recu[0]
    mesures = [x for x in O.lire_le_registre(tmp_path) if x["type"] == "MESURE"]
    assert len(mesures) == 4 and mesures[0]["ident"] == voulue.ident and mesures[0]["source"] == "ia"
    assert mesures[0]["pourquoi"] == "les pics de volume s'essoufflent"
    assert {m["source"] for m in mesures[1:]} <= {"voisin", "suite"}
    assert [m["n"] for m in mesures] == [1, 2, 3, 4], "chaque mesure porte son rang : la correction en tient compte"
    assert mesures[3]["bilan"]["hypotheses_mesurees"] == 4


def test_un_second_passage_simultane_est_refuse(tmp_path: Path) -> None:
    verrou = tmp_path / O.DOSSIER / O.VERROU
    verrou.parent.mkdir(parents=True)
    verrou.write_text(json.dumps({"pid": os.getppid()}), encoding="utf-8")
    assert O.passage(tmp_path, ia=False, maj_magasin=False, dire=lambda _t: None) == 2


def test_les_jours_se_decoupent_par_univers_la_ou_il_y_a_cotations_et_flux(tmp_path: Path) -> None:
    """4/12/2026 : les marchés à frais réduits ne sont collectés que depuis mi-novembre ; un découpage commun mettait
    presque toutes leurs données en confirmation."""
    carnet, flux = tmp_path / O.MAGASIN / "carnet_bbo", tmp_path / O.MAGASIN / "flux"
    q, f = [], []
    for j in range(30):
        for coin in ("AAA",) + (("xyz:B",) if j >= 20 else ()):
            q.append(("HL", coin, JOUR0 + j * 1440 + 5, 1.0, 1.1, 1.0))
            if j >= 2:                                      # le flux commence deux jours plus tard
                f.append((coin, JOUR0 + j * 1440 + 5, 1.0, 1.0, 1.0))
    _carnet(carnet, "a", q)
    _flux(flux, "a", f)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    c = O.charger_le_cache(tmp_path)
    dec, conf = O.jours_du_cache(c, "crypto")
    assert len(dec) + len(conf) == 27 and dec[0] == B.jour_de(JOUR0 + 2 * 1440), "jours 2 à 28 (le 29e, incomplet, écarté)"
    dec, conf = O.jours_du_cache(c, "frais_reduits")
    assert (len(dec), len(conf)) == (5, 4) and dec[0] == B.jour_de(JOUR0 + 20 * 1440)


def test_les_parts_meritees_se_mesurent_sur_la_confirmation_a_univers_egal() -> None:
    """Les méthodes de choix ne voient que la DÉCOUVERTE ; on les juge donc sur la CONFIRMATION de ce qu'elles ont
    choisi, comparée au hasard fixé d'avance dans le même univers (4/12/2026 : l'IA ne faisait pas mieux que le hasard,
    les voisines faisaient pire)."""
    def m(source: str, univers: str, conf: float) -> dict:
        return {"source": source, "hypothese": {"univers": univers}, "bilan": {"confirmation": {"net_moyen_pb": conf}}}

    mesures = ([m("suite", "frais_reduits", -5.0)] * 15 + [m("suite", "crypto", -15.0)] * 15
               + [m("ia", "frais_reduits", 0.0)] * 25 + [m("voisin", "frais_reduits", -9.0)] * 25)
    parts, texte = O.parts_meritees(mesures)
    assert parts["ia"] > 0.5, "l'IA fait 5 pb de mieux que le hasard du même univers : sa part monte"
    assert parts["voisin"] == O.PLANCHER_DES_PARTS, "les voisines font pire : plancher"
    assert "IA" in texte and "%" in texte
    defaut, _ = O.parts_meritees(mesures[:10])
    assert defaut == O.PARTS_PAR_DEFAUT, "trop peu de mesures pour juger : parts par défaut"


def test_le_cache_emporte_le_funding_et_la_prime_et_une_tenue_d_un_jour_se_mesure(tmp_path: Path) -> None:
    """4/12/2026 : familles lentes. Le funding prévu et la prime viennent du magasin ``etat_asset_ctx`` (cryptos)."""
    _marche_qui_continue(tmp_path, jours=8)
    minutes = JOUR0 + np.arange(8 * 1440)
    dossier = tmp_path / O.MAGASIN / "etat_asset_ctx"
    dossier.mkdir(parents=True)
    np.savez(dossier / "a.npz", coins=np.array(["AAA"]), coin=np.zeros(minutes.size, dtype=np.int32), minute=minutes,
             ts=minutes * 60_000, funding=np.full(minutes.size, 1e-4), premium_bps=np.full(minutes.size, 3.0))
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    serie = next(iter(O.series(O.charger_le_cache(tmp_path))))
    assert serie.funding is not None and np.nanmax(serie.funding) == 1e-4 and np.nanmax(serie.prime) == 3.0
    lente = B.Hypothese("crypto", "mouvement", 50.0, 5, "suivre", 1440, "aucun")
    trades = B.trades_de(lente, serie, frais_pb=4.5)
    assert trades, "le funding est connu : les tenues d'un jour se mesurent"


def test_le_banc_ne_fait_que_lire_le_coffre(tmp_path: Path) -> None:
    """4/12/2026 : « Toutes les données du dépôt doivent passer par le certificateur ». Sans les barres déposées par le
    Certificateur, le banc ne fabrique rien lui-même : il le dit et s'arrête (code 4)."""
    _marche_qui_continue(tmp_path, jours=8)
    dits = []
    assert O.passage(tmp_path, ia=False, dire=dits.append) == O.ATTENTE_DU_CERTIFICATEUR
    assert not (tmp_path / O.DOSSIER_DU_CACHE / O.CACHE).exists() and any("Certificateur" in d for d in dits)
    assert str(O.DOSSIER_DU_CACHE).replace("\\", "/").startswith("runtime/coffre_certifie/derives")
