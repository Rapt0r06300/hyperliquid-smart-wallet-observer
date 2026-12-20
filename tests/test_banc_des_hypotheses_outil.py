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


def test_les_parts_refusent_les_confirmations_non_finies_ou_booleennes() -> None:
    def mesure(source, valeur):
        return {"source": source, "hypothese": {"univers": "crypto"},
                "bilan": {"confirmation": {"net_moyen_pb": valeur}}}

    mesures = ([mesure("suite", -5.0) for _ in range(25)]
               + [mesure("ia", v) for v in [float("nan"), float("inf"), True] * 10])
    parts, texte = O.parts_meritees(mesures)
    assert parts["ia"] == O.PARTS_PAR_DEFAUT["ia"]
    assert "ia : trop tôt" in texte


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


def test_la_cli_dit_l_etat_du_registre_et_ne_refuse_plus_le_banc(tmp_path: Path, monkeypatch, capsys) -> None:
    """9/12/2026, Florent : « Pour le banc des hypothèses oui si ça peut nous permettre d'avoir potentiellement un pnl
    positif ! ». Le banc coupé le 6/12 (DISABLED_BY_SCOPE) est rallumé : la ligne de commande répond de nouveau."""
    registre = tmp_path / O.DOSSIER / O.REGISTRE
    registre.parent.mkdir(parents=True)
    registre.write_text(json.dumps({"type": "MESURE", "ident": "h1", "n": 1, "bilan": {"verdict": "RIEN"}}), encoding="utf-8")
    monkeypatch.setattr(O, "RACINE", tmp_path)
    assert O.main(["--etat"]) == 0
    sortie = capsys.readouterr()
    assert "DISABLED_BY_SCOPE" not in sortie.out + sortie.err
    assert f"1 hypothèses mesurées sur {len(B.toutes_les_hypotheses())}" in sortie.out and "0 gelée" in sortie.out

def test_le_banc_passe_la_duree_de_tenue_aux_bornes_de_la_mesure_et_du_jugement_en_avant(tmp_path: Path, monkeypatch) -> None:
    """9/12/2026 : les bornes tiennent compte du chevauchement des tenues ; l'outil doit leur donner la durée."""
    h = _marche_qui_continue(tmp_path)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    vus: list[tuple[str, object]] = []
    vrai_bilan, vrai_juge = B.bilan, B.juger_en_avant

    def bilan(*a, **k):
        vus.append(("bilan", k.get("duree_min")))
        return vrai_bilan(*a, **k)

    def juge(*a, **k):
        vus.append(("avant", k.get("duree_min")))
        return vrai_juge(*a, **k)

    monkeypatch.setattr(B, "bilan", bilan)
    monkeypatch.setattr(B, "juger_en_avant", juge)
    assert O.passage(tmp_path, imposees=[h], ia=False, maj_magasin=False, dire=lambda _t: None) == 0
    O.passage(tmp_path, imposees=[h], ia=False, maj_magasin=False, dire=lambda _t: None)
    assert ("bilan", h.duree_min) in vus and ("avant", h.duree_min) in vus

def _cache_d_un_contrat_sans_etat(coin: str = "xyz:AAA", jours: int = 4) -> dict:
    n = jours * 1440
    minutes = np.arange(n, dtype=np.int64) + 1_000_020
    prix = 100.0 + np.sin(np.arange(n) / 500.0)
    return {"coins": np.array([coin]), "q_code": np.zeros(n, dtype=np.int32), "q_minute": minutes, "q_bid": prix - 0.01,
            "q_ask": prix + 0.01, "f_code": np.zeros(n, dtype=np.int32), "f_minute": minutes, "f_achat": np.full(n, 1000.0),
            "f_vente": np.full(n, 300.0), "f_gros": np.full(n, 10.0)}


