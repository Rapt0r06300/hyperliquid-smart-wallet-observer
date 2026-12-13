"""Le cerveau du labo : il choisit les essais du lot d'apres les essais passes, note ses sources et ecrit son carnet.

DEMANDES DE FLORENT, le 2/12/2026 : « il faut que le labo sauvegarde ce qu'il a fait a chaque fois dans des documents »,
« il faut que les backtests & replays s'ameliorent a chaque passage », « en apprenant des essais passes, ce qui
fonctionne et ce qui ne fonctionne pas. L'IA aussi doit s'ameliorer ».

CE QUI EST VERIFIE ICI, sur un petit monde ou la duree longue perd moins (aucun vrai moteur, aucune IA, aucun reseau) :
  * un lot = des points A VENIR de la suite du moteur, jamais un reglage deja essaye, toujours le meme pour une graine ;
  * une part du lot sert l'hypothese ecrite d'avance (sa region, prise dans l'ordre, sans regarder les resultats) tant
    qu'elle n'a pas ses 30 essais ; le reste se partage entre statistique, IA et hasard selon leurs resultats ;
  * une proposition de l'IA hors du domaine est refusee ; les autres deviennent le point de la suite le plus proche ;
  * apres le lot, chaque essai est rendu a sa source, la memoire et le carnet sont ecrits, une seule fois par lot ;
  * une panne (IA absente, registre casse) ne casse jamais le lot : il se fait alors comme avant.
"""
from __future__ import annotations

import importlib.util
import json
import random
import sys
from collections import Counter
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]


