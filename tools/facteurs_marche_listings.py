r"""Facteurs de marche -- NOUVEAUX LISTINGS (29/11/2026). PAPER, lecture seule, hors famille CopyVault.

Les strategies precedentes exigent 90 jours d'historique : un coin qui vient d'etre liste n'y entre jamais. Ici, etude
d'evenement declaree avant mesure : pour chaque perp dont la PREMIERE bougie journaliere tombe dans la periode lue,
vendre le coin a la cloture de son deuxieme jour et acheter autant de BTC, tenir 7 ou 30 jours. Couts des deux jambes
et funding portes ; un evenement dont le funding manque est compte a part, jamais suppose nul.

Biais connu : le coffre n'a pas les bougies des coins retires. Un coin retire a le plus souvent chute : la vente a
decouvert est donc mesuree ici de facon PRUDENTE. Le panel est coupe a la date du verrou.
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

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402

HORIZONS = (7, 30)
VOLUME_MIN_USD = 1e6


def evenements(panel: F.Panel, couts: np.ndarray, coupes: dict, horizon: int) -> tuple[list[dict], dict]:
    """Un evenement par coin liste dans la periode. Rendement en fraction du notionnel d'UNE jambe."""
    btc = panel.coins.index("BTC")
    fini = np.isfinite(panel.close)
    compte = {"listes_dans_la_periode": 0, "volume_insuffisant": 0, "prix_manquant": 0, "funding_manquant": 0}
    sortie = []
    for i, coin in enumerate(panel.coins):
        if i == btc or not fini[:, i].any():
            continue
        d0 = int(np.argmax(fini[:, i]))                       # premiere bougie (jour peut-etre partiel)
        entree, fin = d0 + 1, d0 + 1 + horizon
        if panel.jours[d0] < coupes["debut"] or fin >= panel.jours.size:
            continue
        compte["listes_dans_la_periode"] += 1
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
        portage = float(f[:, 0].sum() - f[:, 1].sum())        # le vendeur RECOIT le funding positif du coin
        cout = 2.0 * float(couts[i] + couts[btc])
        sortie.append({"coin": coin, "jour_entree": int(panel.jours[entree]), "mois": int(panel.jours[entree]) // 30,
                       "brut": float(brut), "portage": portage, "cout": cout, "net": float(brut + portage - cout),
                       "coin_seul": float(-(prix[1, 0] / prix[0, 0] - 1.0))})
    return sortie, compte


