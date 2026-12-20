r"""FILLS COMPLETS DES COMPTES DU LABO depuis SQD Portal (13/12/2026). LECTURE SEULE, sans clé, sans compte.

    appelé par tools\telecharger_donnees.py --jobs sqd   (TELECHARGER_DONNEES.cmd)

Florent, 13/12 : « je ne veux plus qu'on collecte manuellement [...] couvrir absolument 100 % des données nécessaires
au labo en les téléchargeant ». Hydromancer s'arrête au 17/11/2026 (copie figée) et l'API d'Hyperliquid ne rend que les
10 000 derniers fills d'un compte (nos comptes les plus actifs en font 300 000 par jour). SQD Portal sert TOUS les fills
d'Hyperliquid (toutes les places, HIP-3 compris), en temps réel, filtrables par compte, sans clé (offre publique,
capacité partagée : on attend le délai « Retry-After » demandé quand il est saturé).

Recoupé le 13/12 sur le 17/11/2026 00:00-01:00 UTC, nos 3 comptes les plus actifs : 59 952 fills chez SQD, les mêmes
59 952 chez Hydromancer (compte + trade_id), 0 écart de prix, taille, frais, PnL, position de départ, ordre, hash, heure.

Un fichier par jour UTC ENTIER (jamais un jour que le portail n'a pas fini) : ``comptes_du_labo/<jour>.parquet``, les
champs du portail tels quels, décimaux EXACTS (jamais de float). Les adresses vont par paquets (le portail refuse une
requête trop grosse : 9 848 adresses refusées, 5 000 acceptées). Un compte ajouté plus tard au labo : seuls ses fills
sont demandés, dans un complément ``comptes_du_labo/<jour>+<empreinte>.parquet``. Un jour avec un fill en double
(compte + trade_id) ou un compte non demandé est REJETÉ (jamais admis au coffre) et refait au lancement suivant.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import time
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import hydromancer_fills as HF
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import telecharger_donnees as TD

SOURCE = "sqd_fills"
BASE = "https://portal.sqd.dev/datasets/hyperliquid-fills"
#: premier jour qu'Hydromancer n'a pas (sa copie figée s'arrête au 17/11/2026)
DEBUT = "2026-11-18"
PAQUET = 4_000                    # adresses par requête (9 848 : « Query is too large » ; 5 000 : acceptée)
MARGE_BLOCS = 50                  # ~35 s de blocs de part et d'autre du jour ; les fills hors du jour sont écartés
ATTENTE_MAX_S = 1_800             # portail saturé plus longtemps : arrêt propre, reprise au lancement suivant
LOT_LIGNES = 100_000
LICENCE = "données publiques de la chaîne Hyperliquid, servies par SQD Portal (offre publique, sans clé)"
DEC = pa.decimal128(38, 18)
TS = pa.timestamp("ms", tz="UTC")
SCHEMA = pa.schema([
    ("block_number", pa.int64()), ("block_time", TS), ("fillIndex", pa.int64()), ("user", pa.string()),
    ("coin", pa.string()), ("px", DEC), ("sz", DEC), ("side", pa.string()), ("time", TS), ("startPosition", DEC),
    ("dir", pa.string()), ("closedPnl", DEC), ("hash", pa.string()), ("oid", pa.uint64()), ("crossed", pa.bool_()),
    ("fee", DEC), ("builderFee", DEC), ("tid", pa.uint64()), ("cloid", pa.string()), ("feeToken", pa.string()),
    ("builder", pa.string()), ("twapId", pa.uint64())])
CHAMPS = [n for n in SCHEMA.names if n not in ("block_number", "block_time")]
DECIMAUX = {n for n in SCHEMA.names if SCHEMA.field(n).type == DEC}


class Sature(RuntimeError):
    """Le portail public est resté saturé plus de ATTENTE_MAX_S."""


class RefusPortail(RuntimeError):
    """Le portail a refusé une requête (4xx/5xx hors saturation) : arrêt propre, reprise au lancement suivant."""


def _appel(client: httpx.Client, methode: str, url: str, **kw: Any) -> httpx.Response:
    attendu = 0.0
    while True:
        r = client.request(methode, url, headers={**TD.ENTETES, **kw.pop("headers", {})}, timeout=600, **kw)
        if r.status_code not in (429, 529):
            return r
        pause = max(1, int(r.headers.get("retry-after") or 1))
        attendu += pause
        if attendu > ATTENTE_MAX_S:
            raise Sature(f"portail saturé plus de {ATTENTE_MAX_S} s")
        time.sleep(pause)


def bloc_de(client: httpx.Client, secondes: int) -> int | None:
    r = _appel(client, "GET", f"{BASE}/timestamps/{secondes}/block")
    return int(r.json()["block_number"]) if r.status_code == 200 else None


def _empreinte(adresses: set[str]) -> str:
    return hashlib.sha256("\n".join(sorted(adresses)).encode()).hexdigest()


def _flux(client: httpx.Client, adresses: list[str], de: int, a: int, compte: dict[str, int]) -> Iterator[dict]:
    """Chaque bloc de [de, a] qui porte un fill de ces adresses ; reprise après le dernier bloc reçu."""
    q = {"type": "hyperliquidFills", "fromBlock": de, "toBlock": a,
         "fields": {"block": {"number": True, "timestamp": True}, "fill": dict.fromkeys(CHAMPS, True)},
         "fills": [{"user": adresses}]}
    while q["fromBlock"] <= a:
        # corps en CLAIR : le 13/12, le portail a refusé par intermittence un corps gzip (« invalid UTF-8 »)
        r = _appel(client, "POST", f"{BASE}/stream", content=json.dumps(q).encode(), headers={
            "Content-Type": "application/json", "Accept-Encoding": "gzip"})
        if r.status_code != 200:
            try:
                message = r.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = r.text[:200]
            raise RefusPortail(f"refus du portail ({r.status_code}) : {message}")
        compte["appels"] += 1
        compte["octets_recus"] += len(r.content)
        dernier = None
        for ligne in r.text.splitlines():
            if ligne.strip():
                b = json.loads(ligne, parse_float=Decimal)          # décimaux exacts : jamais de float
                dernier = int(b["header"]["number"])
                yield b
        if dernier is None:                                          # plus aucun bloc qui porte nos fills
            return
        q["fromBlock"] = dernier + 1


def _colonnes(lignes: list[dict]) -> pa.Table:
    cols: dict[str, list] = {n: [] for n in SCHEMA.names}
    for x in lignes:
        for n in SCHEMA.names:
            v = x.get(n)
            cols[n].append(Decimal(str(v)) if n in DECIMAUX and v is not None else v)
    return pa.table(cols, schema=SCHEMA)       # décimale qui ne tient pas en 18 chiffres : erreur, jamais arrondie


#: 13/12 : un fill est identifié par sa place dans la chaîne (bloc + fillIndex). (compte + trade_id) ne l'est pas : les
#: conversions automatiques de « poussière » spot ont TOUTES trade_id 0 (mesuré le 12/12 à 00:00:00.013 : 20 fills
#: d'un même compte, coins et ordres différents) ; l'ancienne règle avait rejeté à tort les 11 et 12/12.
REGLE_DOUBLONS = "bloc + fillIndex"
ANCIENNE_REGLE_DOUBLONS = "(compte + trade_id)"


def _doublons(chemin: Path) -> int:
    t = pq.read_table(chemin, columns=["block_number", "fillIndex"])
    if t.num_rows < 2:
        return 0
    blocs, index = t.column("block_number").to_numpy(), t.column("fillIndex").to_numpy()
    ordre = np.lexsort((index, blocs))
    b, i = blocs[ordre], index[ordre]
    return int(np.count_nonzero((b[1:] == b[:-1]) & (i[1:] == i[:-1])))


def _intrus(chemin: Path, adresses: set[str]) -> int:
    users = pq.read_table(chemin, columns=["user"]).column("user")
    return int(pc.sum(pc.invert(pc.is_in(users, value_set=pa.array(sorted(adresses))))).as_py() or 0) if len(users) else 0


def revalider(root: Path) -> int:
    """Jours REJETÉS par la seule ancienne règle des doublons : le fichier (complet) est relu avec la bonne règle ;
    validé si aucun vrai doublon ni compte non demandé, sans rien retélécharger."""
    man = TD.manifeste(root, SOURCE)["fichiers"]
    n = 0
    for rel, m in list(man.items()):
        motifs = m.get("motifs") or []
        if m.get("statut") != TD.REJETE or not motifs or not all(ANCIENNE_REGLE_DOUBLONS in x for x in motifs):
            continue
        f = Path(root) / TD.DOSSIER / SOURCE / rel
        demandees = HF._liste_enregistree(root, str(m.get("adresses_sha256")), SOURCE)
        if not f.is_file() or TD.sha256_fichier(f) != m.get("sha256") or not demandees:
            continue
        if _doublons(f) or _intrus(f, demandees):
            continue
        TD.inscrire(root, SOURCE, rel, m["sha256"], m["octets"], {
            **{k: v for k, v in m.items() if k not in ("statut", "motifs", "sha256", "octets", "recupere_utc", "jeu")},
            "motifs": [], "revalide": f"13/12/2026 : règle des doublons corrigée ({REGLE_DOUBLONS}) ; fichier relu, "
                                      f"rien retéléchargé ; rejet d'origine : {' ; '.join(motifs)}"})
        n += 1
    return n


def _ecrire_jour(client: httpx.Client, tmp: Path, triees: list[str], de: int, a: int, ms0: int, ms1: int,
                 compte: dict[str, int]) -> tuple[int, int, int]:
    lignes: list[dict] = []
    n, hors_jour, intrus = 0, 0, 0
    with TD.EcrivainParquet(tmp, SCHEMA) as w:                    # 13/12 : compressé fort en amont
        for i in range(0, len(triees), PAQUET):
            paquet = triees[i:i + PAQUET]
            demandes = set(paquet)
            for b in _flux(client, paquet, de, a, compte):
                for f in b.get("fills") or []:
                    if not ms0 <= int(f["time"]) < ms1:
                        hors_jour += 1
                        continue
                    intrus += f.get("user") not in demandes
                    lignes.append({**f, "block_number": int(b["header"]["number"]),
                                   "block_time": int(b["header"]["timestamp"])})
                if len(lignes) >= LOT_LIGNES:
                    w.write_table(_colonnes(lignes))
                    n += len(lignes)
                    lignes = []
        if lignes:
            w.write_table(_colonnes(lignes))
            n += len(lignes)
    return n, hors_jour, intrus


def _un_jour(root: Path, client: httpx.Client, jour: str, adresses: set[str], rel: str, de: int, a: int,
             compte: dict[str, int]) -> dict[str, Any]:
    t0 = dt.datetime.fromisoformat(jour).replace(tzinfo=dt.timezone.utc)
    ms0, ms1 = int(t0.timestamp() * 1000), int((t0 + dt.timedelta(days=1)).timestamp() * 1000)
    cible = root / TD.DOSSIER / SOURCE / rel
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_name(cible.name + ".part")
    try:
        n, hors_jour, intrus = _ecrire_jour(client, tmp, sorted(adresses), de, a, ms0, ms1, compte)
    except BaseException:
        tmp.unlink(missing_ok=True)          # jour inachevé : rien de partiel ne reste, il sera refait
        raise
    os.replace(tmp, cible)
    doublons = _doublons(cible)
    motifs = []
    if doublons:
        motifs.append(f"{doublons} fills en double ({REGLE_DOUBLONS})")
    if intrus:
        motifs.append(f"{intrus} fills d'un compte non demandé")
    actifs = pq.read_table(cible, columns=["user"]).column("user").unique() if n else []
    return {"motifs": motifs, "lignes": n, "comptes_actifs": len(actifs), "hors_jour_ecartes": hors_jour}


def _nom_du_jour_valide(rel: str, jour: Any) -> bool:
    try:
        date_valide = isinstance(jour, str) and dt.date.fromisoformat(jour).isoformat() == jour
    except ValueError:
        return False
    if not date_valide:
        return False
    nom = rel.removeprefix("comptes_du_labo/").removesuffix(".parquet")
    suffixe = nom.removeprefix(jour + "+")
    return (rel == f"comptes_du_labo/{nom}.parquet"
            and (nom == jour or (nom.startswith(jour + "+") and len(suffixe) == 12
                                 and all(c in "0123456789abcdef" for c in suffixe))))


def _verifier_fichiers_du_jour(root: Path, fichiers: dict[str, dict[str, Any]]) -> list[str]:
    """Les adresses d'un fichier absent ou altéré ne prouvent pas la couverture du jour."""
    invalides = []
    for rel, preuve in fichiers.items():
        if not _nom_du_jour_valide(rel, preuve.get("jour")):
            invalides.append(rel)
            continue
        chemin = Path(root) / TD.DOSSIER / SOURCE / rel
        try:
            valide = (chemin.is_file() and type(preuve.get("octets")) is int
                      and chemin.stat().st_size == preuve["octets"]
                      and TD.sha256_fichier(chemin) == preuve.get("sha256"))
        except OSError:
            valide = False
        if not valide and not chemin.exists():
            # Mesure AI (Grok Bot) : retiré du disque, inscrit au dépôt privé sous la même empreinte : couverture
            # prouvée, rien à « restaurer » au portail SQD (~470 Mo par jour).
            import presence_en_ligne as PEL
            valide = PEL.en_ligne(root, TD.DOSSIER / SOURCE / rel, sha256=preuve.get("sha256"),
                                  octets=preuve.get("octets"))
        if not valide:
            invalides.append(rel)
    return invalides


