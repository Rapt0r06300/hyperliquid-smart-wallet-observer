"""MESURE : le funding des contrats d'actions, en coupe (3/12/2026). PAPER, lecture seule, recherche isolee.

HYPOTHESE, ECRITE AVANT TOUT RENDEMENT. Sur la bourse « xyz » d'Hyperliquid, les acheteurs de certains contrats
d'actions paient un funding tres eleve (mediane 10,7 % par an le 29/11/2026, 90e centile 172 %). Un portefeuille a
montants egaux -- vendeur des contrats au funding le plus haut, acheteur de ceux au funding le plus bas -- ne parie pas
sur le marche et encaisse l'ecart de funding. La question mesuree : le PRIX reprend-il ce que le funding donne ?
Les frais mesures sur ces marches sont de 2,7 pb l'aller-retour (loi ``frais_des_marches_en_mode_growth``).

CE QUI EST DEJA TRANCHE ET N'EST PAS REFAIT ICI : l'ecart de funding entre deux bourses sur la MEME action (clos le
1/12/2026 : les deux fundings bougent ensemble) ; la derive du week-end sur ces contrats (refutee sur 32 week-ends).

PROTOCOLE (``PROTOCOLE``, verrouille par ``tests/test_funding_transversal.py``, ecrit une fois avant la mesure) :
  * chaque jour a 00 h UTC, le signal d'un contrat = son funding horaire moyen des ``anciennete`` derniers jours ; un
    contrat couvert moins de 20 heures l'un de ces jours, ou sans prix la veille, n'a pas de signal ;
  * vendeur du tiers (ou du cinquieme) au signal le plus haut, acheteur du plus bas, a montants egaux, cinq contrats
    par jambe au moins ; tenue 1 jour, ou 7 jours par sept portefeuilles decales (donc toujours un rendement par jour) ;
  * un jour se compte : prix (marque de fin de veille a marque de fin de jour) + funding (l'acheteur le paie, le
    vendeur le recoit) - frais (2,5 pb par cote sur ce qui change) ;
  * decoupage chronologique : 60 % des jours pour la decouverte (borne basse a 99 % au-dessus de zero, 100 jours au
    moins), les 40 % restants pour la confirmation (borne basse a 95 %, 50 jours au moins) ; intervalles tires par
    blocs de 5 jours ; douze cases, un seul regard.

LIMITES DITES D'AVANCE. Les donnees viennent de CryptoHFTData (source externe au coffre, exploratoire) ; un contrat
retire de la cote avant le 29/11 peut manquer (biais du survivant) ; l'entree se fait au prix de marque de 00 h UTC,
l'ecart acheteur-vendeur n'est compte que dans les 2,5 pb par cote. Une case retenue n'est pas une preuve : seulement
le droit d'ouvrir un suivi en avant sur papier.

    python tools/funding_transversal.py --pre-enregistrer
    python tools/funding_transversal.py --mesurer
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
PANNEAU = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "hip3_funding" / "horaire"
ESPACE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "funding_transversal"
PRE, RESULTAT, LIGNES = ("FUNDING_TRANSVERSAL_PREENREGISTREMENT.json", "FUNDING_TRANSVERSAL_RESULTAT.json",
                         "FUNDING_TRANSVERSAL_LIGNES.jsonl")
SCHEMA = "hypersmart.funding_transversal.v1"

PROTOCOLE: dict[str, Any] = {
    "nom": "FUNDING_TRANSVERSAL_CONTRATS_XYZ",
    "hypothese": "vendre les contrats xyz au funding le plus haut et acheter ceux au funding le plus bas, a montants "
                 "egaux, rapporte plus que cela ne coute (prix + funding - frais)",
    "bourse": "xyz",
    "donnees": "CryptoHFTData, panneau horaire en cache : dernier funding et dernier prix de marque de chaque heure",
    "heures_min_par_jour": 20,
    "contrats_min_par_jambe": 5,
    "anciennetes_jours": (1, 3, 7),
    "fractiles": (3, 5),
    "tenues_jours": (1, 7),
    "cout_par_cote_pb": 2.5,
    "cout_par_cote_prudent_pb": 5.0,
    "part_decouverte": 0.6,
    "regle": {"niveau_decouverte": 0.99, "niveau_confirmation": 0.95, "jours_min_decouverte": 100,
              "jours_min_confirmation": 50, "bloc_jours": 5, "tirages": 10_000, "graine": 20261203},
    "decision": "une case est RETENUE si la borne basse de son net par jour est au-dessus de zero en decouverte (99 %) "
                "PUIS en confirmation (95 %) ; retenue = droit d'ouvrir un suivi en avant sur papier, rien de plus",
}


def cas_du_protocole() -> list[tuple[int, int, int]]:
    """Les douze cases : anciennete du signal x fractile x tenue."""
    return list(itertools.product(PROTOCOLE["anciennetes_jours"], PROTOCOLE["fractiles"], PROTOCOLE["tenues_jours"]))


def nom_du_cas(anciennete: int, fractile: int, tenue: int) -> str:
    return f"A{anciennete}_F{fractile}_T{tenue}"


# ====================================================================================== le calcul (pur)
def signal_du_jour(monde: Mapping[str, Mapping[str, Mapping[str, Any]]], jours: Sequence[str], jour: str, *,
                   anciennete: int, heures_min: int = PROTOCOLE["heures_min_par_jour"]) -> dict[str, float]:
    """Le funding horaire moyen de chaque contrat sur les ``anciennete`` jours d'AVANT ``jour``. Rien du jour meme."""
    rang = list(jours).index(jour)
    if rang < anciennete:
        return {}
    fenetre = jours[rang - anciennete:rang]
    signal: dict[str, float] = {}
    for contrat, etat in monde[fenetre[-1]].items():
        if etat.get("fin") is None:
            continue
        somme = heures = 0.0
        for passe in fenetre:
            couvert = monde[passe].get(contrat)
            if couvert is None or (couvert.get("heures") or 0) < heures_min:
                break
            somme += float(couvert.get("funding") or 0.0)
            heures += float(couvert["heures"])
        else:
            signal[contrat] = somme / heures
    return signal


