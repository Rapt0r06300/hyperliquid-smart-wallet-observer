"""Compte PAPER unique : un seul chiffre, aucune piste supposée, gel écrit une seule fois."""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import compte_paper_unique as U  # noqa: E402


def test_le_pnl_additionne_les_pistes_et_signale_celles_qui_ne_sont_pas_mesurees():
    pistes = {"hlp": {"rendement_pct": 1.0}, "portage_couvert": {"rendement_pct": -0.5}, "surprise_de_volume_4h": {"rendement_pct": None},
              "reserve": {"rendement_pct": 0.0}}
    e = U.calculer(U.REPARTITION_V1, pistes, 100.0)                      # la V1 (archive) se calcule toujours pareil
    assert abs(sum(U.REPARTITION_V1.values()) - 1.0) < 1e-12 and abs(sum(U.REPARTITION.values()) - 1.0) < 1e-12
    assert e["pnl_usdc"] is None and e["pnl_pct"] is None
    assert e["pnl_partiel_usdc"] == round(40 * 0.01 - 30 * 0.005, 4) == 0.25
    assert e["capital_couvert_usdc"] == 80.0 and e["capital_couvert_pct"] == 80.0
    assert e["pnl_total_disponible"] is False and e["etat"] == "PARTIEL"
    assert e["pistes_non_mesurees"] == ["surprise_de_volume_4h"]
    assert e["pistes"]["surprise_de_volume_4h"]["gain_usdc"] is None
    assert e["pistes"]["surprise_de_volume_4h"]["rendement_pct"] is None
    ligne = U.ligne_du_jour({**e, "variations": {}})
    assert "PNL total NON MESURÉ" in ligne and "sous-total connu +0.25 USDC" in ligne


def test_pnl_partiel_affiche_un_sous_total_sans_le_confondre_avec_un_total():
    etat = U.calculer(
        {"mesuree": 0.5, "inconnue": 0.4, "reserve": 0.1},
        {"mesuree": {"rendement_pct": 2.0}, "inconnue": {"rendement_pct": None},
         "reserve": {"rendement_pct": 0.0}},
        100.0,
    )

    assert etat["pnl_usdc"] is None
    assert etat["pnl_partiel_usdc"] == 1.0
    assert etat["capital_couvert_usdc"] == 60.0
    assert etat["pistes"]["reserve"]["gain_usdc"] == 0.0


def test_mise_a_jour_ne_fabrique_pas_un_pnl_ou_un_test_sequentiel_partiel(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "rendements_des_pistes", lambda root, coins=None: {
        "hlp": {"rendement_pct": 2.0},
        "portage_couvert": {"rendement_pct": None},
        "reserve": {"rendement_pct": 0.0},
    })

    etat = U.mettre_a_jour(tmp_path, now=1000 * 86_400)

    assert etat["pnl_usdc"] is None
    assert etat["pnl_30_jours_usdc"] is None
    assert etat["survie"]["etat"] == "UNMEASURABLE"
    assert etat["survie"]["tests_sequentiels"] == {}
    historique = [json.loads(x) for x in (tmp_path / U.JOURNAL).read_text().splitlines()]
    assert historique[-1]["pnl_usdc"] is None
    assert historique[-1]["pnl_partiel_usdc"] == 1.0


def test_le_gel_s_ecrit_une_fois_et_le_trente_jours_attend_trente_jours(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "rendements_des_pistes", lambda root, coins=None: {"hlp": {"rendement_pct": 2.0}, "portage_couvert": {"rendement_pct": 1.0},
                                                                  "surprise_de_volume_4h": {"rendement_pct": 0.0}, "reserve": {"rendement_pct": 0.0}})
    jour = 86_400.0
    e1 = U.mettre_a_jour(tmp_path, now=1000 * jour)
    assert e1["pnl_usdc"] == 1.4 and e1["pnl_30_jours_usdc"] is None and e1["capital_usdc"] == 100.0     # 50 x 2 % + 40 x 1 %
    gel = (tmp_path / U.GEL).read_text(encoding="utf-8")
    monkeypatch.setattr(U, "REPARTITION", {"hlp": 1.0})                   # changer la répartition après coup ne change rien
    e2 = U.mettre_a_jour(tmp_path, now=1031 * jour)
    assert (tmp_path / U.GEL).read_text(encoding="utf-8") == gel and e2["pnl_usdc"] == 1.4
    assert e2["pnl_30_jours_usdc"] == 0.0 and e2["jours_depuis_le_gel"] == 31.0
    assert len((tmp_path / U.JOURNAL).read_text(encoding="utf-8").splitlines()) == 2
    assert U.mettre_a_jour(tmp_path / "vide", ecrire=False) == {"gel": "ABSENT"}


