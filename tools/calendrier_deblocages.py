r"""Calendrier des deblocages de tokens -- SOURCE EXTERNE (29/11/2026). Lecture seule, hors famille CopyVault.

Telecharge, pour les coins du labo, le fichier public d'emissions que DefiLlama sert par protocole (sans cle), puis en
tire un calendrier compact des deblocages « cliff » (date, quantite, part de l'offre maximale, categorie).

Regles : (1) rien n'est telecharge sans ``--telecharger`` (accord de Florent donne le 29/11/2026 pour 92 fichiers,
133 Mo) ; (2) une requete par seconde, client generique, arret au deuxieme refus de la source ; (3) les fichiers bruts
vont dans un dossier a part avec un MANIFESTE (source, taille, SHA-256) : c'est une donnee publiee par un tiers et relue
apres coup, JAMAIS un historique enregistre par Alina, jamais SAFE ; (4) les fichiers sont lus comme du JSON, jamais
executes ; (5) usage de recherche privee, sans rediffusion. La correspondance coin -> protocole est faite a la main.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
DOSSIER = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "externe_deblocages"
BASE = "https://defillama-datasets.llama.fi/"
CORRESPONDANCE = {
    "2Z": "doublezero", "AAVE": "aave", "AERO": "aero", "ALT": "altlayer", "APE": "apecoin", "APT": "aptos", "ARB":
    "arbitrum-foundation", "ASTER": "aster", "AVAX": "avalanche", "AXS": "axie-infinity", "BABY":
    "babylon-protocol", "BERA": "berachain", "BIGTIME": "big-time", "BLUR": "blur", "CAKE": "pancakeswap", "CC":
    "canton", "CELO": "celo", "COMP": "compound-finance", "CRV": "curve-finance", "DOT": "polkadot-treasury",
    "DYDX": "dydx", "DYM": "dymension", "EIGEN": "eigencloud", "ENA": "ethena", "ENS": "ens", "ETHFI": "ether.fi",
    "FIL": "filecoin", "GMT": "stepn", "GMX": "gmx", "GRASS": "grass", "HBAR": "hedera", "ICP": "internet-computer",
    "IMX": "immutablex", "INIT": "initia", "INJ": "injective-orderbook", "IOTA": "iota", "JTO": "jito", "JUP":
    "jupiter", "KAITO": "kaito", "LAYER": "solayer", "LDO": "lido", "LINK": "chainlink", "MANTA": "manta-pacific",
    "ME": "magic-eden", "MEGA": "megaeth-bridge", "MELANIA": "melania-meme", "MEME": "memecoin", "MET": "meteora",
    "MNT": "mantle-bridge", "MON": "monad", "MORPHO": "morpho", "MOVE": "movement", "NEAR": "near-protocol", "ONDO":
    "ondo-finance", "OP": "optimism-foundation", "PENDLE": "pendle", "PENGU": "pudgy-penguins", "POL":
    "polygon-bridge", "PUMP": "pump", "PYTH": "pyth", "RESOLV": "resolv", "REZ": "renzo", "RUNE": "thorchain-dex",
    "S": "sonic", "SAGA": "saga", "SEI": "sei", "SKY": "sky", "SNX": "synthetix", "SOL": "solana", "SOPH":
    "sophon-bridge", "STABLE": "stable", "STRK": "starknet-bridge", "SUI": "sui-foundation", "SUPER": "superfarm",
    "SUSHI": "sushi", "SYRUP": "maple-finance", "TAO": "bittensor", "TIA": "celestia", "TNSR": "tensor", "TRUMP":
    "official-trump", "TRX": "tron", "UNI": "uniswap", "USUAL": "usual", "VIRTUAL": "virtuals-protocol", "VVV":
    "venice", "WLD": "worldcoin", "XAI": "xai-bridge", "XPL": "plasma", "ZETA": "zetachain", "ZK": "zksync-era",
    "ZORA": "zora-protocol", "ZRO": "layerzero",
}


def _lire(chemin: str, *, timeout_s: float = 60.0) -> bytes:
    req = urllib.request.Request(BASE + chemin, headers={"User-Agent": "research-client/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as rep:      # noqa: S310 (hote constant et public)
        return rep.read()


def telecharger(root: Path, *, lire: Callable[[str], bytes] = _lire, pause_s: float = 1.0) -> dict[str, Any]:
    """Un fichier par protocole dans ``brut/`` ; un fichier deja present n'est pas redemande. Ecrit le MANIFESTE."""
    brut = root / DOSSIER / "brut"
    brut.mkdir(parents=True, exist_ok=True)
    manifeste, refus = [], 0
    for slug in sorted(set(CORRESPONDANCE.values())):
        cible = brut / f"{slug}.json"
        if cible.is_file():
            octets = cible.read_bytes()
        else:
            try:
                octets = lire("emissions/" + slug)
            except urllib.error.HTTPError as e:
                refus += e.code in (402, 403, 429)
                if refus >= 2:
                    break                                           # la source refuse : on s'arrete, on n'insiste pas
                continue
            except OSError:
                continue
            cible.write_bytes(octets)
            time.sleep(pause_s)
        manifeste.append({"fichier": cible.name, "source": BASE + "emissions/" + slug, "octets": len(octets),
                          "sha256": hashlib.sha256(octets).hexdigest()})
    resume = {"source": "DefiLlama, fichiers publics d'emissions par protocole (sans cle)", "telecharge_a": time.time(),
              "nature": "SOURCE EXTERNE : calendrier publie par un tiers ; jamais un historique enregistre par Alina",
              "usage": "recherche privee, sans rediffusion", "fichiers": manifeste}
    (root / DOSSIER / "MANIFESTE.json").write_text(json.dumps(resume, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"fichiers": len(manifeste), "mo": round(sum(m["octets"] for m in manifeste) / 1e6, 1), "refus": refus}


def extraire(root: Path, *, ecrire: bool = True) -> dict[str, Any]:
    """Deblocages « cliff » dates, par coin. Un fichier illisible ou sans offre maximale est compte, jamais devine."""
    brut = root / DOSSIER / "brut"
    calendrier, illisibles = [], []
    for coin, slug in sorted(CORRESPONDANCE.items()):
        try:
            d = json.loads((brut / f"{slug}.json").read_text(encoding="utf-8"))
            maxi = float((d.get("supplyMetrics") or {}).get("maxSupply") or 0.0)
            evenements = (d.get("metadata") or {}).get("events") or []
        except (OSError, ValueError, TypeError, AttributeError):
            illisibles.append(coin)
            continue
        if not maxi > 0:
            illisibles.append(coin)
            continue
        for e in evenements:
            try:
                t, tokens = int(e["timestamp"]), float((e.get("noOfTokens") or [0])[0])
            except (KeyError, TypeError, ValueError, IndexError, AttributeError):
                continue
            if e.get("unlockType") != "cliff" or not tokens > 0:
                continue
            calendrier.append({"coin": coin, "slug": slug, "jour": t // 86_400,
                               "date": dt.datetime.fromtimestamp(t, dt.UTC).strftime("%Y-%m-%d"), "tokens": tokens,
                               "part_du_maximum": tokens / maxi, "categorie": str(e.get("category") or "")})
    sortie = {"source": "DefiLlama, fichiers publics d'emissions par protocole",
              "nature": "SOURCE EXTERNE publiee par un tiers, relue apres coup ; jamais un historique enregistre par Alina",
              "correspondance": CORRESPONDANCE, "illisibles": illisibles, "evenements": calendrier}
    if ecrire:
        (root / DOSSIER / "CALENDRIER_DEBLOCAGES.json").write_text(json.dumps(sortie, ensure_ascii=False), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--telecharger", action="store_true", help="telecharge les fichiers manquants (reseau)")
    a = ap.parse_args(argv)
    if a.telecharger:
        print(json.dumps(telecharger(Path(a.root)), ensure_ascii=False))
    s = extraire(Path(a.root))
    print(json.dumps({"evenements": len(s["evenements"]), "coins": len({e["coin"] for e in s["evenements"]}),
                      "illisibles": s["illisibles"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
