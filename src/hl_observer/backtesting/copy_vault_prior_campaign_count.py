"""Compter les tentatives d'une AUTRE campagne sans la charger en memoire (2/12/2026).

LE DEFAUT. Avant son premier essai, le moteur compte les essais deja faits ailleurs : c'est le nombre qui corrige ses
seuils pour les essais multiples. ``copy_vault_local_lab._prior_copy_vault_trial_count`` chargeait pour cela, en
entier, ``TRIALS.jsonl`` et ``ATTEMPTS.jsonl`` de chaque autre campagne. Celle du 12/11/2026 pese 1,33 Go sur disque
(133 806 essais) : 5,2 Go en memoire (facteur 3,9, mesure sur la campagne du 22/11), a CHAQUE lancement et quelle que
soit la taille du corpus. C'est ce qui faisait dire « il faut 8 Go libres » : le moteur ne demarrait jamais.

LE CORRECTIF NE RETIRE AUCUN CONTROLE.
  * chaque ligne passe par le MEME code de validation (``_iter_campaign_trials`` / ``_iter_campaign_attempts``, les
    boucles des deux chargeurs devenues des iterateurs) ;
  * les deux chaines de recus sont verifiees par les MEMES fonctions, qui lisent les lignes au fil de l'eau ;
  * le recoupement essai <-> tentative et les controles du point de reprise restent dans
    ``_checkpoint_resume_state``, qui recoit des lignes allegees (les sept champs qu'il lit) et les chaines deja
    verifiees.
Seules les lignes ne sont plus gardees : ~0,25 Go au lieu de 5,2.

LE CACHE. Une campagne passee ne change plus. Son compte VALIDE est ecrit a cote de ses recus avec leur SHA-256 ; il
n'est repris que si les trois recus sont identiques octet pour octet. Un octet change : tout est revalide.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

SCHEMA = "hypersmart.copy_vault_prior_attempt_count.v1"
CACHE = "PRIOR_ATTEMPT_COUNT.json"
_RECUS = ("TRIALS.jsonl", "ATTEMPTS.jsonl", "CHECKPOINT.json")
#: Ce que ``_checkpoint_resume_state`` lit d'une ligne : rien d'autre n'est garde.
_CHAMPS = ("schema", "attempt_receipt_sha256", "sequence_index", "trial_number", "parameter_signature",
           "engine_source_sha256", "campaign_config_sha256")
#: Lus sur la PREMIERE ligne seulement (identite des donnees quand le point de reprise ne la porte pas).
_IDENTITE = ("source_catalog_sha256", "source_asset_inventory_sha256")


def empreinte_des_recus(campaign: Path) -> dict[str, Any]:
    """Taille et SHA-256 des trois recus d'une campagne (``None`` pour un recu absent), lus par blocs."""
    sortie: dict[str, Any] = {}
    for nom in _RECUS:
        chemin = campaign / nom
        if not chemin.is_file():
            sortie[nom] = None
            continue
        condense = hashlib.sha256()
        with chemin.open("rb") as flux:
            for bloc in iter(lambda: flux.read(1 << 20), b""):
                condense.update(bloc)
        sortie[nom] = {"octets": chemin.stat().st_size, "sha256": condense.hexdigest()}
    return sortie


def _alleger(lignes: Iterable[Mapping[str, Any]], gardees: list[dict[str, Any]]) -> Iterator[Mapping[str, Any]]:
    """Laisse passer chaque ligne VALIDEE vers la verification de chaine, et n'en garde que les champs utiles."""
    for ligne in lignes:
        champs = _CHAMPS if gardees else (*_CHAMPS, *_IDENTITE)
        gardees.append({champ: (sys.intern(valeur) if isinstance(valeur := ligne[champ], str) else valeur)
                        for champ in champs if champ in ligne})
        yield ligne


def tentatives_en_flux(campaign: Path) -> int:
    """Le compte de tentatives d'une campagne, avec TOUS les controles de l'ancien chemin, sans garder ses lignes."""
    from hl_observer.backtesting import copy_vault_local_lab as labo

    trial_path, attempt_path, checkpoint_path = (campaign / nom for nom in _RECUS)
    if trial_path.is_symlink() or attempt_path.is_symlink() or checkpoint_path.is_symlink():
        raise ValueError("prior Copy-Vault campaign receipt is symlinked")
    # Les recus portent le digest NU, pas le nom du dossier (qui peut porter la tranche).
    digest = labo._digest_de_campagne(campaign.name)
    essais: list[dict[str, Any]] = []
    tentatives: list[dict[str, Any]] = []
    chaine_essais = labo._campaign_trial_chain(_alleger(labo._iter_campaign_trials(trial_path, digest), essais))
    chaine_tentatives = labo._campaign_attempt_chain(
        _alleger(labo._iter_campaign_attempts(attempt_path, digest), tentatives))
    checkpoint = None
    if checkpoint_path.is_file():
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if not isinstance(checkpoint, dict):
            raise ValueError("prior Copy-Vault checkpoint is invalid")
    premiere = (tentatives or essais or [{}])[0]

    def identite(nom: str) -> str:
        return str((checkpoint or {}).get(nom) or premiere.get(nom) or "")

    etat = labo._checkpoint_resume_state(
        checkpoint, essais, attempts=tentatives, chains=(chaine_essais, chaine_tentatives),
        selection_digest=campaign.name,
        source_catalog_sha256=identite("source_catalog_sha256"),
        source_asset_inventory_sha256=identite("source_asset_inventory_sha256"),
        engine_source_sha256=identite("engine_source_sha256"),
        campaign_config_sha256=identite("campaign_config_sha256"),
    )
    return int(etat["campaign_attempts"])


def tentatives_verifiees(campaign: Path, *, calculer: Callable[[Path], int] = tentatives_en_flux) -> int:
    """Le compte VALIDE d'une campagne : repris du cache si ses recus sont identiques octet pour octet, sinon
    recalcule (toutes validations faites) puis mis en cache. Un compte refuse n'est jamais ecrit."""
    for nom in (*_RECUS, CACHE):
        if (campaign / nom).is_symlink():
            raise ValueError("prior Copy-Vault campaign receipt is symlinked")
    recus = empreinte_des_recus(campaign)
    cache = campaign / CACHE
    connu: Any = None
    if cache.is_file():
        try:
            connu = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            connu = None
    if (isinstance(connu, dict) and connu.get("schema") == SCHEMA and connu.get("recus") == recus
            and type(connu.get("campaign_attempts")) is int and connu["campaign_attempts"] >= 0):
        return connu["campaign_attempts"]
    nombre = int(calculer(campaign))
    try:
        provisoire = cache.with_suffix(".json.tmp")
        provisoire.write_text(json.dumps({"schema": SCHEMA, "recus": recus, "campaign_attempts": nombre,
                                          "valide_a": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, indent=1),
                              encoding="utf-8")
        provisoire.replace(cache)
    except OSError as exc:                              # un cache qu'on ne peut pas ecrire ne fait pas echouer le compte
        from hl_observer.ops.echec_silencieux import noter as _noter_echec

        _noter_echec("backtesting/copy_vault_prior_campaign_count.py:cache_du_compte", exc)
    return nombre
