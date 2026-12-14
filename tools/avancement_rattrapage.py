#!/usr/bin/env python3
"""L'AVANCEMENT DU RATTRAPAGE, consultable a tout moment. Aucune passe n'est lancee ici.

POURQUOI. La passe de rattrapage etait **muette** : verifie le 15/11, **zero octet de sortie en une
heure**, parce que son seul resume arrivait APRES l'epuisement du budget — jusqu'a 8 h plus tard.
Un rattrapage qui ne dit rien pendant huit heures est indistinguable d'un rattrapage MORT, et on ne
peut decider ni d'attendre ni de relancer sans le savoir.

La passe affiche desormais une ligne par coin. Cet outil repond a l'autre besoin : **ou en est-on,
maintenant, sans attendre la prochaine ligne.** Il lit l'etat et le coffre, et ne touche a rien.

CE QU'IL DIT, ET QUI N'EST PAS EVIDENT : le funding peut remonter a trois ans, mais **les bougies
s'arretent a 211 jours** — limite reelle de `candleSnapshot`, pas une borne inventee. La strategie a
besoin des DEUX. L'outil affiche donc separement ce qui est collecte et ce qui est EXPLOITABLE.

PAPER / lecture seule.

14/12/2026 — L'ECRAN D'ETAT FIGEAIT. `LANCER_COLLECTEURS_COPY_VAULT.cmd --status` mettait 261 s, dont plus de 4 min
ici : chaque appel relisait TOUS les rubans du coffre (869 de bougies, 426 Mo compresses ; 141 de funding, 62 Mo),
et deux fois chacun. Un ruban scelle ne change plus : son resume (heure la plus ancienne par coin, heures presentes
par pas) est garde avec sa taille et sa date dans `runtime/data/avancement_rattrapage_cache.json` (seule ecriture
de l'outil, hors coffre). Un ruban nouveau ou modifie est relu, une seule fois par famille. Chiffres identiques a
l'ancien code (tests/test_avancement_rattrapage.py le recopie comme reference).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

try:                      # 3 a 5 fois plus rapide ; tout refus retombe sur json.loads (memes valeurs, meme tolerance)
    import orjson as _orjson
except ImportError:       # pragma: no cover - orjson est installe dans tools/python
    _orjson = None

from hl_observer.datasets.flux_compresse import lister_rubans, ouvrir_lecture

RACINE = Path(__file__).resolve().parents[1]
ETAT = Path("runtime") / "data" / "backfill_candles_etat.json"
SHARDS = Path("runtime") / "coffre_certifie" / "local" / "shards"
SERIE = "funding"
CACHE = Path("runtime") / "data" / "avancement_rattrapage_cache.json"
TOUTES = "*"              # cle des heures de TOUTES les lignes ; un pas `p` (texte) est range sous "i:" + p


def _charger_ligne(ligne: str) -> Any:
    if _orjson is not None:
        try:
            return _orjson.loads(ligne)
        except ValueError:
            pass
    return json.loads(ligne)


def _en_plages(heures: set[int]) -> list[list[int]]:
    plages: list[list[int]] = []
    for h in sorted(heures):
        if plages and h == plages[-1][1] + 1:
            plages[-1][1] = h
        else:
            plages.append([h, h])
    return plages


def _depuis_plages(plages: list[list[int]]) -> set[int]:
    out: set[int] = set()
    for a, b in plages:
        out.update(range(a, b + 1))
    return out


def _resumer(f: Path, cle: str) -> tuple[dict[str, Any], bool]:
    """UNE lecture du ruban : heure la plus ancienne par coin (champ `ts_ms`) et heures presentes, en tout et par pas.

    Memes regles, ligne pour ligne, que les deux anciennes boucles. Rend (resume, complet) : un ruban illisible en
    cours de route garde ce qui a ete lu (comme avant) mais n'est pas mis en cache.
    """
    plus_ancien: dict[str, int] = {}
    heures: dict[str, set[int]] = {TOUTES: set()}
    try:
        with ouvrir_lecture(f, "rt", encoding="utf-8", errors="replace") as flux:
            for ligne in flux:
                if not ligne.strip().startswith("{"):
                    continue
                try:
                    o = _charger_ligne(ligne)
                except ValueError:
                    continue
                coin, ts = o.get("coin"), o.get("ts_ms")
                if coin and ts is not None:
                    with contextlib.suppress(TypeError, ValueError):
                        h = int(ts) // 3_600_000
                        if str(coin) not in plus_ancien or h < plus_ancien[str(coin)]:
                            plus_ancien[str(coin)] = h
                t = o.get(cle) or o.get("ts_ms") or o.get("open_ts_ms")
                if t:
                    with contextlib.suppress(TypeError, ValueError):
                        h = int(t) // 3_600_000
                        heures[TOUTES].add(h)
                        pas = o.get("interval")
                        if isinstance(pas, str):
                            heures.setdefault("i:" + pas, set()).add(h)
        complet = True
    except OSError:
        complet = False
    return {"plus_ancien": plus_ancien, "heures": {k: _en_plages(v) for k, v in heures.items()}}, complet


class CacheRubans:
    """Resumes des rubans, valides tant que (taille, date) du fichier n'ont pas change. `fichier=None` : en memoire."""

    def __init__(self, fichier: Path | None = None) -> None:
        self.fichier = fichier
        self.entrees: dict[str, dict[str, Any]] = {}
        if fichier is not None:
            with contextlib.suppress(OSError, ValueError, AttributeError, TypeError):
                lu = json.loads(Path(fichier).read_text(encoding="utf-8"))
                if lu.get("version") == 1 and isinstance(lu.get("rubans"), dict):
                    self.entrees = lu["rubans"]

    def resume(self, f: Path, cle: str) -> dict[str, Any]:
        try:
            st = f.stat()
        except OSError:
            return {"plus_ancien": {}, "heures": {}}
        nom = f"{os.path.abspath(f)}|{cle}"
        e = self.entrees.get(nom)
        if isinstance(e, dict) and e.get("taille") == st.st_size and e.get("mtime_ns") == st.st_mtime_ns:
            return e
        r, complet = _resumer(f, cle)
        if complet:
            self.entrees[nom] = {"taille": st.st_size, "mtime_ns": st.st_mtime_ns, **r}
        return r

    def enregistrer(self) -> None:
        """Ecrit le cache (atomique), sans les rubans qui n'existent plus (retires ou convertis en zstd)."""
        if self.fichier is None:
            return
        garde = {k: v for k, v in self.entrees.items() if os.path.isfile(k.rsplit("|", 1)[0])}
        fichier = Path(self.fichier)
        with contextlib.suppress(OSError):
            fichier.parent.mkdir(parents=True, exist_ok=True)
            tmp = fichier.with_name(fichier.name + ".tmp")
            tmp.write_text(json.dumps({"version": 1, "rubans": garde}, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, fichier)


def profondeur_depuis_coffre(dossier: Path, *, cache: CacheRubans | None = None) -> dict[str, float]:
    """Profondeur REELLE par coin, en jours : `maintenant - heure la plus ANCIENNE presente`.

    Seul le coffre porte cette information. L'etat du collecteur ne stocke que l'heure la plus
    RECENTE, qui mesure le retard et non la profondeur — confondre les deux faisait dire a cet
    outil l'inverse de la verite.
    """
    import time as _t
    maintenant_h = int(_t.time()) // 3600
    cache = cache if cache is not None else CacheRubans()
    plus_ancien: dict[str, int] = {}
    for f in lister_rubans(dossier) if dossier.is_dir() else ():
        # cle "ts_ms" : le meme resume sert aux heures du funding (une seule lecture du ruban)
        for coin, h in cache.resume(f, "ts_ms")["plus_ancien"].items():
            if coin not in plus_ancien or h < plus_ancien[coin]:
                plus_ancien[coin] = h
    return {c: (maintenant_h - h) / 24.0 for c, h in plus_ancien.items()}


def heures_scellees(dossier: Path, cle: str, *, interval: str | None = None,
                    cache: CacheRubans | None = None) -> set[int]:
    """Heures reellement PRESENTES dans le coffre — la seule chose que le labo lira.

    `interval` est OBLIGATOIRE pour la famille `candle` : elle melange 1 h, 5 m et 1 j, et ces pas
    n'ont pas du tout la meme profondeur (208 jours contre 1 101). Les confondre faisait annoncer
    des bougies « horaires » remontant a 2020.
    """
    if interval is not None and not isinstance(interval, str):
        raise TypeError("interval : un pas en texte (« 1h », « 1d ») ou None")
    cache = cache if cache is not None else CacheRubans()
    cle_heures = TOUTES if interval is None else "i:" + interval
    out: set[int] = set()
    for f in lister_rubans(dossier) if dossier.is_dir() else ():
        out |= _depuis_plages(cache.resume(f, cle).get("heures", {}).get(cle_heures, []))
    return out


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=str(RACINE))
    args = p.parse_args(argv)
    root = Path(args.root)
    maintenant = int(time.time() * 1000)

    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "tools"))
    try:
        from backfill_candles_vaults import (
            PROFONDEUR_FUNDING_MS,
            charger_univers,
            coins_suivis,
            filtrer_abonnables,
        )
    except ImportError as exc:
        print(f"[avancement] import impossible : {exc}")
        return 2

    coins, _ = filtrer_abonnables(coins_suivis(root), charger_univers(root))
    try:
        etat = json.loads((root / ETAT).read_text(encoding="utf-8"))
        derniers = etat.get("intervalles", {}).get(SERIE, {}) or {}
    except (OSError, ValueError, AttributeError):
        derniers = {}

    cible_j = PROFONDEUR_FUNDING_MS / 86_400_000
    # 15/11 — CORRECTION D'UN OUTIL QUI MENTAIT. La premiere version calculait
    # `(maintenant - derniers[coin])` en l'appelant « profondeur ». Or `derniers` stocke l'heure la
    # plus RECENTE recuperee : cette difference mesure donc **le RETARD**, exactement l'inverse.
    # Un coin qui venait de demarrer son rattrapage affichait 1 079 jours et paraissait parfait ;
    # un coin a jour affichait 0 et paraissait vide. **Un indicateur qui dit le contraire de ce
    # qu'il annonce est pire qu'absent.**
    # La profondeur REELLE est l'heure la plus ANCIENNE presente, et seul le coffre la porte.
    cache = CacheRubans(root / CACHE)
    profondeurs_par_coin = profondeur_depuis_coffre(root / SHARDS / "funding_history", cache=cache)
    profondeurs = [profondeurs_par_coin.get(c, 0.0) for c in coins]
    servis = [x for x in profondeurs if x > 0]
    retards = [((maintenant - int(d)) / 86_400_000) for d in derniers.values() if d]

    print("AVANCEMENT DU RATTRAPAGE DE FUNDING")
    print("=" * 70)
    print(f"  cible : {cible_j:.0f} jours par coin | {len(coins)} coins suivis")
    if not servis:
        cache.enregistrer()
        print("  aucun coin servi : la passe n'a pas encore tourne.")
        return 0
    servis.sort()
    atteints = sum(1 for x in servis if x >= cible_j * 0.95)
    print(f"  {len(servis)}/{len(coins)} coins ont du funding | "
          f"{atteints} ont atteint la cible")
    print(f"  PROFONDEUR (heure la plus ancienne du coffre) : min {servis[0]:.0f} j | "
          f"mediane {servis[len(servis) // 2]:.0f} j | max {servis[-1]:.0f} j")
    if retards:
        retards.sort()
        print(f"  retard (heure la plus recente) : mediane {retards[len(retards) // 2]:.1f} j "
              "— c'est autre chose, et le confondre faisait mentir cet outil")
    total = sum(servis)
    besoin = len(coins) * cible_j
    print(f"  avancement global : {total / besoin:.1%} "
          f"({total:.0f} jours-coins sur {besoin:.0f})")
    # barre, parce qu'un pourcentage seul se lit mal
    rempli = int(40 * min(1.0, total / besoin))
    print(f"  [{'#' * rempli}{'.' * (40 - rempli)}]")
    print()

    f_h = heures_scellees(root / SHARDS / "funding_history", "ts_ms", cache=cache)
    c_h = heures_scellees(root / SHARDS / "candle", "open_ts_ms", interval="1h", cache=cache)
    c_j = heures_scellees(root / SHARDS / "candle", "open_ts_ms", interval="1d", cache=cache)
    cache.enregistrer()
    if f_h and c_h:
        commun = f_h & (c_h | c_j)
        jour = lambda h: dt.datetime.utcfromtimestamp(h * 3600).date()
        print("  CE QUI EST COLLECTE, ET CE QUI EST EXPLOITABLE")
        print(f"    funding scelle : {len(f_h):>6} h ({len(f_h) / 24:>5.0f} j) "
              f"du {jour(min(f_h))} au {jour(max(f_h))}")
        print(f"    bougies 1 h    : {len(c_h):>6} h ({len(c_h) / 24:>5.0f} j) "
              f"du {jour(min(c_h))} au {jour(max(c_h))}")
        if c_j:
            print(f"    bougies 1 j    : {len(c_j):>6} j            "
                  f"du {jour(min(c_j))} au {jour(max(c_j))}  <- le pas PROFOND")
        print(f"    **INTERSECTION : {len(commun):>6} h ({len(commun) / 24:>5.0f} j)** "
              "<- la SEULE fenetre que la strategie peut mesurer")
        print()
        print("    Les bougies s'arretent a ~211 jours : c'est une limite REELLE de")
        print("    `candleSnapshot`, pas une borne inventee comme l'etait celle du funding.")
        print("    Le funding plus ancien sert a tester la PERSISTANCE du signal, pas le PnL.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
