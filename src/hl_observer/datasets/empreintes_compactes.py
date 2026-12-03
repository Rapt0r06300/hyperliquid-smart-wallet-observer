"""UN ENSEMBLE D'IDENTITÉS QUI TIENT EN MÉMOIRE, pour dédupliquer des dizaines de millions de lignes.

POURQUOI CE MODULE EXISTE. Le 18/11/2026, un scellement du coffre a atteint **9,13 Go** et fait
tomber la machine à 1,8 Go de RAM libre — assez pour menacer les collecteurs de l'opérateur, qui
tournaient depuis 21 heures. La cause tenait en une ligne : le scelleur garde un `set` de **tuples**
d'identité, et pour les fills ce tuple contient un `hash` de transaction de 66 caractères.

Mesure sur 300 000 entrées, extrapolée aux 27 544 473 lignes de fills du coffre :

| forme                         | octets/entrée | pour 27,5 M |
|-------------------------------|---------------|-------------|
| tuple + hash 66 c (l'ancien)  |         294,6 |    8,12 Go  |
| `bytes` de 16 octets          |          77,0 |    2,12 Go  |
| **deux `array('Q')` triés**   |      **16,2** | **0,45 Go** |

Le gain ne vient pas de l'empreinte seule mais de l'**absence de conteneur par élément** : un `set`
Python coûte une soixantaine d'octets par entrée en plus de l'objet qu'il range.

CE QUI EST GARANTI, et pourquoi l'empreinte courte est écartée :

* l'empreinte fait **128 bits** (`blake2b`, 16 octets). À 27,5 millions d'entrées, la probabilité
  d'une collision est de l'ordre de 10⁻²³. Une empreinte de 64 bits aurait suffi en mémoire — et
  donné une collision tous les ~50 000 scellements, c'est-à-dire une ligne neuve prise pour un
  doublon et **écartée en silence**. Perdre une donnée pour économiser huit octets est exactement
  l'échange que ce dépôt refuse partout ailleurs ;
* l'identité d'origine est sérialisée de façon **déterministe** avant d'être hachée : deux
  exécutions donnent la même empreinte, donc une reprise retrouve ses doublons ;
* la structure est hybride : un `set` **tampon** absorbe les ajouts récents, et deux `array('Q')`
  **triés** portent la masse. Chercher consulte le tampon puis les tableaux par recherche binaire.
  Quand le tampon dépasse son seuil, il est fusionné — opération rare, coût amorti.

LA FUSION NE REPARCOURT PLUS TOUT L'ENSEMBLE (2/12/2026). Le certificateur scellait un fichier « bbo » de 542 746 lignes
toutes les six à huit minutes, alors que lire, certifier, réécrire et compresser ce fichier demande 19 secondes. Mesure :
la fusion reconstruisait les deux tableaux **élément par élément, en Python** — 689 ns par identité DÉJÀ rangée (3,4 s
pour 5 millions, 13,8 s pour 20 millions) — et il y en avait onze par fichier. Le coût d'un fichier grandissait donc avec
tout ce qui avait été scellé avant lui ; le passage ralentissait chaque heure et n'aurait pas fini en deux mois. Deux
changements, sans rien changer aux réponses ni au contenu des tableaux (vérifié au bit près contre l'ancienne fusion) :

* les tranches intactes des anciens tableaux sont **recopiées par blocs** entre deux insertions (une copie mémoire, pas
  une boucle Python par élément) ;
* le **seuil du tampon grandit avec l'ensemble** (un trente-deuxième, au plus un million d'entrées) : plus l'ensemble
  est gros, plus une fusion recopie d'octets, donc plus elle doit être rare.
"""
from __future__ import annotations

import bisect
import hashlib
from array import array
from collections.abc import Iterable
from typing import Any

#: Taille de l'empreinte. 16 octets = 128 bits : voir l'avertissement sur les 64 bits en tête.
OCTETS_EMPREINTE = 16

#: Au-delà, le tampon est fusionné dans les tableaux triés. Assez grand pour que la fusion soit
#: rare, assez petit pour que la recherche linéaire dans le tampon reste négligeable.
TAMPON_MAX = 50_000

#: Le tampon ne dépasse jamais cette taille (un `set` d'un million de paires pèse de l'ordre de 150 Mo).
TAMPON_PLAFOND = 1_000_000

