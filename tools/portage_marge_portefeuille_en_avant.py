r"""SUIVI EN AVANT du portage en marge de portefeuille (6/12/2026). PAPER, lecture seule, aucun ordre.

Florent, le 6/12/2026 : « On garde ça branche le ». La mesure historique (``portage_marge_portefeuille.py``, 6/12 00:13) :
HYPE +7,31 %/an et BTC +5,01 %/an à 5 % d'intérêt, contre +4,39 et +3,01 en mode classique. Ici, le MÊME modèle est
jugé sur des jours JAMAIS VUS, à partir du ``du`` du protocole, écrit avant ce premier jour ; le pilote du labo le juge
chaque jour ; le premier verdict est écrit UNE fois, dès ``jours_minimum`` jours.

⚠ HYPOTHÈSE : un compte de plus de 10 000 $ (condition d'Hyperliquid) ; le compte PAPER de 100 $ n'y a pas droit.

Usage : ``--pre-enregistrer`` (avant le premier jour), puis ``--juger`` (chaque jour, par le pilote).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import etude_portage_elargi as E  # noqa: E402
import portage_marge_portefeuille as M  # noqa: E402
from hl_observer.strategies.active_scope import forward_paper_judge_allowed  # noqa: E402

PRE = M.SORTIE / "MARGE_PORTEFEUILLE_EN_AVANT_PREENREGISTREMENT.json"
VERDICT = M.SORTIE / "MARGE_PORTEFEUILLE_VERDICT_EN_AVANT.json"
PAIRES = E.SORTIE / "PAIRES_CANDIDATES.json"
PROTOCOLE: dict[str, Any] = {
    "du": "2026-12-07", "jours_minimum": 28, "taux": 0.05, "modele": M.PROTOCOLE,
    "critere": "CONFIRME si, sur au moins 28 jours jamais vus à partir du 7/12/2026, le rendement annualisé en marge de "
               "portefeuille (intérêt 5 %) de HYPE et BTC tenus en continu, en moyenne des deux, est positif ET supérieur "
               "au mode classique ; sinon NON_CONFIRME. Hypothèse : compte de plus de 10 000 $.",
}


def avant_le_premier_jour(maintenant_s: float) -> bool:
    premier = dt.datetime.fromisoformat(PROTOCOLE["du"]).replace(tzinfo=dt.timezone.utc)
    return float(maintenant_s) < premier.timestamp()


def pre_enregistrer(root: Path, *, maintenant_s: float | None = None) -> dict | None:
    """Écrit UNE fois le protocole, seulement avant son premier jour ; existant : rendu tel quel ; trop tard : None."""
    chemin = root / PRE
    if chemin.is_file():
        return json.loads(chemin.read_text(encoding="utf-8"))
    maintenant = time.time() if maintenant_s is None else float(maintenant_s)
    if not avant_le_premier_jour(maintenant):
        return None
    contenu = {"protocole": PROTOCOLE, "ecrit_a": maintenant,
               "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(maintenant)),
               "paper_read_only": True, "real_execution": False}
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(contenu, ensure_ascii=False, indent=1) + "\n")
    return contenu


def juger(root: Path, journaux: dict[str, Any], couts: dict[str, float]) -> dict[str, Any]:
    """Le modèle gelé sur les jours à partir du ``du`` ; REFUS sans protocole écrit d'avance (ou modifié)."""
    chemin = root / PRE
    if not chemin.is_file() or json.loads(chemin.read_text(encoding="utf-8")).get("protocole") != PROTOCOLE:
        return {"etat": "REFUS", "note": "pas de protocole écrit d'avance, ou protocole modifié : rien n'est jugé"}
    premier = E.jour_utc(PROTOCOLE["du"])
    par_paire: dict[str, Any] = {}
    jours = 0
    for sous_jacent, ltv in M.PROTOCOLE["paires"].items():
        nom = next((n for n in journaux if E.sous_jacent(n.split("|", 1)[1]).upper() == sous_jacent), None)
        if nom is None:
            continue
        j = journaux[nom]
        j = j[j.index >= premier]
        if j.empty:
            continue
        s = M.simuler_paire(j, couts[nom], ltv, levier=M.PROTOCOLE["levier"], taux=PROTOCOLE["taux"],
                            remise=M.PROTOCOLE["remise_a_niveau"])
        par_paire[sous_jacent] = {"classique": M.resumer(s["classique"]), "marge": M.resumer(s["marge"]),
                                  "distance_min_au_seuil": s["distance_min"]}
        jours = max(jours, int(s["jours"]))
    if jours < int(PROTOCOLE["jours_minimum"]) or len(par_paire) < len(M.PROTOCOLE["paires"]):
        return {"etat": "ATTEND_SES_JOURS", "jours": jours, "par_paire": par_paire}
    marge = sum(v["marge"]["annualise_pct"] for v in par_paire.values()) / len(par_paire)
    classique = sum(v["classique"]["annualise_pct"] for v in par_paire.values()) / len(par_paire)
    verdict = "CONFIRME" if marge > 0 and marge > classique else "NON_CONFIRME"
    return {"etat": "JUGE", "verdict": verdict, "jours": jours, "marge_pct_an": round(marge, 2),
            "classique_pct_an": round(classique, 2), "par_paire": par_paire}


