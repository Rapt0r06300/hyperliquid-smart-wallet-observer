r"""Les quatre questions des etudes lourdes de copie, posees a la table du moteur (Labo 31 et 32, 30/11/2026).

POURQUOI. « ouvertures », « copiabilite », « ordres » et « retrospective » (tools/etude_copiabilite.py) rechargent
jusqu'a 44,6 M de fills en memoire et ne tournent plus sur cette machine. La table du moteur de decouverte porte
deja, par decision de leader, l'action, le drapeau agressif, l'observation en direct et le net de la copie a 4, 12,
24 et 48 h apres tous les couts : 276 000 lignes, 20 Mo, lues en flux de colonnes.

  * ouvertures   : ouvertures AGRESSIVES observees en direct, copiees (suivre) ;
  * copiabilite  : toutes les decisions observees en direct, copiees ;
  * retrospective: decisions RECONSTRUITES (instant d'observation suppose) -- flatteuses, jamais un verdict ;
  * ordres       : relu depuis l'etude des ordres en attente du magasin (Labo 21), si son resultat existe.

REGLE DECLAREE (registre, avant la mesure). Unite = le jour. CANDIDAT si moyenne > 0 et t >= 3 ; PAS D'AVANTAGE si
moyenne <= 0 sur au moins 20 jours ; sinon PLUS DE DONNEES. La retrospective n'a jamais de verdict.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import index_tables_moteur as I  # noqa: E402

RAPPORTS = Path("runtime/reports/copy_vault_quant_lab/facteurs_marche")
SORTIE = RAPPORTS / "ETUDES_COPIE_LEGERES.json"
HORIZONS_H = (4, 12, 24, 48)
JOURS_MIN_NEGATIF = 20


def par_jour(valeurs: np.ndarray, jours: np.ndarray) -> dict:
    ok = np.isfinite(valeurs)
    if ok.sum() < 30:
        return {"decisions": int(ok.sum())}
    m = pd.Series(valeurs[ok]).groupby(jours[ok]).mean().to_numpy()
    t = float(m.mean() / (m.std(ddof=1) / np.sqrt(m.size))) if m.size > 2 and m.std(ddof=1) > 0 else None
    return {"decisions": int(ok.sum()), "jours": int(m.size), "moyenne_bps": round(float(m.mean()), 2),
            "t": round(t, 2) if t is not None else None}


def verdict(lignes: list[dict]) -> str:
    if any((x.get("moyenne_bps") or 0) > 0 and (x.get("t") or 0) >= 3 for x in lignes):
        return "CANDIDAT (a confirmer hors echantillon)"
    if lignes and all(x.get("jours", 0) >= JOURS_MIN_NEGATIF and (x.get("moyenne_bps") or 0) <= 0 for x in lignes):
        return "PAS_D_AVANTAGE"
    return "PLUS_DE_DONNEES"


def masques(t: pd.DataFrame) -> dict[str, np.ndarray]:
    direct = t["observe_en_direct"].fillna(False).to_numpy(dtype=bool)
    agressif = pd.to_numeric(t["crossed"], errors="coerce").to_numpy(dtype=float) > 0.5
    ouverture = (t["action"].astype(str) == "OPEN").to_numpy()
    return {"ouvertures": direct & agressif & ouverture, "copiabilite": direct, "retrospective": ~direct}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    chemin = I.table_courante(root)
    if chemin is None:
        raise SystemExit("aucune table du moteur : rien n'est mesure")
    if ecrire:
        with (root / RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "PRE_ENREGISTREMENT", "ts": time.time(), "etude": "etudes_copie_legeres",
                                "table": chemin.name, "regle": "candidat si moyenne > 0 et t >= 3 ; pas d'avantage si "
                                "moyenne <= 0 sur >= 20 jours a tous les horizons ; sinon plus de donnees ; "
                                "retrospective sans verdict", "unite": "jour"}, ensure_ascii=False) + "\n")
    colonnes = ["jour", "action", "crossed", "observe_en_direct"] + [f"net_suivre_{h}h" for h in HORIZONS_H]
    t = pd.read_parquet(chemin, columns=colonnes)
    jours = t["jour"].to_numpy(dtype=np.int64)
    resultat: dict = {"table": chemin.name, "decisions": len(t), "etudes": {}}
    for nom, m in masques(t).items():
        lignes = {f"{h}h": par_jour(np.where(m, t[f"net_suivre_{h}h"].to_numpy(dtype=float), np.nan), jours)
                  for h in HORIZONS_H}
        resultat["etudes"][nom] = {"decisions": int(m.sum()), "nets": lignes,
                                   "verdict": "SANS_VERDICT (decisions reconstruites, flatteuses)"
                                   if nom == "retrospective" else verdict(list(lignes.values()))}
    ordres = root / "runtime/reports/copy_vault_quant_lab/copiabilite/PISTES_COPIE_EVENEMENTS.json"   # Labo 19/21/22
    resultat["etudes"]["ordres"] = ({"source": ordres.name, "contenu": json.loads(ordres.read_text(encoding="utf-8"))}
                                    if ordres.is_file() else {"verdict": "ABSENT : lancer tools/pistes_copie_evenements.py"})
    if ecrire:
        (root / SORTIE).write_text(json.dumps(resultat, ensure_ascii=False, indent=1), encoding="utf-8")
    return resultat


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Quatre etudes de copie sur la table du moteur (lecture seule).")
    p.add_argument("--root", default=str(ROOT))
    p.add_argument("--sans-ecrire", action="store_true")
    a = p.parse_args(argv)
    r = mesurer(Path(a.root), ecrire=not a.sans_ecrire)
    for nom, e in r["etudes"].items():
        if "nets" in e:
            nets = " | ".join(f"{h} {v.get('moyenne_bps')} (t {v.get('t')}, {v.get('jours')} j)" for h, v in e["nets"].items())
            print(f"{nom:14s} {e['decisions']:>7} decisions : {nets} -> {e['verdict']}")
        else:
            print(f"{nom:14s} {e.get('verdict') or e.get('source')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
