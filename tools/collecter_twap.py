"""COLLECTEUR TWAP (29/11/2026) -- archive les ordres TWAP annonces sur Hyperliquid, avec leur detail.

Pourquoi : un TWAP publie des son depart le coin, le sens, la taille totale et la duree. Le coffre sait QUI en place
(famille ``explorer_tx``, action ``twapOrder``) mais pas le detail. L'API publique le donne par adresse (``twapHistory``).
Ce collecteur relie les deux : il lit les adresses dans le coffre, puis interroge l'API, lentement.

LECTURE SEULE : un seul endpoint public, aucune cle, aucune signature, aucun ordre. Debit volontairement bas (une
requete toutes les 10 secondes par defaut, soit un dixieme de la limite par adresse IP) pour ne jamais gener les
collecteurs ; arret au deuxieme refus de debit. Archive append-only sous ``runtime/research_lab/data/twap/`` (zone de
collecte du labo, scellee par le Certificateur). Un TWAP deja archive n'est jamais reecrit. Poster injectable.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
from pathlib import Path
from typing import Any, Callable

from hl_observer.datasets.flux_compresse import ouvrir_lecture

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

from collecter_spot_ctx import _post_info  # noqa: E402

DOSSIER = Path("runtime") / "research_lab" / "data" / "twap"
ARCHIVE = DOSSIER / "twap_historique.jsonl"
UTILISATEURS = DOSSIER / "UTILISATEURS_TWAP.json"
PAUSE_S_DEFAUT = 10.0


def utilisateurs_twap(root: Path, *, derniers_shards: int | None = None) -> dict[str, int]:
    """Adresses ayant place au moins un TWAP accepte, lues dans ``explorer_tx`` (en flux, filtre de sous-chaine)."""
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    shards = sorted((s for s in index.get("shards", []) if s.get("famille") == "explorer_tx"), key=lambda s: s["shard"])
    if derniers_shards:
        shards = shards[-int(derniers_shards):]
    compte: dict[str, int] = {}
    for s in shards:
        with ouvrir_lecture(root / s["shard"], "rt", encoding="utf-8") as h:
            for ligne in h:
                if '"twapOrder"' not in ligne:
                    continue
                try:
                    r = json.loads(ligne)
                except ValueError:
                    continue
                u = r.get("user")
                if r.get("action_type") == "twapOrder" and not r.get("error") and isinstance(u, str):
                    compte[u] = compte.get(u, 0) + 1
    return dict(sorted(compte.items(), key=lambda kv: (-kv[1], kv[0])))


def lire_reponse(utilisateur: str, reponse: Any, *, collecte_ms: int) -> list[dict]:
    """Une ligne par TWAP ; champ manquant ou illisible -> TWAP ecarte (jamais une valeur inventee)."""
    lignes = []
    if not isinstance(reponse, list):
        return lignes
    for e in reponse:
        try:
            etat, statut = e["state"], e["status"]["status"]
            lignes.append({"user": utilisateur, "twap_id": e.get("twapId"), "coin": str(etat["coin"]),
                           "sens": 1 if etat["side"] == "B" else -1, "taille": float(etat["sz"]),
                           "taille_executee": float(etat["executedSz"]), "notionnel_execute": float(etat["executedNtl"]),
                           "minutes": int(etat["minutes"]), "reduce_only": bool(etat.get("reduceOnly")),
                           "aleatoire": bool(etat.get("randomize")), "debut_ms": int(etat["timestamp"]),
                           "statut": str(statut), "statut_s": int(e["time"]), "collecte_ms": int(collecte_ms),
                           "source": "twapHistory", "read_only": True, "real_execution": False})
        except (KeyError, TypeError, ValueError):
            continue
    return lignes


def collecter(root: Path, utilisateurs: list[str], *, poster: Callable[..., Any] = _post_info, pause_s: float = PAUSE_S_DEFAUT,
              maximum: int = 200, dormir: Callable[[float], None] = time.sleep, now: Callable[[], float] = time.time) -> dict:
    """Interroge ``twapHistory`` pour chaque adresse, ajoute les TWAP nouveaux a l'archive. Arret au deuxieme refus."""
    archive = root / ARCHIVE
    archive.parent.mkdir(parents=True, exist_ok=True)
    connus, deja_vus = set(), set()
    if archive.is_file():
        with archive.open(encoding="utf-8") as h:
            for ligne in h:
                try:
                    r = json.loads(ligne)
                except ValueError:
                    continue
                connus.add((r.get("user"), r.get("twap_id"), r.get("debut_ms")))
                deja_vus.add(r.get("user"))
    bilan = {"adresses_interrogees": 0, "twap_nouveaux": 0, "refus": 0, "echecs": 0}
    for u in [x for x in utilisateurs if x not in deja_vus][:int(maximum)]:
        try:
            reponse = poster({"type": "twapHistory", "user": u})
        except urllib.error.HTTPError as e:
            bilan["refus" if e.code == 429 else "echecs"] += 1
            if bilan["refus"] >= 2:
                break
            dormir(pause_s * 6)
            continue
        except Exception:  # noqa: BLE001 -- une adresse en panne n'arrete pas la passe
            bilan["echecs"] += 1
            dormir(pause_s)
            continue
        bilan["adresses_interrogees"] += 1
        nouvelles = [x for x in lire_reponse(u, reponse, collecte_ms=int(now() * 1000))
                     if (x["user"], x["twap_id"], x["debut_ms"]) not in connus]
        with archive.open("a", encoding="utf-8") as h:
            for x in nouvelles:
                h.write(json.dumps(x, ensure_ascii=False) + "\n")
                connus.add((x["user"], x["twap_id"], x["debut_ms"]))
        bilan["twap_nouveaux"] += len(nouvelles)
        dormir(pause_s)
    return bilan


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Collecteur des TWAP annonces d'Hyperliquid, lecture seule, debit bas.")
    ap.add_argument("--root", default=str(RACINE))
    ap.add_argument("--utilisateurs", action="store_true", help="relit explorer_tx et ecrit la liste des adresses")
    ap.add_argument("--collecter", action="store_true", help="interroge l'API pour les adresses non encore archivees")
    ap.add_argument("--max", type=int, default=200)
    ap.add_argument("--pause-s", type=float, default=PAUSE_S_DEFAUT)
    a = ap.parse_args(argv)
    root = Path(a.root)
    if a.utilisateurs:
        u = utilisateurs_twap(root)
        (root / DOSSIER).mkdir(parents=True, exist_ok=True)
        (root / UTILISATEURS).write_text(json.dumps(u, ensure_ascii=False), encoding="utf-8")
        print("[twap] %d adresses, %d TWAP acceptes dans explorer_tx" % (len(u), sum(u.values())), flush=True)
    if a.collecter:
        u = json.loads((root / UTILISATEURS).read_text(encoding="utf-8"))
        print("[twap] " + json.dumps(collecter(root, list(u), pause_s=a.pause_s, maximum=a.max)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
