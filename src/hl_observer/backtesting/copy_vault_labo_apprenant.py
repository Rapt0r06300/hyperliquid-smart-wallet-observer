"""L'apprenant du labo : choisir les essais du lot suivant d'apres ce que les lots precedents ont mesure (2/12/2026).

POURQUOI. Demande de Florent : « il faut que les backtests & replays s'ameliorent a chaque passage », « en apprenant
des essais passes, ce qui fonctionne et ce qui ne fonctionne pas ». Le moteur tire ses vingt reglages par une suite de
Halton : c'est une bonne facon de COUVRIR un espace, pas d'y apprendre. Le lot n° 3 ignorait tout des deux premiers.

CE QUE FAIT CE MODULE, ET CE QU'IL NE TOUCHE PAS.
  * Un essai reste le point n° i de la suite du moteur : son identite, ses recus et sa reproductibilite ne changent
    pas. L'apprenant choisit seulement QUELS points essayer parmi les points a venir.
  * ``profil_des_reglages`` : pour chaque valeur de chaque reglage, est-elle plus frequente chez les bons essais (le
    meilleur quart de CHAQUE campagne, pour que des corpus d'echelles differentes se comparent) que chez les autres ?
    Les valeurs voisines d'un domaine ordonne s'eclairent (une duree jamais essayee herite de ses voisines).
  * ``choisir_les_indices`` : les points les mieux notes, plus une part tiree au hasard -- sans elle l'apprenant ne
    decouvrirait jamais qu'il se trompe.
  * ``ce_qui_marche`` : la meme chose en clair, par GROUPES de valeurs voisines, et seulement ce qui depasse le bruit
    (un ecart plus grand que tout ce que 200 melanges au hasard des memes notes produisent), pour le carnet du labo
    et pour l'IA locale.
  * ``indice_le_plus_proche`` : une proposition venue d'ailleurs (l'IA locale) est ramenee au point de la suite le
    plus voisin ; hors du domaine ou incomplete, elle est refusee, jamais arrondie.
  * ``bilan_des_sources`` et ``repartir`` : chaque source de propositions (statistique, IA, hasard) est notee sur ses
    resultats, et sa part du lot suivant en depend, avec un plancher.

CE QUE CA NE PROUVE PAS. Mieux chercher sur les jours d'apprentissage trouve plus vite le meilleur reglage de CES
jours : ce n'est jamais une preuve de gain. Chaque essai choisi compte dans le nombre d'essais comme les autres, et
seuls les jours tenus a l'ecart puis le suivi en avant decident. Module pur : aucune lecture de fichier, aucun reseau.
"""
from __future__ import annotations

import math
import random
import statistics
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

#: La note d'un essai, calculee par ``pb_par_trade`` : ce que rapporte CHAQUE trade apres frais, en points de base de
#: la mise. MESURE DU 2/12/2026 sur 370 essais : le gain en dollars par jour monte quand on traite moins de dollars
#: (lien de rang -0,53) ; apprendre dessus, c'est apprendre a ne rien faire. ``None`` = essaye, sans resultat exploitable.
NOTE = "note"
#: En dessous, la moyenne par trade d'un essai ne veut rien dire : il n'a pas de note.
TRADES_MIN = 30
#: Un groupe de valeurs n'a de mediane qu'a partir de ce nombre d'essais notes.
ESSAIS_MIN_PAR_GROUPE = 5
#: Nombre de melanges au hasard des notes qui fixent le « bruit » d'un reglage (``ce_qui_marche``).
MELANGES = 200
PART_DES_BONS = 0.25
VOISINAGE = 0.12            # part du domaine sur laquelle une valeur eclaire ses voisines
A_PRIORI = 1.0              # poids de l'a priori « aucune valeur n'est meilleure »


