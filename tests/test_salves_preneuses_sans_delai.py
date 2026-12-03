"""La borne haute « sans délai » des salves preneuses des leaders sur les marchés à frais réduits (3/12/2026).

Ce que ces tests verrouillent : le protocole (rien ne se choisit après coup), la mesure d'un signal (cotation de
référence, d'entrée et de sortie ; refus quand une cotation manque, est trop vieille ou vient d'une autre connexion),
le sens, les coûts (écart à l'entrée et à la sortie + frais du marché), et la règle du regard unique (rien ne se
mesure sans pré-enregistrement, ni deux fois, ni sur des entrées qui ont changé).
"""
from __future__ import annotations

import gzip
import importlib.util
import json
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))
_spec = importlib.util.spec_from_file_location("salves_preneuses_sans_delai", RACINE / "tools" / "salves_preneuses_sans_delai.py")
S = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = S
_spec.loader.exec_module(S)

T0 = 1_794_528_000_000          # 13/11/2026 00:00 UTC (premier jour de découverte)


def _cotations(*points, connexion="c1", epoque=0):
    """points = (décalage en s depuis T0, acheteur, vendeur[, connexion])."""
    cot = S.Cotations()
    for point in points:
        decalage, bid, ask = point[:3]
        cot.ajouter(T0 + int(decalage * 1000), bid, ask, point[3] if len(point) > 3 else connexion, epoque)
    cot.trier()
    return cot


# ───────────────────────── le protocole ─────────────────────────

def test_le_protocole_est_verrouille():
    p = S.PROTOCOLE
    assert p["delai_d_entree_ms"] == 2_000 and p["horizons_s"] == [60, 300, 900]
    assert (p["retard_max_reference_ms"], p["retard_max_entree_ms"], p["retard_max_sortie_ms"]) == (60_000, 30_000, 60_000)
    assert p["classes"] == ["TOUS", "GROS_ORDRE"] and p["gros_ordre_usd"] == 10_000.0 and p["sens"] == ["SUIVRE", "INVERSER"]
    assert p["ecart_max_a_l_entree_pb"] == 3.0
    assert p["decouverte_jours_utc"] == [f"2026-11-{j:02d}" for j in range(13, 22)]
    assert p["confirmation_jours_utc"] == [f"2026-11-{j:02d}" for j in range(22, 30)]
    assert p["regle"] == {"niveau_decouverte": 0.99, "niveau_confirmation": 0.95, "tirages": 2000, "graine": 20261203,
                          "grappes_min_decouverte": 100, "grappes_min_confirmation": 50}
    assert "BORNE HAUTE" in p["lecture"] and "pas vierges" in p["deja_vu"]


# ───────────────────────── la mesure d'un signal ─────────────────────────

def test_la_mesure_prend_la_reference_avant_le_fill_l_entree_apres_le_delai_et_les_sorties_apres_les_durees():
    cot = _cotations((-5, 99.99, 100.01), (1, 100.04, 100.06), (3, 100.09, 100.11), (40, 100.0, 100.02),
                     (63, 100.19, 100.21), (200, 100.1, 100.12), (304, 100.29, 100.31), (904, 99.89, 99.91))
    m = S.mesurer_sans_delai(cot, T0, 1, horizons_ms=[60_000, 300_000, 900_000])
    assert m["entree_ms"] == T0 + 3_000, "première cotation au moins 2 s après le fill (celle d'1 s est trop tôt)"
    assert m["delai_pb"] == pytest.approx(10.0, abs=1e-6), "100 -> 100,10 entre la référence et l'entrée"
    assert m["demi_ecart_entree_pb"] == pytest.approx(0.01 / 100.10 * 1e4, rel=1e-9)
    h60, h300, h900 = (m["horizons"][h] for h in (60_000, 300_000, 900_000))
    assert h60["mouvement_pb"] == pytest.approx((100.20 - 100.10) / 100.10 * 1e4, rel=1e-9), "sortie à 63 s (>= 3 + 60)"
    assert h300["mouvement_pb"] == pytest.approx((100.30 - 100.10) / 100.10 * 1e4, rel=1e-9)
    assert h900["mouvement_pb"] == pytest.approx((99.90 - 100.10) / 100.10 * 1e4, rel=1e-9)
    assert h60["ecart_pb"] == pytest.approx(0.01 / 100.10 * 1e4 + 0.01 / 100.20 * 1e4, rel=1e-9)


