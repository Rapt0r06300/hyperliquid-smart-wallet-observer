"""Scellement sur plusieurs cœurs, au même résultat à l'octet près (5/12/2026).

DEMANDE DE FLORENT, le 5/12/2026 : « Il faut que le certificateur soit beaucoup plus rapide », « Ne baisse jamais la
qualité des données », « Je veux juste que tu améliores ton code pour une certification plus rapide sans rien casser
ni dégrader ».

MESURÉ : 23,4 µs par ligne sur UN seul cœur (fichier réel de 349 011 lignes) ; la nuit du 4 au 5/12, 47,1 millions de
lignes. La machine a 16 cœurs.

LE PARTAGE. Ce qui ne dépend que de la ligne elle-même part dans des processus de travail : analyse JSON, contrôle et
normalisation (``certifier_record``), filtre du rattrapage, identité et ses empreintes, sérialisation du texte scellé,
empreinte du contenu, coin, horodatage, jour. Ce qui dépend des AUTRES lignes reste dans le processus principal, DANS
L'ORDRE du fichier : les décisions de doublon (identités du passage, contenus déjà au coffre), l'écriture du fragment,
la quarantaine, les comptes. Ce sont les MÊMES fonctions, sur les MÊMES entrées, dans le MÊME ordre : mêmes lignes
gardées, mêmes doublons, même quarantaine, mêmes octets. Aucun contrôle n'est retiré ni allégé.

Une panne d'un processus de travail arrête le fichier comme une panne ordinaire (le fragment partiel est retiré, le
passage s'arrête et reprend au suivant) : jamais un fichier à moitié contrôlé.
"""
from __future__ import annotations

import multiprocessing
import os
from collections import deque
from collections.abc import Iterable, Iterator
from concurrent.futures import Executor, ProcessPoolExecutor
from typing import Any

#: un lot part à 20 000 lignes OU 8 Mo de texte (une ligne de carnet L2 pèse des Ko) ; 2 lots en vol par processus :
#: la mémoire en transit reste bornée (~ 4 × 2 × 8 Mo à l'aller, autant au retour), quelle que soit la famille
LOT = 20_000
LOT_OCTETS = 8 * 1024 * 1024
EN_VOL_PAR_TRAVAILLEUR = 2
#: chaque processus de travail pèse environ 200 Mo ; on laisse toujours libre la MÊME marge que le reste du
#: Certificateur (``sceller_coffre_local.MEMOIRE_A_LAISSER_LIBRE`` : 6 Go aux collecteurs et au labo)
MEMOIRE_PAR_TRAVAILLEUR = 200 * 1024 * 1024
MEMOIRE_GARDEE_POUR_LA_COLLECTE = 6 * 1024 * 1024 * 1024
#: Florent, 5/12/2026 : « 6/8 cœur autorisé à hauteur de 60% de leur puissance » — un processus de travail par cœur
#: autorisé ; Windows borne l'ensemble (affinité 6 cœurs, plafond dur 60 %) : `budget_cpu_certificateur`
TRAVAILLEURS_MAX = 6
#: ``COFFRE_SANS_PARALLELE=1`` : le scellement d'avant, sur un seul cœur (résultat identique, plus lent) ; posé pour
#: tous les tests par ``tests/conftest.py`` (un test ne change pas de verdict selon la machine)
SANS_PARALLELE = "COFFRE_SANS_PARALLELE"
#: ``COFFRE_TRAVAILLEURS=N`` : nombre de processus imposé (essais d'équivalence, ou choix de Florent)
TRAVAILLEURS_IMPOSES = "COFFRE_TRAVAILLEURS"


#: lots qu'un processus de travail n'a pas rendus et que le processus principal a refaits lui-même (même résultat,
#: plus lent) : comptés ici ET dans `echec_silencieux`, et annoncés en fin de scellement — jamais en silence
_lots_refaits_ici = 0


def lots_refaits_ici() -> int:
    return _lots_refaits_ici


