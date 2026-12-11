"""PISTE LIBRE : faire passer une idée hors grammaire par le banc des hypothèses du labo (10/12/2026).

    python tools/piste_libre.py declarer DECLARATION.json        (AVANT toute mesure)
    python tools/piste_libre.py mesurer libre:nom TRADES.jsonl   (UNE fois ; le script déclaré ne doit pas avoir changé)
    python tools/piste_libre.py inscrire-verdict-passe VERDICT.json   (pistes jugées avant l'existence de cette entrée)
    python tools/piste_libre.py etat

DÉCLARATION (JSON) : ident (« libre:… »), en_clair, protocole, script (le fichier qui produira les trades),
premier_jour / dernier_jour (AAAA-MM-JJ, UTC), cout_aller_retour_pb, duree_min (facultatif, pour les bornes).
TRADES (JSONL) : une ligne par trade, {coin, minute (minute UTC de la décision), sens (+1/−1), net_pb (frais compris),
marche_pb (facultatif)}. Le script lit le COFFRE seulement ; l'outil ne lit que son résultat.

Codes : 0 fait ; 2 refusé (déclaration incomplète, déjà déclarée, déjà mesurée, script modifié, fichier invalide).
PAPER, lecture seule : rien n'est activé, un gel n'est pas une preuve (seuls les jours d'après le gel en sont une).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

from hl_observer.research import banc_hypotheses as B  # noqa: E402
from hl_observer.research import pistes_libres as P  # noqa: E402


def _maintenant() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _lire_registre(racine: Path) -> list[dict[str, Any]]:
    chemin = racine / P.REGISTRE
    if not chemin.is_file():
        return []
    lignes = []
    for brut in chemin.read_text(encoding="utf-8").splitlines():
        with contextlib.suppress(ValueError):
            lignes.append(json.loads(brut))
    return lignes


def _ajouter(racine: Path, ligne: Mapping[str, Any]) -> None:
    """Même format que le banc (``banc_des_hypotheses.ajouter``) : une ligne ajoutée, jamais réécrite."""
    chemin = racine / P.REGISTRE
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with open(chemin, "a", encoding="utf-8") as h:
        h.write(json.dumps({"a": _maintenant(), **ligne}, ensure_ascii=False) + "\n")


def _sha256(chemin: Path) -> str:
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


def _script(racine: Path, decl: Mapping[str, Any]) -> Path:
    chemin = Path(str(decl["script"]))
    return chemin if chemin.is_absolute() else racine / chemin


def _du_type(lignes: Sequence[Mapping[str, Any]], type_: str, ident: str) -> list[Mapping[str, Any]]:
    return [x for x in lignes if x.get("type") == type_ and x.get("ident") == ident]


def _registre_lisible(racine: Path) -> None:
    with contextlib.suppress(Exception):
        import registre_des_strategies

        registre_des_strategies.ecrire(racine)


def declarer(fichier: Path, racine: Path) -> int:
    try:
        decl = json.loads(Path(fichier).read_text(encoding="utf-8"))
    except (OSError, ValueError) as erreur:
        print(f"[REFUS] déclaration illisible : {erreur}")
        return 2
    erreurs = P.erreurs_de_declaration(decl) if isinstance(decl, dict) else ["la déclaration doit être un objet JSON"]
    if erreurs:
        print("[REFUS] " + " ; ".join(erreurs))
        return 2
    lignes = _lire_registre(racine)
    if _du_type(lignes, P.TYPE_CHOIX, decl["ident"]):
        print(f"[REFUS] {decl['ident']} est déjà déclarée : une piste ne se déclare qu'une fois.")
        return 2
    script = _script(racine, decl)
    if not script.is_file():
        print(f"[REFUS] script introuvable : {script}")
        return 2
    _ajouter(racine, {"type": P.TYPE_CHOIX, "ident": decl["ident"], "en_clair": decl["en_clair"], "source": "piste_libre",
                      "declaration": decl, "sha256_declaration": _sha256(Path(fichier)), "sha256_script": _sha256(script),
                      "apres_coup": False})
    print(f"Déclarée AVANT toute mesure : {decl['ident']} — {decl['en_clair']}")
    return 0


def _passage_du_banc_en_cours(racine: Path) -> bool:
    """11/12/2026 : une piste mesurée PENDANT un passage du banc a pris le même numéro que lui (n° 1234 deux fois) :
    chacun comptait ses hypothèses sans l'autre. On lit le verrou du banc (celui que ses passages posent)."""
    import banc_des_hypotheses as banc

    with contextlib.suppress(OSError, ValueError, AttributeError):
        return banc._vivant(json.loads((racine / banc.DOSSIER / banc.VERROU).read_text(encoding="utf-8")).get("pid"))
    return False


