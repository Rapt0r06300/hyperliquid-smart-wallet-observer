r"""COMPTE PAPER UNIQUE (29/11/2026) -- un seul chiffre : le PnL du bot. PAPER, lecture seule.

Definition ecrite (« Survie 21 ») : le PnL du bot est le gain NET, apres tous les frais, d'un compte fictif de 100 USDC
(``PAPER_EQUITY_USD``, source unique du contrat) reparti entre les pistes gelees, mesure UNIQUEMENT sur ce qui s'est
passe apres leur gel. Aucun resultat historique n'y entre. « Positif » se juge sur 30 jours glissants.

Repartition gelee le 29/11 (ecrite une seule fois ; la changer = nouveau gel date, l'ancien reste) :
  40 % depot HLP            -- seule serie positive longue, presque plate depuis six mois
  30 % portage couvert      -- HYPE, ZEC, BTC ; funding encaisse, deux jambes aux prix reels
  20 % surprise de volume   -- bougies 4 h ; non prouvee hors echantillon (+3,9 % en 9 mois)
  10 % reserve              -- non investie
Une piste sans mesure posterieure a son gel compte pour zero ET est signalee : jamais un chiffre suppose.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import facteurs_marche as T  # noqa: E402
import portage_couvert_suivi as PC  # noqa: E402
import regle_selection_vaults as V  # noqa: E402

from hl_observer.contrat_paper import PAPER_EQUITY_USD  # noqa: E402

BASE = Path("runtime") / "reports" / "copy_vault_quant_lab"
GEL, ETAT, JOURNAL = BASE / "COMPTE_PAPER_UNIQUE_GEL.json", BASE / "COMPTE_PAPER_UNIQUE.json", BASE / "COMPTE_PAPER_UNIQUE.ndjson"
REPARTITION = {"hlp": 0.40, "portage_couvert": 0.30, "surprise_de_volume_4h": 0.20, "reserve": 0.10}
REGLES = BASE / "COMPTE_PAPER_UNIQUE_REGLES.json"
#: Regles d'arret et de promotion, ECRITES AVANT de regarder le resultat (« Survie » 13 et 22). Ecrites une seule fois.
REGLES_DE_RISQUE = {
    "arret_total_si_le_pnl_de_30_jours_descend_a_usdc": -5.0,             # -5 % du compte : tout s'arrete, on reexamine
    "arret_d_une_piste_si_son_rendement_depuis_le_gel_descend_a_pct": -10.0,
    "promotion": "jamais automatique : une piste ne recoit plus de capital qu'apres 30 jours mesures et une decision de l'utilisateur",
    "hlp": "part plafonnee a celle du gel ; delai de blocage des retraits a verifier avant tout depot reel",
}
HORIZONS_JOURS = (1, 7, 30)


def _lire(chemin: Path):
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def rendements_des_pistes(root: Path) -> dict[str, dict]:
    """Rendement en % de chaque piste depuis son gel, lu dans les suivis ; ``None`` si rien n'est encore mesurable."""
    pistes: dict[str, dict] = {}
    s = _lire(root / V.SUIVI) or {}
    hlp = next((x for x in s.get("detail", []) if x.get("vault") == V.HLP), None)
    pistes["hlp"] = {"rendement_pct": None if not hlp or hlp.get("ret") is None else float(hlp["ret"]) * 100,
                     "jours": (hlp or {}).get("jours"), "source": V.SUIVI.name}
    s = _lire(root / PC.SUIVI) or {}
    pistes["portage_couvert"] = {"rendement_pct": s.get("net_pct_du_capital") if s.get("etat") == "MESURE" else None,
                                 "etat": s.get("etat"), "source": PC.SUIVI.name}
    s = _lire(root / T.RAPPORTS / "SUIVI_ECHELLE_4H.json") or {}
    pistes["surprise_de_volume_4h"] = {"rendement_pct": s.get("cumul_pct"), "jours": s.get("jours_de_suivi"),
                                       "source": "SUIVI_ECHELLE_4H.json"}
    pistes["reserve"] = {"rendement_pct": 0.0, "source": "non investie"}
    return pistes


def calculer(repartition: dict[str, float], pistes: dict[str, dict], capital: float) -> dict:
    lignes, total, non_mesurees = {}, 0.0, []
    for nom, part in repartition.items():
        r = (pistes.get(nom) or {}).get("rendement_pct")
        gain = 0.0 if r is None else capital * part * float(r) / 100.0
        if r is None:
            non_mesurees.append(nom)
        lignes[nom] = {"part": part, "capital_usdc": round(capital * part, 2), "rendement_pct": r, "gain_usdc": round(gain, 4)}
        total += gain
    return {"capital_usdc": capital, "pnl_usdc": round(total, 4), "pnl_pct": round(total / capital * 100, 4),
            "pistes": lignes, "pistes_non_mesurees": non_mesurees}