def _charger(nom: str):
    spec = importlib.util.spec_from_file_location(nom, RACINE / "tools" / f"{nom}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


cerveau = _charger("labo_cerveau")

DOMAINES = {
    "horizon_ms": (30_000, 300_000, 900_000, 1_800_000, 3_600_000),
    "signed_depth_imbalance_minimum": (-0.2, 0.0, 0.2, 0.3),
    "stop_loss_bps": (30.0, 90.0, 200.0),
    "core_notional_usd": (30.0, 60.0),
}
DIGEST = "a" * 64


def tirage(indice: int) -> dict | None:
    """La suite d'un faux moteur : un point sur cinq est impossible, comme dans le vrai."""
    if indice % 5 == 0:
        return None
    hasard = random.Random(indice)
    return {nom: hasard.choice(valeurs) for nom, valeurs in DOMAINES.items()}


def essai(indice: int, *, trades: int = 100, pb: float | None = None) -> dict:
    """Ce que le moteur enregistrerait : plus la duree est longue, moins chaque trade perd (-20 pb a -4 pb)."""
    reglages = tirage(indice)
    if pb is None:
        pb = -20.0 + 4.0 * DOMAINES["horizon_ms"].index(reglages["horizon_ms"]) + random.Random(-indice).gauss(0.0, 0.5)
    usd_par_jour = pb * trades * reglages["core_notional_usd"] / 1e4 / 6
    return {"sequence_index": indice, "trial_number": 1000 + indice, "parameters": reglages,
            "daily_mean_usd_per_active_day": usd_par_jour, "daily_lcb_usd_per_active_day": usd_par_jour - 1.0,
            "closed_trade_count": trades, "active_day_count": 6, "campaign_config": {"lourd": "x" * 2000}}


def premiers_essais(combien: int = 100) -> list[dict]:
    return [essai(i) for i in range(1, 400) if tirage(i) is not None][:combien]


def composer(**options) -> dict:
    base = {"essais": [cerveau.alleger(e) for e in premiers_essais()], "passe": [], "domaines": DOMAINES, "tirage": tirage,
            "taille": 20, "resultats_des_sources": {}, "exclus_du_jugement": set(), "propositions_ia": None, "graine": 1}
    return cerveau.composer_le_lot(**{**base, **options})


# ------------------------------------------------------------------ lire
def test_un_essai_est_allege_et_recoit_sa_note_par_trade(tmp_path: Path) -> None:
    journal = tmp_path / "TRIALS.jsonl"
    lignes = [json.dumps(essai(1, pb=-12.0)), json.dumps(essai(2, trades=5))]
    journal.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    lus = cerveau.lire_la_campagne(journal)
    assert [e["sequence_index"] for e in lus] == [1, 2]
    assert lus[0]["note"] == pytest.approx(-12.0) and lus[1]["note"] is None, "5 trades : pas de note"
    assert "campaign_config" not in lus[0] and lus[0]["closed_trade_count"] == 100
    assert cerveau.lire_la_campagne(tmp_path / "absent.jsonl") == []


@pytest.mark.parametrize("ligne_invalide", ["{illisible", json.dumps(["pas un essai"])])
def test_une_campagne_partiellement_illisible_est_refusee_pour_la_memoire(tmp_path: Path, ligne_invalide: str) -> None:
    journal = tmp_path / "TRIALS.jsonl"
    journal.write_text(json.dumps(essai(1)) + "\n" + ligne_invalide + "\n" + json.dumps(essai(2)) + "\n", encoding="utf-8")

    with pytest.raises(cerveau.juge.JournalEssaisInvalide):
        cerveau.lire_la_campagne(journal)


# ------------------------------------------------------------------ composer un lot
def test_un_lot_est_fait_de_points_a_venir_jamais_deja_essayes() -> None:
    plan = composer()
    indices = [c["indice"] for c in plan["choix"]]
    deja = {json.dumps(e["parameters"], sort_keys=True) for e in premiers_essais()}
    assert len(indices) == 20 and indices == sorted(set(indices))
    assert min(indices) > max(e["sequence_index"] for e in premiers_essais()) and plan["premier_indice"] == min(indices)
    assert all(tirage(i) is not None and json.dumps(tirage(i), sort_keys=True) not in deja for i in indices)
    assert len({json.dumps(tirage(i), sort_keys=True) for i in indices}) == 20, "jamais deux fois les memes reglages"
    assert composer() == plan, "meme graine, meme lot"
    assert composer(graine=2) != plan


def test_l_hypothese_ecrite_d_avance_recoit_sa_part_prise_dans_l_ordre_de_la_suite() -> None:
    """Sa region (durees longues, carnet favorable, stop large) est prise dans l'ORDRE de la suite : aucun resultat
    n'est regarde pour ces essais-la, ils peuvent donc la juger. Vingt pour cent du lot, tant qu'il lui en manque."""
    plan = composer()
    sources = Counter(c["source"] for c in plan["choix"])
    assert sources["hypothese"] == 4 and plan["quota_hypothese"] == 4
    premier = plan["premier_indice_du_bassin"]
    vus = {json.dumps(e["parameters"], sort_keys=True) for e in premiers_essais()}
    attendus = []
    for i in range(premier, premier + 5000):
        reglages = tirage(i)
        if reglages is None or json.dumps(reglages, sort_keys=True) in vus:
            continue
        vus.add(json.dumps(reglages, sort_keys=True))          # des reglages deja vus plus tot dans la suite : un seul point
        if cerveau.juge.region(reglages) == "R":
            attendus.append(i)
    assert sorted(c["indice"] for c in plan["choix"] if c["source"] == "hypothese") == attendus[:4]
    assert sources["statistique"] >= 2 and sources["hasard"] >= 2 and sources["statistique"] + sources["hasard"] == 16
    assert "ia" not in sources, "sans proposition de l'IA, aucune part pour elle"


def test_une_fois_ses_trente_essais_tires_sans_regarder_l_hypothese_ne_prend_plus_rien() -> None:
    region_r = {"horizon_ms": 1_800_000, "signed_depth_imbalance_minimum": 0.2, "stop_loss_bps": 200.0, "core_notional_usd": 60.0}
    trente = [{"sequence_index": 5000 + i, "trial_number": i, "parameters": region_r, "daily_mean_usd_per_active_day": -1.0,
               "daily_lcb_usd_per_active_day": -2.0, "closed_trade_count": 50, "active_day_count": 6, "note": -5.0} for i in range(30)]
    essais = [cerveau.alleger(e) for e in premiers_essais()] + trente
    assert composer(essais=essais)["quota_hypothese"] == 0
    assert composer(essais=essais, exclus_du_jugement={5000 + i for i in range(30)})["quota_hypothese"] == 4, \
        "des essais CHOISIS ne comptent pas pour elle : il lui en manque toujours"


def test_les_choix_appris_penchent_vers_ce_qui_a_le_moins_perdu() -> None:
    plan = composer(taille=40)
    rang = DOMAINES["horizon_ms"].index
    appris = [rang(tirage(c["indice"])["horizon_ms"]) for c in plan["choix"] if c["source"] == "statistique"]
    au_hasard = [rang(tirage(i)["horizon_ms"]) for i in range(500, 1500) if tirage(i) is not None]
    assert sum(appris) / len(appris) > sum(au_hasard) / len(au_hasard) + 1.0


def test_les_propositions_de_l_ia_deviennent_le_point_de_la_suite_le_plus_proche() -> None:
    propositions = [{"horizon_ms": 3_600_000, "stop_loss_bps": 200.0}, {"horizon_ms": 30_000, "stop_loss_bps": 30.0}]
    plan = composer(propositions_ia=propositions, resultats_des_sources={"ia": {"succes": 30, "essais": 40}})
    de_l_ia = [c for c in plan["choix"] if c["source"] == "ia"]
    assert len(de_l_ia) == 2, "deux propositions valides : deux essais, pas plus, meme si sa part etait plus grande"
    for choix, voulue in zip(sorted(de_l_ia, key=lambda c: c["proposition"]["horizon_ms"], reverse=True), propositions, strict=True):
        assert choix["proposition"] == voulue
        assert {nom: tirage(choix["indice"])[nom] for nom in voulue} == voulue, "le bassin est assez grand pour un point exact"
    assert len(plan["choix"]) == 20, "le reste de sa part revient a la statistique et au hasard"
    assert plan["ia"] == {"proposees": 2, "retenues": 2, "exactes": 2}
    assert all(c["correspondance"] == "exacte" and c["ecarts"] == 0 for c in de_l_ia)


def _proposition_absente_du_bassin(taille_du_bassin: int) -> tuple[dict, int]:
    """Une proposition (duree, stop) qu'aucun point du bassin ne porte, et le dernier numero du bassin."""
    premier = max(e["sequence_index"] for e in premiers_essais()) + 1
    bassin = cerveau.bassin(tirage, premier, taille_du_bassin)
    for duree in DOMAINES["horizon_ms"]:
        for stop in DOMAINES["stop_loss_bps"]:
            voulue = {"horizon_ms": duree, "stop_loss_bps": stop}
            if not any(all(r[nom] == v for nom, v in voulue.items()) for _i, r in bassin):
                return voulue, max(i for i, _r in bassin)
    raise AssertionError("le petit monde du test devrait laisser une combinaison hors du bassin")


def test_une_proposition_absente_du_bassin_est_cherchee_exacte_plus_loin_dans_la_suite(monkeypatch) -> None:
    """3/12 (constat de Codex, mesure le meme jour : 20 propositions sur 151 essayees telles quelles) : le bassin ne
    contient presque jamais la combinaison exacte d'une proposition de 6 reglages. Le cerveau la cherche donc plus loin
    dans la suite du moteur ; l'essai garde son numero de suite et ses reglages d'origine (identite inchangee)."""
    monkeypatch.setattr(cerveau, "TAILLE_DU_BASSIN", 3)
    voulue, fin_du_bassin = _proposition_absente_du_bassin(3)
    plan = composer(propositions_ia=[voulue], resultats_des_sources={"ia": {"succes": 30, "essais": 40}})
    (choix,) = [c for c in plan["choix"] if c["source"] == "ia"]
    assert {nom: tirage(choix["indice"])[nom] for nom in voulue} == voulue, "essayee telle quelle"
    assert choix["correspondance"] == "exacte" and choix["ecarts"] == 0
    assert choix["indice"] > fin_du_bassin, "trouvee plus loin que le bassin"
    assert plan["ia"]["exactes"] == 1


def test_une_proposition_introuvable_garde_le_point_le_plus_proche_et_le_dit(monkeypatch) -> None:
    monkeypatch.setattr(cerveau, "TAILLE_DU_BASSIN", 3)
    monkeypatch.setattr(cerveau, "PORTEE_DE_LA_RECHERCHE_EXACTE", 0)
    voulue, _fin = _proposition_absente_du_bassin(3)
    plan = composer(propositions_ia=[voulue], resultats_des_sources={"ia": {"succes": 30, "essais": 40}})
    (choix,) = [c for c in plan["choix"] if c["source"] == "ia"]
    assert choix["correspondance"] == "voisine" and choix["ecarts"] >= 1
    assert sum(tirage(choix["indice"])[nom] != valeur for nom, valeur in voulue.items()) == choix["ecarts"]
    assert plan["ia"]["exactes"] == 0


def test_la_recherche_exacte_ne_reprend_jamais_un_reglage_deja_essaye_ni_un_point_deja_pris(monkeypatch) -> None:
    monkeypatch.setattr(cerveau, "TAILLE_DU_BASSIN", 3)
    voulue, _fin = _proposition_absente_du_bassin(3)
    plan = composer(propositions_ia=[voulue, dict(voulue)], resultats_des_sources={"ia": {"succes": 30, "essais": 40}})
    de_l_ia = [c for c in plan["choix"] if c["source"] == "ia"]
    assert len({c["indice"] for c in de_l_ia}) == len(de_l_ia) == 2, "deux propositions identiques : deux points distincts"
    assert all(c["correspondance"] == "exacte" for c in de_l_ia)
    essayes = {cerveau.apprenant.cle_des_reglages(e["parameters"]) for e in premiers_essais()}
    assert not any(cerveau.apprenant.cle_des_reglages(tirage(c["indice"])) in essayes for c in de_l_ia)


def test_la_part_de_chaque_source_suit_ses_resultats() -> None:
    propositions = [{"horizon_ms": h, "stop_loss_bps": s} for h in DOMAINES["horizon_ms"] for s in DOMAINES["stop_loss_bps"]]
    bonne = composer(propositions_ia=propositions, taille=40, resultats_des_sources={
        "ia": {"succes": 18, "essais": 20}, "statistique": {"succes": 2, "essais": 20}, "hasard": {"succes": 2, "essais": 20}})
    mauvaise = composer(propositions_ia=propositions, taille=40, resultats_des_sources={
        "ia": {"succes": 0, "essais": 20}, "statistique": {"succes": 12, "essais": 20}, "hasard": {"succes": 4, "essais": 20}})
    part = lambda plan: Counter(c["source"] for c in plan["choix"])["ia"]  # noqa: E731
    assert part(bonne) > part(mauvaise) >= 4, "une IA qui se trompe garde un plancher, une IA qui trouve recoit plus"


# ------------------------------------------------------------------ l'IA
def test_une_proposition_hors_du_domaine_ou_incomplete_est_refusee() -> None:
    reponse = {"idee": "tenir longtemps", "propositions": [
        {"horizon_ms": 3600000, "stop_loss_bps": 200}, {"horizon_ms": 12345, "stop_loss_bps": 200}, {"horizon_ms": 900000},
        "du texte", {"horizon_ms": 3600000, "stop_loss_bps": 200.0}]}
    valides, refusees = cerveau.propositions_valides(reponse, ("horizon_ms", "stop_loss_bps"), DOMAINES)
    assert valides == [{"horizon_ms": 3_600_000, "stop_loss_bps": 200.0}], "le doublon n'est garde qu'une fois"
    assert refusees == 3, "une valeur inconnue, un reglage manquant, un texte"
    assert cerveau.propositions_valides(None, ("horizon_ms",), DOMAINES) == ([], 0)
    assert cerveau.propositions_valides({"propositions": "rien"}, ("horizon_ms",), DOMAINES) == ([], 0)


def test_la_consigne_donne_des_classements_et_le_bilan_de_ses_propositions_passees() -> None:
    """MESURE DU 2/12/2026 : le modele local se trompe 4 fois sur 18 quand il doit comparer des chiffres, jamais quand
    le labo lui donne les valeurs deja classees. La consigne ne lui fait donc comparer aucun chiffre."""
    essais = [cerveau.alleger(e) for e in premiers_essais(200)]
    lecons = cerveau.apprenant.ce_qui_marche(essais, DOMAINES)
    historique = [{"proposition": {"horizon_ms": 3_600_000, "stop_loss_bps": 200.0}, "verdict": "bonne"},
                  {"proposition": {"horizon_ms": 30_000, "stop_loss_bps": 30.0}, "verdict": "mauvaise"}]
    messages = cerveau.textes.consigne_pour_l_ia(lecons, ("horizon_ms", "stop_loss_bps"), DOMAINES, historique, combien=6)
    texte = messages[-1]["content"]
    systeme = messages[0]["content"]
    assert "3600000 > 1800000 > 900000 > 300000 > 30000" in texte, "les durees, de la meilleure a la pire"
    assert "bonne" in texte and "mauvaise" in texte and "6" in texte
    assert "-4" not in texte and "-20" not in texte, "aucun resultat chiffre a comparer"
    assert "uniquement le laboratoire Copy-Vault" in systeme and "100 USD, levier x1" in systeme
    assert "tu ne passes jamais d'ordre" in systeme and "ne peux jamais promouvoir" in systeme
    assert "pas de gagner sur chaque trade" in systeme and "trades perdants sont normaux" in systeme
    assert "résultat net par trade" in systeme and "le moins mauvais" in systeme
    schema = cerveau.textes.schema_des_propositions(("horizon_ms", "stop_loss_bps"), DOMAINES, combien=6)
    reglage = schema["properties"]["propositions"]["items"]
    assert reglage["properties"]["horizon_ms"]["enum"] == list(DOMAINES["horizon_ms"]) and reglage["required"] == ["horizon_ms", "stop_loss_bps"]
    assert schema["properties"]["propositions"]["maxItems"] == 6


# ------------------------------------------------------------------ preparer puis conclure (dossiers jetables)
def _monde(tmp_path: Path, essais: list[dict]) -> tuple[Path, Path, Path]:
    racine, espace = tmp_path / "projet", tmp_path / "projet" / "runtime" / "rejeu"
    campagne = racine / "runtime" / "codex_research" / "copy_vault_continuous_lab" / DIGEST
    campagne.mkdir(parents=True)
    espace.mkdir(parents=True)
    (espace / "SAFE_INPUT_MANIFEST.json").write_text(json.dumps({"selection_digest": DIGEST}), encoding="utf-8")
    (campagne / "TRIALS.jsonl").write_text("".join(json.dumps(e) + "\n" for e in essais), encoding="utf-8")
    return racine, espace, campagne


def _ia(propositions: list[dict] | None):
    def proposer(**_options) -> dict:
        if propositions is None:
            return {"etat": "ABSENTE", "propositions": [], "refusees": 0, "idee": "", "duree_s": 0.0}
        return {"etat": "OK", "propositions": propositions, "refusees": 1, "idee": "tenir plus longtemps", "duree_s": 12.0}
    return proposer


def _preparer(racine: Path, espace: Path, ia=None, **options) -> dict | None:
    return cerveau.preparer(racine, espace, taille=20, domaines=DOMAINES, tirage=tirage, proposer=ia or _ia(None),
                            dire=lambda _t: None, **options)


def _jouer(campagne: Path, plan: dict) -> None:
    """Le moteur essaie les points du plan : leurs resultats s'ajoutent a son journal."""
    with (campagne / "TRIALS.jsonl").open("a", encoding="utf-8") as flux:
        for choix in plan["choix"]:
            flux.write(json.dumps(essai(choix["indice"])) + "\n")


def test_preparer_refuse_une_memoire_illisible_sans_l_ecraser(tmp_path: Path) -> None:
    racine, espace, _campagne = _monde(tmp_path, premiers_essais())
    memoire = racine / cerveau.MEMOIRE
    memoire.parent.mkdir(parents=True)
    memoire.write_bytes(b"{memoire-corrompue")
    with pytest.raises(ValueError):
        _preparer(racine, espace)
    assert memoire.read_bytes() == b"{memoire-corrompue"
    assert not (espace / cerveau.LOT).exists()
    assert not (espace / cerveau.REGISTRE).exists()


def test_une_panne_du_modele_est_visible_et_le_lot_reste_attribuable(tmp_path: Path) -> None:
    racine, espace, _campagne = _monde(tmp_path, premiers_essais())

    def modele_indisponible(**_kwargs):
        raise TimeoutError("modèle indisponible")

    plan = _preparer(racine, espace, ia=modele_indisponible)
    assert plan["ia"]["etat"] == "ERREUR"
    assert plan["ia"]["erreur"] == "TimeoutError"
    assert plan["choix"] and all(choix["source"] != "ia" for choix in plan["choix"])
    inscrit = json.loads((espace / cerveau.LOT).read_text(encoding="utf-8"))
    assert inscrit["ia"]["etat"] == "ERREUR"


def test_ecriture_atomique_garde_l_ancienne_memoire_si_le_remplacement_echoue(tmp_path: Path, monkeypatch) -> None:
    cible = tmp_path / "memoire.json"
    cible.write_text('{"ancienne":true}\n', encoding="utf-8")

    def echec(_self, _target):
        raise OSError("remplacement interrompu")

    monkeypatch.setattr(Path, "replace", echec)
    with pytest.raises(OSError, match="remplacement interrompu"):
        cerveau._ecrire_json(cible, {"nouvelle": True})
    assert json.loads(cible.read_text(encoding="utf-8")) == {"ancienne": True}
    assert list(tmp_path.iterdir()) == [cible]


def test_bilan_corrompu_bloque_la_preparation_sans_nouveau_plan(tmp_path: Path) -> None:
    racine, espace, _campagne = _monde(tmp_path, premiers_essais())
    bilan = espace / cerveau.BILAN
    bilan.write_text("{illisible", encoding="utf-8")
    with pytest.raises(cerveau.LotNonMesurable, match="bilan du cerveau illisible"):
        _preparer(racine, espace)
    assert bilan.read_text(encoding="utf-8") == "{illisible"
    assert not (espace / cerveau.LOT).exists()


def test_preparer_ecrit_le_plan_et_le_registre_avant_le_lot(tmp_path: Path) -> None:
    racine, espace, _campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace, ia=_ia([{"horizon_ms": 3_600_000, "stop_loss_bps": 200.0, "signed_depth_imbalance_minimum": 0.0,
                                              "core_notional_usd": 60.0}]))
    assert plan["lot"] == 1 and len(plan["choix"]) == 20
    assert json.loads((espace / cerveau.LOT).read_text(encoding="utf-8"))["choix"] == plan["choix"]
    registre = [json.loads(x) for x in (espace / cerveau.REGISTRE).read_text(encoding="utf-8").splitlines()]
    assert len(registre) == 1 and registre[0]["lot"] == 1
    assert [(c["indice"], c["source"]) for c in registre[0]["choix"]] == [(c["indice"], c["source"]) for c in plan["choix"]]
    assert cerveau.juge.indices_choisis(espace) == {c["indice"] for c in plan["choix"] if c["source"] in ("statistique", "ia")}, \
        "le juge de l'hypothese sait quels essais ecarter AVANT qu'ils ne soient joues"
    assert plan["ia"]["etat"] == "OK" and Counter(c["source"] for c in plan["choix"])["ia"] == 1


