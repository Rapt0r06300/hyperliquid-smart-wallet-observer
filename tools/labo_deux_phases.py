"""Enchaine les DEUX PHASES du labo : preparer tranche par tranche, explorer une seule fois.

    python tools/labo_deux_phases.py . --plan runtime/reports/plan_tranches.json
    python tools/labo_deux_phases.py . --phase 1      # preparer seulement
    python tools/labo_deux_phases.py . --phase 2      # explorer un corpus deja prepare

POURQUOI DEUX PHASES. Le corpus causal exploitable fait six journees, soit une cinquantaine de
gigaoctets : on ne peut pas le charger d'un coup. Le decouper en tranches tient en memoire, mais
une tranche de quatre heures est trop courte pour un decoupage TRAIN/OOS : le labo rend
`TEMPORAL_SPLIT_INVALID_AFTER_PURGE` et n'essaie AUCUN candidat. Assez petit pour tenir = trop
petit pour chercher. L'impasse se leve en separant ce qui se decoupe de ce qui ne se decoupe pas.

  * **Phase 1**, une tranche a la fois : reconstruire les cycles du leader, en tirer les
    metaordres, et ne garder des carnets que ceux a portee causale d'un signal -- un carnet hors de
    cette fenetre ne sera JAMAIS lu par l'alignement, donc le transporter coute de la memoire pour
    rien. C'est ce tri qui fait passer d'une cinquantaine de gigaoctets a quelques-uns.
  * **Phase 2**, une seule fois : relire les tranches preparees, fusionner, et laisser le labo
    aligner, decouper TRAIN/OOS et explorer sur l'ENSEMBLE -- ou le decoupage a enfin un sens.

CE QUE CE LANCEUR NE FAIT PAS. Il ne juge rien et ne calcule aucun PnL : la phase 1 transporte et
compte, la phase 2 delegue tout verdict au labo. Un conducteur qui agregerait des verdicts de
tranches ferait une moyenne de moyennes, et c'est exactement ce que cette architecture evite.

LA MEMOIRE EST SURVEILLEE. Entre deux tranches, la phase 1 regarde la memoire libre et s'arrete
proprement plutot que de faire tomber la machine -- les collecteurs tournent a cote, et une
tranche non preparee se rattrape, un collecteur interrompu non.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import math
import re
import sys
import time
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
# LES DEUX chemins : `src` pour `hl_observer`, et la RACINE parce que le labo importe
# `tools.copy_vault_continuity`. N'ajouter que `src` donne un
# « ModuleNotFoundError: No module named 'tools' » au premier import du labo.
for _chemin in (RACINE / "src", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

from hl_observer.backtesting.copy_vault_coffre_vers_labo import (  # noqa: E402
    ACTIONS_COPIEES_PAR_LA_POLITIQUE,
    REGLE_POSITION_AVANT,
    carnets_du_coffre,
    copiable_par_la_politique,
    fills_du_coffre,
    positions_du_coffre,
)
from hl_observer.backtesting.copy_vault_labo_budget import (  # noqa: E402
    CHOIX_DE_LA_TAILLE,
    BudgetLaboInsuffisant,
    BudgetLaboInvalide,
    taille_selon_la_memoire,
)
from hl_observer.backtesting.copy_vault_labo_deux_phases import (  # noqa: E402
    FICHIER_CARNETS,
    FICHIER_METAORDRES,
    FORMAT_VERSION,
    MANIFESTE,
    TranchePreparéeInvalide,
    _manifeste_de_tranche,
    ecart_avec_le_manifeste,
    manifeste_de_provenance_locale,
    preparer_tranche,
    verifier_tranche_preparee,
)
from hl_observer.backtesting.copy_vault_labo_identite import IdentiteRejeuInvalide  # noqa: E402
from hl_observer.backtesting.copy_vault_position_derivee import (  # noqa: E402
    fusionner_positions,
    positions_depuis_les_fills,
)
from hl_observer.ops.compression_transparente import compresser_tranche  # noqa: E402

#: En dessous, la phase 1 s'arrete entre deux tranches plutot que d'etouffer la machine.
#: Une tranche non preparee se rattrape au prochain lancement ; un collecteur tue, non.
RAM_LIBRE_MINIMALE_GO = 2.5
#: 16/12/2026 : au-delà de cette part de la mémoire du PC, le calcul s'arrête ENTRE deux tranches (même code que le manque
#: de mémoire : le pilote le relance léger dans le même dossier, rien n'est perdu). Il grossissait d'une tranche à
#: l'autre (14 Go à 04:48, 19,8 Go à 06:38, 24,6 Go privés) sans le voir : seule la mémoire LIBRE était regardée. Le
#: garde l'a suspendu à 06:38 et attendait 23 Go libres pour le reprendre, ce qui n'arrive jamais : labo figé six heures.
PART_DU_PC_MAX = 0.30
LAB_RETRY_RAM = 33
LAB_NON_MESURABLE = 34
LAB_RETRY_SOURCE = 35


def _code_arret_preparation(motif: str | None, *, contrat_lanceur: bool) -> int:
    if motif == "RAM_INSUFFISANTE":
        return LAB_RETRY_RAM if contrat_lanceur else 3
    if motif == "SOURCE_TELECHARGEMENTS_EN_ATTENTE":
        return LAB_RETRY_SOURCE if contrat_lanceur else 3
    return LAB_NON_MESURABLE if contrat_lanceur else 3


#: 4/12/2026 (n° 308) : marque posee dans chaque tranche preparee SANS carnets L2 (`--sans-carnets`). Ces tranches ne
#: servent qu'aux juges en avant qui lisent les signaux seuls (prix tires des bougies du coffre) ; le moteur les refuse.
MARQUE_SANS_CARNETS = "SANS_CARNETS.json"


def _memoire_libre_go() -> float | None:
    try:
        import psutil
    except ImportError:
        return None
    return psutil.virtual_memory().available / 1e9


def _poids_du_calcul_go() -> tuple[float, float] | None:
    """(mémoire privée de CE calcul, mémoire totale du PC), en Go ; None si elle ne se lit pas."""
    try:
        import psutil

        infos = psutil.Process().memory_info()
        return float(getattr(infos, "private", 0) or infos.rss) / 1e9, psutil.virtual_memory().total / 1e9
    except Exception:  # noqa: BLE001 - sans mesure, on garde la seule règle de la mémoire libre
        return None


def _lire_json_strict(chemin: Path) -> Any:
    def objet(paires: list[tuple[str, Any]]) -> dict[str, Any]:
        resultat: dict[str, Any] = {}
        for cle, valeur in paires:
            if cle in resultat:
                raise ValueError(f"CLE_JSON_DUPLIQUEE:{cle}")
            resultat[cle] = valeur
        return resultat

    def constante(texte: str) -> Any:
        raise ValueError(f"CONSTANTE_JSON_NON_FINIE:{texte}")

    def decimal(texte: str) -> float:
        valeur = float(texte)
        if not math.isfinite(valeur):
            constante(texte)
        return valeur

    return json.loads(chemin.read_text(encoding="utf-8"), object_pairs_hook=objet,
                      parse_constant=constante, parse_float=decimal)


def _alias(objet: Mapping[str, Any], cle: str, ancien: str) -> Any:
    if cle in objet and ancien in objet and (
        type(objet[cle]) is not type(objet[ancien]) or objet[cle] != objet[ancien]
    ):
        raise ValueError(f"ALIAS_CONTRADICTOIRES:{cle}:{ancien}")
    return objet.get(cle, objet.get(ancien))


def _tranches_du_plan(chemin: Path, *, verifier_coffre: Path | None = None,
                     exiger_provenance: bool = True) -> list[tuple[int, int]]:
    plan = _lire_json_strict(chemin)
    if not isinstance(plan, dict):
        raise ValueError("PLAN_ILLISIBLE")
    if "real_execution" in plan and plan["real_execution"] is not False:
        raise ValueError("PLAN_EXECUTION_REELLE_INTERDITE")
    if "paper_read_only" in plan and plan["paper_read_only"] is not True:
        raise ValueError("PLAN_HORS_PAPER_READ_ONLY")
    declare_une_source = (
        plan.get("schema") == "hypersmart.plan_tranches_coffre.v1"
        or any(cle in plan for cle in ("local_index_sha256", "catalogue_coffre_sha256"))
    )
    if verifier_coffre is not None and (exiger_provenance or declare_une_source):
        from tools.conduire_labo_par_tranches import verifier_plan_coffre

        if refus := verifier_plan_coffre(plan, verifier_coffre):
            raise ValueError(refus)
    brut = _alias(plan, "tranches", "plan")
    if not isinstance(brut, list) or not brut:
        raise ValueError("PLAN_SANS_TRANCHES")
    tranches: list[tuple[int, int]] = []
    for rang, item in enumerate(brut, start=1):
        if isinstance(item, dict):
            debut = _alias(item, "debut_ms", "depuis_ms")
            fin = _alias(item, "fin_ms", "jusqu_a_ms")
        elif isinstance(item, list) and len(item) == 2:
            debut, fin = item
        else:
            raise ValueError(f"TRANCHE_MAL_FORMEE:{rang}")
        if type(debut) is not int or type(fin) is not int or debut < 0 or fin < debut:
            raise ValueError(f"BORNES_TRANCHE_INVALIDES:{rang}")
        if tranches and debut <= tranches[-1][1]:
            raise ValueError(f"TRANCHES_DESORDONNEES_OU_CHEVAUCHANTES:{rang}")
        tranches.append((debut, fin))
    return tranches


#: Écrit à côté du manifeste d'une tranche préparée depuis les TÉLÉCHARGEMENTS (14/12/2026).
PROVENANCE_TELECHARGEMENTS = "PROVENANCE_TELECHARGEMENTS.json"

#: Un rejeu vit dans `runtime/labo_deux_phases_<date>` : sa demande, son plan, son corpus, ses journaux, son resultat.
PREFIXE_REJEU = "labo_deux_phases_"
DEMANDE = "DEMANDE.json"
RESULTATS = "RESULTATS_PHASE2.jsonl"


def _jour_demande_valide(jour: Any) -> bool:
    if not isinstance(jour, str):
        return False
    if not jour:
        return True
    try:
        return date.fromisoformat(jour).isoformat() == jour
    except ValueError:
        return False


def _demande_de(dossier: Path) -> str | None:
    """Le jour de debut demande pour ce rejeu ("" = fenetre complete) ; None si le dossier n'est pas un rejeu lisible."""
    fichier = dossier / DEMANDE
    if not fichier.exists():
        # D'avant le 1/12/2026 au soir : un rejeu de fenetre complete, reconnu a son plan.
        return "" if (dossier / "plan_tranches.json").exists() else None
    try:
        demande = _lire_json_strict(fichier)
        jour = demande.get("depuis_utc") if isinstance(demande, dict) else None
        return jour if _jour_demande_valide(jour) else None
    except (OSError, ValueError):
        return None


