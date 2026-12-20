r"""CARNETS, TRADES, PRIX DE MARQUE ET INTÉRÊT OUVERT des jours qui manquent au labo, depuis CryptoHFTData SANS CLÉ
(13/12/2026). LECTURE SEULE, sans compte, au rythme public (60 fichiers par minute).

    appelé par tools\telecharger_donnees.py --jobs cryptohftdata   (TELECHARGER_DONNEES.cmd)

Florent, 13/12 : « je ne veux plus qu'on collecte manuellement [...] couvrir absolument 100 % des données nécessaires
au labo en les téléchargeant. Et toutes les données qu'on télécharge doivent être prêtes pour passer au certificateur. »
La collecte en direct est arrêtée depuis le 13/12 vers 16:07 : les carnets (cœur du labo), les trades du marché et le
contexte de chaque jour suivant viennent d'ici. Sondé le 13/12 sans clé : le site publie jusqu'à la veille.

QUELS JOURS : du plus récent au plus ancien, chaque jour que rien ne couvre pour le besoin du labo (mesure de
``couverture_labo`` : coffre + téléchargements validés), et TOUJOURS les jours depuis l'arrêt de la collecte (le 13/12
n'a été collecté qu'en partie). Un jour n'est demandé qu'une fois publié en entier (2 h après sa fin).

QUELS COINS : ceux que la collecte suivait (``config/copy_vault_coins.json``, la même liste) + ceux que les comptes du
labo ont tradés ce jour-là (fills téléchargés et validés), au nom exact du catalogue public du site (casse : ``XYZ:NVDA``,
``KPEPE``). Le spot (``@107``) et les marchés que le site n'a pas sont comptés à part, jamais inventés.

RÈGLES (outil de Florent ``telecharger_cryptohftdata_max`` réutilisé, son dossier n'est jamais touché) :
  * fichiers gardés OCTET POUR OCTET, un ZIP par (type, jour) avec son MANIFESTE.json (symbole, heure, taille, SHA-256 ;
    heures absentes ; erreurs), écrit atomiquement ;
  * un jour avec des heures en erreur n'est PAS inscrit : au lancement suivant, seules ces heures sont redemandées ;
  * un jour sans aucun fichier est mis de côté (``<jour>.vide.<instant>.zip``) et redemandé plus tard ;
  * un fichier qui n'est ni parquet ni zstd (page d'erreur) : jour REJETÉ, mis de côté, jamais admis au coffre ;
  * budget de temps par lancement (arrêt propre entre deux jours) ; garde disque ; arrêt propre sur refus de la source ;
  * 13/12 (Florent : « il faut tout avoir, il faut les compresser en amont ») : chaque jour VALIDÉ est compacté SANS
    PERTE dès son arrivée, pendant que le jour suivant se télécharge (le site impose 60 fichiers par minute : le calcul
    a le temps). Compacteur de l'outil de Florent (``cryptohftdata_compacteur.compacter_zip``) : vérification de chaque
    fichier (empreinte, lecture), UN Parquet par jour rangé dans le tiroir EXTERNE du coffre (même chemin, même
    lecteur ``charger`` que les jours de l'outil avec clé), RELU et comparé à chaque fichier d'origine ; le ZIP n'est
    retiré qu'ensuite, et seulement si le compacté est plus petit. Sinon le ZIP reste VALIDÉ dans le transit.
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import threading
import time
import zipfile
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

import collecter_cryptohftdata as C
import cryptohftdata_compacteur as COMP
import pyarrow.compute as pc
import pyarrow.parquet as pq
import telecharger_cryptohftdata_max as MAX
import telecharger_donnees as TD
from cryptohftdata_reseau import ClientCHD, Regulateur

SOURCE = "cryptohftdata_sans_cle"
COMPACTE_AU_COFFRE = TD.COMPACTE_AU_COFFRE
#: 13/12 20:50 : niveau zstd de la compaction = celui du compacteur pour chaque type (19 ; 15 pour les carnets).
#: Mesuré sur 24 heures réelles de carnets du 10/12 (16,2 Mo) : 15 = 72,7 % en 14 s, 19 = 72,0 % en 54 s. Forcer 19
#: (essai du 13/12) coûtait ~2 h de calcul par jour de carnets, plus que ses 72 min de téléchargement : les zips
#: se seraient empilés sur le disque pour 0,7 point de place.
NIVEAU_COMPACTION: int | None = None
MARCHE = "hyperliquid_futures"
#: type du site -> besoin du labo (``couverture_labo.BESOINS``), dans l'ordre de priorité
TYPES = {"orderbook": "carnets_l2", "trades": "trades_marche", "mark_price": "contexte_actif",
         "open_interest": "contexte_actif"}
DEBUT = MAX.DEBUT_ARCHIVE.isoformat()           # 29/09/2025 : premier jour publié par le site
ARRET_COLLECTE = "2026-12-13"                   # collecte en direct arrêtée ce jour-là (accord de Florent)
#: 14/12/2026 : types que des juges EN AVANT lisent AU SITE seulement (protocole écrit d'avance) : depuis leur premier
#: jour, ils sont demandés même quand le coffre couvre le jour par sa propre source. Prix de marque : juges du portage
#: (règle gelée, marge de portefeuille ; ``etude_portage_elargi``, « CryptoHFTData, EXTERNE »), fenêtre du 3/12.
JUGES_EXTERNES = {"mark_price": "2026-12-03"}
DELAI_PUBLICATION_H = 2                         # le site publie chaque heure ~1 h après ; marge d'une heure
PAUSE_S = C.PAUSE_S                             # 60 fichiers par minute sans compte
BUDGET_S = 3 * 3600.0
RESERVE_GO = 30.0
FICHIER_COINS = Path("config") / "copy_vault_coins.json"
FILLS_DU_LABO = ("sqd_fills", "hydromancer_fills", "probioticfarmer_fills")
LICENCE = "cryptohftdata.com, accès public sans compte (conditions du site)"
REGLE_COINS = "config/copy_vault_coins.json + coins tradés ce jour-là par les comptes du labo (fills validés)"


def au_rythme(lire: Callable[[str], Any], *, pause_s: float = PAUSE_S, horloge: Callable[[], float] = time.monotonic,
              dormir: Callable[[float], None] = time.sleep) -> Callable[[str], Any]:
    """Au plus une demande toutes les ``pause_s`` secondes (limite publique sans compte)."""
    verrou, dernier = threading.Lock(), [float("-inf")]

    def lire_au_rythme(cle: str) -> Any:
        with verrou:
            attente = dernier[0] + pause_s - horloge()
            if attente > 0:
                dormir(attente)
            dernier[0] = horloge()
        return lire(cle)
    return lire_au_rythme


def _coins_config(root: Path) -> list[str]:
    try:
        d = json.loads((Path(root) / FICHIER_COINS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    coins = d.get("coins") if isinstance(d, dict) else d
    return [str(c) for c in coins or [] if str(c).strip()]


def fills_du_labo(root: Path) -> dict[str, list[Path]]:
    """jour -> fichiers de fills VALIDÉS des comptes du labo (toutes sources), lus une fois par lancement."""
    sortie: dict[str, list[Path]] = {}
    for source in FILLS_DU_LABO:
        for rel, m in (TD.manifeste(root, source).get("fichiers") or {}).items():
            if rel.startswith("comptes_du_labo/") and m.get("statut") == TD.VALIDE and m.get("jour"):
                sortie.setdefault(str(m["jour"]), []).append(Path(root) / TD.DOSSIER / source / rel)
    return sortie


def symboles(root: Path, jour: str, catalogue_type: list[str],
             fills: dict[str, list[Path]] | None = None) -> tuple[list[str], list[str]]:
    """(symboles au nom du catalogue, coins que le site n'a pas) pour ce jour."""
    voulus = set(_coins_config(root))
    for f in (fills or {}).get(jour, []):
        try:
            voulus.update(str(c) for c in pc.unique(pq.read_table(f, columns=["coin"]).column("coin")).to_pylist() if c)
        except Exception:  # noqa: BLE001 - un fichier illisible n'empêche pas les autres coins
            continue
    par_nom = {s.lower(): s for s in catalogue_type}
    trouves = sorted({par_nom[c.lower()] for c in voulus if c.lower() in par_nom})
    hors = sorted(c for c in voulus if c.lower() not in par_nom)
    return trouves, hors


def _valides(root: Path) -> set[str]:
    dossier = Path(root) / TD.DOSSIER / SOURCE
    return {rel for rel, m in (TD.manifeste(root, SOURCE).get("fichiers") or {}).items()
            if m.get("statut") == TD.VALIDE and (dossier / rel).is_file()}


def _compacte_en_ligne(root: Path, type_: str, jour: str) -> bool:
    import presence_en_ligne as PEL
    return PEL.en_ligne(root, COMP.chemin_compacte(root, MARCHE, type_, jour))


def plan(root: Path, *, debut: str, maintenant: dt.datetime, couverts: dict[str, set[str]],
         types: dict[str, list[str]], compte: dict[str, Any] | None = None) -> list[tuple[str, str]]:
    """(jour, type) à demander : jours récents d'abord, types dans l'ordre de priorité."""
    dernier = (maintenant - dt.timedelta(hours=DELAI_PUBLICATION_H)).date() - dt.timedelta(days=1)
    d0 = dt.date.fromisoformat(debut)
    faits = _valides(root)
    sortie: list[tuple[str, str]] = []
    d = dernier
    while d >= d0:
        jour = d.isoformat()
        for type_, besoin in TYPES.items():
            if not types.get(type_):
                continue
            if (f"{MARCHE}/{type_}/{jour}.zip" in faits or COMP.chemin_compacte(root, MARCHE, type_, jour).is_file()
                    or _compacte_en_ligne(root, type_, jour)):          # mesure AI : retiré du disque, pas perdu
                if compte is not None:
                    compte["deja_faits"] = compte.get("deja_faits", 0) + 1
                continue
            if (jour >= ARRET_COLLECTE or jour >= JUGES_EXTERNES.get(type_, "9999-12-31")
                    or jour not in couverts.get(besoin, set())):
                sortie.append((jour, type_))
        d -= dt.timedelta(days=1)
    return sortie


def couverts_par_besoin(root: Path, debut: str, maintenant: dt.datetime) -> dict[str, set[str]]:
    import couverture_labo as CL

    r = CL.mesurer(root, debut=debut, aujourdhui=maintenant.date().isoformat())
    d0, fin = dt.date.fromisoformat(debut), dt.date.fromisoformat(r["fin"])
    tous = {(d0 + dt.timedelta(days=i)).isoformat() for i in range((fin - d0).days + 1)}
    sortie: dict[str, set[str]] = {}
    for besoin in set(TYPES.values()):
        trous: set[str] = set()
        for a, b in r["besoins"][besoin]["trous"]:
            x, y = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
            while x <= y:
                trous.add(x.isoformat())
                x += dt.timedelta(days=1)
        sortie[besoin] = tous - trous
    return sortie


def charger_catalogue(root: Path) -> dict[str, list[str]]:
    """Liste publique des symboles : celle de l'outil de Florent si elle a moins de 24 h, sinon la nôtre, sinon relue."""
    notre = Path(root) / TD.DOSSIER / SOURCE / "CATALOGUE_SYMBOLES.json"
    for chemin in (Path(root) / MAX.BRUT / "CATALOGUE_SYMBOLES.json", notre):
        recent = MAX.catalogue_recent(chemin)
        if recent is not None:
            return recent[0].get(MARCHE) or {}
    cat = MAX.catalogue()
    TD._ecrire_atomique(notre, json.dumps({"lu_a": time.time(), "marches": cat}, ensure_ascii=False).encode("utf-8"))
    return cat.get(MARCHE) or {}


def _instant() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%f")


def _conclure(root: Path, dossier: Path, jour: str, type_: str, ligne: dict[str, Any], coins: list[str],
              hors: list[str], compte: dict[str, Any]) -> str:
    rel = f"{MARCHE}/{type_}/{jour}.zip"
    cible = dossier / rel
    if ligne["erreurs"]:
        compte["a_reparer"] += 1
        return f"{ligne['erreurs']} heure(s) en erreur : non inscrit, seules elles seront redemandées"
    if not ligne["fichiers"]:
        os.replace(cible, cible.with_name(f"{jour}.vide.{_instant()}.zip"))
        compte["vides"] += 1
        return "aucun fichier publié : mis de côté, redemandé plus tard"
    with zipfile.ZipFile(cible) as z:
        man = json.loads(z.read("MANIFESTE.json"))
    inconnus = sum(1 for f in man.get("fichiers") or [] if f.get("format") not in ("parquet", "zstd"))
    motifs = [f"{inconnus} fichier(s) ni parquet ni zstd (page d'erreur servie à la place des données ?)"] if inconnus else []
    if motifs:
        mis_de_cote = cible.with_name(f"{jour}.rejete.{_instant()}.zip")
        os.replace(cible, mis_de_cote)
        rel, cible = mis_de_cote.relative_to(dossier).as_posix(), mis_de_cote
        compte["rejetes"] += 1
    else:
        compte["jours_ecrits"] += 1
        compte["fichiers"] += ligne["fichiers"]
        compte["octets"] += ligne["octets"]
    TD.inscrire(root, SOURCE, rel, TD.sha256_fichier(cible), cible.stat().st_size, {
        "jour": jour, "type": type_, "marche": MARCHE, "url": C.BASE, "origine": "SOURCE EXTERNE CryptoHFTData (sans compte)",
        "licence": LICENCE, "regle_coins": REGLE_COINS, "symboles": len(coins), "fichiers_horaires": ligne["fichiers"],
        "heures_absentes": ligne["absents"], "coins_hors_catalogue": hors[:100], "motifs": motifs})
    return "REJETÉ : " + motifs[0] if motifs else "validé"


def _a_compacter(root: Path) -> list[str]:
    """ZIP validés du transit pas encore compactés (lancement précédent arrêté avant la fin, réglage changé, perte
    détectée à retenter) ; un jour déjà jugé avec le même réglage n'est pas relu à chaque lancement."""
    dossier = Path(root) / TD.DOSSIER / SOURCE
    sortie = []
    for rel, m in sorted((TD.manifeste(root, SOURCE).get("fichiers") or {}).items()):
        if m.get("statut") != TD.VALIDE or not rel.endswith(".zip") or not (dossier / rel).is_file():
            continue
        if (m.get("compaction") and m.get("compaction") != "PERTE_DETECTEE_RIEN_RETIRE"
                and m.get("config_compaction") == COMP.CONFIG):
            continue
        sortie.append(rel)
    return sortie


def _marquer_compacte(m: dict[str, Any], ligne: dict[str, Any]) -> None:
    m.update(statut=COMPACTE_AU_COFFRE, parquet=(COMP.CERTIFIE / ligne["parquet"]).as_posix(),
             parquet_sha256=ligne["parquet_sha256"], octets_parquet=ligne["octets_parquet"], compaction="COMPACTE",
             config_compaction=ligne.get("config") or COMP.CONFIG, lignes=ligne.get("lignes"),
             compacte_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))


