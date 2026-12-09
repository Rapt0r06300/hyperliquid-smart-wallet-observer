"""Registre des fichiers de collecte : exclusions par conception et versions des règles.

Un fichier écarté l'est ICI, avec son motif visible ; rien n'est ignoré en silence.
"""
from __future__ import annotations

from typing import Any


#: Fichiers de collecte VOLONTAIREMENT non certifiés, avec leur motif. Tout autre fichier
#: non reconnu est signalé « INCONNU » par le scelleur : plus aucun oubli silencieux.
FICHIERS_NON_CERTIFIES: dict[str, tuple[str, str]] = {
    "explorer_inferred_fills.jsonl": (
        "INFERENCE", "fills DÉDUITS de l'explorer (certifie=false) : une estimation n'entre jamais au coffre"),
    "metaorder_shadow_ledger.jsonl": (
        "DERIVE", "registre de simulation « shadow » calculé à partir des fills : produit dérivé, pas une observation"),
    "metaorder_l2_tape.jsonl": (
        "DERIVE", "jointure fill + carnet autour des métaordres : dérivée de flux déjà certifiés (fills, L2)"),
    "fills_journal.jsonl": (
        "REDONDANT", "journal des fills WebSocket déjà certifiés via vault_fills_live.jsonl"),
    "lead_lag_event_decisions.jsonl": (
        "HORS_PERIMETRE", "famille Lead-Lag : DISABLED_BY_SCOPE, aucune preuve Copy-Vault n'en dépend"),
    # 26/11/2026 : écrits par tools/collecter_bbo.py (paires de cotations Hyperliquid + Binance, même contenu sous
    # deux noms). Ils sortaient en INCONNU. Famille Cross-Venue, hors du périmètre CopyVault ; la cotation Binance
    # est une source externe qui a sa propre validation (backtesting/cross_venue_certified.py). Gardés sur disque.
    "bbo_synchro.jsonl": (
        "HORS_PERIMETRE", "paires de cotations Hyperliquid + Binance (famille Cross-Venue, DISABLED_BY_SCOPE) : "
                          "source externe à validation séparée (cross_venue_certified), jamais au coffre CopyVault"),
    "cross_venue_atomic_bbo.jsonl": (
        "HORS_PERIMETRE", "paires de cotations Hyperliquid + Binance (famille Cross-Venue, DISABLED_BY_SCOPE) : "
                          "source externe à validation séparée (cross_venue_certified), jamais au coffre CopyVault"),
    "raw_l2_lifecycle.jsonl": (
        "DIAGNOSTIC", "journal technique des abonnements L2 (pas une donnée de marché)"),
    "userfills_integrity_diagnostics.jsonl": (
        "DIAGNOSTIC", "diagnostics d'intégrité du collecteur de fills (pas une donnée de marché)"),
    "leader_fills_bruts.jsonl": (
        "DERIVE", "journal des votes de leaders écrit par le moteur (ni prix ni taille, lignes de test) : "
                  "pas une observation de marché"),
    "userfills_unclassified.jsonl": (
        "DIAGNOSTIC", "trames userFills que le collecteur n'a pas pu classer (charge brute gardée pour enquête)"),
    "recap_historique.jsonl": (
        "DIAGNOSTIC", "récapitulatif d'état du projet (tests, positions) : pas une donnée de marché"),
    "raw_probe_ledger.jsonl": (
        "DERIVE", "journal de décisions du moteur PAPER (sonde brute) : sortie de simulation, pas une observation"),
    "exploratory_paper_ledger.jsonl": (
        "DERIVE", "journal de décisions du moteur PAPER exploratoire : sortie de simulation, pas une observation"),
    "discovery_probe_ledger.jsonl": (
        "DERIVE", "journal de décisions du moteur PAPER (sonde de découverte) : sortie de simulation"),
    # 5/12/2026 : signalé « INCONNU » par le scelleur (446 Mo) ; c'est le cache de travail de la carte des trous
    # 9/12/2026 (#364) : la base de la carte des liquidations sortait « INCONNU » (format illisible). Son contenu entre
    # au coffre par le ruban que l'enregistreur tient à jour ; la base elle-même n'est que sa source.
    # 9/12/2026 : point de reprise d'un ancien constructeur d'épisodes (30/10) : 24 757 exécutions réelles n'existaient
    # plus que là. Les absentes du coffre sont versées par tools/verser_point_de_reprise.py ; les épisodes sont dérivés.
    "copy_vault_episode_stream_checkpoint.json.sqlite3": (
        "SOURCE_VERSEE", "point de reprise du 30/10 (ancien constructeur d'épisodes) : ses exécutions absentes du coffre "
                         "sont versées par tools/verser_point_de_reprise.py, scellées par le Certificateur ; ses "
                         "épisodes sont dérivés des exécutions (recalculables)"),
    "liquidation_map.sqlite3": (
        "SOURCE_VERSEE", "base SQLite de la carte des liquidations : chaque grappe est versée, en ajout seul, dans "
                         "runtime/research_lab/data/liquidations/grappes_liquidation.jsonl, scellé par le Certificateur"),
    "rattrapage_carte_cache.jsonl": (
        "DIAGNOSTIC", "cache de travail du rattrapage : couverture de chaque fragment DÉJÀ scellé au coffre "
                      "(tools/carte_des_trous.py), recalculable, pas une donnée de marché"),
}


