"""Les gros ordres des leaders, tenus 8 heures : puissance, second regard, compte de 100 USD, mecanisme. PAPER, lecture seule.

POURQUOI (2/12/2026, 05 h). La piste gelee a 04:48 (``tools/derive_longue_apres_signal.py``) donne +21 pb net par trade
sur trois periodes, sans etre significative. Trois choses manquaient avant que le premier jour de test existe :

1. LA PUISSANCE. Le test en avant gele a 04:47:39 (au moins 28 jours, niveau 0,99) n'a que 40 % de chances de voir un
   effet de +21 pb a 28 jours et 64 % a 45 : s'il rend « rien », cela ne refutera rien. Un SECOND ET DERNIER REGARD a
   90 jours exactement est donc ecrit d'avance : meme regle, memes leaders geles, niveau 0,96. Les deux risques
   s'additionnent (0,5 % + 2 % = 2,5 % au plus, quelle que soit la dependance entre les deux regards).
2. LE COMPTE DE 100 USD. Mon calcul de tete du gain annuel etait faux d'un facteur dix. Le compte se simule : cinq
   emplacements, pas de levier, premier arrive premier servi, un seul trade par coin a la fois, ordre minimal 10 USD.
3. LE MECANISME. Les etudes publiques sur 14 mois de donnees Hyperliquid ne voient rien 4 heures apres les ordres des
   meilleurs comptes. Avant d'y croire : les leaders font-ils mieux qu'une regle NAIVE qui ne regarde que le prix
   (parier sur le retour du mouvement relatif au BTC des 8 heures precedentes), aux memes instants ?

CE QUE CA VAUT. Le second regard est une preuve s'il passe. Le compte et le mecanisme sont DESCRIPTIFS : ils relisent
des jours deja regardes et ne peuvent rien retenir.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from statistics import NormalDist
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import derive_apres_signal as base  # noqa: E402
import derive_longue_apres_signal as longue  # noqa: E402
import jours_avant_de_charger as avant  # noqa: E402

SCHEMA = "hypersmart.gros_ordres_tenus_8_heures.v1"
AVANT = longue.PROTOCOLE_EN_AVANT
DUREE_MS = int(AVANT["duree_s"]) * 1000
_REGLE_GELEE = ("duree_s", "taille_min_usd", "sens", "cout_aller_retour_pb", "tirages", "graine", "delai_de_copie_ms",
                "retard_max_entree_ms", "prix")

# ------------------------------------------------------------------------------------ le second regard, a 90 jours

PRE_SECOND = "GROS_ORDRES_8H_EN_AVANT_90_JOURS_PREENREGISTREMENT.json"
RESULTAT_SECOND = "GROS_ORDRES_8H_EN_AVANT_90_JOURS_RESULTAT.json"

#: Verrouille par ``tests/test_gros_ordres_tenus_8_heures.py``. Rien de la regle ne change : seuls le nombre de jours
#: (90, ni plus ni moins) et le niveau (0,96 : il reste 2 % de risque apres les 0,5 % du premier regard).
PROTOCOLE_SECOND_REGARD: dict[str, Any] = {
    **{cle: AVANT[cle] for cle in _REGLE_GELEE},
    "jours_de_test": {"a_partir_du": AVANT["jours_de_test"]["a_partir_du"], "exactement": 90},
    "grappes_min": 2000, "niveau": 0.96,
    "risque_unilateral": {"premier_regard": 0.005, "second_regard": 0.02, "total_au_plus": 0.025},
    "hypotheses_de_puissance": {"ecart_type_d_une_grappe_pb": 308.0, "grappes_par_jour": 40, "effet_suppose_pb": 21.4},
    "lecture_de_la_regle": "Meme regle et memes leaders geles que le premier regard (pre-enregistre le 2/12/2026 a 04:47:39). "
                           "Sur les 90 premiers jours a partir du 3/12, ni plus ni moins : candidat si la borne basse a "
                           "96 % du net moyen (mouvement moins 11 pb, par grappe coin x fenetre de 8 h) est positive, avec "
                           "au moins 2 000 grappes. Sinon RIEN_A_90_JOURS : un net de +21 pb aurait ete vu 98 fois sur 100, "
                           "la piste est alors abandonnee a cette taille. Le compte de 100 USD est dit, il ne decide pas.",
}


def risque_unilateral(niveau: float) -> float:
    """La part de l'intervalle qui reste sous la borne basse : le risque de retenir un effet nul."""
    return (1.0 - float(niveau)) / 2.0


