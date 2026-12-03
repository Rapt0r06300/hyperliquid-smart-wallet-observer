"""L'epreuve « fin de file » : la borne haute du dollar passif survit-elle a un ordre servi en dernier ? (2/12/2026)

PAPER, lecture seule. Suite de ``tools/liquidite_frais_reduits.py`` : sur les marches a frais reduits d'Hyperliquid, le
dollar passif MOYEN qui s'oppose a un mouvement d'au moins 20 points de base (pb) gagne +2,3 puis +5,5 pb en 30
minutes, sortie au marche comprise. C'est une borne haute : le prix moyen des ordres passifs de la minute, toutes
places dans la file confondues. Un petit ordre arrive en dernier n'est servi que si tout le niveau de prix est
consomme, donc plus souvent quand le prix continue contre lui.

L'EPREUVE, ECRITE AVANT DE LA FAIRE.
  * A la FIN d'une minute qui montre un mouvement d'au moins 10 pb en cinq minutes (ecart d'au plus 3 pb), on pose UN
    ordre passif du cote qui s'y oppose, au meilleur prix cote a cet instant : au prix vendeur apres une hausse, au
    prix acheteur apres une baisse. Il vaut pour la minute suivante seulement.
  * Il n'est compte SERVI que si les agresseurs de cette minute ont traite, EN MOYENNE, strictement au-dela de son
    prix, pour au moins 1 000 USD : des transactions ont alors eu lieu au-dela de son niveau, donc le niveau entier a
    ete consomme, dernier de la file compris. Il est servi A SON PRIX, jamais au prix moyen de la minute.
  * Variante stricte : en plus, le prix finit la minute au-dela de l'ordre (le pire cas pour lui).
  * Sortie au marche 5, 30 ou 60 minutes apres la fin de la minute, au vrai prix vendeur ou acheteur ; frais : 0,3 pb
    (passif) + 0,9 pb (preneur). Un ordre non servi ne coute rien et ne rapporte rien.
Quatre classes (mouvement d'au moins 10 pb, d'au moins 20 pb, et leurs variantes strictes) x trois durees = 12 tests,
juges par la regle de la borne haute. Memes jours : c'est une EPREUVE de la borne haute sur des jours deja vus, pas
une preuve ; la preuve est le test en avant, sur des jours neufs.
"""
from __future__ import annotations

import argparse
import bisect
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
import liquidite_frais_reduits as liquidite  # noqa: E402
import marches_frais_reduits as frais  # noqa: E402
import retour_apres_mouvement as retour  # noqa: E402

SCHEMA = "hypersmart.fin_de_file_frais_reduits.v1"
PRE = "FIN_DE_FILE_PREENREGISTREMENT.json"
RESULTAT = "FIN_DE_FILE_RESULTAT.json"
MINUTE_MS = 60_000

