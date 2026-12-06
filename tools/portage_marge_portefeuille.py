r"""PORTAGE EN MARGE DE PORTEFEUILLE — que vaudrait le portage si le comptant garantissait le contrat ? (6/12/2026)

PAPER, lecture seule. DEMANDE DE FLORENT, le 6/12/2026 : « On prend ça mais faut faire énormément mieux », puis « Go ».
La « portfolio margin » d'Hyperliquid (documentation officielle lue le 6/12, bêta sur le réseau principal depuis le
25/06/2026) laisse le comptant (HYPE : LTV 0,65 ; BTC : LTV 0,5) garantir la vente du contrat : le portage immobilise
~1 unité de capital au lieu de 2. ⚠ Exige un compte > 10 000 $ : le compte PAPER (100 $) n'y a PAS droit ; ceci MESURE ce
que le mode vaudrait, rien de plus.

MODÈLE, ÉCRIT AVANT DE LE MESURER (``PROTOCOLE``, gelé par ``--preenregistrer``) :
* paires HYPE et BTC tenues en continu (comptant acheté, contrat vendu, même taille), sur tous les jours où la paire passe
  les filtres de l'étude du 1/12 (``etude_portage_elargi.journal_paire``) ; résultat du jour = funding + couverture ;
  coût d'un aller-retour MESURÉ payé à l'entrée et à la sortie, et à chaque REMISE À NIVEAU ;
* classique : capital = 2 × la taille (comptant + marge du contrat) ;
* marge de portefeuille : capital = 1 × la taille ; emprunt = marge initiale (taille / levier) + perte latente du contrat
  quand le prix monte ; intérêt continu au taux annuel déclaré, sur l'emprunt ;
* liquidation partielle quand l'emprunt dépasse valeur du comptant × (LTV + (1 − LTV) / 2) (règle officielle) ; remise à
  niveau (coût payé, emprunt soldé) dès que le prix a bougé de ``remise_a_niveau`` depuis la dernière ;
* rendu : rendement annualisé du capital dans les deux modes (taux d'intérêt 5 % puis 10 %), t de Newey-West, et la plus
  petite distance au seuil de liquidation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import etude_portage_elargi as E  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "portage_marge_portefeuille"
PROTOCOLE: dict[str, Any] = {
    "paires": {"HYPE": 0.65, "BTC": 0.5},                   # sous-jacent -> LTV officielle
    "levier": 5.0,
    "taux_annuels": [0.05, 0.10],
    "remise_a_niveau": 0.5,                                 # prix ±50 % depuis la dernière remise à niveau
    "source": "documentation officielle Hyperliquid, portfolio margin, lue le 6/12/2026",
}


def simuler_paire(j: Any, cout: float, ltv: float, *, levier: float, taux: float, remise: float) -> dict[str, Any]:
    """Journal quotidien d'UNE paire tenue en continu : rendements du capital (classique, marge de portefeuille) et
    distance au seuil de liquidation. ``j`` : index = jour, colonnes funding, couverture, rapport_fin (log du rapport)."""
    if j is None or len(j) == 0:
        return {"jours": 0}
    import numpy as np

    rendement_brut = (j["funding"] + j["couverture"]).to_numpy(dtype=float)
    # Le risque d'emprunt suit le prix du CONTRAT (colonne « prix », dernier prix de chaque jour) ; sans elle, prix
    # constant (aucun emprunt au-delà de la marge initiale).
    p = j["prix"].to_numpy(dtype=float) if "prix" in j.columns else np.ones(len(j))
    classique, marge, distances = [], [], []
    reference = p[0]
    dernier = len(j) - 1
    for i in range(len(j)):
        cout_jour = (cout if i == 0 else 0.0) + (cout if i == dernier else 0.0)      # entrée, puis sortie au dernier jour
        x = p[i] / reference
        emprunt = 1.0 / levier + max(0.0, x - 1.0)          # en unités de taille initiale
        valeur = x                                          # valeur du comptant
        seuil = valeur * (ltv + (1.0 - ltv) / 2.0)
        distances.append(1.0 - emprunt / seuil)
        if abs(x - 1.0) >= remise:                          # remise à niveau : on repart de ce prix, coût payé
            cout_jour += cout
            reference = p[i]
        r = rendement_brut[i] - cout_jour
        classique.append(r / 2.0)
        marge.append(r - emprunt * taux / 365.0)
    return {"jours": len(j), "classique": classique, "marge": marge, "distance_min": round(float(min(distances)), 4)}


def resumer(r: list[float]) -> dict[str, Any]:
    import pandas as pd

    s = pd.Series(r, dtype=float)
    if s.empty:
        return {"jours": 0}
    return {"jours": int(len(s)), "annualise_pct": round(100 * 365 * float(s.mean()), 2),
            "t_newey_west": round(float(E.t_newey_west(s)), 2) if len(s) >= 10 else None}


def _empreinte(objet: Any) -> str:
    return hashlib.sha256(json.dumps(objet, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Portage en marge de portefeuille (PAPER, mesure seulement).")
    groupe = ap.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--preenregistrer", action="store_true")
    groupe.add_argument("--mesurer", action="store_true")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--paires", default="")
    a = ap.parse_args(argv)
    root = Path(a.root)
    dossier = root / SORTIE
    dossier.mkdir(parents=True, exist_ok=True)
    pre, res = dossier / "MARGE_PORTEFEUILLE_PREENREGISTREMENT.json", dossier / "MARGE_PORTEFEUILLE_RESULTAT.json"
    if a.preenregistrer:
        if pre.exists():
            print(f"[REFUS] déjà pré-enregistré : {pre}")
            return 2
        pre.write_text(json.dumps({"protocole": PROTOCOLE, "empreinte": _empreinte(PROTOCOLE),
                                   "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "paper_read_only": True},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"pré-enregistré : {pre}")
        return 0
    if res.exists():
        print(f"[REFUS] déjà mesuré une fois : {res}")
        return 2
    gele = json.loads(pre.read_text(encoding="utf-8")) if pre.exists() else {}
    if gele.get("empreinte") != _empreinte(PROTOCOLE) or not a.paires:
        print("[REFUS] pas de pré-enregistrement, protocole modifié, ou --paires manquant : rien n'est mesuré.")
        return 2
    E._memoire_ok(4.0)
    paires = json.loads(Path(a.paires).read_text(encoding="utf-8"))
    pc, pp, fp = E.panneaux(root, paires, cache_seulement=True)
    ecarts = json.loads((root / E.ECARTS).read_text(encoding="utf-8")) if (root / E.ECARTS).is_file() else {}
    journaux, couts, _negociable = E.journaux_canoniques(pc, pp, fp, paires, ecarts)
    bas_p = {c.lower(): c for c in pp.columns}
    resultat: dict[str, Any] = {}
    for sous_jacent, ltv in PROTOCOLE["paires"].items():
        nom = next((n for n in journaux if E.sous_jacent(n.split("|", 1)[1]).upper() == sous_jacent), None)
        if nom is None:
            resultat[sous_jacent] = {"statut": "ABSENT_DES_DONNEES"}
            continue
        j = journaux[nom].copy()
        colonne = bas_p.get(nom.split("|", 1)[1].lower())
        if colonne is not None:
            prix_jour = pp[colonne].groupby(pp.index // 24).last()
            j["prix"] = prix_jour.reindex(j.index).ffill().bfill()
        par_taux = {}
        for taux in PROTOCOLE["taux_annuels"]:
            s = simuler_paire(j, couts[nom], ltv, levier=PROTOCOLE["levier"], taux=taux,
                              remise=PROTOCOLE["remise_a_niveau"])
            par_taux[f"{int(taux * 100)}%"] = {"classique": resumer(s["classique"]), "marge": resumer(s["marge"]),
                                               "distance_min_au_seuil": s["distance_min"]}
        resultat[sous_jacent] = {"paire": nom, "cout_aller_retour": couts[nom], **par_taux}
        for k, v in par_taux.items():
            print(f"{sous_jacent} taux {k} : classique {v['classique'].get('annualise_pct')} %/an | marge de portefeuille "
                  f"{v['marge'].get('annualise_pct')} %/an (t {v['marge'].get('t_newey_west')}) | distance min au seuil "
                  f"{v['distance_min_au_seuil']}", flush=True)
    res.write_text(json.dumps({"empreinte": gele["empreinte"], "resultat": resultat,
                               "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