def adresses_pour_restauration(root: Path, rel: str, preuve: dict[str, Any]) -> set[str] | None:
    """Recette complète connue, sans interroger le portail ni promettre qu'il est disponible."""
    jour, digest, taille, blocs = (preuve.get(k) for k in ("jour", "sha256", "octets", "blocs"))
    if (not _nom_du_jour_valide(rel, jour) or not isinstance(digest, str) or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest) or type(taille) is not int or taille <= 0
            or not isinstance(blocs, list) or len(blocs) != 2 or any(type(b) is not int for b in blocs)
            or blocs[0] < 0 or blocs[0] > blocs[1]):
        return None
    empreinte = preuve.get("adresses_sha256")
    if (not isinstance(empreinte, str) or len(empreinte) != 64
            or any(c not in "0123456789abcdef" for c in empreinte)):
        return None
    try:
        adresses = HF._liste_enregistree(root, empreinte, SOURCE)
    except (OSError, UnicodeError):
        return None
    return adresses if adresses and _empreinte(adresses) == empreinte else None


def _restaurer_absent(root: Path, client: httpx.Client, rel: str, preuve: dict[str, Any],
                      compte: dict[str, Any]) -> bool:
    """Restaure seulement un fichier absent si les octets reproduisent le SHA historique."""
    adresses = adresses_pour_restauration(root, rel, preuve)
    if not adresses:
        return False
    jour, digest, taille, blocs = (preuve[k] for k in ("jour", "sha256", "octets", "blocs"))
    cible = Path(root) / TD.DOSSIER / SOURCE / rel
    if cible.exists() or HF._assez_de_place(root, 2 * 10**9):
        return False  # Les octets présents restent intacts, même altérés.
    # Une tentative différente reste disponible pour examen et n'écrase aucun reçu historique.
    candidat_rel = f"reparations/{digest}.parquet"
    candidat = Path(root) / TD.DOSSIER / SOURCE / candidat_rel
    if not candidat.exists():
        resultat = _un_jour(root, client, jour, set(adresses), candidat_rel, blocs[0], blocs[1], compte)
        if resultat["motifs"]:
            return False
    try:
        if candidat.stat().st_size != taille or TD.sha256_fichier(candidat) != digest:
            return False
        cible.parent.mkdir(parents=True, exist_ok=True)
        os.link(candidat, cible)  # Création exclusive, sans écrasement si un autre processus a restauré le fichier.
    except OSError:
        return False
    return True


