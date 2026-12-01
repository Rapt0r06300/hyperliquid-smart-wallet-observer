r"""SUIVI EN AVANT DES PORTAGES DECLARES LE 1/12/2026 (DRV, NVDA, reference HYPE). PAPER, lecture seule.

POURQUOI. Le 1/12, la fenetre jamais regardee a confirme le portage couvert, et son detail a montre une piste bien plus
payee : le jeton DRV achete et le contrat ``para:DRV`` vendu (funding officiel de 96 %/an sur six semaines, +4,83 % du
capital en 41 jours). Mais elle a ete vue APRES COUP : ce n'est pas une preuve. La seule facon honnete de la juger est en
avant, sur des jours qui n'existaient pas quand elle a ete choisie.

CE QUE FAIT CET OUTIL. Les prix d'entree ont ete captures une fois dans les carnets le 1/12 (comptant achete au prix
vendeur, contrat vendu au prix acheteur : ``PISTES_A_SUIVRE_EN_AVANT_2026-12-01.json``). A chaque passage, pour chaque
piste :
  * funding = somme des taux horaires REELLEMENT payes depuis la capture (``fundingHistory``, source officielle) ;
  * prix = ce qu'on toucherait en sortant maintenant (comptant revendu au prix acheteur, contrat rachete au prix vendeur) ;
  * net = funding + comptant + contrat - frais d'aller-retour ; rapporte au capital (2 x le notionnel, sans levier).
Critere declare le 1/12, avant tout suivi : au bout de 28 jours au moins, une piste est CANDIDATE si son net est > 0 ET
superieur a celui de la reference (HYPE) ; sinon elle est CLOSE. Le premier jugement est ecrit une seule fois.

LIMITES DITES. Le funding est compte sur un notionnel constant (il suit en realite le prix du contrat) ; les carnets sont
lus a l'instant du passage ; rien n'entre dans le compte PAPER. Une source illisible est dite, jamais remplacee par un
chiffre. Requetes publiques seulement, espacees : aucun ordre, aucune cle, aucune signature.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "portage_elargi"
CAPTURE = SORTIE / "PISTES_A_SUIVRE_EN_AVANT_2026-12-01.json"
SUIVI = SORTIE / "SUIVI_PISTES_EN_AVANT.json"
JOURNAL = SORTIE / "SUIVI_PISTES_EN_AVANT.ndjson"
VERDICT = SORTIE / "VERDICT_PISTES_EN_AVANT.json"
JOURS_MIN, PAUSE_S, PAGE, JOUR_MS = 28.0, 0.6, 500, 86_400_000
CRITERE = ("au bout de 28 jours au moins : CANDIDAT si le net (funding officiel + prix de sortie - frais d'aller-retour) "
           "est > 0 ET superieur a celui de la reference ; sinon CLOSE ; premier jugement ecrit une seule fois")


def funding_depuis(poster: Callable[[dict], Any], coin: str, debut_ms: int, maintenant_ms: int,
                   dormir: Callable[[float], None]) -> tuple[float, int]:
    """Somme des taux horaires reellement payes apres ``debut_ms`` et jusqu'a ``maintenant_ms`` inclus, et leur nombre.
    La source rend 500 lignes au plus par appel : on avance par l'instant de la derniere, sans perte ni doublon."""
    somme, heures, curseur = 0.0, 0, int(debut_ms) + 1
    while True:
        dormir(PAUSE_S)
        page = poster({"type": "fundingHistory", "coin": coin, "startTime": curseur})
        if not page:
            return somme, heures
        for ligne in page:
            if int(ligne["time"]) > maintenant_ms:
                return somme, heures
            somme += float(ligne["fundingRate"])
            heures += 1
        if len(page) < PAGE:
            return somme, heures
        curseur = int(page[-1]["time"]) + 1


def carnet(poster: Callable[[dict], Any], coin: str, dormir: Callable[[float], None]) -> tuple[float, float]:
    """(meilleur prix acheteur, meilleur prix vendeur) du marche."""
    dormir(PAUSE_S)
    achats, ventes = poster({"type": "l2Book", "coin": coin})["levels"]
    return float(achats[0]["px"]), float(ventes[0]["px"])