def test_le_funding_reel_heure_par_heure_complete_un_contrat_sans_etat_minute_par_minute() -> None:
    """9/12/2026 : nos collectes n'ont pas l'état minute par minute (funding prévu) des contrats xyz: ; sans funding, une
    tenue longue n'est pas comptée, donc une hypothèse gelée sur ces marchés ne pourrait jamais être jugée EN AVANT. Le
    funding RÉEL de chaque heure (famille funding_history du coffre) la complète ; il ne remplace jamais l'état mesuré."""
    cache = _cache_d_un_contrat_sans_etat()
    heures = np.arange(1_000_020, 1_000_020 + 4 * 1440, 60, dtype=np.int64)
    funding = {"xyz:AAA": (heures, np.full(heures.size, 1e-5), np.full(heures.size, 2.0))}
    sans = next(iter(O.series(cache)))
    avec = next(iter(O.series(cache, funding=funding)))
    assert sans.funding is None and int(np.isfinite(avec.funding).sum()) == heures.size
    h = B.Hypothese("frais_reduits", "desequilibre", 0.3, 5, "suivre", 1440, "aucun")
    frais = lambda _coin: 0.9  # noqa: E731
    assert O.trades_par_hypothese([h], cache, frais)[h.ident] == [], "funding inconnu : la tenue longue n'est pas comptée"
    comptes = O.trades_par_hypothese([h], cache, frais, funding=funding)[h.ident]
    assert comptes, "avec le funding réel, la tenue longue est mesurée"

def test_le_banc_lit_le_funding_du_coffre_sans_jamais_fabriquer_le_fichier_derive(tmp_path: Path) -> None:
    """9/12/2026 (défaut de branchement) : le banc appelait ``magasin_externe.funding_horaire``, qui RÉÉCRIT le fichier
    dérivé quand il est périmé : le labo fabriquait une donnée dérivée sans le Certificateur. Il lit seulement."""
    import magasin_externe as mx

    shard = tmp_path / "runtime" / "coffre_certifie" / "funding_history" / "f.jsonl"
    shard.parent.mkdir(parents=True)
    shard.write_text(json.dumps({"coin": "xyz:AAA", "ts_ms": 3_600_000 * 500_000, "funding": 1e-5, "premium": 2e-4}) + chr(10),
                     encoding="utf-8")
    (tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"famille": "funding_history", "shard": "runtime/coffre_certifie/funding_history/f.jsonl", "sha256": "abc"}]}), encoding="utf-8")
    assert O.funding_du_coffre(tmp_path) == {} and not (tmp_path / mx.FUNDING).exists(), "rien de déposé : rien de fabriqué"
    mx.funding_horaire(tmp_path)                       # ce que fait le Certificateur (étape des données dérivées)
    lu = O.funding_du_coffre(tmp_path)
    assert list(lu) == ["xyz:AAA"] and float(lu["xyz:AAA"][1][0]) == 1e-5


def test_un_passage_qui_a_ecrit_ses_choix_mesure_toujours_son_premier_lot(tmp_path: Path) -> None:
    """9/12/2026, passage n° 101 : l'IA (réflexion sans plafond) avait mangé tout le budget de temps, et le passage a écrit
    12 choix sans en mesurer AUCUN — le travail de l'IA perdu, des choix sans mesure. Un passage qui a écrit ses choix
    mesure au moins son premier lot (ses premiers choix) ; le budget ne coupe que les lots suivants."""
    _marche_qui_continue(tmp_path, jours=12)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    assert O.passage(tmp_path, combien=8, budget_s=0.0, ia=False, maj_magasin=False, dire=lambda _t: None) == 0
    lignes = O.lire_le_registre(tmp_path)
    choix = [x["ident"] for x in lignes if x["type"] == "CHOIX"]
    mesures = [x["ident"] for x in lignes if x["type"] == "MESURE"]
    assert len(choix) == 8 and mesures == choix[:4], "le premier lot est mesuré, les suivants attendent le budget"


