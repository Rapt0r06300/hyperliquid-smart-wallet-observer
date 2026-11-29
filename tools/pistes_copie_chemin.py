r"""Regles de sortie et d'entree qui dependent du CHEMIN du prix (29/11/2026). PAPER, lecture seule ; CopyVault.

Les trois premiers lots montrent qu'aucun tri des decisions ne donne d'avantage. Reste a savoir si la FACON d'entrer
ou de sortir en donne un. Bougies 5 min (36 jours), entrees des leaders (OPEN, ADD), tenue maximale 4 heures.
Declare au registre avant mesure ; unite statistique = le jour ; EXPLORATOIRE.
  base  entree au marche des que la decision est connue, sortie fixe a 4 h
  38    prendre le gain avant le leader : sortie des qu'une cloture de 5 min depasse +50 bps (puis +100), sinon 4 h
  39    couper si rien ne se passe : sortie a 60 min si le prix a bouge de moins de 10 bps, sinon 4 h
  63    arret a -100 bps (regle de risque : on mesure ce qu'elle coute)
  36    attendre le retour au prix du leader : quand le prix a deja avance dans le sens du leader, ordre PASSIF a son
        prix de depart, valable 60 min ; s'il est servi, tenue de 4 h. On mesure la part servie et ce que gagnent les
        ordres servis -- un ordre passif est surtout servi quand le prix part dans le mauvais sens.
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

import decroissance_avantage_leader as D  # noqa: E402
import pistes_copie_table as P1  # noqa: E402
from twap_annonces import prix_a  # noqa: E402

SORTIE = P1.SORTIE.with_name("PISTES_COPIE_CHEMIN.json")
BARRES_4H, BARRES_1H = 48, 12
FRAIS_PASSIF_BPS, FRAIS_AGRESSIF_BPS = 1.5, 4.5


def chemins(clotures: np.ndarray, prix: np.ndarray, t_ms: np.ndarray, barres: int = BARRES_4H) -> np.ndarray:
    """``[n, barres + 1]`` : prix de la premiere bougie de 5 min terminee a ``t_ms`` ou apres, puis des ``barres``
    suivantes. Une ligne est entierement NaN s'il manque une seule bougie (trou) : jamais de chemin recolle."""
    i = np.searchsorted(clotures, t_ms, "left")
    ok = (i + barres < clotures.size)
    i = np.minimum(i, max(clotures.size - barres - 1, 0))
    if clotures.size <= barres:
        return np.full((t_ms.size, barres + 1), np.nan)
    ok &= clotures[i] - t_ms <= D.PAS_MS
    ok &= clotures[i + barres] - clotures[i] == barres * D.PAS_MS
    idx = i[:, None] + np.arange(barres + 1)[None, :]
    return np.where(ok[:, None], prix[idx], np.nan)


def sortie_au_seuil(r: np.ndarray, seuil: float, *, au_dessus: bool) -> np.ndarray:
    """``r[n, k]`` : gain en bps a chaque cloture. Gain a la PREMIERE cloture qui franchit ``seuil`` (au-dessus pour une
    prise de gain, au-dessous pour un arret), sinon gain a la derniere cloture."""
    touche = (r >= seuil) if au_dessus else (r <= seuil)
    premier = np.where(touche.any(axis=1), touche.argmax(axis=1), r.shape[1] - 1)
    return np.take_along_axis(r, premier[:, None], axis=1)[:, 0]