def test_sans_ia_le_lot_se_compose_quand_meme(tmp_path: Path) -> None:
    racine, espace, _campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace)
    assert len(plan["choix"]) == 20 and plan["ia"]["etat"] == "ABSENTE"
    assert set(Counter(c["source"] for c in plan["choix"])) == {"hypothese", "statistique", "hasard"}


def test_un_lot_interrompu_est_repris_tel_quel_sans_nouveau_plan(tmp_path: Path) -> None:
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace)
    with (campagne / "TRIALS.jsonl").open("a", encoding="utf-8") as flux:      # le moteur s'arrete apres 5 essais du plan
        for choix in plan["choix"][:5]:
            flux.write(json.dumps(essai(choix["indice"])) + "\n")
    repris = _preparer(racine, espace)
    assert repris["choix"] == plan["choix"] and repris["lot"] == 1 and repris["repris"] is True
    assert repris["indices_restants"] == [c["indice"] for c in plan["choix"][5:]]
    assert len((espace / cerveau.REGISTRE).read_text(encoding="utf-8").splitlines()) == 1, "le registre n'est pas double"


def test_conclure_rend_chaque_essai_a_sa_source_et_ecrit_la_memoire_et_le_carnet(tmp_path: Path) -> None:
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace)
    _jouer(campagne, plan)
    bilan = cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "03/12/2026 à 00:10", dire=lambda _t: None)
    assert bilan["lot"] == 1 and bilan["essais_du_lot"] == 20
    assert sum(ligne["essais"] for ligne in bilan["par_source"].values()) == 20
    assert set(bilan["par_source"]) == {"hypothese", "statistique", "hasard"}
    assert bilan["par_source"]["statistique"]["note_mediane"] > bilan["avant"]["mediane_pb"], "les choix appris perdent moins"
    assert bilan["meilleur_pb"] >= bilan["avant"]["meilleur_pb"]
    memoire = json.loads((racine / cerveau.MEMOIRE).read_text(encoding="utf-8"))
    assert memoire["sources"]["statistique"]["essais"] == bilan["par_source"]["statistique"]["essais"]
    assert memoire["campagnes"][DIGEST[:16]]["lots"][-1]["lot"] == 1 and "horizon_ms" in memoire["lecons"]
    carnet = (racine / cerveau.CARNET).read_text(encoding="utf-8")
    assert "lot n° 1" in carnet and "03/12/2026 à 00:10" in carnet and "statistique" in carnet
    assert "pas une preuve" in carnet, "un progres sur les jours d'apprentissage n'est jamais presente comme un gain"
    # une seconde conclusion du meme lot ne compte rien deux fois
    encore = cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "03/12/2026 à 00:11", dire=lambda _t: None)
    assert encore is None
    assert json.loads((racine / cerveau.MEMOIRE).read_text(encoding="utf-8"))["sources"] == memoire["sources"]
    assert (racine / cerveau.CARNET).read_text(encoding="utf-8").count("lot n° 1") == carnet.count("lot n° 1")


def test_d_un_lot_au_suivant_le_carnet_s_ajoute_devant_et_les_vieux_resultats_pesent_moins(tmp_path: Path) -> None:
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    for heure in ("03/12/2026 à 00:10", "03/12/2026 à 01:10"):
        plan = _preparer(racine, espace)
        _jouer(campagne, plan)
        cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda heure=heure: heure, dire=lambda _t: None)
    carnet = (racine / cerveau.CARNET).read_text(encoding="utf-8")
    assert carnet.index("lot n° 2") < carnet.index("lot n° 1"), "le passage le plus recent se lit en premier"
    memoire = json.loads((racine / cerveau.MEMOIRE).read_text(encoding="utf-8"))
    lots = memoire["campagnes"][DIGEST[:16]]["lots"]
    assert [lot["lot"] for lot in lots] == [1, 2]
    attendu = cerveau.OUBLI * lots[0]["par_source"]["statistique"]["essais"] + lots[1]["par_source"]["statistique"]["essais"]
    assert memoire["sources"]["statistique"]["essais"] == pytest.approx(attendu)
    assert 0.0 < cerveau.OUBLI < 1.0, "un resultat ancien pese MOINS qu'un neuf : sans cela une source qui s'ameliore ne remonte pas"
    assert memoire["sources"]["statistique"]["essais"] < sum(lot["par_source"]["statistique"]["essais"] for lot in lots)
    assert plan["lot"] == 2 and plan["premier_indice"] > max(c["indice"] for c in json.loads(
        (espace / cerveau.REGISTRE).read_text(encoding="utf-8").splitlines()[0])["choix"])


def test_le_progres_se_mesure_au_meilleur_resultat_par_trade(tmp_path: Path) -> None:
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace)
    with (campagne / "TRIALS.jsonl").open("a", encoding="utf-8") as flux:      # un lot qui ne fait pas mieux qu'avant
        for choix in plan["choix"]:
            flux.write(json.dumps(essai(choix["indice"], pb=-25.0)) + "\n")
    bilan = cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "h", dire=lambda _t: None)
    assert bilan["lots_sans_progres"] == 1 and bilan["progresse"] is True, "un lot sans progres : il continue"
    plan = _preparer(racine, espace)
    with (campagne / "TRIALS.jsonl").open("a", encoding="utf-8") as flux:      # un lot qui trouve nettement mieux
        for choix in plan["choix"]:
            flux.write(json.dumps(essai(choix["indice"], pb=+2.0)) + "\n")
    bilan = cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "h", dire=lambda _t: None)
    assert bilan["lots_sans_progres"] == 0 and bilan["meilleur_pb"] == pytest.approx(2.0)
    assert cerveau.progresse({"lots_sans_progres": cerveau.PATIENCE - 1}) and not cerveau.progresse({"lots_sans_progres": cerveau.PATIENCE})


def test_les_essais_d_un_autre_corpus_conseillent_sans_jamais_decider() -> None:
    assert cerveau.poids_du_passe(40) == cerveau.POIDS_DU_PASSE_MAX, "une petite campagne passee : chaque essai pese un quart"
    assert cerveau.poids_du_passe(100_000) * 100_000 == pytest.approx(cerveau.EQUIVALENT_DU_PASSE), \
        "une campagne de 100 000 essais ne pese jamais plus que cent essais du corpus du jour"
    assert cerveau.poids_du_passe(0) == 0.0


# ------------------------------------------------------------------ des lecons honnetes (2/12/2026, apres le premier essai reel)
def test_un_reglage_sans_effet_propre_n_est_ni_note_ni_propose_a_l_ia() -> None:
    """LU DANS LE MOTEUR le 2/12/2026 : la « mise de test » n'est engagee que si le plafond de gain journalier est
    actif, et ce plafond n'a qu'une valeur (desactive). Elle ne change donc aucun trade ; au premier essai reel du
    cerveau elle figurait pourtant parmi les huit reglages « qui comptent » (elle ne fait que suivre la mise par
    trade, a cause de la regle « les deux mises tiennent dans 100 $ »)."""
    moteur = {**DOMAINES, "probe_notional_usd": (10.0, 20.0), "daily_profit_lock_usd": (1_000_000.0,), "paper_leverage": (1.0,)}
    assert cerveau.reglages_inertes(moteur) == {"probe_notional_usd", "daily_profit_lock_usd", "paper_leverage"}
    actif = {**moteur, "daily_profit_lock_usd": (5.0, 1_000_000.0)}
    assert cerveau.reglages_inertes(actif) == {"paper_leverage"}, "plafond actif : la mise de test compte de nouveau"
    assert set(cerveau.domaines_utiles(moteur)) == set(DOMAINES)