def test_les_trades_d_un_passage_portent_la_part_du_marche_de_leur_univers() -> None:
    """9/12/2026 : l'index de marché se construit dans le MÊME passage sur les marchés (une seule lecture des séries)."""
    cache = _cache_d_un_contrat_sans_etat()
    heures = np.arange(1_000_020, 1_000_020 + 4 * 1440, 60, dtype=np.int64)
    funding = {"xyz:AAA": (heures, np.full(heures.size, 1e-5), np.full(heures.size, 2.0))}
    h = B.Hypothese("frais_reduits", "desequilibre", 0.3, 5, "suivre", 1440, "aucun")
    comptes = O.trades_par_hypothese([h], cache, lambda _coin: 0.9, funding=funding)[h.ident]
    assert comptes and all(t.marche_pb is not None for t in comptes)
    seul = comptes[0]                                  # un seul marché dans l'univers : le marché, c'est lui
    serie = next(iter(O.series(cache, funding=funding)))
    i, j = seul.entree_min - serie.debut, seul.sortie_min - serie.debut
    mid = (serie.bid + serie.ask) / 2
    assert abs(seul.marche_pb - seul.sens * float(np.log(mid[j] / mid[i])) * 1e4) < 1e-6


def test_un_passage_limite_a_une_zone_ne_choisit_que_dans_la_zone_et_le_dit(tmp_path: Path) -> None:
    """11/12/2026 : ``--zone-ouverte`` ne mesure que ce que les lois laissent ouvert. Hors de la zone, une hypothèse est
    écartée comme un univers sans assez de jours : l'ordre fixé d'avance ne bouge pas, rien n'est rangé autrement."""
    _marche_qui_continue(tmp_path, jours=12)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    dits: list[str] = []
    assert O.passage(tmp_path, combien=8, ia=False, maj_magasin=False, dire=dits.append,
                     zone=lambda h: h.duree_min >= B.DUREE_LENTE_MIN, nom_de_zone="tenues longues") == 0
    lignes = O.lire_le_registre(tmp_path)
    choix = [B.Hypothese.depuis(x["hypothese"]) for x in lignes if x["type"] == "CHOIX"]
    assert choix and all(h.duree_min >= B.DUREE_LENTE_MIN for h in choix)
    assert next(x for x in lignes if x["type"] == "PASSAGE")["zone"] == "tenues longues"
    assert any("tenues longues" in t for t in dits)


def test_zone_d_abord_revient_a_toute_la_grammaire_quand_la_zone_n_a_plus_rien(tmp_path: Path) -> None:
    """11/12/2026 : « d'abord » = la zone tant qu'il y reste une hypothèse mesurable, puis toute la grammaire (le pilote ne
    doit pas se mettre au repos parce qu'une zone est finie). Ici le marché synthétique n'a que des cryptos : la zone des
    frais réduits n'a rien de mesurable, le passage choisit donc dans toute la grammaire, et le dit."""
    _marche_qui_continue(tmp_path, jours=12)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    dits: list[str] = []
    assert O.passage(tmp_path, combien=8, ia=False, maj_magasin=False, dire=dits.append, zone=B.dans_la_zone_ouverte,
                     nom_de_zone="zone vide", zone_d_abord=True) == 0
    lignes = O.lire_le_registre(tmp_path)
    assert len([x for x in lignes if x["type"] == "CHOIX"]) == 8
    assert "zone" not in next(x for x in lignes if x["type"] == "PASSAGE")
    assert any("zone vide" in t and "toute la grammaire" in t for t in dits)


def test_auto_passe_a_nos_collectes_quand_la_zone_est_mesuree_sur_l_externe() -> None:
    """11/12/2026 : le pilote demande la zone seule. « auto » doit regarder la ZONE : sinon l'externe, à qui il reste des
    hypothèses réfutées hors zone, serait choisi pour toujours et le banc ne lirait jamais nos nouveaux jours."""
    zone = [h for h in B.toutes_les_hypotheses() if B.dans_la_zone_ouverte(h)]
    toutes = [{"ident": h.ident, "donnees": "externe"} for h in zone]
    assert O.donnees_auto(True, toutes, zone=B.dans_la_zone_ouverte) == "alina"
    assert O.donnees_auto(True, toutes[:-1], zone=B.dans_la_zone_ouverte) == "externe"
    assert O.donnees_auto(True, toutes, zone=None) == "externe", "sans zone, il reste le reste de la grammaire"
    assert O.donnees_auto(False, [], zone=B.dans_la_zone_ouverte) == "alina"

