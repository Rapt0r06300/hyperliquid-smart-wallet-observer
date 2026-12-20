"""LE LECTEUR DES TÉLÉCHARGEMENTS : ce que la phase 1 du labo lit quand le coffre n'a pas les jours voulus.

Il lit d'abord ce qui est DÉJÀ sur le disque, et ne télécharge que le reste, fichier horaire par fichier horaire :

* fills des leaders : `runtime/history/telechargements/sqd_fills/comptes_du_labo/<jour>.parquet` (job `sqd`) ;
* trades CryptoHFTData (pour dater chaque fill par sa réception OBSERVÉE) : seulement les (coin, heure) où un leader a
  traité, plus l'heure suivante pour un fill de la dernière minute (un fichier horaire range par heure de RÉCEPTION,
  mesuré le 14/12 : 0 ligne hors de son heure de réception, 833 hors de son heure d'événement) ;
* carnets CryptoHFTData : seulement les heures qui couvrent la fenêtre d'un signal (référence, entrée à +60 s, sortie à
  l'horizon le plus long) — « précisément ce dont il a besoin ».

Ordre de recherche d'un fichier horaire : le jour compacté du tiroir externe (`coffre_certifie/externe/cryptohftdata`),
puis le cache à la demande (`runtime/labo_a_la_demande/cryptohftdata`), puis le site. Une heure que le site n'a pas est
notée (`.absent`) et n'est jamais redemandée. Le cache est rangé par le ménage du labo quand il n'a plus servi.

PAPER / LECTURE SEULE : aucun ordre ; le seul réseau est la lecture sans clé de `lire_chd`, fourni par l'appelant.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL
from hl_observer.datasets import coffre_en_ligne as CEL
from hl_observer.datasets.flux_compresse import ouvrir_lecture

SQD = Path("runtime") / "history" / "telechargements" / "sqd_fills" / "comptes_du_labo"
MANIFESTE_SQD = SQD.parent / "MANIFESTE.json"
COMPACTE = Path("runtime") / "coffre_certifie" / "externe" / "cryptohftdata" / "hyperliquid_futures"
CACHE = Path("runtime") / "labo_a_la_demande" / "cryptohftdata"
MARCHE = "hyperliquid_futures"
HEURE_MS = 3_600_000


def lire_catalogue_sqd(racine: Path) -> dict[str, Any]:
    with (racine / MANIFESTE_SQD).open(encoding="utf-8") as flux:
        fichiers = json.load(flux)["fichiers"]
    if not isinstance(fichiers, dict):
        raise ValueError("catalogue des fichiers SQD invalide")
    return fichiers


def fichiers_sqd_du_jour(catalogue: Mapping[str, Any], jour: str) -> dict[str, Any]:
    attendu = re.compile(rf"{re.escape(jour)}(?:\+[0-9a-f]{{12}})?\.parquet")
    return {
        nom: preuve for rel, preuve in sorted(catalogue.items())
        if rel.startswith("comptes_du_labo/")
        and (nom := rel.removeprefix("comptes_du_labo/"))
        and attendu.fullmatch(nom)
        and isinstance(preuve, dict)
        and preuve.get("statut") == "EXTERNAL_VALIDATED"
    }


def empreintes_sqd_attendues(catalogue: Mapping[str, Any], debut_ms: int, fin_ms: int) -> dict[str, str]:
    jour, fin = dt.date.fromisoformat(_jour(debut_ms)), dt.date.fromisoformat(_jour(fin_ms))
    resultat = {}
    while jour <= fin:
        for nom, preuve in fichiers_sqd_du_jour(catalogue, jour.isoformat()).items():
            digest = preuve.get("sha256")
            if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError(f"empreinte SQD invalide pour {nom}")
            resultat[f"sqd/{nom}"] = digest
        jour += dt.timedelta(days=1)
    return resultat


def verifier_sqd_actuel(catalogue: Mapping[str, Any], bornes: tuple[int, int],
                        enregistrees: Mapping[str, str]) -> None:
    attendues = empreintes_sqd_attendues(catalogue, *bornes)
    effectivement_lues = {cle: sha for cle, sha in enregistrees.items() if cle.startswith("sqd/")}
    ecarts = sorted(cle for cle in set(attendues) | set(effectivement_lues)
                    if attendues.get(cle) != effectivement_lues.get(cle))
    if ecarts:
        raise ValueError(f"tranche à reprendre : catalogue SQD modifié ({', '.join(ecarts[:3])})")


#: 17/12/2026 : `sqd_fills` ajoute chaque nouveau compte suivi à TOUS les jours passés (un « complément » par jour : le
#: 16/12, 27 comptes ; le 17/12, 7 ; chaque fois les 28 jours). Comparé au catalogue vivant, un corpus qui se prépare en
#: plusieurs jours était périmé à chaque complément, et la phase 2 le refusait : le labo ne concluait jamais. Chaque corpus
#: lit donc la PHOTO du catalogue prise à son début (ce fichier, dans le dossier du corpus) ; un complément arrivé
#: ensuite va au corpus suivant. Un fichier de la photo modifié depuis (taille, empreinte) reste refusé à la lecture.
PHOTO_SQD = "CATALOGUE_SQD_DU_CORPUS.json"


def est_un_complement_sqd(rel: str, preuve: Mapping[str, Any]) -> bool:
    return preuve.get("complement") is True or "+" in rel.rsplit("/", 1)[-1]


def photo_du_catalogue_sqd(catalogue: Mapping[str, Any], *,
                           complements_jusqu_a: dt.datetime | None = None) -> dict[str, Any]:
    """Copie du catalogue SQD pour un corpus. Avec `complements_jusqu_a` (un corpus commencé avant d'avoir sa photo) : les
    fichiers principaux, et les seuls compléments récupérés au plus tard à cette date ; un complément sans date sûre est
    laissé au corpus suivant."""
    photo: dict[str, Any] = {}
    for rel, preuve in catalogue.items():
        if complements_jusqu_a is not None and isinstance(preuve, Mapping) and est_un_complement_sqd(rel, preuve):
            try:
                recupere = dt.datetime.fromisoformat(str(preuve.get("recupere_utc")))
            except ValueError:
                continue
            if recupere.tzinfo is None or recupere > complements_jusqu_a:
                continue
        photo[rel] = deepcopy(preuve)
    return photo


def _difference_audit(courant: Any, precedent: Any) -> Any:
    """Retourne les compteurs et événements ajoutés depuis un snapshot cumulatif."""
    if isinstance(courant, Mapping):
        if precedent is not None and not isinstance(precedent, Mapping):
            raise ValueError("AUDIT_LECTEUR_NON_MONOTONE")
        ancien = precedent if isinstance(precedent, Mapping) else {}
        return {
            cle: _difference_audit(valeur, ancien.get(cle))
            for cle, valeur in courant.items()
        }
    if isinstance(courant, list):
        if precedent is None:
            return list(courant)
        if not isinstance(precedent, list) or courant[:len(precedent)] != precedent:
            raise ValueError("AUDIT_LECTEUR_NON_MONOTONE")
        return courant[len(precedent):]
    if type(courant) is int:
        if precedent is None:
            return courant
        if type(precedent) is not int or courant < precedent:
            raise ValueError("AUDIT_LECTEUR_NON_MONOTONE")
        return courant - precedent
    return courant
#: Fenêtre de carnets autour d'un signal : 60 s avant (carnet de référence), et après : délai de copie + horizon le plus
#: long + tolérance (`copy_vault_coffre_vers_labo._fenetre_apres_signal`, 3 690 000 ms le 14/12/2026).
AVANT_SIGNAL_MS = 60_000
APRES_SIGNAL_MS = 3_690_000
#: Un fill de la dernière minute d'une heure peut avoir son trade reçu dans le fichier de l'heure suivante.
BORD_D_HEURE_MS = 60_000
#: 15/12/2026 (contre-audit de Grok Bot, n° 4) : un 404 sur une heure récente peut venir d'une publication en retard.
#: Le témoin « introuvable » n'est posé, et cru, que 48 h après la fin de l'heure ; avant, l'heure est redemandée.
PUBLICATION_MAX_S = 48 * 3_600
#: 15/12/2026 : un compacté plus petit que ça (trades : ~90 Mo, 2 blocs) est lu UNE fois par heure, puis chaque coin est
#: choisi en mémoire. Mesuré sur la tranche du 9/12 : chaque lecture filtrée par coin décompressait la moitié du fichier
#: (0,73 s par coin et par heure, 97 % de la tranche). Au-delà (carnets : 2,3 Go triés par coin en 613 blocs), la lecture
#: filtrée reste : elle n'ouvre que les quelques blocs du coin, et une heure entière pèserait ~4 Go en mémoire.
COMPACTE_EN_MEMOIRE_PAR_HEURE_MAX_OCTETS = 500_000_000


def _jour(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.UTC).strftime("%Y-%m-%d")


def _heure(ms: int) -> int:
    return ms // HEURE_MS


def _nom_local(symbole: str) -> str:
    return symbole.replace(":", "%3A").replace("/", "_")


def noms_du_site(coin: str) -> list[str]:
    """Les noms sous lesquels le site peut ranger ce coin, dans l'ordre d'essai : le nom Hyperliquid, puis tout en
    majuscules (14/12/2026 : le site écrit KPEPE, KBONK, KSHIB… ce que Hyperliquid nomme kPEPE, kBONK, kSHIB…)."""
    return list(dict.fromkeys((coin, coin.upper())))


# 15/12/2026 : tâches A et B de Grok Bot (relues, testées sur le PC, preuve : tests/test_fills_rapides_identiques.py).
# Une tranche de 3 h : _fills_du_jour 12,6 -> 4,0 s, _receptions 8,3 -> 3,2 s (mesure de Grok, 1 M de fills synthétiques).
# --------------------------------------------------------------------------------------------------- TÂCHE A
#: Les seules colonnes SQD lues après `_fills_du_jour` :
#:  - `ligne_de_fill` (copy_vault_telechargements_vers_labo.py) : user, coin, px, sz, startPosition, time, tid, side,
#:    dir, closedPnl, hash, oid, crossed, fee, feeToken, twapId, block_number (sqd_bloc), fillIndex (sqd_fill_index) ;
#:  - `lignes_fills` (audit) : coin, user ; `_receptions` : coin, time, tid.
#: Jamais lues : block_time, builderFee, cloid, builder.
COLONNES_DES_FILLS = ("block_number", "fillIndex", "user", "coin", "px", "sz", "side", "time", "startPosition", "dir",
                      "closedPnl", "hash", "oid", "crossed", "fee", "tid", "feeToken", "twapId")


def _en_fills(t: pa.Table) -> list[dict[str, Any]]:
    """Remplace `t.to_pylist()` à la fin de `_fills_du_jour`, avec la MÊME sortie de `ligne_de_fill` pour chaque fill.

    Trois changements, tous exacts pour les seuls lecteurs des dicts (`ligne_de_fill`, `lignes_fills`, `_receptions`) :
      1. seules les colonnes de COLONNES_DES_FILLS sont converties (les 4 autres ne sont jamais lues) ;
      2. un timestamp en ms devient l'entier de ms : `TL._ms(int)` rend l'entier tel quel, `TL._ms(datetime)` rendait
         `round(datetime.timestamp() * 1000)`, c'est-à-dire ce même entier (vérifié fill par fill par le test) ;
      3. un decimal128 devient son texte Arrow (« 1.500000000000000000 ») : `TL._decimal` en refait le même Decimal
         (même valeur, même exposant) que celui que rendait pyarrow, et `float(Decimal)` est le même arrondi.
    Toute autre colonne (entiers, textes, booléens) est rendue comme avant ; une colonne absente reste absente."""
    noms = [n for n in COLONNES_DES_FILLS if n in t.column_names]
    t = t.select(noms)
    colonnes = []
    for champ, col in zip(t.schema, t.columns):  # noqa: B905
        if pa.types.is_timestamp(champ.type) and champ.type.unit == "ms":
            col = pc.cast(col, pa.int64())
        elif pa.types.is_decimal(champ.type):
            col = pc.cast(col, pa.string())
        colonnes.append(col)
    return pa.Table.from_arrays(colonnes, names=noms).to_pylist()


# --------------------------------------------------------------------------------------------------- TÂCHE B
def _tids_entiers(fills: Iterable[dict[str, Any]]) -> set[int]:
    """Les seuls tid qu'interroge `ligne_de_fill` : ceux de type exactement int (il rejette tout le reste avant)."""
    return {tid for f in fills if type(tid := f.get("tid")) is int}


#: Nombre de fichiers de trades filtrés par un même `pc.is_in` (l'ensemble des tid n'est construit qu'une fois par
#: lot ; un lot garde en mémoire au plus ce nombre de tables, que l'ancien code lisait déjà une par une).
LOT_DE_FICHIERS = 256


def _value_set(tids: set[int], typ: pa.DataType) -> pa.Array:
    bits = typ.bit_width
    bas, haut = (-(1 << (bits - 1)), 1 << (bits - 1)) if pa.types.is_signed_integer(typ) else (0, 1 << bits)
    return pa.array(sorted(x for x in tids if bas <= x < haut), type=typ)


def _garder_les_tids(lot: list[tuple[str, pa.Table]], tids: set[int]) -> list[tuple[str, pa.Table]]:
    """Chaque table du lot réduite aux lignes dont le trade_id est un des `tids`, dans le même ordre (fichiers, puis
    lignes). Un seul `pc.is_in` pour tout le lot. Si les trade_id ne sont pas tous du même type entier, rien n'est
    filtré (comportement exact de l'ancien code). Un trade_id nul donne faux : ligne_de_fill ne demande jamais None."""
    if not lot:
        return lot
    types = {t.column("trade_id").type for _c, t in lot}
    if len(types) != 1 or not pa.types.is_integer(typ := types.pop()):
        return lot
    morceaux = [ch for _c, t in lot for ch in t.column("trade_id").chunks]
    masque = pc.is_in(pa.chunked_array(morceaux, type=typ), value_set=_value_set(tids, typ)).combine_chunks()
    rendu, debut = [], 0
    for coin, t in lot:
        rendu.append((coin, t.filter(masque.slice(debut, t.num_rows))))
        debut += t.num_rows
    return rendu


def _retenir(trades: dict, lot: list[tuple[str, pa.Table]], tids: set[int]) -> None:
    """La boucle de l'ancien code, inchangée, sur les lignes gardées du lot, dans l'ordre des fichiers."""
    for coin, t in _garder_les_tids(lot, tids):
        for tid, evt, recu in zip(t.column("trade_id").to_pylist(), t.column("event_time").to_pylist(),  # noqa: B905
                                  t.column("received_time").to_pylist()):
            ancien = trades.get(tid)
            if ancien is None or recu < ancien[2]:
                trades[tid] = (coin, evt, recu)



class SourceTelechargeeEnAttente(RuntimeError):
    """L'archive et le fournisseur ne rendent pas encore ce fichier attendu."""


class LecteurTelechargements:
    def __init__(self, racine: str | Path, *, vaults: Iterable[str],
                 lire_chd: Callable[[str], bytes | None] | None = None,
                 restaurer_sqd: Callable[[str], None] | None = None, pause_s: float = 1.05,
                 dormir: Callable[[float], None] = time.sleep, horloge: Callable[[], float] = time.time,
                 paralleles: int = 1, progres: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.racine = Path(racine)
        # 15/12/2026 : avec le compte de Florent, le site sert ~100 fichiers/s EN PARALLÈLE (60 par minute sans compte).
        # `paralleles` > 1 : les fichiers d'une étape sont d'abord demandés ensemble (`precharger`), avec exactement les
        # mêmes règles qu'un par un ; `progres` reçoit l'avancement (fichiers faits, total, débit) pour l'afficher en direct.
        self.paralleles, self.progres = max(1, int(paralleles)), progres
        self._prets: dict[tuple[str, int, str], str] = {}
        self._dit_a = 0.0
        self.vaults = {str(v).strip().lower() for v in vaults if str(v).strip()}
        self.lire_chd, self.pause_s, self.dormir, self.horloge = lire_chd, float(pause_s), dormir, horloge
        self.restaurer_sqd = restaurer_sqd
        #: 17/12/2026 : la photo du catalogue SQD du corpus (`PHOTO_SQD`), posée par la phase 1 ; None = catalogue vivant
        self.catalogue_sqd_fige: Mapping[str, Any] | None = None
        self.audit: dict[str, Any] = {"fills": {}, "fills_rendus": 0, "jours_sans_fills": [],
                                      "fills_ecartes_par_coin": {}, "fills_ecartes_par_vault": {}, "fills_rendus_par_coin": {},
                                      "fichiers": {"compacte": 0, "cache": 0, "telecharges": 0, "absents": 0,
                                                   "pas_encore_publies": 0},
                                      "carnets": {"rendus": 0, "doublons": 0, "ecartes": {}, "coins": 0}}
        # 15/12/2026 (contre-audit de Grok Bot, n° 7) : l'empreinte sha256 de chaque fichier lu, pour qu'un rejeu
        # puisse prouver qu'il relit les mêmes octets (cache retiré après 24 jours, fichier corrigé par le site).
        self._empreintes: dict[str, str] = {}
        self._derniere_empreinte_horaire: str | None = None
        self._cache_carnets_horaires = TL.CacheCarnetsHoraires(
            max_octets=0 if os.getenv("ALINA_CACHE_CARNETS_HEURES") == "0" else 192 << 20)
        # Les fichiers compactés restent ouverts pendant la tranche. Leurs octets sont vérifiés
        # à l'ouverture et à la clôture, sans hacher plusieurs Go pour chaque symbole.
        self._compacts: dict[Path, tuple[BinaryIO, str]] = {}
        #: heures de compactés gardées en mémoire le temps d'une tranche (voir COMPACTE_EN_MEMOIRE_PAR_HEURE_MAX_OCTETS)
        self._heures_compactees: dict[tuple[Path, int], pa.Table] = {}
        #: pour chaque heure gardée : coin -> numéros de ses lignes, dans l'ordre du fichier (un tri stable, une fois)
        self._index_compactes: dict[tuple[Path, int], dict[str, np.ndarray]] = {}
        #: 16/12/2026 : carnets compactés déjà demandés au dépôt privé (une demande par jour et par type, un fil à la fois)
        self._compactes_demandes: set[Path] = set()
        self._verrou_depot = threading.Lock()
        self._refus_compactes: dict[Path, str] = {}

    def instantane_audit(self) -> dict[str, Any]:
        """Capture l'audit cumulatif sans toucher aux caches ou aux lectures ouvertes."""
        return deepcopy(self.audit)

    def audit_depuis(self, instantane: Mapping[str, Any]) -> dict[str, Any]:
        """Retourne l'audit de la tranche depuis un snapshot, sans perdre les totaux globaux."""
        resultat = _difference_audit(self.audit, instantane)
        if not isinstance(resultat, dict):
            raise ValueError("AUDIT_LECTEUR_NON_MONOTONE")
        return resultat

    def _empreinte(self, cle: str, brut: bytes) -> None:
        self._derniere_empreinte_horaire = hashlib.sha256(brut).hexdigest()
        self._empreintes[cle] = self._derniere_empreinte_horaire

    def _ouvrir_compacte(self, chemin: Path) -> BinaryIO:
        if chemin in self._compacts:
            flux, _ = self._compacts[chemin]
            return flux
        manifeste = chemin.with_suffix(".manifeste.json.gz")  # zstd-ok: nom écrit par la compaction, hors coffre
        try:
            with ouvrir_lecture(manifeste, "rt", encoding="utf-8") as source:
                preuve = json.load(source)
            if (preuve.get("palier") != "EXTERNE" or preuve.get("jamais_safe") is not True
                    or type(preuve.get("octets_parquet")) is not int
                    or not isinstance(preuve.get("parquet_sha256"), str)):
                raise ValueError("manifeste externe invalide")
            flux = chemin.open("rb")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise ValueError(f"Manifeste compacté absent ou invalide : {chemin.name}") from exc
        try:
            if os.fstat(flux.fileno()).st_size != preuve["octets_parquet"]:
                raise ValueError(f"Taille du compacté différente du manifeste : {chemin.name}")
            digest = hashlib.file_digest(flux, "sha256").hexdigest()
            if digest != preuve["parquet_sha256"]:
                raise ValueError(f"Empreinte du compacté différente du manifeste : {chemin.name}")
            flux.seek(0)
        except BaseException:
            flux.close()
            raise
        self._compacts[chemin] = (flux, digest)
        return flux

    def prendre_les_empreintes(self) -> dict[str, str]:
        """Clôture les lectures de la tranche et vérifie que les compactés sont restés intacts."""
        try:
            for chemin, (flux, attendu) in self._compacts.items():
                flux.seek(0)
                if hashlib.file_digest(flux, "sha256").hexdigest() != attendu:
                    raise ValueError(f"Compacté modifié pendant la tranche : {chemin.name}")
            empreintes, self._empreintes = self._empreintes, {}
            return empreintes
        except BaseException:
            self._empreintes.clear()
            raise
        finally:
            for flux, _ in self._compacts.values():
                flux.close()
            self._compacts.clear()
            self._heures_compactees.clear()
            self._index_compactes.clear()
            for chemin in self._refus_compactes:
                self._compactes_demandes.discard(chemin)
            self._refus_compactes.clear()

    # ------------------------------------------------------------------ fichiers horaires CryptoHFTData
    @staticmethod
    def _heure_dans_le_jour(heure: int) -> int:
        return (heure * HEURE_MS - int(dt.datetime.fromisoformat(_jour(heure * HEURE_MS) + "T00:00:00+00:00")
                                       .timestamp() * 1000)) // HEURE_MS

    def _heure_du_compacte(self, chemin: Path, h: int) -> pa.Table | None:
        """L'heure `h` d'un PETIT compacté, lue une fois par tranche ; None pour un gros (lecture filtrée par coin)."""
        flux = self._ouvrir_compacte(chemin)
        if os.fstat(flux.fileno()).st_size > COMPACTE_EN_MEMOIRE_PAR_HEURE_MAX_OCTETS:
            return None
        heure_lue = self._heures_compactees.get((chemin, h))
        if heure_lue is None:
            flux.seek(0)
            heure_lue = pq.read_table(flux, filters=[("heure_fichier", "==", h)])
            self._heures_compactees[(chemin, h)] = heure_lue
        return heure_lue

    def _lignes_du_coin(self, chemin: Path, h: int, heure_lue: pa.Table, symbole: str) -> np.ndarray:
        """Numéros (croissants = ordre du fichier) des lignes de l'heure dont le symbole est un des noms du coin : les
        mêmes lignes que `is_in` puis `filter`, sans refaire le filtre à chaque coin (6,4 s par tranche du 10/12)."""
        index = self._index_compactes.get((chemin, h))
        if index is None:
            codes = pc.dictionary_encode(heure_lue.column("symbol").combine_chunks())
            if codes.null_count:
                raise ValueError(f"Compacté {chemin.name} : symbole vide à l'heure {h}")
            valeurs = codes.dictionary.to_pylist()
            numeros = codes.indices.to_numpy(zero_copy_only=False)
            ordre = np.argsort(numeros, kind="stable")
            bornes = np.searchsorted(numeros[ordre], np.arange(len(valeurs) + 1))
            index = {v: ordre[bornes[i]:bornes[i + 1]] for i, v in enumerate(valeurs)}
            self._index_compactes[(chemin, h)] = index
        morceaux = [index[n] for n in sorted({*noms_du_site(symbole), symbole.lower()}) if n in index]
        if not morceaux:
            return np.empty(0, dtype=np.int64)
        return morceaux[0] if len(morceaux) == 1 else np.sort(np.concatenate(morceaux), kind="stable")

    def _absent_du_compacte(self, chemin: Path, heure: int, symbole: str) -> bool:
        """15/12/2026 : vrai si ce coin n'est pas dans ce PETIT compacté à cette heure. `fichier` le demanderait alors au
        site, un par un (33 % d'une tranche du 10/12) ; le préchargement le demande avec les autres. Gros compacté ou
        compacté illisible : réputé présent (comme avant ; `fichier` dira l'erreur s'il y en a une)."""
        try:
            heure_lue = self._heure_du_compacte(chemin, self._heure_dans_le_jour(heure))
            if heure_lue is None:
                return False
            return not len(self._lignes_du_coin(chemin, self._heure_dans_le_jour(heure), heure_lue, symbole))
        except Exception:  # noqa: BLE001 - le préchargement ne retient aucune erreur
            return False

    def _ramener_compacte(self, chemin: Path) -> None:
        """16/12/2026, Florent : « bien sûr brancher le labo à GitHub ». Un carnet compacté retiré du PC revient du dépôt
        PRIVÉ avec son manifeste (index EN_LIGNE_TIERS, empreintes vérifiées) ; sinon, comme avant, le site horaire."""
        with self._verrou_depot:
            if chemin in self._compactes_demandes or chemin.is_file():
                return
            self._compactes_demandes.add(chemin)
            voulus = sorted(x.relative_to(self.racine).as_posix()
                            for x in (chemin, chemin.with_suffix(".manifeste.json.gz")))  # zstd-ok: nom de la compaction
            bilan = CEL.ramener(self.racine, voulus, index=CEL.INDEX_TIERS)
            # On peut relire l'original du fournisseur. Si lui aussi manque, on garde le motif
            # du refus : une panne du dépôt ne devient jamais une heure sans données.
            if bilan.get("refuses") and not chemin.is_file():
                self._refus_compactes[chemin] = str(bilan["refuses"][:1])

    def _depuis_le_compacte(self, type_: str, heure: int, symbole: str) -> pa.Table | None:
        chemin = self.racine / COMPACTE / type_ / f"{_jour(heure * HEURE_MS)}.parquet"
        if not chemin.is_file():
            self._ramener_compacte(chemin)
        if not chemin.is_file():
            return None
        h = self._heure_dans_le_jour(heure)
        noms = sorted({*noms_du_site(symbole), symbole.lower()})          # KPEPE = kPEPE, XYZ:TSLA = xyz:TSLA
        heure_lue = self._heure_du_compacte(chemin, int(h))
        if heure_lue is not None:
            # mêmes lignes, même ordre que la lecture filtrée sur les deux colonnes (numéros croissants = ordre du fichier)
            t = heure_lue.take(pa.array(self._lignes_du_coin(chemin, int(h), heure_lue, symbole), pa.int64()))
        else:
            flux = self._compacts[chemin][0]
            flux.seek(0)
            t = pq.read_table(flux, filters=[("symbol", "in", noms), ("heure_fichier", "==", int(h))])
        self._empreintes[f"cryptohftdata_compacte/{type_}/{chemin.name}"] = self._compacts[chemin][1]
        return t if t.num_rows else None

    def _emplacement(self, type_: str, heure: int, symbole: str) -> tuple[Path, Path, Path, str, float]:
        """(dossier, fichier du cache, témoin « introuvable », clé d'empreinte, instant où l'heure est réputée publiée)."""
        jour = _jour(heure * HEURE_MS)
        hh = (heure * HEURE_MS // 1000 % 86_400) // 3_600
        dossier = self.racine / CACHE / type_ / jour / f"{hh:02d}"
        # Le cache est rangé sous le nom HYPERLIQUID du coin (Windows ne distingue pas KPEPE de kPEPE). Le témoin
        # « introuvable » dit : absent du site sous TOUS ses noms. (L'ancien témoin « .absent », posé après un seul
        # nom essayé, n'est plus lu.)
        chemin = dossier / f"{_nom_local(symbole)}.parquet"
        cle = f"cryptohftdata/{type_}/{jour}/{hh:02d}/{_nom_local(symbole)}"
        return dossier, chemin, chemin.with_suffix(".introuvable"), cle, (heure + 1) * HEURE_MS / 1000 + PUBLICATION_MAX_S

    def _temoin_cru(self, absent: Path, publiable_s: float) -> bool:
        return absent.is_file() and absent.stat().st_mtime >= publiable_s     # un témoin posé trop tôt n'est pas cru

    def _du_site(self, type_: str, heure: int, symbole: str) -> tuple[str, bytes | None, pa.Table | None]:
        """Le réseau seul, sans rien compter : (« telecharge », octets, table), (« absent », …) ou (« pas_publie », …).
        Écrit le cache (fichier relu AVANT d'être gardé) ou le témoin « introuvable », comme toujours."""
        dossier, chemin, absent, _cle, publiable_s = self._emplacement(type_, heure, symbole)
        jour = _jour(heure * HEURE_MS)
        hh = (heure * HEURE_MS // 1000 % 86_400) // 3_600
        brut = None
        for nom in noms_du_site(symbole):
            brut = self.lire_chd(f"{MARCHE}/{jour}/{hh:02d}/{nom}_{type_}.parquet")
            if self.pause_s:
                self.dormir(self.pause_s)
            if brut is not None:
                break
        if brut is None and self.horloge() < publiable_s:
            return "pas_publie", None, None
        dossier.mkdir(parents=True, exist_ok=True)
        if brut is None:
            absent.write_text(f"le site n'a pas ce fichier horaire (noms essayés : {', '.join(noms_du_site(symbole))})\n",
                              encoding="utf-8")
            return "absent", None, None
        t = pq.read_table(io.BytesIO(brut))           # un contenu illisible lève ici : rien n'est écrit
        # 15/12/2026 (contre-audit C de Grok Bot, n° 4) : un « .tmp » PROPRE à ce programme et à ce fil. Deux écrivains
        # du même fichier (heure de bord de deux tranches, kPEPE/KPEPE que Windows confond) n'écrivent plus le même.
        tmp = chemin.with_name(f"{chemin.stem}.{os.getpid()}-{threading.get_ident()}.tmp")
        try:
            tmp.write_bytes(brut)
            os.replace(tmp, chemin)
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
        return "telecharge", brut, t

    def fichier(self, type_: str, heure: int, symbole: str) -> pa.Table | None:
        """Le fichier horaire (heure = ms // 3 600 000) de ce symbole, ou None si le site ne l'a pas."""
        t = self._depuis_le_compacte(type_, heure, symbole)
        if t is not None:
            self.audit["fichiers"]["compacte"] += 1
            return t
        compacte = self.racine / COMPACTE / type_ / f"{_jour(heure * HEURE_MS)}.parquet"
        refus = self._refus_compactes.get(compacte)

        def confirmer_absence() -> None:
            if refus is not None:
                raise SourceTelechargeeEnAttente(
                    f"{type_} {_jour(heure * HEURE_MS)} heure {self._heure_dans_le_jour(heure):02d} "
                    f"{symbole} : dépôt privé non restauré et CryptoHFTData indisponible : {refus}")

        _dossier, chemin, absent, cle, publiable_s = self._emplacement(type_, heure, symbole)
        pret = self._prets.pop((type_, heure, symbole), None)
        if pret == "telecharge":                       # pré-téléchargé : relu du cache, compté comme téléchargé
            try:
                brut = chemin.read_bytes()
            except FileNotFoundError:                  # n° 3 (Grok) : retiré entre-temps : redemandé plus bas, un par un
                pret = None
            else:
                t = pq.read_table(io.BytesIO(brut))
                self._empreinte(cle, brut)
                self.audit["fichiers"]["telecharges"] += 1
                return t
        if pret is not None:
            confirmer_absence()
            self.audit["fichiers"]["absents" if pret == "absent" else "pas_encore_publies"] += 1
            return None
        if chemin.is_file():
            self.audit["fichiers"]["cache"] += 1
            brut = chemin.read_bytes()
            self._empreinte(cle, brut)
            return pq.read_table(io.BytesIO(brut))
        if self._temoin_cru(absent, publiable_s):
            confirmer_absence()
            self.audit["fichiers"]["absents"] += 1
            return None
        if self.lire_chd is None:
            confirmer_absence()
            raise RuntimeError(f"{type_} {_jour(heure * HEURE_MS)} {symbole} : absent du disque et aucun lecteur réseau fourni")
        etat, brut, t = self._du_site(type_, heure, symbole)
        if etat == "pas_publie":
            confirmer_absence()
            self.audit["fichiers"]["pas_encore_publies"] += 1
            return None
        if etat == "absent":
            confirmer_absence()
            self.audit["fichiers"]["absents"] += 1
            return None
        self._empreinte(cle, brut)
        self.audit["fichiers"]["telecharges"] += 1
        return t

    def _dire(self, etape: str, fait: int, total: int, debut: float, *, force: bool = False,
              unite: str = "fichiers") -> None:
        if self.progres is None:
            return
        maintenant = time.monotonic()
        if not force and maintenant - self._dit_a < 2.0:
            return
        self._dit_a = maintenant
        duree = max(maintenant - debut, 1e-6)
        avancement = {"etape": etape, "fait": fait, "total": total, "debit_s": round(fait / duree, 1),
                      "paralleles": self.paralleles}
        if unite != "fichiers":
            avancement["unite"] = unite
            avancement["duree_s"] = duree
        self.progres(avancement)

    def precharger(self, demandes: Iterable[tuple[str, int, str]], *, etape: str) -> None:
        """15/12/2026 : demande EN PARALLÈLE les fichiers horaires qui ne sont ni compactés, ni en cache, ni introuvables
        (témoin cru). Chaque résultat est rendu ensuite par `fichier`, une par une, avec les mêmes comptes. Une erreur ici
        n'est pas retenue : `fichier` refait la demande seul, et lève comme avant si elle dure. Rien avec un seul fil.

        Contre-audit C de Grok Bot (15/12/2026) : les verdicts ne valent que pour l'étape qui suit (n° 2, vidés ici) ; un
        fichier préchargé disparu est redemandé (n° 3). Un « pas encore publié » est rendu tel quel À CETTE étape (n° 1) :
        comme un par un, c'est l'état du site à un instant, quelques secondes plus tôt ; le redemander coûterait une
        demande de plus, une par une, pour chaque fichier récent absent du site."""
        self._prets.clear()
        if self.paralleles <= 1 or self.lire_chd is None:
            return
        a_faire = []
        for type_, heure, symbole in dict.fromkeys(demandes):
            compacte = self.racine / COMPACTE / type_ / f"{_jour(heure * HEURE_MS)}.parquet"
            if not compacte.is_file():
                self._ramener_compacte(compacte)
            if compacte.is_file() and not self._absent_du_compacte(compacte, heure, symbole):
                continue
            _dossier, chemin, absent, _cle, publiable_s = self._emplacement(type_, heure, symbole)
            if chemin.is_file() or self._temoin_cru(absent, publiable_s) or (type_, heure, symbole) in self._prets:
                continue
            a_faire.append((type_, heure, symbole))
        debut, fait = time.monotonic(), 0
        if not a_faire:
            return
        self._dire(etape, 0, len(a_faire), debut, force=True)
        # 16/12/2026 13:10 : chaque tâche gardait (statut, OCTETS, TABLE décodée) jusqu'à la fin de l'étape, soit 2 270
        # fichiers horaires en mémoire à la fois : 14,6 Go en 70 s, le garde a suspendu le calcul (labo figé six heures).
        # Seul le statut sert (`fichier` relit le cache) : le reste est libéré dès que le fil a fini.
        def statut(type_: str, heure: int, symbole: str) -> str:
            return self._du_site(type_, heure, symbole)[0]

        with ThreadPoolExecutor(max_workers=min(self.paralleles, len(a_faire)),
                                thread_name_prefix="prechargement") as fils:
            futurs = {fils.submit(statut, *d): d for d in a_faire}
            for futur in as_completed(futurs):
                fait += 1
                with contextlib.suppress(Exception):     # erreur passagère : `fichier` refera la demande seul
                    self._prets[futurs[futur]] = futur.result()
                self._dire(etape, fait, len(a_faire), debut)
        self._dire(etape, fait, len(a_faire), debut, force=True)

    # ------------------------------------------------------------------ fills
    def _fills_du_jour(self, jour: str, debut_ms: int, fin_ms: int) -> list[dict[str, Any]]:
        base = f"{jour}.parquet"
        if self.catalogue_sqd_fige is not None:          # 17/12/2026 : la photo du corpus, jamais le vivant
            catalogue = self.catalogue_sqd_fige
        else:
            manifeste = self.racine / MANIFESTE_SQD
            if not manifeste.is_file():
                CEL.ramener(self.racine, [MANIFESTE_SQD.as_posix()], index=CEL.INDEX_TIERS)
            try:
                catalogue = lire_catalogue_sqd(self.racine)
            except FileNotFoundError as exc:
                if (self.racine / SQD / base).is_file():
                    raise ValueError(f"Manifeste SQD absent ou invalide pour {jour}") from exc
                self.audit["jours_sans_fills"].append(jour)
                return []
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise ValueError(f"Manifeste SQD absent ou invalide pour {jour}") from exc
        preuves = fichiers_sqd_du_jour(catalogue, jour)
        if base not in preuves:
            if (self.racine / SQD / base).is_file():
                raise ValueError(f"Taille ou statut SQD non validé pour {jour}")
            self.audit["jours_sans_fills"].append(jour)
            return []
        chemins = [self.racine / SQD / nom for nom in preuves]
        manquants = [p.relative_to(self.racine).as_posix() for p in chemins if not p.is_file()]
        bilan = CEL.ramener(self.racine, manquants, index=CEL.INDEX_TIERS) if manquants else {}
        for chemin in chemins:
            if not chemin.is_file() and self.restaurer_sqd is not None:
                self.restaurer_sqd(chemin.stem)
            if not chemin.is_file():
                raise SourceTelechargeeEnAttente(
                    f"Fichier SQD {chemin.name} non restauré par le dépôt privé ni le portail : "
                    f"{bilan.get('refuses', [])[:1]}")
        uniques = {}
        for chemin in chemins:
            for fill in self._lire_fichier_sqd(chemin, preuves[chemin.name], debut_ms, fin_ms):
                cle = (fill.get("block_number"), fill.get("fillIndex"))
                if not all(type(x) is int for x in cle):
                    raise ValueError(f"identité bloc/fill SQD invalide dans {chemin.name}")
                if cle in uniques and uniques[cle] != fill:
                    raise ValueError(f"fill SQD contradictoire {cle} dans {chemin.name}")
                uniques[cle] = fill
        return list(uniques.values())

    def _lire_fichier_sqd(self, chemin: Path, preuve: Mapping[str, Any],
                         debut_ms: int, fin_ms: int) -> list[dict[str, Any]]:
        # Groupes de lignes de la fenêtre seulement, mais vérification du fichier entier.
        if type(preuve.get("octets")) is not int:
            raise ValueError(f"Taille SQD non validée pour {chemin.name}")
        # Le hachage et la lecture utilisent le même fichier ouvert, même si le chemin est remplacé.
        with chemin.open("rb") as flux:
            if os.fstat(flux.fileno()).st_size != preuve["octets"]:
                raise ValueError(f"Taille SQD différente du manifeste pour {chemin.name}")
            digest = hashlib.file_digest(flux, "sha256").hexdigest()
            if digest != preuve.get("sha256"):
                raise ValueError(f"Empreinte SQD différente du manifeste pour {chemin.name}")
            self._empreintes[f"sqd/{chemin.name}"] = digest
            flux.seek(0)
            typ = pq.read_schema(flux).field("time").type
            flux.seek(0)
            t = pq.read_table(flux, filters=[("time", ">=", pa.scalar(debut_ms, typ)),
                                             ("time", "<=", pa.scalar(fin_ms, typ))])
        if not self.vaults or not t.num_rows:
            return []
        garde = pc.is_in(pc.utf8_lower(t.column("user")), value_set=pa.array(sorted(self.vaults)))
        t = t.filter(garde)
        ms = pc.cast(t.column("time"), pa.int64())
        t = t.filter(pc.and_(pc.greater_equal(ms, debut_ms), pc.less_equal(ms, fin_ms)))
        return _en_fills(t)                            # tâche A (Grok) : mêmes lignes de fill, 3× plus vite

    def _receptions(self, fills: Sequence[Mapping[str, Any]]) -> dict[int, tuple[str, int, int]]:
        voulues: set[tuple[str, int]] = set()
        for f in fills:
            coin, ts = str(f.get("coin") or ""), TL._ms(f.get("time"))
            if not coin or "@" in coin or ts is None:
                continue
            voulues.add((coin, _heure(ts)))
            if ts >= (_heure(ts) + 1) * HEURE_MS - BORD_D_HEURE_MS:
                voulues.add((coin, _heure(ts) + 1))
        trades: dict[int, tuple[str, int, int]] = {}
        tids, lot = _tids_entiers(fills), []                                         # tâche B (Grok)
        ordre = sorted(voulues, key=lambda x: (x[1], x[0]))
        self.precharger((("trades", heure, coin) for coin, heure in ordre), etape="trades")
        debut = time.monotonic()
        for rang, (coin, heure) in enumerate(ordre, start=1):
            t = self.fichier("trades", heure, coin)
            if self.paralleles <= 1:
                self._dire("trades", rang, len(ordre), debut, force=rang == len(ordre))
            if t is None:
                continue
            # Un cache ou un fichier distant mal étiqueté ne prouve aucune réception de ce symbole.
            symboles = pc.unique(t.column("symbol")).to_pylist()
            if any(not isinstance(s, str) or s.casefold() != coin.casefold() for s in symboles):
                raise ValueError(f"Fichier de trades : symbole incompatible avec {coin!r}")
            # tâche B (Grok) : le contrôle du symbole ci-dessus reste sur la table ENTIÈRE ; seules les lignes des tid
            # des fills sont ensuite gardées, un lot de fichiers à la fois, dans le même ordre (même règle de choix).
            lot.append((coin, t))
            if len(lot) >= LOT_DE_FICHIERS:
                _retenir(trades, lot, tids)
                lot = []
        _retenir(trades, lot, tids)
        return trades

    def lignes_fills(self, debut_ms: int, fin_ms: int) -> Iterator[dict[str, Any]]:
        """Les fills des leaders de [debut_ms, fin_ms] (bornes incluses), au format `fills_forward`, triés."""
        fills: list[dict[str, Any]] = []
        jour = _jour(debut_ms)
        while jour <= _jour(fin_ms):
            fills.extend(self._fills_du_jour(jour, debut_ms, fin_ms))
            jour = (dt.date.fromisoformat(jour) + dt.timedelta(days=1)).isoformat()
        trades = self._receptions(fills)
        rendus = []
        for f in fills:
            ligne, motif = TL.ligne_de_fill(f, trades)
            coin = str(f.get("coin") or "?")
            if ligne is None:
                self.audit["fills"][motif] = self.audit["fills"].get(motif, 0) + 1
                # 15/12/2026 (contre-audit de Grok Bot, n° 5) : écarter n'est neutre que si c'est au hasard ; la
                # répartition par coin et par vault permet de le vérifier.
                for cle, nom in (("fills_ecartes_par_coin", coin), ("fills_ecartes_par_vault", str(f.get("user") or "?").lower())):
                    par = self.audit[cle].setdefault(nom, {})
                    par[motif] = par.get(motif, 0) + 1
                continue
            self.audit["fills_rendus_par_coin"][coin] = self.audit["fills_rendus_par_coin"].get(coin, 0) + 1
            rendus.append(ligne)
        rendus.sort(key=lambda x: (x["ts_ms"], x.get("sqd_bloc") or 0, x.get("sqd_fill_index") or 0))
        self.audit["fills_rendus"] += len(rendus)
        yield from rendus

    # ------------------------------------------------------------------ carnets
    def heures_de_carnets(self, debut_ms: int, fin_ms: int, instants: Sequence[int] | None) -> list[int]:
        if instants is None:
            return list(range(_heure(debut_ms), _heure(fin_ms) + 1))
        heures: set[int] = set()
        for s in instants:
            a, b = int(s) - AVANT_SIGNAL_MS, int(s) + APRES_SIGNAL_MS
            heures.update(range(_heure(a), _heure(b) + 1))
        return sorted(heures)

    def lignes_carnets(self, coins: Sequence[str], debut_ms: int, fin_ms: int, *,
                       instants_par_coin: Mapping[str, Sequence[int]] | None = None) -> Iterator[dict[str, Any]]:
        """Les carnets reconstruits de ces coins, seulement aux heures utiles ; triés par coin puis par instant."""
        self.precharger((("orderbook", h, coin) for coin in sorted(set(coins))
                         for h in (self.heures_de_carnets(debut_ms, fin_ms, None if instants_par_coin is None
                                                          else list(instants_par_coin.get(coin) or ()))
                                   if instants_par_coin is None or instants_par_coin.get(coin) else ())),
                        etape="carnets")
        marches = sorted(set(coins))
        debut = time.monotonic()
        self._dire("reconstruction des carnets", 0, len(marches), debut, force=True, unite="marchés")
        for rang, coin in enumerate(marches, start=1):
            instants = None if instants_par_coin is None else list(instants_par_coin.get(coin) or ())
            if instants is not None and not instants:
                self._dire("reconstruction des carnets", rang, len(marches), debut,
                           force=rang == len(marches), unite="marchés")
                continue
            fichiers = []
            colonnes = ["received_time", "event_time", "symbol", "side", "price", "quantity"]
            for h in self.heures_de_carnets(debut_ms, fin_ms, instants):
                self._derniere_empreinte_horaire = None
                t = self.fichier("orderbook", h, coin)
                if t is not None:
                    fichiers.append((self._derniere_empreinte_horaire, t.select(colonnes)))
            if not fichiers:
                self._dire("reconstruction des carnets", rang, len(marches), debut,
                           force=rang == len(marches), unite="marchés")
                continue
            carnets, audit = self._cache_carnets_horaires.reconstruire(fichiers, coin=coin)
            self.audit["carnets"]["coins"] += 1
            self.audit["carnets"]["rendus"] += len(carnets)
            self.audit["carnets"]["doublons"] += audit["doublons"]
            for motif, n in audit["ecartes"].items():
                self.audit["carnets"]["ecartes"][motif] = self.audit["carnets"]["ecartes"].get(motif, 0) + n
            yield from carnets
            self._dire("reconstruction des carnets", rang, len(marches), debut,
                       force=rang == len(marches), unite="marchés")


__all__ = ["CACHE", "LecteurTelechargements", "SQD"]