#: Tout ce qui pourrait se choisir apres coup. Verrouille par ``tests/test_fin_de_file_frais_reduits.py``.
PROTOCOLE: dict[str, Any] = {
    **{cle: liquidite.PROTOCOLE[cle] for cle in (
        "marches", "horizons_min", "recul_min", "seuils_pb", "dollars_min_par_minute", "ecart_max_avant_pb",
        "retard_max_des_cotations_ms", "frais_passif_de_base_pb", "frais_preneur_de_base_pb", "decision",
        "decouverte_jours_utc", "confirmation_jours_utc", "regle")},
    "origine": "tools/liquidite_frais_reduits.py du 2/12/2026 : borne haute positive pour « mouvement d'au moins 20 pb, "
               "30 minutes, sortie au marche » (+2,3 pb puis +5,5 pb)",
    "classes": ["APRES_UN_MOUVEMENT_DE_10_PB", "APRES_UN_MOUVEMENT_DE_20_PB",
                "APRES_UN_MOUVEMENT_DE_10_PB_STRICT", "APRES_UN_MOUVEMENT_DE_20_PB_STRICT"],
    "duree_de_l_ordre_min": 1,
    "depassement_min_relatif": 1e-7,
    "ordre": "pose a la fin de la minute qui montre le mouvement, du cote qui s'y oppose, au meilleur prix cote a cet "
             "instant (prix vendeur apres une hausse, prix acheteur apres une baisse), pour la minute suivante seulement",
    "service": "servi seulement si le prix moyen des transactions agressives d'en face, pendant cette minute, est "
               "strictement au-dela du prix de l'ordre (d'au moins un dix-millionieme du prix : un prix moyen EGAL "
               "au niveau, a l'arrondi du calcul pres, n'est pas un depassement), pour au moins 1 000 USD ; servi au "
               "prix de l'ordre",
    "strict": "en plus, a la fin de la minute, le prix d'en face cote au-dela de l'ordre (prix acheteur au-dessus d'une "
              "vente, prix vendeur au-dessous d'un achat)",
    "lecture_de_la_regle": "4 classes x 3 durees = 12 tests, sur le net avec sortie au marche, par la regle de la borne "
                           "haute (decouverte : au moins 100 grappes et borne basse a 99 % positive ; confirmation : au "
                           "moins 50 grappes et borne basse a 95 % positive). Epreuve sur des jours deja vus : une case "
                           "qui passe devient un gel EXPLORATOIRE a juger sur des jours neufs, rien de plus.",
}


def ordres_en_fin_de_file(coin: str, minutes: Sequence[Sequence[float]], carnets: base.CarnetsCompacts, *,
                          multiplicateur: float) -> tuple[list[dict[str, Any]], Counter]:
    """Les ordres poses apres un mouvement, et ceux qui sont servis en fin de file : une ligne par (ordre servi, duree)
    mesurable. ``minutes`` = (minute, dollars achetes par les agressifs, quantite, dollars vendus, quantite)."""
    retard = int(PROTOCOLE["retard_max_des_cotations_ms"])
    passif = float(PROTOCOLE["frais_passif_de_base_pb"]) * float(multiplicateur)
    preneur = float(PROTOCOLE["frais_preneur_de_base_pb"]) * float(multiplicateur)
    minimum, seuil = float(PROTOCOLE["dollars_min_par_minute"]), min(PROTOCOLE["seuils_pb"])
    flux = {int(ligne[0]): ligne for ligne in minutes}
    ts, bid, ask, n = carnets.ts, carnets.bid, carnets.ask, len(carnets)
    comptes: Counter[str] = Counter()
    lignes: list[dict[str, Any]] = []
    for rang, mouvement in enumerate(retour.mouvements_recents(carnets)):
        if not abs(mouvement) >= seuil:                              # NaN (pas de passe lisible) : pas d'ordre
            continue
        milieu = (bid[rang] + ask[rang]) / 2.0
        if not (ask[rang] - bid[rang]) / milieu * 1e4 <= PROTOCOLE["ecart_max_avant_pb"]:
            continue
        comptes["ORDRES_POSES"] += 1
        minute = ts[rang] // MINUTE_MS + 1                           # la minute pendant laquelle l'ordre repose
        vendeur = mouvement > 0
        prix = ask[rang] if vendeur else bid[rang]
        traite = flux.get(int(minute))
        if traite is None:
            continue
        _minute, achat_usd, achat_qte, vente_usd, vente_qte = traite
        usd, quantite = (achat_usd, achat_qte) if vendeur else (vente_usd, vente_qte)
        if usd < minimum or quantite <= 0:
            continue
        moyen = usd / quantite
        depassement = (moyen - prix) / prix if vendeur else (prix - moyen) / prix
        if not depassement > PROTOCOLE["depassement_min_relatif"]:      # egal au niveau, a l'arrondi pres : pas servi
            continue
        comptes["ORDRES_SERVIS"] += 1
        fin_ms = (int(minute) + 1) * MINUTE_MS
        fin_de_minute = bisect.bisect_left(ts, int(minute) * MINUTE_MS, rang + 1)
        strict = bool(fin_de_minute < n and ts[fin_de_minute] < fin_ms
                      and (bid[fin_de_minute] > prix if vendeur else ask[fin_de_minute] < prix))
        comptes["ORDRES_SERVIS_STRICTS"] += strict
        for duree_min in PROTOCOLE["horizons_min"]:
            cible = fin_ms + int(duree_min) * MINUTE_MS
            sortie = bisect.bisect_left(ts, cible)
            if sortie >= n or ts[sortie] - cible > retard:
                comptes[f"SORTIE_ABSENTE_{duree_min}_MIN"] += 1
                continue
            milieu_sortie = (bid[sortie] + ask[sortie]) / 2.0
            if vendeur:
                valeur = (prix - milieu_sortie) / milieu_sortie * 1e4
                au_marche = (prix - ask[sortie]) / ask[sortie] * 1e4
            else:
                valeur = (milieu_sortie - prix) / prix * 1e4
                au_marche = (bid[sortie] - prix) / prix * 1e4
            lignes.append({
                "coin": coin, "cote": "VENDEUR_PASSIF" if vendeur else "ACHETEUR_PASSIF", "duree_min": int(duree_min),
                "fin_ms": fin_ms, "jour": base._jour(fin_ms), "usd": float(usd), "mouvement_avant_pb": float(mouvement),
                "prix_de_l_ordre": float(prix), "strict": strict, "valeur_pb": valeur,
                "net_sortie_passive_pb": valeur - 2.0 * passif, "net_sortie_au_marche_pb": au_marche - passif - preneur,
            })
    return lignes, comptes


