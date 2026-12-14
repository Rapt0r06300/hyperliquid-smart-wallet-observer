r"""Trades de TOUT le marché, déduits EXACTEMENT des fills de tous les comptes (ProbioticFarmer, Hugging Face, MIT).

    tools\python\python.exe tools\telecharger_donnees.py --jobs trades          (appelé par le téléchargeur)

14/12/2026 (Florent : « Il faut que le labo soit 100% couvert cherche partout sur internet »). Les trades du marché
manquent du 28/07/2025 au 31/01/2026. ``ProbioticFarmer/hyperliquid-augmented-copytrading`` (déjà branché pour les
fills de nos comptes) publie ``perp_fills_all`` : TOUS les fills perps de TOUS les comptes, un fichier par jour, du
28/07/2025 au 13/10/2026.

PREUVE avant branchement (journée entière du 10/10/2025, 17 629 682 fills) : chaque ``trade_id`` a exactement 2 fills,
dont un seul preneur (``crossed``). Le fill preneur EST le trade (son côté = le côté de l'agresseur, comme le flux
« trades » d'Hyperliquid) ; l'autre fill donne le teneur. RÈGLE, appliquée à chaque trade : exactement 2 fills, un
seul preneur, même coin, même place, même prix, même taille, même horodatage, un acheteur et un vendeur. Tout ce qui
ne la suit pas est ÉCARTÉ avec son motif et le jour est REJETÉ au manifeste (jamais admis au coffre) : on rattrape, on
n'invente pas. Colonnes gardées telles quelles (mêmes types, rien d'arrondi) + ``preneur`` et ``teneur``.

Mémoire bornée : 1) la seule colonne ``trade_id`` de tout le jour donne le nombre de fills de chaque trade ; 2) les
fills sont lus groupe par groupe, une paire coupée entre deux groupes attend son second fill.
Disque : les carnets du cœur d'abord. Il faut garder libres 30 Go + 2,4 Go par jour de carnets encore à prendre (un
jour de carnet compacté = 2,31 Go, CryptoHFTData du 10/12/2026) avant de télécharger le moindre jour de trades.
Le fichier d'origine est retiré après inscription : il reste publié, son adresse et son empreinte sont au manifeste.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import telecharger_donnees as TD

SOURCE = "trades_depuis_fills"
DEPOT = TD.DEPOT_PROBIOTIC
PREFIXE = "perp_fills_all"
TAMPON = TD.DOSSIER / "_tampon_trades"
LICENCE = "MIT (ProbioticFarmer/hyperliquid-augmented-copytrading)"
RESERVE_GO = 30.0
GO_PAR_JOUR_CARNET = 2.4            # mesuré : 2,31 Go (carnet CryptoHFTData compacté du 10/12/2026), arrondi au-dessus
RAM_MIN_OCTETS = 2.5 * 2**30
COLONNES = ("coin", "dex", "price", "size", "side", "timestamp", "trade_id", "tx_hash")
REQUISES = {"coin", "price", "size", "side", "timestamp", "trade_id", "address", "crossed"}
REGLE = ("2 fills par trade_id, un seul preneur (crossed), même coin, place, prix, taille et horodatage, un acheteur "
         "et un vendeur ; le preneur donne le trade, l'autre le teneur")
JOUR = re.compile(r"date=(\d{4}-\d{2}-\d{2})")


def _comptes_par_trade(pf: Any) -> tuple[Any, Any]:
    """(trade_id hors règle, leur nombre de fills) : seuls ceux qui n'ont pas EXACTEMENT 2 fills dans tout le jour."""
    import numpy as np

    tids = np.concatenate([pf.read_row_group(i, columns=["trade_id"]).column("trade_id").to_numpy()
                           for i in range(pf.num_row_groups)]) if pf.num_row_groups else np.array([], np.uint64)
    u, n = np.unique(tids, return_counts=True)
    return u[n != 2], n[n != 2]