def dossier_du_rejeu(root: Path, *, neuf: bool = False, depuis_utc: str = "", maintenant: float | None = None) -> Path:
    """Le dossier ou vit le rejeu a conduire : le plus recent SANS resultat et de la MEME demande, sinon un neuf.

    Un rejeu termine (il a son resultat) n'est jamais rouvert : son plan, son corpus et son resultat restent tels
    quels. Un corpus de replication (`depuis_utc`) ne reprend jamais un rejeu d'une autre fenetre : les deux
    experiences ne se melangent pas. La demande est ecrite a la creation, avant meme que le plan existe.
    """
    if not _jour_demande_valide(depuis_utc):
        raise ValueError("DEBUT_UTC_INVALIDE (attendu AAAA-MM-JJ)")
    base = Path(root) / "runtime"
    if not neuf and base.is_dir():
        candidats = [d for d in base.glob(PREFIXE_REJEU + "*")
                     if not d.is_symlink() and d.is_dir()
                     and not (d / RESULTATS).exists() and _demande_de(d) == depuis_utc]
        if candidats:
            return max(candidats, key=lambda d: d.stat().st_mtime)
    base.mkdir(parents=True, exist_ok=True)
    nom = PREFIXE_REJEU + time.strftime("%Y%m%d_%H%M%S", time.localtime(maintenant))
    suffixe = 0
    while True:
        dossier = base / (f"{nom}_{suffixe:03d}" if suffixe else nom)
        try:
            dossier.mkdir()
            break
        except FileExistsError:
            suffixe += 1
    (dossier / DEMANDE).write_text(json.dumps(
        {"depuis_utc": depuis_utc, "cree_a": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(maintenant))},
        ensure_ascii=False, indent=1), encoding="utf-8")
    return dossier


def _texte_debut_tranche(index: int, dernier_rang: int, nom: str, etat: dict[str, Any], *, maintenant: float) -> str:
    """La ligne du journal au début d'une tranche. 16/12/2026 : la fin estimée dit le JOUR si ce n'est pas aujourd'hui."""
    from hl_observer.ops.en_direct import moment_de_fin

    fin_estimee = etat.get("fin_estimee")
    return (f"   [{index}/{dernier_rang}] {nom} — reconstruction ({time.strftime('%H:%M:%S', time.localtime(maintenant))}"
            + (f", ~{etat['duree_tranche_s']} s par tranche, fin estimée "
               f"{moment_de_fin(float(fin_estimee), maintenant=maintenant)}" if fin_estimee else "") + ")")


def _texte_audit_telechargements(tranche: dict[str, Any], cumul: dict[str, Any]) -> str:
    """Affiche côte à côte le delta de cette tranche et les totaux depuis le démarrage du lecteur."""
    tranche_fichiers = json.dumps(tranche.get("fichiers", {}), ensure_ascii=False, sort_keys=True)
    tranche_fills = json.dumps(tranche.get("fills", {}), ensure_ascii=False, sort_keys=True)
    cumul_fichiers = json.dumps(cumul.get("fichiers", {}), ensure_ascii=False, sort_keys=True)
    cumul_fills = json.dumps(cumul.get("fills", {}), ensure_ascii=False, sort_keys=True)
    return (f"        [TELECHARGEMENTS] tranche : fichiers {tranche_fichiers} ; fills {tranche_fills}"
            f" | cumul depuis le démarrage : fichiers {cumul_fichiers} ; fills {cumul_fills}")


def _nom_de_tranche(index: int, debut: int, fin: int) -> str:
    """Le nom du dossier d'une tranche : son rang dans le plan et ses deux bornes. UN plan, UN jeu de noms."""
    return f"t{index:03d}_{debut}_{fin}"


def _tranche_prete(dossier: Path, debut: int, fin: int, *, sans_carnets: bool = False,
                  verifier_octets: bool = True) -> bool:
    try:
        if (dossier / MARQUE_SANS_CARNETS).exists() != sans_carnets:
            return False
        m = json.loads((dossier / MANIFESTE).read_text(encoding="utf-8"))
        if not isinstance(m, dict) or (
            type(m.get("format_version")) is not int or m["format_version"] != FORMAT_VERSION
            or m.get("identite") != dossier.name
            or type(m.get("tranche_debut_ms")) is not int or m["tranche_debut_ms"] != debut
            or type(m.get("tranche_fin_ms")) is not int or m["tranche_fin_ms"] != fin
        ):
            return False
        for nom, champ in ((FICHIER_METAORDRES, "sha256_metaordres"),
                           (FICHIER_CARNETS, "sha256_carnets")):
            fichier = dossier / nom
            taille_sha = m.get(champ)
            if (not isinstance(taille_sha, str) or re.fullmatch(r"[0-9a-f]{64}", taille_sha) is None
                    or not fichier.is_file()):
                return False
            if verifier_octets:
                with fichier.open("rb") as flux:
                    if hashlib.file_digest(flux, "sha256").hexdigest() != taille_sha:
                        return False
        return True
    except (OSError, ValueError):
        return False


def _garder_resultat(chemin: Path, ligne: dict[str, Any]) -> None:
    """AJOUTE le resultat d'un passage de phase 2 a son journal. Avant le 1/12/2026 il n'etait qu'affiche : la
    fenetre fermee, le statut, la raison et le nombre de candidats essayes etaient perdus."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("a", encoding="utf-8", newline="\n") as h:
        h.write(json.dumps(ligne, ensure_ascii=False, sort_keys=True, default=str) + "\n")


def _nombre(valeur: Any) -> float | None:
    try:
        nombre = float(valeur)
    except (TypeError, ValueError, OverflowError):
        return None
    return nombre if math.isfinite(nombre) else None


def _refus_source(nom: str, audit: dict[str, Any]) -> str | None:
    if audit.get("status") != "SHARDS_REFUSES":
        return None
    refus = audit.get("shards_refuses") or (audit.get("integrite") or {}).get("shards_refuses") or []
    return f"SOURCE_COFFRE_INCOMPLETE {nom}: {json.dumps(refus, ensure_ascii=False)}"


def _catalogue_sqd_optionnel(workspace: Path) -> dict[str, Any] | None:
    from hl_observer.backtesting.lecteur_telechargements import lire_catalogue_sqd

    try:
        return lire_catalogue_sqd(workspace)
    except FileNotFoundError:
        return None


def _lire_photo_sqd(chemin: Path) -> dict[str, Any]:
    with chemin.open(encoding="utf-8") as flux:
        photo = json.load(flux)
    fichiers = photo.get("fichiers") if isinstance(photo, dict) else None
    if not isinstance(fichiers, dict):
        raise ValueError(f"photo du catalogue SQD illisible : {chemin}")
    return fichiers


def _debut_du_corpus(sortie: Path) -> Any:
    """Première trace d'un corpus déjà commencé : son plan, ou sa plus ancienne tranche finie (la plus ancienne des deux)."""
    from datetime import datetime, timezone

    traces = [p.stat().st_mtime for p in [sortie.parent / "plan_tranches.json"] if p.is_file()]
    traces += [(d / MANIFESTE).stat().st_mtime for d in sortie.iterdir() if (d / MANIFESTE).is_file()]
    return datetime.fromtimestamp(min(traces), timezone.utc)