# ====================================================================================== 11/12/2026 : gel exploratoire
def _bilan_positif(*, prix=B.METHODE_PRIX, conf=0.02, hm=(-1.0, 2.0)) -> dict:
    def etape(net, h, t, g):
        return {"trades": t, "grappes": g, "net_moyen_pb": net, "hors_marche_moyen_pb": h, "trades_par_jour": 1.0}
    return {"decouverte": etape(0.03, hm[0], 40, 12), "confirmation": etape(conf, hm[1], 25, 6), "verdict": "RIEN",
            "methode_bornes": B.METHODE_BORNES, "methode_prix": prix}


def test_les_mesures_passees_positives_aux_deux_etapes_sont_gelees_a_l_essai_une_seule_fois() -> None:
    h1, h2, h3, h4 = (B.Hypothese("frais_reduits", "prime", s, 5, "contrer", 4320, "aucun") for s in (10.0, 25.0, 50.0, 100.0))
    jours = {"frais_reduits": {"decouverte": ["2026-04-08", "2026-08-26"], "confirmation": ["2026-08-27", "2026-11-28"]}}
    autres = {"frais_reduits": {"decouverte": ["2026-05-01", "2026-09-01"], "confirmation": ["2026-09-02", "2026-12-05"]}}
    lignes = [{"type": "PASSAGE", "n": 1, "jours": jours}]
    for h, b in ((h1, _bilan_positif()), (h2, _bilan_positif(prix=None)), (h3, _bilan_positif(conf=-0.5)),
                 (h4, _bilan_positif())):
        lignes += [{"type": "CHOIX", "passage": 1, "ident": h.ident, "hypothese": h.en_dict()},
                   {"type": "MESURE", "ident": h.ident, "hypothese": h.en_dict(), "bilan": b, "donnees": "externe"}]
    lignes += [{"type": "GEL_EXPLORATOIRE", "ident": h4.ident}, {"type": "PASSAGE", "n": 2, "jours": autres},
               {"type": "CHOIX", "passage": 2, "ident": h1.ident, "hypothese": h1.en_dict()}]
    gels = O.gels_exploratoires_manquants(lignes)
    assert [g["ident"] for g in gels] == [h1.ident], "méthodes actuelles, net > 0 aux deux étapes, jamais deux fois"
    g = gels[0]
    assert g["type"] == "GEL_EXPLORATOIRE" and g["statut"] == "NON_PROUVE" and g["porte_par_le_marche"] is True
    assert g["gel_jour"] == "2026-11-28", "le jour du gel est celui du passage qui l'a MESURÉE, pas d'un choix plus tard"
    assert g["hypothese"] == h1.en_dict() and g["donnees"] == "externe" and g["bilan"]["verdict"] == "RIEN"


def test_un_passage_gele_a_l_essai_une_mesure_positive_que_la_correction_refuse(tmp_path: Path, monkeypatch) -> None:
    h = _marche_qui_continue(tmp_path)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    vrai_bilan = B.bilan

    def bilan_refuse(*a, **k):                     # positive aux deux étapes, mais refusée par la correction
        return {**vrai_bilan(*a, **k), "verdict": "RIEN"}

    monkeypatch.setattr(O.B, "bilan", bilan_refuse)
    dit: list[str] = []
    assert O.passage(tmp_path, imposees=[h], ia=False, maj_magasin=False, dire=dit.append) == 0
    lignes = O.lire_le_registre(tmp_path)
    assert not any(x["type"] == "GEL" for x in lignes)
    gel = [x for x in lignes if x["type"] == "GEL_EXPLORATOIRE"]
    assert len(gel) == 1 and gel[0]["ident"] == h.ident and gel[0]["statut"] == "NON_PROUVE"
    passage = next(x for x in lignes if x["type"] == "PASSAGE")
    assert gel[0]["gel_jour"] == passage["jours"]["crypto"]["confirmation"][1]
    assert any("GEL À L'ESSAI" in t and "pas une preuve" in t for t in dit)


