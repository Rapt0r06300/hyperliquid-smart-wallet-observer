r"""Facteurs de marche -- DEBLOCAGES DE TOKENS (29/11/2026). PAPER, lecture seule, hors famille CopyVault.

Quand un gros paquet de tokens de l'equipe ou des investisseurs devient vendable, le prix baisse-t-il autour de cette
date, connue a l'avance ? Etude d'evenement declaree avant mesure :
  evenement = jour ou les deblocages vers l'equipe et les investisseurs d'un coin atteignent 0,5 % de son offre maximale
  (un seul par coin et par quinzaine) ;
  « avant » : vendre le coin 8 jours avant et racheter la veille ; « apres » : vendre la veille et racheter 6 jours apres ;
  autant de BTC achete en face ; couts des deux jambes et funding portes ; funding manquant = evenement ecarte et compte.

SOURCE EXTERNE : le calendrier vient des fichiers publics de DefiLlama (un par protocole, sans cle), telecharges le
29/11/2026 et ranges a part avec leur manifeste. Ce n'est pas un historique enregistre par Alina, et il a ete relu apres
coup : un deblocage reporte y figure a sa date finale. Le panel de prix est coupe a la date du verrou.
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

import facteurs_marche as T  # noqa: E402
import facteurs_marche_listings as L  # noqa: E402

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402

CALENDRIER = T.RAPPORTS / "externe_deblocages" / "CALENDRIER_DEBLOCAGES.json"
CATEGORIES = ("insiders", "privateSale")
PART_MIN, ESPACEMENT_MIN_J, ANCIENNETE_MIN_J, VOLUME_MIN_USD = 0.005, 14, 30, 1e6
FENETRES = {"avant": (-8, -1), "apres": (-1, 6)}
ECART_PLACEBO_J = 8


def gros_deblocages(calendrier: list[dict]) -> list[dict]:
    """Un evenement par (coin, jour) : deblocages vers l'equipe et les investisseurs >= 0,5 % de l'offre maximale. Deux
    evenements d'un meme coin a moins de 14 jours : seul le premier compte (les fenetres ne se chevauchent pas)."""
    somme: dict[tuple[str, int], float] = {}
    for e in calendrier:
        if e.get("categorie") in CATEGORIES:
            cle = (str(e["coin"]), int(e["jour"]))
            somme[cle] = somme.get(cle, 0.0) + float(e["part_du_maximum"])
    sortie, dernier = [], {}
    for (coin, jour), part in sorted(somme.items()):
        if part < PART_MIN or (coin in dernier and jour - dernier[coin] < ESPACEMENT_MIN_J):
            continue
        dernier[coin] = jour
        sortie.append({"coin": coin, "jour": jour, "part_du_maximum": part})
    return sortie


def evenements(panel: F.Panel, couts: np.ndarray, coupes: dict, deblocages: list[dict],
               fenetre: tuple[int, int]) -> tuple[list[dict], dict]:
    """Vente du coin et achat de BTC de la cloture ``jour + fenetre[0]`` a la cloture ``jour + fenetre[1]``."""
    btc, rang, j0 = panel.coins.index("BTC"), {c: i for i, c in enumerate(panel.coins)}, int(panel.jours[0])
    fini = np.isfinite(panel.close)
    compte = {"deblocages": 0, "coin_absent": 0, "hors_periode": 0, "trop_recent": 0, "volume_insuffisant": 0,
              "prix_manquant": 0, "funding_manquant": 0}
    sortie = []
    for d in deblocages:
        compte["deblocages"] += 1
        if d["coin"] not in rang or d["coin"] == "BTC":
            compte["coin_absent"] += 1
            continue
        i = rang[d["coin"]]
        entree, fin = int(d["jour"]) + fenetre[0] - j0, int(d["jour"]) + fenetre[1] - j0
        if entree < 0 or fin >= panel.jours.size or panel.jours[entree] < coupes["debut"]:
            compte["hors_periode"] += 1                         # avant la periode lue, ou apres le verrou
            continue
        if not fini[:, i].any() or entree - int(np.argmax(fini[:, i])) < ANCIENNETE_MIN_J:
            compte["trop_recent"] += 1                          # moins de 30 jours de cotation : effet de listing
            continue
        if not (panel.volume_usd[entree, i] >= VOLUME_MIN_USD):
            compte["volume_insuffisant"] += 1
            continue
        prix = panel.close[[entree, fin]][:, [i, btc]]
        if not np.isfinite(prix).all():
            compte["prix_manquant"] += 1
            continue
        f = panel.funding[entree + 1:fin + 1][:, [i, btc]]
        if not np.isfinite(f).all():
            compte["funding_manquant"] += 1
            continue
        brut = -(prix[1, 0] / prix[0, 0] - 1.0) + (prix[1, 1] / prix[0, 1] - 1.0)
        portage = float(f[:, 0].sum() - f[:, 1].sum())
        cout = 2.0 * float(couts[i] + couts[btc])
        sortie.append({"coin": d["coin"], "jour_deblocage": int(d["jour"]), "jour_entree": int(panel.jours[entree]),
                       "mois": int(panel.jours[entree]) // 30, "part_du_maximum": float(d["part_du_maximum"]),
                       "brut": float(brut), "portage": portage, "cout": cout, "net": float(brut + portage - cout)})
    return sortie, compte