def test_le_sens_vendeur_retourne_les_mouvements():
    cot = _cotations((-5, 99.99, 100.01), (3, 100.09, 100.11), (63, 100.19, 100.21))
    achat = S.mesurer_sans_delai(cot, T0, 1, horizons_ms=[60_000])
    vente = S.mesurer_sans_delai(cot, T0, -1, horizons_ms=[60_000])
    assert vente["delai_pb"] == pytest.approx(-achat["delai_pb"])
    assert vente["horizons"][60_000]["mouvement_pb"] == pytest.approx(-achat["horizons"][60_000]["mouvement_pb"])
    assert vente["horizons"][60_000]["ecart_pb"] == pytest.approx(achat["horizons"][60_000]["ecart_pb"]), "l'écart se paie dans les deux sens"


@pytest.mark.parametrize("points, refus", [
    ([(3, 100.0, 100.02), (63, 100.0, 100.02)], "REFERENCE_ABSENTE_OU_PERIMEE"),                        # rien avant le fill
    ([(-61, 100.0, 100.02), (3, 100.0, 100.02), (63, 100.0, 100.02)], "REFERENCE_ABSENTE_OU_PERIMEE"),  # trop vieille
    ([(-5, 100.0, 100.02), (33, 100.0, 100.02)], "ENTREE_ABSENTE_OU_PERIMEE"),                          # 31 s après la cible
    ([(-5, 100.0, 100.02), (3, 100.0, 100.02, "c2"), (63, 100.0, 100.02, "c2")], "CONNEXION_CHANGEE_AVANT_L_ENTREE"),
    ([(-5, 99.99, 100.01), (3, 100.0, 99.9), (63, 100.0, 100.02)], "ENTREE_ILLISIBLE"),                 # carnet croisé
    ([(-5, 99.99, 100.01), (3, 100.0, 100.0), (63, 100.0, 100.02)], "ENTREE_ILLISIBLE"),                # carnet bloqué
    ([(-5, 100.0, 100.0), (3, 99.99, 100.01), (63, 100.0, 100.02)], "REFERENCE_ILLISIBLE"),             # comme le labo
])
def test_une_cotation_qui_manque_ou_qui_ment_fait_refuser_le_signal(points, refus):
    assert S.mesurer_sans_delai(_cotations(*points), T0, 1, horizons_ms=[60_000]) == {"refus": refus}


def test_une_sortie_absente_trop_tardive_ou_d_une_autre_connexion_ne_vote_pas():
    cot = _cotations((-5, 100.0, 100.02), (3, 100.0, 100.02), (130, 100.1, 100.12), (310, 100.1, 100.12, "c2"))
    m = S.mesurer_sans_delai(cot, T0, 1, horizons_ms=[60_000, 300_000, 900_000])
    assert m["horizons"][60_000] is None, "première cotation 127 s après la cible : 60 s de retard au plus"
    assert m["horizons"][300_000] is None, "autre connexion : la sortie ne se compare pas à l'entrée"
    assert m["horizons"][900_000] is None, "aucune cotation"


def test_la_courbe_dit_ou_part_le_prix_apres_le_fill_sans_rien_decider():
    cot = _cotations((-5, 99.99, 100.01), (1, 100.04, 100.06), (12, 100.09, 100.11), (40, 100.19, 100.21))
    courbe = S.courbe_depuis_la_reference(cot, T0, 1, delais_ms=[0, 10_000, 30_000, 300_000])
    assert courbe[0] == pytest.approx(5.0, abs=1e-6) and courbe[10_000] == pytest.approx(10.0, abs=1e-6)
    assert courbe[30_000] == pytest.approx(20.0, abs=1e-6) and courbe[300_000] is None


