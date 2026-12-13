"""(e) BASELINE contre CHALLENGERS, nets apres couts, sur le MEME corpus — et (f) leakage.

    tools/python/python.exe -X utf8 tools/comparer_baseline_challengers.py

POURQUOI CET OUTIL. Le point (e) du contrat demande de comparer la baseline et les challengers
APRES frais, ou de prouver le manque de donnees. Jusqu'au 19/11/2026 la reponse etait « la
baseline rend `None` », sans dire pourquoi. Les deux causes sont maintenant mesurees :

  * l'horizon du gel vaut 1 h, et a 1 h **aucun episode ne se ferme** sur ce corpus (la connexion
    L2 ne tient pas si longtemps) -- d'ou `None`, pas « pas d'edge » ;
  * le gel portait un verrou de profit de 4 USD/jour, soit 0,59 USD a 100 USD de capital, quand
    les challengers explorent avec ce verrou neutralise. On comparait deux regles differentes.

Cet outil rejoue donc la baseline a armes egales -- capital du contrat, verrou neutralise, meme
corpus, meme fenetre TRAIN -- sur chaque horizon du domaine, et la situe dans la distribution des
challengers reellement archives. Tout est NET : le moteur applique frais, spread, profondeur et
capacite avant de rendre son `net_pnl_usd`.

CE QU'IL NE FAIT PAS. Il n'ouvre ni VALIDATION ni OOS. Le controle de fuite verifie la STRUCTURE
des fenetres (ordre, disjonction, purge) et la causalite des carnets retenus, ce qui se fait sans
lire les segments tenus a l'ecart. Les regarder « pour voir » brulerait la seule donnee capable de
trancher plus tard.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
import sys
from collections import Counter
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

_RACINE = Path(__file__).resolve().parents[1]
for _chemin in (_RACINE / "src", _RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

from audit_selection_labo import BORNES_PAR_DEFAUT, gel_au_contrat  # noqa: E402

from hl_observer.backtesting import copy_vault_local_lab as _local_lab  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import (  # noqa: E402
    ecart_avec_le_manifeste,
    entrees_de_phase_2,
)
from hl_observer.backtesting.copy_vault_v21_frozen import (  # noqa: E402
    evaluate_frozen_v21_segment,
)
from hl_observer.contrat_paper import PAPER_EQUITY_USD  # noqa: E402
from hl_observer.simulation.economic_freeze_registry import parameter_hash  # noqa: E402

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CHECKPOINT_SCHEMA = "hypersmart.copy_vault_search_checkpoint.v2"
_ACCEPTED_CHECKPOINT_STATES = {
    "SEARCH_SPACE_EXHAUSTED", "BOUNDED_TRAIN_SEARCH_BATCH_COMPLETE",
}


def _sha256_value(value: object) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def comparer_temoins_oos(
    bras: Mapping[str, Any], *, jours_attendus: list[str], fin_train: str,
) -> dict[str, Any]:
    """Compare trois recus sur les jours fixes. En amont, verifier la certification et
    le gel du seuil, des regles et des couts : cette fonction ne les certifie pas.
    Les couts sont signes et deja decomptes une fois du brut par le producteur.
    """
    def jour_utc(valeur: str) -> date:
        if not isinstance(valeur, str):
            raise ValueError("jour UTC attendu")
        jour = date.fromisoformat(valeur)
        if jour.isoformat() != valeur:
            raise ValueError("jour UTC non canonique")
        return jour

    def montant(valeur: Any) -> Decimal:
        if type(valeur) not in (str, int, float) or not re.fullmatch(r"[+-]?[0-9]{1,9}(?:[.][0-9]{1,12})?", str(valeur)):
            raise ValueError("montant USD absent ou invalide")
        return Decimal(str(valeur))

    noms = ("copie", "filtre", "abstention")
    if set(bras) != set(noms) or not jours_attendus:
        raise ValueError("trois bras et calendrier attendus")
    cutoff = jour_utc(fin_train)
    if len(set(jours_attendus)) != len(jours_attendus) or any(jour_utc(j) <= cutoff for j in jours_attendus):
        raise ValueError("jours repetes ou non posterieurs a TRAIN")
    calend = sorted(jours_attendus)
    protocole = None
    variantes = {}
    champs = ("brut_usd", "couts_usd", "net_usd")
    for nom in noms:
        recu = bras[nom]
        if not isinstance(recu, Mapping) or montant(recu.get("capital_usd")) != Decimal(100):
            raise ValueError(f"{nom}: capital papier de 100 USD requis")
        preuve = recu.get("preuve_protocole_sha256")
        if not _sha256_value(preuve) or (protocole is not None and preuve != protocole):
            raise ValueError(f"{nom}: protocole fige absent ou distinct")
        protocole = preuve
        jours = recu.get("jours")
        if not isinstance(jours, Mapping) or set(jours) != set(calend):
            raise ValueError(f"{nom}: calendrier non conforme")
        totaux = [Decimal(0)] * 3
        executions = 0
        par_jour = {}
        for j in calend:
            ligne = jours[j]
            if not isinstance(ligne, Mapping) or ligne.get("complet") is not True:
                raise ValueError(f"{nom} {j}: jour sans couverture complete")
            brut, couts, net = (montant(ligne.get(k)) for k in champs)
            n = ligne.get("executions")
            if type(n) is not int or n < 0 or brut - couts != net:
                raise ValueError(f"{nom} {j}: journal net ou compteur incoherent")
            if nom == "abstention" and (n or brut or couts or net):
                raise ValueError(f"{j}: le temoin sans trade doit rester a zero")
            totaux = [x + y for x, y in zip(totaux, (brut, couts, net))]
            executions += n
            par_jour[j] = {**{k: format(v, "f") for k, v in zip(champs, (brut, couts, net))}, "executions": n}
        variantes[nom] = {**{k: format(v, "f") for k, v in zip(champs, totaux)},
                          "executions": executions, "jours": par_jour}
    copie = variantes["copie"]
    brut, net = Decimal(copie["brut_usd"]), Decimal(copie["net_usd"])
    diagnostic = ("NET_POSITIF_A_CONFIRMER" if net > 0 else
                  "GAIN_BRUT_MANGE_PAR_LES_COUTS" if brut > 0 else "AVANTAGE_BRUT_NON_OBSERVE")
    return {"statut": "COMPARABLE_RECHERCHE_PAPER", "diagnostic_copie": diagnostic,
            "rentabilite_prouvee": False, "protocole_sha256": protocole, "variantes": variantes}


def _strict_int(value: object) -> bool:
    return type(value) is int


def _finite_economic_score(value: object) -> bool:
    if type(value) not in {int, float}:
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def comparison_contract(racine: Path, bornes: Mapping[str, Any]) -> dict[str, Any]:
    """Identité complète requise avant de comparer un essai TRAIN à la baseline."""
    manifest_path = racine / "SAFE_INPUT_MANIFEST.json"
    freeze_path = racine / "runtime/codex_research/COPY_V21_PHYSICAL_FREEZE.json"
    if manifest_path.is_symlink() or freeze_path.is_symlink():
        raise ValueError("manifeste ou gel de référence lié symboliquement")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    freeze_bytes = freeze_path.read_bytes()
    if not isinstance(manifest, dict):
        raise ValueError("SAFE_INPUT_MANIFEST illisible")
    if (manifest.get("source_asset_inventory_complete") is not True
            or not _sha256_value(manifest.get("selection_digest"))
            or not _sha256_value(manifest.get("source_index_sha256"))
            or not _sha256_value(manifest.get("source_asset_inventory_sha256"))):
        raise ValueError("identité de corpus incomplète ou invalide")
    if not freeze_bytes:
        raise ValueError("gel baseline vide")
    engine_sha = _local_lab._campaign_engine_source_sha256(_local_lab._load_pipeline())
    if not _sha256_value(engine_sha):
        raise ValueError("empreinte du moteur invalide")
    contract = _local_lab._campaign_comparison_contract(
        selection_digest=manifest["selection_digest"],
        source_catalog_sha256=manifest["source_index_sha256"],
        source_asset_inventory_sha256=manifest["source_asset_inventory_sha256"],
        baseline_freeze_sha256=hashlib.sha256(freeze_bytes).hexdigest(),
        engine_source_sha256=engine_sha,
        bounds=bornes,
    )
    if contract is None:
        raise ValueError("identité de comparaison incomplète")
    return contract


def _read_jsonl(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    with path.open("rb") as stream:
        for line_number, raw in enumerate(stream, 1):
            if not raw.strip():
                continue
            if not raw.endswith(b"\n"):
                errors.append(f"ligne {line_number}: fin de journal non terminée")
                continue
            try:
                value = json.loads(raw.decode("utf-8", "strict"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                errors.append(f"ligne {line_number}: JSON illisible")
                continue
            if not isinstance(value, dict):
                errors.append(f"ligne {line_number}: objet JSON attendu")
                continue
            rows.append(value)
    return rows, errors


def challengers_archives(
    racine: Path, expected_contract: Mapping[str, Any],
) -> dict[str, Any]:
    """Charge uniquement des archives dont l'identité et les deux journaux sont attestés."""
    archive_root = racine / "runtime/codex_research/copy_vault_continuous_lab"
    contract = dict(expected_contract)
    contract_sha = _local_lab._canonical_json_sha256(contract)
    report: dict[str, Any] = {
        "status": "UNMEASURABLE", "trials": [], "scores": [],
        "rejected_rows": 0, "eligible_rows": 0, "reasons": Counter(),
        "archives_checked": 0, "archives_accepted": 0,
    }
    if not _sha256_value(contract.get("selection_digest")):
        report["reasons"]["CONTRACT_SELECTION_DIGEST_INVALID"] += 1
        return report
    try:
        checkpoints = sorted(archive_root.glob("*/CHECKPOINT.json"), key=lambda p: p.as_posix())
    except OSError:
        report["reasons"]["ARCHIVE_DIRECTORY_UNREADABLE"] += 1
        return report
    for checkpoint_path in checkpoints:
        if checkpoint_path.is_symlink():
            continue
        try:
            checkpoint_bytes = checkpoint_path.read_bytes()
            checkpoint = json.loads(checkpoint_bytes.decode("utf-8", "strict"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(checkpoint, dict):
            continue
        archived_contract = checkpoint.get("comparison_contract")
        if (checkpoint.get("selection_digest") != contract["selection_digest"]
                or archived_contract != contract
                or checkpoint.get("comparison_contract_sha256") != contract_sha):
            continue
        report["archives_checked"] += 1
        report["reasons"].pop("NO_MATCHING_ARCHIVE", None)
        campaign = checkpoint.get("campaign_config")
        if (checkpoint.get("schema") != _CHECKPOINT_SCHEMA
                or checkpoint.get("status") not in _ACCEPTED_CHECKPOINT_STATES
                or not isinstance(campaign, dict)
                or campaign.get("family") != "copy_vault"
                or campaign.get("paper_capital_usd") != PAPER_EQUITY_USD
                or campaign.get("temporal_windows") != contract["temporal_windows"]
                or campaign.get("comparison_contract") != contract
                or campaign.get("comparison_contract_sha256") != contract_sha
                or checkpoint.get("comparison_contract_sha256") != contract_sha
                or checkpoint.get("source_catalog_sha256") != contract["source_catalog_sha256"]
                or checkpoint.get("source_asset_inventory_sha256")
                != contract["source_asset_inventory_sha256"]
                or checkpoint.get("engine_source_sha256")
                != contract["engine_cost_execution_closure_sha256"]
                or checkpoint.get("campaign_config_sha256")
                != _local_lab._canonical_json_sha256(campaign)):
            report["reasons"]["CHECKPOINT_CONTRACT_INVALID"] += 1
            continue
        trial_path = checkpoint_path.parent / "TRIALS.jsonl"
        attempts_path = checkpoint_path.parent / "ATTEMPTS.jsonl"
        if trial_path.is_symlink() or attempts_path.is_symlink():
            report["reasons"]["JOURNAL_SYMLINK"] += 1
            continue
        try:
            trials, trial_errors = _read_jsonl(trial_path)
            attempts, attempt_errors = _read_jsonl(attempts_path)
            # A second checkpoint read detects a concurrent append/update without locking or
            # interfering with the running laboratory.
            if checkpoint_path.read_bytes() != checkpoint_bytes:
                report["reasons"]["CHECKPOINT_CHANGED_DURING_READ"] += 1
                continue
            trial_chain, _ = _local_lab._campaign_trial_chain(trials)
            attempt_chain, _ = _local_lab._campaign_attempt_chain(attempts)
        except (OSError, ValueError, TypeError, KeyError):
            report["reasons"]["RECEIPT_CHAIN_INVALID"] += 1
            continue
        if (trial_errors or attempt_errors
                or not _strict_int(checkpoint.get("campaign_trials"))
                or checkpoint["campaign_trials"] != len(trials)
                or not _strict_int(checkpoint.get("campaign_attempts"))
                or checkpoint["campaign_attempts"] != len(attempts)
                or not _strict_int(checkpoint.get("attempt_receipt_count"))
                or checkpoint["attempt_receipt_count"] != len(attempts)
                or checkpoint.get("trial_receipt_chain_sha256") != trial_chain
                or checkpoint.get("attempt_receipt_chain_sha256") != attempt_chain):
            report["reasons"]["JOURNAL_COMPLETENESS_UNPROVEN"] += 1
            continue
        report["archives_accepted"] += 1
        attempts_by_sha = {
            row.get("attempt_receipt_sha256"): row
            for row in attempts
            if isinstance(row.get("attempt_receipt_sha256"), str)
        }
        for row in trials:
            reservation = attempts_by_sha.get(row.get("attempt_receipt_sha256"))
            if (
                row.get("comparison_contract") != contract
                or row.get("comparison_contract_sha256") != contract_sha
                or row.get("campaign_config_sha256") != checkpoint["campaign_config_sha256"]
                or row.get("engine_source_sha256") != checkpoint["engine_source_sha256"]
                or reservation is None
                or reservation.get("comparison_contract") != contract
                or reservation.get("comparison_contract_sha256") != contract_sha
                or reservation.get("campaign_config_sha256") != checkpoint["campaign_config_sha256"]
                or reservation.get("engine_source_sha256") != checkpoint["engine_source_sha256"]
            ):
                report["rejected_rows"] += 1
                report["reasons"]["MIXED_OR_UNBOUND_TRIALS"] += 1
                continue
            days = row.get("active_day_count")
            trades = row.get("closed_trade_count")
            score = row.get("daily_mean_usd_per_active_day")
            if (not _strict_int(days) or days < 0
                    or not _strict_int(trades) or trades < 0
                    or not _finite_economic_score(score)
                    or row.get("status") != "ELIGIBLE"):
                report["rejected_rows"] += 1
                report["reasons"]["INVALID_OR_INELIGIBLE_ECONOMIC_ROW"] += 1
                continue
            if days < 3 or trades == 0:
                report["rejected_rows"] += 1
                report["reasons"]["INSUFFICIENT_ACTIVE_DAYS_OR_TRADES"] += 1
                continue
            report["trials"].append(row)
            report["scores"].append(float(score))
            report["eligible_rows"] += 1
    if not report["archives_checked"]:
        report["reasons"]["NO_MATCHING_ARCHIVE"] += 1
    if report["scores"] and report["archives_accepted"]:
        report["status"] = "TRAIN_EXPLORATORY_ONLY"
    return report


def controle_de_fuite(bornes: dict) -> list[tuple[str, bool, str]]:
    """(f) Ce qui se verifie SANS ouvrir les segments tenus a l'ecart."""
    keys = (
        "train_start_ms", "train_end_ms", "validation_start_ms", "validation_end_ms",
        "oos_start_ms", "oos_end_ms", "purge_ms",
    )
    if any(not _strict_int(bornes.get(key)) for key in keys):
        return [("bornes entières", False, "borne absente, booléenne ou non entière")]
    t0, t1 = bornes["train_start_ms"], bornes["train_end_ms"]
    v0, v1 = bornes["validation_start_ms"], bornes["validation_end_ms"]
    o0, o1 = bornes["oos_start_ms"], bornes["oos_end_ms"]
    purge = bornes["purge_ms"]
    widths = (("TRAIN", t0, t1), ("VALIDATION", v0, v1), ("OOS", o0, o1))
    width_checks = [
        (f"fenêtre {name} non vide", start < end, f"{start} < {end}")
        for name, start, end in widths
    ]
    if purge < 0:
        return [*width_checks, ("purge non négative", False, f"{purge} ms")]
    return [
        *width_checks,
        ("purge non négative", True, f"{purge} ms"),
        ("ordre chronologique TRAIN < VALIDATION < OOS", t1 < v0 and v1 < o0,
         f"{t1} < {v0} < {v1} < {o0}"),
        ("fenetres disjointes", t1 < v0 and v1 < o0, "aucun recouvrement"),
        ("purge respectee entre TRAIN et VALIDATION", v0 - t1 >= purge,
         f"{v0 - t1} ms d'ecart pour une purge de {purge} ms"),
        ("purge respectee entre VALIDATION et OOS", o0 - v1 >= purge,
         f"{o0 - v1} ms d'ecart pour une purge de {purge} ms"),
        ("TRAIN non vide", t1 > t0, f"{(t1 - t0) / 86_400_000:.2f} jours"),
    ]


def compter_signaux_train(metaordres: list[dict], bornes: Mapping[str, Any]) -> tuple[int, int]:
    """Compte dans TRAIN inclusivement et rend séparément les timestamps ambigus."""
    start, end = bornes["train_start_ms"], bornes["train_end_ms"]
    count = invalid = 0
    for order in metaordres:
        timestamp = order.get("signal_ts_ms")
        if not _strict_int(timestamp):
            invalid += 1
        elif start <= timestamp <= end:
            count += 1
    return count, invalid


def main() -> int:
    racine = Path(".").resolve()
    # --- (f) controle de fuite, sans ouvrir les segments tenus a l'ecart ---
    print("\n===== (f) CONTROLE DE FUITE =====")
    controles = controle_de_fuite(BORNES_PAR_DEFAUT)
    tous_verts = bool(controles) and all(ok for _, ok, _ in controles)
    for libelle, ok, detail in controles:
        print(f"  [{'OK ' if ok else 'NON'}] {libelle:48} {detail}")
    if not tous_verts:
        print("  [BLOQUÉ] structure temporelle invalide : aucun replay ni classement ne sera produit.")
        return 2

    try:
        contrat = comparison_contract(racine, BORNES_PAR_DEFAUT)
        manifeste = json.loads((racine / "SAFE_INPUT_MANIFEST.json").read_text(encoding="utf-8"))
        refuse = ecart_avec_le_manifeste(manifeste, racine, racine / "runtime/labo_phase1")
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(f"  [UNMEASURABLE] identité baseline/corpus indisponible : {type(exc).__name__}: {exc}")
        return 2
    if refuse:
        print(f"  [UNMEASURABLE] manifeste non conforme au corpus préparé : {refuse}")
        return 2

    archives = challengers_archives(racine, contrat)
    print(
        f"\n===== (e) CHALLENGERS TRAIN : {archives['eligible_rows']:,} admissibles, "
        f"{archives['rejected_rows']:,} rejetés, {archives['archives_accepted']:,} archive(s) "
        "à reçus complets ====="
    )
    if archives["status"] != "TRAIN_EXPLORATORY_ONLY" or not archives["scores"]:
        print("  UNMEASURABLE : aucune distribution de challengers ne correspond à la preuve courante.")
        for reason, count in sorted(archives["reasons"].items()):
            print(f"    {reason}: {count}")
        return 2

    metaordres, carnets, audit = entrees_de_phase_2(racine / "runtime/labo_phase1")
    signaux_train, timestamps_invalides = compter_signaux_train(metaordres, BORNES_PAR_DEFAUT)
    if signaux_train == 0 or timestamps_invalides:
        print(
            f"  [NON MESURABLE] signaux TRAIN={signaux_train:,}; "
            f"timestamps absents/non entiers={timestamps_invalides:,}. Aucun classement produit."
        )
        return 2
    print(
        f"\nCorpus vérifié : {len(metaordres):,} métaordres causaux, "
        f"{sum(len(v) for v in carnets.values()):,} carnets, {len(carnets)} coins"
    )
    print(
        f"  [MESURÉ] signaux dans TRAIN : {signaux_train:,}/{len(metaordres):,}; "
        "ce décompte ne certifie pas la causalité des carnets."
    )

    # --- (e) baseline a armes egales, contre les challengers archives ---
    base = gel_au_contrat(racine, BORNES_PAR_DEFAUT)
    horizons = tuple(dict(_local_lab._PARAMETER_DOMAINS)["horizon_ms"])
    print("\n===== (e) BASELINE (gel V21, capital du contrat, verrou neutralise) =====")
    print(f"{'horizon':>9} {'trades':>7} {'jours':>6} {'net USD':>12} {'USD/jour':>10}")
    meilleure = None
    for horizon in horizons:
        noyau = dict(base["freeze"])
        params = dict(noyau["parameters"])
        params["horizon_ms"] = int(horizon)
        noyau["parameters"] = params
        noyau["parameters_sha256"] = parameter_hash(params)
        r = evaluate_frozen_v21_segment(
            metaordres, carnets, {"freeze": noyau}, segment="train")
        st = r.get("statistics") or {}
        net = st.get("net_pnl_usd")
        jours = int(st.get("distinct_days") or 0)
        libelle = f"{horizon // 1000}s" if horizon < 60_000 else f"{horizon // 60_000}min"
        par_jour = (float(net) / jours) if (net is not None and jours) else None
        print(f"{libelle:>9} {st.get('sample_count') or 0:>7} {jours:>6} "
              f"{('-' if net is None else f'{float(net):+.4f}'):>12} "
              f"{('-' if par_jour is None else f'{par_jour:+.4f}'):>10}")
        if par_jour is not None and (meilleure is None or par_jour > meilleure[1]):
            meilleure = (libelle, par_jour)

    quotidiens = sorted(archives["scores"])
    print(
        f"\n===== (e) CHALLENGERS : {archives['eligible_rows']:,} essais admissibles "
        f"/ {archives['rejected_rows']:,} rejetés, sur le même corpus ====="
    )
    n = len(quotidiens)
    print(f"  pire {quotidiens[0]:+.4f} | 1er quartile {quotidiens[n // 4]:+.4f} "
          f"| median {statistics.median(quotidiens):+.4f} | 3e quartile "
          f"{quotidiens[3 * n // 4]:+.4f} | meilleur {quotidiens[-1]:+.4f} USD/jour")
    positifs = sum(1 for x in quotidiens if x > 0)
    print(f"  positifs : {positifs}/{n} ({100 * positifs / n:.1f} %)")

    print("\n===== VERDICT DE LA COMPARAISON =====")
    if meilleure is None:
        print("  baseline UNMEASURABLE a tous les horizons : rien a comparer.")
        return 0
    libelle, par_jour = meilleure
    mieux = sum(1 for x in quotidiens if x > par_jour)
    print(f"  meilleure baseline mesurable : {par_jour:+.4f} USD/jour (horizon {libelle})")
    print(f"  challengers qui la battent    : {mieux}/{n} ({100 * mieux / n:.1f} %)")
    # Battre une baseline negative n'est pas gagner de l'argent : on le dit, sinon le chiffre
    # ci-dessus se lira comme une reussite.
    gagnants = sum(1 for x in quotidiens if x > 0)
    print(f"  challengers reellement POSITIFS : {gagnants}/{n} ({100 * gagnants / n:.1f} %)")
    print("  rappel : battre une baseline negative ne prouve aucun edge, et aucun de ces")
    print("  chiffres ne vient de VALIDATION ni d'OOS, qui restent fermes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
