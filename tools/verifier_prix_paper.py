r"""Chaque prix d'entree PAPER confronte au carnet que nous avons enregistre (« Survie » 26, 30/11/2026). Lecture seule.

Un compte PAPER qui entre a un prix que le marche n'affichait pas mesure un gain impossible. Pour chaque position gelee
(portage couvert : jambe contrat), on cherche dans le magasin ``carnet_bbo`` la cotation d'Hyperliquid a la minute du
gel (a 2 minutes pres) : le prix retenu doit etre dans la fourchette achat-vente, a la tolerance pres. Tant que le
magasin ne couvre pas cette minute : « PAS ENCORE VERIFIABLE », jamais un « OK » suppose.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import magasin_barres as M  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "VERIFICATION_PRIX_PAPER.json"
TOLERANCE_BPS = 5.0


def cotations_a(root: Path, minute: int, coins: list[str], marge: int = 2) -> dict[str, tuple[int, float, float]]:
    """Cotation Hyperliquid la plus proche de ``minute`` (a ``marge`` minutes pres) pour chaque coin, fichier par fichier."""
    trouve: dict[str, tuple[int, float, float]] = {}
    for f in sorted((root / M.MAGASIN / "carnet_bbo").glob("*.npz")):
        if f.name.endswith(".tmp.npz"):
            continue
        z = np.load(f, allow_pickle=False)
        if "q_minute" not in z.files or not z["q_minute"].size:
            continue
        m = np.abs(z["q_minute"] - minute) <= marge
        if not m.any():
            continue
        places, noms = z["q_places"].astype(str), z["q_coins"].astype(str)
        for i in np.flatnonzero(m):
            c = noms[z["q_coin"][i]]
            if c in coins and places[z["q_place"][i]].lower().startswith("h"):
                d = int(z["q_minute"][i]) - minute
                if c not in trouve or abs(d) < abs(trouve[c][0]):
                    trouve[c] = (d, float(z["q_bid_fin"][i]), float(z["q_ask_fin"][i]))
    return trouve


def verifier(prix: dict[str, float], cotations: dict[str, tuple[int, float, float]], tolerance_bps: float = TOLERANCE_BPS) -> dict:
    lignes = {}
    for c, p in prix.items():
        if c not in cotations:
            lignes[c] = {"etat": "PAS ENCORE VERIFIABLE", "prix_paper": p}
            continue
        d, b, a = cotations[c]
        tol = tolerance_bps / 1e4
        ok = b * (1 - tol) <= p <= a * (1 + tol)
        lignes[c] = {"etat": "OK" if ok else "HORS DU CARNET", "prix_paper": p, "achat": b, "vente": a, "decalage_min": d,
                     "ecart_au_milieu_bps": round((p / ((a + b) / 2) - 1) * 1e4, 2)}
    return lignes


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import portage_couvert_suivi as PC

    g = json.loads((root / PC.GEL).read_text(encoding="utf-8"))
    prix = {c: float(x["perp"]) for c, x in (g.get("candidats") or {}).items() if isinstance(x, dict) and x.get("perp")}
    lignes = verifier(prix, cotations_a(root, int(float(g["gele_a"]) // 60), list(prix)))
    sortie = {"portage_couvert_jambe_contrat": lignes, "hors_du_carnet": [c for c, x in lignes.items() if x["etat"] == "HORS DU CARNET"],
              "tolerance_bps": TOLERANCE_BPS, "calcule_a": time.time(), "paper_read_only": True, "real_execution": False}
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    print(json.dumps(mesurer(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
