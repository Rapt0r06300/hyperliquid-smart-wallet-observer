#!/usr/bin/env python3
"""CARTE DES TROUS DU COFFRE, À LA SECONDE (5/12/2026).

DEMANDE DE FLORENT, le 5/12/2026 : « Il manque énormément de chose sur rattrapage cmd qui se lance avec certification.
Déjà il ne vérifie pas les données du coffre, ensuite il faut vraiment chercher comme reproduire les données à la
seconde, d'où le nom rattrapage il doit faire en sorte que tout le coffre fort n'ai aucun trou dans aucune donnée ! »

CE QUE LE RATTRAPAGE NE VOYAIT PAS. Il ne lisait que la première et la dernière bougie de chaque coin : un trou au
MILIEU d'une série restait invisible, et aucune autre famille (carnets, meilleurs prix, trades, contextes, fills des
leaders…) n'était regardée.

CE QUE FAIT CETTE CARTE. Elle lit CHAQUE ligne de CHAQUE fragment du coffre, avec les fonctions du Certificateur
(`_charger_json`, `_ts_primaire` : la même horloge que l'index), et note :
* chaque SECONDE où la famille a au moins une donnée ;
* chaque MINUTE où chaque coin a au moins une donnée.
Puis, famille par famille et coin par coin, les TROUS : les intervalles sans aucune donnée entre la première et la
dernière, à la seconde près. Un fragment scellé ne change plus : son résultat est gardé en cache (clé = chemin,
taille, date), seul ce qui est nouveau est relu. LECTURE SEULE du coffre.

Ce qu'elle ne fait PAS : décider qu'un silence est un trou pour une famille d'ÉVÉNEMENTS (fills, liquidations,
mouvements de fonds) — un leader qui ne trade pas ne laisse aucune ligne. Ces familles sont vérifiées autrement :
contre la source elle-même (voir `rattrapage_trous.py`).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import TimeoutError as AttenteFuture
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

SCHEMA = "hypersmart.carte_des_trous.v1"
SORTIE = Path("runtime") / "data" / "rattrapage_carte_des_trous.json"
CACHE = Path("runtime") / "data" / "rattrapage_carte_cache.jsonl"
#: horodatages plausibles (ms) : avant 2024 ou après 2031, la ligne ne date rien
TS_MIN_PLAUSIBLE = 1_704_067_200_000
TS_MAX_PLAUSIBLE = 1_924_992_000_000
#: un trou de famille commence à 60 secondes sans aucune donnée ; un trou de coin à 2 minutes
SEUIL_TROU_FAMILLE_S = 60
SEUIL_TROU_COIN_MIN = 2

#: familles d'ÉVÉNEMENTS : un silence n'y est pas un trou (rien à dater quand rien ne se passe)
EVENEMENTS = frozenset({"fills_forward", "fills_backfill", "liquidation", "vault_ledger", "leader_orders",
                        "vault_portfolio"})
#: familles à PAS FIXE : la donnée attendue est un pas par coin (bougie, funding horaire)
PAS_FIXE = frozenset({"candle", "candle_comptant", "funding_history"})
#: le pas de chaque série, en ms ; une série = (coin, intervalle) ; le funding est horaire
PAS_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000,
          "2h": 7_200_000, "4h": 14_400_000, "8h": 28_800_000, "12h": 43_200_000, "1d": 86_400_000}


# ----------------------------------------------------------------------------- intervalles (purs, testés)

def en_intervalles(valeurs: Iterable[int]) -> list[list[int]]:
    """Entiers -> intervalles fermés contigus triés : {1,2,3,7} -> [[1,3],[7,7]]."""
    sortie: list[list[int]] = []
    for v in sorted(set(int(x) for x in valeurs)):
        if sortie and v == sortie[-1][1] + 1:
            sortie[-1][1] = v
        else:
            sortie.append([v, v])
    return sortie


def union(listes: Iterable[Sequence[Sequence[int]]]) -> list[list[int]]:
    """Union d'intervalles fermés d'entiers (contigus fusionnés)."""
    tous = sorted([int(a), int(b)] for liste in listes for a, b in liste)
    sortie: list[list[int]] = []
    for a, b in tous:
        if sortie and a <= sortie[-1][1] + 1:
            sortie[-1][1] = max(sortie[-1][1], b)
        else:
            sortie.append([a, b])
    return sortie


def trous(couverture: Sequence[Sequence[int]], *, seuil: int) -> list[list[int]]:
    """Les intervalles NON couverts entre le premier et le dernier couvert, de longueur >= seuil."""
    sortie = []
    for (_a, b), (c, _d) in zip(couverture, couverture[1:], strict=False):
        debut, fin = b + 1, c - 1
        if fin - debut + 1 >= seuil:
            sortie.append([debut, fin])
    return sortie


def longueur(intervalles: Sequence[Sequence[int]]) -> int:
    return sum(b - a + 1 for a, b in intervalles)


# ----------------------------------------------------------------------------- lecture d'un fragment

def analyser_fragment(argument: tuple[str, str]) -> dict[str, Any]:
    """Dans un processus de travail : secondes couvertes de la famille, minutes couvertes de chaque coin."""
    chemin, famille = argument
    import sceller_coffre_local as S

    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    secondes: set[int] = set()
    minutes: dict[str, set[int]] = {}
    lignes = sans_horodatage = illisibles = 0
    with ouvrir_lecture(Path(chemin)) as flux:
        for brut in flux:
            brut = brut.strip()
            if not brut:
                continue
            lignes += 1
            try:
                record = S._charger_json(brut)
            except (ValueError, UnicodeError):
                illisibles += 1
                continue
            ts = S._ts_primaire(record, famille) if isinstance(record, dict) else None
            if not isinstance(ts, (int, float)) or not TS_MIN_PLAUSIBLE <= ts <= TS_MAX_PLAUSIBLE:
                sans_horodatage += 1
                continue
            s = int(ts) // 1000
            secondes.add(s)
            coin = str(record.get("coin") or "?")
            if famille in PAS_FIXE:              # une série = (coin, intervalle), comptée en PAS de la série
                intervalle = str(record.get("interval") or ("1h" if famille == "funding_history" else "?"))
                pas = PAS_MS.get(intervalle)
                if pas is None:
                    sans_horodatage += 1
                    continue
                minutes.setdefault(f"{coin}|{intervalle}", set()).add(int(ts) // pas)
            else:
                minutes.setdefault(coin, set()).add(s // 60)
    return {"famille": famille, "lignes": lignes, "sans_horodatage": sans_horodatage, "illisibles": illisibles,
            "secondes": en_intervalles(secondes),
            "coins": {c: en_intervalles(m) for c, m in sorted(minutes.items())}}


def _cle(chemin: Path, famille: str = "") -> str:
    """Chemin, taille, date ; « |pas2 » pour les séries à pas fixe (comptées en pas depuis le 5/12 : leur ancien
    résultat, en minutes, n'est pas repris)."""
    st = chemin.stat()
    propre = Path(os.path.normpath(chemin)).as_posix()     # « Projet invest/./runtime » = « Projet invest/runtime »
    return f"{propre}|{st.st_size}|{st.st_mtime_ns}" + ("|pas2" if famille in PAS_FIXE else "")


def _lire_cache(chemin_cache: Path) -> dict[str, dict[str, Any]]:
    cache: dict[str, dict[str, Any]] = {}
    with contextlib.suppress(FileNotFoundError), chemin_cache.open(encoding="utf-8") as f:
        for ligne in f:
            with contextlib.suppress(ValueError, KeyError, TypeError):
                e = json.loads(ligne)
                cache[e["cle"]] = e["resultat"]
    return cache


def fragments_du_coffre(root: Path) -> list[tuple[Path, str]]:
    """(chemin, famille) des fragments ACTIFS de l'index LOCAL (les remplacés n'y sont plus)."""
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    sortie = []
    for s in index.get("shards", []):
        chemin, famille = s.get("shard"), s.get("famille")
        if chemin and famille:
            sortie.append((root / chemin, str(famille)))
    return sortie


def _activite_processus() -> tuple[int, int, int] | None:
    """Instantane OS des enfants, distinct du nombre de fragments verifies."""
    try:
        import psutil
        enfants = psutil.Process().children(recursive=True)
    except (ImportError, OSError):
        return None
    except Exception:  # instrumentation uniquement
        return None
    nombre = octets = cpu_ms = 0
    for enfant in enfants:
        try:
            io, cpu = enfant.io_counters(), enfant.cpu_times()
        except (psutil.Error, OSError):
            continue
        nombre += 1
        octets += max(0, io.read_bytes)
        cpu_ms += int((cpu.user + cpu.system) * 1000)
    return nombre, octets, cpu_ms


def construire(root: Path, *, familles: set[str] | None = None, travailleurs: int = 0,
               journal=print, cache: Path | None = None, budget_s: float | None = None,
               progression_callback: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Lit (ou reprend du cache) chaque fragment, puis assemble la carte famille par famille et coin par coin.

    ``budget_s`` : au-delà, plus aucun fragment n'est lu ; la carte le DIT (`familles_incompletes`) et aucune de ces
    familles n'est rebouchée — un fragment non lu ferait croire à de faux trous. La lecture reprend au passage suivant."""
    debut_global = time.monotonic()
    if progression_callback is not None:
        progression_callback({"stage": "CHARGEMENT_INDEX_TROUS"})
    fragments = [(p, f) for p, f in fragments_du_coffre(root) if not familles or f in familles]
    chemin_cache = Path(cache) if cache is not None else root / CACHE
    deja = _lire_cache(chemin_cache)
    a_lire, resultats = [], []
    absents: dict[str, int] = {}
    illisibles: dict[str, int] = {}
    for chemin, famille in fragments:
        try:
            cle = _cle(chemin, famille)
        except FileNotFoundError:
            absents[famille] = absents.get(famille, 0) + 1
            continue
        except OSError:
            illisibles[famille] = illisibles.get(famille, 0) + 1
            continue
        if cle in deja:
            resultats.append(deja[cle])
        else:
            a_lire.append((chemin, famille, cle))
    journal(f"  [carte] {len(fragments):,} fragments ; {len(resultats):,} déjà connus, {len(a_lire):,} à lire"
            f"{f', {sum(absents.values())} absents du disque' if absents else ''}".replace(",", " "))
    debut = time.monotonic()
    cache_initial = len(resultats)
    traites = lignes_lues = 0
    dernier_message = 0.0

    def publier(stage: str, *, fichier: Path | None = None, famille: str | None = None,
                futurs_termines: int | None = None, force: bool = False) -> None:
        nonlocal dernier_message
        if progression_callback is None:
            return
        maintenant = time.monotonic()
        if not force and maintenant - dernier_message < 3.0:
            return
        dernier_message = maintenant
        etat = dict(stage=stage, fragments_total=len(fragments), fragments_cache=cache_initial,
                    fragments_a_lire=len(a_lire), fragments_traites=traites,
                    fragments_absents=sum(absents.values()), fragments_illisibles=sum(illisibles.values()),
                    lignes_lues=lignes_lues, ecoule_s=int(maintenant-debut_global))
        if fichier is not None:
            etat.update(fragment_courant=fichier.name, famille_courante=famille)
        if futurs_termines is not None:
            etat["fragments_workers_termines"] = futurs_termines
        activite = _activite_processus() if futurs_termines is not None else None
        if activite is not None:
            etat.update(workers_observes=activite[0], workers_octets_lus=activite[1], workers_cpu_ms=activite[2])
        progression_callback(etat)
        detail = f" | attente : {famille}/{fichier.name}" if fichier is not None else ""
        workers = f" | {futurs_termines} analyses rendues par les processus" if futurs_termines is not None else ""
        if activite is not None and activite[0]:
            workers += f" | {activite[0]} processus, {activite[1]/1024**2:.1f} Mio lus selon l'OS"
        journal(f"  [carte] {stage} : {traites}/{len(a_lire)} traites, {cache_initial} en cache, "
                f"{lignes_lues} lignes lues | {etat['ecoule_s']} s{workers}{detail}")

    publier("LECTURE_FRAGMENTS_TROUS", force=True)
    non_lus: dict[str, int] = {}
    chemin_cache.parent.mkdir(parents=True, exist_ok=True)
    with chemin_cache.open("a", encoding="utf-8") as sortie_cache:
        def garder(cle: str, r: dict[str, Any]) -> None:
            nonlocal lignes_lues
            lignes_lues += r["lignes"]
            resultats.append(r)
            sortie_cache.write(json.dumps({"cle": cle, "resultat": r}, separators=(",", ":")) + "\n")
            sortie_cache.flush()

        pool = None
        if travailleurs >= 2 and len(a_lire) > 1:
            try:
                import scellement_parallele as SP

                pool = SP.ouvrir(travailleurs)                  # budget CPU du Certificateur posé d'abord
            except Exception as exc:  # noqa: BLE001 — sans processus de travail : un par un, même résultat
                journal(f"  [carte] un seul coeur ({type(exc).__name__})")
                pool = None
        try:
            if pool is not None:
                futurs = [(cle, f, pool.submit(analyser_fragment, (str(c), f))) for c, f, cle in a_lire]
                for i, (cle, _f, futur) in enumerate(futurs, 1):
                    chemin = a_lire[i-1][0]
                    if budget_s is not None and time.monotonic() - debut >= budget_s:
                        for _k, f_reste, futur_reste in futurs[i - 1:]:
                            futur_reste.cancel()
                            non_lus[f_reste] = non_lus.get(f_reste, 0) + 1
                        break
                    try:
                        if progression_callback is None:
                            resultat = futur.result()
                        else:
                            while True:
                                try:
                                    resultat = futur.result(timeout=3.0)
                                    break
                                except AttenteFuture:
                                    if futur.done():
                                        resultat = futur.result()
                                        break
                                    publier("LECTURE_FRAGMENTS_TROUS", fichier=chemin, famille=_f,
                                            futurs_termines=sum(f.done() for _, _, f in futurs), force=True)
                    except (OSError, EOFError, ValueError):
                        illisibles[_f] = illisibles.get(_f, 0) + 1
                    else:
                        garder(cle, resultat)
                    traites = i
                    publier("LECTURE_FRAGMENTS_TROUS", fichier=chemin, famille=_f)
                    if i % 200 == 0 or i == len(futurs):
                        journal(f"  [carte] {i:,}/{len(futurs):,} fragments lus ({time.monotonic() - debut:.0f} s)"
                                .replace(",", " "))
            else:
                for i, (c, f, cle) in enumerate(a_lire, 1):
                    if budget_s is not None and time.monotonic() - debut >= budget_s:
                        for _c, f_reste, _k in a_lire[i - 1:]:
                            non_lus[f_reste] = non_lus.get(f_reste, 0) + 1
                        break
                    try:
                        publier("LECTURE_FRAGMENTS_TROUS", fichier=c, famille=f)
                        resultat = analyser_fragment((str(c), f))
                    except (OSError, EOFError, ValueError):
                        illisibles[f] = illisibles.get(f, 0) + 1
                    else:
                        garder(cle, resultat)
                    traites = i
                    publier("LECTURE_FRAGMENTS_TROUS")
                    if i % 200 == 0 or i == len(a_lire):
                        journal(f"  [carte] {i:,}/{len(a_lire):,} fragments lus ({time.monotonic() - debut:.0f} s)"
                                .replace(",", " "))
        finally:
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)
    if non_lus:
        journal(f"  [carte] budget atteint : {sum(non_lus.values()):,} fragments à lire au passage suivant "
                f"({', '.join(sorted(non_lus))} : familles INCOMPLÈTES, jamais rebouchées sur une carte partielle)"
                .replace(",", " "))
    publier("ASSEMBLAGE_CARTE_TROUS", force=True)
    carte = assembler(resultats)
    lignes_invalides: dict[str, int] = {}
    for r in resultats:
        invalides = r["sans_horodatage"] + r["illisibles"]
        if invalides:
            f = r["famille"]
            lignes_invalides[f] = lignes_invalides.get(f, 0) + invalides
    if absents or illisibles or lignes_invalides:
        journal(f"  [carte] preuves de lecture incomplètes : {sum(absents.values())} fragment(s) absent(s), "
                f"{sum(illisibles.values())} illisible(s), {sum(lignes_invalides.values())} ligne(s) invalides")
    carte["familles_incompletes"] = sorted(
        set(non_lus) | set(absents) | set(illisibles) | set(lignes_invalides)
    )
    carte["fragments_absents_par_famille"] = absents
    carte["fragments_illisibles_par_famille"] = illisibles
    carte["lignes_invalides_par_famille"] = lignes_invalides
    return carte


def assembler(resultats: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Résultats par fragment -> carte par famille (pure)."""
    par_famille: dict[str, list[dict[str, Any]]] = {}
    for r in resultats:
        par_famille.setdefault(r["famille"], []).append(r)
    familles = {}
    for famille, rs in sorted(par_famille.items()):
        secondes = union(r["secondes"] for r in rs)
        coins: dict[str, list[list[int]]] = {}
        for r in rs:
            for c, m in r["coins"].items():
                coins.setdefault(c, []).append(m)
        coins_union = {c: union(m) for c, m in coins.items()}
        nature = "EVENEMENTS" if famille in EVENEMENTS else ("PAS_FIXE" if famille in PAS_FIXE else "CONTINUE")
        trous_famille = trous(secondes, seuil=SEUIL_TROU_FAMILLE_S) if nature == "CONTINUE" else []
        if nature == "PAS_FIXE":                 # un seul pas manquant entre le premier et le dernier = un trou
            trous_coins = {c: t for c, m in coins_union.items() if (t := trous(m, seuil=1))}
        elif nature == "CONTINUE":
            trous_coins = {c: t for c, m in coins_union.items() if (t := trous(m, seuil=SEUIL_TROU_COIN_MIN))}
        else:
            trous_coins = {}
        familles[famille] = {
            "nature": nature,
            "lignes": sum(r["lignes"] for r in rs), "fragments": len(rs),
            "sans_horodatage": sum(r["sans_horodatage"] for r in rs), "illisibles": sum(r["illisibles"] for r in rs),
            "premiere_s": secondes[0][0] if secondes else None, "derniere_s": secondes[-1][1] if secondes else None,
            "secondes_couvertes": longueur(secondes),
            "trous_s": trous_famille, "secondes_en_trou": longueur(trous_famille),
            "coins": len(coins_union),
            "coins_noms": sorted(c.split("|")[0] for c in coins_union if nature == "CONTINUE"),
            "trous_coins_min": trous_coins,
            "minutes_coin_en_trou": sum(longueur(t) for t in trous_coins.values()) if nature == "CONTINUE" else 0,
            "pas_manquants": sum(longueur(t) for t in trous_coins.values()) if nature == "PAS_FIXE" else 0,
        }
    return {"schema": SCHEMA, "genere_ms": int(time.time() * 1000), "familles": familles}


def _heure(s: int | None) -> str:
    return time.strftime("%d/%m/%Y %H:%M:%S", time.gmtime(s)) if s is not None else "—"


def afficher(carte: dict[str, Any], journal=print, *, exemples: int = 3) -> None:
    journal("  CARTE DES TROUS DU COFFRE (heures UTC, à la seconde)")
    for famille, f in carte["familles"].items():
        if f["nature"] == "PAS_FIXE":
            journal(f"   {famille:<20} {len(f['trous_coins_min']):>5} série(s) trouée(s) sur {f['coins']}, "
                    f"{f['pas_manquants']:,} pas manquant(s) entre leur premier et leur dernier pas".replace(",", " "))
            continue
        if f["nature"] != "CONTINUE":
            journal(f"   {famille:<20} {f['nature']:<10} {f['lignes']:>14,} lignes, {_heure(f['premiere_s'])} -> "
                    f"{_heure(f['derniere_s'])} (vérifiée contre sa source, pas par le silence)".replace(",", " "))
            continue
        journal(f"   {famille:<20} {len(f['trous_s']):>5} trou(s), {f['secondes_en_trou'] / 3600:8.1f} h sans aucune "
                f"donnée ; {len(f['trous_coins_min']):>4} coin(s) troué(s), {f['minutes_coin_en_trou'] / 60:9.1f} h-coin")
        for a, b in sorted(f["trous_s"], key=lambda t: t[0] - t[1])[:exemples]:
            journal(f"        {_heure(a)} -> {_heure(b)}  ({(b - a + 1) / 3600:.2f} h)")


def ecrire(root: Path, carte: dict[str, Any], *, sortie: Path | None = None) -> Path:
    from hl_observer.ops import remplacement_patient

    chemin = Path(sortie) if sortie is not None else root / SORTIE
    chemin.parent.mkdir(parents=True, exist_ok=True)
    provisoire = chemin.with_name(chemin.name + f".{os.getpid()}.tmp")
    provisoire.write_text(json.dumps(carte, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    remplacement_patient.remplacer(provisoire, chemin)
    return chemin


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--familles", default="", help="limiter à ces familles (virgules)")
    p.add_argument("--travailleurs", type=int, default=-1, help="processus de travail (défaut : selon la machine)")
    p.add_argument("--cache", default="", help="fichier de cache (défaut : runtime/data/rattrapage_carte_cache.jsonl)")
    p.add_argument("--sortie", default="", help="carte écrite ici (défaut : runtime/data/rattrapage_carte_des_trous.json)")
    a = p.parse_args(argv)
    root = Path(a.root)
    travailleurs = a.travailleurs
    if travailleurs < 0:
        try:
            import scellement_parallele as SP

            travailleurs = SP.travailleurs_conseilles()
        except ImportError:
            travailleurs = 0
    familles = {x.strip() for x in a.familles.split(",") if x.strip()} or None
    carte = construire(root, familles=familles, travailleurs=travailleurs, cache=Path(a.cache) if a.cache else None)
    afficher(carte)
    print(f"  [carte] écrite : {ecrire(root, carte, sortie=Path(a.sortie) if a.sortie else None)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
