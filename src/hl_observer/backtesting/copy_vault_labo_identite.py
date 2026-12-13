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
import os
import tempfile
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

from hl_observer.alerts.durability import AlertSpineError, SingleWriterFileLock, jsonl_append_fsync
from hl_observer.alerts.validation import WriterBusy
from hl_observer.ops.echec_silencieux import noter as _noter_echec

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
            # 13/12/2026 : premier relevé = aucun fichier, rien à relire. On le teste sous le verrou au lieu d'avaler
            # FileNotFoundError (cliquet `test_AUCUN_except_pass_ne_revient`) ; toute autre erreur remonte comme avant.
            if fichier.exists():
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
        chemin = campagne / nom
        try:
            if chemin.stat().st_size > 0:
                return True
        except FileNotFoundError:
            continue
        except OSError:
            raise
    return False


def _processus_actif(pid: int) -> bool:
    """Unknown process state is treated as active, so a live reservation is never stolen."""
    if pid <= 0:
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ouvrir = kernel32.OpenProcess
        ouvrir.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        ouvrir.restype = wintypes.HANDLE
        attendre = kernel32.WaitForSingleObject
        attendre.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        attendre.restype = wintypes.DWORD
        fermer = kernel32.CloseHandle
        fermer.argtypes = [wintypes.HANDLE]
        fermer.restype = wintypes.BOOL

        handle = ouvrir(0x00100000, False, pid)  # SYNCHRONIZE, sans droits de lecture/ecriture
        if not handle:
            # PID absent => arrete ; tout autre echec est incertain et donc traite comme actif.
            return ctypes.get_last_error() not in {87, 1168}  # INVALID_PARAMETER / NOT_FOUND
        try:
            return attendre(handle, 0) != 0  # WAIT_OBJECT_0 signifie que le processus est termine.
        finally:
            fermer(handle)

    return _processus_actif_posix(pid)


def _processus_actif_posix(pid: int) -> bool:
    """POSIX SEULEMENT (12/12/2026). Sous Windows, le signal 0 est CTRL_C_EVENT : un vrai Ctrl-C envoyé à toute
    la console. Le refus en tête rend l'appel inexécutable ici, comme l'exige l'invariant
    `test_aucun_ctrl_c_deguise_en_test_d_existence` ; le comportement POSIX est inchangé."""
    if os.name == "nt":
        raise RuntimeError("os.kill(pid, 0) est interdit sous Windows : signal 0 == CTRL_C_EVENT")
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _ecrire_selection_atomique(fichier: Path, voulue: Mapping[str, Any]) -> None:
    fichier.parent.mkdir(parents=True, exist_ok=True)
    contenu = json.dumps(
        {
            "schema": SCHEMA_SELECTION,
            "selection": dict(voulue),
            "owner_pid": os.getpid(),
            "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "note": "selection d'ordres des tentatives de cette campagne ; une autre selection est refusee",
        },
        ensure_ascii=False,
        indent=1,
        allow_nan=False,
    ) + "\n"
    descripteur, nom_temporaire = tempfile.mkstemp(
        prefix=f".{fichier.name}.", suffix=".tmp", dir=fichier.parent
    )
    temporaire = Path(nom_temporaire)
    try:
        with os.fdopen(descripteur, "w", encoding="utf-8", newline="\n") as flux:
            descripteur = -1
            flux.write(contenu)
            flux.flush()
            os.fsync(flux.fileno())
        os.replace(temporaire, fichier)
        temporaire = None
    finally:
        if descripteur >= 0:
            os.close(descripteur)
        if temporaire is not None:
            with suppress(FileNotFoundError):
                temporaire.unlink()


