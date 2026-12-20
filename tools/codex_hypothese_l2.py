"""Évalue hors ligne l'hypothèse L2 déclarée, sans promotion ni PnL certifié."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_identite_etude import identite_etude  # noqa: E402
from codex_portefeuille_delai import portefeuille  # noqa: E402
from derive_apres_signal import _penche, taille_au_signal  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_coffre_vers_labo import premiere_action  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402
from hl_observer.funding.funding_times import next_funding_time_ms  # noqa: E402

MAJEURS = frozenset(("BTC", "ETH", "SOL", "HYPE"))
DELAI_MS = 60_000
HORIZON_MS = 3_600_000
SEUIL_PENCHE = 0.2
SEUIL_USD = 100.0
RETARD_REFERENCE_MS = 30_000
HYPOTHESE = "docs/quant/RESEARCH_CODEX_HYPOTHESE_L2_MAJOR_20261215_V3.json"


def decision(ordre: dict, livres: list[dict]) -> str:
    """Ne lit que la référence disponible au signal et le montant à cet instant."""
    signal, sens = ordre.get("signal_ts_ms"), ordre.get("direction")
    if (ordre.get("causal_forward_eligible") is not True
            or not is_local_forward_source(ordre.get("signal_source"))
            or ordre.get("signal_time_basis") != "LOCAL_RECEIPT"
            or type(signal) is not int or signal <= 0 or type(sens) is not int or sens not in (-1, 1)
            or premiere_action(ordre) != "ADD" or ordre.get("coin") not in MAJEURS):
        return "HORS_PERIMETRE"
    taille = taille_au_signal(ordre)
    if not math.isfinite(taille) or taille <= 0:
        return "TAILLE_INCONNUE"
    if taille < SEUIL_USD:
        return "TAILLE_INSUFFISANTE"
    index = replay.index_des_carnets(livres)
    if index.horodatages_de_reference() is None:
        return "REFERENCES_DESORDONNEES"
    reference, _ = replay._last_at_or_before(livres, signal, RETARD_REFERENCE_MS, index)
    if reference is None:
        return "REFERENCE_ABSENTE"
    reception, exchange = reference.get("received_at_ms"), reference.get("exchange_ts_ms")
    epoch, connexion = reference.get("l2_gap_epoch"), reference.get("connection_id")
    if (reference.get("coin") != ordre["coin"] or reference.get("causal_observation") is not True
            or reference.get("source") not in {"HYPERLIQUID_L2_WS", "HYPERLIQUID_INFO_L2BOOK_CAUSAL_CHECKPOINT"}
            or reference.get("data_origin") != "REAL_OBSERVED" or reference.get("checkpoint_id")
            or type(reception) is not int or type(exchange) is not int
            or not 0 < exchange <= reception <= signal or reception != reference.get("ts_ms")
            or type(epoch) is not int or epoch < 0 or not isinstance(connexion, str) or not connexion):
        return "REFERENCE_NON_CAUSALE"
    penche = _penche(reference)
    if not math.isfinite(penche):
        return "PROFONDEUR_INCONNUE"
    return "RETENU" if sens * penche >= SEUIL_PENCHE else "PENCHE_INSUFFISANT"


def sans_reglement_possible(signal: object, horizon: int) -> bool:
    """Exclut au signal toute fenêtre susceptible de croiser un règlement horaire."""
    if type(signal) is not int or signal <= 0 or type(horizon) is not int or horizon <= 0:
        return False
    entree_min = signal + DELAI_MS
    entree_max = entree_min + replay.MAX_TARGET_LAG_MS
    sortie_max = entree_max + horizon + replay.MAX_TARGET_LAG_MS
    try:
        if next_funding_time_ms(entree_min - 1, interval_hours=1) == entree_min:
            return False
        return next_funding_time_ms(entree_min, interval_hours=1) > sortie_max
    except (TypeError, ValueError, ArithmeticError, OverflowError):
        return False


def etudier(dossier: Path, *, horizon: int = HORIZON_MS, eviter_reglement: bool = False) -> dict:
    manifeste = verifier_tranche_preparee(dossier)
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    livres = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = bloc["carnets"]
    comptes = Counter()
    retenus, temoins = [], []
    for ordre in ordres:
        # Le témoin porte sur le même univers ADD, sans filtre de taille ou de carnet.
        resultat = decision(ordre, livres.get(ordre.get("coin"), []))
        if resultat != "HORS_PERIMETRE" and eviter_reglement and not sans_reglement_possible(
                ordre.get("signal_ts_ms"), horizon):
            resultat = "FENETRE_REGLEMENT_EXCLUE"
        comptes[resultat] += 1
        if resultat not in {"HORS_PERIMETRE", "FENETRE_REGLEMENT_EXCLUE"}:
            temoins.append(ordre)
        if resultat == "RETENU":
            retenus.append(ordre)
    try:
        candidat = portefeuille(retenus, livres, delai=DELAI_MS, horizon=horizon)
        temoin = portefeuille(temoins, livres, delai=DELAI_MS, horizon=horizon)
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("tranche modifiée pendant l'étude")
    return {"tranche": dossier.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "decisions": dict(sorted(comptes.items())),
            "candidat": candidat, "temoin": temoin}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    reference = a.reference.read_bytes()
    hypothese = (RACINE / HYPOTHESE).read_bytes()
    outils = ("tools/codex_hypothese_l2.py", "tools/derive_apres_signal.py", "tools/codex_portefeuille_delai.py")
    identite = identite_etude(RACINE, outils)
    resultats, vus = [], set()
    for tranche in json.loads(reference)["tranches"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in vus:
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        resultat = etudier(a.dossier / nom)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        resultats.append(resultat)
    if (not resultats or identite != identite_etude(RACINE, outils) or reference != a.reference.read_bytes()
            or hypothese != (RACINE / HYPOTHESE).read_bytes()):
        raise ValueError("entrées absentes ou modifiées")
    rapport = {"portee": "REPLAY_HISTORIQUE_EXPLORATOIRE", "preuve_economique": False,
               "hypothese_sha256": hashlib.sha256(hypothese).hexdigest(),
               "reference_sha256": hashlib.sha256(reference).hexdigest(), "identite_etude": identite,
               "limites": ["Hypothèse choisie sur ces données historiques.",
                           "Capital réinitialisé par tranche, aucune agrégation économique.",
                           "Les features manquantes sont comptées et peuvent biaiser la sélection.",
                           "Le témoin est la copie ADD sans filtre sur les mêmes marchés.",
                           "Aucune preuve forward ni autorisation de promotion."],
               "tranches": resultats}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Étude historique écrite : {a.sortie}", flush=True)


if __name__ == "__main__":
    main()
