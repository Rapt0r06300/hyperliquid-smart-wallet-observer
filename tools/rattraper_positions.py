r"""RATTRAPAGE DES POSITIONS DES VAULTS depuis les fills de la source (8/12/2026). PAPER, lecture seule du coffre.

Florent, 8/12/2026 : « Il ne faut pas de trou ! » puis « on invente pas on rattrape ! ».

Une photo de positions n'existe que si le collecteur tournait. Mais chaque fill Hyperliquid porte la position du vault
JUSTE AVANT lui (``startPosition``) : la position d'après (avant + sens × taille) est exacte, et un seul fill manquant
casse la chaîne (le suivant ne part plus de la bonne position). Une fenêtre sans photo est donc RATTRAPÉE, jamais
devinée, seulement si la DOUBLE PREUVE tient pour CHAQUE coin du vault :

* la chaîne des fills part de la photo OBSERVÉE juste avant la fenêtre (ancre d'avant) ;
* elle retombe EXACTEMENT sur la photo observée juste après (ancre d'après) ;
* aucun fill de l'intérieur n'est laissé de côté, aucune position ne change sans fill.

Sinon la fenêtre est REJETÉE, avec sa raison. Les lignes rattrapées vont dans ``runtime/data/rattrapage_positions.jsonl``
que le Certificateur scelle dans leur PROPRE famille ``position_rattrapee`` (jamais mêlées aux positions observées) :
taille de position seulement (le prix d'entrée, la valeur et le gain latent ne sont pas connus exactement : absents),
AUCUNE heure de réception (on ne les a pas reçues), ``causal_forward_eligible`` False. Une ligne = « après ce fill, la
position de ce coin est … ». Les instants sont croissants : un fill exécuté avant un autre mais horodaté quelques
secondes après prend l'instant du précédent (résolution par la chaîne, ``REGARD_MS``).

    python tools/rattraper_positions.py --root .     [--sans-ecriture]
Codes : 0 fait ; 3 mémoire insuffisante (rien d'écrit).
"""
from __future__ import annotations

import argparse
import bisect
import collections
import json
import sys
import time
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

SORTIE = Path("runtime") / "data" / "rattrapage_positions.jsonl"
ETAT = Path("runtime") / "data" / "rattrapage_positions_etat.json"
FILLS_EN_ATTENTE = Path("runtime") / "data" / "rattrapage_fills_manquants.jsonl"
SOURCE = "RATTRAPAGE_FILLS"
SCHEMA = "hypersmart.copy_vault_positions_rattrapees.v1"
CONTROLE = "chaine_startPosition_et_ancres_observees"
ECART_MIN_MS = 60_000      # sans photo depuis moins d'une minute : pas un trou de collecte
BORD_MS = 2_000            # un fill à moins de 2 s d'une photo peut déjà y être compté
REGARD_MS = 10_000         # ordre d'exécution ≠ ordre des horodatages, au plus de quelques secondes
MEMOIRE_MIN_GO = 2.0

Fill = tuple[int, Decimal, Decimal]   # (instant, position avant, position après)


def _d(valeur: Any) -> Decimal | None:
    if valeur is None or isinstance(valeur, bool):
        return None
    try:
        return Decimal(valeur) if isinstance(valeur, str) else Decimal(repr(float(valeur)))
    except (InvalidOperation, ValueError, TypeError):
        return None


def egal(a: Decimal, b: Decimal) -> bool:
    return abs(a - b) <= Decimal("1e-9") * max(Decimal(1), abs(a), abs(b))


def _chaine(depart: Decimal, fills: list[Fill]) -> list[int]:
    """Ordre d'exécution : depuis ``depart``, le prochain fill est celui qui part de la position courante (parmi ceux
    des ``REGARD_MS`` suivants le plus ancien restant). S'arrête au premier fill introuvable."""
    reste = sorted(range(len(fills)), key=lambda i: fills[i][0])
    ordre: list[int] = []
    pos = depart
    while reste:
        premier = fills[reste[0]][0]
        k = next((i for i in reste if fills[i][0] <= premier + REGARD_MS and egal(fills[i][1], pos)), None)
        if k is None:
            break
        ordre.append(k)
        reste.remove(k)
        pos = fills[k][2]
    return ordre