def selection_en_conflit(campagne: str | Path, selection: Mapping[str, Any]) -> str | None:
    """``None`` si ``selection`` peut etre exploree dans ``campagne`` ; sinon le motif du refus.

    La selection est ecrite dans le dossier de campagne. Tant qu'aucune tentative n'existe et que le processus ayant
    reserve la selection est termine, une nouvelle selection peut la remplacer ; une reservation active est immuable
    pour eviter deux phases 2 concurrentes sur des populations differentes."""
    campagne = Path(campagne)
    try:
        voulue = _normaliser(selection)
    except (ValueError, TypeError, OverflowError):
        return "SELECTION_DEMANDEE_INVALIDE"
    fichier = campagne / SELECTION
    try:
        campagne.mkdir(parents=True, exist_ok=True)
        with SingleWriterFileLock(fichier.with_name(f".{fichier.name}.lock")):
            connue: Any = None
            owner_pid: int | None = None
            etat_lecture = "ABSENTE"
            try:
                if fichier.is_symlink():
                    return "SELECTION_ILLISIBLE: le fichier de selection est un lien symbolique"
                contenu = fichier.read_text(encoding="utf-8")
            except FileNotFoundError:
                contenu = None
            except OSError as exc:
                _noter_echec("backtesting/copy_vault_labo_identite.py:lecture_selection", exc)
                etat_lecture = "ILLISIBLE"
                contenu = None

            if contenu is not None:
                try:
                    document = json.loads(contenu)
                    if not isinstance(document, dict) or not isinstance(document.get("selection"), dict):
                        raise ValueError("selection absente ou invalide")
                    if document.get("schema") not in (None, SCHEMA_SELECTION):
                        raise ValueError("schema de selection inconnu")
                    connue = _normaliser(document["selection"])
                    owner_brut = document.get("owner_pid")
                    if owner_brut is not None:
                        if isinstance(owner_brut, bool) or not isinstance(owner_brut, int) or owner_brut <= 0:
                            raise ValueError("processus proprietaire invalide")
                        owner_pid = owner_brut
                    etat_lecture = "LISIBLE"
                except (ValueError, TypeError, OverflowError) as exc:
                    _noter_echec("backtesting/copy_vault_labo_identite.py:selection_malformee", exc)
                    etat_lecture = "ILLISIBLE"

            if etat_lecture == "LISIBLE" and connue == voulue:
                return None
            if etat_lecture == "ILLISIBLE":
                return "SELECTION_ORIGINALE_ILLISIBLE"

            try:
                tentatives = _a_des_tentatives(campagne)
            except OSError as exc:
                _noter_echec("backtesting/copy_vault_labo_identite.py:lecture_tentatives", exc)
                return "TENTATIVES_ILLISIBLES: impossible de verifier si cette campagne a deja des essais"

            if tentatives:
                if etat_lecture == "ABSENTE":
                    return "SELECTION_ORIGINALE_ABSENTE_AVEC_TENTATIVES"
                if etat_lecture != "LISIBLE":
                    return (
                        "SELECTION_ABSENTE_OU_ILLISIBLE: des tentatives existent, mais leur population d'ordres "
                        "ne peut pas etre verifiee"
                    )
                return (
                    f"SELECTION_DIFFERENTE_DANS_LA_MEME_CAMPAGNE: cette campagne explore deja {json.dumps(connue, sort_keys=True)} ; "
                    f"y ranger {json.dumps(voulue, sort_keys=True)} continuerait la meme sequence de parametres sur d'autres signaux"
                )

            if owner_pid is not None and _processus_actif(owner_pid):
                return (
                    "SELECTION_EN_COURS: une phase 2 a reserve cette selection et son processus est encore actif; "
                    "attendre sa fin ou utiliser un dossier de campagne distinct"
                )

            try:
                _ecrire_selection_atomique(fichier, voulue)
            except (OSError, ValueError, TypeError, OverflowError) as exc:
                _noter_echec("backtesting/copy_vault_labo_identite.py:ecriture_selection", exc)
                return "SELECTION_ECRITURE_REFUSEE: la selection n'a pas ete durablement enregistree"
            return None
    except WriterBusy:
        return "SELECTION_VERROU_OCCUPE: une autre instance modifie la selection de cette campagne"
    except OSError as exc:
        _noter_echec("backtesting/copy_vault_labo_identite.py:verrou_selection", exc)
        return "SELECTION_VERROU_INDISPONIBLE: impossible de proteger l'identite de la campagne"
