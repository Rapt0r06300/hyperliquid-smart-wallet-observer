"""Collecte UNIQUE des issues de marchés HIP-4 réglés — LECTURE SEULE, API publique Hyperliquid (`settledOutcome`).

Autorisée par Florent le 10/12/2026 (« Oui, collecte unique », puis « Tu as toutes les autorisations ») : une passe,
pas de collecteur récurrent ; toute collecte suivante se redemande. Aucun ordre, aucune signature, aucune clé.

Une ligne par marché demandé, réponse BRUTE gardée telle quelle + heure de réception :
    {"source": "settledOutcome", "outcome": int, "classe_liste": str, "http": int, "recu_ms": int, "reponse": {...}|null}
Famille du coffre `issue_hip4` (fichier `runtime/data/issues_hip4_reglees.jsonl`) : le Certificateur la scelle, jamais
cet outil. Reprise : un marché déjà écrit n'est jamais redemandé.

La passe du 10/12 (2 000 marchés vus dans la bande allmids du coffre du 26/10 au 8/12 : les 630 de 20-30 h de vie,
685 de 1-20 h et 685 de moins d'1 h tirés au hasard, graine 20261210) a tourné avec cette logique depuis le dossier de
travail, une requête toutes les 1,6 s ; sa sortie a été versée ici sans modification.

Usage : python tools/collecter_issues_hip4.py LISTE_JSON [--sortie runtime/data/issues_hip4_reglees.jsonl]
        LISTE_JSON = [["classe", outcome], ...]
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

URL_INFO = "https://api.hyperliquid.xyz/info"
SORTIE_DEFAUT = Path("runtime") / "data" / "issues_hip4_reglees.jsonl"
PAUSE_S = 1.6          # ~37 requêtes/min : bien sous la limite publique de l'IP


def demander_settled_outcome(outcome: int, essais: int = 4) -> tuple[int, dict | None]:
    """(code HTTP, réponse) ; 429 et 5xx : nouvel essai après 30 s, 60 s… ; -1 si le réseau échoue à chaque essai."""
    corps = json.dumps({"type": "settledOutcome", "outcome": int(outcome)}).encode()
    for essai in range(essais):
        rq = urllib.request.Request(URL_INFO, data=corps,
                                    headers={"Content-Type": "application/json", "User-Agent": "lecteur-public"})
        try:
            with urllib.request.urlopen(rq, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(30 * (essai + 1))
                continue
            return e.code, None
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(30 * (essai + 1))
    return -1, None


def collecter(liste, sortie: Path, *, demander: Callable[[int], tuple[int, dict | None]] = demander_settled_outcome,
              pause_s: float = PAUSE_S, horloge_ms: Callable[[], int] | None = None) -> int:
    """Demande chaque marché de `liste` (entiers, ou paires [classe, outcome]) absent de `sortie` ; renvoie le nombre
    de lignes ajoutées. Ajout seul, une ligne complète à la fois."""
    horloge_ms = horloge_ms or (lambda: int(time.time() * 1000))
    deja = set()
    if sortie.exists():
        for ligne in sortie.read_text(encoding="utf-8").splitlines():
            try:
                deja.add(int(json.loads(ligne)["outcome"]))
            except (ValueError, KeyError, TypeError):
                continue                                   # une ligne coupée reste telle quelle (refusée au scellement)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    ajoutees = 0
    with sortie.open("a", encoding="utf-8") as f:
        for element in liste:
            classe, outcome = (element if isinstance(element, (list, tuple)) else (None, element))
            outcome = int(outcome)
            if outcome in deja:
                continue
            t0 = time.time()
            code, reponse = demander(outcome)
            f.write(json.dumps({"source": "settledOutcome", "outcome": outcome, "classe_liste": classe, "http": code,
                                "recu_ms": int(horloge_ms()), "reponse": reponse}, ensure_ascii=False) + "\n")
            f.flush()
            deja.add(outcome)
            ajoutees += 1
            time.sleep(max(0.0, pause_s - (time.time() - t0)))
    return ajoutees


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("liste", type=Path)
    p.add_argument("--sortie", type=Path, default=SORTIE_DEFAUT)
    a = p.parse_args(argv)
    n = collecter(json.loads(a.liste.read_text(encoding="utf-8")), a.sortie)
    print(f"{n} marches demandes -> {a.sortie}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