def _noter_lot_refait(exc: BaseException) -> None:
    global _lots_refaits_ici
    _lots_refaits_ici += 1
    try:
        from hl_observer.ops.echec_silencieux import noter

        noter("tools/scellement_parallele.py:lot_refait_par_le_processus_principal", exc)
    except Exception:  # noqa: BLE001 — compter un incident ne doit jamais casser le scellement
        pass


def travailleurs_conseilles(memoire_disponible_octets: int | None = None, *, coeurs: int | None = None) -> int:
    """Combien de processus de travail : 6 sur une machine de 16 processeurs logiques (6 cœurs sur 8 autorisés par
    Florent), proportionnellement moins ailleurs, et seulement ce que la mémoire permet en laissant 6 Go libres aux
    collecteurs et au labo. 0 = pas de parallèle (le scellement d'avant). La mémoire est lue ici
    si elle n'est pas donnée (jamais avant d'avoir regardé si le parallèle est coupé)."""
    if os.environ.get(SANS_PARALLELE, "").strip() in {"1", "true", "oui", "on"}:
        return 0
    impose = os.environ.get(TRAVAILLEURS_IMPOSES, "").strip()
    if impose.isdigit():
        return int(impose) if int(impose) >= 2 else 0
    if memoire_disponible_octets is None:
        from hl_observer.ops.budget_ram import memoire_disponible_octets as lire

        memoire_disponible_octets = lire()
    n = min(TRAVAILLEURS_MAX, max(1, (coeurs or os.cpu_count() or 1) * 3 // 8))
    if memoire_disponible_octets is not None:
        n = min(n, max(0, int(memoire_disponible_octets - MEMOIRE_GARDEE_POUR_LA_COLLECTE) // MEMOIRE_PAR_TRAVAILLEUR))
    return n if n >= 2 else 0


def ouvrir(travailleurs: int) -> ProcessPoolExecutor:
    """Les processus de travail (démarrage « spawn », celui de Windows, explicite partout), TOUJOURS sous le budget CPU
    du Certificateur posé d'abord sur ce processus (ils en héritent). Budget refusé : OSError, et l'appelant reste sur
    un seul cœur — jamais au-dessus de la limite de Florent."""
    from hl_observer.ops.budget_cpu_certificateur import borner_ce_processus

    borner_ce_processus()
    return ProcessPoolExecutor(max_workers=int(travailleurs), mp_context=multiprocessing.get_context("spawn"))


def preparer(argument: tuple[str, str, int, bool, str, list[str]]) -> list[tuple | None]:
    """Dans un processus de travail : le travail propre à chaque ligne, avec les fonctions du scellement d'origine.

    Rend, pour chaque ligne et dans l'ordre : ``None`` (ligne vide), ``("J", extrait)`` (JSON invalide),
    ``("Q", raison, enregistrement)`` (quarantaine), ``("R",)`` (déjà couverte par la règle précédente, rattrapage) ou
    ``("K", tranche, empreinte_identite, texte_scelle, empreinte_contenu, repare, coin, horodatage, jour)``."""
    famille, source_tag, now_ms, rattrapage, nom_source, lignes = argument
    import sceller_coffre_local as S

    from hl_observer.datasets.empreintes_compactes import empreinte
    from hl_observer.datasets.identites_bornees import tranche_d_une_identite

    sortie: list[tuple | None] = []
    for brut in lignes:
        brut = brut.strip()
        if not brut:
            sortie.append(None)
            continue
        try:
            record = S._charger_json(brut)
        except (ValueError, UnicodeError):
            sortie.append(("J", brut[:2000]))
            continue
        norm, decision, raison = S.certifier_record(record, famille=famille, source=source_tag, now_ms=now_ms)
        if decision == S.QUARANTAINE:
            sortie.append(("Q", raison, record))
            continue
        if rattrapage and not S.nouvellement_accepte(nom_source, norm):
            sortie.append(("R",))
            continue
        cle = S.identite(norm, famille)
        texte = S._ecrire_json({**norm, "tier": "LOCAL", "reconciliation_status": "LOCAL_UNRECONCILED"})
        tsp = S._ts_primaire(norm, famille)
        sortie.append(("K", tranche_d_une_identite(cle), empreinte(cle), texte, S.empreinte_contenu(texte.encode("utf-8")),
                       decision == S.REPARE, str(norm.get("coin") or "?"), tsp, S._jour_utc(tsp)))
    return sortie


def evenements(pool: Executor, lignes: Iterable[str], *, famille: str, source_tag: str, now_ms: int, rattrapage: bool,
               nom_source: str, lot: int | None = None, lot_octets: int | None = None,
               en_vol: int | None = None) -> Iterator[tuple | None]:
    """Les résultats de ``preparer``, ligne par ligne, DANS L'ORDRE du fichier ; au plus ``en_vol`` lots en mémoire."""
    travailleurs = int(getattr(pool, "_max_workers", 2) or 2)
    en_vol = max(1, int(en_vol or EN_VOL_PAR_TRAVAILLEUR * travailleurs))
    lot = max(1, int(lot or LOT))                 # lus à l'appel : un réglage changé (essais) est bien pris
    lot_octets = max(1, int(lot_octets or LOT_OCTETS))
    attente: deque = deque()
    courant: list[str] = []
    taille = 0

    def envoyer(paquet: list[str]) -> None:
        argument = (famille, source_tag, int(now_ms), bool(rattrapage), nom_source, paquet)
        try:
            attente.append((argument, pool.submit(preparer, argument)))
        except Exception as exc:  # noqa: BLE001 — processus de travail indisponibles : le lot sera préparé ici, à l'identique
            _noter_lot_refait(exc)
            attente.append((argument, None))

    def resultat(argument: tuple, futur: Any) -> list[tuple | None]:
        if futur is not None:
            try:
                return futur.result()
            except Exception as exc:  # noqa: BLE001 — processus tombé : le MÊME calcul refait ici (une vraie erreur
                _noter_lot_refait(exc)  # de donnée se reproduit alors à l'identique et remonte comme à l'origine)
        return preparer(argument)

    for ligne in lignes:
        octets_ligne = len(ligne.encode("utf-8"))
        if octets_ligne > lot_octets:
            # Ne jamais envoyer une seule ligne au pool si elle dépasse déjà le budget.
            # On vide d'abord les lots antérieurs pour conserver l'ordre du fichier, puis on
            # traite cette ligne seule dans le processus principal.
            if courant:
                envoyer(courant)
                courant, taille = [], 0
            while attente:
                yield from resultat(*attente.popleft())
            argument = (famille, source_tag, int(now_ms), bool(rattrapage), nom_source, [ligne])
            yield from preparer(argument)
            continue
        if courant and (len(courant) >= lot or taille + octets_ligne > lot_octets):
            envoyer(courant)
            courant, taille = [], 0
            while len(attente) >= en_vol:
                yield from resultat(*attente.popleft())
        courant.append(ligne)
        taille += octets_ligne
        if len(courant) >= lot or taille >= lot_octets:
            envoyer(courant)
            courant, taille = [], 0
            while len(attente) >= en_vol:
                yield from resultat(*attente.popleft())
    if courant:
        envoyer(courant)
    while attente:
        yield from resultat(*attente.popleft())


def utilisable(deja_vus: Any) -> bool:
    """Le parallèle n'est pris que si l'ensemble des identités sait vérifier une empreinte déjà calculée avec la MÊME
    fonction de tranche que celle des processus de travail ; sinon, le scellement d'avant (même résultat)."""
    from hl_observer.datasets.identites_bornees import tranche_d_une_identite

    return (hasattr(deja_vus, "contient_precalcule") and hasattr(deja_vus, "ajouter_precalcule")
            and getattr(deja_vus, "_tranche", None) is tranche_d_une_identite)


__all__ = ["LOT", "LOT_OCTETS", "SANS_PARALLELE", "TRAVAILLEURS_IMPOSES", "evenements", "lots_refaits_ici", "ouvrir",
           "preparer", "travailleurs_conseilles", "utilisable"]
