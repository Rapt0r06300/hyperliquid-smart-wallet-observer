"""Compare le mouvement prÃ©alable du prix Ã  la direction Copy-Vault, en PAPER exploratoire."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_diagnostic_tfi_copyvault import _selectionner  # noqa: E402
from codex_etude_reconstitution_l2 import _reference, indexer  # noqa: E402
from codex_etude_rejeu_telechargements import charger_livres  # noqa: E402
from codex_etude_taille_portefeuille import rejouer  # noqa: E402
from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _bbo_observe, _fill_observe  # noqa: E402

PARAMETRES = {"recul_ms": 10_000, "retard_max_ms": 5_000, "delai_ms": 250,
              "horizon_ms": 300_000, "taille_usd": 50, "limite": 50}


def sources() -> dict:
    noms = ("codex_etude_mouvement_precedent.py", "codex_diagnostic_tfi_copyvault.py",
            "codex_etude_rejeu_telechargements.py", "codex_etude_taille_portefeuille.py",
            "codex_etude_reconstitution_l2.py", "codex_portefeuille_delai.py")
    return {"replay": _sources(),
            "outils": {n: hashlib.sha256((RACINE / "tools" / n).read_bytes()).hexdigest() for n in noms},
            "admission": hashlib.sha256(
                (RACINE / "src/hl_observer/research/semantic_availability.py").read_bytes()
            ).hexdigest()}


def classer(ordre: dict, index: tuple[list[int], list[dict]], *, recul_ms: int,
            retard_max_ms: int) -> str:
    """Compare deux milieux de fourchette connus Ã  la rÃ©ception du signal."""
    if type(recul_ms) is not int or recul_ms <= 0 or type(retard_max_ms) is not int or retard_max_ms < 0:
        raise ValueError("fenÃªtre invalide")
    signal, sens, coin = ordre.get("signal_ts_ms"), ordre.get("direction"), ordre.get("coin")
    if (ordre.get("action") != "ADD" or not _fill_observe(ordre, externe=True)
            or type(signal) is not int or signal <= recul_ms
            or type(sens) is not int or sens not in (-1, 1)
            or not isinstance(coin, str) or not coin):
        return "SIGNAL_INCONNU"
    avant = _reference(index, signal - recul_ms, retard_max_ms)
    actuel = _reference(index, signal, retard_max_ms)
    if avant is None or actuel is None:
        return "CARNET_INSUFFISANT"
    if not all(_bbo_observe(r, coin, externe=True) for r in (avant, actuel)):
        return "CARNET_INVALIDE"
    if ((avant["connection_id"], avant["l2_gap_epoch"])
            != (actuel["connection_id"], actuel["l2_gap_epoch"])):
        return "RUPTURE_L2"
    def milieu(row: dict) -> Decimal:
        return (Decimal(str(row["bid"])) + Decimal(str(row["ask"]))) / 2
    mouvement = (milieu(actuel) - milieu(avant)) * sens
    return "ALIGNE" if mouvement > 0 else "OPPOSE" if mouvement < 0 else "STABLE"


def etudier(tranche: Path, config: dict) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if (manifeste.get("source_du_corpus") != "TELECHARGEMENTS"
            or any(manifeste.get(k) != config.get(k) for k in ("sha256_metaordres", "sha256_carnets"))
            or config.get("parametres") != PARAMETRES):
        raise ValueError("tranche ou paramÃ¨tres diffÃ©rents du prÃ©engagement")
    ordres = _selectionner(tranche, PARAMETRES["limite"], config["signal_min_ms"])
    if any(not _fill_observe(o, externe=True) for o in ordres):
        raise ValueError("signal externe non admissible")
    livres = charger_livres(tranche, {o["coin"] for o in ordres})
    index = {coin: indexer(rows) for coin, rows in livres.items()}
    groupes = {nom: [] for nom in ("ALIGNE", "OPPOSE", "STABLE")}
    comptes = Counter()
    tous = []
    for ordre in ordres:
        groupe = classer(ordre, index.get(ordre["coin"], ([], [])),
                         recul_ms=PARAMETRES["recul_ms"], retard_max_ms=PARAMETRES["retard_max_ms"])
        comptes[groupe] += 1
        if groupe in groupes:
            groupes[groupe].append(ordre)
            tous.append(ordre)
    selections = {"TEMOIN_ADMISSIBLE": tous, **groupes}
    resultats = {nom: (rejouer(rows, livres, taille=PARAMETRES["taille_usd"],
                              delai=PARAMETRES["delai_ms"], horizon=PARAMETRES["horizon_ms"])
                       if rows else None) for nom, rows in selections.items()}
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiÃ©e pendant l'Ã©tude")
    return {"signaux": len(ordres), "groupes": dict(comptes), "replays": resultats,
            "abstention_pnl_usd_exact": "0",
            "preuve_economique": False, "portee": "EXPLORATOIRE_EXTERNE_DEJA_OBSERVEE"}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, reference = a.predeclaration.read_bytes(), a.reference.read_bytes()
    config, code = json.loads(brut), sources()
    lignes = json.loads(reference).get("tranches")
    correspondances = [t for t in lignes if isinstance(t, dict) and t.get("tranche") == a.tranche.name]
    if (config.get("sources") != code or config.get("reference_sha256") != hashlib.sha256(reference).hexdigest()
            or config.get("tranche") != a.tranche.name or len(correspondances) != 1
            or any(correspondances[0].get(k) != config.get(k)
                   for k in ("sha256_metaordres", "sha256_carnets"))):
        raise ValueError("prÃ©engagement ou rÃ©fÃ©rence incompatible")
    rapport = etudier(a.tranche, config)
    if sources() != code or a.predeclaration.read_bytes() != brut or a.reference.read_bytes() != reference:
        raise ValueError("sources ou prÃ©engagement modifiÃ©s")
    rapport.update({"sources": code, "predeclaration_sha256": hashlib.sha256(brut).hexdigest()})
    with a.sortie.open("x", encoding="utf-8") as f:
        json.dump(rapport, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
    print(json.dumps({"groupes": rapport["groupes"], "preuve_economique": False}, ensure_ascii=True))


if __name__ == "__main__":
    main()