def ecarts(historique: list[dict], etat: dict, t: float, horizons: tuple[int, ...] = HORIZONS_JOURS) -> dict[str, dict | None]:
    """Variation du compte et de chaque piste depuis la derniere ligne du journal vieille d'au moins 1, 7 et 30 jours.
    ``None`` tant que le journal ne remonte pas assez loin : jamais une variation supposee."""
    sortie: dict[str, dict | None] = {}
    for h in horizons:
        anciens = [x for x in historique if x.get("ts") is not None and x["ts"] <= t - h * 86_400]
        if not anciens:
            sortie[f"{h} j"] = None
            continue
        ref = anciens[-1]
        par_piste = None
        if isinstance(ref.get("gains"), dict):
            par_piste = {nom: round(l["gain_usdc"] - float(ref["gains"].get(nom, 0.0)), 4) for nom, l in etat["pistes"].items()}
        sortie[f"{h} j"] = {"pnl_usdc": round(etat["pnl_usdc"] - float(ref["pnl_usdc"]), 4), "par_piste_usdc": par_piste}
    return sortie


def alertes(etat: dict, regles: dict) -> list[str]:
    """Regles d'arret ecrites a l'avance. Une alerte est un constat a montrer, jamais une action automatique."""
    sortie = []
    trente = (etat.get("variations") or {}).get("30 j")
    if trente is not None and trente["pnl_usdc"] <= float(regles["arret_total_si_le_pnl_de_30_jours_descend_a_usdc"]):
        sortie.append("ARRET TOTAL : %.2f USDC sur 30 jours" % trente["pnl_usdc"])
    seuil = float(regles["arret_d_une_piste_si_son_rendement_depuis_le_gel_descend_a_pct"])
    for nom, l in etat["pistes"].items():
        if l.get("rendement_pct") is not None and float(l["rendement_pct"]) <= seuil:
            sortie.append("ARRETER LA PISTE %s : %.1f %% depuis son gel" % (nom, float(l["rendement_pct"])))
    return sortie


def mettre_a_jour(root: Path, *, ecrire: bool = True, now: float | None = None) -> dict:
    t = time.time() if now is None else now
    gel_path = root / GEL
    if not gel_path.is_file():
        if not ecrire:
            return {"gel": "ABSENT"}
        gel_path.parent.mkdir(parents=True, exist_ok=True)
        gel_path.write_text(json.dumps({"gele_a": t, "capital_usdc": PAPER_EQUITY_USD, "repartition": REPARTITION,
                                        "definition": "gain net apres frais d'un compte fictif, mesure apres le gel de chaque piste ; "
                                                      "positif = sur 30 jours glissants",
                                        "note": "ecrit une seule fois ; jamais modifie", "paper_read_only": True,
                                        "real_execution": False}, ensure_ascii=False, indent=1), encoding="utf-8")
    gel = json.loads(gel_path.read_text(encoding="utf-8"))
    etat = calculer(gel["repartition"], rendements_des_pistes(root), float(gel["capital_usdc"]))
    etat.update({"gele_le": T._jour(int(gel["gele_a"] // 86_400)), "jours_depuis_le_gel": round((t - gel["gele_a"]) / 86_400, 2),
                 "calcule_a": t, "paper_read_only": True, "real_execution": False})
    # 30 jours glissants : ecart avec la valeur du journal la plus proche de t - 30 jours (None tant que le journal est court)
    historique = []
    if (root / JOURNAL).is_file():
        for ligne in (root / JOURNAL).read_text(encoding="utf-8").splitlines():
            try:
                historique.append(json.loads(ligne))
            except ValueError:
                continue
    anciens = [h for h in historique if h.get("ts") is not None and h["ts"] <= t - 30 * 86_400]
    etat["pnl_30_jours_usdc"] = round(etat["pnl_usdc"] - anciens[-1]["pnl_usdc"], 4) if anciens else None
    etat["variations"] = ecarts(historique, etat, t)                      # hier, 7 jours, 30 jours ; total et par piste
    regles_path = root / REGLES
    if not regles_path.is_file() and ecrire:
        regles_path.write_text(json.dumps({"ecrites_a": t, **REGLES_DE_RISQUE, "note": "ecrites une seule fois, avant le resultat"},
                                          ensure_ascii=False, indent=1), encoding="utf-8")
    regles = _lire(regles_path) or REGLES_DE_RISQUE
    etat["alertes"] = alertes(etat, regles)
    if ecrire:
        (root / ETAT).write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
        with (root / JOURNAL).open("a", encoding="utf-8") as h:
            h.write(json.dumps({"ts": t, "pnl_usdc": etat["pnl_usdc"], "non_mesurees": etat["pistes_non_mesurees"],
                                "gains": {nom: l["gain_usdc"] for nom, l in etat["pistes"].items()}}) + "\n")
    return etat


def ligne_du_jour(etat: dict) -> str:
    """Une ligne lisible : le compte, puis hier, 7 jours, 30 jours (« Survie » 24)."""
    def f(x):
        return "pas encore mesurable" if x is None else "%+.2f USDC" % x["pnl_usdc"]
    v = etat.get("variations") or {}
    texte = "Compte PAPER : %+.2f USDC sur %.0f | hier %s | 7 jours %s | 30 jours %s" % (
        etat["pnl_usdc"], etat["capital_usdc"], f(v.get("1 j")), f(v.get("7 j")), f(v.get("30 j")))
    if etat.get("pistes_non_mesurees"):
        texte += " | pas encore mesurees : " + ", ".join(etat["pistes_non_mesurees"])
    for a in etat.get("alertes") or []:
        texte += " | ALERTE : " + a
    return texte


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    etat = mettre_a_jour(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps(etat, ensure_ascii=False, indent=1))
    if "pnl_usdc" in etat:
        print(ligne_du_jour(etat))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