def _apparier(t: Any, colonnes: list[str], ecartes: Counter) -> tuple[Any, Any]:
    """Paires complètes du lot -> (trades valides, fills seuls à garder pour le lot suivant)."""
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc

    ordre = np.argsort(t.column("trade_id").to_numpy(), kind="stable")
    t = t.take(pa.array(ordre))
    _, debut, n = np.unique(t.column("trade_id").to_numpy(), return_index=True, return_counts=True)
    seuls = t.take(pa.array(debut[n == 1]))
    a, b = t.take(pa.array(debut[n == 2])), t.take(pa.array(debut[n == 2] + 1))
    pa_, pb = pc.fill_null(a.column("crossed"), False), pc.fill_null(b.column("crossed"), False)
    un_preneur = pc.xor(pa_, pb)
    egal = pc.not_equal(a.column("side"), b.column("side"))
    for c in ("coin", "dex", "price", "size", "timestamp"):
        if c in t.column_names:
            egal = pc.and_(egal, pc.equal(a.column(c), b.column(c)))
    egal = pc.fill_null(egal, False)
    ok = pc.and_(un_preneur, egal)
    ecartes["pas_un_seul_preneur"] += 2 * int(pc.sum(pc.invert(un_preneur)).as_py() or 0)
    ecartes["paire_incoherente"] += 2 * int(pc.sum(pc.and_(un_preneur, pc.invert(egal))).as_py() or 0)
    a, b = a.filter(ok), b.filter(ok)
    pren = pc.fill_null(a.column("crossed"), False)
    sortie = {c: pc.if_else(pren, a.column(c), b.column(c)) for c in colonnes}
    sortie["preneur"] = pc.if_else(pren, a.column("address"), b.column("address"))
    sortie["teneur"] = pc.if_else(pren, b.column("address"), a.column("address"))
    return pa.table(sortie), seuls


def trades_du_jour(chemin: Path, sortie: Path) -> dict[str, Any]:
    """Fills d'un jour (schéma Hydromancer/ProbioticFarmer) -> un Parquet de trades, écrit à part puis renommé, relu."""
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(chemin)
    noms = pf.schema_arrow.names
    manque = REQUISES - set(noms)
    if manque:
        raise ValueError(f"colonnes absentes du fichier de fills : {sorted(manque)}")
    colonnes = [c for c in COLONNES if c in noms]
    lus = [*colonnes, "address", "crossed"]
    hors, nb_hors = _comptes_par_trade(pf)
    schema = pa.schema([pf.schema_arrow.field(c) for c in colonnes]
                       + [pa.field("preneur", pf.schema_arrow.field("address").type),
                          pa.field("teneur", pf.schema_arrow.field("address").type)])
    ecartes: Counter = Counter()
    fills = trades = 0
    premier = dernier = None
    reste = None
    sortie.parent.mkdir(parents=True, exist_ok=True)
    tmp = sortie.with_name(sortie.name + ".tmp")
    with TD.EcrivainParquet(tmp, schema) as w:
        for i in range(pf.num_row_groups):
            t = pf.read_row_group(i, columns=lus)
            fills += t.num_rows
            if hors.size:
                tid = t.column("trade_id").to_numpy()
                mauvais = np.isin(tid, hors)
                if mauvais.any():
                    n = nb_hors[np.searchsorted(hors, tid[mauvais])]
                    ecartes["plus_de_deux_fills"] += int((n > 2).sum())
                    ecartes["fill_sans_paire"] += int((n == 1).sum())
                    t = t.filter(pa.array(~mauvais))
            if reste is not None and reste.num_rows:
                t = pa.concat_tables([reste, t])
            tr, reste = _apparier(t, colonnes, ecartes)
            if tr.num_rows:
                w.write_table(tr.cast(schema))
                trades += tr.num_rows
                ms = pc.cast(tr.column("timestamp"), pa.int64())
                lo, hi = pc.min(ms).as_py(), pc.max(ms).as_py()
                premier = lo if premier is None else min(premier, lo)
                dernier = hi if dernier is None else max(dernier, hi)
            del t, tr
    if reste is not None and reste.num_rows:          # impossible si le compte du jour dit 2 : gardé par prudence
        ecartes["fill_sans_paire"] += reste.num_rows
    relu = pq.read_table(tmp, columns=["trade_id"]).column("trade_id").to_numpy()
    relecture = "ok"
    if relu.size != trades or np.unique(relu).size != trades:
        relecture = f"relu {relu.size} lignes, {np.unique(relu).size} trade_id distincts, {trades} écrits"
    if fills != 2 * trades + sum(ecartes.values()):
        relecture = f"compte incohérent : {fills} fills lus, {trades} trades, {sum(ecartes.values())} écartés"
    os.replace(tmp, sortie)
    return {"fills_lus": fills, "trades": trades, "ecartes": {k: v for k, v in ecartes.items() if v}, "premier_ms": premier,
            "dernier_ms": dernier, "relecture": relecture}


def _jours(plages: list[list[str]]) -> set[str]:
    sortie: set[str] = set()
    for a, b in plages:
        x, y = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
        while x <= y:
            sortie.add(x.isoformat())
            x += dt.timedelta(days=1)
    return sortie


def _ram_basse() -> bool:
    try:
        import psutil

        return psutil.virtual_memory().available < RAM_MIN_OCTETS
    except Exception:  # noqa: BLE001
        return False