def mesurer(ident: str, fichier_trades: Path, racine: Path) -> int:
    if _passage_du_banc_en_cours(racine):
        print("[REFUS] un passage du banc tourne : mesurer après lui (sinon les deux prendraient le même numéro et "
              "chacun compterait ses hypothèses sans l'autre).")
        return 2
    lignes = _lire_registre(racine)
    choix = _du_type(lignes, P.TYPE_CHOIX, ident)
    if not choix:
        print(f"[REFUS] {ident} n'a pas été déclarée : déclarer d'abord, mesurer ensuite.")
        return 2
    if _du_type(lignes, P.TYPE_MESURE, ident):
        print(f"[REFUS] {ident} est déjà mesurée : un seul regard.")
        return 2
    decl = choix[0]["declaration"]
    script = _script(racine, decl)
    if not script.is_file() or _sha256(script) != choix[0]["sha256_script"]:
        print(f"[REFUS] le script {script} a changé depuis la déclaration (ou a disparu) : la mesure ne serait plus celle "
              "qui a été écrite d'avance.")
        return 2
    try:
        brut = [json.loads(x) for x in Path(fichier_trades).read_text(encoding="utf-8").splitlines() if x.strip()]
        trades = P.trades_depuis(brut)
        n = P.mesures_deja_faites(lignes) + 1
        bilan = P.juger(decl, trades, mesures_deja=n - 1)
    except (OSError, ValueError, TypeError) as erreur:
        print(f"[REFUS] trades invalides : {erreur}")
        return 2
    duree = int(decl.get("duree_min") or 0)
    dollars = {p: B.dollars_par_jour(bilan[p]["net_moyen_pb"], trades_par_jour=bilan[p]["trades_par_jour"], duree_min=duree)
               for p in ("decouverte", "confirmation")}
    _ajouter(racine, {"type": P.TYPE_MESURE, "n": n, "ident": ident, "en_clair": decl["en_clair"], "source": "piste_libre",
                      "bilan": bilan, "dollars_par_jour_100": dollars, "sha256_trades": _sha256(Path(fichier_trades)),
                      "regle": "BANC_BILAN", "apres_coup": False})
    if bilan["verdict"] == "RETENUE_POUR_L_AVANT":
        _, confirmation = P.decouper(P.jours_du_protocole(decl["premier_jour"], decl["dernier_jour"]))
        _ajouter(racine, {"type": P.TYPE_GEL, "ident": ident, "gel_jour": confirmation[-1], "bilan": bilan})
        print(f">>> GELÉE : « {decl['en_clair']} » se jugera seule sur les jours après le {confirmation[-1]}. "
              "Ce n'est pas encore une preuve.")
    d, c = bilan["decouverte"], bilan["confirmation"]
    print(f"Piste libre n° {n} : {decl['en_clair']}\n    découverte {d['net_moyen_pb']} pb par trade ({d['trades']} trades), "
          f"confirmation {c['net_moyen_pb']} pb par trade ({c['trades']} trades) → {bilan['verdict']}")
    _registre_lisible(racine)
    return 0


