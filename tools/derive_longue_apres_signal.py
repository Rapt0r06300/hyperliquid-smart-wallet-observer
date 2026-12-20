"""Que devient le prix 1 a 8 heures apres un gros ordre ou un accord entre leaders ? (2/12/2026). PAPER, lecture seule.

POURQUOI. ``tools/cases_fines_apres_signal.py`` a montre ou l'information existe : apres un ordre de 10 000 USD ou plus,
le prix va dans le sens du leader de +2,3 / +4,3 / +9,8 / +14,6 points de base a 5 / 15 / 30 / 60 minutes ; apres trois
leaders d'accord, +5,7 et +8,2 pb a 15 et 30 minutes. Ce mouvement grandit avec la duree et atteint juste le cout d'un
aller-retour. La question suivante s'impose : au bout de quelques heures, le depasse-t-il ? C'est aussi la seule
formulation de Copy-Vault que les lois mesurees n'ont pas tuee (suivre l'inventaire lent des leaders).

COMMENT. Le corpus prepare ne garde les carnets qu'une heure apres chaque signal : au-dela il n'y a rien a lire
(mesure du 2/12 : 41 grappes a 2 h, aucune a 4 h). Mais le coffre contient deja les bougies de 5 minutes de toute la
periode (famille ``candle``, ``candles_5m``, 322 coins) : aucune requete, quelques dizaines de Mo. On entre a
l'OUVERTURE de la premiere bougie qui commence apres le delai de copie, on sort a l'ouverture de la bougie situee
exactement la duree plus tard ; un trou n'est jamais comble par la bougie voisine.

CE QUE CA VAUT. Une ouverture de bougie est un prix de transaction, pas un prix executable pour notre taille, et
l'ecart acheteur-vendeur est SUPPOSE (2 pb aller-retour : realiste sur les gros coins ou se trouvent ces ordres,
optimiste ailleurs). C'est donc une borne haute. Les bougies viennent d'un rattrapage par l'API : bonnes pour mesurer
un mouvement de plusieurs heures, pas pour prouver une execution. Une case retenue n'est qu'une piste a tester en
avant, avec de vrais carnets.
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import sys
import time
from array import array
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from hl_observer.datasets.flux_compresse import ouvrir_lecture

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import cases_fines_apres_signal as fines  # noqa: E402
import derive_apres_signal as base  # noqa: E402
import jours_avant_de_charger as avant  # noqa: E402

SCHEMA = "hypersmart.derive_longue_apres_signal.v1"
PRE = "DERIVE_LONGUE_PREENREGISTREMENT.json"
RESULTAT = "DERIVE_LONGUE_RESULTAT.json"

#: Tout ce qui pourrait se choisir apres coup. Verrouille par ``tests/test_derive_longue_apres_signal.py``.
PROTOCOLE: dict[str, Any] = {
    "horizons_s": [3600, 7200, 14400, 28800],
    "dimensions": ["consensus", "taille"],
    "delai_de_copie_ms": 60_000, "retard_max_entree_ms": 600_000, "pas_des_bougies_ms": 300_000,
    "prix": "ouverture des bougies de 5 minutes du coffre (famille candle, candles_5m, hors donnees externes)",
    "frais_aller_retour_pb": 9.0, "ecart_suppose_aller_retour_pb": 2.0,
    "fenetre_du_consensus_ms": fines.PROTOCOLE["fenetre_du_consensus_ms"],
    "seuils": fines.PROTOCOLE["seuils"],
    "decouverte_jours_utc": base.PROTOCOLE["decouverte_jours_utc"],
    "confirmation_jours_utc": base.PROTOCOLE["confirmation_jours_utc"],
    "regle": base.PROTOCOLE["regle"],
    "lecture_de_la_regle": "6 classes (consensus, taille) x 4 durees x 2 sens = 48 tests, plus l'ensemble. Retenue si, sur "
                           "les jours de decouverte, la classe compte au moins 100 grappes (coin, fenetre de la duree) et "
                           "que la borne basse a 99 % du net moyen est positive, puis si le net moyen est positif sur les "
                           "jours de confirmation. Une case retenue reste une piste, a geler pour un test en avant.",
}


#: LE TEST EN AVANT DE LA PISTE « GROS ORDRES, 8 HEURES », gele le 2/12/2026. Une seule case, des jours posterieurs au
#: gel, les leaders du corpus regarde (un leader ajoute ensuite ne compte pas : la liste a pu etre choisie sur des
#: gains recents). Le minimum de 28 jours et de 1 000 grappes vient d'un calcul de puissance : une grappe de 8 heures
#: a un ecart-type d'environ 260 pb ; pour qu'un net de +20 pb ait une borne basse a 99 % positive il faut ~1 100
#: grappes, soit un mois a 37 grappes par jour. Verrouille par ``tests/test_derive_longue_apres_signal.py``.
PRE_EN_AVANT = "GROS_ORDRES_8H_EN_AVANT_PREENREGISTREMENT.json"
RESULTAT_EN_AVANT = "GROS_ORDRES_8H_EN_AVANT_RESULTAT.json"
PROTOCOLE_EN_AVANT: dict[str, Any] = {
    "duree_s": 28800, "taille_min_usd": 10_000.0, "sens": "suivi",
    "jours_de_test": {"a_partir_du": "2026-12-03", "au_plus": 45},
    "jours_de_test_min": 28, "grappes_min": 1000,
    "cout_aller_retour_pb": 11.0, "niveau": 0.99, "tirages": 2000, "graine": 20261202,
    "delai_de_copie_ms": PROTOCOLE["delai_de_copie_ms"], "retard_max_entree_ms": PROTOCOLE["retard_max_entree_ms"],
    "prix": PROTOCOLE["prix"],
    "lecture_de_la_regle": "Suivre chaque ordre de leader d'au moins 10 000 USD au signal, entrer a l'ouverture de la premiere "
                           "bougie apres 60 s, sortir 8 heures plus tard. Net = mouvement dans le sens du leader moins 11 pb. "
                           "Candidat si, sur au moins 28 jours posterieurs au gel et 1 000 grappes (coin, fenetre de 8 h), la "
                           "borne basse a 99 % du net moyen est positive. Le mouvement relatif au BTC est dit, il ne decide pas.",
}


#: LE CONTROLE HORS ECHANTILLON, ecrit le 2/12/2026 : la MEME regle sur les jours du 13 au 18/11, que cette piste
#: n'a jamais regardes (ils ont servi a d'autres choses, a des durees d'une heure au plus). Rien n'y est choisi.
#: Peu de grappes attendues : le jugement dit d'abord le signe ; il ne remplace pas le test en avant.
PRE_HORS = "GROS_ORDRES_8H_HORS_ECHANTILLON_13_18_11_PREENREGISTREMENT.json"
RESULTAT_HORS = "GROS_ORDRES_8H_HORS_ECHANTILLON_13_18_11_RESULTAT.json"
PROTOCOLE_HORS_ECHANTILLON: dict[str, Any] = {
    **{cle: PROTOCOLE_EN_AVANT[cle] for cle in ("duree_s", "taille_min_usd", "sens", "cout_aller_retour_pb", "niveau",
                                                "tirages", "graine", "delai_de_copie_ms", "retard_max_entree_ms", "prix")},
    "corpus": "runtime/labo_phase1", "grappes_min": 30,
    "taille_au_signal": "reconstruite quand le corpus ne la porte pas : cumul du premier evenement membre observe a "
                        "l'instant du signal (identique au champ du corpus neuf sur 17 333 metaordres sur 17 333)",
    "lecture_de_la_regle": "Net = mouvement dans le sens du leader moins 11 pb, par grappe (coin, fenetre de 8 h). MEME_SIGNE "
                           "si le net moyen est positif, ET_SIGNIFICATIF si la borne basse a 99 % l'est aussi ; CONTREDIT si "
                           "le net moyen est negatif ou nul ; TROP_PEU_DE_GRAPPES sous 30. Ce controle ne remplace pas le "
                           "test en avant : les leaders ont pu etre choisis sur leurs gains de novembre.",
}


def juger_hors_echantillon(net: Mapping[str, Any]) -> str:
    if net["n"] < PROTOCOLE_HORS_ECHANTILLON["grappes_min"] or net["moyenne"] is None:
        return "TROP_PEU_DE_GRAPPES"
    if net["moyenne"] <= 0.0:
        return "CONTREDIT"
    return "MEME_SIGNE_ET_SIGNIFICATIF" if net["bas"] is not None and net["bas"] > 0.0 else "MEME_SIGNE"


def retenue_en_avant(ligne: Mapping[str, Any], leaders_geles: set[str]) -> bool:
    """La ligne entre-t-elle dans le test en avant : jour posterieur au gel, ordre assez gros, leader deja suivi ?"""
    taille = ligne.get("notionnel_usd")
    return (ligne["jour"] >= PROTOCOLE_EN_AVANT["jours_de_test"]["a_partir_du"]
            and isinstance(taille, (int, float)) and not isinstance(taille, bool) and not math.isnan(taille)
            and taille >= PROTOCOLE_EN_AVANT["taille_min_usd"] and ligne.get("vault") in leaders_geles)


def jours_de_test_en_avant(lignes: Sequence[Mapping[str, Any]]) -> list[str]:
    regle = PROTOCOLE_EN_AVANT["jours_de_test"]
    return sorted({ligne["jour"] for ligne in lignes if ligne["jour"] >= regle["a_partir_du"]})[:int(regle["au_plus"])]


#: Ou tombe l'entree d'une ligne a 8 h, relativement a son signal : [delai ; delai + retard maximal] (voir
#: ``mesurer_sur_bougies``). Sert au plafond des jours lu dans les manifestes (tache F, 15/12/2026).
ENTREE_APRES_SIGNAL_MS = (PROTOCOLE_EN_AVANT["delai_de_copie_ms"], PROTOCOLE_EN_AVANT["delai_de_copie_ms"] + PROTOCOLE_EN_AVANT["retard_max_entree_ms"])


def trop_tot(lignes: Sequence[Mapping[str, Any]]) -> bool:
    """Vrai tant que le corpus ne porte pas assez de jours posterieurs au gel : on ne mesure pas, on n'ecrit rien."""
    return len(jours_de_test_en_avant(lignes)) < PROTOCOLE_EN_AVANT["jours_de_test_min"]