def test_l_ia_recoit_d_abord_les_reglages_dont_l_effet_est_net() -> None:
    essais = [cerveau.alleger(e) for e in premiers_essais(200)]
    lecons = cerveau.apprenant.ce_qui_marche(essais, DOMAINES)
    noms = cerveau.noms_pour_l_ia(lecons, DOMAINES)
    assert noms[0] == "horizon_ms" and set(noms) == set(DOMAINES), "le reglage net d'abord, puis les autres par force"
    assert len(cerveau.noms_pour_l_ia(lecons, DOMAINES, combien=2)) == 2
    texte = cerveau.textes.consigne_pour_l_ia(lecons, noms, DOMAINES, [], combien=4)[-1]["content"]
    assert "horizon_ms (durée de détention) [différence nette]" in texte
    assert "[pas de différence nette" in texte, "un reglage dont l'ecart reste dans le bruit est dit tel quel"


def test_le_carnet_ne_presente_comme_lecon_que_ce_qui_depasse_le_bruit() -> None:
    essais = [cerveau.alleger(e) for e in premiers_essais(200)]
    lecons = cerveau.apprenant.ce_qui_marche(essais, DOMAINES)
    ordre = cerveau.apprenant.reglages_qui_comptent(lecons)
    assert ordre == ["horizon_ms"]
    phrases = cerveau.textes.ce_qui_marche_en_mots(lecons, ordre)
    assert len(phrases) == 1 and "durée de détention" in phrases[0] and "1 h" in phrases[0] and "30 s" in phrases[0]
    bilan = {"heure": "h", "lot": 1, "campagne": "c", "essais_du_lot": 4, "par_source": {}, "mediane_pb_du_lot": -9.0,
             "meilleur_pb_du_lot": -4.0, "meilleur_pb": -4.0, "avant": {"mediane_pb": -12.0, "meilleur_pb": -4.5, "essais": 100},
             "lots_sans_progres": 1, "ia": {}}
    assert "durée de détention" in cerveau.textes.entree_du_carnet(bilan, lecons, ordre)
    sans = cerveau.textes.entree_du_carnet(bilan, lecons, [])
    assert "aucun réglage ne fait de différence nette" in sans and "stop" not in sans


# ------------------------------------------------------------------ a taille de mise egale (2/12/2026)
ECHELLE = {**DOMAINES, "vol_target_move_frac": (0.0, 0.01)}


def _essai_brut(indice: int, reglages: dict, pb_par_dollar_reel: float, *, trades: int = 100) -> dict:
    """Un essai dont la mise reelle est 1,5 fois la mise reglee quand la mise est ajustee a la volatilite."""
    echelle = 1.5 if reglages["vol_target_move_frac"] else 1.0
    usd_par_jour = echelle * pb_par_dollar_reel * trades * reglages["core_notional_usd"] / 1e4 / 6
    return {"sequence_index": indice, "trial_number": indice, "parameters": reglages, "daily_mean_usd_per_active_day": usd_par_jour,
            "daily_lcb_usd_per_active_day": usd_par_jour - 1.0, "closed_trade_count": trades, "active_day_count": 6}


def _reglages(indice: int, ajustee: bool) -> dict:
    return {**tirage(indice), "vol_target_move_frac": 0.01 if ajustee else 0.0}


def test_la_taille_de_la_mise_n_est_ni_une_lecon_ni_un_reglage_pour_l_ia() -> None:
    assert cerveau.strates(ECHELLE) == ("vol_target_move_frac",) and cerveau.strates(DOMAINES) == ()
    hasard = random.Random(3)
    essais = []
    for indice in [i for i in range(1, 400) if tirage(i) is not None][:240]:
        reglages = _reglages(indice, hasard.random() < 0.5)
        pb = -20.0 + 4.0 * DOMAINES["horizon_ms"].index(reglages["horizon_ms"]) + hasard.gauss(0.0, 0.5)
        essais.append(cerveau.alleger(_essai_brut(indice, reglages, pb)))
    lecons, nets = cerveau._lecons(essais, ECHELLE)
    assert nets == ["horizon_ms"], "la duree est une lecon ; grossir la mise n'en est pas une"
    assert lecons["vol_target_move_frac"]["net"] is False
    assert "vol_target_move_frac" not in cerveau.noms_pour_l_ia(lecons, ECHELLE)


def test_dans_un_lot_les_sources_sont_comparees_a_taille_de_mise_egale(tmp_path: Path) -> None:
    """Deux sources dont les trades valent AUTANT ; l'une a tire des reglages qui grossissent la mise de moitie. A notes
    brutes elle perd « plus » et n'a aucun essai dans le meilleur quart : sa part fondrait sans raison."""
    hasard = random.Random(9)
    valides = [i for i in range(1, 400) if tirage(i) is not None]
    avant = [_essai_brut(i, _reglages(i, k % 2 == 0), -15.0 + hasard.gauss(0.0, 1.0)) for k, i in enumerate(valides[:60])]
    lot = valides[60:80]
    choix = [{"indice": i, "source": "statistique" if k < 10 else "hasard"} for k, i in enumerate(lot)]
    joues = [_essai_brut(i, _reglages(i, k < 10), -15.0 + hasard.gauss(0.0, 1.0)) for k, i in enumerate(lot)]
    racine, espace, _campagne = _monde(tmp_path, avant + joues)
    (espace / cerveau.REGISTRE).write_text(json.dumps({"lot": 1, "premier_indice": lot[0], "choix": choix}) + "\n", encoding="utf-8")
    brut = cerveau.apprenant.bilan_des_sources([{"source": c["source"], "note": cerveau.alleger(e)["note"]} for c, e in zip(choix, joues, strict=True)])
    assert brut["statistique"]["dans_le_meilleur_quart"] == 0, "a notes brutes, la source aux grosses mises n'a aucun bon essai"
    bilan = cerveau.conclure(racine, espace, domaines=ECHELLE, heure=lambda: "h", dire=lambda _t: None)
    assert bilan["par_source"]["statistique"]["dans_le_meilleur_quart"] >= 1
    assert bilan["par_source"]["statistique"]["dans_le_meilleur_quart"] + bilan["par_source"]["hasard"]["dans_le_meilleur_quart"] == 5


# ------------------------------------------------------------------ la place, et des mots clairs (3/12/2026)
def test_sans_place_sur_la_machine_l_ia_n_est_pas_allumee(monkeypatch) -> None:
    def interdit(**_options):
        raise AssertionError("l'IA ne doit pas etre allumee quand la place manque")

    monkeypatch.setattr(cerveau.ia, "serveur_a_la_demande", interdit)
    # 12/12/2026 : le cerveau demande OÙ tourner (carte, processeur, ou nulle part) ; même refus qu'avant.
    monkeypatch.setattr(cerveau.ia, "ou_tourner", lambda: (None, "mémoire vive disponible 2,0 Go, il en faut 3,0"))
    reponse = cerveau.proposer_avec_ollama(lecons={}, noms=("horizon_ms",), domaines=DOMAINES, historique=[], combien=4, graine=1,
                                           dire=lambda _t: None)
    assert reponse["etat"] == "PAS_DE_PLACE" and reponse["propositions"] == [] and "2,0 Go" in reponse["raison"]


def test_le_carnet_nomme_le_corpus_par_ses_dates_et_distingue_les_lots_du_cerveau(tmp_path: Path) -> None:
    """Le pilote compte les lots du moteur (le premier lot appris du 3/12 etait son lot n° 4) ; le cerveau compte les
    siens. Le carnet le dit, et nomme le corpus par ses dates plutot que par une empreinte."""
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    (espace / "plan_tranches.json").write_text(json.dumps({"couverture": {"premier_ms": 1795046400000, "dernier_ms": 1796083200000}}),
                                               encoding="utf-8")
    plan = _preparer(racine, espace)
    _jouer(campagne, plan)
    bilan = cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "h", dire=lambda _t: None)
    carnet = (racine / cerveau.CARNET).read_text(encoding="utf-8")
    assert "lot n° 1 du cerveau" in carnet and "100 essais avant lui" in carnet
    assert bilan["corpus"] == "du 19/11 au 01/12" and "corpus du 19/11 au 01/12" in carnet and DIGEST[:16] not in carnet


# ------------------------------------------------------------------ l'IA part de ce qui a le moins perdu (3/12/2026)
def test_l_ia_recoit_les_meilleurs_essais_deja_trouves(tmp_path: Path) -> None:
    """Florent, le 2/12/2026 : « L'IA aussi doit s'ameliorer ». En plus des classements et du resultat de ses propres
    propositions, elle recoit les cinq meilleurs essais du corpus, toutes sources confondues et a taille de mise
    egale, du meilleur au moins bon : elle part de ce qui a le moins perdu au lieu de repartir de zero."""
    recus: dict = {}

    def proposer(**options) -> dict:
        recus.update(options)
        return {"etat": "OK", "propositions": [], "refusees": 0, "idee": "", "duree_s": 1.0}

    racine, espace, _campagne = _monde(tmp_path, premiers_essais())
    _preparer(racine, espace, ia=proposer)
    meilleurs = recus["meilleurs"]
    assert len(meilleurs) == 5 and all(list(m) == list(recus["noms"]) for m in meilleurs)
    assert meilleurs[0]["horizon_ms"] == 3_600_000, "dans ce petit monde, les essais qui perdent le moins tiennent le plus longtemps"
    texte = cerveau.textes.consigne_pour_l_ia(recus["lecons"], recus["noms"], DOMAINES, [], combien=4, meilleurs=meilleurs)[-1]["content"]
    assert "LES MEILLEURS ESSAIS" in texte and "1. " in texte and texte.index("1. ") < texte.index("5. ")
    assert f"horizon_ms={meilleurs[0]['horizon_ms']}" in texte
    sans = cerveau.textes.consigne_pour_l_ia(recus["lecons"], recus["noms"], DOMAINES, [], combien=4)[-1]["content"]
    assert "LES MEILLEURS ESSAIS" not in sans, "sans essai note, la section n'apparait pas"


