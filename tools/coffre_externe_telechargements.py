r"""ÉTAPE DU CERTIFICATEUR : admettre au coffre (tiroir EXTERNE) les fichiers téléchargés, empreinte revérifiée.

    tools\python\python.exe tools\coffre_externe_telechargements.py          (appelé par RATTRAPAGE.cmd, étape 7)

13/12/2026 (Florent : « il faudra aussi les faire passer au certificateur »). Les téléchargeurs écrivent EN TRANSIT
(``runtime/history/telechargements/<source>/`` et ``runtime/history/hydromancer/``), chacun avec son manifeste.
Cette étape, et elle seule, fait entrer un fichier au coffre :
1. seuls les fichiers VALIDÉS au manifeste sont candidats (un fichier rejeté à la source n'est jamais admis) ;
2. le SHA-256 du fichier sur le disque est recalculé : s'il diffère du manifeste, le fichier est REFUSÉ ;
3. le fichier admis est rangé dans ``runtime/coffre_certifie/externe/<source>/<jeu>/...`` par un lien physique (même
   disque : aucune copie, aucun octet de plus ; une copie sinon). Ce qui est admis est noté dans ``ADMISSION.json`` ;
4. le tiroir EXTERNE (``EXTERNE_INDEX.json``) reçoit la source : jeux, fichiers, octets, lignes, premier et dernier jour.
   Les autres sources du tiroir (CryptoHFTData) sont gardées telles quelles.
Une source externe n'est jamais SAFE et ne se fait jamais passer pour une donnée reçue par Alina.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import telecharger_donnees as TD  # noqa: E402

COFFRE_EXTERNE = Path("runtime") / "coffre_certifie" / "externe"
INDEX_EXTERNE = Path("runtime") / "coffre_certifie" / "EXTERNE_INDEX.json"
#: sources en transit hors de ``telechargements/`` (déjà téléchargées avant le 13/12, même forme de manifeste)
AUTRES_TRANSITS = {"hydromancer": Path("runtime") / "history" / "hydromancer"}
DESCRIPTIONS = {
    "hydromancer": "Hydromancer Reservoir (Hugging Face, CC BY 4.0) : carnets 1 min, bougies 1 min, photos mensuelles des comptes, liquidations",
    "hydromancer_fills": "Hydromancer Reservoir (CC BY 4.0) : fills complets des comptes du labo + résumé quotidien de chaque compte",
    "stats_hyperliquid": "fichiers publics d'Hyperliquid (stats-data) : classement de tous les comptes, tous les vaults ; une photo par jour",
    "contexte_marche": "peur et cupidité (alternative.me), stablecoins (DefiLlama), volatilité implicite DVOL (Deribit)",
    "binance_vision": "archive publique officielle de Binance (data.binance.vision) : metrics (intérêt ouvert 5 min, ratios long/short)",
    "chainticks": "Chainticks (Hugging Face, CC BY 4.0) : funding, contextes, intérêt ouvert, liquidations d'Hyperliquid depuis 2023",
    "hydromancer_fills_entiers": "Hydromancer Reservoir (CC BY 4.0) : fills spot, issues HIP-4, TWAP et journée du krach du 10/10/2025, tous les comptes",
    "probioticfarmer": "ProbioticFarmer (Hugging Face, MIT) : photos QUOTIDIENNES des positions et des comptes, liquidations, contextes de marché (asset_ctxs) depuis 2023",
    "probioticfarmer_fills": "ProbioticFarmer (Hugging Face, MIT) : fills complets des comptes du labo d'avant Hydromancer (28/07 -> 17/11/2025)",
    "sqd_fills": "SQD Portal (offre publique, sans clé) : fills complets des comptes du labo après Hydromancer, recoupés ligne à ligne",
    "cryptohftdata_sans_cle": "CryptoHFTData (offre publique sans compte) : carnets, trades, prix de marque et intérêt ouvert des jours qui manquaient au labo",
    "trades_depuis_fills": "DÉRIVÉE EXACTE : trades de tout le marché (perps), un par paire de fills (preneur et teneur) des fills de tous les comptes de ProbioticFarmer (MIT) ; jour rejeté si un seul fill sort de la règle (tools/trades_depuis_fills.py)",
    "positions_depuis_fills": "DÉRIVÉE EXACTE : positions des jours sans photo, prouvées par la chaîne des fills entre deux photos téléchargées (tools/positions_depuis_fills.py)",
    "photo_positions_api": "API publique d'Hyperliquid (clearinghouseState, lecture seule) : photo des positions de tous les comptes du labo, un instant PAR compte, réponse entière gardée (tools/photo_positions_api.py)",
    "gionuibk_carnets": "gionuibk/hyperliquidL2Book-v2 (Hugging Face, licence non indiquée, accord de Florent le 13/12) : carnets L2 officiels du 28/07 au 28/09/2025, recompressés zstd, relus identiques",
}
LECTEUR = ("tools/coffre_externe_telechargements.py : chemin(root, source, rel) ; .parquet = pyarrow.parquet ; "  # zstd-ok: aide de lecture des téléchargements
           ".json.gz = gzip puis json ; .zip = zipfile (CSV de Binance) ; .csv.lz4 = lz4.frame puis csv (contextes "
           "ProbioticFarmer, format s3 d'Hyperliquid) ; .ndjson.gz = gzip puis une ligne json par compte (réponses brutes de l'API)")


def sources_en_transit(root: Path) -> dict[str, Path]:
    root = Path(root)
    out = {s: d for s, d in AUTRES_TRANSITS.items() if (root / d / "MANIFESTE.json").is_file()}
    base = root / TD.DOSSIER
    if base.is_dir():
        for d in sorted(base.iterdir()):
            if d.is_dir() and not d.name.startswith("_") and (d / "MANIFESTE.json").is_file():
                out[d.name] = d.relative_to(root)
    return out


def chemin(root: Path, source: str, rel: str) -> Path:
    return Path(root) / COFFRE_EXTERNE / source / rel


def _lier(origine: Path, cible: Path) -> str:
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_name(cible.name + ".admission")
    tmp.unlink(missing_ok=True)
    try:
        os.link(origine, tmp)
        mode = "lien"
    except OSError:
        shutil.copy2(origine, tmp)
        mode = "copie"
    os.replace(tmp, cible)
    return mode


def _ecrire_json(cible: Path, d: Any) -> None:
    TD._ecrire_atomique(cible, json.dumps(d, ensure_ascii=False, indent=1).encode("utf-8"))


def admettre_source(root: Path, source: str, transit: Path) -> tuple[Counter, dict[str, dict[str, Any]]]:
    root = Path(root)
    man = json.loads((root / transit / "MANIFESTE.json").read_text(encoding="utf-8"))
    p_adm = root / COFFRE_EXTERNE / source / "ADMISSION.json"
    try:
        admis = json.loads(p_adm.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        admis = {"source": source, "fichiers": {}}
    c: Counter = Counter(ADMIS=0, DEJA_ADMIS=0, REFUSE=0, REJETE_A_LA_SOURCE=0, DEJA_AU_COFFRE=0, A_LA_DEMANDE=0)
    for rel, m in sorted(man.get("fichiers", {}).items()):
        if m.get("statut") == TD.COMPACTE_AU_COFFRE:   # 13/12 : deja range (compacte, relu identique) au coffre
            c["DEJA_AU_COFFRE"] += 1
            continue
        if m.get("statut") != TD.VALIDE:
            c["REJETE_A_LA_SOURCE"] += 1
            continue
        origine, cible = root / transit / rel, chemin(root, source, rel)
        if m.get("a_la_demande") and not origine.is_file():    # 14/12 : rangé hors du disque avec sa preuve, pas refusé
            c["A_LA_DEMANDE"] += 1
            continue
        deja = admis["fichiers"].get(rel)
        if (deja and deja.get("sha256") == m.get("sha256") and cible.is_file()
                and cible.stat().st_size == deja.get("octets") and cible.stat().st_mtime_ns == deja.get("mtime_ns")):
            c["DEJA_ADMIS"] += 1
            continue
        if not origine.is_file() or TD.sha256_fichier(origine) != m.get("sha256"):
            c["REFUSE"] += 1
            admis["fichiers"].pop(rel, None)
            continue
        mode = _lier(origine, cible)
        st = cible.stat()
        admis["fichiers"][rel] = {"sha256": m["sha256"], "octets": st.st_size, "mtime_ns": st.st_mtime_ns, "mode": mode,
                                  "admis_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        c["ADMIS"] += 1
    if c["ADMIS"] or c["REFUSE"] or not p_adm.exists():
        _ecrire_json(p_adm, admis)
    jeux: dict[str, dict[str, Any]] = {}
    for rel, a in admis["fichiers"].items():
        m = man.get("fichiers", {}).get(rel) or {}
        jeu = m.get("jeu") or rel.split("/")[0]
        j = jeux.setdefault(jeu, {"fichiers": 0, "octets": 0, "lignes": 0, "premier_jour": None, "dernier_jour": None})
        j["fichiers"] += 1
        j["octets"] += int(a.get("octets") or 0)
        j["lignes"] += int(m.get("lignes") or 0)
        trouve = re.search(r"(\d{4}-\d{2}-\d{2})", m.get("jour") or rel)
        if trouve:
            jour = trouve.group(1)
            j["premier_jour"] = min(filter(None, (j["premier_jour"], jour)))
            j["dernier_jour"] = max(filter(None, (j["dernier_jour"], jour)))
    return c, jeux


def ecrire_index(root: Path, jeux_par_source: dict[str, dict[str, dict[str, Any]]], licences: dict[str, str]) -> None:
    """Ajoute ou met à jour CES sources dans ``EXTERNE_INDEX.json`` ; les autres sources du tiroir restent intactes."""
    cible = Path(root) / INDEX_EXTERNE
    try:
        index = json.loads(cible.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = {}
    index.setdefault("schema", "hypersmart.coffre_externe.v1")
    index["palier"], index["jamais_safe"] = "EXTERNE", True
    sources = index.setdefault("sources", {})
    for source, jeux in jeux_par_source.items():
        sources[source] = {
            "origine": f"SOURCE EXTERNE {DESCRIPTIONS.get(source, source)} : jamais un historique recu par Alina",
            "emplacement": f"{(COFFRE_EXTERNE / source).as_posix()}/<jeu>/... (admis par le Certificateur, ADMISSION.json)",
            "format": "fichiers tels que publies ou derives sans perte (Parquet, JSON gzip, zip CSV)",
            "lecteur": LECTEUR, "licence": licences.get(source), "remarques": [
                "admis seulement si l'empreinte SHA-256 du manifeste est retrouvee sur le disque",
                "registre des sources et de leurs secours : config/sources_donnees.json"],
            "jeux": dict(sorted(jeux.items())),
        }
    index["genere_ms"] = int(time.time() * 1000)
    _ecrire_json(cible, index)


def admettre(root: Path) -> dict[str, dict[str, int]]:
    root = Path(root)
    bilan: dict[str, dict[str, int]] = {}
    jeux_par_source: dict[str, dict[str, dict[str, Any]]] = {}
    licences: dict[str, str] = {}
    for source, transit in sources_en_transit(root).items():
        c, jeux = admettre_source(root, source, transit)
        bilan[source] = dict(c)
        jeux_par_source[source] = jeux
        try:
            licences[source] = json.loads((root / transit / "MANIFESTE.json").read_text(encoding="utf-8")).get("licence")
        except (OSError, ValueError):
            licences[source] = None
    if jeux_par_source:
        ecrire_index(root, jeux_par_source, licences)
    return bilan


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        try:  # noqa: SIM105
            flux.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", "--racine", dest="root", default=str(RACINE))
    a = p.parse_args(argv)
    bilan = admettre(Path(a.root))
    for source, c in bilan.items():
        print(f"  {source:<20} admis {c.get('ADMIS', 0):>6}  deja {c.get('DEJA_ADMIS', 0):>6}  "
              f"REFUSES {c.get('REFUSE', 0):>4}  rejetes a la source {c.get('REJETE_A_LA_SOURCE', 0):>4}"
              f"  deja compactes au coffre {c.get('DEJA_AU_COFFRE', 0):>4}", flush=True)
    return 1 if any(c.get("REFUSE") for c in bilan.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
