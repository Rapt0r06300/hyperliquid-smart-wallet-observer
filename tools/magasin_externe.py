"""HISTORIQUE EXTERNE EN BARRES À LA MINUTE pour le banc des hypothèses (4/12/2026). PAPER, lecture seule.

DEMANDE DE FLORENT, le 4/12/2026 : « J'ai l'impression qu'on utilise pas toutes les données que l'on a en notre
possession ». Vrai : le banc ne lisait que 3 à 4 semaines de NOS collectes, alors que le tiroir EXTERNE du coffre porte
1,2 milliard de transactions Hyperliquid (CryptoHFTData, 302 jours, février → novembre 2026) et que le coffre garde le
funding horaire réel de chaque marché depuis 2023 (famille ``funding_history``).

CE QUE FAIT CE MODULE (dérivé, reconstructible, rien n'est écrit dans le coffre) :
  1. ``produire`` : chaque jour de transactions externes → barres (marché, minute) : dernier prix, dollars des
     acheteurs et des vendeurs AGRESSEURS (``is_buyer_maker`` vrai = l'agresseur vend), plus grosse transaction, nombre.
     Un fichier par jour, refait seulement si la source change ; arrêt propre quand la mémoire manque.
  2. ``regrouper_par_marche`` : un fichier par marché, dans l'ordre du temps (le banc en charge un à la fois).
  3. ``funding_horaire`` : le funding réel et la prime de chaque heure, depuis le coffre (pas l'externe).
RÈGLE DU PROJET : une source externe se range à part (dossiers ``*_externe_*``) et ne se fait jamais passer pour un
historique reçu par Alina ; le banc la marque « historique externe » et ne prouve qu'avec NOS jours d'après le gel.

    python tools/magasin_externe.py             (produire puis regrouper, à basse priorité)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

SOURCE_TRADES = Path("runtime") / "coffre_certifie" / "externe" / "cryptohftdata" / "hyperliquid_futures" / "trades"
#: Dans le coffre, déposés par le Certificateur seul (étape 3ter, ``tools/coffre_derives.py``), à part de nos données.
DERIVES = Path("runtime") / "coffre_certifie" / "derives"
MAGASIN_EXTERNE = DERIVES / "externe_cryptohftdata" / "barres_jour"
PAR_MARCHE = DERIVES / "externe_cryptohftdata" / "barres_par_marche"
FUNDING = DERIVES / "funding" / "funding_horaire.npz"
COLONNES = ("symbol", "trade_time", "price", "quantity", "is_buyer_maker")
MEMOIRE_MIN_GO = 3.0


def _memoire_libre_go() -> float:
    import psutil

    return psutil.virtual_memory().available / 1e9


def _en_millisecondes(v: np.ndarray) -> np.ndarray:
    """Unité reconnue à l'ordre de grandeur (le site l'a changée en octobre 2026) : s, ms, µs ou ns."""
    a = np.abs(v)
    return np.where(a < 10**11, v * 1000, np.where(a < 10**14, v, np.where(a < 10**17, v // 1000, v // 1_000_000)))


def nom_de_fichier(coin: str) -> str:
    return coin.replace(":", "__")


def barres_d_un_jour(table: Any) -> dict[str, np.ndarray]:
    """Transactions d'un jour (table pyarrow) → barres (marché, minute). Une ligne illisible est écartée et comptée."""
    import pyarrow as pa
    import pyarrow.compute as pc

    symboles = table["symbol"].combine_chunks().dictionary_encode()
    codes = symboles.indices.to_numpy(zero_copy_only=False).astype(np.int64)
    noms = np.asarray(symboles.dictionary.to_pylist(), dtype=str)
    prix = pc.cast(table["price"], pa.float64(), safe=False).to_numpy()
    quantite = pc.cast(table["quantity"], pa.float64(), safe=False).to_numpy()
    instant = _en_millisecondes(table["trade_time"].to_numpy().astype(np.int64))
    achat = ~table["is_buyer_maker"].to_numpy(zero_copy_only=False).astype(bool)
    bon = np.isfinite(prix) & np.isfinite(quantite) & (prix > 0) & (quantite > 0)
    rejets = int((~bon).sum())
    codes, prix, quantite, instant, achat = codes[bon], prix[bon], quantite[bon], instant[bon], achat[bon]
    if not codes.size:
        vide_f = np.array([], dtype=float)
        return {"coins": noms, "coin": np.array([], dtype=np.int32), "minute": np.array([], dtype=np.int64), "cloture": vide_f,
                "achat_usd": vide_f, "vente_usd": vide_f, "gros_usd": vide_f, "n": np.array([], dtype=np.int64),
                "rejets": np.array([rejets])}
    usd = prix * quantite
    cle = (codes << 32) | (instant // 60_000)
    ordre = np.lexsort((instant, cle))
    cle, prix, usd, achat = cle[ordre], prix[ordre], usd[ordre], achat[ordre]
    debuts = np.r_[0, np.flatnonzero(cle[1:] != cle[:-1]) + 1]
    fins = np.r_[debuts[1:], cle.size]
    return {"coins": noms, "coin": (cle[debuts] >> 32).astype(np.int32), "minute": (cle[debuts] & 0xFFFFFFFF).astype(np.int64),
            "cloture": prix[fins - 1], "achat_usd": np.add.reduceat(np.where(achat, usd, 0.0), debuts),
            "vente_usd": np.add.reduceat(np.where(achat, 0.0, usd), debuts), "gros_usd": np.maximum.reduceat(usd, debuts),
            "n": (fins - debuts).astype(np.int64), "rejets": np.array([rejets])}


def produire(racine: Path, *, maximum: int | None = None, dire: Callable[[str], None] = print,
             memoire_libre: Callable[[], float] = _memoire_libre_go) -> dict[str, Any]:
    """Un fichier de barres par jour de transactions externes ; un jour déjà fait (même taille de source) n'est pas relu."""
    import pyarrow.parquet as pq

    sortie = racine / MAGASIN_EXTERNE
    sortie.mkdir(parents=True, exist_ok=True)
    bilan: dict[str, Any] = {"fichiers": 0, "nouveaux": 0, "deja_faits": 0, "barres": 0, "rejets": 0}
    for source in sorted((racine / SOURCE_TRADES).glob("*.parquet")):
        bilan["fichiers"] += 1
        cible = sortie / f"{source.stem}.npz"
        taille = source.stat().st_size
        if cible.is_file():
            with np.load(cible, allow_pickle=False) as z:
                if int(z["taille_source"][0]) == taille:
                    bilan["deja_faits"] += 1
                    continue
        if maximum is not None and bilan["nouveaux"] >= maximum:
            break
        if memoire_libre() < MEMOIRE_MIN_GO:
            bilan["arret"] = f"moins de {MEMOIRE_MIN_GO} Go libres : reprise au prochain passage (la collecte passe d'abord)"
            break
        try:
            barres = barres_d_un_jour(pq.read_table(source, columns=list(COLONNES)))
        except Exception as erreur:  # noqa: BLE001 - un fichier que le Certificateur réécrit : sauté, repris au passage suivant
            bilan.setdefault("illisibles", []).append(f"{source.name} : {type(erreur).__name__}")
            continue
        tmp = cible.with_name(cible.stem + ".tmp.npz")
        np.savez(tmp, **barres, taille_source=np.array([taille]))
        tmp.replace(cible)
        bilan["nouveaux"] += 1
        bilan["barres"] += int(barres["minute"].size)
        bilan["rejets"] += int(barres["rejets"][0])
        if bilan["nouveaux"] % 20 == 0:
            dire(f"   historique externe : {bilan['nouveaux']} jours convertis ({source.stem})")
    return bilan


def regrouper_par_marche(racine: Path, *, dire: Callable[[str], None] = print, par_lot: int = 40) -> dict[str, Any]:
    """Un fichier par marché (minute, dernier prix, dollars acheteurs et vendeurs, plus grosse transaction), refait
    seulement si les jours convertis ont changé. Les marchés passent par lots : la mémoire reste bornée."""
    jours = sorted(f for f in (racine / MAGASIN_EXTERNE).glob("*.npz") if not f.name.endswith(".tmp.npz"))
    dossier = racine / PAR_MARCHE
    manifeste = dossier / "MANIFESTE.json"
    vu = {f.name: f.stat().st_size for f in jours}
    try:
        if json.loads(manifeste.read_text(encoding="utf-8")) == vu:
            return {"marches": len(list(dossier.glob("*.npz"))), "refait": False}
    except (OSError, ValueError):
        pass
    dossier.mkdir(parents=True, exist_ok=True)
    tous: set[str] = set()
    for f in jours:
        with np.load(f, allow_pickle=False) as z:
            tous.update(z["coins"].tolist())
    marches = sorted(tous)
    for k in range(0, len(marches), max(1, par_lot)):
        lot = set(marches[k:k + par_lot])
        morceaux: dict[str, list[dict[str, np.ndarray]]] = {}
        for f in jours:
            with np.load(f, allow_pickle=False) as z:
                noms = z["coins"]
                garde = np.isin(noms[z["coin"]], list(lot)) if z["coin"].size else np.array([], dtype=bool)
                if not garde.any():
                    continue
                coins = noms[z["coin"][garde]]
                colonnes = {c: z[c][garde] for c in ("minute", "cloture", "achat_usd", "vente_usd", "gros_usd")}
            for coin in np.unique(coins):
                m = coins == coin
                morceaux.setdefault(str(coin), []).append({c: v[m] for c, v in colonnes.items()})
        for coin, parts in morceaux.items():
            col = {c: np.concatenate([p[c] for p in parts]) for c in parts[0]}
            ordre = np.argsort(col["minute"], kind="stable")
            col = {c: v[ordre] for c, v in col.items()}
            dernier = np.r_[col["minute"][1:] != col["minute"][:-1], True]
            col = {c: v[dernier] for c, v in col.items()}
            cible = dossier / f"{nom_de_fichier(coin)}.npz"
            tmp = cible.with_name(cible.stem + ".tmp.npz")
            np.savez(tmp, coin=np.array([coin]), **{c: (v.astype(np.float32) if c != "minute" else v) for c, v in col.items()})
            tmp.replace(cible)
        dire(f"   historique externe : marchés {min(k + par_lot, len(marches))}/{len(marches)} regroupés")
    manifeste.write_text(json.dumps(vu), encoding="utf-8")
    return {"marches": len(marches), "refait": True}


def funding_horaire(racine: Path) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Funding RÉEL de chaque heure et prime (en pb), par marché, depuis la famille ``funding_history`` du coffre (nos
    relevés, pas l'externe). La valeur d'une heure est rangée à la MINUTE de l'heure pile ; un doublon est écarté."""
    from hl_observer.datasets.flux_compresse import cle_d_origine, ouvrir_lecture
    from hl_observer.datasets.index_local import shards_de_l_index

    try:    # 12/12/2026 : la seule liste des shards (l'index pèse 2,7 Go, dont 37 Mo de shards)
        tous = shards_de_l_index(racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json")
    except (OSError, ValueError):
        return {}
    shards = sorted((s for s in tous if s.get("famille") == "funding_history"), key=lambda s: s["shard"])
    cles = [cle_d_origine(s) for s in shards]
    cache = racine / FUNDING
    try:
        with np.load(cache, allow_pickle=False) as z:
            if z["cles"].tolist() == cles:
                return {str(c): (z[f"h_{i}"], z[f"t_{i}"], z[f"p_{i}"]) for i, c in enumerate(z["coins"].tolist())}
    except (OSError, KeyError, ValueError):
        pass
    valeurs: dict[str, dict[int, tuple[float, float]]] = {}
    for s in shards:
        with ouvrir_lecture(racine / s["shard"], "rt", encoding="utf-8", errors="replace") as flux:
            for ligne in flux:
                try:
                    d = json.loads(ligne)
                    heure = int(d["ts_ms"]) // 3_600_000
                    valeurs.setdefault(str(d["coin"]), {})[heure] = (float(d["funding"]), float(d.get("premium") or 0.0))
                except (ValueError, KeyError, TypeError):
                    continue
    sortie: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    for coin, par_heure in valeurs.items():
        heures = np.array(sorted(par_heure), dtype=np.int64)
        sortie[coin] = (heures * 60, np.array([par_heure[h][0] for h in heures]),
                        np.round(np.array([par_heure[h][1] for h in heures]) * 1e4, 6))
    coins = sorted(sortie)
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_name("funding_horaire.tmp.npz")
    np.savez(tmp, cles=np.array(cles), coins=np.array(coins),
             **{f"{k}_{i}": sortie[c][j] for i, c in enumerate(coins) for j, k in enumerate(("h", "t", "p"))})
    tmp.replace(cache)
    return sortie


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Historique externe Hyperliquid en barres à la minute (PAPER, lecture seule).")
    p.add_argument("--maximum", type=int, default=None)
    args = p.parse_args(argv)
    debut = time.time()
    bilan = produire(RACINE, maximum=args.maximum, dire=lambda t: print(t, flush=True))
    print(f"Jours convertis : {bilan['nouveaux']} neufs, {bilan['deja_faits']} déjà faits ; {bilan['barres']:,} barres"
          .replace(",", " ") + (f" ; {bilan['arret']}" if bilan.get("arret") else ""), flush=True)
    if not bilan.get("arret"):
        print(regrouper_par_marche(RACINE, dire=lambda t: print(t, flush=True)), flush=True)
        print(f"Funding horaire : {len(funding_horaire(RACINE))} marchés", flush=True)
    print(f"Fini en {(time.time() - debut) / 60:.1f} min.", flush=True)
    return 3 if bilan.get("arret") else 0


if __name__ == "__main__":
    sys.exit(main())
