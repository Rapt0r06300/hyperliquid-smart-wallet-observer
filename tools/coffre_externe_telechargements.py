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
from collections.abc import Callable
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
SOURCE_LABO = "cryptohftdata_labo_a_la_demande"
PROVENANCE_LABO = "PROVENANCE_TELECHARGEMENTS.json"
MAX_ERREURS_DETAIL_LABO = 100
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
    "cryptohftdata_labo_a_la_demande": "CryptoHFTData : fichiers horaires effectivement lus par une tranche du labo et transmis au certificateur par lien physique ; admission EXTERNE, jamais SAFE",
    "trades_depuis_fills": "DÉRIVÉE EXACTE : trades de tout le marché (perps), un par paire de fills (preneur et teneur) des fills de tous les comptes de ProbioticFarmer (MIT) ; jour rejeté si un seul fill sort de la règle (tools/trades_depuis_fills.py)",
    "positions_depuis_fills": "DÉRIVÉE EXACTE : positions des jours sans photo, prouvées par la chaîne des fills entre deux photos téléchargées (tools/positions_depuis_fills.py)",
    "photo_positions_api": "API publique d'Hyperliquid (clearinghouseState, lecture seule) : photo des positions de tous les comptes du labo, un instant PAR compte, réponse entière gardée (tools/photo_positions_api.py)",
    "gionuibk_carnets": "gionuibk/hyperliquidL2Book-v2 (Hugging Face, licence non indiquée, accord de Florent le 13/12) : carnets L2 officiels du 28/07 au 28/09/2025, recompressés zstd, relus identiques",
    "oxarchive": "0xArchive (compte gratuit de Florent, 16/12/2026 ; redistribution brute interdite sans accord écrit : reste sur le PC) : liquidations Hyperliquid des 30 derniers jours, réponses brutes par jour et par symbole (tools/oxarchive_liquidations.py)",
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


def _json_sans_doublons(chemin: Path) -> Any:
    def objet(paires: list[tuple[str, Any]]) -> dict[str, Any]:
        resultat: dict[str, Any] = {}
        for cle, valeur in paires:
            if cle in resultat:
                raise ValueError(f"CLE_JSON_DUPLIQUEE:{cle}")
            resultat[cle] = valeur
        return resultat

    def constante(texte: str) -> Any:
        raise ValueError(f"CONSTANTE_JSON_NON_FINIE:{texte}")

    with Path(chemin).open(encoding="utf-8") as flux:
        return json.load(flux, object_pairs_hook=objet, parse_constant=constante)


