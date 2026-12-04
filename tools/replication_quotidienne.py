r"""Recopier chaque jour les positions des meilleurs leaders : est-ce que ca gagne ? (29/11/2026). PAPER, lecture seule.

La seule piste encore ouverte apres ~85 mesures : l'habilete des leaders a 24 h (dispersion reelle, tenue dans le temps
non prouvee faute de recul). Ici on la juge sur TOUT l'historique de leurs transactions (famille ``fills_backfill``,
~218 jours denses), par une regle qu'un petit compte peut suivre et qui ne depend pas de la vitesse :

  chaque jour a 00 h UTC, pour chaque leader, sa position sur chaque coin (lue dans ses transactions : position avant
  le fill + sens x taille) donne un portefeuille ramene a une exposition brute de 1 ; on le tient un jour ;
  gain = mouvement des prix - funding paye - frais sur ce qui change (4,5 bps + demi-ecart mesure du coin, par cote).

  MARCHE AVANT : tous les 30 jours, on note chaque leader sur ses 90 jours PASSES (moyenne retrecie, effets
  aleatoires) ; on copie le meilleur quart pendant les 30 jours SUIVANTS. Rien du futur ne sert a choisir.

Prudences ecrites avant la mesure : une position n'est reportee d'un jour actif au suivant que si la transaction
suivante la confirme (sinon : inconnue, pas devinee) ; un coin sans prix le lendemain rend le jour inconnu ; un leader
a plat vaut zero (argent non investi) ; les frais sont comptes leader par leader (majorant : pas de compensation).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from hl_observer.datasets.flux_compresse import ouvrir_lecture

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import facteurs_marche as T  # noqa: E402
import habilete_des_leaders as H  # noqa: E402
import magasin_barres as M  # noqa: E402

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402

POSITIONS = M.MAGASIN / "positions_leaders.npz"
SORTIE = T.RAPPORTS.parent / "REPLICATION_QUOTIDIENNE.json"
JOUR_MS = 86_400_000
FRAIS_PAR_COTE_BPS, DEMI_ECART_DEFAUT_BPS = 4.5, 5.0
FENETRE, PAS, JOURS_MIN = 90, 30, 30


def absorber(etat: dict, cle: tuple, ts: int, avant: float, signe: float, taille: float) -> None:
    """Garde, par (leader, coin, jour), la position AVANT le premier fill du jour et la position APRES le dernier.
    Plusieurs fills au meme instant = un meme ordre servi en plusieurs fois : le premier est le moins avance, le
    dernier le plus avance. Un fill lu deux fois (shards qui se recouvrent) ne change rien."""
    apres = avant + signe * taille
    e = etat.get(cle)
    if e is None:
        etat[cle] = [ts, avant, ts, apres]
        return
    if ts < e[0]:
        e[0], e[1] = ts, avant
    elif ts == e[0]:
        e[1] = min(e[1], avant) if signe > 0 else max(e[1], avant)
    if ts > e[2]:
        e[2], e[3] = ts, apres
    elif ts == e[2]:
        e[3] = max(e[3], apres) if signe > 0 else min(e[3], apres)


def agreger(root: Path, *, memoire_min_go: float = 1.5) -> dict:
    """Lit les transactions en flux et ecrit les positions de debut et de fin de jour. S'arrete SANS rien ecrire si la
    memoire manque (un fichier partiel fausserait tout sans le dire)."""
    import psutil

    lire = M._charger_json()
    vaults, coins, etat = {}, {}, {}
    bilan = {"shards": 0, "fills": 0, "rejets": 0, "debut": time.time()}
    for s in M._shards(root, "fills_backfill"):
        if "fills" not in s["shard"].split("__", 1)[-1]:              # vault_episodes : derive des fills, pas relu
            continue
        if psutil.virtual_memory().available / 1e9 < memoire_min_go:
            bilan["arret"] = "memoire insuffisante : rien n'est ecrit, a relancer plus tard (les collecteurs passent avant)"
            return bilan
        bilan["shards"] += 1
        with ouvrir_lecture(root / s["shard"], "rb") as h:
            for ligne in h:
                try:
                    r = lire(ligne)
                    ts, v, c = int(r["ts_ms"]), r["vault"], r["coin"]
                    avant, signe, taille = float(r["start_position"]), float(r["signe"]), float(r["sz"])
                except (ValueError, KeyError, TypeError):
                    bilan["rejets"] += 1
                    continue
                if signe not in (1.0, -1.0) or not taille > 0 or not isinstance(v, str) or not isinstance(c, str):
                    bilan["rejets"] += 1
                    continue
                cle = (vaults.setdefault(v.lower(), len(vaults)), coins.setdefault(c, len(coins)), ts // JOUR_MS)
                absorber(etat, cle, ts, avant, signe, taille)
                bilan["fills"] += 1
    cles = np.array(list(etat), dtype=np.int64).reshape(-1, 3)
    valeurs = np.array(list(etat.values()), dtype=float).reshape(-1, 4)
    cible = root / POSITIONS
    cible.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cible, vaults=np.array(list(vaults)), coins=np.array(list(coins)), v=cles[:, 0], c=cles[:, 1], j=cles[:, 2],
                        debut=valeurs[:, 1], fin=valeurs[:, 3])
    bilan.update({"leaders": len(vaults), "coins": len(coins), "lignes": int(cles.shape[0]), "secondes": round(time.time() - bilan.pop("debut"))})
    return bilan


def serie_des_positions(jours: np.ndarray, debut: np.ndarray, fin: np.ndarray, j0: int, n: int, tolerance: float = 0.02) -> np.ndarray:
    """Un (leader, coin), ``jours`` actifs tries. Position en fin de jour pour les jours ``j0 .. j0+n-1`` : inconnue
    avant le premier jour actif ; reportee d'un jour actif au suivant SEULEMENT si la position d'ouverture du jour
    suivant la confirme (sinon des transactions manquent : inconnue entre les deux) ; reportee apres le dernier jour
    actif (l'appelant borne par la derniere activite du leader)."""
    p = np.full(n, np.nan)
    for k in range(jours.size):
        a = int(jours[k]) - j0
        if a >= n:
            break
        b = int(jours[k + 1]) - j0 if k + 1 < jours.size else n
        if k + 1 < jours.size:
            ref = max(abs(fin[k]), abs(debut[k + 1]), 1e-12)
            confirme = abs(debut[k + 1] - fin[k]) <= tolerance * ref
        else:
            confirme = True
        if confirme:
            p[max(a, 0):min(b, n)] = fin[k]
        elif 0 <= a < n:
            p[a] = fin[k]
    return p


def net_du_copieur(positions: np.ndarray, close: np.ndarray, funding: np.ndarray, cout_par_cote: np.ndarray,
                   couverture_min: float = 0.95) -> np.ndarray:
    """``[jour, coin]``. Portefeuille du leader en fin de jour ramene a une exposition brute de 1, tenu jusqu'a la fin du
    jour suivant. ``net[d]`` = gain realise entre la cloture d et la cloture d+1 : prix - funding - frais sur ce qui
    change. NaN si les positions sont inconnues ou si un coin tenu n'a pas de prix le lendemain. Un jour a plat qui
    suit un jour investi porte le cout de sortie."""
    n, nc = positions.shape
    with np.errstate(invalid="ignore"):
        expo = positions * close
    brut = np.nansum(np.abs(expo), axis=1)
    investi = brut > 0
    w = np.zeros((n, nc))
    w[investi] = np.nan_to_num(expo[investi]) / brut[investi, None]
    r, f = np.full((n, nc), np.nan), np.full((n, nc), np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        r[:-1] = close[1:] / close[:-1] - 1.0
    f[:-1] = funding[1:]
    couvert = (np.abs(w) * np.isfinite(r)).sum(axis=1)
    avant = np.vstack([np.zeros((1, nc)), w[:-1]])
    frais = (np.abs(w - avant) * cout_par_cote[None, :]).sum(axis=1)
    net = (w * np.nan_to_num(r)).sum(axis=1) - (w * np.nan_to_num(f)).sum(axis=1) - frais
    ok = (investi & (couvert >= couverture_min)) | (~investi & (frais > 0))
    ok[-1] = False
    return np.where(ok, net, np.nan)


def marche_avant(net: np.ndarray, *, fenetre: int = FENETRE, pas: int = PAS, jours_min: int = JOURS_MIN) -> dict[str, np.ndarray]:
    """``net[leader, jour]``. Tous les ``pas`` jours : note de chaque leader sur les ``fenetre`` jours PASSES (au moins
    ``jours_min`` jours connus), moyenne retrecie ; puis rendement quotidien, sur les ``pas`` jours SUIVANTS, du
    meilleur quart, du pire quart et de tous les leaders notes (parts egales ; inconnu ou a plat = 0)."""
    n_j = net.shape[1]
    series = {k: np.full(n_j, np.nan) for k in ("meilleurs", "pires", "tous")}
    series["leaders_notes"] = np.zeros(n_j)
    for d0 in range(fenetre, n_j, pas):
        passe = net[:, d0 - fenetre:d0]
        nb = np.isfinite(passe).sum(axis=1)
        ok = np.flatnonzero(nb >= jours_min)
        if ok.size < 8:
            continue
        with np.errstate(invalid="ignore"):
            m = np.nanmean(passe[ok], axis=1)
            e = np.nanstd(passe[ok], axis=1, ddof=1) / np.sqrt(nb[ok])
        bon = np.isfinite(e) & (e > 0)
        ok, m, e = ok[bon], m[bon], e[bon]
        if ok.size < 8:
            continue
        # 30/11 : a note retrecie egale (habilete commune estimee nulle, tau = 0 : toutes les notes sont egales), on
        # departage par la moyenne brute. Avant, le tri retombait sur l'ORDRE DU FICHIER : un choix arbitraire.
        ordre = np.lexsort((m, H.effets_aleatoires(m, e)["retrecies"]))
        quart = max(2, ok.size // 4)
        futur = np.nan_to_num(net[:, d0:d0 + pas])
        series["meilleurs"][d0:d0 + pas] = futur[ok[ordre[-quart:]]].mean(axis=0)
        series["pires"][d0:d0 + pas] = futur[ok[ordre[:quart]]].mean(axis=0)
        series["tous"][d0:d0 + pas] = futur[ok].mean(axis=0)
        series["leaders_notes"][d0:d0 + pas] = ok.size
    return series


def resume(serie: np.ndarray, capital: float = 100.0) -> dict:
    x = serie[np.isfinite(serie)]
    if x.size < 20 or x.std(ddof=1) == 0:
        return {"jours": int(x.size)}
    courbe = np.cumprod(1.0 + x)
    return {"jours": int(x.size), "net_bps_par_jour": round(float(x.mean() * 1e4), 2),
            "t": round(float(x.mean() / (x.std(ddof=1) / x.size ** 0.5)), 2), "par_an_pct": round(float(x.mean() * 365 * 100), 1),
            "cumul_pct": round(float((courbe[-1] - 1.0) * 100), 2),
            "pire_recul_pct": round(float((1.0 - courbe / np.maximum.accumulate(courbe)).max() * 100), 2),
            "jours_gagnants": round(float((x > 0).mean()), 2),
            f"sur_{capital:.0f}_usdc_par_mois": round(float(x.mean() * 30 * capital), 2)}


def nets_des_leaders(root: Path) -> dict:
    """Gain net quotidien du copieur de chaque leader (au moins 60 jours connus) : ``net[leader, jour]`` du jour ``j0``
    pendant ``n`` jours, avec les noms, et les coins actifs de chaque leader par jour (pour les variantes de selection)."""
    chemin = root / POSITIONS
    if not chemin.is_file():
        raise SystemExit("positions absentes : lancer d'abord  tools/replication_quotidienne.py --agreger")
    z = np.load(chemin, allow_pickle=False)
    panel = T.charger_panel(root, F.Protocole(), jusqu_a=None)
    rang = {c: i for i, c in enumerate(panel.coins)}
    demi = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8")).get("demi_ecarts_bps") or {}
    cout = np.array([(FRAIS_PAR_COTE_BPS + float(demi.get(c, DEMI_ECART_DEFAUT_BPS))) / 1e4 for c in panel.coins])
    v, c, j, debut, fin = z["v"], z["c"], z["j"], z["debut"], z["fin"]
    j0, j1 = max(int(panel.jours[0]), int(j.min())), min(int(panel.jours[-1]), int(j.max()))
    n = j1 - j0 + 1
    i0 = j0 - int(panel.jours[0])
    close, funding = panel.close[i0:i0 + n], panel.funding[i0:i0 + n]
    col = np.array([rang.get(str(x), -1) for x in z["coins"]])[c]
    ordre = np.lexsort((j, c, v))
    v, c, j, debut, fin, col = v[ordre], c[ordre], j[ordre], debut[ordre], fin[ordre], col[ordre]
    nets, noms, actifs, hors_panel = [], [], [], 0
    bornes_v = np.flatnonzero(np.concatenate([[True], v[1:] != v[:-1], [True]]))
    for a, b in zip(bornes_v[:-1], bornes_v[1:]):
        positions = np.full((n, len(panel.coins)), np.nan)
        bornes_c = a + np.flatnonzero(np.concatenate([[True], c[a + 1:b] != c[a:b - 1], [True]]))
        for x, y in zip(bornes_c[:-1], bornes_c[1:]):
            if col[x] < 0:
                hors_panel += 1
                continue
            positions[:, col[x]] = serie_des_positions(j[x:y], debut[x:y], fin[x:y], j0, n)
        dernier = int(j[a:b].max()) - j0
        if dernier + 1 < n:
            positions[max(dernier + 1, 0):] = np.nan                   # apres sa derniere transaction connue : on ne sait plus
        net = net_du_copieur(positions, close, funding, cout)
        if np.isfinite(net).sum() >= 60:
            nets.append(net)
            noms.append(str(z["vaults"][v[a]]))
            actifs.append((j[a:b] - j0, c[a:b]))
    return {"net": np.array(nets), "noms": noms, "actifs": actifs, "j0": j0, "j1": j1, "n": n, "hors_panel": hors_panel}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    d = nets_des_leaders(root)
    net, noms, j0, j1, n, hors_panel = d["net"], d["noms"], d["j0"], d["j1"], d["n"], d["hors_panel"]
    s = marche_avant(net)
    moyennes = np.nanmean(net, axis=1)
    ecart = s["meilleurs"] - s["pires"]
    sortie = {"du": T._jour(j0), "au": T._jour(j1), "jours": int(n), "leaders_avec_60_jours": len(noms),
              "couples_leader_coin_sans_prix": int(hors_panel),
              "tous_les_leaders_sur_toute_la_periode": {"net_moyen_bps_par_jour": round(float(np.nanmean(moyennes) * 1e4), 2),
                                                        "part_des_leaders_au_net_positif": round(float((moyennes > 0).mean()), 2)},
              "marche_avant": {"regle": f"note sur {FENETRE} jours passes, copie du meilleur quart pendant {PAS} jours",
                               "leaders_notes_par_periode_mediane": int(np.median(s["leaders_notes"][s["leaders_notes"] > 0])) if (s["leaders_notes"] > 0).any() else 0,
                               "meilleur quart": resume(s["meilleurs"]), "pire quart": resume(s["pires"]), "tous les leaders notes": resume(s["tous"]),
                               "meilleur quart moins pire quart": resume(ecart)},
              "prudences": "frais comptes leader par leader (majorant) ; position inconnue = pas de position ; hypothese : on peut "
                           "lire les positions des leaders chaque jour a 00 h UTC",
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    ap.add_argument("--agreger", action="store_true", help="lit les transactions et ecrit les positions de fin de jour (une fois)")
    a = ap.parse_args(argv)
    if a.agreger:
        print(json.dumps(agreger(Path(a.root)), ensure_ascii=False))
        return 0
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "marche_avant"}, ensure_ascii=False))
    for k, x in s["marche_avant"].items():
        print(f"  {k} : {x}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
