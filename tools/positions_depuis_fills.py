r"""POSITIONS DES JOURS SANS PHOTO, reconstruites EXACTEMENT depuis les fills entre deux photos téléchargées (13/12/2026).
LECTURE SEULE des téléchargements validés ; aucune donnée inventée.

    appelé par tools\telecharger_donnees.py --jobs positions   (TELECHARGER_DONNEES.cmd)

Florent, 13/12 : « couvrir absolument 100 % des données nécessaires au labo en les téléchargeant ». ProbioticFarmer
publie une photo des positions de TOUS les comptes chaque jour (vers 00:09 UTC, bloc et instant dans le nom du fichier),
de la place principale ; sa source a deux trous : 01/08/2025 et du 25/10 au 14/12/2025, et s'arrête au 13/10/2026.
Hydromancer publie une photo de TOUS les comptes par mois (01/11/2026, 17/11/2026...), SANS heure : son instant est
DÉDUIT des fills (``instant_deduit`` : la position de chaque (compte, coin) actif est connue exactement entre deux de
ses instants ; la photo n'a pu être prise que là où tous concordent ; une seule zone, au moins ``MIN_CONCORDANTS``
accords et aucune contradiction, sinon la photo n'est pas une ancre). À l'aveugle sur la photo ProbioticFarmer du
13/10/2026, la zone déduite commence à la milliseconde de son nom. Entre deux photos, chaque fill
porte la position du compte JUSTE AVANT lui (``start_position``) : la position d'après est exacte, et un seul fill
manquant casse la chaîne.

MÊME RÈGLE que ``rattraper_positions`` (8/12, « on invente pas on rattrape ! ») : un compte n'est écrit que si, pour
CHACUN de ses coins, la chaîne des fills part de la photo d'avant, retombe exactement sur la photo d'après, sans fill
laissé de côté ni position qui change sans fill. Sinon le compte est REJETÉ pour la fenêtre (avec sa raison), jamais
deviné. Arithmétique décimale exacte (jamais de float). Le cas simple (chaîne continue dans l'ordre des horodatages,
aucun fill à moins de 2 s d'une photo) est vérifié en bloc ; tout le reste passe par la preuve de ``rattraper_positions``
(ordre résolu par la chaîne, fills du bord déjà comptés dans une photo).

Sortie : ``jours/<jour>.parquet`` pour chaque jour SANS photo : la position de chaque coin non nul à 00:00 UTC
(``etat_00h_utc``) et la position après chaque fill du jour (``apres_fill``), comptes prouvés seulement ; le manifeste
porte les deux ancres, les sources de fills et le nombre de comptes prouvés et rejetés. Mémoire : les comptes sont
traités par paquets, dimensionnés sur la RAM libre.
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import math
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import presence_en_ligne as PEL
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import rattraper_positions as RP
import telecharger_donnees as TD

SOURCE = "positions_depuis_fills"
SOURCE_PHOTOS = "probioticfarmer"
PREFIXE_PHOTOS = "snapshots_perp/"
#: jusqu'à ce jour, les fills viennent de ProbioticFarmer ; ensuite d'Hydromancer (place principale) jusqu'à sa fin ;
#: ensuite de SQD Portal (toutes les places mêlées, autres noms de colonnes)
FIN_PROBIOTIC = "2025-11-17"
FIN_HYDROMANCER = "2026-11-17"
COLONNES_SQD = {"user": "address", "coin": "coin", "time": "timestamp", "tid": "trade_id", "side": "side",
                "sz": "size", "startPosition": "start_position"}
BORD_MS = RP.BORD_MS
JOUR_MS = 86_400_000
SZI = pa.decimal128(22, 10)
COLONNES = ["address", "coin", "timestamp", "trade_id", "side", "size", "start_position"]
SCHEMA = pa.schema([("user", pa.string()), ("coin", pa.string()), ("ts_ms", pa.timestamp("ms", tz="UTC")),
                    ("genre", pa.string()), ("fills", pa.int32()), ("szi", SZI)])
QUANTUM = Decimal("1e-10")
GRILLE = Decimal("1e-5")                     # pas des tailles de la place principale (5 décimales au plus)
BRUIT_FLOAT, BRUIT_DECIMAL = Decimal("2.3e-16"), Decimal("1.1e-10")
NOM_PHOTO = re.compile(r"(\d+)_(\d{13})\.parquet$")
#: photos mensuelles Hydromancer (téléchargées le 23/11 dans leur propre dossier, avec leur manifeste)
DOSSIER_MENSUELLES = Path("runtime") / "history" / "hydromancer"
NOM_MENSUELLE = re.compile(r"^snapshots/positions_(\d{4}-\d{2}-\d{2})\.parquet$")
#: 13/12/2026 : photos par l'API publique (tools/photo_positions_api.py), un instant PAR compte
SOURCE_API = "photo_positions_api"
NOM_API = re.compile(r"^photos/(\d{4}-\d{2}-\d{2})/positions_(\d{13})\.parquet$")
#: l'instant est cherché à ±3 h de 00:00 UTC du jour de la photo (mesuré : 00:01:07 le 01/11, 00:01:46 le 17/11/2026)
DEMI_FENETRE_MS = 3 * 3_600_000
#: accords exigés pour dater une photo (mesuré : 4 792 à 7 549 (compte, coin) actifs sur ±3 h)
MIN_CONCORDANTS = 1_000
#: 1 = regard de 10 s, une ligne par fill (13/12, 73 comptes rejetés le 01/08/2025) ; 2 = preuve par instant ;
#: 3 = + bruit de float de la source ramené sur la grille des tailles ; 4 = un fill du bloc de la photo peut venir
#: après elle. Un jour d'une règle plus ancienne est refait.
VERSION_REGLE = 4
REGLE = ("chaîne start_position des fills entre deux photos ProbioticFarmer (double preuve) ; heure du fill = heure "
         "de son bloc : deux instants sont dans un ordre certain, les fills d'un même instant doivent former une chaîne "
         "(chemin eulérien) et seule la position à la fin de l'instant est écrite ; tous les coins du compte doivent "
         "tenir, sinon le compte est rejeté")


def photos(root: Path) -> list[dict[str, Any]]:
    """Photos quotidiennes validées : jour, instant exact (ms), bloc, chemin."""
    sortie = []
    for rel, m in (TD.manifeste(root, SOURCE_PHOTOS).get("fichiers") or {}).items():
        x = NOM_PHOTO.search(rel)
        if rel.startswith(PREFIXE_PHOTOS) and m.get("statut") == TD.VALIDE and x:
            jour = dt.datetime.fromtimestamp(int(x[2]) / 1000, dt.timezone.utc).date().isoformat()
            sortie.append({"jour": jour, "ts_ms": int(x[2]), "bloc": int(x[1]),
                           "chemin": Path(root) / TD.DOSSIER / SOURCE_PHOTOS / rel,
                           "racine": Path(root), "sha256": m.get("sha256")})       # 16/12 (AJ) : ramenée avant lecture
    return sorted(sortie, key=lambda p: p["ts_ms"])


def photos_sans_heure(root: Path) -> list[dict[str, Any]]:
    """Photos mensuelles Hydromancer validées : jour, chemin, empreinte ; l'instant reste à déduire."""
    try:
        fichiers = json.loads((Path(root) / DOSSIER_MENSUELLES / "MANIFESTE.json").read_text(encoding="utf-8"))["fichiers"]
    except (OSError, ValueError, KeyError):
        return []
    sortie = []
    for rel, m in sorted(fichiers.items()):
        x = NOM_MENSUELLE.match(rel)
        f = Path(root) / DOSSIER_MENSUELLES / rel
        if x and m.get("statut") == TD.VALIDE and f.is_file():
            sortie.append({"jour": x[1], "chemin": f, "sha256": m.get("sha256"), "source": "hydromancer",
                           "fichier": rel})
    return sortie


