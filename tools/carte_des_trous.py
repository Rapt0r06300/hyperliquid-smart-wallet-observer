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
dernière, à la seconde près. Un fragment scellé ne change plus : son résultat est gardé en cache (clé = famille, époque de lecture,
chemin et identité du fichier), seul ce qui est nouveau est relu. LECTURE SEULE du coffre.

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
import tempfile
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import FIRST_COMPLETED, wait
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

SCHEMA = "hypersmart.carte_des_trous.v1"
SORTIE = Path("runtime") / "data" / "rattrapage_carte_des_trous.json"
CACHE = Path("runtime") / "data" / "rattrapage_carte_cache.jsonl"
CACHE_EPOQUE = 3
#: horodatages plausibles (ms) : avant 2024 ou après 2031, la ligne ne date rien
TS_MIN_PLAUSIBLE = 1_704_067_200_000
TS_MAX_PLAUSIBLE = 1_924_992_000_000
#: 13/12/2026 — familles dont la SOURCE rend un historique profond (candleSnapshot, fundingHistory, userFillsByTime,
#: userNonFundingLedgerUpdates) : une ligne de 2020-2023 y est une vraie donnée, pas une horloge cassée. Mesuré sur le
#: vrai coffre : 52 049 bougies et 78 919 funding d'avant 2024 comptés « sans horodatage » rendaient candle et
#: funding_history INCOMPLÈTES à chaque passage, et le rattrapage ne rebouchait donc AUCUN de leurs trous.
HISTORIQUE_DE_LA_SOURCE = frozenset({"candle", "candle_comptant", "funding_history", "fills_backfill", "vault_ledger"})
#: 1/1/2010 : avant, aucune donnée crypto ; des secondes prises pour des millisecondes (~1,7e9) restent dehors
TS_MIN_HISTORIQUE = 1_262_304_000_000
#: époque du cache de ces familles : leurs résultats lus avec le plancher 2024 sont relus une fois, les autres gardés
CACHE_EPOQUE_HISTORIQUE = 4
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


def plancher_ms(famille: str) -> int:
    """Le plus ancien horodatage plausible d'une famille (ms)."""
    return TS_MIN_HISTORIQUE if famille in HISTORIQUE_DE_LA_SOURCE else TS_MIN_PLAUSIBLE