# ------------------------------------------------------------------ l'IA se note une lecon apres chaque lot (3/12/2026)
PROPOSITIONS = [{"horizon_ms": 3_600_000, "stop_loss_bps": 200.0, "signed_depth_imbalance_minimum": 0.0, "core_notional_usd": 60.0},
                {"horizon_ms": 1_800_000, "stop_loss_bps": 30.0, "signed_depth_imbalance_minimum": 0.0, "core_notional_usd": 60.0}]
#   (aucune des deux ne prend la duree de 30 secondes : dans ce petit monde c'est le pire groupe d'un reglage a effet net,
#    et le labo ecarterait la proposition avant de l'essayer)


def test_apres_un_lot_l_ia_ecrit_une_lecon_pour_elle_meme_et_la_relit_au_lot_suivant(tmp_path: Path) -> None:
    """Florent, le 2/12/2026 : « L'IA aussi doit s'ameliorer ». Apres chaque lot ou elle a propose des essais, l'IA
    recoit le verdict de ses propositions et ecrit UNE courte lecon. Cette lecon est gardee dans la memoire du labo,
    citee au carnet comme ses mots (non verifies), et lui est relue avant ses propositions suivantes."""
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace, ia=_ia(PROPOSITIONS))
    _jouer(campagne, plan)
    recus: dict = {}

    def reflechir(**options) -> str:
        recus.update(options)
        return "Tenir longtemps a moins perdu que tenir trente secondes."

    cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "h", dire=lambda _t: None, reflechir=reflechir)
    mesures = [c["proposition"] for c in plan["choix"] if c["source"] == "ia" and c["correspondance"] == "exacte"]
    assert mesures and [v["proposition"] for v in recus["verdicts"]] == mesures
    assert {v["verdict"] for v in recus["verdicts"]} <= {"bonne", "moyenne", "mauvaise"}
    assert recus["verdicts"][0]["proposition"] in PROPOSITIONS and len(recus["meilleurs"]) == 5
    memoire = json.loads((racine / cerveau.MEMOIRE).read_text(encoding="utf-8"))
    assert memoire["ia"]["lecons"] == [{"lot": 1, "lecon": "Tenir longtemps a moins perdu que tenir trente secondes."}]
    carnet = (racine / cerveau.CARNET).read_text(encoding="utf-8")
    assert "Tenir longtemps a moins perdu" in carnet and "non vérifiés" in carnet
    # au lot suivant, la lecon lui est relue
    vus: dict = {}

    def proposer(**options) -> dict:
        vus.update(options)
        return {"etat": "OK", "propositions": [], "refusees": 0, "idee": "", "duree_s": 1.0}

    _preparer(racine, espace, ia=proposer)
    assert vus["notes"][0].startswith("Diagnostic TRAIN du labo, lot 1")
    assert vus["notes"][1:] == ["Tenir longtemps a moins perdu que tenir trente secondes."]
    texte = cerveau.textes.consigne_pour_l_ia(vus["lecons"], vus["noms"], DOMAINES, [], combien=4, notes=vus["notes"])[-1]["content"]
    assert "TES NOTES" in texte and "Tenir longtemps a moins perdu" in texte
    assert "TES NOTES" not in cerveau.textes.consigne_pour_l_ia(vus["lecons"], vus["noms"], DOMAINES, [], combien=4)[-1]["content"]


def test_une_panne_de_la_reflexion_ne_fait_pas_tomber_le_bilan_du_lot(tmp_path: Path) -> None:
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace, ia=_ia(PROPOSITIONS))
    _jouer(campagne, plan)

    def en_panne(**_options) -> str:
        raise RuntimeError("IA en panne")

    bilan = cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "h", dire=lambda _t: None, reflechir=en_panne)
    assert bilan["lot"] == 1 and (racine / cerveau.CARNET).is_file()
    assert json.loads((racine / cerveau.MEMOIRE).read_text(encoding="utf-8"))["ia"].get("lecons", []) == []


def test_sans_essai_de_l_ia_dans_le_lot_personne_ne_reflechit(tmp_path: Path, monkeypatch) -> None:
    def interdit(**_options):
        raise AssertionError("aucune proposition de l'IA n'a ete jouee : on ne l'allume pas pour rien")

    monkeypatch.setattr(cerveau, "lecon_de_l_ia", interdit)
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace)
    _jouer(campagne, plan)
    assert cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "h", dire=lambda _t: None)["lot"] == 1


def test_la_lecon_de_l_ia_demande_de_la_place_et_reste_courte(monkeypatch) -> None:
    verdicts = [{"proposition": {"horizon_ms": 30_000}, "verdict": "mauvaise"}]
    monkeypatch.setattr(cerveau.ia, "ou_tourner", lambda: (None, "mémoire vive disponible 2,0 Go, il en faut 3,0"))
    monkeypatch.setattr(cerveau.ia, "serveur_a_la_demande", lambda **_o: (_ for _ in ()).throw(AssertionError("pas de place : pas d'IA")))
    assert cerveau.lecon_de_l_ia(verdicts=verdicts, meilleurs=[], dire=lambda _t: None) is None
    import contextlib

    @contextlib.contextmanager
    def allumee(**_options):
        yield True

    monkeypatch.setattr(cerveau.ia, "ou_tourner", lambda: ("carte", ""))
    monkeypatch.setattr(cerveau.ia, "serveur_a_la_demande", allumee)
    monkeypatch.setattr(cerveau.ia, "demander", lambda *_a, **_o: {"lecon": "  " + "x" * 900 + "  "})
    lecon = cerveau.lecon_de_l_ia(verdicts=verdicts, meilleurs=[], dire=lambda _t: None)
    assert lecon is not None and len(lecon) <= 300
    monkeypatch.setattr(cerveau.ia, "demander", lambda *_a, **_o: {"autre": 1})
    assert cerveau.lecon_de_l_ia(verdicts=verdicts, meilleurs=[], dire=lambda _t: None) is None


def test_l_ia_est_interrogee_pour_toute_la_part_qu_elle_a_meritee(tmp_path: Path) -> None:
    """VU LE 3/12/2026 A 01:00 : apres un premier lot ou l'IA avait place 5 essais sur 16 dans le meilleur quart, sa
    part du lot suivant valait 19 essais, mais le labo ne lui demandait que 16 propositions. On lui demande desormais
    sa part prevue, plus une marge pour les propositions refusees ou en double."""
    racine, espace, _campagne = _monde(tmp_path, premiers_essais())
    memoire = racine / cerveau.MEMOIRE
    memoire.parent.mkdir(parents=True)
    memoire.write_text(json.dumps({"sources": {"ia": {"succes": 18, "essais": 20}, "statistique": {"succes": 2, "essais": 20},
                                               "hasard": {"succes": 2, "essais": 20}}}), encoding="utf-8")
    recus: dict = {}

    def proposer(**options) -> dict:
        recus.update(options)
        return {"etat": "OK", "propositions": [], "refusees": 0, "idee": "", "duree_s": 1.0}

    cerveau.preparer(racine, espace, taille=40, domaines=DOMAINES, tirage=tirage, proposer=proposer, dire=lambda _t: None)
    part = cerveau.apprenant.repartir(32, json.loads(memoire.read_text(encoding="utf-8"))["sources"], plancher=cerveau.PLANCHER,
                                      sources=["statistique", "hasard", "ia"])["ia"]
    assert part > 40 // 4, "sa part meritee depasse le quart du lot"
    assert recus["combien"] == part + cerveau.MARGE_DE_PROPOSITIONS, "on lui demande sa part, plus la marge"
    memoire.write_text(json.dumps({"sources": {}}), encoding="utf-8")
    (espace / cerveau.REGISTRE).unlink(missing_ok=True)
    (espace / cerveau.LOT).unlink(missing_ok=True)
    cerveau.preparer(racine, espace, taille=40, domaines=DOMAINES, tirage=tirage, proposer=proposer, dire=lambda _t: None)
    assert recus["combien"] == cerveau.apprenant.repartir(32, {}, plancher=cerveau.PLANCHER, sources=["statistique", "hasard", "ia"])["ia"] \
        + cerveau.MARGE_DE_PROPOSITIONS


# ------------------------------------------------------------------ le labo verifie les idees de l'IA (3/12/2026)
LECONS_NETTES = {
    "horizon_ms": {"net": True, "meilleur": 1, "pire": 3, "groupes": [
        {"valeurs": [30_000, 60_000], "mediane": -15.0, "essais": 40, "essayes": 40, "sans_resultat": 0.0},
        {"valeurs": [120_000, 180_000], "mediane": -14.0, "essais": 40, "essayes": 40, "sans_resultat": 0.0},
        {"valeurs": [300_000, 900_000], "mediane": -15.0, "essais": 40, "essayes": 40, "sans_resultat": 0.0},
        {"valeurs": [1_800_000, 3_600_000], "mediane": -23.0, "essais": 25, "essayes": 59, "sans_resultat": 0.58}]},
    "stop_loss_bps": {"net": False, "meilleur": 0, "pire": 1, "groupes": [
        {"valeurs": [30.0], "mediane": -14.0, "essais": 30, "essayes": 30, "sans_resultat": 0.0},
        {"valeurs": [90.0], "mediane": -16.0, "essais": 30, "essayes": 30, "sans_resultat": 0.0},
        {"valeurs": [200.0], "mediane": None, "essais": 2, "essayes": 30, "sans_resultat": 0.93}]},
}


