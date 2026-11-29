r"""Troisieme lot de pistes de copie sur la table du moteur (29/11/2026). PAPER, lecture seule ; CopyVault.

Meme methode que les deux premiers lots : table en cache (moteur non modifie), unite statistique = le jour,
EXPLORATOIRE, suivi PAPER seulement si net positif et |t| >= 3. Dix tests dans ce lot : au hasard, un sur quarante
depasserait |t| = 2. Rien de ce qui n'est pas connu a l'instant de la decision ne sert a la trier (les autres leaders
ne comptent que s'ils ont agi AVANT). Pistes declarees au registre avant mesure :
  18  flux net des leaders sur le coin dans l'heure precedente : suivre ceux qui vont dans le sens de la majorite
  21  retournement complet : un leader rouvre dans l'autre sens moins de 30 minutes apres avoir ferme
  22  reduction d'une position en gain contre reduction d'une position en perte
  24  reductions du meme coin, dans le meme sens, par au moins 3 leaders en une heure
  32  note recente du leader (moyenne des jours passes, demi-vie 7 jours)
  37  sortir en meme temps que le leader (de son ouverture a sa fermeture) au lieu d'un horizon fixe
  43  renfort d'une position en gain contre renfort d'une position en perte
  59  achats ou ventes, sur coin calme ou agite
  62  chaque copie couverte par du BTC en sens inverse (4 heures)
  90  marches jeunes (moins de 60 jours de cotation) contre marches installes
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, deque
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import decroissance_avantage_leader as D  # noqa: E402
import facteurs_marche as T  # noqa: E402
import pistes_copie_table as P1  # noqa: E402
from twap_annonces import prix_a  # noqa: E402

SORTIE = P1.SORTIE.with_name("PISTES_COPIE_TABLE_3.json")
HEURE_MS = 3_600_000
COUT_COUVERTURE_BPS = 10.0                       # aller-retour sur le BTC : 2 x (4,5 de frais + 0,5 d'ecart)


def activite_precedente(t_ms: np.ndarray, groupes: np.ndarray, unites: np.ndarray, valeurs: np.ndarray,
                        fenetre_ms: int = HEURE_MS) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Pour chaque ligne, sur les lignes du MEME groupe strictement anterieures et vieilles de moins de ``fenetre_ms`` :
    nombre d'unites distinctes, somme des valeurs, somme des valeurs absolues. La ligne elle-meme ne compte pas."""
    n = t_ms.size
    distincts, somme, absolu = np.zeros(n), np.zeros(n), np.zeros(n)
    ordre = np.lexsort((t_ms, groupes))
    file: deque = deque()
    compte: Counter = Counter()
    s = a = 0.0
    courant = None
    for i in ordre:
        if groupes[i] != courant:
            courant, s, a = groupes[i], 0.0, 0.0
            file.clear()
            compte.clear()
        while file and (file[0][0] <= t_ms[i] - fenetre_ms):
            _, u, v = file.popleft()
            compte[u] -= 1
            if not compte[u]:
                del compte[u]
            s, a = s - v, a - abs(v)
        attente = [x for x in file if x[0] == t_ms[i]]                      # meme instant : pas « avant »
        distincts[i] = len(compte) - sum(1 for u in {x[1] for x in attente} if compte[u] == sum(1 for y in attente if y[1] == u))
        somme[i], absolu[i] = s - sum(x[2] for x in attente), a - sum(abs(x[2]) for x in attente)
        file.append((t_ms[i], unites[i], float(valeurs[i])))
        compte[unites[i]] += 1
        s, a = s + float(valeurs[i]), a + abs(float(valeurs[i]))
    return distincts, somme, absolu