def resumer(ev: list[dict], graine: int) -> dict:
    if len(ev) < 10:
        return {"evenements": len(ev)}
    net = np.array([e["net"] for e in ev])
    mois = np.array([e["mois"] for e in ev])
    groupes = [net[mois == m] for m in np.unique(mois)]
    rng = np.random.default_rng(graine)
    boot = np.array([np.concatenate([groupes[k] for k in rng.integers(0, len(groupes), len(groupes))]).mean()
                     for _ in range(4000)])                   # reechantillonnage par MOIS de listing (evenements lies)
    return {"evenements": len(ev), "mois_de_listing": len(groupes),
            "net_moyen_pct": round(float(net.mean() * 100), 2), "net_median_pct": round(float(np.median(net) * 100), 2),
            "brut_moyen_pct": round(float(np.mean([e["brut"] for e in ev]) * 100), 2),
            "portage_moyen_pct": round(float(np.mean([e["portage"] for e in ev]) * 100), 2),
            "cout_moyen_pct": round(float(np.mean([e["cout"] for e in ev]) * 100), 2),
            "gagnants": round(float((net > 0).mean()), 2), "pire_pct": round(float(net.min() * 100), 1),
            "meilleur_pct": round(float(net.max() * 100), 1),
            "ic95_pct": [round(float(np.quantile(boot, 0.025) * 100), 2), round(float(np.quantile(boot, 0.975) * 100), 2)],
            "p_bilateral": round(float(2 * min((boot <= 0).mean(), (boot >= 0).mean())), 4)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    protocole = F.Protocole()
    gel = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8"))
    coupes = gel["coupes"]
    panel = T.charger_panel(root, protocole, jusqu_a=coupes["fin_valid"])          # LE VERROU
    assert int(panel.jours.max()) <= coupes["fin_valid"]
    couts = T.cout_par_coin(gel, panel.coins, protocole)
    sortie = {"horizons": {}, "dernier_jour_lu": T._jour(int(panel.jours.max())),
              "regle": "vendre le coin a la cloture de son deuxieme jour, acheter autant de BTC, tenir h jours",
              "biais": "coins retires absents du coffre : la vente est mesuree de facon prudente",
              "paper_read_only": True, "real_execution": False}
    for h in HORIZONS:
        ev, compte = evenements(panel, couts, coupes, h)
        moitie = sorted(ev, key=lambda e: e["jour_entree"])
        k = len(moitie) // 2
        sortie["horizons"][str(h)] = {**resumer(ev, protocole.graine + h), "comptes": compte,
                                      "premiere_moitie_pct": round(float(np.mean([e["net"] for e in moitie[:k]]) * 100), 2) if k else None,
                                      "seconde_moitie_pct": round(float(np.mean([e["net"] for e in moitie[k:]]) * 100), 2) if k else None}
    if ecrire:
        T._ecrire(root / T.RAPPORTS / "LISTINGS.json", sortie)
        with (root / T.RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h_:
            h_.write(json.dumps({"evenement": "LISTINGS", "ts": time.time(),
                                 "p": {k: v.get("p_bilateral") for k, v in sortie["horizons"].items()}}) + chr(10))
    return sortie


def derive_du_marche(panel: F.Panel, eligible: np.ndarray, couts: np.ndarray, entree: int, fin: int) -> float | None:
    """La MEME operation (vendre le coin, acheter BTC, memes dates, memes couts) sur tous les coins de l'univers a
    la date d'entree : ce que gagnait n'importe quel alt contre BTC cette semaine-la. None si moins de 10 coins lisibles."""
    btc = panel.coins.index("BTC")
    nets = []
    for i in np.flatnonzero(eligible[entree]):
        if i == btc:
            continue
        prix, f = panel.close[[entree, fin]][:, [i, btc]], panel.funding[entree + 1:fin + 1][:, [i, btc]]
        if np.isfinite(prix).all() and np.isfinite(f).all():
            nets.append(-(prix[1, 0] / prix[0, 0] - 1.0) + (prix[1, 1] / prix[0, 1] - 1.0)
                        + float(f[:, 0].sum() - f[:, 1].sum()) - 2.0 * float(couts[i] + couts[btc]))
    return float(np.mean(nets)) if len(nets) >= 10 else None


def _p_par_mois(valeurs: np.ndarray, mois: np.ndarray, graine: int) -> tuple[float, list[float]]:
    groupes = [valeurs[mois == m] for m in np.unique(mois)]
    rng = np.random.default_rng(graine)
    boot = np.array([np.concatenate([groupes[k] for k in rng.integers(0, len(groupes), len(groupes))]).mean()
                     for _ in range(4000)])
    return float((boot <= 0).mean()), [float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))]


SEUIL_SECOND_REGARD = 0.025


