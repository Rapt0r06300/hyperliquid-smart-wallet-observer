"""Étudie le veto de désaccord entre vaults sur des signaux externes déjà observés."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import codex_audit_sens_recent as audit  # noqa: E402
from codex_etude_rejeu_telechargements import charger_livres  # noqa: E402
from codex_etude_taille_portefeuille import rejouer  # noqa: E402
from codex_identite_etude import identite_etude  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402

CONFIG = {"lookback_ms": 300_000, "max_history_ids": 100_000, "delay_ms": 250,
          "holding_ms": 30_000, "notional_usd": 50}
GROUPES = ("ALIGNE_OBSERVE", "OPPOSE_OBSERVE", "MIXTE_OBSERVE", "AUCUN_AUTRE_OBSERVE")
OUTILS = (*audit.OUTILS, "tools/codex_etude_desaccord_vaults.py", "tools/codex_etude_taille_portefeuille.py")


def identite() -> str:
    return identite_etude(RACINE, OUTILS)["sha256"]


def historiques(flux, cibles: list[dict]) -> dict[str, list[tuple[int, int, str, str]]]:
    bornes: dict[str, tuple[int, int]] = {}
    for row in cibles:
        coin, ts = row.get("coin"), row.get("signal_ts_ms")
        if isinstance(coin, str) and coin and type(ts) is int:
            debut, fin = bornes.get(coin, (ts, ts))
            bornes[coin] = min(debut, ts), max(fin, ts)
    vus: dict[tuple[str, str], tuple[str, int, int]] = {}
    for ligne in flux:
        if not ligne.strip():
            continue
        row = json.loads(ligne)
        coin, ts, sens = (row.get(k) for k in ("coin", "signal_ts_ms", "direction"))
        vault, ident = row.get("vault"), row.get("first_event_id")
        if (not isinstance(coin, str) or coin not in bornes or type(ts) is not int
                or type(sens) is not int or sens not in (-1, 1)
                or not isinstance(vault, str) or not vault or not isinstance(ident, str) or not ident
                or not _fill_observe(row, externe=True)):
            continue
        debut, fin = bornes[coin]
        if not debut - CONFIG["lookback_ms"] <= ts < fin:
            continue
        cle, valeur = (vault.lower(), ident), (coin, ts, sens)
        if cle in vus and vus[cle] != valeur:
            raise ValueError("identité historique contradictoire")
        vus[cle] = valeur
        if len(vus) > CONFIG["max_history_ids"]:
            raise ValueError("budget historique dépassé")
    resultat = defaultdict(list)
    for (vault, ident), (coin, ts, sens) in vus.items():
        resultat[coin].append((ts, sens, vault, ident))
    return {coin: sorted(rows) for coin, rows in resultat.items()}


def classer(cible: dict, historique: list[tuple[int, int, str, str]], debut: int) -> str:
    ts, sens, vault, ident = (cible.get(k) for k in ("signal_ts_ms", "direction", "vault", "first_event_id"))
    if (type(ts) is not int or ts <= 0 or type(sens) is not int or sens not in (-1, 1)
            or not isinstance(vault, str) or not vault or not isinstance(ident, str) or not ident
            or not _fill_observe(cible, externe=True)):
        return "SIGNAL_INCONNU"
    if ts - CONFIG["lookback_ms"] < debut:
        return "FENETRE_INCOMPLETE"
    a = bisect_left(historique, (ts - CONFIG["lookback_ms"],))
    b = bisect_left(historique, (ts,))
    sens_vus = {direction for _, direction, autre_vault, evenement in historique[a:b]
                if autre_vault != vault.lower() and evenement != ident}
    if len(sens_vus) == 2:
        return "MIXTE_OBSERVE"
    if not sens_vus:
        return "AUCUN_AUTRE_OBSERVE"
    return "ALIGNE_OBSERVE" if sens in sens_vus else "OPPOSE_OBSERVE"


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        cibles = audit.echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"], audit.PARAMETRES)
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        passes = historiques(flux, cibles)
    groupes = {k: [] for k in ("TEMOIN", "VETO_OPPOSITION", *GROUPES)}
    comptes = Counter()
    for row in cibles:
        classe = classer(row, passes.get(row.get("coin"), []), manifeste["tranche_debut_ms"])
        comptes[classe] += 1
        if classe in GROUPES:
            groupes[classe].append(row)
            groupes["TEMOIN"].append(row)
            if classe in ("ALIGNE_OBSERVE", "AUCUN_AUTRE_OBSERVE"):
                groupes["VETO_OPPOSITION"].append(row)
    livres = charger_livres(tranche, {r["coin"] for r in groupes["TEMOIN"]})
    replays = {k: (rejouer(v, livres, taille=CONFIG["notional_usd"], delai=CONFIG["delay_ms"],
                           horizon=CONFIG["holding_ms"]) if v else None) for k, v in groupes.items()}
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant l’étude")
    return {"classes": dict(comptes), "signaux_groupes": {k: len(v) for k, v in groupes.items()},
            "replays": replays, "preuve_economique": False,
            "limites": ["Les adresses distinctes ne prouvent pas des leaders indépendants.",
                        "Absence d’opposition observée sans preuve de couverture complète.",
                        "Échantillon déjà exploré, sans OOS ni forward ; groupes non appariés."]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, ref, code = a.predeclaration.read_bytes(), a.reference.read_bytes(), identite()
    config = json.loads(pre)
    manifeste = verifier_tranche_preparee(a.tranche)
    matches = [r for r in json.loads(ref)["tranches"] if r.get("tranche") == a.tranche.name]
    cles = ("sha256_metaordres", "sha256_carnets")
    if (config.get("sources") != code or config.get("parametres") != CONFIG
            or config.get("echantillon") != audit.PARAMETRES or config.get("tranche") != a.tranche.name
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest() or len(matches) != 1
            or any(config.get(k) != manifeste.get(k) or matches[0].get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("préengagement ou référence incompatible")
    resultat = etudier(a.tranche)
    if code != identite() or pre != a.predeclaration.read_bytes() or ref != a.reference.read_bytes():
        raise ValueError("sources modifiées pendant l’étude")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest(), "tranche": a.tranche.name})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"classes": resultat["classes"], "groupes": resultat["signaux_groupes"]}))


if __name__ == "__main__":
    main()
