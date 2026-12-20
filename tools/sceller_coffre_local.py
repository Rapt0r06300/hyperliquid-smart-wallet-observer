#!/usr/bin/env python3
"""Scelle les données LOCALES certifiées dans le coffre-fort « données certifiées ».

Portail LOCAL du coffre (tier=LOCAL). Fait transiter chaque flux par le module
``hl_observer.datasets.coffre_certifie`` : seuls les enregistrements **replayables
+ backtestables** (bruts, réparés ou salvagés) sont déposés ; le reste va en
**quarantaine** (avec raison). Rien n'est supprimé en silence.

Modes :
- (défaut)  : scelle les flux connus de ``runtime/data`` (collecte courante).
- ``--tout`` : scanne les zones de collecte et les autres zones admissibles ; les grands
  magasins (SAFE, restauration, ticks, coffre) gardent leurs reçus distincts.
- ``--recensement`` : publie la couverture des zones parcourues et la liste des
  magasins dont l'exhaustivité physique reste à prouver.

Sorties (sous ``runtime/coffre_certifie/``) :
- ``local/shards/<famille>/<batch>__<source>.jsonl.gz`` — enregistrements certifiés.
- ``local/manifests/<batch>.json`` — certificat du lot (SHA-256, comptes, fenêtres,
  histogramme coin/jour, tier=LOCAL, reconciliation_status=LOCAL_UNRECONCILED).
- ``quarantine/<batch>/<famille>.jsonl`` — rejets + raison.
- ``LOCAL_INDEX.json`` / ``COFFRE_INDEX.json`` — catalogues (le labo les lit).
- ``CERTIF_JOURNAL.jsonl`` + ``runtime/logs/coffre_certifie/certif_<ts>.log`` — logs.

LECTURE SEULE / PAPER : aucun réseau. Fail-closed : on ne vide jamais un brut sans
avoir vérifié le SHA de la copie scellée (option ``--reset-affichage``).
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import fnmatch
import gzip
import hashlib
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from hl_observer.datasets import coffre_en_ligne
from hl_observer.datasets.estimation_reste import EstimateurReste
from hl_observer.datasets.flux_compresse import SUFFIXES_RUBANS, lister_rubans, ouvrir_lecture
from hl_observer.ops import remplacement_patient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hl_observer.datasets.coffre_certifie import (  # noqa: E402
    FAMILLE_BBO,
    FAMILLE_BOOK_L2,
    FAMILLE_FILLS_BACKFILL,
    FAMILLE_FILLS_FORWARD,
    FAMILLE_POSITION,
    FAMILLE_TRADES,
    FAMILLE_VENUE,
    ORIGINE_EXTERNE,
    PASS,
    PREFIXE_SOURCE_EXTERNE,
    QUARANTAINE,
    REPARE,
    StatsCertif,
    certifier_record,
    detecter_famille,
    identite,
    motif_non_certifie,
    nouvellement_accepte,
    rattrapage_par_identite,
    sniffer_famille,
    version_certificateur,
)
from hl_observer.datasets.empreintes_compactes import EnsembleDEntiers, EnsembleDIdentites  # noqa: E402
from hl_observer.datasets.identites_bornees import (  # noqa: E402
    PREFIXE_DOSSIER,
    IdentitesBornees,
    retirer_les_restes,
)
from hl_observer.ops import verrou_pid  # noqa: E402
from hl_observer.ops.budget_ram import memoire_disponible_octets  # noqa: E402

COFFRE_RELDIR = Path("runtime") / "coffre_certifie"
#: VERROU DU SCELLEUR. Il protège deux lancements manuels simultanés et les appels bornés
#: explicites. La certification périodique a été retirée ; les collecteurs ne déclenchent plus
#: le scelleur. Deux scellages concurrents écriraient le MEME
#: SOURCES_TRAITEES.json, et le dernier a ecrire efface les decalages d'octets de l'autre. La
#: donnee survit, le registre de ce qui est scelle non — et c'est lui qui dit au labo ce qu'il
#: peut lire.
VERROU_RELPATH = Path("runtime") / "data" / "coffre_certificateur.lock"
#: Dossiers où les collecteurs écrivent leurs rubans. Le second (microstructure Hyperliquid :
#: BBO dense, carnets L2, transactions) n'était jamais visité : 1,4 Go restaient hors coffre.
DOSSIERS_COLLECTE = (
    Path("runtime") / "data",
    Path("runtime") / "research_lab" / "data",   # microstructure Hyperliquid
    Path("runtime") / "history",                 # bougies de backfill
    # 8/12/2026 : TWAP et contexte du comptant, sous-dossiers jamais visités (31 760 TWAP hors coffre). Lus SUR PLACE :
    # le collecteur des TWAP relit son fichier, rien ici ne le déplace ni ne le compresse.
    Path("runtime") / "research_lab" / "data" / "twap",
    Path("runtime") / "research_lab" / "data" / "spot_ctx",
    # 9/12/2026 : carte des liquidations, versée en ajout seul par l'enregistreur ; scellée SUR PLACE.
    Path("runtime") / "research_lab" / "data" / "liquidations",
)
LOG_RELDIR = Path("runtime") / "logs" / "coffre_certifie"

#: LA MÉMOIRE DES DEUX LISTES ANTI-DOUBLONS DU PASSAGE (3/12/2026).
#: Après douze heures de passage, le certificateur occupait 25,4 Go : machine à 0,6 Go libres, labo en pause, collecteurs
#: menacés. Son journal donne le compte (214,9 millions de lignes gardées) :
#:   * ≈ 22 Go — 310 millions d'empreintes de CONTENU (« déjà au coffre à l'octet ») dans un `set` Python, 70 à 106
#:     octets chacune. Elles tiennent désormais en 8 octets (`EnsembleDEntiers`), et la liste repart de zéro au-delà de
#:     `CONTENUS_MAX` : celles de la période du fichier en cours sont alors relues au coffre, donc rien n'est oublié ;
#:   * 3,2 Go — les IDENTITÉS de toutes les lignes du passage, dans un seul ensemble jamais vidé, doublé à chaque
#:     fusion. Elles vivent désormais dans `IdentitesBornees` : mêmes réponses, mais seules les tranches (une famille
#:     et une heure, ou un jour) qui servent restent en mémoire ; les autres attendent dans des fichiers de travail,
#:     retirés à la fin du passage. Le budget peut être dépassé du poids des trois tranches les plus récentes.
#: « Adapte-toi toujours à ma RAM » : le budget des identités est recalculé à chaque fichier d'après la mémoire libre.
TRAVAIL_RELDIR = Path("runtime") / "tmp_certificateur"
MEMOIRE_IDENTITES_MAX = 1536 * 1024 * 1024       # jamais plus, même sur une machine à l'aise
MEMOIRE_IDENTITES_MIN = 128 * 1024 * 1024        # jamais moins : en dessous, chaque fichier relirait le disque
MEMOIRE_A_LAISSER_LIBRE = 6 * 1024 ** 3          # aux collecteurs et au labo (son garde reprend à 5,2 Go libres)
CONTENUS_MAX = 24_000_000                        # empreintes de contenu gardées (≈ 190 Mo) avant de repartir de zéro
MEMOIRE_DITE_TOUS_LES = 100                      # la fenêtre dit ce que les deux listes occupent, tous les N fichiers
LOCAL_INDEX_CHECKPOINT_EVERY = 4                 # borne la visibilité et l'écriture amplifiée du catalogue LOCAL


def budget_des_identites(disponible: int, pris: int, *, plafond: int | None = None, plancher: int | None = None,
                         reserve: int | None = None) -> int:
    """Octets que les identités du passage peuvent occuper MAINTENANT.

    ``disponible`` : mémoire libre de la machine ; ``pris`` : ce que les identités occupent déjà. Elles ne prennent que
    ce qui dépasse la réserve à laisser aux autres, et RENDENT ce qu'elles tiennent quand la machine se resserre —
    sans descendre sous le plancher ni dépasser le plafond.
    """
    plafond = MEMOIRE_IDENTITES_MAX if plafond is None else plafond
    plancher = MEMOIRE_IDENTITES_MIN if plancher is None else plancher
    reserve = MEMOIRE_A_LAISSER_LIBRE if reserve is None else reserve
    return max(int(plancher), min(int(plafond), int(pris) + int(disponible) - int(reserve)))


def _borner_les_contenus(contenus: Any, shards_charges: set, *, plafond: int) -> int:
    """Au-delà de ``plafond`` empreintes, la liste des contenus du coffre repart de zéro ; rend le nombre libéré.

    Les shards déjà chargés sont oubliés AVEC elle : le préchargement qui suit relit ceux de la période du fichier en
    cours. Les garder marqués « chargés » ferait croire que leurs lignes sont connues alors qu'elles viennent de partir.
    """
    nombre = len(contenus)
    if nombre <= plafond:
        return 0
    contenus.clear()
    shards_charges.clear()
    return nombre

# Flux de sortie « vivants » remis à zéro après scellage (option --reset-affichage).
FLUX_VIVANTS = (
    "vault_fills_poll.jsonl", "vault_fills_live.jsonl",
    "copy_vault_l2_tape.jsonl", "bbo_tape.jsonl", "vault_snapshots.jsonl",
    "copy_vault_trades_lane.jsonl", "copy_vault_candle_lane.jsonl",
    "hl_allmids_tape.jsonl", "asset_ctx_tape.jsonl",
    "liquidations_confirmees.jsonl", "overshoots_liquidation.jsonl",
    "carnet_venues.jsonl", "dispersion_venues.jsonl", "explorer_tx_tape.jsonl",
)
# Dossiers jamais descendus par --tout. On exclut : le VCS/éditeurs/caches, les
# stores canoniques déjà SAFE ou volumineux (gérés par référence), et tout le
# bruit non-données (logs, rapports, recherche, archives, dépôts clonés…).
# Sans ça, os.walk plonge dans des arbres gigantesques (ex. runtime/research_lab/
# github_repos) et le scan semble « bloqué ».
_EXCLUS = {
    # VCS / éditeurs / caches
    ".git", ".github", ".idea", ".vscode", ".claude", ".agents", ".codex",
    "__pycache__", ".venv", "venv", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".tox", "node_modules",
    # stores canoniques / déjà SAFE / volumineux (référencés, pas re-certifiés)
    "catalog", "datasets", "recovery", "coffre_certifie",
    "dist", "build", "wheelhouse", "portable-build", "portable_runtime",
    # bruit non-données : logs, rapports, recherche, archives, clones…
    "logs", "locks", "rapports", "Rapports en continu", "reports",
    "research", "research_lab", "github_repos_v24", "codex_experiments",
    "codex_research", "scenarios", "replay", "history", "archive", "archives",
    "EVIDENCE", "audit", "clone_payload", "docs", "tests", "outils de test",
    "src", "tools", "hyper_smart_observer", "agent_efficiency", "heartbeats",
    # 5/12/2026 — magasin de ticks natifs des autres bourses (plus d'un million de shards, ~17 000 fichiers par paire
    # et par canal) : vérifié EN PLACE par `_verifier_magasin_ticks`, jamais scellé par ce scan (aucune trace dans
    # SOURCES_TRAITEES.json). Le parcourir coûtait ~10 min par passage pour un résultat identique
    # (tests/test_scan_sans_magasin_de_ticks.py).
    "market_ticks",
}
#: garde-fou dur contre un arbre pathologique : au-delà, on arrête le scan.
_MAX_DOSSIERS_SCAN = 60_000
#: on ne RENIFLE (ouvre pour deviner la famille) que les fichiers assez gros : les
#: vrais flux de donnees font des Mo, les recus/metadonnees font des Ko. Les flux
#: au NOM connu restent reconnus quelle que soit leur taille. Evite des milliers
#: d'ouvertures inutiles (ex. les ~19 000 petits .jsonl de runtime/data).
_TAILLE_MIN_SNIFF = 64 * 1024  # 64 Ko

#: VITESSE — niveau de compression des shards. `gzip.open` par défaut utilise 9, le plus LENT.
#: Mesuré le 19/11/2026 sur un ruban réel de 162 Mo décompressés : niveau 9 = 1,54 s pour 17,2 Mo ;
#: niveau 6 = 1,12 s pour 16,5 Mo (donc PLUS RAPIDE *et* PLUS PETIT — 9 n'a aucun avantage ici) ;
#: niveau 4 = 0,88 s / 17,4 Mo ; niveau 1 = 0,33 s / 28,0 Mo (très rapide mais +63 % de disque).
#: La compression ne change QUE les octets du shard, jamais son contenu décompressé : aucun
#: enregistrement n'est perdu ni modifié, et le `shard_sha256` de chaque shard reste enregistré
#: dans l'index. Les shards DÉJÀ déposés sont immuables et ne sont jamais réécrits.
#: Réglable sans toucher au code : COFFRE_GZIP_NIVEAU=1 pour privilégier la vitesse.
def _niveau_gzip(defaut: int = 6) -> int:
    try:
        v = int(os.environ.get("COFFRE_GZIP_NIVEAU", "") or defaut)
    except (TypeError, ValueError):
        return defaut
    return v if 1 <= v <= 9 else defaut


NIVEAU_GZIP = _niveau_gzip()

#: VITESSE + TAILLE — séparateurs compacts pour la sérialisation des enregistrements scellés.
#: `json.dumps` par défaut écrit « , » et « : » (avec espaces) : des octets inutiles sur des
#: centaines de millions de lignes. Le JSON produit est strictement équivalent à la relecture.
_SEPARATEURS_COMPACTS = (",", ":")

#: VITESSE — JSON rapide OPTIONNEL. Mesuré le 19/11/2026 : `json.loads` et `json.dumps` pèsent
#: à eux deux ~48 % du temps de certification (0,68 s + 0,68 s pour 81 Mo). `orjson` les fait
#: typiquement 3 à 6 fois plus vite. Il est DÉJÀ traité comme optionnel ailleurs dans le projet
#: (`LANCER_COLLECTEURS.cmd` retente son contrôle de dépendances sans lui).
#: ABSENT = comportement d'avant, à l'octet près. Aucune dépendance n'est imposée.
try:                                   # pragma: no cover - dépend de l'environnement
    import orjson as _orjson
except ImportError:                    # pragma: no cover
    _orjson = None

JSON_RAPIDE = _orjson is not None


def _charger_json(texte: str):
    """Parse une ligne JSON. Lève ValueError sur entrée invalide (comme `json.loads`).

    `orjson.JSONDecodeError` dérive de `ValueError` : les appelants qui attrapent
    `(ValueError, UnicodeError)` gardent exactement le même comportement.
    """
    if _orjson is not None:
        return _orjson.loads(texte)
    return json.loads(texte)


#: ÉCRITURE : la bibliothèque standard est le DÉFAUT, volontairement.
#: Mesuré le 19/11/2026 sur 120 000 enregistrements réels (6 familles) : `orjson` et la lib
#: standard donnent un contenu identique à 100,000 % après relecture, mais seulement 71,2 %
#: d'octets identiques — les flottants n'ont pas la même représentation (les deux sont exactes
#: au retour). Or un shard est identifié par son SHA : laisser l'écriture dépendre d'une
#: bibliothèque OPTIONNELLE rendrait les octets du coffre dépendants de l'environnement, dans un
#: système bâti sur des reçus cryptographiques. Le déterminisme passe donc avant ces ~24 %.
#: Opt-in explicite pour qui privilégie la vitesse : COFFRE_JSON_ECRITURE_RAPIDE=1.
_ECRITURE_RAPIDE = (
    _orjson is not None
    and os.environ.get("COFFRE_JSON_ECRITURE_RAPIDE", "").strip() in {"1", "true", "oui", "on"}
)


def _ecrire_json(obj) -> str:
    """Sérialise un enregistrement scellé en JSON compact UTF-8 non échappé.

    Par défaut : bibliothèque standard, pour des octets de shard REPRODUCTIBLES quelle que
    soit la présence d'`orjson`. Sous `COFFRE_JSON_ECRITURE_RAPIDE=1`, `orjson` est utilisé
    (contenu identique, octets éventuellement différents sur les flottants), avec repli
    standard pour tout objet qu'il refuse : un type inattendu ne doit JAMAIS faire perdre
    un enregistrement.
    """
    if _ECRITURE_RAPIDE:
        try:
            return _orjson.dumps(obj).decode("utf-8")
        except TypeError:
            pass
    return json.dumps(obj, ensure_ascii=False, separators=_SEPARATEURS_COMPACTS)


def _dossier_ignore(nom: str) -> bool:
    """Dossiers ignorés en plus de ``_EXCLUS`` : venvs et dossiers temporaires."""
    bas = nom.lower()
    return (
        "venv" in bas
        or bas.startswith(("cvprobe", "tmp", "pytest-", "pytest_tmp", ".tmp"))
    )


def _horodate() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _fmt_duree(secondes: float) -> str:
    secondes = max(0, int(secondes))
    h, reste = divmod(secondes, 3600)
    m, s = divmod(reste, 60)
    if h:
        return f"{h:d}h{m:02d}m{s:02d}s"
    if m:
        return f"{m:d}m{s:02d}s"
    return f"{s:d}s"


def _jour_utc(ts_ms: int | None) -> str:
    if not ts_ms:
        return "0000-00-00"
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


def _ts_primaire(record: dict[str, Any], famille: str) -> int | None:
    """L'horloge qui DATE une ligne de cette famille, pour l'histogramme de jours de l'index.

    16/11/2026 — DEFAUT MESURE PAR LA MATRICE DU COFFRE. Le repli `record.get("ts_ms")` ne
    convenait pas a deux familles qui ne portent PAS ce champ :

    * `position` (171 shards, 870 142 lignes) n'a que `received_at_ms` ;
    * `trades_marche` (192 shards, 24 095 493 lignes) a `exchange_ts_ms` et `received_at_ms`.

    Resultat : leurs 363 shards etaient indexes avec `jours = ["0000-00-00"]`, le sentinelle
    « jour inconnu ». Consequence directe sur la recherche : **aucune etude ne peut decouper ces
    familles par jour**, alors que la seule hypothese non refutee par `docs/LOIS_MESUREES.md`
    (operateurs lents, replication d'inventaire) exige justement des TRANSITIONS DE POSITION sur
    des jours independants. Le pont du labo avait recu ce correctif le 16/11 ; le scelleur, non.

    Les shards deja scelles gardent leur sentinelle : rien n'est reecrit retroactivement. Seuls
    les nouveaux lots porteront la vraie date, et un reindexage explicite serait necessaire pour
    les anciens.
    """
    if famille in ("candle", "candle_comptant"):        # 4/12/2026 : bougies du comptant, datées comme les autres
        return record.get("open_ts_ms")
    if famille == FAMILLE_BOOK_L2:
        return record.get("exchange_ts_ms")
    if famille in (FAMILLE_BBO, "bbo_comptant"):          # 4/12/2026 : cotations du comptant, datées pareil
        return record.get("recv_wall_ts_ms")
    if famille == FAMILLE_VENUE:
        return record.get("snapshot_ts_ms")
    if famille == FAMILLE_POSITION:
        return record.get("received_at_ms")
    if famille in (FAMILLE_TRADES, "trades_comptant"):    # 4/12/2026 : transactions du comptant
        return record.get("exchange_ts_ms") or record.get("received_at_ms")
    return record.get("ts_ms")


def _sha256_fichier(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for bloc in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()


def _sha256_contenu_source(path: Path, *, progression: Callable[[int], None] | None = None) -> str:
    """Empreinte du contenu logique d'un ruban, pas de son emballage gzip.

    Le registre de reprise identifie un ruban par les octets JSONL décompressés. Une
    archive doit donc avoir la même identité que le ruban clair qu'elle remplace ;
    hasher les membres gzip bruts ferait croire à une nouvelle source et redéposerait
    tout le ruban.
    """
    h = hashlib.sha256()
    ouvrir = ouvrir_lecture   # gzip, zstd ou clair, reconnus à leurs premiers octets (même lecture que gzip.open / open)
    lus = 0
    with ouvrir(path, "rb") as handle:
        while True:
            bloc = handle.read(4 * 1024 * 1024)
            if not bloc:
                break
            h.update(bloc)
            lus += len(bloc)
            if progression is not None:
                try:
                    progression(lus)
                except Exception:  # noqa: BLE001 - le suivi ne doit jamais interrompre le scellage
                    pass
    return h.hexdigest()


class _SortieHachee(io.RawIOBase):
    """Relais d'écriture qui HACHE les octets au passage.

    VITESSE : le shard était écrit, refermé, puis RELU entièrement pour calculer son
    `shard_sha256`. Comme le SHA porte sur les octets compressés, on peut l'accumuler
    pendant l'écriture : le résultat est le MÊME condensé, sans la seconde lecture.
    Le condensé n'est complet qu'une fois le GzipFile fermé (il écrit sa bande-annonce).
    """

    def __init__(self, brut, digest) -> None:
        super().__init__()
        self._brut = brut
        self._digest = digest

    def writable(self) -> bool:
        return True

    def write(self, donnees) -> int:  # type: ignore[override]
        vue = bytes(donnees)
        self._digest.update(vue)
        self._brut.write(vue)
        return len(vue)

    def flush(self) -> None:
        self._brut.flush()


def _lire_lignes(path: Path, *, debut: int = 0, fin: int | None = None,
                 progression: Callable[[int, int], None] | None = None) -> Iterator[str]:
    """Lignes du fichier ; pour un ruban texte, uniquement les octets ``[debut, fin)``.

    ``fin`` est une frontière de ligne figée au début du scellage : une ligne encore en cours
    d'écriture par un collecteur n'est ni lue ni mise en quarantaine, elle sera scellée au
    passage suivant."""
    lus = lignes = dernier_lus = 0
    derniere_publication = time.monotonic()

    def decoder(handle, restant: int | None = None):
        nonlocal lus, lignes, dernier_lus, derniere_publication
        while True:
            brut = handle.readline()
            if not brut:
                break
            if restant is not None:
                if len(brut) > restant:
                    break
                restant -= len(brut)
            lus += len(brut)
            lignes += 1
            maintenant = time.monotonic()
            if progression is not None and (
                lus - dernier_lus >= 1 * 1024 * 1024 or maintenant - derniere_publication >= 1.0
            ):
                try:
                    progression(lus, lignes)
                except Exception:  # noqa: BLE001 - diagnostic best-effort
                    pass
                dernier_lus, derniere_publication = lus, maintenant
            yield brut.decode("utf-8", errors="replace")
        if progression is not None and (lus != dernier_lus or lignes == 0):
            try:
                progression(lus, lignes)
            except Exception:  # noqa: BLE001 - diagnostic best-effort
                pass
            dernier_lus, derniere_publication = lus, time.monotonic()

    if path.suffix == ".gz":  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
        # archive tournante : flux décompressé, complet (aucune ligne en cours d'écriture)
        with ouvrir_lecture(path, "rb") as handle:
            if debut > 0:
                handle.seek(debut)
            yield from decoder(handle)
        return
    with path.open("rb") as handle:
        handle.seek(max(0, debut))
        restant = None if fin is None else max(0, fin - max(0, debut))
        yield from decoder(handle, restant)


def _sha256_prefixe(path: Path, octets: int, *, progression: Callable[[int], None] | None = None) -> str:
    """SHA-256 des ``octets`` premiers octets (identité d'un préfixe déjà scellé)."""
    h = hashlib.sha256()
    restant = max(0, int(octets))
    lus = 0
    ouvrir = ouvrir_lecture   # gzip ou zstd : préfixe du flux décompressé ; clair : le fichier lui-même
    with ouvrir(path, "rb") as handle:
        while restant > 0:
            bloc = handle.read(min(4 * 1024 * 1024, restant))
            if not bloc:
                raise OSError(f"source raccourcie pendant le hash du prefixe : {path}")
            h.update(bloc)
            lus += len(bloc)
            restant -= len(bloc)
            if progression is not None:
                try:
                    progression(lus)
                except Exception:  # noqa: BLE001 - le suivi ne doit jamais interrompre le scellage
                    pass
    return h.hexdigest()


def _sha256_prefixes(path: Path, longueurs: Any, *,
                     progression: Callable[[int], None] | None = None) -> dict[int, str]:
    """SHA-256 de chacun des préfixes demandés, en UNE seule lecture du flux (7/12/2026).

    Mesuré pendant la passe du 7/12 : chaque rotation bbo_tape (~75 Mo) était décompressée jusqu'à 8 fois, une par
    longueur de début connue. L'empreinte de chaque longueur est notée au passage. Une longueur que le flux n'atteint
    pas (archive plus courte, lecture en échec) n'a pas d'empreinte : elle n'est pas reconnue, exactement comme
    avant."""
    bornes = sorted({int(n) for n in longueurs if int(n) > 0})
    resultat: dict[int, str] = {}
    if not bornes:
        return resultat
    h = hashlib.sha256()
    lus = 0
    try:
        with ouvrir_lecture(path, "rb") as handle:
            for borne in bornes:
                while lus < borne:
                    bloc = handle.read(min(4 * 1024 * 1024, borne - lus))
                    if not bloc:
                        return resultat
                    h.update(bloc)
                    lus += len(bloc)
                    if progression is not None:
                        try:
                            progression(lus)
                        except Exception:  # noqa: BLE001 - le suivi ne doit jamais interrompre le scellage
                            pass
                resultat[borne] = h.copy().hexdigest()
    except OSError:
        pass
    return resultat


def _fin_derniere_ligne(path: Path, taille: int) -> int:
    """Plus grand offset ``<= taille`` situé juste après un saut de ligne (0 si aucun)."""
    with path.open("rb") as handle:
        pos = max(0, int(taille))
        while pos > 0:
            pas = min(1 << 16, pos)
            handle.seek(pos - pas)
            k = handle.read(pas).rfind(b"\n")
            if k >= 0:
                return pos - pas + k + 1
            pos -= pas
    return 0


_ROTATION = re.compile(r"_\d{10,}$")


def _tronc(nom: str) -> str:
    """Nom logique d'un ruban : sans ``.gz``, sans ``.jsonl``, sans suffixe de rotation horodaté.

    ``micro_bbo_1794306635046325200.jsonl.gz`` et ``micro_bbo.jsonl`` sont le même ruban :
    le second devient le premier quand le collecteur le fait tourner."""
    base = str(nom).replace(chr(92), "/").rsplit("/", 1)[-1]
    if base.endswith(".gz"):  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
        base = base[:-3]
    if base.endswith(".jsonl"):
        base = base[:-6]
    return _ROTATION.sub("", base)


class _IndexEtatSources:
    """Indexes in-memory lookups over the source registry without changing its durable format."""

    def __init__(self, etat: dict[str, Any]) -> None:
        self._etat = etat
        self._ordre: dict[str, int] = {}
        self._sha_par_cle: dict[str, str | None] = {}
        self._par_tronc: dict[str, str | list[str]] = {}
        self._par_sha: dict[str, str | list[str]] = {}
        self._prefixes_top_cache: dict[tuple[str, int, int], tuple[tuple[int, str], ...]] = {}
        self._suivant = 0
        for cle, entree in etat.items():
            self.mettre_a_jour(str(cle), entree)

    def _ajouter(self, groupes: dict[str, str | list[str]], groupe: str, cle: str) -> None:
        actuel = groupes.get(groupe)
        if actuel is None:
            groupes[groupe] = cle
        elif isinstance(actuel, str):
            if actuel != cle:
                groupes[groupe] = [actuel, cle] if self._ordre[actuel] < self._ordre[cle] else [cle, actuel]
        else:
            if self._ordre[actuel[-1]] < self._ordre[cle]:
                actuel.append(cle)
            else:
                position = next((i for i, autre in enumerate(actuel) if self._ordre[autre] > self._ordre[cle]), len(actuel))
                actuel.insert(position, cle)

    @staticmethod
    def _retirer(groupes: dict[str, str | list[str]], groupe: str, cle: str) -> None:
        actuel = groupes.get(groupe)
        if actuel == cle:
            groupes.pop(groupe, None)
        elif isinstance(actuel, list) and cle in actuel:
            actuel.remove(cle)
            if len(actuel) == 1:
                groupes[groupe] = actuel[0]
            elif not actuel:
                groupes.pop(groupe, None)

    @staticmethod
    def _cles(actuel: str | list[str] | None) -> list[str]:
        if actuel is None:
            return []
        return [actuel] if isinstance(actuel, str) else actuel

    @staticmethod
    def _prefixes_entree(entree: dict[str, Any], version: int) -> set[tuple[int, str]]:
        if int(entree.get("certif_version", 1)) < version:
            return set()
        result: set[tuple[int, str]] = set()
        if entree.get("prefixe_octets") and entree.get("prefixe_sha256"):
            result.add((int(entree["prefixe_octets"]), str(entree["prefixe_sha256"])))
        for ancien in entree.get("prefixes_precedents") or []:
            if isinstance(ancien, list) and len(ancien) == 2 and ancien[0] and ancien[1]:
                result.add((int(ancien[0]), str(ancien[1])))
        return result

    def _invalider_prefixes(self, tronc: str) -> None:
        for cle_cache in [cle for cle in self._prefixes_top_cache if cle[0] == tronc]:
            self._prefixes_top_cache.pop(cle_cache, None)

    @staticmethod
    def _fusionner_top(
        deja: tuple[tuple[int, str], ...], ajoutes: set[tuple[int, str]], limite: int,
    ) -> tuple[tuple[int, str], ...]:
        resultat = list(deja)
        for candidat in ajoutes:
            if candidat in resultat or (len(resultat) >= limite and candidat <= resultat[-1]):
                continue
            resultat.append(candidat)
            resultat.sort(reverse=True)
            del resultat[limite:]
        return tuple(resultat)

    def mettre_a_jour(self, cle: str, entree: Any) -> None:
        """Mirror one durable registry assignment, preserving dict insertion-order tie breaks."""
        tronc = _tronc(cle)
        existe = cle in self._sha_par_cle
        if not existe:
            self._ordre[cle] = self._suivant
            self._suivant += 1
        if not isinstance(entree, dict):
            if existe:
                ancien_sha = self._sha_par_cle.pop(cle)
                self._retirer(self._par_tronc, tronc, cle)
                if ancien_sha is not None:
                    self._retirer(self._par_sha, ancien_sha, cle)
                self._invalider_prefixes(tronc)
            return
        ancien_sha = self._sha_par_cle.get(cle)
        sha = entree.get("sha256")
        sha = sha if isinstance(sha, str) else None
        if not existe:
            self._ajouter(self._par_tronc, tronc, cle)
        if ancien_sha != sha:
            if ancien_sha is not None:
                self._retirer(self._par_sha, ancien_sha, cle)
            if sha is not None:
                self._ajouter(self._par_sha, sha, cle)
        self._sha_par_cle[cle] = sha
        if existe:
            self._invalider_prefixes(tronc)
        else:
            prefixes_entree = self._prefixes_entree(entree, 1)
            for cle_cache, prefixes in list(self._prefixes_top_cache.items()):
                if cle_cache[0] != tronc:
                    continue
                admissibles = prefixes_entree if int(entree.get("certif_version", 1)) >= cle_cache[1] else set()
                self._prefixes_top_cache[cle_cache] = self._fusionner_top(prefixes, admissibles, cle_cache[2])

    def prefixes(self, source: Path, version: int) -> list[tuple[int, str]]:
        tronc = _tronc(source.name)
        connus: set[tuple[int, str]] = set()
        for cle in self._cles(self._par_tronc.get(tronc)):
            entree = self._etat.get(cle)
            if not isinstance(entree, dict):
                continue
            connus.update(self._prefixes_entree(entree, version))
        return sorted(connus, reverse=True)

    def prefixes_candidates(self, source: Path, version: int, limite: int) -> list[tuple[int, str]]:
        """Return the longest prefix candidates with bounded work after the first group scan."""
        limite = max(0, int(limite))
        if limite == 0:
            return []
        tronc = _tronc(source.name)
        cle_cache = (tronc, version, limite)
        cached = self._prefixes_top_cache.get(cle_cache)
        if cached is None:
            candidats: tuple[tuple[int, str], ...] = ()
            for cle in self._cles(self._par_tronc.get(tronc)):
                entree = self._etat.get(cle)
                if isinstance(entree, dict):
                    candidats = self._fusionner_top(candidats, self._prefixes_entree(entree, version), limite)
            cached = candidats
            self._prefixes_top_cache[cle_cache] = cached
        return list(cached)

    def avec_sha(self, sha256: str) -> list[tuple[str, dict[str, Any]]]:
        return [(cle, self._etat[cle]) for cle in self._cles(self._par_sha.get(sha256))
                if isinstance(self._etat.get(cle), dict)]

    def avec_tronc(self, tronc: str) -> list[tuple[str, dict[str, Any]]]:
        return [(cle, self._etat[cle]) for cle in self._cles(self._par_tronc.get(tronc))
                if isinstance(self._etat.get(cle), dict)]


def _prefixes_connus(source: Path, etat: dict[str, Any], version: int,
                     index: _IndexEtatSources | None = None) -> list[tuple[int, str]]:
    """Préfixes déjà scellés (règle courante) pour ce ruban, du plus long au plus court."""
    if index is not None:
        return index.prefixes(source, version)
    tronc = _tronc(source.name)
    connus: set[tuple[int, str]] = set()
    for cle, e in etat.items():
        if not isinstance(e, dict) or _tronc(str(cle)) != tronc:
            continue
        if int(e.get("certif_version", 1)) < version:
            continue   # préfixe scellé avec une règle périmée : à relire entièrement
        if e.get("prefixe_octets") and e.get("prefixe_sha256"):
            connus.add((int(e["prefixe_octets"]), str(e["prefixe_sha256"])))
        for ancien in e.get("prefixes_precedents") or []:
            if isinstance(ancien, list) and len(ancien) == 2 and ancien[0] and ancien[1]:
                connus.add((int(ancien[0]), str(ancien[1])))
    return sorted(connus, reverse=True)


def _reprise_append_only(source: Path, fin: int | None, etat: dict[str, Any], *, essais: int = 5,
                         version: int = 1,
                         progression: Callable[[int, int], None] | None = None,
                         index: _IndexEtatSources | None = None) -> int:
    """Offset à partir duquel sceller : fin du plus long préfixe DÉJÀ scellé de ce ruban.

    Un ruban de collecte ne fait que grossir : si ses N premiers octets ont le SHA-256 d'un
    préfixe déjà scellé (même ruban, y compris après déplacement en archive ou rotation en
    ``.jsonl.gz`` — on compare alors le flux décompressé), seuls les octets suivants sont
    nouveaux. Sans préfixe reconnu (fichier réécrit, nouvelle session) on rescelle tout :
    jamais de donnée sautée sur une simple supposition."""
    prefixes = (index.prefixes_candidates(source, version, essais) if index is not None
                else _prefixes_connus(source, etat, version))
    candidats = [c for c in prefixes if fin is None or c[0] <= fin]
    if source.suffix == ".gz":  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
        # 23/11/2026 -- ARCHIVE : sa longueur decompressee est connue sans la decompresser (index d'une archive par
        # blocs, sinon champ ISIZE du gzip). Avant, les 5 prefixes les PLUS LONGS etaient essayes a l'aveugle : un
        # prefixe plus long que l'archive faisait planter le hash (« source raccourcie »), et le bon prefixe -- de
        # la longueur de l'archive -- n'etait jamais essaye des que l'historique depassait 5 entrees.
        longueur, exacte = _longueur_claire(source)
        if longueur is not None:
            if exacte:
                candidats = [c for c in candidats if c[0] <= longueur]
            candidats.sort(key=lambda c: (abs(c[0] - longueur), -c[0]))
        # 7/12/2026 : les longueurs essayées sont hachées en UNE lecture (avant : une décompression par longueur) ;
        # même ordre d'essai, même réponse ; une longueur non atteinte n'est pas reconnue, comme avant.
        essayes = candidats[:max(essais, 8)]
        if essayes:
            plus_long = max(octets for octets, _sha in essayes)
            cb = (lambda lus: progression(lus, plus_long)) if progression else None
            empreintes = _sha256_prefixes(source, [octets for octets, _sha in essayes], progression=cb)
            for octets, sha in essayes:
                if empreintes.get(octets) == sha:
                    return octets
        return 0
    # Même traitement multi-frontières que pour les archives gzip : le chemin texte ne
    # doit pas rouvrir/reparcourir le ruban une fois par ancien préfixe. On conserve
    # l'ordre historique (longueur décroissante) pour le même choix en cas de match.
    essayes = candidats[:essais]
    if essayes:
        plus_long = max(octets for octets, _sha in essayes)
        cb = (lambda lus: progression(lus, plus_long)) if progression else None
        empreintes = _sha256_prefixes(source, [octets for octets, _sha in essayes], progression=cb)
        for octets, sha in essayes:
            if empreintes.get(octets) == sha:
                return octets
    return 0


def _horodatage_large(record: dict[str, Any], famille: str) -> int | None:
    t = _ts_primaire(record, famille)
    for champ in ("ts_ex", "ts_wall_ms", "ts_ms", "exchange_ts_ms", "recv_wall_ts_ms", "received_at_ms"):
        if isinstance(t, (int, float)) and not isinstance(t, bool):
            break
        t = record.get(champ)
    return int(t) if isinstance(t, (int, float)) and not isinstance(t, bool) else None


def _charger_ligne_exacte(texte: Any) -> Any:
    """Comme ``json.loads``, plus vite : ``orjson`` d'abord, la bibliothèque standard pour ce qu'il refuse (entier
    hors 64 bits, NaN…). Les mêmes lignes sont acceptées, avec le même contenu (mesuré le 19/11 : 100 % identique)."""
    if _orjson is not None:
        try:
            return _orjson.loads(texte)
        except ValueError:
            pass
    return json.loads(texte)


def _periode_des_lignes(source: Path, famille: str) -> tuple[int | None, int | None]:
    """Plus ancienne et plus récente ligne d'un fichier, lues sur TOUTES ses lignes (jamais supposées), en ms.

    7/12/2026 : sortie de `_precharger_identites_fenetre` telle quelle ; seule la lecture JSON passe au lecteur rapide
    (3,0 s → 1,5 s pour une rotation bbo_tape de 17 Mo, même période)."""
    debut_ms = fin_ms = None
    maintenant = int(time.time() * 1000)
    for brut in _lire_lignes(source):
        try:
            rec = _charger_ligne_exacte(brut)
            t = _horodatage_large(rec, famille)
            if t is None:
                # l'horloge BRUTE peut porter un autre nom (``time`` des fills Hyperliquid) : c'est celle de la ligne
                # CERTIFIÉE qui date les shards de l'index
                norm, _d, _m = certifier_record(rec, famille=famille, source=str(rec.get("source") or famille),
                                                now_ms=maintenant)
                t = _horodatage_large(norm, famille) if isinstance(norm, dict) else None
        except (ValueError, TypeError, AttributeError, KeyError):
            continue
        if t is None:
            continue
        while t > 10 ** 13:                                   # µs / ns -> ms, comme l'index
            t //= 1000
        debut_ms = t if debut_ms is None else min(debut_ms, t)
        fin_ms = t if fin_ms is None else max(fin_ms, t)
    return debut_ms, fin_ms


def _precharger_identites_fenetre(coffre: Path, source: Path, famille: str, deja_vus, faits: set,
                                 entrees_en_cours: list[dict[str, Any]] | None = None,
                                 batch_id: str | None = None) -> int | None:
    """Identités du coffre (famille) sur la période RÉELLE d'une archive : la plus ancienne et la plus récente de ses lignes.

    23/11/2026 : la première version supposait « première ligne -> horodatage de rotation du nom, sinon + 6 h ». Une
    archive de session sans horodatage dans son nom (``vault_episodes.jsonl.gz``) couvre des MOIS : 16 093 lignes
    déjà au coffre ont été redéposées. La période se LIT sur toutes les lignes (une lecture de plus), jamais supposée."""
    debut_ms, fin_ms = _periode_des_lignes(source, famille)
    if debut_ms is None:
        return None     # période illisible : l'appelant NE DÉPOSE RIEN (échec fermé), le fichier reste à prouver
    index = _lire_json(coffre / "LOCAL_INDEX.json") or {}
    shards = list(index.get("shards", []))
    shards_connus = {s.get("shard") for s in shards if isinstance(s, dict)}
    if batch_id:
        for entree in entrees_en_cours or []:
            if entree.get("famille") != famille or not entree.get("shard"):
                continue
            if entree["shard"] not in shards_connus:
                shards.append(_entree_d_index(batch_id, entree))
                shards_connus.add(entree["shard"])
    voulus = []
    for s in shards:
        if not isinstance(s, dict) or s.get("famille") != famille or s.get("shard") in faits:
            continue
        a, b = s.get("ts_min_ms"), s.get("ts_max_ms")
        if isinstance(a, int) and isinstance(b, int) and (b < debut_ms - 3_600_000 or a > fin_ms + 3_600_000):
            continue
        voulus.append(s)
    # 15/12/2026 : le coffre vit sur GitHub. Un fragment de la période parti du disque revient d'abord ; s'il ne peut
    # pas revenir identique, RIEN n'est déposé (avant : sauté sans un mot, donc ses lignes étaient redéposées).
    if coffre_en_ligne.assurer_presents(coffre.parents[1], [str(s.get("shard") or "") for s in voulus]):
        return None
    n = 0
    for s in voulus:
        faits.add(s.get("shard"))
        try:
            with ouvrir_lecture(coffre.parents[1] / s["shard"], "rb") as g:
                for ligne in g:
                    deja_vus.add(empreinte_contenu(ligne.rstrip(b"\r\n")))
                    n += 1
        except OSError:
            continue
    return n


def empreinte_contenu(octets: bytes) -> int:
    """Empreinte (8 octets) du CONTENU exact d'une ligne scellee.

    24/11/2026 -- AUCUNE VERSION PERDUE. Le prechargement de periode (rotation, ruban reecrit) comparait les IDENTITES :
    une nouvelle version d'un fill deja au coffre (enrichie de pos_avant, fee, closedPnl...) etait ecartee comme un
    doublon. Mesure du 23/11 : 21 % des lignes de meme identite n'avaient PAS le meme contenu. Seule une ligne
    identique a l'octet a celle deja scellee est un doublon ; une autre version entre au coffre."""
    return int.from_bytes(hashlib.blake2b(octets, digest_size=8).digest(), "little")


def _longueur_claire(source: Path) -> tuple[int | None, bool]:
    """(longueur decompressee, exacte ?) d'une archive ``.gz``, sans la decompresser."""
    idx = source.with_name(source.name + ".idx.json")
    if idx.is_file():
        try:
            return int(json.loads(idx.read_text(encoding="utf-8"))["taille_clair"]), True
        except (OSError, ValueError, KeyError):
            pass
    try:
        with source.open("rb") as f:
            f.seek(-4, 2)
            return int.from_bytes(f.read(4), "little"), False      # ISIZE : modulo 2^32, dernier membre seulement
    except OSError:
        return None, False


def _lire_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


#: 4/12/2026 — LA cause des passages morts en code 1 (2/12 20:03, 4/12 06:07 et 07:34, trace écrite à 07:34:18) :
#: « Accès refusé » au renommage LOCAL_INDEX.json.partial -> LOCAL_INDEX.json. Sous Windows, un fichier qu'un autre
#: programme lit (le labo relit cet index de 34 Mo à chaque tranche ; l'antivirus) ne peut pas être remplacé à cet
#: instant. On réessaie, jusqu'à ~1 min, au lieu d'arrêter tout le passage.
ESSAIS_DE_REMPLACEMENT = 25


def _remplacer_avec_patience(source: Any, cible: Any) -> None:
    """``os.replace``, réessayé tant qu'un lecteur tient la cible ; l'erreur d'origine si cela dure (~1 min)."""
    remplacement_patient.remplacer(source, cible, essais=ESSAIS_DE_REMPLACEMENT, dormir=time.sleep)


def _ecrire_json_atomique(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".partial")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _remplacer_avec_patience(tmp, path)


def _etat_source(path: Path) -> dict[str, Any]:
    st = path.stat()
    return {"taille": st.st_size, "mtime_ms": int(st.st_mtime * 1000)}


def sceller_fichier(
    source: Path, coffre: Path, batch_id: str, *, source_tag: str, famille: str,
    now_ms: int, deja_vus: set, log, prefixe: str = "",
    debut_octets: int = 0, fin_octets: int | None = None, rattrapage: bool = False,
    expected_source_sha256: str | None = None, source_snapshot_octets: int | None = None,
    contenus_coffre: set | None = None,
    progression_cb: Callable[[str, int, int | None, int | None], None] | None = None,
    pool: Any = None,
) -> dict[str, Any] | None:
    """Certifie un fichier source, écrit le shard scellé + la quarantaine.

    ``pool`` (5/12/2026) : des processus de travail (`scellement_parallele`) font le travail propre à chaque ligne ;
    les décisions et l'écriture restent ici, dans l'ordre — même résultat que sans, plus vite.

    Renvoie une entrée de manifeste (ou None si 0 enregistrement déposé).
    Streaming strict : une seule passe, un seul handle de sortie.
    ``debut_octets``/``fin_octets`` : tranche du ruban à sceller (reprise incrémentale).
    Le shard est écrit sous un nom temporaire puis renommé : une interruption ne laisse
    jamais un shard tronqué à son chemin définitif.
    """
    stats = StatsCertif()
    rel_src = source.relative_to(coffre.parents[1]) if coffre.parents[1] in source.parents else source.name
    base = _base_shard(source, coffre.parents[1])
    shard_rel = COFFRE_RELDIR / "local" / "shards" / famille / f"{batch_id}__{base}.jsonl.gz"  # zstd-ok: écrit un fragment gzip, converti ensuite par l'étape zstd
    quar_rel = COFFRE_RELDIR / "quarantine" / batch_id / f"{famille}__{base}.jsonl"
    shard_abs = coffre.parents[1] / shard_rel
    quar_abs = coffre.parents[1] / quar_rel
    shard_abs.parent.mkdir(parents=True, exist_ok=True)
    if shard_abs.exists():
        # Un shard déposé est immuable : on ne l'écrase JAMAIS (l'index pointerait alors vers un
        # contenu qui n'est plus celui certifié). Mieux vaut refuser que perdre un dépôt.
        raise FileExistsError(f"shard deja present, ecrasement refuse : {shard_rel}")

    coins: dict[str, int] = {}
    jours: dict[str, int] = {}
    ts_min: int | None = None
    ts_max: int | None = None
    quar_handle = None
    ecrits = 0
    if source.suffix == ".gz":  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
        longueur, exacte = _longueur_claire(source)
        total_logique = longueur if exacte else None
    else:
        borne = source.stat().st_size if fin_octets is None else int(fin_octets)
        total_logique = max(0, borne - max(0, int(debut_octets)))

    def progression_lignes(octets_lus: int, lignes_lues: int) -> None:
        if progression_cb is not None:
            progression_cb("LECTURE JSONL", octets_lus, total_logique, lignes_lues)

    shard_final = shard_abs
    shard_abs = shard_final.with_name(f".{shard_final.name}.partial")
    h_shard = hashlib.sha256()
    try:
        with open(shard_abs, "wb") as _octets_shard, \
             _SortieHachee(_octets_shard, h_shard) as _relais, \
             gzip.GzipFile(fileobj=_relais, mode="wb", compresslevel=NIVEAU_GZIP) as _gz, \
             io.TextIOWrapper(_gz, encoding="utf-8", newline="\n") as sortie:
            if pool is not None:
                # 5/12/2026 — PLUSIEURS CŒURS, MÊME RÉSULTAT. Le travail propre à chaque ligne (JSON, contrôle,
                # rattrapage, identité et empreintes, texte scellé, coin, jour) est fait par `scellement_parallele.preparer`
                # avec les fonctions ci-dessous ; ICI, dans l'ordre du fichier, exactement les décisions de la boucle
                # d'origine (plus bas, inchangée) : quarantaine, doublons, contenus déjà au coffre, écriture, comptes.
                import scellement_parallele as _SP

                for ev in _SP.evenements(
                    pool, _lire_lignes(source, debut=debut_octets, fin=fin_octets,
                                       progression=progression_lignes if progression_cb is not None else None),
                    famille=famille, source_tag=source_tag, now_ms=now_ms, rattrapage=rattrapage, nom_source=source.name,
                ):
                    if ev is None:
                        continue
                    stats.entrees += 1
                    if stats.entrees % 250_000 == 0:
                        _log(log, f"        ... {stats.entrees:,} lignes lues, {ecrits:,} gardees jusqu'ici")
                    genre = ev[0]
                    if genre == "J":
                        stats.quarantaine += 1
                        stats._ajouter_raison("json_invalide")
                        quar_handle = quar_handle or _ouvrir_quar(quar_abs)
                        quar_handle.write(json.dumps({"raison": "json_invalide", "ligne": ev[1]}) + "\n")
                        continue
                    if genre == "Q":
                        stats.quarantaine += 1
                        stats._ajouter_raison(ev[1] or "quarantaine")
                        quar_handle = quar_handle or _ouvrir_quar(quar_abs)
                        quar_handle.write(json.dumps({"raison": ev[1], "record": ev[2]}, ensure_ascii=False) + "\n")
                        continue
                    if genre == "R":
                        stats.doublons += 1
                        stats._ajouter_raison("deja_couvert_regle_precedente")
                        continue
                    _genre, tranche, paire, ligne_scellee, contenu, repare, coin, tsp, jour = ev
                    if deja_vus.contient_precalcule(tranche, paire):
                        stats.doublons += 1
                        stats._ajouter_raison("doublon")
                        continue
                    if contenus_coffre and contenu in contenus_coffre:
                        stats.doublons += 1
                        stats._ajouter_raison("deja_au_coffre_a_l_octet")
                        continue
                    deja_vus.ajouter_precalcule(tranche, paire)
                    if repare:
                        stats.repares += 1
                    else:
                        stats.passes += 1
                    sortie.write(ligne_scellee + "\n")
                    ecrits += 1
                    coins[coin] = coins.get(coin, 0) + 1
                    jours[jour] = jours.get(jour, 0) + 1
                    if tsp:
                        ts_min = tsp if ts_min is None else min(ts_min, tsp)
                        ts_max = tsp if ts_max is None else max(ts_max, tsp)
            else:
                for brut in _lire_lignes(
                    source, debut=debut_octets, fin=fin_octets,
                    progression=progression_lignes if progression_cb is not None else None,
                ):
                    brut = brut.strip()
                    if not brut:
                        continue
                    stats.entrees += 1
                    if stats.entrees % 250_000 == 0:
                        _log(log, f"        ... {stats.entrees:,} lignes lues, {ecrits:,} gardees jusqu'ici")
                    try:
                        record = _charger_json(brut)
                    except (ValueError, UnicodeError):
                        stats.quarantaine += 1
                        stats._ajouter_raison("json_invalide")
                        quar_handle = quar_handle or _ouvrir_quar(quar_abs)
                        quar_handle.write(json.dumps({"raison": "json_invalide", "ligne": brut[:2000]}) + "\n")
                        continue
                    norm, decision, raison = certifier_record(
                        record, famille=famille, source=source_tag, now_ms=now_ms,
                    )
                    if decision == QUARANTAINE:
                        stats.quarantaine += 1
                        stats._ajouter_raison(raison or "quarantaine")
                        quar_handle = quar_handle or _ouvrir_quar(quar_abs)
                        quar_handle.write(json.dumps({"raison": raison, "record": record}, ensure_ascii=False) + "\n")
                        continue
                    if rattrapage and not nouvellement_accepte(source.name, norm):
                        # ruban archivé déjà scellé avec l'ancienne règle : cette ligne y est déjà
                        stats.doublons += 1
                        stats._ajouter_raison("deja_couvert_regle_precedente")
                        continue
                    cle = identite(norm, famille)
                    if cle in deja_vus:
                        stats.doublons += 1
                        stats._ajouter_raison("doublon")
                        continue
                    ligne_scellee = _ecrire_json({**norm, "tier": "LOCAL", "reconciliation_status": "LOCAL_UNRECONCILED"})
                    if contenus_coffre and empreinte_contenu(ligne_scellee.encode("utf-8")) in contenus_coffre:
                        # deja au coffre A L'OCTET (rotation, ruban reecrit) ; une AUTRE version de meme identite entre
                        stats.doublons += 1
                        stats._ajouter_raison("deja_au_coffre_a_l_octet")
                        continue
                    deja_vus.add(cle)
                    if decision == REPARE:
                        stats.repares += 1
                    else:
                        stats.passes += 1
                    sortie.write(ligne_scellee + "\n")
                    ecrits += 1
                    coin = str(norm.get("coin") or "?")
                    coins[coin] = coins.get(coin, 0) + 1
                    tsp = _ts_primaire(norm, famille)
                    jour = _jour_utc(tsp)
                    jours[jour] = jours.get(jour, 0) + 1
                    if tsp:
                        ts_min = tsp if ts_min is None else min(ts_min, tsp)
                        ts_max = tsp if ts_max is None else max(ts_max, tsp)
            if expected_source_sha256 is not None:
                if source_snapshot_octets is None:
                    raise ValueError("source_snapshot_octets manquant")
                if source.suffix == ".gz":  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
                    def progresser_hash_final(lus: int) -> None:
                        if progression_cb is not None:
                            progression_cb("VÉRIFICATION FINALE", lus, total_logique, None)
                    after_sha = _sha256_contenu_source(source, progression=progresser_hash_final)
                else:
                    def progresser_prefixe_final(lus: int) -> None:
                        if progression_cb is not None:
                            progression_cb("VÉRIFICATION FINALE", lus, source_snapshot_octets, None)
                    after_sha = _sha256_prefixe(
                        source, source_snapshot_octets, progression=progresser_prefixe_final
                    )
                if after_sha != expected_source_sha256:
                    raise RuntimeError(f"source modifiee pendant la certification : {source}")
    except BaseException:
        try:
            shard_abs.unlink()   # interruption : aucun fichier partiel ne survit
        except OSError:
            pass
        raise
    finally:
        if quar_handle is not None:
            quar_handle.close()

    if ecrits:
        _remplacer_avec_patience(shard_abs, shard_final)   # publication atomique du shard complet (4/12 : patiente)
        shard_abs = shard_final
    if ecrits == 0:
        # rien de déposable : retire le shard vide, garde la quarantaine + stats.
        try:
            shard_abs.unlink()
        except OSError:
            pass
        _log(log, f"        -> rien de bon a garder ici "
                  f"({stats.quarantaine:,} ecartees, {stats.doublons:,} doublons).")
        return {"source": str(rel_src), "famille": famille, "deposes": 0,
                "stats": stats.resume(), "shard": None}

    # Condensé accumulé PENDANT l'écriture (cf. _SortieHachee) : identique à une relecture
    # complète du shard, sans la payer. Complet ici, le GzipFile étant refermé.
    shard_sha = h_shard.hexdigest()
    _log(log, f"        -> {ecrits:,} gardees | {stats.repares:,} reparees | "
              f"{stats.quarantaine:,} ecartees | {stats.doublons:,} doublons")
    return {
        "source": str(rel_src), "famille": famille, "source_tag": source_tag,
        "shard": str(shard_rel).replace("\\", "/"),
        "shard_sha256": shard_sha, "shard_octets": shard_abs.stat().st_size,
        "deposes": ecrits, "coins": dict(sorted(coins.items(), key=lambda kv: -kv[1])),
        "jours": dict(sorted(jours.items())),
        "ts_min_ms": ts_min, "ts_max_ms": ts_max,
        "stats": stats.resume(),
        "source_octets": [int(debut_octets), None if fin_octets is None else int(fin_octets)],
    }


def _ouvrir_quar(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.open("w", encoding="utf-8")


def _journal_sans_repetition(handle, texte: str, memoire: dict[str, Any], maintenant: float, *,
                             battement_s: float = 60.0) -> bool:
    """8/12/2026 (« Aucun écran ne doit bug ») : au passage du 7/12, 756 fois la MÊME ligne « Audit magasin en
    parallele : catalogue SAFE : 0 fichiers » (une toutes les 2 s). Une ligne identique n'est réécrite qu'au bout de
    ``battement_s`` (on voit que ça tourne) ; une ligne nouvelle s'écrit tout de suite."""
    if texte == memoire.get("texte") and maintenant - float(memoire.get("t", 0.0)) < battement_s:
        return False
    _log(handle, texte)
    memoire.update(texte=texte, t=maintenant)
    return True


def _log(handle, message: str) -> None:
    # 5/12/2026 (audit de vitesse) : l'heure sur les lignes d'étape, pour mesurer chaque phase du scellement.
    if message.startswith("ETAPE "):
        message = f"{message}  [{time.strftime('%H:%M:%S')}]"
    if handle is not None:
        handle.write(message + "\n")
        handle.flush()
    try:
        print(message, flush=True)
    except OSError as exc:
        # La console CMD peut être fermée/invalide alors que le Certificateur
        # continue via son ordonnanceur. Le journal de passage est déjà durable.
        if handle is None or exc.errno not in {errno.EBADF, errno.EINVAL, errno.EPIPE}:
            raise
        handle.write(f"[console indisponible : {type(exc).__name__}, errno={exc.errno}]\n")
        handle.flush()


def _cle_fichier(chemin) -> str:
    """Cle d identite d un fichier, insensible a la casse et au chemin relatif.

    Le scan --tout redescend dans runtime/data : sans cette cle, chaque ruban y
    serait inventorie deux fois.
    """
    return os.path.normcase(os.path.abspath(str(chemin)))


def collecter_fichiers(root: Path, *, tout: bool, log=None,
                       progression_cb: Callable[[dict[str, Any]], None] | None = None
                       ) -> list[tuple[Path, str, str]]:
    """Liste des (fichier, famille, source) à certifier.

    En mode ``tout``, le scan élague les dossiers de ``_EXCLUS`` et émet un
    battement régulier (jamais de blocage silencieux), avec un garde-fou dur.
    """
    trouves: list[tuple[Path, str, str]] = []
    vus_entrees = 0
    vus_dossiers = 0
    dernier_battement = 0.0

    def battre(force: bool = False) -> None:
        nonlocal dernier_battement
        maintenant = time.monotonic()
        if progression_cb is None or (not force and maintenant - dernier_battement < 1.0):
            return
        try:
            progression_cb({"stage": "SCAN", "scan_entrees_vues": vus_entrees,
                            "scan_donnees_trouvees": len(trouves), "scan_dossiers_vus": vus_dossiers,
                            "progression_ms": int(time.time() * 1000)})
        except Exception:  # noqa: BLE001 — le suivi n'est pas une dépendance du scellage
            pass
        dernier_battement = maintenant

    battre(force=True)
    # 19/11/2026 -- CE BLOC TOURNE AUSSI EN MODE --tout. Avant, il etait garde par
    # `if not tout`, et --tout partait en scan recursif en elaguant _EXCLUS, qui
    # contient `history` ET `research_lab` : --tout scellait donc MOINS que le mode
    # par defaut (il perdait les bougies de backfill et la microstructure). --tout
    # est desormais un SUR-ENSEMBLE STRICT du defaut.
    if DOSSIERS_COLLECTE:
        # Scan EXHAUSTIF de runtime/data : on ne se limite plus a une liste figee.
        # Chaque .jsonl est classe par NOM (familles connues) puis, si inconnu, par
        # CONTENU (reniflage) -> le coffre trouve TOUT, y compris de nouveaux flux.
        entrees: list[Path] = []
        for data in DOSSIERS_COLLECTE:
            try:
                # une archive tournante passe AVANT le ruban actif homonyme : elle contient ce
                # que le ruban actif avait déjà fait sceller, la reprise par préfixe doit la
                # reconnaître avant que l'état du ruban actif ne soit remplacé.
                dossier = root / data
                vus_dossiers += 1
                with os.scandir(dossier) as scan:
                    locales = []
                    for entree in scan:
                        locales.append(Path(entree.path))
                        vus_entrees += 1
                        battre()
                entrees += sorted(locales,
                                  key=lambda e: (_tronc(e.name), not e.name.endswith(".gz"), e.name))  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
            except OSError:
                continue
        for p in entrees:
            try:
                nom = p.name
                if not (nom.endswith(".jsonl") or nom.endswith(".jsonl.gz")):  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
                    continue
                if not p.is_file() or p.stat().st_size == 0:
                    continue
                info = detecter_famille(nom)
                if info is None:
                    info = _sniffer_fichier(p)   # inconnu par nom -> on renifle le contenu
                    if info is None:
                        continue
                trouves.append((p, info[0], info[1]))
            except OSError:
                continue
            battre()
        if not tout:
            battre(force=True)
            return trouves
    # --tout : scan récursif borné via os.scandir. Sur Windows, DirEntry.stat()
    # est MIS EN CACHE par scandir -> aucun appel système par fichier, donc rapide
    # meme dans un dossier a 100 000+ entrees (ex. runtime/data et ses recus).
    # Les dossiers de collecte sont deja inventories ci-dessus : on ne les
    # recense pas deux fois (un meme ruban scelle en double est du travail perdu).
    deja_vus = {_cle_fichier(c) for c, _fam, _src in trouves}
    pile = [str(root)]
    while pile:
        dossier = pile.pop()
        vus_dossiers += 1
        battre()
        if vus_dossiers > _MAX_DOSSIERS_SCAN:
            if log is not None:
                _log(log, f"   [!] scan arrete a {vus_dossiers:,} dossiers (garde-fou).")
            break
        try:
            iterateur = os.scandir(dossier)
        except OSError:
            continue
        with iterateur:
            for e in iterateur:
                vus_entrees += 1
                if log is not None and vus_entrees % 25000 == 0:
                    _log(log, f"   ... scan : {vus_entrees:,} entrees vues, "
                              f"{len(trouves):,} fichier(s) de donnees reperes")
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.name not in _EXCLUS and not _dossier_ignore(e.name):
                            pile.append(e.path)
                        continue
                    if not e.is_file(follow_symlinks=False):
                        continue
                    nom = e.name
                    if not (nom.endswith(".jsonl") or nom.endswith(".jsonl.gz")):  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
                        continue
                    info = detecter_famille(nom)
                    if info is None:
                        # reniflage (ouverture) RESERVE aux fichiers assez gros.
                        if e.stat().st_size < _TAILLE_MIN_SNIFF:  # stat en cache
                            continue
                        info = _sniffer_fichier(Path(e.path))
                        if info is None:
                            continue
                    elif e.stat().st_size == 0:  # stat en cache
                        continue
                    if _cle_fichier(e.path) in deja_vus:
                        continue   # deja inventorie par les dossiers de collecte
                    trouves.append((Path(e.path), info[0], info[1]))
                except OSError:
                    continue
    if log is not None:
        _log(log, f"   -> scan termine : {vus_dossiers:,} dossiers, {len(trouves):,} fichier(s) de donnees.")
    battre(force=True)
    return trouves


def _classer(path: Path) -> tuple[str, str] | None:
    """(famille, source) d'un fichier de collecte : par son nom, sinon par son contenu."""
    return detecter_famille(path.name) or _sniffer_fichier(path)


def _est_ruban(path: Path) -> bool:
    return path.name.endswith(".jsonl") or path.name.endswith(".jsonl.gz")  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd


def collecter_archives(root: Path) -> list[tuple[Path, str, str]]:
    """Rubans des sessions archivées (``runtime/archive/<session>/``), classés comme les autres.

    Les archives sont exclues du scan ``--tout`` (déjà scellées à l'arrêt). ``--archives`` les
    réintègre : indispensable quand une règle de certification corrigée doit rattraper des
    rubans rejetés à tort par l'ancienne règle."""
    trouves: list[tuple[Path, str, str]] = []
    base = root / "runtime" / "archive"
    if not base.is_dir():
        return trouves
    for session in sorted(d for d in base.iterdir() if d.is_dir()):
        for fichier in sorted(session.iterdir(), key=lambda e: e.name):
            try:
                if not fichier.is_file() or not _est_ruban(fichier) or fichier.stat().st_size == 0:
                    continue
                info = _classer(fichier)
            except OSError:
                continue
            if info is not None:
                trouves.append((fichier, info[0], info[1]))
    return trouves


def recenser_non_certifies(root: Path, *, archives: bool = False) -> list[dict[str, Any]]:
    """Fichiers de collecte présents mais NON certifiés, chacun avec sa raison.

    ``categorie`` : motif par conception (INFERENCE, DERIVE, REDONDANT, HORS_PERIMETRE,
    DIAGNOSTIC) ou ``INCONNU`` — un flux que le certificateur ne sait pas traiter et qu'il
    faut lui apprendre. Rien n'est ignoré en silence : la liste entre au manifeste et au
    fichier ``COUVERTURE.json``."""
    dossiers = [root / d for d in DOSSIERS_COLLECTE]
    if archives and (root / "runtime" / "archive").is_dir():
        dossiers += sorted(d for d in (root / "runtime" / "archive").iterdir() if d.is_dir())
    vus: dict[str, dict[str, Any]] = {}
    for dossier in dossiers:
        if not dossier.is_dir():
            continue
        for fichier in sorted(dossier.iterdir(), key=lambda e: e.name):
            try:
                if not fichier.is_file() or not _est_ruban(fichier) or fichier.stat().st_size == 0:
                    continue
                if _classer(fichier) is not None:
                    continue
                taille = fichier.stat().st_size
            except OSError:
                continue
            motif = motif_non_certifie(fichier.name)
            ligne = vus.setdefault(fichier.name, {
                "fichier": fichier.name, "octets": 0, "exemplaires": 0,
                "categorie": motif[0] if motif else "INCONNU",
                "motif": motif[1] if motif else "aucune règle de certification : flux à apprendre au certificateur",
            })
            ligne["octets"] += taille
            ligne["exemplaires"] += 1
    return sorted(vus.values(), key=lambda l: (l["categorie"] != "INCONNU", -l["octets"], l["fichier"]))


def _base_shard(source: Path, racine: Path) -> str:
    """Nom de base du shard d'une source, UNIQUE dans un lot.

    Un ruban des dossiers de collecte garde son nom nu (``bbo_tape``). Une source située
    ailleurs — session archivée, scan ``--tout`` — reçoit une empreinte de son chemin : dix
    sessions archivées contiennent chacune un ``bbo_tape.jsonl``, et sans cette empreinte
    leurs shards porteraient le même nom dans un même lot et s'écraseraient l'un l'autre."""
    base = source.name.replace(".gz", "").replace(".jsonl", "")  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
    if source.parent in [racine / d for d in DOSSIERS_COLLECTE]:
        return base
    try:
        relatif = source.relative_to(racine).as_posix()
    except ValueError:
        relatif = source.as_posix()
    return f"{base}__{hashlib.sha256(relatif.encode('utf-8')).hexdigest()[:10]}"


def verifier_lot(racine: Path, fichiers: list[dict[str, Any]]) -> list[str]:
    """Relit chaque shard du lot : présent, et de SHA-256 égal à celui du manifeste.

    Renvoie la liste des anomalies (vide = lot intègre). Appelée en fin de scellage : un
    dépôt dont le contenu ne correspond pas à son empreinte ne passe jamais inaperçu."""
    anomalies: list[str] = []
    vus: set[str] = set()
    for entree in fichiers:
        relatif = entree.get("shard")
        if not relatif:
            continue
        if relatif in vus:
            anomalies.append(f"deux sources pointent vers le meme shard : {relatif}")
            continue
        vus.add(relatif)
        chemin = racine / relatif
        if not chemin.is_file():
            anomalies.append(f"shard absent : {relatif}")
        elif _sha256_fichier(chemin) != entree.get("shard_sha256"):
            anomalies.append(f"empreinte differente du manifeste : {relatif}")
    return anomalies


def _precharger_identites(
    coffre: Path, lots: list[str], source: Path, famille: str,
    deja_vus: "EnsembleDIdentites | set",
) -> int | None:
    """Identités déjà déposées pour ce ruban dans ``lots`` -> ``deja_vus`` (aucun doublon à la reprise)."""
    nu = source.name.replace(".gz", "").replace(".jsonl", "")  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
    noms = {nu, _base_shard(source, coffre.parents[1])}
    # 15/12/2026 : le coffre vit sur GitHub. Les fragments de ces lots partis du disque reviennent d'abord ; un
    # fragment inscrit en ligne qui ne revient pas identique bloque le dépôt (None) au lieu d'être sauté.
    racine = coffre.parents[1]
    base_rel = (coffre / "local" / "shards" / famille).relative_to(racine).as_posix()
    en_ligne = [f"{base_rel}/{lot}__{base}{suffixe}" for lot in lots for base in sorted(noms) for suffixe in SUFFIXES_RUBANS]
    connus = set(coffre_en_ligne.lire_index(racine))
    if coffre_en_ligne.assurer_presents(racine, [rel for rel in en_ligne if rel in connus]):
        return None
    charges = 0
    for lot in lots:
        for base in sorted(noms):
            # 4/12/2026 : le fragment peut avoir été converti en zstd par l'étape zstd du Certificateur.
            shard = next((p for p in (coffre / "local" / "shards" / famille / f"{lot}__{base}{suffixe}"
                                      for suffixe in SUFFIXES_RUBANS) if p.is_file()), None)
            if shard is not None:
                break
        else:
            continue
        with ouvrir_lecture(shard, "rt", encoding="utf-8") as handle:
            for ligne in handle:
                try:
                    deja_vus.add(identite(json.loads(ligne), famille))
                    charges += 1
                except (ValueError, TypeError):
                    continue
    return charges


def _precharger_identites_du_ruban(
    coffre: Path, source: Path, famille: str, deja_vus: "EnsembleDIdentites | set", deja_faits: set,
) -> int | None:
    """Identités de TOUS les lots déjà déposés pour ce ruban, tous lots confondus (une fois par passage).

    Sert quand c'est l'IDENTITÉ qui a été corrigée : le lot d'origine d'une session archivée n'est
    pas toujours retrouvable, et une ligne déjà au coffre ne doit jamais y entrer deux fois."""
    nu = source.name.replace(".gz", "").replace(".jsonl", "")  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
    if (famille, nu) in deja_faits:
        return 0
    dossier = coffre / "local" / "shards" / famille
    # 15/12/2026 : le coffre vit sur GitHub. Les lots de ce ruban partis du disque reviennent d'abord ; s'il en
    # manque encore un, rien n'est déposé et le ruban sera relu au prochain essai (None).
    racine = coffre.parents[1]
    if coffre_en_ligne.assurer_presents(racine, coffre_en_ligne.inscrits_sous(
            racine, dossier.relative_to(racine).as_posix(), f"*__{nu}*")):
        return None
    deja_faits.add((famille, nu))
    charges = 0
    # 4/12/2026 : gzip ET zstd (un fragment converti par l'étape zstd garde son tronc) ; même ordre qu'avant.
    for shard in (p for p in lister_rubans(dossier) if fnmatch.fnmatch(p.name, f"*__{nu}*")):
        reste = shard.name.split("__", 1)[1][len(nu):]
        if not (reste in SUFFIXES_RUBANS or reste.startswith("__")):
            continue                                   # un autre ruban dont le nom commence pareil
        try:
            with ouvrir_lecture(shard, "rt", encoding="utf-8") as handle:
                for ligne in handle:
                    try:
                        deja_vus.add(identite(json.loads(ligne), famille))
                        charges += 1
                    except (ValueError, TypeError):
                        continue
        except OSError:
            continue
    return charges


def _lots_ayant_scelle(source: Path, sha_src: str, frontiere: int, etat: dict[str, Any],
                       index: _IndexEtatSources | None = None) -> list[str]:
    """Lots qui ont déjà scellé ce contenu : même SHA, ou préfixe reconnu d'un ruban homonyme."""
    lots: set[str] = set()
    if index is None:
        candidats = list(etat.items())
    else:
        par_tronc = index.avec_tronc(_tronc(source.name))
        par_sha = index.avec_sha(sha_src)
        cles = {cle for cle, _ in par_tronc} | {cle for cle, _ in par_sha}
        candidats = [(cle, etat[cle]) for cle in sorted(cles, key=index._ordre.__getitem__) if cle in etat]
    prefixes_a_hacher: list[tuple[str, int, str]] = []
    for cle, e in candidats:
        if not isinstance(e, dict) or not e.get("batch"):
            continue
        if e.get("sha256") == sha_src:
            lots.add(str(e["batch"]))
        elif (Path(str(cle).replace(chr(92), "/")).name == source.name and e.get("prefixe_octets")
              and e.get("prefixe_sha256") and int(e["prefixe_octets"]) <= frontiere):
            prefixes_a_hacher.append((str(e["batch"]), int(e["prefixe_octets"]), str(e["prefixe_sha256"])))
    if prefixes_a_hacher:
        empreintes = _sha256_prefixes(source, [taille for _batch, taille, _sha in prefixes_a_hacher])
        for batch, taille, sha in prefixes_a_hacher:
            if empreintes.get(taille) == sha:
                lots.add(batch)
    return sorted(lots)


def _verifier_magasin_ticks(root: Path, coffre: Path, budget_s: float, log) -> dict[str, Any] | None:
    """Vérifie et référence EN PLACE le magasin de ticks natifs (``runtime/data/market_ticks``).

    Ce magasin (des dizaines de Go, déjà auto-manifesté) n'est pas recopié : chaque shard
    immuable est relu et comparé à son manifeste, puis référencé. Passage borné et repris au
    suivant : la fermeture des collecteurs n'attend jamais. Ne fait jamais échouer le scellage
    des rubans ; une anomalie est écrite en clair dans le journal et dans les index.
    """
    # ANNONCE (22/11/2026) : cette etape ne disait rien avant d'avoir fini ; pendant 3 min 29 s
    # l'ecran est reste sur « ETAPE 3/3 » et le certificateur a paru bloque.
    borne = ("jusqu'au bout" if budget_s >= 86_400 else f"au plus {budget_s:.0f} s, reprise au prochain passage")
    _log(log, f"   [ticks] verification du magasin de ticks natifs ({borne})...")
    try:
        import verifier_store_ticks

        # 7/12/2026 (« L'écran est bug je crois ») : l'étape publie son avancement dans le suivi live.
        _ecrire_statut(root, active=True, termine=False, stage="VERIFICATION_TICKS", ticks_dossiers_faits=0,
                       ticks_controles=0, ticks_anomalies=0, ticks_dossier="")
        resume = verifier_store_ticks.verifier_store(
            root, budget_s=budget_s,
            progression=lambda champs: _ecrire_statut(root, active=True, termine=False,
                                                      stage="VERIFICATION_TICKS", **champs),
        )
    except Exception as exc:  # noqa: BLE001 - le coffre LOCAL ne doit pas dépendre de ce contrôle
        if type(exc).__name__ == "VerificationEnCours":
            _log(log, "   [ticks] une autre verification du magasin de ticks est deja en cours : "
                      "rien n'est modifie, son index fera foi.")
        else:
            _log(log, f"   [ticks] verification du magasin de ticks impossible : {type(exc).__name__}: {exc}")
        return None
    if not resume.get("present"):
        return resume
    etat = "complet" if resume["complet"] else f"partiel, {resume['dossiers_restants']} dossier(s) au prochain passage"
    _log(log, f"   [ticks] magasin de ticks natifs : {resume['shards_verifies']:,} shard(s) verifie(s) et "
              f"reference(s) en place ({resume['octets_verifies'] / 1e9:.2f} Go), +{resume['verifies_ce_passage']:,} "
              f"a ce passage ; {etat}.")
    _log(log, f"   [ticks] rubans encore en cours d'ecriture (non immuables) : {resume['rubans_en_cours']:,} "
              f"({resume['octets_en_cours'] / 1e9:.2f} Go) - verifiables a leur rotation.")
    if resume.get("shards_en_ligne"):  # tache H
        _log(log, f"   [ticks] {resume['shards_en_ligne']:,} shard(s) retire(s) du disque et en ligne a l'identique "
                  f"({resume['octets_en_ligne'] / 1e9:.2f} Go) : comptes en ligne, pas absents.")
    if resume["anomalies"]:
        _log(log, f"   [INTEGRITE-TICKS] {resume['anomalies']} shard(s) du magasin ne correspondent pas a leur "
                  f"manifeste (liste dans MARKET_TICKS_INDEX.json).")
    index_path = coffre / "COFFRE_INDEX.json"
    index = _lire_json(index_path)
    if isinstance(index, dict) and isinstance(index.get("tiers"), dict):
        index["tiers"]["MARKET_TICKS_STORE"] = {
            "index": "runtime/coffre_certifie/MARKET_TICKS_INDEX.json",
            "note": "magasin de ticks natifs : verifie par SHA-256 contre ses manifestes et reference en place",
            "shards_verifies": resume["shards_verifies"], "octets_verifies": resume["octets_verifies"],
            "anomalies": resume["anomalies"], "complet": resume["complet"],
            "rubans_en_cours": resume["rubans_en_cours"],
            **{k: resume[k] for k in ("shards_en_ligne", "octets_en_ligne") if k in resume},  # tache H
        }
        _ecrire_json_atomique(index_path, index)
    return resume


def _travailleurs_du_recensement() -> int:
    """5/12/2026 : processus pour auditer les magasins en même temps (même règle mémoire que le scellement)."""
    try:
        import scellement_parallele as SP
    except ImportError:                           # module absent : les magasins un par un, comme avant
        return 0
    return SP.travailleurs_conseilles()


def _sniffer_fichier(path: Path) -> tuple[str, str] | None:
    """Reconnaît la famille d'un fichier de données par son contenu (1re ligne)."""
    try:
        for brut in _lire_lignes(path):
            brut = brut.strip()
            if not brut:
                continue
            try:
                record = json.loads(brut)
            except (ValueError, UnicodeError):
                return None  # 1re ligne non-JSON -> pas un flux de données reconnu
            return sniffer_famille(record)
    except OSError:
        return None
    return None


STATUT_RELPATH = COFFRE_RELDIR / "SUIVI_COFFRE.json"  # statut live lu par tools/suivi_coffre.py


def _ecrire_statut(root: Path, **champs: Any) -> None:
    """Écrit/merge le statut live de la certification (best-effort, jamais bloquant)."""
    try:
        chemin = root / STATUT_RELPATH
        chemin.parent.mkdir(parents=True, exist_ok=True)
        base = _lire_json(chemin) or {}
        base.update(champs)
        base["updated_ms"] = int(time.time() * 1000)
        _ecrire_json_atomique(chemin, base)
    except (OSError, TypeError, ValueError):
        pass


class _ProgressionFichier:
    """Publie un battement par seconde et une projection explicite pendant les lectures longues."""

    def __init__(self, root: Path, *, batch_id: str, fichier: str, index: int, nombre: int,
                 total_source: int, source_terminee: int, taille_source: int,
                 debut_lot: float) -> None:
        self.root = root
        self.batch_id = batch_id
        self.fichier = fichier
        self.index = index
        self.nombre = nombre
        self.total_source = max(1, int(total_source))
        self.source_terminee = max(0, int(source_terminee))
        self.taille_source = max(0, int(taille_source))
        self.debut_lot = debut_lot
        self.phase = ""
        self.derniere_publication = 0.0
        self.echantillons: list[tuple[float, int]] = []

    def publier(self, phase: str, octets_lus: int, total_logique: int | None = None,
                lignes_lues: int | None = None) -> None:
        maintenant = time.monotonic()
        octets_lus = max(0, int(octets_lus))
        if phase != self.phase:
            self.phase = phase
            self.echantillons.clear()
            self.derniere_publication = 0.0
        elif self.echantillons and octets_lus < self.echantillons[-1][1]:
            self.echantillons.clear()
        # Écritures atomiques bornées : au plus une par seconde et par phase.
        if maintenant - self.derniere_publication < 1.0:
            return
        self.echantillons.append((maintenant, octets_lus))
        self.echantillons = [e for e in self.echantillons if maintenant - e[0] <= 5.0]
        debit_fichier = None
        if len(self.echantillons) >= 2:
            dt = self.echantillons[-1][0] - self.echantillons[0][0]
            if dt > 0:
                debit_fichier = max(0.0, (self.echantillons[-1][1] - self.echantillons[0][1]) / dt / 1048576)

        exact = isinstance(total_logique, int) and total_logique > 0
        fraction = min(1.0, octets_lus / total_logique) if exact else 0.0
        equiv_faits = min(self.total_source, self.source_terminee + int(self.taille_source * fraction))
        pct_confirme = min(100.0, self.source_terminee / self.total_source * 100.0)
        pct_estime = min(100.0, equiv_faits / self.total_source * 100.0)
        elapsed = max(0.0, maintenant - self.debut_lot)
        eta = None
        debit_lot = None
        if elapsed > 0 and equiv_faits > 0:
            debit_lot = equiv_faits / elapsed / 1048576
            eta = max(0.0, elapsed * (self.total_source - equiv_faits) / equiv_faits)
        _ecrire_statut(
            self.root,
            active=True,
            stage="CERTIFICATION",
            batch_id=self.batch_id,
            i=self.index,
            n=self.nombre,
            fichier=self.fichier,
            fichier_phase=phase,
            fichier_octets_lus=octets_lus,
            fichier_octets_total=total_logique if exact else None,
            fichier_pct=round(fraction * 100.0, 1) if exact else None,
            fichier_lignes_lues=lignes_lues,
            fichier_debit_mo_s=round(debit_fichier, 2) if debit_fichier is not None else None,
            octets_faits=self.source_terminee,
            octets_total=self.total_source,
            octets_estimes_faits=equiv_faits,
            pct_confirme=round(pct_confirme, 1),
            pct_estime=round(pct_estime, 1),
            pct=round(pct_estime, 1),
            debit_mo_s=round(debit_lot, 2) if debit_lot is not None else None,
            eta_s=round(eta, 1) if eta is not None else None,
            eta_updated_ms=int(time.time() * 1000) if eta is not None else None,
            progression_ms=int(time.time() * 1000),
        )
        self.derniere_publication = maintenant


def _statut_alinasync_a_actualiser(rapport: dict[str, Any] | None) -> str | None:
    """Return a blocker when SAFE data exist but the current AlinaSync chain is not bound to them."""
    if not isinstance(rapport, dict):
        return None
    catalogue = rapport.get("catalogue_safe")
    catalogue = catalogue if isinstance(catalogue, dict) else {}
    alinasync = rapport.get("alinasync")
    alinasync = alinasync if isinstance(alinasync, dict) else {}
    physical = alinasync.get("sorties_physiques")
    physical = physical if isinstance(physical, dict) else {}
    rows = catalogue.get("lignes_déclarées")
    gzip_shards = physical.get("safe_gzip_fichiers")
    catalog_status = catalogue.get("statut")
    has_safe_scope = (
        catalog_status not in (None, "CATALOGUE_ABSENT_OU_NON_SÛR")
        or (type(rows) is int and rows > 0)
        or (type(gzip_shards) is int and gzip_shards > 0)
    )
    if not has_safe_scope:
        return None
    status = alinasync.get("statut")
    if status != "ALINASYNC_IDENTITES_PAR_SHARD_RECONCILIEES":
        return str(status or "ALINASYNC_NON_VERIFIE")
    return None


def _statut_index_local_a_reconcilier(rapport: dict[str, Any] | None) -> str | None:
    """Refuse un succès si des shards LOCAL physiques ne concordent pas avec leur index."""
    if not isinstance(rapport, dict):
        return None
    magasins = rapport.get("magasins_non_verifies")
    if not isinstance(magasins, dict):
        return None
    local = magasins.get("runtime/coffre_certifie/local")
    if not isinstance(local, dict):
        return None
    physique = local.get("inventaire_physique")
    if not isinstance(physique, dict):
        return "INVENTAIRE_LOCAL_NON_VERIFIE"
    reconciliation = physique.get("réconciliation_local_index")
    if not isinstance(reconciliation, dict):
        return "INDEX_LOCAL_NON_VERIFIE"
    statut = reconciliation.get("statut")
    if isinstance(statut, str) and statut in {
        "PARITÉ_ET_TAILLES_OK_SHA_NON_RELUS", "PARITÉ_ET_SHA_VÉRIFIÉS",
    }:
        return None
    if (statut == "INDEX_LOCAL_ABSENT_OU_NON_SÛR"
            and type(physique.get("fichiers")) is int and physique.get("fichiers") == 0
            and type(reconciliation.get("shards_physiques")) is int
            and reconciliation.get("shards_physiques") == 0):
        return None
    return statut if isinstance(statut, str) and statut else "INDEX_LOCAL_NON_VERIFIE"


def _code_final_certification(anomalies: list[dict[str, Any]],
                              rapport: dict[str, Any] | None) -> int:
    """0 means all required proofs current; 4 integrity issue; 5 stale/unproven AlinaSync.

    4/12/2026 : le défaut le plus GRAVE passe en premier. Avant, un reçu AlinaSync périmé (5) était rendu avant le
    contrôle d'intégrité du coffre LOCAL et pouvait cacher un code 4. Désormais 5 veut dire « LOCAL vérifié et sain,
    seul le reçu AlinaSync est à actualiser » : le Certificateur peut alors compresser (3bis) et déposer les données
    dérivées (3ter), qui ne touchent que le coffre LOCAL."""
    if _statut_index_local_a_reconcilier(rapport) is not None or anomalies:
        return 4
    if _statut_alinasync_a_actualiser(rapport) is not None:
        return 5
    return 0


def _finaliser_certification(root: Path, anomalies: list[dict[str, Any]],
                             rapport: dict[str, Any] | None,
                             resume: dict[str, Any], log,
                             stage_succes: str = "TERMINE") -> int:
    """Publie un résultat final identique, y compris si aucun nouveau shard n'a été scellé."""
    blocker = _statut_alinasync_a_actualiser(rapport)
    if blocker:
        _log(log, "  [INCOMPLET] Les données locales restent scellées, mais le SAFE AlinaSync "
                  f"n'est pas prouvé courant ({blocker}). Relancer AlinaSync, puis le Certificateur "
                  "manuellement ; aucune donnée n'est supprimée.")
    blocker_index = _statut_index_local_a_reconcilier(rapport)
    if blocker_index:
        magasins = rapport.get("magasins_non_verifies", {}) if isinstance(rapport, dict) else {}
        local = magasins.get("runtime/coffre_certifie/local", {}) if isinstance(magasins, dict) else {}
        physique = local.get("inventaire_physique", {}) if isinstance(local, dict) else {}
        reconciliation = physique.get("réconciliation_local_index", {}) if isinstance(physique, dict) else {}
        non_indexes = reconciliation.get("shards_physiques_non_indexés", 0)
        _log(log, f"  [INCOMPLET] L'index LOCAL ne concorde pas avec les shards présents ({blocker_index}) ; "
                  f"{non_indexes} shard(s) physique(s) non indexé(s) selon le dernier recensement. "
                  "Ils sont conservés sur disque et ne sont pas admis comme données certifiées.")
        exemples = reconciliation.get("exemples_non_indexés", [])
        if isinstance(exemples, list):
            affiches = [x for x in exemples[:5] if isinstance(x, str) and x]
            for chemin in affiches:
                _log(log, f"     à réconcilier : {chemin}")
            try:
                autres = max(0, int(non_indexes) - len(affiches))
            except (TypeError, ValueError):
                autres = 0
            if autres:
                _log(log, f"     ... et {autres} autre(s) shard(s) non listé(s) dans cet extrait.")
    code = _code_final_certification(anomalies, rapport)
    stage = ("ALINASYNC À ACTUALISER" if code == 5 else
             "INTEGRITE A CORRIGER" if code == 4 else stage_succes)
    _ecrire_statut(root, active=False, termine=True, code=code, pct=100.0,
                   stage=stage, eta_s=0.0, fichier="", resume=resume)
    return code


def main(argv: list[str] | None = None) -> int:
    """Un passage de certification. Quoi qu'il arrive — fin normale, erreur, Ctrl+C — les fichiers de travail du
    passage sont retirés avant de rendre la main."""
    a_fermer: list[Callable[[], None]] = []
    try:
        return _passage(argv, a_fermer)
    finally:
        for fermer in a_fermer:
            fermer()


def _retirer_si_vide(dossier: Path) -> None:
    with contextlib.suppress(OSError):            # absent, ou un autre fichier s'y trouve : on le laisse
        dossier.rmdir()


def _passage(argv: list[str] | None, a_fermer: list[Callable[[], None]]) -> int:
    p = argparse.ArgumentParser(description="Scelle les données locales certifiées dans le coffre-fort.")
    p.add_argument("--root", default=str(ROOT))
    p.add_argument("--tout", action="store_true",
                   help="scan RECURSIF du projet EN PLUS des dossiers de collecte (qui sont "
                        "toujours inventories, meme sans cette option)")
    # DANGER — NOM HISTORIQUE TROMPEUR. « reset-affichage » ne remet PAS un affichage à zéro :
    # il VIDE (tronque à 0 octet) les rubans de données vivants de runtime/data dont le scellage
    # a été vérifié par SHA. Le 19/11/2026 j'ai lancé ce drapeau en croyant nettoyer un simple
    # drapeau d'état ; seule l'interruption de la passe a évité la troncature. L'ancien nom est
    # CONSERVÉ (des appelants existent), mais l'alias explicite est désormais à préférer.
    p.add_argument("--reset-affichage", "--vider-flux-vivants-apres-scellage-verifie",
                   dest="reset_affichage", action="store_true",
                   help="DESTRUCTIF : vide (0 octet) les rubans vivants de runtime/data dont le "
                        "scellage est vérifié par SHA. Les données restent dans le coffre. "
                        "Ne PAS utiliser pour corriger un drapeau d'état.")
    p.add_argument("--now-ms", type=int, default=0, help="horloge injectable (tests)")
    p.add_argument("--famille", default="",
                   help="ne certifie que ces familles, séparées par des virgules (ex. snapshot,position) ; "
                        "vide = toutes (13/12/2026 : liste pour la voie rapide du labo de RATTRAPAGE.cmd)")
    p.add_argument("--budget-ticks-s", type=float, default=45.0,
                   help="duree maximale (s) consacree a verifier le magasin de ticks natifs a ce passage")
    p.add_argument("--nom", action="append", default=[],
                   help="ne certifie que les fichiers de ce nom (ex. vault_fills_live.jsonl) ; répétable")
    p.add_argument("--recensement", action="store_true",
                   help="recense les zones parcourues, scelle les oublis admissibles et declare les magasins hors "
                        "parcours dans COUVERTURE_PROJET.json")
    p.add_argument("--archives", action="store_true",
                   help="inclut les rubans des sessions archivées (rattrapage après correction d'une règle)")
    args = p.parse_args(argv)
    root = Path(args.root).resolve()
    coffre = root / COFFRE_RELDIR
    coffre.mkdir(parents=True, exist_ok=True)
    now_ms = args.now_ms or int(time.time() * 1000)
    from uuid import uuid4
    batch_id = f"{_horodate()}_{uuid4().hex[:8]}"  # unique même si 2 runs/seconde
    _ecrire_statut(root, active=True, stage="SCAN", batch_id=batch_id, pct=0.0,
                   i=0, n=0, fichier="", octets_faits=0, octets_total=0,
                   pct_confirme=0.0, pct_estime=0.0, octets_estimes_faits=0,
                   fichier_phase="RECENSEMENT", fichier_octets_lus=0,
                   fichier_octets_total=None, fichier_pct=None, fichier_lignes_lues=0,
                   fichier_debit_mo_s=None, eta_s=None, eta_updated_ms=None, debit_mo_s=0.0,
                   progression_ms=int(time.time() * 1000),
                   scan_entrees_vues=0, scan_donnees_trouvees=0, scan_dossiers_vus=0,
                   scan_fichiers_controle=0, scan_liens_non_suivis=0,
                   termine=False, code=None, resume=None)

    log_dir = root / LOG_RELDIR
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"certif_{batch_id}.log"
    etat_path = coffre / "SOURCES_TRAITEES.json"
    etat = _lire_json(etat_path) or {}

    # Un ENSEMBLE COMPACT, pas un `set` de tuples : l'identite d'un fill contient un hash de
    # 66 caracteres, et 27,5 millions d'entrees coutaient 8,9 Go -- de quoi faire tomber la machine
    # a 1,8 Go libres et menacer les collecteurs (18/11/2026, scellement arrete a 68,6 %).
    # Mesure : 323,2 octets/entree contre 16,4, soit x19,6. Meme reponse a `in` et `add`.
    # 3/12/2026 : un seul ensemble grossissait sans limite (3,2 Go pour 214,9 millions de lignes, le double à chaque
    # fusion). Mêmes réponses, mémoire bornée : voir MEMOIRE_IDENTITES_MAX plus haut.
    travail = root / TRAVAIL_RELDIR
    restes = retirer_les_restes(travail)          # fichiers de travail d'un passage tué (le verrou garantit qu'il est mort)
    deja_vus = IdentitesBornees(travail / f"{PREFIXE_DOSSIER}{batch_id}",
                                budget_octets=budget_des_identites(memoire_disponible_octets(), 0))
    a_fermer.append(deja_vus.fermer)
    a_fermer.append(lambda: _retirer_si_vide(travail))
    rubans_precharges: set = set()
    shards_fenetre: set = set()
    contenus_coffre = EnsembleDEntiers()          # 8 octets par empreinte, au lieu de 70 à 106 dans un `set`
    entrees_manifeste: list[dict[str, Any]] = []
    total = StatsCertif()
    scelles_pour_reset: list[Path] = []
    recensement_final: dict[str, Any] | None = None

    with log_path.open("w", encoding="utf-8") as log:
        _log(log, "============================================================")
        _log(log, "  CERTIFICATEUR DU COFFRE-FORT - donnees certifiees")
        _log(log, "============================================================")
        _log(log, "Ce que je fais : je passe en revue tes donnees, je GARDE")
        _log(log, "celles qui sont bonnes pour les tests (je les REPARE si besoin),")
        _log(log, "j'ECARTE les mauvaises (en disant pourquoi), et je range tout")
        _log(log, "dans le coffre-fort que le labo pourra utiliser.")
        _log(log, "")
        if restes["fichiers"]:
            _log(log, f"   (memoire) {restes['fichiers']:,} fichier(s) de travail d'un passage interrompu retire(s) "
                      f"({restes['octets'] / 1048576:.1f} Mo rendus au disque).")
        points_repris = _reprendre_les_points_inacheves(root, coffre, etat, log)
        # Lookup tables are per passage and never replace the durable registry. Recovery runs
        # first so the indexes reflect the exact repaired state and preserve insertion order.
        index_etat = _IndexEtatSources(etat)
        portee = "TOUT le projet" if args.tout else "la collecte en cours (runtime/data)"
        _log(log, f"ETAPE 1/3 - Je cherche les donnees dans : {portee}")
        def progression_scan(mesure: dict[str, Any]) -> None:
            _ecrire_statut(root, active=True, termine=False, batch_id=batch_id, **mesure)

        fichiers = collecter_fichiers(root, tout=args.tout, log=log, progression_cb=progression_scan)
        if args.tout:
            # Le scan récursif saute ``research_lab`` (où vit la microstructure) : sans ce retour
            # explicite aux dossiers de collecte, le mode par défaut du lanceur ne la verrait jamais.
            deja = {str(f[0]) for f in fichiers}
            fichiers += [f for f in collecter_fichiers(root, tout=False, progression_cb=progression_scan)
                         if str(f[0]) not in deja]
        if args.archives:
            deja = {str(f[0]) for f in fichiers}
            laisses = 0
            for f in collecter_archives(root):
                if str(f[0]) in deja:
                    continue
                if not args.nom and version_certificateur(f[0].name) <= 1:
                    # Session archivée, règle inchangée : ce ruban a été scellé à l'arrêt de sa
                    # session. Le relire en entier ne créerait que des doublons d'un lot à l'autre.
                    laisses += 1
                    continue
                fichiers.append(f)
            if laisses:
                _log(log, f"   -> {laisses} ruban(s) d'archive a regle inchangee laisses (deja scelles a "
                          f"l'arret de leur session ; --nom <fichier> pour en forcer un).")
        familles_demandees = {x.strip() for x in args.famille.split(",") if x.strip()}
        if familles_demandees:
            fichiers = [f for f in fichiers if f[1] in familles_demandees]
        if args.nom:
            fichiers = [f for f in fichiers if f[0].name in set(args.nom)]
        recensement_avant = None
        a_prouver_gz: set = set()
        if args.recensement:
            # 23/11/2026 -- AUCUNE DONNEE OUBLIEE. Le recensement parcourt TOUT le projet avec ses propres regles
            # (pas cette decouverte-ci, sinon la couverture serait de 100 % par construction) ; ce qu'il trouve en
            # zone de collecte, de famille connue et absent du coffre (« A_SCELLER ») rejoint CE passage. Les
            # sessions anterieures a la regle de l'archiveur (« A_PROUVER ») ne sont jamais rescellees a l'aveugle.
            from hl_observer.datasets import recensement_donnees as RD
            dernier_log_catalogue = 0
            dernier_log_recensement = 0.0
            memoire_magasins: dict[str, Any] = {}

            def progres_audit(evenement: dict[str, Any]) -> None:
                nonlocal dernier_log_catalogue, dernier_log_recensement
                maintenant = time.monotonic()
                stage = evenement.get("stage")
                if stage == "PARCOURS_PROJET":
                    entrees = int(evenement.get("entrees_vues") or 0)
                    dossiers = int(evenement.get("dossiers_vus") or 0)
                    donnees = int(evenement.get("fichiers_de_donnees") or 0)
                    controles = int(evenement.get("fichiers_de_controle") or 0)
                    liens = int(evenement.get("liens_symboliques_non_suivis") or 0)
                    chemin = str(evenement.get("chemin") or ".")
                    _ecrire_statut(root, active=True, stage="AUDIT_RECENSEMENT_LOCAL",
                                   scan_entrees_vues=entrees, scan_donnees_trouvees=donnees,
                                   scan_dossiers_vus=dossiers, scan_chemin=chemin,
                                   scan_fichiers_controle=controles, scan_liens_non_suivis=liens,
                                   progression_ms=int(time.time() * 1000))
                    if entrees == 0 or maintenant - dernier_log_recensement >= 2.0:
                        _log(log, f"  Audit local en direct : {entrees:,} entrées, {donnees:,} données, "
                                  f"{dossiers:,} dossiers | {chemin[-100:]}".replace(",", " "))
                        dernier_log_recensement = maintenant
                elif stage == "CATALOGUE_SAFE":
                    fait = int(evenement.get("partitions_faites") or 0)
                    total_partitions = int(evenement.get("partitions_total") or 0)
                    lignes = int(evenement.get("lignes_vérifiées") or 0)
                    _ecrire_statut(root, active=True, stage="AUDIT_CATALOGUE_SAFE",
                                   scan_catalog_partitions_faites=fait,
                                   scan_catalog_partitions_total=total_partitions,
                                   scan_catalog_lignes=lignes,
                                   progression_ms=int(time.time() * 1000))
                    if fait and (fait == total_partitions or fait - dernier_log_catalogue >= 10):
                        _log(log, f"  Catalogue SAFE : {fait}/{total_partitions} partitions vérifiées ; "
                                  f"{lignes:,} lignes lues.".replace(",", " "))
                        dernier_log_catalogue = fait
                elif stage == "PARCOURS_MAGASINS":
                    magasin = str(evenement.get("magasin") or "INCONNU")
                    dossiers = int(evenement.get("dossiers") or 0)
                    fichiers = int(evenement.get("fichiers") or 0)
                    chemin = str(evenement.get("chemin") or "")
                    _ecrire_statut(root, active=True, stage="AUDIT_MAGASINS",
                                   scan_magasin=magasin, scan_magasin_dossiers=dossiers,
                                   scan_magasin_fichiers=fichiers, scan_chemin=chemin,
                                   progression_ms=int(time.time() * 1000))
                    if maintenant - dernier_log_recensement >= 2.0 and _journal_sans_repetition(
                            log, f"  Audit magasin {magasin} : {fichiers:,} fichiers, "
                                 f"{dossiers:,} dossiers | {chemin[-100:]}".replace(",", " "), memoire_magasins,
                            maintenant):
                        dernier_log_recensement = maintenant

            _log(log, "  Audit indépendant du dépôt : le parcours local démarre (compteurs actualisés en direct).")
            debut_recensement = time.monotonic()
            # 6/12/2026 (« certification aussi » ultra rapide) : ici seuls servent les fichiers à sceller ou à prouver (le
            # PARCOURS) ; l'audit des magasins (24 à 27 min mesurées) est fait pour la couverture officielle : après le
            # scellement, ou, s'il n'y a rien de nouveau, juste avant de l'écrire (plus bas).
            recensement_avant = RD.recenser(root, progress_callback=progres_audit, travailleurs=_travailleurs_du_recensement(),
                                            audit_des_magasins=False)
            _log(log, f"  [durée] recensement avant le scellement : {time.monotonic() - debut_recensement:.0f} s")
            deja = {_cle_fichier(f[0]) for f in fichiers}
            ajoutes = 0
            # 23/11 : les archives .gz « à prouver » aussi -- ce passage précharge les identités du coffre sur leur
            # période (_precharger_identites_fenetre) : seules leurs lignes absentes entrent, jamais un doublon
            a_prouver_gz = {_cle_fichier(root / a["fichier"]) for a in recensement_avant.get("a_prouver_gz", [])}
            for a in recensement_avant["a_sceller"] + recensement_avant.get("a_prouver_gz", []):
                chemin = root / a["fichier"]
                if _cle_fichier(chemin) not in deja and (not familles_demandees or a["famille"] in familles_demandees):
                    fichiers.append((chemin, a["famille"], a["source"]))
                    deja.add(_cle_fichier(chemin))
                    ajoutes += 1
            _log(log, f"   -> recensement des zones parcourues ({recensement_avant['duree_s']} s, "
                      f"{recensement_avant['fichiers_de_donnees']:,} fichiers de donnees, couverture du parcours "
                      f"{recensement_avant['couverture_pct']} %) : {ajoutes} fichier(s) oublie(s) ajoute(s) a ce passage.")
        # COUVERTURE : ce que je vois mais ne certifie pas, et pourquoi (jamais en silence).
        non_certifies = recenser_non_certifies(root, archives=args.archives)
        inconnus = [l for l in non_certifies if l["categorie"] == "INCONNU"]
        _ecrire_json_atomique(coffre / "COUVERTURE.json", {
            "schema": "hypersmart.coffre_certifie.couverture.v1", "genere_ms": now_ms,
            "certifiables": sorted({f"{f[0].name} -> {f[1]}" for f in fichiers}),
            "non_certifies": non_certifies, "inconnus": len(inconnus),
        })
        if non_certifies:
            _log(log, f"   -> {len(non_certifies)} type(s) de fichier de collecte NON certifie(s) :")
            for ligne in non_certifies:
                _log(log, f"      [{ligne['categorie']}] {ligne['fichier']} "
                          f"({ligne['octets'] / 1048576:.1f} Mo) - {ligne['motif']}")
        if inconnus:
            _log(log, f"   [!] {len(inconnus)} flux INCONNU(S) : le certificateur doit apprendre a les traiter.")
        total_octets = 0
        for f, _, _ in fichiers:
            try:
                total_octets += f.stat().st_size
            except OSError:
                pass
        total_octets = total_octets or 1
        # 4/12/2026 (n° 294) : « reste ~X » faux d'un facteur ~100 — les fichiers inchangés, passés en un instant,
        # gonflaient la vitesse. Ils sont classés d'avance (taille et date égales au registre), sans rien lire, et
        # seule la vitesse du VRAI travail est extrapolée (``estimation_reste``). Affichage seulement.
        tailles_estimees: dict[str, int] = {}
        sautes_prevus: set[str] = set()
        for f, _, _ in fichiers:
            try:
                etat_f = _etat_source(f)
            except OSError:
                continue
            cle_f = str(f.relative_to(root)) if root in f.parents else str(f)
            tailles_estimees[cle_f] = int(etat_f["taille"])
            ancien_f = etat.get(cle_f)
            if (isinstance(ancien_f, dict) and ancien_f.get("taille") == etat_f["taille"]
                    and ancien_f.get("mtime_ms") == etat_f["mtime_ms"]
                    and int(ancien_f.get("certif_version", 1)) >= version_certificateur(f.name)):
                sautes_prevus.add(cle_f)
        estimateur = EstimateurReste(tailles_estimees, probablement_sautes=sautes_prevus)
        n = len(fichiers)
        _log(log, f"   -> {n} fichier(s) a certifier, {total_octets / 1048576:.1f} Mo a examiner.")
        _log(log, "")
        _log(log, "ETAPE 2/3 - Je certifie chaque fichier (% = progression totale) :")
        t0 = time.monotonic()
        faits_octets = 0
        entrees_checkpoint_index = 0
        _ecrire_statut(root, active=True, stage="CERTIFICATION", n=n,
                       octets_total=total_octets, pct=0.0, pct_confirme=0.0,
                       pct_estime=0.0, octets_estimes_faits=0, pct_mode="CONFIRME_ET_FICHIER",
                       i=0, fichier_phase="PREPARATION", fichier_octets_lus=0,
                       fichier_octets_total=None, fichier_pct=None, fichier_lignes_lues=0,
                       fichier_debit_mo_s=None, eta_s=None, eta_updated_ms=None,
                       progression_ms=int(time.time() * 1000))
        # 5/12/2026 — scellement sur plusieurs cœurs (Florent : « une certification plus rapide sans rien casser ni
        # dégrader ») : le travail propre à chaque ligne part dans des processus de travail ; les décisions de doublon et
        # l'écriture restent ici, dans l'ordre. Même résultat ligne à ligne ; COFFRE_SANS_PARALLELE=1 rend l'ancien mode.
        try:
            import scellement_parallele as SP
        except ImportError:                       # module absent (copie partielle du projet) : le scellement d'avant
            SP = None
        pool_scellement = None
        n_travailleurs = SP.travailleurs_conseilles() if SP is not None else 0
        if n_travailleurs and fichiers and SP.utilisable(deja_vus):
            try:
                pool_scellement = SP.ouvrir(n_travailleurs)
                a_fermer.append(lambda: pool_scellement.shutdown(wait=True, cancel_futures=True))
                _log(log, f"   Scellement sur {n_travailleurs} coeurs de travail (meme resultat, ligne a ligne).")
            except Exception as exc:  # noqa: BLE001 — sans processus de travail : le scellement d'avant, identique
                pool_scellement = None
                _log(log, f"   Scellement sur un seul coeur ({type(exc).__name__}) : meme resultat, plus lent.")
        for i, (source, famille, source_tag) in enumerate(fichiers, 1):
            try:
                src_etat = _etat_source(source)
            except OSError:
                continue
            # La mémoire des identités suit celle de la machine, fichier après fichier : collecteurs et labo d'abord.
            deja_vus.fixer_le_budget(budget_des_identites(memoire_disponible_octets(), deja_vus.octets_en_memoire))
            if i % MEMOIRE_DITE_TOUS_LES == 0:
                memoire = deja_vus.bilan()
                _log(log, f"   (memoire) fichier {i}/{n} : identites {memoire['octets_en_memoire'] / 1048576:.1f} Mo en "
                          f"memoire (budget {memoire['budget_octets'] / 1048576:.0f} Mo), "
                          f"{memoire['octets_sur_disque'] / 1048576:.1f} Mo sur disque ; contenus du coffre "
                          f"{contenus_coffre.octets_estimes() / 1048576:.1f} Mo.")
            # Les collecteurs continuent d'écrire pendant ce lot. L'horloge de validité
            # doit suivre la frontière du fichier capturée ici, pas le début du lot.
            # --now-ms reste une horloge fixe injectable pour les tests/replays.
            source_cutoff_ms = args.now_ms if args.now_ms else int(time.time() * 1000)
            taille = src_etat["taille"]
            if source.suffix == ".gz":  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
                taille_logique, exacte = _longueur_claire(source)
                total_logique = taille_logique if exacte else None
            else:
                total_logique = taille
            pct = faits_octets / total_octets * 100
            ecoule = time.monotonic() - t0
            estimateur.fichier_commence(str(source.relative_to(root)) if root in source.parents else str(source),
                                        ecoule_s=ecoule)
            eta = estimateur.reste_s(ecoule_s=ecoule)
            tete = f"[{pct:4.0f}% | {i}/{n} | reste " + (f"~{_fmt_duree(eta)}]" if eta is not None else "a estimer]")
            _log(log, f"{tete} {source.name}  ({taille / 1048576:.1f} Mo)")
            _ecrire_statut(root, active=True, stage="CERTIFICATION", i=i, n=n,
                           fichier=source.name, pct=round(pct, 1), pct_confirme=round(pct, 1),
                           pct_estime=round(pct, 1), octets_estimes_faits=faits_octets,
                           octets_faits=faits_octets, octets_total=total_octets,
                           eta_s=round(eta, 1) if eta is not None else None,
                           eta_updated_ms=int(time.time() * 1000) if eta is not None else None,
                           progression_ms=int(time.time() * 1000), batch_id=batch_id,
                           fichier_phase="PREPARATION", fichier_octets_lus=0,
                           fichier_octets_total=total_logique, fichier_pct=0.0,
                           fichier_lignes_lues=0, fichier_debit_mo_s=None,
                           debit_mo_s=round((faits_octets / 1048576) / ecoule, 2) if ecoule > 0 else 0.0,
                           memoire_identites_mo=round(deja_vus.octets_en_memoire / 1048576, 1),
                           memoire_contenus_mo=round(contenus_coffre.octets_estimes() / 1048576, 1))
            suivi_fichier = _ProgressionFichier(
                root, batch_id=batch_id, fichier=source.name, index=i, nombre=n,
                total_source=total_octets, source_terminee=faits_octets,
                taille_source=taille, debut_lot=t0,
            )

            def progression_hash_source(lus: int) -> None:
                suivi_fichier.publier("HASH SOURCE", lus, total_logique)

            cle_src = str(source.relative_to(root)) if root in source.parents else str(source)
            # Le hash et la lecture portent sur le même préfixe d'un ruban vivant.
            sha_src = (_sha256_contenu_source(source, progression=progression_hash_source)
                       if source.suffix == ".gz"  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
                       else _sha256_prefixe(source, taille, progression=progression_hash_source))
            ancien = etat.get(cle_src)
            version = version_certificateur(source.name)
            if ancien and ancien.get("sha256") == sha_src and int(ancien.get("certif_version", 1)) >= version:
                _log(log, "        deja certifie (inchange depuis la derniere fois) - je passe.")
                suivi_fichier.publier("DÉJÀ CERTIFIÉ", total_logique or taille, total_logique)
                faits_octets += taille
                continue
            debut, fin = 0, None
            frontiere = None
            if True:
                # Même contenu déjà scellé sous un autre chemin (ruban déplacé en archive) :
                # le resceller ne créerait que des doublons d'un lot à l'autre.
                jumeau = next(((c, e) for c, e in index_etat.avec_sha(sha_src)
                               if c != cle_src and int(e.get("certif_version", 1)) >= version), None)
                if jumeau is not None:
                    cle_jumeau, entree_jumeau = jumeau
                    _log(log, f"        meme contenu deja certifie ({Path(cle_jumeau).name}) - je passe.")
                    etat[cle_src] = {"sha256": sha_src, **src_etat, "batch": entree_jumeau.get("batch"),
                                     "meme_contenu_que": cle_jumeau, "certif_version": version,
                                     "prefixe_octets": entree_jumeau.get("prefixe_octets"),
                                     "prefixe_sha256": entree_jumeau.get("prefixe_sha256")}
                    index_etat.mettre_a_jour(cle_src, etat[cle_src])
                    suivi_fichier.publier("DOUBLON VÉRIFIÉ", total_logique or taille, total_logique)
                    faits_octets += taille
                    continue
                # ``fin`` fige la lecture à la taille observée maintenant ; ``frontiere`` (dernier
                # saut de ligne) borne le préfixe réputé scellé : une ligne finale encore en
                # cours d'écriture sera relue complète au prochain passage.
                if source.suffix != ".gz":  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
                    fin = taille
                    frontiere = _fin_derniere_ligne(source, taille)
                    if "archive" in source.parts:
                        # Session ARCHIVÉE : ruban figé, rien n'y est en cours d'écriture. Sa dernière ligne
                        # est complète même sans retour final ; le préfixe scellé couvre tout ce qui est lu.
                        frontiere = taille
                    else:
                        # 23/11/2026 -- LA LECTURE S'ARRÊTE À LA FRONTIÈRE. Avant, elle allait jusqu'à `taille` et
                        # le préfixe réputé scellé s'arrêtait à la frontière : une dernière ligne complète mais
                        # sans retour était déposée MAINTENANT puis UNE SECONDE FOIS au passage suivant (doublon),
                        # et une ligne coupée en cours d'écriture partait en quarantaine pour rien. Trouvé par
                        # tests/test_archive_gzip_blocs.py. Ce que `_lire_lignes` promettait déjà : « une ligne
                        # encore en cours d'écriture n'est ni lue ni mise en quarantaine ».
                        fin = frontiere
                debut = _reprise_append_only(
                    source, frontiere, etat, version=version,
                    progression=lambda lus, total: suivi_fichier.publier(
                        "VÉRIFICATION PRÉFIXE", lus, total
                    ),
                    index=index_etat,
                )
                rattrapage = False
                if version > 1 and not debut and frontiere is not None:
                    # Règle de certification corrigée : je relis TOUT le ruban, mais les lignes
                    # déjà déposées par un lot précédent ne doivent pas l'être une seconde fois.
                    lots = _lots_ayant_scelle(source, sha_src, frontiere, etat, index_etat)
                    if rattrapage_par_identite(source.name) and (lots or "archive" in source.parts):
                        # C'est l'IDENTITE qui a ete corrigee : tout ce que ce ruban a deja depose
                        # (tous lots) est precharge, et seules les lignes que l'ancienne identite
                        # confondait avec une autre sont deposees.
                        connues = _precharger_identites_du_ruban(coffre, source, famille, deja_vus, rubans_precharges)
                        if connues is None:
                            _log(log, "        [!] un lot de ce ruban est en ligne mais n'a pas pu revenir identique "
                                      "de GitHub : je ne depose RIEN ; il reste a prouver.")
                            faits_octets += taille
                            continue
                        rattrapage = True
                        _log(log, f"        rattrapage d'identite (regle v{version}) : {connues:,} ligne(s) deja au "
                                  f"coffre prechargee(s) ; seules les lignes confondues a tort sont deposees.")
                    elif lots:
                        connues = _precharger_identites(coffre, lots, source, famille, deja_vus)
                        if connues is None:
                            _log(log, "        [!] un lot ayant scelle ce fichier est en ligne mais n'a pas pu revenir "
                                      "identique de GitHub : je ne depose RIEN ; il reste a prouver.")
                            faits_octets += taille
                            continue
                        _log(log, f"        regle de certification mise a jour (v{version}) : je reprends ce "
                                  f"fichier ; {connues:,} ligne(s) deja au coffre ne seront pas dupliquees.")
                    elif "archive" in source.parts:
                        # Session archivée (donc scellée à son arrêt avec l'ancienne règle) dont le
                        # lot exact n'est plus identifiable : je ne dépose que ce que cette règle
                        # rejetait à tort ; le reste est déjà au coffre.
                        rattrapage = True
                        _log(log, f"        rattrapage (regle v{version}) : seules les lignes rejetees "
                                  f"a tort par l'ancienne regle sont deposees.")
                # 23/11/2026 (soir) -- RUBAN REECRIT. `tools/backfill_vault_fills.py` reecrit vault_episodes.jsonl EN
                # ENTIER a chaque collecte (write_text) : son debut ne correspond jamais au prefixe scelle, et chaque
                # passage le rescellait en entier -- 60 % des lignes fills_backfill du coffre etaient en double (mesure :
                # tools/auditer_doublons_coffre.py). Un ruban en clair qui n'est PAS remis a zero apres scellement
                # (hors FLUX_VIVANTS) et dont le prefixe n'est plus reconnu est traite comme une rotation.
                if (not debut and not rattrapage and (source.suffix == ".gz" or source.name not in FLUX_VIVANTS)  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
                        and (_cle_fichier(source) in a_prouver_gz
                             or index_etat.prefixes_candidates(source, version, 1))):
                    # 23/11/2026 -- ROTATION D'UN RUBAN SCELLE AU FIL DE L'EAU, PREFIXE NON RECONNU. Sans cela,
                    # elle se rescellait EN ENTIER (vu le 23/11 : 148 526 micro-BBO et 784 648 BBO redeposes). Les
                    # identites du coffre sur SA periode sont prechargees : seules les lignes absentes entrent.
                    rendues = _borner_les_contenus(contenus_coffre, shards_fenetre, plafond=CONTENUS_MAX)
                    if rendues:
                        _log(log, f"        (memoire) {rendues:,} empreinte(s) de contenu rendue(s) ; celles de la periode "
                                  "de ce fichier sont relues au coffre.")
                    connues = _precharger_identites_fenetre(
                        coffre, source, famille, contenus_coffre, shards_fenetre,
                        entrees_en_cours=entrees_manifeste, batch_id=batch_id,
                    )
                    if connues is None:
                        _log(log, "        [!] archive a prouver sans aucun horodatage lisible, ou fragment du coffre "
                                  "de sa periode introuvable (ni disque ni GitHub) : je ne depose RIEN ; elle reste "
                                  "a prouver.")
                        faits_octets += taille
                        continue
                    _log(log, f"        rotation d'un ruban deja scelle, prefixe non reconnu : {connues:,} identite(s) "
                              f"du coffre prechargee(s) sur sa periode ; seules les lignes absentes sont deposees.")
                if debut:
                    _log(log, f"        ruban deja certifie jusqu'a {debut / 1048576:.1f} Mo : "
                              f"je ne scelle que la suite.")
            entree = sceller_fichier(
                source, coffre, batch_id, source_tag=source_tag, famille=famille,
                now_ms=source_cutoff_ms, deja_vus=deja_vus, log=log, prefixe=tete,
                debut_octets=debut, fin_octets=fin, rattrapage=rattrapage,
                expected_source_sha256=sha_src, source_snapshot_octets=taille,
                contenus_coffre=contenus_coffre,
                progression_cb=suivi_fichier.publier,
                pool=pool_scellement,
            )
            faits_octets += taille
            if entree is not None:
                entree["source_cutoff_ms"] = source_cutoff_ms
                entrees_manifeste.append(entree)
                st = entree.get("stats", {})
                total.entrees += st.get("entrees", 0)
                total.passes += st.get("passes", 0)
                total.repares += st.get("repares", 0)
                total.quarantaine += st.get("quarantaine", 0)
                total.doublons += st.get("doublons", 0)
                for raison, count in st.get("raisons", st.get("raisons_top", {})).items():
                    total.raisons[raison] = total.raisons.get(raison, 0) + count
                if entree.get("deposes") and source.name in FLUX_VIVANTS and source.parent.name == "data":
                    scelles_pour_reset.append(source)
            etat[cle_src] = {"sha256": sha_src, **src_etat, "batch": batch_id, "certif_version": version}
            # Historique des préfixes scellés sous ce chemin : quand le ruban actif repart de zéro
            # (rotation), l'ancienne identité reste connue pour reconnaître l'archive tournante.
            historique = list((ancien or {}).get("prefixes_precedents") or [])
            if ancien and ancien.get("prefixe_octets") and ancien.get("prefixe_sha256"):
                historique.insert(0, [int(ancien["prefixe_octets"]), str(ancien["prefixe_sha256"])])
            if historique:
                # 23/11/2026 -- 8 -> PREFIXES_GARDES. Avec 8, un certificateur bloque plus d'une heure laissait
                # s'empiler plus de 8 rotations : la plus ancienne n'etait plus reconnue et se rescellait EN
                # ENTIER (2 rotations micro_bbo du 23/11 : 49 086 lignes deja au coffre, redeposees).
                etat[cle_src]["prefixes_precedents"] = historique[:PREFIXES_GARDES]
            if fin is not None:
                # identité du préfixe scellé : base de la reprise incrémentale au prochain passage
                etat[cle_src]["prefixe_octets"] = frontiere
                etat[cle_src]["prefixe_sha256"] = _sha256_prefixe(
                    source, frontiere,
                    progression=lambda lus: suivi_fichier.publier("HASH PRÉFIXE FINAL", lus, frontiere),
                )
            index_etat.mettre_a_jour(cle_src, etat[cle_src])
            if entree is not None:
                # 3/12/2026 -- LE MANIFESTE PORTE L'ENTRÉE DU REGISTRE. Manifeste, index et registre des sources sont
                # trois fichiers écrits l'un après l'autre : un arrêt entre deux les laisse en désaccord. Le 3/12 (et le
                # 2/12), le passage est mort après le manifeste : son dernier shard est resté hors de l'index. Mort une
                # seconde plus tard — index écrit, registre non — un ruban vivant aurait vu sa suite scellée DEUX fois,
                # les deux copies indexées (tests/test_certificateur_memoire_bornee.py). Le manifeste, écrit en premier,
                # devient le point de non-retour : il porte ce que le registre doit recevoir, et le passage suivant
                # termine ce qui manque (`_reprendre_les_points_inacheves`).
                entree["cle_source"] = cle_src
                entree["etat_source"] = dict(etat[cle_src])
            if entrees_manifeste:
                # Le manifeste cumulatif reste durable après chaque fichier et sert de journal
                # de reprise ; le gros index et le registre sont consolidés par petits groupes.
                manifeste_partiel = {
                    "schema": "hypersmart.coffre_certifie.local.v1",
                    "batch_id": batch_id, "tier": "LOCAL",
                    "reconciliation_status": "LOCAL_UNRECONCILED",
                    "genere_ms": now_ms, "git_head": None,
                    "mode": "tout" if args.tout else "runtime_data",
                    "fichiers": entrees_manifeste, "total": total.resume(),
                    "non_certifies": non_certifies, "en_cours": True,
                }
                _ecrire_json_atomique(coffre / "local" / "manifests" / f"{batch_id}.json", manifeste_partiel)
                n_entrees = len(entrees_manifeste)
                if (n_entrees == 1 or n_entrees % LOCAL_INDEX_CHECKPOINT_EVERY == 0
                        or entree is None):
                    _maj_local_index(coffre, manifeste_partiel)
                    _ecrire_json_atomique(etat_path, etat)
                    entrees_checkpoint_index = n_entrees

        # Publier le dernier groupe avant de marquer le manifeste terminé. Une panne entre
        # ce point et la clôture reste récupérable depuis le manifeste cumulatif.
        if entrees_manifeste and entrees_checkpoint_index < len(entrees_manifeste):
            _maj_local_index(coffre, manifeste_partiel)
            _ecrire_json_atomique(etat_path, etat)
            entrees_checkpoint_index = len(entrees_manifeste)

        if pool_scellement is not None:
            pool_scellement.shutdown(wait=True)       # mémoire des processus de travail rendue avant le recensement
            if SP.lots_refaits_ici():
                _log(log, f"   ATTENTION : {SP.lots_refaits_ici()} lot(s) refait(s) sur le coeur principal (processus de "
                          "travail tombes) : meme resultat, plus lent.")
        memoire = deja_vus.bilan()
        _log(log, f"   (memoire) identites du passage : {memoire['identites']:,} en {memoire['tranches']:,} tranche(s) ; "
                  f"{memoire['octets_en_memoire'] / 1048576:.1f} Mo en memoire a la fin (budget "
                  f"{memoire['budget_octets'] / 1048576:.0f} Mo) ; {memoire['deversements']:,} rangement(s) sur disque, "
                  f"{memoire['rechargements']:,} relecture(s).")
        deja_vus.fermer()                          # plus aucune ligne à comparer : les fichiers de travail s'en vont
        _retirer_si_vide(travail)
        if not entrees_manifeste:
            # Rien de nouveau (tout sauté/inchangé) : ne touche PAS aux index existants.
            _ecrire_json_atomique(etat_path, etat)
            _log(log, "")
            _log(log, "Rien de nouveau : toutes les donnees etaient deja dans le coffre. Rien a faire.")
            if points_repris:
                # La reprise a pu réparer LOCAL_INDEX juste avant ce scan sans créer de nouveau lot.
                # Le catalogue unifié doit donc être rafraîchi pour que le laboratoire voie le shard repris.
                _maj_coffre_index(root, coffre)
                _log(log, f"   -> catalogue unifie du labo actualise apres la reprise de {points_repris} shard(s).")
            if not (args.nom or args.famille):
                _verifier_magasin_ticks(root, coffre, args.budget_ticks_s, log)
            if args.recensement and recensement_avant is not None:
                # 6/12/2026 : la couverture officielle porte TOUJOURS l'audit complet (magasins compris)
                debut_recensement = time.monotonic()
                recensement_avant = RD.recenser(root, progress_callback=progres_audit,
                                                travailleurs=_travailleurs_du_recensement())
                _log(log, f"  [durée] recensement complet (rien de nouveau) : {time.monotonic() - debut_recensement:.0f} s")
                RD.ecrire_rapport(root, recensement_avant)
            code_final = _finaliser_certification(
                root, [], recensement_avant, total.resume(), log, stage_succes="RIEN DE NOUVEAU",
            )
            return code_final

        # Manifeste du lot
        manifeste = {
            "schema": "hypersmart.coffre_certifie.local.v1",
            "batch_id": batch_id, "tier": "LOCAL",
            "reconciliation_status": "LOCAL_UNRECONCILED",
            "genere_ms": now_ms, "git_head": _git_head(root),
            "mode": "tout" if args.tout else "runtime_data",
            "fichiers": entrees_manifeste, "total": total.resume(),
            "non_certifies": non_certifies,
        }
        anomalies = verifier_lot(root, entrees_manifeste)
        manifeste["integrite"] = {"verifie": True, "anomalies": anomalies}
        _maj_local_index(coffre, manifeste)
        # Le catalogue et le registre sont durables avant le marqueur de fin. Si l'écriture
        # du manifeste final échoue, son état en_cours permet encore une reprise idempotente.
        _ecrire_json_atomique(coffre / "local" / "manifests" / f"{batch_id}.json", manifeste)
        if anomalies:
            _log(log, "")
            _log(log, f"[INTEGRITE] {len(anomalies)} anomalie(s) dans ce lot - a corriger avant usage :")
            for anomalie in anomalies[:20]:
                _log(log, f"   - {anomalie}")
        _log(log, "")
        _log(log, "ETAPE 3/3 - Je range le coffre et je recense les donnees GitHub deja certifiees...")
        _maj_coffre_index(root, coffre)
        if not (args.nom or args.famille):
            _verifier_magasin_ticks(root, coffre, args.budget_ticks_s, log)
        _journaliser(coffre, manifeste)
        _ecrire_json_atomique(etat_path, etat)

        # DESTRUCTIF, fail-closed : ne vide QUE des rubans dont le shard scellé a été vérifié
        # par SHA. On l'annonce fort dans le log : c'est une troncature de données vivantes,
        # pas un réglage d'affichage (cf. le nom historique trompeur du drapeau).
        if args.reset_affichage and scelles_pour_reset:
            _log(log, f"  [RESET] DESTRUCTIF : {len(scelles_pour_reset)} ruban(s) vivant(s) vont "
                      f"etre VIDES (0 octet) ; leurs donnees sont deja scellees et verifiees.")
            for src in scelles_pour_reset:
                try:
                    src.write_text("", encoding="utf-8")
                    _log(log, f"  [RESET] {src.name} remis à zéro (données dans le coffre)")
                except OSError as exc:
                    _log(log, f"  [RESET-KO] {src.name}: {exc}")

        coffre_index = _lire_json(coffre / "COFFRE_INDEX.json") or {}
        tiers = coffre_index.get("tiers", {})
        local_t = tiers.get("LOCAL", {})
        safe_t = tiers.get("SAFE_CLOUD", {})
        _log(log, "")
        _log(log, "============================================================")
        _log(log, "  TERMINE - voici le bilan")
        _log(log, "============================================================")
        _log(log, f"  Donnees examinees      : {total.entrees:,}")
        _log(log, f"  Gardees dans le coffre : {total.deposes():,}  (dont {total.repares:,} reparees)")
        _log(log, f"  Ecartees (mauvaises)   : {total.quarantaine:,}")
        _log(log, f"  Doublons ignores       : {total.doublons:,}")
        _log(log, "")
        _log(log, f"  Tier LOCAL  : {local_t.get('deposes', 0):,} donnees | "
                  f"{len(local_t.get('coins', []))} coins | {len(local_t.get('jours', []))} jours")
        if safe_t.get("present"):
            _log(log, f"  SAFE catalogue actif : {safe_t.get('catalogue_safe_shards', 0):,} shards / "
                      f"{safe_t.get('catalogue_safe_octets_logiques', 0) / 1e9:.2f} Go logiques | "
                      f"{safe_t.get('catalogue_safe_assets_exterieurs', 0):,} assets externes | "
                      f"{safe_t.get('catalogue_safe_releases', 0):,} releases | "
                      f"{safe_t.get('catalogue_safe_n_familles', 0)} familles | "
                      f"SHA {str(safe_t.get('catalog_sha256') or '')[:12]}")
            _log(log, f"  Sous-ensemble Copy-Vault : {safe_t.get('shards_safe', 0):,} shards / "
                      f"{safe_t.get('copy_vault', {}).get('octets_logiques', 0) / 1e6:.2f} Mo")
            graphique = safe_t.get("series_temporelles_pour_graphiques", {})
            _log(log, f"  Séries temporelles SAFE pour graphiques : {graphique.get('shards', 0):,} shards ; "
                      f"chandelles OHLC déjà présentes : {graphique.get('shards_chandelles_ohlc', 0):,}")
            for family, counts in (safe_t.get("catalogue_safe_par_famille") or {}).items():
                _log(log, f"     SAFE {family:<24} {counts.get('shards', 0):>9,} shards | "
                          f"{counts.get('octets', 0) / 1e9:>8.2f} Go")
            alinasync = safe_t.get("alinasync", {})
            restore = alinasync.get("restauration", {})
            unpack = alinasync.get("decompression", {})
            _log(log, f"  AlinaSync — restauration : {restore.get('statut', 'INCONNU')} "
                      f"({restore.get('assets_verifies_rapportes', 'inconnu')} assets historiques rapportés)")
            if restore.get("empreinte_assets_catalogue_alignee") is True:
                _log(log, f"  Vérification du manifeste d'assets : {restore.get('assets_actifs_catalogue', 0):,}/"
                          f"{restore.get('assets_actifs_catalogue', 0):,} identités, tailles et SHA correspondent "
                          "au reçu historique (comparaison de reçus, sans nouveau rehash).")
            elif restore.get("assets_actifs_catalogue") is not None:
                _log(log, f"  Vérification du manifeste d'assets : {restore.get('assets_actifs_non_couverts_par_recu', 0):,} "
                          "assets absents et "
                          f"{restore.get('assets_actifs_sha_ou_taille_differents', 0):,} tailles/SHA différents du reçu.")
            _log(log, f"  AlinaSync — JSONL : {unpack.get('statut', 'INCONNU')} "
                      f"({unpack.get('shards_unpack_rapportes', 'inconnu')} shards rapportés, "
                      f"scope {unpack.get('scope_unpack', 'inconnu')})")
            if restore.get("empreinte_assets_catalogue_alignee") is not True:
                absents = restore.get("assets_actifs_non_couverts_par_recu")
                differents = restore.get("assets_actifs_sha_ou_taille_differents")
                _log(log, "  DONNÉES ALINASYNC À CERTIFIER : le dernier reçu ne couvre pas tous les assets SAFE "
                          "actifs (asset nouveau ou reçu incomplet). Le laboratoire reste fail-closed ; "
                          "relance AlinaSync puis le Certificateur manuellement. Rien n'est supprimé.")
                if type(absents) is int or type(differents) is int:
                    _log(log, f"     Non couverts : {absents if type(absents) is int else 'inconnu'} ; "
                              f"taille/SHA différents : {differents if type(differents) is int else 'inconnu'}.")
            elif restore.get("statut") != "LIE_AU_CATALOGUE_ACTIF_SANS_REHASH" or \
                    unpack.get("statut") != "LIE_AU_CATALOGUE_ACTIF_SANS_REHASH":
                if restore.get("empreinte_assets_catalogue_alignee") is True:
                    _log(log, "  ATTENTION : les assets correspondent au manifeste actif, mais le SHA racine du reçu "
                              "est ancien ; le labo reste fail-closed jusqu'à actualisation AlinaSync. Rien n'est supprimé.")
                else:
                    _log(log, "  ATTENTION : les reçus AlinaSync ne prouvent pas l'accès du labo au SAFE actif ; "
                              "aucune donnée n'est supprimée, le SAFE reste fermé jusqu'à resynchronisation vérifiée.")
        _log(log, "")
        _log(log, "  Les donnees ecartees sont rangees (avec la raison) dans :")
        _log(log, "     runtime\\coffre_certifie\\quarantine\\")
        _log(log, "  Les données LOCAL certifiées sont indexées pour le labo ; le SAFE cloud suit ses reçus séparément.")
        _log(log, f"  Coffre : {coffre}")
        if args.recensement:
            # couverture APRES ce passage : ce qui vient d'etre scelle n'est plus « oublie »
            from hl_observer.datasets import recensement_donnees as RD

            debut_recensement = time.monotonic()
            apres = RD.recenser(root, progress_callback=progres_audit, travailleurs=_travailleurs_du_recensement())
            _log(log, f"  [durée] recensement après le scellement : {time.monotonic() - debut_recensement:.0f} s")
            recensement_final = apres
            apres["avant_ce_passage"] = {k: recensement_avant[k] for k in ("couverture_pct", "totaux")}                 if recensement_avant else None
            RD.ecrire_rapport(root, apres)
            _log(log, "")
            _log(log, f"  COUVERTURE DES ZONES PARCOURUES : {apres['couverture_pct']} % des "
                      f"{apres['fichiers_de_donnees']:,} fichiers de donnees "
                      f"({'100 % du parcours' if apres['cent_pour_cent_parcours'] else 'reste a traiter'}) -> "
                      f"runtime/coffre_certifie/COUVERTURE_PROJET.json")
            if apres.get("fichiers_de_controle"):
                _log(log, f"  Reçus, catalogues et sidecars inventoriés séparément : "
                          f"{apres['fichiers_de_controle']:,} fichier(s), "
                          f"{int(apres.get('octets_de_controle') or 0):,} octets.")
            liens_non_suivis = int(apres.get("liens_symboliques_non_suivis") or 0)
            if liens_non_suivis:
                _log(log, f"  PARCOURS INCOMPLET : {liens_non_suivis} lien(s) symbolique(s) non suivi(s) ; "
                          "ces chemins ne sont pas déclarés couverts.")
                for chemin in apres.get("echantillons_liens_symboliques", [])[:5]:
                    _log(log, f"     LIEN A EXAMINER : {chemin}")
            alinasync = apres.get("alinasync") or {}
            if alinasync:
                physique_alinasync = alinasync.get("sorties_physiques") or {}
                _log(log, f"  AlinaSync : {alinasync.get('statut', 'NON VÉRIFIÉ')} | "
                          f"mode {alinasync.get('mode', 'INCONNU')} | "
                          f"{physique_alinasync.get('jsonl_fichiers', 0):,} JSONL / "
                          f"{physique_alinasync.get('preuves_fichiers', 0):,} preuves ; "
                          f"{alinasync.get('raison', 'état non détaillé')}.")
                gzip_physiques = alinasync.get("shards_safe_gzip_physiques")
                gzip_attendus = alinasync.get("shards_catalogue_certifies")
                gzip_octets = alinasync.get("octets_safe_gzip_physiques")
                gzip_physiques_txt = (f"{gzip_physiques:,}" if type(gzip_physiques) is int
                                       else "INCONNU")
                gzip_attendus_txt = (f"{gzip_attendus:,}" if type(gzip_attendus) is int
                                      else "INCONNU")
                gzip_octets_txt = (f"{gzip_octets:,}" if type(gzip_octets) is int
                                   else "INCONNUS")
                _log(log, f"     Shards SAFE compressés : "
                          f"{gzip_physiques_txt}/{gzip_attendus_txt} ; "
                          f"{gzip_octets_txt} octets ; "
                          f"partiels {alinasync.get('shards_safe_gzip_partiels', 0)}.")
                _log(log, f"     preuves invalides {physique_alinasync.get('preuves_invalides', 0)} ; "
                          f"tailles incohérentes {physique_alinasync.get('jsonl_octets_incoherents', 0)} ; "
                          f"SHA relus {physique_alinasync.get('jsonl_sha_verifies', 0)} ; "
                          "rehash complet non exécuté pendant ce passage.")
            magasins = apres.get("magasins_non_verifies") or {}
            if magasins:
                _log(log, f"  COUVERTURE GLOBALE NON PROUVEE : {len(magasins)} magasin(s) inventorié(s) physiquement ; "
                          "les reçus seuls ne prouvent pas leur exhaustivité.")
                for rel, info in magasins.items():
                    preuve = info.get("preuve_indicative") or "aucun reçu désigné"
                    physique = info.get("inventaire_physique") or {}
                    _log(log, f"     {rel} : {info.get('recu_statut', 'RECU_INCONNU')} ; "
                              f"{physique.get('fichiers', 0):,} fichiers / "
                              f"{int(physique.get('octets') or 0):,} octets ; {preuve}")
                    local = physique.get("réconciliation_local_index") or {}
                    if local:
                        _log(log, f"       LOCAL_INDEX : {local.get('statut')} ; "
                                  f"{local.get('shards_actifs_absents', 0)} shard(s) actif(s) absent(s), "
                                  f"{local.get('shards_physiques_non_indexés', 0)} présent(s) mais non indexé(s), "
                                  f"{local.get('tailles_différentes', 0)} taille(s) incohérente(s).")
                        for extra in local.get("exemples_non_indexés", []):
                            _log(log, f"       A RÉCONCILIER — conservé sur disque : {extra}")
            catalogue = apres.get("catalogue_safe") or {}
            _log(log, f"  Catalogue SAFE : {catalogue.get('statut', 'NON VÉRIFIÉ')} ; "
                      f"{catalogue.get('partitions_vérifiées', 0)}/{catalogue.get('partitions_déclarées', 0)} "
                      f"partitions ; {catalogue.get('lignes_vérifiées', 0)} lignes vérifiées.")
            if apres.get("preuves_non_relues"):
                _log(log, f"  PREUVES NON RELUES : {apres['preuves_non_relues']:,} archive(s) liées à un état/index "
                          "historique, sans rehash de leurs octets actuels.")
            for verdict in RD.BLOQUANTS:
                n = apres["totaux"].get(verdict, {}).get("fichiers", 0)
                if n:
                    _log(log, f"     {verdict:<22} {n:>6,} fichier(s)")
        code_final = _finaliser_certification(root, anomalies, recensement_final, total.resume(), log)
        if code_final == 0:
            # 15/12/2026, Florent : « il faut le remplir de données via le certificateur ». Après un passage réussi,
            # l'envoi des données brutes vers GitHub part en arrière-plan (copies vérifiées ; rien n'est retiré ici).
            try:
                import labo_envoi_github

                phrase = labo_envoi_github.envoyer_apres_le_certificateur(root)
            except Exception as erreur:  # noqa: BLE001 - l'envoi est un service : le passage reste réussi
                phrase = (f"Envoi vers GitHub non lancé ({type(erreur).__name__}: {erreur}) : le labo le relancera "
                          "à son prochain passage.")
            if phrase:
                _log(log, f"  {phrase}")
    return code_final


def _git_head(root: Path) -> str | None:
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
                           check=False, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    sha = r.stdout.strip().lower()
    return sha if len(sha) == 40 and all(c in "0123456789abcdef" for c in sha) else None


def _entree_d_index(batch_id: str, entree: dict[str, Any]) -> dict[str, Any]:
    """Ce que l'index retient d'un shard du manifeste : (famille, coin, jour) -> référence, pour ciblage par le labo."""
    return {
        "batch_id": batch_id, "famille": entree["famille"],
        "shard": entree["shard"], "sha256": entree.get("shard_sha256"),
        "octets": entree.get("shard_octets"), "deposes": entree.get("deposes"),
        "coins": list(entree.get("coins", {}).keys()),
        "jours": list(entree.get("jours", {}).keys()),
        "ts_min_ms": entree.get("ts_min_ms"), "ts_max_ms": entree.get("ts_max_ms"),
        "quality_status": "LOCAL_CERTIFIED", "tier": "LOCAL",
        # 23/11/2026 : une donnée EXTERNE (Ironflow, Tardis) le dit dans l'index, pas seulement ligne par
        # ligne -- un lecteur qui choisit ses shards par famille la voit sans décompresser.
        **({"provenance": ORIGINE_EXTERNE, "source_tag": str(entree.get("source_tag"))}
           if str(entree.get("source_tag") or "").startswith(PREFIXE_SOURCE_EXTERNE) else {}),
    }


def _horodatage_du_lot(batch_id: Any) -> str:
    """« 20261203T005536Z » d'un identifiant de lot : ce qui ORDONNE deux passages (la fin est tirée au hasard)."""
    return str(batch_id or "")[:16]


def _etat_d_une_archive_scellee_en_entier(root: Path, entree: dict[str, Any], batch_id: str) -> dict[str, Any] | None:
    """L'entrée du registre des sources pour un manifeste écrit AVANT le 3/12/2026 (sans « etat_source »).

    Elle ne se recalcule avec certitude que pour une archive ``.gz`` lue en entier et que personne n'a modifiée depuis
    que le passage l'a figée : son contenu d'aujourd'hui est alors celui qui a été scellé. Pour un ruban vivant, le
    préfixe scellé ne se retrouve pas ainsi : on ne déclare rien, il sera relu comme avant.
    """
    source, coupe = entree.get("source"), entree.get("source_cutoff_ms")
    if not (isinstance(source, str) and source.endswith(".gz") and entree.get("source_octets") == [0, None]  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
            and type(coupe) is int):
        return None
    chemin = root / source
    try:
        src_etat = _etat_source(chemin)
        if src_etat["mtime_ms"] >= coupe:
            return None
        return {"sha256": _sha256_contenu_source(chemin), **src_etat, "batch": batch_id,
                "certif_version": version_certificateur(chemin.name)}
    except (OSError, EOFError, ValueError):
        return None


def _lignes_deja_a_l_index(
    root: Path, idx: dict[str, Any], entree: dict[str, Any],
) -> tuple[int, int, str | None]:
    """Compte les contenus uniques repris déjà actifs et renvoie un remplaçant complet, s'il existe.

    Un doublon du coffre est une même identité native ET les mêmes octets JSONL, conformément au
    dédoublonneur canonique. Une identité égale avec des octets différents est une version distincte
    et doit rester exploitable. Les fingerprints compacts gardent la mémoire bornée.
    """
    famille = entree.get("famille")
    a_reprendre = EnsembleDIdentites()
    chemin_source = root / str(entree["shard"])
    with ouvrir_lecture(chemin_source, "rb") as handle:
        for ligne in handle:
            record = json.loads(ligne)
            a_reprendre.add((identite(record, famille), ligne.rstrip(b"\r\n")))

    total = len(a_reprendre)
    debut, fin = entree.get("ts_min_ms"), entree.get("ts_max_ms")
    trouvees = EnsembleDIdentites()
    remplace_par: str | None = None
    for s in idx.get("shards", []):
        if not isinstance(s, dict) or s.get("famille") != famille or s.get("shard") == entree.get("shard"):
            continue
        a, b = s.get("ts_min_ms"), s.get("ts_max_ms")
        if (isinstance(a, int) and isinstance(b, int) and isinstance(debut, int) and isinstance(fin, int)
                and (b < debut - 3_600_000 or a > fin + 3_600_000)):
            continue
        relatif = str(s.get("shard") or "")
        chemin = Path(relatif)
        if (not relatif or chemin.is_absolute() or ".." in chemin.parts
                or not relatif.replace("\\", "/").startswith("runtime/coffre_certifie/local/shards/")):
            raise ValueError(f"chemin de shard actif invalide dans LOCAL_INDEX: {relatif!r}")
        chemin = root / chemin
        sha_attendu = str(s.get("sha256") or "").lower()
        if not chemin.is_file():                      # 15/12/2026 : parti sur GitHub -> revient d'abord
            coffre_en_ligne.assurer_presents(root, [relatif.replace("\\", "/")])
        if not chemin.is_file() or len(sha_attendu) != 64 or _sha256_fichier(chemin) != sha_attendu:
            raise ValueError(f"shard actif absent ou SHA incohérent, comparaison refusée: {relatif}")

        trouvees_dans_ce_shard = EnsembleDIdentites()
        with ouvrir_lecture(chemin, "rb") as handle:
            for ligne in handle:
                record = json.loads(ligne)
                cle = (identite(record, famille), ligne.rstrip(b"\r\n"))
                if cle in a_reprendre:
                    trouvees.add(cle)
                    trouvees_dans_ce_shard.add(cle)
        if total and len(trouvees_dans_ce_shard) == total and remplace_par is None:
            remplace_par = relatif.replace("\\", "/")
    return len(trouvees), total, remplace_par


def _reprendre_les_points_inacheves(root: Path, coffre: Path, etat: dict[str, Any], log) -> int:
    """Termine le point de reprise qu'un passage interrompu a laissé à moitié écrit ; rend le nombre de fichiers repris.

    Le manifeste ``en_cours`` est le journal durable de chaque fichier fini. L'index et le registre peuvent être
    consolidés par petits groupes ; après une coupure, chaque entrée du manifeste est donc réconciliée, pas seulement
    la dernière. Un arrêt entre manifeste, index et registre ne perd pas l'identité du shard ni l'état source.

    * seuls les manifestes marqués « en cours » sont regardés ; les entrées déjà à l'index sont des no-op idempotents ;
    * le registre n'est pas touché s'il connaît déjà ce lot pour cette source, ou un lot PLUS RÉCENT ;
    * un shard n'est classé comme remplacé que si son SHA est conforme au manifeste et si un shard ACTIF, vérifié par
      SHA, contient chaque paire identité native + octets JSONL ; le fichier source reste physiquement conservé ;
    * une identité déjà vue avec un contenu distinct est préservée comme version ; un chevauchement partiel conserve
      tout le shard actif et en trace le compte, au lieu de rendre ses lignes nouvelles invisibles au laboratoire ;
    * le registre reçoit l'entrée que le manifeste porte (« etat_source ») ; pour un manifeste plus ancien, voir
      `_etat_d_une_archive_scellee_en_entier`.

    Ce qui n'est pas repris n'est pas perdu : la source sera relue par ce passage, comme avant.
    """
    dossier = coffre / "local" / "manifests"
    if not dossier.is_dir():
        return 0
    idx_path = coffre / "LOCAL_INDEX.json"
    idx: dict[str, Any] | None = None
    index_modifie = False
    repris = 0

    def reprendre_entree(manifeste: dict[str, Any], batch: str, entree: dict[str, Any]) -> None:
        nonlocal idx, index_modifie, repris
        cle = entree.get("cle_source") or entree.get("source")
        if not isinstance(cle, str) or not cle:
            return
        actuel = etat.get(cle)
        lot_actuel = actuel.get("batch") if isinstance(actuel, dict) else None
        source_deja_traitee = isinstance(actuel, dict) and (
            lot_actuel == batch or _horodatage_du_lot(lot_actuel) > _horodatage_du_lot(batch)
        )
        shard = entree.get("shard")
        if source_deja_traitee and not shard:
            return
        etat_source = entree.get("etat_source")
        if source_deja_traitee:
            # Un lot plus récent protège l'état courant de la source, pas le shard historique
            # du manifeste interrompu. Celui-ci doit encore être indexé s'il est absent et intact.
            etat_source = None
        elif not isinstance(etat_source, dict):
            etat_source = _etat_d_une_archive_scellee_en_entier(root, entree, batch)
        if not source_deja_traitee and not isinstance(etat_source, dict):
            return

        detail_shard = "aucun shard dans le manifeste"
        if shard:
            if idx is None:
                idx = _lire_json(idx_path) or {"schema": "hypersmart.coffre_certifie.local_index.v1",
                                               "tier": "LOCAL", "lots": [], "shards": []}
            if source_deja_traitee and any(isinstance(s, dict) and s.get("shard") == shard
                                           for s in idx.get("shards", [])):
                return
            deja_remplace = any(isinstance(s, dict) and s.get("shard") == shard
                                for s in idx.get("shards_remplaces", []))
            chemin_shard = root / shard
            if not chemin_shard.is_file() or _sha256_fichier(chemin_shard) != entree.get("shard_sha256"):
                _log(log, f"   [!] point de reprise inacheve du passage {batch} NON repris : le shard "
                          f"{Path(shard).name} est absent ou different de son manifeste ; sa source sera relue.")
                return
            deja_indexe = any(isinstance(s, dict) and s.get("shard") == shard for s in idx.get("shards", []))
            if not deja_indexe and not deja_remplace:
                try:
                    presentes, lignes, remplacant = _lignes_deja_a_l_index(root, idx, entree)
                except (OSError, EOFError, KeyError, TypeError, ValueError) as exc:
                    _log(log, f"   [!] point de reprise inacheve du passage {batch} NON repris : comparaison exacte "
                              f"impossible ({type(exc).__name__}: {exc}) ; le shard reste sur disque et le coffre "
                              "demeure à réconcilier.")
                    return
                if lignes and presentes == lignes and remplacant:
                    remplace = _entree_d_index(batch, entree)
                    remplace.update({
                        "remplace_par": remplacant,
                        "lignes_en_double": int(entree.get("deposes") or lignes),
                        "retire_de_l_index_ms": int(time.time() * 1000),
                        "retire_par_lot": batch,
                        "motif": "reprise interrompue ; identité native et contenu JSONL entièrement déjà indexés ; "
                                "fichier original conservé sur le disque",
                        "preuve_reprise": {
                            "methode": "identite_native_et_octets_jsonl",
                            "identites_et_contenus_uniques": lignes,
                            "deja_presents_a_l_index": presentes,
                            "remplacant_sha256_verifie": True,
                        },
                    })
                    idx.setdefault("shards_remplaces", []).append(remplace)
                    index_modifie = True
                    detail_shard = f"contenu intégralement déjà indexé par {Path(remplacant).name}"
                else:
                    actif = _entree_d_index(batch, entree)
                    if presentes:
                        actif["reprise_manifeste"] = {
                            "methode": "identite_native_et_octets_jsonl",
                            "contenus_uniques": lignes,
                            "deja_presents_a_l_index": presentes,
                            "remplacement_integral": False,
                        }
                    idx.setdefault("shards", []).append(actif)
                    index_modifie = True
                    detail_shard = (f"chevauchement exact {presentes:,}/{lignes:,} contenu(s) unique(s), tout le shard conservé".replace(",", " ")
                                    if presentes else "aucun contenu identique déjà actif")
                idx["lots"] = [lot for lot in idx.get("lots", []) if lot.get("batch_id") != batch]
                idx["lots"].append({"batch_id": batch, "genere_ms": manifeste.get("genere_ms"),
                                    "total": manifeste.get("total"), "mode": manifeste.get("mode")})
            elif deja_remplace:
                detail_shard = "le shard est déjà conservé dans shards_remplaces"
            else:
                detail_shard = "le shard est déjà actif dans l'index"
        if not source_deja_traitee:
            etat[cle] = etat_source
        repris += 1
        detail_registre = "l'état plus récent de sa source est conservé ; " if source_deja_traitee else "le registre de source est restauré ; "
        _log(log, f"   point de reprise inacheve du passage {batch} termine : {Path(cle.replace(chr(92), '/')).name} "
                  f"({int(entree.get('deposes') or 0):,} ligne(s) deja scellee(s)) ; {detail_registre}{detail_shard}.")

    for chemin in sorted(dossier.glob("*.json")):
        manifeste = _lire_json(chemin)
        if not isinstance(manifeste, dict) or not manifeste.get("en_cours"):
            continue
        fichiers, batch = manifeste.get("fichiers"), str(manifeste.get("batch_id") or "")
        if not batch or not isinstance(fichiers, list):
            continue
        for entree in fichiers:
            if isinstance(entree, dict):
                reprendre_entree(manifeste, batch, entree)
    if repris:
        if index_modifie:
            _ecrire_json_atomique(idx_path, idx)
        _ecrire_json_atomique(coffre / "SOURCES_TRAITEES.json", etat)
    return repris


def _maj_local_index(coffre: Path, manifeste: dict[str, Any]) -> None:
    idx_path = coffre / "LOCAL_INDEX.json"
    idx = _lire_json(idx_path) or {"schema": "hypersmart.coffre_certifie.local_index.v1",
                                   "tier": "LOCAL", "lots": [], "shards": []}
    idx["lots"] = [l for l in idx.get("lots", []) if l.get("batch_id") != manifeste["batch_id"]]
    idx["lots"].append({"batch_id": manifeste["batch_id"], "genere_ms": manifeste["genere_ms"],
                        "total": manifeste["total"], "mode": manifeste["mode"]})
    # shards : (famille, coin, jour) -> référence, pour ciblage par le labo
    shards = [s for s in idx.get("shards", []) if s.get("batch_id") != manifeste["batch_id"]]
    for entree in manifeste["fichiers"]:
        if not entree.get("shard"):
            continue
        shards.append(_entree_d_index(manifeste["batch_id"], entree))
    idx["shards"] = shards
    _ecrire_json_atomique(idx_path, idx)


def _maj_coffre_index(root: Path, coffre: Path) -> None:
    """Catalogue unifié 2 tiers que le labo lit (SAFE-cloud référencé + LOCAL)."""
    local_idx = _lire_json(coffre / "LOCAL_INDEX.json") or {}
    shards = local_idx.get("shards", [])
    par_famille: dict[str, int] = {}
    coins: set = set()
    jours: set = set()
    deposes = 0
    for s in shards:
        par_famille[s["famille"]] = par_famille.get(s["famille"], 0) + (s.get("deposes") or 0)
        coins.update(s.get("coins", []))
        jours.update(j for j in s.get("jours", []) if j != "0000-00-00")
        deposes += s.get("deposes") or 0
    safe_inv = _inventaire_safe(root)
    coffre_index = {
        "schema": "hypersmart.coffre_certifie.index.v1",
        "genere_ms": int(time.time() * 1000),
        "tiers": {
            "SAFE_CLOUD": {
                "catalogue": "catalog/DATA_INDEX.json",
                "recovery": "runtime/recovery/full",
                "note": "certifié-cloud fail-closed ; référencé en place, jamais modifié ni bloqué",
                **safe_inv,
            },
            "LOCAL": {
                "index": "runtime/coffre_certifie/LOCAL_INDEX.json",
                "deposes": deposes, "par_famille": par_famille,
                "coins": sorted(coins), "jours": sorted(jours),
                "n_shards": len(shards),
            },
        },
    }
    _ecrire_json_atomique(coffre / "COFFRE_INDEX.json", coffre_index)


def _inventaire_safe(root: Path) -> dict[str, Any]:
    """Référence sans perte le corpus SAFE complet et distingue le sous-ensemble Copy-Vault.

    ``shards_safe`` et ``par_famille`` restent compatibles avec leurs anciens consommateurs
    (ils désignent le sous-ensemble Copy-Vault). Les nouveaux champs ``catalogue_safe_*``
    couvrent toutes les familles SAFE de l'index actif. Les reçus AlinaSync sont des preuves
    historiques jusqu'à ce que leur SHA corresponde à l'index actif; ils ne sont jamais
    réécrits ni promus par ce recensement.
    """
    cat = root / "catalog" / "DATA_INDEX.json"
    if not cat.is_file():
        return {"present": False, "raison": "DATA_INDEX_absent"}
    try:
        from hl_observer.dataset.partitioned_data_index import (  # noqa: WPS433
            index_file_sha256,
            iter_index_rows,
        )
    except Exception:  # pragma: no cover
        try:
            from partitioned_data_index import index_file_sha256, iter_index_rows  # type: ignore
        except Exception:
            return {"present": True, "raison": "lecteur_index_indisponible"}
    try:
        catalog_sha = index_file_sha256(cat)
        rows = iter_index_rows(cat)
    except Exception as exc:  # pragma: no cover
        return {"present": True, "raison": f"lecture_index_KO:{type(exc).__name__}"}

    familles_safe: dict[str, dict[str, int]] = {}
    familles_copy_vault: dict[str, int] = {}
    tags: set = set()
    indexed_rows = safe_shards = safe_bytes = unknown_size_rows = 0
    copy_vault_shards = copy_vault_bytes = 0
    # Ces familles sont des sources temporelles pouvant alimenter des graphiques. Elles ne sont
    # pas des chandelles OHLC pré-calculées; le compte de chandelles reste donc explicitement nul.
    familles_series = {
        "activeAssetCtx", "agg_trades", "bbo", "l2Book", "mark_price", "ticker", "trades",
    }
    series_shards = 0
    candle_shards = 0
    safe_assets: dict[tuple[str, str], tuple[int, str]] = {}
    asset_evidence_conflicts = 0
    asset_evidence_unbound_rows = 0
    try:
        for row in rows:
            indexed_rows += 1
            if row.get("quality_status") != "SAFE":
                continue
            safe_shards += 1
            family = str(row.get("family") or "UNKNOWN")
            family_entry = familles_safe.setdefault(
                family, {"shards": 0, "octets": 0, "tailles_inconnues": 0},
            )
            family_entry["shards"] += 1
            size = row.get("bytes")
            if type(size) is int and size >= 0:
                safe_bytes += size
                family_entry["octets"] += size
            else:
                unknown_size_rows += 1
                family_entry["tailles_inconnues"] += 1
            if family.startswith("copy_vault_"):
                familles_copy_vault[family] = familles_copy_vault.get(family, 0) + 1
                copy_vault_shards += 1
                if type(size) is int and size >= 0:
                    copy_vault_bytes += size
            if family in familles_series:
                series_shards += 1
            if family in {"candle", "candles", "ohlc", "ohlcv"}:
                candle_shards += 1
            tag = str(row.get("release_tag") or "")
            member = str(row.get("release_asset") or "")
            container = str(row.get("release_container_asset") or "")
            outer = container or member
            zipped = bool(container)
            remote_size = row.get("release_remote_size") if zipped else size
            remote_digest = (
                str(row.get("release_remote_digest") or "").removeprefix("sha256:")
                if zipped else str(row.get("sha256") or "")
            ).lower()
            if (tag and member and outer and type(remote_size) is int and remote_size >= 0
                    and re.fullmatch(r"[0-9a-f]{64}", remote_digest)):
                key = (tag, outer)
                evidence = (remote_size, remote_digest)
                previous = safe_assets.setdefault(key, evidence)
                if previous != evidence:
                    asset_evidence_conflicts += 1
            else:
                asset_evidence_unbound_rows += 1
            tag = row.get("release_tag")
            if isinstance(tag, str) and tag:
                tags.add(tag)
    except Exception as exc:
        # Une partition invalide invalide le décompte entier : ne publie jamais un total partiel.
        return {
            "present": True, "catalog_sha256": catalog_sha,
            "catalogue_statut": "INDEX_INVALIDE_OU_INCOMPLET",
            "raison": f"lecture_index_KO:{type(exc).__name__}",
        }

    recovery = root / "runtime" / "recovery" / "full"

    def receipt(name: str, digest_field: str) -> dict[str, Any]:
        path = recovery / name
        if path.is_symlink():
            return {"statut": "RECU_NON_FIABLE", "raison": "CHEMIN_SYMBOLIQUE"}
        try:
            receipt_bytes = path.read_bytes()
            payload = json.loads(receipt_bytes.decode("utf-8"))
            receipt_sha256 = hashlib.sha256(receipt_bytes).hexdigest()
        except FileNotFoundError:
            return {"statut": "RECU_ABSENT"}
        except Exception as exc:  # pragma: no cover - fail-soft du rapport local
            return {"statut": "RECU_ILLISIBLE", "raison": type(exc).__name__}
        if not isinstance(payload, dict):
            return {"statut": "RECU_ABSENT_OU_INVALIDE"}
        observed = payload.get(digest_field)
        if name == "RESTORE_REPORT.json":
            observed = (payload.get("catalog_verification") or {}).get("source_index_sha256")
        if not isinstance(observed, str) or len(observed) != 64:
            binding_status = "SHA_CATALOGUE_ABSENT"
        elif observed != catalog_sha:
            binding_status = "ANCIEN_CATALOGUE"
        else:
            binding_status = "LIE_AU_CATALOGUE_ACTIF_SANS_REHASH"
        liaison_restauration = None
        liaison_synchronisation = None
        if (name == "RESTORE_REPORT.json"
                and binding_status == "LIE_AU_CATALOGUE_ACTIF_SANS_REHASH"):
            classification = payload.get("classification")
            if (payload.get("status") != "REPLAY_READY_COMPLETE"
                    or not isinstance(classification, dict)
                    or classification.get("materialization_complete") is not True
                    or classification.get("failures") not in (None, [])):
                binding_status = "RESTAURATION_NON_COMPLETE"
        elif name == "UNPACK_REPORT.json" and binding_status == "LIE_AU_CATALOGUE_ACTIF_SANS_REHASH":
            restore_path = recovery / "RESTORE_REPORT.json"
            try:
                if restore_path.is_symlink() or not restore_path.is_file():
                    raise OSError("RESTORE_REPORT absent ou symbolique")
                restore_bytes = restore_path.read_bytes()
                restore_payload = json.loads(restore_bytes.decode("utf-8"))
                expected_restore_sha = hashlib.sha256(restore_bytes).hexdigest()
                try:
                    from hl_observer.datasets.alina_unpack_contract import unpack_report_contract
                except ImportError as exc:
                    raise ValueError("contrat AlinaSync indisponible") from exc
                unpack_contract = unpack_report_contract(payload)
                restore_scope = restore_payload.get("selection_scope")
                expected_certified = (
                    copy_vault_shards if restore_scope == "COPY_VAULT_ONLY"
                    else safe_shards if restore_scope == "ALL_SAFE_REPLAYABLE"
                    else None
                )
                unpack_scope = unpack_contract["unpack_scope"]
                expected_unpack_scope = (
                    copy_vault_shards if unpack_scope == "COPY_VAULT_ONLY"
                    else expected_certified if unpack_scope == "ALL_SAFE_REPLAYABLE"
                    else None
                )
                if (payload.get("restore_report_sha256") != expected_restore_sha
                        or restore_payload.get("status") != "REPLAY_READY_COMPLETE"
                        or restore_payload.get("catalog_verification", {}).get("source_index_sha256") != catalog_sha
                        or unpack_contract["unpack_certified"] is not True
                        or unpack_contract["unpack_selection_scope"] != restore_scope
                        or unpack_contract["unpack_certified_shards"] != expected_certified
                        or unpack_contract["unpack_scope_shards"] != expected_unpack_scope):
                    binding_status = "CHAINE_ALINASYNC_INVALIDE"
                    liaison_restauration = "empreinte ou contrat de reçu incohérent"
                else:
                    liaison_restauration = "RECU_RESTAURATION_LIE_PAR_SHA256"
            except (OSError, UnicodeError, ValueError, AttributeError, TypeError):
                binding_status = "CHAINE_ALINASYNC_INVALIDE"
                liaison_restauration = "reçu de restauration absent, illisible ou invalide"
        elif name == "SYNC_REPORT.json" and binding_status == "LIE_AU_CATALOGUE_ACTIF_SANS_REHASH":
            try:
                restore_path = recovery / "RESTORE_REPORT.json"
                if restore_path.is_symlink() or not restore_path.is_file():
                    raise OSError("RESTORE_REPORT absent ou symbolique")
                restore_bytes = restore_path.read_bytes()
                restore_payload = json.loads(restore_bytes.decode("utf-8"))
                expected_restore_sha = hashlib.sha256(restore_bytes).hexdigest()
                source_inventory_sha = payload.get("source_inventory_sha256")
                if (
                    payload.get("schema") != "alina.main_sync.v1"
                    or payload.get("repository") != "Rapt0r06300/hyperliquid-smart-wallet-observer"
                    or payload.get("branch") != "main"
                    or payload.get("status") != "REPLAY_READY_COMPLETE"
                    or payload.get("restore_exit_code") != 0
                    or payload.get("restore_report") != "RESTORE_REPORT.json"
                    or payload.get("restore_report_status") != "REPLAY_READY_COMPLETE"
                    or restore_payload.get("status") != "REPLAY_READY_COMPLETE"
                    or restore_payload.get("repository") != payload.get("repository")
                    or restore_payload.get("catalog_verification", {}).get("source_index_sha256") != catalog_sha
                    or not isinstance(source_inventory_sha, str)
                    or re.fullmatch(r"[0-9a-f]{64}", source_inventory_sha) is None
                    or source_inventory_sha != restore_payload.get("source_inventory_sha256")
                    or payload.get("restore_report_sha256") != expected_restore_sha
                ):
                    raise ValueError("SYNC_REPORT incompatible avec RESTORE_REPORT courant")

                unpack_requested = payload.get("unpack_requested") is True
                if unpack_requested:
                    unpack_path = recovery / "UNPACK_REPORT.json"
                    if unpack_path.is_symlink() or not unpack_path.is_file():
                        raise OSError("UNPACK_REPORT absent ou symbolique")
                    unpack_bytes = unpack_path.read_bytes()
                    unpack_payload = json.loads(unpack_bytes.decode("utf-8"))
                    expected_unpack_sha = hashlib.sha256(unpack_bytes).hexdigest()
                    try:
                        from hl_observer.datasets.alina_unpack_contract import unpack_report_contract
                    except ImportError as exc:
                        raise ValueError("contrat AlinaSync indisponible") from exc
                    unpack_contract = unpack_report_contract(unpack_payload)
                    unpack_contract_fields = {
                        "unpack_status": "unpack_status",
                        "unpack_certified": "unpack_certified",
                        "unpack_complete": "unpack_complete",
                        "unpack_scope_complete": "unpack_scope_complete",
                        "unpack_selection_scope": "unpack_selection_scope",
                        "unpack_scope": "unpack_scope",
                        "unpack_certified_shards": "unpack_certified_shards",
                        "unpack_scope_shards": "unpack_scope_shards",
                        "unpack_unpacked_shards": "unpack_unpacked_shards",
                        "unpack_streamable_shards": "unpack_streamable_shards",
                        "unpack_physical_jsonl_available": "unpack_physical_jsonl_available",
                        "unpack_streamable_gzip_available": "unpack_streamable_gzip_available",
                        "unpack_read_mode": "unpack_read_mode",
                    }
                    restore_scope = restore_payload.get("selection_scope")
                    expected_certified = (
                        copy_vault_shards if restore_scope == "COPY_VAULT_ONLY"
                        else safe_shards if restore_scope == "ALL_SAFE_REPLAYABLE"
                        else None
                    )
                    unpack_scope = unpack_contract["unpack_scope"]
                    expected_unpack_scope = (
                        copy_vault_shards if unpack_scope == "COPY_VAULT_ONLY"
                        else expected_certified if unpack_scope == "ALL_SAFE_REPLAYABLE"
                        else None
                    )
                    receipt_fields_match = all(
                        payload.get(field) == unpack_contract[contract_field]
                        for field, contract_field in unpack_contract_fields.items()
                    )
                    if (
                        payload.get("unpack_report") != "UNPACK_REPORT.json"
                        or unpack_contract["unpack_certified"] is not True
                        or not receipt_fields_match
                        or unpack_contract["unpack_selection_scope"] != restore_scope
                        or unpack_contract["unpack_certified_shards"] != expected_certified
                        or unpack_contract["unpack_scope_shards"] != expected_unpack_scope
                        or unpack_payload.get("catalog_index_sha256") != catalog_sha
                        or unpack_payload.get("restore_report_sha256") != expected_restore_sha
                        or payload.get("unpack_report_sha256") != expected_unpack_sha
                    ):
                        raise ValueError("SYNC_REPORT incompatible avec UNPACK_REPORT courant")
                has_exact_links = (
                    payload.get("restore_report_sha256") == expected_restore_sha
                    and (not unpack_requested
                         or payload.get("unpack_report_sha256") == expected_unpack_sha)
                )
                liaison_synchronisation = (
                    "RECU_SYNC_LIE_PAR_SHA256"
                    if has_exact_links
                    else "RECU_SYNC_COMPATIBLE_CATALOGUE_INVENTAIRE_ET_REÇUS"
                )
            except (OSError, UnicodeError, ValueError, AttributeError, TypeError):
                binding_status = "CHAINE_ALINASYNC_INVALIDE"
                liaison_synchronisation = "reçus de synchronisation incompatibles ou incomplets"
        summary = {
            "statut": binding_status,
            "sha_catalogue_recu": observed,
            "sha_catalogue_actif": catalog_sha,
            "rapport_statut": payload.get("status"),
            "sha256_octets_recu": receipt_sha256,
        }
        if liaison_restauration is not None:
            summary["liaison_restauration"] = liaison_restauration
        if liaison_synchronisation is not None:
            summary["liaison_synchronisation"] = liaison_synchronisation
        if name == "RESTORE_REPORT.json":
            summary.update({
                "assets_verifies_rapportes": payload.get("verified_asset_count"),
                "octets_verifies_rapportes": payload.get("verified_asset_bytes"),
                "scope": payload.get("selection_scope"),
            })
            receipt_assets: dict[tuple[str, str], tuple[int, str]] = {}
            for release in payload.get("releases", []):
                if not isinstance(release, dict):
                    continue
                for asset in release.get("assets", []):
                    if not isinstance(asset, dict):
                        continue
                    if asset.get("status") != "MATERIALIZED_VERIFIED" or \
                            asset.get("verification_status") != "VERIFIED":
                        continue
                    tag = str(asset.get("release_tag") or "")
                    name_in_report = str(asset.get("name") or "")
                    size_in_report = asset.get("size_bytes")
                    sha_in_report = str(asset.get("expected_sha256") or "").lower()
                    if tag and name_in_report and type(size_in_report) is int and len(sha_in_report) == 64:
                        receipt_assets[(tag, name_in_report)] = (size_in_report, sha_in_report)
            asset_missing = sum(key not in receipt_assets for key in safe_assets)
            asset_mismatched = sum(
                key in receipt_assets and receipt_assets[key] != evidence
                for key, evidence in safe_assets.items()
            )
            summary.update({
                "assets_actifs_catalogue": len(safe_assets),
                "assets_actifs_non_couverts_par_recu": asset_missing,
                "assets_actifs_sha_ou_taille_differents": asset_mismatched,
                "conflits_preuve_asset_catalogue": asset_evidence_conflicts,
                "lignes_safe_sans_preuve_asset_complete": asset_evidence_unbound_rows,
                "empreinte_assets_catalogue_alignee": (
                    asset_missing == 0 and asset_mismatched == 0
                    and asset_evidence_conflicts == 0
                    and asset_evidence_unbound_rows == 0
                    and len(receipt_assets) == len(safe_assets)
                ),
                "comparaison_recu_uniquement_pas_de_reshash": True,
            })
        elif name == "UNPACK_REPORT.json":
            summary.update({
                "shards_unpack_rapportes": payload.get("unpacked_shards"),
                "shards_certifies_rapportes": payload.get("certified_shards"),
                "scope_unpack": payload.get("unpack_scope"),
                "shards_dans_scope_unpack": payload.get("unpack_scope_shards"),
                "shards_lisibles_en_flux": payload.get("streamable_shards"),
                "jsonl_physique_rapporte": payload.get("physical_jsonl_available"),
            })
        else:
            summary.update({
                "branche": payload.get("branch"),
                "git_head": payload.get("git_head"),
                "sha256_inventaire_releases": payload.get("source_inventory_sha256"),
                "sha256_recu_restauration": payload.get("restore_report_sha256"),
                "sha256_recu_decompression": payload.get("unpack_report_sha256"),
                "l2_statut": payload.get("l2_certification_status"),
                "l2_sha_catalogue": payload.get("l2_catalog_sha256"),
                "l2_scope_complete": payload.get("l2_scope_complete"),
                "l2_shards_audites": payload.get("l2_audited_shards"),
                "l2_shards_indexes": payload.get("l2_indexed_shards"),
            })
        return summary

    safe_family_counts = {family: values["shards"] for family, values in sorted(familles_safe.items())}
    return {
        "present": True,
        "catalogue_statut": "PARTITIONS_VERIFIEES",
        "catalog_sha256": catalog_sha,
        "catalogue_lignes_verifiees": indexed_rows,
        "catalogue_safe_shards": safe_shards,
        "catalogue_safe_octets_logiques": safe_bytes,
        "catalogue_safe_tailles_inconnues": unknown_size_rows,
        "catalogue_safe_par_famille": dict(sorted(familles_safe.items())),
        "catalogue_safe_n_familles": len(familles_safe),
        "catalogue_safe_releases": len(tags),
        "catalogue_safe_assets_exterieurs": len(safe_assets),
        "catalogue_safe_conflits_preuve_asset": asset_evidence_conflicts,
        "catalogue_safe_lignes_sans_preuve_asset_complete": asset_evidence_unbound_rows,
        "catalogue_safe_derniers_tags": sorted(tags)[-5:],
        # Compatibilité : les clés historiques gardent explicitement le sens Copy-Vault.
        "shards_safe": copy_vault_shards,
        "par_famille": dict(sorted(familles_copy_vault.items())),
        "copy_vault": {
            "shards_safe": copy_vault_shards,
            "octets_logiques": copy_vault_bytes,
            "par_famille": dict(sorted(familles_copy_vault.items())),
        },
        "series_temporelles_pour_graphiques": {
            "familles": {family: safe_family_counts.get(family, 0)
                         for family in sorted(familles_series)},
            "shards": series_shards,
            "shards_chandelles_ohlc": candle_shards,
        },
        "alinasync": {
            "restauration": receipt("RESTORE_REPORT.json", "source_index_sha256"),
            "decompression": receipt("UNPACK_REPORT.json", "catalog_index_sha256"),
            "synchronisation": receipt("SYNC_REPORT.json", "catalog_index_sha256"),
            "note": "Les reçus périmés restent historiques et ne prouvent pas la présence locale actuelle.",
        },
    }
    # 30/11/2026 : ancien second `return`, INATTEIGNABLE (place apres le precedent) et citant `n_safe` et
    # `familles`, jamais definis (ruff F821, que le controle du depot refuse). Garde en commentaire, pas efface :
    # return {
    #     "present": True, "shards_safe": n_safe, "par_famille": familles,
    #     "n_releases": len(tags), "derniers_tags": sorted(tags)[-5:],
    # }


def _journaliser(coffre: Path, manifeste: dict[str, Any]) -> None:
    journal = coffre / "CERTIF_JOURNAL.jsonl"
    journal.parent.mkdir(parents=True, exist_ok=True)
    ligne = {
        "batch_id": manifeste["batch_id"], "genere_ms": manifeste["genere_ms"],
        "mode": manifeste["mode"], "total": manifeste["total"],
        "n_fichiers": len(manifeste["fichiers"]),
    }
    with journal.open("a", encoding="utf-8") as h:
        h.write(json.dumps(ligne, ensure_ascii=False) + "\n")


def _racine_des_args(args: list[str]) -> Path:
    """La racine demandee sur la ligne de commande, pour poser le verrou au bon endroit.

    `main()` la lit avec argparse, mais le verrou se prend AVANT d'entrer dans `main()` : deux
    analyses de la meme option, c'est le prix d'un verrou qui protege aussi la boucle continue.
    """
    for i, a in enumerate(args):
        if a == "--root" and i + 1 < len(args):
            return Path(args[i + 1])
        if a.startswith("--root="):
            return Path(a.split("=", 1)[1])
    return ROOT


#: 23/11/2026 -- COMPRESSION INTELLIGENTE (demande de l'operateur : « tout doit etre compresse sans perte » ;
#: « le certificateur doit savoir compresser intelligemment si besoin »). Mesure du jour : ~80 Go de rubans EN CLAIR
#: dans les sessions archivees, que plus personne n'ecrit. Seuls ces dossiers de rubans FIGES sont compresses : un
#: ruban qu'un collecteur ou le backfill ecrit encore ne l'est jamais (son ecrivain relit sa fin pour reprendre).
DOSSIERS_COMPRESSIBLES = (Path("runtime") / "archive",)
#: prefixes scelles gardes par chemin pour reconnaitre une rotation (voir l'historique dans main)
PREFIXES_GARDES = 64
COMPRESSION_TAILLE_MIN = 256 * 1024
COMPRESSION_RAPPORT = Path("runtime") / "coffre_certifie" / "COMPRESSION.json"


def _compresser_un(chemin: str, progression_path: str | None = None) -> dict[str, Any]:
    """Travailleur (processus separe) : un ruban -> archive gzip par blocs VERIFIEE, puis retrait du clair."""
    from hl_observer.datasets import archive_gzip_blocs as A
    p = Path(chemin)
    avant = p.stat().st_size

    def progression(phase: str, faits: int, total: int) -> None:
        if not progression_path:
            return
        path = Path(progression_path)
        temporaire = path.with_suffix(".partial")
        try:
            temporaire.write_text(json.dumps({
                "phase": phase, "octets_faits": int(faits), "octets_total": int(total),
                "updated_ms": int(time.time() * 1000),
            }), encoding="utf-8")
            temporaire.replace(path)
        except OSError:
            pass  # télémetrie best-effort : elle ne doit jamais interrompre la compression

    try:
        idx = A.remplacer_par_archive(p, progression=progression if progression_path else None)
        return {"fichier": chemin, "octets_clair": avant, "octets_archive": idx["octets_archive"],
                "sha256_clair": idx["sha256_clair"], "statut": "COMPRESSE"}
    except Exception as exc:  # noqa: BLE001 - chaque refus est NOMME dans le rapport, la source reste intacte
        return {"fichier": chemin, "octets_clair": avant, "statut": f"CONSERVE_EN_CLAIR : {type(exc).__name__}: {exc}"}


def compresser_rubans_figes(root: Path, *, age_min_s: float = 600.0, travailleurs: int = 3,
                            maintenant: float | None = None,
                            progression_cb: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Compresse SANS PERTE (gzip par blocs indexe, relecture integrale verifiee) les rubans en clair figes des
    dossiers ``DOSSIERS_COMPRESSIBLES``. Le certificateur relit ces archives (prefixe du flux decompresse) et le
    lecteur de preuves y retrouve chaque ligne a son offset d'origine. Rend un bilan ; n'echoue jamais en silence."""
    import shutil
    from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
    from uuid import uuid4

    t = time.time() if maintenant is None else maintenant
    candidats: list[Path] = []
    tailles: dict[str, int] = {}
    ignores: dict[str, int] = {}
    scan_count = 0
    dernier_scan = 0.0

    def publier(champs: dict[str, Any]) -> None:
        if progression_cb is not None:
            try:
                progression_cb(champs)
            except Exception:  # noqa: BLE001 — diagnostic best-effort
                pass

    publier({"stage": "COMPRESSION_SCAN", "compression_scannes": 0,
             "compression_candidats": 0, "compression_octets_total": 0,
             "compression_faits": 0, "compression_octets_traites": 0,
             "compression_octets_compressees": 0, "compression_en_traitement": 0,
             "compression_actifs": [], "compression_pct_estime": None,
             "eta_s": None, "eta_updated_ms": None})
    for base in DOSSIERS_COMPRESSIBLES:
        # Parcours progressif : trier tout le rglob avant la première mise à jour rendait
        # l'écran muet pendant l'inventaire des gros répertoires. L'ordre final est stabilisé
        # plus bas pour les reçus; l'ordre du scan n'a aucune incidence sur l'admission.
        for f in (root / base).rglob("*.jsonl") if (root / base).is_dir() else ():
            scan_count += 1
            try:
                st = f.stat()
            except OSError:
                st = None
            if st is not None:
                if st.st_size < COMPRESSION_TAILLE_MIN:
                    ignores["trop_petit"] = ignores.get("trop_petit", 0) + 1
                elif t - st.st_mtime < age_min_s:
                    ignores["modifie_recemment"] = ignores.get("modifie_recemment", 0) + 1
                elif f.with_name(f.name + ".gz").exists():  # zstd-ok: SOURCE (ruban ou archive de session), jamais convertie en zstd
                    ignores["archive_homonyme_deja_presente"] = ignores.get("archive_homonyme_deja_presente", 0) + 1
                else:
                    candidats.append(f)
                    tailles[str(f)] = int(st.st_size)
            maintenant = time.monotonic()
            if maintenant - dernier_scan >= 1.0:
                publier({"stage": "COMPRESSION_SCAN", "compression_scannes": scan_count,
                         "compression_candidats": len(candidats),
                         "compression_octets_total": sum(tailles.values()),
                         "compression_en_traitement": 0, "compression_actifs": []})
                dernier_scan = maintenant
    publier({"stage": "COMPRESSION_SCAN", "compression_scannes": scan_count,
             "compression_candidats": len(candidats),
             "compression_octets_total": sum(tailles.values()),
             "compression_en_traitement": 0, "compression_actifs": []})

    resultats: list[dict[str, Any]] = []
    if candidats:
        progression_dir = root / COFFRE_RELDIR / ".compression-live" / uuid4().hex
        progression_dir.mkdir(parents=True, exist_ok=True)
        tries: list[tuple[float, float]] = []
        dernier_etat = 0.0
        dernier_travail = -1.0
        total_source = sum(tailles.values())
        ordre = sorted(candidats, key=lambda p: -tailles[str(p)])
        try:
            with ProcessPoolExecutor(max_workers=max(1, int(travailleurs))) as pool:
                futures = {}
                progression_paths: dict[str, Path] = {}
                for index, candidat in enumerate(ordre):
                    progress_path = progression_dir / f"{index:06d}.json"
                    progression_paths[str(candidat)] = progress_path
                    future = pool.submit(_compresser_un, str(candidat), str(progress_path))
                    futures[future] = candidat
                pending = set(futures)
                while pending:
                    finis, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                    for future in finis:
                        candidat = futures[future]
                        try:
                            resultat = future.result()
                        except Exception as exc:  # le fichier source reste en clair si le worker échoue
                            resultat = {"fichier": str(candidat), "octets_clair": tailles[str(candidat)],
                                        "statut": f"CONSERVE_EN_CLAIR : worker {type(exc).__name__}: {exc}"}
                        resultats.append(resultat)
                        etat = "ok " if resultat["statut"] == "COMPRESSE" else "!! "
                        print(f"[coffre] compression {etat}{Path(resultat['fichier']).name} : "
                              f"{resultat['octets_clair'] / 1e6:,.0f} Mo -> "
                              f"{(resultat.get('octets_archive') or resultat['octets_clair']) / 1e6:,.0f} Mo  "
                              f"{'' if etat == 'ok ' else resultat['statut']}", flush=True)

                    maintenant = time.monotonic()
                    if maintenant - dernier_etat < 0.8 and pending:
                        continue
                    travail = sum(float(tailles.get(r["fichier"], r["octets_clair"])) for r in resultats)
                    actifs: list[str] = []
                    for future in pending:
                        candidat = futures[future]
                        path = progression_paths[str(candidat)]
                        try:
                            mesure = json.loads(path.read_text(encoding="utf-8"))
                            total = max(1, int(mesure.get("octets_total") or tailles[str(candidat)]))
                            faits = min(total, max(0, int(mesure.get("octets_faits") or 0)))
                            phase = str(mesure.get("phase") or "")
                            fraction = (0.5 * faits / total if phase == "COMPRESSION_SOURCE"
                                        else 0.5 + 0.5 * faits / total if phase == "VERIFICATION_ARCHIVE" else 0.0)
                            travail += tailles[str(candidat)] * min(1.0, fraction)
                            if phase:
                                actifs.append(f"{candidat.name} [{phase.lower().replace('_', ' ')}]")
                            else:
                                actifs.append(candidat.name)
                        except (OSError, ValueError, TypeError):
                            actifs.append(candidat.name)
                    travail = min(float(total_source), travail)
                    progression_nouvelle = travail > dernier_travail
                    if progression_nouvelle:
                        tries.append((maintenant, travail))
                        tries = [e for e in tries if maintenant - e[0] <= 8.0]
                        dernier_travail = travail
                    debit = eta = None
                    if len(tries) >= 2:
                        dt = tries[-1][0] - tries[0][0]
                        delta = tries[-1][1] - tries[0][1]
                        if dt > 0 and delta > 0:
                            debit = delta / dt / 1048576
                            eta = max(0.0, (total_source - travail) / (delta / dt))
                    pct = 100.0 * travail / total_source if total_source else 100.0
                    mesure_live = {
                        "stage": "COMPRESSION", "compression_scannes": scan_count,
                        "compression_candidats": len(candidats), "compression_faits": len(resultats),
                        "compression_octets_total": total_source,
                        "compression_octets_traites": sum(int(r["octets_clair"]) for r in resultats),
                        "compression_octets_compressees": sum(int(r["octets_clair"]) for r in resultats
                                                               if r["statut"] == "COMPRESSE"),
                        "compression_en_traitement": len(pending), "compression_actifs": actifs,
                        "compression_pct_estime": round(pct, 1), "pct": round(pct, 1),
                        "compression_debit_mo_s": round(debit, 2) if debit is not None else None,
                    }
                    if progression_nouvelle:
                        mesure_live["progression_ms"] = int(time.time() * 1000)
                        mesure_live["eta_s"] = round(eta, 1) if eta is not None else None
                        mesure_live["eta_updated_ms"] = int(time.time() * 1000) if eta is not None else None
                    publier(mesure_live)
                    dernier_etat = maintenant
            resultats.sort(key=lambda r: r["fichier"])
        finally:
            shutil.rmtree(progression_dir, ignore_errors=True)
    faits = [r for r in resultats if r["statut"] == "COMPRESSE"]
    bilan = {"genere_ms": int(time.time() * 1000), "candidats": len(candidats), "compresses": len(faits),
             "conserves_en_clair": [r for r in resultats if r["statut"] != "COMPRESSE"],
             "octets_avant": sum(r["octets_clair"] for r in faits),
             "octets_apres": sum(r["octets_archive"] for r in faits), "ignores": ignores,
             "regle": "gzip par blocs indexe, decompression integrale verifiee (taille + SHA-256) avant retrait du clair"}
    historique = _lire_json(root / COMPRESSION_RAPPORT) or {"passages": []}
    historique["passages"] = (historique.get("passages") or [])[-49:] + [
        {**bilan, "fichiers": [{k: r[k] for k in ("fichier", "octets_clair", "octets_archive", "sha256_clair")}
                               for r in faits]}]
    _ecrire_json_atomique(root / COMPRESSION_RAPPORT, historique)
    publier({"stage": "COMPRESSION_TERMINEE", "compression_scannes": scan_count,
             "compression_candidats": len(candidats), "compression_faits": len(resultats),
             "compression_octets_total": sum(tailles.values()),
             "compression_octets_traites": sum(int(r["octets_clair"]) for r in resultats),
             "compression_octets_compressees": sum(int(r["octets_clair"]) for r in faits),
             "compression_en_traitement": 0, "compression_actifs": [],
             "compression_pct_estime": 100.0, "pct": 100.0,
             "eta_s": 0.0, "eta_updated_ms": int(time.time() * 1000),
             "progression_ms": int(time.time() * 1000)})
    print(f"[coffre] compression : {len(faits)} ruban(s), {bilan['octets_avant'] / 1e9:.2f} Go -> "
          f"{bilan['octets_apres'] / 1e9:.2f} Go ; conserves en clair : {len(bilan['conserves_en_clair'])} ; "
          f"ignores : {ignores}", flush=True)
    return bilan


def _extraire_compression(args: list[str]) -> tuple[list[str], str, float]:
    """Retire ``--compresser`` / ``--compresser-seulement`` / ``--compresser-age-min N`` de la ligne passee a main."""
    mode, age, reste, i = "", 10.0, [], 0
    while i < len(args):
        if args[i] in ("--compresser", "--compresser-seulement"):
            mode = args[i][2:]
        elif args[i] == "--compresser-age-min" and i + 1 < len(args):
            age = float(args[i + 1])
            i += 1
        else:
            reste.append(args[i])
        i += 1
    return reste, mode, age


def _aiguiller(nettoye: list[str]) -> int:
    """Exécute une seule passe de certification, puis rend toujours la main."""
    nettoye, compression, age_min = _extraire_compression(nettoye)
    if compression:
        code = 0 if compression == "compresser-seulement" else main(nettoye)
        from uuid import uuid4
        root = _racine_des_args(nettoye).resolve()
        batch_id = f"{_horodate()}_compression_{uuid4().hex[:8]}"
        _ecrire_statut(root, active=True, termine=False, stage="COMPRESSION_SCAN",
                       batch_id=batch_id, pct=0.0, pct_confirme=0.0, pct_estime=0.0,
                       i=0, n=0, fichier="", fichier_phase="", fichier_octets_lus=0,
                       fichier_octets_total=None, fichier_pct=None, fichier_lignes_lues=0,
                       fichier_debit_mo_s=None, octets_faits=0, octets_total=0,
                       compression_scannes=0, compression_candidats=0, compression_faits=0,
                       compression_octets_total=0, compression_octets_traites=0,
                       compression_octets_compressees=0, compression_en_traitement=0,
                       compression_actifs=[], compression_pct_estime=None,
                       compression_debit_mo_s=None, eta_s=None, eta_updated_ms=None,
                       progression_ms=int(time.time() * 1000), code=None)

        def publier_compression(mesure: dict[str, Any]) -> None:
            champs = {k: v for k, v in mesure.items() if k != "progression_ms"}
            champs.update(active=True, termine=False, batch_id=batch_id)
            if mesure.get("progression_ms") is not None:
                champs["progression_ms"] = mesure["progression_ms"]
            _ecrire_statut(root, **champs)

        try:
            # 6/12/2026 (vitesse) : les processus que la règle mémoire permet (jusqu'à 6) ; sinon 3 comme avant
            bilan = compresser_rubans_figes(root, age_min_s=60.0 * age_min,
                                            travailleurs=_travailleurs_du_recensement() or 3,
                                            progression_cb=publier_compression)
        except KeyboardInterrupt:
            _ecrire_statut(root, active=False, termine=True, code=130,
                           stage="COMPRESSION INTERROMPUE — source conservée si non vérifiée",
                           eta_s=None, compression_en_traitement=0)
            print("[coffre] Compression interrompue proprement ; les sources non vérifiées restent en clair.",
                  flush=True)
            return 130
        code_final = code if code else (1 if bilan["conserves_en_clair"] else 0)
        _ecrire_statut(root, active=False, termine=True, code=code_final,
                       stage="TERMINE" if code_final == 0 else "COMPRESSION/SCELLEMENT À CORRIGER",
                       pct=100.0, compression_pct_estime=100.0,
                       compression_faits=int(bilan["compresses"] + len(bilan["conserves_en_clair"])),
                       compression_candidats=int(bilan["candidats"]),
                       compression_en_traitement=0, compression_actifs=[],
                       eta_s=0.0, eta_updated_ms=int(time.time() * 1000),
                       progression_ms=int(time.time() * 1000))
        return code_final
    try:
        return main(nettoye)
    except KeyboardInterrupt:
        # Le scellage est incrémental : un lot déjà écrit reste valide et la prochaine
        # certification manuelle reprendra à la dernière frontière complète.
        print("[coffre] Ctrl+C — arrêt propre. Les lots déjà scellés restent valides ; "
              "relance une passe manuellement pour reprendre.", flush=True)
        return 130


def _point_d_entree(argv: list[str] | None = None, *, verrouiller: bool = True) -> int:
    """Exécute une passe manuelle, protégée contre deux lancements simultanés.

    ``verrouiller=False`` pour les tests qui verifient l'AIGUILLAGE des arguments : sans racine
    explicite le verrou se poserait dans l'arbre reel du projet, et un test interrompu y laisserait
    un verrou qui bloquerait la certification de la campagne pendant 6 h (defaut vu le 16/11, la
    suite de tests l'a attrape le jour meme).
    """
    import sys as _sys
    args = list(_sys.argv[1:] if argv is None else argv)
    if not verrouiller:
        return _aiguiller(args)
    verrou = _racine_des_args(args) / VERROU_RELPATH
    obtenu, mot = verrou_pid.prendre(verrou, quoi="un scellage")
    if not obtenu:
        # Rendre 0 et non une erreur : rien n'a échoué. L'autre passe couvre les mêmes
        # octets à cet instant ; le verrou protège les doubles clics et les appels concurrents.
        # Rougir ici ferait croire a une panne du coffre a chaque passage superpose.
        print(f"[coffre] RIEN A SCELLER MAINTENANT : {mot}. Le scellage en cours couvre les "
              "memes octets et reprend ou il s'arrete.", flush=True)
        return 0
    if mot:
        print(f"[coffre] {mot}", flush=True)
    try:
        return _aiguiller(args)
    except Exception as exc:  # noqa: BLE001 - 4/12/2026 : toute erreur inattendue laisse une trace lisible
        return _consigner_l_erreur(_racine_des_args(args), exc)
    finally:
        verrou_pid.rendre(verrou)


def _consigner_l_erreur(root: Path, exc: BaseException) -> int:
    """Écrit la trace complète d'une erreur inattendue dans un fichier daté ; rend 1 (échec pour le lanceur).

    4/12/2026 : deux passages (2/12 20:03, 4/12 06:07, après 90 et 109 min) sont sortis en code 1 SANS trace : la
    fenêtre du Certificateur se referme à la fin de sa chaîne et emporte le message. Ce qui ne peut pas s'écrire
    (mémoire épuisée, disque) est ignoré : le code de sortie reste le signal."""
    import traceback

    trace = "".join(traceback.format_exception(exc))
    chemin = root / COFFRE_RELDIR / time.strftime("CERTIF_ERREUR_%Y%m%dT%H%M%S.txt")
    with contextlib.suppress(Exception):
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(trace, encoding="utf-8")
    with contextlib.suppress(Exception):
        _ecrire_statut(root, active=False, termine=True, code=1,
                       stage=f"ERREUR INATTENDUE — voir {COFFRE_RELDIR / chemin.name}")
    with contextlib.suppress(Exception):
        print(trace, file=sys.stderr, flush=True)
        print(f"[coffre] ERREUR INATTENDUE : {type(exc).__name__}: {exc} — trace complète : {chemin}", flush=True)
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_point_d_entree())