def juger_en_avant(net: Mapping[str, Any]) -> str:
    if net["n"] < PROTOCOLE_EN_AVANT["grappes_min"]:
        return "TROP_PEU_DE_GRAPPES"
    return "CANDIDAT_A_REJOUER_SUR_DE_VRAIS_CARNETS" if net["bas"] is not None and net["bas"] > 0.0 else "RIEN"


def _lignes_a_8_heures(racine: Path, corpus: Path, dire) -> list[dict[str, Any]]:
    """Une ligne par signal mesurable a 8 heures : mouvement dans le sens du leader, net, et mouvement relatif au BTC."""
    with avant.ligne_de_vie("lecture des signaux du corpus"):
        signaux = sorted(base._lire_les_signaux(corpus).values(), key=lambda s: (s[1], s[0]))
    duree_ms = PROTOCOLE_EN_AVANT["duree_s"] * 1000
    with avant.ligne_de_vie("lecture des bougies de 5 minutes"):
        bougies = _lire_les_bougies(racine, {s[0] for s in signaux} | {"BTC"}, min(s[1] for s in signaux) - duree_ms - 1_200_000,
                                    max(s[1] for s in signaux) + duree_ms + 1_200_000, dire)
    cout, vide, btc = PROTOCOLE_EN_AVANT["cout_aller_retour_pb"], Bougies(), bougies.get("BTC", Bougies())
    with avant.ligne_de_vie("mesure a 8 heures", total=len(signaux)) as vie:
        return _mesurer_a_8_heures(signaux, bougies, duree_ms, cout, vide, btc, vie)