def _retirer_zip_si_meme_empreinte(zip_: Path, sha256: str | None) -> bool:
    """Le ZIP du transit n'est retiré qu'une fois le jour INSCRIT (index du coffre + manifeste du transit), et
    seulement s'il est bien celui qui a été compacté (même empreinte)."""
    if not sha256 or not zip_.is_file() or TD.sha256_fichier(zip_) != sha256:
        return False
    zip_.unlink()
    return True


def _reprendre_compactions(root: Path, compte: dict[str, Any]) -> None:
    """13/12 23:20, mesuré sur le vrai 10/12 : le fil de compaction relit le Parquet identique, mais l'inscription
    attend le tour suivant de la boucle (après le jour suivant, ~75 min). Un arrêt dans cet intervalle laissait un jour
    VÉRIFIÉ invisible au labo et jamais redemandé. Au relancement, un jour encore « validé » dont le Parquet est au
    coffre est inscrit SANS rien recompacter, seulement si :
      - le manifeste gardé à côté du Parquet (écrit APRÈS la relecture identique, AVANT le renommage final) porte
        l'empreinte du ZIP validé, et
      - le Parquet a EXACTEMENT l'empreinte relue.
    Une ligne d'index déjà écrite (arrêt juste après l'inscription) est reprise telle quelle : jamais de doublon. Un
    Parquet d'une autre empreinte n'est jamais inscrit : compté refusé (refait depuis le ZIP s'il est encore là)."""
    dossier = root / TD.DOSSIER / SOURCE
    man = TD.manifeste(root, SOURCE)
    fichiers = man.get("fichiers") or {}
    inscrits: dict[str, dict[str, Any]] = {}
    p_index = root / COMP.CERTIFIE / COMP.INDEX
    if p_index.is_file():
        for x in p_index.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(x)
            except ValueError:
                continue
            if d.get("verdict") == "COMPACTE" and d.get("zip_sha256"):
                inscrits[d["zip_sha256"]] = d
    a_retirer: list[tuple[Path, str]] = []
    change = False
    for rel, m in sorted(fichiers.items()):
        if not rel.endswith(".zip") or not m.get("sha256"):
            continue
        if m.get("statut") == COMPACTE_AU_COFFRE:                 # arrêt entre le manifeste et le retrait du ZIP
            a_retirer.append((dossier / rel, m["sha256"]))
            continue
        if m.get("statut") != TD.VALIDE or not (m.get("marche") and m.get("type") and m.get("jour")):
            continue
        cible = COMP.chemin_compacte(root, m["marche"], m["type"], m["jour"])
        p_garde = COMP.chemin_manifeste(root, m["marche"], m["type"], m["jour"])
        if not cible.is_file() or not p_garde.is_file():
            continue
        try:
            garde = json.loads(gzip.decompress(p_garde.read_bytes()))  # zstd-ok: manifeste du tiroir EXTERNE (gzip du compacteur)
        except (OSError, ValueError):
            continue
        if garde.get("zip_sha256") != m["sha256"]:
            continue                                               # un autre ZIP : la voie normale le juge
        sha_pq = TD.sha256_fichier(cible)
        if sha_pq != garde.get("parquet_sha256"):
            compte["reprises_refusees"] += 1
            print(f"    REPRISE REFUSÉE : {rel} : le Parquet au coffre n'a pas l'empreinte de sa relecture", flush=True)
            continue
        ligne = inscrits.get(m["sha256"])
        if ligne is None or ligne.get("parquet_sha256") != sha_pq:
            meta = pq.ParquetFile(cible).metadata
            origine = garde.get("manifeste_d_origine") or {}
            certif = dict(garde.get("certification") or {})
            ligne = {"zip": f"{SOURCE}/{rel}", "zip_sha256": m["sha256"], "octets_zip": garde.get("octets_zip"),
                     "palier": "EXTERNE", "jamais_safe": True, "a": time.time(), "marche": m["marche"],
                     "type": m["type"], "jour": m["jour"], "fichiers": len(origine.get("fichiers") or []),
                     "config": garde.get("config"), "couverture": garde.get("couverture"),
                     "octets_parquet": cible.stat().st_size, "niveau_zstd": garde.get("niveau_zstd"),
                     "lignes": meta.num_rows, "groupes": meta.num_row_groups,
                     "anomalies": certif.get("anomalies") or {}, "verifie": True, "verdict": "COMPACTE",
                     "parquet": cible.relative_to(root / COMP.CERTIFIE).as_posix(), "parquet_sha256": sha_pq,
                     "gain_octets": int(garde.get("octets_zip") or 0) - cible.stat().st_size,
                     "brut_retire": not (dossier / rel).is_file(),
                     "reprise": "inscrit au relancement depuis le manifeste gardé à côté du Parquet (relecture "
                                "identique faite avant l'arrêt ; empreintes du ZIP et du Parquet contrôlées)"}
            ligne = COMP.consigner(root, {"index": ligne, "certification": certif})
        _marquer_compacte(m, ligne)
        a_retirer.append((dossier / rel, m["sha256"]))
        compte["reprises"] += 1
        change = True
        print(f"    repris au relancement, relu identique avant l'arrêt : {rel}", flush=True)
    if change:
        TD._ecrire_manifeste(root, SOURCE, man)                    # inscrit AVANT tout retrait de ZIP
    for zip_, sha in a_retirer:
        _retirer_zip_si_meme_empreinte(zip_, sha)