# ───────────────────────── les lignes, les classes, le juge ─────────────────────────

def test_les_lignes_retirent_l_ecart_et_les_frais_du_marche_dans_les_deux_sens():
    cot = _cotations((-5, 99.99, 100.01), (3, 100.09, 100.11), (63, 100.19, 100.21))
    signal = {"coin": "xyz:NVDA", "vault": "0xv", "premier_fill_ms": T0, "signal_ms": T0 + 150_000, "sens": 1, "usd": 25_000.0}
    lignes, refus = S.lignes_d_un_signal(signal, cot, frais_pb=1.8, horizons_ms=[60_000])
    assert refus is None and len(lignes) == 1
    (ligne,) = lignes
    cout = ligne["ecart_pb"] + 1.8
    assert ligne["net_suivi_pb"] == pytest.approx(ligne["mouvement_pb"] - cout)
    assert ligne["net_inverse_pb"] == pytest.approx(-ligne["mouvement_pb"] - cout)
    assert ligne["jour"] == "2026-11-13" and ligne["retard_d_observation_s"] == pytest.approx(150.0)
    assert S.classes(ligne) == ["TOUS", "GROS_ORDRE"] and S.classes({**ligne, "usd": 9_999.0}) == ["TOUS"]
    assert S.classes({**ligne, "usd": 10_000.0}) == ["TOUS", "GROS_ORDRE"], "10 000 USD exactement : un gros ordre"


def test_un_ecart_trop_large_a_l_entree_fait_refuser_le_signal():
    cot = _cotations((-5, 99.99, 100.01), (3, 100.0, 100.04), (63, 100.19, 100.21))
    signal = {"coin": "xyz:NVDA", "vault": "0xv", "premier_fill_ms": T0, "signal_ms": T0 + 1, "sens": 1, "usd": 1.0}
    assert S.lignes_d_un_signal(signal, cot, frais_pb=1.8, horizons_ms=[60_000]) == ([], "ECART_TROP_LARGE_A_L_ENTREE")


def test_le_juge_exige_la_decouverte_a_99_puis_la_confirmation_a_95():
    d_ok, c_ok = {"n": 150, "bas": 0.4}, {"n": 60, "bas": 0.1}
    assert S.juger(d_ok, c_ok) == "BORNE_HAUTE_POSITIVE"
    assert S.juger({"n": 99, "bas": 5.0}, c_ok) == "TROP_PEU_DE_GRAPPES"
    assert S.juger({"n": 150, "bas": -0.1}, c_ok) == "RIEN"
    assert S.juger(d_ok, {"n": 49, "bas": 1.0}) == "NON_CONFIRMEE"
    assert S.juger(d_ok, {"n": 60, "bas": -0.01}) == "NON_CONFIRMEE"


def test_le_cumul_juge_chaque_periode_par_grappes():
    cumul = S.Cumul(60_000)
    jour_d, jour_c = T0, 1_795_392_000_000                       # 13/11 (découverte), 23/11 (confirmation)
    for i in range(120):
        cumul.ajouter({"coin": f"xyz:C{i % 40}", "entree_ms": jour_d + i * 60_000, "jour": "2026-11-15",
                       "net_suivi_pb": 1.0, "net_inverse_pb": -3.0, "mouvement_pb": 2.0, "ecart_pb": 0.5, "frais_pb": 0.5})
    cumul.ajouter({"coin": "xyz:X", "entree_ms": jour_c, "jour": "2026-11-25", "net_suivi_pb": 1.0, "net_inverse_pb": -3.0,
                   "mouvement_pb": 2.0, "ecart_pb": 0.5, "frais_pb": 0.5})
    cumul.ajouter({"coin": "xyz:Y", "entree_ms": jour_c, "jour": "2026-12-01", "net_suivi_pb": 9.0, "net_inverse_pb": 9.0,
                   "mouvement_pb": 0.0, "ecart_pb": 0.0, "frais_pb": 0.0})      # hors des deux périodes : ignorée
    r = cumul.resume()
    assert r["decouverte"]["suivi"]["n"] == 120 and r["decouverte"]["suivi"]["moyenne"] == pytest.approx(1.0)
    assert r["confirmation"]["suivi"]["n"] == 1 and r["decouverte"]["signaux"] == 120 and r["confirmation"]["signaux"] == 1