def cle_des_reglages(reglages: Mapping[str, Any]) -> str:
    """Une cle stable pour reconnaitre deux fois les memes reglages, que 60 soit ecrit 60 ou 60.0 (un essai relu du
    journal du moteur et un point tire par sa suite doivent donner la meme cle)."""
    def ecrit(valeur: Any) -> str:
        if isinstance(valeur, (int, float)) and not isinstance(valeur, bool):
            return repr(float(valeur))
        return repr(valeur)
    return "|".join(f"{nom}={ecrit(reglages[nom])}" for nom in sorted(reglages))


def _nombre(valeur: Any) -> float | None:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)) or not math.isfinite(valeur):
        return None
    return float(valeur)


def pb_par_trade(essai: Mapping[str, Any], *, trades_min: int = TRADES_MIN) -> float | None:
    """Ce que rapporte chaque trade d'un essai du moteur apres frais, en points de base de la mise (1 pb = 0,01 %).
    ``None`` si l'essai a ferme moins de ``trades_min`` trades ou s'il lui manque une mesure. Le moteur engage la
    mise principale a chaque trade : gain total / nombre de trades / mise."""
    reglages = essai.get("parameters")
    if not isinstance(reglages, Mapping):
        return None
    moyenne, trades = _nombre(essai.get("daily_mean_usd_per_active_day")), _nombre(essai.get("closed_trade_count"))
    jours, mise = _nombre(essai.get("active_day_count")), _nombre(reglages.get("core_notional_usd"))
    if moyenne is None or trades is None or jours is None or mise is None:
        return None
    if trades < trades_min or trades <= 0 or jours <= 0 or mise <= 0:
        return None
    return 1e4 * moyenne * jours / trades / mise


def _complets(essai: Mapping[str, Any], domaines: Mapping[str, Sequence[Any]]) -> tuple[Mapping[str, Any], float | None] | None:
    """Les reglages et la note d'un essai dont TOUS les reglages sont dans le domaine ; la note vaut ``None`` pour un
    essai reste sans resultat exploitable. Reglages incomplets ou hors domaine : l'essai est ignore."""
    reglages = essai.get("parameters")
    if not isinstance(reglages, Mapping):
        return None
    if any(nom not in reglages or reglages[nom] not in domaines[nom] for nom in domaines):
        return None
    return reglages, _nombre(essai.get(NOTE))


def _ajuster_facteurs_echelle_egale(
    lus: Sequence[tuple[Mapping[str, Any], float | None]], strates: Sequence[str],
) -> dict[tuple[Any, ...], tuple[float, float]]:
    """Ajuste les facteurs uniquement sur ``lus``; ils peuvent ensuite être gelés pour noter un bloc futur."""
    brutes = [note for _reglages, note in lus]
    notes = [note for note in brutes if note is not None]
    if not strates or not notes:
        return {}
    cles = [tuple(reglages.get(nom) for nom in strates) for reglages, _note in lus]
    par_strate: dict[tuple[Any, ...], list[float]] = {}
    for cle, note in zip(cles, brutes, strict=True):
        if note is not None:
            par_strate.setdefault(cle, []).append(note)
    globale = statistics.median(notes)
    facteur: dict[tuple[Any, ...], tuple[float, float]] = {}
    for cle, valeurs in par_strate.items():
        mediane = statistics.median(valeurs)
        if len(valeurs) < ESSAIS_MIN_PAR_GROUPE or mediane == globale:
            facteur[cle] = (1.0, 0.0)
        elif (mediane > 0.0 and globale > 0.0) or (mediane < 0.0 and globale < 0.0):
            facteur[cle] = (globale / mediane, 0.0)
        else:
            facteur[cle] = (1.0, globale - mediane)
    return facteur


