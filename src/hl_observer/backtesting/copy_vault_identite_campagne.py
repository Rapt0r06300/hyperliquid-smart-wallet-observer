"""L'IDENTITÉ D'UNE CAMPAGNE DE RECHERCHE : son digest de source, et sa tranche de temps.

POURQUOI CE MODULE EXISTE. Le dossier d'une campagne s'appelait exactement `{selection_digest}`,
et ce nom servait de double usage : identifier la source consommée, et séparer les historiques
d'essais. Les deux ont divergé le 18/11/2026, quand le labo a appris à travailler sur une tranche
de temps : dix-neuf tranches partagent le même `selection_digest` — c'est la même source — mais
elles ne doivent surtout pas partager `TRIALS.jsonl`, `ATTEMPTS.jsonl` ni `CHECKPOINT.json`.

Sans cette séparation, `seen` (l'ensemble des signatures de paramètres déjà essayées) était commun :
la tranche 2 aurait **sauté** les paramètres essayés sur la tranche 1, alors qu'ils portent sur
d'autres données. Et la reprise aurait fait croire à la tranche 2 qu'elle continuait la campagne de
la tranche 1.

LES DEUX SENS SONT NÉCESSAIRES, et c'est pour cela qu'ils vivent ensemble ici :

* `nom_de_campagne` fabrique le nom du dossier depuis le digest et la tranche ;
* `digest_de_campagne` retrouve le digest depuis le nom, parce que les **lignes** des reçus portent
  toujours le digest nu. Les relire avec le nom du dossier faisait **lever** le lecteur
  (« trial ledger identity mismatch ») dès la deuxième tranche — un défaut introduit par la
  correction elle-même, et trouvé en relisant son effet.

CE QUI N'EST PAS TOUCHÉ : `selection_digest`. Il est vérifié contre le manifeste SAFE et scellé dans
3 120 reçus de la roadmap ; le modifier les invaliderait tous. Seul le NOM DU DOSSIER porte la
tranche, et une campagne sans tranche garde exactement l'ancien chemin.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from hl_observer.backtesting.copy_vault_protocol import PAPER_EQUITY_USD, PAPER_LEVERAGE

#: Ce qui sépare le digest de la tranche dans un nom de dossier. Choisi parce qu'un digest
#: hexadécimal ne peut pas le contenir : la coupure est donc sans ambiguïté.
SEPARATEUR = "-t"


def tranche_valide(tranche) -> tuple[int, int]:
    """Rend la tranche sous la forme `(debut, fin)`, ou REFUSE en nommant le probleme.

    POURQUOI UN REFUS NOMME PLUTOT QU'UN IndexError. `int(tranche[0])` sur une sequence trop
    courte levait un `IndexError: list index out of range` nu : le nom d'une campagne -- donc
    l'endroit ou s'ecrivent `TRIALS.jsonl` et `CHECKPOINT.json` -- se fabriquait sur une
    exception qui ne dit ni QUOI etait invalide, ni OU. Le fuzzing de l'audit l'a attrape a
    juste titre le 2026-11-21 (`nom_de_campagne([]) -> IndexError`).

    Une tranche mal formee est une donnee CONTRADICTOIRE : la regle du projet est qu'elle
    refuse, jamais qu'elle passe en silence ni qu'elle rende un nom tronque. `ValueError`
    porte le motif ; `None` reste le seul moyen legitime de dire « pas de tranche ».
    """
    try:
        debut, fin = tranche
        return int(debut), int(fin)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "TRANCHE_INVALIDE : attendu (debut_ms, fin_ms) ou None, recu %r" % (tranche,)
        ) from exc


def nom_de_campagne(selection_digest: str, tranche: tuple[int, int] | None) -> str:
    """Le nom du dossier d'une campagne : `{digest}` ou `{digest}-t{début}-{fin}`.

    Sans tranche, le nom est exactement l'ancien — ce que la non-régression exige, puisque des
    campagnes existantes vivent déjà sous ces chemins.
    """
    if tranche is None:
        return selection_digest
    debut, fin = tranche_valide(tranche)
    return f"{selection_digest}{SEPARATEUR}{debut}-{fin}"


def digest_de_campagne(nom: str) -> str:
    """Le digest porté par un dossier de campagne, qu'il soit tranché ou non.

    Les LIGNES des reçus portent toujours le digest nu, donc c'est lui qu'il faut passer aux
    lecteurs de reçus — qui lèvent sur un digest différent au lieu de filtrer. Un nom inattendu est
    rendu tel quel : mieux vaut un digest qui ne correspondra à rien qu'une exception sur un dossier
    étranger.
    """
    return nom.split(SEPARATEUR, 1)[0]


def empreinte_de_tranche(tranche: tuple[int, int] | None) -> str:
    """Huit caracteres qui identifient une tranche, pour entrer dans un identifiant de candidat.

    POURQUOI C'EST NECESSAIRE. `candidate_id` combinait le digest de la source -- identique pour
    toutes les tranches -- et un numero de sequence tire du `CHECKPOINT.json` de la campagne, qui
    repart a 1 dans chaque tranche. Deux tranches fabriquaient donc le meme identifiant, et la
    garde d'immuabilite du registre levait `IMMUTABLE_COPY_VAULT_CANDIDATE_CONFLICT` sur la
    seconde : deux objets differents ne peuvent pas porter le meme nom, et elle avait raison.

    Longueur FIXE, pour que les identifiants restent alignes et lisibles. Sans tranche, on rend
    une chaine vide : l'appelant construit alors exactement l'ancien format.
    """
    if tranche is None:
        return ""
    debut, fin = tranche_valide(tranche)
    graine = f"{debut}-{fin}"
    return hashlib.sha256(graine.encode("utf-8")).hexdigest()[:8]


def est_tranchee(nom: str) -> bool:
    """Un dossier de campagne porte-t-il une tranche ?

    Sert à distinguer, dans un inventaire de campagnes, celles qui sont des contributions
    partielles de celles qui couvrent toute la fenêtre.
    """
    return SEPARATEUR in nom


# 10/12/2026 : sorti tel quel de `copy_vault_local_lab` (taille du fichier) ; ce labo le ré-exporte sous
# son ancien nom `_campaign_comparison_contract`. Même identité : la comparaison TRAIN est liée à SA campagne.
def campaign_comparison_contract(
    *,
    selection_digest: str,
    source_catalog_sha256: str,
    source_asset_inventory_sha256: str,
    baseline_freeze_sha256: str | None,
    engine_source_sha256: str,
    bounds: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Immutable identity for TRAIN comparisons; absent evidence stays explicitly unbound."""
    digests = (
        selection_digest, source_catalog_sha256, source_asset_inventory_sha256,
        baseline_freeze_sha256, engine_source_sha256,
    )
    if any(
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
        for value in digests
    ):
        return None
    return {
        "schema": "alina.copy_vault_baseline_comparison.v1",
        "family": "copy_vault",
        "selection_digest": selection_digest,
        "source_catalog_sha256": source_catalog_sha256,
        "source_asset_inventory_sha256": source_asset_inventory_sha256,
        "baseline_freeze_sha256": baseline_freeze_sha256,
        "temporal_windows": dict(bounds),
        # This source closure includes replay, fills, fees, spread, depth and funding logic.
        "engine_cost_execution_closure_sha256": engine_source_sha256,
        "paper_capital_usd": PAPER_EQUITY_USD,  # = PAPER_CAPITAL_USD du labo local
        "paper_leverage": PAPER_LEVERAGE,
    }


__all__ = [
    "SEPARATEUR", "nom_de_campagne", "digest_de_campagne", "est_tranchee",
    "empreinte_de_tranche", "tranche_valide", "campaign_comparison_contract",
]
