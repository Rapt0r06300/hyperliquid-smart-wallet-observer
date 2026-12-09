"""X-11 (#372) — L'ENREGISTREUR de la carte des liquidations. Le chaînon qui manquait.

`market/liquidation_map.py` (l'instrument) disait lui-même : « l'instrument existe, la mesure
PAS — on n'a jamais enregistré `liquidationPx`, donc aucun historique ». L'observer construisait
la carte À CHAQUE observation… et la jetait. Une capacité présente, un chaînon manquant,
personne qui se plaint.

Ce module écrit chaque snapshot de grappes dans une base SQLite DÉDIÉE
(`runtime/data/liquidation_map.sqlite3` — séparée de la base principale : le bloat SQLite a
déjà fait crasher un run de 48 h). C'est cette table que `backtesting/liquidation_cascade.py`
(markout sur MID, ≥ 20 événements, un négatif TUE la piste) consommera quand l'historique
existera. Les 4 pièges de la piste restent affichés dans la doc de mesure — rien n'est promis.

⚠️ La carte est BORGNE par construction : on ne voit `liquidationPx` que des wallets suivis.
C'est une borne basse, jamais une image fidèle. La table enregistre ce qu'on VOIT, rien d'autre.

Read-only / paper-only : on ÉCRIT une observation, on ne passe aucun ordre.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable, Mapping

DB_RELPATH = Path("runtime") / "data" / "liquidation_map.sqlite3"
#: 9/12/2026 (#364, « TOUTE donnée, même dérivée, passe par le Certificateur ») : la base n'est pas lisible par le
#: Certificateur. Chaque grappe est donc VERSÉE, en ajout seul, dans ce ruban, que le scelleur scelle SUR PLACE sous la
#: famille ``grappe_liquidation``. L'enregistreur ne scelle jamais lui-même ; rien n'est retiré de la base.
RUBAN_RELPATH = Path("runtime") / "research_lab" / "data" / "liquidations" / "grappes_liquidation.jsonl"
SCHEMA_RUBAN = "grappe_liquidation.v1"
_COLONNES = ("id", "ts_ms", "session_id", "coin", "prix", "sens", "notionnel_usd", "n_wallets", "distance_bps")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS grappe_snapshots (
    id INTEGER PRIMARY KEY,
    ts_ms INTEGER NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    coin TEXT NOT NULL,
    prix REAL NOT NULL,
    sens TEXT NOT NULL,
    notionnel_usd REAL NOT NULL,
    n_wallets INTEGER NOT NULL,
    distance_bps REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_grappe_coin_ts ON grappe_snapshots(coin, ts_ms);
CREATE INDEX IF NOT EXISTS ix_grappe_ts ON grappe_snapshots(ts_ms);
"""


def _db_path(root: str | Path = ".") -> Path:
    return Path(root) / DB_RELPATH


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=10.0)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript(_SCHEMA)
    return con


def rows_depuis_grappes(grappes: Iterable[Any], *, ts_ms: int, session_id: str) -> list[tuple]:
    """PUR. Accepte les objets `Grappe` (attributs) ou leurs dicts (`as_dict`). Une grappe
    illisible est ÉCARTÉE — on n'enregistre jamais une valeur devinée."""
    rows: list[tuple] = []
    for g in grappes:
        src: Mapping[str, Any]
        if isinstance(g, Mapping):
            src = g
        else:
            src = {k: getattr(g, k, None) for k in ("coin", "prix", "sens", "notionnel_usd", "n_wallets", "distance_bps")}
        try:
            coin = str(src.get("coin") or "").upper()
            prix = float(src["prix"])
            sens = str(src.get("sens") or "")
            notionnel = float(src["notionnel_usd"])
            n_wallets = int(src["n_wallets"])
            distance = float(src["distance_bps"])
        except (KeyError, TypeError, ValueError):
            continue
        if not coin or sens not in ("SELL", "BUY") or prix <= 0:
            continue
        rows.append((int(ts_ms), str(session_id or ""), coin, prix, sens, notionnel, n_wallets, distance))
    return rows


def enregistrer_grappes(grappes: Iterable[Any], *, root: str | Path = ".",
                        ts_ms: int | None = None, session_id: str = "",
                        db_path: str | Path | None = None) -> int:
    """Écrit un snapshot. Retourne le nombre de lignes écrites (0 = rien à cartographier)."""
    rows = rows_depuis_grappes(grappes, ts_ms=int(ts_ms or time.time() * 1000), session_id=session_id)
    if not rows:
        return 0
    path = Path(db_path) if db_path else _db_path(root)
    con = _connect(path)
    try:
        with con:
            con.executemany(
                "INSERT INTO grappe_snapshots(ts_ms, session_id, coin, prix, sens, notionnel_usd, n_wallets, distance_bps)"
                " VALUES (?,?,?,?,?,?,?,?)", rows)
    finally:
        con.close()
    if db_path is None:              # seule la VRAIE base du projet alimente le ruban (une base d'essai, jamais)
        try:
            synchroniser_ruban(root=root)
        except OSError as erreur:    # la base garde tout : le prochain versement rattrape (par numéro de ligne)
            print(f"[liquidation_recorder] ruban non mis à jour ({erreur}) : rattrapé au prochain versement")
    return len(rows)


