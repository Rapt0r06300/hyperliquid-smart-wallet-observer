r"""Historique PUBLIC du funding de Binance (29/11/2026). Lecture seule, sans compte ni cle. SOURCE EXTERNE.

Autorise par Florent le 29/11 (« Oui tu as tous les droits », en reponse a la demande de telechargement). Sert a rejouer
sur un a trois ans la piste « funding entre Hyperliquid et Binance ». Regles du projet : une source externe est rangee
A PART (``externe_binance/``), jamais melee a nos enregistrements, jamais presentee comme un historique recu par Alina.

Ce qui est lu : ``GET /fapi/v1/exchangeInfo`` (liste des contrats) puis ``GET /fapi/v1/fundingRate`` par contrat
(instant du reglement, taux, prix de marque a cet instant). Une requete toutes les 0,75 s (limite publique : 500 par
5 minutes) ; arret immediat au premier refus (429 ou 418) ; reprise : un contrat deja complet n'est pas relu.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import facteurs_marche as T  # noqa: E402

BASE = "https://fapi.binance.com"
DOSSIER = T.RAPPORTS / "externe_binance"
DEBUT_MS = 1_698_796_800_000                       # 01/11/2023, juste avant le debut de notre historique Hyperliquid
PAUSE_S, LIMITE = 0.75, 1000


class Refus(RuntimeError):
    """La place demande de ralentir ou refuse : on s'arrete, on ne force jamais."""


def lire(chemin: str, parametres: dict | None = None, *, timeout_s: float = 20.0) -> Any:
    url = BASE + chemin + ("?" + urllib.parse.urlencode(parametres) if parametres else "")
    requete = urllib.request.Request(url, headers={"User-Agent": "recherche-lecture-seule"})
    try:
        with urllib.request.urlopen(requete, timeout=timeout_s) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (418, 429):
            raise Refus(f"HTTP {exc.code}") from exc
        raise


def symbole_binance(coin: str) -> str | None:
    """Nom du contrat Binance d'un coin d'Hyperliquid. ``kPEPE`` (mille PEPE) s'appelle ``1000PEPEUSDT``. Un marche a
    espace de noms (actions, matieres premieres : ``xyz:NVDA``) n'a pas d'equivalent ici."""
    if ":" in coin or not coin:
        return None
    if coin.startswith("k") and len(coin) > 1 and coin[1:].isupper():
        return f"1000{coin[1:]}USDT"
    return f"{coin}USDT"


def contrats_ouverts(info: dict) -> set[str]:
    return {s["symbol"] for s in info.get("symbols", [])
            if s.get("contractType") == "PERPETUAL" and s.get("quoteAsset") == "USDT" and isinstance(s.get("symbol"), str)}


def historique(symbole: str, *, lire_fn: Callable[..., Any] = lire, debut_ms: int = DEBUT_MS, pause_s: float = PAUSE_S,
               dormir: Callable[[float], None] = time.sleep) -> list[dict]:
    """Tous les reglements de funding d'un contrat depuis ``debut_ms``, par pages de 1000, sans doublon, tries."""
    lignes: dict[int, dict] = {}
    depuis = debut_ms
    while True:
        page = lire_fn("/fapi/v1/fundingRate", {"symbol": symbole, "startTime": depuis, "limit": LIMITE})
        dormir(pause_s)
        if not isinstance(page, list) or not page:
            break
        instants = []
        for r in page:
            try:
                t = int(r["fundingTime"])
                lignes[t] = {"t": t, "taux": float(r["fundingRate"]), "prix": float(r["markPrice"]) if r.get("markPrice") not in (None, "") else None}
                instants.append(t)
            except (KeyError, TypeError, ValueError):
                continue                                              # ligne illisible : ecartee, jamais devinee
        if len(page) < LIMITE or not instants or max(instants) < depuis:
            break
        depuis = max(instants) + 1
    return [lignes[t] for t in sorted(lignes)]


def collecter(root: Path, coins: list[str], *, lire_fn: Callable[..., Any] = lire, maximum: int | None = None,
              dormir: Callable[[float], None] = time.sleep) -> dict:
    dossier = root / DOSSIER
    (dossier / "funding").mkdir(parents=True, exist_ok=True)
    manifeste_p = dossier / "MANIFESTE.json"
    manifeste = json.loads(manifeste_p.read_text(encoding="utf-8")) if manifeste_p.is_file() else {
        "source": BASE + "/fapi/v1/fundingRate", "origine": "SOURCE EXTERNE PUBLIQUE (Binance), sans compte ni cle",
        "regle": "rangee a part ; jamais melee a nos enregistrements ; jamais une preuve a elle seule", "contrats": {}}
    bilan = {"demandes": 0, "nouveaux": 0, "deja_faits": 0, "sans_contrat": 0, "debut": time.time()}
    try:
        ouverts = contrats_ouverts(lire_fn("/fapi/v1/exchangeInfo"))
        dormir(PAUSE_S)
        for coin in coins:
            s = symbole_binance(coin)
            if s is None or s not in ouverts:
                bilan["sans_contrat"] += 1
                continue
            bilan["demandes"] += 1
            if s in manifeste["contrats"]:
                bilan["deja_faits"] += 1
                continue
            if maximum is not None and bilan["nouveaux"] >= maximum:
                break
            lignes = historique(s, lire_fn=lire_fn, dormir=dormir)
            with (dossier / "funding" / f"{s}.jsonl").open("w", encoding="utf-8") as h:
                for r in lignes:
                    h.write(json.dumps(r) + "\n")
            manifeste["contrats"][s] = {"coin": coin, "reglements": len(lignes), "du_ms": lignes[0]["t"] if lignes else None,
                                        "au_ms": lignes[-1]["t"] if lignes else None, "lu_a": time.time()}
            bilan["nouveaux"] += 1
    except Refus as exc:
        bilan["arret"] = f"la place a refuse ({exc}) : arret, reprise possible plus tard"
    finally:
        manifeste["mis_a_jour_a"] = time.time()
        manifeste_p.write_text(json.dumps(manifeste, ensure_ascii=False, indent=1), encoding="utf-8")
    bilan["secondes"] = round(time.time() - bilan.pop("debut"))
    return bilan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--max", type=int, default=None)
    a = ap.parse_args(argv)
    coins = [c for c in T.funding(Path(a.root))["coins"] if ":" not in c]
    print(json.dumps(collecter(Path(a.root), coins, maximum=a.max), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
