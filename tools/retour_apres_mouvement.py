"""Apres un mouvement rapide, le prix revient-il ? Marches a frais reduits d'Hyperliquid (2/12/2026). PAPER, lecture seule.

D'OU VIENT L'IDEE. Le 29/11/2026 (``tools/poussee_des_leaders.py``, 24 cryptos liquides, cotations a la seconde) : apres
un mouvement d'au moins 10 points de base (pb) autour de l'ordre d'un leader, le prix revient de 4 a 6 pb dans l'heure,
que le leader ait pousse le prix ou que le prix soit alle contre lui. Reel, mais plus petit que les 11 pb d'un
aller-retour sur les cryptos : piste close. Le 2/12/2026, ``tools/marches_frais_reduits.py`` mesure que sur les contrats
d'actions, d'indices et de matieres premieres en mode « growth » un aller-retour coute 2,7 pb (ecart 0,9 + frais 1,8),
et que copier les leaders n'y gagne rien (le prix ne bouge pas apres leur signal). Reste la regularite de prix : si
elle existe sur ces marches, elle paie. C'est ce qui est rejoue ici, ecrit d'avance.

LA REGLE, SUR DEUX POPULATIONS.
  PRIX_SEUL             a chaque cotation de fin de minute, le mouvement des cinq dernieres minutes ; s'il atteint
                        10 pb (ou 20), on traite CONTRE lui a la cotation suivante.
  INSTANTS_DES_LEADERS  la meme chose aux seuls instants ou un signal de leader vient d'etre recu ; le mouvement se lit
                        depuis la derniere cotation d'avant la salve du leader (c'est la mesure d'origine).
Sortie apres 15, 30 ou 60 minutes ; vraies cotations acheteur et vendeur (barres a la minute du magasin) ; frais du
marche pour un compte neuf ; pas de trade si l'ecart a l'entree depasse 3 pb. Le miroir (traiter DANS le sens du
mouvement) est juge par la meme regle : 2 populations x 2 seuils x 3 durees x 2 sens = 24 tests.

DISCIPLINE. Memes jours de decouverte et de confirmation, meme regle de decision et meme table des frais que la mesure
des signaux de leaders ; protocole ecrit une fois avant de lire un prix conditionne a un mouvement, mesure faite une
fois. Une case retenue n'est qu'un gel exploratoire : test en avant ecrit d'avance et compte de 100 USD simule ensuite.
"""
from __future__ import annotations

import argparse
import bisect
import gzip
import json
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import derive_apres_signal as base  # noqa: E402
import marches_frais_reduits as frais  # noqa: E402

SCHEMA = "hypersmart.retour_apres_mouvement.v1"
PRE = "RETOUR_APRES_MOUVEMENT_PREENREGISTREMENT.json"
RESULTAT = "RETOUR_APRES_MOUVEMENT_RESULTAT.json"
LIGNES = "RETOUR_APRES_MOUVEMENT_LIGNES.jsonl.gz"  # zstd-ok: fichier de sortie de cet outil
PRE_SEANCES = "RETOUR_PAR_SEANCE_PREENREGISTREMENT.json"
RESULTAT_SEANCES = "RETOUR_PAR_SEANCE_RESULTAT.json"
MINUTE_MS = 60_000