def test_les_gels_a_l_essai_sont_juges_en_avant_a_part_et_corriges_pour_leur_nombre(tmp_path: Path) -> None:
    h = _marche_qui_continue(tmp_path)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    autre = B.Hypothese("crypto", "mouvement", 50.0, 5, "suivre", 60, "aucun")
    for x in (h, autre):
        O.ajouter(tmp_path, {"type": "GEL_EXPLORATOIRE", "ident": x.ident, "hypothese": x.en_dict(),
                             "gel_jour": B.jour_de(JOUR0 + 10 * 1440), "statut": "NON_PROUVE"})
    cache, frais = O.charger_le_cache(tmp_path), O.frais_des_marches(tmp_path)
    assert O.juger_les_gelees(tmp_path, O.lire_le_registre(tmp_path), cache, frais, lambda _t: None) == 2
    lignes = O.lire_le_registre(tmp_path)
    assert not any(x["type"] == "EN_AVANT" for x in lignes), "jamais compté comme le jugement d'un gel strict"
    juges = {x["ident"]: x["jugement"] for x in lignes if x["type"] == "EN_AVANT_EXPLORATOIRE"}
    assert set(juges) == {h.ident, autre.ident} and {j["en_competition"] for j in juges.values()} == {2}
    assert juges[h.ident]["trades"] > 0
    assert O.juger_les_gelees(tmp_path, lignes, cache, frais, lambda _t: None) == 0, "une fois par jour"

# ====================================================================================== 11/12/2026 : tri des K meilleures
def _mesure_tri(h: B.Hypothese, *, t_dec: float, conf_moy: float, fin: str = "2026-11-28") -> dict:
    def etape(moy, se, t, g):
        return {"trades": t, "grappes": g, "net_moyen_pb": moy, "moyenne_grappes_pb": moy, "erreur_type_pb": se}
    return {"type": "MESURE", "ident": h.ident, "hypothese": h.en_dict(), "fin_confirmation": fin, "donnees": "externe",
            "bilan": {"decouverte": etape(t_dec, 1.0, 60, 20), "confirmation": etape(conf_moy, 1.0, 40, 10), "verdict": "RIEN",
                      "methode_bornes": B.METHODE_BORNES, "methode_prix": B.METHODE_PRIX}}


def test_une_campagne_de_tri_est_declaree_avant_ses_mesures_puis_close_une_seule_fois() -> None:
    hs = [B.Hypothese("frais_reduits", "prime", s, 5, "contrer", 4320, f) for s in (10.0, 25.0) for f in ("aucun", "ecart_serre")]
    assert O.tri_k_a_faire([], taille=3, k=1) == [
        {"type": "PROTOCOLE_TRI_K", "campagne": 1, "taille": 3, "k": 1, "risque": B.RISQUE_FAMILLE, "regle": O.REGLE_DU_TRI_K}]
    avant = _mesure_tri(hs[3], t_dec=50.0, conf_moy=50.0)               # mesurée AVANT la déclaration : hors campagne
    protocole = {"type": "PROTOCOLE_TRI_K", "campagne": 1, "taille": 3, "k": 1, "risque": 0.05}
    lignes = [avant, protocole, _mesure_tri(hs[0], t_dec=2.0, conf_moy=5.0), _mesure_tri(hs[1], t_dec=9.0, conf_moy=1.0)]
    assert O.tri_k_a_faire(lignes, taille=100, k=5) == [], "campagne ouverte : rien à clore, rien à ouvrir"
    lignes.append(_mesure_tri(hs[2], t_dec=1.0, conf_moy=9.0, fin="2026-12-01"))
    ajouts = O.tri_k_a_faire(lignes, taille=100, k=5)
    tri, = [x for x in ajouts if x["type"] == "TRI_K"]
    assert tri["campagne"] == 1 and tri["k"] == 1 and tri["mesures"] == 3, "la règle écrite (3, k=1), pas celle du jour"
    assert [c["ident"] for c in tri["choisies"]] == [hs[1].ident], "classée par la découverte seule"
    assert tri["choisies"][0]["verdict"] == "ECHOUE_TRI_K" and not any(x["type"] == "GEL" for x in ajouts)
    assert ajouts[-1] == {"type": "PROTOCOLE_TRI_K", "campagne": 2, "taille": 100, "k": 5, "risque": B.RISQUE_FAMILLE,
                          "regle": O.REGLE_DU_TRI_K}
    assert O.tri_k_a_faire(lignes + ajouts, taille=100, k=5) == [], "jamais close deux fois"