def enchainer(s0: Decimal, s1: Decimal, fills: list[Fill], t0: int, t1: int) -> tuple[bool, list[tuple[int, Decimal]], str]:
    """Un coin, une fenêtre ]t0, t1[ entre deux photos observées (s0, s1). Renvoie (preuve tenue, événements
    strictement intérieurs (instant, position après), raison du rejet)."""
    fills = sorted(f for f in fills if t0 - BORD_MS <= f[0] <= t1 + BORD_MS)
    au_bord = [f for f in fills if f[0] <= t0 + BORD_MS]
    for j in range(len(au_bord) + 1):            # les j premiers fills du bord d'entrée sont déjà dans la photo d'avant
        prefixe, suite = fills[:j], fills[j:]
        if j:
            o = _chaine(prefixe[0][1], prefixe)
            if len(o) != j or not egal(prefixe[o[-1]][2], s0):
                continue
        ordre = _chaine(s0, suite)
        positions = [s0] + [suite[i][2] for i in ordre]
        for k in range(len(ordre), -1, -1):      # la plus longue chaîne qui retombe sur la photo d'après
            if not egal(positions[k], s1):
                continue
            pris = set(ordre[:k])
            restants = [suite[i] for i in range(len(suite)) if i not in pris]
            if any(f[0] < t1 - BORD_MS for f in restants):
                continue                         # un fill de l'intérieur n'entre pas dans la chaîne
            if restants and len(_chaine(s1, restants)) != len(restants):
                continue                         # les fills du bord de sortie doivent partir de la photo d'après
            evenements: list[tuple[int, Decimal]] = []
            dernier = t0
            for i in ordre[:k]:
                ts, _avant, apres = suite[i]
                if t0 < ts < t1:
                    dernier = max(dernier, ts)
                    evenements.append((dernier, apres))
            return True, evenements, ""
    if not fills:
        return False, [], "la position change sans aucun fill"
    return False, [], "chaîne rompue ou ancre contredite (fill manquant)"


def rattraper_fenetre(vault: str, etat0: dict[str, Decimal], etat1: dict[str, Decimal],
                      fills_par_coin: dict[str, list[Fill]], t0: int, t1: int) -> tuple[bool, list[dict], str]:
    """Une fenêtre d'un vault (et d'une plateforme) : TOUS ses coins doivent tenir la preuve, sinon rien n'est écrit."""
    coins = sorted(set(etat0) | set(etat1) | set(fills_par_coin))
    lignes: list[dict[str, Any]] = []
    raisons: list[str] = []
    for coin in coins:
        ok, evenements, raison = enchainer(etat0.get(coin, Decimal(0)), etat1.get(coin, Decimal(0)),
                                           fills_par_coin.get(coin, []), t0, t1)
        if not ok:
            raisons.append(f"{coin} : {raison}")
            continue
        for rang, (ts, szi) in enumerate(evenements):
            lignes.append({
                "schema_version": SCHEMA, "vault": vault, "coin": coin, "szi": float(szi), "ts_ms": int(ts),
                "rang": rang, "entry_px": None, "position_value": None, "unrealized_pnl": None,
                "received_at_ms": None, "exchange_ts_ms": None, "source": SOURCE,
                "data_origin": "RATTRAPEE_DEPUIS_FILLS_DE_LA_SOURCE", "causal_forward_eligible": False,
                "preuve": {"ancre_avant_ms": int(t0), "ancre_apres_ms": int(t1), "controle": CONTROLE},
                "read_only": True, "real_execution": False,
            })
    if raisons:
        return False, [], " ; ".join(raisons)
    return True, lignes, ""


# ----------------------------------------------------------------------------- lecture du coffre

def _dex(coin: str) -> str:
    return coin.split(":", 1)[0] if ":" in coin else ""


def _perp(coin: str) -> bool:
    return bool(coin) and not coin.startswith("@") and "/" not in coin


def _instant_photo(r: dict[str, Any]) -> int | None:
    t = r.get("exchange_ts_ms") or r.get("received_at_ms")
    return int(t) if isinstance(t, int) and t > 0 else None