def _appliquer_facteurs_echelle_egale(
    lus: Sequence[tuple[Mapping[str, Any], float | None]], strates: Sequence[str],
    facteurs: Mapping[tuple[Any, ...], tuple[float, float]],
) -> list[float | None]:
    cles = [tuple(reglages.get(nom) for nom in strates) for reglages, _note in lus]
    sortie: list[float | None] = []
    for cle, (_reglages, note) in zip(cles, lus, strict=True):
        if note is None:
            sortie.append(None)
            continue
        multiplicateur, decalage = facteurs.get(cle, (1.0, 0.0))
        valeur = note * multiplicateur + decalage
        sortie.append(float(valeur) if math.isfinite(valeur) else None)
    return sortie


def ajuster_echelle_egale(
    essais: Sequence[Mapping[str, Any]], strates: Sequence[str],
) -> dict[tuple[Any, ...], tuple[float, float]]:
    """Ajuste la normalisation à mise égale sur un corpus donné, sans consulter d'autres essais."""
    lus = [(essai.get("parameters") if isinstance(essai.get("parameters"), Mapping) else {},
            _nombre(essai.get(NOTE))) for essai in essais]
    return _ajuster_facteurs_echelle_egale(lus, strates)


def appliquer_echelle_egale(
    essais: Sequence[Mapping[str, Any]], strates: Sequence[str],
    facteurs: Mapping[tuple[Any, ...], tuple[float, float]],
) -> list[float | None]:
    """Applique des facteurs gelés à un autre corpus; strate inconnue = note brute, jamais inférée du futur."""
    lus = [(essai.get("parameters") if isinstance(essai.get("parameters"), Mapping) else {},
            _nombre(essai.get(NOTE))) for essai in essais]
    return _appliquer_facteurs_echelle_egale(lus, strates, facteurs)


def _a_echelle_egale(lus: Sequence[tuple[Mapping[str, Any], float | None]], strates: Sequence[str]) -> list[float | None]:
    """Notes à mise égale avec des facteurs estimés sur le même corpus (compatibilité historique)."""
    facteurs = _ajuster_facteurs_echelle_egale(lus, strates)
    return _appliquer_facteurs_echelle_egale(lus, strates, facteurs)


def notes_a_echelle_egale(essais: Sequence[Mapping[str, Any]], strates: Sequence[str]) -> list[float | None]:
    """La note de chaque essai, ramenee a une meme taille de mise (voir ``_a_echelle_egale``) ; ``None`` sans note."""
    lus = [(essai.get("parameters") if isinstance(essai.get("parameters"), Mapping) else {}, _nombre(essai.get(NOTE))) for essai in essais]
    return _a_echelle_egale(lus, strates)


def _seuil_des_bons(notes: Sequence[float]) -> float:
    """La note du dernier essai du meilleur quart. Un essai est « bon » s'il l'atteint ET depasse la pire note : a
    egalite sur le seuil tous les ex aequo sont bons, et un lot ou tout le monde a la meme note n'a aucun bon."""
    rangees = sorted(notes, reverse=True)
    return rangees[max(0, math.ceil(len(rangees) * PART_DES_BONS) - 1)]


def _ordonne(domaine: Sequence[Any]) -> bool:
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in domaine)


