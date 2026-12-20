"""Fills SQD et trades CryptoHFTData SYNTHÉTIQUES pour `test_fills_rapides_identiques.py`.

Écrit par Grok Bot le 15/12/2026 (tâches A et B), relu et repris tel quel par Claude Code : aucune donnée réelle,
graine fixe. Texte d'origine :

Données SYNTHÉTIQUES (aucune donnée réelle) au schéma SQD exact, avec les cas limites, et des tables de trades
au format CryptoHFTData (trade_id, event_time, received_time, symbol). Graine fixe : tout est reproductible."""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

JOUR = "2026-11-25"
DEBUT_JOUR_MS = 1_795_564_800_000          # 2026-11-25T00:00:00Z
HEURE_MS = 3_600_000
D = pa.decimal128(38, 18)
TS = pa.timestamp("ms", tz="UTC")
SCHEMA = pa.schema([
    ("block_number", pa.int64()), ("block_time", TS), ("fillIndex", pa.int64()), ("user", pa.string()),
    ("coin", pa.string()), ("px", D), ("sz", D), ("side", pa.string()), ("time", TS), ("startPosition", D),
    ("dir", pa.string()), ("closedPnl", D), ("hash", pa.string()), ("oid", pa.uint64()), ("crossed", pa.bool_()),
    ("fee", D), ("builderFee", D), ("tid", pa.uint64()), ("cloid", pa.string()), ("feeToken", pa.string()),
    ("builder", pa.string()), ("twapId", pa.uint64()),
])
VAULTS = ["0xdfc24b077bc1425ad1dea75bcb6f8158e10df303", "0x1e37a337ed460039d1b15bd3bc489de789768d5e",
          "0xb0a55f13d22f66e6d495ac98113841b2326e9540", "0x31ca8395cf837de08b24da3f660e77761dfb974b"]
AUTRES = [f"0x{i:040x}" for i in range(1, 40)]
COINS = ["BTC", "ETH", "SOL", "HYPE", "kPEPE", "kBONK", "xyz:TSLA", "@107", "DOGE", "AVAX", "ARB", "SUI", "WIF",
         "TRUMP", "FARTCOIN", " ETH", "", None]
POIDS_COINS = [30, 20, 10, 8, 3, 2, 2, 2, 4, 3, 3, 3, 2, 2, 2, 0.05, 0.05, 0.05]


def _dec(r: random.Random, positif: bool = True) -> str | None:
    tirage = r.random()
    if tirage < 0.003:
        return None
    if tirage < 0.006:
        return "0"
    if tirage < 0.008:
        return "-" + str(r.randint(1, 10**6))
    echelle = r.choice([0, 1, 2, 4, 6, 8, 18])
    m = r.choice([r.randint(1, 9), r.randint(1, 10**8), r.randint(1, 10**19)])
    s = str(m).rjust(echelle + 1, "0")
    v = s[:-echelle] + "." + s[-echelle:] if echelle else s
    if len(v.split(".")[0]) > 20:
        v = "9" * 20 + ("." + "1" * 18)
    return v if positif or r.random() < 0.5 else "-" + v