def oos(root: Path) -> dict:
    """SECOND et dernier regard hors echantillon du labo (amendement 3 du registre) : la regle des listings, inchangee,
    sur les perps listes apres le verrou. Journalise AVANT la lecture ; un second passage est refuse."""
    protocole = F.Protocole()
    regards = root / T.RAPPORTS / "REGARDS_OOS.ndjson"
    deja = regards.read_text(encoding="utf-8") if regards.is_file() else ""
    if "listings_7j" in deja:
        raise SystemExit("le regard des listings a deja eu lieu : il ne se rouvre pas")
    gel_suivi = root / T.RAPPORTS / "LISTINGS_GEL.json"
    if not gel_suivi.is_file():
        raise SystemExit("le suivi des listings n'est pas gele : l'OOS reste ferme")
    gel = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8"))
    jour_gel = int(json.loads(gel_suivi.read_text(encoding="utf-8"))["jour_gel"])
    with regards.open("a", encoding="utf-8") as h:                                # journalise AVANT de regarder
        h.write(json.dumps({"ts": time.time(), "elu": "listings_7j", "regard": 2}) + chr(10))
    panel = T.charger_panel(root, protocole, jusqu_a=None)
    couts = T.cout_par_coin(gel, panel.coins, protocole)
    ev, compte = evenements(panel, couts, {"debut": int(gel["coupes"]["fin_valid"]) + 1}, 7)
    ev = [e for e in ev if e["jour_entree"] + 7 <= jour_gel]                       # termines avant le gel du suivi
    eligible, j0 = F.univers(panel, protocole), int(panel.jours[0])
    for e in ev:
        d = derive_du_marche(panel, eligible, couts, e["jour_entree"] - j0, e["jour_entree"] - j0 + 7)
        e["derive_marche"], e["exces"] = d, (None if d is None else e["net"] - d)
    sortie = {"evenements": len(ev), "comptes": compte, "seuil": SEUIL_SECOND_REGARD, "attendu_net_pct": 9.32,
              "periode": [T._jour(int(gel["coupes"]["fin_valid"]) + 1), T._jour(jour_gel)], "detail": ev,
              "paper_read_only": True, "real_execution": False}
    if len(ev) >= 10:
        net, mois = np.array([e["net"] for e in ev]), np.array([e["mois"] for e in ev])
        p_net, ic_net = _p_par_mois(net, mois, protocole.graine + 21)
        avec = [e for e in ev if e["exces"] is not None]
        exces, mois_x = np.array([e["exces"] for e in avec]), np.array([e["mois"] for e in avec])
        p_x, ic_x = _p_par_mois(exces, mois_x, protocole.graine + 22) if len(avec) >= 10 else (1.0, [float("nan")] * 2)
        sortie.update({
            "net_moyen_pct": round(float(net.mean() * 100), 2), "net_median_pct": round(float(np.median(net) * 100), 2),
            "gagnants": round(float((net > 0).mean()), 2), "pire_pct": round(float(net.min() * 100), 1),
            "meilleur_pct": round(float(net.max() * 100), 1), "mois_de_listing": int(np.unique(mois).size),
            "p_net": round(p_net, 4), "ic95_net_pct": [round(x * 100, 2) for x in ic_net],
            "derive_du_marche_pct": round(float(np.mean([e["derive_marche"] for e in avec]) * 100), 2) if avec else None,
            "exces_moyen_pct": round(float(exces.mean() * 100), 2) if len(avec) else None,
            "p_exces": round(p_x, 4), "ic95_exces_pct": [round(x * 100, 2) for x in ic_x],
            "prouve": bool(net.mean() > 0 and p_net <= SEUIL_SECOND_REGARD and len(avec) >= 10 and exces.mean() > 0
                           and p_x <= SEUIL_SECOND_REGARD)})
    else:
        sortie["prouve"] = False
    T._ecrire(root / T.RAPPORTS / "OOS_LISTINGS.json", sortie)
    with (root / T.RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
        h.write(json.dumps({"evenement": "OOS_LISTINGS", "ts": time.time(), "prouve": sortie["prouve"],
                            "evenements": len(ev)}) + chr(10))
    return sortie


def suivre(root: Path, *, ecrire: bool) -> dict:
    """Suivi PAPER : seuls les coins dont la PREMIERE bougie est posterieure au gel comptent (ni la periode lue, ni le
    hors-echantillon historique). Le gel s'ecrit une seule fois ; la regle suivie est celle de 7 jours."""
    protocole = F.Protocole()
    gel_path = root / T.RAPPORTS / "LISTINGS_GEL.json"
    if not gel_path.is_file():
        if not ecrire:
            return {"gel": "ABSENT"}
        T._ecrire(gel_path, {"gele_a": time.time(), "jour_gel": int(time.time() // 86_400), "horizon_jours": 7,
                             "regle": "vendre le coin a la cloture de son deuxieme jour, acheter autant de BTC, tenir 7 jours",
                             "volume_min_usd": VOLUME_MIN_USD, "note": "ecrit une seule fois ; jamais modifie",
                             "paper_read_only": True, "real_execution": False})
    gel = json.loads(gel_path.read_text(encoding="utf-8"))
    panel = T.charger_panel(root, protocole, jusqu_a=None)
    couts = T.cout_par_coin(json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8")),
                            panel.coins, protocole)
    ev, compte = evenements(panel, couts, {"debut": int(gel["jour_gel"]) + 1}, int(gel["horizon_jours"]))
    fini = np.isfinite(panel.close)
    en_cours = [c for i, c in enumerate(panel.coins) if fini[:, i].any()
                and panel.jours[int(np.argmax(fini[:, i]))] > gel["jour_gel"]]
    sortie = {"gele_le": T._jour(int(gel["jour_gel"])), "dernier_jour_de_bougie": T._jour(int(panel.jours.max())),
              "listings_depuis_le_gel": len(en_cours), "evenements_termines": len(ev), "comptes": compte,
              "net_moyen_pct": round(float(np.mean([e["net"] for e in ev]) * 100), 2) if ev else None,
              "gagnants": round(float(np.mean([e["net"] > 0 for e in ev])), 2) if ev else None,
              "detail": ev, "calcule_a": time.time(), "paper_read_only": True, "real_execution": False}
    if ecrire:
        T._ecrire(root / T.RAPPORTS / "SUIVI_LISTINGS.json", sortie)
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    ap.add_argument("--suivi", action="store_true", help="suivi PAPER des listings posterieurs au gel")
    ap.add_argument("--oos", action="store_true", help="second et dernier regard hors echantillon (irreversible)")
    a = ap.parse_args(argv)
    if a.oos:
        s = oos(Path(a.root))
        print(json.dumps({k: v for k, v in s.items() if k != "detail"}, ensure_ascii=False, indent=1))
        return 0
    if a.suivi:
        s = suivre(Path(a.root), ecrire=not a.sans_ecriture)
        print(json.dumps({k: v for k, v in s.items() if k != "detail"}, ensure_ascii=False))
        return 0
    print(json.dumps(mesurer(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
