#!/usr/bin/env python3
"""TÉLÉCHARGEMENTS TOUJOURS À JOUR, SANS GÊNER LE PC (13/12/2026).

DEMANDE DE FLORENT, le 13/12/2026 : « je ne veux plus qu'on collecte manuellement… couvrir 100 % des données
nécessaires au labo en les téléchargeant… prêtes pour passer au certificateur ». Puis : « Fais tout ce qu'on doit
faire… bien branché ».

POURQUOI : sans ce lancement automatique, les téléchargements ne tournent que sur un double-clic. Or la photo des
positions de tous les comptes du labo par l'API publique (une par jour UTC) n'ancre la reconstruction exacte des
positions que si elle est prise CHAQUE jour ; et le labo n'a de jours neufs que si quelqu'un relance.

CE QUE FAIT CET OUTIL, lancé par une tâche planifiée Windows (toutes les 6 h, sans fenêtre : pythonw) :
* il lance ``TELECHARGER_DONNEES.cmd`` en entier (toutes les sources du registre), sans fenêtre et sans pause finale
  (CV_NO_PAUSE), en classe INACTIVE (IDLE), gardé discret jusqu'à sa fin : la MÊME mécanique que le coffre
  automatique (``coffre_a_jour_automatique``), avec SON état et SES journaux ;
* à 03:30, 09:30, 15:30, 21:30 : décalé de 3 h sur le Certificateur (00:30, 06:30, …) ; chaque passage du
  Certificateur trouve ainsi des jours neufs, et les deux ne démarrent jamais ensemble ;
* il ne s'efface PAS devant un passage du Certificateur : le .cmd reporte lui-même l'admission au coffre (étape 2/3)
  et garde les fichiers vérifiés ; il ne lance rien en double : chaque source longue a son verrou, un téléchargement
  général déjà en cours fait sortir le .cmd aussitôt (code 2, écrit dans l'état) ;
* il reporte si la mémoire disponible est sous le seuil du coffre (le labo et son IA d'abord).

Lecture seule côté marché : aucune clé, aucun ordre, rien de payant (règles du registre ``config/sources_donnees.json``).
État : ``runtime/data/telechargements_a_jour_automatique.json`` ; sorties : ``runtime/logs/telechargements_a_jour_automatique/``.
``--installer`` / ``--retirer`` / ``--etat`` : la tâche planifiée ``\\Alina\\Telechargements a jour``.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

import psutil  # noqa: E402

from tools import coffre_a_jour_automatique as A  # noqa: E402 -- le MÊME module que ses tests (un seul objet)

LANCEUR = "TELECHARGER_DONNEES.cmd"
ETAT = Path("runtime") / "data" / "telechargements_a_jour_automatique.json"
JOURNAUX = Path("runtime") / "logs" / "telechargements_a_jour_automatique"
NOM_TACHE = r"\Alina\Telechargements a jour"
SCHEMA = "hypersmart.telechargements_a_jour_automatique.v1"
HEURES_PAR_DEFAUT = 6
#: entre deux passages du Certificateur (00:30 + 6 h k) : 03:30, 09:30, 15:30, 21:30
DECALAGE_H = 3


def _jamais_en_cours(_processus: Sequence[tuple[str, str]]) -> bool:
    """Les verrous de ``telecharger_donnees.py`` décident (un par source longue + un général) : un lancement qui ne
    trouve rien à faire sort aussitôt avec le code 2, écrit dans l'état. Un passage du Certificateur n'empêche pas de
    télécharger : le .cmd en reporte seulement l'admission."""
    return False


def passage(racine: Path, *, processus: Sequence[tuple[str, str]] | None = None,
            memoire_disponible_o: int | None = None, pas_s: float = 5.0,
            nom_lanceur: str = LANCEUR) -> dict[str, Any]:
    return A.passage(Path(racine), processus=processus, memoire_disponible_o=memoire_disponible_o, pas_s=pas_s,
                     nom_lanceur=nom_lanceur, en_cours=_jamais_en_cours, etat_rel=ETAT, journaux_rel=JOURNAUX,
                     schema=SCHEMA)


def prochain_creneau(heures: int, *, maintenant: dt.datetime | None = None) -> str:
    return A._prochain_creneau(heures, maintenant=maintenant, decalage_h=DECALAGE_H)


def _description(heures: int) -> str:
    return (f"Telechargements toujours a jour pour le labo (Florent, 13/12/2026) - toutes les {heures} h, decale de "
            f"{DECALAGE_H} h sur le coffre : {LANCEUR} sans fenetre, discret (priorite inactive, disque et memoire tres "
            "bas), lecture seule, rien de payant ; une source deja en cours n'est jamais lancee deux fois. "
            f"Etat : {ETAT}")


def xml_tache(*, pythonw: Path, script: Path, racine: Path, heures: int, debut: str) -> str:
    return A.xml_tache(pythonw=pythonw, script=script, racine=racine, heures=heures, debut=debut,
                       description=_description(heures))


def installer(racine: Path, *, heures: int) -> int:
    return A.installer(Path(racine), heures=heures, nom_tache=NOM_TACHE,
                       script=Path(racine) / "tools" / Path(__file__).name, description=_description(heures),
                       decalage_h=DECALAGE_H)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--installer", action="store_true", help="installer (ou remplacer) la tâche planifiée")
    p.add_argument("--retirer", action="store_true", help="retirer la tâche planifiée")
    p.add_argument("--etat", action="store_true", help="afficher la tâche planifiée et le dernier lancement")
    p.add_argument("--heures", type=int, default=HEURES_PAR_DEFAUT)
    a = p.parse_args(argv)
    racine = Path(a.root).resolve()
    if a.installer:
        return installer(racine, heures=a.heures)
    if a.retirer:
        return A.retirer(NOM_TACHE)
    if a.etat:
        return A.afficher_etat(racine, NOM_TACHE, ETAT)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    etat = passage(racine)
    code = (etat.get("dernier_passage") or {}).get("code") if etat["derniere_decision"]["raison"] == "LANCE" else 0
    return int(code or 0)


if __name__ == "__main__":
    raise SystemExit(main())