def _jour(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).date().isoformat()


def photos_api(root: Path) -> list[dict[str, Any]]:
    """Photos par l'API publique : un instant PAR compte (l'API répond un compte après l'autre, ~20 min). Seuls les
    comptes qui ont répondu y sont (``instants``) : un compte absent n'a PAS de photo, ce n'est jamais « aucune
    position ». ``jour`` = jour du premier instant, ``jour_fin`` = jour du dernier (une photo peut passer minuit)."""
    man = TD.manifeste(root, SOURCE_API).get("fichiers") or {}
    sortie = []
    for rel, m in sorted(man.items()):
        x = NOM_API.match(rel)
        if not x or m.get("statut") != TD.VALIDE:
            continue
        rel_c = f"photos/{x[1]}/comptes_{x[2]}.parquet"
        f, fc = Path(root) / TD.DOSSIER / SOURCE_API / rel, Path(root) / TD.DOSSIER / SOURCE_API / rel_c
        m_c = man.get(rel_c) or {}
        # 16/12/2026 (AJ) : retirées du disque mais en ligne, elles ne sont plus sautées. La liste des comptes, lue tout
        # de suite, est ramenée ; la photo, seulement au moment d'être lue (``etat_photo``).
        if (m_c.get("statut") != TD.VALIDE
                or not (f.is_file() or PEL.en_ligne(root, f, sha256=m.get("sha256")))
                or not PEL.present_ou_ramene(root, fc, sha256=m_c.get("sha256"))):
            continue
        t = pq.read_table(fc, columns=["user", "time_ms"])
        instants = dict(zip(t.column("user").to_pylist(), t.column("time_ms").to_pylist(), strict=True))
        if not instants:
            continue
        de, a = min(instants.values()), max(instants.values())
        sortie.append({"jour": _jour(de), "jour_fin": _jour(a), "ts_ms": de, "ts_max_ms": a, "bloc": None,
                       "chemin": f, "source": SOURCE_API, "fichier": rel, "sha256": m.get("sha256"),
                       "instants": instants, "racine": Path(root)})
    return sortie