def mesurer_piste(poster: Callable[[dict], Any], piste: dict, maintenant_ms: int, dormir: Callable[[float], None]) -> dict:
    entree_comptant, entree_contrat = float(piste["achat_comptant_au_vendeur"]), float(piste["vente_contrat_a_l_acheteur"])
    funding, heures = funding_depuis(poster, piste["contrat"], int(piste["lu_a_ms"]), maintenant_ms, dormir)
    acheteur_comptant, _ = carnet(poster, piste["comptant"], dormir)          # le comptant se revend au prix acheteur
    _, vendeur_contrat = carnet(poster, piste["contrat"], dormir)             # le contrat se rachete au prix vendeur
    comptant = acheteur_comptant / entree_comptant - 1
    contrat = (entree_contrat - vendeur_contrat) / entree_contrat
    frais = float(piste["frais_aller_retour_pct"]) / 100
    net = funding + comptant + contrat - frais
    return {"comptant": piste["comptant"], "contrat": piste["contrat"],
            "jours": round((maintenant_ms - int(piste["lu_a_ms"])) / JOUR_MS, 4), "heures_de_funding": heures,
            "funding_pct": round(100 * funding, 6), "comptant_pct": round(100 * comptant, 6),
            "contrat_pct": round(100 * contrat, 6), "frais_pct": round(100 * frais, 6),
            "net_pct_du_notionnel": round(100 * net, 6), "net_pct_du_capital": round(50 * net, 6)}


def _ecrire_une_fois(chemin: Path, contenu: dict) -> None:
    if chemin.is_file():
        return
    tmp = chemin.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(contenu, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(chemin)


def suivre(root: Path, *, poster: Callable[[dict], Any], maintenant_ms: int | None = None,
           dormir: Callable[[float], None] = time.sleep, ecrire: bool = True) -> dict:
    """Mesure chaque piste capturee, pose l'etat (TROP_COURT, REFERENCE, CANDIDAT, CLOSE, NON_MESURABLE) et ecrit le suivi."""
    capture = json.loads((root / CAPTURE).read_text(encoding="utf-8"))["capture_pour_suivi_en_avant"]
    maintenant_ms = int(time.time() * 1000) if maintenant_ms is None else int(maintenant_ms)
    pistes: dict[str, dict] = {}
    for nom, piste in capture.items():
        if "erreur" in piste:
            pistes[nom] = {"erreur": "capture illisible le jour du gel"}
            continue
        try:
            pistes[nom] = mesurer_piste(poster, piste, maintenant_ms, dormir)
        except Exception as exc:  # noqa: BLE001 -- une source illisible est dite, jamais remplacee par un chiffre
            pistes[nom] = {"erreur": f"{type(exc).__name__}: {str(exc)[:120]}"}
    reference = next((n for n in pistes if "reference" in n.lower()), None)
    ref = pistes.get(reference, {}) if reference else {}
    mesurable = "net_pct_du_capital" in ref
    for nom, p in pistes.items():
        if "erreur" in p:
            continue
        if not mesurable:
            p["etat"] = "NON_MESURABLE"
        elif p["jours"] < JOURS_MIN:
            p["etat"] = "TROP_COURT"
        elif nom == reference:
            p["etat"] = "REFERENCE"
        else:
            mieux = p["net_pct_du_capital"] > 0 and p["net_pct_du_capital"] > ref["net_pct_du_capital"]
            p["etat"] = "CANDIDAT" if mieux else "CLOSE"
    etat = "NON_MESURABLE" if not mesurable else "TROP_COURT" if ref["jours"] < JOURS_MIN else "JUGE"
    sortie = {"etat": etat, "calcule_a": maintenant_ms / 1000, "jours_minimum": JOURS_MIN, "critere": CRITERE,
              "pistes": pistes, "source": "funding officiel (fundingHistory) et carnets publics d'Hyperliquid",
              "limite": "funding compte sur un notionnel constant ; rien n'entre dans le compte PAPER",
              "paper_read_only": True, "real_execution": False}
    if ecrire:
        (root / SORTIE).mkdir(parents=True, exist_ok=True)
        tmp = (root / SUIVI).with_suffix(".json.tmp")
        tmp.write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(root / SUIVI)
        with (root / JOURNAL).open("a", encoding="utf-8", newline="\n") as h:
            h.write(json.dumps(sortie, ensure_ascii=False) + "\n")
        if etat == "JUGE":
            _ecrire_une_fois(root / VERDICT, {**sortie, "note": "premier jugement ; ecrit une seule fois"})
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    for chemin in (ROOT / "src", ROOT / "tools"):
        if str(chemin) not in sys.path:
            sys.path.insert(0, str(chemin))
    import collecter_spot_ctx as S

    r = suivre(Path(a.root), poster=S._post_info, ecrire=not a.sans_ecriture)
    print(f"Suivi en avant des portages : {r['etat']} (jugement a partir de {JOURS_MIN:.0f} jours)", flush=True)
    for nom, p in r["pistes"].items():
        if "erreur" in p:
            print(f"  {nom:18s} illisible : {p['erreur']}", flush=True)
            continue
        print(f"  {nom:18s} {p['jours']:6.2f} j | funding {p['funding_pct']:+8.4f} % | prix {p['comptant_pct'] + p['contrat_pct']:+8.4f} % | "
              f"frais -{p['frais_pct']:.3f} % | NET {p['net_pct_du_capital']:+8.4f} % du capital | {p['etat']}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
