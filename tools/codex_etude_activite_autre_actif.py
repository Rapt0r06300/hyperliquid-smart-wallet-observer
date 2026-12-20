"""Étude exploratoire de l'activité antérieure du même vault sur d'autres actifs."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_audit_couverture_mouvement import PARAMETRES, echantillon  # noqa: E402
from codex_etude_rejeu_telechargements import charger_livres  # noqa: E402
from codex_etude_taille_portefeuille import rejouer  # noqa: E402
from codex_identite_etude import identite_etude  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402

CONFIG = {"lookback_ms": 300_000, "delay_ms": 250, "holding_ms": 30_000,
          "notional_usd": 50, "max_history_ids": 100_000}
OUTILS = tuple(f"tools/{nom}.py" for nom in (
    "codex_etude_activite_autre_actif", "codex_audit_couverture_mouvement",
    "codex_etude_taille_portefeuille", "codex_etude_rejeu_telechargements",
    "codex_identite_etude", "codex_portefeuille_delai", "codex_etude_mouvement_precedent",
    "codex_etude_reconstitution_l2", "codex_diagnostic_tfi_copyvault"))


def identite() -> str:
    return identite_etude(RACINE, OUTILS)["sha256"]


def classer(cible: dict, historique: list[tuple[int, str, str]], debut: int) -> str:
    ts, coin, premier = cible.get("signal_ts_ms"), cible.get("coin"), cible.get("first_event_id")
    if (type(ts) is not int or ts <= 0 or not isinstance(coin, str) or not coin
            or not isinstance(premier, str) or not premier or not _fill_observe(cible, externe=True)):
        return "SIGNAL_INCONNU"
    if ts - CONFIG["lookback_ms"] < debut:
        return "FENETRE_INCOMPLETE"
    for recu, autre_coin, ident in historique:
        if (type(recu) is int and ts - CONFIG["lookback_ms"] <= recu < ts
                and autre_coin != coin and ident != premier):
            return "AUTRE_ACTIF_OBSERVE"
    return "AUCUNE_AUTRE_OBSERVATION"


def historiques(flux, cibles: list[dict]) -> dict[str, list[tuple[int, str, str]]]:
    bornes: dict[str, tuple[int, int]] = {}
    for cible in cibles:
        vault, ts = cible.get("vault"), cible.get("signal_ts_ms")
        if isinstance(vault, str) and vault and type(ts) is int:
            vault = vault.lower()
            debut, fin = bornes.get(vault, (ts, ts))
            bornes[vault] = min(debut, ts), max(fin, ts)
    vus: dict[tuple[str, str], tuple[int, str]] = {}
    for ligne in flux:
        if not ligne.strip():
            continue
        row = json.loads(ligne)
        vault, ts = row.get("vault"), row.get("signal_ts_ms")
        if not isinstance(vault, str) or vault.lower() not in bornes or type(ts) is not int:
            continue
        vault = vault.lower()
        debut, fin = bornes[vault]
        if not debut - CONFIG["lookback_ms"] <= ts < fin or not _fill_observe(row, externe=True):
            continue
        coin, ident = row.get("coin"), row.get("first_event_id")
        if not isinstance(coin, str) or not coin or not isinstance(ident, str) or not ident:
            continue
        cle, valeur = (vault, ident), (ts, coin)
        if cle in vus and vus[cle] != valeur:
            raise ValueError("identité historique contradictoire")
        vus[cle] = valeur
        if len(vus) > CONFIG["max_history_ids"]:
            raise ValueError("budget historique dépassé")
    resultat = defaultdict(list)
    for (vault, ident), (ts, coin) in vus.items():
        resultat[vault].append((ts, coin, ident))
    return dict(resultat)


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        cibles = echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"], PARAMETRES)
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        passes = historiques(flux, cibles)
    groupes = {k: [] for k in ("TEMOIN", "AUTRE_ACTIF_OBSERVE", "AUCUNE_AUTRE_OBSERVATION")}
    comptes = Counter()
    for cible in cibles:
        vault = cible.get("vault")
        if not isinstance(vault, str) or not vault:
            comptes["VAULT_INCONNU"] += 1
            continue
        classe = classer(cible, passes.get(vault.lower(), []), manifeste["tranche_debut_ms"])
        comptes[classe] += 1
        if classe in groupes:
            groupes[classe].append(cible)
            groupes["TEMOIN"].append(cible)
    livres = charger_livres(tranche, {r["coin"] for r in groupes["TEMOIN"]})
    replays = {k: (rejouer(v, livres, taille=CONFIG["notional_usd"], delai=CONFIG["delay_ms"],
                           horizon=CONFIG["holding_ms"]) if v else None) for k, v in groupes.items()}
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant l'étude")
    return {"classes": dict(comptes), "signaux_groupes": {k: len(v) for k, v in groupes.items()},
            "replays": replays, "preuve_economique": False,
            "limites": ["Absence d'observation sans garantie de couverture historique.",
                        "Groupes non appariés par vault et heure, capital séparé.",
                        "Échantillon exploratoire, aucun OOS ni forward."]}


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
    correspondances = [r for r in json.loads(ref)["tranches"] if r.get("tranche") == a.tranche.name]
    cles = ("sha256_metaordres", "sha256_carnets")
    if (config.get("sources") != code or config.get("parametres") != CONFIG
            or config.get("echantillon") != PARAMETRES or config.get("tranche") != a.tranche.name
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest() or len(correspondances) != 1
            or any(config.get(k) != manifeste.get(k) or correspondances[0].get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("préengagement ou référence incompatible")
    resultat = etudier(a.tranche)
    if code != identite() or pre != a.predeclaration.read_bytes() or ref != a.reference.read_bytes():
        raise ValueError("sources modifiées pendant l'étude")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest(), "tranche": a.tranche.name})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"classes": resultat["classes"], "groupes": resultat["signaux_groupes"]}))


if __name__ == "__main__":
    main()