def _zones(debuts: list[int], fins: list[int], attendu: int) -> list[tuple[int, int]]:
    """Intervalles [de, a[ couverts par ``attendu`` (compte, coin) à la fois (chacun donne des intervalles disjoints)."""
    if not debuts:
        return []
    ev = np.concatenate([np.array(debuts, dtype=np.int64), np.array(fins, dtype=np.int64)])
    sg = np.concatenate([np.ones(len(debuts), dtype=np.int64), -np.ones(len(fins), dtype=np.int64)])
    o = np.lexsort((sg, ev))                       # à instant égal, une fin passe avant un début : [a,b) et [b,c) disjoints
    ev, couv = ev[o], np.cumsum(sg[o])
    zones: list[tuple[int, int]] = []
    for i in np.flatnonzero(couv == attendu):
        z0, z1 = int(ev[i]), int(ev[i + 1])
        if z1 <= z0:
            continue
        if zones and zones[-1][1] == z0:
            zones[-1] = (zones[-1][0], z1)
        else:
            zones.append((z0, z1))
    return zones


def instant_deduit(root: Path, photo: dict[str, Any], adresses: set[str]) -> tuple[dict[str, Any] | None, str]:
    """(instant, "") si la photo sans heure n'a pu être prise que dans UNE zone [de_ms, a_ms[ où chaque (compte, coin)
    actif à ±3 h de 00:00 UTC a exactement sa position de la photo ; sinon (None, raison). Aucune estimation : la photo
    vaut à tout instant de la zone (les actifs y concordent, les autres n'ont pas bougé de la fenêtre)."""
    centre = int(dt.datetime.fromisoformat(photo["jour"]).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
    w0, w1 = centre - DEMI_FENETRE_MS, centre + DEMI_FENETRE_MS
    chemins, sources, manquants = fichiers_de_fills(root, w0, w1)
    if manquants:
        return None, f"en attente des fills de {', '.join(manquants)}"
    etat = etat_photo(photo, adresses)
    gauche, droite = w0 - BORD_MS, w1 + BORD_MS + 1
    debuts: list[int] = []
    fins: list[int] = []
    contraints = contredits = ambigus = 0
    for paquet in _paquets(sorted(adresses), sum(pq.ParquetFile(x).metadata.num_rows for x in chemins)):
        t = _lire_paquet(chemins, paquet, w0, w1)
        if t is None:
            continue
        bornes, ts, avant, apres, _ = _groupes(t)
        adr, coin = t.column("address"), t.column("coin")
        for g in range(len(bornes) - 1):
            a, b = int(bornes[g]), int(bornes[g + 1])
            s = etat.get(adr[a].as_py(), {}).get(coin[a].as_py(), Decimal(0))
            blocs = _par_instant([int(v) for v in ts[a:b]], [_q(x) for x in avant.slice(a, b - a).to_pylist()],
                                 [_q(x) for x in apres.slice(a, b - a).to_pylist()])
            chaines = set()
            for depart in {x for x, _ in blocs[0][1]}:
                ch = _chainer(depart, blocs)
                if ch is not None:
                    chaines.add((depart, tuple(q for _, q, _ in ch)))
            if len(chaines) != 1:
                ambigus += 1                       # départ non déterminé par les fills : ne contraint pas l'instant
                continue
            depart, fins_instants = chaines.pop()
            positions, bords = [depart, *fins_instants], [gauche, *(x for x, _ in blocs), droite]
            contraints += 1
            ok = [k for k, q in enumerate(positions) if q == s]
            if not ok:
                contredits += 1
                continue
            for k in ok:                           # intervalles qui se touchent : réunis par _zones
                debuts.append(bords[k])
                fins.append(bords[k + 1])
    if contredits:
        return None, f"{contredits} (compte, coin) jamais d'accord avec la photo dans la fenêtre : pas une ancre"
    if contraints < MIN_CONCORDANTS:
        return None, f"trop peu de (compte, coin) actifs pour dater la photo ({contraints} < {MIN_CONCORDANTS})"
    zones = _zones(debuts, fins, contraints)
    if len(zones) != 1:
        return None, f"instant non unique ({len(zones)} zones d'accord) : pas une ancre"
    return {"de_ms": zones[0][0], "a_ms": zones[0][1], "concordants": contraints, "ambigus": ambigus,
            "fenetre_ms": [w0, w1], "sources_fills": sources,
            "regle": "instant déduit : zone unique où chaque (compte, coin) actif a sa position de la photo"}, ""


def toutes_les_photos(root: Path, adresses: set[str], dire=print) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Photos ProbioticFarmer (instant exact) + photos mensuelles Hydromancer datées par les fills, les jours SANS
    photo ProbioticFarmer seulement (elle a déjà l'instant exact)."""
    liste = photos(root)
    jours = {p["jour"] for p in liste}
    compte = {"photos_sans_heure": 0, "photos_sans_heure_ecartees": 0, "photos_sans_heure_en_attente": 0,
              "photos_api": 0}
    for p in photos_api(root):                     # 13/12/2026 : instant exact, par compte
        if p["jour"] in jours:
            continue
        liste.append(p)
        jours.add(p["jour"])
        compte["photos_api"] += 1
    for m in photos_sans_heure(root):
        if m["jour"] in jours:
            continue
        inst, raison = instant_deduit(root, m, adresses)
        if inst is None:
            compte["photos_sans_heure_en_attente" if raison.startswith("en attente") else
                   "photos_sans_heure_ecartees"] += 1
            dire(f"  photo Hydromancer {m['jour']} (sans heure) : {raison}")
            continue
        compte["photos_sans_heure"] += 1
        dire(f"  photo Hydromancer {m['jour']} (sans heure) : instant déduit "
             f"{dt.datetime.fromtimestamp(inst['de_ms'] / 1000, dt.timezone.utc).strftime('%H:%M:%S.%f')[:-3]} UTC "
             f"(zone de {inst['a_ms'] - inst['de_ms']} ms, {inst['concordants']:,} accords)")
        liste.append({**m, "ts_ms": inst["de_ms"], "bloc": None, "instant_deduit": inst})
    return sorted(liste, key=lambda p: p["ts_ms"]), compte


def _ancre(p: dict[str, Any]) -> dict[str, Any]:
    a = {"jour": p["jour"], "ts_ms": p["ts_ms"], "bloc": p.get("bloc"), "source": p.get("source", SOURCE_PHOTOS)}
    if p.get("instant_deduit"):
        a["fichier"], a["sha256"], a["instant_deduit"] = p["fichier"], p["sha256"], p["instant_deduit"]
    if p.get("instants") is not None:
        a.update(fichier=p["fichier"], sha256=p["sha256"], instant="PAR_COMPTE", de_ms=p["ts_ms"],
                 a_ms=p["ts_max_ms"], comptes=len(p["instants"]))
    return a


def fenetres(liste: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deux photos consécutives qui laissent au moins un jour sans photo entre elles."""
    sortie = []
    for p0, p1 in zip(liste, liste[1:], strict=False):
        d0, d1 = dt.date.fromisoformat(p0.get("jour_fin", p0["jour"])), dt.date.fromisoformat(p1["jour"])
        jours = [(d0 + dt.timedelta(days=k)).isoformat() for k in range(1, (d1 - d0).days)]
        if jours:
            sortie.append({"avant": p0, "apres": p1, "jours": jours})
    return sortie


def _source_fills(jour: str) -> tuple[str, str]:
    if jour <= FIN_PROBIOTIC:
        return "probioticfarmer_fills", f"comptes_du_labo/tous/{jour}.parquet"
    if jour <= FIN_HYDROMANCER:
        return "hydromancer_fills", f"comptes_du_labo/hyperliquid/{jour}.parquet"
    return "sqd_fills", f"comptes_du_labo/{jour}.parquet"


def comptes_couverts(root: Path, sources: list[str]) -> set[str] | None:
    """Comptes présents dans la liste filtrée de CHAQUE fichier de fills (empreinte au manifeste). Un compte hors d'une
    liste n'a aucun fill dans ce fichier : « aucun fill » ne prouverait rien. None si une liste est introuvable."""
    import hydromancer_fills as HF

    caches: dict[str, dict] = {}
    couverts: set[str] | None = None
    for s in sources:
        source, rel = s.split(":", 1)
        if source not in caches:
            caches[source] = TD.manifeste(root, source).get("fichiers") or {}
        liste = HF._liste_enregistree(root, str((caches[source].get(rel) or {}).get("adresses_sha256")), source)
        if liste is None:
            return None
        couverts = liste if couverts is None else couverts & liste
    return couverts if couverts is not None else set()


def _place_principale(coins: pa.ChunkedArray) -> pa.ChunkedArray:
    """Perps de la place principale : ni HIP-3 (xyz:), ni spot (@4, PURR/USDC), ni issue HIP-4 (#123)."""
    autre = pc.or_(pc.or_(pc.match_substring(coins, ":"), pc.match_substring(coins, "/")),
                   pc.or_(pc.starts_with(coins, "@"), pc.starts_with(coins, "#")))
    return pc.invert(autre)


def fichiers_de_fills(root: Path, t0: int, t1: int) -> tuple[list[Path], list[str], list[str]]:
    """(fichiers validés, sources « source:rel », jours manquants) couvrant [t0 - 2 s, t1 + 2 s]."""
    d = dt.datetime.fromtimestamp((t0 - BORD_MS) / 1000, dt.timezone.utc).date()
    fin = dt.datetime.fromtimestamp((t1 + BORD_MS) / 1000, dt.timezone.utc).date()
    chemins, sources, manquants = [], [], []
    caches: dict[str, dict] = {}
    while d <= fin:
        source, rel = _source_fills(d.isoformat())
        if source not in caches:
            caches[source] = TD.manifeste(root, source).get("fichiers") or {}
        m = caches[source].get(rel)
        f = Path(root) / TD.DOSSIER / source / rel
        if m and m.get("statut") == TD.VALIDE and (f.is_file() or PEL.en_ligne(root, f, sha256=m.get("sha256"))):
            chemins.append(f)
            sources.append(f"{source}:{rel}")
        else:
            manquants.append(d.isoformat())
        d += dt.timedelta(days=1)
    if not manquants:
        # 16/12/2026 (AJ) : un jour retiré du disque mais en ligne restait « en attente » pour toujours. Ramené ici,
        # seulement quand la fenêtre est complète (un jour vraiment manquant : rien n'est ramené pour rien).
        PEL.ramener_absents(root, chemins)
    return chemins, sources, manquants


def _decimal(x: float) -> Decimal:
    return Decimal(repr(float(x)))


def etat_photo(photo: dict[str, Any], adresses: set[str]) -> dict[str, dict[str, Decimal]]:
    if photo.get("racine") is not None:          # 16/12/2026 (AJ) : retirée du disque mais en ligne : ramenée
        PEL.present_ou_ramene(photo["racine"], photo["chemin"], sha256=photo.get("sha256"))
    t = pq.read_table(photo["chemin"], columns=["user", "market", "size"])
    if not t.num_rows:
        return {}
    t = t.filter(pc.is_in(t.column("user"), value_set=pa.array(sorted(adresses))))
    sortie: dict[str, dict[str, Decimal]] = collections.defaultdict(dict)
    for u, c, s in zip(*(t.column(k).to_pylist() for k in ("user", "market", "size")), strict=True):
        if s and RP._perp(c) and ":" not in c:
            d = Decimal(s) if isinstance(s, str) else _decimal(s)   # photo par l'API : la chaîne exacte
            if d:
                sortie[u][c] = _q(d)
    return sortie


def _lire_paquet(chemins: list[Path], paquet: list[str], t0: int, t1: int) -> pa.Table | None:
    morceaux = []
    for f in chemins:
        pf = pq.ParquetFile(f)
        if not pf.metadata.num_rows:
            continue
        if "user" in pf.schema_arrow.names:                  # SQD Portal : ses noms de colonnes
            t = pq.read_table(f, columns=list(COLONNES_SQD), filters=[("user", "in", paquet)])
            t = t.rename_columns([COLONNES_SQD[n] for n in t.column_names])
        else:
            t = pq.read_table(f, columns=COLONNES, filters=[("address", "in", paquet)])
        if not t.num_rows:
            continue
        ts = pc.cast(t.column("timestamp"), pa.int64())
        t = t.filter(pc.and_(pc.and_(pc.greater_equal(ts, t0 - BORD_MS), pc.less_equal(ts, t1 + BORD_MS)),
                             _place_principale(t.column("coin"))))
        if t.num_rows:                                        # types communs (ProbioticFarmer, Hydromancer, SQD)
            morceaux.append(pa.table({
                "address": pc.cast(t.column("address"), pa.string()), "coin": pc.cast(t.column("coin"), pa.string()),
                "timestamp": pc.cast(pc.cast(t.column("timestamp"), pa.int64()), pa.timestamp("ms", tz="UTC")),
                "trade_id": pc.cast(t.column("trade_id"), pa.uint64()), "side": pc.cast(t.column("side"), pa.string()),
                "size": pc.cast(t.column("size"), SZI), "start_position": pc.cast(t.column("start_position"), SZI)}))
    if not morceaux:
        return None
    t = pa.concat_tables(morceaux)
    return t.sort_by([("address", "ascending"), ("coin", "ascending"), ("timestamp", "ascending"),
                      ("trade_id", "ascending")]) if t.num_rows else None


def _groupes(t: pa.Table) -> tuple[np.ndarray, np.ndarray, pa.Array, pa.Array, np.ndarray]:
    """Bornes des groupes (compte, coin), instants, positions avant et après (décimales exactes), ruptures."""
    n = t.num_rows
    a = pc.dictionary_encode(t.column("address")).combine_chunks().indices.to_numpy(zero_copy_only=False)
    c = pc.dictionary_encode(t.column("coin")).combine_chunks().indices.to_numpy(zero_copy_only=False)
    debut = np.ones(n, dtype=bool)
    debut[1:] = (a[1:] != a[:-1]) | (c[1:] != c[:-1])
    bornes = np.append(np.flatnonzero(debut), n)
    avant = pc.cast(t.column("start_position").combine_chunks(), SZI)
    achat = pc.is_in(t.column("side"), value_set=pa.array(["buy", "B"]))
    taille = pc.cast(t.column("size").combine_chunks(), SZI)
    apres = pc.cast(pc.add(avant, pc.if_else(achat, taille, pc.negate(taille))), SZI)
    suit = np.ones(n, dtype=bool)                  # suit[i] : le fill i part de la position d'après du fill i-1
    if n > 1:
        suit[1:] = pc.equal(avant.slice(1), apres.slice(0, n - 1)).to_numpy(zero_copy_only=False)
    ts = pc.cast(t.column("timestamp"), pa.int64()).to_numpy()
    return bornes, ts, avant, apres, suit


def _q(x: Decimal) -> Decimal:
    """Valeur exacte. 13/12 (mesuré sur le 01/08/2025) : la source a fait passer start_position par un float
    (-3124444.2000000002 au lieu de -3124444.2). Les tailles de la place principale sont des multiples de 0,00001 : une
    valeur à moins de l'erreur d'un float (demi-pas relatif 1,1e-16, plus l'arrondi à 10 décimales) de cette grille y
    est ramenée ; sinon elle est gardée telle quelle et la preuve qui en dépend échoue (jamais d'arrondi qui arrange)."""
    x = Decimal(x)
    g = x.quantize(GRILLE)
    if abs(x - g) <= abs(x) * BRUIT_FLOAT + BRUIT_DECIMAL:
        return g.normalize() if g else Decimal(0)
    return x.quantize(QUANTUM)


def fin_d_instant(depart: Decimal, fills: list[tuple[Decimal, Decimal]]) -> Decimal | None:
    """Position à la fin d'un instant si ses fills forment UNE chaîne partant de ``depart`` (chemin eulérien : chaque
    fill va de sa position de départ à sa position d'après) ; None sinon. L'ordre dans l'instant n'est pas connu et
    n'est pas nécessaire : la position de fin ne dépend que des fills."""
    fin = depart + sum((b - a for a, b in fills), Decimal(0))
    solde: collections.Counter = collections.Counter()
    for a, b in fills:
        solde[a] += 1
        solde[b] -= 1
    attendu: collections.Counter = collections.Counter()
    attendu[depart] += 1
    attendu[fin] -= 1
    if any(solde[v] != attendu[v] for v in set(solde) | set(attendu)):
        return None
    parent: dict[Decimal, Decimal] = {}

    def racine(v: Decimal) -> Decimal:
        while parent.setdefault(v, v) != v:
            parent[v] = parent[parent[v]]
            v = parent[v]
        return v

    for a, b in fills:
        parent[racine(a)] = racine(b)
    if fills and len({racine(v) for v in [depart, *(x for f in fills for x in f)]}) != 1:
        return None
    return fin


def _par_instant(ts: list[int], avant: list[Decimal], apres: list[Decimal]) -> list[tuple[int, list]]:
    blocs: list[tuple[int, list]] = []
    for x, a, b in zip(ts, avant, apres, strict=True):
        if blocs and blocs[-1][0] == x:
            blocs[-1][1].append((a, b))
        else:
            blocs.append((x, [(a, b)]))
    return blocs


def _chainer(depart: Decimal, blocs: list[tuple[int, list]]) -> list[tuple[int, Decimal, int]] | None:
    pos, sortie = depart, []
    for x, fills in blocs:
        fin = fin_d_instant(pos, fills)
        if fin is None:
            return None
        sortie.append((x, fin, len(fills)))
        pos = fin
    return sortie


def prouver_groupe(s0: Decimal, s1: Decimal, ts: list[int], avant: list[Decimal], apres: list[Decimal], t0: int,
                   t1: int) -> tuple[bool, list[tuple[int, Decimal, int]], str]:
    """Un coin entre deux photos : (preuve tenue, positions à la fin de chaque instant intérieur, raison). Les
    instants à moins de 2 s d'une photo peuvent déjà y être comptés (avant) ou n'y être pas encore (après) : chaque
    rattachement est essayé, un seul résultat doit tenir."""
    s0, s1 = _q(s0), _q(s1)
    blocs = _par_instant(ts, [_q(a) for a in avant], [_q(b) for b in apres])
    n = len(blocs)
    entree = sum(1 for x, _ in blocs if x <= t0 + BORD_MS)
    sortie_ = sum(1 for x, _ in blocs if x >= t1 - BORD_MS)
    resultats: dict[tuple, list] = {}
    for j in range(entree + 1):
        if j:
            net = sum((b - a for _, fl in blocs[:j] for a, b in fl), Decimal(0))
            prefixe = _chainer(s0 - net, blocs[:j])
            if prefixe is None or prefixe[-1][1] != s0:
                continue
        for k in range(sortie_ + 1):
            if j > n - k:
                continue
            milieu = _chainer(s0, blocs[j:n - k])
            if milieu is None or (milieu[-1][1] if milieu else s0) != s1:
                continue
            if k and _chainer(s1, blocs[n - k:]) is None:
                continue
            # un instant du bloc de la photo peut venir APRÈS elle (elle ne le compte pas encore) : il reste dans la
            # chaîne ; deux rattachements ne diffèrent que s'ils donnent une autre trajectoire après la photo
            avant_photo = [p for x, p, _ in milieu if x <= t0]
            trace = (avant_photo[-1] if avant_photo else s0, tuple(m for m in milieu if m[0] > t0))
            resultats.setdefault(trace, milieu)
    if len(resultats) == 1:
        return True, list(resultats.popitem()[1]), ""
    if resultats:
        return False, [], "plusieurs rattachements aux photos"
    return False, [], ("la position change sans aucun fill" if not blocs
                       else "chaîne rompue ou photo contredite (fill manquant)")


def prouver_paquet(t: pa.Table | None, etat0: dict[str, dict[str, Decimal]], etat1: dict[str, dict[str, Decimal]],
                   paquet: list[str], t0: int, t1: int, instants0: dict[str, int] | None = None,
                   instants1: dict[str, int] | None = None) -> tuple[dict[str, dict[str, list]], collections.Counter]:
    """Comptes prouvés -> coin -> [(instant, position à la fin de l'instant, nombre de fills)] ; raisons des rejets.
    ``instants0`` / ``instants1`` : instant de la photo PAR compte (photo par l'API), sinon ``t0`` / ``t1`` pour tous."""
    raisons: collections.Counter = collections.Counter()
    par_compte: dict[str, dict[str, list]] = {u: {} for u in paquet}
    rejetes: set[str] = set()
    vus: dict[str, set[str]] = collections.defaultdict(set)
    if t is not None:
        bornes, ts, avant, apres, suit = _groupes(t)
        adresse, coin = t.column("address"), t.column("coin")
        for g in range(len(bornes) - 1):
            a, b = int(bornes[g]), int(bornes[g + 1])
            u, c = adresse[a].as_py(), coin[a].as_py()
            u0 = instants0.get(u, t0) if instants0 else t0
            u1 = instants1.get(u, t1) if instants1 else t1
            if instants0 or instants1:                 # seulement les fills autour de la fenêtre de CE compte
                x = ts[a:b]
                a, b = (a + int(np.searchsorted(x, u0 - BORD_MS, "left")),
                        a + int(np.searchsorted(x, u1 + BORD_MS, "right")))
                if a >= b:                             # aucun fill : comparé plus bas, photo contre photo
                    continue
            vus[u].add(c)
            if u in rejetes:
                continue
            s0, s1 = etat0.get(u, {}).get(c, Decimal(0)), etat1.get(u, {}).get(c, Decimal(0))
            simple = (bool(suit[a + 1:b].all()) and ts[a] > u0 + BORD_MS and ts[b - 1] < u1 - BORD_MS
                      and _q(avant[a].as_py()) == _q(s0) and _q(apres[b - 1].as_py()) == _q(s1))
            if simple:                             # chaîne continue dans l'ordre (instant, trade_id) : fin de chaque instant
                x = ts[a:b]
                derniers = np.flatnonzero(np.append(x[1:] != x[:-1], True))
                nombres = np.diff(np.append(-1, derniers))
                par_compte[u][c] = [(int(x[i]), apres[a + int(i)].as_py(), int(k))
                                    for i, k in zip(derniers, nombres, strict=True)]
                continue
            ok, instants, raison = prouver_groupe(s0, s1, [int(v) for v in ts[a:b]], avant.slice(a, b - a).to_pylist(),
                                                  apres.slice(a, b - a).to_pylist(), u0, u1)
            if not ok:
                rejetes.add(u)
                raisons[raison] += 1
                continue
            par_compte[u][c] = instants
    for u in paquet:
        if u in rejetes:
            continue
        for c in set(etat0.get(u, {})) | set(etat1.get(u, {})):
            if c in vus[u]:
                continue
            if _q(etat0.get(u, {}).get(c, Decimal(0))) != _q(etat1.get(u, {}).get(c, Decimal(0))):
                rejetes.add(u)
                raisons["la position change sans aucun fill"] += 1
                break
    for u in rejetes:
        par_compte.pop(u, None)
    return par_compte, raisons


def lignes_du_jour(jour: str, prouves: dict[str, dict[str, list]], etat0: dict[str, dict[str, Decimal]]) -> list[dict]:
    m0 = int(dt.datetime.fromisoformat(jour).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
    m1 = m0 + JOUR_MS
    sortie = []
    for u in sorted(prouves):
        for c in sorted(set(prouves[u]) | set(etat0.get(u, {}))):
            instants = prouves[u].get(c, [])
            pos = etat0.get(u, {}).get(c, Decimal(0))
            for x, p, _ in instants:
                if x >= m0:
                    break
                pos = p
            if pos:
                sortie.append({"user": u, "coin": c, "ts_ms": m0, "genre": "etat_00h_utc", "fills": 0, "szi": _q(pos)})
            for x, p, n in instants:
                if m0 <= x < m1:
                    sortie.append({"user": u, "coin": c, "ts_ms": x, "genre": "apres_instant", "fills": n, "szi": _q(p)})
    return sortie


def perimer(root: Path, rel: str, ancien: dict[str, Any]) -> str:
    """Range un jour fait sous une règle plus ancienne sous ``jours/versions/<sha12>/`` : gardé sur le disque avec son
    entrée du manifeste, marqué PÉRIMÉ (jamais admis au coffre), jamais supprimé."""
    import datetime as _dt
    import os

    nouveau = f"jours/versions/{str(ancien['sha256'])[:12]}/{Path(rel).name}"
    src, dst = Path(root) / TD.DOSSIER / SOURCE / rel, Path(root) / TD.DOSSIER / SOURCE / nouveau
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src, dst)
    man = TD.manifeste(root, SOURCE)
    man["fichiers"].pop(rel, None)
    man["fichiers"][nouveau] = {**ancien, "statut": "PERIME", "version_de": rel,
                                "perime_car": f"règle {ancien.get('version_regle', 1)} remplacée par la règle {VERSION_REGLE}",
                                "remplace_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
    if TD._cle(root, SOURCE) not in TD._LOTS:             # dans un lot, le manifeste est écrit à la sortie du lot
        TD._ecrire_manifeste(root, SOURCE, man)
    return nouveau


def _paquets(adresses: list[str], lignes_estimees: int) -> list[list[str]]:
    try:
        import psutil
        libre = psutil.virtual_memory().available
    except Exception:  # noqa: BLE001
        libre = 4e9
    k = max(1, math.ceil(lignes_estimees * 400 / max(libre * 0.25, 1e8)))
    return [adresses[i::k] for i in range(k)]


def executer(root: Path, *, adresses: set[str] | None = None, dire=print) -> dict[str, Any]:
    import hydromancer_fills as HF

    root = Path(root)
    adresses = HF.adresses_du_labo(root) if adresses is None else set(adresses)
    compte: dict[str, Any] = {"fenetres": 0, "fenetres_en_attente": 0, "jours_ecrits": 0, "deja_faits": 0,
                              "comptes_prouves": 0, "comptes_rejetes": 0, "perimes": 0}
    liste, compte_photos = toutes_les_photos(root, adresses, dire)
    compte.update(compte_photos)
    valides = {rel: m for rel, m in (TD.manifeste(root, SOURCE).get("fichiers") or {}).items()
               if m.get("statut") == TD.VALIDE and rel.startswith("jours/") and "/versions/" not in rel}
    faits = {rel for rel, m in valides.items() if m.get("version_regle") == VERSION_REGLE}
    for f in fenetres(liste):
        compte["fenetres"] += 1
        a_faire = [j for j in f["jours"] if f"jours/{j}.parquet" not in faits]
        compte["deja_faits"] += len(f["jours"]) - len(a_faire)
        if not a_faire:
            continue
        t0, t1 = f["avant"]["ts_ms"], f["apres"].get("ts_max_ms", f["apres"]["ts_ms"])
        i0, i1 = f["avant"].get("instants"), f["apres"].get("instants")
        chemins, sources, manquants = fichiers_de_fills(root, t0, t1)
        if manquants:
            compte["fenetres_en_attente"] += 1
            dire(f"  {f['avant']['jour']} -> {f['apres']['jour']} : en attente des fills de {len(manquants)} jour(s) "
                 f"({manquants[0]} ... {manquants[-1]})")
            continue
        couverts = comptes_couverts(root, sources)
        if couverts is None:
            compte["fenetres_en_attente"] += 1
            dire(f"  {f['avant']['jour']} -> {f['apres']['jour']} : liste des comptes filtrés introuvable : en attente")
            continue
        hors_liste = len(adresses - couverts)
        compte["comptes_hors_liste"] = compte.get("comptes_hors_liste", 0) + hors_liste
        photographies = adresses & couverts
        for i in (i0, i1):                       # photo par l'API : un compte qui n'a pas répondu n'a pas de photo
            if i is not None:
                photographies &= set(i)
        hors_photo = len(adresses & couverts) - len(photographies)
        compte["comptes_hors_photo"] = compte.get("comptes_hors_photo", 0) + hors_photo
        etat0, etat1 = etat_photo(f["avant"], adresses), etat_photo(f["apres"], adresses)
        lignes_estimees = sum(pq.ParquetFile(x).metadata.num_rows for x in chemins)
        prouves: dict[str, dict[str, list]] = {}
        raisons: collections.Counter = collections.Counter()
        concernes = sorted(photographies)
        for paquet in _paquets(concernes, lignes_estimees):
            p, r = prouver_paquet(_lire_paquet(chemins, paquet, t0, t1), etat0, etat1, paquet, t0, t1, i0, i1)
            prouves.update({u: v for u, v in p.items() if v or etat0.get(u) or etat1.get(u)})
            raisons.update(r)
        rejetes = sum(raisons.values())
        dossier = root / TD.DOSSIER / SOURCE / "jours"
        with TD.lot(root, SOURCE):
            for jour in a_faire:
                lignes = lignes_du_jour(jour, prouves, etat0)
                table = pa.Table.from_pylist(lignes, schema=SCHEMA)
                rel = f"jours/{jour}.parquet"
                cible = dossier / f"{jour}.parquet"
                if rel in valides and cible.is_file():
                    perimer(root, rel, valides[rel])
                    compte["perimes"] += 1
                cible.parent.mkdir(parents=True, exist_ok=True)
                tmp = cible.with_suffix(".part")
                pq.write_table(table, tmp, **TD.reglage_parquet(table))   # 13/12 : compressé fort en amont
                tmp.replace(cible)
                TD.inscrire(root, SOURCE, rel, TD.sha256_fichier(cible), cible.stat().st_size, {
                    "jour": jour, "regle": REGLE, "version_regle": VERSION_REGLE, "lignes": table.num_rows,
                    "ancre_avant": _ancre(f["avant"]), "ancre_apres": _ancre(f["apres"]),
                    "source_ancres": "ProbioticFarmer snapshots_perp (MIT) ; Hydromancer snapshots/positions_* (CC BY "
                                     "4.0), instant déduit des fills ; photo par l'API publique d'Hyperliquid, "
                                     "instant par compte ; place principale",
                    "sources_fills": sources, "comptes_prouves": len(prouves), "comptes_rejetes": rejetes,
                    "comptes_hors_liste": hors_liste, "comptes_hors_photo": hors_photo,
                    "raisons_des_rejets": dict(raisons.most_common(10)),
                    "motifs": [] if prouves else ["aucun compte prouvé sur la fenêtre"]})
                compte["jours_ecrits"] += 1
        compte["comptes_prouves"] += len(prouves)
        compte["comptes_rejetes"] += rejetes
        dire(f"  {f['avant']['jour']} -> {f['apres']['jour']} : {len(a_faire)} jour(s) écrits ; {len(prouves)} comptes "
             f"prouvés, {rejetes} rejetés ({dict(raisons.most_common(3))})")
    return compte