def test_le_labo_ecarte_les_propositions_de_l_ia_contraires_a_ce_qu_il_sait_deja() -> None:
    """Un essai coute une minute de moteur. Une proposition qui prend la valeur du PIRE groupe d'un reglage a effet
    net, ou une valeur qui ne produit presque aucun trade, contredit ce que le labo a deja mesure : il l'ecarte et le
    dit. Un reglage sans effet net reste libre (le pire groupe d'un reglage non net n'est que du bruit)."""
    propositions = [
        {"horizon_ms": 120_000, "stop_loss_bps": 30.0},       # meilleur groupe : gardee
        {"horizon_ms": 30_000, "stop_loss_bps": 90.0},        # ni meilleur ni pire ; stop « pire » mais non net : gardee
        {"horizon_ms": 3_600_000, "stop_loss_bps": 30.0},     # pire groupe d'un reglage net : ecartee
        {"horizon_ms": 120_000, "stop_loss_bps": 200.0},      # valeur qui ne produit presque aucun trade : ecartee
    ]
    gardees, ecartees = cerveau.filtrer_selon_les_lecons(propositions, LECONS_NETTES)
    assert gardees == propositions[:2] and ecartees == 2
    assert cerveau.filtrer_selon_les_lecons(propositions, {}) == (propositions, 0), "sans lecon, rien n'est ecarte"
    assert cerveau.filtrer_selon_les_lecons([], LECONS_NETTES) == ([], 0)


def test_les_propositions_ecartees_sont_comptees_dans_le_plan_et_ne_prennent_aucun_essai(tmp_path: Path) -> None:
    racine, espace, _campagne = _monde(tmp_path, premiers_essais(200))
    pires = [{"horizon_ms": 30_000, "stop_loss_bps": s, "signed_depth_imbalance_minimum": 0.0, "core_notional_usd": 60.0}
             for s in DOMAINES["stop_loss_bps"]]
    bonne = {"horizon_ms": 3_600_000, "stop_loss_bps": 200.0, "signed_depth_imbalance_minimum": 0.0, "core_notional_usd": 60.0}
    plan = _preparer(racine, espace, ia=_ia([*pires, bonne]))
    de_l_ia = [c for c in plan["choix"] if c["source"] == "ia"]
    assert [c["proposition"]["horizon_ms"] for c in de_l_ia] == [3_600_000], "dans ce monde, 30 secondes est le pire groupe d'un reglage net"
    assert plan["ia"]["contraires"] == 3 and len(plan["choix"]) == 20


# ------------------------------------------------------------------ la facon de questionner l'IA se regle par la mesure
def test_la_facon_de_questionner_l_ia_se_lit_dans_un_fichier_et_revient_au_defaut_s_il_est_abime(tmp_path: Path) -> None:
    """Le banc d'essai (``tools/labo_ia_banc.py``) compare plusieurs facons de questionner le modele et ecrit la
    meilleure dans ``docs/labo/REGLAGE_DE_L_IA.json``. Le cerveau la relit a chaque lot ; un fichier absent, illisible
    ou hors des valeurs connues ne casse rien : la facon par defaut s'applique."""
    assert cerveau.reglage_de_l_ia(tmp_path) == cerveau.REGLAGE_PAR_DEFAUT
    fichier = tmp_path / cerveau.REGLAGE
    fichier.parent.mkdir(parents=True)
    fichier.write_text(json.dumps({"style": "voisinage", "temperature": 0.3, "reflexion": True, "note": 0.61, "mesure_le": "x"}),
                       encoding="utf-8")
    assert cerveau.reglage_de_l_ia(tmp_path) == {"style": "voisinage", "temperature": 0.3, "reflexion": True}
    for abime in ('{"style": "inconnu", "temperature": 0.3, "reflexion": true}', '{"style": "voisinage", "temperature": 9, "reflexion": true}',
                  '{"style": "voisinage", "temperature": 0.3, "reflexion": "oui"}', "{illisible", "[1]"):
        fichier.write_text(abime, encoding="utf-8")
        assert cerveau.reglage_de_l_ia(tmp_path) == cerveau.REGLAGE_PAR_DEFAUT, abime


def test_la_consigne_et_le_format_changent_avec_la_facon_de_questionner() -> None:
    essais = [cerveau.alleger(e) for e in premiers_essais(200)]
    lecons = cerveau.apprenant.ce_qui_marche(essais, DOMAINES)
    noms = cerveau.noms_pour_l_ia(lecons, DOMAINES)
    T = cerveau.textes
    assert set(T.STYLES) == {"actuel", "raison", "voisinage"}
    actuel = T.consigne_pour_l_ia(lecons, noms, DOMAINES, [], combien=6)[-1]["content"]
    voisinage = T.consigne_pour_l_ia(lecons, noms, DOMAINES, [], combien=6, style="voisinage")[-1]["content"]
    assert actuel != voisinage and "UN SEUL réglage" in voisinage and "6 combinaisons" in voisinage
    assert actuel.split("CONSIGNE.")[0] == voisinage.split("CONSIGNE.")[0], "les lecons donnees sont les memes ; seule la consigne finale change"
    raison = T.schema_des_propositions(noms, DOMAINES, combien=6, style="raison")["properties"]["propositions"]["items"]
    assert list(raison["properties"])[0] == "raison" and raison["required"][0] == "raison", "la raison s'ecrit AVANT les valeurs"
    assert "raison" not in T.schema_des_propositions(noms, DOMAINES, combien=6)["properties"]["propositions"]["items"]["properties"]
    with pytest.raises(KeyError):
        T.consigne_pour_l_ia(lecons, noms, DOMAINES, [], combien=6, style="inconnu")


def test_le_reglage_mesure_est_applique_quand_le_labo_questionne_le_modele(monkeypatch) -> None:
    import contextlib

    vus: dict = {}

    @contextlib.contextmanager
    def allumee(**_options):
        yield True

    def demander(messages, schema, **options):
        vus.update(options, consigne=messages[-1]["content"], schema=schema)
        return {"idee": "x", "propositions": []}

    monkeypatch.setattr(cerveau.ia, "ou_tourner", lambda: ("carte", ""))
    monkeypatch.setattr(cerveau.ia, "serveur_a_la_demande", allumee)
    monkeypatch.setattr(cerveau.ia, "demander", demander)
    essais = [cerveau.alleger(e) for e in premiers_essais(200)]
    lecons = cerveau.apprenant.ce_qui_marche(essais, DOMAINES)
    cerveau.proposer_avec_ollama(lecons=lecons, noms=("horizon_ms", "stop_loss_bps"), domaines=DOMAINES, historique=[], combien=5, graine=2,
                                 reglage={"style": "voisinage", "temperature": 0.3, "reflexion": True}, dire=lambda _t: None)
    assert vus["temperature"] == 0.3 and vus["reflexion"] is True and "UN SEUL réglage" in vus["consigne"]
    cerveau.proposer_avec_ollama(lecons=lecons, noms=("horizon_ms", "stop_loss_bps"), domaines=DOMAINES, historique=[], combien=5, graine=2,
                                 dire=lambda _t: None)
    assert vus["temperature"] == cerveau.REGLAGE_PAR_DEFAUT["temperature"] and "UN SEUL réglage" not in vus["consigne"]


# ------------------------------------------------------------------ 4/12/2026 (n° 329) : le labo VÉRIFIE les leçons de l'IA
# Vu le 3/12 dans le carnet : l'IA s'était noté « les horizons plus longs sont meilleurs » alors que le labo mesure
# l'inverse (2-3 min : −14,4 pb ; 30 min à 1 h : −24,1 pb), et elle relisait cette fausse leçon avant chaque lot.
MESURES = {"horizon_ms": {"groupes": [{"valeurs": [30_000, 60_000], "mediane": -30.0}, {"valeurs": [180_000], "mediane": -14.0},
                                       {"valeurs": [1_800_000, 3_600_000], "mediane": -24.0}],
                          "meilleur": 1, "pire": 0, "net": True},
           "stop_loss_bps": {"groupes": [{"valeurs": [30.0], "mediane": -15.0}, {"valeurs": [200.0], "mediane": -16.0}],
                             "meilleur": 0, "pire": 1, "net": False}}


def test_une_affirmation_contraire_a_un_effet_net_mesure_fait_rejeter_la_lecon() -> None:
    verdict = cerveau.verifier_la_lecon({"lecon": "Tenir longtemps est meilleur.",
                                         "affirmations": [{"reglage": "horizon_ms", "valeur": 3_600_000}]}, MESURES)
    assert verdict["gardee"] is False and verdict["contraires"][0]["reglage"] == "horizon_ms"


def test_une_affirmation_conforme_est_confirmee_et_un_reglage_sans_effet_net_reste_inverifiable() -> None:
    verdict = cerveau.verifier_la_lecon({"lecon": "Trois minutes, et le stop ne change rien.",
                                         "affirmations": [{"reglage": "horizon_ms", "valeur": 180_000},
                                                          {"reglage": "stop_loss_bps", "valeur": 200.0},
                                                          {"reglage": "inconnu", "valeur": 1}]}, MESURES)
    assert verdict["gardee"] is True and [a["reglage"] for a in verdict["confirmees"]] == ["horizon_ms"]
    assert {a["reglage"] for a in verdict["inverifiables"]} == {"stop_loss_bps", "inconnu"}


def test_une_lecon_sans_aucune_affirmation_verifiable_n_est_pas_gardee() -> None:
    assert cerveau.verifier_la_lecon({"lecon": "Il faut mieux choisir.", "affirmations": []}, MESURES)["gardee"] is False


def test_la_lecon_rejetee_n_est_pas_gardee_et_l_ia_lit_pourquoi_au_lot_suivant(tmp_path: Path) -> None:
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace, ia=_ia(PROPOSITIONS))
    _jouer(campagne, plan)

    def reflechir(**options) -> dict:
        assert "CE QUE LE LABO A MESURÉ" in cerveau.textes.consigne_de_bilan_pour_l_ia(
            options["verdicts"], options["meilleurs"], options.get("mesures"))[-1]["content"]
        return {"lecon": "Tenir trente secondes est le mieux.", "affirmations": [{"reglage": "horizon_ms", "valeur": 30_000}]}

    bilan = cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "h", dire=lambda _t: None, reflechir=reflechir)
    memoire = json.loads((racine / cerveau.MEMOIRE).read_text(encoding="utf-8"))
    assert memoire["ia"].get("lecons", []) == [], "une leçon contraire aux mesures n'est jamais gardée"
    assert memoire["ia"]["lecons_rejetees"][0]["lecon"] == "Tenir trente secondes est le mieux."
    assert bilan["ia_lecon_rejetee"]
    vus: dict = {}

    def proposer(**options) -> dict:
        vus.update(options)
        return {"etat": "OK", "propositions": [], "refusees": 0, "idee": "", "duree_s": 1.0}

    _preparer(racine, espace, ia=proposer)
    assert any(note.startswith("REJETÉE") and "trente secondes" in note for note in vus["notes"])