def test_une_retenue_du_tri_est_gelee_au_dernier_jour_de_sa_confirmation() -> None:
    hs = [B.Hypothese("frais_reduits", "prime", s, 5, "contrer", 4320, "aucun") for s in (10.0, 25.0)]
    lignes = [{"type": "PROTOCOLE_TRI_K", "campagne": 1, "taille": 2, "k": 1, "risque": 0.05},
              _mesure_tri(hs[0], t_dec=9.0, conf_moy=3.0, fin="2026-12-01"), _mesure_tri(hs[1], t_dec=1.0, conf_moy=9.0)]
    ajouts = O.tri_k_a_faire(lignes, taille=2, k=1)
    gel, = [x for x in ajouts if x["type"] == "GEL"]
    assert gel["ident"] == hs[0].ident and gel["gel_jour"] == "2026-12-01" and gel["origine"] == "tri_k"
    assert gel["campagne"] == 1 and gel["hypothese"] == hs[0].en_dict()


def test_un_passage_declare_la_campagne_avant_de_mesurer_et_note_la_fin_de_la_confirmation(tmp_path: Path) -> None:
    h = _marche_qui_continue(tmp_path)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    assert O.passage(tmp_path, imposees=[h], ia=False, maj_magasin=False, dire=lambda _t: None) == 0
    lignes = O.lire_le_registre(tmp_path)
    types = [x["type"] for x in lignes]
    assert types.index("PROTOCOLE_TRI_K") < types.index("MESURE")
    mesure = next(x for x in lignes if x["type"] == "MESURE")
    passage = next(x for x in lignes if x["type"] == "PASSAGE")
    assert mesure["fin_confirmation"] == passage["jours"]["crypto"]["confirmation"][1]
    assert "moyenne_grappes_pb" in mesure["bilan"]["decouverte"]


# ====================================================================================== 11/12/2026 : mouvement propre
def _serie_plate(coin: str, saut: bool) -> B.Serie:
    n = 3000
    minutes = np.arange(n, dtype=np.int64) + 1_000_000
    mid = np.full(n, 100.0)
    if saut:
        mid[2000:] = 100.6
    un = np.ones(n)
    return B.Serie.depuis(coin, minutes, mid - 0.01, mid + 0.01, minutes, un * 1000, un * 1000, un * 10)


def test_le_mouvement_propre_se_mesure_contre_l_index_complet_de_l_univers() -> None:
    """Le marché qui saute seul passe EN PREMIER : un index bâti au fil du passage ne contiendrait que lui (mouvement
    propre nul) ; l'index doit être complet (premier passage) avant de mesurer (second passage)."""
    h = B.Hypothese("crypto", "relatif", 50.0, 5, "contrer", 60, "aucun")
    passages = []

    def fournir():
        passages.append(1)
        return iter([_serie_plate("AAA", True)] + [_serie_plate(f"B{k}", False) for k in range(9)])

    t = O.trades_par_hypothese([h], {}, lambda c: 4.5, fournir=fournir)[h.ident]
    assert [(x.coin, x.minute - 1_000_000, x.sens) for x in t] == [("AAA", 2000, -1)]
    assert len(passages) == 2, "deux lectures seulement quand un mouvement propre est au lot"
    autre = B.Hypothese("crypto", "mouvement", 50.0, 5, "contrer", 60, "aucun")
    passages.clear()
    O.trades_par_hypothese([autre], {}, lambda c: 4.5, fournir=fournir)
    assert len(passages) == 1, "sans mouvement propre, une seule lecture comme avant"