def restaurer_jour_catalogue(root: Path, nom: str) -> None:
    """Repli du labo : fichier attendu (base ou complément), même SHA et même verrou."""
    rel = f"comptes_du_labo/{nom}.parquet"
    if not _nom_du_jour_valide(rel, nom.split("+", 1)[0]):
        return
    root = Path(root)
    verrou = root / TD.DOSSIER / "EN_COURS.lock"
    if TD._prendre_verrou(verrou) is None:
        return  # Le téléchargeur de fond peut déjà travailler sur le même fichier.
    try:
        preuve = TD.manifeste(root, SOURCE)["fichiers"].get(rel)
        if not isinstance(preuve, dict) or preuve.get("statut") != TD.VALIDE:
            return
        with httpx.Client(http2=False) as client:
            _restaurer_absent(root, client, rel, preuve, {"appels": 0, "octets_recus": 0})
    finally:
        verrou.unlink(missing_ok=True)


def executer(root: Path, client: httpx.Client, *, adresses: set[str] | None = None, depuis: str = DEBUT,
             aujourdhui: str | None = None) -> dict[str, Any]:
    """Chaque jour ENTIER de ``depuis`` à hier, du plus récent au plus ancien ; reprise exacte au lancement suivant."""
    root = Path(root)
    adresses = {a.lower() for a in (HF.adresses_du_labo(root) if adresses is None else adresses)}
    compte: dict[str, Any] = {"jours_traites": 0, "complements": 0, "deja_faits": 0, "pas_encore_entiers": 0,
                              "rejetes": 0, "lignes": 0, "appels": 0, "octets_recus": 0, "adresses": len(adresses)}
    if not adresses:
        return {**compte, "etat": "AUCUNE_ADRESSE"}
    compte["revalides"] = revalider(root)
    fin = dt.date.fromisoformat(aujourdhui or dt.datetime.now(dt.timezone.utc).date().isoformat())
    jours = [fin - dt.timedelta(days=k) for k in range(1, (fin - dt.date.fromisoformat(depuis)).days + 1)]
    jour_en_cours = "tête du portail"
    try:
        tete = int(_appel(client, "GET", f"{BASE}/head").json()["number"])
        for d in jours:
            jour = jour_en_cours = d.isoformat()
            man = TD.manifeste(root, SOURCE)["fichiers"]
            faits = {rel: m for rel, m in man.items() if m.get("jour") == jour and m.get("statut") == TD.VALIDE}
            invalides = _verifier_fichiers_du_jour(root, faits)
            restaures = set()
            for rel in invalides:
                if _restaurer_absent(root, client, rel, faits[rel], compte):
                    restaures.add(rel)
                    compte["restaures"] = compte.get("restaures", 0) + 1
                    print(f"    [RESTAURÉ] {rel} : SHA-256 historique confirmé", flush=True)
            invalides = [rel for rel in invalides if rel not in restaures]
            if invalides:
                # Ne pas écraser les octets altérés ni déclarer leurs adresses couvertes.
                # La restauration doit conserver leur preuve et leur contenu d'origine.
                compte.setdefault("jours_integrite_bloquee", []).append({"jour": jour, "fichiers": invalides})
                print(f"    [INTÉGRITÉ] {jour} : fichiers absents ou altérés, jour non compté : {invalides}", flush=True)
                continue
            couvertes: set[str] = set()
            for m in faits.values():
                couvertes |= HF._liste_enregistree(root, str(m.get("adresses_sha256")), SOURCE) or set()
            manquantes = adresses - couvertes
            if not manquantes:
                compte["deja_faits"] += 1
                continue
            secondes = int(dt.datetime.fromisoformat(jour).replace(tzinfo=dt.timezone.utc).timestamp())
            de, a = bloc_de(client, secondes), bloc_de(client, secondes + 86_400)
            if de is None or a is None or a + MARGE_BLOCS > tete:
                compte["pas_encore_entiers"] += 1                # le portail n'a pas fini ce jour : rien d'écrit
                continue
            pourquoi = HF._assez_de_place(root, 2 * 10**9)
            if pourquoi:
                compte["arret"] = pourquoi
                break
            empreinte = _empreinte(manquantes)
            complement = bool(faits)
            rel = f"comptes_du_labo/{jour}+{empreinte[:12]}.parquet" if complement else f"comptes_du_labo/{jour}.parquet"
            t0 = time.time()
            r = _un_jour(root, client, jour, manquantes, rel, de - MARGE_BLOCS, a + MARGE_BLOCS, compte)
            if not r["lignes"] and not complement:
                r["motifs"].append(f"aucun fill pour {len(manquantes)} comptes : jour refusé")
            HF._enregistrer_liste(root, empreinte, manquantes, SOURCE)
            sortie = root / TD.DOSSIER / SOURCE / rel
            TD.inscrire(root, SOURCE, rel, TD.sha256_fichier(sortie), sortie.stat().st_size, {
                **r, "jour": jour, "url": f"{BASE}/stream", "depot": "SQD Portal (portal.sqd.dev), offre publique",
                "licence": LICENCE, "blocs": [de - MARGE_BLOCS, a + MARGE_BLOCS], "adresses_sha256": empreinte,
                "adresses": len(manquantes), "complement": complement,
                "contenu": "fills complets des comptes du labo, toutes les places (champs du portail tels quels)"})
            if r["motifs"]:
                compte["rejetes"] += 1
                print(f"    [REJETÉ] {jour} : {' ; '.join(r['motifs'])}", flush=True)
                continue
            compte["complements" if complement else "jours_traites"] += 1
            compte["lignes"] += r["lignes"]
            print(f"    {jour}{' (complément)' if complement else ''}  {r['lignes']:>10,} fills  "
                  f"{r['comptes_actifs']:>6,} comptes actifs  {time.time() - t0:6.0f} s", flush=True)
    except Sature as e:
        compte["arret"] = str(e)
    except (RefusPortail, httpx.HTTPError) as e:     # reprise exacte au lancement suivant (rien de partiel écrit)
        compte["arret"] = f"{jour_en_cours} : {e}"
    compte["octets_recus"] = round(compte["octets_recus"] / 1e9, 3)
    return compte