def ecrire_jour(racine: Path, n: int, graine: int = 7) -> dict:
    """Écrit le parquet SQD du jour (24 groupes de lignes, trié par instant) et son MANIFESTE. Rend un résumé."""
    r = random.Random(graine)
    temps = sorted(DEBUT_JOUR_MS + r.randrange(86_400_000) for _ in range(n))
    for k in range(0, n, max(1, n // 50)):          # des fills pile au bord des heures et des fenêtres
        temps[k] = (temps[k] // HEURE_MS) * HEURE_MS + r.choice([0, HEURE_MS - 1, HEURE_MS - 60_000, HEURE_MS - 59_999])
    temps.sort()
    col = {c.name: [] for c in SCHEMA}
    for i, t in enumerate(temps):
        u = r.random()
        user = (r.choice(VAULTS).upper().replace("0X", "0x") if u < 0.2 else r.choice(VAULTS)) if u < 0.85 else \
            (r.choice(AUTRES) if u < 0.999 else None)
        col["block_number"].append(800_000_000 + t // 70 if r.random() > 0.001 else None)
        col["block_time"].append(t - r.randint(0, 900))
        col["fillIndex"].append(r.randint(0, 500))
        col["user"].append(user)
        col["coin"].append(r.choices(COINS, POIDS_COINS)[0])
        col["px"].append(_dec(r))
        col["sz"].append(_dec(r))
        col["side"].append(r.choices(["A", "B", "X", None], [49, 49, 1, 1])[0])
        col["time"].append(t if r.random() > 0.0005 else None)
        col["startPosition"].append(_dec(r, positif=False))
        col["dir"].append(r.choices(["Open Long", "Close Short", "", "  ", None], [50, 48, 1, 0.5, 0.5])[0])
        col["closedPnl"].append(_dec(r, positif=False))
        col["hash"].append(f"0x{r.getrandbits(256):064x}")
        col["oid"].append(r.getrandbits(40))
        col["crossed"].append(r.choice([True, False]) if r.random() > 0.001 else None)
        col["fee"].append(_dec(r, positif=False))
        col["builderFee"].append(_dec(r) if r.random() < 0.1 else None)
        tid = r.getrandbits(50)
        tir = r.random()
        if tir < 0.001:
            tid = None
        elif tir < 0.002:
            tid = (1 << 63) + r.getrandbits(20)          # au-delà de int64 : jamais un trade_id CryptoHFTData
        elif tir < 0.01 and i:
            tid = col["tid"][r.randrange(i)]            # tid partagé par deux fills (les deux côtés d'un trade)
        col["tid"].append(tid)
        col["cloid"].append(f"0x{r.getrandbits(128):032x}" if r.random() < 0.3 else None)
        col["feeToken"].append(r.choice(["USDC", "USDC", "HYPE"]))
        col["builder"].append(f"0x{r.getrandbits(160):040x}" if r.random() < 0.05 else None)
        col["twapId"].append(r.getrandbits(20) if r.random() < 0.02 else None)
    arrays = []
    for c in SCHEMA:
        v = col[c.name]
        if c.type == D:
            arrays.append(pc.cast(pa.array(v, pa.string()), D))
        else:
            arrays.append(pa.array(v, c.type))
    t = pa.Table.from_arrays(arrays, schema=SCHEMA)
    dossier = racine / "runtime/history/telechargements/sqd_fills/comptes_du_labo"
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"{JOUR}.parquet"
    pq.write_table(t, chemin, row_group_size=-(-n // 24), compression="zstd")
    brut = chemin.read_bytes()
    manifeste = {"fichiers": {f"comptes_du_labo/{JOUR}.parquet": {
        "statut": "EXTERNAL_VALIDATED", "octets": len(brut), "sha256": hashlib.sha256(brut).hexdigest()}}}
    (dossier.parent / "MANIFESTE.json").write_text(json.dumps(manifeste), encoding="utf-8")
    return {"lignes": n, "groupes": pq.ParquetFile(chemin).num_row_groups}


def tables_de_trades(fills: list[dict], graine: int = 11, bruit: int = 5) -> dict:
    """(heure, coin) -> table CryptoHFTData. Pour chaque fill : souvent son trade (bon instant, réception après),
    parfois un instant faux, une réception AVANT l'événement, un doublon (même fichier ou heure voisine) plus tôt,
    plus tard ou à égalité ; et `bruit` trades étrangers par fill. Quelques fichiers manquent."""
    r = random.Random(graine)
    par: dict[tuple[int, str], list[tuple]] = {}
    for f in fills:
        coin, tid = f.get("coin"), f.get("tid")
        t = f.get("time")
        if not coin or "@" in coin or t is None or type(tid) is not int or tid >= 1 << 63:
            continue
        ms = int(t.timestamp() * 1000) if hasattr(t, "timestamp") else t
        h = ms // HEURE_MS
        tir = r.random()
        if tir < 0.05:
            continue                                     # pas de trade observé
        evt = ms if tir > 0.08 else ms + 1               # instant faux
        recu = ms * 1_000_000 + r.randint(-2_000_000, 1_500_000_000) if tir > 0.1 else ms * 1_000_000 - 5
        cle = (h + 1, coin) if (ms >= (h + 1) * HEURE_MS - 60_000 and r.random() < 0.5) else (h, coin)
        par.setdefault(cle, []).append((tid, evt, recu))
        if r.random() < 0.05:                            # doublon : plus tôt, plus tard, ou égal (même fichier/voisin)
            d = r.choice([-1_000, 1_000, 0])
            cle2 = r.choice([cle, (h + 1, coin), (h, coin)])
            par.setdefault(cle2, []).append((tid, evt if r.random() < 0.9 else evt + 7, recu + d))
        for _ in range(bruit):
            par[cle].append((r.getrandbits(50), ms + r.randint(-5000, 5000), ms * 1_000_000 + r.randint(0, 10**9)))
        if r.random() < 0.01:                            # le même tid sous un AUTRE coin
            par.setdefault((h, "BTC" if coin != "BTC" else "ETH"), []).append((tid, evt, recu - 10))
    tables = {}
    for (h, coin), lignes in par.items():
        if r.random() < 0.01:
            continue                                     # fichier absent du site
        r.shuffle(lignes)
        lignes.append((None, 0, 1))                      # un trade_id nul, jamais demandé
        tid, evt, recu = zip(*lignes, strict=True)
        sym = coin.upper() if coin.startswith("k") else coin
        tables[(h, coin)] = pa.table({"trade_id": pa.array(tid, pa.int64()), "event_time": pa.array(evt, pa.int64()),
                                      "received_time": pa.array(recu, pa.int64()),
                                      "symbol": pa.array([sym] * len(tid), pa.string())})
    return tables
