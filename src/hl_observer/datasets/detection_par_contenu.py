"""Détecter les DONNÉES par leur CONTENU, partout dans le projet (6/12/2026).

Florent : « Et détecter tous les fichiers contenant des données partout dans le dossier ». Mesuré le 6/12 : le
recensement classait par DOSSIER, et 4 945 fichiers restaient « INCONNU » — de vraies observations (31 760 TWAP de
`runtime/research_lab/data/twap/twap_historique.jsonl`, jamais scellés) noyées parmi des états JSON, 3 771 manifestes
annexes de shards BBO et des sauvegardes. Ici, un fichier sans règle est LU (sa tête seulement, ``TETE_OCTETS``) :

* des lignes horodatées qu'une famille du coffre reconnaît → ``DONNEES_HORS_ZONE`` (hors des zones de collecte : le
  scelleur ne les voit pas) ;
* des lignes horodatées qu'aucune famille ne reconnaît → ``DONNEES_SANS_FAMILLE`` (il faut une famille au coffre) ;
* un seul document JSON qui n'est pas une liste d'observations → état (par conception, motif dit) ;
* sinon → ``INCONNU``, dit tel quel : rien n'est classé à l'aveugle.

Les deux premiers verdicts sont BLOQUANTS : tant qu'il en reste, la couverture ne peut pas être déclarée à 100 %.
Lecture seule.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from hl_observer.datasets.coffre_certifie import sniffer_famille
from hl_observer.datasets.flux_compresse import ouvrir_lecture

DONNEES_HORS_ZONE = "DONNEES_HORS_ZONE"
DONNEES_SANS_FAMILLE = "DONNEES_SANS_FAMILLE"
TETE_OCTETS = 256 * 1024
LIGNES_LUES = 50
#: un document JSON de cette taille au plus est lu en entier pour savoir s'il est une liste d'observations
DOCUMENT_LU_EN_ENTIER = 8 * 2**20
#: une valeur numérique dans ces bornes est un horodatage (ms ou s, 2017 → 2036)
BORNES_MS = (1_500_000_000_000, 2_100_000_000_000)
BORNES_S = (1_500_000_000, 2_100_000_000)
ETAT = "ETAT : un seul document JSON (état, réglage ou rapport), pas une suite d'observations"
#: dossiers appris le 6/12/2026 (motif, genre, pourquoi), ajoutés à la table des zones du recensement
ZONES_APPRISES = (
    (".fallow", "ENVIRONNEMENT", "cache d'un outil d'analyse du code"),
    ("runtime/archives", "DOC", "copies du code (Projet_invest_clean_*.zip, lues le 6/12/2026 : sans données de "
                                "marché ; la dernière, du 31/10 15:22, est illisible)"),
    # 12/12/2026 : comparaison d'index du 9/12 (sorties de phase 1 du labo : carnets, méta-ordres, bilans), recalculées
    # depuis le coffre comme dans les tranches runtime/labo_* : un espace de travail dérivé, jamais une observation
    ("runtime/comparatif_index_labo_*", "DERIVE", "espace de travail du labo : comparaison d'index du 9/12/2026, "
                                                  "sorties de phase 1 recalculées depuis le coffre"),
)
_FLUX = (".jsonl", ".ndjson", ".jsonl.gz", ".ndjson.gz", ".jsonl.zst")  # zstd-ok: extensions reconnues, la forme zstd comprise
_DOCUMENTS = (".json", ".json.gz", ".json.zst")  # zstd-ok: extensions reconnues, la forme zstd comprise


def _horodate(record: Any) -> bool:
    if not isinstance(record, dict):
        return False
    for v in record.values():
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        if BORNES_MS[0] <= v <= BORNES_MS[1] or BORNES_S[0] <= v <= BORNES_S[1]:
            return True
    return False


def _lire(chemin: Path, limite: int) -> bytes:
    with ouvrir_lecture(chemin, "rb") as flux:       # clair, gzip ou zstd : le lecteur commun du projet
        return flux.read(limite)


def _records(tete: bytes, complet: bool) -> list[Any]:
    lignes = tete.split(b"\n")
    if not complet:
        lignes = lignes[:-1]                       # la dernière ligne lue peut être coupée
    sortie = []
    for ligne in lignes[:LIGNES_LUES]:
        if ligne.strip():
            try:
                sortie.append(json.loads(ligne))
            except ValueError:
                return []                          # pas un flux de lignes JSON
    return sortie


def _observations(records: list[Any]) -> tuple[str, str, tuple[str, str] | None] | None:
    horodates = [r for r in records if _horodate(r)]
    if not horodates:
        return None
    for r in horodates:
        famille = sniffer_famille(r)
        if famille is not None:
            return (DONNEES_HORS_ZONE, f"{len(horodates)} ligne(s) horodatée(s) lue(s) de la famille {famille[0]}, "
                                       "que le scelleur ne trouve ni par le nom ni par l'emplacement", famille)
    return (DONNEES_SANS_FAMILLE, f"{len(horodates)} ligne(s) horodatée(s) lue(s), d'aucune famille du coffre : "
                                  "jamais scellées tant qu'une famille ne les reconnaît pas", None)


def _observe(record: Any) -> bool:
    """Une OBSERVATION porte sa source ou les marqueurs PAPER du projet ; mesuré le 6/12 : les comptes de fonctionnement
    horodatés (fenêtres de trous, santé par coin, budget de messages, audits) n'en portent pas — ce sont des états."""
    return _horodate(record) and ("source" in record or ("read_only" in record and "real_execution" in record))