def episodes(t0: np.ndarray, unites: np.ndarray, coins: np.ndarray, actions: np.ndarray, signes: np.ndarray) -> dict[str, np.ndarray]:
    """Suit chaque position (leader, coin) d'un OPEN a son CLOSE. Pour chaque ligne : rang de l'OPEN de son episode
    (-1 si l'ouverture n'est pas dans la table), sens de la position, et pour un OPEN : rang du CLOSE qui le termine
    (-1 sinon), rang du CLOSE precedent du meme (leader, coin) et sens de l'episode precedent."""
    n = t0.size
    ouverture, sens_position = np.full(n, -1), np.zeros(n)
    fermeture, close_precedent, sens_precedent = np.full(n, -1), np.full(n, -1), np.zeros(n)
    etat: dict = {}                                                         # (leader, coin) -> [rang OPEN ou -1, sens, rang dernier CLOSE, sens dernier episode]
    for i in np.argsort(t0, kind="stable"):
        e = etat.setdefault((unites[i], coins[i]), [-1, 0.0, -1, 0.0])
        if actions[i] == "OPEN":
            close_precedent[i], sens_precedent[i] = e[2], e[3]
            e[0], e[1] = i, float(signes[i])
            ouverture[i], sens_position[i] = i, e[1]
        elif e[0] >= 0:
            ouverture[i], sens_position[i] = e[0], e[1]
            if actions[i] == "CLOSE":
                fermeture[e[0]] = i
                e[0], e[2], e[3] = -1, i, e[1]
        elif actions[i] == "CLOSE":
            e[2], e[3] = i, -float(signes[i])                               # fermer en vendant = la position etait acheteuse
    return {"ouverture": ouverture, "sens_position": sens_position, "fermeture": fermeture,
            "close_precedent": close_precedent, "sens_precedent": sens_precedent}


def note_recente(valeurs: np.ndarray, unites: np.ndarray, jours: np.ndarray, demi_vie: float = 7.0, minimum: int = 10) -> np.ndarray:
    """Moyenne des moyennes journalieres PASSEES du leader, ponderee avec une demi-vie de ``demi_vie`` jours actifs ;
    NaN tant qu'il a moins de ``minimum`` jours passes. Le jour meme ne compte jamais."""
    import pandas as pd

    d = pd.DataFrame({"u": unites, "j": jours, "v": valeurs}).dropna()
    m = d.groupby(["u", "j"], sort=True)["v"].mean().reset_index()
    g = m.groupby("u", sort=False)["v"]
    m["note"] = g.transform(lambda s: s.shift(1).ewm(halflife=demi_vie, min_periods=minimum).mean())
    cle = pd.MultiIndex.from_arrays([unites, jours])
    return m.set_index(["u", "j"])["note"].reindex(cle).to_numpy(float)