def photo_sqd_du_corpus(workspace: Path, sortie: Path) -> dict[str, Any] | None:
    """17/12/2026 : la photo du catalogue SQD de ce corpus (`lecteur_telechargements.PHOTO_SQD`, à côté de `sortie`).

    Prise une fois, au début de sa phase 1, puis relue telle quelle : les compléments arrivés ensuite (chaque nouveau
    compte suivi, ajouté à TOUS les jours passés) ne périment plus le corpus ; ils iront au suivant. Un corpus déjà
    commencé sans photo (avant le 17/12/2026) la date de sa première trace : ses principaux, et ses seuls compléments
    arrivés avant. Jamais écrasée : deux fenêtres (`--rangs`) gardent la même."""
    import os
    from datetime import datetime, timezone

    from hl_observer.backtesting.lecteur_telechargements import PHOTO_SQD, photo_du_catalogue_sqd

    chemin = sortie.parent / PHOTO_SQD
    if chemin.is_file():
        return _lire_photo_sqd(chemin)
    vivant = _catalogue_sqd_optionnel(workspace)
    if vivant is None:
        return None
    commence = sortie.is_dir() and any((d / MANIFESTE).is_file() for d in sortie.iterdir())
    limite = _debut_du_corpus(sortie) if commence else None
    contenu = {"schema": "hypersmart.photo_sqd_du_corpus.v1", "prise_le": datetime.now(timezone.utc).isoformat(),
               "complements_jusqu_a": limite.isoformat() if limite is not None else None,
               "fichiers": photo_du_catalogue_sqd(vivant, complements_jusqu_a=limite)}
    chemin.parent.mkdir(parents=True, exist_ok=True)
    provisoire = chemin.with_name(f"{chemin.name}.{os.getpid()}.provisoire")
    provisoire.write_text(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    try:
        os.link(provisoire, chemin)
    except FileExistsError:
        pass                                   # l'autre fenêtre l'a prise la première : c'est la sienne qui compte
    except OSError:
        if not chemin.exists():
            os.rename(provisoire, chemin)
    finally:
        provisoire.unlink(missing_ok=True)
    return _lire_photo_sqd(chemin)


def _catalogue_sqd_du_corpus(workspace: Path, sortie: Path) -> dict[str, Any] | None:
    """Phase 2 : la photo du corpus si sa phase 1 en a pris une ; sinon (corpus fait avant le 17/12/2026) le vivant."""
    from hl_observer.backtesting.lecteur_telechargements import PHOTO_SQD

    chemin = sortie.parent / PHOTO_SQD
    return _lire_photo_sqd(chemin) if chemin.is_file() else _catalogue_sqd_optionnel(workspace)


def _verifier_actualite_sqd(dossier: Path, bornes: tuple[int, int], catalogue: dict[str, Any]) -> None:
    from hl_observer.backtesting.lecteur_telechargements import verifier_sqd_actuel

    try:
        provenance = json.loads((dossier / PROVENANCE_TELECHARGEMENTS).read_text(encoding="utf-8"))
        verifier_sqd_actuel(catalogue, bornes, provenance["empreintes"])
    except (OSError, ValueError, TypeError, KeyError) as erreur:
        raise TranchePreparéeInvalide(f"{dossier.name}: {erreur}") from erreur


def tranche_reprenable(dossier: Path, bornes: tuple[int, int], nom: str, *, source_attendue: str | None = None,
                       catalogue_sqd: dict[str, Any] | None = None) -> bool:
    """Vrai si la tranche deja preparee peut etre reprise telle quelle : manifeste, rubans, bornes, identite ET regle de
    position d'aujourd'hui (10/12/2026). Sinon elle est reconstruite : un corpus ne melange jamais deux regles."""
    if not (dossier / MANIFESTE).exists():
        return False
    try:
        verifier_tranche_preparee(dossier, attendue=bornes, identite=nom, regle_position=REGLE_POSITION_AVANT,
                                 source_attendue=source_attendue)
        if source_attendue == "TELECHARGEMENTS":
            from hl_observer.backtesting.copy_vault_telechargements_vers_labo import REGLES_DU_PONT

            provenance = json.loads((dossier / PROVENANCE_TELECHARGEMENTS).read_text(encoding="utf-8"))
            if provenance["regles_du_pont"] != REGLES_DU_PONT:
                raise TranchePreparéeInvalide(f"{nom}: règles du pont modifiées")
            if catalogue_sqd is not None:
                _verifier_actualite_sqd(dossier, bornes, catalogue_sqd)
    except TranchePreparéeInvalide as erreur:
        print(f"   [A REPRENDRE] {erreur}", flush=True)
        if (dossier / PROVENANCE_TELECHARGEMENTS).exists() or source_attendue == "TELECHARGEMENTS":
            print(f"   [PROVENANCE ANTERIEURE] gardee dans {mettre_de_cote(dossier)} ; reconstruite", flush=True)
            return False
        try:
            regle = _manifeste_de_tranche(dossier / MANIFESTE).get("regle_position_avant")
        except (OSError, ValueError, AttributeError, TranchePreparéeInvalide):
            return False
        if regle != REGLE_POSITION_AVANT:     # « ne rien supprimer » : gardee a cote, jamais ecrasee
            print(f"   [REGLE ANTERIEURE] gardee dans {mettre_de_cote(dossier)} ; reconstruite", flush=True)
        return False
    return True


def mettre_de_cote(dossier: Path) -> Path:
    """Sort une tranche de `phase1` (la phase 2 lit tous ses sous-dossiers) vers `../tranches_regle_anterieure/`."""
    cote = dossier.parent.parent / "tranches_regle_anterieure"
    cote.mkdir(parents=True, exist_ok=True)
    cible, rang = cote / dossier.name, 2
    while cible.exists():
        cible, rang = cote / f"{dossier.name}_{rang}", rang + 1
    dossier.rename(cible)
    return cible


def phase_1(
    workspace: Path, tranches: list[tuple[int, int]], sortie: Path, *, reprendre: bool = True,
    min_notionnel: float | None = None, premier_rang: int = 1, sans_carnets: bool = False,
    index_carnets: bool = False, lecteur_telechargements: Any = None,
) -> dict[str, Any]:
    """Prepare chaque tranche sur disque. Reprend ou elle s'est arretee.

    `lecteur_telechargements` (14/12/2026, `hl_observer.backtesting.lecteur_telechargements`) : lire les fills et les
    carnets TÉLÉCHARGÉS (SQD + CryptoHFTData, réception observée) au lieu du coffre ; mêmes portes, même format.

    `premier_rang` est le rang, DANS LE PLAN ENTIER, de la premiere tranche recue : deux fenetres qui se partagent
    le plan (`--rangs`) ecrivent ainsi exactement les dossiers qu'une seule aurait ecrits."""
    from hl_observer.backtesting import copy_vault_executable as cv
    from hl_observer.backtesting.copy_vault_local_lab import _load_pipeline

    pipeline = _load_pipeline()   # garde pour le repli si le coffre manque
    sortie.mkdir(parents=True, exist_ok=True)
    faits: list[dict[str, Any]] = []
    sautees = 0
    arret: str | None = None
    motif_arret: str | None = None
    tranches_en_attente: list[str] = []

    lecteur = None
    if index_carnets and not sans_carnets:
        from hl_observer.backtesting.coffre_index_labo import LecteurCarnetsIndexe
        lecteur = LecteurCarnetsIndexe()
        print("[INDEX] Carnets book_l2 : option experimentale active.", flush=True)

    dernier_rang = premier_rang + len(tranches) - 1
    # 15/12/2026 : « on ne voit pas ce qui se passe en temps réel » : où en est la préparation, lu par la fenêtre du pilote
    from hl_observer.backtesting.lecteur_telechargements import SourceTelechargeeEnAttente
    from hl_observer.ops.en_direct import Suivi

    def mettre_en_attente(nom: str, raison: str) -> None:
        tranches_en_attente.append(nom)
        print(f"   [À REPRENDRE] {nom} : {raison}", flush=True)

    suivi = Suivi(workspace, quoi="Préparation du corpus", total=dernier_rang)
    if lecteur_telechargements is not None and hasattr(lecteur_telechargements, "progres"):
        lecteur_telechargements.progres = suivi.fichiers
    # 17/12/2026 : la photo du catalogue SQD de CE corpus, pour reprendre ses tranches et pour les lire (jamais le vivant)
    catalogue_sqd = photo_sqd_du_corpus(workspace, sortie) if lecteur_telechargements is not None else None
    if catalogue_sqd is not None and hasattr(lecteur_telechargements, "catalogue_sqd_fige"):
        lecteur_telechargements.catalogue_sqd_fige = catalogue_sqd
    for index, (debut, fin) in enumerate(tranches, start=premier_rang):
        nom = _nom_de_tranche(index, debut, fin)
        dossier = sortie / nom
        marque = dossier / MARQUE_SANS_CARNETS
        source_attendue = "TELECHARGEMENTS" if lecteur_telechargements is not None else "COFFRE"
        if reprendre and marque.exists() == sans_carnets and tranche_reprenable(dossier, (debut, fin), nom,
                                                                               source_attendue=source_attendue,
                                                                               catalogue_sqd=catalogue_sqd):
            sautees += 1
            continue

        libre = _memoire_libre_go()
        if libre is not None and libre < RAM_LIBRE_MINIMALE_GO:
            # On s'arrete AVANT de charger, pas pendant : la collecte tourne a cote.
            motif_arret = "RAM_INSUFFISANTE"
            arret = f"RAM_INSUFFISANTE ({libre:.1f} Go libres < {RAM_LIBRE_MINIMALE_GO})"
            print(f"   [ARRET] {arret} — {dernier_rang - index + 1} tranche(s) restante(s)")
            break
        poids = _poids_du_calcul_go() if faits else None      # au moins une tranche par lancement : il avance toujours
        if poids is not None and poids[0] > PART_DU_PC_MAX * poids[1]:
            motif_arret = "RAM_INSUFFISANTE"
            arret = (f"CALCUL_TROP_LOURD ({poids[0]:.1f} Go pour ce calcul > {PART_DU_PC_MAX:.0%} des "
                     f"{poids[1]:.0f} Go du PC)")
            print(f"   [ARRET] {arret} — je m'arrête entre deux tranches pour repartir léger ; rien n'est perdu, "
                  f"{dernier_rang - index + 1} tranche(s) restante(s) reprises au prochain lancement", flush=True)
            break

        audit_lecteur_debut = (
            lecteur_telechargements.instantane_audit()
            if lecteur_telechargements is not None
            else None
        )
        suivi.tranche(index, nom)
        print(_texte_debut_tranche(index, dernier_rang, nom, suivi.etat, maintenant=time.time()), flush=True)
        if lecteur_telechargements is not None:
            # 14/12/2026 : jours TÉLÉCHARGÉS. Chaque fill porte sa position de départ (`startPosition` de la
            # plateforme), donc OPEN/ADD se lisent sur le fill lui-même : aucune position à reconstruire.
            positions = {}
        else:
            positions, positions_audit = positions_du_coffre(workspace, debut_ms=debut, fin_ms=fin)
            if arret := _refus_source("positions", positions_audit):
                motif_arret = "SOURCE_COFFRE_INCOMPLETE"
                print(f"   [ARRET] {arret}", flush=True)
                break
            if positions_audit.get("status") == "LU_DEPUIS_LE_COFFRE":
                print(f"        positions : {positions_audit['observations_gardees']} observation(s) "
                      f"sur {positions_audit['couples_vault_coin']} couple(s) leader/coin", flush=True)
            derivees, audit_derivees = positions_depuis_les_fills(
                workspace, debut_ms=debut, fin_ms=fin)
            if arret := _refus_source("positions derivees", audit_derivees):
                motif_arret = "SOURCE_COFFRE_INCOMPLETE"
                print(f"   [ARRET] {arret}", flush=True)
                break
            if audit_derivees.get("observations_gardees"):
                avant_fusion = len(positions)
                positions = fusionner_positions(positions, derivees)
                print(f"        positions derivees : {audit_derivees['observations_gardees']} "
                      f"observation(s) sur {audit_derivees['couples_vault_coin']} couple(s) "
                      f"-> {avant_fusion} puis {len(positions)} couple(s) apres fusion", flush=True)
        if lecteur_telechargements is not None:
            suivi.appeler(
                "Vérification SHA-256 des fichiers téléchargés",
                lecteur_telechargements.prendre_les_empreintes,
            )  # empreintes de cette tranche seulement, sans interrompre leur validation
        try:
            entrees, fills_audit = suivi.appeler(
                "Lecture et reconstruction des fills", fills_du_coffre,
                workspace, debut_ms=debut, fin_ms=fin, positions=positions or None,
                **({"lire_lignes": lecteur_telechargements.lignes_fills} if lecteur_telechargements is not None else {}))
        except SourceTelechargeeEnAttente as erreur:
            mettre_en_attente(nom, str(erreur))
            continue
        if arret := _refus_source("transactions", fills_audit):
            motif_arret = "SOURCE_COFFRE_INCOMPLETE"
            print(f"   [ARRET] {arret}", flush=True)
            break
        if fills_audit.get("status") == "COFFRE_ABSENT":
            print(f"        [REPLI] coffre absent -> pipeline local ({fills_audit['chemin']})")
            entrees, _audit = pipeline.charger_entrees_alpha_notional_fixe_avec_audit(
                workspace, fenetre=(debut, fin))
        else:
            print(f"        fills : {fills_audit['lignes_lues']} lue(s) -> "
                  f"{fills_audit['entrees_rendues']} entree(s) "
                  f"({fills_audit['ecartes_libelle_inconnu']} libelle inconnu, "
                  f"{fills_audit['ecartes_champ_manquant']} champ manquant, "
                  f"{fills_audit.get('ecartes_position_inconnue', 0)} position inconnue, "
                  f"{fills_audit.get('doublons_de_hash', 0)} doublon(s) dont "
                  f"{fills_audit.get('doublons_plus_informatifs', 0)} corrige(s))", flush=True)
            print(f"        actions : {fills_audit.get('actions')}", flush=True)
        # Les CLOSE ont deja servi a reconstruire les positions et restent dans le bilan des fills.
        # Le moteur ne les groupe jamais en entrees ; son audit de groupement n'est pas utilise ici.
        metaordres, _meta_audit = suivi.appeler(
            "Construction des métaordres", cv.cluster_metaorders,
            (row for row in entrees if row.get("action") != "CLOSE"))
        del entrees
        gc.collect()
        # D'ABORD, NE GARDER QUE CE QUE LA POLITIQUE SAIT COPIER. Voir
        # `ACTIONS_COPIEES_PAR_LA_POLITIQUE` : elle ne copie que les RENFORCEMENTS, soit 0,3 % des
        # fills. Ce filtre-la est economiquement fonde -- il n'ecarte aucun candidat possible --
        # alors qu'un seuil de notionnel en ecarte, et pas ceux qu'on croit : il garde surtout de
        # gros fills isoles, qui sont des OUVERTURES, donc exactement ce que la politique refuse.
        # Mesure du 19/11/2026 : le corpus filtre a 20 000 USD rendait 765 signaux, dont 765
        # refuses en `NON_ADD_REJECTED`, donc zero candidat et zero trade.
        avant_action = len(metaordres)
        metaordres = [o for o in metaordres if copiable_par_la_politique(o)]
        print(f"        copiables par la politique "
              f"({'/'.join(ACTIONS_COPIEES_PAR_LA_POLITIQUE)}) : {len(metaordres)} "
              f"sur {avant_action}", flush=True)
        if min_notionnel:
            # LE SEUIL EN PHASE 1, parce que c'est lui qui decide quels signaux auront besoin de
            # carnets. Chaque signal retenu ouvre une fenetre de ~1 h (reference, entree, sortie) :
            # avec 89 509 signaux par tranche, les fenetres se recouvrent et couvrent tout le
            # temps, donc 98,3 % des carnets sont conserves et l'economie de la phase 1 dispar
            # ait. Mesure du 19/11/2026 : >=100 000 USD laisse 8 027 signaux sur les six journees.
            avant = len(metaordres)
            metaordres = [
                o for o in metaordres
                if (lambda v: v is not None and v >= min_notionnel)(
                    _nombre(o.get("leader_notional_usd")))
            ]
            print(f"        notionnel >= {min_notionnel:.0f} USD : {len(metaordres)} signal(aux) "
                  f"retenu(s) sur {avant}", flush=True)
        instants: dict[str, list[int]] = {}
        for ordre in metaordres:
            instants.setdefault(str(ordre["coin"]), []).append(int(ordre["signal_ts_ms"]))
        if sans_carnets:
            # 4/12/2026 (n° 308) : les juges « gros ordres 8 h » ne lisent que les signaux. Sauter les carnets L2, la
            # partie lourde, rend leur dossier assez leger pour etre prolonge chaque jour sur 90 jours.
            carnets, carnets_audit = {}, {"status": "SANS_CARNETS", "lignes_lues": 0, "carnets_gardes": 0,
                                          "coins_avec_carnets": 0}
        else:
            try:
                carnets, carnets_audit = suivi.appeler(
                    "Lecture et reconstruction des carnets", carnets_du_coffre,
                    workspace, coins=sorted(instants), debut_ms=debut, fin_ms=fin,
                    instants_par_coin=instants,
                    **({"lire_flux": lecteur.flux} if lecteur is not None else {}),
                    **({"lire_lignes": lambda c, a, b, _i=instants: lecteur_telechargements.lignes_carnets(
                        c, a, b, instants_par_coin=_i)} if lecteur_telechargements is not None else {}))
            except SourceTelechargeeEnAttente as erreur:
                mettre_en_attente(nom, str(erreur))
                del metaordres
                continue
        if arret := _refus_source("carnets", carnets_audit):
            motif_arret = "SOURCE_COFFRE_INCOMPLETE"
            print(f"   [ARRET] {arret}", flush=True)
            break
        if carnets_audit.get("status") == "COFFRE_ABSENT":
            # Repli explicite, jamais silencieux : on DIT d'ou viennent les carnets.
            print(f"        [REPLI] coffre absent -> rubans locaux ({carnets_audit['chemin']})")
            carnets, _books_audit = cv.load_observed_books(
                workspace, coins=sorted(instants), depuis_ms=debut, as_of_ms=fin)
        else:
            print(f"        coffre : {carnets_audit['lignes_lues']} ligne(s) lue(s), "
                  f"{carnets_audit['carnets_gardes']} carnet(s) retenu(s) "
                  f"sur {carnets_audit['coins_avec_carnets']} coin(s)", flush=True)

        if sans_carnets:
            dossier.mkdir(parents=True, exist_ok=True)
            (dossier / MARQUE_SANS_CARNETS).write_text(json.dumps({
                "schema": "hypersmart.tranche_sans_carnets.v1", "tranche": [debut, fin],
                "pourquoi": "signaux seuls, pour les juges en avant ; aucun carnet L2 lu : le moteur refuse ce corpus",
                "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, ensure_ascii=False) + "\n", encoding="utf-8")
        provenance = None
        if lecteur_telechargements is not None:
            from hl_observer.backtesting.copy_vault_telechargements_vers_labo import REGLES_DU_PONT

            if audit_lecteur_debut is None:
                raise RuntimeError("snapshot d'audit lecteur absent pour une tranche téléchargée")
            audit_lecteur_tranche = lecteur_telechargements.audit_depuis(audit_lecteur_debut)
            empreintes_lecteur = suivi.appeler(
                "Vérification SHA-256 des fichiers téléchargés",
                lecteur_telechargements.prendre_les_empreintes,
            )
            from hl_observer.backtesting.copy_vault_labo_deux_phases import heures_pas_encore_publiees

            if en_attente := heures_pas_encore_publiees(audit_lecteur_tranche):
                mettre_en_attente(nom, f"{en_attente} fichier(s) CryptoHFTData pas encore publié(s).")
                del metaordres, carnets
                continue
            # Les entrées sont vérifiées avant de publier le manifeste de tranche.
            provenance = {"fills": "SQD Portal, réception CryptoHFTData + marge",
                          "carnets": "CryptoHFTData l2Book, réception observée + marge",
                          "audit_lecteur": audit_lecteur_tranche, "audit_fills": fills_audit,
                          "empreintes": empreintes_lecteur,
                          "regles_du_pont": dict(REGLES_DU_PONT), "audit_carnets": carnets_audit}
            print(_texte_audit_telechargements(audit_lecteur_tranche, lecteur_telechargements.audit), flush=True)
        manifeste = suivi.appeler(
            "Écriture et vérification de la tranche", preparer_tranche,
            metaordres=metaordres, carnets=carnets, sortie=dossier,
            tranche=(debut, fin), identite=nom, provenance_telechargements=provenance)
        # 19/12/2026 (« C'est trop lent ») : la tranche naît compressée, sans perte (compression transparente de Windows,
        # revérifiée contre son manifeste) : un corpus neuf se relit environ six fois plus vite.
        compression = suivi.appeler("Compression sans perte de la tranche", compresser_tranche, dossier, manifeste)
        if compression["compresses"]:
            print(f"        compression sans perte : {compression['taille'] / 2**20:.0f} Mo -> "
                  f"{compression['sur_disque'] / 2**20:.0f} Mo sur le disque, contenu vérifié", flush=True)
        if not sans_carnets:
            (dossier / MARQUE_SANS_CARNETS).unlink(missing_ok=True)
        audit = manifeste["audit_carnets"]
        lues = int(carnets_audit.get("lignes_lues") or 0)
        retenues = int(carnets_audit.get("carnets_gardes") or audit["carnets_gardes"])
        manifeste["audit_coffre"] = dict(carnets_audit)
        taux = f" ({1 - retenues / lues:.1%} ecartees)" if lues else ""
        motifs = " ; ".join(
            f"{libelle}={carnets_audit[cle]:,}".replace(",", " ")
            for cle, libelle in (
                ("ecartes_sans_coin_ou_horloge", "sans coin ni horloge"),
                ("ecartes_champs_manquants", "champs bid/ask/capacity manquants"),
                ("ecartes_aucun_signal_assez_proche", "aucun signal assez proche"),
                ("ecartes_sans_identite_de_connexion", "sans identite de connexion"),
                ("ecartes_trop_denses", "budget d ancre plein"),
                ("ecartes_coin_sans_signal", "coin sans signal"),
                ("non_explique", "NON EXPLIQUE (anomalie)"),
            ) if carnets_audit.get(cle)
        )
        print(
            f"        {manifeste['metaordres']} metaordres | "
            f"{retenues} carnet(s) retenu(s) sur {lues} lue(s){taux}",
            flush=True,
        )
        if motifs:
            print(f"        motifs du rejet : {motifs}", flush=True)
        faits.append(manifeste)
        del metaordres, carnets
        gc.collect()

    if tranches_en_attente and arret is None:
        motif_arret = "SOURCE_TELECHARGEMENTS_EN_ATTENTE"
        arret = f"{len(tranches_en_attente)} tranche(s) à reprendre (source en attente, première : {tranches_en_attente[0]})"

    # Le denominateur honnete est le nombre de lignes LUES au coffre : c'est ce que la phase 1 a
    # traverse. `carnets_vus` ne compte que ce qui avait deja passe le filtre en flux.
    lues = sum(int(m.get("audit_coffre", {}).get("lignes_lues") or 0) for m in faits)
    gardes = sum(m["audit_carnets"]["carnets_gardes"] for m in faits)
    if lecteur is not None:
        print(f"[INDEX] {dict(lecteur.stats)}", flush=True)
    suivi.fin(f"arrêt : {arret}" if arret else f"terminée : {len(faits)} préparée(s), {sautees} déjà faite(s)")
    return {
        "tranches_du_plan": len(tranches),
        "tranches_preparees": len(faits),
        "tranches_deja_faites": sautees,
        "metaordres": sum(m["metaordres"] for m in faits),
        "lignes_lues_au_coffre": lues,
        "carnets_gardes": gardes,
        "allegement": (1 - gardes / lues) if lues else None,
        "arret": arret,
        "motif_arret": motif_arret,
    }


#: 15/12/2026 : Florent autorise le LABO (le programme, jamais une personne) à lire sa clé CryptoHFTData au moment de
#: télécharger. Elle reste en mémoire dans `collecter_cryptohftdata.Acces` : jamais affichée, écrite ni mise dans une adresse.
CLE_CRYPTOHFTDATA = Path.home() / ".alina_secrets" / "cryptohftdata_cle.txt"
#: avec le compte, ~100 fichiers/s mesurés le 1/12 à 96 en parallèle ; le régulateur freine seul si le site sature
PARALLELES_AVEC_COMPTE = 64


def lecteur_des_telechargements(workspace: Path, *, fichier_cle: Path | None = None,
                                fabriquer_acces: Any = None) -> Any:
    """Le lecteur des jours téléchargés. Sans `fichier_cle` : le site est lu SANS clé, au rythme permis (60 par minute).
    Avec (15/12/2026, accord de Florent) : lu avec son compte, `PARALLELES_AVEC_COMPTE` fichiers à la fois. Une clé
    refusée est dite en clair (sans jamais l'afficher) et le labo continue sans compte.

    Comptes lus = EXACTEMENT ceux que le téléchargement SQD a demandés (`hydromancer_fills.adresses_du_labo` : config,
    comptes des collecteurs, tous les vaults de la dernière photo). Pas les seuls 56 vaults suivis : le 25/11/2026 à 12 h,
    le coffre portait des fills de 140 comptes, et le corpus téléchargé ne doit en perdre aucun.
    """
    import httpx

    from hl_observer.backtesting.lecteur_telechargements import (
        LecteurTelechargements,
        SourceTelechargeeEnAttente,
    )

    sys.path.insert(0, str(RACINE / "tools"))
    from cryptohftdata_reseau import ClientCHD, Regulateur
    from hydromancer_fills import adresses_du_labo
    from sqd_fills import RefusPortail, Sature, restaurer_jour_catalogue

    def restaurer_sqd(nom: str) -> None:
        try:
            restaurer_jour_catalogue(Path(workspace), nom)
        except (RefusPortail, Sature, httpx.TransportError) as erreur:
            raise SourceTelechargeeEnAttente(f"SQD {nom} indisponible ({type(erreur).__name__})") from erreur

    vaults = adresses_du_labo(workspace)
    if not vaults:
        raise SystemExit("[REFUS] aucun compte du labo (config/, runtime/data/, photo des vaults) : rien a lire")
    if fichier_cle is not None and Path(fichier_cle).is_file():
        if fabriquer_acces is None:
            from collecter_cryptohftdata import Acces as fabriquer_acces
        try:
            acces = fabriquer_acces(Path(fichier_cle))
            acces.entetes()                       # un jeton tout de suite : une clé refusée se voit avant la 1re tranche
        except (Exception, SystemExit) as erreur:  # noqa: BLE001 - jamais le texte de l'erreur : il pourrait citer la clé
            print(f"[COMPTE] la clé CryptoHFTData n'a pas pu servir ({type(erreur).__name__}) : je lis sans compte, "
                  "60 fichiers par minute.", flush=True)
        else:
            client = ClientCHD(acces, regulateur=Regulateur(depart=16, maximum=PARALLELES_AVEC_COMPTE),
                               journal=Path(workspace) / "runtime" / "labo_autonome" / "erreurs_cryptohftdata.ndjson")
            print(f"[COMPTE] CryptoHFTData lu avec le compte de Florent : jusqu'à {PARALLELES_AVEC_COMPTE} fichiers "
                  "en parallèle.", flush=True)
            return LecteurTelechargements(workspace, vaults=vaults, lire_chd=client.lire, pause_s=0.0,
                                          restaurer_sqd=restaurer_sqd, paralleles=PARALLELES_AVEC_COMPTE)
    from cryptohftdata_rythme import au_rythme_commun

    client = ClientCHD(None, regulateur=Regulateur(depart=1, maximum=1, minimum=1))
    # 14/12/2026 : rythme COMMUN avec le téléchargement des prix de marque (détaché, toutes les 6 h), au lieu d'une pause
    # propre au pont : chacun à son rythme, ils doublaient la limite publique du site (60 fichiers par minute).
    return LecteurTelechargements(workspace, vaults=vaults, lire_chd=au_rythme_commun(client.lire, workspace),
                                  restaurer_sqd=restaurer_sqd, pause_s=0.0)


def lire_les_indices_choisis(fichier: Path | None) -> list[int]:
    """Une demande explicite illisible ne devient pas un lot décidé par défaut."""
    if fichier is None:
        return []
    try:
        plan = _lire_json_strict(fichier)
    except OSError as exc:
        raise ValueError("FICHIER_CHOIX_ILLISIBLE") from exc
    choix = plan.get("choix") if isinstance(plan, dict) else None
    if not isinstance(choix, list) or not choix:
        raise ValueError("LISTE_CHOIX_INVALIDE_OU_VIDE")
    indices: set[int] = set()
    for ligne in choix:
        indice = ligne.get("indice") if isinstance(ligne, dict) else None
        if type(indice) is not int or indice < 1:
            raise ValueError("INDICE_CHOISI_INVALIDE")
        indices.add(indice)
    return sorted(indices)


def tirage_limite_aux_points_choisis(tirage_du_moteur: Any, indices: Any) -> Any:
    """Le tirage du moteur, qui rend « rien » pour les points non choisis jusqu'au dernier choisi (le moteur passe
    alors au suivant, comme pour une combinaison impossible), puis redevient lui-meme. Un essai garde son numero de
    suite et ses reglages d'origine : seul l'ORDRE des essais est appris, jamais leur identite."""
    choisis = frozenset(int(i) for i in indices)
    dernier = max(choisis)

    def tirage(sequence_index: int) -> Any:
        if sequence_index <= dernier and sequence_index not in choisis:
            return None
        return tirage_du_moteur(sequence_index)

    return tirage


class LotCerveauIncomplet(RuntimeError):
    """Le labo doit s'arrêter plutôt que jouer un lot non attribuable."""


def lot_du_cerveau(workspace: Path, espace: Path, taille: int, *, pivot_train: bool = False) -> dict[str, Any]:
    """Un moteur IA absent permet le repli, un registre incohérent interdit le lot."""
    try:
        import labo_cerveau

        try:
            plan = labo_cerveau.preparer(workspace, espace, taille=taille,
                                         **({"pivot_train": True} if pivot_train else {}))
        except getattr(labo_cerveau, "LotNonMesurable", ()) as exc:
            raise LotCerveauIncomplet(str(exc)) from exc
        indices = sorted({int(choix["indice"]) for choix in (plan or {}).get("choix") or []})
        if plan is not None and plan.get("repris"):
            indices = plan["indices_restants"]
        if not indices:
            raise LotCerveauIncomplet("aucun essai restant dans un plan attribuable")
        if plan is None:
            raise LotCerveauIncomplet("le cerveau n'a pas produit de plan attribuable")
        else:
            etat = (plan.get("ia") or {}).get("etat") or "NON_DOCUMENTE"
            origine = "lot repris, aucun nouvel appel" if plan.get("repris") else "lot prepare"
            print(f"[IA] {origine} ; etat Ollama : {etat}.", flush=True)
    except LotCerveauIncomplet:
        raise
    except Exception as erreur:  # noqa: BLE001 - préserver attribution et mémoire scientifiques
        print(f"[REFUS] préparation du cerveau refusée ({type(erreur).__name__}: {erreur}) : aucun lot non attribué ne sera lancé.",
              flush=True)
        raise LotCerveauIncomplet("préparation du lot impossible") from erreur
    return {"indices_choisis": indices, "limite_du_plan": len(indices)}


def conclusion_du_cerveau(workspace: Path, espace: Path) -> dict[str, Any]:
    """Conclut chaque essai à sa source ; une panne reste récupérable et interdit un faux succès de cycle."""
    try:
        import labo_cerveau

        bilan = labo_cerveau.conclure(workspace, espace)
        if bilan is None:
            raise ValueError("le lot est incomplet ou ne possède pas de reçu de conclusion")
        return bilan
    except Exception as erreur:  # noqa: BLE001 - les essais sont deja enregistres par le moteur
        print(f"[REFUS] conclusion du cerveau impossible ({type(erreur).__name__}: {erreur}) : les essais restent "
              "dans leur journal et seront repris avant tout nouveau lot.", flush=True)
        raise LotCerveauIncomplet("conclusion du lot impossible") from erreur


def planifier_en_le_disant(planifier: Any) -> Any:
    """19/12/2026 (« C'est trop lent ») : chaque essai de taille relit tout le corpus (deux passages) sans rien écrire ;
    la fenêtre du labo n'a montré que sa ligne de lancement pendant plus de trois heures. Il se dit avant et après."""
    essais = [0]

    def planifier_dit(minimum: Any) -> Any:
        essais[0] += 1
        quoi = ("tous les ordres des leaders" if minimum is None
                else f"ordres de leaders d'au moins {float(minimum):,.0f} USD".replace(",", " "))
        print(f"[TAILLE] essai {essais[0]} : {quoi} ; relecture du corpus pour compter, rien n'est chargé", flush=True)
        plan = planifier(minimum)
        if isinstance(plan, dict):
            print(f"[TAILLE] essai {essais[0]} : {plan.get('metaordres')} metaordres, {plan.get('carnets')} carnets",
                  flush=True)
        return plan

    return planifier_dit


def phase_2(
    workspace: Path, corpus: Path, *, max_trials: int, continu: bool = False,
    journal_des_essais: Path | None = None, indices_choisis: Any = None, borne_du_plan: int | None = None,
) -> dict[str, Any]:
    """Explore UNE FOIS sur le corpus fusionne. Tout verdict appartient au labo.

    ``journal_des_essais`` (2/12/2026, demande de Florent : « voir pendant les tests un truc genre meilleure strategie :
    x dollars ») : le ``TRIALS.jsonl`` de la campagne. Quand le moteur annonce l'essai suivant, l'outil relit ce qui
    vient d'y etre ecrit et dit la meilleure strategie si elle a change. Le moteur n'est pas touche."""
    from hl_observer.backtesting import copy_vault_local_lab

    suivi = None
    if journal_des_essais is not None:
        from meilleure_strategie import Suivi

        suivi = Suivi(journal_des_essais)

    def dire(message: str) -> None:
        print(f"   {message}", flush=True)
        if suivi is not None and str(message).startswith("Essai ") and suivi.lire():
            annonce = suivi.annonce()
            if annonce:
                print(f"   >>> {annonce}", flush=True)

    tirage_du_moteur = copy_vault_local_lab._candidate_parameters
    if indices_choisis:      # 2/12/2026 : le lot choisi par l'apprenant (le moteur lui-meme n'est pas modifie)
        copy_vault_local_lab._candidate_parameters = tirage_limite_aux_points_choisis(tirage_du_moteur, indices_choisis)
        print(f"   lot choisi par le cerveau du labo : {len(set(indices_choisis))} points de la suite", flush=True)
    try:
        resultat = copy_vault_local_lab.run_local_campaign(
            workspace,
            progress=dire,
            corpus_prepare=corpus,
            max_trials=max_trials,
            # `BOUNDED_TRAIN_SEARCH_BATCH_COMPLETE` veut dire « ce LOT est fini », pas « la recherche
            # est finie » : sans le mode continu, on s'arrete apres `max_trials` essais sans jamais
            # rendre de verdict economique.
            continuous=continu,
            **({"last_sequence_index": borne_du_plan} if borne_du_plan is not None else {}),
        )
    finally:
        copy_vault_local_lab._candidate_parameters = tirage_du_moteur
    if suivi is not None:
        suivi.lire()
        print(f"   >>> {suivi.annonce(force=True)}", flush=True)                 # le bilan du lot
    return resultat


class _Double:
    """Ecrit a l'ecran ET dans le journal : ce que la fenetre affiche (lignes lues, doublons, positions inconnues,
    motifs de rejet) reste lisible apres sa fermeture. Avant le 1/12/2026, ces comptes n'etaient ecrits nulle part."""

    def __init__(self, ecran: Any, fichier: Any) -> None:
        self._ecran, self._fichier = ecran, fichier

    def write(self, texte: str) -> int:
        self._fichier.write(texte)
        return self._ecran.write(texte)

    def flush(self) -> None:
        self._fichier.flush()
        self._ecran.flush()


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument("workspace", type=Path)
    parseur.add_argument("--plan", type=Path, default=None,
                         help="plan de tranches (defaut: runtime/reports/plan_tranches.json)")
    parseur.add_argument("--sortie", type=Path, default=None,
                         help="ou vivent les tranches preparees")
    parseur.add_argument("--phase", choices=("1", "2", "tout"), default="tout")
    parseur.add_argument("--contrat-lanceur", action="store_true",
                         help="codes distincts pour reprise RAM (33) et refus non mesurable (34)")
    parseur.add_argument("--max-tranches", type=int, default=None)
    parseur.add_argument("--max-trials", type=int, default=128)
    parseur.add_argument("--continu", action="store_true",
                         help="poursuit la recherche jusqu'a un verdict, lot apres lot")
    parseur.add_argument("--min-notionnel", type=float, default=None,
                         help="notionnel minimum du leader, applique DES la phase 1")
    parseur.add_argument("--sans-carnets", action="store_true",
                         help="phase 1 : signaux seuls, sans carnets L2 (dossier des juges en avant ; le moteur le refuse)")
    parseur.add_argument("--index-carnets", action="store_true",
                         help="index experimental book_l2, limite a la phase 1")
    parseur.add_argument("--telechargements", action="store_true",
                         help="phase 1 : lire les jours TELECHARGES (SQD + CryptoHFTData, reception observee) au "
                              "lieu du coffre ; ce qui manque est telecharge a la demande, sans cle")
    parseur.add_argument("--sans-reprise", action="store_true",
                         help="refait les tranches deja preparees")
    parseur.add_argument("--rangs", default="",
                         help="DEBUT-FIN : ne preparer que ces rangs du plan (deux fenetres se partagent le travail)")
    parseur.add_argument("--espace", type=Path, default=None,
                         help="dossier du rejeu : le manifeste de provenance de CE corpus y est ecrit, puis le "
                              "moteur y travaille (defaut : le workspace, dont le manifeste doit decrire le corpus)")
    parseur.add_argument("--max-leaders", type=int, default=None,
                         help="avec --espace : ne garder que les N leaders les plus actifs (declare au manifeste)")
    parseur.add_argument("--budget-memoire", default="",
                         help="« auto » ou un nombre de Go : le labo releve le notionnel minimum du leader jusqu'a ce "
                              "que le corpus tienne dans ce budget, et l'ecrit une fois dans --espace")
    parseur.add_argument("--resultats", type=Path, default=None,
                         help="journal (JSONL, en ajout) du resultat de chaque passage de phase 2")
    parseur.add_argument("--dossier-du-rejeu", type=Path, default=None,
                         help="ecrit dans ce fichier le dossier du rejeu a conduire (le plus recent sans resultat, "
                              "sinon un neuf) et s'arrete")
    parseur.add_argument("--neuf", action="store_true", help="avec --dossier-du-rejeu : toujours un dossier neuf")
    parseur.add_argument("--depuis-utc", default="",
                         help="avec --dossier-du-rejeu : le rejeu d'un corpus de replication commencant ce jour UTC")
    parseur.add_argument("--cerveau", action="store_true",
                         help="le cerveau du labo compose le lot d'apres les essais passes (IA locale allumee a la demande), "
                              "puis ecrit ce qu'il a appris (phase 2)")
    parseur.add_argument("--pivot-train", action="store_true", help="exiger quatre bras apparies, sans repli")
    parseur.add_argument("--indices-choisis", type=Path, default=None,
                         help="fichier du cerveau du labo : les points de la suite a essayer dans ce lot (phase 2)")
    parseur.add_argument("--journal", type=Path, default=None,
                         help="recopie dans ce fichier, en ajout, tout ce qui s'affiche")
    args = parseur.parse_args(argv)
    if args.journal is None:
        return _conduire(args)
    args.journal.parent.mkdir(parents=True, exist_ok=True)
    ecran = sys.stdout
    with args.journal.open("a", encoding="utf-8", newline="\n") as fichier:
        sys.stdout = _Double(ecran, fichier)
        try:
            print(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} labo_deux_phases "
                  f"{' '.join(sys.argv[1:] if argv is None else argv)} ===", flush=True)
            return _conduire(args)
        finally:
            sys.stdout = ecran


def _conduire(args: argparse.Namespace) -> int:
    workspace = args.workspace.resolve()
    if args.dossier_du_rejeu is not None:
        try:
            dossier = dossier_du_rejeu(workspace, neuf=args.neuf, depuis_utc=args.depuis_utc or "")
        except (OSError, ValueError) as exc:
            print(f"[REFUS] Dossier de rejeu : {exc}")
            return 2
        args.dossier_du_rejeu.parent.mkdir(parents=True, exist_ok=True)
        args.dossier_du_rejeu.write_text(str(dossier), encoding="utf-8")   # lu par le lanceur (`set /p`)
        print(dossier)
        return 0
    sortie = (args.sortie or workspace / "runtime/labo_phase1").resolve()
    plan = (args.plan or workspace / "runtime/reports/plan_tranches.json").resolve()

    if args.phase in ("2", "tout") and args.max_trials <= 0:
        print("[REFUS] --max-trials doit être strictement positif.")
        return 2
    if args.cerveau and args.indices_choisis is not None:
        print("[REFUS] Choisir --cerveau ou --indices-choisis, pas les deux.")
        return 2
    try:
        indices_explicites = (lire_les_indices_choisis(args.indices_choisis)
                             if args.phase in ("2", "tout") else [])
    except ValueError as exc:
        print(f"[REFUS] Choix d'essais : {exc}")
        return LAB_NON_MESURABLE if args.contrat_lanceur else 2

    if args.max_tranches is not None and (args.phase != "1" or args.max_tranches <= 0):
        print("[REFUS] --max-tranches doit être strictement positif et réservé à la préparation seule.")
        return 2

    if args.phase in ("1", "tout"):
        if not plan.exists():
            print(f"[REFUS] plan absent : {plan}")
            print("        produire d'abord : tools/conduire_labo_par_tranches.py "
                  ". --depuis-le-coffre --sortie <plan>")
            return 2
        plan_canonique = (workspace / "runtime/reports/plan_tranches.json").resolve()
        try:
            tranches = _tranches_du_plan(
                plan, verifier_coffre=workspace, exiger_provenance=plan == plan_canonique)
        except (OSError, ValueError, TypeError) as exc:
            print(f"[REFUS] Plan du labo non valide : {exc}")
            return LAB_NON_MESURABLE if getattr(args, "contrat_lanceur", False) else 2
        du_plan = {_nom_de_tranche(i, d, f) for i, (d, f) in enumerate(tranches, start=1)}
        etrangeres = (sorted(p.name for p in sortie.iterdir() if p.is_dir() and p.name not in du_plan)
                      if sortie.is_dir() else [])
        if etrangeres:
            print(f"[REFUS] {sortie} porte {len(etrangeres)} tranche(s) d'un AUTRE plan (ex. {etrangeres[0]}).")
            print("        Les melanger ferait explorer deux decoupages a la fois : donner un dossier neuf (--sortie).")
            return 2
        premier_rang = 1
        if args.rangs:
            # UNE PART DU PLAN, pour le preparer dans deux fenetres (1/12/2026 : 3 min 30 par tranche, 92 tranches).
            try:
                premier_rang, dernier = (int(x) for x in args.rangs.split("-", 1))
            except ValueError:
                premier_rang, dernier = 0, 0
            if not 1 <= premier_rang <= dernier <= len(tranches):
                print(f"[REFUS] --rangs {args.rangs} : attendu DEBUT-FIN entre 1 et {len(tranches)}.")
                return 2
            if args.phase == "tout":
                print("[REFUS] --rangs ne prepare qu'une part du plan : la phase 2 se lance a part (--phase 2),")
                print("        quand TOUTES les tranches sont preparees.")
                return 2
            tranches = tranches[premier_rang - 1:dernier]
        if args.max_tranches:
            tranches = tranches[: args.max_tranches]
        if not tranches:
            print(f"[REFUS] aucune tranche lisible dans {plan}")
            return 2
        print(f"=== PHASE 1 : preparer {len(tranches)} tranche(s) -> {sortie} ===")
        bilan = phase_1(workspace, tranches, sortie, reprendre=not args.sans_reprise,
                        min_notionnel=args.min_notionnel, premier_rang=premier_rang,
                        **({"sans_carnets": True} if args.sans_carnets else {}),
                        **({"index_carnets": True} if getattr(args, "index_carnets", False) else {}),
                        **({"lecteur_telechargements": lecteur_des_telechargements(workspace, fichier_cle=CLE_CRYPTOHFTDATA)}
                           if getattr(args, "telechargements", False) else {}))
        allegement = bilan["allegement"]
        print(f"=== PHASE 1 terminee : {bilan['tranches_preparees']} preparee(s), "
              f"{bilan['tranches_deja_faites']} deja faite(s) ===")
        print(f"    {bilan['metaordres']} metaordres | {bilan['carnets_gardes']} carnets "
              f"retenus sur {bilan['lignes_lues_au_coffre']} lignes lues au coffre"
              + (f" ({allegement:.1%} ecartees)" if allegement is not None else ""))
        if bilan["arret"]:
            print(f"    [INCOMPLET] {bilan['arret']} — relancer pour continuer")
            if args.phase == "tout":
                print("    phase 2 NON lancee : un corpus incomplet donnerait un resultat "
                      "mesure sur moins de donnees que prevu, sans le dire.")
            motif = bilan.get("motif_arret") or "PREPARATION_INCOMPLETE"
            print(f"    [ETAT PREPARATION] {motif}", flush=True)
            return _code_arret_preparation(motif, contrat_lanceur=getattr(args, "contrat_lanceur", False))

    if args.phase in ("2", "tout"):
        espace_plan = (args.espace.resolve() if args.espace else sortie.parent) / "plan_tranches.json"
        plan_rejeu = (plan if args.plan is not None or args.phase == "tout"
                      else espace_plan if espace_plan.is_file() else plan)
        try:
            if not plan_rejeu.is_file():
                if (args.plan is not None or args.contrat_lanceur or args.phase == "tout"
                        or not sortie.is_dir() or not any(p.is_dir() for p in sortie.iterdir())):
                    raise ValueError(f"plan absent: {plan_rejeu}")
                tranches = []  # exploration locale historique sans plan; son manifeste reste vérifié en phase 2
            else:
                canonique = (workspace / "runtime/reports/plan_tranches.json").resolve()
                tranches = _tranches_du_plan(
                    plan_rejeu, verifier_coffre=workspace if plan_rejeu == canonique else None)
                attendues = {_nom_de_tranche(i, d, f): (d, f)
                         for i, (d, f) in enumerate(tranches, 1)}
                presentes = {p.name for p in sortie.iterdir() if p.is_dir()}
                if set(attendues) != presentes:
                    raise ValueError(f"absentes={sorted(set(attendues) - presentes)[:4]}; "
                                     f"etrangeres={sorted(presentes - set(attendues))[:4]}")
                catalogue_sqd = None
                catalogue_consulte = False
                for nom, fenetre in attendues.items():
                    manifeste = verifier_tranche_preparee(sortie / nom, attendue=fenetre, identite=nom)
                    if manifeste.get("source_du_corpus") == "TELECHARGEMENTS":
                        if not catalogue_consulte:
                            catalogue_sqd = _catalogue_sqd_du_corpus(workspace, sortie)
                            catalogue_consulte = True
                        if catalogue_sqd is not None:
                            _verifier_actualite_sqd(sortie / nom, fenetre, catalogue_sqd)
        except (OSError, ValueError, TypeError, TranchePreparéeInvalide) as erreur:
            print(f"[REFUS] CORPUS_INCOMPLET: {erreur}", flush=True)
            return LAB_NON_MESURABLE if args.contrat_lanceur else 2
        sans_carnets = sorted(d.name for d in sortie.iterdir() if (d / MARQUE_SANS_CARNETS).exists()) if sortie.is_dir() else []
        if sans_carnets:
            # 4/12/2026 (n° 308) : sans carnets, aucun signal n'est executable ; explorer ce corpus rendrait « rien ne
            # marche » pour une raison de preparation, pas de marche.
            print(f"[REFUS] {sortie} porte {len(sans_carnets)} tranche(s) preparee(s) sans carnets (ex. {sans_carnets[0]}) :")
            print("        ce dossier sert aux juges en avant (signaux seuls), jamais au moteur.")
            return 2
        espace = (args.espace or workspace).resolve()
        if args.budget_memoire and args.min_notionnel is None:
            if args.espace is None:
                print("[REFUS] --budget-memoire demande --espace : la taille choisie s'ecrit dans le dossier du rejeu.")
                return 2
            from hl_observer.backtesting.copy_vault_labo_budget import (
                mediane_de_la_memoire_libre,
                planifier_sur,
            )

            try:
                args.min_notionnel = taille_selon_la_memoire(
                    espace, args.budget_memoire, memoire_libre=mediane_de_la_memoire_libre,
                    planifier=planifier_en_le_disant(planifier_sur(
                        sortie, max_leaders=args.max_leaders, dire=lambda m: print(f"        {m}", flush=True))),
                    corpus=sortie, max_leaders=args.max_leaders)
            except BudgetLaboInsuffisant as exc:
                print(f"[PAUSE MEMOIRE] {exc}", flush=True)
                return _code_arret_preparation("RAM_INSUFFISANTE", contrat_lanceur=args.contrat_lanceur)
            except BudgetLaboInvalide as exc:
                print(f"[REFUS MEMOIRE] {exc}", flush=True)
                return LAB_NON_MESURABLE if args.contrat_lanceur else 2
            choix = json.loads((espace / CHOIX_DE_LA_TAILLE).read_text(encoding="utf-8"))
            print(f"[MEMOIRE] choix vérifié, budget initial {choix['budget_go']:.3g} Go : "
                  + ("TOUS les ordres des leaders" if choix["min_notionnel_leader_usd"] is None
                     else f"les ordres de leaders d'au moins {choix['min_notionnel_leader_usd']:,.0f} USD")
                  + f" : {choix['metaordres']} metaordres, {choix['carnets']} carnets, environ {choix['memoire_estimee_go']:.1f} Go")
        try:
            if args.espace is not None:
                espace.mkdir(parents=True, exist_ok=True)
                manifeste_de_provenance_locale(
                    workspace, corpus=sortie, sortie=espace / "SAFE_INPUT_MANIFEST.json",
                    max_leaders=args.max_leaders, min_notionnel_leader=args.min_notionnel)
            try:
                manifeste = json.loads((espace / "SAFE_INPUT_MANIFEST.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                manifeste = {}
            refus = (ecart_avec_le_manifeste(manifeste, workspace, sortie)
                     if isinstance(manifeste, dict) else "ILLISIBLE")
        except (IdentiteRejeuInvalide, TranchePreparéeInvalide, OSError) as exc:
            print(f"[REFUS] Provenance non mesurable : {exc}", flush=True)
            return LAB_NON_MESURABLE if args.contrat_lanceur else 2
        if refus:
            print(f"[REFUS] {refus}")
            print(f"        Le manifeste de {espace} ne decrit pas le corpus {sortie} : l'explorer rangerait ses")
            print("        essais sous l'empreinte d'un autre corpus. Donner un dossier de rejeu : --espace <dossier>")
            print("        (le manifeste de CE corpus y est ecrit ; celui de la racine n'est pas touche).")
            return 2
        digest = manifeste.get("selection_digest") if isinstance(manifeste, dict) else None
        if digest:
            # UNE CAMPAGNE = UNE SELECTION D'ORDRES (2/12/2026). La selection n'entre pas dans l'empreinte du moteur :
            # deux selections sur le meme corpus partageraient la campagne et sa sequence de parametres.
            from hl_observer.backtesting.copy_vault_labo_identite import selection_en_conflit

            conflit = selection_en_conflit(
                workspace / "runtime" / "codex_research" / "copy_vault_continuous_lab" / str(digest), manifeste)
            if conflit:
                print(f"[REFUS] {conflit}")
                print("        Donner a cette selection son propre corpus, ou reprendre le dossier de rejeu d'origine.")
                return 2
        print(f"=== PHASE 2 : explorer le corpus fusionne ({sortie}) ===")
        # Sans --indices-choisis, l'appel est EXACTEMENT celui d'avant le 2/12 (aucune option en plus).
        if args.cerveau:
            try:
                lot_choisi = lot_du_cerveau(workspace, espace, args.max_trials,
                                            **({"pivot_train": True} if getattr(args, "pivot_train", False) else {}))
            except LotCerveauIncomplet as exc:
                print(f"[REFUS] Lot du cerveau non mesurable : {exc}", flush=True)
                return LAB_NON_MESURABLE if args.contrat_lanceur else 2
        else:
            print("[IA] Pilotage Ollama desactive pour cet essai.", flush=True)
            lot_choisi = {"indices_choisis": indices_explicites} if indices_explicites else {}
        limite_plan = lot_choisi.pop("limite_du_plan", None)
        if limite_plan is not None:
            lot_choisi["borne_du_plan"] = max(lot_choisi["indices_choisis"])
        resultat = phase_2(espace, sortie, max_trials=limite_plan if limite_plan is not None else args.max_trials,
                           continu=args.continu and limite_plan is None,
                           journal_des_essais=(workspace / "runtime" / "codex_research" / "copy_vault_continuous_lab"
                                               / str(digest) / "TRIALS.jsonl") if digest else None, **lot_choisi)
        if args.resultats is not None:
            _garder_resultat(args.resultats, {
                "schema": "hypersmart.labo_deux_phases.resultat.v1",
                "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "corpus": str(sortie), "espace": str(espace),
                "selection_digest": manifeste.get("selection_digest"),
                "max_trials": args.max_trials, "continu": bool(args.continu),
                "resultat": resultat,
            })
        if args.cerveau:
            try:
                conclusion_du_cerveau(workspace, espace)
            except LotCerveauIncomplet:
                return LAB_NON_MESURABLE if args.contrat_lanceur else 2
        print(f"    statut            : {resultat.get('status')}")
        print(f"    raison            : {resultat.get('reason')}")
        print(f"    candidats essayes : {resultat.get('candidates_tested')}")
        for cle in ("daily_net_pnl_usd", "net_pnl_usd", "economically_proven"):
            if cle in resultat:
                print(f"    {cle:<18}: {resultat[cle]}")
        if resultat.get("candidates_tested", 0) == 0:
            print("    [ATTENTION] aucun candidat essaye : le resultat n'est pas un PnL, "
                  "c'est un refus. Lire la raison ci-dessus.")
            if getattr(args, "contrat_lanceur", False):
                return LAB_NON_MESURABLE
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