def puissance(effet_pb: float, *, ecart_type_pb: float, grappes: int, niveau: float) -> float:
    """Chance que la borne basse de l'intervalle soit positive si le vrai net moyen vaut `effet_pb` (loi normale)."""
    loi = NormalDist()
    erreur_type = float(ecart_type_pb) / math.sqrt(int(grappes))
    return loi.cdf(float(effet_pb) / erreur_type - loi.inv_cdf(1.0 - risque_unilateral(niveau)))


def avant_le_premier_jour_de_test(maintenant_s: float) -> bool:
    """Le second regard ne s'ecrit que tant qu'AUCUN jour de test n'a commence (minuit UTC du premier jour)."""
    import datetime as dt

    premier = dt.datetime.fromisoformat(PROTOCOLE_SECOND_REGARD["jours_de_test"]["a_partir_du"]).replace(tzinfo=dt.timezone.utc)
    return float(maintenant_s) < premier.timestamp()


def jours_du_second_regard(lignes: Sequence[Mapping[str, Any]]) -> list[str]:
    regle = PROTOCOLE_SECOND_REGARD["jours_de_test"]
    return sorted({ligne["jour"] for ligne in lignes if ligne["jour"] >= regle["a_partir_du"]})[:int(regle["exactement"])]


def trop_tot_pour_le_second_regard(lignes: Sequence[Mapping[str, Any]]) -> bool:
    return len(jours_du_second_regard(lignes)) < PROTOCOLE_SECOND_REGARD["jours_de_test"]["exactement"]


def juger_le_second_regard(net: Mapping[str, Any]) -> str:
    if net["n"] < PROTOCOLE_SECOND_REGARD["grappes_min"]:
        return "TROP_PEU_DE_GRAPPES"
    return "CANDIDAT_A_REJOUER_SUR_DE_VRAIS_CARNETS" if net["bas"] is not None and net["bas"] > 0.0 else "RIEN_A_90_JOURS"


# ------------------------------------------------------------------------------------ le compte de 100 USD

#: Fixe AVANT de simuler quoi que ce soit, sur des raisons d'ingenierie : l'ordre minimal d'Hyperliquid est de 10 USD,
#: cinq emplacements de 20 USD laissent une marge de deux fois ; pas de levier (regle du projet).
COMPTE: dict[str, Any] = {
    "capital_usd": 100.0, "levier": 1.0, "emplacements": 5, "ordre_minimal_usd": 10.0,
    "lecture": "Premier arrive, premier servi (ordre des signaux). Un seul trade par coin a la fois. La mise vaut le "
               "capital acquis divise par cinq, sans jamais engager plus que le capital. Un signal sans emplacement "
               "libre est ignore. Sortie 8 heures apres l'entree ; cout 11 pb par aller-retour. Le gain d'un trade "
               "compte le jour de sa sortie.",
}


def simuler_le_compte(lignes: Sequence[Mapping[str, Any]], *, duree_ms: int, cout_pb: float,
                      capital: float = COMPTE["capital_usd"], emplacements: int = COMPTE["emplacements"],
                      ordre_minimal: float = COMPTE["ordre_minimal_usd"]) -> dict[str, Any]:
    """Le compte paper qui suit la regle : gain, plus forte baisse, pire jour. Rien n'est extrapole a l'annee."""
    acquis = sommet = float(capital)
    ouvertes: list[tuple[int, str, float, float]] = []                    # (sortie, coin, mise, gain)
    par_jour: dict[str, float] = {}
    refus: Counter[str] = Counter()
    baisse = engagement = 0.0
    trades = 0

    def solder(jusqu_a: float) -> None:
        nonlocal acquis, sommet, baisse
        for instant in sorted({p[0] for p in ouvertes if p[0] <= jusqu_a}):
            for position in [p for p in ouvertes if p[0] == instant]:     # les sorties d'un meme instant comptent ensemble
                ouvertes.remove(position)
                acquis += position[3]
                par_jour[base._jour(instant)] = par_jour.get(base._jour(instant), 0.0) + position[3]
            sommet = max(sommet, acquis)
            baisse = max(baisse, sommet - acquis)

    for ligne in sorted(lignes, key=lambda vue: (vue["entree_ms"], vue.get("signal_ms", 0), vue["coin"])):
        solder(ligne["entree_ms"])
        if any(p[1] == ligne["coin"] for p in ouvertes):
            refus["COIN_DEJA_TENU"] += 1
            continue
        if len(ouvertes) >= int(emplacements):
            refus["PLUS_D_EMPLACEMENT"] += 1
            continue
        mise = min(acquis / int(emplacements), acquis - sum(p[2] for p in ouvertes))
        if mise < float(ordre_minimal):
            refus["SOUS_L_ORDRE_MINIMAL"] += 1
            continue
        ouvertes.append((int(ligne["entree_ms"]) + int(duree_ms), str(ligne["coin"]), mise,
                         mise * (float(ligne["mouvement_pb"]) - float(cout_pb)) / 1e4))
        trades += 1
        engagement = max(engagement, sum(p[2] for p in ouvertes) / acquis)
    solder(math.inf)
    return {
        "capital_usd": float(capital), "emplacements": int(emplacements), "trades": trades, "refus": dict(refus),
        "gain_usd": acquis - float(capital), "plus_forte_baisse_usd": baisse, "engagement_max_sur_capital": engagement,
        "jours": len(par_jour), "jours_positifs": sum(1 for gain in par_jour.values() if gain > 0.0),
        "pire_jour_usd": min(par_jour.values()) if par_jour else None,
        "par_jour_usd": dict(sorted(par_jour.items())),
    }


