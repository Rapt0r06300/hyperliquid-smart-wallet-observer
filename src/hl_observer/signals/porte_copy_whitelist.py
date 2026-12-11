"""PORTE COPY-WHITELIST (#185, 20/07) — le DEUXIÈME verrou du copy-follow.

CONTEXTE
--------
Le copy global est mort et enterré : −7,97 bps sur 24 133 signaux OOS, à coût ZÉRO
(loi du 11/07 — le leader moyen est contrarien). Le premier verrou (edge empirique,
fusion_runtime) bloque donc le chemin. MAIS la mesure C12 a montré qu'une MINORITÉ de
leaders a un markout forward positif individuel : `tools/ecrire_copy_whitelist.py` les
sélectionne (deny-by-default : peu d'événements → rejeté) dans
`runtime/data/copy_whitelist.json`.

CE MODULE = la porte qui impose : même si le verrou d'edge s'ouvrait un jour, on ne suit
QUE des leaders individuellement prouvés ET une campagne Copy-Vault vNext frozen
explicitement certifiée. La whitelist legacy ne peut plus ouvrir la promotion : elle
RESTREINT seulement une preuve économique vNext valide.

DENY-BY-DEFAULT ABSOLU : fichier absent, vide, périmé, illisible, signal sans adresse,
leader hors liste, campagne vNext absente/illisible/invalide ou famille différente →
REFUS motivé. Aucun de ces cas n'est une exception silencieuse.
"""
from __future__ import annotations

import json
import math
import time
from collections.abc import Mapping
from pathlib import Path

from hl_observer.simulation.vnext_promotion_protocol import validate_certification_entry

#: au-delà, la liste est PÉRIMÉE : un markout mesuré il y a 3 jours ne vaut plus permission
AGE_MAX_WHITELIST_H = 24.0

CHEMIN_WHITELIST = Path("runtime") / "data" / "copy_whitelist.json"
CHEMIN_CERTIFICATION_VNEXT = (
    Path("runtime") / "reports" / "economic_campaigns" / "copy_vault.json"
)

MOTIF_ABSENTE = "COPY_WHITELIST_ABSENTE"
MOTIF_ILLISIBLE = "COPY_WHITELIST_ILLISIBLE"
MOTIF_VIDE = "COPY_WHITELIST_VIDE_VERROUILLEE"
MOTIF_PERIMEE = "COPY_WHITELIST_PERIMEE"
MOTIF_SANS_ADRESSE = "COPY_SIGNAL_SANS_ADRESSE"
MOTIF_HORS_LISTE = "COPY_LEADERS_HORS_WHITELIST"
MOTIF_CERTIFICATION_VNEXT_INVALIDE = "COPY_CERTIFICATION_VNEXT_ABSENTE_OU_INVALIDE"
MOTIF_NON_COPIABLE_LABO = "COPY_LEADER_NON_COPIABLE_MESURE_LABO"
MOTIF_CONSENSUS_CLONES = "COPY_CONSENSUS_CLONES_MEME_OPERATEUR"
MOTIF_CLASSIFICATION_CONTRADICTOIRE = "COPY_LEADER_CLASSIFICATION_CONTRADICTOIRE"

_CLASSIFICATION_CONTRADICTOIRE = ("__CONTRADICTORY__", "__CONTRADICTORY__")

#: plan publié par l'étude de copiabilité du labo (classes d'opérateurs + grappes d'adresses)
CHEMIN_PLAN_LABO = Path("runtime") / "data" / "copy_vault_besoins_collecte.json"


def charger_classes_labo(root: str | Path = ".") -> dict[str, tuple[str, str]]:
    """``adresse -> (operateur, archetype)``; les conflits restent explicitement ambigus.

    Ces faits ne peuvent que RESTREINDRE : ils n'ouvrent jamais un signal, et leur absence
    laisse intacts tous les autres verrous (whitelist + certification vNext).
    """
    try:
        plan = json.loads((Path(root) / CHEMIN_PLAN_LABO).read_text(encoding="utf-8"))
        lignes = plan.get("leaders") or []
    except (OSError, ValueError, TypeError, AttributeError):
        return {}
    classes: dict[str, tuple[str, str]] = {}
    for ligne in lignes:
        if not isinstance(ligne, Mapping):
            continue
        operateur = str(ligne.get("unit") or "").strip().lower()
        archetype = str(ligne.get("archetype") or "").strip().upper()
        if not operateur or not archetype:
            continue
        adresses = ligne.get("addresses") if isinstance(ligne.get("addresses"), list) else []
        for adresse in [operateur, *adresses]:
            cle = str(adresse or "").strip().lower()
            if not cle:
                continue
            classification = (operateur, archetype)
            precedente = classes.get(cle)
            if precedente == _CLASSIFICATION_CONTRADICTOIRE:
                continue
            if precedente is not None and precedente != classification:
                classes[cle] = _CLASSIFICATION_CONTRADICTOIRE
            else:
                classes[cle] = classification
    return classes