def cibles(signal: Mapping[str, float], *, fractile: int,
           minimum: int = PROTOCOLE["contrats_min_par_jambe"]) -> dict[str, float]:
    """Acheteur du fractile au funding le plus bas, vendeur du plus haut, a montants egaux (somme nulle, total 1)."""
    classes = sorted(signal, key=lambda contrat: (signal[contrat], contrat))
    par_jambe = len(classes) // int(fractile)
    if par_jambe < minimum:
        return {}
    poids = {contrat: 0.5 / par_jambe for contrat in classes[:par_jambe]}
    poids.update({contrat: -0.5 / par_jambe for contrat in classes[-par_jambe:]})
    return poids


def melanger(portefeuilles: Sequence[Mapping[str, float]], *, sur: int | None = None) -> dict[str, float]:
    """La moyenne de portefeuilles decales. ``sur`` : le nombre de parts (une tenue de 7 jours engage un septieme par
    jour ; les premiers jours, le portefeuille n'est donc pas encore plein)."""
    if not portefeuilles:
        return {}
    parts = float(sur or len(portefeuilles))
    poids: dict[str, float] = {}
    for portefeuille in portefeuilles:
        for contrat, part in portefeuille.items():
            poids[contrat] = poids.get(contrat, 0.0) + part / parts
    return poids


