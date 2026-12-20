"""Compare deux règles temporelles de convergence sur un corpus externe exploratoire."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from bisect import bisect_left
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE, RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from tools import codex_etude_desaccord_vaults as base  # noqa: E402
from tools.codex_identite_etude import identite_etude  # noqa: E402

CONFIG = {
    "lookback_ms": 300_000,
    "recent_ms": 30_000,
    "dispersion_ms": 10_000,
    "delay_ms": 250,
    "holding_ms": 30_000,
    "notional_usd": 50,
}
CLASSES = ("ALIGNE_RECENT", "ALIGNE_ANCIEN", "OPPOSE_OBSERVE", "MIXTE_OBSERVE",
           "AUCUN_AUTRE_OBSERVE", "FENETRE_INCOMPLETE", "SIGNAL_INCONNU")


def identite() -> str:
    outils = (*base.OUTILS, "tools/codex_etude_age_convergence.py")
    return identite_etude(RACINE, outils)["sha256"]


def classer(cible: dict, historique: list[tuple[int, int, str, str]], debut: int) -> dict:
    """Ne regarde que les réceptions strictement antérieures, hors du vault cible."""
    classe = base.classer(cible, historique, debut)
    if classe not in ("ALIGNE_OBSERVE", "OPPOSE_OBSERVE", "MIXTE_OBSERVE", "AUCUN_AUTRE_OBSERVE"):
        return {"classe": classe, "age_ms": None, "vaults_alignes": None, "etagee": None}
    ts, sens = cible["signal_ts_ms"], cible["direction"]
    vault, ident = cible["vault"].lower(), cible["first_event_id"]
    a = bisect_left(historique, (ts - CONFIG["lookback_ms"],))
    b = bisect_left(historique, (ts,))
    derniers: dict[str, int] = {}
    for recu, direction, autre, evenement in historique[a:b]:
        if autre.lower() == vault or evenement == ident or direction != sens:
            continue
        derniers[autre.lower()] = max(recu, derniers.get(autre.lower(), recu))
    if classe != "ALIGNE_OBSERVE" or not derniers:
        return {"classe": classe, "age_ms": None, "vaults_alignes": len(derniers), "etagee": False}
    instants = list(derniers.values())
    age = ts - max(instants)
    etagee = len(instants) >= 2 and max(instants) - min(instants) >= CONFIG["dispersion_ms"]
    return {"classe": "ALIGNE_RECENT" if age <= CONFIG["recent_ms"] else "ALIGNE_ANCIEN",
            "age_ms": age, "vaults_alignes": len(instants), "etagee": etagee}


def ecart(resultat: dict | None, temoin: dict | None) -> str | None:
    if not resultat or not temoin:
        return None
    a = resultat.get("pnl_paper_exploratoire_exact_usd")
    b = temoin.get("pnl_paper_exploratoire_exact_usd")
    if a is None or b is None:
        return None
    try:
        gauche, droite = Decimal(str(a)), Decimal(str(b))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not gauche.is_finite() or not droite.is_finite():
        return None
    return str(gauche - droite)


def etudier(tranche: Path) -> dict:
    manifeste = base.verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        cibles = base.audit.echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"],
                                        base.audit.PARAMETRES)
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        historique = base.historiques(flux, cibles)
    groupes = {k: [] for k in ("TEMOIN", "ALIGNE_RECENT", "ALIGNE_ANCIEN", "ETAGEE")}
    comptes = Counter()
    for cible in cibles:
        resultat = classer(cible, historique.get(cible.get("coin"), []), manifeste["tranche_debut_ms"])
        classe = resultat["classe"]
        comptes[classe] += 1
        if classe in CLASSES[:5]:
            groupes["TEMOIN"].append(cible)
            if classe in ("ALIGNE_RECENT", "ALIGNE_ANCIEN"):
                groupes[classe].append(cible)
            if resultat["etagee"] is True:
                groupes["ETAGEE"].append(cible)
    livres = base.charger_livres(tranche, {r["coin"] for r in groupes["TEMOIN"]})
    replays = {
        nom: (base.rejouer(rows, livres, taille=CONFIG["notional_usd"],
                           delai=CONFIG["delay_ms"], horizon=CONFIG["holding_ms"]) if rows else None)
        for nom, rows in groupes.items()
    }
    if base.verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant l'étude")
    return {
        "classes": dict(comptes), "signaux_groupes": {k: len(v) for k, v in groupes.items()},
        "replays": replays,
        "ecart_net_vs_temoin": {k: ecart(replays[k], replays["TEMOIN"])
                                 for k in ("ALIGNE_RECENT", "ALIGNE_ANCIEN", "ETAGEE")},
        "preuve_economique": False,
        "limites": ["Corpus externe déjà exploré, sans preuve OOS ou forward.",
                    "Vaults distincts ne signifient pas indépendants.",
                    "Les groupes récents et étagés peuvent se chevaucher.",
                    "Une observation absente ne prouve pas une absence d'activité.",
                    "Chaque portefeuille est rejoué séparément avec 100 USD et les mêmes règles."],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tranche", type=Path)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    pre, ref, code = args.predeclaration.read_bytes(), args.reference.read_bytes(), identite()
    config = json.loads(pre)
    manifeste = base.verifier_tranche_preparee(args.tranche)
    correspondances = [r for r in json.loads(ref)["tranches"] if r.get("tranche") == args.tranche.name]
    cles = ("sha256_metaordres", "sha256_carnets")
    if (config.get("sources") != code or config.get("parametres") != CONFIG
            or config.get("mode") != "EXPLORATORY_EXTERNAL_ALREADY_SEEN"
            or config.get("tranche") != args.tranche.name or config.get("echantillon") != base.audit.PARAMETRES
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest()
            or len(correspondances) != 1
            or any(config.get(k) != manifeste.get(k) or correspondances[0].get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("préengagement ou référence incompatible")
    resultat = etudier(args.tranche)
    if code != identite() or pre != args.predeclaration.read_bytes() or ref != args.reference.read_bytes():
        raise ValueError("sources modifiées pendant l'étude")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest(), "tranche": args.tranche.name})
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"classes": resultat["classes"], "groupes": resultat["signaux_groupes"]}, ensure_ascii=True))


if __name__ == "__main__":
    main()
