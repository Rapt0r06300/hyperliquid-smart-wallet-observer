r"""Moteur de decouverte CopyVault -- l'outil du labo (27/11/2026). PAPER, lecture seule du coffre certifie.

Trois gestes, dans cet ordre quand on lance sans option (c'est ce que fait le lanceur du labo) :

  --banc      la methode de recherche se compare a ses voisines sur des mondes a VERITE CONNUE (graines neuves) ;
              elle n'est remplacee que si une variante decouvre plus sans fabriquer de faux gagnants, et revient en
              arriere si elle-meme en fabrique. Journal : runtime/research_lab/decouverte/METHODES.ndjson ;
  --campagne  genere les cellules (grammaire + memoire), les PRE-ENREGISTRE dans runtime/data/registre_essais.jsonl,
              les juge (DSR avec TOUS les essais anterieurs, PBO), gele au plus 5 candidats, met a jour la memoire
              scientifique, ecrit le rapport et une ligne du registre des experiences (le planificateur la lit) ;
  --suivi     juge chaque candidat gele sur les seules decisions posterieures a son gel : promotion, invalidation,
              retour arriere. Sortie : une RECOMMANDATION PAPER, jamais appliquee au moteur.

Donnees : episodes de fills des leaders (famille fills_backfill, ``vault_episodes``), bougies 1 h Hyperliquid
certifiees (jamais les bougies externes), historique de funding, demi-ecarts mesures sur les carnets (sinon une
valeur prudente declaree). Les dates d'entree des vaults dans la liste suivie viennent de l'historique Git de
``config/copy_vault_leaders.json`` (garde en cache : sans Git, le cache ; sans cache, aucune validation).
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import inspect
import json
import math
import os
import platform
import re
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from hl_observer.datasets.flux_compresse import ouvrir_lecture

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import etude_copiabilite as E  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from hl_observer.backtesting import copy_vault_champion_challenger as CC  # noqa: E402
from hl_observer.backtesting import copy_vault_decouverte as D  # noqa: E402
from hl_observer.backtesting import copy_vault_decouverte_banc as B  # noqa: E402
from hl_observer.backtesting import copy_vault_decouverte_sources as S  # noqa: E402
from hl_observer.backtesting.copy_vault_copiability_entrees import (  # noqa: E402
    build_candle_panel,
    detect_sybil_clusters,
)
from hl_observer.experimental import registre_essais as RE  # noqa: E402

ETAT_DIR = Path("runtime/research_lab/decouverte")
CACHE_DIR = Path("runtime/research_lab/data/decouverte_cache")
RAPPORTS = Path("runtime/reports/copy_vault_quant_lab/decouverte")
CONFIG_LEADERS = "config/copy_vault_leaders.json"
#: Hypotheses DECLAREES : un mecanisme vu en exploration, inscrit UNE fois avec sa date, juge SEULEMENT sur des
#: decisions posterieures a sa declaration, par les memes regles de promotion que tout challenger (30 jours, IC95 > 0,
#: Benjamini-Hochberg, mieux que le champion). Ajouter une ligne ici = une hypothese de plus dans la correction BH.
HYPOTHESES_DECLAREES = (
    {"direction": "suivre", "horizon_h": 24, "predicats": (("tendance", "contre"),), "declaree_le": "2026-11-27",
     "pourquoi": "mecanisme recurrent des campagnes 2 et 3 : le leader qui va CONTRE la tendance 24 h du coin "
                 "(+18,8 bps par decision en selection, +32,2 post-entree, 38 leaders) ; non prouve (PBO > 0,5)"},
)
COST_MODEL = "taker4.5+demi_ecart_global_non_horodate_ou_8+glissement1+funding_porte.v2"
EXEC_MODEL = "aggregate_gap_plus_observation_delay_exploratory|explicit_aggregate_close_receipt_for_validation|reaction_60s|bougie_1h.v4"
#: Sources de la table de decisions : un challenger gele sur d'autres sources est perime puis re-gele (garde).
# 30/11/2026 : v5 -- la cloture d'une decision est OBSERVEE par un releve REST complet qui couvre [dernier fill,
# dernier fill + gap] (fenetres ecrites par le collecteur depuis le 29/11) ; sans releve couvrant, rien ne change.
SOURCES_VERSION = ("sources-v9:aggregate_gap_close_estimate|explicit_close_receipt_required|operateurs|"
                   "direct_fill_observation|observed_close_from_poll_window|history_asof_decision|direct_recent_vault_adds|first_observed_fill_relative_size|received_asset_ctx_funding")
TABLE_CACHE_SCHEMA = "copy-vault-decision-table.v2"
N_GROUPES = 4                                   # vaults traites par groupes : ~1 Go au lieu de 6 a 11


def _sharpe_fini_ou_inconnu(valeur: Any) -> float | None:
    """Le registre JSON accepte une mesure finie ou l'absence; NaN n'est jamais un résultat."""
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float, np.integer, np.floating)):
        return None
    valeur_float = float(valeur)
    return valeur_float if math.isfinite(valeur_float) else None


def _lire_json(chemin: Path, defaut: Any) -> Any:
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaut


def _ecrire_json(chemin: Path, valeur: Any) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(chemin.suffix + ".tmp")
    tmp.write_text(json.dumps(valeur, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(chemin)


def _modules_locaux_table() -> dict[str, str]:
    """SHA des modules locaux atteignables depuis les producteurs de la table.

    Les dépendances directes et les fonctions/classes importées depuis d'autres modules sont suivies récursivement.
    Ainsi, une modification de parseur, de construction des décisions ou d'enrichissement invalide le cache sans
    inclure les fichiers de données, tests ou modules externes dans cette identité.
    """
    racines = (E, D, S, sys.modules[build_candle_panel.__module__])
    a_visiter = list(racines)
    vus: set[str] = set()
    fichiers: dict[str, str] = {}
    while a_visiter:
        module = a_visiter.pop()
        nom_module = getattr(module, "__name__", "")
        if nom_module in vus:
            continue
        vus.add(nom_module)
        chemin_source = getattr(module, "__file__", None)
        if not chemin_source:
            continue
        chemin = Path(chemin_source).resolve()
        try:
            relatif = chemin.relative_to(RACINE).as_posix()
        except ValueError:
            continue
        if chemin.suffix != ".py" or not chemin.is_file():
            continue
        # 30/11/2026 : l'interpreteur embarque vit SOUS la racine (tools/python) ; ses bibliotheques entraient dans
        # l'empreinte selon ce qui etait DEJA importe (pyarrow ne l'est qu'a la 1re ecriture de parquet) : deux passages
        # identiques donnaient deux cles et la campagne n'etait jamais « rien de neuf ». Leurs versions sont suivies dans
        # ``runtime`` ; seul le code du projet entre ici.
        if relatif.startswith("tools/python/"):
            continue
        fichiers[relatif] = E._sha256_file(chemin)
        for valeur in vars(module).values():
            dependance = valeur if isinstance(valeur, ModuleType) else None
            if dependance is None:
                module_fonction = getattr(valeur, "__module__", None)
                dependance = sys.modules.get(module_fonction) if module_fonction else None
            if isinstance(dependance, ModuleType) and dependance.__name__ not in vus:
                a_visiter.append(dependance)
    chemin_outil = Path(__file__).resolve()
    fichiers[chemin_outil.relative_to(RACINE).as_posix()] = E._sha256_file(chemin_outil)
    return dict(sorted(fichiers.items()))


def _version_pyarrow() -> str | None:
    try:
        import pyarrow

        return str(pyarrow.__version__)
    except ImportError:
        return None


def _identite_table_cache(materiel: dict[str, list[str]], entrees: dict[str, int],
                          config: D.DecouverteConfig, ecarts_mesures: bool,
                          exclusions_contextes: list[dict[str, Any]] | None = None,
                          bornes_contextes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Dépendances scientifiques et runtime qui peuvent modifier les lignes de la table dérivée."""
    return {
        "schema": TABLE_CACHE_SCHEMA,
        "shards_sha256": materiel,
        "exclusions_contextes": exclusions_contextes or [],
        "bornes_contextes": bornes_contextes or [],
        "entrees_suivi": entrees,
        "configuration": config.as_dict(),
        "sources": SOURCES_VERSION,
        "cost_model": COST_MODEL,
        "execution_model": EXEC_MODEL,
        "ecarts_mesures": ecarts_mesures,
        "code_sha256": _modules_locaux_table(),
        "runtime": {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
                    "pyarrow": _version_pyarrow()},
    }