#: CE QUE COÛTE VRAIMENT UNE ENTRÉE TANT QU'ELLE ATTEND DANS LE TAMPON. Mesuré le 3/12/2026 par `tracemalloc`, de 30 000
#: à 1 000 000 d'entrées : 170 à 206 octets pour une paire d'entiers, 70 à 106 pour un entier seul. Rangée dans les
#: tableaux triés, la même entrée coûte 16 octets (paire) ou 8 (entier). Les valeurs retenues sont un peu au-dessus du
#: pire mesuré : un budget de mémoire se tient avec des poids qui ne sous-estiment jamais.
OCTETS_PAR_PAIRE_EN_TAMPON = 220
OCTETS_PAR_ENTIER_EN_TAMPON = 120
#: L'objet lui-même, ses deux tableaux vides et son tampon vide.
OCTETS_FIXES = 1024

_MAX_64_BITS = 2 ** 64 - 1


def seuil_du_tampon(identites_rangees: int) -> int:
    """La taille du tampon à partir de laquelle on fusionne : `TAMPON_MAX` pour un petit ensemble, puis un
    trente-deuxième de l'ensemble, sans jamais dépasser `TAMPON_PLAFOND`."""
    return min(TAMPON_PLAFOND, max(TAMPON_MAX, int(identites_rangees) // 32))


def empreinte(cle: Any) -> tuple[int, int]:
    """Les 128 bits d'une identité, en deux entiers de 64 bits.

    La sérialisation passe par `repr`, qui est déterministe pour les tuples de chaînes, d'entiers et
    de `None` — la forme que produit `coffre_certifie.identite`. Deux exécutions donnent donc la
    même empreinte, ce dont dépend toute reprise.
    """
    brut = hashlib.blake2b(repr(cle).encode("utf-8"), digest_size=OCTETS_EMPREINTE).digest()
    return int.from_bytes(brut[:8], "big"), int.from_bytes(brut[8:], "big")


class EnsembleDIdentites:
    """Un ensemble d'identités compact, qui répond à ``in`` et ``add`` comme un `set`.

    Il se substitue à un `set` de tuples là où les volumes dépassent le million d'entrées. Pour de
    petits volumes, un `set` ordinaire reste plus simple et plus rapide : ce conteneur n'existe que
    parce que 27,5 millions de tuples coûtaient 8 Go.
    """

    __slots__ = ("_hauts", "_bas", "_tampon", "_fusions")

    def __init__(self, identites: Iterable[Any] = ()) -> None:
        self._hauts = array("Q")
        self._bas = array("Q")
        self._tampon: set[tuple[int, int]] = set()
        self._fusions = 0
        for identite in identites:
            self.add(identite)

    # ───────────────────────── l'interface d'un `set` ─────────────────────────

    def add(self, identite: Any) -> None:
        self.ajouter_empreinte(empreinte(identite))

    def __contains__(self, identite: Any) -> bool:
        paire = empreinte(identite)
        return paire in self._tampon or self._dans_les_tableaux(paire)

    def __len__(self) -> int:
        return len(self._hauts) + len(self._tampon)

    # ───────────────────────── la même chose, sur l'empreinte déjà calculée ─────────────────────────
    # (3/12/2026) Un ensemble BORNÉ range les identités par tranches (`identites_bornees`) : il calcule l'empreinte une
    # fois, choisit la tranche, puis lui parle par ces méthodes — sans recalculer l'empreinte à chaque étage.

    def contient_empreinte(self, paire: tuple[int, int]) -> bool:
        return paire in self._tampon or self._dans_les_tableaux(paire)

    def ajouter_empreinte(self, paire: tuple[int, int]) -> bool:
        """Ajoute l'empreinte ; répond ``True`` si elle était nouvelle."""
        if paire in self._tampon or self._dans_les_tableaux(paire):
            return False
        self._tampon.add(paire)
        if len(self._tampon) >= seuil_du_tampon(len(self._hauts)):
            self._fusionner()
        return True

    @property
    def en_tampon(self) -> int:
        """Entrées qui attendent encore dans le tampon (les plus chères en mémoire)."""
        return len(self._tampon)

    def compacter(self) -> None:
        """Range le tampon dans les tableaux triés : 16 octets par entrée, plus rien d'autre."""
        self._fusionner()

    def octets_estimes(self) -> int:
        """Mémoire prise, sans jamais la sous-estimer : le tampon compté à son vrai prix."""
        return OCTETS_FIXES + 2 * 8 * len(self._hauts) + OCTETS_PAR_PAIRE_EN_TAMPON * len(self._tampon)

    def tableaux(self) -> tuple[array, array]:
        """Les deux tableaux triés (tampon rangé d'abord) : de quoi écrire l'ensemble sur disque tel quel."""
        self._fusionner()
        return self._hauts, self._bas

    @classmethod
    def depuis_tableaux(cls, hauts: array, bas: array) -> EnsembleDIdentites:
        """L'ensemble que décrivent deux tableaux produits par :meth:`tableaux` (triés, de même longueur)."""
        if not (isinstance(hauts, array) and isinstance(bas, array) and hauts.typecode == bas.typecode == "Q"
                and len(hauts) == len(bas)):
            raise ValueError("deux tableaux d'entiers de 64 bits de MEME longueur sont attendus")
        ens = cls()
        ens._hauts, ens._bas = hauts, bas
        return ens

    # ───────────────────────── la mécanique ─────────────────────────

    def _dans_les_tableaux(self, paire: tuple[int, int]) -> bool:
        """Recherche binaire sur le haut, puis balayage des quelques doublons de haut.

        Deux empreintes partageant leurs 64 bits de poids fort sont rarissimes ; quand cela arrive,
        on compare les 64 bits de poids faible, et la réponse reste exacte.
        """
        haut, bas = paire
        gauche = bisect.bisect_left(self._hauts, haut)
        for rang in range(gauche, len(self._hauts)):
            if self._hauts[rang] != haut:
                return False
            if self._bas[rang] == bas:
                return True
        return False

    def _fusionner(self) -> None:
        """Verse le tampon dans les tableaux triés, SANS matérialiser de liste de tuples.

        La première version faisait `sorted(list(zip(hauts, bas)) + sorted(tampon))`. Au moment de
        la fusion, le pic redevenait celui qu'on voulait éviter — 8,41 Mo contre 12,79 pour un `set`
        ordinaire, soit un gain de 1,5 au lieu de 18. Un conteneur compact dont la maintenance coûte
        aussi cher que la forme qu'il remplace n'économise rien, et le test de mémoire l'a refusé.

        Ici, deux sources triées sont fusionnées directement dans de nouveaux tableaux : le pic vaut
        les anciens plus les nouveaux, soit 32 octets par entrée.

        2/12/2026 : la boucle ne parcourt plus les ANCIENS un par un (689 ns par identité rangée, à
        chaque fusion). Pour chaque NOUVELLE paire, une recherche binaire donne sa place, et la tranche
        d'anciens qui la précède est recopiée d'un bloc. L'ordre est exactement celui d'avant :
        lexicographique sur (poids fort, poids faible), les anciens d'abord.
        """
        if not self._tampon:
            return
        ajout = sorted(self._tampon)          # borné par `seuil_du_tampon`
        anciens_hauts, anciens_bas = self._hauts, self._bas
        n_anciens = len(anciens_hauts)
        total = n_anciens + len(ajout)
        hauts, bas = array("Q", [0]) * total, array("Q", [0]) * total
        source_hauts, source_bas = memoryview(anciens_hauts).cast("B"), memoryview(anciens_bas).cast("B")
        cible_hauts, cible_bas = memoryview(hauts), memoryview(bas)
        octets_hauts, octets_bas = cible_hauts.cast("B"), cible_bas.cast("B")
        try:
            lu = ecrit = 0
            for haut, faible in ajout:
                place = bisect.bisect_left(anciens_hauts, haut, lu, n_anciens)
                # Même poids fort (rarissime) : les anciens de poids faible inférieur passent d'abord.
                while place < n_anciens and anciens_hauts[place] == haut and anciens_bas[place] <= faible:
                    place += 1
                if place > lu:
                    fin = ecrit + (place - lu)
                    octets_hauts[8 * ecrit:8 * fin] = source_hauts[8 * lu:8 * place]
                    octets_bas[8 * ecrit:8 * fin] = source_bas[8 * lu:8 * place]
                    lu, ecrit = place, fin
                cible_hauts[ecrit], cible_bas[ecrit] = haut, faible
                ecrit += 1
            if lu < n_anciens:
                octets_hauts[8 * ecrit:] = source_hauts[8 * lu:]
                octets_bas[8 * ecrit:] = source_bas[8 * lu:]
        finally:
            for vue in (octets_hauts, octets_bas, cible_hauts, cible_bas, source_hauts, source_bas):
                vue.release()
        self._hauts, self._bas = hauts, bas
        self._tampon.clear()
        self._fusions += 1

    # ───────────────────────── ce qu'il publie de lui-même ─────────────────────────

    def bilan(self) -> dict[str, int]:
        """De quoi écrire dans un rapport ce que cet ensemble a coûté et fait."""
        self._fusionner()
        return {
            "identites": len(self._hauts),
            "fusions": self._fusions,
            "octets_approximatifs": len(self._hauts) * 16,
        }


class EnsembleDEntiers:
    """Un ensemble d'entiers de 64 bits sans signe, à 8 octets par entrée, qui répond comme un `set`.

    POURQUOI (3/12/2026). Le certificateur retient l'empreinte de CONTENU (8 octets, `empreinte_contenu`) de chaque ligne
    du coffre sur la période d'un ruban tourné, pour ne pas la déposer deux fois. Il les rangeait dans un `set` Python :
    70 à 106 octets par entrée (mesuré). Au bout de douze heures de passage il y en avait 310 millions, soit ≈ 22 Go des
    25,4 Go du processus — la machine était à 0,6 Go libres, le labo en pause, les collecteurs menacés.

    Même construction que :class:`EnsembleDIdentites` : un `set` tampon absorbe les ajouts récents, un `array('Q')` trié
    porte la masse, la fusion recopie par blocs les tranches intactes. ``clear`` rend toute la mémoire d'un coup.
    """

    __slots__ = ("_valeurs", "_tampon", "_fusions", "_seuil")

    def __init__(self, valeurs: Iterable[int] = (), *, seuil=seuil_du_tampon) -> None:
        self._valeurs = array("Q")
        self._tampon: set[int] = set()
        self._fusions = 0
        self._seuil = seuil
        self.update(valeurs)

    def add(self, valeur: int) -> None:
        if valeur in self._tampon or self._dans_le_tableau(valeur):
            return
        if not 0 <= valeur <= _MAX_64_BITS:
            raise ValueError(f"un entier de 64 bits sans signe est attendu, pas {valeur!r}")
        self._tampon.add(valeur)
        if len(self._tampon) >= self._seuil(len(self._valeurs)):
            self._fusionner()

    def update(self, valeurs: Iterable[int]) -> None:
        for valeur in valeurs:
            self.add(valeur)

    def __contains__(self, valeur: int) -> bool:
        return valeur in self._tampon or self._dans_le_tableau(valeur)

    def __len__(self) -> int:
        return len(self._valeurs) + len(self._tampon)

    def clear(self) -> None:
        """Vide l'ensemble et REND sa mémoire (les tableaux sont remplacés, pas tronqués)."""
        self._valeurs = array("Q")
        self._tampon = set()

    @property
    def fusions(self) -> int:
        return self._fusions

    def compacter(self) -> None:
        self._fusionner()

    def octets_estimes(self) -> int:
        """Mémoire prise, sans jamais la sous-estimer : le tampon compté à son vrai prix."""
        return OCTETS_FIXES + 8 * len(self._valeurs) + OCTETS_PAR_ENTIER_EN_TAMPON * len(self._tampon)

    def _dans_le_tableau(self, valeur: int) -> bool:
        rang = bisect.bisect_left(self._valeurs, valeur)
        return rang < len(self._valeurs) and self._valeurs[rang] == valeur

    def _fusionner(self) -> None:
        """Verse le tampon dans le tableau trié, en recopiant par blocs les tranches d'anciens intactes."""
        if not self._tampon:
            return
        ajout = sorted(self._tampon)
        anciens = self._valeurs
        n_anciens = len(anciens)
        nouveau = array("Q", [0]) * (n_anciens + len(ajout))
        source = memoryview(anciens).cast("B")
        cible = memoryview(nouveau)
        octets = cible.cast("B")
        try:
            lu = ecrit = 0
            for valeur in ajout:
                place = bisect.bisect_left(anciens, valeur, lu, n_anciens)
                if place > lu:
                    fin = ecrit + (place - lu)
                    octets[8 * ecrit:8 * fin] = source[8 * lu:8 * place]
                    lu, ecrit = place, fin
                cible[ecrit] = valeur
                ecrit += 1
            if lu < n_anciens:
                octets[8 * ecrit:] = source[8 * lu:]
        finally:
            for vue in (octets, cible, source):
                vue.release()
        self._valeurs = nouveau
        self._tampon = set()
        self._fusions += 1


__all__ = ["OCTETS_EMPREINTE", "OCTETS_FIXES", "OCTETS_PAR_ENTIER_EN_TAMPON", "OCTETS_PAR_PAIRE_EN_TAMPON", "TAMPON_MAX",
           "TAMPON_PLAFOND", "seuil_du_tampon", "empreinte", "EnsembleDEntiers", "EnsembleDIdentites"]