def inscrire_verdict_passe(fichier: Path, racine: Path) -> int:
    """Une piste jugée AVANT l'existence de cette entrée : son verdict est inscrit tel qu'il a été rendu, avec sa propre
    règle écrite d'avance ; il n'est PAS rejugé avec une autre règle (ce serait un second regard)."""
    try:
        passe = json.loads(Path(fichier).read_text(encoding="utf-8"))
        ident, verdict = str(passe["ident"]), str(passe["verdict"])
        en_clair, source = str(passe["en_clair"]), str(passe["preenregistrement"])
    except (OSError, ValueError, KeyError, TypeError) as erreur:
        print(f"[REFUS] verdict illisible : {erreur}")
        return 2
    lignes = _lire_registre(racine)
    if not ident.startswith("libre:") or _du_type(lignes, P.TYPE_CHOIX, ident) or _du_type(lignes, P.TYPE_MESURE, ident):
        print(f"[REFUS] {ident} : ident « libre:… » attendu, et jamais encore inscrit.")
        return 2
    n = P.mesures_deja_faites(lignes) + 1
    _ajouter(racine, {"type": P.TYPE_CHOIX, "ident": ident, "en_clair": en_clair, "source": "piste_libre",
                      "declaration": {k: passe.get(k) for k in ("ident", "en_clair", "protocole", "preenregistrement")},
                      "apres_coup": True})
    _ajouter(racine, {"type": P.TYPE_MESURE, "n": n, "ident": ident, "en_clair": en_clair, "source": "piste_libre",
                      "bilan": {"verdict": verdict, "chiffres": passe.get("chiffres"), "mesure_le": passe.get("mesure_le")},
                      "regle": "PRE_ENREGISTREMENT_D_ORIGINE", "preenregistrement": source, "apres_coup": True})
    print(f"Inscrite après coup (verdict d'origine, non rejugé) : {ident} → {verdict}")
    _registre_lisible(racine)
    return 0


def etat(racine: Path) -> int:
    lignes = _lire_registre(racine)
    mesures = {x["ident"]: x for x in lignes if x.get("type") == P.TYPE_MESURE}
    gels = {x["ident"] for x in lignes if x.get("type") == P.TYPE_GEL}
    choix = [x for x in lignes if x.get("type") == P.TYPE_CHOIX]
    print(f"Pistes libres : {len(choix)} déclarées, {len(mesures)} mesurées, {len(gels)} gelées.")
    for x in choix:
        m = mesures.get(x["ident"])
        verdict = (m or {}).get("bilan", {}).get("verdict") if m else "déclarée, pas encore mesurée"
        print(f"  - {x['ident']} : {x.get('en_clair')} → {verdict}{' (inscrite après coup)' if x.get('apres_coup') else ''}"
              f"{' — GELÉE' if x['ident'] in gels else ''}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pistes libres du banc des hypothèses (PAPER, lecture seule).")
    ap.add_argument("action", choices=("declarer", "mesurer", "inscrire-verdict-passe", "etat"))
    ap.add_argument("arguments", nargs="*")
    ap.add_argument("--racine", type=Path, default=RACINE)
    args = ap.parse_args(argv)
    racine = Path(args.racine)
    attendus = {"declarer": 1, "mesurer": 2, "inscrire-verdict-passe": 1, "etat": 0}[args.action]
    if len(args.arguments) != attendus:
        print(f"[REFUS] {args.action} attend {attendus} argument(s).")
        return 2
    if args.action == "declarer":
        return declarer(Path(args.arguments[0]), racine)
    if args.action == "mesurer":
        return mesurer(args.arguments[0], Path(args.arguments[1]), racine)
    if args.action == "inscrire-verdict-passe":
        return inscrire_verdict_passe(Path(args.arguments[0]), racine)
    return etat(racine)


if __name__ == "__main__":
    # 10/12/2026 : sortie en UTF-8 (« → » est hors cp1252 : sous une console Windows ou un journal redirigé, le
    # print planterait APRÈS la mesure écrite). Idiome commun du dépôt (tests/test_sortie_journalisable.py).
    for flux in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            flux.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