def rendement_du_jour(poids: Mapping[str, float], veille: Mapping[str, Mapping[str, Any]],
                      jour: Mapping[str, Mapping[str, Any]]) -> tuple[float, float]:
    """(effet prix, funding) d'un jour. L'acheteur paie le funding, le vendeur le recoit. Un contrat sans prix ce
    jour-la n'a aucun effet de prix invente ; son funding connu est compte."""
    prix = funding = 0.0
    for contrat, part in poids.items():
        avant = (veille.get(contrat) or {}).get("fin")
        etat = jour.get(contrat) or {}
        apres = etat.get("fin")
        if avant and apres:
            prix += part * (float(apres) / float(avant) - 1.0)
        funding -= part * float(etat.get("funding") or 0.0)
    return prix + 0.0, funding + 0.0


def frais(avant: Mapping[str, float], apres: Mapping[str, float], *, pb_par_cote: float) -> float:
    """Ce que coute de passer d'un portefeuille a l'autre : ``pb_par_cote`` sur chaque dollar qui change de main."""
    change = sum(abs(apres.get(contrat, 0.0) - avant.get(contrat, 0.0)) for contrat in set(avant) | set(apres))
    return change * float(pb_par_cote) * 1e-4


def mesurer(monde: Mapping[str, Mapping[str, Mapping[str, Any]]], *, anciennete: int, fractile: int, tenue: int,
            pb_par_cote: float = PROTOCOLE["cout_par_cote_pb"]) -> list[dict[str, Any]]:
    """Le rendement de chaque jour pour une case : prix, funding, frais, net, par dollar engage."""
    jours = sorted(monde)
    lignes: list[dict[str, Any]] = []
    recents: list[dict[str, float]] = []
    en_place: dict[str, float] = {}
    for rang, jour in enumerate(jours):
        if rang < anciennete:
            continue
        recents = [*recents, cibles(signal_du_jour(monde, jours, jour, anciennete=anciennete), fractile=fractile)][-int(tenue):]
        poids = melanger(recents, sur=int(tenue))
        cout = frais(en_place, poids, pb_par_cote=pb_par_cote)
        prix, funding = rendement_du_jour(poids, monde[jours[rang - 1]], monde[jour])
        lignes.append({"jour": jour, "prix": prix, "funding": funding, "frais": cout, "net": prix + funding - cout,
                       "contrats": sum(1 for part in poids.values() if part)})
        en_place = poids
    return lignes