def consigner(root: Path, evaluation: dict[str, Any]) -> dict[str, Any] | None:
    """Le PREMIER jugement, écrit une fois ; rien tant que la fenêtre attend ses jours."""
    chemin = root / VERDICT
    if chemin.is_file():
        return json.loads(chemin.read_text(encoding="utf-8"))
    if evaluation.get("etat") != "JUGE":
        return None
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps({**evaluation, "consigne_a": time.time(), "note": "premier jugement ; écrit une seule fois"},
                              ensure_ascii=False, indent=1) + "\n")
    return evaluation


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Suivi en avant du portage en marge de portefeuille (PAPER).")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--juger", action="store_true")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--cache-seulement", action="store_true", help="n'extrait rien : juge sur les jours déjà en cache")
    a = ap.parse_args(argv)
    # 11/12/2026 : juge EN AVANT, PAPER (decision deleguee par Florent) ; voir active_scope.FORWARD_PAPER_JUDGES.
    if not forward_paper_judge_allowed("carry"):
        print("DISABLED_BY_SCOPE: carry", file=sys.stderr)
        return 3
    root = Path(a.root)
    if a.pre_enregistrer:
        contenu = pre_enregistrer(root)
        print("pré-enregistré" if contenu else "[REFUS] trop tard : le premier jour a commencé", flush=True)
        return 0 if contenu else 2
    if not (root / PRE).is_file():
        print("[REFUS] pas de protocole écrit d'avance : rien n'est jugé", flush=True)
        return 2
    E._memoire_ok(3.0)
    tout = json.loads((root / PAIRES).read_text(encoding="utf-8"))
    voulus = {k.upper() for k in M.PROTOCOLE["paires"]}
    paires = [p for p in tout if E.sous_jacent(str(p.get("contrat", ""))).upper() in voulus]
    pc, pp, fp = E.panneaux(root, paires, cache_seulement=a.cache_seulement)
    ecarts = json.loads((root / E.ECARTS).read_text(encoding="utf-8")) if (root / E.ECARTS).is_file() else {}
    journaux, couts, _n = E.journaux_canoniques(pc, pp, fp, paires, ecarts, jours_min=1)
    bas_p = {c.lower(): c for c in pp.columns}
    for nom, j in journaux.items():
        colonne = bas_p.get(nom.split("|", 1)[1].lower())
        if colonne is not None:
            j["prix"] = pp[colonne].groupby(pp.index // 24).last().reindex(j.index).ffill().bfill()
    evaluation = juger(root, journaux, couts)
    consigne = consigner(root, evaluation)
    print(json.dumps({k: v for k, v in evaluation.items() if k != "par_paire"}, ensure_ascii=False), flush=True)
    if consigne:
        print(f"VERDICT (écrit une fois) : {consigne.get('verdict')}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
