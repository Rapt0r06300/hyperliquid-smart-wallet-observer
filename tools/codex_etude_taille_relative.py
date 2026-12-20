"""Étude PAPER exploratoire de la taille d'un ADD comparée aux ADD antérieurs du vault."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import median

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE, RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_audit_couverture_mouvement import PARAMETRES, echantillon  # noqa: E402
from codex_etude_rejeu_telechargements import charger_livres  # noqa: E402
from codex_etude_taille_portefeuille import rejouer  # noqa: E402
from codex_identite_etude import identite_etude  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402

PARAMETRES_ETUDE = {"fenetre_ms": 1_800_000, "historique_min": 5, "historique_max": 20,
                    "ratio_min": "1.5", "absolu_usd": "50", "taille_usd": 50,
                    "delai_ms": 250, "horizon_ms": 300_000}
OUTILS = tuple(f"tools/{nom}.py" for nom in (
    "codex_etude_taille_relative", "codex_audit_couverture_mouvement", "codex_etude_mouvement_precedent",
    "codex_etude_reconstitution_l2", "codex_etude_rejeu_telechargements", "codex_etude_taille_portefeuille",
    "codex_diagnostic_tfi_copyvault", "codex_portefeuille_delai"))


def valeur_signal(row: dict) -> Decimal | None:
    """Utilise uniquement la taille disponible à la décision, jamais le total final."""
    if row.get("action") != "ADD" or not _fill_observe(row, externe=True):
        return None
    valeur = row.get("leader_notional_usd_at_signal")
    if isinstance(valeur, bool) or not isinstance(valeur, (str, int, float, Decimal)):
        return None
    try:
        d = Decimal(str(valeur))
    except InvalidOperation:
        return None
    return d if d.is_finite() and d > 0 else None


def classer(cible: dict, historique: list[tuple[int, str, Decimal]], debut: int) -> str:
    valeur = valeur_signal(cible)
    ts = cible.get("signal_ts_ms")
    p = PARAMETRES_ETUDE
    if valeur is None or type(ts) is not int:
        return "SIGNAL_INCONNU"
    if ts - p["fenetre_ms"] < debut:
        return "FENETRE_INCOMPLETE"
    premier = cible.get("first_event_id")
    precedents = sorted((t, i, v) for t, i, v in historique
                        if ts - p["fenetre_ms"] <= t < ts and i != premier)[-p["historique_max"]:]
    if len(precedents) < p["historique_min"]:
        return "HISTORIQUE_INSUFFISANT"
    reference = median(v for _, _, v in precedents)
    return "RELATIF" if valeur >= reference * Decimal(p["ratio_min"]) else "ORDINAIRE"


def historiques(flux, cibles: list[dict]) -> dict[str, list[tuple[int, str, Decimal]]]:
    """Conserve les premières identités natives distinctes, par vault, dans un budget borné."""
    bornes: dict[str, tuple[int, int]] = {}
    for row in cibles:
        vault, ts = row.get("vault"), row.get("signal_ts_ms")
        if not isinstance(vault, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", vault) or type(ts) is not int:
            continue
        vault = vault.lower()
        a, b = bornes.get(vault, (ts, ts))
        bornes[vault] = min(a, ts), max(b, ts)
    observations: dict[str, dict[str, tuple[int, Decimal | None]]] = defaultdict(dict)
    nombre = 0
    for ligne in flux:
        if not ligne.strip():
            continue
        row = json.loads(ligne)
        vault, ts = row.get("vault"), row.get("signal_ts_ms")
        if not isinstance(vault, str) or vault.lower() not in bornes or type(ts) is not int:
            continue
        vault = vault.lower()
        debut, fin = bornes[vault]
        if not debut - PARAMETRES_ETUDE["fenetre_ms"] <= ts < fin:
            continue
        valeur, ident = valeur_signal(row), row.get("first_event_id")
        if valeur is None or not isinstance(ident, str) or not ident:
            continue
        table = observations[vault]
        observation = (ts, valeur)
        if ident not in table:
            nombre += 1
            if nombre > 100_000:
                raise ValueError("budget des historiques dépassé")
            table[ident] = observation
        elif ts < table[ident][0]:
            table[ident] = observation
        elif ts == table[ident][0] and table[ident][1] != valeur:
            table[ident] = (ts, None)  # Contradiction au premier instant observable.
    return {vault: [(t, ident, v) for ident, obs in table.items() if obs is not None
                    for t, v in [obs] if v is not None] for vault, table in observations.items()}


def sources() -> str:
    return identite_etude(RACINE, OUTILS)["sha256"]


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        cibles = echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"], PARAMETRES)
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        passes = historiques(flux, cibles)
    groupes: dict[str, list[dict]] = {k: [] for k in ("TEMOIN", "RELATIF", "ABSOLU")}
    comptes: Counter[str] = Counter()
    for row in cibles:
        vault = row.get("vault")
        if not isinstance(vault, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", vault):
            comptes["VAULT_INCONNU"] += 1
            continue
        classe = classer(row, passes.get(vault.lower(), []), manifeste["tranche_debut_ms"])
        comptes[classe] += 1
        if classe not in {"RELATIF", "ORDINAIRE"}:
            continue
        groupes["TEMOIN"].append(row)
        if classe == "RELATIF":
            groupes["RELATIF"].append(row)
        if valeur_signal(row) >= Decimal(PARAMETRES_ETUDE["absolu_usd"]):
            groupes["ABSOLU"].append(row)
    livres = charger_livres(tranche, {r["coin"] for r in groupes["TEMOIN"]})
    p = PARAMETRES_ETUDE
    replays = {k: (rejouer(v, livres, taille=p["taille_usd"], delai=p["delai_ms"], horizon=p["horizon_ms"])
                   if v else None) for k, v in groupes.items()}
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant l'étude")
    return {"classes": dict(comptes), "signaux_groupes": {k: len(v) for k, v in groupes.items()},
            "replays": replays, "preuve_economique": False,
            "limites": ["Historique externe observé, complétude non garantie.",
                        "Échantillon déjà inspecté, capital réinitialisé par groupe.",
                        "Aucun OOS ou forward indépendant."]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, ref = a.predeclaration.read_bytes(), a.reference.read_bytes()
    config, code = json.loads(pre), sources()
    manifeste = verifier_tranche_preparee(a.tranche)
    correspondances = [r for r in json.loads(ref)["tranches"] if r.get("tranche") == a.tranche.name]
    cles = ("sha256_metaordres", "sha256_carnets")
    if (config.get("sources") != code or config.get("parametres") != PARAMETRES_ETUDE
            or config.get("echantillon") != PARAMETRES or config.get("tranche") != a.tranche.name
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest() or len(correspondances) != 1
            or any(config.get(k) != manifeste.get(k) or correspondances[0].get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("préengagement ou référence incompatible")
    resultat = etudier(a.tranche)
    if code != sources() or pre != a.predeclaration.read_bytes() or ref != a.reference.read_bytes():
        raise ValueError("sources ou préengagement modifiés")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest(), "tranche": a.tranche.name})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"classes": resultat["classes"], "groupes": resultat["signaux_groupes"]}))


if __name__ == "__main__":
    main()