#: Tout ce qui pourrait se choisir apres coup. Verrouille par ``tests/test_retour_apres_mouvement.py``.
PROTOCOLE: dict[str, Any] = {
    "origine": "tools/poussee_des_leaders.py du 29/11/2026 : retour de 4 a 6 pb dans l'heure apres un mouvement d'au "
               "moins 10 pb, sur 24 cryptos liquides (cout 11 pb, piste close)",
    "marches": "contrats deployes par des tiers dont le multiplicateur de frais mesure est au plus 0,25 (table des "
               "frais de tools/marches_frais_reduits.py)",
    "populations": ["PRIX_SEUL", "INSTANTS_DES_LEADERS"],
    "recul_min": 5, "seuils_pb": [10.0, 20.0], "horizons_s": [900, 1800, 3600],
    "delai_de_copie_ms": 60_000, "retard_max_des_cotations_ms": 120_000, "ecart_max_a_l_entree_pb": 3.0,
    "sens": {"suivi": "RETOUR (contre le mouvement recent)", "inverse": "ELAN (dans le sens du mouvement recent)"},
    "decouverte_jours_utc": frais.PROTOCOLE["decouverte_jours_utc"],
    "confirmation_jours_utc": frais.PROTOCOLE["confirmation_jours_utc"],
    "regle": frais.PROTOCOLE["regle"],
    "lecture_de_la_regle": "2 populations x 2 seuils x 3 durees x 2 sens = 24 tests. Une case est retenue si, sur les "
                           "jours de decouverte, elle compte au moins 100 grappes (marche, fenetre de la duree) et que "
                           "la borne basse a 99 % du net moyen est positive, PUIS si, sur les jours de confirmation, "
                           "elle compte au moins 50 grappes et que la borne basse a 95 % est positive.",
    "prix": "cotation de fin de minute (magasin de barres, famille bbo, place HL). PRIX_SEUL : mouvement entre la "
            "cotation de la minute et celle d'exactement cinq minutes plus tot. INSTANTS_DES_LEADERS : mouvement entre "
            "la derniere cotation d'avant la salve du leader et la premiere cotation au moins 60 s apres notre "
            "reception. Entree a la cotation SUIVANTE (au plus 120 s apres), sortie a la premiere cotation au moins la "
            "duree apres l'entree (au plus 120 s de retard), au prix acheteur ou vendeur selon le sens.",
    "frais": "compte neuf, preneur sur les deux jambes : 2 x 4,5 pb x multiplicateur du marche",
}


#: La relecture par seance des lignes deja mesurees (2/12/2026, apres le premier resultat). Verrouille par les tests.
PROTOCOLE_SEANCES: dict[str, Any] = {
    "origine": "RETOUR_APRES_MOUVEMENT_RESULTAT.json : le prix revient (brut de +1 a +6,6 pb) mais ce retour vaut le "
               "cout d'un ordre au marche ; aucune case retenue",
    "hypothese": "hors seance americaine le contrat fait seul son prix : un mouvement rapide y est plus souvent du "
                 "bruit, donc le retour devrait y etre plus fort ; en seance le mouvement suit la vraie action et "
                 "revient moins",
    "seances": ["HORS_SEANCE", "SEANCE_US"],
    "seance_us_utc": "du lundi au vendredi, de 14:30 a 21:00 UTC, a l'instant d'entree",
    "sens": "RETOUR (contre le mouvement recent) seulement",
    **{cle: PROTOCOLE[cle] for cle in ("populations", "seuils_pb", "horizons_s", "decouverte_jours_utc",
                                       "confirmation_jours_utc", "regle")},
    "lecture_de_la_regle": "2 populations x 2 seances x 2 seuils x 3 durees = 24 tests, sur le net du RETOUR, par la "
                           "meme regle (decouverte : au moins 100 grappes et borne basse a 99 % positive ; "
                           "confirmation : au moins 50 grappes et borne basse a 95 % positive).",
    "nature": "relecture par seance de lignes deja mesurees, sur des jours deja vus : exploratoire. Une case qui passe "
              "se gele pour un test en avant sur des jours neufs ; seule, elle ne prouve rien.",
}


def seance(ligne: Mapping[str, Any]) -> str:
    """``SEANCE_US`` ou ``HORS_SEANCE``, a l'instant d'entree du trade (meme definition que les coupes descriptives)."""
    return frais.coupes({"entree_ms": ligne["entree_ms"], "preneur": True})[1]


def _milieu(carnets: base.CarnetsCompacts, rang: int) -> float:
    return (carnets.bid[rang] + carnets.ask[rang]) / 2.0