def _mesurer_a_8_heures(signaux, bougies, duree_ms, cout, vide, btc, vie) -> list[dict[str, Any]]:
    """La boucle de mesure d'avant, a l'identique ; seule ``vie.avancer`` s'y ajoute (tache F, 15/12/2026)."""
    lignes: list[dict[str, Any]] = []
    for rang, (coin, signal_ms, sens, taille, leader, *_reste) in enumerate(signaux):
        vie.avancer(rang)
        mesure = mesurer_sur_bougies(bougies.get(coin, vide), signal_ms, sens, horizons_ms=[duree_ms])
        if "refus" in mesure or mesure["horizons"][duree_ms] is None:
            continue
        mouvement = mesure["horizons"][duree_ms]
        marche = mesurer_sur_bougies(btc, mesure["entree_ms"] - PROTOCOLE_EN_AVANT["delai_de_copie_ms"], sens,
                                     horizons_ms=[duree_ms])
        relatif = (mouvement - marche["horizons"][duree_ms]
                   if "refus" not in marche and marche["entree_ms"] == mesure["entree_ms"]
                   and marche["horizons"][duree_ms] is not None else None)
        passe, passe_btc = (mouvement_passe(serie, mesure["entree_ms"], duree_ms) for serie in (bougies.get(coin, vide), btc))
        lignes.append({"coin": coin, "vault": leader, "entree_ms": mesure["entree_ms"], "jour": base._jour(mesure["entree_ms"]),
                       "signal_ms": signal_ms, "sens": sens,
                       "passe_relatif_pb": None if passe is None or passe_btc is None else passe - passe_btc,
                       "notionnel_usd": taille, "mouvement_pb": mouvement, "relatif_au_btc_pb": relatif,
                       "net_suivi_pb": mouvement - cout, "net_inverse_pb": -mouvement - cout})
    return lignes


