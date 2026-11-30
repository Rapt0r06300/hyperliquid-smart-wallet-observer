r"""Listes publiques d'Hyperliquid : tous les vaults (idee 68) et meilleurs comptes hors vaults (idee 35). 30/11/2026.

Autorise par Florent le 30/11 (« Oui, les deux ») : une fois par jour, en lecture seule, le classement public
(``stats-data.hyperliquid.xyz/Mainnet/leaderboard``, ~39 Mo) et la liste de tous les vaults (``.../vaults``, ~14 Mo).
Ranges compresses dans ``listes_publiques/<jour>/``. PAPER, lecture seule : aucun ordre, aucune cle.

Idee 68 -- chaque jour, un tableau de TOUS les vaults (~9 500 : valeur, rendement affiche, ferme ou non, leader).
Idee 35 -- GEL ecrit une seule fois : les 20 comptes hors vaults au meilleur rendement du mois, parmi ceux qui ont au
moins 100 000 $ et ne tournent pas plus de 200 fois leur capital dans le mois (on ecarte les teneurs de marche, non
copiables). Puis SUIVI EN AVANT : chaque ouverture de position de ces comptes APRES le gel est copiee 6 minutes plus
tard au prix des bougies 5 min d'Hyperliquid, tenue 4 h ou 24 h, 11 bps de frais. Le classement est un palmares du
PASSE : seul le suivi apres le gel dit si ces comptes continuent de gagner.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

DOSSIER = Path("runtime") / "reports" / "copy_vault_quant_lab" / "listes_publiques"
GEL = DOSSIER / "COMPTES_PUBLICS_GEL.json"
SUIVI = DOSSIER / "SUIVI_COMPTES_PUBLICS.json"
URLS = {"leaderboard": "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard", "vaults": "https://stats-data.hyperliquid.xyz/Mainnet/vaults"}
RETARD_MS, ECART_MS, FRAIS_BPS, PAUSE_S = 360_000, 360_000, 11.0, 2.0
N_COMPTES, CAPITAL_MIN, ROTATION_MIN, ROTATION_MAX = 20, 100_000.0, 1.0, 200.0


def _get(url: str, timeout_s: float = 180.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "recherche-lecture-seule"})
    with urllib.request.urlopen(req, timeout=timeout_s) as r:          # noqa: S310 (adresses publiques constantes)
        return r.read()


def telecharger(root: Path, jour: str | None = None, *, lire: Callable[[str], bytes] = _get) -> dict[str, Path]:
    """Une photo par jour (deja presente : rien n'est refait). Ecrit en gzip."""
    jour = jour or dt.datetime.now(dt.timezone.utc).date().isoformat()
    d = root / DOSSIER / jour
    d.mkdir(parents=True, exist_ok=True)
    sortie = {}
    for nom, url in URLS.items():
        cible = d / f"{nom}.json.gz"
        if not cible.is_file():
            brut = d / f"{nom}.json"
            octets = brut.read_bytes() if brut.is_file() else lire(url)
            json.loads(octets)                                                 # refuse une reponse illisible
            tmp = cible.with_name(cible.name + ".tmp")
            with gzip.open(tmp, "wb") as h:
                h.write(octets)
            tmp.replace(cible)
            if brut.is_file() and gzip.decompress(cible.read_bytes()) == octets:
                brut.unlink()                                                  # meme contenu, garde en version compressee
        sortie[nom] = cible
    return sortie


def lire_photo(chemin: Path) -> Any:
    return json.loads(gzip.decompress(chemin.read_bytes()))


def tableau_des_vaults(vaults: list[dict], jour: str):
    import pandas as pd

    lignes = []
    for v in vaults:
        s = v.get("summary") or {}
        try:
            lignes.append({"jour": jour, "vault": str(s.get("vaultAddress", "")).lower(), "nom": str(s.get("name", ""))[:80],
                           "leader": str(s.get("leader", "")).lower(), "tvl_usd": float(s.get("tvl") or "nan"),
                           "apr": float(v.get("apr") if v.get("apr") is not None else "nan"), "ferme": bool(s.get("isClosed"))})
        except (TypeError, ValueError):
            continue
    return pd.DataFrame(lignes)


def _perf(ligne: dict, fenetre: str) -> dict:
    for nom, p in ligne.get("windowPerformances") or []:
        if nom == fenetre:
            return {k: float(p.get(k) or 0.0) for k in ("pnl", "roi", "vlm")}
    return {"pnl": 0.0, "roi": 0.0, "vlm": 0.0}


def choisir_comptes(lignes: list[dict], vaults: set[str], n: int = N_COMPTES) -> list[dict]:
    """Les ``n`` comptes hors vaults au meilleur GAIN DU MOIS RAPPORTE AU CAPITAL ACTUEL, capital >= 100 000 $, gain > 0,
    rotation entre 1 et 200 (ils echangent vraiment, sans etre teneurs de marche).

    30/11 : le champ ``roi`` publie est fausse par les depots (un compte parti de presque rien puis alimente affichait
    82 000 %) et des comptes sans aucun echange du mois etaient retenus ; corrige avant toute mesure."""
    candidats = []
    for x in lignes:
        a = str(x.get("ethAddress", "")).lower()
        try:
            capital = float(x.get("accountValue") or 0.0)
        except ValueError:
            continue
        m = _perf(x, "month")
        rotation = m["vlm"] / capital if capital > 0 else 0.0
        if a in vaults or capital < CAPITAL_MIN or m["pnl"] <= 0 or not ROTATION_MIN <= rotation <= ROTATION_MAX:
            continue
        candidats.append({"compte": a, "capital_usd": round(capital), "gain_sur_capital_mois": round(m["pnl"] / capital, 4),
                          "gain_mois_usd": round(m["pnl"]), "rotation_mois": round(rotation, 1), "roi_publie": m["roi"]})
    return sorted(candidats, key=lambda c: -c["gain_sur_capital_mois"])[:n]


def geler(root: Path, *, now: float | None = None) -> dict:
    chemin = root / GEL
    if chemin.is_file():
        return json.loads(chemin.read_text(encoding="utf-8"))
    p = telecharger(root)
    vaults = {str((v.get("summary") or {}).get("vaultAddress", "")).lower() for v in lire_photo(p["vaults"])}
    comptes = choisir_comptes(lire_photo(p["leaderboard"])["leaderboardRows"], vaults)
    gel = {"gele_a": time.time() if now is None else now, "comptes": comptes,
           "regle": f"{N_COMPTES} comptes hors vaults au meilleur gain du mois rapporte au capital actuel, capital >= {CAPITAL_MIN:.0f} $, "
                    f"rotation entre {ROTATION_MIN:.0f} et {ROTATION_MAX:.0f}, gain > 0 (V2 du 30/11 : le roi publie etait fausse par les depots)",
           "copie": "chaque ouverture APRES le gel, copiee 6 min plus tard (bougie 5 min), tenue 4 h et 24 h, 11 bps de frais ; coins a espace de noms exclus",
           "critere": "apres 30 jours au moins : copie positive avec t >= 3 sur les jours ; aucune promotion sans decision de Florent",
           "note": "ecrit une seule fois ; jamais modifie", "paper_read_only": True, "real_execution": False}
    chemin.write_text(json.dumps(gel, ensure_ascii=False, indent=1), encoding="utf-8")
    return gel


def decisions(fills: list[dict], ecart_ms: int = ECART_MS) -> list[dict]:
    """Ouvertures (dir commencant par « Open ») regroupees par coin et sens si separees de moins de ``ecart_ms`` ;
    une decision est connue au DERNIER fill du groupe."""
    ouv = sorted(((str(f["coin"]), 1.0 if str(f.get("dir", "")).endswith("Long") else -1.0, int(f["time"]))
                  for f in fills if str(f.get("dir", "")).startswith("Open") and ":" not in str(f.get("coin", ""))), key=lambda x: (x[0], x[1], x[2]))
    sortie: list[dict] = []
    for coin, signe, t in ouv:
        if sortie and sortie[-1]["coin"] == coin and sortie[-1]["signe"] == signe and t - sortie[-1]["t"] < ecart_ms:
            sortie[-1]["t"] = t
        else:
            sortie.append({"coin": coin, "signe": signe, "t": t})
    return sortie


def prix_apres(bougies: list[tuple[int, int, float]], t_ms: int) -> float | None:
    """Cloture de la bougie qui contient ``t_ms`` (ou de la premiere qui suit) ; None si rien dans les 10 minutes."""
    for debut, fin, cloture in bougies:
        if fin >= t_ms and debut <= t_ms + 600_000:
            return cloture
    return None


def nets(dec: list[dict], bougies: dict[str, list[tuple[int, int, float]]], heures: int, frais_bps: float = FRAIS_BPS) -> list[tuple[int, float]]:
    sortie = []
    for d in dec:
        b = bougies.get(d["coin"]) or []
        t0 = d["t"] + RETARD_MS
        a, z = prix_apres(b, t0), prix_apres(b, t0 + heures * 3_600_000)
        if a and z:
            sortie.append((t0 // 86_400_000, d["signe"] * (z / a - 1.0) * 1e4 - frais_bps))
    return sortie


def _poster():
    import collecter_spot_ctx as S

    return S._post_info


def suivre(root: Path, *, ecrire: bool, poster: Callable[[dict], Any] | None = None, dormir: Callable[[float], None] = time.sleep,
           now: float | None = None) -> dict:
    import regles_de_survie as RS

    post = poster or _poster()
    gel = json.loads((root / GEL).read_text(encoding="utf-8"))
    t_gel, t_fin = int(float(gel["gele_a"]) * 1000), int((time.time() if now is None else now) * 1000)
    toutes: list[dict] = []
    for c in gel["comptes"]:
        debut = t_gel
        while debut < t_fin:
            lot = post({"type": "userFillsByTime", "user": c["compte"], "startTime": debut, "endTime": t_fin}) or []
            dormir(PAUSE_S)
            toutes.extend({**f, "compte": c["compte"]} for f in lot)
            if len(lot) < 2000:
                break
            debut = max(int(f["time"]) for f in lot) + 1
    dec = []
    for compte in {f["compte"] for f in toutes}:
        dec.extend({**d, "compte": compte} for d in decisions([f for f in toutes if f["compte"] == compte]))
    bougies: dict[str, list[tuple[int, int, float]]] = {}
    for coin in sorted({d["coin"] for d in dec}):
        rep = post({"type": "candleSnapshot", "req": {"coin": coin, "interval": "5m", "startTime": t_gel, "endTime": t_fin}}) or []
        dormir(PAUSE_S)
        bougies[coin] = [(int(b["t"]), int(b["T"]), float(b["c"])) for b in rep]
    sortie = {"gele_le": dt.datetime.fromtimestamp(t_gel / 1000, dt.timezone.utc).date().isoformat(), "comptes": len(gel["comptes"]),
              "fills_depuis_le_gel": len(toutes), "ouvertures": len(dec), "horizons": {}}
    for h in (4, 24):
        par_jour: dict[int, list[float]] = {}
        for j, v in nets(dec, bougies, h):
            par_jour.setdefault(j, []).append(v)
        serie = [float(np.mean(v)) for _, v in sorted(par_jour.items())]
        sortie["horizons"][f"{h} h"] = {"jours": len(serie), "decisions": sum(len(v) for v in par_jour.values()),
                                        "suivre": RS.sequence_de_confiance(serie)}
    sortie.update({"calcule_a": time.time(), "paper_read_only": True, "real_execution": False})
    if ecrire:
        (root / SUIVI).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def photo_du_jour(root: Path) -> dict:
    """Telechargement du jour + tableau de tous les vaults (parquet)."""
    jour = dt.datetime.now(dt.timezone.utc).date().isoformat()
    p = telecharger(root, jour)
    t = tableau_des_vaults(lire_photo(p["vaults"]), jour)
    cible = root / DOSSIER / jour / "vaults.parquet"
    if not cible.is_file():
        t.to_parquet(cible, index=False)
    return {"jour": jour, "vaults": int(len(t)), "vaults_ouverts": int((~t["ferme"]).sum()) if len(t) else 0}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--photo", action="store_true")
    ap.add_argument("--geler", action="store_true")
    ap.add_argument("--suivre", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root)
    if a.photo:
        print(json.dumps(photo_du_jour(root), ensure_ascii=False))
    if a.geler:
        print(json.dumps(geler(root), ensure_ascii=False, indent=1)[:3000])
    if a.suivre:
        print(json.dumps(suivre(root, ecrire=True), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
