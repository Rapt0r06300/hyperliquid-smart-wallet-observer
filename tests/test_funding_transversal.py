"""Le funding des contrats d'actions, en coupe : vendre ceux ou les acheteurs paient le plus, acheter les autres (3/12/2026).

HYPOTHESE (ecrite avant tout rendement). Sur la bourse « xyz » d'Hyperliquid, les acheteurs de certains contrats
d'actions paient un funding tres eleve (mediane 10,7 % par an le 29/11/2026, 90e centile 172 %). Un portefeuille a
montants egaux -- vendeur des contrats au funding le plus haut, acheteur de ceux au funding le plus bas -- ne parie pas
sur le marche et encaisse l'ecart de funding. Reste a savoir si le prix le reprend. Les frais y sont de 0,9 pb par cote.

CE QUI EST VERIFIE ICI, sur de petits mondes ecrits a la main (aucune donnee reelle) :
  * le signal d'un jour ne lit QUE les jours d'avant, et ecarte un contrat mal couvert ;
  * les deux jambes pesent autant (somme nulle), et il faut au moins cinq contrats par jambe ;
  * un jour se compte prix + funding - frais, le funding dans le bon sens (l'acheteur le paie, le vendeur le recoit) ;
  * une tenue de sept jours = sept portefeuilles decales, donc toujours un rendement par jour ;
  * l'intervalle est tire par BLOCS de jours (un funding eleve dure : des jours voisins se ressemblent) ;
  * le protocole est verrouille, s'ecrit une seule fois, et une mesure vide n'ecrit rien.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("funding_transversal", RACINE / "tools" / "funding_transversal.py")
outil = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = outil
_spec.loader.exec_module(outil)


def _jour(n: int) -> str:
    return f"2026-05-{n:02d}"


def _monde(jours: int = 12, contrats: int = 15, *, prime: float = 0.0) -> dict:
    """Quinze contrats ; le n° i paie un funding horaire de i × 1e-5 (le n° 15 le plus). Les prix montent tous de
    0,1 % par jour ; ``prime`` ajoute au prix du contrat n° i un rendement de i × prime par jour."""
    monde: dict = {}
    for j in range(1, jours + 1):
        monde[_jour(j)] = {f"xyz:C{i:02d}": {"heures": 24, "funding": 24 * i * 1e-5,
                                             "fin": 100.0 * (1.001 + i * prime) ** j} for i in range(1, contrats + 1)}
    return monde


# ------------------------------------------------------------------ le protocole
def test_le_protocole_est_verrouille() -> None:
    p = outil.PROTOCOLE
    assert p["bourse"] == "xyz" and p["heures_min_par_jour"] == 20 and p["contrats_min_par_jambe"] == 5
    assert p["anciennetes_jours"] == (1, 3, 7) and p["fractiles"] == (3, 5) and p["tenues_jours"] == (1, 7)
    assert p["cout_par_cote_pb"] == 2.5 and p["cout_par_cote_prudent_pb"] == 5.0 and p["part_decouverte"] == 0.6
    regle = p["regle"]
    assert (regle["niveau_decouverte"], regle["niveau_confirmation"]) == (0.99, 0.95)
    assert (regle["jours_min_decouverte"], regle["jours_min_confirmation"], regle["bloc_jours"]) == (100, 50, 5)
    assert len(outil.cas_du_protocole()) == 12, "3 anciennetes x 2 fractiles x 2 tenues, et rien d'autre"


# ------------------------------------------------------------------ le signal
def test_le_signal_d_un_jour_ne_lit_que_les_jours_d_avant() -> None:
    monde = _monde()
    signal = outil.signal_du_jour(monde, sorted(monde), _jour(8), anciennete=3)
    assert signal["xyz:C15"] == pytest.approx(15e-5) and signal["xyz:C01"] == pytest.approx(1e-5) and len(signal) == 15
    futur = {**monde, _jour(8): {c: {**v, "funding": 9.9} for c, v in monde[_jour(8)].items()},
             _jour(9): {c: {**v, "funding": 9.9} for c, v in monde[_jour(9)].items()}}
    assert outil.signal_du_jour(futur, sorted(futur), _jour(8), anciennete=3) == signal, "le jour meme et la suite ne comptent pas"
    assert outil.signal_du_jour(monde, sorted(monde), _jour(2), anciennete=3) == {}, "pas assez de jours d'avant : aucun signal"


def test_un_contrat_mal_couvert_ou_sans_prix_la_veille_n_a_pas_de_signal() -> None:
    monde = _monde()
    monde[_jour(6)]["xyz:C07"] = {**monde[_jour(6)]["xyz:C07"], "heures": 12}
    monde[_jour(7)]["xyz:C09"] = {**monde[_jour(7)]["xyz:C09"], "fin": None}
    del monde[_jour(5)]["xyz:C11"]
    signal = outil.signal_du_jour(monde, sorted(monde), _jour(8), anciennete=3)
    assert "xyz:C07" not in signal and "xyz:C09" not in signal and "xyz:C11" not in signal and len(signal) == 12


# ------------------------------------------------------------------ le portefeuille
def test_les_deux_jambes_pesent_autant_et_demandent_cinq_contrats_chacune() -> None:
    signal = {f"C{i:02d}": float(i) for i in range(1, 16)}
    poids = outil.cibles(signal, fractile=3)
    assert sorted(c for c, w in poids.items() if w < 0) == ["C11", "C12", "C13", "C14", "C15"], "vendeur du funding le plus haut"
    assert sorted(c for c, w in poids.items() if w > 0) == ["C01", "C02", "C03", "C04", "C05"], "acheteur du plus bas"
    assert sum(poids.values()) == pytest.approx(0.0) and sum(abs(w) for w in poids.values()) == pytest.approx(1.0)
    assert outil.cibles({f"C{i:02d}": float(i) for i in range(1, 15)}, fractile=3) == {}, "4 contrats par jambe : pas de position"
    assert len(outil.cibles({f"C{i:02d}": float(i) for i in range(1, 26)}, fractile=5)) == 10


def test_une_tenue_de_sept_jours_melange_sept_portefeuilles_decales() -> None:
    a, b = {"X": 0.5, "Y": -0.5}, {"X": -0.5, "Z": 0.5}
    assert outil.melanger([a]) == a
    moitie = outil.melanger([a, b])
    assert moitie == pytest.approx({"X": 0.0, "Y": -0.25, "Z": 0.25})
    assert outil.melanger([]) == {}


# ------------------------------------------------------------------ un jour
def test_un_jour_se_compte_prix_plus_funding_dans_le_bon_sens() -> None:
    """Acheteur de A (prix +2 %, funding 0,1 % paye), vendeur de B (prix +1 %, funding 0,3 % recu)."""
    veille = {"A": {"heures": 24, "funding": 0.0, "fin": 100.0}, "B": {"heures": 24, "funding": 0.0, "fin": 50.0}}
    jour = {"A": {"heures": 24, "funding": 0.001, "fin": 102.0}, "B": {"heures": 24, "funding": 0.003, "fin": 50.5}}
    prix, funding = outil.rendement_du_jour({"A": 0.5, "B": -0.5}, veille, jour)
    assert prix == pytest.approx(0.5 * 0.02 - 0.5 * 0.01)
    assert funding == pytest.approx(-0.5 * 0.001 + 0.5 * 0.003), "l'acheteur paie le funding, le vendeur le recoit"
    sans_prix = {"A": {"heures": 3, "funding": 0.0002, "fin": None}}
    assert outil.rendement_du_jour({"A": 0.5}, veille, sans_prix) == (pytest.approx(0.0), pytest.approx(-0.0001)), \
        "un contrat sans prix ce jour-la : aucun effet de prix invente, son funding connu est compte"
    assert outil.rendement_du_jour({"A": 0.5}, veille, {}) == (0.0, 0.0)


def test_les_frais_se_paient_sur_ce_qui_change() -> None:
    assert outil.frais({}, {"A": 0.5, "B": -0.5}, pb_par_cote=2.5) == pytest.approx(1.0 * 2.5e-4)
    assert outil.frais({"A": 0.5, "B": -0.5}, {"A": 0.5, "B": -0.5}, pb_par_cote=2.5) == 0.0
    assert outil.frais({"A": 0.5, "B": -0.5}, {"A": 0.5, "C": -0.5}, pb_par_cote=2.5) == pytest.approx(1.0 * 2.5e-4)


# ------------------------------------------------------------------ la chaine complete
def test_sans_reprise_par_le_prix_le_portefeuille_encaisse_l_ecart_de_funding() -> None:
    monde = _monde(jours=40)
    lignes = outil.mesurer(monde, anciennete=3, fractile=3, tenue=1)
    assert lignes[0]["jour"] == _jour(4), "trois jours d'avant, puis un rendement par jour"
    assert len(lignes) == 37
    attendu = 0.5 * 24 * (13e-5 - 3e-5)                    # moyenne des cinq plus hauts (13) moins des cinq plus bas (3)
    assert lignes[5]["funding"] == pytest.approx(attendu) and lignes[5]["prix"] == pytest.approx(0.0, abs=1e-12)
    assert lignes[0]["frais"] == pytest.approx(2.5e-4) and lignes[5]["frais"] == 0.0, "les memes contrats : plus aucun frais"
    assert lignes[5]["net"] == pytest.approx(attendu)
    assert lignes[0]["net"] == pytest.approx(lignes[0]["prix"] + lignes[0]["funding"] - 2.5e-4), "le net est compte APRES les frais"
    assert lignes[0]["net"] < lignes[0]["prix"] + lignes[0]["funding"]


def test_si_le_prix_reprend_le_funding_le_net_le_dit() -> None:
    """Les contrats au funding eleve MONTENT plus vite (i × 0,03 % par jour) : le vendeur y perd 0,15 % par jour sur
    le prix pour 0,12 % de funding encaisse."""
    lignes = outil.mesurer(_monde(jours=40, prime=0.0003), anciennete=3, fractile=3, tenue=1)
    assert lignes[5]["prix"] == pytest.approx(-0.0015, abs=2e-5) and lignes[5]["funding"] == pytest.approx(0.0012)
    assert lignes[5]["net"] < 0.0 < lignes[5]["funding"]


def test_la_tenue_de_sept_jours_donne_aussi_un_rendement_par_jour_et_moins_de_frais_le_premier_jour() -> None:
    lignes = outil.mesurer(_monde(jours=40), anciennete=3, fractile=3, tenue=7)
    assert len(lignes) == 37 and lignes[0]["frais"] == pytest.approx(2.5e-4 / 7), "un septieme du portefeuille entre chaque jour"
    assert lignes[10]["funding"] == pytest.approx(0.5 * 24 * 10e-5)


def test_le_passe_ne_change_pas_quand_la_suite_change() -> None:
    monde = _monde(jours=30)
    avant = outil.mesurer(monde, anciennete=3, fractile=3, tenue=7)
    for j in range(21, 31):
        monde[_jour(j)] = {c: {**v, "funding": -v["funding"], "fin": v["fin"] * 3} for c, v in monde[_jour(j)].items()}
    apres = outil.mesurer(monde, anciennete=3, fractile=3, tenue=7)
    assert apres[:16] == avant[:16], "les rendements d'avant le 21 ne lisent rien d'apres"


# ------------------------------------------------------------------ juger
def test_l_intervalle_se_tire_par_blocs_de_jours() -> None:
    constant = outil.intervalle_par_blocs([0.002] * 120, niveau=0.99)
    assert constant["bas"] == pytest.approx(0.002) and constant["haut"] == pytest.approx(0.002) and constant["n"] == 120
    paliers = [0.01] * 30 + [-0.01] * 30 + [0.01] * 30 + [-0.01] * 30          # des jours voisins se ressemblent
    par_blocs = outil.intervalle_par_blocs(paliers, niveau=0.95, bloc=30)
    un_par_un = outil.intervalle_par_blocs(paliers, niveau=0.95, bloc=1)
    assert par_blocs["haut"] - par_blocs["bas"] > 2 * (un_par_un["haut"] - un_par_un["bas"]), "ignorer la ressemblance resserre a tort"
    assert outil.intervalle_par_blocs(paliers, niveau=0.95, bloc=30) == par_blocs, "meme graine, meme intervalle"
    assert outil.intervalle_par_blocs([], niveau=0.95) == {"n": 0, "moyenne": None, "bas": None, "haut": None}


def test_une_case_n_est_retenue_que_si_elle_passe_la_decouverte_puis_la_confirmation() -> None:
    oui = {"n": 130, "moyenne": 0.001, "bas": 0.0002, "haut": 0.002}
    non = {"n": 130, "moyenne": 0.001, "bas": -0.0002, "haut": 0.002}
    court = {"n": 60, "moyenne": 0.001, "bas": 0.0002, "haut": 0.002}
    assert outil.juger_case(oui, {**oui, "n": 80}) == "RETENUE"
    assert outil.juger_case(non, {**oui, "n": 80}) == "RIEN"
    assert outil.juger_case(oui, {**non, "n": 80}) == "NON_CONFIRMEE"
    assert outil.juger_case(court, {**oui, "n": 80}) == "TROP_PEU_DE_JOURS"
    assert outil.juger_case(oui, {**oui, "n": 30}) == "NON_CONFIRMEE"


def test_la_decouverte_prend_les_premiers_jours_la_confirmation_les_derniers() -> None:
    jours = [_jour(j) for j in range(1, 11)]
    assert outil.couper(jours) == (jours[:6], jours[6:])


# ------------------------------------------------------------------ ecrire
def test_le_protocole_et_le_resultat_s_ecrivent_une_seule_fois_et_une_mesure_vide_n_ecrit_rien(tmp_path: Path) -> None:
    pre = outil.pre_enregistrer(tmp_path, heure="2026-12-03T00:50:00+0100")
    contenu = json.loads(pre.read_text(encoding="utf-8"))
    assert contenu["protocole"]["bourse"] == "xyz" and contenu["ecrit_le"] == "2026-12-03T00:50:00+0100"
    with pytest.raises(FileExistsError):
        outil.pre_enregistrer(tmp_path, heure="2026-12-03T00:51:00+0100")
    assert outil.ecrire_le_resultat(tmp_path, {}, sha_du_protocole="x") is None, "aucune case mesuree : rien n'est ecrit"
    assert not (tmp_path / outil.RESULTAT).exists()
    cases = {"A3_F3_T1": {"verdict": "RIEN"}}
    assert outil.ecrire_le_resultat(tmp_path, cases, sha_du_protocole="x").exists()
    with pytest.raises(FileExistsError):
        outil.ecrire_le_resultat(tmp_path, cases, sha_du_protocole="x")
