r"""MAGASIN DE BARRES A LA MINUTE (29/11/2026) -- premiere brique : le flux d'ordres. PAPER, lecture seule.

Constat de l'audit du 29/11 : 45,8 Go au coffre, dont 7,4 Go jamais lus et 32,4 Go de carnets reduits a un nombre par
coin. Chaque etude relisait le coffre a sa facon, lentement, jusqu'a deborder la memoire.

Ce magasin lit chaque shard du coffre UNE fois, en flux, et garde par (coin, minute) ce dont les etudes ont besoin.
Un fichier par shard, nomme par son SHA-256 : un shard deja traite n'est jamais relu, un shard nouveau s'ajoute seul.
Tout est DERIVE (reconstructible depuis le coffre) et vit sous ``runtime/research_lab/magasin_barres/`` ; rien n'est
ecrit dans le coffre. Familles branchees ici : ``trades_marche`` (flux d'ordres, jamais lue avant le 29/11).

Barre « flux » par (coin, minute) : volume acheteur et vendeur en USD (cote de l'agresseur), nombre de transactions,
dernier prix, plus grosse transaction.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from hl_observer.datasets.flux_compresse import cle_d_origine, ouvrir_lecture

ROOT = Path(__file__).resolve().parents[1]
#: 4/12/2026 : DANS LE COFFRE, déposé par le Certificateur seul (étape 3ter, ``tools/coffre_derives.py``) — demande de
#: Florent : « Toutes les données du dépôt doivent passer par le certificateur ». Avant : runtime/research_lab/magasin_barres.
MAGASIN = Path("runtime") / "coffre_certifie" / "derives" / "magasin_barres"
MINUTE_MS = 60_000
COLONNES_FLUX = ("achat_usd", "vente_usd", "n", "dernier_prix", "plus_gros_usd")
#: Ajoutees le 29/11 (soir) : quantites traitees de chaque cote, pour le prix moyen paye par les acheteurs et recu par
#: les vendeurs agressifs (mesure de ce que gagne ou perd l'ordre passif d'en face). Absentes des fichiers anciens.
COLONNES_QTE = ("achat_qte", "vente_qte")


def est_externe(shard: dict) -> bool:
    """Shard venu d'un jeu de donnees EXTERNE (IRONFLOW...) et non d'un enregistrement d'Alina. Regle du projet : une
    source externe se valide a part et ne se fait jamais passer pour un historique reellement recu."""
    nom = str(shard.get("shard") or "").lower()
    return "externe" in nom or "ironflow" in nom


def _shards(root: Path, famille: str, *, externes: bool = False) -> list[dict]:
    """Shards d'une famille : ceux ENREGISTRES par Alina (defaut) ou, sur demande explicite, les seuls externes.
    Les deux ne sont jamais melanges (defaut du 29/11 : 21 shards externes de transactions et 7 d'etats etaient lus
    comme s'ils etaient les notres)."""
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    return sorted((s for s in index.get("shards", []) if s.get("famille") == famille and est_externe(s) == externes),
                  key=lambda s: s["shard"])


def ranger_les_externes(root: Path) -> dict:
    """Deplace (sans rien effacer) vers ``<dossier>_externe`` les fichiers du magasin issus de shards externes."""
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    externes = {cle_d_origine(s) for s in index.get("shards", []) if est_externe(s)}
    bilan: dict = {}
    base = root / MAGASIN
    for dossier in sorted(d for d in base.iterdir() if d.is_dir() and not d.name.endswith("_externe")) if base.is_dir() else []:
        for f in sorted(dossier.glob("*.npz")):
            if f.stem in externes:
                cible = base / f"{dossier.name}_externe"
                cible.mkdir(parents=True, exist_ok=True)
                f.replace(cible / f.name)
                bilan[dossier.name] = bilan.get(dossier.name, 0) + 1
    return bilan


def barres_flux_d_un_shard(lignes) -> dict[str, np.ndarray]:
    """Lignes de transactions -> barres par (coin, minute). Une ligne sans prix, taille ou cote lisible est ecartee
    et COMPTEE (jamais devinee). Le cote est celui de l'agresseur : BUY = achat au prix vendeur."""
    import pandas as pd

    coins, minutes, usd, cote, prix, ts, qte = [], [], [], [], [], [], []
    rejets = 0
    for ligne in lignes:
        try:
            r = json.loads(ligne)
            c, t, p, s, a = r["coin"], int(r["exchange_ts_ms"]), float(r["price"]), float(r["size"]), r["aggressor_side"]
        except (ValueError, KeyError, TypeError):
            rejets += 1
            continue
        if a not in ("BUY", "SELL") or not (p > 0 and s > 0) or not isinstance(c, str):
            rejets += 1
            continue
        coins.append(c); minutes.append(t // MINUTE_MS); usd.append(p * s); cote.append(a == "BUY"); prix.append(p); ts.append(t); qte.append(s)
    if not coins:
        return {"coins": np.array([], dtype=str), "coin": np.array([], dtype=np.int32), "minute": np.array([], dtype=np.int64),
                **{k: np.array([], dtype=float) for k in COLONNES_FLUX + COLONNES_QTE}, "rejets": np.array([rejets])}
    d = pd.DataFrame({"coin": coins, "minute": minutes, "usd": usd, "achat": cote, "prix": prix, "ts": ts, "qte": qte}).sort_values("ts", kind="stable")
    d["achat_usd"] = np.where(d["achat"], d["usd"], 0.0)
    d["vente_usd"] = np.where(d["achat"], 0.0, d["usd"])
    d["achat_qte"] = np.where(d["achat"], d["qte"], 0.0)
    d["vente_qte"] = np.where(d["achat"], 0.0, d["qte"])
    g = d.groupby(["coin", "minute"], sort=True).agg(achat_usd=("achat_usd", "sum"), vente_usd=("vente_usd", "sum"), n=("usd", "size"),
                                                     dernier_prix=("prix", "last"), plus_gros_usd=("usd", "max"),
                                                     achat_qte=("achat_qte", "sum"), vente_qte=("vente_qte", "sum")).reset_index()
    noms, codes = np.unique(g["coin"].to_numpy(str), return_inverse=True)
    return {"coins": noms, "coin": codes.astype(np.int32), "minute": g["minute"].to_numpy(np.int64),
            **{k: g[k].to_numpy(float) for k in COLONNES_FLUX + COLONNES_QTE}, "rejets": np.array([rejets])}


def produire_flux(root: Path, *, memoire_min_go: float = 1.5, maximum: int | None = None) -> dict:
    """Traite les shards de ``trades_marche`` qui ne le sont pas encore. Incremental, en flux, un shard a la fois."""
    import psutil

    sortie = root / MAGASIN / "flux"
    sortie.mkdir(parents=True, exist_ok=True)
    bilan = {"shards": 0, "deja_faits": 0, "nouveaux": 0, "barres": 0, "rejets": 0, "debut": time.time()}
    for s in _shards(root, "trades_marche"):
        bilan["shards"] += 1
        cible = sortie / f"{cle_d_origine(s)}.npz"
        if cible.is_file() and COLONNES_QTE[0] in np.load(cible, allow_pickle=False).files:     # refait s'il manque les quantites
            bilan["deja_faits"] += 1
            continue
        if maximum is not None and bilan["nouveaux"] >= maximum:
            break
        if psutil.virtual_memory().available / 1e9 < memoire_min_go:
            bilan["arret"] = "memoire insuffisante : reprise au prochain passage (les collecteurs passent avant)"
            break
        with ouvrir_lecture(root / s["shard"], "rt", encoding="utf-8") as h:
            b = barres_flux_d_un_shard(h)
        tmp = cible.with_suffix(".tmp.npz")
        np.savez_compressed(tmp, **b)
        tmp.replace(cible)
        bilan["nouveaux"] += 1
        bilan["barres"] += int(b["minute"].size)
        bilan["rejets"] += int(b["rejets"][0])
    bilan["secondes"] = round(time.time() - bilan.pop("debut"))
    return bilan


def charger_flux(root: Path, *, pas_minutes: int = 1):
    """Toutes les barres du magasin, regroupees par (coin, pas de temps). Une minute a cheval sur deux shards est
    additionnee ; le dernier prix est celui du shard le plus recent. Renvoie un DataFrame trie."""
    import pandas as pd

    blocs = []
    for f in sorted((root / MAGASIN / "flux").glob("*.npz")):
        if f.name.endswith(".tmp.npz"):
            continue
        z = np.load(f, allow_pickle=False)
        if not z["minute"].size:
            continue
        blocs.append(pd.DataFrame({"coin": z["coins"][z["coin"]], "pas": z["minute"] // pas_minutes,
                                   **{k: z[k] for k in COLONNES_FLUX},
                                   **{k: (z[k] if k in z.files else np.full(z["minute"].size, np.nan)) for k in COLONNES_QTE}}))
    if not blocs:
        return pd.DataFrame(columns=["coin", "pas", *COLONNES_FLUX, *COLONNES_QTE])
    d = pd.concat(blocs, ignore_index=True)
    somme = lambda s: s.sum(min_count=1)                                    # noqa: E731 -- quantite inconnue reste inconnue
    return d.groupby(["coin", "pas"], sort=True).agg(achat_usd=("achat_usd", "sum"), vente_usd=("vente_usd", "sum"), n=("n", "sum"),
                                                     dernier_prix=("dernier_prix", "last"), plus_gros_usd=("plus_gros_usd", "max"),
                                                     achat_qte=("achat_qte", somme), vente_qte=("vente_qte", somme)).reset_index()


# --------------------------------------------------------------------------- carnets : famille ``bbo`` (24,5 Go)
#
# Audit du 29/11 : cette famille contient les meilleurs prix d'HYPERLIQUID mais aussi les cotations et les transactions
# de BINANCE pour une quarantaine de coins. Le labo n'en tirait qu'un demi-ecart median par coin et ignorait Binance.
# Barre « carnet » par (place, coin, minute) : dernier prix acheteur et vendeur de la minute et leur instant, ecart
# moyen, profondeur moyenne au meilleur prix, desequilibre moyen, nombre de mises a jour. Les transactions Binance
# deviennent des barres « flux » par (coin, minute). L'instant retenu est celui de NOTRE reception (meme horloge pour
# toutes les places) : c'est ce qu'un programme aurait reellement su a cet instant.

COLONNES_CARNET = ("bid_fin", "ask_fin", "ts_fin", "ecart_bps", "prof_achat_usd", "prof_vente_usd", "desequilibre", "n")


def _charger_json():
    try:
        import orjson

        return orjson.loads
    except ImportError:                                            # pragma: no cover - orjson est present dans tools/python
        return json.loads


def barres_carnet_d_un_shard(lignes) -> dict[str, np.ndarray]:
    """Lignes de cotations (et de transactions Binance) -> barres. Ligne illisible ou sans instant : ecartee et comptee."""
    import pandas as pd

    lire = _charger_json()
    q = {k: [] for k in ("place", "coin", "minute", "ts", "bid", "ask", "bsz", "asz")}
    tr = {k: [] for k in ("coin", "minute", "usd", "achat")}
    rejets = 0
    for ligne in lignes:
        try:
            r = lire(ligne)
            ts = r.get("ts_wall_ms") or r.get("received_at_ms") or r.get("recv_ms")
            coin = r["coin"]
            if not isinstance(ts, (int, float)) or not isinstance(coin, str):
                rejets += 1
                continue
            place = r.get("venue") or "HL"
            if place == "BIN_TRADE":
                px, sz, cote = float(r["px"]), float(r["sz"]), r.get("side")
                if cote not in ("BUY", "SELL") or not (px > 0 and sz > 0):
                    rejets += 1
                    continue
                tr["coin"].append(coin); tr["minute"].append(int(ts) // MINUTE_MS); tr["usd"].append(px * sz); tr["achat"].append(cote == "BUY")
                continue
            bid, ask = float(r["bid"]), float(r["ask"])
            if not (bid > 0 and ask >= bid):
                rejets += 1
                continue
            q["place"].append(place); q["coin"].append(coin); q["minute"].append(int(ts) // MINUTE_MS); q["ts"].append(int(ts))
            q["bid"].append(bid); q["ask"].append(ask); q["bsz"].append(float(r.get("bid_sz") or 0.0)); q["asz"].append(float(r.get("ask_sz") or 0.0))
        except (ValueError, KeyError, TypeError):
            rejets += 1
    sortie: dict[str, np.ndarray] = {"rejets": np.array([rejets])}
    if q["coin"]:
        d = pd.DataFrame(q).sort_values("ts", kind="stable")
        milieu = 0.5 * (d["bid"] + d["ask"])
        d["ecart"] = (d["ask"] - d["bid"]) / milieu * 1e4
        d["pa"], d["pv"] = d["bsz"] * d["bid"], d["asz"] * d["ask"]
        somme = (d["bsz"] + d["asz"]).replace(0.0, np.nan)
        d["des"] = (d["bsz"] - d["asz"]) / somme
        g = d.groupby(["place", "coin", "minute"], sort=True).agg(
            bid_fin=("bid", "last"), ask_fin=("ask", "last"), ts_fin=("ts", "last"), ecart_bps=("ecart", "mean"),
            prof_achat_usd=("pa", "mean"), prof_vente_usd=("pv", "mean"), desequilibre=("des", "mean"), n=("bid", "size")).reset_index()
        places, cp = np.unique(g["place"].to_numpy(str), return_inverse=True)
        coins, cc = np.unique(g["coin"].to_numpy(str), return_inverse=True)
        sortie.update({"q_places": places, "q_coins": coins, "q_place": cp.astype(np.int16), "q_coin": cc.astype(np.int32),
                       "q_minute": g["minute"].to_numpy(np.int64), **{f"q_{k}": g[k].to_numpy(float) for k in COLONNES_CARNET}})
    if tr["coin"]:
        d = pd.DataFrame(tr)
        d["a"], d["v"] = np.where(d["achat"], d["usd"], 0.0), np.where(d["achat"], 0.0, d["usd"])
        g = d.groupby(["coin", "minute"], sort=True).agg(achat_usd=("a", "sum"), vente_usd=("v", "sum"), n=("usd", "size")).reset_index()
        coins, cc = np.unique(g["coin"].to_numpy(str), return_inverse=True)
        sortie.update({"t_coins": coins, "t_coin": cc.astype(np.int32), "t_minute": g["minute"].to_numpy(np.int64),
                       "t_achat_usd": g["achat_usd"].to_numpy(float), "t_vente_usd": g["vente_usd"].to_numpy(float),
                       "t_n": g["n"].to_numpy(float)})
    return sortie


def produire_carnet(root: Path, *, famille: str = "bbo", memoire_min_go: float = 1.5, maximum: int | None = None,
                    recents_d_abord: bool = True) -> dict:
    """Traite les shards de carnets non encore faits (les plus recents d'abord : une etude peut commencer avant la fin)."""
    import psutil

    sortie = root / MAGASIN / f"carnet_{famille}"
    sortie.mkdir(parents=True, exist_ok=True)
    bilan = {"shards": 0, "deja_faits": 0, "nouveaux": 0, "barres": 0, "rejets": 0, "debut": time.time()}
    shards = _shards(root, famille)
    for s in (reversed(shards) if recents_d_abord else shards):
        bilan["shards"] += 1
        cible = sortie / f"{cle_d_origine(s)}.npz"
        if cible.is_file():
            bilan["deja_faits"] += 1
            continue
        if maximum is not None and bilan["nouveaux"] >= maximum:
            break
        if psutil.virtual_memory().available / 1e9 < memoire_min_go:
            bilan["arret"] = "memoire insuffisante : reprise au prochain passage (les collecteurs passent avant)"
            break
        with ouvrir_lecture(root / s["shard"], "rb") as h:
            b = barres_carnet_d_un_shard(h)
        tmp = cible.with_suffix(".tmp.npz")
        np.savez_compressed(tmp, **b)
        tmp.replace(cible)
        bilan["nouveaux"] += 1
        bilan["barres"] += int(b["q_minute"].size) if "q_minute" in b else 0
        bilan["rejets"] += int(b["rejets"][0])
    bilan["secondes"] = round(time.time() - bilan.pop("debut"))
    return bilan


def charger_carnet(root: Path, *, famille: str = "bbo", places: tuple[str, ...] | None = None):
    """Barres « carnet » de tous les shards traites. Une minute vue dans plusieurs shards garde la cotation la plus
    recente ; l'ecart, la profondeur et le desequilibre sont moyennes en ponderant par le nombre de mises a jour.
    Les noms (place, coin) voyagent en codes entiers jusqu'au bout : 6,4 millions de barres tiennent en ~0,6 Go."""
    import pandas as pd

    fichiers = [f for f in sorted((root / MAGASIN / f"carnet_{famille}").glob("*.npz")) if not f.name.endswith(".tmp.npz")]
    noms_places, noms_coins = set(), set()
    for f in fichiers:
        z = np.load(f, allow_pickle=False)
        if "q_minute" in z.files:
            noms_places.update(z["q_places"].tolist())
            noms_coins.update(z["q_coins"].tolist())
    g_places, g_coins = np.array(sorted(noms_places)), np.array(sorted(noms_coins))
    blocs = []
    for f in fichiers:
        z = np.load(f, allow_pickle=False)
        if "q_minute" not in z.files or not z["q_minute"].size:
            continue
        d = pd.DataFrame({"place": np.searchsorted(g_places, z["q_places"])[z["q_place"]].astype(np.int16),
                          "coin": np.searchsorted(g_coins, z["q_coins"])[z["q_coin"]].astype(np.int32), "minute": z["q_minute"],
                          **{k: z[f"q_{k}"] for k in COLONNES_CARNET}})
        if places is not None:
            d = d[np.isin(g_places[d["place"].to_numpy()], places)]
        blocs.append(d)
    if not blocs:
        return pd.DataFrame(columns=["place", "coin", "minute", *COLONNES_CARNET])
    d = pd.concat(blocs, ignore_index=True).sort_values("ts_fin", kind="stable")
    del blocs
    for k in ("ecart_bps", "prof_achat_usd", "prof_vente_usd", "desequilibre"):
        d[k] = d[k] * d["n"]
    somme = lambda s: s.sum(min_count=1)                                    # noqa: E731 -- tout inconnu reste inconnu
    g = d.groupby(["place", "coin", "minute"], sort=True).agg(
        bid_fin=("bid_fin", "last"), ask_fin=("ask_fin", "last"), ts_fin=("ts_fin", "last"), ecart_bps=("ecart_bps", somme),
        prof_achat_usd=("prof_achat_usd", somme), prof_vente_usd=("prof_vente_usd", somme), desequilibre=("desequilibre", somme),
        n=("n", "sum")).reset_index()
    for k in ("ecart_bps", "prof_achat_usd", "prof_vente_usd", "desequilibre"):
        g[k] = g[k] / g["n"]
    g["place"], g["coin"] = g_places[g["place"].to_numpy()], g_coins[g["coin"].to_numpy()]
    return g


# --------------------------------------------------------------------------- cotations a la SECONDE : ``micro_bbo``
#
# 24 coins liquides, chaque changement du meilleur prix (19 jours, 4,7 Go). On garde la DERNIERE cotation de chaque
# seconde : assez fin pour simuler une entree et une sortie aux vrais prix acheteur et vendeur a quelques secondes pres.

def secondes_d_un_shard(lignes) -> dict[str, np.ndarray]:
    """Derniere cotation de chaque (coin, seconde), a l'instant de NOTRE reception. Ligne illisible ou prix
    incoherents (vendeur sous acheteur) : ecartee et comptee."""
    import pandas as pd

    lire = _charger_json()
    coin, ts, bid, ask = [], [], [], []
    rejets = 0
    for ligne in lignes:
        try:
            r = lire(ligne)
            t, c, b, a = r.get("ts_wall_ms") or r.get("received_at_ms"), r["coin"], float(r["bid"]), float(r["ask"])
            if not isinstance(t, (int, float)) or not isinstance(c, str) or not (b > 0 and a >= b):
                rejets += 1
                continue
            coin.append(c); ts.append(int(t)); bid.append(b); ask.append(a)
        except (ValueError, KeyError, TypeError):
            rejets += 1
    if not coin:
        return {"rejets": np.array([rejets])}
    d = pd.DataFrame({"coin": coin, "ts": ts, "bid": bid, "ask": ask}).sort_values("ts", kind="stable")
    d["seconde"] = d["ts"] // 1000
    g = d.groupby(["coin", "seconde"], sort=True).last().reset_index()
    coins, cc = np.unique(g["coin"].to_numpy(str), return_inverse=True)
    return {"rejets": np.array([rejets]), "coins": coins, "coin": cc.astype(np.int16), "seconde": g["seconde"].to_numpy(np.int64),
            "bid": g["bid"].to_numpy(float), "ask": g["ask"].to_numpy(float)}


def produire_secondes(root: Path, *, famille: str = "micro_bbo", memoire_min_go: float = 1.5, maximum: int | None = None) -> dict:
    import psutil

    sortie = root / MAGASIN / f"seconde_{famille}"
    sortie.mkdir(parents=True, exist_ok=True)
    bilan = {"shards": 0, "deja_faits": 0, "nouveaux": 0, "barres": 0, "rejets": 0, "debut": time.time()}
    for s in _shards(root, famille):
        bilan["shards"] += 1
        cible = sortie / f"{cle_d_origine(s)}.npz"
        if cible.is_file():
            bilan["deja_faits"] += 1
            continue
        if maximum is not None and bilan["nouveaux"] >= maximum:
            break
        if psutil.virtual_memory().available / 1e9 < memoire_min_go:
            bilan["arret"] = "memoire insuffisante : reprise au prochain passage (les collecteurs passent avant)"
            break
        with ouvrir_lecture(root / s["shard"], "rb") as h:
            b = secondes_d_un_shard(h)
        tmp = cible.with_suffix(".tmp.npz")
        np.savez_compressed(tmp, **b)
        tmp.replace(cible)
        bilan["nouveaux"] += 1
        bilan["barres"] += int(b["seconde"].size) if "seconde" in b else 0
        bilan["rejets"] += int(b["rejets"][0])
    bilan["secondes"] = round(time.time() - bilan.pop("debut"))
    return bilan


def charger_secondes(root: Path, *, famille: str = "micro_bbo", coins: tuple[str, ...] | None = None) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Par coin : (secondes triees sans doublon, acheteur, vendeur). Une seconde vue dans plusieurs shards garde la
    cotation du shard lu en dernier (les shards se recouvrent rarement)."""
    par_coin: dict[str, list] = {}
    for f in sorted((root / MAGASIN / f"seconde_{famille}").glob("*.npz")):
        if f.name.endswith(".tmp.npz"):
            continue
        z = np.load(f, allow_pickle=False)
        if "seconde" not in z.files or not z["seconde"].size:
            continue
        for k, nom in enumerate(z["coins"]):
            if coins is not None and nom not in coins:
                continue
            m = z["coin"] == k
            par_coin.setdefault(str(nom), []).append((z["seconde"][m], z["bid"][m], z["ask"][m]))
    sortie = {}
    for nom, blocs in par_coin.items():
        s, b, a = (np.concatenate([x[i] for x in blocs]) for i in range(3))
        ordre = np.argsort(s, kind="stable")
        s, b, a = s[ordre], b[ordre], a[ordre]
        dernier = np.concatenate([s[1:] != s[:-1], [True]])
        sortie[nom] = (s[dernier], b[dernier], a[dernier])
    return sortie


def cotation_a(secondes: np.ndarray, bid: np.ndarray, ask: np.ndarray, t_s: np.ndarray, perimee_s: int = 30) -> tuple[np.ndarray, np.ndarray]:
    """Derniere cotation connue a l'instant ``t_s`` (secondes) ou avant ; NaN si elle a plus de ``perimee_s`` secondes."""
    i = np.searchsorted(secondes, t_s, "right") - 1
    ok = i >= 0
    i = np.maximum(i, 0)
    ok &= t_s - secondes[i] <= perimee_s
    return np.where(ok, bid[i], np.nan), np.where(ok, ask[i], np.nan)


# --------------------------------------------------------------------------- etats : dernier releve par (coin, minute)
#
# Familles « etat du marche » jamais lues par le labo avant l'audit du 29/11 : ``asset_ctx`` (interet ouvert, prime,
# funding prevu, 237 jours), ``venue_dispersion`` (ecart de prix et de funding avec Binance). On garde le DERNIER releve
# de chaque minute et son instant ; le chargeur ramene ensuite au pas voulu (dernier releve connu de chaque periode).

ETATS = {"asset_ctx": ("oi", "funding", "mark", "oracle", "premium_bps", "vol24h", "impact_bid", "impact_ask"),
         "venue_dispersion": ("hl_bps_h", "bin_bps_h", "hl_px", "bin_px", "ecart_prix_bps")}
#: Sources EXTERNES (jamais melangees aux notres) : champs propres au jeu de donnees, dossier ``etat_<famille>_externe``.
ETATS_EXTERNES = {"asset_ctx": ("open_interest", "open_interest_usd", "mark", "oracle")}


def etats_d_un_shard(lignes, champs: tuple[str, ...]) -> dict[str, np.ndarray]:
    """Dernier releve de chaque (coin, minute) : pour chaque champ, sa derniere valeur LISIBLE de la minute (un champ
    absent ne devient jamais un zero ; s'il manque toute la minute il vaut NaN). Une ligne sans coin ni instant est
    ecartee et comptee."""
    import pandas as pd

    lire = _charger_json()
    col: dict[str, list] = {"coin": [], "ts": [], **{c: [] for c in champs}}
    rejets = 0
    for ligne in lignes:
        try:
            r = lire(ligne)
            ts, coin = r.get("ts_ms"), r.get("coin")
            if not isinstance(ts, (int, float)) or not isinstance(coin, str):
                rejets += 1
                continue
            col["coin"].append(coin)
            col["ts"].append(int(ts))
            for c in champs:
                v = r.get(c)
                col[c].append(float(v) if isinstance(v, (int, float)) else np.nan)
        except (ValueError, TypeError):
            rejets += 1
    if not col["coin"]:
        return {"rejets": np.array([rejets])}
    d = pd.DataFrame(col).sort_values("ts", kind="stable")
    d["minute"] = d["ts"] // MINUTE_MS
    g = d.groupby(["coin", "minute"], sort=True).last().reset_index()
    coins, cc = np.unique(g["coin"].to_numpy(str), return_inverse=True)
    return {"rejets": np.array([rejets]), "coins": coins, "coin": cc.astype(np.int32), "minute": g["minute"].to_numpy(np.int64),
            "ts": g["ts"].to_numpy(np.int64), **{c: g[c].to_numpy(float) for c in champs}}


def _dossier_etats(root: Path, famille: str, externes: bool) -> Path:
    return root / MAGASIN / (f"etat_{famille}_externe" if externes else f"etat_{famille}")


def produire_etats(root: Path, famille: str, *, externes: bool = False, memoire_min_go: float = 1.5, maximum: int | None = None) -> dict:
    import psutil

    champs = (ETATS_EXTERNES if externes else ETATS)[famille]
    sortie = _dossier_etats(root, famille, externes)
    sortie.mkdir(parents=True, exist_ok=True)
    bilan = {"shards": 0, "deja_faits": 0, "nouveaux": 0, "barres": 0, "rejets": 0, "externes": externes, "debut": time.time()}
    for s in _shards(root, famille, externes=externes):
        bilan["shards"] += 1
        cible = sortie / f"{cle_d_origine(s)}.npz"
        if cible.is_file() and champs[0] in np.load(cible, allow_pickle=False).files:       # refait s'il manque les champs attendus
            bilan["deja_faits"] += 1
            continue
        if maximum is not None and bilan["nouveaux"] >= maximum:
            break
        if psutil.virtual_memory().available / 1e9 < memoire_min_go:
            bilan["arret"] = "memoire insuffisante : reprise au prochain passage (les collecteurs passent avant)"
            break
        with ouvrir_lecture(root / s["shard"], "rb") as h:
            b = etats_d_un_shard(h, champs)
        tmp = cible.with_suffix(".tmp.npz")
        np.savez_compressed(tmp, **b)
        tmp.replace(cible)
        bilan["nouveaux"] += 1
        bilan["barres"] += int(b["minute"].size) if "minute" in b else 0
        bilan["rejets"] += int(b["rejets"][0])
    bilan["secondes"] = round(time.time() - bilan.pop("debut"))
    return bilan


def charger_etats(root: Path, famille: str, pas_minutes: int = 60, *, externes: bool = False):
    """Dernier releve connu de chaque (coin, periode de ``pas_minutes``), tous shards confondus. Colonnes : coin,
    periode (indice de la periode depuis 1970), ts (instant du releve retenu), puis les champs de la famille (pour
    chaque champ : sa derniere valeur LISIBLE de la periode). Chaque shard est reduit avant d'etre empile : la memoire
    reste proportionnelle au resultat, pas aux 6,6 millions de releves."""
    import pandas as pd

    champs = (ETATS_EXTERNES if externes else ETATS)[famille]
    blocs = []
    for f in sorted(_dossier_etats(root, famille, externes).glob("*.npz")):
        if f.name.endswith(".tmp.npz"):
            continue
        z = np.load(f, allow_pickle=False)
        if "minute" not in z.files or not z["minute"].size or champs[0] not in z.files:
            continue
        d = pd.DataFrame({"coin": pd.Categorical.from_codes(z["coin"], categories=z["coins"]).astype(str), "periode": z["minute"] // pas_minutes,
                          "ts": z["ts"], **{c: z[c] for c in champs}}).sort_values("ts", kind="stable")
        blocs.append(d.groupby(["coin", "periode"], sort=False).last().reset_index())
    if not blocs:
        return pd.DataFrame(columns=["coin", "periode", "ts", *champs])
    d = pd.concat(blocs, ignore_index=True).sort_values("ts", kind="stable")
    return d.groupby(["coin", "periode"], sort=True).last().reset_index()


# --------------------------------------------------------------------------- evenements (« Labo » 4, 10, 11, 12 ; 30/11)
#
# Quatre familles qui ne sont pas des series par coin et par minute mais des EVENEMENTS : une table par famille, une ligne
# par evenement, un fichier parquet par shard (reprise : un shard deja range n'est jamais relu). Aucun champ absent ne
# devient zero : il reste vide (NaN).

def _f(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else float("nan")


def _profondeur(niveaux) -> float:
    try:
        return float(sum(float(px) * float(sz) for px, sz in niveaux))
    except (TypeError, ValueError):
        return float("nan")


def _carnet_signal(r: dict) -> list[dict]:
    """book_l2 (carnet a 5 niveaux au moment de chaque signal de leader) -> profondeur en dollars de chaque cote."""
    if not isinstance(r.get("coin"), str):
        return []
    return [{"coin": r["coin"], "vault": str(r.get("vault") or ""), "ts": _f(r.get("exchange_ts_ms") or r.get("received_at_ms")),
             "signal_ts": _f(r.get("signal_ts_ms")), "action": str(r.get("signal_action") or ""), "direction": _f(r.get("direction")),
             "bid": _f(r.get("bid")), "ask": _f(r.get("ask")), "prof_achat_usd": _profondeur(r.get("bids5") or []),
             "prof_vente_usd": _profondeur(r.get("asks5") or []), "capacite_usd": _f(r.get("capacity_usd"))}]


def _ordres_leaders(r: dict) -> list[dict]:
    """leader_orders (photo des ordres en attente d'un vault) -> une ligne par (vault, coin) : dollars a l'achat, a la vente."""
    par_coin = r.get("notionnel_par_coin")
    if not isinstance(par_coin, dict):
        return []
    return [{"vault": str(r.get("vault") or ""), "ts": _f(r.get("ts_ms")), "coin": str(c), "achat_usd": _f((v or {}).get("B")),
             "vente_usd": _f((v or {}).get("A")), "ordres_du_vault": _f(r.get("n_orders"))} for c, v in par_coin.items()]


def _positions_vaults(r: dict) -> list[dict]:
    """snapshot (photo d'un vault) -> une ligne par position, avec l'etat du vault entier."""
    positions = r.get("positions")
    if not isinstance(positions, list):
        return []
    base = {"vault": str(r.get("vault") or ""), "ts": _f(r.get("ts_ms")), "nav_usd": _f(r.get("nav_usd")),
            "levier_vault": _f(r.get("levier")), "drawdown_pct": _f(r.get("drawdown_pct"))}
    return [{**base, "coin": str(x.get("coin")), "szi": _f(x.get("szi")), "prix_entree": _f(x.get("entryPx")),
             "levier_position": _f(x.get("levier")), "pnl_latent_usd": _f(x.get("uPnl"))} for x in positions if isinstance(x, dict)]


def _mouvements_vaults(r: dict) -> list[dict]:
    """vault_ledger -> depots, retraits et transferts ; montant vide quand il est inconnu (jamais un zero suppose)."""
    if not r.get("vault"):
        return []
    return [{"vault": str(r["vault"]), "ts": _f(r.get("ts_ms")), "type": str(r.get("type") or ""), "hash": str(r.get("hash") or ""),
             "delta_usd": _f(r.get("delta_usd")) if r.get("montant_connu", True) else float("nan"),
             "retrait": bool(r.get("est_retrait"))}]


TAILLE_PAQUET = 100_000

#: brique -> (famille du coffre, extracteur)
EVENEMENTS = {"carnet_signal": ("book_l2", _carnet_signal), "ordres_leaders": ("leader_orders", _ordres_leaders),
              "positions_vaults": ("snapshot", _positions_vaults), "mouvements_vaults": ("vault_ledger", _mouvements_vaults)}


def produire_evenements(root: Path, brique: str, *, memoire_min_go: float = 1.5, maximum: int | None = None) -> dict:
    import pandas as pd
    import psutil

    famille, extraire = EVENEMENTS[brique]
    lire = _charger_json()
    sortie = root / MAGASIN / f"evenements_{brique}"
    sortie.mkdir(parents=True, exist_ok=True)
    bilan = {"shards": 0, "deja_faits": 0, "nouveaux": 0, "lignes": 0, "rejets": 0, "debut": time.time()}
    for s in _shards(root, famille):
        bilan["shards"] += 1
        cible = sortie / f"{cle_d_origine(s)}.parquet"
        if cible.is_file():
            bilan["deja_faits"] += 1
            continue
        if maximum is not None and bilan["nouveaux"] >= maximum:
            break
        if psutil.virtual_memory().available / 1e9 < memoire_min_go:
            bilan["arret"] = "memoire insuffisante : reprise au prochain passage (les collecteurs passent avant)"
            break
        # 30/11 : ecriture PAR PAQUETS (un shard de carnets peut faire des millions de lignes : tout garder en memoire avant
        # d'ecrire avait atteint 8 Go) et controle de la memoire a chaque paquet ; un shard interrompu ne laisse rien.
        import pyarrow as pa
        import pyarrow.parquet as pq

        tmp = cible.with_name(cible.stem + ".tmp.parquet")
        ecrivain, schema, paquet, n_shard, interrompu = None, None, [], 0, False

        def vider():
            nonlocal ecrivain, schema, paquet
            if not paquet:
                return
            table = pa.Table.from_pandas(pd.DataFrame(paquet), preserve_index=False)
            if ecrivain is None:
                schema = table.schema
                ecrivain = pq.ParquetWriter(tmp, schema)
            ecrivain.write_table(table.cast(schema))
            paquet = []

        with ouvrir_lecture(root / s["shard"], "rb") as h:
            for brut in h:
                try:
                    r = lire(brut)
                except ValueError:
                    bilan["rejets"] += 1
                    continue
                if not isinstance(r, dict):
                    bilan["rejets"] += 1
                    continue
                nouvelles = extraire(r)
                paquet.extend(nouvelles)
                n_shard += len(nouvelles)
                if len(paquet) >= TAILLE_PAQUET:
                    vider()
                    if psutil.virtual_memory().available / 1e9 < memoire_min_go:
                        interrompu = True
                        break
        if not interrompu:
            vider()
        if ecrivain is not None:
            ecrivain.close()
        if interrompu:
            tmp.unlink(missing_ok=True)
            bilan["arret"] = "memoire insuffisante en cours de shard : rien d'ecrit pour ce shard, reprise au prochain passage"
            break
        if ecrivain is None:
            pd.DataFrame().to_parquet(tmp, index=False)
        tmp.replace(cible)
        bilan["nouveaux"] += 1
        bilan["lignes"] += n_shard
    bilan["secondes"] = round(time.time() - bilan.pop("debut"))
    return bilan


def charger_evenements(root: Path, brique: str, colonnes: list[str] | None = None):
    """Toutes les lignes d'une brique, triees par instant ; les doublons exacts (meme evenement range deux fois par deux
    shards qui se recouvrent) sont retires."""
    import pandas as pd

    blocs = [pd.read_parquet(f, columns=colonnes) for f in sorted((root / MAGASIN / f"evenements_{brique}").glob("*.parquet"))
             if not f.name.endswith(".tmp.parquet")]
    blocs = [b for b in blocs if len(b)]
    if not blocs:
        return pd.DataFrame(columns=colonnes or [])
    return pd.concat(blocs, ignore_index=True).drop_duplicates().sort_values("ts", kind="stable").reset_index(drop=True)


# --------------------------------------------------------------------------- qui lit quoi : couverture du coffre
#
# « Labo » 14 et 45 : chaque famille du coffre doit alimenter quelque chose, ou etre nommee comme non lue avec sa raison.
# Une famille absente de ce registre ressort « INCONNUE » : une nouvelle collecte ne peut pas rester ignoree en silence.

LECTEURS = {
    "bbo": "magasin carnet_bbo (Hyperliquid et Binance, a la minute)",
    "micro_bbo": "magasin seconde_micro_bbo (24 coins, a la seconde) -> depassements, poussee des leaders",
    "trades_marche": "magasin flux (dollars et quantites par cote, a la minute) -> flux d'ordres, ordres passifs",
    "asset_ctx": "magasin etat_asset_ctx (interet ouvert, prime, prix d'impact) -> couts par coin, prime, interet ouvert",
    "venue_dispersion": "magasin etat_venue_dispersion (prix et funding Hyperliquid / Binance) -> ecart avec Binance",
    "candle": "laboratoire des facteurs (1 j, 4 h, 1 h) et etudes de copie (5 min)",
    "candle_comptant": "portage couvert : jambe comptant (bougies 1 h des paires @N, rattrapees par le Certificateur)",
    "trades_comptant": "portage couvert : jambe comptant (transactions en direct, collecteur de marche --comptant)",
    "bbo_comptant": "portage couvert : jambe comptant (cotations en direct, collecteur de marche --comptant)",
    "funding_history": "laboratoire des facteurs, portage, pistes de funding",
    "fills_forward": "moteur de decouverte (table des decisions des leaders)",
    "fills_backfill": "moteur de decouverte (table des decisions des leaders)",
    "vault_portfolio": "regle de selection des vaults, pistes sur les vaults, HLP",
    "snapshot": "pistes_copie_contexte + magasin evenements_positions_vaults (positions, levier, prix d'entree)",
    "liquidation": "pistes_liquidations (rafales de liquidations)",
    "overshoot": "pistes_liquidations -- ATTENTION : prix releves en retard, ne jamais y mesurer un retour sans les vraies cotations",
    "leader_orders": "etude des ordres en attente (labo, 24/11) + magasin evenements_ordres_leaders (dollars par coin et par cote)",
    "explorer_tx": "collecter_twap (adresses utilisant des TWAP)",
    "book_l2": "magasin evenements_carnet_signal (profondeur a 5 niveaux au moment de chaque signal) + demi-ecart median par coin",
    "micro_l2": "PAS ENCORE LU : profondeur a la seconde (24 coins) ; aucune piste ne la demande aujourd'hui",
    "micro_trades": "PAS ENCORE LU : memes coins que trades_marche, a la seconde ; aucun usage aujourd'hui",
    "allmids": "PAS ENCORE LU : prix milieu par sondage (en retard sur le carnet, voir overshoot)",
    "venue_book": "PAS ENCORE LU : les cotations Binance de bbo, plus fines, sont deja dans carnet_bbo",
    "position": "PAS ENCORE LU : positions des leaders (snapshot couvre deja levier et perte)",
    "vault_ledger": "magasin evenements_mouvements_vaults (depots, retraits ; montant vide s'il est inconnu)",
}


def couverture_du_coffre(root: Path) -> dict:
    """Par famille : shards, Go, jours, shards externes, et ce qui la lit. Les familles non lues sont listees a part."""
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    familles: dict[str, dict] = {}
    for s in index.get("shards", []):
        f = familles.setdefault(str(s.get("famille")), {"shards": 0, "octets": 0, "externes": 0, "jours": set()})
        f["shards"] += 1
        f["octets"] += int(s.get("octets") or 0)
        f["externes"] += int(est_externe(s))
        if not est_externe(s):
            f["jours"].update(s.get("jours") or [])
    lignes = {}
    for nom, f in sorted(familles.items(), key=lambda kv: -kv[1]["octets"]):
        jours = sorted(f["jours"])
        lignes[nom] = {"shards": f["shards"], "go": round(f["octets"] / 1e9, 2), "shards_externes": f["externes"],
                       "nos_jours": len(jours), "du": jours[0] if jours else None, "au": jours[-1] if jours else None,
                       "lu_par": LECTEURS.get(nom, "INCONNUE : famille absente du registre des lecteurs")}
    non_lues = [n for n, l in lignes.items() if l["lu_par"].startswith(("PAS ENCORE LU", "INCONNUE"))]
    total = sum(l["go"] for l in lignes.values())
    return {"familles": lignes, "non_lues": non_lues, "go_total": round(total, 2),
            "go_non_lus": round(sum(lignes[n]["go"] for n in non_lues), 2), "calcule_a": time.time()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--max", type=int, default=None, help="nombre maximal de shards nouveaux a traiter")
    ap.add_argument("--carnet", default=None, help="famille de carnets a traiter (bbo, micro_bbo) au lieu du flux d'ordres")
    ap.add_argument("--secondes", action="store_true", help="cotations a la seconde depuis micro_bbo")
    ap.add_argument("--etats", default=None, help="famille d'etats a traiter (asset_ctx, venue_dispersion)")
    ap.add_argument("--externes", action="store_true", help="avec --etats : traite les seuls shards EXTERNES, dans un dossier a part")
    ap.add_argument("--couverture", action="store_true", help="qui lit quoi dans le coffre (rapport COUVERTURE_DU_COFFRE.json)")
    ap.add_argument("--evenements", default=None, help="brique d'evenements a construire (carnet_signal, ordres_leaders, positions_vaults, mouvements_vaults)")
    ap.add_argument("--ranger-externes", action="store_true", help="deplace vers *_externe les fichiers issus de shards externes")
    a = ap.parse_args(argv)
    if a.couverture:
        c = couverture_du_coffre(Path(a.root))
        cible = Path(a.root) / MAGASIN / "COUVERTURE_DU_COFFRE.json"
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
        for nom, l in c["familles"].items():
            print(f"{nom:18s} {l['go']:6.2f} Go  {l['nos_jours']:4d} j  ext {l['shards_externes']:2d}  {l['lu_par'][:110]}")
        print(f"non lues : {c['non_lues']} = {c['go_non_lus']} Go sur {c['go_total']}")
        return 0
    if a.secondes:
        print(json.dumps(produire_secondes(Path(a.root), maximum=a.max), ensure_ascii=False))
        return 0
    if a.ranger_externes:
        print(json.dumps(ranger_les_externes(Path(a.root)), ensure_ascii=False))
        return 0
    if a.etats:
        print(json.dumps(produire_etats(Path(a.root), a.etats, externes=a.externes, maximum=a.max), ensure_ascii=False))
        return 0
    if a.evenements:
        print(json.dumps(produire_evenements(Path(a.root), a.evenements, maximum=a.max), ensure_ascii=False))
        return 0
    if a.carnet:
        print(json.dumps(produire_carnet(Path(a.root), famille=a.carnet, maximum=a.max), ensure_ascii=False))
        return 0
    print(json.dumps(produire_flux(Path(a.root), maximum=a.max), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