def _charger(brut: bytes) -> Any:
    try:
        import orjson
        return orjson.loads(brut)
    except ImportError:                       # pragma: no cover
        return json.loads(brut)


def _shards(root: Path, familles: Iterable[str]) -> list[dict[str, Any]]:
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    voulues = set(familles)
    return [s for s in index.get("shards", []) if s.get("famille") in voulues]


def _lignes(root: Path, chemin: Path) -> Iterable[dict[str, Any]]:
    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    with ouvrir_lecture(root / chemin if not chemin.is_absolute() else chemin, "rb") as flux:
        for brut in flux:
            try:
                r = _charger(brut)
            except ValueError:
                continue
            if isinstance(r, dict):
                yield r


def instants_observes(root: Path) -> dict[tuple[str, str], list[int]]:
    """{(vault, plateforme): instants triés des photos observées}."""
    vus: dict[tuple[str, str], set[int]] = collections.defaultdict(set)
    for s in _shards(root, ("position",)):
        for r in _lignes(root, Path(s["shard"])):
            t, coin = _instant_photo(r), str(r.get("coin") or "")
            if t is not None and coin:
                vus[(str(r.get("vault") or "").lower(), _dex(coin))].add(t)
    return {k: sorted(v) for k, v in vus.items()}


def fenetres_avec_fills(root: Path, instants: dict[tuple[str, str], list[int]], fait: set[str],
                        ) -> dict[tuple[str, str, int, int], dict[str, list[Fill]]]:
    """Les fenêtres ]photo, photo suivante[ de plus d'``ECART_MIN_MS`` qui contiennent au moins un fill à
    l'intérieur, avec tous leurs fills (bords compris), dédoublonnés par (coin, tid)."""
    sources = [Path(s["shard"]) for s in _shards(root, ("fills_forward", "fills_backfill"))]
    if (root / FILLS_EN_ATTENTE).is_file():
        sources.append(root / FILLS_EN_ATTENTE)       # fills retrouvés à la source, scellés au même passage
    vus: set[tuple[str, str, Any]] = set()
    par_fenetre: dict[tuple[str, str, int, int], dict[str, dict[Any, Fill]]] = collections.defaultdict(dict)
    interieur: set[tuple[str, str, int, int]] = set()
    for chemin in sources:
        for r in _lignes(root, chemin):
            coin = str(r.get("coin") or "")
            vault = str(r.get("vault") or "").lower()
            liste = instants.get((vault, _dex(coin)))
            ts = r.get("ts_ms")
            if not liste or not _perp(coin) or not isinstance(ts, int) or r.get("signe") not in (1, -1):
                continue
            avant = _d(r.get("startPosition") if r.get("startPosition") is not None else r.get("start_position"))
            taille = _d(r.get("sz"))
            if avant is None or taille is None:
                continue
            i = bisect.bisect_right(liste, ts) - 1
            for w in (i - 1, i, i + 1):
                if w < 0 or w + 1 >= len(liste) or liste[w + 1] - liste[w] <= ECART_MIN_MS:
                    continue
                a, b = liste[w], liste[w + 1]
                if not (a - BORD_MS <= ts <= b + BORD_MS):
                    continue
                cle = (vault, _dex(coin), a, b)
                if f"{vault}|{_dex(coin)}|{a}|{b}" in fait:
                    continue
                id_fill = (coin, r.get("tid"), r.get("hash"), ts)
                if (cle, id_fill) in vus:
                    continue
                vus.add((cle, id_fill))
                par_fenetre[cle].setdefault(coin, {})[id_fill] = (ts, avant, avant + int(r["signe"]) * taille)
                if a + BORD_MS < ts < b - BORD_MS:
                    interieur.add(cle)
    return {cle: {coin: list(f.values()) for coin, f in coins.items()} for cle, coins in par_fenetre.items()
            if cle in interieur}


