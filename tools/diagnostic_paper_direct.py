r"""Pourquoi le compte PAPER en direct ne traite-t-il pas ? (29/11/2026). Lecture seule : ne modifie rien du moteur.

« Labo » 39 et 42. Les trois cohortes PAPER du moteur (ALPHA_PAPER, DISCOVERY_PROBE, RAW_PROBE) ecrivent leur etat dans
``runtime/data``. Cet outil rassemble, en un fichier date :
  * l'etat de chaque cohorte (positions, evenements, dernier battement) ;
  * les motifs de refus ecrits dans les journaux (NO_TRADE), comptes ;
  * l'age des tables d'avantage dont ALPHA et PROBE dependent (une table absente ou vieille = aucun candidat) ;
  * le signe de la grille de controle du moteur lui-meme (toutes les cases negatives = il n'y a rien a traiter).
Un compte qui ne traite pas faute d'avantage mesure n'est pas en panne : sa garde fait son travail.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path("runtime") / "data"
SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "DIAGNOSTIC_PAPER_DIRECT.json"
COHORTES = {"ALPHA_PAPER": "exploratory_paper", "DISCOVERY_PROBE": "discovery_probe", "RAW_PROBE": "raw_probe"}
TABLES = ("copy_prelim_gele_v1.json", "copy_prelim_edge.json", "copy_prelim_probe.json")
sys.path.insert(0, str(ROOT / "src"))
from hl_observer.experimental.table_paper import lire_table_paper  # noqa: E402


def _json(chemin: Path):
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _nombre_fini(valeur: object) -> bool:
    if type(valeur) not in (int, float):
        return False
    try:
        return math.isfinite(valeur)
    except OverflowError:
        return False


def motifs_de_refus(journal: Path) -> dict:
    """Compte les evenements et les motifs d'un journal de cohorte ; ``None`` si le journal n'existe pas."""
    if not journal.is_file():
        return {"journal": "ABSENT : la cohorte n'a jamais ecrit d'evenement"}
    evenements, motifs, dernier_ms = Counter(), Counter(), None
    lignes_illisibles = 0
    try:
        with journal.open(encoding="utf-8", errors="replace") as flux:
            for ligne in flux:
                try:
                    r = json.loads(ligne)
                except ValueError:
                    lignes_illisibles += 1
                    continue
                if not isinstance(r, dict):
                    lignes_illisibles += 1
                    continue
                evenements[str(r.get("evt"))] += 1
                ts_ms = r.get("ts_ms")
                if _nombre_fini(ts_ms) and ts_ms > 0:
                    dernier_ms = max(dernier_ms or ts_ms, ts_ms)
                raisons = r.get("reason_codes")
                if isinstance(raisons, list):
                    motifs.update(str(m) for m in raisons if isinstance(m, str))
    except OSError:
        return {"journal": "ILLISIBLE : lecture du journal impossible"}
    resultat = {"evenements": dict(evenements), "motifs": dict(motifs.most_common()),
                "dernier_evenement_il_y_a_jours": None if dernier_ms is None else round((time.time() - dernier_ms / 1000) / 86_400, 1)}
    if lignes_illisibles:
        resultat["lignes_illisibles"] = lignes_illisibles
    return resultat


def diagnostiquer(root: Path, *, now: float | None = None) -> dict:
    t = time.time() if now is None else now
    d = root / DATA
    sortie: dict = {"cohortes": {}, "tables_d_avantage": {}, "calcule_a": t, "paper_read_only": True, "real_execution": False}
    for nom, prefixe in COHORTES.items():
        etat_brut = _json(d / f"{prefixe}_status.json")
        s = etat_brut if isinstance(etat_brut, dict) else {}
        ledger = s.get("canonical_ledger_snapshot")
        ts_ms = s.get("ts_ms")
        age_minutes = None
        if _nombre_fini(ts_ms) and 0 < ts_ms <= t * 1000:
            age_minutes = round((t - ts_ms / 1000) / 60, 1)
        sortie["cohortes"][nom] = {"budget_usd": s.get("budget_usd"), "positions_ouvertes": s.get("positions_ouvertes"),
                                   "evenements_au_grand_livre": ledger.get("event_count") if isinstance(ledger, dict) else None,
                                   "etat_il_y_a_minutes": age_minutes,
                                   **motifs_de_refus(d / f"{prefixe}_ledger.jsonl")}
        if etat_brut is not None and not isinstance(etat_brut, dict):
            sortie["cohortes"][nom]["etat_illisible"] = True
    for nom in TABLES:
        table, verdict, age_ms = lire_table_paper(d / nom, maintenant_ms=int(t * 1000))
        sortie["tables_d_avantage"][nom] = {
            "age_jours": None if age_ms is None else round(age_ms / 86_400_000, 1),
            "coins_positifs": len(table), "vieille": verdict == "PERIMEE", "verdict": verdict,
        }
    chemin_grille = d / "raw_shadow_variantes.json"
    grille_brute = _json(chemin_grille)
    g = grille_brute.get("grille") if isinstance(grille_brute, dict) else None
    g = g if isinstance(g, list) else []
    nets = []
    lignes_invalides = 0
    for ligne in g:
        net = ligne.get("net_bps_moyen") if isinstance(ligne, dict) else None
        if _nombre_fini(net):
            nets.append(net)
        else:
            lignes_invalides += 1
    sortie["grille_de_controle_du_moteur"] = {"cases": len(nets), "cases_positives": sum(1 for x in nets if x > 0),
                                              "meilleure_case_bps": max(nets) if nets else None, "pire_case_bps": min(nets) if nets else None}
    if lignes_invalides or (chemin_grille.is_file() and grille_brute is None) or (
        grille_brute is not None and not isinstance(grille_brute, dict)
    ) or (
        isinstance(grille_brute, dict) and not isinstance(grille_brute.get("grille"), list)
    ):
        sortie["grille_de_controle_du_moteur"]["cases_illisibles"] = lignes_invalides
        sortie["grille_de_controle_du_moteur"]["grille_complete"] = False
    causes = []
    if sortie["grille_de_controle_du_moteur"].get("grille_complete") is False:
        causes.append("grille de controle incomplete ou illisible : avantage du moteur indetermine")
    etats = sortie["tables_d_avantage"]
    alpha = etats[TABLES[0]]["verdict"]
    alpha_admis = alpha == "ADMIS" or (alpha == "ABSENTE" and etats[TABLES[1]]["verdict"] == "ADMIS")
    if not alpha_admis and etats[TABLES[2]]["verdict"] != "ADMIS":
        causes.append("aucune table d'avantage admissible : ALPHA et PROBE n'ont aucun candidat autorise")
    if nets and not any(x > 0 for x in nets) and not lignes_invalides:
        causes.append("la grille de controle du moteur est negative partout : il n'y a pas d'avantage a traiter")
    tous = Counter()
    for c in sortie["cohortes"].values():
        tous.update(c.get("motifs") or {})
    if tous:
        causes.append("motifs ecrits par le moteur : " + ", ".join(f"{k} ({v})" for k, v in tous.most_common(5)))
    sortie["pourquoi_aucun_trade"] = causes or ["aucune cause lisible dans les fichiers : regarder les journaux du moteur"]
    sortie["lecture"] = "une garde qui refuse faute d'avantage mesure n'est pas une panne ; la desserrer fabriquerait des trades perdants"
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = diagnostiquer(Path(a.root))
    if not a.sans_ecriture:
        cible = Path(a.root) / SORTIE
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(s, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
