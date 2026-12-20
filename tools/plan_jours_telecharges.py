#!/usr/bin/env python3
"""LES JOURS TÉLÉCHARGÉS DU LABO : leur plan de tranches, et leur téléchargement par le labo lui-même.

Même forme que le plan tiré du coffre (`conduire_labo_par_tranches.py --depuis-le-coffre`) : `tranches`, `couverture`
(dont `dernier_ms`, que le pilote compare pour compter les jours neufs), `paper_read_only`, `real_execution`. Un jour
n'entre que si son fichier de fills SQD est VALIDÉ au manifeste ET présent : jamais un jour partiel ni deviné.

    python tools/plan_jours_telecharges.py . --depuis-utc 2026-11-18 --sortie runtime/.../plan_tranches.json

PAPER / LECTURE SEULE : le plan ne fait aucune requête réseau et n'écrit que le plan. `telecharger_si_du` (appelé par
le pilote, au plus toutes les 6 heures) lance en arrière-plan `telecharger_donnees.py --jobs sqd` : les fills COMPLETS des
jours entiers qui manquent, sans clé (Florent, 14/12/2026 : « je veux que le labo fasse tout seul, même le téléchargement
des données dont il a besoin »).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

SCHEMA = "hypersmart.plan_tranches_telechargements.v1"
SOURCE_SQD = "sqd_fills"
PREFIXE = "comptes_du_labo/"
#: 2 h par tranche : une heure du 25/11/2026 a rendu 155 291 fills de leaders et 20 082 ordres copiables (mesure du
#: 14/12) ; deux heures tiennent sous le seuil de mémoire de la phase 1, quatre non.
HEURES_PAR_TRANCHE = 2
JOUR_MS = 86_400_000
LANCEMENT = Path("runtime") / "labo_autonome" / "TELECHARGEMENT_LANCE.json"
JOURNAL = Path("runtime") / "logs" / "labo-telechargement-fills.log"
#: 15/12/2026 : écrit quand le téléchargement ne part pas faute de place (retiré au premier lancement réussi).
REFUS = Path("runtime") / "labo_autonome" / "TELECHARGEMENT_REFUSE.json"
#: Un jour SQD pèse ~470 Mo, un jour de prix de marque ~37 Mo : 20 Go laissent des semaines de marge au reste du PC.
ESPACE_LIBRE_MIN_GO = 20.0
#: Un jour SQD n'est entier qu'après minuit UTC : six heures suffisent à le prendre le jour même, sans relancer en
#: rafale un téléchargement en cours (un jour pèse ~470 Mo).
AGE_MIN_H = 6.0


def jours_valides(root: Path) -> list[str]:
    """Jours validés dont le chemin, la date et la taille correspondent au manifeste.

    Le SHA-256 des octets est contrôlé à la lecture par le pont du labo. Ce plan
    ne constitue pas à lui seul une preuve d'intégrité du contenu.
    """
    import telecharger_donnees as TD

    dossier = Path(root) / TD.DOSSIER / SOURCE_SQD
    jours = []
    for rel, m in (TD.manifeste(root, SOURCE_SQD).get("fichiers") or {}).items():
        if not isinstance(m, dict) or m.get("statut") != TD.VALIDE:
            continue
        jour, taille, digest = m.get("jour"), m.get("octets"), m.get("sha256")
        if not isinstance(jour, str) or rel != f"{PREFIXE}{jour}.parquet":
            continue
        try:
            date = dt.date.fromisoformat(jour)
            if date.isoformat() != jour or type(taille) is not int or taille <= 0:
                continue
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                continue
            chemin = dossier / rel
            if chemin.is_file() and chemin.stat().st_size == taille:
                jours.append(jour)
            elif not chemin.exists():
                # Mesure AI (Grok Bot) : un jour retiré du disque mais inscrit au dépôt privé (même empreinte, même
                # taille) reste dans le plan : le pont le ramène avant de le lire (et s'arrête s'il n'y arrive pas).
                # Sans cela, le plan s'arrêtait au jour retiré et le labo testait une fenêtre coupée sans le dire.
                import presence_en_ligne as PEL
                from sqd_fills import adresses_pour_restauration

                if (PEL.en_ligne(root, TD.DOSSIER / SOURCE_SQD / rel, sha256=digest, octets=taille)
                        or adresses_pour_restauration(Path(root), rel, m)):
                    jours.append(jour)
        except (ValueError, OSError):
            continue
    return sorted(set(jours))


def _ms(jour: str) -> int:
    return int(dt.datetime.fromisoformat(f"{jour}T00:00:00+00:00").timestamp() * 1000)


def plan(jours: list[str], *, depuis_utc: str = "", heures: int = HEURES_PAR_TRANCHE) -> dict[str, Any]:
    """Les tranches des jours CONSÉCUTIFS depuis `depuis_utc` : un trou de jour arrête le plan (jamais sauté)."""
    from hl_observer.backtesting import agregation_tranches as AG

    if not 1 <= heures <= 24 or 24 % heures:
        raise ValueError("heures par tranche : un diviseur de 24")
    retenus: list[str] = []
    for jour in jours:
        if depuis_utc and jour < depuis_utc:
            continue
        if retenus and _ms(jour) != _ms(retenus[-1]) + JOUR_MS:
            break                                     # un jour manque : le plan s'arrête au dernier jour continu
        retenus.append(jour)
    pas = heures * 3_600_000
    tranches = [[_ms(j) + k * pas, _ms(j) + (k + 1) * pas - 1] for j in retenus for k in range(24 // heures)]
    return {
        "schema": SCHEMA, "source": "TELECHARGEMENTS",
        "fenetre_depuis_ms": _ms(retenus[0]) if retenus else None, "depuis_utc": depuis_utc or None,
        "jours": retenus, "heures_par_tranche": heures,
        "tranches": tranches, "couverture": AG.couverture(tranches) if tranches else {"continue": False},
        "provenance": "fills SQD Portal (validés au manifeste) ; réception et carnets CryptoHFTData, lus à la demande",
        "paper_read_only": True, "real_execution": False,
    }


def telecharger_si_du(root: Path, *, popen: Any = None, maintenant: float | None = None,
                      espace_libre: Any = None) -> bool:
    """Lance le téléchargement des fills des jours neufs (détaché, priorité basse, sans fenêtre) si le dernier lancement a
    au moins `AGE_MIN_H` heures. 15/12/2026 (contre-audit de Grok Bot) : le témoin est écrit APRÈS un lancement réussi
    (écrit avant, un lancement raté bloquait tout 6 h ; un second téléchargement simultané est refusé par ses verrous
    ``EN_COURS_*``), et rien ne part sous `ESPACE_LIBRE_MIN_GO` Go libres (refus écrit dans `REFUS`).
    Le téléchargement reprend exactement où il s'est arrêté et ne redemande jamais un jour déjà validé.

    14/12/2026 : puis les bougies de 5 minutes (juges « gros ordres 8 h », coffre figé), puis les PRIX DE MARQUE du site (CryptoHFTData sans clé), que les juges en avant du portage lisent seuls
    (3 h au plus par lancement, 60 fichiers par minute). Les carnets et les trades ne sont PAS pris en masse : le pont
    les lit à la demande, heure par heure, pour les seules tranches préparées."""
    import subprocess

    root = Path(root)
    t = time.time() if maintenant is None else maintenant
    try:
        dernier = float(json.loads((root / LANCEMENT).read_text(encoding="utf-8"))["ts"])
    except (OSError, ValueError, KeyError, TypeError):
        dernier = None
    if dernier is not None and t - dernier < AGE_MIN_H * 3600:
        return False
    import shutil

    libre_go = float((espace_libre or (lambda r: shutil.disk_usage(r).free))(root)) / 1e9
    (root / REFUS).parent.mkdir(parents=True, exist_ok=True)
    if libre_go < ESPACE_LIBRE_MIN_GO:
        (root / REFUS).write_text(json.dumps({"ts": t, "raison": "PLACE_INSUFFISANTE", "libre_go": round(libre_go, 1),
                                              "minimum_go": ESPACE_LIBRE_MIN_GO}), encoding="utf-8")
        print(f"[{time.strftime('%H:%M:%S')}] Téléchargement des jours neufs NON lancé : {libre_go:.1f} Go libres, il en faut "
              f"{ESPACE_LIBRE_MIN_GO}. Rien n'est perdu : il repartira dès que la place sera revenue.", flush=True)
        return False
    (root / REFUS).unlink(missing_ok=True)
    (root / JOURNAL).parent.mkdir(parents=True, exist_ok=True)
    drapeaux = 0
    for nom in ("BELOW_NORMAL_PRIORITY_CLASS", "CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
        drapeaux |= int(getattr(subprocess, nom, 0))
    with (root / JOURNAL).open("ab") as sortie:
        (popen or subprocess.Popen)([sys.executable, "-X", "utf8", str(RACINE / "tools" / "telecharger_donnees.py"),
                                     "--racine", str(root),
                                     # 19/12/2026 : + réparation des positions (photo du jour, puis fills entre
                                     # deux photos) et des liquidations (0xArchive) : arrêtées au 16/11 et au 14/12
                                     "--jobs", "sqd", "bougies", "cryptohftdata", "positions_api", "positions",
                                     "oxarchive", "--types-chd", "mark_price"],
                                    stdout=sortie, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    creationflags=drapeaux, cwd=str(root))
    (root / LANCEMENT).parent.mkdir(parents=True, exist_ok=True)
    (root / LANCEMENT).write_text(json.dumps({"ts": t}), encoding="utf-8")
    return True


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("root", type=Path)
    p.add_argument("--depuis-utc", default="")
    p.add_argument("--sortie", type=Path, required=True)
    p.add_argument("--heures", type=int, default=HEURES_PAR_TRANCHE)
    a = p.parse_args(argv)
    if a.depuis_utc:
        try:
            dt.date.fromisoformat(a.depuis_utc)
        except ValueError:
            print(f"  PLAN INDISPONIBLE : --depuis-utc {a.depuis_utc!r} n'est pas un jour AAAA-MM-JJ")
            return 2
    contenu = plan(jours_valides(a.root), depuis_utc=a.depuis_utc, heures=a.heures)
    if not contenu["tranches"]:
        print(f"  PLAN INDISPONIBLE : aucun jour de fills téléchargé et validé depuis {a.depuis_utc or 'le début'}")
        return 2
    a.sortie.parent.mkdir(parents=True, exist_ok=True)
    tmp = a.sortie.with_name(a.sortie.name + ".tmp")
    tmp.write_text(json.dumps(contenu, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, a.sortie)
    print(f"  PLAN DES JOURS TÉLÉCHARGÉS : {contenu['jours'][0]} -> {contenu['jours'][-1]} "
          f"({len(contenu['jours'])} jours, {len(contenu['tranches'])} tranches de {a.heures} h) : {a.sortie}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