def _etat(pnl, gains):
    return {"pnl_usdc": pnl, "capital_usdc": 100.0, "pistes_non_mesurees": [],
            "pistes": {n: {"gain_usdc": g, "rendement_pct": r} for n, (g, r) in gains.items()}}


def test_les_variations_sont_inconnues_tant_que_le_journal_est_trop_court_puis_se_detaillent_par_piste():
    import compte_paper_unique as C

    jour = 86_400.0
    t = 100 * jour
    etat = _etat(1.5, {"hlp": (0.9, 2.25), "portage_couvert": (0.6, 2.0)})
    journal = [{"ts": t - 8 * jour, "pnl_usdc": 0.2},                                        # ligne ancienne, sans détail par piste
               {"ts": t - 2 * jour, "pnl_usdc": 1.0, "gains": {"hlp": 0.7, "portage_couvert": 0.3}},
               {"ts": t - 0.2 * jour, "pnl_usdc": 1.4, "gains": {"hlp": 0.9, "portage_couvert": 0.5}}]
    v = C.ecarts(journal, etat, t)
    assert v["30 j"] is None                                                                 # jamais une variation supposée
    assert v["1 j"] == {"pnl_usdc": 0.5, "par_piste_usdc": {"hlp": 0.2, "portage_couvert": 0.3}}   # contre la ligne d'il y a 2 jours
    assert v["7 j"] == {"pnl_usdc": 1.3, "par_piste_usdc": None}                             # ligne sans détail : total seulement
    etat["variations"] = v
    assert "hier +0.50 USDC" in C.ligne_du_jour(etat) and "30 jours pas encore mesurable" in C.ligne_du_jour(etat)


def test_les_alertes_suivent_les_regles_ecrites_a_l_avance_et_ne_font_rien_d_autre():
    import compte_paper_unique as C

    etat = _etat(-6.0, {"hlp": (-1.0, -2.5), "surprise_de_volume_4h": (-5.0, -25.0)})
    etat["variations"] = {"30 j": {"pnl_usdc": -5.2, "par_piste_usdc": None}}
    a = C.alertes(etat, C.REGLES_DE_RISQUE)
    assert len(a) == 2 and a[0].startswith("ARRET TOTAL") and "surprise_de_volume_4h" in a[1]
    etat["variations"] = {"30 j": None}
    etat["pistes"]["surprise_de_volume_4h"]["rendement_pct"] = None                           # piste non mesurée : aucune alerte inventée
    assert C.alertes(etat, C.REGLES_DE_RISQUE) == []


def test_les_regles_de_survie_donnent_des_constats_sans_rien_inventer(tmp_path):
    import compte_paper_unique as CU

    etat = {"capital_usdc": 100.0, "pnl_usdc": -0.04, "jours_depuis_le_gel": 1.0,
            "pistes": {"hlp": {"part": 0.4, "capital_usdc": 40.0, "gain_usdc": 0.0}, "portage_couvert": {"part": 0.3, "capital_usdc": 30.0, "gain_usdc": -0.04},
                       "reserve": {"part": 0.1, "capital_usdc": 10.0, "gain_usdc": 0.0}}}
    s = CU.survie(tmp_path, etat, [], 1_796_000_000.0, ecrire=True)
    assert (tmp_path / CU.REGLES_SURVIE).is_file()                                  # écrites une fois, avant le résultat
    assert s["tests_sequentiels"]["total"]["verdict"] == "TROP_COURT"
    assert s["pire_jour"]["etat"] == "TROP_COURT"
    assert s["stress_pires_journees"].startswith("PAS ENCORE MESURE")              # jamais un chiffre supposé
    assert len(s["sources_en_retard"]) == 3                                         # aucun suivi dans ce dossier vide
    assert all(a.startswith("SOURCE EN RETARD") for a in s["alertes"])
    assert s["au_dessus_du_placement_sans_risque_usdc"] == round(-0.04 - 100 * 0.04 / 365, 4)


