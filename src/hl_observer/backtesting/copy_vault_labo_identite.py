"""L'identite d'un rejeu du labo : UN dossier de rejeu = UNE campagne du moteur (2/12/2026).

LE DEFAUT MESURE. Le manifeste de provenance d'un corpus local est reecrit a chaque lot du moteur. Il y inscrivait
l'empreinte de l'index du coffre A L'INSTANT du lot ; l'empreinte de selection en depend, et le nom du dossier de
campagne est cette empreinte. Le 2/12/2026, pendant que le certificateur remplissait le coffre, deux lots lances sur
le MEME corpus a 12:43 puis 13:04 sont donc tombes dans deux campagnes : le second a repris la sequence au numero 1 et
refait les memes essais (51 configurations communes sur 51, resultats identiques). Un coffre qui grandit ne change
pourtant rien a un corpus deja prepare.

CE QUE FAIT CE MODULE.
  * ``index_du_rejeu`` : un dossier de rejeu garde l'empreinte de l'index relevee a son PREMIER manifeste pour ce
    corpus (reconnu a l'empreinte de son inventaire). Un corpus re-prepare est une autre experience : l'index du
    moment est releve, a la suite. Rien n'est jamais efface : le fichier ne fait que s'allonger.
  * ``selection_en_conflit`` : la selection d'ordres (notionnel minimum du leader, nombre de leaders) n'entre pas
    dans l'empreinte de selection du moteur. Deux selections sur le meme corpus partageraient donc une campagne, et le
    moteur continuerait la meme sequence de parametres sur d'autres signaux sans que rien ne le dise. Une campagne
    garde la première sélection enregistrée, même tant qu'aucune tentative n'est écrite.

Aucun controle du moteur n'est retire : il recalcule toujours l'empreinte de selection a partir de l'index et de
l'inventaire DECLARES et refuse s'ils ne concordent pas.
"""
from __future__ import annotations

import json
import math
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hl_observer.alerts.durability import AlertSpineError, SingleWriterFileLock, WriterBusy, jsonl_append_fsync

#: Dans le dossier du rejeu : un releve par corpus explore (JSONL, en ajout seulement).
RELEVES = "INDEX_DU_COFFRE_DU_REJEU.jsonl"
#: Dans le dossier de campagne du moteur : la selection d'ordres de ses premieres tentatives.
SELECTION = "SELECTION_DU_REJEU.json"
SCHEMA_RELEVE = "hypersmart.labo_deux_phases.index_du_rejeu.v1"
SCHEMA_SELECTION = "hypersmart.labo_deux_phases.selection_du_rejeu.v1"
_RECUS = ("TRIALS.jsonl", "ATTEMPTS.jsonl")


class IdentiteRejeuInvalide(ValueError):
    """Le rejeu ne peut pas attribuer ce corpus à une provenance persistée."""


def _hexa(valeur: Any) -> str:
    texte = valeur.lower() if isinstance(valeur, str) else ""
    return texte if len(texte) == 64 and all(c in "0123456789abcdef" for c in texte) else ""


