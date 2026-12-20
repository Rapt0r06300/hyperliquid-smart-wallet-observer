"""Mesure exploratoire de couverture L2 par intervalle, sans calcul de rendement."""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_etude_mouvement_precedent import classer, sources  # noqa: E402
from codex_etude_reconstitution_l2 import _reference, indexer  # noqa: E402
from codex_etude_rejeu_telechargements import charger_livres  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402

PARAMETRES = {"bins": 10, "par_bin": 20, "recul_ms": 10_000, "retard_max_ms": 5_000,
              "sel": "codex-couverture-mouvement-v1"}


def identite_sources() -> dict:
    return {"dependances": sources(), "audit": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def echantillon(lignes, debut: int, fin: int, params: dict) -> list[dict]:
    """Tirage déterministe par identité, stratifié dans le temps, sans rendement."""
    if type(debut) is not int or type(fin) is not int or not 0 < debut <= fin:
        raise ValueError("fenetre invalide")
    n, limite, sel = params["bins"], params["par_bin"], params["sel"]
    if type(n) is not int or type(limite) is not int or not (1 <= n <= 20 and 1 <= limite <= 20):
        raise ValueError("budget invalide")
    if not isinstance(sel, str) or not sel:
        raise ValueError("sel invalide")
    tas = [[] for _ in range(n)]
    retenus = set()
    for rang, ligne in enumerate(lignes):
        if not ligne.strip():
            continue
        row = json.loads(ligne)
        if row.get("action") != "ADD" or row.get("signal_source") != "TELECHARGE_RECU_EXTERNE":
            continue
        ts, ident = row.get("signal_ts_ms"), row.get("metaorder_id")
        if type(ts) is not int or not isinstance(ident, str) or not ident:
            raise ValueError("identite de signal invalide")
        if not debut <= ts <= fin:
            continue
        b = min(n - 1, (ts - debut) * n // (fin - debut + 1))
        if ident in retenus:
            raise ValueError("identite dupliquee dans l'echantillon")
        h = int.from_bytes(hashlib.sha256((sel + "\0" + ident).encode()).digest(), "big")
        entree = (-h, ident, rang, row)
        if len(tas[b]) < limite:
            heapq.heappush(tas[b], entree)
            retenus.add(ident)
        elif entree[:2] > tas[b][0][:2]:
            ancien = heapq.heapreplace(tas[b], entree)
            retenus.remove(ancien[1])
            retenus.add(ident)
    resultats = [e[3] for groupe in tas for e in groupe]
    if len({r["metaorder_id"] for r in resultats}) != len(resultats):
        raise ValueError("identite dupliquee dans l'echantillon")
    return sorted(resultats, key=lambda r: (r["signal_ts_ms"], r["metaorder_id"]))


def mesurer(tranche: Path, params: dict) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    debut, fin = manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"]
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        rows = echantillon(flux, debut, fin, params)
    livres = charger_livres(tranche, {r["coin"] for r in rows})
    index = {coin: indexer(rs) for coin, rs in livres.items()}
    comptes = Counter()
    for row in rows:
        if not _fill_observe(row, externe=True):
            comptes["SIGNAL_INCONNU"] += 1
            continue
        ix = index.get(row["coin"], ([], []))
        t = row["signal_ts_ms"]
        avant = _reference(ix, t - params["recul_ms"], params["retard_max_ms"])
        actuel = _reference(ix, t, params["retard_max_ms"])
        if avant is None and actuel is None:
            motif = "DEUX_CARNETS_ABSENTS_OU_PERIMES"
        elif avant is None:
            motif = "CARNET_ANTERIEUR_ABSENT_OU_PERIME"
        elif actuel is None:
            motif = "CARNET_SIGNAL_ABSENT_OU_PERIME"
        else:
            groupe = classer(row, ix, recul_ms=params["recul_ms"], retard_max_ms=params["retard_max_ms"])
            motif = "CARNETS_VALIDES" if groupe in ("ALIGNE", "OPPOSE", "STABLE") else groupe
        comptes[motif] += 1
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiee pendant la mesure")
    return {"signaux_echantillonnes": len(rows), "motifs": dict(comptes),
            "preuve_economique": False, "tranche": manifeste["identite"]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, ref = a.predeclaration.read_bytes(), a.reference.read_bytes()
    config = json.loads(brut)
    code = identite_sources()
    correspondances = [t for t in json.loads(ref)["tranches"] if t.get("tranche") == a.tranche.name]
    manifeste = verifier_tranche_preparee(a.tranche)
    if (config.get("sources") != code or config.get("parametres") != PARAMETRES
            or config.get("tranche") != a.tranche.name or len(correspondances) != 1
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest()
            or any(config.get(k) != manifeste.get(k) or correspondances[0].get(k) != manifeste.get(k)
                   for k in ("sha256_metaordres", "sha256_carnets"))):
        raise ValueError("predeclaration ou reference incompatible")
    resultat = mesurer(a.tranche, PARAMETRES)
    if code != identite_sources() or a.predeclaration.read_bytes() != brut or a.reference.read_bytes() != ref:
        raise ValueError("sources modifiees pendant la mesure")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(brut).hexdigest()})
    with a.sortie.open("x", encoding="utf-8") as f:
        json.dump(resultat, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
    print(json.dumps({k: resultat[k] for k in ("signaux_echantillonnes", "motifs")}, ensure_ascii=True))


if __name__ == "__main__":
    main()