def test_le_carnet_dit_quand_la_lecon_de_l_ia_est_rejetee(tmp_path: Path) -> None:
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace, ia=_ia(PROPOSITIONS))
    _jouer(campagne, plan)

    def reflechir(**_options) -> dict:
        return {"lecon": "Tenir trente secondes est le mieux.", "affirmations": [{"reglage": "horizon_ms", "valeur": 30_000}]}

    cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "h", dire=lambda _t: None, reflechir=reflechir)
    carnet = (racine / cerveau.CARNET).read_text(encoding="utf-8")
    assert "Leçon de l'IA REJETÉE par le labo" in carnet and "Tenir trente secondes" in carnet and "contraire à la mesure" in carnet


# ------------------------------------------------------------------ 4/12/2026 (n° 328) : le substitut choisit la part « statistique »
def test_avec_assez_d_essais_notes_la_part_statistique_vient_du_substitut_sinon_des_penchants() -> None:
    plan = composer()
    notes = sum(1 for e in premiers_essais() if cerveau.alleger(e).get("note") is not None)
    assert notes >= cerveau.substitut.NOTES_MIN
    assert plan["statistique"]["methode"] == "processus_gaussien" and plan["statistique"]["notes"] == notes
    assert plan["statistique"]["cible"] == "note_a_mise_egale", "le substitut apprend à mise égale, jamais sur le brut"
    assert any(c["source"] == "statistique" and "incertitude" in c for c in plan["choix"])
    peu = composer(essais=[cerveau.alleger(e) for e in premiers_essais(cerveau.substitut.NOTES_MIN - 1)])
    assert peu["statistique"]["methode"] == "penchants_additifs"


# ------------------------------------------------------------------ gelées : réutiliser et améliorer (6/12/2026)
GEL = {"horizon_ms": 300_000, "signed_depth_imbalance_minimum": 0.2, "stop_loss_bps": 90.0, "core_notional_usd": 60.0,
       "bounds": {"train_end_ms": 1}, "coin_daily_limit": 2}


def _registre_des_gels(racine: Path, gels: list[tuple[str, dict]], *, illisible: bool = True) -> Path:
    chemin = racine / cerveau.REGISTRE_DES_GELS
    chemin.parent.mkdir(parents=True, exist_ok=True)
    lignes = [json.dumps({"family": "copy_vault", "candidate_id": ident,
                          "candidate": {"freeze": {"campaign_id": ident, "family": "copy_vault", "parameters": p}}})
              for ident, p in gels]
    if illisible:
        lignes.insert(1, "{coupée")
    lignes.append(json.dumps({"family": "autre_famille", "candidate": {"freeze": {"campaign_id": "x", "parameters": GEL}}}))
    chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    return chemin


def test_les_reglages_geles_sont_relus_du_plus_recent_au_plus_ancien(tmp_path: Path) -> None:
    """Florent (6/12/2026) : « chaque trouvaille doit être gelée, réutilisée, améliorée ». Le moteur gèle déjà
    (``copy_vault_improvements/HISTORY.jsonl``) ; le cerveau relit ces gels — une ligne coupée ou d'une autre famille
    est ignorée, jamais une raison de s'arrêter."""
    _registre_des_gels(tmp_path, [("cv-a-000000000001", GEL), ("cv-b-000000000002", {**GEL, "horizon_ms": 900_000})])
    geles = cerveau.reglages_geles(tmp_path)
    assert [g[0] for g in geles] == ["cv-b-000000000002", "cv-a-000000000001"]
    assert geles[1][1]["horizon_ms"] == 300_000
    assert cerveau.reglages_geles(tmp_path / "absent") == []


def test_les_voisins_d_un_gel_ne_changent_qu_un_reglage_d_un_cran_et_disent_leur_parent() -> None:
    voisins = cerveau.voisins_des_gels([("cv-a-000000000001", GEL)], DOMAINES)
    attendus = {("horizon_ms", 30_000), ("horizon_ms", 900_000), ("signed_depth_imbalance_minimum", 0.0),
                ("signed_depth_imbalance_minimum", 0.3), ("stop_loss_bps", 30.0), ("stop_loss_bps", 200.0),
                ("core_notional_usd", 30.0)}
    assert {(v["reglage"], v["proposition"][v["reglage"]]) for v in voisins} == attendus
    for v in voisins:
        assert v["parent"] == "cv-a-000000000001"
        assert set(v["proposition"]) == set(DOMAINES), "seuls les réglages du domaine, tous présents"
        assert sum(v["proposition"][n] != GEL[n] for n in DOMAINES) == 1, "un seul réglage change"


def test_un_lot_reprend_les_voisins_des_gels_a_des_points_exacts_avec_leur_parent() -> None:
    voisins = cerveau.voisins_des_gels([("cv-a-000000000001", GEL)], DOMAINES)
    plan = composer(voisins_geles=voisins, resultats_des_sources={"gelee": {"succes": 3, "essais": 4}})
    geles = [c for c in plan["choix"] if c["source"] == "gelee"]
    assert geles, "les gels sont réutilisés"
    for c in geles:
        assert c["parent"] == "cv-a-000000000001" and c["correspondance"] == "exacte"
        assert all(tirage(c["indice"])[n] == c["proposition"][n] for n in c["proposition"]), "le point porte EXACTEMENT le voisin"
    assert plan["gelee"]["retenues"] == len(geles) and len(plan["choix"]) == 20


def test_la_part_des_gels_est_meritee_et_ils_sont_ecartes_du_juge_de_l_hypothese(tmp_path: Path) -> None:
    """Mesuré le 4/12 sur le banc : les voisines des meilleures ont fait PIRE que le hasard (elles suivent le bruit).
    La part des gels se mérite donc comme celle des autres sources (plancher 15 %), et ces essais, choisis d'après des
    résultats, n'entrent jamais dans le jugement de l'hypothèse écrite d'avance."""
    racine, espace, _campagne = _monde(tmp_path, premiers_essais())
    _registre_des_gels(racine, [("cv-a-000000000001", GEL)], illisible=False)
    plan = _preparer(racine, espace)
    geles = {c["indice"] for c in plan["choix"] if c["source"] == "gelee"}
    assert geles and geles <= cerveau.juge.indices_choisis(espace)
    registre = [json.loads(x) for x in (espace / cerveau.REGISTRE).read_text(encoding="utf-8").splitlines()]
    assert {c["parent"] for c in registre[-1]["choix"] if c["source"] == "gelee"} == {"cv-a-000000000001"}
    assert "gelee" in cerveau.SOURCES


def test_un_gel_issu_d_un_voisin_est_note_comme_amelioration_de_son_parent(tmp_path: Path) -> None:
    """La boucle se lit : quand le moteur gèle un essai qui était le VOISIN d'un gel (nouveau plus-haut), le cerveau écrit
    « gel X : amélioration de Y, réglage Z changé » dans le bilan du lot et dans sa mémoire. Le lien se fait par les
    réglages EXACTS (jamais par un numéro deviné) ; l'ancien gel reste au registre."""
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    registre_gels = _registre_des_gels(racine, [("cv-a-000000000001", GEL)], illisible=False)
    plan = _preparer(racine, espace)
    voisin = next(c for c in plan["choix"] if c["source"] == "gelee")
    _jouer(campagne, plan)
    with registre_gels.open("a", encoding="utf-8") as flux:              # le moteur gèle le voisin : nouveau plus-haut
        flux.write(json.dumps({"family": "copy_vault", "candidate": {"freeze": {
            "campaign_id": "cv-a-000000999999", "family": "copy_vault",
            "parameters": {**GEL, **voisin["proposition"]}}}}) + "\n")
    bilan = cerveau.conclure(racine, espace, domaines=DOMAINES, heure=lambda: "06/12/2026 à 21:30", dire=lambda _t: None)
    change = next(n for n in DOMAINES if voisin["proposition"][n] != GEL[n])
    attendu = {"gel": "cv-a-000000999999", "parent": "cv-a-000000000001", "reglage": change,
               "de": GEL[change], "a": voisin["proposition"][change], "lot": 1}
    assert bilan["filiation"] == [attendu]
    memoire = json.loads((racine / cerveau.MEMOIRE).read_text(encoding="utf-8"))
    assert memoire["filiation"] == [attendu]
    assert [g[0] for g in cerveau.reglages_geles(racine)] == ["cv-a-000000999999", "cv-a-000000000001"], \
        "l'ancien gel reste : jamais remplacé"
    carnet = (racine / cerveau.CARNET).read_text(encoding="utf-8")
    assert (f"Nouveau gel (exploratoire, pas une preuve)** : cv-a-000000999999, voisin du gel cv-a-000000000001 "
            f"({change} : {GEL[change]} → {voisin['proposition'][change]})") in carnet, "lisible dans le carnet du labo"
    assert "voisins des gels" in carnet


def test_tout_essai_positif_meme_de_quelques_centimes_est_gele_et_devient_un_parent(tmp_path: Path) -> None:
    """Florent (6/12/2026) : « Même si on arrive à gagner des centimes à droite et à gauche je prends » — pour le LABO.
    Mesuré : le moteur ne gèle que les nouveaux plus-hauts ; l'essai n° 305276 (+0,101 $/jour, 33 trades) n'a pas été
    gelé parce qu'un autre faisait +0,119. Le cerveau gèle désormais TOUT essai positif après frais (assez de trades pour
    être noté), une seule fois, sans toucher au registre du moteur ; ces gels deviennent des parents comme les autres."""
    racine = tmp_path
    _registre_des_gels(racine, [("cv-a-000000000001", GEL)], illisible=False)
    essais = [cerveau.alleger(e) for e in premiers_essais(30)]
    positif = {**essais[3], "daily_mean_usd_per_active_day": 0.101, "closed_trade_count": 33}
    deja_gele = {**essais[4], "parameters": {**GEL}, "daily_mean_usd_per_active_day": 0.119, "closed_trade_count": 42}
    trop_peu = {**essais[5], "daily_mean_usd_per_active_day": 0.5, "closed_trade_count": 5}
    essais = [*essais[:3], positif, deja_gele, trop_peu, *essais[6:]]
    nouveaux = cerveau.geler_les_positifs(racine, "85f89262c6f1abcd", essais)
    assert [g["id"] for g in nouveaux] == [f"labo-85f89262c6f1-{positif['sequence_index']:012d}"]
    assert nouveaux[0]["usd_par_jour"] == 0.101 and "pas une preuve" in nouveaux[0]["statut"]
    assert cerveau.geler_les_positifs(racine, "85f89262c6f1abcd", essais) == [], "une seule fois"
    parents = dict(cerveau.reglages_geles(racine))
    assert nouveaux[0]["id"] in parents and "cv-a-000000000001" in parents, "les deux registres donnent des parents"
    registre_moteur = (racine / cerveau.REGISTRE_DES_GELS).read_text(encoding="utf-8")
    assert "labo-85f89262c6f1" not in registre_moteur, "le registre du moteur n'est jamais touché"