def _dernier_id_du_ruban(ruban: Path) -> int:
    """Le plus grand numéro de ligne déjà versé (0 si rien). Lit la fin du fichier ; une ligne coupée est sautée."""
    if not ruban.exists():
        return 0
    with ruban.open("rb") as f:
        f.seek(0, 2)
        taille = f.tell()
        f.seek(max(0, taille - (1 << 16)))
        fin = f.read()
    lignes = fin.splitlines() if taille <= (1 << 16) else fin.splitlines()[1:]
    for ligne in reversed(lignes):
        try:
            return int(json.loads(ligne)["id"])
        except (ValueError, KeyError, TypeError):
            continue
    dernier = 0                      # aucune ligne lisible dans la fin : on relit tout le ruban
    with ruban.open("rb") as f:
        for ligne in f:
            try:
                dernier = max(dernier, int(json.loads(ligne)["id"]))
            except (ValueError, KeyError, TypeError):
                continue
    return dernier


def synchroniser_ruban(*, root: str | Path = ".", db_path: str | Path | None = None,
                       ruban_path: str | Path | None = None) -> int:
    """Verse dans le ruban, en AJOUT SEUL, les grappes de la base pas encore versées (numéro de ligne croissant).
    Rend le nombre de grappes versées. Une dernière ligne coupée (arrêt brutal) n'est jamais prolongée : le versement
    repart sur une ligne neuve et la ligne coupée reste telle quelle (le Certificateur la refusera, avec son motif)."""
    path = Path(db_path) if db_path else _db_path(root)
    ruban = Path(ruban_path) if ruban_path else Path(root) / RUBAN_RELPATH
    if not path.exists():
        return 0
    dernier = _dernier_id_du_ruban(ruban)
    con = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        lignes = con.execute(f"SELECT {', '.join(_COLONNES)} FROM grappe_snapshots WHERE id > ? ORDER BY id",
                             (dernier,)).fetchall()
    finally:
        con.close()
    if not lignes:
        return 0
    ruban.parent.mkdir(parents=True, exist_ok=True)
    coupee = False
    if ruban.exists() and ruban.stat().st_size:
        with ruban.open("rb") as f:
            f.seek(-1, 2)
            coupee = f.read(1) != b"\n"
    texte = "".join(json.dumps({"schema_version": SCHEMA_RUBAN, "source": "liquidation_map",
                                **dict(zip(_COLONNES, ligne, strict=True)), "read_only": True, "real_execution": False},
                               ensure_ascii=False, separators=(",", ":")) + "\n" for ligne in lignes)
    with ruban.open("ab") as f:
        f.write((("\n" if coupee else "") + texte).encode("utf-8"))
        f.flush()
    return len(lignes)


def resume_historique(*, root: str | Path = ".", db_path: str | Path | None = None) -> dict[str, Any]:
    """LE LECTEUR du recorder : combien d'histoire a-t-on VRAIMENT ? (Sans historique,
    la mesure `liquidation_cascade` est impossible — et on le DIT au lieu de l'inventer.)"""
    path = Path(db_path) if db_path else _db_path(root)
    if not path.exists():
        return {"snapshots": 0, "coins": 0, "premier_ts_ms": None, "dernier_ts_ms": None,
                "heures_couvertes": 0.0, "verdict": "AUCUN_HISTORIQUE_LA_MESURE_EST_IMPOSSIBLE"}
    con = _connect(path)
    try:
        n, coins, tmin, tmax = con.execute(
            "SELECT COUNT(*), COUNT(DISTINCT coin), MIN(ts_ms), MAX(ts_ms) FROM grappe_snapshots"
        ).fetchone()
        heures = round(((tmax or 0) - (tmin or 0)) / 3_600_000.0, 2) if n else 0.0
        return {
            "snapshots": int(n or 0), "coins": int(coins or 0),
            "premier_ts_ms": tmin, "dernier_ts_ms": tmax, "heures_couvertes": heures,
            "verdict": ("HISTORIQUE_EN_CONSTITUTION" if n else "AUCUN_HISTORIQUE_LA_MESURE_EST_IMPOSSIBLE"),
            "real_execution": False,
        }
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    import argparse, json as _json
    p = argparse.ArgumentParser(description="Historique de la carte des liquidations (X-11, read-only)")
    p.add_argument("--root", default=".")
    p.add_argument("--report", action="store_true")
    p.add_argument("--verser-ruban", action="store_true",
                   help="verse dans le ruban du Certificateur les grappes pas encore versées (ajout seul, 9/12/2026)")
    args = p.parse_args(argv)
    if args.verser_ruban:
        print(f"{synchroniser_ruban(root=args.root)} grappe(s) versée(s) dans {RUBAN_RELPATH.as_posix()}")
    print(_json.dumps(resume_historique(root=args.root), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
