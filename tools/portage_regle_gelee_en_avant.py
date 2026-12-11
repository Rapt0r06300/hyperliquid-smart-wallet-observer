"""Le test EN AVANT de la regle de portage gelee (2/12/2026). PAPER, lecture seule.

POURQUOI. Decision de Florent du 2/12/2026 (11:44) : le portage couvert devient candidat officiel du compte PAPER de
100 USD ; il ne sera promu que si son suivi en avant passe. La regle gelee le 1/12 (``PORTAGE_ELARGI_GEL.json``) a deja
passe une fenetre jamais regardee (19/10 - 29/11 : +0,40 % du capital, encore positif a couts doubles) et les tests de
sur-ajustement du 2/12 (PBO 5,5 a 10,7 %, Sharpe degonfle 0,93 a 1,00). Il lui manque ce que la mission appelle le
suivi en avant : des jours POSTERIEURS a tout ce qui a ete regarde.

COMMENT. Le MEME gel (regle, univers, couts, reference, critere), juge par le MEME code
(``etude_portage_elargi.evaluer_gel`` : ce fichier-la n'est pas modifie, son empreinte reste celle du gel), sur une
fenetre qui commence le 3/12/2026, apres l'ecriture de ce protocole. Depart a plat, entree et sortie payees, couts
mesures puis doubles. Le premier jugement s'ecrit une seule fois, des qu'il y a 28 jours.

CE QUE CA DEMANDE. Les jours de decembre de la source externe (CryptoHFTData) dans le coffre : tant qu'ils n'y sont
pas, l'outil repond EN_ATTENTE et n'ecrit rien.

    python tools/portage_regle_gelee_en_avant.py --pre-enregistrer
    python tools/portage_regle_gelee_en_avant.py --juger [--cache-seulement]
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
from hl_observer.strategies.active_scope import forward_paper_judge_allowed  # noqa: E402

SCHEMA = "hypersmart.portage_regle_gelee_en_avant.v1"
PRE = E.SORTIE / "PORTAGE_ELARGI_EN_AVANT_PREENREGISTREMENT.json"
VERDICT = E.SORTIE / "PORTAGE_ELARGI_VERDICT_EN_AVANT.json"

#: Verrouille par ``tests/test_portage_regle_gelee_en_avant.py``. Rien de la regle ne se rechoisit : seuls les jours.
PROTOCOLE: dict[str, Any] = {
    "du": "2026-12-03", "jours_minimum": E.JOURS_MIN_FENETRE, "critere": E.CRITERE_GEL,
    "juge": "tools/etude_portage_elargi.py::evaluer_gel, non modifie depuis le gel",
    "lecture": "Le premier jugement est ecrit une fois, sur tous les jours disponibles a partir du 3/12/2026 des qu'il y "
               "en a 28. CONFIRME : le portage a passe son suivi en avant et peut etre promu comme strategie du compte "
               "PAPER. NON_CONFIRME : il ne l'est pas. La reference « tenir HYPE + ZEC » est dite, elle ne decide pas.",
}


def gel_en_avant(gel: dict) -> dict:
    """Le MEME gel, applique a la fenetre en avant : seuls les jours changent."""
    return {**gel, "fenetre_intouchee": {"premier_jour": E.jour_utc(PROTOCOLE["du"]), "du": PROTOCOLE["du"],
                                         "jours_minimum": int(PROTOCOLE["jours_minimum"])}}


def avant_le_premier_jour(maintenant_s: float) -> bool:
    premier = dt.datetime.fromisoformat(PROTOCOLE["du"]).replace(tzinfo=dt.timezone.utc)
    return float(maintenant_s) < premier.timestamp()


def pre_enregistrer(root: Path, *, maintenant_s: float | None = None) -> dict | None:
    """Ecrit UNE fois le protocole, et seulement tant que son premier jour n'a pas commence. Un protocole existant est
    rendu tel quel ; ``None`` s'il est trop tard pour l'ecrire."""
    chemin = root / PRE
    if chemin.is_file():
        return json.loads(chemin.read_text(encoding="utf-8"))
    maintenant = time.time() if maintenant_s is None else float(maintenant_s)
    if not avant_le_premier_jour(maintenant):
        return None
    gel = json.loads((root / E.GEL).read_text(encoding="utf-8"))
    contenu = {"schema": SCHEMA, "protocole": PROTOCOLE, "gel_empreinte": gel["empreinte"], "regle": gel["regle"],
               "paires_de_l_univers": len(gel["univers"]), "reference": gel["reference"], "ecrit_a": maintenant,
               "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(maintenant)),
               "note": "ecrit une seule fois, avant le premier jour de la fenetre",
               "paper_read_only": True, "real_execution": False}
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(contenu, ensure_ascii=False, indent=1) + "\n")
    return contenu


def juger(root: Path, journaux: dict) -> dict:
    """La regle gelee sur la fenetre en avant. REFUS sans protocole ecrit d'avance ou si le gel n'est plus le sien."""
    chemin_pre, chemin_gel = root / PRE, root / E.GEL
    if not chemin_pre.is_file() or not chemin_gel.is_file():
        return {"etat": "REFUS", "note": "pas de protocole ecrit d'avance (ou pas de gel) : rien n'est juge"}
    pre, gel = (json.loads(c.read_text(encoding="utf-8")) for c in (chemin_pre, chemin_gel))
    if pre.get("gel_empreinte") != gel.get("empreinte") or pre.get("protocole") != PROTOCOLE:
        return {"etat": "REFUS", "note": "le gel ou le protocole ne sont plus ceux du pre-enregistrement : rien n'est juge"}
    return E.evaluer_gel(gel_en_avant(gel), journaux)


def consigner(root: Path, evaluation: dict) -> dict | None:
    """Le PREMIER jugement en avant, ecrit une fois. Rien n'est ecrit tant que la fenetre attend ses donnees."""
    chemin = root / VERDICT
    if chemin.is_file():
        return json.loads(chemin.read_text(encoding="utf-8"))
    if evaluation.get("etat") != "JUGE":
        return None
    contenu = {**evaluation, "consigne_a": time.time(), "note": "premier jugement en avant ; ecrit une seule fois"}
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(contenu, ensure_ascii=False, indent=1) + "\n")
    return contenu


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Test en avant de la regle de portage gelee. PAPER, lecture seule.")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--juger", action="store_true")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--cache-seulement", action="store_true", help="n'extrait rien : juge sur les jours deja en cache")
    ap.add_argument("--memoire-min-go", type=float, default=3.0, help="refuse de demarrer sous ce seuil de memoire libre")
    a = ap.parse_args(argv)
    # 11/12/2026 : juge EN AVANT, PAPER (decision deleguee par Florent) ; voir active_scope.FORWARD_PAPER_JUDGES.
    if not forward_paper_judge_allowed("carry"):
        print("DISABLED_BY_SCOPE: carry", file=sys.stderr)
        return 3
    root = Path(a.root)
    print("=== PORTAGE : REGLE GELEE EN AVANT - PAPER / LECTURE SEULE ===", flush=True)
    if a.pre_enregistrer:
        contenu = pre_enregistrer(root)
        if contenu is None:
            print("[REFUS] le premier jour de la fenetre a commence : un protocole ecrit maintenant ne serait plus ecrit d'avance.")
            return 2
        print(f"  protocole ecrit le {contenu['ecrit_le']} (gel {contenu['gel_empreinte'][:12]}, regle {contenu['regle']}) : {root / PRE}")
        return 0
    try:
        import psutil

        libre = psutil.virtual_memory().available / 1e9
        if libre < a.memoire_min_go:
            print(f"REPORTE : {libre:.1f} Go libres < {a.memoire_min_go} Go ; les collecteurs passent d'abord.", flush=True)
            return 0
    except ImportError:
        pass
    deja = root / VERDICT
    if deja.is_file():
        vu = json.loads(deja.read_text(encoding="utf-8"))
        print(f"[DEJA JUGE] {vu.get('verdict')} sur {vu.get('jours')} jours ({vu.get('du')} -> {vu.get('au')}) : le premier jugement ne se refait pas.")
        return 0
    # 11/12/2026 : sans ses entrees, le juge REFUSE en clair (avant : FileNotFoundError, cache par le refus de perimetre).
    absentes = [str(c) for c in (root / E.SORTIE / "PAIRES_CANDIDATES.json", root / E.ECARTS) if not c.is_file()]
    if absentes:
        print(f"[REFUS] entrees du gel absentes : {', '.join(absentes)} ; rien n'est juge.", flush=True)
        return 2
    paires = json.loads((root / E.SORTIE / "PAIRES_CANDIDATES.json").read_text(encoding="utf-8"))
    ecarts = json.loads((root / E.ECARTS).read_text(encoding="utf-8"))
    pc, pp, fp = E.panneaux(root, paires, cache_seulement=a.cache_seulement)
    evaluation = juger(root, E.journaux_canoniques(pc, pp, fp, paires, ecarts, jours_min=1)[0])
    if evaluation["etat"] != "JUGE":
        print(f"[{evaluation['etat']}] {evaluation.get('jours', 0)} jour(s) a partir du {PROTOCOLE['du']} pour "
              f"{PROTOCOLE['jours_minimum']} demandes. {evaluation.get('note', '')} Rien n'est ecrit.")
        return 3 if evaluation["etat"] == "EN_ATTENTE" else 2
    consigne = consigner(root, evaluation)
    r = consigne["regle"]
    print(f"  {consigne['jours']} jours ({consigne['du']} -> {consigne['au']}) | regle : {r['couts_mesures']['net_total_pct']:+.4f} % du capital "
          f"aux couts mesures, {r['couts_doubles']['net_total_pct']:+.4f} % aux couts doubles | reference : "
          f"{consigne.get('reference', {}).get('net_total_pct')} % | code identique au gel : {consigne['code_identique_au_gel']}")
    print(f"  VERDICT EN AVANT : {consigne['verdict']}  (ecrit une seule fois : {root / VERDICT})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
