"""COLLECTEUR SPOT-CTX (portage couvert, 29/11/2026) -- archive les prix AU COMPTANT d'Hyperliquid.

Pourquoi : le portage couvert (encaisser le funding en tenant le coin au comptant et en vendant son contrat perpetuel)
n'a jamais ete mesure avec le vrai prix de la jambe au comptant. Ce collecteur enregistre, pour chaque paire au
comptant assez liquide, le prix de marque, le prix milieu et le volume du jour.

LECTURE SEULE : un seul endpoint public ``spotMetaAndAssetCtxs``. Aucune cle, aucune signature, aucun ordre.
Flux de RECHERCHE du labo (hors famille CopyVault) : archive append-only, un fichier par jour UTC, sous
``runtime/research_lab/data/spot_ctx/``. Cette zone est connue du recensement des donnees (zone COLLECTE du labo, comme
les rubans de microstructure) : le Certificateur la scelle, rien n'est oublie. Jamais promu SAFE automatiquement.
Poster injectable -> testable sans reseau. Le collecteur ne DECIDE rien : il archive des faits.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

from collecter_asset_ctx import attente_apres_echec  # noqa: E402  (meme regle de patience sur un refus de debit)

URL_INFO = "https://api.hyperliquid.xyz/info"
DOSSIER = Path("runtime") / "research_lab" / "data" / "spot_ctx"
HEARTBEAT = DOSSIER / "spot_ctx_heartbeat.json"
POLL_S_DEFAUT = 60.0                       # un releve par minute : 20 de poids sur 1 200 par minute et par IP
VOLUME_MIN_USD = 100_000.0                 # une paire moins traitee ne peut pas servir de couverture


def _post_info(charge: dict, *, timeout_s: float = 10.0) -> Any:
    corps = json.dumps(charge).encode("utf-8")
    req = urllib.request.Request(URL_INFO, data=corps, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as rep:      # noqa: S310 (URL constante publique)
        return json.loads(rep.read().decode("utf-8"))


def parser_spot(payload: Any, *, volume_min_usd: float = VOLUME_MIN_USD) -> dict[str, dict]:
    """[meta, contextes] -> {PAIRE: {base, cote, mark, mid, vol24h}}. Champ manquant ou illisible -> paire ecartee
    (jamais une valeur inventee). Le nom natif de la paire (« @142 ») et celui du jeton (« UBTC ») sont gardes tels
    quels : le rapprochement avec un contrat perpetuel se fait a l'analyse, pas ici."""
    out: dict[str, dict] = {}
    try:
        meta, ctxs = payload[0], payload[1]
        jetons = {int(t["index"]): str(t["name"]) for t in meta["tokens"]}
        univers = meta["universe"]
    except (TypeError, KeyError, IndexError, ValueError):
        return out
    if not isinstance(ctxs, list) or not isinstance(univers, list):
        return out
    par_nom = {c.get("coin"): c for c in ctxs if isinstance(c, dict)}
    for paire in univers:
        try:
            nom = str(paire["name"])
            base, cote = jetons[int(paire["tokens"][0])], jetons[int(paire["tokens"][1])]
            c = par_nom[nom]
            mark, volume = float(c["markPx"]), float(c["dayNtlVlm"])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if not nom or not mark > 0 or not volume >= volume_min_usd:
            continue
        try:
            mid = float(c["midPx"])
        except (KeyError, TypeError, ValueError):
            mid = None                                              # carnet vide d'un cote : le milieu n'existe pas
        out[nom] = {"base": base, "cote": cote, "mark": mark, "mid": mid, "vol24h": volume}
    return out


def une_passe(root: Path, *, poster: Callable[..., Any] = _post_info, now: float | None = None) -> int:
    """Un releve -> une ligne par paire dans le fichier du jour UTC. Rend le nombre de paires (0 si reseau KO)."""
    t = now if now is not None else time.time()
    try:
        paires = parser_spot(poster({"type": "spotMetaAndAssetCtxs"}))
    except Exception:  # noqa: BLE001 -- une passe ratee n'archive rien et ne fait pas tomber la boucle
        return 0
    if not paires:
        return 0
    p = root / DOSSIER / f"spot_ctx_{time.strftime('%Y%m%d', time.gmtime(t))}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        for nom, d in paires.items():
            f.write(json.dumps({"ts_ms": int(t * 1000), "paire": nom, **d, "source": "spotMetaAndAssetCtxs",
                                "read_only": True, "real_execution": False}, ensure_ascii=False) + "\n")
    (root / HEARTBEAT).write_text(json.dumps({"ts_ms": int(t * 1000), "paires": len(paires)}), encoding="utf-8")
    return len(paires)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Collecteur des prix au comptant d'Hyperliquid, lecture seule.")
    ap.add_argument("--root", default=str(RACINE))
    ap.add_argument("--poll-s", type=float, default=POLL_S_DEFAUT)
    ap.add_argument("--une-passe", action="store_true", help="un seul releve puis sort")
    a = ap.parse_args(argv)
    root = Path(a.root)
    if a.une_passe:
        print("[spot_ctx] 1 passe : %d paires archivees" % une_passe(root), flush=True)
        return 0
    print("[spot_ctx] demarrage boucle poll=%.0fs (lecture seule)" % a.poll_s, flush=True)
    attente_s = a.poll_s
    while True:
        try:
            n = une_passe(root)
            print("[spot_ctx] %d paires archivees" % n, flush=True)
            attente_s = a.poll_s
        except Exception as e:  # noqa: BLE001 (une boucle collecteur ne meurt jamais sur une passe)
            attente_s = attente_apres_echec(e, attente_s, a.poll_s)
            print("[spot_ctx] passe KO: %s -- prochaine dans %.0f s" % (e, attente_s), flush=True)
        time.sleep(attente_s)


if __name__ == "__main__":
    raise SystemExit(main())