def _hors_echantillon(a: argparse.Namespace, espace: Path) -> int:
    """La regle gelee sur le corpus du 13 au 18/11 : pre-enregistrement, puis UNE mesure."""
    dire = lambda message: print(f"  {message}", flush=True)  # noqa: E731
    corpus = (a.root / PROTOCOLE_HORS_ECHANTILLON["corpus"]).resolve()
    if a.pre_enregistrer:
        contenu = {"schema": SCHEMA, "variante": "hors_echantillon", "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "protocole": PROTOCOLE_HORS_ECHANTILLON, "paper_read_only": True, "real_execution": False}
        contenu["empreinte_sha256"] = base._empreinte(contenu)
        with (espace / PRE_HORS).open("x", encoding="utf-8", newline="\n") as flux:
            flux.write(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        print(f"  pre-enregistrement ecrit a {contenu['ecrit_a']} : {espace / PRE_HORS}")
        return 0
    pre = json.loads((espace / PRE_HORS).read_text(encoding="utf-8"))
    if pre["protocole"] != PROTOCOLE_HORS_ECHANTILLON:
        print("[REFUS] le protocole du code n'est plus celui du pre-enregistrement.")
        return 2
    sortie = espace / RESULTAT_HORS
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    duree_ms = PROTOCOLE_HORS_ECHANTILLON["duree_s"] * 1000
    lignes = _lignes_a_8_heures(a.root.resolve(), corpus, dire)
    minimum = PROTOCOLE_HORS_ECHANTILLON["taille_min_usd"]
    retenues = [ligne for ligne in lignes if not math.isnan(ligne["notionnel_usd"]) and ligne["notionnel_usd"] >= minimum]
    reglages = {k: PROTOCOLE_HORS_ECHANTILLON[k] for k in ("niveau", "tirages", "graine")}
    net = base.intervalle(base.grappes(retenues, horizon_ms=duree_ms)[0], **reglages)
    relatives = [dict(ligne, net_suivi_pb=ligne["relatif_au_btc_pb"], net_inverse_pb=0.0)
                 for ligne in retenues if ligne["relatif_au_btc_pb"] is not None and ligne["coin"] != "BTC"]
    par_jour: dict[str, list[float]] = {}
    for ligne in retenues:
        par_jour.setdefault(ligne["jour"], []).append(ligne["net_suivi_pb"])
    resultat = {
        "schema": SCHEMA, "variante": "hors_echantillon", "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "pre_enregistrement_sha256": pre["empreinte_sha256"], "signaux_mesures_a_8_h": len(lignes),
        "taille_connue": sum(1 for ligne in lignes if not math.isnan(ligne["notionnel_usd"])),
        "signaux_retenus": len(retenues),
        "coins": sorted({ligne["coin"] for ligne in retenues}), "leaders": len({ligne["vault"] for ligne in retenues}),
        "net_suivi_pb": net, "verdict": juger_hors_echantillon(net),
        "secondaire_mouvement_relatif_au_btc_pb": base.intervalle(base.grappes(relatives, horizon_ms=duree_ms)[0], **reglages),
        "net_moyen_par_jour_pb": {jour: {"signaux": len(v), "net_moyen": sum(v) / len(v)} for jour, v in sorted(par_jour.items())},
        "paper_read_only": True, "real_execution": False,
    }
    with sortie.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(resultat, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    r = resultat["secondaire_mouvement_relatif_au_btc_pb"]
    f = lambda x: "-" if x["moyenne"] is None else f"{x['moyenne']:+.1f} [{x['bas']:+.1f} ; {x['haut']:+.1f}] pb ({x['n']} grappes)"  # noqa: E731
    print(f"  {len(lignes):,} signaux mesures a 8 h, taille connue pour {resultat['taille_connue']:,} ; {len(retenues):,} ordres d'au moins "
          f"{minimum:,.0f} USD, {resultat['leaders']} leaders, {len(resultat['coins'])} coins")
    print(f"  net en suivant : {f(net)} | relatif au BTC (avant couts) : {f(r)}")
    print(f"  par jour : { {j[5:]: (x['signaux'], round(x['net_moyen'], 1)) for j, x in resultat['net_moyen_par_jour_pb'].items()} }")
    print(f"  verdict : {resultat['verdict']}")
    print(f"  ecrit : {sortie}")
    return 0


def _en_avant(a: argparse.Namespace, espace: Path, corpus: Path) -> int:
    """Le test en avant : pre-enregistrement (avec la liste des leaders geles), puis UNE mesure quand il y a assez de jours."""
    dire = lambda message: print(f"  {message}", flush=True)  # noqa: E731
    if a.pre_enregistrer:
        signaux = base._lire_les_signaux(corpus)
        leaders = sorted({s[4] for s in signaux.values()})
        contenu = {"schema": SCHEMA, "variante": "en_avant", "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "protocole": PROTOCOLE_EN_AVANT, "leaders_geles": leaders, "corpus_des_leaders": str(corpus),
                   "paper_read_only": True, "real_execution": False}
        contenu["empreinte_sha256"] = base._empreinte(contenu)
        with (espace / PRE_EN_AVANT).open("x", encoding="utf-8", newline="\n") as flux:
            flux.write(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        print(f"  pre-enregistrement ecrit a {contenu['ecrit_a']} ({len(leaders)} leaders geles) : {espace / PRE_EN_AVANT}")
        return 0
    pre = json.loads((espace / PRE_EN_AVANT).read_text(encoding="utf-8"))
    if pre["protocole"] != PROTOCOLE_EN_AVANT:
        print("[REFUS] le protocole du code n'est plus celui du pre-enregistrement.")
        return 2
    sortie = espace / RESULTAT_EN_AVANT
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    duree_ms = PROTOCOLE_EN_AVANT["duree_s"] * 1000
    # 15/12/2026 (tache F) : AVANT de charger signaux et bougies, un plafond lu dans les manifestes. S'il est sous le
    # minimum, la reponse d'avant aurait ete TROP TOT : on la donne sans rien charger. Sinon : calcul d'avant.
    certain = avant.trop_tot_certain(corpus, minimum=PROTOCOLE_EN_AVANT["jours_de_test_min"],
                                     a_partir_du=PROTOCOLE_EN_AVANT["jours_de_test"]["a_partir_du"],
                                     au_plus=PROTOCOLE_EN_AVANT["jours_de_test"]["au_plus"],
                                     entree_apres_signal_ms=ENTREE_APRES_SIGNAL_MS, dire=dire)
    if certain is not None:
        print(f"[TROP TOT] au plus {certain['plafond']} jour(s) posterieur(s) au gel dans ce corpus pour "
              f"{PROTOCOLE_EN_AVANT['jours_de_test_min']} demandes (plafond lu dans les manifestes, rien n'est charge) : "
              "rien n'est mesure, rien n'est ecrit.")
        return 3
    lignes = _lignes_a_8_heures(a.root.resolve(), corpus, dire)
    if trop_tot(lignes):
        vus = jours_de_test_en_avant(lignes)
        print(f"[TROP TOT] {len(vus)} jour(s) posterieur(s) au gel dans ce corpus pour "
              f"{PROTOCOLE_EN_AVANT['jours_de_test_min']} demandes : rien n'est mesure, rien n'est ecrit.")
        return 3
    jours = set(jours_de_test_en_avant(lignes))
    geles = set(pre["leaders_geles"])
    retenues = [ligne for ligne in lignes if ligne["jour"] in jours and retenue_en_avant(ligne, geles)]
    reglages = {k: PROTOCOLE_EN_AVANT[k] for k in ("niveau", "tirages", "graine")}
    net = base.intervalle(base.grappes(retenues, horizon_ms=duree_ms)[0], **reglages)
    relatives = [dict(ligne, net_suivi_pb=ligne["relatif_au_btc_pb"], net_inverse_pb=0.0)
                 for ligne in retenues if ligne["relatif_au_btc_pb"] is not None and ligne["coin"] != "BTC"]
    resultat = {
        "schema": SCHEMA, "variante": "en_avant", "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "pre_enregistrement_sha256": pre["empreinte_sha256"], "jours_de_test": sorted(jours), "signaux_retenus": len(retenues),
        "net_suivi_pb": net, "verdict": juger_en_avant(net),
        "secondaire_mouvement_relatif_au_btc_pb": base.intervalle(base.grappes(relatives, horizon_ms=duree_ms)[0], **reglages),
        "paper_read_only": True, "real_execution": False,
    }
    with sortie.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(resultat, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    print(f"  {len(jours)} jours, {len(retenues):,} signaux retenus, {net['n']} grappes | net {net['moyenne']} [{net['bas']} ; {net['haut']}] pb | "
          f"{resultat['verdict']}")
    print(f"  ecrit : {sortie}")
    return 0


class Bougies:
    """Les ouvertures de 5 minutes d'UN coin. Une bougie deposee plusieurs fois (rattrapages qui se recouvrent) ne
    compte qu'une fois : la version recue le plus tard fait foi."""

    def __init__(self) -> None:
        self._par_instant: dict[int, tuple[int, float]] = {}
        self.instants, self.ouvertures = array("q"), array("d")

    def ajouter(self, instant_ms: int, ouverture: Any, *, recu_ms: int) -> None:
        if isinstance(ouverture, bool) or not isinstance(ouverture, (int, float)) or not math.isfinite(ouverture) or ouverture <= 0:
            return
        connue = self._par_instant.get(int(instant_ms))
        if connue is None or int(recu_ms) >= connue[0]:
            self._par_instant[int(instant_ms)] = (int(recu_ms), float(ouverture))

    def trier(self) -> None:
        ordre = sorted(self._par_instant)
        self.instants = array("q", ordre)
        self.ouvertures = array("d", (self._par_instant[t][1] for t in ordre))


def mesurer_sur_bougies(bougies: Bougies, signal_ms: int, sens: int, *, horizons_ms: Sequence[int],
                        delai_ms: int = PROTOCOLE["delai_de_copie_ms"],
                        retard_max_ms: int = PROTOCOLE["retard_max_entree_ms"]) -> dict[str, Any]:
    """Entree a l'ouverture de la premiere bougie qui COMMENCE apres le delai de copie ; sortie a l'ouverture de la
    bougie situee exactement la duree plus tard (None si elle manque). Mouvements en pb dans le sens du leader."""
    cible = signal_ms + delai_ms
    i = bisect.bisect_left(bougies.instants, cible)
    if i >= len(bougies.instants) or bougies.instants[i] - cible > retard_max_ms:
        return {"refus": "PAS_DE_BOUGIE_A_L_ENTREE"}
    entree_ms, prix_entree = int(bougies.instants[i]), bougies.ouvertures[i]
    horizons: dict[int, float | None] = {}
    for horizon in horizons_ms:
        sortie_ms = entree_ms + int(horizon)
        j = bisect.bisect_left(bougies.instants, sortie_ms)
        trouvee = j < len(bougies.instants) and bougies.instants[j] == sortie_ms
        horizons[int(horizon)] = sens * (bougies.ouvertures[j] - prix_entree) / prix_entree * 1e4 if trouvee else None
    return {"entree_ms": entree_ms, "horizons": horizons}


def mouvement_passe(bougies: Bougies, entree_ms: int, duree_ms: int, *,
                    pas_ms: int = PROTOCOLE["pas_des_bougies_ms"]) -> float | None:
    """Le mouvement du prix (pb, non signe) sur la duree qui PRECEDE l'entree, arrete une bougie avant elle : si le
    passe et la suite partageaient le prix d'entree, son bruit fabriquerait un faux retournement. None si une bougie manque."""
    fin_ms = int(entree_ms) - int(pas_ms)
    prix: list[float] = []
    for instant in (fin_ms - int(duree_ms), fin_ms):
        i = bisect.bisect_left(bougies.instants, instant)
        if i >= len(bougies.instants) or bougies.instants[i] != instant:
            return None
        prix.append(bougies.ouvertures[i])
    return (prix[1] - prix[0]) / prix[0] * 1e4


class _ToutContient:
    """Un ensemble qui contient tout : pour lire les bougies de TOUS les coins."""

    def __contains__(self, _element: object) -> bool:
        return True


TOUS_LES_COINS = _ToutContient()


#: 14/12/2026 : le ruban que ``backfill_candles_vaults`` (source REST_BACKFILL_5M) allonge à chaque passage, et que le
#: Certificateur faisait entrer au coffre. Le coffre est figé depuis (place disque) : ce même ruban sert APRÈS sa fin.
RUBAN_DES_BOUGIES_5M = Path("runtime") / "history" / "candles_5m.jsonl"


def _lire_les_bougies(racine: Path, coins: Any, debut_ms: int, fin_ms: int, dire, *,
                      garder_instant: Any = None) -> dict[str, Bougies]:
    """Les bougies de 5 minutes du coffre ; après sa dernière bougie (14/12/2026, coffre figé), celles du ruban écrit par
    le même outil. Sur les jours du coffre, le ruban n'est jamais lu : le coffre fait foi."""
    index = json.loads((racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    du_5m = [s for s in index.get("shards", [])
             if s.get("famille") == "candle" and "candles_5m" in s["shard"] and "externe" not in s["shard"]]
    fin_du_coffre = max((int(s["ts_max_ms"]) for s in du_5m), default=-1)
    shards = sorted((s for s in du_5m if s["ts_max_ms"] >= debut_ms and s["ts_min_ms"] <= fin_ms), key=lambda s: s["shard"])
    par_coin: dict[str, Bougies] = {}

    def lire(chemin: Path, apres_ms: int) -> int:
        lues = 0
        with ouvrir_lecture(chemin, "rt", encoding="utf-8") as flux:
            for texte in flux:
                if not texte.strip():
                    continue
                ligne = json.loads(texte)
                coin, instant = ligne.get("coin"), ligne.get("t_ms", ligne.get("open_ts_ms"))
                if (ligne.get("interval") != "5m" or type(coin) is not str or coin not in coins or type(instant) is not int
                        or not debut_ms <= instant <= fin_ms or instant <= apres_ms
                        or (garder_instant is not None and not garder_instant(instant))):
                    continue
                recu = ligne.get("recv_ms")
                par_coin.setdefault(coin, Bougies()).ajouter(instant, ligne.get("o", ligne.get("open")),
                                                             recu_ms=recu if type(recu) is int else 0)
                lues += 1
        return lues

    lues = sum(lire(racine / shard["shard"], -1) for shard in shards)
    ruban = racine / RUBAN_DES_BOUGIES_5M
    du_ruban = lire(ruban, fin_du_coffre) if fin_ms > fin_du_coffre and ruban.is_file() else 0
    for bougies in par_coin.values():
        bougies.trier()
    dire(f"bougies de 5 minutes : {len(shards)} shards du coffre, {lues:,} lignes lues"
         + (f", puis {du_ruban:,} du ruban apres la fin du coffre" if du_ruban else "") + ", "
         f"{sum(len(b.instants) for b in par_coin.values()):,} bougies distinctes sur {len(par_coin)} coins")
    return par_coin


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Derive de 1 a 8 heures apres un signal Copy-Vault. PAPER, lecture seule.")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--mesurer", action="store_true")
    ap.add_argument("--espace", type=Path, required=True)
    ap.add_argument("--corpus", type=Path, default=None)
    ap.add_argument("--root", type=Path, default=RACINE)
    ap.add_argument("--variante", choices=("exploration", "en_avant", "hors_echantillon"), default="exploration")
    a = ap.parse_args(argv)
    espace = a.espace.resolve()
    corpus = (a.corpus or espace / "phase1").resolve()
    print("=== DERIVE DE 1 A 8 HEURES APRES UN SIGNAL - PAPER / LECTURE SEULE ===", flush=True)
    if a.variante == "en_avant":
        return _en_avant(a, espace, corpus)
    if a.variante == "hors_echantillon":
        return _hors_echantillon(a, espace)

    if a.pre_enregistrer:
        contenu = {"schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "corpus": str(corpus),
                   "protocole": PROTOCOLE, "paper_read_only": True, "real_execution": False}
        contenu["empreinte_sha256"] = base._empreinte(contenu)
        with (espace / PRE).open("x", encoding="utf-8", newline="\n") as flux:
            flux.write(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        print(f"  pre-enregistrement ecrit a {contenu['ecrit_a']} : {espace / PRE}")
        return 0

    pre = json.loads((espace / PRE).read_text(encoding="utf-8"))
    if pre["protocole"] != PROTOCOLE:
        print("[REFUS] le protocole du code n'est plus celui du pre-enregistrement.")
        return 2
    sortie = espace / RESULTAT
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    debut = time.time()
    dire = lambda message: print(f"  {message}", flush=True)  # noqa: E731
    signaux = sorted(base._lire_les_signaux(corpus).values(), key=lambda s: (s[1], s[0]))
    dire(f"signaux causaux distincts : {len(signaux):,}")
    horizons_ms = [h * 1000 for h in PROTOCOLE["horizons_s"]]
    bougies = _lire_les_bougies(a.root.resolve(), {s[0] for s in signaux}, min(s[1] for s in signaux),
                                max(s[1] for s in signaux) + max(horizons_ms) + PROTOCOLE["retard_max_entree_ms"] + 600_000, dire)
    consensus = fines.consensus_des_signaux(signaux, fenetre_ms=PROTOCOLE["fenetre_du_consensus_ms"])
    cout = PROTOCOLE["frais_aller_retour_pb"] + PROTOCOLE["ecart_suppose_aller_retour_pb"]
    lignes: dict[int, list[dict[str, Any]]] = {h: [] for h in horizons_ms}
    comptes: Counter[str] = Counter()
    vide = Bougies()
    for (coin, signal_ms, sens, taille, leader, *_reste), accord in zip(signaux, consensus, strict=True):
        mesure = mesurer_sur_bougies(bougies.get(coin, vide), signal_ms, sens, horizons_ms=horizons_ms)
        if "refus" in mesure:
            comptes[mesure["refus"]] += 1
            continue
        comptes["MESURE"] += 1
        classes = fines.etiquettes({"consensus": accord, "notionnel_usd": taille, "source": "",
                                    "demi_ecart_entree_pb": 0.0, "delai_pb": 0.0})
        for horizon, mouvement in mesure["horizons"].items():
            if mouvement is None:
                comptes[f"SORTIE_ABSENTE_{horizon // 3_600_000}H"] += 1
                continue
            lignes[horizon].append({
                "coin": coin, "vault": leader, "entree_ms": mesure["entree_ms"], "jour": base._jour(mesure["entree_ms"]),
                "classes": {d: classes[d] for d in PROTOCOLE["dimensions"]}, "mouvement_pb": mouvement,
                "ecart_pb": PROTOCOLE["ecart_suppose_aller_retour_pb"],
                "net_suivi_pb": mouvement - cout, "net_inverse_pb": -mouvement - cout})
    resultat: dict[str, Any] = {
        "schema": SCHEMA, "pre_enregistrement_sha256": pre["empreinte_sha256"], "signaux": len(signaux),
        "comptes": dict(comptes), "horizons": {}, "cases_retenues": [], "tests": 0,
        "paper_read_only": True, "real_execution": False,
    }
    for horizon_ms, du_horizon in lignes.items():
        bloc: dict[str, Any] = {"TOUS": base._resumer(du_horizon, horizon_ms)}
        for dimension in PROTOCOLE["dimensions"]:
            for classe in sorted({ligne["classes"][dimension] for ligne in du_horizon}):
                bloc[f"{dimension}/{classe}"] = base._resumer(
                    [ligne for ligne in du_horizon if ligne["classes"][dimension] == classe], horizon_ms)
        for nom, resume in bloc.items():
            for sens in ("suivi", "inverse"):
                resultat["tests"] += nom != "TOUS"
                if resume[f"verdict_{sens}"] == "A_TESTER_SUR_DES_JOURS_NEUFS":
                    resultat["cases_retenues"].append({"duree_s": horizon_ms // 1000, "case": nom, "sens": sens})
        resultat["horizons"][str(horizon_ms // 1000)] = bloc
    resultat["conclusion"] = "CASES_A_TESTER" if resultat["cases_retenues"] else "AUCUNE_CASE"
    resultat["ecrit_a"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    resultat["duree_s"] = round(time.time() - debut, 1)
    with sortie.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(resultat, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    print(f"  comptes {dict(comptes)} | {resultat['tests']} tests")
    for duree, bloc in resultat["horizons"].items():
        print(f"  --- {int(duree) // 3600} h ---")
        for nom, r in bloc.items():
            d, k = r["decouverte"], r["confirmation"]
            if d["suivi"]["n"] < PROTOCOLE["regle"]["grappes_min_decouverte"]:
                print(f"    {nom:<34} {d['suivi']['n']:>5} grappes : trop peu")
                continue
            s, i = d["suivi"], d["inverse"]
            confirmation = "-" if k["suivi"]["moyenne"] is None else f"{k['suivi']['moyenne']:+.1f} / {k['inverse']['moyenne']:+.1f} ({k['suivi']['n']} grappes)"
            print(f"    {nom:<34} {s['n']:>5} grappes | mouvement {d['mouvement_moyen_pb']:+7.1f} pb | suivre {s['moyenne']:+7.1f} "
                  f"[{s['bas']:+.1f} ; {s['haut']:+.1f}] | inverser {i['moyenne']:+7.1f} [{i['bas']:+.1f} ; {i['haut']:+.1f}] | confirmation {confirmation}")
    print(f"  conclusion : {resultat['conclusion']} {resultat['cases_retenues'] or ''}")
    print(f"  ecrit : {sortie}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