# ------------------------------------------------------------------------------------ le mecanisme

PRE_COMPLEMENTS = "GROS_ORDRES_8H_COMPLEMENTS_DECLARATION.json"
RESULTAT_COMPLEMENTS = "GROS_ORDRES_8H_COMPLEMENTS_RESULTAT.json"
PERIODES: dict[str, list[str]] = {
    "13-18/11": [f"2026-11-{jour}" for jour in range(13, 19)],
    "19-24/11": list(base.PROTOCOLE["decouverte_jours_utc"]),
    "25-28/11": list(base.PROTOCOLE["confirmation_jours_utc"]),
}
SEUILS_DU_MECANISME = {"le_passe_des_prix_suffit_a_partir_de": 0.75, "propre_aux_leaders_jusqu_a": 0.25}
PROTOCOLE_COMPLEMENTS: dict[str, Any] = {
    "regle": {cle: AVANT[cle] for cle in (*_REGLE_GELEE, "niveau")},
    "periodes": PERIODES,
    "corpus": {"13-18/11": "runtime/labo_phase1", "19-24/11 et 25-28/11": "le dossier phase1 de l'espace"},
    "compte": COMPTE,
    "mecanisme": {
        "passe": "mouvement du coin moins celui du BTC sur les 8 heures qui precedent l'entree, arrete une bougie avant elle",
        "regle_naive": "aux memes instants et sur les memes coins, parier sur le RETOUR de ce mouvement (acheter ce qui a "
                       "baisse par rapport au BTC, vendre ce qui a monte), sans regarder le sens du leader",
        "mesure": "mouvement relatif au BTC sur les 8 heures suivantes, avant couts, par grappe (coin, fenetre de 8 h)",
        "seuils": SEUILS_DU_MECANISME,
        "lecture": "Part du mouvement des leaders que la regle naive refait, sur les trois periodes ensemble. 75 % ou plus : "
                   "le passe des prix suffit, et la regle naive se teste alors sur tous les coins des bougies du coffre. "
                   "25 % ou moins : l'effet est propre aux leaders. Entre les deux : melange.",
    },
    "nature": "DESCRIPTIF sur des jours deja regardes : ni preuve, ni case retenue. Trois lectures de plus au compteur des essais.",
}