def _document(objet: Any) -> tuple[str, str, tuple[str, str] | None]:
    """Un document JSON entier : une liste d'observations, ou un objet qui en ENVELOPPE une (une clé dont la valeur est
    une liste d'observations), contient des données ; sinon c'est un état."""
    listes = [("", objet)] if isinstance(objet, list) else         [(f"clé « {c} » : ", v) for c, v in objet.items() if isinstance(v, list)] if isinstance(objet, dict) else []
    for prefixe, valeur in listes:
        observees = [x for x in valeur[:LIGNES_LUES] if _observe(x)]
        if len(observees) >= (1 if not prefixe else 2):
            v, d, f = _observations(observees) or ("", "", None)
            return v, prefixe + d, f
    return "PAR_CONCEPTION", ETAT, None


def classer(chemin: Path) -> tuple[str, str, tuple[str, str] | None]:
    """(verdict, détail, famille) d'un fichier qu'aucune règle de dossier ne classe ; lecture seule."""
    nom = chemin.name.lower()
    flux, document = nom.endswith(_FLUX), nom.endswith(_DOCUMENTS)
    if not (flux or document):
        return "INCONNU", "format que le détecteur ne lit pas (binaire, base, archive)", None
    try:
        taille = chemin.stat().st_size
        tete = _lire(chemin, DOCUMENT_LU_EN_ENTIER if document else TETE_OCTETS)
    except (OSError, EOFError, ValueError) as exc:     # gzip.BadGzipFile hérite d'OSError
        return "INCONNU", f"illisible ({type(exc).__name__})", None
    complet = len(tete) < (DOCUMENT_LU_EN_ENTIER if document else TETE_OCTETS) or len(tete) >= taille
    records = _records(tete, complet)
    if document and len(records) == 1 and complet and isinstance(records[0], (list, dict)):
        return _document(records[0])
    if records and (flux or len(records) >= 2):
        return _observations(records) or ("INCONNU", "lignes JSON sans horodatage reconnaissable", None)
    if document and complet:
        try:
            entier = json.loads(tete)
        except ValueError:
            return "INCONNU", "document JSON illisible", None
        return _document(entier)
    if document and tete.lstrip()[:1] == b"{":
        return "PAR_CONCEPTION", f"{ETAT} (objet de {taille / 2**20:.0f} Mo, lu en partie)", None
    return "INCONNU", "contenu JSON trop grand ou non reconnu", None