def intervalle_par_blocs(valeurs: Sequence[float], *, niveau: float, bloc: int = PROTOCOLE["regle"]["bloc_jours"],
                         tirages: int = PROTOCOLE["regle"]["tirages"], graine: int = PROTOCOLE["regle"]["graine"]) -> dict[str, Any]:
    """Moyenne et intervalle par reechantillonnage de BLOCS de jours voisins (blocs circulaires) : un funding eleve
    dure, deux jours qui se suivent se ressemblent, et les tirer un par un resserrerait l'intervalle a tort."""
    n = len(valeurs)
    if n == 0:
        return {"n": 0, "moyenne": None, "bas": None, "haut": None}
    import numpy as np

    donnees = np.asarray(valeurs, dtype=float)
    hasard = np.random.default_rng(int(graine))
    bloc = max(1, min(int(bloc), n))
    nombre = math.ceil(n / bloc)
    decalages = np.arange(bloc)
    moyennes = np.empty(int(tirages))
    lot = max(1, min(int(tirages), 2_000_000 // (nombre * bloc)))
    for debut in range(0, int(tirages), lot):
        fin = min(int(tirages), debut + lot)
        departs = hasard.integers(0, n, size=(fin - debut, nombre))
        indices = ((departs[:, :, None] + decalages[None, None, :]) % n).reshape(fin - debut, nombre * bloc)[:, :n]
        moyennes[debut:fin] = donnees[indices].mean(axis=1)
    queue = (1.0 - float(niveau)) / 2.0 * 100.0
    return {"n": n, "moyenne": float(donnees.mean()), "bas": float(np.percentile(moyennes, queue)),
            "haut": float(np.percentile(moyennes, 100.0 - queue))}


def couper(jours: Sequence[str]) -> tuple[list[str], list[str]]:
    """Les premiers jours pour la decouverte, les derniers pour la confirmation (jamais melanges)."""
    coupe = int(len(jours) * float(PROTOCOLE["part_decouverte"]) + 1e-9)
    return list(jours[:coupe]), list(jours[coupe:])


def juger_case(decouverte: Mapping[str, Any], confirmation: Mapping[str, Any]) -> str:
    regle = PROTOCOLE["regle"]
    if decouverte["n"] < regle["jours_min_decouverte"]:
        return "TROP_PEU_DE_JOURS"
    if decouverte["bas"] is None or decouverte["bas"] <= 0.0:
        return "RIEN"
    if confirmation["n"] >= regle["jours_min_confirmation"] and confirmation["bas"] is not None and confirmation["bas"] > 0.0:
        return "RETENUE"
    return "NON_CONFIRMEE"


# ====================================================================================== lire et ecrire
def charger_le_monde(racine: Path) -> dict[str, dict[str, dict[str, Any]]]:
    """Par jour et par contrat de la bourse du protocole : heures couvertes, somme du funding horaire, prix de fin."""
    import pandas as pd

    prefixe = PROTOCOLE["bourse"] + ":"
    monde: dict[str, dict[str, dict[str, Any]]] = {}
    for fichier in sorted((Path(racine) / PANNEAU).glob("*.parquet")):
        table = pd.read_parquet(fichier, columns=["symbol", "heure", "funding", "mark"])
        table = table[table["symbol"].str.startswith(prefixe)].sort_values(["symbol", "heure"])
        if table.empty:
            continue
        jour: dict[str, dict[str, Any]] = {}
        for contrat, lignes in table.groupby("symbol", sort=False):
            marques = lignes["mark"].dropna()
            jour[str(contrat)] = {"heures": int(len(lignes)), "funding": float(lignes["funding"].fillna(0.0).sum()),
                                  "fin": float(marques.iloc[-1]) if len(marques) and float(marques.iloc[-1]) > 0 else None}
        monde[fichier.stem] = jour
    return monde


def _sha(chemin: Path) -> str:
    return hashlib.sha256(Path(chemin).read_bytes()).hexdigest()


def _ecrire_une_fois(chemin: Path, contenu: Mapping[str, Any]) -> Path:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return chemin


def pre_enregistrer(dossier: Path, *, heure: str | None = None) -> Path:
    """Ecrit le protocole UNE fois, avant toute mesure. Un second appel est refuse."""
    return _ecrire_une_fois(Path(dossier) / PRE, {
        "schema": SCHEMA, "ecrit_le": heure or time.strftime("%Y-%m-%dT%H:%M:%S%z"), "protocole": PROTOCOLE,
        "cas": [nom_du_cas(*cas) for cas in cas_du_protocole()], "paper_read_only": True, "real_execution": False})


def ecrire_le_resultat(dossier: Path, cases: Mapping[str, Any], *, sha_du_protocole: str,
                       complement: Mapping[str, Any] | None = None) -> Path | None:
    """Ecrit le resultat UNE fois. Une mesure vide n'ecrit rien : elle ne doit pas bruler le seul regard."""
    if not cases:
        return None
    return _ecrire_une_fois(Path(dossier) / RESULTAT, {
        "schema": SCHEMA, "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "protocole_sha256": sha_du_protocole,
        "cases": dict(cases), **dict(complement or {}), "paper_read_only": True, "real_execution": False})


def _resume(lignes: Sequence[Mapping[str, Any]], niveau: float) -> dict[str, Any]:
    net = intervalle_par_blocs([ligne["net"] for ligne in lignes], niveau=niveau)

    def moyenne(cle: str) -> float | None:
        return (sum(ligne[cle] for ligne in lignes) / len(lignes)) if lignes else None

    return {**net, "prix": moyenne("prix"), "funding": moyenne("funding"), "frais": moyenne("frais"),
            "contrats": moyenne("contrats")}


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Le funding des contrats d'actions, en coupe : mesure ecrite d'avance. PAPER.")
    ap.add_argument("--root", type=Path, default=RACINE)
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--mesurer", action="store_true")
    a = ap.parse_args(argv)
    dossier = a.root / ESPACE
    if a.pre_enregistrer:
        chemin = pre_enregistrer(dossier)
        print(f"Protocole écrit : {chemin}\n  sha256 {_sha(chemin)}")
        return 0
    if not (dossier / PRE).is_file():
        print("[REFUS] Le protocole n'est pas écrit : lancer d'abord --pre-enregistrer.")
        return 2
    if (dossier / RESULTAT).exists():
        print(f"[REFUS] Cette mesure a déjà été faite : {dossier / RESULTAT} (un seul regard).")
        return 2
    monde = charger_le_monde(a.root)
    jours = sorted(monde)
    regle, cases = PROTOCOLE["regle"], {}
    print(f"Panneau : {len(jours)} jours ({jours[0] if jours else '?'} → {jours[-1] if jours else '?'})")
    toutes: list[dict[str, Any]] = []
    for anciennete, fractile, tenue in cas_du_protocole():
        lignes = mesurer(monde, anciennete=anciennete, fractile=fractile, tenue=tenue)
        lignes = [ligne for ligne in lignes if ligne["contrats"]]
        if not lignes:
            continue
        premiers, derniers = couper([ligne["jour"] for ligne in lignes])
        decouverte = _resume([ligne for ligne in lignes if ligne["jour"] in set(premiers)], regle["niveau_decouverte"])
        confirmation = _resume([ligne for ligne in lignes if ligne["jour"] in set(derniers)], regle["niveau_confirmation"])
        prudent = mesurer(monde, anciennete=anciennete, fractile=fractile, tenue=tenue, pb_par_cote=PROTOCOLE["cout_par_cote_prudent_pb"])
        nom = nom_du_cas(anciennete, fractile, tenue)
        cases[nom] = {"anciennete_jours": anciennete, "fractile": fractile, "tenue_jours": tenue,
                      "decouverte": {**decouverte, "du": premiers[0], "au": premiers[-1]},
                      "confirmation": {**confirmation, "du": derniers[0] if derniers else None, "au": derniers[-1] if derniers else None},
                      "net_prudent_par_jour": sum(ligne["net"] for ligne in prudent if ligne["contrats"]) / len(lignes),
                      "verdict": juger_case(decouverte, confirmation)}
        toutes += [{"cas": nom, **ligne} for ligne in lignes]
    retenues = [nom for nom, case in cases.items() if case["verdict"] == "RETENUE"]
    chemin = ecrire_le_resultat(dossier, cases, sha_du_protocole=_sha(dossier / PRE),
                                complement={"jours": len(jours), "retenues": retenues, "cases_testees": len(cases)})
    if chemin is None:
        print("Aucune case mesurable : rien n'est écrit, le regard n'est pas consommé.")
        return 3
    with (dossier / LIGNES).open("w", encoding="utf-8", newline="\n") as flux:
        for ligne in toutes:
            flux.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    def pb(valeur: float | None) -> str:
        return "   n/a " if valeur is None else f"{1e4 * valeur:+7.2f}"

    print("case        | découverte : net [bas ; haut] pb/jour (prix, funding, frais) | confirmation : net [bas ; haut] | verdict")
    for nom, case in cases.items():
        d, c = case["decouverte"], case["confirmation"]
        print(f"{nom:<11} | {pb(d['moyenne'])} [{pb(d['bas'])} ; {pb(d['haut'])}] ({pb(d['prix'])}, {pb(d['funding'])}, {pb(d['frais'])}) n={d['n']:>3} "
              f"| {pb(c['moyenne'])} [{pb(c['bas'])} ; {pb(c['haut'])}] n={c['n']:>3} | {case['verdict']}")
    print(f"Cases retenues : {len(retenues)} sur {len(cases)} {retenues}\nRésultat écrit : {chemin}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