def placebo_dates(panel: F.Panel, couts: np.ndarray, coupes: dict, deblocages: list[dict], fenetre: tuple[int, int],
                  observe: float, *, tirages: int = 1000, graine: int = 20261129) -> dict:
    """Vendre un alt et acheter BTC gagnait deja en moyenne sur la periode : ce controle demande si les VRAIES dates font
    mieux que des dates au hasard pour les MEMES coins. Chaque evenement est deplace de 21 a 180 jours (avant ou apres),
    jamais a moins de 8 jours d'un vrai deblocage du meme coin (la fenetre d'un vrai deblocage n'est jamais rejouee) ;
    memes filtres, meme comptabilite."""
    rng = np.random.default_rng(graine)
    vrais: dict[str, np.ndarray] = {}
    for d in deblocages:
        vrais.setdefault(d["coin"], []).append(int(d["jour"]))
    vrais = {c: np.array(v) for c, v in vrais.items()}
    moyennes = []
    for _ in range(int(tirages)):
        faux = []
        for d in deblocages:
            jour = int(d["jour"]) + int(rng.integers(21, 181)) * (1 if rng.random() < 0.5 else -1)
            if np.abs(vrais[d["coin"]] - jour).min() >= ECART_PLACEBO_J:
                faux.append({**d, "jour": jour})
        ev, _ = evenements(panel, couts, coupes, faux, fenetre)
        if len(ev) >= 30:
            moyennes.append(float(np.mean([e["net"] for e in ev])))
    m = np.array(moyennes)
    if m.size < 100:
        return {"tirages": int(m.size)}
    return {"tirages": int(m.size), "derive_de_fond_pct": round(float(m.mean() * 100), 2),
            "q95_pct": round(float(np.quantile(m, 0.95) * 100), 2), "exces_sur_la_derive_pct": round(float((observe - m.mean()) * 100), 2),
            "p_unilateral": round(float((1 + (m >= observe).sum()) / (1 + m.size)), 4)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    protocole = F.Protocole()
    gel = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8"))
    coupes = gel["coupes"]
    calendrier = json.loads((root / CALENDRIER).read_text(encoding="utf-8"))
    panel = T.charger_panel(root, protocole, jusqu_a=coupes["fin_valid"])          # LE VERROU
    assert int(panel.jours.max()) <= coupes["fin_valid"]
    couts = T.cout_par_coin(gel, panel.coins, protocole)
    deblocages = gros_deblocages(calendrier["evenements"])
    sortie = {"fenetres": {}, "gros_deblocages_au_calendrier": len(deblocages),
              "coins_au_calendrier": len({d["coin"] for d in deblocages}), "dernier_jour_lu": T._jour(int(panel.jours.max())),
              "source": calendrier.get("source"), "nature": calendrier.get("nature"),
              "limites": ["calendrier externe relu apres coup : un deblocage reporte y figure a sa date finale",
                          "coins retires absents du coffre ; correspondance coin -> protocole faite a la main (92 coins)"],
              "paper_read_only": True, "real_execution": False}
    for nom, fenetre in FENETRES.items():
        ev, compte = evenements(panel, couts, coupes, deblocages, fenetre)
        trie = sorted(ev, key=lambda e: e["jour_entree"])
        k = len(trie) // 2
        gros = [e for e in ev if e["part_du_maximum"] >= 0.01]
        sortie["fenetres"][nom] = {
            **L.resumer(ev, protocole.graine + len(nom)), "comptes": compte, "coins": len({e["coin"] for e in ev}),
            "premiere_moitie_pct": round(float(np.mean([e["net"] for e in trie[:k]]) * 100), 2) if k else None,
            "seconde_moitie_pct": round(float(np.mean([e["net"] for e in trie[k:]]) * 100), 2) if k else None,
            "au_moins_1_pct_de_l_offre": {"evenements": len(gros),
                                          "net_moyen_pct": round(float(np.mean([e["net"] for e in gros]) * 100), 2) if gros else None},
            "placebo_dates": placebo_dates(panel, couts, coupes, deblocages, fenetre, float(np.mean([e["net"] for e in ev])))
            if len(ev) >= 30 else None}
    if ecrire:
        T._ecrire(root / T.RAPPORTS / "DEBLOCAGES.json", sortie)
        with (root / T.RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "DEBLOCAGES", "ts": time.time(),
                                "p": {k: v.get("p_bilateral") for k, v in sortie["fenetres"].items()}}) + chr(10))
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