def index_du_rejeu(espace: str | Path, inventaire_sha256: str, index_actuel_sha256: str, *,
                   horloge: Any = time.time) -> str:
    """Fige un seul index par inventaire ; aucune attribution non enregistrée en cas d'erreur."""
    inventaire, actuel = _hexa(inventaire_sha256), _hexa(index_actuel_sha256)
    if not inventaire or not actuel:
        raise IdentiteRejeuInvalide("RELEVE_INDEX_EMPREINTE_INVALIDE")
    fichier = Path(espace) / RELEVES
    try:
        with SingleWriterFileLock(fichier.with_suffix(".lock")):
            memorises: dict[str, str] = {}
            try:
                with fichier.open(encoding="utf-8") as flux:
                    for numero, ligne in enumerate(flux, 1):
                        if not ligne.strip():
                            continue
                        releve = json.loads(ligne)
                        if not isinstance(releve, dict) or releve.get("schema") != SCHEMA_RELEVE:
                            raise IdentiteRejeuInvalide(f"RELEVE_INDEX_FORMAT_INVALIDE:{numero}")
                        cle = _hexa(releve.get("source_asset_inventory_sha256"))
                        ancien = _hexa(releve.get("source_index_sha256"))
                        if not cle or not ancien:
                            raise IdentiteRejeuInvalide(f"RELEVE_INDEX_EMPREINTE_INVALIDE:{numero}")
                        if memorises.setdefault(cle, ancien) != ancien:
                            raise IdentiteRejeuInvalide(f"RELEVE_INDEX_CONTRADICTOIRE:{numero}")
            except FileNotFoundError:
                pass
            if inventaire in memorises:
                return memorises[inventaire]
            instant = float(horloge())
            if not math.isfinite(instant) or instant < 0:
                raise IdentiteRejeuInvalide("RELEVE_INDEX_HORLOGE_INVALIDE")
            jsonl_append_fsync(fichier, {
                "schema": SCHEMA_RELEVE, "source_asset_inventory_sha256": inventaire,
                "source_index_sha256": actuel, "releve_a": instant,
                "releve_le": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(instant)),
            })
            return actuel
    except (OSError, AlertSpineError, WriterBusy, json.JSONDecodeError, UnicodeError) as exc:
        raise IdentiteRejeuInvalide("RELEVE_INDEX_NON_PERSISTE_OU_ILLISIBLE") from exc


def _normaliser(selection: Mapping[str, Any]) -> dict[str, Any]:
    minimum, leaders = selection.get("min_notionnel_leader_usd"), selection.get("max_leaders")
    if minimum is not None:
        if isinstance(minimum, bool):
            raise ValueError("notionnel booléen")
        minimum = float(minimum)
        if not math.isfinite(minimum) or minimum < 0:
            raise ValueError("notionnel invalide")
    if leaders is not None and (type(leaders) is not int or leaders < 0):
        raise ValueError("nombre de leaders invalide")
    return {"min_notionnel_leader_usd": minimum or None, "max_leaders": leaders or None}


def _a_des_tentatives(campagne: Path) -> bool:
    for nom in _RECUS:
        try:
            if (campagne / nom).stat().st_size > 0:
                return True
        except FileNotFoundError:
            continue
    return False


def selection_en_conflit(campagne: str | Path, selection: Mapping[str, Any]) -> str | None:
    """Vérifie ou enregistre la première sélection de la campagne, sous verrou."""
    campagne = Path(campagne)
    try:
        voulue = _normaliser(selection)
    except (ValueError, TypeError, OverflowError):
        return "SELECTION_DEMANDEE_INVALIDE"
    fichier = campagne / SELECTION
    try:
        with SingleWriterFileLock(fichier.with_suffix(".lock")):
            try:
                document = json.loads(fichier.read_text(encoding="utf-8"))
            except FileNotFoundError:
                document = None
                if _a_des_tentatives(campagne):
                    return "SELECTION_ORIGINALE_ABSENTE_AVEC_TENTATIVES"
            else:
                if not isinstance(document, dict) or document.get("schema") != SCHEMA_SELECTION:
                    return "SELECTION_ORIGINALE_ILLISIBLE"
                connue = document.get("selection")
                if not isinstance(connue, dict):
                    return "SELECTION_ORIGINALE_ILLISIBLE"
                try:
                    connue = _normaliser(connue)
                except (ValueError, TypeError, OverflowError):
                    return "SELECTION_ORIGINALE_ILLISIBLE"
                return None if connue == voulue else "SELECTION_DIFFERENTE_DANS_LA_MEME_CAMPAGNE"

            provisoire = fichier.with_suffix(".json.tmp")
            try:
                provisoire.write_text(json.dumps({
                    "schema": SCHEMA_SELECTION, "selection": voulue,
                    "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "note": "première sélection réservée pour cette campagne",
                }, ensure_ascii=False, indent=1, allow_nan=False) + "\n", encoding="utf-8")
                provisoire.replace(fichier)
            finally:
                provisoire.unlink(missing_ok=True)
    except (ValueError, UnicodeError):
        return "SELECTION_ORIGINALE_ILLISIBLE"
    except (OSError, WriterBusy):
        return "SELECTION_NON_PERSISTEE_OU_JOURNAUX_INACCESSIBLES"
    return None