def profil_des_reglages(campagnes: Sequence[tuple[Iterable[Mapping[str, Any]], float]],
                        domaines: Mapping[str, Sequence[Any]], *, strates: Sequence[str] = ()) -> dict[str, list[float]]:
    """Pour chaque reglage, le penchant de chacune de ses valeurs : log(frequence chez les bons / frequence chez les
    autres). ``campagnes`` = (essais, poids) ; une campagne est jugee contre elle-meme, a taille de mise egale
    (``strates`` : les reglages qui ne changent que la mise reelle, voir ``_a_echelle_egale``)."""
    bons = {nom: [0.0] * len(domaine) for nom, domaine in domaines.items()}
    autres = {nom: [0.0] * len(domaine) for nom, domaine in domaines.items()}
    total_bons = total_autres = 0.0
    for essais, poids in campagnes:
        lus = [x for x in (_complets(essai, domaines) for essai in essais) if x is not None]
        lus = list(zip((reglages for reglages, _note in lus), _a_echelle_egale(lus, strates), strict=True))
        notes = [note for _r, note in lus if note is not None]
        if not notes:
            continue
        seuil, pire = _seuil_des_bons(notes), min(notes)
        for reglages, note in lus:      # un essai sans resultat exploitable compte parmi les autres : il n'est pas bon
            bon = note is not None and note >= seuil and note > pire
            if bon:
                total_bons += poids
            else:
                total_autres += poids
            for nom, domaine in domaines.items():
                rang = domaine.index(reglages[nom])
                cible = bons[nom] if bon else autres[nom]
                portee = max(1, round(VOISINAGE * len(domaine))) if _ordonne(domaine) and len(domaine) > 4 else 0
                for voisin in range(max(0, rang - portee), min(len(domaine), rang + portee + 1)):
                    cible[voisin] += poids * (1.0 - abs(voisin - rang) / (portee + 1.0))
    profil: dict[str, list[float]] = {}
    for nom, domaine in domaines.items():
        somme_bons, somme_autres = sum(bons[nom]), sum(autres[nom])
        if total_bons <= 0.0 or total_autres <= 0.0:
            profil[nom] = [0.0] * len(domaine)
            continue
        egal = A_PRIORI / len(domaine)
        profil[nom] = [math.log(((bons[nom][i] + egal) / (somme_bons + A_PRIORI)) / ((autres[nom][i] + egal) / (somme_autres + A_PRIORI)))
                       for i in range(len(domaine))]
    return profil


def noter(reglages: Mapping[str, Any], profil: Mapping[str, Sequence[float]], domaines: Mapping[str, Sequence[Any]]) -> float:
    """La note d'un point : la somme des penchants de ses valeurs."""
    return sum(profil[nom][domaine.index(reglages[nom])] for nom, domaine in domaines.items())


def choisir_les_indices(candidats: Iterable[tuple[int, Mapping[str, Any]]], profil: Mapping[str, Sequence[float]],
                        domaines: Mapping[str, Sequence[Any]], *, combien: int, part_du_hasard: float, graine: int,
                        deja_essayes: Iterable[str] = ()) -> list[dict[str, Any]]:
    """Les ``combien`` points a essayer, dans l'ordre de la suite : les mieux notes, plus ``part_du_hasard`` tires au
    hasard parmi les autres. Jamais des reglages deja essayes, jamais deux fois les memes."""
    vus = set(deja_essayes)
    pool: list[tuple[float, int]] = []
    for indice, reglages in candidats:
        cle = cle_des_reglages(reglages)
        if cle in vus:
            continue
        vus.add(cle)
        pool.append((noter(reglages, profil, domaines), int(indice)))
    combien = min(int(combien), len(pool))
    au_hasard = min(combien, round(combien * float(part_du_hasard)))
    pool.sort(key=lambda couple: (-couple[0], couple[1]))
    choisis = [{"indice": indice, "note": note, "source": "statistique"} for note, indice in pool[:combien - au_hasard]]
    reste = pool[combien - au_hasard:]
    tires = random.Random(int(graine)).sample(reste, au_hasard) if au_hasard else []
    choisis += [{"indice": indice, "note": note, "source": "hasard"} for note, indice in tires]
    return sorted(choisis, key=lambda choix: choix["indice"])