# ───────────────────────── les entrées et le regard unique ─────────────────────────

def _espace(tmp_path: Path) -> Path:
    mfr = tmp_path / "mfr"
    mfr.mkdir()
    signaux = [
        {"coin": "xyz:NVDA", "premier_fill_ms": T0 + 10_000, "signal_ms": T0 + 160_000, "sens": 1, "usd": 20_000.0, "preneur": True, "vault": "0xa"},
        {"coin": "xyz:NVDA", "premier_fill_ms": T0, "signal_ms": T0 + 150_000, "sens": -1, "usd": 500.0, "preneur": True, "vault": "0xb"},
        {"coin": "xyz:TSLA", "premier_fill_ms": T0, "signal_ms": T0 + 1, "sens": 1, "usd": 500.0, "preneur": False, "vault": "0xc"},
        {"coin": "BTC", "premier_fill_ms": T0, "signal_ms": T0 + 1, "sens": 1, "usd": 500.0, "preneur": True, "vault": "0xd"},
    ]
    with gzip.open(mfr / "SIGNAUX.jsonl.gz", "wt", encoding="utf-8") as g:
        g.writelines(json.dumps(s) + "\n" for s in signaux)
    (mfr / "TABLE_DES_FRAIS.json").write_text(json.dumps({"table": {
        "xyz:NVDA": {"multiplicateur": 0.2, "mesures": 9, "reduit": True},
        "xyz:TSLA": {"multiplicateur": 0.2, "mesures": 9, "reduit": True},
        "xyz:GOLD": {"multiplicateur": 2.0, "mesures": 9, "reduit": False}}}), encoding="utf-8")
    return mfr


def test_seuls_les_signaux_preneurs_des_marches_a_frais_reduits_entrent_dans_l_ordre_du_fill(tmp_path: Path):
    mfr = _espace(tmp_path)
    signaux = S.charger_les_signaux(mfr)
    assert [(s["coin"], s["vault"]) for s in signaux] == [("xyz:NVDA", "0xb"), ("xyz:NVDA", "0xa")]
    assert S.frais_du_marche("xyz:NVDA", S.charger_la_table(mfr)) == pytest.approx(1.8)
    assert S.frais_du_marche("xyz:GOLD", S.charger_la_table(mfr)) is None


def test_rien_ne_se_mesure_sans_pre_enregistrement_ni_deux_fois_ni_sur_des_entrees_changees(tmp_path: Path, monkeypatch):
    mfr = _espace(tmp_path)
    sortie = tmp_path / "sans_delai"
    with pytest.raises(SystemExit, match="pre-enregistrement"):
        S.verifier_avant_de_mesurer(mfr, sortie)
    pre = S.pre_enregistrer(mfr, sortie)
    assert pre["protocole_sha256"] == S.empreinte_du_protocole() and len(pre["signaux_sha256"]) == 64
    with pytest.raises(SystemExit, match="deja"):
        S.pre_enregistrer(mfr, sortie)
    assert S.verifier_avant_de_mesurer(mfr, sortie)["signaux_sha256"] == pre["signaux_sha256"]
    (mfr / "TABLE_DES_FRAIS.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="changé"):
        S.verifier_avant_de_mesurer(mfr, sortie)
    mfr2 = _espace(tmp_path / "bis") if (tmp_path / "bis").mkdir() is None else None
    sortie2 = tmp_path / "bis" / "sans_delai"
    S.pre_enregistrer(mfr2, sortie2)
    (sortie2 / S.RESULTAT).write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="regard unique"):
        S.verifier_avant_de_mesurer(mfr2, sortie2)
    monkeypatch.setitem(S.PROTOCOLE, "delai_d_entree_ms", 1_000)
    with pytest.raises(SystemExit, match="protocole"):
        S.verifier_avant_de_mesurer(mfr2, sortie2)
