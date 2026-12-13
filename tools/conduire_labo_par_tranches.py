#!/usr/bin/env python3
"""CONDUIRE LE LABO PAR TRANCHES : six journées lues l'une après l'autre, jamais ensemble.

POURQUOI. Le labo chargeait tout le corpus à l'étape 2 : 31,8 Go de fills (8 464 251 lignes à
3 754 octets) et 20,4 Go de carnets (7 527 878 à 2 713), ce qui faisait couper l'enveloppe du
rejeu pour mémoire critique. `run_local_campaign` sait désormais travailler sur une tranche ; cet
outil l'appelle une fois par tranche et combine les rapports par `agregation_tranches`.

DEUX CHOSES QU'IL NE FAIT PAS, VOLONTAIREMENT :

* il ne découpe pas par journée calendaire. Les six journées du corpus sont très inégales — le
  13/11 porte 2 172 496 fills contre 476 078 le 18/11, soit 4,6 fois plus — et la plus dense
  demanderait ~7 Go de fills plus ~4,8 Go de carnets. Le découpage suit donc la DENSITÉ RÉELLE du
  ruban, mesurée en flux avant de commencer, avec un budget de lignes par tranche ;
* il ne fabrique aucun total. Une tranche dont le labo ne rend rien laisse l'agrégat NON
  EXPLOITABLE, avec sa raison. C'est `agregation_tranches` qui porte ce refus, et il est testé là.

PAPER / LECTURE SEULE : aucune requête réseau, aucun ordre, aucune écriture hors du rapport.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))
# La RACINE aussi : `copy_vault_local_lab` importe `tools.copy_vault_continuity`, donc sans elle
# l'import du labo leve `ModuleNotFoundError: No module named 'tools'`. Defaut trouve en lancant
# la conduite reelle le 18/11/2026 : `--plan-seulement` ne l'avait jamais vu, puisqu'il ne charge
# pas le labo. Un outil dont seul le mode « plan » a tourne n'est pas un outil verifie.
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

from hl_observer.backtesting import agregation_tranches as AG  # noqa: E402
from hl_observer.ops import budget_ram as RAM  # noqa: E402

SCHEMA = "hypersmart.conduite_labo_tranches.v1"

#: Le ruban dont la densité décide du découpage : c'est lui qui pèse le plus (7,12 Go mesurés).
RUBAN_FILLS = Path("runtime") / "data" / "vault_fills_live.jsonl"

#: Octets par fill en memoire, MESURES le 18/11/2026 (400 000 lignes chargees = 1,50 Go).
#: Sert a estimer le besoin d'une tranche avant de la lancer, pas a le garantir.
OCTETS_PAR_FILL = 3_754

#: Marge pour les carnets de la tranche et le reste de l'etape 2.
#:
#: MESURE SUR LES 129 HEURES DU CORPUS (18/11/2026), rapport des octets carnets/fills :
#:     median 0,70  |  p10 0,43  |  p90 1,03  |  max 1,39
#: soit un facteur `1 + rapport` : median 1,70, p90 2,03, max 2,39.
#:
#: J'avais d'abord pose 1,8, deduit de la seule journee du 18/11 : ce facteur SOUS-ESTIME le besoin
#: une heure sur dix. Pour une GARDE memoire, se tromper vers le bas est le mauvais sens de
#: l'erreur -- elle laisserait partir une tranche qu'elle croyait legere. On prend donc le maximum
#: observe, arrondi vers le haut.
FACTEUR_CARNETS = 2.4

#: Lignes de fills par tranche. 500 000 lignes ont été mesurées à 1,54 Go de pic pour l'étape 2
#: (476 078 fills retenus le 18/11), carnets non compris : c'est un budget prudent sur une machine
#: où la RAM libre tourne autour de 10 Go.
BUDGET_LIGNES = 500_000

#: Granularité du découpage. Descendre sous l'heure ne sert à rien ici : la détention médiane des
#: leaders est de ~47 min, donc une tranche plus courte couperait la plupart des épisodes.
PAS_MS = 3_600_000

_TS = re.compile(rb'"ts_ms":\s*(\d+)')

#: Le seuil du labo, reapplique par l'agregat sur l'UNION des journees des tranches. Il vaut
#: `copy_vault_local_lab._MINIMUM_SIGNAL_UTC_DAYS` : importe plutot que recopie, pour qu'une seule
#: valeur existe.
try:
    from hl_observer.backtesting.copy_vault_local_lab import (  # noqa: E402
        _MINIMUM_SIGNAL_UTC_DAYS as JOURS_MINIMUM,
    )
except ImportError:            # pragma: no cover - le labo doit etre importable ; on le dit
    JOURS_MINIMUM = 6


def _signature_fichier(chemin: Path) -> tuple[int, int, int] | None:
    try:
        info = Path(chemin).stat()
    except OSError:
        return None
    return int(info.st_size), int(info.st_mtime_ns), int(info.st_ctime_ns)


def mesurer_ruban(ruban: Path, *, pas_ms: int = PAS_MS) -> dict[str, Any]:
    """Mesure en un seul passage densité, jours UTC et empreintes exactes par seau.

    Le hachage inclut les octets de chaque ligne admissible, dans l'ordre lu. Une modification
    ligne pour ligne à cardinalité constante invalide donc le reçu de tranche. Les stats avant/après
    détectent une source qui change pendant la mesure; on refuse alors de lancer une preuve.
    """
    if type(pas_ms) is not int or pas_ms <= 0:
        raise ValueError("PAS_MS_DOIT_ETRE_POSITIF")
    chemin = Path(ruban)
    avant = _signature_fichier(chemin)
    compte: dict[int, int] = {}
    empreintes: dict[int, Any] = {}
    jours: set[str] = set()
    timestamps_utc_illisibles = 0
    try:
        flux = chemin.open("rb")
    except OSError as exc:
        return {
            "densite": {}, "empreintes_par_seau": {}, "jours_utc": [],
            "timestamps_utc_illisibles": 0, "stable": False,
            "raison": f"RUBAN_ILLISIBLE:{type(exc).__name__}",
            "signature_fichier": avant,
        }
    with flux:
        for ligne in flux:
            trouve = _TS.search(ligne)
            if trouve is None:
                continue
            timestamp = int(trouve.group(1))
            seau = timestamp // pas_ms * pas_ms
            compte[seau] = compte.get(seau, 0) + 1
            digest = empreintes.setdefault(seau, hashlib.sha256())
            digest.update(len(ligne).to_bytes(8, "big"))
            digest.update(ligne)
            try:
                jours.add(datetime.fromtimestamp(timestamp / 1000, UTC).date().isoformat())
            except (OverflowError, OSError, ValueError):
                timestamps_utc_illisibles += 1
    apres = _signature_fichier(chemin)
    return {
        "densite": compte,
        "empreintes_par_seau": {seau: digest.hexdigest() for seau, digest in empreintes.items()},
        "jours_utc": sorted(jours),
        "timestamps_utc_illisibles": timestamps_utc_illisibles,
        "stable": avant is not None and avant == apres,
        "raison": None if avant is not None and avant == apres else "RUBAN_MODIFIE_PENDANT_MESURE",
        "signature_fichier": avant,
    }


def densite_par_pas(ruban: Path, *, pas_ms: int = PAS_MS) -> dict[int, int]:
    """Compatibilité : densité horaire mesurée en flux."""
    return mesurer_ruban(ruban, pas_ms=pas_ms)["densite"]


def identites_exactes_par_tranche(
    tranches: Sequence[tuple[int, int]],
    *,
    densite: Mapping[int, int],
    empreintes_par_seau: Mapping[int, str],
    corpus: str,
) -> dict[tuple[int, int], str]:
    """Lie chaque fenêtre au manifeste SAFE et aux octets réels de ses lignes fills."""
    resultat: dict[tuple[int, int], str] = {}
    for tranche in tranches:
        debut, fin = tranche
        seaux = [
            [int(seau), int(densite[seau]), str(empreintes_par_seau.get(seau, ""))]
            for seau in sorted(densite)
            if debut <= seau <= fin
        ]
        if not seaux or any(not item[2] for item in seaux) or corpus == CORPUS_INCONNU:
            resultat[(debut, fin)] = ""
            continue
        contenu = json.dumps(
            {"corpus": corpus, "tranche": [debut, fin], "seaux": seaux},
            sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        ).encode("ascii")
        resultat[(debut, fin)] = hashlib.sha256(contenu).hexdigest()
    return resultat


#: Les familles du coffre qui portent des fills de leaders. Ce sont elles qui dimensionnent les
#: tranches : les carnets suivent le meme decoupage temporel, et les autres familles sont legeres.
FAMILLES_FILLS = ("fills_forward", "fills_backfill")


def densite_depuis_le_coffre(
    index: Path, *, familles: Sequence[str] = FAMILLES_FILLS, pas_ms: int = PAS_MS,
    depuis_ms: int | None = None, jusqu_a_ms: int | None = None,
) -> dict[str, Any]:
    """La densite par pas de temps, lue dans l'INDEX du coffre -- sans ouvrir un seul shard.

    Chaque shard porte `famille`, `ts_min_ms`, `ts_max_ms` et `deposes`. Un shard qui tient dans un
    seul pas y verse toutes ses lignes (exact) ; un shard a cheval les repartit au prorata de la
    duree, ce qui est une HYPOTHESE -- la vraie repartition peut etre concentree sur quelques
    minutes. Acceptable pour dimensionner des tranches, pas pour mesurer quoi que ce soit, et le
    nombre de shards concernes est publie : sans lui, on ne saurait pas si le plan vaut 99 % ou 60 %.
    """
    try:
        index_bytes = Path(index).read_bytes()
        index_sha256 = hashlib.sha256(index_bytes).hexdigest()
        charge = json.loads(index_bytes.decode("utf-8"))
        del index_bytes
    except (OSError, ValueError) as exc:
        return {"densite": {}, "raison": f"INDEX_ILLISIBLE:{type(exc).__name__}",
                "shards_lus": 0, "shards_repartis": 0, "lignes": 0}
    shards = charge.get("shards") if isinstance(charge, dict) else None
    if not isinstance(shards, list):
        return {"densite": {}, "raison": "INDEX_SANS_SHARDS",
                "shards_lus": 0, "shards_repartis": 0, "lignes": 0}
    voulues = {str(f) for f in familles}
    densite: dict[int, int] = {}
    lus = repartis = lignes = 0
    sans_bornes = hors_fenetre = hors_lignes = 0

    def _dans_la_fenetre(seau: int) -> bool:
        """Un seau est retenu s'il recoupe la fenetre du labo. Le pas entier compte : un seau qui
        commence avant `depuis_ms` mais se termine apres porte des lignes que le labo lira."""
        if depuis_ms is not None and seau + pas_ms - 1 < depuis_ms:
            return False
        return not (jusqu_a_ms is not None and seau > jusqu_a_ms)
    for shard in shards:
        if not isinstance(shard, dict) or str(shard.get("famille")) not in voulues:
            continue
        try:
            debut = int(shard["ts_min_ms"])
            fin = int(shard["ts_max_ms"])
            deposes = int(shard["deposes"])
        except (KeyError, TypeError, ValueError):
            sans_bornes += 1
            continue
        if deposes <= 0 or debut <= 0 or fin < debut:
            sans_bornes += 1
            continue
        # Hors de la FENETRE DU LABO, un shard ne sera jamais lu : le compter ferait annoncer un
        # travail que personne ne fera. Le coffre porte 14 031 heures ; le labo en lit 129.
        if depuis_ms is not None and fin < depuis_ms:
            hors_fenetre += 1
            continue
        if jusqu_a_ms is not None and debut > jusqu_a_ms:
            hors_fenetre += 1
            continue
        lus += 1
        premier, dernier = debut // pas_ms, fin // pas_ms
        if premier == dernier:
            seau = premier * pas_ms
            if _dans_la_fenetre(seau):
                densite[seau] = densite.get(seau, 0) + deposes
                lignes += deposes
            else:
                hors_lignes += deposes
            continue
        repartis += 1
        seaux = list(range(premier, dernier + 1))
        part, reste = divmod(deposes, len(seaux))
        for rang, index_seau in enumerate(seaux):
            seau = index_seau * pas_ms
            # le reste va aux premiers seaux : la somme reste EXACTE, aucune ligne perdue
            portion = part + (1 if rang < reste else 0)
            # ON NE VERSE QUE DANS LES SEAUX DE LA FENETRE. Un shard de 2023 finissant apres le
            # 13/11/2026 passait le filtre des shards et versait des lignes dans des milliers de
            # seaux anterieurs : le plan annoncait 14 031 heures de travail imaginaire.
            if _dans_la_fenetre(seau):
                densite[seau] = densite.get(seau, 0) + portion
                lignes += portion
            else:
                hors_lignes += portion
    return {
        "densite": densite, "raison": None, "shards_lus": lus,
        "index_sha256": index_sha256,
        "shards_repartis": repartis, "shards_sans_bornes": sans_bornes,
        "shards_hors_fenetre": hors_fenetre, "lignes": lignes,
        "lignes_hors_fenetre": hors_lignes,
        "fenetre": [depuis_ms, jusqu_a_ms],
        # Ce que le plan vaut : la part des shards dont les lignes ont ete REPARTIES au prorata
        # plutot que placees exactement. Sans ce chiffre, on ne saurait pas s'il vaut 99 % ou 60 %.
        "part_repartie": round(repartis / lus, 4) if lus else None,
    }


def decouper(
    densite: Mapping[int, int], *, budget: int = BUDGET_LIGNES, pas_ms: int = PAS_MS
) -> list[tuple[int, int]]:
    """Des tranches CONTIGUËS dont aucune ne dépasse le budget, sauf un pas indivisible.

    Les tranches se touchent sans se recouvrir (`fin + 1 == debut` de la suivante), ce que
    `agregation_tranches.couverture` vérifie ensuite : un trou laisserait croire qu'une période vaut
    zéro, un recouvrement compterait deux fois les mêmes signaux.

    Un pas seul au-dessus du budget n'est pas découpé plus fin : on le rend tel quel et l'appelant
    verra sa taille. Le casser en deux séparerait des fills que la reconstruction doit voir
    ensemble, et ce serait un mensonge plus coûteux qu'une tranche lourde.

    CE QUE LA COUVERTURE COUVRE. Les tranches s'étendent sur la période où il y a des FILLS, et
    non sur le calendrier. Une période sans aucun fill n'est donc dans aucune tranche -- et
    c'est correct : sans signal il n'y a rien à évaluer, et un carnet sans signal ne sert à
    rien. Le ruban L2 du corpus porte ainsi quelques milliers de carnets d'octobre, très
    antérieurs au premier jour liable : aucune tranche ne les lira, et aucune mesure ne les
    réclame. Lire `couverture()` comme « tout le corpus est couvert » serait donc un
    contresens : elle dit que les tranches ne laissent ni trou ni recouvrement ENTRE ELLES.
    """
    if not densite:
        return []
    seaux = sorted(densite)
    tranches: list[tuple[int, int]] = []
    debut = seaux[0]
    cumul = 0
    for seau in seaux:
        lignes = int(densite[seau])
        if cumul and cumul + lignes > budget:
            tranches.append((debut, seau - 1))
            debut, cumul = seau, lignes
        else:
            cumul += lignes
    tranches.append((debut, seaux[-1] + pas_ms - 1))
    return tranches


CORPUS_INCONNU = "corpus-inconnu"


def digest_du_corpus(workspace: Path) -> str:
    """L'identite de la SOURCE : le `selection_digest` du manifeste SAFE du workspace.

    Il scelle le catalogue des shards consommes. Un manifeste illisible ne fait pas echouer la
    conduite : on rend `CORPUS_INCONNU`, qui est distinct de tout digest reel -- donc un journal
    ecrit avec un digest connu ne sera pas repris par erreur, et l'inverse non plus.
    """
    chemin = Path(workspace) / "SAFE_INPUT_MANIFEST.json"
    try:
        manifeste = json.loads(chemin.read_text(encoding="utf-8"))
        digest = manifeste["selection_digest"]
    except (OSError, ValueError, TypeError, KeyError):
        return CORPUS_INCONNU
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(char not in "0123456789abcdefABCDEF" for char in digest)
    ):
        return CORPUS_INCONNU
    return digest.lower()


def empreinte_du_decoupage(
    tranches: Sequence[tuple[int, int]], *, corpus: str = CORPUS_INCONNU
) -> str:
    """Ce qui identifie une conduite : son decoupage ET son corpus.

    Les bornes viennent de la densite du ruban, donc un ruban different donne presque toujours un
    decoupage different -- mais « presque toujours » n'est pas « toujours ». Deux corpus de meme
    densite horaire et de contenu different donneraient les memes bornes : la reprise rendrait alors
    des rapports qui ne decrivent pas les donnees presentes. D'ou le digest de la source.

    Un journal ecrit pour une autre empreinte est inutilisable -- pas « approximativement bon ».
    """
    bornes = ";".join(f"{int(debut)}-{int(fin)}" for debut, fin in tranches)
    graine = f"{corpus}|{bornes}"
    return hashlib.sha256(graine.encode("utf-8")).hexdigest()[:16]




def lire_le_journal(
    chemin: Path,
    identites: Mapping[tuple[int, int], str],
    *,
    corpus_attendu: str | None = None,
    champs_mesures: Sequence[str] = (),
) -> dict[str, Any]:
    """Reprend uniquement un reçu valide, unique et lié à la génération actuelle."""
    deja: dict[tuple[int, int], Mapping[str, Any]] = {}
    deja_vues: set[tuple[int, int]] = set()
    doublons: set[tuple[int, int]] = set()
    illisibles = perimees = recus_invalides = 0
    try:
        flux = chemin.open("r", encoding="utf-8")
    except OSError:
        return {
            "rapports": deja, "lignes_illisibles": 0, "autre_decoupage": 0,
            "recus_invalides": 0, "doublons": 0, "journal": False,
        }
    with flux:
        for ligne in flux:
            ligne = ligne.strip()
            if not ligne:
                continue
            try:
                enregistre = json.loads(ligne)
                if not isinstance(enregistre, Mapping):
                    raise TypeError("ENREGISTREMENT_NON_OBJET")
                bornes_brutes = enregistre["tranche"]
                if (
                    not isinstance(bornes_brutes, list)
                    or len(bornes_brutes) != 2
                    or any(type(v) is not int for v in bornes_brutes)
                ):
                    raise TypeError("BORNES_INVALIDES")
                cle = (bornes_brutes[0], bornes_brutes[1])
                rapport = enregistre["rapport"]
                signature = enregistre["empreinte"]
                corpus_ligne = enregistre.get("corpus")
            except (ValueError, TypeError, KeyError, IndexError):
                illisibles += 1
                continue
            attendue = identites.get(cle)
            if (
                attendue is None
                or not isinstance(signature, str)
                or signature != attendue
                or (corpus_attendu is not None and corpus_ligne != corpus_attendu)
            ):
                perimees += 1
                continue
            if not isinstance(rapport, Mapping):
                illisibles += 1
                continue
            erreur = AG.valider_rapport(
                rapport, cle, identite_donnees_attendue=attendue,
                champs_mesures=champs_mesures,
            )
            if erreur is not None:
                recus_invalides += 1
                continue
            if cle in doublons:
                continue
            if cle in deja_vues:
                doublons.add(cle)
                deja.pop(cle, None)
                recus_invalides += 1
                continue
            deja_vues.add(cle)
            deja[cle] = rapport
    return {
        "rapports": deja,
        "lignes_illisibles": illisibles,
        "autre_decoupage": perimees,
        "recus_invalides": recus_invalides,
        "doublons": len(doublons),
        "journal": True,
    }


def _noter_au_journal(chemin: Path, empreinte: str, tranche: tuple[int, int],
                      rapport: Mapping[str, Any], *, corpus: str = "") -> None:
    """Ecrit APRES la tranche et vidange tout de suite : une coupure ne perd que la derniere.

    `corpus` est publie sans servir a la comparaison : une reprise qui traverse deux corpus reste
    acceptee tranche par tranche, mais elle doit se VOIR dans le journal.
    """
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with open(chemin, "a", encoding="utf-8", newline="") as flux:
        flux.write(json.dumps(
            {"empreinte": empreinte, "tranche": [int(tranche[0]), int(tranche[1])],
             "corpus": corpus, "rapport": rapport},
            ensure_ascii=False, default=str) + chr(10))
        flux.flush()
        os.fsync(flux.fileno())


def _rss() -> int:
    """La memoire de CE processus, ou 0 si on ne peut pas la lire.

    Un chiffre indisponible ne doit pas empecher la conduite : il rend la ligne de rapport moins
    informative, rien de plus. On ne devine pas une valeur a sa place.
    """
    try:
        import psutil

        return int(psutil.Process().memory_info().rss)
    except Exception:          # noqa: BLE001 — psutil absent ou refuse : on le dit par un 0
        return 0


def _jour(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d %H:%M")


def conduire(
    workspace: Path,
    tranches: Sequence[tuple[int, int]],
    *,
    lancer: Callable[[Path, tuple[int, int]], Mapping[str, Any]],
    additifs: Sequence[str] = (),
    ratios: Sequence[tuple[str, str]] = (),
    journal: Callable[[str], None] | None = None,
    estimation: Callable[[tuple[int, int]], int] | None = None,
    jours_minimum: int | None = None,
    journal_reprise: Path | None = None,
    lignes_par_tranche: Callable[[tuple[int, int]], int] | None = None,
    plan_complet: Sequence[tuple[int, int]] | None = None,
    identites_donnees_par_tranche: Mapping[tuple[int, int], str] | None = None,
    verifier_source: Callable[[], bool] | None = None,
    gouverneur: Callable[..., Mapping[str, Any]] = RAM.decision,
    respirer: Callable[[], Mapping[str, Any]] = RAM.attendre_que_ca_respire,
) -> dict[str, Any]:
    """Exécute un sous-ensemble, mais calcule toujours la preuve sur le plan intégral.

    Les rapports bruts sont validés puis liés aux bornes et à l'identité de données attendue
    avant agrégation ou écriture de journal. Une source qui change pendant la conduite invalide
    toute la passe courante; aucun résultat mélangé n'est rendu exploitable.
    """
    dire = journal or (lambda _m: None)
    a_traiter = tuple((int(a), int(b)) for a, b in tranches)
    plan = tuple((int(a), int(b)) for a, b in (plan_complet if plan_complet is not None else tranches))
    if len(set(a_traiter)) != len(a_traiter) or not set(a_traiter).issubset(set(plan)):
        raise ValueError("SOUS_ENSEMBLE_INCOMPATIBLE_AVEC_LE_PLAN")
    rapports: list[Mapping[str, Any]] = []
    incidents: list[dict[str, Any]] = []
    memoires: list[dict[str, Any]] = []
    corpus = digest_du_corpus(Path(workspace))
    empreinte_globale = empreinte_du_decoupage(list(plan), corpus=corpus)
    identites_donnees: dict[tuple[int, int], str] = {}
    identites: dict[tuple[int, int], str] = {}
    lignes_mesurees: dict[tuple[int, int], int] = {}
    for tranche in plan:
        lignes = (
            int(lignes_par_tranche(tranche))
            if lignes_par_tranche is not None else 0
        )
        lignes_mesurees[tranche] = lignes
        source_identity = (
            identites_donnees_par_tranche.get(tranche, "")
            if identites_donnees_par_tranche is not None
            else ""
        )
        identites_donnees[tranche] = source_identity
        identites[tranche] = source_identity
    reprise = (
        lire_le_journal(
            journal_reprise, identites, corpus_attendu=corpus,
            champs_mesures=tuple(dict.fromkeys(
                (*additifs, *(champ for ratio in ratios for champ in ratio))
            )),
        )
        if journal_reprise is not None
        else {
            "rapports": {}, "lignes_illisibles": 0, "autre_decoupage": 0,
            "recus_invalides": 0, "doublons": 0, "journal": False,
        }
    )
    if reprise["rapports"]:
        dire(f"  reprise : {len(reprise['rapports'])} tranche(s) déjà vérifiée(s) pour ce corpus")
    if reprise["autre_decoupage"]:
        dire(f"  {reprise['autre_decoupage']} ligne(s) périmée(s) : corpus ou identité différents")
    if reprise["recus_invalides"]:
        dire(f"  {reprise['recus_invalides']} reçu(s) invalide(s) ignoré(s)")
    if reprise["doublons"]:
        dire(f"  {reprise['doublons']} tranche(s) dupliquée(s) dans le journal; aucune reprise")
    if reprise["lignes_illisibles"]:
        dire(f"  {reprise['lignes_illisibles']} ligne(s) illisible(s) ignorée(s), jamais devinée(s)")

    reprises = 0
    source_invalide = False
    for index, tranche in enumerate(a_traiter, start=1):
        cle = tranche
        if verifier_source is not None and not verifier_source():
            incidents.append({
                "tranche": list(tranche), "index": index,
                "erreur": "SOURCE_MODIFIEE_PENDANT_CONDUITE",
                "message": "Le ruban ou le manifeste SAFE diffère de la génération mesurée.",
            })
            source_invalide = True
            rapports.clear()
            break
        if cle in reprise["rapports"]:
            rapports.append(reprise["rapports"][cle])
            reprises += 1
            dire(f"[{index}/{len(a_traiter)}] déjà fait — reçu et identité revérifiés")
            continue
        dire(f"[{index}/{len(a_traiter)}] {_jour(tranche[0])} → {_jour(tranche[1])}")
        if not identites_donnees.get(cle):
            incidents.append({
                "tranche": list(tranche), "index": index,
                "erreur": "IDENTITE_DONNEES_ABSENTE",
                "message": "Manifeste SAFE ou empreinte exacte de la tranche indisponible.",
            })
            continue
        besoin = int(estimation(tranche)) if estimation is not None else None
        avis = gouverneur(besoin_octets=besoin)
        if avis.get("action") == RAM.PAUSER:
            dire(f"      RAM critique — pause avant lancement : {avis.get('raison')}")
            souffle = respirer()
            avis = gouverneur(besoin_octets=besoin)
            if avis.get("action") == RAM.PAUSER:
                incidents.append({
                    "tranche": list(tranche), "index": index,
                    "erreur": "MEMOIRE_INSUFFISANTE",
                    "message": str(avis.get("raison"))[:300],
                    "apres_attente_s": round(float(souffle.get("attendu_s", 0.0)), 1)
                    if isinstance(souffle, Mapping) else None,
                })
                dire("      NON ÉVALUÉE : mémoire toujours critique (jamais un zéro)")
                continue
        rss_avant = _rss()
        depart = time.time()
        try:
            rapport_brut = lancer(workspace, tranche)
        except Exception as exc:  # noqa: BLE001 — consigné, jamais avalé
            incidents.append({
                "tranche": list(tranche), "index": index,
                "erreur": type(exc).__name__, "message": str(exc)[:300],
            })
            dire(f"      ÉCHEC {type(exc).__name__} — aucun reçu pour cette tranche")
            continue
        consomme = _rss() - rss_avant
        memoires.append({
            "tranche": list(tranche), "index": index,
            "octets_consommes": consomme,
            "besoin_estime_octets": besoin,
            "niveau_avant": avis.get("niveau"),
        })
        if verifier_source is not None and not verifier_source():
            incidents.append({
                "tranche": list(tranche), "index": index,
                "erreur": "SOURCE_MODIFIEE_PENDANT_CONDUITE",
                "message": "La génération a changé pendant le calcul; tous les reçus de la passe sont invalidés.",
            })
            source_invalide = True
            rapports.clear()
            break
        if not isinstance(rapport_brut, Mapping):
            incidents.append({
                "tranche": list(tranche), "index": index,
                "erreur": "RAPPORT_NON_LISIBLE", "message": type(rapport_brut).__name__,
            })
            continue
        rapport, erreur_recu = AG.preparer_rapport(
            rapport_brut, tranche,
            tranche_data_identity=identites_donnees[cle],
            champs_mesures=tuple(dict.fromkeys(
                (*additifs, *(champ for ratio in ratios for champ in ratio))
            )),
        )
        if erreur_recu is not None or rapport is None:
            incidents.append({
                "tranche": list(tranche), "index": index,
                "erreur": "RAPPORT_NON_CONFORME",
                "message": erreur_recu or "RAPPORT_INVALIDE",
            })
            dire(f"      RAPPORT REFUSÉ : {erreur_recu or 'RAPPORT_INVALIDE'}")
            continue
        rapports.append(rapport)
        if journal_reprise is not None:
            try:
                _noter_au_journal(
                    journal_reprise, identites[cle], tranche, rapport, corpus=corpus
                )
            except OSError as exc:
                incidents.append({
                    "tranche": list(tranche), "index": index,
                    "erreur": "JOURNAL_NON_ECRIT", "message": str(exc)[:200],
                })
                dire("      (reçu non persisté; cette tranche sera recalculée)")
        dire(f"      {rapport.get('status', '?')} en {time.time() - depart:.0f} s"
             + (f" · {consomme / 1e9:+.2f} Go" if consomme else ""))

    if source_invalide:
        rapports.clear()
    elif verifier_source is not None and not verifier_source():
        incidents.append({
            "tranche": [], "index": len(a_traiter) + 1,
            "erreur": "SOURCE_MODIFIEE_AVANT_AGREGATION",
            "message": "La source ne correspond plus à la génération mesurée.",
        })
        rapports.clear()
    agregat = AG.combiner(
        rapports, tranches=plan, additifs=additifs, ratios=ratios,
        jours_minimum=jours_minimum, identites_tranches=identites_donnees,
    )
    return {
        "schema": SCHEMA,
        "tranches": [list(t) for t in plan],
        "tranches_tentees": [list(t) for t in a_traiter],
        "incidents": incidents,
        "memoire_par_tranche": memoires,
        "tranches_reprises": reprises,
        "empreinte_du_decoupage": empreinte_globale,
        "identites_par_tranche": len(identites),
        "lignes_par_tranche": {
            f"{bornes[0]}:{bornes[1]}": lignes for bornes, lignes in lignes_mesurees.items()
        },
        "digest_du_corpus": corpus,
        "agregat": agregat,
        "rapports": rapports,
        "paper_read_only": True,
        "real_execution": False,
    }


#: Millisecondes par journee UTC. L'unite que le labo compte pour former son split.
JOUR_MS = 86_400_000


def journees_utc(densite: Mapping[int, int], *, pas_ms: int) -> list[str]:
    """Compte les jours depuis les seaux seulement si ceux-ci ne traversent pas minuit."""
    if type(pas_ms) is not int or pas_ms <= 0:
        raise ValueError("PAS_MS_DOIT_ETRE_POSITIF")
    if pas_ms > JOUR_MS:
        raise ValueError(
            f"PAS_PLUS_LARGE_QU_UNE_JOURNEE: {pas_ms} ms ne peut pas résoudre les jours UTC"
        )
    if JOUR_MS % pas_ms:
        raise ValueError(
            f"PAS_TRAVERSE_MINUIT: {pas_ms} ms ne permet pas de déduire les jours depuis les seaux"
        )
    jours: set[str] = set()
    for seau, lignes in densite.items():
        if type(seau) is not int or type(lignes) is not int or lignes < 0:
            raise ValueError("DENSITE_INVALIDE")
        if lignes <= 0:
            continue
        try:
            jours.add(datetime.fromtimestamp(seau / 1000, UTC).date().isoformat())
        except (OverflowError, OSError, ValueError) as exc:
            raise ValueError("SEAU_HORS_CALENDRIER_UTC") from exc
    return sorted(jours)


def etendue_lisible(etendue_ms: int, *, pas_ms: int) -> str:
    """L etendue des TRANCHES, en disant a quelle resolution elle a ete mesuree.

    MESURE DU 22/11/2026. Une tranche issue d un seau de 384 h fait 384 h PAR
    CONSTRUCTION, meme si les fills qu elle contient n en couvrent que 216. La ligne
    `couverture : etendue=384,0 h` m a donc fait croire a un corpus de 16 jours alors qu il
    en fait 9 -- et j ai dimensionne une passe sur ce chiffre avant de toucher le mur
    memoire. Un seau ne peut pas resoudre plus fin que lui-meme ; le dire evite de prendre
    une borne nominale pour une mesure.
    """
    heures = etendue_ms / 3_600_000
    if int(pas_ms) > JOUR_MS:
        return (
            f"{heures:.1f} h NOMINALES (bornes des tranches, pas de "
            f"{pas_ms / 3_600_000:.0f} h : la vraie etendue des donnees ne peut pas "
            "etre resolue plus fin)"
        )
    return f"{heures:.1f} h"


def journees_du_corpus(ruban: Path, densite: Mapping[int, int], *, pas_ms: int) -> list[str]:
    """Retourne les dates réellement présentes; rescane pour les pas grossiers ou non divisibles."""
    if pas_ms > JOUR_MS or JOUR_MS % pas_ms:
        mesure = mesurer_ruban(ruban, pas_ms=pas_ms)
        if not mesure["stable"]:
            raise ValueError(mesure["raison"] or "RUBAN_MODIFIE_PENDANT_MESURE")
        if mesure["timestamps_utc_illisibles"]:
            raise ValueError("TIMESTAMP_HORS_CALENDRIER_UTC")
        return list(mesure["jours_utc"])
    return journees_utc(densite, pas_ms=pas_ms)


def _lanceur_reel(max_trials: int, campaign_root: Path | None, repository_root: Path,
                  jours_du_corpus: int | None = None):
    """Le vrai appel au labo, isolé ici pour que `conduire` reste testable sans lui.

    CHAQUE TRANCHE A SA PROPRE RACINE DE CAMPAGNE. Une racine commune ferait partager
    `TRIALS.jsonl` et `CHECKPOINT.json` : la tranche 2 sauterait les paramètres essayés sur la
    tranche 1, sur des données différentes. Le labo applique la même règle quand on ne lui passe
    rien (`_nom_de_campagne`) ; ici on garde la racine demandée mais on y ajoute la tranche.
    """
    from hl_observer.backtesting.copy_vault_local_lab import run_local_campaign

    def lancer(workspace: Path, tranche: tuple[int, int]) -> Mapping[str, Any]:
        propre = (
            campaign_root / f"t{int(tranche[0])}-{int(tranche[1])}"
            if campaign_root is not None else None
        )
        return run_local_campaign(
            workspace, tranche=tranche, max_trials=max_trials,
            campaign_root=propre, repository_root=repository_root,
            jours_du_corpus=jours_du_corpus,
        )

    return lancer


def borne_demandee(depuis_ms: int | None, motif: str, jour_utc: str) -> tuple[int | None, str]:
    """La fenetre du labo, RESSERREE a partir d'un jour UTC demande (AAAA-MM-JJ) -- jamais elargie.

    Sert au corpus de REPLICATION (1/12/2026) : une hypothese nee sur les jours du 13 au 18/11 se rejoue sur des
    jours qu'elle n'a jamais vus. La demande est inscrite dans le motif du plan, pour que le plan dise lui-meme
    quelle fenetre il decoupe. Une date anterieure au premier jour liable est ignoree ; une date illisible est
    refusee, jamais devinee.
    """
    try:
        demande = int(datetime.strptime(jour_utc, "%Y-%m-%d").replace(tzinfo=UTC).timestamp() * 1000)
    except ValueError as exc:
        raise ValueError(f"DATE_ILLISIBLE:{jour_utc} (attendu AAAA-MM-JJ)") from exc
    if depuis_ms is not None and demande <= depuis_ms:
        return depuis_ms, motif
    return demande, f"{motif};A_PARTIR_DU_{jour_utc}_DEMANDE"


def _sha256_fichier(chemin: Path) -> str:
    digest = hashlib.sha256()
    with chemin.open("rb") as flux:
        for bloc in iter(lambda: flux.read(1024 * 1024), b""):
            digest.update(bloc)
    return digest.hexdigest()


def verifier_plan_coffre(plan: dict[str, Any], workspace: Path) -> str | None:
    coffre = workspace / "runtime/coffre_certifie"
    for cle, nom in (("local_index_sha256", "LOCAL_INDEX.json"), ("catalogue_coffre_sha256", "COFFRE_INDEX.json")):
        try:
            if plan.get(cle) != _sha256_fichier(coffre / nom):
                return f"PLAN_PERIME_OU_NON_LIE:{nom}"
        except OSError:
            return f"PLAN_SOURCE_ILLISIBLE:{nom}"
    return None


def _ecrire_plan_atomique(destination: Path, plan: dict[str, Any]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporaire: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=destination.parent,
            prefix=destination.name + ".", suffix=".tmp", delete=False,
        ) as flux:
            temporaire = Path(flux.name)
            json.dump(plan, flux, ensure_ascii=False, indent=2, default=str)
        temporaire.replace(destination)
    finally:
        if temporaire is not None:
            temporaire.unlink(missing_ok=True)


def _plan_depuis_le_coffre(args: Any, pas: int) -> int:
    """Le plan annonce par le CERTIFICATEUR : ce que le prochain rejeu du labo decoupera.

    Borne a la fenetre du labo (`choisir_la_fenetre`), parce que le coffre porte tout l'historique
    et que le labo ne lit que depuis le premier jour liable. Sans cette borne, on annoncerait
    soixante-trois tranches la ou il en fera dix-neuf.
    """
    index = RACINE / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
    try:
        from hl_observer.backtesting.copy_vault_fenetre_locale import choisir_la_fenetre

        fenetre = choisir_la_fenetre(RACINE)
        depuis = int(fenetre.get("depuis_ms") or 0) or None
        motif = str(fenetre.get("motif") or "")
    except Exception as exc:                  # noqa: BLE001 - on le DIT au lieu de deviner
        depuis, motif = None, f"FENETRE_INDISPONIBLE:{type(exc).__name__}"
    if getattr(args, "depuis_utc", ""):
        try:
            depuis, motif = borne_demandee(depuis, motif, args.depuis_utc)
        except ValueError as exc:
            print(f"  PLAN INDISPONIBLE : {exc}")
            return 2
    destination = Path(args.sortie) if args.sortie else None
    # 12/12/2026 : l'empreinte du catalogue est notee PARTOUT ou un plan est ecrit, pas seulement dans
    # runtime/reports. Le labo ecrit le sien dans son propre dossier ; avec une empreinte None, la phase 1
    # (verification durcie le 9/12) refusait chaque corpus : "PLAN_PERIME_OU_NON_LIE:COFFRE_INDEX.json".
    catalogue = index.with_name("COFFRE_INDEX.json")
    try:
        catalogue_sha256 = _sha256_fichier(catalogue) if destination is not None else None
    except OSError as exc:
        print(f"  PLAN INDISPONIBLE : CATALOGUE_ILLISIBLE:{type(exc).__name__}")
        return 2
    mesure = densite_depuis_le_coffre(index, pas_ms=pas, depuis_ms=depuis)
    if mesure["raison"] is not None:
        print(f"  PLAN INDISPONIBLE : {mesure['raison']} ({index})")
        return 2
    if not mesure["densite"]:
        print("  AUCUN FILL dans la fenetre du labo — rien a decouper, et ce n'est pas un zero.")
        print(f"     fenetre : depuis {depuis} ({motif})"
              f" · {mesure['shards_hors_fenetre']:,} shard(s) hors fenetre")
        return 2
    tranches = decouper(mesure["densite"], budget=args.budget, pas_ms=pas)
    couv = AG.couverture(tranches)
    print(f"  PLAN DE TRANCHES DU PROCHAIN REJEU (lu dans l'index du coffre, {index.name})")
    print(f"     fenetre du labo     : depuis {_jour(depuis) if depuis else 'origine'} ({motif})")
    print(f"     fills concernes     : {mesure['lignes']:,} sur {mesure['shards_lus']:,} shard(s)"
          f" · {mesure['shards_hors_fenetre']:,} shard(s) et"
          f" {mesure['lignes_hors_fenetre']:,} ligne(s) hors fenetre")
    print(f"     tranches a prevoir  : {len(tranches)} AU PLUS (budget {args.budget:,} fills)")
    print("     note                : BORNE HAUTE. Le coffre porte les fills BRUTS ; le labo"
          " ecarte les doublons")
    print("                           (3 543 350 au dernier rejeu) et les non-causaux. Mesure du"
          " 18/11 : 32 annoncees, 19 faites.")
    print(f"     couverture          : continue={couv['continue']}"
          f" · {couv['etendue_ms'] / 3_600_000:.0f} h")
    if mesure["part_repartie"]:
        print(f"     part APPROXIMEE     : {mesure['part_repartie'] * 100:.0f} % des shards"
              " chevauchent plusieurs pas, leurs lignes sont reparties au prorata")
    if destination is not None:
        plan = {
                "schema": "hypersmart.plan_tranches_coffre.v1",
                "local_index_sha256": mesure.get("index_sha256"),
                "catalogue_coffre_sha256": catalogue_sha256,
                "source": "LOCAL_INDEX", "fenetre_depuis_ms": depuis, "motif_fenetre": motif,
                "pas_ms": pas, "budget_lignes": args.budget,
                # Le plan decrit le travail MAXIMAL : les fills bruts du coffre incluent les
                # doublons et les non-causaux que le labo ecartera. Mesure du 18/11/2026 :
                # 13 503 314 bruts -> 8 464 251 retenus, soit 32 tranches annoncees pour 19 faites.
                "borne": "HAUTE",
                "pourquoi_borne_haute": (
                    "fills bruts du coffre : doublons inter-sources et fills non causaux"
                    " seront ecartes par le labo"
                ),
                "tranches": [list(t) for t in tranches], "couverture": couv,
                "mesure": {k: v for k, v in mesure.items() if k != "densite"},
                "paper_read_only": True, "real_execution": False,
        }
        if refus := verifier_plan_coffre(plan, RACINE):
            print(f"  PLAN INDISPONIBLE : {refus}")
            return 2
        _ecrire_plan_atomique(destination, plan)
        print(f"     plan ecrit          : {destination}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    # MESURE DU 21/11/2026 : cet outil MOURAIT des que sa sortie etait redirigee vers un
    # fichier. Il avait lu le ruban sans peine (10 631 645 fills sur 168 pas d'une heure,
    # en 12 s) puis leve UnicodeEncodeError sur la fleche de la ligne « -> N tranches » :
    # hors console, Windows encode la sortie en cp1252, qui ne porte pas ce caractere. Un
    # outil qu'on ne peut pas journaliser ne peut pas etre conduit en automatique -- d'ou
    # le fait que seule une passe interactive ait jamais abouti. Idiome deja utilise par
    # 8 outils du depot (`tools/auditer_donnees_collectees.py` entre autres).
    for flux in (sys.stdout, sys.stderr):
        try:  # noqa: SIM105 -- idiome du depot ; contextlib ici couterait un import par outil
            flux.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("workspace", help="le workspace matérialisé par le labo")
    p.add_argument("--budget", type=int, default=BUDGET_LIGNES,
                   help=f"lignes de fills par tranche (défaut {BUDGET_LIGNES:,})")
    p.add_argument("--pas-heures", type=int, default=1, help="granularité du découpage")
    p.add_argument("--max-trials", type=int, default=1)
    p.add_argument("--max-tranches", type=int, default=0,
                   help="ne conduire que les N premieres tranches (0 = toutes) : un essai en petit "
                        "avant une conduite de plusieurs heures. L'agregat reste NON exploitable, "
                        "puisqu'il manque des tranches.")
    p.add_argument("--plan-seulement", action="store_true",
                   help="mesurer et afficher le découpage, sans lancer le labo")
    p.add_argument("--depuis-le-coffre", action="store_true",
                   help="calcule le plan depuis l'INDEX du coffre (0,4 s, sans ouvrir un shard) "
                        "au lieu du ruban du workspace, et s'arrete")
    p.add_argument("--depuis-utc", default="",
                   help="avec --depuis-le-coffre : ne planifier qu'a partir de ce jour UTC (AAAA-MM-JJ), "
                        "jamais avant le premier jour liable")
    p.add_argument("--journal", default="",
                   help="journal de reprise (JSONL) : les tranches deja faites sont reprises")
    p.add_argument("--sortie", default="")
    args = p.parse_args(argv)

    workspace = Path(args.workspace).resolve()
    pas = max(1, args.pas_heures) * 3_600_000

    if args.depuis_le_coffre:
        return _plan_depuis_le_coffre(args, pas)
    ruban = workspace / RUBAN_FILLS
    print(f"  mesure de la densité de {ruban.name}…", flush=True)
    depart = time.time()
    mesure = mesurer_ruban(ruban, pas_ms=pas)
    densite = mesure["densite"]
    total = sum(densite.values())
    if not mesure["stable"]:
        print(f"  MESURE REFUSÉE : {mesure['raison']}")
        return 2
    if mesure["timestamps_utc_illisibles"]:
        print(f"  MESURE REFUSÉE : {mesure['timestamps_utc_illisibles']} timestamp(s) hors calendrier UTC")
        return 2
    if not densite:
        print(f"  AUCUN FILL LISIBLE dans {ruban} — rien à conduire, et ce n'est pas un zéro.")
        return 2
    tranches = decouper(densite, budget=args.budget, pas_ms=pas)
    print(f"  {total:,} fills sur {len(densite)} pas de {args.pas_heures} h, "
          f"lus en {time.time() - depart:.0f} s")
    print(f"  → {len(tranches)} tranches (budget {args.budget:,} lignes) :")
    for index, (debut, fin) in enumerate(tranches, start=1):
        lignes = sum(n for seau, n in densite.items() if debut <= seau <= fin)
        marque = "  ⚠ au-dessus du budget" if lignes > args.budget else ""
        print(f"     {index:>2}. {_jour(debut)} → {_jour(fin)}  {lignes:>9,} fills{marque}")
    couverture = AG.couverture(tranches)
    print(f"  couverture : continue={couverture['continue']} "
          f"étendue={etendue_lisible(couverture['etendue_ms'], pas_ms=pas)}")
    if args.plan_seulement:
        return 0

    def estimer(tranche: tuple[int, int]) -> int:
        lignes = sum(n for seau, n in densite.items() if tranche[0] <= seau <= tranche[1])
        return int(lignes * OCTETS_PAR_FILL * FACTEUR_CARNETS)

    jours = list(mesure["jours_utc"])
    if not jours:
        print("  MESURE REFUSÉE : aucune journée UTC valide dans le ruban.")
        return 2
    print(f"  journées UTC réellement observées : {len(jours)} ({jours[0]} -> {jours[-1]})")
    toutes = list(tranches)
    tranches_executees = (
        toutes[: args.max_tranches]
        if args.max_tranches and args.max_tranches < len(toutes)
        else toutes
    )
    conduite_partielle = len(tranches_executees) < len(toutes)
    corpus = digest_du_corpus(workspace)
    if corpus == CORPUS_INCONNU:
        print("  PREUVE REFUSÉE : manifeste SAFE absent ou illisible; source non liée.")
        return 2
    identites_donnees = identites_exactes_par_tranche(
        toutes, densite=densite,
        empreintes_par_seau=mesure["empreintes_par_seau"], corpus=corpus,
    )
    if any(not identites_donnees.get(tranche) for tranche in toutes):
        print("  PREUVE REFUSÉE : empreinte de contenu manquante pour au moins une tranche.")
        return 2
    if conduite_partielle:
        print(f"  DIAGNOSTIC PARTIEL : {len(tranches_executees)} tranche(s) sur {len(toutes)}; "
              "cela ne peut pas produire un succès global.")
    signature_source = mesure["signature_fichier"]
    def verifier_source() -> bool:
        return (
            _signature_fichier(ruban) == signature_source
            and digest_du_corpus(workspace) == corpus
        )
    def lignes_de(tranche: tuple[int, int]) -> int:
        return sum(n for seau, n in densite.items() if tranche[0] <= seau <= tranche[1])

    resultat = conduire(
        workspace, tranches_executees, plan_complet=toutes,
        identites_donnees_par_tranche=identites_donnees,
        verifier_source=verifier_source,
        estimation=estimer, jours_minimum=JOURS_MINIMUM,
        lignes_par_tranche=lignes_de,
        journal_reprise=Path(args.journal) if args.journal else None,
        lancer=_lanceur_reel(args.max_trials, workspace.parent / "campagne-tranches", RACINE,
                             jours_du_corpus=len(jours)),
        additifs=("net_pnl_usd", "entries", "metaorders", "candidates_tested"),
        ratios=(("temporally_aligned_add_signals", "entries"),),
        journal=lambda message: print(message, flush=True),
    )
    resultat["conduite_partielle"] = conduite_partielle
    resultat["tranches_du_decoupage_complet"] = len(toutes)
    agregat = resultat["agregat"]
    print(f"\n  VERDICT GLOBAL : {agregat['verdict']['status']} "
          f"(exploitable={agregat['exploitable']})")
    if resultat["conduite_partielle"]:
        print(f"  conduite PARTIELLE : {len(tranches_executees)} sur {len(toutes)} tranches —"
              " résultat diagnostique, jamais une preuve globale")
    if not agregat["exploitable"]:
        print(f"  non exploitable : {agregat.get('raison_non_exploitable')}")
    print(f"  jours UTC distincts (union) : {agregat['jours']['distincts']}"
          f" / {agregat.get('jours_minimum') or '-'} requis")
    # Une donnée publiée mais jamais affichée est une donnée invisible : ces trois lignes
    # empêchent de lire un verdict d'ensemble comme une preuve.
    if agregat.get("preuve_possible") is False:
        print(f"  PREUVE IMPOSSIBLE : {agregat.get('raison_preuve_impossible')}"
              f" ({agregat.get('rapports_partiels')} rapport(s) partiel(s) sur"
              f" {agregat.get('rapports_recus')})")
    print(f"  candidats essayés, toutes tranches : {agregat.get('essais_totaux')}")
    if resultat["incidents"]:
        print(f"  {len(resultat['incidents'])} tranche(s) sans rapport :")
        for incident in resultat["incidents"]:
            print(f"     {_jour(incident['tranche'][0])} — {incident['erreur']}")
    if args.sortie:
        destination = Path(args.sortie)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with open(destination, "w", encoding="utf-8", newline="") as flux:
            json.dump(resultat, flux, ensure_ascii=False, indent=2, default=str)
        print(f"\n  rapport : {destination}")
    if resultat["conduite_partielle"]:
        return 3
    return 0 if agregat["exploitable"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
