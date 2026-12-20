"""Examine les refus de funding d'une étude existante sans produire de preuve PnL."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import codex_etude_desaccord_vaults as etude  # noqa: E402
from codex_etude_rejeu_telechargements import charger_livres  # noqa: E402
from codex_etude_taille_portefeuille import rejouer  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_funding_realise import taux_du_coffre  # noqa: E402


def empreinte(path: Path) -> str:
    with path.open("rb") as flux:
        return hashlib.file_digest(flux, "sha256").hexdigest()


def observer_refus(ordres: list[dict], livres: dict) -> list[dict]:
    """Conserve les entrées rejetées par le replay exact de l'étude."""
    refus = []
    executer = replay.execute_metaorder

    def observer(ordre, *args, **kwargs):
        resultat, raison = executer(ordre, *args, **kwargs)
        if resultat is None and raison == "FUNDING_RATES_UNAVAILABLE":
            refus.append(ordre)
        return resultat, raison

    with patch.object(replay, "execute_metaorder", observer):
        rejouer(ordres, livres, taille=etude.CONFIG["notional_usd"],
                delai=etude.CONFIG["delay_ms"], horizon=etude.CONFIG["holding_ms"])
    return refus


def reexaminer(ordre: dict, livres: list[dict], taux: dict, couverture: tuple[int, int]) -> str:
    """Un taux seul ne permet pas de valoriser le règlement au prix oracle."""
    resultat, raison = replay.execute_metaorder(
        ordre, livres, horizon_ms=etude.CONFIG["holding_ms"],
        copy_delay_ms=etude.CONFIG["delay_ms"], notional_usd=etude.CONFIG["notional_usd"],
        require_causal_books=True, taux_funding=taux or None,
        couverture_funding_ms=couverture if taux else None,
    )
    if resultat is not None:
        raise ValueError("un taux seul ne prouve pas le règlement au prix oracle")
    return raison


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tranche", type=Path)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    pre, ref = args.predeclaration.read_bytes(), args.reference.read_bytes()
    config = json.loads(pre)
    manifeste = etude.verifier_tranche_preparee(args.tranche)
    if (config["sources"] != etude.identite() or config["tranche"] != args.tranche.name
            or config["reference_sha256"] != hashlib.sha256(ref).hexdigest()
            or any(config[k] != manifeste[k] for k in ("sha256_metaordres", "sha256_carnets"))):
        raise ValueError("entrées différentes de l'étude préenregistrée")
    index = RACINE / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index_sha, code_sha = empreinte(index), empreinte(Path(__file__))
    with (args.tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        cibles = etude.audit.echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"],
                                        etude.audit.PARAMETRES)
    with (args.tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        passes = etude.historiques(flux, cibles)
    ordres = [row for row in cibles if etude.classer(
        row, passes.get(row.get("coin"), []), manifeste["tranche_debut_ms"]) in etude.GROUPES]
    livres = charger_livres(args.tranche, {r["coin"] for r in ordres})
    refus = observer_refus(ordres, livres)
    observations = []
    audit = None
    if refus:
        debut = min(r["signal_ts_ms"] for r in refus) - 3_600_000
        fin = max(r["signal_ts_ms"] for r in refus) + 3_600_000
        taux, audit = taux_du_coffre(RACINE, coins=sorted({r["coin"] for r in refus}),
                                    debut_ms=debut, fin_ms=fin)
        for ordre in refus:
            observations.append({
                "metaorder_id": ordre["metaorder_id"], "coin": ordre["coin"],
                "signal_ts_ms": ordre["signal_ts_ms"],
                "raison_sans_taux": "FUNDING_RATES_UNAVAILABLE",
                "raison_avec_taux": reexaminer(ordre, livres.get(ordre["coin"], []), taux, (debut, fin)),
            })
    if (index_sha != empreinte(index) or code_sha != empreinte(Path(__file__))
            or config["sources"] != etude.identite()
            or pre != args.predeclaration.read_bytes() or ref != args.reference.read_bytes()
            or manifeste != etude.verifier_tranche_preparee(args.tranche)):
        raise ValueError("entrées modifiées pendant le diagnostic")
    rapport = {
        "statut": "DIAGNOSTIC_TECHNIQUE", "preuve_economique": False,
        "sources_etude": config["sources"], "diagnostic_sha256": code_sha,
        "index_sha256": index_sha, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
        "reference_sha256": hashlib.sha256(ref).hexdigest(),
        "audit_funding": audit, "refus": observations,
    }
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"refus": len(observations), "statut": rapport["statut"]}))


if __name__ == "__main__":
    main()