def stager_tranches_labo(root: Path, *, progres: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Prépare au transit EXTERNE les fichiers CryptoHFTData liés à des tranches finies du labo.

    Le manifeste de tranche est publié en dernier par le préparateur. Son SHA doit lier exactement le sidecar de
    provenance ; la provenance doit ensuite passer le même validateur que la phase 2. Les données restent EXTERNE,
    jamais SAFE. Les reçus sans manifeste sont encore en cours et attendront le prochain passage manuel.
    """
    from hl_observer.backtesting.copy_vault_labo_deux_phases import (
        FICHIER_CARNETS,
        FICHIER_METAORDRES,
        FORMAT_VERSION,
        MANIFESTE,
        _verifier_provenance_directe,
    )
    from hl_observer.backtesting.lecteur_telechargements import CACHE as CACHE_LECTEUR

    root = Path(root).resolve()
    runtime = root / "runtime"
    manifests = sorted(runtime.glob("labo_deux_phases_*/phase1/t*/" + MANIFESTE))
    sidecars = set(runtime.glob("labo_deux_phases_*/phase1/t*/" + PROVENANCE_LABO))
    manifest_dirs = {p.parent for p in manifests}
    resultat: dict[str, Any] = {
        "manifestes_scannes": len(manifests), "tranches_recevables": 0,
        "references_directes": 0, "fichiers_stages": 0, "fichiers_deja_presents": 0,
        "reçus_en_cours": len({p.parent for p in sidecars} - manifest_dirs),
        "erreurs_total": 0, "erreurs": [],
    }

    def noter_erreur(tranche: str, cle: str, motif: str) -> None:
        resultat["erreurs_total"] += 1
        if len(resultat["erreurs"]) < MAX_ERREURS_DETAIL_LABO:
            resultat["erreurs"].append({"tranche": tranche, "cle": cle, "motif": motif[:240]})

    if progres:
        progres(f"[LABO → CERTIFICATEUR] vérification de {len(manifests)} manifeste(s) de tranche préparée(s)")
    if not manifests:
        return resultat

    cache_root = (root / CACHE_LECTEUR).resolve()
    transit_root = root / TD.DOSSIER / SOURCE_LABO
    import pyarrow.parquet as pq

    try:
        chemin_manifest_transit = TD.chemin_manifeste(root, SOURCE_LABO)
        if chemin_manifest_transit.exists():
            ancien = _json_sans_doublons(chemin_manifest_transit)
            if (not isinstance(ancien, dict) or ancien.get("source") != SOURCE_LABO
                    or not isinstance(ancien.get("fichiers"), dict)):
                raise ValueError("MANIFESTE_TRANSIT_EXISTANT_INVALIDE ; aucune réinitialisation autorisée")
        with TD.lot(root, SOURCE_LABO, limite_fichiers=None, limite_secondes=None):
            manifeste_transit = TD.manifeste(root, SOURCE_LABO)
            fichiers_transit = manifeste_transit.setdefault("fichiers", {})
            if not isinstance(fichiers_transit, dict):
                raise ValueError("MANIFESTE_TRANSIT_FICHIERS_INVALIDES")
            for rang, chemin_manifeste in enumerate(manifests, start=1):
                dossier = chemin_manifeste.parent
                sidecar = dossier / PROVENANCE_LABO
                try:
                    manifeste_tranche = _json_sans_doublons(chemin_manifeste)
                    if not isinstance(manifeste_tranche, dict):
                        raise ValueError("MANIFESTE_TRANCHE_INVALIDE")
                    if manifeste_tranche.get("source_du_corpus", "COFFRE") != "TELECHARGEMENTS":
                        if sidecar.exists():
                            raise ValueError("PROVENANCE_PRESENTE_MAIS_SOURCE_NON_TELECHARGEMENTS")
                        continue
                    debut, fin = manifeste_tranche.get("tranche_debut_ms"), manifeste_tranche.get("tranche_fin_ms")
                    if (type(manifeste_tranche.get("format_version")) is not int
                            or manifeste_tranche["format_version"] != FORMAT_VERSION
                            or manifeste_tranche.get("identite") != dossier.name
                            or type(debut) is not int or type(fin) is not int or debut > fin):
                        raise ValueError("IDENTITE_OU_BORNES_TRANCHE_INVALIDES")
                    if not all((dossier / nom).is_file() for nom in (FICHIER_METAORDRES, FICHIER_CARNETS)):
                        raise ValueError("RUBANS_PREPARES_ABSENTS")
                    if not sidecar.is_file():
                        raise ValueError("PROVENANCE_TELECHARGEMENTS_ABSENTE")
                    sha_provenance = TD.sha256_fichier(sidecar)
                    if (not isinstance(manifeste_tranche.get("sha256_provenance_telechargements"), str)
                            or sha_provenance != manifeste_tranche["sha256_provenance_telechargements"]):
                        raise ValueError("SHA_PROVENANCE_NON_LIE_AU_MANIFESTE")
                    provenance = _json_sans_doublons(sidecar)
                    tranche = [debut, fin]
                    _verifier_provenance_directe(
                        provenance, tranche, metaordres=manifeste_tranche.get("metaordres"),
                        carnets=manifeste_tranche.get("lignes_carnets"),
                    )
                    empreintes = provenance["empreintes"]
                    directs = [(cle, sha) for cle, sha in empreintes.items()
                               if isinstance(cle, str) and cle.startswith("cryptohftdata/")]
                    resultat["tranches_recevables"] += 1
                    resultat["references_directes"] += len(directs)
                    sha_manifeste = TD.sha256_fichier(chemin_manifeste)
                    for cle, sha in sorted(directs):
                        try:
                            morceaux = cle.split("/")
                            if (len(morceaux) != 5 or morceaux[0] != "cryptohftdata"
                                    or not re.fullmatch(r"[a-zA-Z0-9_-]+", morceaux[1])
                                    or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", morceaux[2])
                                    or not re.fullmatch(r"\d{2}", morceaux[3]) or int(morceaux[3]) > 23
                                    or not re.fullmatch(r"[A-Za-z0-9_.%~-]+", morceaux[4])
                                    or not re.fullmatch(r"[0-9a-f]{64}", sha)):
                                raise ValueError("CLE_OU_SHA_HORS_FORMAT")
                            type_, jour, heure, symbole = morceaux[1:]
                            dt.date.fromisoformat(jour)
                            origine = root / CACHE_LECTEUR / type_ / jour / heure / f"{symbole}.parquet"
                            origine_resolue = origine.resolve(strict=True)
                            if not origine_resolue.is_relative_to(cache_root) or not origine_resolue.is_file():
                                raise ValueError("FICHIER_SOURCE_HORS_CACHE_LABO")
                            taille = origine_resolue.stat().st_size
                            rel = cible = None
                            preuve_existante = None
                            for longueur in (16, 24, 32, 40, 48, 56, 64):
                                candidat_rel = f"{type_}/{jour}/{heure}/{symbole}__{sha[:longueur]}.parquet"
                                candidat = transit_root / candidat_rel
                                preuve = fichiers_transit.get(candidat_rel)
                                if preuve and preuve.get("sha256") != sha:
                                    continue
                                if candidat.exists() and not preuve and TD.sha256_fichier(candidat) != sha:
                                    continue
                                if candidat.exists() and preuve and preuve.get("sha256") == sha:
                                    rel, cible, preuve_existante = candidat_rel, candidat, preuve
                                    break
                                rel, cible, preuve_existante = candidat_rel, candidat, preuve
                                break
                            if rel is None or cible is None:
                                raise ValueError("AUCUN_NOM_TRANSIT_LIBRE")
                            if (cible.is_file() and preuve_existante and preuve_existante.get("sha256") == sha
                                    and preuve_existante.get("statut") == TD.VALIDE):
                                resultat["fichiers_deja_presents"] += 1
                                continue
                            if TD.sha256_fichier(origine_resolue) != sha:
                                raise ValueError("SHA_CACHE_DIFFERENT_DU_RECU_TRANCHE")
                            if not cible.exists():
                                cible.parent.mkdir(parents=True, exist_ok=True)
                                try:
                                    os.link(origine_resolue, cible)
                                except OSError:
                                    temporaire = cible.with_name(f"{cible.name}.{os.getpid()}.tmp")
                                    try:
                                        shutil.copy2(origine_resolue, temporaire)
                                        os.replace(temporaire, cible)
                                    finally:
                                        temporaire.unlink(missing_ok=True)
                            lignes = pq.ParquetFile(cible).metadata.num_rows
                            TD.inscrire(
                                root, SOURCE_LABO, rel, sha, taille,
                                {"jour": jour, "lignes": lignes, "format": "parquet",
                                 "origine": "CryptoHFTData ; lu par une tranche préparée du labo",
                                 "palier": "EXTERNE_UNIQUEMENT",
                                 "recu_tranche": {"run": dossier.parents[1].name, "identite": dossier.name,
                                                  "debut_ms": debut, "fin_ms": fin,
                                                  "sha256_manifeste": sha_manifeste,
                                                  "sha256_provenance": sha_provenance}},
                            )
                            resultat["fichiers_stages"] += 1
                        except Exception as exc:  # noqa: BLE001 - les défauts de preuve sont visibles et bloquants
                            noter_erreur(dossier.name, cle, f"{type(exc).__name__}: {exc}")
                except Exception as exc:  # noqa: BLE001 - un reçu mauvais ne devient jamais une admission implicite
                    noter_erreur(dossier.name, "RECU_TRANCHE", f"{type(exc).__name__}: {exc}")
                if progres and (rang == 1 or rang % 25 == 0 or rang == len(manifests)):
                    progres(f"[LABO → CERTIFICATEUR] reçus {rang}/{len(manifests)} ; "
                            f"{resultat['references_directes']} références directes, "
                            f"{resultat['fichiers_stages']} nouveaux fichiers préparés, "
                            f"{resultat['erreurs_total']} erreur(s)")
    except Exception as exc:  # noqa: BLE001 - manifeste global impossible à publier
        noter_erreur("TRANSIT", "MANIFESTE", f"{type(exc).__name__}: {exc}")
    return resultat


def _en_ligne(root: Path, rel: Path, m: dict[str, Any]) -> bool:
    import presence_en_ligne as PEL
    return PEL.en_ligne(root, rel, sha256=m.get("sha256"), octets=m.get("octets"))


def admettre_source(root: Path, source: str, transit: Path, *,
                    progres: Callable[[str], None] | None = None) -> tuple[Counter, dict[str, dict[str, Any]]]:
    root = Path(root)
    man = json.loads((root / transit / "MANIFESTE.json").read_text(encoding="utf-8"))
    p_adm = root / COFFRE_EXTERNE / source / "ADMISSION.json"
    try:
        admis = json.loads(p_adm.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        admis = {"source": source, "fichiers": {}}
    c: Counter = Counter(ADMIS=0, DEJA_ADMIS=0, REFUSE=0, REJETE_A_LA_SOURCE=0, DEJA_AU_COFFRE=0, A_LA_DEMANDE=0)
    fichiers = sorted(man.get("fichiers", {}).items())
    derniere_annonce = time.monotonic()
    for rang, (rel, m) in enumerate(fichiers, start=1):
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
        if not origine.is_file() and _en_ligne(root, transit / rel, m):
            # Mesure AI (Grok Bot) : retiré du disque, inscrit au dépôt privé sous la même empreinte : ni refusé, ni
            # effacé de l'admission (la preuve reste ; il revient par coffre_en_ligne.ramener s'il est lu).
            c["EN_LIGNE"] += 1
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
        maintenant = time.monotonic()
        if progres and (rang == 1 or rang == len(fichiers) or maintenant - derniere_annonce >= 2.0):
            progres(f"[ADMISSION EXTERNE] {source}: {rang}/{len(fichiers)} fichiers examinés")
            derniere_annonce = maintenant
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


def admettre(root: Path, *, sources: set[str] | None = None,
             progres: Callable[[str], None] | None = None) -> dict[str, dict[str, Any]]:
    root = Path(root)
    bilan: dict[str, dict[str, Any]] = {}
    handoff: dict[str, Any] | None = None
    if sources is None or SOURCE_LABO in sources:
        handoff = stager_tranches_labo(root, progres=progres)
    jeux_par_source: dict[str, dict[str, dict[str, Any]]] = {}
    licences: dict[str, str] = {}
    transits = sources_en_transit(root)
    if sources is not None:
        transits = {source: transit for source, transit in transits.items() if source in sources}
    for source, transit in transits.items():
        if progres:
            progres(f"[ADMISSION EXTERNE] {source}: vérification SHA-256 et admission")
        c, jeux = admettre_source(root, source, transit, progres=progres)
        bilan[source] = dict(c)
        jeux_par_source[source] = jeux
        try:
            licences[source] = json.loads((root / transit / "MANIFESTE.json").read_text(encoding="utf-8")).get("licence")
        except (OSError, ValueError):
            licences[source] = None
    if handoff is not None:
        entree = bilan.setdefault(SOURCE_LABO, {"ADMIS": 0, "DEJA_ADMIS": 0, "REFUSE": 0,
                                                 "REJETE_A_LA_SOURCE": 0, "DEJA_AU_COFFRE": 0,
                                                 "A_LA_DEMANDE": 0})
        entree.update({
            "TRANCHES_LUES": int(handoff["tranches_recevables"]),
            "REFERENCES_DIRECTES": int(handoff["references_directes"]),
            "FICHIERS_STAGES": int(handoff["fichiers_stages"]),
            "FICHIERS_DEJA_PRESENTS": int(handoff["fichiers_deja_presents"]),
            "RECUS_EN_COURS": int(handoff["reçus_en_cours"]),
            "ERREURS_PROVENANCE": int(handoff["erreurs_total"]),
            "ERREURS_DETAIL": handoff["erreurs"],
        })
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
    p.add_argument("--source", action="append", choices=sorted(DESCRIPTIONS),
                   help="admettre uniquement cette source (répéter pour plusieurs ; défaut : toutes)")
    a = p.parse_args(argv)
    bilan = admettre(Path(a.root), sources=set(a.source) if a.source else None,
                     progres=lambda message: print(message, flush=True))
    for source, c in bilan.items():
        print(f"  {source:<20} admis {c.get('ADMIS', 0):>6}  deja {c.get('DEJA_ADMIS', 0):>6}  "
              f"REFUSES {c.get('REFUSE', 0):>4}  rejetes a la source {c.get('REJETE_A_LA_SOURCE', 0):>4}"
              f"  deja compactes au coffre {c.get('DEJA_AU_COFFRE', 0):>4}", flush=True)
        if source == SOURCE_LABO:
            print(f"  [REÇUS LABO] {c.get('TRANCHES_LUES', 0)} tranche(s) ; "
                  f"{c.get('REFERENCES_DIRECTES', 0)} références directes ; "
                  f"{c.get('FICHIERS_STAGES', 0)} nouveaux fichiers ; "
                  f"{c.get('FICHIERS_DEJA_PRESENTS', 0)} déjà présents ; "
                  f"{c.get('RECUS_EN_COURS', 0)} reçu(s) sans manifeste, en attente ; "
                  f"{c.get('ERREURS_PROVENANCE', 0)} erreur(s) de preuve", flush=True)
            for erreur in c.get("ERREURS_DETAIL", [])[:20]:
                print(f"  [ERREUR REÇU LABO] {erreur['tranche']} {erreur['cle']} : {erreur['motif']}", flush=True)
    return 1 if any(c.get("REFUSE") or c.get("ERREURS_PROVENANCE") for c in bilan.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