def charger_whitelist(root: str | Path = ".", *, now: float | None = None) -> dict:
    """Charge une whitelist récente et de forme stricte. Toute ambiguïté refuse."""
    chemin = Path(root) / CHEMIN_WHITELIST
    if not chemin.exists():
        return {"adresses": frozenset(), "motif_indispo": MOTIF_ABSENTE}
    try:
        d = json.loads(chemin.read_text(encoding="utf-8"))
        if not isinstance(d, Mapping):
            raise TypeError("whitelist root must be an object")
        genere_brut = d.get("genere_ts")
        gardes = d.get("gardes")
        if (
            isinstance(genere_brut, bool)
            or not isinstance(genere_brut, (int, float))
            or not isinstance(gardes, list)
            or any(not isinstance(garde, Mapping) for garde in gardes)
        ):
            raise TypeError("whitelist timestamp or guards have invalid shape")
        genere = float(genere_brut)
        decision_time_raw = time.time() if now is None else now
        if (
            isinstance(decision_time_raw, bool)
            or not isinstance(decision_time_raw, (int, float))
        ):
            raise TypeError("decision timestamp must be numeric")
        decision_time = float(decision_time_raw)
        if not math.isfinite(genere) or not math.isfinite(decision_time):
            raise ValueError("whitelist timestamps must be finite")
        addresses: set[str] = set()
        for garde in gardes:
            address = garde.get("adresse")
            if not isinstance(address, str) or not address.strip():
                raise TypeError("whitelist guard address has invalid shape")
            addresses.add(address.strip().lower())
    except (ValueError, OSError, TypeError, OverflowError):
        return {"adresses": frozenset(), "motif_indispo": MOTIF_ILLISIBLE}
    age_seconds = decision_time - genere
    if genere <= 0 or age_seconds < 0 or age_seconds > AGE_MAX_WHITELIST_H * 3600.0:
        return {"adresses": frozenset(), "motif_indispo": MOTIF_PERIMEE}
    if not addresses:
        return {"adresses": frozenset(), "motif_indispo": MOTIF_VIDE}
    return {"adresses": frozenset(addresses), "motif_indispo": None}


def _certification_vnext_copy_valide(root: str | Path) -> bool:
    """Vérifie la preuve canonique frozen ; toute ambiguïté refuse la promotion."""
    chemin = Path(root) / CHEMIN_CERTIFICATION_VNEXT
    try:
        campagne = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return False
    if not isinstance(campagne, Mapping):
        return False
    if str(campagne.get("family") or "").strip().lower() != "copy_vault":
        return False
    preuve = campagne.get("vnext_promotion")
    if not isinstance(preuve, Mapping):
        return False
    freeze = preuve.get("freeze_manifest")
    if not isinstance(freeze, Mapping):
        return False
    if str(freeze.get("family") or "").strip().lower() != "copy_vault":
        return False
    try:
        return bool(validate_certification_entry(preuve))
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def signal_copy_autorise(adresses_votantes, root: str | Path = ".", *,
                         now: float | None = None) -> tuple[bool, str | None]:
    """(autorise, motif_de_refus). Whitelist restrictive + preuve vNext obligatoire.

    TOUS les votants gagnants doivent être whitelistés. Ensuite seulement, la campagne
    Copy-Vault frozen doit porter une entrée vNext certifiable liée à la même famille.
    Une whitelist legacy fraîche, même parfaite, n'est donc jamais une autorisation seule.
    """
    votants = [str(a or "").lower() for a in (adresses_votantes or []) if a]
    if not votants:
        return False, MOTIF_SANS_ADRESSE
    wl = charger_whitelist(root, now=now)
    if wl["motif_indispo"]:
        return False, wl["motif_indispo"]
    hors = [a for a in votants if a not in wl["adresses"]]
    if hors:
        return False, MOTIF_HORS_LISTE
    # Verrous issus des MESURES du labo (restrictifs uniquement).
    # 1) La whitelist juge un markout mesuré depuis l'instant du fill ; or pour un opérateur
    #    à haute fréquence l'information est consommée avant que nous puissions l'observer :
    #    son markout « au fill » n'est pas un prix d'entrée accessible au copieur.
    # 2) Plusieurs adresses d'un même opérateur ne forment pas un consensus : c'est un seul
    #    signal répété (diversification apparente).
    classes = charger_classes_labo(root)
    distincts = set(votants)
    if any(classes.get(a) == _CLASSIFICATION_CONTRADICTOIRE for a in distincts):
        return False, MOTIF_CLASSIFICATION_CONTRADICTOIRE
    if any(classes.get(a, ("", ""))[1] == "HFT" for a in votants):
        return False, MOTIF_NON_COPIABLE_LABO
    if len(distincts) > 1 and len({classes.get(a, (a, ""))[0] for a in distincts}) == 1:
        return False, MOTIF_CONSENSUS_CLONES
    if not _certification_vnext_copy_valide(root):
        return False, MOTIF_CERTIFICATION_VNEXT_INVALIDE
    return True, None


__all__ = [
    "charger_whitelist", "signal_copy_autorise", "AGE_MAX_WHITELIST_H",
    "CHEMIN_WHITELIST", "CHEMIN_CERTIFICATION_VNEXT", "MOTIF_ABSENTE",
    "MOTIF_ILLISIBLE", "MOTIF_VIDE", "MOTIF_PERIMEE", "MOTIF_SANS_ADRESSE",
    "MOTIF_HORS_LISTE", "MOTIF_CERTIFICATION_VNEXT_INVALIDE",
    "MOTIF_NON_COPIABLE_LABO", "MOTIF_CONSENSUS_CLONES",
    "MOTIF_CLASSIFICATION_CONTRADICTOIRE", "CHEMIN_PLAN_LABO", "charger_classes_labo",
]
