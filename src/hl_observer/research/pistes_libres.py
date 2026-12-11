"""PISTES LIBRES du banc des hypothèses (10/12/2026, Florent : « fais tout »).

Une piste libre est une idée qui ne s'écrit pas dans la grammaire du banc (marchés à issue, carte des liquidations…).
Elle passe quand même par le labo : déclarée AVANT toute mesure, mesurée UNE fois par un script dont l'empreinte est
gelée à la déclaration, jugée avec les règles du banc (``banc_hypotheses.bilan`` : découverte 60 % des jours, corrigée
pour TOUTES les mesures déjà faites, banc et pistes libres ; confirmation 40 % sur d'autres jours ; gel seulement si
les deux passent), et notée dans le MÊME registre que le banc, sous des types à part (``LIBRE_*``) que le banc ne lit
pas : il ne saurait pas recalculer leurs trades.

Ce module est pur : il ne lit ni n'écrit rien. L'outil est ``tools/piste_libre.py``.
"""
from __future__ import annotations

import datetime as dt
import math
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from hl_observer.research import banc_hypotheses as B

#: Le registre du banc : les pistes libres y sont notées à côté des hypothèses de la grammaire.
REGISTRE = Path("runtime") / "research_lab" / "banc_hypotheses" / "REGISTRE.jsonl"
TYPE_CHOIX, TYPE_MESURE, TYPE_GEL = "LIBRE_CHOIX", "LIBRE_MESURE", "LIBRE_GEL"
#: Même découpage que le banc (``tools/banc_des_hypotheses.py::PART_DECOUVERTE``).
PART_DECOUVERTE = 0.6
CHAMPS = ("ident", "en_clair", "protocole", "script", "premier_jour", "dernier_jour", "cout_aller_retour_pb")


def jours_du_protocole(premier: str, dernier: str) -> list[str]:
    """Les jours UTC (AAAA-MM-JJ) du protocole, bornes comprises."""
    debut, fin = dt.date.fromisoformat(str(premier)), dt.date.fromisoformat(str(dernier))
    if fin < debut:
        raise ValueError("dernier_jour avant premier_jour")
    return [(debut + dt.timedelta(days=k)).isoformat() for k in range((fin - debut).days + 1)]


def decouper(jours: Sequence[str]) -> tuple[list[str], list[str]]:
    coupe = int(round(len(jours) * PART_DECOUVERTE))
    return list(jours[:coupe]), list(jours[coupe:])


def erreurs_de_declaration(decl: Mapping[str, Any]) -> list[str]:
    manquants = [c for c in CHAMPS if decl.get(c) in (None, "")]
    if manquants:
        return [f"champ manquant : {', '.join(manquants)}"]
    erreurs: list[str] = []
    if not str(decl["ident"]).startswith("libre:"):
        erreurs.append("ident doit commencer par « libre: »")
    try:
        jours_du_protocole(decl["premier_jour"], decl["dernier_jour"])
    except (TypeError, ValueError):
        erreurs.append("premier_jour / dernier_jour : dates AAAA-MM-JJ, la première au plus tard la seconde")
    cout = decl.get("cout_aller_retour_pb")
    if isinstance(cout, bool) or not isinstance(cout, (int, float)) or not math.isfinite(cout) or cout < 0:
        erreurs.append("cout_aller_retour_pb : nombre positif ou nul")
    return erreurs


def _fini(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def trades_depuis(lignes: Iterable[Mapping[str, Any]]) -> list[B.Trade]:
    """Les trades d'une étude : ``coin``, ``minute`` (minute UTC de la DÉCISION), ``sens`` (+1/−1), ``net_pb`` (frais
    compris), ``marche_pb`` facultatif. Une ligne invalide fait tout refuser : on ne juge pas un fichier à moitié lu."""
    sortie = []
    for k, x in enumerate(lignes, start=1):
        minute, sens = x.get("minute"), x.get("sens")
        if (not str(x.get("coin") or "").strip() or isinstance(minute, bool) or not isinstance(minute, int) or minute < 0
                or sens not in (1, -1) or isinstance(sens, bool) or not _fini(x.get("net_pb"))
                or (x.get("marche_pb") is not None and not _fini(x.get("marche_pb")))):
            raise ValueError(f"ligne {k} invalide : {dict(x)}")
        sortie.append(B.Trade(coin=str(x["coin"]), minute=minute, sens=sens, net_pb=float(x["net_pb"]),
                              marche_pb=None if x.get("marche_pb") is None else float(x["marche_pb"])))
    return sortie


def mesures_libres(lignes: Iterable[Mapping[str, Any]]) -> int:
    return sum(1 for x in lignes if x.get("type") == TYPE_MESURE)


def mesures_deja_faites(lignes: Sequence[Mapping[str, Any]]) -> int:
    """Pour la correction : les mesures du banc (une par hypothèse et par jeu de données, comme le banc les compte) plus
    toutes les pistes libres mesurées."""
    banc = {str(x.get("ident")) + ("@externe" if x.get("donnees") == "externe" else "")
            for x in lignes if x.get("type") == "MESURE"}
    return len(banc) + mesures_libres(lignes)


def juger(decl: Mapping[str, Any], trades: Sequence[B.Trade], *, mesures_deja: int) -> dict[str, Any]:
    """Le jugement du banc, sur les jours DÉCLARÉS. Un trade hors de ces jours est un écart au protocole : refusé."""
    jours = jours_du_protocole(decl["premier_jour"], decl["dernier_jour"])
    dehors = sorted({B.jour_de(t.minute) for t in trades} - set(jours))
    if dehors:
        raise ValueError(f"trades hors des jours déclarés : {', '.join(dehors[:5])}")
    decouverte, confirmation = decouper(jours)
    return B.bilan(trades, jours_decouverte=decouverte, jours_confirmation=confirmation,
                   hypotheses_mesurees=int(mesures_deja) + 1, duree_min=int(decl.get("duree_min") or 0))