def _charger_table_cache(cache: Path, cle: str) -> tuple[pd.DataFrame | None, dict[str, Any], str | None]:
    """Ne réutilise qu'un parquet dont le reçu, l'identité et le contenu sont vérifiés."""
    recu = _lire_json(cache.with_suffix(".json"), None)
    if not isinstance(recu, dict) or recu.get("schema") != TABLE_CACHE_SCHEMA or recu.get("cle") != cle:
        return None, {}, "recu_absent_ou_incompatible"
    extra = recu.get("extra")
    sha_attendu = recu.get("parquet_sha256")
    if not isinstance(extra, dict) or not isinstance(sha_attendu, str) or len(sha_attendu) != 64:
        return None, {}, "recu_incomplet"
    try:
        sha_reel = E._sha256_file(cache)
        if sha_reel != sha_attendu:
            return None, {}, "parquet_sha256_invalide"
        table = pd.read_parquet(cache)
    except MemoryError:
        raise
    except Exception as erreur:  # cache dérivé seulement : il sera recalculé depuis les sources vérifiées.
        return None, {}, f"parquet_illisible:{type(erreur).__name__}"
    return table, extra, None


def _ecrire_table_cache(cache: Path, cle: str, table: pd.DataFrame, extra: dict[str, Any]) -> None:
    """Écrit parquet et reçu via fichiers temporaires uniques, puis remplacements atomiques."""
    cache.parent.mkdir(parents=True, exist_ok=True)
    suffix = f"{os.getpid()}.{threading.get_ident()}"
    tmp = cache.with_name(f".{cache.stem}.{suffix}.tmp.parquet")
    try:
        table.to_parquet(tmp, index=False)
        with tmp.open("rb+") as handle:
            handle.flush()
            os.fsync(handle.fileno())
        sha = E._sha256_file(tmp)
        os.replace(tmp, cache)
        recu = {"schema": TABLE_CACHE_SCHEMA, "cle": cle, "parquet_sha256": sha, "extra": extra}
        meta = cache.with_suffix(".json")
        tmp_meta = meta.with_name(f".{meta.name}.{suffix}.tmp")
        try:
            with tmp_meta.open("w", encoding="utf-8", newline="\n") as handle:
                json.dump(recu, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_meta, meta)
        finally:
            tmp_meta.unlink(missing_ok=True)
    finally:
        tmp.unlink(missing_ok=True)


def entrees_suivi(root: Path) -> dict[str, int]:
    """Vault -> premier instant (ms) ou il apparait dans la liste suivie, d'apres l'historique Git (cache garde)."""
    cache_path = root / ETAT_DIR / "entree_suivi.json"
    connu: dict[str, int] = {k: int(v) for k, v in _lire_json(cache_path, {}).items()}
    try:
        log = subprocess.run(["git", "-C", str(root), "log", "--reverse", "--format=%H %at", "--", CONFIG_LEADERS],
                             capture_output=True, text=True, timeout=120, check=True).stdout
        for ligne in filter(None, log.splitlines()):
            sha, ts = ligne.split()
            contenu = subprocess.run(["git", "-C", str(root), "show", f"{sha}:{CONFIG_LEADERS}"], capture_output=True,
                                     text=True, encoding="utf-8", timeout=60).stdout.lower()
            for vault in set(re.findall(r"0x[0-9a-f]{40}", contenu)):
                instant = int(ts) * 1000
                if vault not in connu or instant < connu[vault]:
                    connu[vault] = instant
    except (OSError, subprocess.SubprocessError, ValueError):
        pass                                     # sans Git : le cache seul (et sans cache : aucune validation)
    if connu:
        _ecrire_json(cache_path, dict(sorted(connu.items())))
    return connu


def _lire_gz(shards: list[dict[str, Any]]):
    for item in shards:
        with ouvrir_lecture(item["path"], "rt", encoding="utf-8") as h:
            for ligne in h:
                try:
                    r = json.loads(ligne)
                except ValueError:
                    continue
                if isinstance(r, dict):
                    yield r


def bougies_1h(shards: list[dict[str, Any]]):
    """Bougies 1 h Hyperliquid certifiees ; les shards et lignes EXTERNES (Ironflow...) sont ecartes."""
    for r in _lire_gz([s for s in shards if "candles_1h" in s["shard"] and "externe" not in s["shard"]]):
        if r.get("interval") == "1h" and "IRONFLOW" not in str(r.get("source") or "").upper():
            yield str(r.get("coin") or ""), r.get("open_ts_ms"), r.get("close")


#: Tenu pendant chaque ECRITURE (journal des methodes, campagne, suivi) : le chien de garde ne coupe jamais au milieu.
_ECRITURE = threading.Lock()


def _memoire_basse(seuil_go: float) -> float | None:
    """Go libres si la machine est SOUS le seuil ; None sinon (et None si la mesure est impossible)."""
    try:
        import psutil

        libre = psutil.virtual_memory().available / 1024 ** 3
    except Exception:  # noqa: BLE001 -- sans mesure, on ne coupe pas
        return None
    return libre if libre < seuil_go else None


def chien_de_garde(seuil_go: float = 0.7, periode_s: float = 5.0, sortir=os._exit) -> threading.Thread:
    """27/11 : un passage dure jusqu'a 30 min (banc) et tourne SANS surveillance dans la boucle. Si la machine passe
    sous ``seuil_go`` Go libres, le passage s'arrete tout de suite (code 0 : le labo continue ; verrou perime repris
    au passage suivant) -- les collecteurs passent avant. Jamais pendant une ecriture : aucun fichier a moitie ecrit."""
    def veiller() -> None:
        while True:
            time.sleep(periode_s)
            libre = _memoire_basse(seuil_go)
            if libre is not None:
                with _ECRITURE:
                    print(f"[MEMOIRE] {libre:.1f} Go libres < {seuil_go} Go : passage interrompu pour proteger les "
                          "collecteurs ; rien d'autre n'est ecrit.", flush=True)
                    sortir(0)
                return

    fil = threading.Thread(target=veiller, daemon=True, name="garde-ram")
    fil.start()
    return fil


def _garde_ram(seuil_go: float = 1.0) -> None:
    """Leve MemoryError si la machine manque de memoire : la construction s'arrete SANS rien ecrire (collecteurs d'abord)."""
    try:
        import psutil

        libre = psutil.virtual_memory().available / 1024 ** 3
    except Exception:  # noqa: BLE001 -- sans mesure, on ne bloque pas
        return
    if libre < seuil_go:
        raise MemoryError(f"{libre:.1f} Go libres < {seuil_go} Go")


@functools.lru_cache(maxsize=1)
def _empreinte_compacteur() -> str:
    """Versionne la conversion parquet pickle -> colonnes compactes réellement consommées par la table."""
    parseur = E._fills_parser_fingerprint(E.PARSER_VERSION, np.__version__, pd.__version__, tuple(sys.version_info[:2]))
    payload = {"compact_schema": S.VERSION_COMPACT, "compacteur_code": inspect.getsource(_compact_du_shard),
               "compacteur_sha256": E._sha256_file(Path(S.__file__)),
               "actions_sha256": E._sha256_file(Path(D.__file__)), "parseur": parseur}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


FENETRES_VERSION = "fenetres-releve-v1"