def epoque(famille: str) -> int:
    """L'époque de lecture du cache d'une famille."""
    return CACHE_EPOQUE_HISTORIQUE if famille in HISTORIQUE_DE_LA_SOURCE else CACHE_EPOQUE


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
    plancher = plancher_ms(famille)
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
            if not isinstance(record, dict):
                illisibles += 1
                continue
            ts = S._ts_primaire(record, famille)
            if not isinstance(ts, (int, float)) or not plancher <= ts <= TS_MAX_PLAUSIBLE:
                sans_horodatage += 1
                continue
            s = int(ts) // 1000
            coin = record.get("coin")
            if famille in PAS_FIXE and (not isinstance(coin, str) or not coin.strip()):
                illisibles += 1
                continue
            coin = str(coin or "?")
            if famille in PAS_FIXE:              # une série = (coin, intervalle), comptée en PAS de la série
                intervalle = str(record.get("interval") or ("1h" if famille == "funding_history" else "?"))
                pas = PAS_MS.get(intervalle)
                if pas is None:
                    sans_horodatage += 1
                    continue
                secondes.add(s)
                minutes.setdefault(f"{coin}|{intervalle}", set()).add(int(ts) // pas)
            else:
                secondes.add(s)
                minutes.setdefault(coin, set()).add(s // 60)
    return {"famille": famille, "lignes": lignes, "sans_horodatage": sans_horodatage, "illisibles": illisibles,
            "secondes": en_intervalles(secondes),
            "coins": {c: en_intervalles(m) for c, m in sorted(minutes.items())}}


def _cle(chemin: Path, famille: str = "") -> str:
    """Identité locale pour le cache de DIAGNOSTIC, pas une preuve de certification."""
    st = chemin.stat()
    propre = Path(os.path.normpath(chemin)).as_posix()
    return json.dumps([epoque(famille), famille, propre, st.st_dev, st.st_ino,
                       st.st_size, st.st_mtime_ns, st.st_ctime_ns], separators=(",", ":"))


def _intervalles_valides(valeur: object, *, minimum: int, maximum: int) -> bool:
    if not isinstance(valeur, list):
        return False
    precedent = minimum - 2
    for paire in valeur:
        if not isinstance(paire, list) or len(paire) != 2 or any(type(x) is not int for x in paire):
            return False
        a, b = paire
        if not minimum <= a <= b <= maximum or a <= precedent + 1:
            return False
        precedent = b
    return True


def _resultat_valide(r: object, famille: str) -> bool:
    if not isinstance(r, dict) or r.get("famille") != famille:
        return False
    noms = ("lignes", "sans_horodatage", "illisibles")
    if any(type(r.get(k)) is not int or r[k] < 0 for k in noms):
        return False
    valides = r["lignes"] - r["sans_horodatage"] - r["illisibles"]
    secondes, coins = r.get("secondes"), r.get("coins")
    if valides < 0 or not isinstance(coins, dict) or not _intervalles_valides(
        secondes, minimum=plancher_ms(famille) // 1000, maximum=TS_MAX_PLAUSIBLE // 1000,
    ):
        return False
    if longueur(secondes) > valides or bool(secondes) != bool(coins):
        return False
    total_pas = 0
    for coin, intervalles in coins.items():
        pas = 60_000
        if not isinstance(coin, str) or not coin.strip():
            return False
        if famille in PAS_FIXE:
            symbole, _, intervalle = coin.rpartition("|")
            pas = PAS_MS.get(intervalle, 0)
            if not symbole.strip() or not pas:
                return False
        if not intervalles or not _intervalles_valides(
            intervalles, minimum=plancher_ms(famille) // pas, maximum=TS_MAX_PLAUSIBLE // pas,
        ):
            return False
        total_pas += longueur(intervalles)
    return total_pas <= valides


def _lire_cache(chemin_cache: Path) -> dict[str, dict[str, Any]]:
    cache: dict[str, dict[str, Any]] = {}
    contradictoires: set[str] = set()
    with contextlib.suppress(FileNotFoundError), chemin_cache.open("rb") as f:
        for ligne in f:
            try:
                e = json.loads(ligne)
                cle = e["cle"]
                champs = json.loads(cle)
                if (not isinstance(champs, list) or len(champs) != 8 or not isinstance(champs[1], str)
                        or champs[0] != epoque(champs[1])):
                    continue
                r = e["resultat"]
            except (ValueError, KeyError, TypeError):
                continue
            if cle in contradictoires:
                continue
            if not _resultat_valide(r, champs[1]):
                continue
            if cle in cache and cache[cle] != r:
                contradictoires.add(cle)
                del cache[cle]
                continue
            cache[cle] = r
    return cache


def fragments_du_coffre(root: Path) -> list[tuple[Path, str]]:
    """Fragments actifs, exactement une fois et sans attribution de famille ambiguë."""
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    if not isinstance(index, dict) or not isinstance(index.get("shards"), list):
        raise ValueError("LOCAL_INDEX : liste des fragments absente ou invalide")
    chemin_famille: dict[Path, str] = {}
    for rang, s in enumerate(index["shards"], 1):
        chemin = s.get("shard") if isinstance(s, dict) else None
        famille = s.get("famille") if isinstance(s, dict) else None
        if not isinstance(chemin, str) or not chemin.strip() or not isinstance(famille, str) or not famille.strip():
            raise ValueError(f"LOCAL_INDEX : fragment invalide au rang {rang}")
        p = root / Path(os.path.normpath(chemin))
        if p in chemin_famille and chemin_famille[p] != famille:
            raise ValueError(f"LOCAL_INDEX : familles incompatibles au rang {rang}")
        chemin_famille[p] = famille
    return list(chemin_famille.items())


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
    """Mesure une couverture observée, avec un budget souple sur les nouvelles lectures.

    Au terme du budget, on n'engage plus de lecture et on finit les lectures déjà parties.
    Une famille jamais lue, partiellement lue ou invalide ne peut pas servir au rattrapage.
    """
    fragments = [(p, f) for p, f in fragments_du_coffre(root) if not familles or f in familles]
    chemin_cache = Path(cache) if cache is not None else root / CACHE
    a_lire, resultats = [], []
    reemployes = lus = 0
    absents: dict[str, int] = {}
    illisibles: dict[str, int] = {}
    vides: dict[str, int] = {}
    non_lus: dict[str, int] = {}
    dernier = float("-inf")

    def ajouter(d: dict[str, int], famille: str) -> None:
        d[famille] = d.get(famille, 0) + 1

    def publier(stage: str, *, force: bool = False, en_cours: int = 0, chemin: str = "") -> None:
        nonlocal dernier
        if progression_callback is None:
            return
        maintenant = time.monotonic()
        if not force and maintenant - dernier < 3:
            return
        dernier = maintenant
        progression_callback({
            "stage": stage, "fragments_total": len(fragments), "fragments_cache": reemployes,
            "fragments_lus": lus, "fragments_absents": sum(absents.values()),
            "fragments_illisibles": sum(illisibles.values()), "fragments_vides": sum(vides.values()),
            "fragments_reportes": sum(non_lus.values()), "fragments_en_cours": en_cours,
            "chemin": chemin,
        })

    def budget_epuise() -> bool:
        return budget_s is not None and time.monotonic() - debut >= budget_s

    publier("CARTE_CACHE", force=True)
    deja = _lire_cache(chemin_cache)
    publier("CARTE_INVENTAIRE", force=True)
    for chemin, famille in fragments:
        publier("CARTE_INVENTAIRE", chemin=str(chemin))
        try:
            cle = _cle(chemin, famille)
        except FileNotFoundError:
            ajouter(absents, famille)
            continue
        except OSError:
            ajouter(illisibles, famille)
            continue
        r = deja.get(cle)
        if r is not None:
            reemployes += 1
            if not r["lignes"]:
                ajouter(vides, famille)
            resultats.append(r)
        else:
            a_lire.append((chemin, famille, cle))
    journal(f"  [carte] {len(fragments):,} fragments ; {reemployes:,} déjà connus, {len(a_lire):,} à lire"
            f"{f', {sum(absents.values())} absents du disque' if absents else ''}".replace(",", " "))
    debut = time.monotonic()
    chemin_cache.parent.mkdir(parents=True, exist_ok=True)
    with chemin_cache.open("a", encoding="utf-8") as sortie_cache:
        def garder(c: Path, f: str, cle: str, calculer: Callable[[], dict[str, Any]]) -> None:
            nonlocal lus
            try:
                r = calculer()
                if _cle(c, f) != cle or not _resultat_valide(r, f):
                    raise ValueError("fragment changé pendant la lecture ou résultat invalide")
            except (OSError, EOFError, ValueError):
                ajouter(illisibles, f)
                return
            lus += 1
            if not r["lignes"]:
                ajouter(vides, f)
            resultats.append(r)
            sortie_cache.write(json.dumps({"cle": cle, "resultat": r}, separators=(",", ":")) + "\n")
            sortie_cache.flush()

        pool = None
        if travailleurs >= 2 and len(a_lire) > 1 and not budget_epuise():
            try:
                import scellement_parallele as SP

                pool = SP.ouvrir(travailleurs)
            except Exception as exc:  # noqa: BLE001 — lecture série avec les mêmes contrôles
                journal(f"  [carte] un seul coeur ({type(exc).__name__})")
        publier("CARTE_LECTURE", force=True)
        if pool is not None:
            try:
                todo = iter(a_lire)
                actifs = {}
                while True:
                    while len(actifs) < travailleurs and not budget_epuise():
                        elt = next(todo, None)
                        if elt is None:
                            break
                        c, f, _cle_cache = elt
                        actifs[pool.submit(analyser_fragment, (str(c), f))] = elt
                    if not actifs:
                        break
                    publier("CARTE_LECTURE", en_cours=len(actifs))
                    finis, _ = wait(actifs, timeout=1.0, return_when=FIRST_COMPLETED)
                    for futur in finis:
                        c, f, cle = actifs.pop(futur)
                        garder(c, f, cle, futur.result)
                    if finis:
                        publier("CARTE_LECTURE", en_cours=len(actifs), force=True)
                for _c, f, _k in todo:
                    ajouter(non_lus, f)
            finally:
                pool.shutdown(wait=True, cancel_futures=True)
        else:
            for c, f, cle in a_lire:
                if budget_epuise():
                    ajouter(non_lus, f)
                    continue
                publier("CARTE_LECTURE", en_cours=1, chemin=str(c))
                garder(c, f, cle, lambda c=c, f=f: analyser_fragment((str(c), f)))
    publier("CARTE_ASSEMBLAGE", force=True)
    carte = assembler(resultats)
    lignes_invalides: dict[str, int] = {}
    for r in resultats:
        invalides = r["sans_horodatage"] + r["illisibles"]
        if invalides:
            f = r["famille"]
            lignes_invalides[f] = lignes_invalides.get(f, 0) + invalides
    non_indexees = (familles or set()) - {f for _, f in fragments}
    carte["familles_incompletes"] = sorted(
        set(non_lus) | set(absents) | set(illisibles) | set(lignes_invalides) | set(vides) | non_indexees
    )
    carte["fragments_absents_par_famille"] = absents
    carte["fragments_illisibles_par_famille"] = illisibles
    carte["fragments_vides_par_famille"] = vides
    carte["fragments_reportes_par_famille"] = non_lus
    carte["lignes_invalides_par_famille"] = lignes_invalides
    publier("CARTE_TERMINEE", force=True)
    journal(f"  [carte] {lus:,} lus, {reemployes:,} en cache, {sum(non_lus.values()):,} reportés ; "
            f"{len(carte['familles_incompletes']):,} familles incomplètes")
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
    provisoire = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=chemin.parent,
                                         prefix=chemin.name + ".", suffix=".tmp", delete=False) as flux:
            provisoire = Path(flux.name)
            json.dump(carte, flux, ensure_ascii=False, separators=(",", ":"))
        remplacement_patient.remplacer(provisoire, chemin)
    finally:
        if provisoire is not None:
            with contextlib.suppress(OSError):
                provisoire.unlink()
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
