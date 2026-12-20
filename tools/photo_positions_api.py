"""PHOTO DES POSITIONS de tous les comptes du labo par l'API publique d'Hyperliquid (13/12/2026). LECTURE SEULE.

    appelé par tools\\telecharger_donnees.py --jobs positions_api   (TELECHARGER_DONNEES.cmd)
    ou seul : tools\\python\\python.exe tools\\photo_positions_api.py

Pourquoi : la collecte en direct est arrêtée (13/12, accord de Florent) ; les photos téléchargées s'arrêtent au
17/11/2026 (Hydromancer) ; les fills d'après viennent de SQD Portal, complets. Pour PROUVER une position à partir des
fills, il faut une photo à chaque bout de la chaîne : celle-ci est la photo de fin (Florent, 13/12 : « il faut tout
avoir »).

Une requête ``clearinghouseState`` (poids 2) par compte, place principale ; budget public 1 200 de poids par minute
et par IP : 600 comptes par minute au plus, tenu avec 20 % de marge (~20 min pour 9 848 comptes). L'instant n'est
donc PAS le même pour tous : chaque compte garde le ``time`` que l'API rend avec SON état (``instant = PAR_COMPTE``).
Chaque taille est gardée telle que l'API l'écrit (chaîne), la réponse entière est gardée à côté (ndjson.gz). Un
compte qui ne répond pas est NOMMÉ dans le manifeste, jamais deviné. Une photo par jour (UTC) au plus.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import gzip
import io
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

sys.path[:0] = [str(Path(__file__).resolve().parent)]
import telecharger_donnees as TD  # noqa: E402

SOURCE = "photo_positions_api"
URL = "https://api.hyperliquid.xyz/info"
POIDS = 2                       # clearinghouseState
BUDGET_POIDS_MIN = 1200         # par minute et par IP (documentation publique d'Hyperliquid)
PAUSE_S = 60.0 / (BUDGET_POIDS_MIN / POIDS) * 1.2
#: 19/12/2026 : le budget de l'IP est PARTAGÉ avec les collecteurs rallumés le 16/12, qui en déclarent ~880 sur 1 200
#: (``runtime/data/rest_budget.json``, poids réel sur 60 s, ``hl_observer.ops.budget_rest``). La photo prend le RESTE,
#: moins une marge, jamais moins que le plancher (60 comptes par minute : ~2 h 45 pour 9 848 comptes, 880 + 120 < 1 200),
#: jamais plus vite que ``PAUSE_S``. Sans budget connu : ``PAUSE_S`` ; budget illisible : le plancher.
FICHIER_BUDGET = Path("runtime") / "data" / "rest_budget.json"
SOURCE_BUDGET = "photo_positions_api"
MARGE_POIDS_MIN = 240.0
PLANCHER_POIDS_MIN = 120.0
FRAICHEUR_BUDGET_S = 300.0
RELIRE_LE_BUDGET_TOUS_LES = 100
ESSAIS = 4
#: coupure durable : ~20 s d'essais par compte feraient durer la photo des dizaines d'heures ; arrêt sans rien écrire
ECHECS_DE_SUITE = 25
SCHEMA_POSITIONS = pa.schema([("user", pa.string()), ("market", pa.string()), ("size", pa.string()),
                              ("time_ms", pa.int64())])
SCHEMA_COMPTES = pa.schema([("user", pa.string()), ("time_ms", pa.int64()), ("positions", pa.int32()),
                            ("account_value", pa.string())])


def _lisible(r: Any) -> bool:
    return (isinstance(r, dict) and isinstance(r.get("time"), int) and isinstance(r.get("assetPositions"), list)
            and all(isinstance(p, dict) and isinstance(p.get("position"), dict) and p["position"].get("coin")
                    and isinstance(p["position"].get("szi"), str) for p in r["assetPositions"]))


def pause_selon_le_budget(root: Path, *, maintenant_s: float | None = None) -> float:
    """La pause entre deux requêtes qui laisse aux collecteurs le poids qu'ils déclarent (mesures de moins de 5 min)."""
    t = time.time() if maintenant_s is None else float(maintenant_s)
    plancher = 60.0 / (PLANCHER_POIDS_MIN / POIDS)
    try:
        budget = json.loads((Path(root) / FICHIER_BUDGET).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return PAUSE_S
    except (OSError, ValueError):
        return plancher
    if not isinstance(budget, dict):
        return plancher
    pris, frais = 0.0, False
    for nom, e in budget.items():
        if nom == SOURCE_BUDGET or not isinstance(e, dict):
            continue
        try:
            age_s = t - float(e["ts_ms"]) / 1000.0
            poids = float(e["poids_par_min_moyen"])
        except (KeyError, TypeError, ValueError):
            continue
        if -60.0 <= age_s <= FRAICHEUR_BUDGET_S and poids == poids:      # poids == poids : écarte NaN
            pris += max(0.0, poids)
            frais = True
    if not frais:
        return PAUSE_S
    libre = max(PLANCHER_POIDS_MIN, BUDGET_POIDS_MIN - pris - MARGE_POIDS_MIN)
    return max(PAUSE_S, 60.0 / (libre / POIDS))


def _deja_fait(root: Path, jour: str) -> bool:
    return any(rel.startswith(f"photos/{jour}/positions_") and m.get("statut") == TD.VALIDE
               for rel, m in TD.manifeste(root, SOURCE)["fichiers"].items())


def photo(root: Path, adresses: set[str], *, demander: Callable[[str], Any],
          maintenant_ms: Callable[[], int] = lambda: int(time.time() * 1000),
          dormir: Callable[[float], None] = time.sleep, pause_s: float | Callable[[], float] = PAUSE_S,
          afficher: Callable[[str], None] = lambda s: None) -> dict[str, Any]:
    root = Path(root)
    debut = maintenant_ms()
    jour = dt.datetime.fromtimestamp(debut / 1000, dt.timezone.utc).date().isoformat()
    if _deja_fait(root, jour):
        return {"deja_fait": True, "jour": jour}
    positions: list[dict[str, Any]] = []
    comptes: list[dict[str, Any]] = []
    brut: list[bytes] = []
    erreurs: list[str] = []
    suivantes = sorted(adresses)
    dernier = [float("-inf")]
    de_suite = 0
    lire_la_pause = pause_s if callable(pause_s) else (lambda: float(pause_s))
    pause = [lire_la_pause()]                    # 19/12/2026 : relue tous les RELIRE_LE_BUDGET_TOUS_LES comptes

    def au_rythme() -> None:                     # de début de requête à début de requête : la latence compte
        attente = dernier[0] + pause[0] - maintenant_ms() / 1000
        if attente > 0:
            dormir(attente)
        dernier[0] = maintenant_ms() / 1000
    for n, adresse in enumerate(suivantes, start=1):
        if n > 1 and (n - 1) % RELIRE_LE_BUDGET_TOUS_LES == 0:
            pause[0] = lire_la_pause()
        rep = None
        for essai in range(ESSAIS):
            au_rythme()
            try:
                r = demander(adresse)
            except Exception:  # noqa: BLE001 - coupure ou refus : on réessaie, puis le compte est NOMMÉ en échec
                dormir(2.0 * (essai + 1))
                continue
            if _lisible(r):
                rep = r
                break
        if rep is None:
            erreurs.append(adresse)
            de_suite += 1
            if de_suite >= ECHECS_DE_SUITE:
                afficher(f"    {de_suite} comptes en échec d'affilée : réseau ou API indisponible, arrêt sans photo "
                         f"partielle (la photo du jour pourra être reprise)")
                return {"jour": jour, "arret": "réseau ou API indisponible", "comptes_tentes": n,
                        "erreurs": erreurs}
            continue
        de_suite = 0
        for p in rep["assetPositions"]:
            positions.append({"user": adresse, "market": p["position"]["coin"], "size": p["position"]["szi"],
                              "time_ms": rep["time"]})
        comptes.append({"user": adresse, "time_ms": rep["time"], "positions": len(rep["assetPositions"]),
                        "account_value": str((rep.get("marginSummary") or {}).get("accountValue"))})
        brut.append(json.dumps({"user": adresse, "recu_ms": maintenant_ms(), "reponse": rep}, ensure_ascii=False,
                               separators=(",", ":")).encode("utf-8"))
        if n % 500 == 0:
            afficher(f"    {n}/{len(suivantes)} comptes photographiés ({len(erreurs)} en échec)")
    fin = maintenant_ms()
    meta = {"jour": jour, "debut_ms": debut, "fin_ms": fin, "instant": "PAR_COMPTE", "comptes": len(comptes),
            "comptes_demandes": len(suivantes), "erreurs": erreurs, "url": URL, "requete": "clearinghouseState",
            "place": "principale (sans les places HIP-3)", "licence": "API publique d'Hyperliquid, lecture seule"}
    dossier = f"photos/{jour}"
    for nom, lignes, schema in ((f"positions_{debut}.parquet", positions, SCHEMA_POSITIONS),
                                (f"comptes_{debut}.parquet", comptes, SCHEMA_COMPTES)):
        table = pa.Table.from_pylist(lignes, schema=schema)
        buf = io.BytesIO()
        pq.write_table(table, buf, **TD.reglage_parquet(table))
        TD.verser(root, SOURCE, dossier, nom, buf.getvalue(), {**meta, "lignes": table.num_rows})
    TD.verser(root, SOURCE, dossier, f"brut_{debut}.ndjson.gz",
              gzip.compress(b"\n".join(brut) + b"\n", compresslevel=9, mtime=0), {**meta, "lignes": len(brut)})
    return {"jour": jour, "comptes": len(comptes), "positions": len(positions), "erreurs": erreurs,
            "duree_s": round((fin - debut) / 1000)}


def lancer(root: Path, client: Any, *, afficher: Callable[[str], None] = print) -> dict[str, Any]:
    import hydromancer_fills as HF

    def demander(adresse: str) -> Any:
        for _ in range(6):
            r = client.post(URL, json={"type": "clearinghouseState", "user": adresse}, headers=TD.ENTETES, timeout=30)
            if r.status_code == 429:                 # le budget de l'IP est partagé : on attend, sans compter d'essai
                time.sleep(10)
                continue
            r.raise_for_status()
            with contextlib.suppress(Exception):     # le budget commun : ne bloque ni ne lève jamais
                from hl_observer.ops import budget_rest
                budget_rest.compter("clearinghouseState", source=SOURCE_BUDGET, root=Path(root))
            return r.json()
        raise RuntimeError("429 répétés")
    adresses = HF.adresses_du_labo(root)
    pause = pause_selon_le_budget(root)
    afficher(f"  {len(adresses)} comptes, ~{len(adresses) * pause / 60:.0f} min au rythme laissé par les collecteurs "
             f"(budget de l'API partagé, relu tous les {RELIRE_LE_BUDGET_TOUS_LES} comptes)")
    return photo(root, adresses, demander=demander, afficher=afficher, pause_s=lambda: pause_selon_le_budget(root))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--racine", default=str(TD.RACINE))
    a = p.parse_args(argv)
    import httpx
    with httpx.Client() as c:
        r = lancer(Path(a.racine), c)
    print(json.dumps({k: (v if k != "erreurs" else len(v)) for k, v in r.items()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
