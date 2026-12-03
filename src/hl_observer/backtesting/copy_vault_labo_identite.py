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
    garde la selection de ses premieres tentatives ; une autre selection est refusee.

Aucun controle du moteur n'est retire : il recalcule toujours l'empreinte de selection a partir de l'index et de
l'inventaire DECLARES et refuse s'ils ne concordent pas.
"""
from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hl_observer.ops.echec_silencieux import noter as _noter_echec

#: Dans le dossier du rejeu : un releve par corpus explore (JSONL, en ajout seulement).
RELEVES = "INDEX_DU_COFFRE_DU_REJEU.jsonl"
#: Dans le dossier de campagne du moteur : la selection d'ordres de ses premieres tentatives.
SELECTION = "SELECTION_DU_REJEU.json"
SCHEMA_RELEVE = "hypersmart.labo_deux_phases.index_du_rejeu.v1"
SCHEMA_SELECTION = "hypersmart.labo_deux_phases.selection_du_rejeu.v1"
_RECUS = ("TRIALS.jsonl", "ATTEMPTS.jsonl")


def _hexa(valeur: Any) -> str:
    texte = str(valeur or "").lower()
    return texte if len(texte) == 64 and all(c in "0123456789abcdef" for c in texte) else ""


def index_du_rejeu(espace: str | Path, inventaire_sha256: str, index_actuel_sha256: str, *,
                   horloge: Any = time.time) -> str:
    """L'empreinte de l'index du coffre que CE dossier de rejeu declare pour CE corpus.

    Deja relevee pour cet inventaire : elle est rendue telle quelle. Sinon l'empreinte actuelle est relevee, ecrite a
    la suite, et rendue. Un releve illisible est ignore, jamais efface ; un releve impossible a ecrire ne fait pas
    echouer le manifeste (l'empreinte actuelle est rendue, comme avant ce module)."""
    fichier = Path(espace) / RELEVES
    try:
        lignes = fichier.read_text(encoding="utf-8").splitlines()
    except OSError:
        lignes = []
    for ligne in reversed(lignes):
        try:
            releve = json.loads(ligne)
        except ValueError:
            continue
        if (isinstance(releve, dict) and releve.get("source_asset_inventory_sha256") == inventaire_sha256
                and _hexa(releve.get("source_index_sha256"))):
            return _hexa(releve["source_index_sha256"])
    instant = float(horloge())
    try:
        fichier.parent.mkdir(parents=True, exist_ok=True)
        with fichier.open("a", encoding="utf-8", newline="\n") as flux:
            flux.write(json.dumps({
                "schema": SCHEMA_RELEVE, "source_asset_inventory_sha256": inventaire_sha256,
                "source_index_sha256": index_actuel_sha256, "releve_a": instant,
                "releve_le": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(instant)),
                "note": "releve au premier manifeste de ce corpus dans ce dossier ; garde ensuite",
            }, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError as exc:
        _noter_echec("backtesting/copy_vault_labo_identite.py:releve_de_l_index", exc)   # l'empreinte du moment est rendue
    return index_actuel_sha256


def _normaliser(selection: Mapping[str, Any]) -> dict[str, Any]:
    minimum, leaders = selection.get("min_notionnel_leader_usd"), selection.get("max_leaders")
    return {"min_notionnel_leader_usd": float(minimum) if minimum else None,
            "max_leaders": int(leaders) if leaders else None}


def _dire(selection: Mapping[str, Any]) -> str:
    minimum, leaders = selection["min_notionnel_leader_usd"], selection["max_leaders"]
    ordres = "tous les ordres des leaders" if minimum is None else f"les ordres de leaders d'au moins {minimum:.0f} USD"
    return ordres + ("" if leaders is None else f", {leaders} leaders au plus")


def _a_des_tentatives(campagne: Path) -> bool:
    for nom in _RECUS:
        try:
            if (campagne / nom).stat().st_size > 0:
                return True
        except OSError:
            continue
    return False


def selection_en_conflit(campagne: str | Path, selection: Mapping[str, Any]) -> str | None:
    """``None`` si ``selection`` peut etre exploree dans ``campagne`` ; sinon le motif du refus.

    La selection est ecrite dans le dossier de campagne. Tant que la campagne n'a aucune tentative, elle peut encore
    changer (il n'y a rien avec quoi se melanger) ; ensuite seule la meme selection continue la campagne."""
    campagne, voulue = Path(campagne), _normaliser(selection)
    fichier = campagne / SELECTION
    connue: Any = None
    try:
        connue = json.loads(fichier.read_text(encoding="utf-8")).get("selection")
    except (OSError, ValueError, AttributeError):
        connue = None
    if isinstance(connue, dict):
        connue = _normaliser(connue)
        if connue == voulue:
            return None
        if _a_des_tentatives(campagne):
            return (f"SELECTION_DIFFERENTE_DANS_LA_MEME_CAMPAGNE: cette campagne explore deja {_dire(connue)} ; "
                    f"y ranger {_dire(voulue)} continuerait la meme sequence de parametres sur d'autres signaux")
    try:
        campagne.mkdir(parents=True, exist_ok=True)
        provisoire = fichier.with_suffix(".json.tmp")
        provisoire.write_text(json.dumps({
            "schema": SCHEMA_SELECTION, "selection": voulue, "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "note": "selection d'ordres des tentatives de cette campagne ; une autre selection est refusee",
        }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        provisoire.replace(fichier)
    except OSError as exc:
        _noter_echec("backtesting/copy_vault_labo_identite.py:selection_du_rejeu", exc)   # la selection reste acceptee
    return None