def test_la_revue_hebdomadaire_classe_par_preuve_une_fois_par_semaine(tmp_path):
    import compte_paper_unique as CU

    etat = {"pnl_usdc": 0.1, "alertes": ["x"], "survie": {"tests_sequentiels": {
        "total": {"verdict": "EN_COURS", "jours": 9, "moyenne": 0.01, "borne_basse": -0.2},
        "a": {"verdict": "EN_COURS", "jours": 9, "moyenne": 0.02, "borne_basse": -0.1},
        "b": {"verdict": "EN_COURS", "jours": 9, "moyenne": 0.05, "borne_basse": -0.3},
        "c": {"verdict": "TROP_COURT", "jours": 2, "moyenne": 0.9, "borne_basse": None}}}}
    r = CU.revue_hebdomadaire(tmp_path, etat, 1_000_000.0, ecrire=True)
    assert [x["piste"] for x in r["classement_par_preuve"]] == ["a", "b", "c"]          # la preuve passe avant la moyenne
    assert CU.revue_hebdomadaire(tmp_path, etat, 1_000_000.0 + 6 * 86_400, ecrire=True) is None
    assert CU.revue_hebdomadaire(tmp_path, etat, 1_000_000.0 + 7 * 86_400, ecrire=True) is not None


def test_une_source_recalculee_sur_des_donnees_arretees_reste_en_retard(tmp_path):
    import json

    import compte_paper_unique as CU

    f = tmp_path / "s.json"
    t = 1_796_040_000.0                                                                 # 2026-11-30 vers 12 h UTC
    f.write_text(json.dumps({"calcule_a": t - 60, "derniere_barre": "2026-11-28"}), encoding="utf-8")
    assert CU._age_h(f, t) > 30                                                          # données du 28/11 : en retard
    f.write_text(json.dumps({"calcule_a": t - 60}), encoding="utf-8")
    assert CU._age_h(f, t) < 1


def test_le_portage_v2_ne_compte_que_ses_deux_coins(tmp_path):
    import json

    import portage_couvert_suivi as PC

    (tmp_path / PC.SUIVI).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / PC.SUIVI).write_text(json.dumps({"etat": "MESURE", "net_pct_du_capital": -0.5, "positions": {
        "HYPE": {"net_pct_du_notionnel": 1.0}, "ZEC": {"net_pct_du_notionnel": -0.2}, "BTC": {"net_pct_du_notionnel": -5.0}}}), encoding="utf-8")
    r = U.rendements_des_pistes(tmp_path, ("HYPE", "ZEC"))["portage_couvert"]
    assert r["rendement_pct"] == 0.2 and r["coins"] == ["HYPE", "ZEC"]           # (1,0 - 0,2) / 2 coins / 2 ; BTC ignoré
    assert U.rendements_des_pistes(tmp_path)["portage_couvert"]["rendement_pct"] == -0.5   # sans coins : la V1
    assert U.rendements_des_pistes(tmp_path, ("HYPE", "SOL"))["portage_couvert"]["rendement_pct"] is None   # coin absent : jamais supposé


# ------------------------------------------------------------------ 2/12/2026 : la jambe HLP se mesure au registre papier
def _registre(racine, marques):
    import json

    chemin = racine / U.REGISTRE_HLP
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text("".join(json.dumps({"ts_ms": ts, "capital_usd": capital, "type": "MARQUE"}) + chr(10)
                              for ts, capital in marques), encoding="utf-8")