def etats_aux_ancres(root: Path, ancres: set[tuple[str, str, int]]) -> dict[tuple[str, str, int], dict[str, Decimal]]:
    """{(vault, plateforme, instant): {coin: taille}} pour les photos qui servent d'ancre (position plate = absente)."""
    etats: dict[tuple[str, str, int], dict[str, Decimal]] = {a: {} for a in ancres}
    for s in _shards(root, ("position",)):
        for r in _lignes(root, Path(s["shard"])):
            coin, t = str(r.get("coin") or ""), _instant_photo(r)
            cle = (str(r.get("vault") or "").lower(), _dex(coin), t)
            szi = _d(r.get("szi"))
            if cle in etats and szi is not None and szi != 0:
                etats[cle][coin] = szi
    return etats


def executer(root: Path, *, ecrire: bool = True, dire=print) -> dict[str, Any]:
    t_debut = time.time()
    etat = json.loads((root / ETAT).read_text(encoding="utf-8")) if (root / ETAT).is_file() else {"fenetres": {}}
    # une fenêtre REJETÉE est retentée à chaque passage : de nouveaux fills retrouvés peuvent la compléter
    fait = {cle for cle, verdict in etat["fenetres"].items() if verdict == "RATTRAPEE"}
    dire("  [positions] photos observées du coffre…")
    instants = instants_observes(root)
    dire(f"  [positions] {len(instants)} couple(s) vault/plateforme ; fills du coffre et retrouvés…")
    fenetres = fenetres_avec_fills(root, instants, fait)
    ancres = {(v, x, a) for v, x, a, _b in fenetres} | {(v, x, b) for v, x, _a, b in fenetres}
    etats = etats_aux_ancres(root, ancres)
    bilan = collections.Counter()
    lignes_ecrites = 0
    rejets: list[str] = []
    sortie = None
    try:
        for (vault, dex, a, b), fills in sorted(fenetres.items(), key=lambda kv: (kv[0][2], kv[0][0])):
            ok, lignes, raison = rattraper_fenetre(vault, etats[(vault, dex, a)], etats[(vault, dex, b)], fills, a, b)
            bilan["rattrapees" if ok else "rejetees"] += 1
            if ok and ecrire and lignes:
                if sortie is None:                  # ouverte seulement s'il y a quelque chose à écrire
                    (root / SORTIE).parent.mkdir(parents=True, exist_ok=True)
                    sortie = (root / SORTIE).open("a", encoding="utf-8")
                sortie.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lignes))
                lignes_ecrites += len(lignes)
            elif not ok and len(rejets) < 30:
                rejets.append(f"{vault[:10]}… {dex or 'principal'} {time.strftime('%d/%m %H:%M', time.gmtime(a / 1000))}"
                              f" → {time.strftime('%d/%m %H:%M', time.gmtime(b / 1000))} : {raison[:160]}")
            etat["fenetres"][f"{vault}|{dex}|{a}|{b}"] = "RATTRAPEE" if ok else "REJETEE"
    finally:
        if sortie is not None:
            sortie.close()
    if ecrire:
        (root / ETAT).parent.mkdir(parents=True, exist_ok=True)
        tmp = (root / ETAT).with_name(ETAT.name + ".tmp")
        tmp.write_text(json.dumps(etat, ensure_ascii=False), encoding="utf-8")
        tmp.replace(root / ETAT)
    dire(f"  [positions] fenêtres rattrapées {bilan['rattrapees']}, rejetées {bilan['rejetees']} ; "
         f"{lignes_ecrites} ligne(s) écrite(s) en {time.time() - t_debut:.0f} s")
    for r in rejets[:10]:
        dire(f"     rejet : {r}")
    return {"rattrapees": bilan["rattrapees"], "rejetees": bilan["rejetees"], "lignes": lignes_ecrites}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    args = ap.parse_args(argv)
    try:
        import psutil
        if psutil.virtual_memory().available / 2**30 < MEMOIRE_MIN_GO:
            print(f"  [positions] moins de {MEMOIRE_MIN_GO} Go libres : rien n'est fait (code 3)")
            return 3
    except ImportError:                       # pragma: no cover
        pass
    executer(Path(args.root).resolve(), ecrire=not args.sans_ecriture)
    return 0


__all__ = ["SORTIE", "SOURCE", "enchainer", "executer", "rattraper_fenetre"]

if __name__ == "__main__":
    raise SystemExit(main())