def _apres_compaction(root: Path, rel: str, r: dict[str, Any], compte: dict[str, Any]) -> None:
    """Consigne le verdict (index et certification EXTERNE), met l'entrée du transit à jour (fil principal), et
    SEULEMENT ENSUITE retire le ZIP compacté (13/12 23:20 : il était retiré dans le fil, avant l'inscription)."""
    ligne = COMP.consigner(root, r)
    man = TD.manifeste(root, SOURCE)
    m = man["fichiers"].get(rel)
    if m is None:
        return
    if ligne.get("verdict") == "COMPACTE":
        _marquer_compacte(m, ligne)
        compte["compactes"] += 1
        compte["octets_gagnes"] += int(ligne.get("gain_octets") or 0)
        print(f"    compacté au coffre, relu identique : {rel}  {ligne['octets_zip'] / 1e6:,.0f} -> "
              f"{ligne['octets_parquet'] / 1e6:,.0f} Mo", flush=True)
    else:
        m.update(compaction=ligne.get("verdict"), raison_compaction=ligne.get("raison"), config_compaction=COMP.CONFIG)
        compte["non_compactes"] += 1
        print(f"    gardé tel quel (VALIDÉ) : {rel} : {ligne.get('verdict')} {ligne.get('raison') or ''}"[:220], flush=True)
    TD._ecrire_manifeste(root, SOURCE, man)
    if ligne.get("verdict") == "COMPACTE":
        _retirer_zip_si_meme_empreinte(root / TD.DOSSIER / SOURCE / rel, ligne.get("zip_sha256"))