def ordre_au_prix_du_leader(p_leader: np.ndarray, chemin: np.ndarray, signe: np.ndarray, validite: int = BARRES_1H,
                            tenue: int = BARRES_4H) -> tuple[np.ndarray, np.ndarray]:
    """Ordre passif au prix de depart du leader, valable ``validite`` barres apres l'instant connu. ``chemin`` doit
    couvrir ``validite + tenue`` barres. Servi a la premiere cloture revenue au prix du leader ou au-dela (dans le sens
    defavorable). Renvoie (servi, gain brut en bps de l'ordre servi tenu ``tenue`` barres, NaN sinon)."""
    ecart = signe[:, None] * (chemin[:, 1:validite + 1] / p_leader[:, None] - 1.0)
    revenu = ecart <= 0
    servi = revenu.any(axis=1) & np.isfinite(chemin).all(axis=1) & np.isfinite(p_leader)
    k = np.where(servi, revenu.argmax(axis=1) + 1, 0)
    sortie = np.take_along_axis(chemin, np.minimum(k + tenue, chemin.shape[1] - 1)[:, None], axis=1)[:, 0]
    return servi, np.where(servi, signe * (sortie / p_leader - 1.0) * 1e4, np.nan)


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1])
    t = t[t["action"].isin(["OPEN", "ADD"])].reset_index(drop=True)
    n = len(t)
    jours, coin, signe = t["jour"].to_numpy(np.int64), t["coin"].to_numpy(str), t["signe"].to_numpy(float)
    t0, tc, cout = t["t0"].to_numpy(np.int64), t["t_available"].to_numpy(np.int64), t["cout_bps"].to_numpy(float)
    b5 = D.bougies_5m(root)
    r = np.full((n, BARRES_4H + 1), np.nan)
    long = np.full((n, BARRES_1H + BARRES_4H + 1), np.nan)
    p_leader = np.full(n, np.nan)
    for c in np.unique(coin):
        if c not in b5:
            continue
        m = coin == c
        clot, px = b5[c]
        ch = chemins(clot, px, tc[m])
        r[m] = signe[m, None] * (ch / ch[:, :1] - 1.0) * 1e4
        long[m] = chemins(clot, px, tc[m], BARRES_1H + BARRES_4H)
        p_leader[m] = prix_a(clot, px, t0[m])
    suivi = np.isfinite(r).all(axis=1)
    S = lambda v, m=None: D.par_jour(np.where(suivi if m is None else (suivi & m), v, np.nan), jours)          # noqa: E731
    fixe = r[:, -1]
    calme = np.abs(r[:, BARRES_1H]) < 10
    pistes = {
        "base_sortie_fixe_4h": {"brut": S(fixe), "net": S(fixe - cout)},
        "38_prise_de_gain": {f"+{x} bps": {"part_des_copies_sorties_tot": round(float((r[suivi] >= x).any(axis=1).mean()), 3),
                                           "net": S(sortie_au_seuil(r, x, au_dessus=True) - cout)} for x in (50, 100)},
        "39_couper_si_rien_ne_se_passe": {"part_coupee_a_60_min": round(float(calme[suivi].mean()), 3),
                                          "net": S(np.where(calme, r[:, BARRES_1H], fixe) - cout),
                                          "net des copies coupees, si on les avait gardees 4 h": S(fixe - cout, calme),
                                          "net des copies gardees": S(fixe - cout, ~calme)},
        "63_arret_a_moins_100_bps": {"part_arretee": round(float((r[suivi] <= -100).any(axis=1).mean()), 3),
                                     "net": S(sortie_au_seuil(r, -100, au_dessus=False) - cout)}}
    # --- 36 : ordre passif au prix de depart du leader
    avance = signe * (long[:, 0] / p_leader - 1.0) * 1e4                    # ce que le prix a deja fait quand on l'apprend
    candidat = np.isfinite(long).all(axis=1) & np.isfinite(p_leader) & (avance >= 5)
    servi, brut_servi = ordre_au_prix_du_leader(p_leader, long, signe)
    cout_passif = cout / 2.0 - FRAIS_AGRESSIF_BPS + FRAIS_PASSIF_BPS + cout / 2.0     # entree passive (sans demi-ecart), sortie agressive
    cout_passif = np.minimum(cout_passif, cout)
    marche = signe * (long[:, BARRES_4H] / long[:, 0] - 1.0) * 1e4
    P = lambda v, m: D.par_jour(np.where(m, v, np.nan), jours)                                                  # noqa: E731
    pistes["36_ordre_passif_au_prix_du_leader"] = {
        "decisions ou le prix a deja avance d'au moins 5 bps": int(candidat.sum()),
        "avance_mediane_bps": round(float(np.nanmedian(avance[candidat])), 1) if candidat.any() else None,
        "part_servie_en_60_min": round(float(servi[candidat].mean()), 3) if candidat.any() else None,
        "ordres servis : net (entree passive, sortie agressive)": P(brut_servi - cout_passif, candidat & servi),
        "memes decisions, entree au marche tout de suite : net": P(marche - cout, candidat & servi),
        "ordres NON servis, si on etait entre au marche : net": P(marche - cout, candidat & ~servi),
        "toutes ces decisions, entree au marche : net": P(marche - cout, candidat)}
    # --- 36 bis (declare apres lecture du bloc 36) : la copie « confirmee ». Si le prix n'est jamais revenu au prix du
    # leader pendant 60 min, on entre au marche a la 12e cloture et on tient 4 h. Tout est connu a l'entree.
    apres = signe * (long[:, BARRES_1H + BARRES_4H] / long[:, BARRES_1H] - 1.0) * 1e4
    pistes["36bis_copie_confirmee_60_min"] = {
        "prix jamais revenu en 60 min : entree a 60 min, tenue 4 h, net": P(apres - cout, candidat & ~servi),
        "idem, brut": P(apres, candidat & ~servi),
        "TEMOIN prix revenu : entree a 60 min, tenue 4 h, net": P(apres - cout, candidat & servi),
        "ce que le prix avait deja fait pendant les 60 min (non capturable), bps": P(signe * (long[:, BARRES_1H] / long[:, 0] - 1.0) * 1e4,
                                                                                    candidat & ~servi)}
    sortie = {"table": tables[-1].name, "entrees": int(n), "entrees_avec_un_chemin_complet_de_4h": int(suivi.sum()), "pistes": pistes,
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def _aplatir(prefixe: str, noeud, lignes: list) -> None:
    if isinstance(noeud, dict) and any(isinstance(v, dict) for v in noeud.values()):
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