def mouvements_recents(carnets: base.CarnetsCompacts, *, recul_min: int = PROTOCOLE["recul_min"]) -> list[float]:
    """Pour chaque cotation, le mouvement du milieu de fourchette (pb) depuis la cotation de la minute situee
    EXACTEMENT ``recul_min`` minutes plus tot ; NaN si cette minute n'a pas de cotation."""
    minutes = [instant // MINUTE_MS for instant in carnets.ts]
    sortie: list[float] = []
    for rang, minute in enumerate(minutes):
        passe = bisect.bisect_left(minutes, minute - recul_min, 0, rang)
        if passe >= rang or minutes[passe] != minute - recul_min:
            sortie.append(float("nan"))
            continue
        avant = _milieu(carnets, passe)
        sortie.append((_milieu(carnets, rang) - avant) / avant * 1e4)
    return sortie


def declencheurs_du_prix_seul(carnets: base.CarnetsCompacts) -> list[tuple[int, float]]:
    """(rang de la cotation, mouvement en pb) pour chaque mouvement de cinq minutes d'au moins le premier seuil."""
    seuil = min(PROTOCOLE["seuils_pb"])
    return [(rang, mouvement) for rang, mouvement in enumerate(mouvements_recents(carnets)) if abs(mouvement) >= seuil]


def declencheur_d_un_signal(carnets: base.CarnetsCompacts, signal: Mapping[str, Any]) -> tuple[int, float] | None:
    """Aux instants des leaders : (rang de la premiere cotation au moins 60 s apres notre reception, mouvement depuis
    la derniere cotation d'avant la salve), ou ``None`` si le mouvement n'atteint pas le premier seuil ou ne se lit pas."""
    retard = int(PROTOCOLE["retard_max_des_cotations_ms"])
    debut_de_salve = int(signal.get("dernier_debut_ms", signal.get("premier_fill_ms", 0)))
    avant = bisect.bisect_right(carnets.ts, debut_de_salve) - 1
    if avant < 0 or debut_de_salve - carnets.ts[avant] > retard:
        return None
    cible = int(signal["signal_ms"]) + int(PROTOCOLE["delai_de_copie_ms"])
    rang = bisect.bisect_left(carnets.ts, cible)
    if rang >= len(carnets) or carnets.ts[rang] - cible > retard or rang <= avant:
        return None
    reference = _milieu(carnets, avant)
    mouvement = (_milieu(carnets, rang) - reference) / reference * 1e4
    return (rang, mouvement) if abs(mouvement) >= min(PROTOCOLE["seuils_pb"]) else None


def trades_apres_mouvement(coin: str, carnets: base.CarnetsCompacts, *, declencheurs: Sequence[tuple[int, float]],
                           frais_pb: float) -> list[dict[str, Any]]:
    """Une ligne par (declencheur, duree) mesurable. On entre a la cotation SUIVANTE, contre le mouvement ;
    ``net_suivi_pb`` est le net du RETOUR, ``net_inverse_pb`` celui de l'ELAN (memes couts)."""
    retard = int(PROTOCOLE["retard_max_des_cotations_ms"])
    lignes: list[dict[str, Any]] = []
    ts, n = carnets.ts, len(carnets)
    for rang, mouvement in declencheurs:
        entree = rang + 1
        if entree >= n or ts[entree] - ts[rang] > retard:
            continue
        milieu_entree = _milieu(carnets, entree)
        ecart_entree = (carnets.ask[entree] - carnets.bid[entree]) / milieu_entree * 1e4
        if not ecart_entree <= PROTOCOLE["ecart_max_a_l_entree_pb"]:
            continue
        sens = -1.0 if mouvement > 0 else 1.0
        for duree_s in PROTOCOLE["horizons_s"]:
            cible = ts[entree] + int(duree_s) * 1000
            sortie = bisect.bisect_left(ts, cible)
            if sortie >= n or ts[sortie] - cible > retard:
                continue
            milieu_sortie = _milieu(carnets, sortie)
            gain = sens * (milieu_sortie - milieu_entree) / milieu_entree * 1e4
            ecart = ecart_entree / 2.0 + (carnets.ask[sortie] - carnets.bid[sortie]) / 2.0 / milieu_sortie * 1e4
            cout = ecart + float(frais_pb)
            lignes.append({
                "coin": coin, "duree_s": int(duree_s), "entree_ms": int(ts[entree]), "jour": base._jour(int(ts[entree])),
                "mouvement_recent_pb": float(mouvement), "mouvement_pb": gain, "ecart_pb": ecart,
                "frais_pb": float(frais_pb), "net_suivi_pb": gain - cout, "net_inverse_pb": -gain - cout,
            })
    return lignes


def classes(ligne: Mapping[str, Any]) -> list[str]:
    """Classes emboitees, comme la mesure d'origine : au moins 10 pb ; parmi elles, au moins 20 pb."""
    ampleur = abs(float(ligne["mouvement_recent_pb"]))
    return [f"AU_MOINS_{int(seuil)}_PB" for seuil in PROTOCOLE["seuils_pb"] if ampleur >= seuil]


def _geste_pre_enregistrer(espace: Path) -> int:
    table, signaux = espace / frais.TABLE_DES_FRAIS, espace / frais.SIGNAUX
    if not table.is_file() or not signaux.is_file():
        print("[REFUS] la table des frais et les signaux doivent exister (tools/marches_frais_reduits.py --lire).")
        return 2
    contenu = {"schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "protocole": PROTOCOLE,
               "table_des_frais_sha256": json.loads(table.read_text(encoding="utf-8"))["empreinte_sha256"],
               "signaux_sha256": frais._sha_du_fichier(signaux), "paper_read_only": True, "real_execution": False,
               "ce_qui_a_ete_vu_avant": "le resultat de la mesure des signaux de leaders sur ces marches (0 case sur "
                                        "24, mouvement moyen +0,1 pb apres le signal, cout 2,7 pb) et la mesure "
                                        "d'origine sur les cryptos ; aucun prix conditionne a un mouvement recent sur "
                                        "ces marches"}
    contenu["empreinte_sha256"] = base._empreinte(contenu)
    try:
        frais._ecrire_une_fois(espace / PRE, contenu)
    except FileExistsError:
        print(f"[REFUS] deja pre-enregistre : {espace / PRE} (un protocole ne se reecrit jamais).")
        return 2
    print(f"  protocole ecrit a {contenu['ecrit_a']} | empreinte {contenu['empreinte_sha256']}")
    return 0


def _geste_mesurer(racine: Path, espace: Path, dire) -> int:
    try:
        pre = json.loads((espace / PRE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("[REFUS] pas de protocole ecrit d'avance (geste --pre-enregistrer).")
        return 2
    if pre["protocole"] != PROTOCOLE:
        print("[REFUS] le protocole du code n'est plus celui du pre-enregistrement.")
        return 2
    sortie = espace / RESULTAT
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    contenu_table = json.loads((espace / frais.TABLE_DES_FRAIS).read_text(encoding="utf-8"))
    if contenu_table["empreinte_sha256"] != pre["table_des_frais_sha256"] \
            or frais._sha_du_fichier(espace / frais.SIGNAUX) != pre["signaux_sha256"]:
        print("[REFUS] la table des frais ou les signaux ne sont plus ceux du pre-enregistrement.")
        return 2
    debut = time.time()
    table = contenu_table["table"]
    reduits = {coin for coin, ligne in table.items() if ligne["reduit"]}
    jours = PROTOCOLE["decouverte_jours_utc"] + PROTOCOLE["confirmation_jours_utc"]
    debut_ms = frais.debut_du_jour_ms(jours[0]) - 10 * MINUTE_MS
    fin_ms = frais.debut_du_jour_ms(jours[-1]) + frais.JOUR_MS + (max(PROTOCOLE["horizons_s"]) + 600) * 1000
    compacts = frais.cotations(frais.lire_les_cotations(racine, reduits, debut_ms, fin_ms, dire))
    dire(f"cotations : {sum(len(c) for c in compacts.values()):,} minutes sur {len(compacts)} marches")
    noms_des_classes = [f"AU_MOINS_{int(seuil)}_PB" for seuil in PROTOCOLE["seuils_pb"]]
    cumuls = {(population, duree, classe): frais.Cumul(int(duree) * 1000) for population in PROTOCOLE["populations"]
              for duree in PROTOCOLE["horizons_s"] for classe in noms_des_classes}
    comptes: Counter[str] = Counter()

    with gzip.open(espace / (LIGNES + ".partial"), "wt", encoding="utf-8", newline="\n") as flux:
        def ranger(population: str, lignes: list[dict[str, Any]]) -> None:
            for ligne in lignes:
                comptes[f"{population}/LIGNES"] += 1
                for classe in classes(ligne):
                    cumuls[(population, ligne["duree_s"], classe)].ajouter(ligne)
                flux.write(json.dumps({"population": population, **ligne}, ensure_ascii=False, sort_keys=True) + "\n")

        for coin in sorted(compacts):
            declencheurs = declencheurs_du_prix_seul(compacts[coin])
            comptes["PRIX_SEUL/DECLENCHEURS"] += len(declencheurs)
            ranger("PRIX_SEUL", trades_apres_mouvement(coin, compacts[coin], declencheurs=declencheurs,
                                                       frais_pb=frais.frais_aller_retour_pb(coin, table)))
        dire(f"prix seul : {comptes['PRIX_SEUL/DECLENCHEURS']:,} declencheurs, {comptes['PRIX_SEUL/LIGNES']:,} lignes")
        vide = base.CarnetsCompacts()
        for signal in frais._signaux(espace / frais.SIGNAUX):
            coin = signal["coin"]
            if coin not in reduits:
                continue
            comptes["INSTANTS_DES_LEADERS/SIGNAUX"] += 1
            carnets = compacts.get(coin, vide)
            declencheur = declencheur_d_un_signal(carnets, signal)
            if declencheur is None:
                continue
            comptes["INSTANTS_DES_LEADERS/DECLENCHEURS"] += 1
            ranger("INSTANTS_DES_LEADERS", trades_apres_mouvement(coin, carnets, declencheurs=[declencheur],
                                                                  frais_pb=frais.frais_aller_retour_pb(coin, table)))
        dire(f"instants des leaders : {comptes['INSTANTS_DES_LEADERS/DECLENCHEURS']:,} declencheurs, "
             f"{comptes['INSTANTS_DES_LEADERS/LIGNES']:,} lignes")
    if not comptes["PRIX_SEUL/LIGNES"] and not comptes["INSTANTS_DES_LEADERS/LIGNES"]:
        (espace / (LIGNES + ".partial")).unlink()
        print(f"[RIEN A MESURER] aucun trade mesurable : rien n'est ecrit. Comptes : {dict(comptes)}")
        return 3
    (espace / (LIGNES + ".partial")).replace(espace / LIGNES)
    resultat: dict[str, Any] = {
        "schema": SCHEMA, "pre_enregistrement_sha256": pre["empreinte_sha256"], "marches_a_frais_reduits": len(reduits),
        "comptes": dict(comptes), "populations": {}, "cases_retenues": [], "tests": 0,
        "paper_read_only": True, "real_execution": False,
    }
    for population in PROTOCOLE["populations"]:
        bloc: dict[str, Any] = {}
        for duree in PROTOCOLE["horizons_s"]:
            for classe in noms_des_classes:
                resume = cumuls[(population, duree, classe)].resume()
                bloc[f"{duree}/{classe}"] = resume
                for cle, nom in (("suivi", "RETOUR"), ("inverse", "ELAN")):
                    resultat["tests"] += 1
                    if resume[f"verdict_{cle}"] == "A_GELER_POUR_UN_TEST_EN_AVANT":
                        resultat["cases_retenues"].append({"population": population, "duree_s": duree, "classe": classe, "sens": nom})
        resultat["populations"][population] = bloc
    resultat["conclusion"] = "CASES_A_GELER" if resultat["cases_retenues"] else "AUCUNE_CASE"
    resultat["ecrit_a"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    resultat["duree_s"] = round(time.time() - debut, 1)
    frais._ecrire_une_fois(sortie, resultat)
    print(f"  comptes : {dict(comptes)}")
    for population, bloc in resultat["populations"].items():
        print(f"  --- {population} ---")
        for nom, r in bloc.items():
            d, k = r["decouverte"], r["confirmation"]
            if not d["signaux"]:
                print(f"    {nom:<22} aucun trade mesurable")
                continue
            s, i, ks, ki = d["suivi"], d["inverse"], k["suivi"], k["inverse"]
            suite = "-" if ks["moyenne"] is None else (
                f"retour {ks['moyenne']:+.1f} [{ks['bas']:+.1f} ; {ks['haut']:+.1f}] / elan {ki['moyenne']:+.1f} "
                f"[{ki['bas']:+.1f} ; {ki['haut']:+.1f}] ({ks['n']} grappes)")
            print(f"    {nom:<22} {s['n']:>6} grappes, {d['signaux']:>7} trades | brut du retour {d['mouvement_moyen_pb']:+5.1f} pb, "
                  f"ecart {d['ecart_moyen_pb']:.1f}, frais {d['frais_moyens_pb']:.1f} | retour {s['moyenne']:+5.1f} "
                  f"[{s['bas']:+.1f} ; {s['haut']:+.1f}] | elan {i['moyenne']:+5.1f} [{i['bas']:+.1f} ; {i['haut']:+.1f}] | "
                  f"confirmation : {suite} | {r['verdict_suivi']} / {r['verdict_inverse']}")
    print(f"  conclusion : {resultat['conclusion']} {resultat['cases_retenues'] or ''} ({resultat['tests']} tests)")
    print(f"  ecrit : {sortie}")
    return 0


def _geste_pre_enregistrer_seances(espace: Path) -> int:
    lignes = espace / LIGNES
    if not lignes.is_file():
        print("[REFUS] les lignes de la mesure du retour doivent exister (geste --mesurer).")
        return 2
    contenu = {"schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "protocole": PROTOCOLE_SEANCES,
               "lignes_sha256": frais._sha_du_fichier(lignes), "paper_read_only": True, "real_execution": False,
               "ce_qui_a_ete_vu_avant": "le resultat d'ensemble du retour apres un mouvement (toutes seances "
                                        "confondues), la borne haute du dollar passif et son epreuve en fin de file ; "
                                        "aucune de ces mesures n'a ete lue par seance"}
    contenu["empreinte_sha256"] = base._empreinte(contenu)
    try:
        frais._ecrire_une_fois(espace / PRE_SEANCES, contenu)
    except FileExistsError:
        print(f"[REFUS] deja pre-enregistre : {espace / PRE_SEANCES} (un protocole ne se reecrit jamais).")
        return 2
    print(f"  protocole ecrit a {contenu['ecrit_a']} | empreinte {contenu['empreinte_sha256']}")
    return 0


def _geste_mesurer_seances(espace: Path) -> int:
    try:
        pre = json.loads((espace / PRE_SEANCES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("[REFUS] pas de protocole ecrit d'avance (geste --pre-enregistrer-seances).")
        return 2
    if pre["protocole"] != PROTOCOLE_SEANCES:
        print("[REFUS] le protocole du code n'est plus celui du pre-enregistrement.")
        return 2
    sortie = espace / RESULTAT_SEANCES
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    if frais._sha_du_fichier(espace / LIGNES) != pre["lignes_sha256"]:
        print("[REFUS] les lignes ne sont plus celles du pre-enregistrement.")
        return 2
    noms_des_classes = [f"AU_MOINS_{int(seuil)}_PB" for seuil in PROTOCOLE_SEANCES["seuils_pb"]]
    cumuls = {(population, nom, duree, classe): frais.Cumul(int(duree) * 1000)
              for population in PROTOCOLE_SEANCES["populations"] for nom in PROTOCOLE_SEANCES["seances"]
              for duree in PROTOCOLE_SEANCES["horizons_s"] for classe in noms_des_classes}
    lues = 0
    for ligne in frais._signaux(espace / LIGNES):
        lues += 1
        for classe in classes(ligne):
            cumuls[(ligne["population"], seance(ligne), int(ligne["duree_s"]), classe)].ajouter(ligne)
    resultat: dict[str, Any] = {
        "schema": SCHEMA, "pre_enregistrement_sha256": pre["empreinte_sha256"], "lignes_lues": lues, "populations": {},
        "cases_retenues": [], "tests": 0, "nature": PROTOCOLE_SEANCES["nature"], "paper_read_only": True,
        "real_execution": False,
    }
    for population in PROTOCOLE_SEANCES["populations"]:
        bloc: dict[str, Any] = {}
        for nom in PROTOCOLE_SEANCES["seances"]:
            for duree in PROTOCOLE_SEANCES["horizons_s"]:
                for classe in noms_des_classes:
                    resume = cumuls[(population, nom, duree, classe)].resume()
                    del resume["verdict_inverse"]                         # seul le RETOUR est juge ici
                    bloc[f"{nom}/{duree}/{classe}"] = resume
                    resultat["tests"] += 1
                    if resume["verdict_suivi"] == "A_GELER_POUR_UN_TEST_EN_AVANT":
                        resultat["cases_retenues"].append({"population": population, "seance": nom, "duree_s": duree, "classe": classe})
        resultat["populations"][population] = bloc
    resultat["conclusion"] = "CASES_A_GELER" if resultat["cases_retenues"] else "AUCUNE_CASE"
    resultat["ecrit_a"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    frais._ecrire_une_fois(sortie, resultat)
    print(f"  lignes lues : {lues:,}")
    for population, bloc in resultat["populations"].items():
        print(f"  --- {population} ---")
        for nom, r in bloc.items():
            d, k = r["decouverte"], r["confirmation"]
            if not d["signaux"]:
                print(f"    {nom:<34} aucun trade")
                continue
            s, ks = d["suivi"], k["suivi"]
            suite = "-" if ks["moyenne"] is None else f"{ks['moyenne']:+.1f} [{ks['bas']:+.1f} ; {ks['haut']:+.1f}] ({ks['n']} grappes)"
            print(f"    {nom:<34} {s['n']:>6} grappes, {d['signaux']:>7} trades | brut {d['mouvement_moyen_pb']:+5.1f} pb, ecart "
                  f"{d['ecart_moyen_pb']:.1f} | net du retour {s['moyenne']:+5.1f} [{s['bas']:+.1f} ; {s['haut']:+.1f}] | "
                  f"confirmation : {suite} | {r['verdict_suivi']}")
    print(f"  conclusion : {resultat['conclusion']} {resultat['cases_retenues'] or ''} ({resultat['tests']} tests)")
    print(f"  ecrit : {sortie}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Retour apres un mouvement rapide, marches a frais reduits. PAPER, lecture seule.")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--mesurer", action="store_true")
    geste.add_argument("--pre-enregistrer-seances", action="store_true", help="relecture par seance : le protocole")
    geste.add_argument("--mesurer-seances", action="store_true", help="relecture par seance des lignes deja mesurees")
    ap.add_argument("--root", type=Path, default=RACINE)
    ap.add_argument("--espace", type=Path, default=None, help="dossier des ecritures (defaut : celui des marches a frais reduits)")
    a = ap.parse_args(argv)
    racine = a.root.resolve()
    espace = (a.espace or racine / frais.ESPACE).resolve()
    dire = lambda message: print(f"  {time.strftime('%H:%M:%S')} {message}", flush=True)   # noqa: E731
    print("=== RETOUR APRES UN MOUVEMENT RAPIDE - PAPER / LECTURE SEULE ===", flush=True)
    if a.pre_enregistrer_seances:
        return _geste_pre_enregistrer_seances(espace)
    if a.mesurer_seances:
        return _geste_mesurer_seances(espace)
    if a.pre_enregistrer:
        return _geste_pre_enregistrer(espace)
    return _geste_mesurer(racine, espace, dire)


if __name__ == "__main__":
    raise SystemExit(main())