def _compacter(zip_: Path, root: Path, etiquette: str) -> dict[str, Any]:
    try:
        return COMP.compacter_zip(zip_, root, etiquette=etiquette, niveau=NIVEAU_COMPACTION, retirer_brut=False)
    except Exception as x:  # noqa: BLE001 -- jamais d'arrêt du téléchargement : le ZIP reste VALIDÉ, retenté
        return {"index": {"zip": etiquette, "verdict": "PERTE_DETECTEE_RIEN_RETIRE",
                          "raison": f"{type(x).__name__}: {str(x)[:300]}"}, "certification": {}}


def lecteur_du_site(root: Path, journal: Path) -> Callable[[str], Any]:
    """Le site, sans clé, au rythme COMMUN de tous les programmes du labo (14/12/2026 : le pont du labo le lit en même
    temps ; chacun à son rythme, ils doublaient la limite publique). Voir ``cryptohftdata_rythme``."""
    import cryptohftdata_rythme as RY

    client = ClientCHD(None, regulateur=Regulateur(depart=1, maximum=1, minimum=1), journal=journal)
    return RY.au_rythme_commun(client.lire, root)


def executer(root: Path, *, lire: Callable[[str], Any] | None = None, catalogue: dict[str, list[str]] | None = None,
             couverts: dict[str, set[str]] | None = None, debut: str = DEBUT, maintenant: dt.datetime | None = None,
             budget_s: float = BUDGET_S, horloge: Callable[[], float] = time.monotonic,
             reserve_go: float = RESERVE_GO, compacter: bool = True, types: Any = None) -> dict[str, Any]:
    """Un passage. ``types`` borne les types demandés (14/12 : le labo ne prend que les prix de marque, les carnets et
    les trades étant lus à la demande par le pont)."""
    root = Path(root)
    dossier = root / TD.DOSSIER / SOURCE
    dossier.mkdir(parents=True, exist_ok=True)
    maintenant = maintenant or dt.datetime.now(dt.timezone.utc)
    t0 = horloge()
    compte: dict[str, Any] = {"jours_ecrits": 0, "deja_faits": 0, "a_reparer": 0, "vides": 0, "rejetes": 0,
                              "fichiers": 0, "octets": 0, "temporaires_retires": MAX.nettoyer_temporaires(dossier),
                              "compactes": 0, "non_compactes": 0, "octets_gagnes": 0, "reprises": 0,
                              "reprises_refusees": 0}
    if compacter:
        compte["temporaires_retires"] += COMP.nettoyer_temporaires(root)
    cat = catalogue if catalogue is not None else charger_catalogue(root)
    if types is not None:
        cat = {k: v for k, v in cat.items() if k in set(types)}
    if couverts is None:
        couverts = couverts_par_besoin(root, debut, maintenant)
    taches = plan(root, debut=debut, maintenant=maintenant, couverts=couverts, types=cat, compte=compte)
    compte["plan"] = len(taches)
    print(f"  {len(taches)} (jour, type) à demander, les plus récents d'abord ; {compte['deja_faits']} déjà faits", flush=True)
    if lire is None:
        lire = lecteur_du_site(root, dossier / "ERREURS_RESEAU.ndjson")
    garde = MAX.garde(dossier, reserve_go)
    fills = fills_du_labo(root)
    jour = type_ = ""
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="compaction") if compacter else None
    en_cours: dict[Future, str] = {}

    def lancer(rel: str) -> None:
        if pool is not None:
            en_cours[pool.submit(_compacter, dossier / rel, root, f"{SOURCE}/{rel}")] = rel

    def recolter(attendre: bool) -> None:
        for f in list(en_cours):
            if attendre or f.done():
                _apres_compaction(root, en_cours.pop(f), f.result(), compte)

    def garder_et_inscrire() -> None:
        """16/12/2026 (Y) : appelé par ecrire_jour tous les 1 000 fichiers. Un jour compacté pendant le
        téléchargement du suivant est inscrit à l'index tout de suite, pas ~2 h 30 plus tard entre deux jours."""
        garde()
        recolter(False)

    try:
        with TD.lot(root, SOURCE):
            if compacter:
                _reprendre_compactions(root, compte)
            for rel in (_a_compacter(root) if compacter else []):
                lancer(rel)
            for jour, type_ in taches:
                recolter(False)
                if horloge() - t0 > budget_s:
                    compte["arret"] = f"budget de {budget_s / 3600:.1f} h atteint ; la suite au lancement suivant"
                    break
                coins, hors = symboles(root, jour, cat.get(type_) or [], fills)
                if not coins:
                    continue
                garde()
                debut_s = time.monotonic()
                ligne = MAX.ecrire_jour(dossier, MARCHE, type_, jour, coins, lire, en_parallele=1, garde_disque=garder_et_inscrire)
                etat = _conclure(root, dossier, jour, type_, ligne, coins, hors, compte)
                if etat == "validé":
                    lancer(f"{MARCHE}/{type_}/{jour}.zip")
                print(f"    {jour} {type_:14s} {len(coins):4d} coins {ligne['fichiers']:7,d} fichiers "
                      f"{ligne['octets'] / 1e6:9.1f} Mo  {time.monotonic() - debut_s:6.0f} s  {etat}", flush=True)
    except MAX.DisquePlein as e:
        compte["arret"] = f"disque : {e}"
    except MAX.Refus as e:
        compte["arret"] = f"{jour} {type_} : refus de la source ({e}) ; reprise au lancement suivant"
    finally:
        if en_cours:
            print(f"  fin des compactions en cours ({len(en_cours)})...", flush=True)
        recolter(True)                             # toujours consigné, même sur arrêt (disque, refus, budget)
        if pool is not None:
            pool.shutdown(wait=True)
    if compte["compactes"] or compte["reprises"]:
        try:
            COMP.ecrire_index_externe(root)             # le coffre et le labo savent ce qui est rangé
        except (OSError, ValueError) as x:
            compte["index_externe"] = f"non réécrit : {type(x).__name__}"
    return compte
