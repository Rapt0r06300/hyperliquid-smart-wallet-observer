"""Mesure la couverture des directions antérieures du même vault et actif."""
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
from codex_identite_etude import identite_etude  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402

CONFIG = {"lookback_ms": 300_000, "max_history_ids": 100_000}
OUTILS = tuple(f"tools/{nom}.py" for nom in (
    "codex_audit_sens_recent", "codex_audit_couverture_mouvement", "codex_identite_etude",
    "codex_etude_mouvement_precedent", "codex_etude_reconstitution_l2",
    "codex_etude_rejeu_telechargements", "codex_etude_taille_portefeuille",
    "codex_diagnostic_tfi_copyvault", "codex_portefeuille_delai"))


def identite() -> str:
    return identite_etude(RACINE, OUTILS)["sha256"]


def classer(cible: dict, historique: list[tuple[int, int, str]], debut: int) -> str:
    ts, sens, premier = cible.get("signal_ts_ms"), cible.get("direction"), cible.get("first_event_id")
    if (type(ts) is not int or ts <= 0 or type(sens) is not int or sens not in (-1, 1)
            or not isinstance(premier, str) or not premier or not _fill_observe(cible, externe=True)):
        return "SIGNAL_INCONNU"
    if ts - CONFIG["lookback_ms"] < debut:
        return "FENETRE_INCOMPLETE"
    sens_vus = {direction for recu, direction, ident in historique
                if type(recu) is int and ts - CONFIG["lookback_ms"] <= recu < ts
                and type(direction) is int and direction in (-1, 1) and ident != premier}
    if len(sens_vus) == 2:
        return "MIXTE_OBSERVE"
    if not sens_vus:
        return "AUCUN_SENS_OBSERVE"
    return "MEME_SENS_OBSERVE" if sens in sens_vus else "SENS_OPPOSE_OBSERVE"


def historiques(flux, cibles: list[dict]) -> dict[tuple[str, str], list[tuple[int, int, str]]]:
    bornes: dict[tuple[str, str], tuple[int, int]] = {}
    for row in cibles:
        vault, coin, ts = row.get("vault"), row.get("coin"), row.get("signal_ts_ms")
        if isinstance(vault, str) and vault and isinstance(coin, str) and coin and type(ts) is int:
            cle = vault.lower(), coin
            debut, fin = bornes.get(cle, (ts, ts))
            bornes[cle] = min(debut, ts), max(fin, ts)
    vus: dict[tuple[str, str, str], tuple[int, int]] = {}
    for ligne in flux:
        if not ligne.strip():
            continue
        row = json.loads(ligne)
        vault, coin, ts, sens = (row.get(k) for k in ("vault", "coin", "signal_ts_ms", "direction"))
        if not isinstance(vault, str) or not isinstance(coin, str) or type(ts) is not int:
            continue
        cle = vault.lower(), coin
        if cle not in bornes or type(sens) is not int or sens not in (-1, 1):
            continue
        debut, fin = bornes[cle]
        if not debut - CONFIG["lookback_ms"] <= ts < fin or not _fill_observe(row, externe=True):
            continue
        ident = row.get("first_event_id")
        if not isinstance(ident, str) or not ident:
            continue
        cle_id, valeur = (*cle, ident), (ts, sens)
        if cle_id in vus and vus[cle_id] != valeur:
            raise ValueError("identité historique contradictoire")
        vus[cle_id] = valeur
        if len(vus) > CONFIG["max_history_ids"]:
            raise ValueError("budget historique dépassé")
    resultat = defaultdict(list)
    for (vault, coin, ident), (ts, sens) in vus.items():
        resultat[(vault, coin)].append((ts, sens, ident))
    return dict(resultat)


def mesurer(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        cibles = echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"], PARAMETRES)
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        passes = historiques(flux, cibles)
    classes = Counter()
    for row in cibles:
        vault, coin = row.get("vault"), row.get("coin")
        historique = passes.get((vault.lower(), coin), []) if isinstance(vault, str) and isinstance(coin, str) else []
        classes[classer(row, historique, manifeste["tranche_debut_ms"])] += 1
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant la mesure")
    return {"signaux": len(cibles), "classes": dict(classes), "preuve_economique": False,
            "sha256_metaordres": manifeste["sha256_metaordres"], "sha256_carnets": manifeste["sha256_carnets"],
            "limite": "Absence de sens observé sans preuve de couverture complète. Aucun PnL mesuré."}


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
            or config.get("echantillon") != PARAMETRES or config.get("tranche") != a.tranche.name
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest() or len(matches) != 1
            or any(config.get(k) != manifeste.get(k) or matches[0].get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("préengagement ou référence incompatible")
    resultat = mesurer(a.tranche)
    if code != identite() or pre != a.predeclaration.read_bytes() or ref != a.reference.read_bytes():
        raise ValueError("sources modifiées pendant la mesure")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest(), "tranche": a.tranche.name})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps(resultat["classes"]))


if __name__ == "__main__":
    main()