def _nom_de_base(nom_fichier: str) -> str:
    base = str(nom_fichier).replace(chr(92), "/").rsplit("/", 1)[-1]
    return base[:-3] if base.endswith(".gz") else base


def nouvellement_accepte(nom_fichier: str, norm: dict[str, Any]) -> bool:
    """La ligne certifiée était-elle REJETÉE par la règle précédente de ce fichier ?

    Sert au rattrapage d'un ruban archivé déjà scellé avec l'ancienne règle : seules les lignes
    que cette règle écartait à tort sont déposées, les autres sont déjà au coffre.
    * BBO v1 n'acceptait que les transactions (``px``) : les cotations sont nouvelles ;
    * fills WebSocket v1 exigeait ``observed_at_ms`` : ceux qui s'appuient sur l'heure de
      réception sont nouveaux ;
    * tout autre fichier versionné (portefeuilles de vaults) était rejeté en bloc : tout est nouveau.
    """
    base = _nom_de_base(nom_fichier)
    if base in ("bbo_tape.jsonl", "copy_vault_bbo_tape.jsonl", "copy_vault_bbo_lane.jsonl"):
        return norm.get("type_ligne") == "QUOTE"
    if base == "vault_fills_live.jsonl":
        return norm.get("observation_field") == "received_at_ms"
    if base == "copy_vault_l2_tape.jsonl":
        # seuls les carnets LIÉS à un signal étaient confondus avec leur observation ; une
        # observation nue est déjà au coffre (elle, ou le même carnet vu par la lane)
        return bool(norm.get("checkpoint_id") or norm.get("checkpoint_stage"))
    return True


def motif_non_certifie(nom_fichier: str) -> tuple[str, str] | None:
    """(catégorie, explication) si le fichier est écarté PAR CONCEPTION, sinon ``None``."""
    return FICHIERS_NON_CERTIFIES.get(_nom_de_base(nom_fichier))


#: Version du certificateur par famille. Quand la règle d'une famille change (ici : les
#: instantanés de vault, rejetés en bloc avant la v2), un fichier déjà « traité » avec une
#: version plus ancienne doit être recertifié même si son contenu n'a pas changé.
VERSIONS_CERTIFICATEUR: dict[str, int] = {
    "vault_snapshots.jsonl": 2,     # portefeuilles complets (rejetés « coin_absent » en v1)
    "vault_fills_live.jsonl": 2,    # fills WebSocket (rejetés faute d'observed_at_ms en v1)
    "bbo_tape.jsonl": 2,            # cotations bid/ask Hyperliquid (rejetées « px_invalide » en v1)
    "copy_vault_bbo_tape.jsonl": 2,
    "copy_vault_bbo_lane.jsonl": 2,
    "vault_ledger.jsonl": 2,        # retraits à montant inconnu (rejetés « montant_invalide » en v1)
    "explorer_tx_tape.jsonl": 2,    # flux ignoré jusqu'ici (aucune règle en v1)
    "copy_vault_l2_tape.jsonl": 2,  # carnets liés à un signal (jetés « doublon » de leur observation en v1)
}

#: Fichiers dont la v2 corrige l'IDENTITÉ (ce qui compte comme doublon), pas l'acceptation d'une
#: ligne. Leur rattrapage ne peut pas se fier au lot d'origine : il précharge TOUTES les identités
#: déjà déposées pour ce ruban, puis ne dépose que les lignes que l'ancienne identité confondait.
RATTRAPAGE_PAR_IDENTITE: frozenset[str] = frozenset({"copy_vault_l2_tape.jsonl"})


def rattrapage_par_identite(nom_fichier: str) -> bool:
    return _nom_de_base(nom_fichier) in RATTRAPAGE_PAR_IDENTITE


def version_certificateur(nom_fichier: str) -> int:
    """Version courante de la règle de certification du fichier (1 par défaut).

    Indexée par NOM de fichier : corriger la règle d'un flux ne force à recertifier que ce
    flux, pas toute sa famille (les autres fichiers ont déjà été déposés correctement)."""
    return int(VERSIONS_CERTIFICATEUR.get(_nom_de_base(nom_fichier), 1))