def _gel_de_la_selection(racine, gele_a_ms):
    import json

    import regle_selection_vaults as V

    (racine / V.GEL).parent.mkdir(parents=True, exist_ok=True)
    (racine / V.GEL).write_text(json.dumps({"gele_a_ms": gele_a_ms, "vaults": [{"vault": V.HLP}]}), encoding="utf-8")


def test_la_jambe_hlp_se_mesure_au_registre_papier_depuis_le_gel(tmp_path):
    """LE DEFAUT (mesure le 2/12/2026) : la jambe HLP du compte (50 USD sur 100) lisait le suivi de la selection de
    vaults, qui ne voit que le coffre certifie. Entre deux passages du certificateur il ne mesure rien : 0 vault sur 29
    du 29/11 au 2/12, et la moitie du compte restait « non mesuree ». Le registre papier du depot HLP, lui, est marque
    toutes les vingt minutes (chaine d'empreintes) : c'est lui qui donne le rendement depuis le meme instant de gel."""
    gel = 1_795_964_520_000
    _gel_de_la_selection(tmp_path, gel)
    _registre(tmp_path, [(gel - 3_600_000, 100.05), (gel - 60_000, 100.08), (gel + 60_000, 100.081), (gel + 86_400_000, 100.13)])
    hlp = U.rendements_des_pistes(tmp_path, ("HYPE", "ZEC"))["hlp"]
    assert hlp["rendement_pct"] == round((100.13 / 100.08 - 1) * 100, 4), "de la derniere marque CONNUE au gel a la derniere marque"
    assert hlp["source"] == "HLP_PAPIER.ndjson" and hlp["jours"] == 1.0
    etat = U.calculer(U.REPARTITION, U.rendements_des_pistes(tmp_path, ("HYPE", "ZEC")), 100.0)
    assert "hlp" not in etat["pistes_non_mesurees"] and etat["pistes"]["hlp"]["gain_usdc"] == round(50 * (100.13 / 100.08 - 1), 4)


def test_sans_marque_de_chaque_cote_du_gel_la_jambe_hlp_reste_non_mesuree(tmp_path):
    gel = 1_795_964_520_000
    _gel_de_la_selection(tmp_path, gel)
    _registre(tmp_path, [(gel - 60_000, 100.08)])                                        # aucune marque apres le gel
    assert U.rendements_des_pistes(tmp_path)["hlp"]["rendement_pct"] is None
    _registre(tmp_path, [(gel + 60_000, 100.08), (gel + 120_000, 100.09)])               # aucune marque connue AU gel
    assert U.rendements_des_pistes(tmp_path)["hlp"]["rendement_pct"] is None, "jamais de point de depart suppose"
    assert U.rendement_hlp_au_registre(tmp_path / "absent", gel) is None


def test_une_ligne_illisible_ou_sans_valeur_du_registre_est_ignoree(tmp_path):
    gel = 1_795_964_520_000
    _registre(tmp_path, [(gel - 60_000, 100.0), (gel + 60_000, 100.5)])
    with (tmp_path / U.REGISTRE_HLP).open("a", encoding="utf-8") as flux:
        flux.write("{illisible" + chr(10) + '{"ts_ms": ' + str(gel + 120_000) + ', "type": "MARQUE"}' + chr(10))
    assert U.rendement_hlp_au_registre(tmp_path, gel)["ret"] == 100.5 / 100.0 - 1.0


def test_l_age_de_la_jambe_hlp_est_celui_de_sa_derniere_marque(tmp_path):
    gel = 1_795_964_520_000
    _gel_de_la_selection(tmp_path, gel)
    _registre(tmp_path, [(gel - 60_000, 100.0), (gel + 3_600_000, 100.1)])
    maintenant = (gel + 3_600_000) / 1000 + 5 * 3600
    assert U.age_de_la_jambe_hlp(tmp_path, maintenant) == 5.0
    assert U.age_de_la_jambe_hlp(tmp_path / "absent", maintenant) is None


def test_le_registre_lu_est_bien_celui_que_l_outil_hlp_ecrit():
    import goal2_hlp

    assert (RACINE / U.REGISTRE_HLP).resolve() == Path(goal2_hlp.PAPIER).resolve()