def executer(root: Path, client: httpx.Client, *, budget_octets: float, trous: set[str] | None = None,
             carnets_manquants: int | None = None, disque_libre: Callable[[], float] | None = None,
             depot: str = DEPOT, prefixe: str = PREFIXE, licence: str = LICENCE) -> dict[str, Any]:
    """Chaque jour troué des trades que la source publie, du plus récent au plus ancien ; reprise exacte."""
    import hydromancer_fills as HF

    root = Path(root)
    if trous is None or carnets_manquants is None:
        import couverture_labo as CL

        b = CL.mesurer(root)["besoins"]
        trous = _jours(b["trades_marche"]["trous"]) if trous is None else trous
        if carnets_manquants is None:
            carnets_manquants = len(_jours(b["carnets_l2"]["trous"]))
    disque_libre = disque_libre or (lambda: shutil.disk_usage(root).free)
    deja = TD.manifeste(root, SOURCE)["fichiers"]
    entrees = [e for e in TD.lister_hf(client, depot, prefixe) if str(e.get("path", "")).endswith(".parquet")
               and JOUR.search(str(e["path"]))]
    entrees.sort(key=lambda e: JOUR.search(e["path"])[1], reverse=True)
    compte = {"jours_traites": 0, "jours_rejetes": 0, "deja_faits": 0, "deja_couverts": 0, "budget": 0,
              "empreintes_fausses": 0, "trades": 0, "octets_lus": 0, "carnets_manquants": carnets_manquants}
    for e in entrees:
        jour = JOUR.search(e["path"])[1]
        if jour not in trous:
            compte["deja_couverts"] += 1
            continue
        rel, sha_source = f"trades/{jour}.parquet", (e.get("lfs") or {}).get("oid")
        fait = deja.get(rel)
        if fait and fait.get("source_sha256") == sha_source:      # validé ou rejeté : le refaire donnerait la même chose
            compte["deja_faits"] += 1
            continue
        taille = int(e.get("size") or 0)
        if compte["octets_lus"] + taille > budget_octets:
            compte["budget"] += 1
            continue
        garder = (RESERVE_GO + GO_PAR_JOUR_CARNET * carnets_manquants) * 1e9 + 2 * taille
        libre = disque_libre()
        if libre < garder:
            compte["arret"] = (f"DISQUE : {libre / 1e9:.0f} Go libres < {garder / 1e9:.0f} Go à garder (réserve "
                               f"{RESERVE_GO:.0f} Go + {carnets_manquants} jours de carnets du cœur encore à prendre) : "
                               "les carnets d'abord, rien de perdu")
            break
        if _ram_basse():
            compte["arret"] = "mémoire libre sous 2,5 Gio (le PC d'abord), rien de perdu"
            break
        brut = root / TAMPON / e["path"]
        t0 = time.time()
        compte["octets_lus"] += taille
        if not HF._telecharger_verifie(client, depot, e, brut):      # empreinte LFS vérifiée avant le renommage
            compte["empreintes_fausses"] += 1
            print(f"    [ECARTE] {e['path']} : empreinte différente de celle publiée, gardé à part", flush=True)
            continue
        sortie = root / TD.DOSSIER / SOURCE / rel
        r = trades_du_jour(brut, sortie)
        motifs = []
        if r["ecartes"]:
            motifs.append(f"{sum(r['ecartes'].values())} fills hors de la règle : {r['ecartes']}")
        if r["relecture"] != "ok":
            motifs.append(r["relecture"])
        TD.inscrire(root, SOURCE, rel, TD.sha256_fichier(sortie), sortie.stat().st_size,
                    {"url": TD.url_fichier_hf(depot, e["path"]), "depot": depot, "source_sha256": sha_source,
                     "source_octets": taille, "jour": jour, "licence": licence, "lignes": r["trades"],
                     "fills_lus": r["fills_lus"], "ecartes": r["ecartes"], "premier_ms": r["premier_ms"],
                     "dernier_ms": r["dernier_ms"], "regle": REGLE, "motifs": motifs,
                     "contenu": "trades de tout le marché (perps), dérivés exactement des fills preneur et teneur"})
        brut.unlink(missing_ok=True)
        compte["jours_rejetes" if motifs else "jours_traites"] += 1
        compte["trades"] += r["trades"]
        print(f"    {jour}  {r['fills_lus']:>11,} fills lus  {r['trades']:>10,} trades  "
              f"{sum(r['ecartes'].values()):>6,} écartés  {time.time() - t0:5.0f} s", flush=True)
    compte["octets_lus"] = round(compte["octets_lus"] / 1e9, 2)
    return compte