def premier_jour_de_cotation(root: Path) -> dict[str, int]:
    premier: dict[str, int] = {}
    for r in T.bougies_1j(root):
        c, t = r.get("coin"), r.get("t_ms")
        if isinstance(c, str) and isinstance(t, int):
            j = t // 86_400_000
            if j < premier.get(c, 10 ** 9):
                premier[c] = j
    return premier


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1])
    n = len(t)
    jours, unite, coin = t["jour"].to_numpy(np.int64), t["unit"].to_numpy(str), t["coin"].to_numpy(str)
    action, signe = t["action"].to_numpy(str), t["signe"].to_numpy(float)
    t0, tc = t["t0"].to_numpy(np.int64), t["t_available"].to_numpy(np.int64)
    notionnel, cout = t["notional"].to_numpy(float), t["cout_bps"].to_numpy(float)
    n4, n24 = t["net_suivre_4h"].to_numpy(float), t["net_suivre_24h"].to_numpy(float)
    c4, c24 = t["net_contrer_4h"].to_numpy(float), t["net_contrer_24h"].to_numpy(float)
    b4 = t["brut_4h"].to_numpy(float)
    S = lambda v, m: D.par_jour(np.where(m, v, np.nan), jours)                                      # noqa: E731
    deux = lambda m: {"suivre 4h": S(n4, m), "suivre 24h": S(n24, m), "contrer 4h": S(c4, m), "contrer 24h": S(c24, m)}  # noqa: E731
    entree, sortie_pos = np.isin(action, ["OPEN", "ADD"]), np.isin(action, ["REDUCE", "CLOSE"])
    pistes: dict = {}

    # --- 18 : flux net des leaders sur le coin dans l'heure precedente
    distincts, net, brut = activite_precedente(tc, coin, unite, signe * notionnel)
    desequilibre = np.divide(net, brut, out=np.zeros(n), where=brut > 0)
    franc = (distincts >= 3) & (np.abs(desequilibre) >= 0.8)
    pistes["18_flux_net_de_l_heure_precedente"] = {
        "dans le sens de la majorite (>= 3 leaders, desequilibre >= 80 %)": deux(franc & (np.sign(net) == signe)),
        "contre la majorite": deux(franc & (np.sign(net) == -signe)), "pas de majorite nette": deux(~franc)}

    # --- 24 : reductions du meme coin, meme sens, par plusieurs leaders dans l'heure precedente
    groupe = np.char.add(np.char.add(coin, "|"), np.where(signe > 0, "+", "-"))
    autres = np.zeros(n)
    autres[sortie_pos] = activite_precedente(tc[sortie_pos], groupe[sortie_pos], unite[sortie_pos], np.ones(int(sortie_pos.sum())))[0]
    pistes["24_reductions_simultanees"] = {"au moins 2 AUTRES leaders ont reduit avant (meme coin, meme sens, 1 h)": deux(sortie_pos & (autres >= 2)),
                                           "reduction isolee": deux(sortie_pos & (autres == 0))}

    # --- positions suivies de l'ouverture a la fermeture (21, 22, 37, 43)
    ep = episodes(t0, unite, coin, action, signe)
    b5 = D.bougies_5m(root)
    p_t0, p_tc = np.full(n, np.nan), np.full(n, np.nan)
    btc_4h, soi_4h = np.full(n, np.nan), np.full(n, np.nan)
    for c in np.unique(coin):
        if c not in b5:
            continue
        m = coin == c
        clot, px = b5[c]
        p_t0[m], p_tc[m] = prix_a(clot, px, t0[m]), prix_a(clot, px, tc[m])
        soi_4h[m] = D.marquer(clot, px, tc[m], signe[m], np.ones(int(m.sum())), (240,))["apres_240"]
    if "BTC" in b5:
        btc_4h = D.marquer(*b5["BTC"], tc, np.ones(n), np.ones(n), (240,))["apres_240"]              # mouvement du BTC, en bps
    suivie = ep["ouverture"] >= 0
    p_ouverture = np.where(suivie, p_t0[np.maximum(ep["ouverture"], 0)], np.nan)
    gain_position = ep["sens_position"] * (p_t0 / p_ouverture - 1.0) * 1e4                           # connu a l'instant de la decision
    pistes["22_reduction_en_gain_ou_en_perte"] = {"position en gain (>= +50 bps)": deux((action == "REDUCE") & (gain_position >= 50)),
                                                  "position en perte (<= -50 bps)": deux((action == "REDUCE") & (gain_position <= -50))}
    pistes["43_renfort_en_gain_ou_en_perte"] = {"position en gain (>= +50 bps)": deux((action == "ADD") & (gain_position >= 50)),
                                                "position en perte (<= -50 bps)": deux((action == "ADD") & (gain_position <= -50))}
    ouvre = action == "OPEN"
    retourne = ouvre & (ep["close_precedent"] >= 0) & (ep["sens_precedent"] == -signe)
    retourne &= t0 - t0[np.maximum(ep["close_precedent"], 0)] <= 30 * 60_000
    pistes["21_retournement_complet"] = {"ouverture en sens inverse moins de 30 min apres une fermeture": deux(retourne),
                                         "autres ouvertures": deux(ouvre & ~retourne)}
    complet = ouvre & (ep["fermeture"] >= 0)
    f = np.maximum(ep["fermeture"], 0)
    tenue_h = np.where(complet, (tc[f] - tc) / HEURE_MS, np.nan)
    net_leader = np.where(complet, signe * (p_tc[f] / p_tc - 1.0) * 1e4 - cout, np.nan)
    pistes["37_sortir_avec_le_leader"] = {
        "positions_suivies_de_l_ouverture_a_la_fermeture": int(np.isfinite(net_leader).sum()),
        "tenue_mediane_h": round(float(np.nanmedian(tenue_h)), 1) if np.isfinite(tenue_h).any() else None,
        "sortie avec le leader": D.par_jour(net_leader, jours),
        "memes ouvertures, sortie fixe a 4 h": S(n4, np.isfinite(net_leader)),
        "memes ouvertures, sortie fixe a 24 h": S(n24, np.isfinite(net_leader)),
        "tenue < 4 h": D.par_jour(np.where(tenue_h < 4, net_leader, np.nan), jours),
        "tenue >= 4 h": D.par_jour(np.where(tenue_h >= 4, net_leader, np.nan), jours)}

    # --- 32 : note recente du leader
    note = note_recente(b4, unite, jours)
    pistes["32_note_recente_du_leader"] = {"leaders_notes": int(np.unique(unite[np.isfinite(note)]).size),
                                           "note > +5 bps": deux(note > 5), "note < -5 bps": deux(note < -5)}

    # --- 59 : achats ou ventes, coin calme ou agite
    vol = t["volatilite"].to_numpy(str)
    pistes["59_sens_et_volatilite"] = {f"{'achat' if s > 0 else 'vente'}, coin {v}": {"suivre 4h": S(n4, entree & (signe == s) & (vol == v)),
                                                                                    "suivre 24h": S(n24, entree & (signe == s) & (vol == v))}
                                       for s in (1.0, -1.0) for v in ("calme", "agite")}

    # --- 62 : copie couverte par du BTC inverse (4 h, bougies 5 min)
    hors_btc = entree & (coin != "BTC")
    couvert = soi_4h - signe * btc_4h
    pistes["62_couverture_par_le_btc"] = {"brut 4 h sans couverture": S(soi_4h, hors_btc & np.isfinite(couvert)),
                                          "brut 4 h couvert": S(couvert, hors_btc),
                                          "net 4 h couvert (couts de la copie et du BTC)": S(couvert - cout - COUT_COUVERTURE_BPS, hors_btc)}

    # --- 90 : marches jeunes
    premier = premier_jour_de_cotation(root)
    age = jours - np.array([premier.get(c, -10 ** 6) for c in coin])
    connu = age < 10 ** 5
    pistes["90_marches_jeunes"] = {"cote depuis moins de 60 jours": deux(entree & connu & (age < 60)),
                                   "cote depuis plus de 180 jours": deux(entree & connu & (age >= 180))}

    sortie = {"table": tables[-1].name, "decisions": int(n), "tests_dans_ce_lot": 10, "pistes": pistes,
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def _aplatir(prefixe: str, noeud, lignes: list) -> None:
    if isinstance(noeud, dict) and noeud and all(isinstance(v, dict) for v in noeud.values()):
        for k, v in noeud.items():
            _aplatir(f"{prefixe} | {k}", v, lignes)
    elif isinstance(noeud, dict) and any(isinstance(v, dict) for v in noeud.values()):
        for k, v in noeud.items():
            _aplatir(f"{prefixe} | {k}", v, lignes)
    else:
        lignes.append(f"  {prefixe} : {noeud}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    lignes: list = []
    _aplatir("", s["pistes"], lignes)
    print(json.dumps({k: v for k, v in s.items() if k != "pistes"}, ensure_ascii=False))
    print("\n".join(lignes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