def _fenetres_du_shard(root: Path, item: dict[str, Any]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Fenetres des releves REST complets d'un shard de sondage, en cache par SHA (le shard certifie est immuable).
    Les lignes sans fenetre (collecteur lance avant le 29/11) sont sautees sans etre decodees."""
    chemin = root / CACHE_DIR / f"{FENETRES_VERSION}-{item['sha256']}.json"
    if chemin.is_file():
        brut = _lire_json(chemin, None)
        if isinstance(brut, dict) and brut.get("schema") == FENETRES_VERSION and isinstance(brut.get("fenetres"), dict):
            return {v: (np.asarray(x[0], dtype=np.int64), np.asarray(x[1], dtype=np.int64))
                    for v, x in brut["fenetres"].items()}
    with ouvrir_lecture(item["path"], "rt", encoding="utf-8") as h:
        fenetres = S.fenetres_depuis_lignes(json.loads(ligne) for ligne in h if "poll_window_start_ms" in ligne)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    _ecrire_recu_cache(chemin, {"schema": FENETRES_VERSION, "sha256_shard": item["sha256"],
                                "fenetres": {v: [d.tolist(), f.tolist()] for v, (d, f) in fenetres.items()}})
    return fenetres


def _ecrire_recu_cache(chemin: Path, recu: dict[str, Any]) -> None:
    tmp = chemin.with_name(f".{chemin.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(recu, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, chemin)
    finally:
        tmp.unlink(missing_ok=True)


def _compact_du_shard(root: Path, item: dict[str, Any]) -> Path:
    """Colonnes compactes d'un shard; identité liée au parseur, au compacteur et au SHA source."""
    empreinte = _empreinte_compacteur()
    cle = hashlib.sha256(f"{empreinte}:{item['sha256']}".encode()).hexdigest()[:24]
    chemin = root / CACHE_DIR / f"{S.VERSION_COMPACT}-{item['sha256']}-{cle}.npz"
    recu_path = chemin.with_suffix(".json")
    if chemin.is_file():
        recu = _lire_json(recu_path, None)
        if (isinstance(recu, dict) and recu.get("schema") == "copy-vault-compact-fills.v2"
                and recu.get("cle") == cle and recu.get("sha256") == E._sha256_file(chemin)):
            return chemin
    _garde_ram()
    pkl, _n, _rej = E._parse_fills_shard((item["path"], item["sha256"], str(root / E.CACHE_DIR), None))
    compact = S.compacter_cadre(pd.read_pickle(pkl))
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_name(f".{chemin.stem}.{os.getpid()}.{threading.get_ident()}.tmp.npz")
    try:
        np.savez_compressed(tmp, **compact)
        os.replace(tmp, chemin)
        _ecrire_recu_cache(recu_path, {"schema": "copy-vault-compact-fills.v2", "cle": cle,
                                      "sha256": E._sha256_file(chemin)})
    finally:
        tmp.unlink(missing_ok=True)
    return chemin


def _parties_du_groupe(chemins: list[Path], episodes: dict[str, Any], groupe: set[str]):
    """Parties compactes utiles a UN groupe de vaults : les episodes, puis chaque shard qui contient un de ses vaults."""
    yield episodes
    for chemin in chemins:
        with np.load(chemin, allow_pickle=False) as z:
            if not groupe.intersection(z["vaults"].tolist()):
                continue
            yield {k: z[k] for k in (*S.COLONNES, "vaults", "coins")}


def decisions_des_sources(root: Path, shards: dict[str, list[dict[str, Any]]], entrees: dict[str, int], *,
                          config: D.DecouverteConfig) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Decisions de TOUS les leaders suivis : episodes de backfill + fills des collecteurs, par GROUPES de vaults."""
    t = time.time()
    plancher = (min(v for v in entrees.values() if v > 0) - 2 * D.JOUR_MS) if any(v > 0 for v in entrees.values()) else None
    fin_shard = {s["shard"]: int(s.get("ts_max_ms") or 0) for s in json.loads(
        (root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8")).get("shards", [])}
    chemins: list[Path] = []
    morceaux_fenetres: list[dict[str, tuple[np.ndarray, np.ndarray]]] = []
    # 10/12/2026 (« aucun ecran ne doit bug ») : compaction, episodes et groupes duraient des minutes sans une ligne
    lots = [item for item in shards.get("fills_forward", []) if plancher is not None
            and ("vault_fills_poll" in item["shard"] or "vault_fills_live" in item["shard"])
            and fin_shard.get(item["shard"], 0) >= plancher]
    print(f"[decouverte] lecture de {len(lots)} lot(s) de fills observes (compactes une fois, puis relus du cache) "
          f"et des episodes rattrapes...", flush=True)
    dernier = time.time()
    for k, item in enumerate(lots, 1):
        nom = item["shard"]
        chemins.append(_compact_du_shard(root, item))
        if "vault_fills_poll" in nom:
            morceaux_fenetres.append(_fenetres_du_shard(root, item))
        if time.time() - dernier >= 30:
            print(f"[decouverte] lots de fills compactes : {k}/{len(lots)}", flush=True)
            dernier = time.time()
    fenetres = S.fusionner_fenetres(morceaux_fenetres)
    del morceaux_fenetres
    t_compact = time.time() - t
    episodes = S.compacter_episodes(_lire_gz(shards["fills_backfill"]))
    vaults = sorted(entrees)
    morceaux, rejets = [], {}
    for g in range(N_GROUPES):
        _garde_ram()
        print(f"[decouverte] groupe de vaults {g + 1}/{N_GROUPES}...", flush=True)
        groupe = set(vaults[g::N_GROUPES])
        dec, rej = S.decisions_depuis_parties(_parties_du_groupe(chemins, episodes, groupe), groupe,
                                              entree_suivi_ms=entrees, depuis_ms=None, config=config,
                                              fenetres=fenetres)   # les vaults hors du groupe sont ignores
        morceaux.append(dec)
        for k, v in rej.items():
            rejets[k] = rejets.get(k, 0) + v
    dec = pd.concat(morceaux, ignore_index=True) if morceaux else pd.DataFrame()
    # operateurs : les clones d'un meme robot comptent pour UNE unite (regle du labo, appliquee aux decisions)
    dec["vault"] = dec["unit"]
    if len(dec):
        clusters = detect_sybil_clusters(pd.DataFrame({"vault": dec["unit"], "coin": dec["coin"], "time": dec["t0"],
                                                       "signe": dec["signe"]}))
        dec["unit"] = dec["unit"].map(clusters).fillna(dec["unit"])
    dec = dec.sort_values(["t0", "unit", "coin"], kind="stable", ignore_index=True)
    infos = {"shards_de_fills": len(chemins), "vaults": int(dec["vault"].nunique()) if len(dec) else 0,
             "operateurs": int(dec["unit"].nunique()) if len(dec) else 0,
             "decisions": int(len(dec)), "secondes_compact": round(t_compact, 1), "secondes_decisions": round(time.time() - t, 1),
             "rejets": rejets}
    print(f"[decouverte] {len(dec):,} decisions de {infos['vaults']} vaults ({infos['operateurs']} operateurs) ; "
          f"{int(dec['observe_en_direct'].sum()) if len(dec) else 0:,} observees en direct ; {len(chemins)} shards de fills ; "
          f"{infos['secondes_decisions']:.0f} s", flush=True)
    return dec, infos


def _reconcilier_funding(flux, coins: set[str], debut_h: int, fin_h: int):
    """Un règlement par heure UTC. Une contradiction rend cette heure inconnue.

    Le lecteur canonique du funding réalisé rattache un timestamp à l'heure la plus
    proche. Le choix du premier shard serait dépendant de l'ordre de lecture.
    """
    heures: dict[tuple[str, int], float | None] = {}
    rejets = {"instants_invalides": 0, "taux_invalides": 0, "doublons": 0, "contradictions": 0}
    for coin, ts, taux in flux:
        if coin not in coins:
            continue
        if type(ts) is not int or not 0 < ts <= 2**53 - 1:
            rejets["instants_invalides"] += 1
            continue
        heure = (ts + D.HEURE_MS // 2) // D.HEURE_MS
        if not debut_h <= heure <= fin_h:
            continue
        try:
            valeur = float(taux) if isinstance(taux, (int, float)) and not isinstance(taux, bool) else None
        except OverflowError:
            valeur = None
        if valeur is None or not math.isfinite(valeur) or abs(valeur) >= 1:
            rejets["taux_invalides"] += 1
            valeur = None
        cle = (coin, heure)
        if cle in heures:
            rejets["doublons"] += 1
            if heures[cle] != valeur:
                rejets["contradictions"] += 1
                heures[cle] = None
        else:
            heures[cle] = valeur
    return {cle: taux for cle, taux in heures.items() if taux is not None}, rejets


def _contextes_pertinents(shards: list[dict[str, Any]], decisions: np.ndarray, fraicheur_ms: int):
    """Évite de décompresser les tranches dont les bornes excluent toute décision."""
    if not len(decisions):
        return []
    if type(fraicheur_ms) is not int or not 0 <= fraicheur_ms <= 2**53 - 1:
        return []
    debut, fin = int(decisions.min()) - fraicheur_ms, int(decisions.max())
    retenus = []
    for shard in shards:
        bas, haut = shard.get("ts_min_ms"), shard.get("ts_max_ms")
        bornes_valides = type(bas) is int and type(haut) is int and 0 < bas <= haut <= 2**53 - 1
        if not bornes_valides or (haut >= debut and bas < fin):
            retenus.append(shard)
    return retenus


def _lire_contextes_funding(shards: list[dict[str, Any]]):
    """Lit les shards locaux dont select_shards a vérifié le SHA-256."""
    if not shards:
        return
    dernier, lus = time.monotonic(), 0
    print(f"[contexte funding] 0/{len(shards)} shards à lire", flush=True)
    for position, shard in enumerate(shards, 1):
        with ouvrir_lecture(shard["path"], "rt", encoding="utf-8") as handle:
            for numero, ligne in enumerate(handle, 1):
                try:
                    record = json.loads(ligne)
                except ValueError as erreur:
                    raise ValueError(f"Contexte funding illisible : {shard['shard']} ligne {numero}") from erreur
                if not isinstance(record, dict):
                    raise ValueError(f"Contexte funding non objet : {shard['shard']} ligne {numero}")
                lus += 1
                if numero % 4096 == 0 and time.monotonic() - dernier >= 30:
                    print(f"[contexte funding] shard {position}/{len(shards)} · {lus:,} lignes lues", flush=True)
                    dernier = time.monotonic()
                yield record
        if time.monotonic() - dernier >= 30:
            print(f"[contexte funding] {position}/{len(shards)} shards lus · {lus:,} lignes", flush=True)
            dernier = time.monotonic()
    print(f"[contexte funding] terminé : {len(shards)}/{len(shards)} shards · {lus:,} lignes", flush=True)


def construire_table(root: Path, *, config: D.DecouverteConfig, ecarts_mesures: bool = True) -> tuple[pd.DataFrame, dict[str, Any]]:
    wanted = {"fills_backfill": "vault_episodes", "fills_forward": "vault_fills", "candle": "candles_1h",
              "funding_history": ""}
    if ecarts_mesures:
        wanted.update({"book_l2": "", "bbo": "", "micro_bbo": ""})
    shards, exclus = E.select_shards(root, wanted)
    # Le signal ne peut venir que du collecteur local avec réception observée.
    # Les vastes historiques externes et les shards absents ne sont pas téléchargés pour ce signal.
    contextes_shards, exclus_contextes = E.select_shards(
        root, {"asset_ctx": "asset_ctx_tape"}, telecharger_absents=False)
    shards.update(contextes_shards)
    entrees = entrees_suivi(root)
    materiel = {fam: sorted(s["sha256"] for s in shards[fam]) for fam in sorted(shards)}
    bornes_contextes = [{k: s.get(k) for k in ("shard", "ts_min_ms", "ts_max_ms")} for s in shards["asset_ctx"]]
    identite_cache = _identite_table_cache(materiel, entrees, config, ecarts_mesures, exclus_contextes,
                                          bornes_contextes)
    cle = hashlib.sha256(json.dumps(identite_cache, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()[:24]
    meta = {"cle": cle, "shards": {f: len(v) for f, v in shards.items()}, "exclus_integrite": len(exclus),
            "vaults_dates": len(entrees), "shards_detail": shards, "sources": SOURCES_VERSION}
    cache = root / CACHE_DIR / f"table_{cle}.parquet"
    if cache.is_file():
        table, extra_cache, cache_rejete = _charger_table_cache(cache, cle)
        if table is not None:
            meta["cache"] = "RELU"
            meta.update(extra_cache)
            return table, meta
        meta["cache_rejete"] = cache_rejete
    if not shards["fills_backfill"] and not shards.get("fills_forward"):
        return pd.DataFrame(), {**meta, "raison": "aucune decision de leader au coffre"}
    etapes: dict[str, float] = {}
    try:
        dec, infos = decisions_des_sources(root, shards, entrees, config=config)
        if not len(dec):
            return pd.DataFrame(), {**meta, "raison": "aucune décision admissible dans les sources",
                                    "rejets": infos.get("rejets", {})}
        t = time.time()
        print("[decouverte] prix 1 h, funding et ecarts mesures, puis enrichissement des decisions...", flush=True)
        panel = build_candle_panel(bougies_1h(shards["candle"]), interval_ms=D.HEURE_MS)
        coins = set(dec["coin"].unique()) if len(dec) else set()
        debut_h = int(dec["t0"].min()) // D.HEURE_MS - 48 if len(dec) else 0
        fin_h = int(panel.ts[-1]) // D.HEURE_MS + max(config.horizons_h, default=0) if len(panel.ts) else debut_h
        funding, rejets_funding = _reconcilier_funding(
            E.load_funding(shards["funding_history"], cache_dir=root / E.CACHE_DIR), coins, debut_h, fin_h)
        demi = E.load_half_spreads(E.spread_shards(shards), cache_dir=root / E.CACHE_DIR) if ecarts_mesures else {}
        etapes["prix_funding_ecarts_s"] = round(time.time() - t, 1)
        _garde_ram()
        t = time.time()
        # Une sélection incomplète ne permet pas de prouver quel contexte était le plus récent.
        decisions_ms = D.temps_disponibilite_ms(dec, config)
        contextes_utiles = _contextes_pertinents(shards["asset_ctx"], decisions_ms, config.fraicheur_contexte_funding_ms)
        contextes = _lire_contextes_funding(contextes_utiles)
        lacunes = [(e.get("ts_min_ms"), e.get("ts_max_ms")) for e in exclus_contextes]
        table, rejets_e = D.enrichir(dec, panel, bar_ms=D.HEURE_MS, funding=funding, demi_ecarts=demi,
                                    config=config, contextes_funding=contextes, lacunes_contextes_funding=lacunes)
        del dec
        if not len(table):
            return pd.DataFrame(), {**meta, "raison": "aucune décision avec prix admissible",
                                    "rejets": {**infos.get("rejets", {}), **rejets_e}}
        table = D.attribuer_populations(table, coupure_ms=None, config=config)
        etapes["enrichir_s"] = round(time.time() - t, 1)
    except MemoryError as erreur:
        return pd.DataFrame(), {**meta, "raison": f"memoire insuffisante ({erreur}) : rien n'est ecrit (jamais de repli "
                                                  "silencieux ; les collecteurs passent avant)"}
    coupure, seuil_vol = table.attrs.get("coupure_ms"), table.attrs.get("seuil_volatilite_bps")
    # apres les predicats (consensus, taille, historique lisent TOUTES les decisions) : on ne garde que les mesurables
    nets = np.column_stack([table[f"net_suivre_{h}h"].to_numpy(dtype=float) for h in config.horizons_h])
    mesurable = np.isfinite(nets).any(axis=1)
    fills_directs = table["observe_en_direct"].to_numpy(dtype=bool)
    direct = D.masque_observation_directe(table, config)
    suivi = table["entree_suivi"].to_numpy(dtype=np.int64)
    t0 = table["t0"].to_numpy(dtype=np.int64)
    t_disponible = D.temps_disponibilite_ms(table, config)
    apres = ((t_disponible >= (coupure or 0) + config.embargo_ms) & (suivi > 0) & (t_disponible >= suivi)
             if coupure else np.zeros(len(table), dtype=bool))
    extra = {"rejets": {**infos["rejets"], **rejets_e}, "coupure_ms": coupure,
             "couts": ("ECARTS PAR ACTIF NON HORODATES, défaut 8 bps si absent : exploratoire" if ecarts_mesures
                       else "PAR DEFAUT (8 bps) : aucune refutation"),
             "donnees_jusqu_a_ms": int(t0.max()) if len(table) else None,
             "vaults": infos["vaults"], "operateurs": infos["operateurs"], "decisions_toutes": int(len(table)),
             "decisions_sans_aucun_net": int((~mesurable).sum()),
             "post_entree_non_observees_en_direct_exclues": int((apres & ~direct).sum()),
             "post_entree_observees_en_direct": int((apres & direct).sum()),
             "post_entree_agregats_sans_cloture_observee": int((apres & fills_directs & ~direct).sum()),
             "seuil_volatilite_bps": seuil_vol, "coins_avec_ecart_mesure": len(demi),
             "heures_de_funding": len(funding), "rejets_funding": rejets_funding,
             "contextes_funding_shards": len(shards["asset_ctx"]),
             "contextes_funding_selection_complete": not bool(exclus_contextes),
             "exclusions_contextes_funding": len(exclus_contextes),
             "contextes_funding_utilisables": bool((table["funding"] != "inconnu").any()),
             "bougies_1h_heures": int(len(panel.ts)),
             "shards_de_fills": infos["shards_de_fills"], "etapes": {**etapes, "decisions_s": infos["secondes_decisions"]}}
    table = table.loc[mesurable].reset_index(drop=True)
    extra["decisions_mesurables"] = int(len(table))
    extra["populations"] = {k: int(v) for k, v in table["population"].value_counts().items()} if len(table) else {}
    _ecrire_table_cache(cache, cle, table, extra)
    meta.update(extra)
    meta["cache"] = "CALCULE"
    return table, meta


def _identite_essai(essai: dict[str, Any]) -> tuple[str, ...]:
    """Identité scientifique commune aux événements de préinscription et de résultat."""
    champs = (
        "family", "variant", "parameter_hash", "data_cutoff", "universe", "horizon",
        "cost_model_version", "execution_model_version",
    )
    return tuple(json.dumps(essai.get(champ), sort_keys=True, ensure_ascii=False, allow_nan=False) for champ in champs)


def _parametres_essai(cellule: dict[str, Any], methode: D.Methode, config: D.DecouverteConfig,
                      cle_donnees: str | None) -> dict[str, Any]:
    """Fige les dimensions de recherche qui changent la signification d'un essai."""
    return {
        "direction": cellule["direction"],
        "horizon_h": cellule["horizon_h"],
        "predicats": cellule["predicats"],
        "methode": methode.as_dict(),
        "config": config.as_dict(),
        "juge_version": D.JUGE_VERSION,
        "sources_version": SOURCES_VERSION,
        "cle_donnees": cle_donnees,
    }


def _essais_anterieurs(root: Path) -> tuple[int, list[float]]:
    """Compte chaque essai Copy-Vault préenregistré ou terminé, sans confondre ses deux phases."""
    ledger = root / E.REPORT_DIR / "EXPERIENCES.ndjson"
    autres = 0
    if ledger.is_file():
        integrity = E.verify_ledger(ledger)
        if integrity.get("status") != "VERIFIED":
            raise ValueError(f"registre {ledger.name} non vérifiable : {integrity.get('status')}")
        textes = ledger.read_text(encoding="utf-8").splitlines()
        textes_non_vides = [texte for texte in textes if texte.strip()]
        if (len(textes_non_vides) != integrity.get("records")
                or (textes_non_vides and json.loads(textes_non_vides[-1]).get("record_sha256") != integrity.get("head"))):
            raise ValueError(f"registre {ledger.name} modifié pendant sa lecture")
        for ligne, texte in enumerate(textes, start=1):
            if not texte.strip():
                continue
            try:
                record = json.loads(texte)
            except json.JSONDecodeError as erreur:
                raise ValueError(f"registre {ledger.name} invalide à la ligne {ligne}") from erreur
            hypotheses = record.get("hypotheses_tested")
            if isinstance(hypotheses, list):
                autres += sum(1 for hypothese in hypotheses if hypothese != D.HYPOTHESE)
            elif isinstance(hypotheses, int) and not isinstance(hypotheses, bool) and hypotheses >= 0:
                own_verdicts = sum(
                    1 for verdict in record.get("verdicts", [])
                    if isinstance(verdict, dict) and verdict.get("hypothesis") == D.HYPOTHESE
                )
                if record.get("hypothesis") != D.HYPOTHESE:
                    autres += max(0, hypotheses - own_verdicts)
            else:
                raise ValueError(f"registre {ledger.name} sans comptage d'essais valide à la ligne {ligne}")

    preinscriptions: dict[tuple[str, ...], int] = {}
    resultats: dict[tuple[str, ...], int] = {}
    sharpes: list[dict[str, Any]] = []
    for e in RE.charger(root):
        if e.get("family") != D.FAMILLE:
            continue
        identite = _identite_essai(e)
        if e.get("phase") == "preregistration":
            preinscriptions[identite] = preinscriptions.get(identite, 0) + 1
        elif e.get("phase") == "resultat":
            resultats[identite] = resultats.get(identite, 0) + 1
            sharpes.append(e)
    identites = preinscriptions.keys() | resultats.keys()
    essais_moteur = sum(max(preinscriptions.get(k, 0), resultats.get(k, 0)) for k in identites)
    return autres + essais_moteur, RE.sharpes_tous_essais(sharpes, family=D.FAMILLE)


def methode_courante(root: Path) -> D.Methode:
    brut = _lire_json(root / ETAT_DIR / "METHODE_COURANTE.json", None)
    try:
        m = D.Methode(**brut) if isinstance(brut, dict) else D.Methode()
    except TypeError:
        m = D.Methode()
    return m if m.respecte_les_garde_fous() else D.Methode()


def banc_du(root: Path, *, maintenant: float | None = None) -> bool:
    """Dans un passage COMPLET, le banc (la partie longue) ne tourne que s'il n'a pas tourne depuis 24 h sur ces
    memes sources : la methode n'a pas besoin d'etre rejugee a chaque shard scelle ; campagne et suivi, si."""
    try:
        dernier = json.loads((root / ETAT_DIR / "METHODES.ndjson").read_text(encoding="utf-8").splitlines()[-1])
    except (OSError, ValueError, IndexError):
        return True
    maintenant = time.time() if maintenant is None else maintenant
    return (dernier.get("sources") != SOURCES_VERSION or dernier.get("schema") != B.SCHEMA
            or dernier.get("juge_version") != D.JUGE_VERSION
            or maintenant * 1000 - float(dernier.get("ts_ms") or 0) >= 24 * 3600 * 1000)


def faire_banc(root: Path, table: pd.DataFrame, *, config: D.DecouverteConfig, write: bool, mondes: int,
               confirmer: str | None = None) -> dict[str, Any]:
    journal = root / ETAT_DIR / "METHODES.ndjson"
    version_banc = (sum(1 for x in journal.read_text(encoding="utf-8").splitlines() if x.strip()) + 1) if journal.is_file() else 1
    t = time.time()
    courante = methode_courante(root)
    variantes = None
    if confirmer:                                   # « champ=valeur » : UNE hypothese de methode annoncee avant le test
        champ, _, brut = confirmer.partition("=")
        valeur = {"true": True, "false": False}.get(brut.strip().lower(), brut.strip())
        if champ not in courante.as_dict() or champ == "version":
            raise ValueError(f"--confirmer : champ de methode inconnu {champ!r}")
        typ = type(getattr(courante, champ))
        variantes = [replace(courante, **{champ: valeur if typ is bool else typ(valeur)}, version=courante.version + 1)]
    decision = B.ameliorer_methode(table, courante, config, version_banc=version_banc, mondes=mondes, variantes=variantes)
    decision["confirmation"] = confirmer
    decision["sources"] = SOURCES_VERSION
    retenue = D.Methode(**decision["methode_retenue"])
    decision["puissance"] = B.puissance(table, retenue, config, graines=list(range(version_banc * 1000 + 500,
                                        version_banc * 1000 + 500 + max(4, mondes // 2))),
                                        calibrage=decision.get("calibrage"))
    decision["secondes"] = round(time.time() - t, 1)
    decision["ts_ms"] = int(time.time() * 1000)
    b = decision["banc_courante"]
    print(f"[banc] calibrage (ecart-type journalier de la copie naive, reel / synthetique) : "
          f"{decision['verification_calibrage']}", flush=True)
    print(f"[banc] methode v{decision['courante']['version']} : rappel {b.get('rappel')}, fausses decouvertes "
          f"{b.get('fdr')}, mondes nuls avec faux {b.get('mondes_nuls_avec_faux')} -> {decision['decision']} "
          f"({decision['secondes']} s) ; effet minimal detectable : "
          f"{decision['puissance']['effet_minimal_detectable_bps']} bps/decision "
          f"(courbe {decision['puissance']['courbe']})", flush=True)
    if write:
        with _ECRITURE:
            journal.parent.mkdir(parents=True, exist_ok=True)
            with journal.open("a", encoding="utf-8") as h:
                h.write(json.dumps(decision, ensure_ascii=False, default=str) + "\n")
            _ecrire_json(root / ETAT_DIR / "METHODE_COURANTE.json", decision["methode_retenue"])
    return decision


def faire_campagne(root: Path, table: pd.DataFrame, meta: dict[str, Any], *, config: D.DecouverteConfig,
                   write: bool) -> dict[str, Any]:
    methode = methode_courante(root)
    memoire = _lire_json(root / ETAT_DIR / "MEMOIRE_SCIENTIFIQUE.json", None)
    numero = len((memoire or {}).get("campagnes", [])) + 1
    cellules = D.generer_cellules(methode, config, memoire=memoire, graine=numero)
    signature = {
        "cle_donnees": meta.get("cle"),
        "methode": methode.as_dict(),
        "juge": D.JUGE_VERSION,
        "config": config.as_dict(),
        "sources": SOURCES_VERSION,
        "cost_model": COST_MODEL,
        "execution_model": EXEC_MODEL,
    }
    # Les tuples de configuration sont sérialisés en tableaux dans le JSON durable.
    # Normaliser avant comparaison évite de relancer la même campagne à chaque passage.
    signature = json.loads(json.dumps(signature, sort_keys=True, allow_nan=False))
    derniere = _lire_json(root / ETAT_DIR / "DERNIERE_CAMPAGNE.json", {})
    if write and derniere.get("signature") == signature:
        print("[campagne] rien de neuf depuis la derniere (memes donnees, meme methode, meme juge) : aucun essai "
              "de plus, rien d'ecrit.", flush=True)
        return {"rien_de_neuf": True, "signature": signature}
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-decouverte"
    essais, sharpes = _essais_anterieurs(root)
    if write:                                          # Pré-enregistrement durable avant toute mesure.
        RE.enregistrer_plusieurs(
            root,
            [
                {
                    "family": D.FAMILLE,
                    "variant": cellule["id"],
                    "params": _parametres_essai(cellule, methode, config, meta.get("cle")),
                    "data_cutoff": meta.get("donnees_jusqu_a_ms"),
                    "universe": f"vaults suivis (episodes backfill) | table {meta.get('cle')}",
                    "horizon": cellule["horizon_h"],
                    "cost_model_version": COST_MODEL,
                    "execution_model_version": EXEC_MODEL,
                    "phase": "preregistration",
                }
                for cellule in cellules
            ],
        )
    rapport = D.juger_campagne(table, cellules, methode, config, essais_anterieurs=essais, sharpes_anterieurs=sharpes)
    verdict = D.verdict_campagne(rapport)
    prim = D.primaire(rapport)
    print(f"[campagne {numero}] {rapport['n_cellules']} cellules, N DSR = {rapport['n_essais_dsr']}, PBO = "
          f"{rapport['pbo'].get('pbo')}, {len(rapport['geles'])} gele(s), {rapport['jours_exploration']} j "
          f"d'exploration, {rapport['jours_validation']} j de validation", flush=True)
    resultat = {"run_id": run_id, "evidence_tier": D.EVIDENCE_TIER, "config": config.as_dict(),
                "table": {k: v for k, v in meta.items() if k != "shards_detail"}, "rapport": rapport,
                "verdict": verdict, "primary": prim, "paper_read_only": True, "real_execution": False}
    if not write:
        return resultat
    RE.enregistrer_plusieurs(
        root,
        [
            {
                "family": D.FAMILLE,
                "variant": resultat_cellule["id"],
                "params": _parametres_essai(resultat_cellule, methode, config, meta.get("cle")),
                "data_cutoff": meta.get("donnees_jusqu_a_ms"),
                "horizon": resultat_cellule["horizon_h"],
                "universe": f"vaults suivis (episodes backfill) | table {meta.get('cle')}",
                "cost_model_version": COST_MODEL,
                "execution_model_version": EXEC_MODEL,
                "result": resultat_cellule["statut"],
                "pass_kill": resultat_cellule["statut"] != "REFUTEE",
                "phase": "resultat",
                "sharpe": _sharpe_fini_ou_inconnu(resultat_cellule["selection"].get("sharpe_jour")),
            }
            for resultat_cellule in rapport["resultats"]
        ],
    )
    _ecrire_json(root / ETAT_DIR / "MEMOIRE_SCIENTIFIQUE.json",
                 D.mettre_a_jour_memoire(memoire, rapport, campagne=run_id, cle_donnees=meta.get("cle")))
    _ecrire_json(root / ETAT_DIR / "DERNIERE_CAMPAGNE.json", {"run_id": run_id, "signature": signature})
    etat = _lire_json(root / ETAT_DIR / "CHAMPION_CHALLENGER.json", None) or CC.etat_initial()
    gel_ms = int(time.time() * 1000)
    etat = CC.perimer_challengers(etat, sources=SOURCES_VERSION, ts_ms=gel_ms)
    etat = CC.enregistrer_geles(etat, rapport["geles"], gel_ms=gel_ms, campagne=run_id,
                                methode_version=methode.version, sources=SOURCES_VERSION, config=config)
    actifs = sum(1 for c in etat["challengers"].values() if c["etat"] in ("GELE", "SUIVI", "CHAMPION"))
    place = max(0, 20 - actifs)                       # au plus 20 suivis actifs : la correction BH reste lisible
    etat = CC.enregistrer_geles(etat, rapport.get("surveillance", [])[:place], gel_ms=gel_ms, campagne=run_id,
                                methode_version=methode.version, palier="SURVEILLANCE", sources=SOURCES_VERSION,
                                config=config)
    par_id = {r["id"]: r for r in rapport["resultats"]}
    declarees = []
    for h in HYPOTHESES_DECLAREES:
        c = D._cellule(h["direction"], h["horizon_h"], h["predicats"])
        mesure = par_id.get(c["id"], {})
        declarees.append({**c, "predicats": [list(p) for p in c["predicats"]], "selection": mesure.get("selection", {}),
                          "dsr": mesure.get("dsr")})
    etat = CC.enregistrer_geles(etat, declarees, gel_ms=gel_ms, campagne=run_id, methode_version=methode.version,
                                palier="HYPOTHESE_DECLAREE", sources=SOURCES_VERSION, config=config)
    _ecrire_json(root / ETAT_DIR / "CHAMPION_CHALLENGER.json", etat)
    out = root / RAPPORTS / run_id
    _ecrire_json(out / "resultat.json", E._jsonable(resultat))
    (out / "RAPPORT.md").write_text(rendre_rapport(resultat), encoding="utf-8")
    identite = E.experiment_identity(root, {k: v for k, v in meta["shards_detail"].items()}, config, "decouverte|1h")
    identite["source_sha256"]["copy_vault_decouverte.py"] = E._sha256_file(Path(D.__file__))
    ledger = {"run_id": run_id, **identite, "evidence_tier": D.EVIDENCE_TIER, "hypotheses_tested": [D.HYPOTHESE],
              "verdicts": [verdict], "config": config.as_dict(), "methode": methode.as_dict(),
              "juge_version": D.JUGE_VERSION, "couts": meta.get("couts"),
              "inputs": {"decisions": int(len(table)), "cellules": rapport["n_cellules"],
                         "jours_selection": rapport["jours_selection"],
                         "jours_exploration": rapport["jours_exploration"], "jours_validation": rapport["jours_validation"]},
              "primary": prim, "result_path": (RAPPORTS / run_id / "resultat.json").as_posix(),
              "paper_read_only": True, "real_execution": False, "economically_proven": False}
    resultat["ledger_record_sha256"] = E.append_ledger(root / E.REPORT_DIR / "EXPERIENCES.ndjson", E._jsonable(ledger))
    print(f"[campagne] rapport : {out / 'RAPPORT.md'}", flush=True)
    return resultat


def faire_suivi(root: Path, table: pd.DataFrame, *, config: D.DecouverteConfig, write: bool) -> dict[str, Any]:
    etat = _lire_json(root / ETAT_DIR / "CHAMPION_CHALLENGER.json", None) or CC.etat_initial()
    etat = CC.perimer_challengers(etat, sources=SOURCES_VERSION, ts_ms=int(time.time() * 1000))
    nouvel, evenements = CC.evaluer(etat, table, now_ms=int(time.time() * 1000), config=config)
    actifs = [c for c in nouvel["challengers"].values() if c["etat"] in ("GELE", "SUIVI", "CHAMPION")]
    print(f"[suivi] champion économique : {nouvel['champion']} ; candidat de recherche : "
          f"{nouvel.get('research_leader') or 'aucun'} ; {len(actifs)} challenger(s) actif(s) ; "
          f"{len(evenements)} evenement(s) : {[e['evenement'] for e in evenements]}", flush=True)
    if write:
        _ecrire_json(root / ETAT_DIR / "CHAMPION_CHALLENGER.json", nouvel)
    return nouvel


def _fmt(x: Any, d: int = 1) -> str:
    return "n/d" if x is None or (isinstance(x, float) and x != x) else (f"{x:+.{d}f}" if isinstance(x, (int, float)) else str(x))


def rendre_rapport(resultat: dict[str, Any]) -> str:
    r, v, t = resultat["rapport"], resultat["verdict"], resultat["table"]
    tri = sorted(r["resultats"], key=lambda x: -(x["dsr"] or 0.0))
    lignes = [
        "# Moteur de decouverte CopyVault -- campagne", "",
        f"- Verdict `{v['hypothesis']}` : **{v['status']}** -- {v['reason']}.",
        f"- Statut des preuves : **{resultat['evidence_tier']}** -- {t.get('vaults')} vaults ({t.get('operateurs')} "
        "operateurs) : episodes REST de backfill (observation SUPPOSEE a fill + 60 s) et fills des collecteurs "
        "(observation REELLE) ; entree a la cloture 1 h suivante.",
        f"- Preuve = decisions OBSERVEES EN DIRECT (<= 5 min) apres l'entree du leader dans la liste : "
        f"{t.get('post_entree_observees_en_direct')} ; {t.get('post_entree_non_observees_en_direct_exclues')} "
        "vues trop tard sont EXCLUES.",
        f"- Selection sur {r['jours_selection']} jours : {r['jours_exploration']} d'EXPLORATION (avant la 1re entree d'un "
        "vault dans la liste suivie : biaisee en faveur de « suivre ») et "
        f"{r['jours_validation']} POST-ENTREE (leader deja suivi). La preuve viendra du SUIVI apres gel.",
        f"- Couts : **{t.get('couts')}** ; juge `{r.get('juge_version')}` (v2 ecrite apres avoir vu le reel, declaree).",
        f"- {r['n_cellules']} cellules pre-enregistrees ; N du DSR = {r['n_essais_dsr']} (tous les essais anterieurs "
        f"compris, cellules deja jugees non recomptees) ; PBO par (direction, horizon) = "
        f"{ {k: v.get('pbo') for k, v in r.get('pbo_par_groupe', {}).items()} } ; methode v{r['methode']['version']}.",
        f"- Table : {t.get('cache')} ; rejets {t.get('rejets')} ; {t.get('coins_avec_ecart_mesure')} coins a ecart mesure.", "",
        "## Candidats geles (porte DSR passee ; suivi PAPER a partir de maintenant)", "",
    ]
    if r["geles"]:
        lignes += ["| cellule | direction | horizon | predicats | DSR | selection bps | post-entree bps (IC95) |", "|---|---|---|---|---:|---:|---|"]
        for g in r["geles"]:
            val = g.get("validation", {})
            lignes.append(f"| `{g['id']}` | {g['direction']} | {g['horizon_h']} h | {g['predicats']} | {g['dsr']} | "
                          f"{_fmt(g['selection'].get('moyenne_bps'))} | {_fmt(val.get('moyenne_bps'))} {val.get('ic95')} |")
    else:
        lignes.append("Aucun : aucune cellule ne passe le DSR deflate par tous les essais, ou la porte PBO est fermee.")
    surv = resultat["rapport"].get("surveillance", [])
    lignes += ["", f"## En SURVEILLANCE ({len(surv)}) -- reperees, suivies en PAPER, promues seulement par le suivi", ""]
    lignes += [f"- `{x['id']}` {x['direction']} {x['horizon_h']} h {x['predicats']} : selection "
               f"{_fmt(x['selection'].get('moyenne_bps'))} bps sur {x['selection'].get('n_jours')} j, post-entree "
               f"{_fmt(x.get('validation', {}).get('moyenne_bps'))} bps, DSR {x['dsr']}" for x in surv]
    lignes += ["", "## Les 15 meilleures cellules au DSR (pour information, jamais une preuve)", "",
               "| direction | horizon | predicats | jours selection | selection bps | DSR | post-entree jours | post-entree bps | statut |",
               "|---|---|---|---:|---:|---:|---:|---:|---|"]
    for x in tri[:15]:
        e, val = x["selection"], x.get("validation", {})
        lignes.append(f"| {x['direction']} | {x['horizon_h']} h | {x['predicats'] or 'aucun filtre'} | {e.get('n_jours', 0)} | "
                      f"{_fmt(e.get('moyenne_bps'))} | {x['dsr']} | {val.get('n_jours', 0)} | {_fmt(val.get('moyenne_bps'))} | {x['statut']} |")
    refutees = [x for x in r["resultats"] if x["statut"] == "REFUTEE"]
    lignes += ["", f"## Refutees ({len(refutees)}) -- connaissance acquise, plus de calcul", ""]
    lignes += [f"- {x['direction']} {x['horizon_h']} h {x['predicats'] or 'aucun filtre'} : explo "
               f"{_fmt(x['exploration'].get('moyenne_bps'))} bps, IC95 {x['exploration'].get('ic95')}" for x in refutees[:20]]
    naifs = [x for x in r["resultats"] if not x["predicats"]]
    lignes += ["", "## References : copie naive (sans filtre) et absence de trade (0)", ""]
    lignes += [f"- {x['direction']} {x['horizon_h']} h : selection {_fmt(x['selection'].get('moyenne_bps'))} bps/decision-jour, "
               f"exploration {_fmt(x['exploration'].get('moyenne_bps'))}, "
               f"valid {_fmt(x.get('validation', {}).get('moyenne_bps'))}" for x in naifs]
    lignes += ["", "## Hypotheses declarees", "",
               "- instant d'observation REEL pour les fills des collecteurs, SUPPOSE (fill + 60 s) pour les episodes de "
               "backfill ; entree a la cloture 1 h suivante (jusqu'a 61 min apres : prudent, aveugle aux signaux rapides) ;",
               "- demi-ecart mesure sur les carnets quand il existe, sinon 8 bps (prudent) ; glissement 1 bp par cote ;",
               "- pas de file d'attente ni de fill partiel (ordres taker de 20 USD sur 100 USD) ; funding porte inclus ;",
               "- les clones d'un meme operateur sont regroupes (detect_sybil_clusters applique aux decisions) ;",
               "- SURVIVANT : l'historique de la liste suivie compte 317 adresses, le coffre n'a d'episodes que pour les "
               "vaults encore suivis ; les decisions post-entree des vaults retires depuis manquent (biais pro-survivants) ;",
               "- une position par (leader, coin, sens) : une decision prise pendant qu'une copie est tenue est ignoree.", ""]
    return "\n".join(lignes)


def periodique(root: Path, *, maintenant: float | None = None, lancer=None, ram_min_go: float = 2.0) -> dict[str, Any]:
    """Faut-il un passage maintenant ? Coffre change (au plus toutes les 30 min), sinon toutes les 6 h. Le passage
    tourne dans un SOUS-PROCESSUS (memoire rendue a chaque fois) et n'est lance que si la machine a au moins
    ``ram_min_go`` Go libres : sinon il est REPORTE (les collecteurs passent avant). Partage par la boucle du labo
    (``alina_quant_lab_console``) et par ``--en-continu`` : un seul etat, ``BOUCLE_LABO.json``, et le verrou du passage."""
    import subprocess

    maintenant_reel = maintenant is None
    maintenant = time.time() if maintenant is None else maintenant
    etat_path = root / ETAT_DIR / "BOUCLE_LABO.json"
    index = root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
    etat = _lire_json(etat_path, {})
    try:
        empreinte = f"{index.stat().st_mtime_ns}:{index.stat().st_size}"
    except OSError:
        return {"lance": False, "raison": "coffre LOCAL absent"}
    depuis = maintenant - float(etat.get("dernier_lancement", 0.0))
    neuf = empreinte != etat.get("empreinte_coffre")
    if not ((neuf and depuis >= 1800) or depuis >= 6 * 3600):
        return {"lance": False, "raison": "rien de neuf ou trop tot", "depuis_s": round(depuis)}
    if lancer is None:
        try:
            import psutil

            libre = psutil.virtual_memory().available / 1024 ** 3
        except Exception:  # noqa: BLE001 -- sans mesure, on ne bloque pas
            libre = float("inf")
        if libre < ram_min_go:
            return {"lance": False, "raison": f"memoire basse ({libre:.1f} Go libres < {ram_min_go} Go) : passage reporte"}
        lancer = lambda cmd: subprocess.run(cmd, cwd=str(root), timeout=3600, check=False).returncode  # noqa: E731
    try:
        code = lancer([sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--root", str(root)])
    except Exception as erreur:  # noqa: BLE001 -- le moteur ne doit jamais interrompre la boucle qui l'appelle
        code = f"{type(erreur).__name__}: {erreur}"
    try:
        # 27/11 : l'attente se compte depuis la FIN du passage (un banc dure 40 min : compte depuis le debut, le passage
        # suivant partait aussitot). ``lancer`` injecte (tests) : horloge fournie, inchangee.
        fin = time.time() if maintenant_reel else maintenant
        _ecrire_json(etat_path, {"dernier_lancement": fin, "debut": maintenant, "empreinte_coffre": empreinte,
                                 "dernier_code": code})
    except OSError:
        pass
    return {"lance": True, "code": code}


def en_continu(root: Path, *, pause_s: float = 60.0) -> int:
    """Boucle LEGERE : seulement le moteur de decouverte, sans la reconstitution SAFE du labo (qui peut occuper ~9 Go
    pendant des heures). Ctrl+C ou fermer la fenetre l'arrete ; un passage en cours finit ou rend son verrou."""
    print(f"[EN CONTINU] moteur de decouverte en boucle (controle toutes les {pause_s:.0f} s ; coffre change = passage "
          "au plus toutes les 30 min, sinon toutes les 6 h ; jamais sous 2 Go libres). Ctrl+C pour arreter.", flush=True)
    try:
        while True:
            r = periodique(root)
            if r.get("lance") or "memoire basse" in str(r.get("raison")):
                print(f"[EN CONTINU] {time.strftime('%d/%m %H:%M')} {r}", flush=True)
            time.sleep(pause_s)
    except KeyboardInterrupt:
        print("[EN CONTINU] arrete.", flush=True)
        return 130


def main(argv: list[str] | None = None, *, garde: bool = False) -> int:
    """Une erreur inattendue est JOURNALISEE et l'etape rend 0 : les etapes suivantes du labo tournent quand meme."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=RACINE)
    parser.add_argument("--banc", action="store_true")
    parser.add_argument("--campagne", action="store_true")
    parser.add_argument("--suivi", action="store_true")
    # 27/11 : 48 mondes par taille d'avantage (96 paires) -- en dessous, le banc ne peut presque jamais prouver un gain
    # du niveau mesure pour le nombre effectif d'essais (9 contre 0 sur 96 paires) ; ~7 min, au plus toutes les 6 h.
    parser.add_argument("--mondes", type=int, default=48)
    parser.add_argument("--sans-ecarts-mesures", action="store_true", help="ne lit pas les carnets (8 bps partout)")
    parser.add_argument("--sans-ecriture", action="store_true")
    parser.add_argument("--en-continu", action="store_true",
                        help="boucle LEGERE : seulement le moteur, au rythme de la boucle du labo (Ctrl+C pour arreter)")
    parser.add_argument("--confirmer", default=None, metavar="CHAMP=VALEUR",
                        help="banc de CONFIRMATION d'une seule variante de methode annoncee (ex. essais_effectifs=true)")
    args = parser.parse_args(argv)
    if args.en_continu:
        return en_continu(args.root.resolve())
    if garde:                                       # un PASSAGE reel est garde ; la boucle, elle, ne s'arrete jamais
        chien_de_garde()
    try:
        return _main(args)
    except Exception as erreur:  # noqa: BLE001 -- l'etape ne doit jamais interrompre le lanceur du labo
        import traceback

        racine = args.root.resolve()
        try:
            (racine / ETAT_DIR).mkdir(parents=True, exist_ok=True)
            (racine / ETAT_DIR / "DERNIERE_ERREUR.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        print(f"[ERREUR] decouverte : {type(erreur).__name__}: {erreur} -- detail dans {ETAT_DIR / 'DERNIERE_ERREUR.txt'} ; "
              "etape ignoree, le labo continue.", flush=True)
        return 0


def _main(args: argparse.Namespace) -> int:
    """Un seul passage a la fois (verrou partage du depot) : la boucle du labo et un lancement manuel ne peuvent pas
    ecrire ensemble dans le registre des essais ni dans l'etat du champion."""
    from hl_observer.ops import verrou_pid as VP

    verrou = args.root.resolve() / ETAT_DIR / "decouverte.lock"
    obtenu, pourquoi = VP.prendre(verrou, perime_s=4 * 3600, quoi="un passage du moteur de decouverte")
    if not obtenu:
        print(f"[OCCUPE] {pourquoi} : etape ignoree, le labo continue.", flush=True)
        return 0
    try:
        return _passage(args)
    finally:
        VP.rendre(verrou)


def _passage(args: argparse.Namespace) -> int:
    with contextlib.suppress(AttributeError, ValueError):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = args.root.resolve()
    tous = not (args.banc or args.campagne or args.suivi)
    if not (root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").is_file():
        print("[UNMEASURABLE] coffre LOCAL absent : etape ignoree, le labo continue.")
        return 0
    config = D.DecouverteConfig()
    table, meta = construire_table(root, config=config, ecarts_mesures=not args.sans_ecarts_mesures)
    if not len(table):
        print(f"[UNMEASURABLE] {meta.get('raison', 'aucune decision mesurable')} : etape ignoree, le labo continue.")
        return 0
    pops = table["population"].value_counts().to_dict()
    print(f"[decouverte] table {meta.get('cache')} : {len(table):,} decisions {pops}", flush=True)
    write = not args.sans_ecriture
    if args.banc or (tous and banc_du(root)):
        faire_banc(root, table, config=config, write=write, mondes=args.mondes, confirmer=args.confirmer)
    if args.campagne or tous:
        with _ECRITURE:                                # quelques secondes : jamais coupee en plein milieu
            faire_campagne(root, table, meta, config=config, write=write)
    if args.suivi or tous:
        with _ECRITURE:
            faire_suivi(root, table, config=config, write=write)
    print("[FIN] decouverte CopyVault (PAPER, exploratoire) : aucune rentabilite n'est prouvee par une campagne.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(garde=True))             # garde de memoire : en execution reelle, jamais dans les tests
