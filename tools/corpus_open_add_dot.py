"""Build a local, signal-only OPEN/ADD research corpus; no replay or order path."""
import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tools")]
from hl_observer.backtesting.copy_vault_coffre_vers_labo import premiere_action


def select(rows, start, end):
    selected, counts = [], {"OPEN": 0, "ADD": 0}
    for row in rows:
        t, coin = row.get("signal_ts_ms"), row.get("coin")
        if type(t) is not int or not start <= t <= end or not isinstance(coin, str) or not coin.strip():
            continue
        action = premiere_action(row)
        if action in counts:
            counts[action] += 1
            selected.append(row)
    return selected, counts


def write_result(out, rows, counts, start, end, sources=None):
    if not rows:
        raise ValueError("Aucun signal provenant de fichiers locaux; rien de publie.")
    if out.exists():
        raise FileExistsError(out)
    digest = hashlib.sha256()
    by_coin = {}
    with tempfile.NamedTemporaryFile(dir=out.parent, suffix=".partial", delete=False) as stream:
        tmp = Path(stream.name)
        for row in rows:
            coin, action = row["coin"].strip().upper(), premiere_action(row)
            c = by_coin.setdefault(coin, {"OPEN": 0, "ADD": 0})
            c[action] += 1
            raw = (json.dumps(row, ensure_ascii=True, allow_nan=False) + chr(10)).encode()
            stream.write(raw)
            digest.update(raw)
    # Hard link publishes atomically without replacing an existing research artifact.
    out.hardlink_to(tmp)
    tmp.unlink()
    receipt = {"etat":"SIGNAUX_SEULEMENT", "intervalle_ms":[start,end], "signaux":counts,
               "marches_communs":[k for k,v in sorted(by_coin.items()) if v["OPEN"] and v["ADD"]],
               "sha256":digest.hexdigest(), "carnets_verifies":False, "pnl_calcule":False,
               "sources_empreintes":len(sources or {})}
    with out.with_suffix(".receipt.json").open("x", encoding="utf-8") as f:
        json.dump(receipt, f, indent=2)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--debut", type=int, required=True)
    parser.add_argument("--fin", type=int, required=True)
    parser.add_argument("--nom", required=True)
    a = parser.parse_args()
    if not (0 < a.debut <= a.fin < a.debut + 7_200_000):
        parser.error("Une tranche de deux heures maximum.")
    if not a.nom.isascii() or not a.nom.replace("-", "").isalnum():
        parser.error("Nom de resultat invalide.")
    out = ROOT / "runtime" / "diagnostics" / (a.nom + ".ndjson")
    if out.exists() or out.with_suffix(".receipt.json").exists():
        parser.error("Resultat deja present.")
    from hydromancer_fills import adresses_du_labo
    from hl_observer.backtesting.lecteur_telechargements import LecteurTelechargements
    from hl_observer.backtesting.copy_vault_coffre_vers_labo import fills_du_coffre
    from hl_observer.backtesting.copy_vault_executable import cluster_metaorders
    vaults = adresses_du_labo(ROOT)
    if not vaults:
        raise ValueError("Aucun compte de recherche connu.")
    reader = LecteurTelechargements(ROOT, vaults=vaults, lire_chd=None, restaurer_sqd=None)
    fills, audit = fills_du_coffre(ROOT, debut_ms=a.debut, fin_ms=a.fin,
                                positions=None, lire_lignes=reader.lignes_fills)
    sources = reader.prendre_les_empreintes()
    if audit["status"] != "LU_DEPUIS_LE_COFFRE" or not sources:
        raise ValueError("Lecture des sources locales non prouvee.")
    print("Fills locaux verifies :", len(fills), flush=True)
    rows, _ = cluster_metaorders(row for row in fills if row.get("action") in ("OPEN","ADD"))
    selected, counts = select(rows, a.debut, a.fin)
    print(json.dumps(write_result(out, selected, counts, a.debut, a.fin, sources)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
