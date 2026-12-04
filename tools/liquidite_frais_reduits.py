"""Etre celui d'en face : que gagne le dollar PASSIF sur les marches a frais reduits ? (2/12/2026). PAPER, lecture seule.

POURQUOI. Deux mesures du 2/12/2026 sur les contrats d'actions, d'indices et de matieres premieres en mode « growth » :
copier les leaders n'y gagne rien (``tools/marches_frais_reduits.py``), et le prix revient bien apres un mouvement
rapide, de 1 a 6,6 points de base (pb), mais ce retour vaut a peu pres le cout d'un ordre au marche
(``tools/retour_apres_mouvement.py``). Un retour de quelques pb ne se capte pas en traversant l'ecart : il se capte
en etant celui d'en face. La mesure du 29/11 (``tools/marquage_passif.py``) concluait « le dollar passif moyen perd
1,9 pb a 5 minutes », en retirant 1,5 pb de frais sur TOUS les marches. Sur ces marches-ci un ordre passif coute
0,3 pb : la question n'a jamais ete posee aux bons frais.

CE QUI EST MESURE. Pour chaque minute et chaque marche a frais reduits (transactions du magasin de flux) :
  * le vendeur passif a vendu au prix moyen paye par les acheteurs agressifs de la minute ; l'acheteur passif a achete
    au prix moyen recu par les vendeurs agressifs ;
  * sa valeur se lit a la vraie cotation (magasin de barres) situee 5, 30 ou 60 minutes apres la FIN de la minute ;
  * deux sorties : au marche (il traite au prix vendeur ou acheteur et paie les frais du preneur) -- c'est le chiffre
    de DECISION, le seul realisable a coup sur ; en passif (suppose servi au milieu de fourchette) -- optimiste, pour
    information.
Trois classes : toutes les minutes ; le seul cote qui s'oppose a un mouvement d'au moins 10 pb (puis 20) DEJA VU a la
fin de la minute precedente. Trois classes x trois durees = 9 tests.

LIMITE ECRITE AVANT LA MESURE. C'est le gain du dollar passif MOYEN de la minute. Un petit ordre arrive en fin de file
est servi plus souvent quand le prix part contre lui : le chiffre est une BORNE HAUTE. S'il est negatif, fournir la
liquidite sur ces marches est clos ; s'il est positif, RIEN ne se gele : il reste a simuler la file d'attente avant
d'y croire. Lecture seule : aucun ordre, aucune cle, aucune ecriture dans le coffre.
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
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

from hl_observer.datasets.flux_compresse import cle_d_origine  # noqa: E402

SCHEMA = "hypersmart.liquidite_frais_reduits.v1"
PRE = "LIQUIDITE_FRAIS_REDUITS_PREENREGISTREMENT.json"
RESULTAT = "LIQUIDITE_FRAIS_REDUITS_RESULTAT.json"
MAGASIN_FLUX = Path("runtime") / "coffre_certifie" / "derives" / "magasin_barres" / "flux"   # 4/12 : dans le coffre
MINUTE_MS = 60_000

#: Tout ce qui pourrait se choisir apres coup. Verrouille par ``tests/test_liquidite_frais_reduits.py``.
PROTOCOLE: dict[str, Any] = {
    "origine": "tools/marquage_passif.py du 29/11/2026 (1,5 pb de frais retires partout : -1,9 pb a 5 minutes) ; "
               "tools/retour_apres_mouvement.py du 2/12/2026 (retour de 1 a 6,6 pb, egal au cout d'un ordre au marche)",
    "marches": "contrats deployes par des tiers dont le multiplicateur de frais mesure est au plus 0,25 (table des "
               "frais de tools/marches_frais_reduits.py)",
    "horizons_min": [5, 30, 60], "recul_min": 5, "seuils_pb": [10.0, 20.0],
    "classes": ["TOUS", "APRES_UN_MOUVEMENT_DE_10_PB", "APRES_UN_MOUVEMENT_DE_20_PB"],
    "dollars_min_par_minute": 1_000.0, "ecart_max_avant_pb": 3.0, "retard_max_des_cotations_ms": 120_000,
    "frais_passif_de_base_pb": 1.5, "frais_preneur_de_base_pb": 4.5,
    "decision": "net_sortie_au_marche_pb",
    "decouverte_jours_utc": frais.PROTOCOLE["decouverte_jours_utc"],
    "confirmation_jours_utc": frais.PROTOCOLE["confirmation_jours_utc"],
    "regle": frais.PROTOCOLE["regle"],
    "lecture_de_la_regle": "3 classes x 3 durees = 9 tests, sur le net avec sortie au marche. Une case est une BORNE "
                           "HAUTE POSITIVE si, sur les jours de decouverte, elle compte au moins 100 grappes (marche, "
                           "fenetre de la duree) et que la borne basse a 99 % du net moyen est positive, PUIS si, sur "
                           "les jours de confirmation, elle compte au moins 50 grappes et que la borne basse a 95 % "
                           "est positive. Une borne haute positive ne se gele pas : elle justifie de construire un "
                           "simulateur de file d'attente.",
    "prix": "prix d'entree = dollars / quantite des transactions agressives de la minute (magasin de flux) ; valeur a "
            "la premiere cotation de fin de minute notee au moins la duree apres la FIN de la minute (au plus 120 s de "
            "retard) ; il faut une cotation a la minute precedente, d'ecart au plus 3 pb, et au moins 1 000 USD "
            "traites de ce cote dans la minute ; le mouvement « deja vu » se lit entre la cotation de la minute "
            "precedente et celle d'exactement cinq minutes plus tot",
}


def valeurs_du_dollar_passif(coin: str, minutes: Sequence[Sequence[float]], carnets: base.CarnetsCompacts, *,
                             multiplicateur: float) -> list[dict[str, Any]]:
    """Une ligne par (minute, cote passif, duree) mesurable. ``minutes`` = (minute, dollars achetes par les agressifs,
    quantite, dollars vendus par les agressifs, quantite)."""
    retard = int(PROTOCOLE["retard_max_des_cotations_ms"])
    passif = float(PROTOCOLE["frais_passif_de_base_pb"]) * float(multiplicateur)
    preneur = float(PROTOCOLE["frais_preneur_de_base_pb"]) * float(multiplicateur)
    minimum = float(PROTOCOLE["dollars_min_par_minute"])
    ts, bid, ask, n = carnets.ts, carnets.bid, carnets.ask, len(carnets)
    minutes_cotees = [instant // MINUTE_MS for instant in ts]

    def rang_de(minute: int) -> int:
        rang = bisect.bisect_left(minutes_cotees, minute)
        return rang if rang < n and minutes_cotees[rang] == minute else -1

    lignes: list[dict[str, Any]] = []
    for minute, achat_usd, achat_qte, vente_usd, vente_qte in minutes:
        minute = int(minute)
        avant = rang_de(minute - 1)
        if avant < 0:
            continue
        milieu_avant = (bid[avant] + ask[avant]) / 2.0
        if not (ask[avant] - bid[avant]) / milieu_avant * 1e4 <= PROTOCOLE["ecart_max_avant_pb"]:
            continue
        plus_tot = rang_de(minute - 1 - int(PROTOCOLE["recul_min"]))
        mouvement = math.nan
        if plus_tot >= 0:
            milieu_plus_tot = (bid[plus_tot] + ask[plus_tot]) / 2.0
            mouvement = (milieu_avant - milieu_plus_tot) / milieu_plus_tot * 1e4
        fin_ms = (minute + 1) * MINUTE_MS
        cotes = []
        if achat_usd >= minimum and achat_qte > 0:
            cotes.append(("VENDEUR_PASSIF", achat_usd / achat_qte, achat_usd))
        if vente_usd >= minimum and vente_qte > 0:
            cotes.append(("ACHETEUR_PASSIF", vente_usd / vente_qte, vente_usd))
        if not cotes:
            continue
        for duree_min in PROTOCOLE["horizons_min"]:
            cible = fin_ms + int(duree_min) * MINUTE_MS
            sortie = bisect.bisect_left(ts, cible)
            if sortie >= n or ts[sortie] - cible > retard:
                continue
            milieu = (bid[sortie] + ask[sortie]) / 2.0
            for cote, prix, usd in cotes:
                if cote == "VENDEUR_PASSIF":
                    valeur = (prix - milieu) / milieu * 1e4
                    au_marche = (prix - ask[sortie]) / ask[sortie] * 1e4
                else:
                    valeur = (milieu - prix) / prix * 1e4
                    au_marche = (bid[sortie] - prix) / prix * 1e4
                lignes.append({
                    "coin": coin, "cote": cote, "duree_min": int(duree_min), "fin_ms": fin_ms, "jour": base._jour(fin_ms),
                    "usd": float(usd), "mouvement_avant_pb": mouvement, "valeur_pb": valeur,
                    "net_sortie_passive_pb": valeur - 2.0 * passif, "net_sortie_au_marche_pb": au_marche - passif - preneur,
                })
    return lignes


def classes(ligne: Mapping[str, Any]) -> list[str]:
    """``TOUS`` ; et, si ce cote s'oppose a un mouvement deja vu d'au moins 10 pb (puis 20), les classes emboitees."""
    sortie = ["TOUS"]
    mouvement = float(ligne["mouvement_avant_pb"])
    if math.isnan(mouvement):
        return sortie
    oppose = mouvement if ligne["cote"] == "VENDEUR_PASSIF" else -mouvement      # le vendeur s'oppose a une hausse
    for seuil in PROTOCOLE["seuils_pb"]:
        if oppose >= seuil:
            sortie.append(f"APRES_UN_MOUVEMENT_DE_{int(seuil)}_PB")
    return sortie


class CumulPassif:
    """Ce qu'il faut garder d'une case (classe, duree) : une somme par grappe (marche, fenetre de la duree) et quelques
    totaux, pour chacune des deux periodes."""

    def __init__(self, duree_min: int) -> None:
        self.fenetre_ms = int(duree_min) * MINUTE_MS
        self._jours = {"decouverte": frozenset(PROTOCOLE["decouverte_jours_utc"]),
                       "confirmation": frozenset(PROTOCOLE["confirmation_jours_utc"])}
        self._periodes: dict[str, dict[str, Any]] = {
            nom: {"grappes": {}, "observations": 0, "valeur": 0.0, "usd": 0.0, "usd_x_marche": 0.0,
                  "jours": set(), "marches": set()} for nom in self._jours}

    def ajouter(self, ligne: Mapping[str, Any]) -> None:
        for nom, jours in self._jours.items():
            if ligne["jour"] not in jours:
                continue
            periode = self._periodes[nom]
            somme = periode["grappes"].setdefault((ligne["coin"], int(ligne["fin_ms"]) // self.fenetre_ms), [0.0, 0.0, 0.0])
            somme[0] += ligne["net_sortie_au_marche_pb"]
            somme[1] += ligne["net_sortie_passive_pb"]
            somme[2] += 1.0
            periode["observations"] += 1
            periode["valeur"] += ligne["valeur_pb"]
            periode["usd"] += ligne["usd"]
            periode["usd_x_marche"] += ligne["usd"] * ligne["net_sortie_au_marche_pb"]
            periode["jours"].add(ligne["jour"])
            periode["marches"].add(ligne["coin"])
            return

    def resume(self) -> dict[str, Any]:
        regle = PROTOCOLE["regle"]
        niveaux = {"decouverte": regle["niveau_decouverte"], "confirmation": regle["niveau_confirmation"]}
        sortie: dict[str, Any] = {}
        for nom, periode in self._periodes.items():
            n = periode["observations"]
            options = {"niveau": niveaux[nom], "tirages": regle["tirages"], "graine": regle["graine"]}
            sortie[nom] = {
                "observations": n, "grappes": len(periode["grappes"]), "jours": len(periode["jours"]),
                "marches": len(periode["marches"]), "valeur_moyenne_pb": periode["valeur"] / n if n else None,
                "net_sortie_au_marche": base.intervalle([s[0] / s[2] for s in periode["grappes"].values()], **options),
                "net_sortie_passive": base.intervalle([s[1] / s[2] for s in periode["grappes"].values()], **options),
                "net_sortie_au_marche_pondere_par_les_dollars_pb": periode["usd_x_marche"] / periode["usd"] if periode["usd"] else None,
            }
        verdict = frais.juger(sortie["decouverte"]["net_sortie_au_marche"], sortie["confirmation"]["net_sortie_au_marche"])
        sortie["verdict"] = "BORNE_HAUTE_POSITIVE" if verdict == "A_GELER_POUR_UN_TEST_EN_AVANT" else verdict
        return sortie


def lire_le_flux(racine: Path, coins: set[str], debut_ms: int, fin_ms: int, dire) -> dict[str, list[tuple[float, ...]]]:
    """Les barres de flux du magasin (transactions par minute et par cote agressif) des marches demandes. Une minute
    a cheval sur deux shards est additionnee."""
    import numpy as np

    shards = [s for s in frais._index(racine) if s.get("famille") == "trades_marche" and int(s.get("ts_max_ms") or 0) >= debut_ms
              and int(s.get("ts_min_ms") or 0) <= fin_ms]
    par_coin: dict[str, dict[int, list[float]]] = {}
    manquants = 0
    for shard in sorted(shards, key=lambda s: s["shard"]):
        fichier = racine / MAGASIN_FLUX / f"{cle_d_origine(shard)}.npz"   # 4/12 : clé stable après zstd
        if not fichier.is_file():
            manquants += 1
            continue
        with np.load(fichier, allow_pickle=False) as z:
            if not z["minute"].size or "achat_qte" not in z.files:
                continue
            noms = z["coins"].tolist()
            voulus = [i for i, nom in enumerate(noms) if nom in coins]
            if not voulus:
                continue
            garde = np.isin(z["coin"], voulus) & (z["minute"] >= debut_ms // MINUTE_MS) & (z["minute"] <= fin_ms // MINUTE_MS)
            for code, minute, au, aq, vu, vq in zip(z["coin"][garde].tolist(), z["minute"][garde].tolist(),
                                                    z["achat_usd"][garde].tolist(), z["achat_qte"][garde].tolist(),
                                                    z["vente_usd"][garde].tolist(), z["vente_qte"][garde].tolist(), strict=True):
                somme = par_coin.setdefault(noms[code], {}).setdefault(int(minute), [0.0, 0.0, 0.0, 0.0])
                somme[0] += au
                somme[1] += aq
                somme[2] += vu
                somme[3] += vq
    dire(f"flux : {sum(len(m) for m in par_coin.values()):,} minutes traitees sur {len(par_coin)} marches "
         f"({len(shards) - manquants} fichiers lus, {manquants} absents du magasin)")
    return {coin: sorted((minute, *somme) for minute, somme in minutes.items()) for coin, minutes in par_coin.items()}


def _geste_pre_enregistrer(espace: Path) -> int:
    table = espace / frais.TABLE_DES_FRAIS
    if not table.is_file():
        print("[REFUS] la table des frais doit exister (tools/marches_frais_reduits.py --lire).")
        return 2
    contenu = {"schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "protocole": PROTOCOLE,
               "table_des_frais_sha256": json.loads(table.read_text(encoding="utf-8"))["empreinte_sha256"],
               "paper_read_only": True, "real_execution": False,
               "ce_qui_a_ete_vu_avant": "les deux mesures du 2/12/2026 sur ces marches (signaux de leaders : 0 case sur "
                                        "24 ; retour apres un mouvement : 0 case sur 24, brut de +1 a +6,6 pb) et le "
                                        "resultat du 29/11 tous marches confondus a 1,5 pb de frais ; aucun gain d'ordre "
                                        "passif calcule sur ces marches aux frais de 0,3 pb"}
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
    if contenu_table["empreinte_sha256"] != pre["table_des_frais_sha256"]:
        print("[REFUS] la table des frais n'est plus celle du pre-enregistrement.")
        return 2
    debut = time.time()
    table = contenu_table["table"]
    reduits = {coin for coin, ligne in table.items() if ligne["reduit"]}
    jours = PROTOCOLE["decouverte_jours_utc"] + PROTOCOLE["confirmation_jours_utc"]
    debut_ms = frais.debut_du_jour_ms(jours[0]) - 10 * MINUTE_MS
    fin_jours_ms = frais.debut_du_jour_ms(jours[-1]) + frais.JOUR_MS
    fin_ms = fin_jours_ms + (max(PROTOCOLE["horizons_min"]) + 10) * MINUTE_MS
    compacts = frais.cotations(frais.lire_les_cotations(racine, reduits, debut_ms, fin_ms, dire))
    dire(f"cotations : {sum(len(c) for c in compacts.values()):,} minutes sur {len(compacts)} marches")
    flux = lire_le_flux(racine, reduits, debut_ms, fin_jours_ms, dire)
    cumuls = {(duree, classe): CumulPassif(duree) for duree in PROTOCOLE["horizons_min"] for classe in PROTOCOLE["classes"]}
    comptes: Counter[str] = Counter()
    vide = base.CarnetsCompacts()
    for coin in sorted(flux):
        comptes["MINUTES_TRAITEES"] += len(flux[coin])
        for ligne in valeurs_du_dollar_passif(coin, flux[coin], compacts.get(coin, vide),
                                              multiplicateur=float(table[coin]["multiplicateur"])):
            comptes["OBSERVATIONS"] += 1
            for classe in classes(ligne):
                cumuls[(ligne["duree_min"], classe)].ajouter(ligne)
    if not comptes["OBSERVATIONS"]:
        print(f"[RIEN A MESURER] aucune observation mesurable : rien n'est ecrit. Comptes : {dict(comptes)}")
        return 3
    resultat: dict[str, Any] = {
        "schema": SCHEMA, "pre_enregistrement_sha256": pre["empreinte_sha256"], "marches_a_frais_reduits": len(reduits),
        "comptes": dict(comptes), "horizons": {}, "bornes_hautes_positives": [], "tests": 0,
        "limite": "gain du dollar passif MOYEN de la minute : borne haute pour un petit ordre en fin de file",
        "paper_read_only": True, "real_execution": False,
    }
    for duree in PROTOCOLE["horizons_min"]:
        bloc: dict[str, Any] = {}
        for classe in PROTOCOLE["classes"]:
            resume = cumuls[(duree, classe)].resume()
            bloc[classe] = resume
            resultat["tests"] += 1
            if resume["verdict"] == "BORNE_HAUTE_POSITIVE":
                resultat["bornes_hautes_positives"].append({"duree_min": duree, "classe": classe})
        resultat["horizons"][str(duree)] = bloc
    resultat["conclusion"] = "BORNE_HAUTE_POSITIVE" if resultat["bornes_hautes_positives"] else "AUCUNE_BORNE_HAUTE_POSITIVE"
    resultat["ecrit_a"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    resultat["duree_s"] = round(time.time() - debut, 1)
    frais._ecrire_une_fois(sortie, resultat)
    print(f"  comptes : {dict(comptes)}")
    for duree, bloc in resultat["horizons"].items():
        print(f"  --- {duree} min ---")
        for classe, r in bloc.items():
            d, k = r["decouverte"], r["confirmation"]
            if not d["observations"]:
                print(f"    {classe:<28} aucune observation")
                continue
            m, p, km, kp = d["net_sortie_au_marche"], d["net_sortie_passive"], k["net_sortie_au_marche"], k["net_sortie_passive"]
            suite = "-" if km["moyenne"] is None else (
                f"au marche {km['moyenne']:+.1f} [{km['bas']:+.1f} ; {km['haut']:+.1f}] / passive {kp['moyenne']:+.1f} "
                f"[{kp['bas']:+.1f} ; {kp['haut']:+.1f}] ({km['n']} grappes)")
            print(f"    {classe:<28} {m['n']:>6} grappes, {d['observations']:>7} obs. | valeur {d['valeur_moyenne_pb']:+5.2f} pb | "
                  f"sortie au marche {m['moyenne']:+5.1f} [{m['bas']:+.1f} ; {m['haut']:+.1f}] | sortie passive {p['moyenne']:+5.1f} "
                  f"[{p['bas']:+.1f} ; {p['haut']:+.1f}] | confirmation : {suite} | {r['verdict']}")
    print(f"  conclusion : {resultat['conclusion']} {resultat['bornes_hautes_positives'] or ''} ({resultat['tests']} tests)")
    print(f"  ecrit : {sortie}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Le dollar passif sur les marches a frais reduits. PAPER, lecture seule.")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--mesurer", action="store_true")
    ap.add_argument("--root", type=Path, default=RACINE)
    ap.add_argument("--espace", type=Path, default=None, help="dossier des ecritures (defaut : celui des marches a frais reduits)")
    a = ap.parse_args(argv)
    racine = a.root.resolve()
    espace = (a.espace or racine / frais.ESPACE).resolve()
    dire = lambda message: print(f"  {time.strftime('%H:%M:%S')} {message}", flush=True)   # noqa: E731
    print("=== LE DOLLAR PASSIF SUR LES MARCHES A FRAIS REDUITS - PAPER / LECTURE SEULE ===", flush=True)
    if a.pre_enregistrer:
        return _geste_pre_enregistrer(espace)
    return _geste_mesurer(racine, espace, dire)


if __name__ == "__main__":
    raise SystemExit(main())