def groupes_de_valeurs(domaine: Sequence[Any]) -> list[list[Any]]:
    """Les valeurs d'un reglage, regroupees pour etre comparees : une par groupe jusqu'a cinq valeurs (ou si elles ne
    s'ordonnent pas), sinon trois ou quatre groupes de valeurs VOISINES, du plus bas au plus haut."""
    valeurs = list(domaine)
    if len(valeurs) <= 5 or not _ordonne(valeurs):
        return [[valeur] for valeur in valeurs]
    nombre = min(4, len(valeurs) // 2)
    taille, reste = divmod(len(valeurs), nombre)
    groupes, debut = [], 0
    for rang in range(nombre):
        fin = debut + taille + (1 if rang < reste else 0)
        groupes.append(valeurs[debut:fin])
        debut = fin
    return groupes


def _ecart(medianes: Sequence[float | None]) -> float:
    connues = [m for m in medianes if m is not None]
    return (max(connues) - min(connues)) if len(connues) >= 2 else 0.0


def ce_qui_marche(essais: Iterable[Mapping[str, Any]], domaines: Mapping[str, Sequence[Any]], *,
                  essais_min_par_groupe: int = ESSAIS_MIN_PAR_GROUPE, melanges: int = MELANGES,
                  graine: int = 0, strates: Sequence[str] = ()) -> dict[str, dict[str, Any]]:
    """Pour chaque reglage : la note mediane de chaque GROUPE de valeurs, le meilleur et le pire groupe, leur ecart, et
    le « bruit » : le plus grand ecart obtenu en melangeant ``melanges`` fois les memes notes au hasard. Un ecart n'est
    « net » que s'il depasse ce bruit. DEFAUT VU LE 2/12/2026 : compares valeur par valeur (3 a 6 essais chacune), les
    reglages aux domaines les plus fins paraissaient les plus importants, par simple tirage."""
    lus = [x for x in (_complets(essai, domaines) for essai in essais) if x is not None]
    lus = list(zip((reglages for reglages, _note in lus), _a_echelle_egale(lus, strates), strict=True))    # a mise egale
    notes = [note for _r, note in lus if note is not None]
    lecons: dict[str, dict[str, Any]] = {}
    for nom, domaine in domaines.items():
        groupes = groupes_de_valeurs(domaine)
        groupe_de = {valeur: rang for rang, valeurs in enumerate(groupes) for valeur in valeurs}
        appartenance = [groupe_de[reglages[nom]] for reglages, _note in lus]
        des_notes = [rang for rang, (_r, note) in zip(appartenance, lus, strict=True) if note is not None]

        def medianes(valeurs: Sequence[float], rangs: Sequence[int] = des_notes, nombre: int = len(groupes)) -> tuple[list[float | None], list[int]]:
            par_groupe: list[list[float]] = [[] for _ in range(nombre)]
            for rang, note in zip(rangs, valeurs, strict=True):
                par_groupe[rang].append(note)
            return ([statistics.median(x) if len(x) >= essais_min_par_groupe else None for x in par_groupe],
                    [len(x) for x in par_groupe])

        mesurees, tailles = medianes(notes)
        connus = [rang for rang, mediane in enumerate(mesurees) if mediane is not None]
        if len(connus) < 2:
            continue
        hasard = random.Random(f"{graine}:{nom}")
        melangees, bruit = list(notes), 0.0
        for _ in range(melanges):
            hasard.shuffle(melangees)
            bruit = max(bruit, _ecart(medianes(melangees)[0]))
        essayes = [appartenance.count(rang) for rang in range(len(groupes))]
        ecart = _ecart(mesurees)
        lecons[nom] = {
            "groupes": [{"valeurs": list(valeurs), "essais": tailles[rang], "essayes": essayes[rang], "mediane": mesurees[rang],
                         "sans_resultat": round(1.0 - tailles[rang] / essayes[rang], 3) if essayes[rang] else None}
                        for rang, valeurs in enumerate(groupes)],
            "meilleur": max(connus, key=lambda rang: mesurees[rang]), "pire": min(connus, key=lambda rang: mesurees[rang]),
            "ecart": ecart, "bruit": bruit, "net": ecart > bruit, "essais": len(notes)}
    return lecons


def reglages_par_force(lecons: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Tous les reglages mesures, de celui dont l'ecart depasse le plus son bruit a celui qui le depasse le moins."""
    return sorted(lecons, key=lambda nom: (-float(lecons[nom]["ecart"]) / max(float(lecons[nom]["bruit"]), 1e-9), nom))


def reglages_qui_comptent(lecons: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Les reglages dont l'ecart est NET (au-dessus du bruit), du plus net au moins net. Souvent une liste courte."""
    return [nom for nom in reglages_par_force(lecons) if lecons[nom]["net"]]


def indice_le_plus_proche(proposition: Mapping[str, Any], candidats: Iterable[tuple[int, Mapping[str, Any]]],
                          domaines: Mapping[str, Sequence[Any]], *, exclus: Iterable[int] = ()) -> int | None:
    """Le point de la suite le plus voisin d'une proposition (ecart de rang dans chaque domaine, rapporte a la taille
    du domaine), ou ``None`` si la proposition est incomplete ou sort du domaine : elle n'est jamais arrondie."""
    if any(nom not in proposition or proposition[nom] not in domaine for nom, domaine in domaines.items()):
        return None
    cibles = {nom: domaine.index(proposition[nom]) for nom, domaine in domaines.items()}
    interdits = set(exclus)
    meilleur: tuple[float, int] | None = None
    for indice, reglages in candidats:
        if indice in interdits:
            continue
        distance = sum(abs(domaine.index(reglages[nom]) - cibles[nom]) / max(1, len(domaine) - 1)
                       for nom, domaine in domaines.items())
        if meilleur is None or (distance, indice) < meilleur:
            meilleur = (distance, int(indice))
    return None if meilleur is None else meilleur[1]


def bilan_des_sources(essais: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Par source de proposition : essais notes, combien tombent dans le meilleur quart DU LOT, et sa note mediane.
    Un essai = {"source": ..., "note": ...} ; un essai sans note compte comme essaye et rate."""
    lot = [(str(e["source"]), e.get("note")) for e in essais]
    notes = [n for _s, n in lot if isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n)]
    seuil, pire = (_seuil_des_bons(notes), min(notes)) if notes else (math.inf, math.inf)
    bilan: dict[str, dict[str, Any]] = {}
    for source, note in lot:
        ligne = bilan.setdefault(source, {"essais": 0, "dans_le_meilleur_quart": 0, "notes": []})
        ligne["essais"] += 1
        if isinstance(note, (int, float)) and not isinstance(note, bool) and math.isfinite(note):
            ligne["notes"].append(float(note))
            ligne["dans_le_meilleur_quart"] += note >= seuil and note > pire
    for ligne in bilan.values():
        ligne["note_mediane"] = statistics.median(ligne["notes"]) if ligne["notes"] else None
        del ligne["notes"]
    return bilan


def repartir(combien: int, resultats: Mapping[str, Mapping[str, Any]], *, plancher: float,
             sources: Sequence[str] | None = None) -> dict[str, int]:
    """Combien d'essais du lot suivant pour chaque source : en proportion de sa part mesuree de bons essais (avec un a
    priori d'un succes sur quatre), jamais sous ``plancher`` du lot. Sans resultat, parts egales."""
    noms = list(sources) if sources is not None else sorted(resultats)
    if not noms:
        return {}
    taux = {}
    for nom in noms:
        ligne = resultats.get(nom) or {}
        taux[nom] = (float(ligne.get("succes") or 0) + 1.0) / (float(ligne.get("essais") or 0) + 4.0)
    minimum = min(math.floor(plancher * combien), combien // len(noms))
    libres = combien - minimum * len(noms)
    somme = sum(taux.values())
    parts = {nom: minimum + math.floor(libres * taux[nom] / somme) for nom in noms}
    for nom in sorted(noms, key=lambda n: (-taux[n], n)):                   # les restes vont aux meilleures sources
        if sum(parts.values()) >= combien:
            break
        parts[nom] += 1
    while sum(parts.values()) < combien:
        parts[max(noms, key=lambda n: (taux[n], n))] += 1
    return parts