def valeurs_du_mecanisme(lignes: Sequence[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Cinq series a mettre en grappes : les leaders, leurs ordres contre et avec le mouvement passe, la regle naive
    aux memes instants, et l'ecart entre les leaders et elle. Le BTC et les lignes sans passe mesurable sont ecartes."""
    series: dict[str, list[dict[str, Any]]] = {nom: [] for nom in (
        "leaders", "leaders_contre_le_passe", "leaders_avec_le_passe", "regle_naive", "leaders_moins_regle_naive")}
    for ligne in lignes:
        relatif, passe = ligne.get("relatif_au_btc_pb"), ligne.get("passe_relatif_pb")
        if ligne["coin"] == "BTC" or relatif is None or passe is None or passe == 0.0:
            continue
        contre = ligne["sens"] * passe < 0.0
        naive = relatif if contre else -relatif

        def vue(valeur: float, ligne: Mapping[str, Any] = ligne) -> dict[str, Any]:
            return {"coin": ligne["coin"], "entree_ms": ligne["entree_ms"], "net_suivi_pb": valeur, "net_inverse_pb": 0.0}

        series["leaders"].append(vue(relatif))
        series["leaders_contre_le_passe" if contre else "leaders_avec_le_passe"].append(vue(relatif))
        series["regle_naive"].append(vue(naive))
        series["leaders_moins_regle_naive"].append(vue(relatif - naive))
    return series


def juger_le_mecanisme(moyenne_leaders: float | None, moyenne_naive: float | None) -> str:
    if moyenne_leaders is None or moyenne_naive is None or moyenne_leaders <= 0.0:
        return "PAS_D_EFFET_A_EXPLIQUER"
    part = moyenne_naive / moyenne_leaders
    if part >= SEUILS_DU_MECANISME["le_passe_des_prix_suffit_a_partir_de"]:
        return "LE_PASSE_DES_PRIX_SUFFIT"
    return "PROPRE_AUX_LEADERS" if part <= SEUILS_DU_MECANISME["propre_aux_leaders_jusqu_a"] else "MELANGE"


# ------------------------------------------------------------------------------------ la regle naive, partout

PRE_NAIVE = "GROS_ORDRES_8H_REGLE_NAIVE_PREENREGISTREMENT.json"
RESULTAT_NAIVE = "GROS_ORDRES_8H_REGLE_NAIVE_RESULTAT.json"

#: LA SUITE ANNONCEE PAR LA DECLARATION DES COMPLEMENTS (verdict du 2/12/2026 a 05:18 : LE_PASSE_DES_PRIX_SUFFIT).
#: Aux instants des gros ordres, la regle naive fait +30,4 pb relatifs au BTC, les leaders +31,0. Existe-t-elle
#: PARTOUT ? Toutes les fenetres de 8 heures, tous les coins, et le jugement sur des jours jamais regardes.
PROTOCOLE_REGLE_NAIVE: dict[str, Any] = {
    "duree_s": AVANT["duree_s"], "grille": "fenetres de 8 heures qui commencent a 00:00, 08:00 et 16:00 UTC",
    "univers": "tous les coins des bougies de 5 minutes du coffre, sauf le BTC qui sert de reference",
    "majeurs": ["ETH", "SOL", "HYPE"],
    "regle": "au debut de chaque fenetre, pour chaque coin : acheter s'il a fait moins bien que le BTC sur les 8 heures "
             "precedentes (arretees une bougie avant), vendre s'il a fait mieux ; tenir 8 heures",
    "jours_neufs": ["2026-10-30", "2026-10-31", *(f"2026-11-{jour:02d}" for jour in range(1, 13)),
                    "2026-11-29", "2026-11-30", "2026-12-01"],
    "jours_deja_vus": sorted(jour for liste in PERIODES.values() for jour in liste),
    "prix": AVANT["prix"], "cout_aller_retour_pb": AVANT["cout_aller_retour_pb"],
    "niveau": 0.99, "tirages": AVANT["tirages"], "graine": AVANT["graine"],
    "fenetres_min": 30, "seuil_d_exclusion_pb": 15.0,
    "lecture_de_la_regle": "Une valeur par fenetre : la moyenne, sur ses coins, du mouvement relatif au BTC dans le sens de la "
                           "regle (avant couts). Jugement sur les jours NEUFS, tous coins : RETOURNEMENT_GENERAL_A_8_HEURES "
                           "si la borne basse a 99 % est positive ; PAS_DE_RETOURNEMENT_GENERAL si la borne haute est sous "
                           "15 pb (la moitie de ce qui a ete vu aux instants des leaders) ; INDECIS sinon. Les majeurs, les "
                           "autres coins, les jours deja vus et le net d'un seul cote (mouvement moins 11 pb) sont dits, "
                           "ils ne decident pas. Meme retenu, un retournement general serait une piste de marche, hors "
                           "Copy-Vault, a mesurer avec ses couts sur un historique long.",
}


def _prix(bougies: longue.Bougies, instant: int) -> float | None:
    i = bisect.bisect_left(bougies.instants, instant)
    return bougies.ouvertures[i] if i < len(bougies.instants) and bougies.instants[i] == instant else None


def lignes_de_la_regle_naive(bougies: Mapping[str, longue.Bougies], *, debut_ms: int, fin_ms: int,
                             duree_ms: int) -> list[dict[str, Any]]:
    """Une ligne par (fenetre de la grille, coin) mesurable : le sens de la regle, puis le mouvement des 8 heures
    suivantes dans ce sens, relatif au BTC et seul. Une bougie manquante ecarte la ligne, jamais comblee."""
    btc = bougies.get("BTC", longue.Bougies())
    duree = int(duree_ms)
    lignes: list[dict[str, Any]] = []
    for entree in range(-(-int(debut_ms) // duree) * duree, int(fin_ms) + 1, duree):
        passe_btc, entree_btc, sortie_btc = longue.mouvement_passe(btc, entree, duree), _prix(btc, entree), _prix(btc, entree + duree)
        if passe_btc is None or entree_btc is None or sortie_btc is None:
            continue
        suite_btc = (sortie_btc - entree_btc) / entree_btc * 1e4
        for coin in sorted(bougies):
            serie = bougies[coin]
            passe, prix_entree, prix_sortie = longue.mouvement_passe(serie, entree, duree), _prix(serie, entree), _prix(serie, entree + duree)
            if coin == "BTC" or passe is None or prix_entree is None or prix_sortie is None or passe == passe_btc:
                continue
            sens = -1 if passe > passe_btc else 1
            suite = (prix_sortie - prix_entree) / prix_entree * 1e4
            lignes.append({"coin": coin, "entree_ms": entree, "jour": base._jour(entree), "sens": sens,
                           "passe_relatif_pb": passe - passe_btc, "relatif_pb": sens * (suite - suite_btc),
                           "absolu_pb": sens * suite})
    return lignes


def par_fenetre(lignes: Sequence[Mapping[str, Any]], champ: str) -> list[float]:
    """Une valeur par fenetre, dans l'ordre du temps : la moyenne de ses coins."""
    fenetres: dict[int, list[float]] = {}
    for ligne in lignes:
        fenetres.setdefault(ligne["entree_ms"], []).append(ligne[champ])
    return [sum(valeurs) / len(valeurs) for _entree, valeurs in sorted(fenetres.items())]


def juger_la_regle_naive(net: Mapping[str, Any]) -> str:
    if net["n"] < PROTOCOLE_REGLE_NAIVE["fenetres_min"] or net["moyenne"] is None:
        return "TROP_PEU_DE_FENETRES"
    if net["bas"] > 0.0:
        return "RETOURNEMENT_GENERAL_A_8_HEURES"
    return "PAS_DE_RETOURNEMENT_GENERAL" if net["haut"] < PROTOCOLE_REGLE_NAIVE["seuil_d_exclusion_pb"] else "INDECIS"


# ------------------------------------------------------------------------------------ les passages

def _ecrire_une_fois(chemin: Path, contenu: Mapping[str, Any]) -> None:
    with chemin.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def _gros(lignes: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [ligne for ligne in lignes
            if not math.isnan(ligne["notionnel_usd"]) and ligne["notionnel_usd"] >= AVANT["taille_min_usd"]]


def _intervalle(lignes: Sequence[Mapping[str, Any]], niveau: float) -> dict[str, Any]:
    return base.intervalle(base.grappes(lignes, horizon_ms=DUREE_MS)[0], niveau=niveau,
                           tirages=AVANT["tirages"], graine=AVANT["graine"])


def _second_regard(a: argparse.Namespace, espace: Path, corpus: Path) -> int:
    premier = json.loads((espace / longue.PRE_EN_AVANT).read_text(encoding="utf-8"))
    leaders = sorted(premier["leaders_geles"])
    empreinte_leaders = hashlib.sha256(json.dumps(leaders).encode("utf-8")).hexdigest()
    if a.pre_enregistrer:
        if not avant_le_premier_jour_de_test(time.time()):
            print("[REFUS] le premier jour de test a commence : un regard ecrit maintenant ne serait plus ecrit d'avance.")
            return 2
        hypotheses = PROTOCOLE_SECOND_REGARD["hypotheses_de_puissance"]
        ecart, par_jour = hypotheses["ecart_type_d_une_grappe_pb"], hypotheses["grappes_par_jour"]
        table = {f"{effet:g} pb": {
            "premier regard a 28 jours": round(puissance(effet, ecart_type_pb=ecart, grappes=28 * par_jour, niveau=AVANT["niveau"]), 3),
            "premier regard a 45 jours": round(puissance(effet, ecart_type_pb=ecart, grappes=45 * par_jour, niveau=AVANT["niveau"]), 3),
            "second regard a 90 jours": round(puissance(effet, ecart_type_pb=ecart, grappes=90 * par_jour,
                                                        niveau=PROTOCOLE_SECOND_REGARD["niveau"]), 3)}
            for effet in (0.0, 5.0, 10.0, 21.4)}
        contenu = {"schema": SCHEMA, "variante": "second_regard", "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "protocole": PROTOCOLE_SECOND_REGARD, "premier_regard_sha256": premier["empreinte_sha256"],
                   "leaders_geles": len(leaders), "leaders_geles_sha256": empreinte_leaders,
                   "chance_de_retenir_selon_le_vrai_net": table, "compte": COMPTE,
                   "paper_read_only": True, "real_execution": False}
        contenu["empreinte_sha256"] = base._empreinte(contenu)
        _ecrire_une_fois(espace / PRE_SECOND, contenu)
        print(f"  second regard ecrit a {contenu['ecrit_a']} ({len(leaders)} leaders geles) : {espace / PRE_SECOND}")
        for effet, ligne in table.items():
            print(f"    vrai net {effet:>7} : " + " | ".join(f"{nom} {valeur:.0%}" for nom, valeur in ligne.items()))
        return 0
    pre = json.loads((espace / PRE_SECOND).read_text(encoding="utf-8"))
    if pre["protocole"] != PROTOCOLE_SECOND_REGARD or pre["premier_regard_sha256"] != premier["empreinte_sha256"] \
            or pre["leaders_geles_sha256"] != empreinte_leaders:
        print("[REFUS] le protocole ou les leaders geles ne sont plus ceux du pre-enregistrement.")
        return 2
    sortie = espace / RESULTAT_SECOND
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    regle = PROTOCOLE_SECOND_REGARD["jours_de_test"]
    certain = avant.trop_tot_certain(corpus, minimum=regle["exactement"], a_partir_du=regle["a_partir_du"],
                                     au_plus=regle["exactement"], entree_apres_signal_ms=longue.ENTREE_APRES_SIGNAL_MS,
                                     dire=lambda message: print(f"  {message}", flush=True))
    if certain is not None:   # 15/12/2026 (tache F) : TROP TOT certain, sans charger signaux ni bougies
        print(f"[TROP TOT] au plus {certain['plafond']} jour(s) posterieur(s) au gel dans ce corpus pour "
              f"{regle['exactement']} demandes (plafond lu dans les manifestes, rien n'est charge) : "
              "rien n'est mesure, rien n'est ecrit.")
        return 3
    lignes = longue._lignes_a_8_heures(a.root.resolve(), corpus, lambda message: print(f"  {message}", flush=True))
    if trop_tot_pour_le_second_regard(lignes):
        print(f"[TROP TOT] {len(jours_du_second_regard(lignes))} jour(s) posterieur(s) au gel dans ce corpus pour "
              f"{PROTOCOLE_SECOND_REGARD['jours_de_test']['exactement']} demandes : rien n'est mesure, rien n'est ecrit.")
        return 3
    jours, geles = set(jours_du_second_regard(lignes)), set(leaders)
    retenues = [ligne for ligne in lignes if ligne["jour"] in jours and longue.retenue_en_avant(ligne, geles)]
    net = _intervalle(retenues, PROTOCOLE_SECOND_REGARD["niveau"])
    resultat = {
        "schema": SCHEMA, "variante": "second_regard", "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "pre_enregistrement_sha256": pre["empreinte_sha256"], "jours_de_test": sorted(jours),
        "signaux_retenus": len(retenues), "net_suivi_pb": net, "verdict": juger_le_second_regard(net),
        "compte_de_100_usd": simuler_le_compte(retenues, duree_ms=DUREE_MS, cout_pb=AVANT["cout_aller_retour_pb"]),
        "paper_read_only": True, "real_execution": False,
    }
    _ecrire_une_fois(sortie, resultat)
    print(f"  {len(jours)} jours, {len(retenues):,} signaux retenus, {net['n']} grappes | net {net['moyenne']} "
          f"[{net['bas']} ; {net['haut']}] pb | {resultat['verdict']}")
    print(f"  ecrit : {sortie}")
    return 0


def _complements(a: argparse.Namespace, espace: Path, corpus: Path) -> int:
    if a.pre_enregistrer:
        contenu = {"schema": SCHEMA, "variante": "complements", "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "protocole": PROTOCOLE_COMPLEMENTS, "paper_read_only": True, "real_execution": False}
        contenu["empreinte_sha256"] = base._empreinte(contenu)
        _ecrire_une_fois(espace / PRE_COMPLEMENTS, contenu)
        print(f"  declaration ecrite a {contenu['ecrit_a']} : {espace / PRE_COMPLEMENTS}")
        return 0
    pre = json.loads((espace / PRE_COMPLEMENTS).read_text(encoding="utf-8"))
    if pre["protocole"] != PROTOCOLE_COMPLEMENTS:
        print("[REFUS] le protocole du code n'est plus celui de la declaration.")
        return 2
    sortie = espace / RESULTAT_COMPLEMENTS
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    dire = lambda message: print(f"  {message}", flush=True)  # noqa: E731
    racine = a.root.resolve()
    toutes = _gros(longue._lignes_a_8_heures(racine, racine / "runtime" / "labo_phase1", dire)) \
        + _gros(longue._lignes_a_8_heures(racine, corpus, dire))
    niveau, cout = AVANT["niveau"], AVANT["cout_aller_retour_pb"]
    blocs: dict[str, Any] = {}
    for nom, jours in {**PERIODES, "ENSEMBLE": [jour for liste in PERIODES.values() for jour in liste]}.items():
        choisies = [ligne for ligne in toutes if ligne["jour"] in set(jours)]
        series = valeurs_du_mecanisme(choisies)
        intervalles = {serie: _intervalle(valeurs, niveau) for serie, valeurs in series.items()}
        blocs[nom] = {
            "gros_ordres": len(choisies), "net_suivi_pb": _intervalle(choisies, niveau),
            "mesurables_pour_le_mecanisme": len(series["leaders"]),
            "part_des_ordres_contre_le_passe": (len(series["leaders_contre_le_passe"]) / len(series["leaders"])
                                                if series["leaders"] else None),
            "mouvement_relatif_au_btc_pb": intervalles,
            "compte_de_100_usd": simuler_le_compte(choisies, duree_ms=DUREE_MS, cout_pb=cout),
        }
    ensemble = blocs["ENSEMBLE"]["mouvement_relatif_au_btc_pb"]
    resultat = {
        "schema": SCHEMA, "variante": "complements", "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "declaration_sha256": pre["empreinte_sha256"], "periodes": blocs,
        "verdict_du_mecanisme": juger_le_mecanisme(ensemble["leaders"]["moyenne"], ensemble["regle_naive"]["moyenne"]),
        "paper_read_only": True, "real_execution": False,
    }
    _ecrire_une_fois(sortie, resultat)
    f = lambda x: "-" if x["moyenne"] is None else f"{x['moyenne']:+.1f} [{x['bas']:+.1f} ; {x['haut']:+.1f}] ({x['n']})"  # noqa: E731
    for nom, bloc in blocs.items():
        m, compte = bloc["mouvement_relatif_au_btc_pb"], bloc["compte_de_100_usd"]
        part = bloc["part_des_ordres_contre_le_passe"]
        print(f"  --- {nom} : {bloc['gros_ordres']:,} gros ordres | net en suivant {f(bloc['net_suivi_pb'])} pb ---")
        print(f"    relatif au BTC, avant couts : leaders {f(m['leaders'])} | regle naive {f(m['regle_naive'])} | "
              f"leaders moins naive {f(m['leaders_moins_regle_naive'])}")
        print(f"    ordres contre le passe : {'-' if part is None else format(part, '.0%')} -> {f(m['leaders_contre_le_passe'])} | "
              f"avec le passe -> {f(m['leaders_avec_le_passe'])}")
        print(f"    compte de 100 USD : {compte['trades']} trades, gain {compte['gain_usd']:+.2f} USD, plus forte baisse "
              f"{compte['plus_forte_baisse_usd']:.2f} USD, pire jour {compte['pire_jour_usd']}, "
              f"{compte['jours_positifs']}/{compte['jours']} jours positifs, refus {compte['refus']}")
    print(f"  mecanisme : {resultat['verdict_du_mecanisme']}")
    print(f"  ecrit : {sortie}")
    return 0


def _regle_naive(a: argparse.Namespace, espace: Path, _corpus: Path) -> int:
    if a.pre_enregistrer:
        contenu = {"schema": SCHEMA, "variante": "regle_naive", "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "protocole": PROTOCOLE_REGLE_NAIVE, "paper_read_only": True, "real_execution": False}
        contenu["empreinte_sha256"] = base._empreinte(contenu)
        _ecrire_une_fois(espace / PRE_NAIVE, contenu)
        print(f"  pre-enregistrement ecrit a {contenu['ecrit_a']} : {espace / PRE_NAIVE}")
        return 0
    pre = json.loads((espace / PRE_NAIVE).read_text(encoding="utf-8"))
    if pre["protocole"] != PROTOCOLE_REGLE_NAIVE:
        print("[REFUS] le protocole du code n'est plus celui du pre-enregistrement.")
        return 2
    sortie = espace / RESULTAT_NAIVE
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    import datetime as dt

    def minuit(jour: str) -> int:
        return int(dt.datetime.fromisoformat(jour).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)

    regle = PROTOCOLE_REGLE_NAIVE
    jours = sorted({*regle["jours_neufs"], *regle["jours_deja_vus"]})
    debut, fin = minuit(jours[0]), minuit(jours[-1]) + 86_400_000 - 1
    pas = int(longue.PROTOCOLE["pas_des_bougies_ms"])
    bougies = longue._lire_les_bougies(
        a.root.resolve(), longue.TOUS_LES_COINS, debut - DUREE_MS - pas, fin + DUREE_MS,
        lambda message: print(f"  {message}", flush=True),
        garder_instant=lambda instant: instant % DUREE_MS in (0, DUREE_MS - pas))
    lignes = lignes_de_la_regle_naive(bougies, debut_ms=debut, fin_ms=fin, duree_ms=DUREE_MS)
    reglages = {cle: regle[cle] for cle in ("niveau", "tirages", "graine")}
    majeurs, cout = set(regle["majeurs"]), regle["cout_aller_retour_pb"]
    blocs: dict[str, Any] = {}
    for nom in ("jours_neufs", "jours_deja_vus"):
        du_bloc = [ligne for ligne in lignes if ligne["jour"] in set(regle[nom])]
        groupes = {"tous_les_coins": du_bloc,
                   "majeurs": [ligne for ligne in du_bloc if ligne["coin"] in majeurs],
                   "autres_coins": [ligne for ligne in du_bloc if ligne["coin"] not in majeurs]}
        blocs[nom] = {groupe: {
            "lignes": len(choisies), "coins": len({ligne["coin"] for ligne in choisies}),
            "relatif_au_btc_pb": base.intervalle(par_fenetre(choisies, "relatif_pb"), **reglages),
            "net_d_un_seul_cote_pb": base.intervalle([valeur - cout for valeur in par_fenetre(choisies, "absolu_pb")], **reglages),
        } for groupe, choisies in groupes.items()}
    resultat = {
        "schema": SCHEMA, "variante": "regle_naive", "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "pre_enregistrement_sha256": pre["empreinte_sha256"], "periodes": blocs,
        "verdict": juger_la_regle_naive(blocs["jours_neufs"]["tous_les_coins"]["relatif_au_btc_pb"]),
        "paper_read_only": True, "real_execution": False,
    }
    _ecrire_une_fois(sortie, resultat)
    f = lambda x: "-" if x["moyenne"] is None else f"{x['moyenne']:+.1f} [{x['bas']:+.1f} ; {x['haut']:+.1f}] ({x['n']} fenetres)"  # noqa: E731
    for nom, bloc in blocs.items():
        print(f"  --- {nom} ---")
        for groupe, x in bloc.items():
            print(f"    {groupe:<15} {x['coins']:>3} coins {x['lignes']:>6,} lignes | relatif au BTC {f(x['relatif_au_btc_pb'])} | "
                  f"net d'un seul cote {f(x['net_d_un_seul_cote_pb'])}")
    print(f"  verdict (jours neufs, tous coins) : {resultat['verdict']}")
    print(f"  ecrit : {sortie}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Gros ordres des leaders tenus 8 heures. PAPER, lecture seule.")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--mesurer", action="store_true")
    ap.add_argument("--variante", choices=("second_regard", "complements", "regle_naive"), required=True)
    ap.add_argument("--espace", type=Path, required=True)
    ap.add_argument("--corpus", type=Path, default=None)
    ap.add_argument("--root", type=Path, default=RACINE)
    a = ap.parse_args(argv)
    espace = a.espace.resolve()
    corpus = (a.corpus or espace / "phase1").resolve()
    print("=== GROS ORDRES DES LEADERS TENUS 8 HEURES - PAPER / LECTURE SEULE ===", flush=True)
    passage = {"second_regard": _second_regard, "complements": _complements, "regle_naive": _regle_naive}[a.variante]
    return passage(a, espace, corpus)


if __name__ == "__main__":
    raise SystemExit(main())
