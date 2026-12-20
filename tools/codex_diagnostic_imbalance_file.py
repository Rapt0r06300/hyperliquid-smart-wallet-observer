"""Diagnostique après étude les carnets manquants avant les signaux Copy-Vault."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from bisect import bisect_right
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE, RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from tools import codex_etude_imbalance_file as etude  # noqa: E402
from tools.codex_identite_etude import identite_etude  # noqa: E402


def raison(ts: int, index: tuple[list[int], list[dict]], age_max: int) -> str:
    """Explique l'absence de référence sans utiliser de carnet futur."""
    dates, _ = index
    if not dates:
        return "AUCUN_CARNET_COIN"
    i = bisect_right(dates, ts - 1) - 1
    if i < 0:
        return "AUCUN_AVANT_SIGNAL"
    if ts - dates[i] > age_max:
        return "CARNET_TROP_ANCIEN"
    if i > 0 and dates[i - 1] == dates[i]:
        return "HORODATAGE_AMBIGU"
    raise ValueError("référence disponible malgré le refus")


def diagnostiquer(tranche: Path, reference: dict) -> dict:
    manifeste = etude.base.verifier_tranche_preparee(tranche)
    cles = ("sha256_metaordres", "sha256_carnets")
    if (manifeste.get("source_du_corpus") != "TELECHARGEMENTS"
            or reference.get("tranche") != tranche.name
            or any(reference.get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("tranche différente de la référence externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        signaux = etude.base.audit.echantillon(flux, manifeste["tranche_debut_ms"],
                                              manifeste["tranche_fin_ms"], etude.base.audit.PARAMETRES)
    livres = etude.base.charger_livres(tranche, {r["coin"] for r in signaux})
    indexes = {coin: etude.indexer(rows) for coin, rows in livres.items()}
    comptes: Counter[str] = Counter()
    besoins: Counter[tuple[str, int, str]] = Counter()
    for signal in signaux:
        index = indexes.get(signal.get("coin"), ([], []))
        classe = etude.classer(signal, index)
        if classe == "CARNET_INSUFFISANT":
            ts, coin = signal["signal_ts_ms"], signal["coin"]
            classe = raison(ts, index, etude.CONFIG["age_max_ms"])
            besoins[(coin, ts // 3_600_000 * 3_600_000, classe)] += 1
        comptes[classe] += 1
    if etude.base.verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant le diagnostic")
    return {"tranche": tranche.name, **{k: manifeste[k] for k in cles}, "comptes": dict(comptes),
            "besoins_observes": [{"coin": coin, "heure_utc_ms": heure, "motif": motif, "signaux": n}
                                  for (coin, heure, motif), n in sorted(besoins.items())]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranches", nargs="+", type=Path)
    p.add_argument("--reference", required=True, type=Path)
    p.add_argument("--sortie", required=True, type=Path)
    a = p.parse_args()
    if not 1 <= len(a.tranches) <= 4 or len({p.name for p in a.tranches}) != len(a.tranches):
        raise ValueError("une à quatre tranches distinctes sont requises")

    def sources() -> str:
        return identite_etude(RACINE, (*etude.base.OUTILS, "tools/codex_etude_imbalance_file.py",
                                       "tools/codex_diagnostic_imbalance_file.py"))["sha256"]

    brut, code = a.reference.read_bytes(), sources()
    refs = json.loads(brut)["tranches"]
    resultats = []
    for tranche in a.tranches:
        candidats = [r for r in refs if r.get("tranche") == tranche.name]
        if len(candidats) != 1:
            raise ValueError("référence de tranche absente ou ambiguë")
        resultats.append(diagnostiquer(tranche, candidats[0]))
    if code != sources() or brut != a.reference.read_bytes():
        raise ValueError("sources modifiées pendant le diagnostic")
    sortie = {"mode": "DIAGNOSTIC_POST_HOC_EXPLORATOIRE", "sources": code,
              "reference_sha256": hashlib.sha256(brut).hexdigest(), "tranches": resultats}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(sortie, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({r["tranche"]: r["comptes"] for r in resultats}))


if __name__ == "__main__":
    main()