def classes(ligne: Mapping[str, Any]) -> list[str]:
    ampleur = abs(float(ligne["mouvement_avant_pb"]))
    noms = [f"APRES_UN_MOUVEMENT_DE_{int(seuil)}_PB" for seuil in PROTOCOLE["seuils_pb"] if ampleur >= seuil]
    return noms + ([f"{nom}_STRICT" for nom in noms] if ligne.get("strict") else [])


def _geste_pre_enregistrer(espace: Path) -> int:
    table = espace / frais.TABLE_DES_FRAIS
    if not table.is_file():
        print("[REFUS] la table des frais doit exister (tools/marches_frais_reduits.py --lire).")
        return 2
    contenu = {"schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "protocole": PROTOCOLE,
               "table_des_frais_sha256": json.loads(table.read_text(encoding="utf-8"))["empreinte_sha256"],
               "paper_read_only": True, "real_execution": False,
               "ce_qui_a_ete_vu_avant": "les trois mesures du 2/12/2026 sur ces marches et ces jours, dont la borne haute "
                                        "du dollar passif (+2,3 pb puis +5,5 pb a 30 minutes apres un mouvement d'au "
                                        "moins 20 pb) ; aucun resultat d'ordre servi a son propre prix"}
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
    flux = liquidite.lire_le_flux(racine, reduits, debut_ms, fin_jours_ms, dire)
    cumuls = {(duree, classe): liquidite.CumulPassif(duree) for duree in PROTOCOLE["horizons_min"] for classe in PROTOCOLE["classes"]}
    comptes: Counter[str] = Counter()
    for coin in sorted(flux):                       # un marche sans transactions connues ne peut servir aucun ordre
        if coin not in compacts:
            continue
        lignes, comptes_du_marche = ordres_en_fin_de_file(coin, flux[coin], compacts[coin],
                                                          multiplicateur=float(table[coin]["multiplicateur"]))
        comptes.update(comptes_du_marche)
        for ligne in lignes:
            comptes["LIGNES"] += 1
            for classe in classes(ligne):
                cumuls[(ligne["duree_min"], classe)].ajouter(ligne)
    if not comptes["LIGNES"]:
        print(f"[RIEN A MESURER] aucun ordre servi mesurable : rien n'est ecrit. Comptes : {dict(comptes)}")
        return 3
    resultat: dict[str, Any] = {
        "schema": SCHEMA, "pre_enregistrement_sha256": pre["empreinte_sha256"], "marches_avec_transactions": len(flux),
        "comptes": dict(comptes), "part_des_ordres_servis": comptes["ORDRES_SERVIS"] / comptes["ORDRES_POSES"],
        "horizons": {}, "cases_qui_passent": [], "tests": 0, "paper_read_only": True, "real_execution": False,
        "nature": "epreuve de la borne haute sur des jours deja vus ; la preuve est le test en avant",
    }
    for duree in PROTOCOLE["horizons_min"]:
        bloc: dict[str, Any] = {}
        for classe in PROTOCOLE["classes"]:
            resume = cumuls[(duree, classe)].resume()
            resume["verdict"] = "PASSE_L_EPREUVE" if resume["verdict"] == "BORNE_HAUTE_POSITIVE" else resume["verdict"]
            bloc[classe] = resume
            resultat["tests"] += 1
            if resume["verdict"] == "PASSE_L_EPREUVE":
                resultat["cases_qui_passent"].append({"duree_min": duree, "classe": classe})
        resultat["horizons"][str(duree)] = bloc
    resultat["conclusion"] = "DES_CASES_PASSENT_L_EPREUVE" if resultat["cases_qui_passent"] else "AUCUNE_CASE_NE_PASSE"
    resultat["ecrit_a"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    resultat["duree_s"] = round(time.time() - debut, 1)
    frais._ecrire_une_fois(sortie, resultat)
    print(f"  comptes : {dict(comptes)} | part des ordres servis : {resultat['part_des_ordres_servis']:.1%}")
    for duree, bloc in resultat["horizons"].items():
        print(f"  --- {duree} min ---")
        for classe, r in bloc.items():
            d, k = r["decouverte"], r["confirmation"]
            if not d["observations"]:
                print(f"    {classe:<36} aucun ordre servi")
                continue
            m, km = d["net_sortie_au_marche"], k["net_sortie_au_marche"]
            suite = "-" if km["moyenne"] is None else f"{km['moyenne']:+.1f} [{km['bas']:+.1f} ; {km['haut']:+.1f}] ({km['n']} grappes, {k['observations']} ordres)"
            print(f"    {classe:<36} {m['n']:>5} grappes, {d['observations']:>6} ordres servis | valeur {d['valeur_moyenne_pb']:+5.2f} pb | "
                  f"net, sortie au marche {m['moyenne']:+5.1f} [{m['bas']:+.1f} ; {m['haut']:+.1f}] | confirmation : {suite} | {r['verdict']}")
    print(f"  conclusion : {resultat['conclusion']} {resultat['cases_qui_passent'] or ''} ({resultat['tests']} tests)")
    print(f"  ecrit : {sortie}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Epreuve « fin de file » sur les marches a frais reduits. PAPER, lecture seule.")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--mesurer", action="store_true")
    ap.add_argument("--root", type=Path, default=RACINE)
    ap.add_argument("--espace", type=Path, default=None, help="dossier des ecritures (defaut : celui des marches a frais reduits)")
    a = ap.parse_args(argv)
    racine = a.root.resolve()
    espace = (a.espace or racine / frais.ESPACE).resolve()
    dire = lambda message: print(f"  {time.strftime('%H:%M:%S')} {message}", flush=True)   # noqa: E731
    print("=== EPREUVE « FIN DE FILE » - PAPER / LECTURE SEULE ===", flush=True)
    if a.pre_enregistrer:
        return _geste_pre_enregistrer(espace)
    return _geste_mesurer(racine, espace, dire)


if __name__ == "__main__":
    raise SystemExit(main())
