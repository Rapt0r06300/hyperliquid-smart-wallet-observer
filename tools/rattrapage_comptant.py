"""RATTRAPAGE DES BOUGIES DU COMPTANT Hyperliquid, par le Certificateur (4/12/2026). PAPER, lecture seule.

DEMANDE DE FLORENT, le 4/12/2026 : « On ne peut pas le réparer avec rattrapage cmd via certification ? » — « Les
cotations au comptant » — « Oui ». Le coffre n'avait AUCUNE donnée du comptant : la jambe « comptant » du portage couvert
n'était pas mesurable.

CE QUE C'EST, ET CE QUE CE N'EST PAS : Hyperliquid ne garde aucun historique des prix acheteur/vendeur (seul un
enregistrement en direct les garde). Il garde les BOUGIES (``candleSnapshot``, 5 000 au plus : ≈ 208 jours en bougies
d'une heure). Ce module ramène les bougies d'une heure de chaque paire au comptant connue du portage (noms natifs « @N »,
``PAIRES_CANDIDATES.json``) dans ``runtime/history/candles_comptant_1h.jsonl`` ; l'étape 2 du Certificateur les scelle
dans leur PROPRE famille du coffre (``candle_comptant``), jamais mêlée aux bougies des contrats. Il reprend juste après
la dernière bougie déjà écrite ; une bougie encore ouverte n'est jamais écrite. Seul endpoint : ``candleSnapshot``
(public). Aucun ordre, aucune clé, aucune signature.

    python tools/rattrapage_comptant.py --root .        (le rattrapage complet l'appelle aussi, étape 1 du Certificateur)
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

PAIRES = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "portage_elargi" / "PAIRES_CANDIDATES.json"
SORTIE = Path("runtime") / "history" / "candles_comptant_1h.jsonl"
ETAT = Path("runtime") / "history" / "candles_comptant_1h.etat.json"
INTERVALLE, PAS_MS = "1h", 3_600_000
PROFONDEUR = 5000                     # candleSnapshot ne rend que les 5 000 dernières bougies
SOURCE = "REST_BACKFILL_COMPTANT_1H"


def paires(racine: Path) -> list[tuple[str, str]]:
    """Les paires au comptant de nom natif « @N », sans doublon, avec leur contrat ; rien si la liste manque."""
    try:
        brut = json.loads((racine / PAIRES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    vues: dict[str, str] = {}
    for p in brut if isinstance(brut, list) else []:
        comptant, contrat = str((p or {}).get("comptant") or ""), str((p or {}).get("contrat") or "")
        if comptant.startswith("@") and contrat and comptant not in vues:
            vues[comptant] = contrat
    return list(vues.items())


def _lire_etat(racine: Path) -> dict[str, int]:
    try:
        brut = json.loads((racine / ETAT).read_text(encoding="utf-8"))
        return {str(k): int(v) for k, v in brut.items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def _ecrire_etat(racine: Path, etat: dict[str, int]) -> None:
    chemin = racine / ETAT
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_name(chemin.name + ".tmp")
    tmp.write_text(json.dumps(etat, sort_keys=True), encoding="utf-8")
    tmp.replace(chemin)


def rattraper(racine: Path, *, now_ms: int | None = None, poster: Callable[..., Any] | None = None,
              dire: Callable[[str], None] = print, budget_s: float = 600.0, pause_s: float = 0.4) -> dict[str, Any]:
    """Une passe : pour chaque paire, les bougies closes depuis la dernière écrite (ou 5 000 h en arrière)."""
    import backfill_candles_vaults as BF

    poster = poster or BF._post_candles
    maintenant = int(time.time() * 1000) if now_ms is None else int(now_ms)
    liste = paires(racine)
    etat = _lire_etat(racine)
    bilan: dict[str, Any] = {"paires": len(liste), "bougies": 0, "echecs": [], "budget_atteint": False}
    if not liste:
        dire("[comptant] aucune liste de paires au comptant : rien à rattraper.")
        return bilan
    debut = time.monotonic()
    sortie = racine / SORTIE
    sortie.parent.mkdir(parents=True, exist_ok=True)
    for comptant, contrat in liste:
        if time.monotonic() - debut > budget_s:
            bilan["budget_atteint"] = True
            break
        depuis = max(etat.get(comptant, 0) + PAS_MS, maintenant - PROFONDEUR * PAS_MS)
        lignes, _tronque, erreur = BF.tirer(comptant, INTERVALLE, depuis, maintenant, poster=poster, now_ms=maintenant)
        if erreur:
            bilan["echecs"].append(f"{comptant} ({erreur})")
            continue
        neuves = [{**ligne, "source": SOURCE, "paire_contrat": contrat, "marche": "comptant"} for ligne in lignes
                  if int(ligne.get("t_ms") or 0) >= depuis]
        if neuves:
            with sortie.open("a", encoding="utf-8") as ruban:
                for ligne in neuves:
                    ruban.write(json.dumps(ligne, ensure_ascii=False) + "\n")
            etat[comptant] = max(int(x["t_ms"]) for x in neuves)
            _ecrire_etat(racine, etat)               # après chaque paire : une passe coupée reprend où elle était
            bilan["bougies"] += len(neuves)
        if pause_s:
            time.sleep(pause_s)
    dire(f"[comptant] {bilan['bougies']} bougie(s) neuve(s) sur {bilan['paires']} paires au comptant"
         + (f" ; {len(bilan['echecs'])} échec(s), repris au passage suivant" if bilan["echecs"] else "")
         + (" ; budget atteint, la suite au passage suivant" if bilan["budget_atteint"] else "") + ".")
    return bilan


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            with contextlib.suppress(Exception):
                flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Bougies du comptant Hyperliquid, rattrapées pour le Certificateur (lecture seule).")
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--budget-s", type=float, default=600.0)
    args = p.parse_args(argv)
    rattraper(Path(args.root), budget_s=args.budget_s, dire=lambda t: print(t, flush=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