def test_les_doublons_stricts_d_un_essai_sont_dedoublonnes_sans_ecrasement() -> None:
    choix = [{"indice": 10, "source": "statistique"}]
    essai = {"sequence_index": 10, "daily_mean_usd_per_active_day": 0.02, "parameters": {"horizon_ms": 900_000}}

    assert cerveau._essais_plannifies(choix, [essai, dict(essai)]) == [(choix[0], essai)]


def test_deux_resultats_contradictoires_pour_le_meme_essai_sont_refuses() -> None:
    choix = [{"indice": 10, "source": "statistique"}]
    premier = {"sequence_index": 10, "daily_mean_usd_per_active_day": 2.0, "parameters": {"horizon_ms": 900_000}}
    second = {**premier, "daily_mean_usd_per_active_day": -3.0}

    assert cerveau._essais_plannifies(choix, [premier, second]) is None


@pytest.mark.parametrize("campagne_courante, stagnation", [(True, 3), (False, 3), (True, 2)])
def test_pivot_ia_utilise_le_dernier_lot_du_meme_corpus(tmp_path, campagne_courante, stagnation):
    racine, espace, _ = _monde(tmp_path, premiers_essais())
    memoire = racine / cerveau.MEMOIRE
    memoire.parent.mkdir(parents=True)
    stats = {"lot": 4, "lots_sans_progres": stagnation, "meilleur_pb_du_lot": -7.5, "meilleur_pb": 17.7,
             "par_source": {"ia": {"essais": 1, "dans_le_meilleur_quart": 0},
                            "statistique": {"essais": 36, "dans_le_meilleur_quart": 15}}}
    memoire.write_text(json.dumps({"campagnes": {(DIGEST[:16] if campagne_courante else "autre"): {"lots": [stats]}}}),
                       encoding="utf-8")
    recus = {}
    def proposer(**options):
        recus.update(options)
        return _ia(None)()
    plan = _preparer(racine, espace, ia=proposer)
    notes = [n for n in recus["notes"] if n.startswith("Diagnostic TRAIN")]
    if campagne_courante and stagnation == 3:
        assert len(notes) == 1
        assert "0/1" in notes[0] and "15/36" in notes[0]
        assert "hypothese distincte" in notes[0]
        assert plan["ia"]["pivot_train"] == notes[0]
    elif campagne_courante:
        assert len(notes) == 1
        assert "invalider" in notes[0] and "hypothese distincte" not in notes[0]
        assert plan["ia"]["retour_train"] == notes[0]
        assert "pivot_train" not in plan["ia"]
    else:
        assert not notes
        assert "retour_train" not in plan["ia"]
        assert "pivot_train" not in plan["ia"]


def test_le_labo_ne_tire_pas_de_lecon_d_une_proposition_jouee_autrement(tmp_path):
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace, ia=_ia(PROPOSITIONS))
    compte = 0
    with (campagne / "TRIALS.jsonl").open("a", encoding="utf-8") as flux:
        for choix in plan["choix"]:
            ligne = essai(choix["indice"])
            if choix["source"] == "ia":
                propose = choix["proposition"]["horizon_ms"]
                ligne["parameters"]["horizon_ms"] = next(v for v in DOMAINES["horizon_ms"] if v != propose)
                compte += 1
            flux.write(json.dumps(ligne) + "\n")
    assert compte > 0
    lecons = []
    bilan = cerveau.conclure(racine, espace, domaines=DOMAINES, dire=lambda _: None,
                             reflechir=lambda **kw: lecons.append(kw))
    assert bilan["essais_du_lot"] == len(plan["choix"])
    assert bilan["par_source"]["ia_non_exacte"]["essais"] == compte
    assert bilan["par_source"].get("ia", {}).get("essais", 0) == 0
    assert not lecons
    memoire = json.loads((racine / cerveau.MEMOIRE).read_text(encoding="utf-8"))
    assert not memoire["ia"]["propositions"]


@pytest.mark.parametrize("quatre_accordes", [True, False])
def test_un_plan_factoriel_ne_prend_que_quatre_bras_identiques_hors_facteurs(monkeypatch, quatre_accordes):
    props = [{"horizon_ms": a, "stop_loss_bps": b} for a, b in
             ((30000, 30.0), (300000, 30.0), (30000, 90.0), (300000, 90.0))]
    points = [dict(p, core_notional_usd=30.0, signed_depth_imbalance_minimum=0.0) for p in props]
    if not quatre_accordes:
        points[-1]["core_notional_usd"] = 60.0
    monkeypatch.setattr(cerveau, "quota_de_l_hypothese", lambda *a: 0)
    monkeypatch.setattr(cerveau, "TAILLE_DU_BASSIN", 4)
    monkeypatch.setattr(cerveau, "PORTEE_DE_LA_RECHERCHE_EXACTE", 4)
    monkeypatch.setattr(cerveau.apprenant, "repartir",
                        lambda *a, **k: {"statistique": 0, "hasard": 0, "ia": 4})
    plan = composer(essais=[], taille=4, tirage=lambda i: points[i-1] if 1 <= i <= 4 else None,
                    propositions_ia=props)
    assert plan["ia"]["comparaison"]["etat"] == ("PLANIFIEE" if quatre_accordes else "NON_PLANIFIEE")
    assert len([c for c in plan["choix"] if c["source"] == "ia"]) == (4 if quatre_accordes else 0)
    if quatre_accordes:
        assert plan["ia"]["comparaison"]["indices"] == [1, 2, 3, 4]


@pytest.mark.parametrize("defaut", [None, "absent", "mise", "non_note"])
def test_bilan_factoriel_refuse_les_bras_non_comparables(defaut):
    reglages = [{"horizon_ms": i, "core_notional_usd": 30} for i in range(1, 5)]
    plan = {"etat": "PLANIFIEE", "indices": [1, 2, 3, 4], "reglages": reglages}
    joues = [({"indice": i, "source": "ia"}, {"parameters": dict(r), "note": -float(i)})
             for i, r in enumerate(reglages, 1)]
    if defaut == "absent":
        joues.pop()
    elif defaut == "mise":
        joues[-1][1]["parameters"]["core_notional_usd"] = 60
    elif defaut == "non_note":
        joues[-1][1]["note"] = None
    bilan = cerveau._bilan_comparaison(plan, joues)
    assert bilan["etat"] == ("MESUREE_TRAIN" if defaut is None else "NON_MESURABLE")
    assert bilan["notes_pb"] == ([-1, -2, -3, -4] if defaut is None else [])


def test_refuse_de_conclure_un_plan_signe_modifie(tmp_path):
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace, ia=_ia(PROPOSITIONS))
    _jouer(campagne, plan)
    plan["ia"]["idee"] = "preuve modifiee apres le choix"
    (espace / cerveau.LOT).write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(cerveau.LotNonMesurable, match="different du registre"):
        cerveau.conclure(racine, espace, domaines=DOMAINES, dire=lambda _: None)
    assert not (racine / cerveau.MEMOIRE).exists()



def test_reprise_ne_saute_pas_un_trou_deja_depasse(tmp_path):
    racine, espace, campagne = _monde(tmp_path, premiers_essais())
    plan = _preparer(racine, espace)
    with (campagne / "TRIALS.jsonl").open("a", encoding="utf-8") as flux:
        for choix in [plan["choix"][0], plan["choix"][2]]:
            flux.write(json.dumps(essai(choix["indice"])) + "\n")
    with pytest.raises(cerveau.LotNonMesurable, match=str(plan["choix"][1]["indice"])):
        _preparer(racine, espace)


def test_pivot_exige_un_groupe_et_ne_retente_pas_des_points_ordinaires(tmp_path):
    racine, espace, _ = _monde(tmp_path, premiers_essais())
    with pytest.raises(cerveau.LotNonMesurable, match="comparaison"):
        _preparer(racine, espace, ia=_ia(None), pivot_train=True)
    assert not (espace / cerveau.LOT).exists()
    assert not (espace / cerveau.REGISTRE).exists()


def test_pivot_positif_ne_planifie_que_les_quatre_bras(tmp_path, monkeypatch):
    racine, espace, _ = _monde(tmp_path, [])
    props = [{"horizon_ms": h, "stop_loss_bps": sl} for h, sl in
             ((30000, 30.0), (300000, 30.0), (30000, 90.0), (300000, 90.0))]
    points = [dict(p, core_notional_usd=30.0, signed_depth_imbalance_minimum=0.0) for p in props]
    monkeypatch.setattr(cerveau, "noms_pour_l_ia", lambda *a, **k: ["horizon_ms", "stop_loss_bps"])
    monkeypatch.setattr(cerveau, "TAILLE_DU_BASSIN", 4)
    plan = cerveau.preparer(racine, espace, taille=20, domaines=DOMAINES,
                            tirage=lambda i: points[i-1] if 1 <= i <= 4 else None,
                            proposer=_ia(props), dire=lambda _: None, pivot_train=True)
    assert plan["taille"] == 4 and len(plan["choix"]) == 4
    assert {c["source"] for c in plan["choix"]} == {"ia"}
    assert plan["ia"]["comparaison"]["indices"] == [1, 2, 3, 4]
