r"""Fills de TOUS les comptes d'Hyperliquid (Hydromancer, Hugging Face, CC BY 4.0) -> comptes du labo + résumé de chacun.

    tools\python\python.exe tools\telecharger_donnees.py --jobs fills          (appelé par le téléchargeur)

13/12/2026 (Florent : « Garde tout ça », « télécharger le maximum de données ») : un fichier par jour et par place
(~5 millions de fills, ~0,4 Go) pour TOUS les comptes, du 18/11/2025 au 17/11/2026.
Garder tout (184 Go) ne tient pas sur le disque. Pour chaque jour :
1. le fichier est téléchargé et vérifié contre son SHA-256 LFS officiel (``ingerer_hydromancer.telecharger``) ;
2. il est lu GROUPE PAR GROUPE (~1 million de lignes, mémoire bornée) :
   - les fills des comptes du labo (leaders, vaults, candidats de ``config/``) sont gardés EN ENTIER, toutes colonnes,
     mêmes types (rien d'arrondi) ;
   - et un RÉSUMÉ de CHAQUE compte est calculé : fills, fills preneur, liquidations, notionnel, PnL réalisé, frais,
     premier et dernier fill. C'est la matière pour trouver de nouveaux bons traders ;
3. les deux sorties sont inscrites au manifeste de la source ``hydromancer_fills`` avec l'empreinte du fichier
   d'origine et celle de la liste d'adresses ;
4. le fichier d'origine est ensuite retiré du disque. Il reste publié, et son adresse et son empreinte sont au
   manifeste : on peut le retélécharger à l'identique. ``--garder-bruts`` le conserve.
Rien n'entre au coffre ici : l'étape du Certificateur (``coffre_externe_telechargements.py``) admet ensuite les sorties.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

import httpx
import presence_en_ligne as PEL
import telecharger_donnees as TD

SOURCE = "hydromancer_fills"
DEPOT = "Hydromancer/hyperliquid-reservoir"
PREFIXE = "fills_perp"
TAMPON = TD.DOSSIER / "_tampon_hydromancer"
CONFIGS = ("copy_vault_leaders.json", "copy_vault_leaders_candidats.json", "copy_vault_leaders_cures.json",
           "leaders_actifs_classement.json")
SUIVIS_COLLECTEURS = ("copy_vault_besoins_collecte.json", "leader_fills_backfill_etat.json", "userfills_poll_watermarks.json")
RAM_MIN_OCTETS = 2.5 * 2**30        # en dessous, on s'arrête proprement (le PC d'abord)
DISQUE_MIN_OCTETS = 30 * 10**9
ADRESSE = re.compile(r"\b0x[0-9a-fA-F]{40}\b")


def adresses_du_labo(root: Path) -> set[str]:
    """Toutes les adresses suivies, en minuscules : fichiers de suivi du labo (``config/``), comptes déjà suivis par les
    collecteurs (``runtime/data/``) et TOUS les vaults de la dernière photo publique d'Hyperliquid.

    13/12/2026 : le recoupement du 17/11 a trouvé 26 096 fills de comptes suivis ce jour-là mais sortis de la config
    depuis ; tous les vaults ajoutent 0,1 % de fills seulement et ce sont les candidats du CopyVault."""
    import gzip

    root = Path(root)
    out: set[str] = set()
    for p in [root / "config" / nom for nom in CONFIGS] + [root / "runtime" / "data" / nom for nom in SUIVIS_COLLECTEURS]:
        if p.is_file():
            out |= {a.lower() for a in ADRESSE.findall(p.read_text(encoding="utf-8", errors="replace"))}
    # 16/12/2026 (AJ) : la dernière photo retirée du disque mais en ligne est RAMENÉE ; avant, une photo plus vieille
    # était prise à sa place sans le dire. Inscrite mais pas ramenée : arrêt.
    dossier = root / TD.DOSSIER / "stats_hyperliquid" / "vaults"
    noms = {p.name for p in dossier.glob("*.json.gz")} | {n + ".json.gz" for n in PEL.noms_en_ligne(root, dossier,
                                                                                                    ".json.gz")}
    for photo in (dossier / nom for nom in sorted(noms, reverse=True)):
        if not photo.is_file():
            PEL.ramener_absents(root, [photo])
        try:
            vaults = json.loads(gzip.decompress(photo.read_bytes()))
        except (OSError, ValueError):
            continue
        out |= {str((v.get("summary") or {}).get("vaultAddress") or "").lower() for v in vaults if isinstance(v, dict)} - {""}
        break
    return out


def _resume(table: Any) -> Any:
    import pyarrow as pa
    import pyarrow.compute as pc

    f64 = pa.float64()
    n = table.num_rows
    liq = table.column("is_liquidation") if "is_liquidation" in table.column_names else pa.array([False] * n)
    t = pa.table({
        "address": table.column("address"),
        "preneur": pc.cast(pc.fill_null(table.column("crossed"), False), pa.int64()),
        "liquidation": pc.cast(pc.fill_null(liq, False), pa.int64()),
        "notionnel": pc.multiply(pc.cast(table.column("price"), f64), pc.cast(table.column("size"), f64)),
        "pnl": pc.cast(table.column("realized_pnl"), f64),
        "frais": pc.cast(table.column("fee"), f64),
        "ms": pc.cast(table.column("timestamp"), pa.int64()),
    })
    return t.group_by("address").aggregate([("address", "count"), ("preneur", "sum"), ("liquidation", "sum"),
                                             ("notionnel", "sum"), ("pnl", "sum"), ("frais", "sum"),
                                             ("ms", "min"), ("ms", "max")])


def _fusionner(morceaux: list[Any]) -> Any:
    import pyarrow as pa

    t = pa.concat_tables(morceaux)
    g = t.group_by("address").aggregate([("address_count", "sum"), ("preneur_sum", "sum"), ("liquidation_sum", "sum"),
                                         ("notionnel_sum", "sum"), ("pnl_sum", "sum"), ("frais_sum", "sum"),
                                         ("ms_min", "min"), ("ms_max", "max")])
    return pa.table({"address": g.column("address"), "fills": g.column("address_count_sum"),
                     "fills_preneur": g.column("preneur_sum_sum"), "liquidations": g.column("liquidation_sum_sum"),
                     "notionnel_usd": g.column("notionnel_sum_sum"), "pnl_realise": g.column("pnl_sum_sum"),
                     "frais": g.column("frais_sum_sum"), "premier_ms": g.column("ms_min_min"),
                     "dernier_ms": g.column("ms_max_max")}).sort_by("address")


def filtrer_jour(chemin: Path, adresses: set[str], sortie_labo: Path, sortie_resume: Path) -> dict[str, Any]:
    """Comptes du labo (toutes colonnes) + résumé de chaque compte, lus groupe par groupe ; écritures atomiques."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(chemin)
    valeurs = pa.array(sorted(adresses), pa.string())
    sortie_labo.parent.mkdir(parents=True, exist_ok=True)
    sortie_resume.parent.mkdir(parents=True, exist_ok=True)
    tmp_labo, tmp_resume = sortie_labo.with_name(sortie_labo.name + ".tmp"), sortie_resume.with_name(sortie_resume.name + ".tmp")
    morceaux, gardees, total = [], 0, 0
    premier = dernier = None
    with TD.EcrivainParquet(tmp_labo, pf.schema_arrow) as w:     # 13/12 : compressé fort en amont
        for i in range(pf.num_row_groups):
            t = pf.read_row_group(i)
            total += t.num_rows
            sel = t.filter(pc.is_in(pc.utf8_lower(t.column("address")), value_set=valeurs))
            if sel.num_rows:
                w.write_table(sel)
                gardees += sel.num_rows
            morceaux.append(_resume(t))
            ms = pc.cast(t.column("timestamp"), pa.int64())
            lo, hi = pc.min(ms).as_py(), pc.max(ms).as_py()
            premier = lo if premier is None else min(premier, lo)
            dernier = hi if dernier is None else max(dernier, hi)
            del t, sel
    resume = _fusionner(morceaux) if morceaux else None
    if resume is not None:
        pq.write_table(resume, tmp_resume, **TD.reglage_parquet(resume))
    os.replace(tmp_labo, sortie_labo)
    if resume is not None:
        os.replace(tmp_resume, sortie_resume)
    somme = int(pc.sum(resume.column("fills")).as_py() or 0) if resume is not None else 0
    if somme != total:
        raise ValueError(f"résumé incohérent : {somme} fills résumés pour {total} lus")
    return {"lignes_source": total, "lignes_labo": gardees, "comptes_resumes": resume.num_rows if resume is not None else 0,
            "premier_ms": premier, "dernier_ms": dernier}


def _assez_de_place(root: Path, taille: int) -> str | None:
    try:
        import psutil

        if psutil.virtual_memory().available < RAM_MIN_OCTETS:
            return "mémoire libre sous 2,5 Gio"
    except Exception:  # noqa: BLE001
        pass
    import shutil

    if shutil.disk_usage(root).free < DISQUE_MIN_OCTETS + 2 * taille:
        return "disque presque plein"
    return None


def _liste_enregistree(root: Path, empreinte: str, source: str = SOURCE) -> set[str] | None:
    p = Path(root) / TD.DOSSIER / source / "ADRESSES" / f"{empreinte}.txt"
    return set(p.read_text(encoding="utf-8").split()) if p.is_file() else None


def _enregistrer_liste(root: Path, empreinte: str, adresses: set[str], source: str = SOURCE) -> None:
    p = Path(root) / TD.DOSSIER / source / "ADRESSES" / f"{empreinte}.txt"
    if not p.is_file():
        TD._ecrire_atomique(p, "\n".join(sorted(adresses)).encode("utf-8"))


def _nouveaux_actifs(root: Path, fait: dict[str, Any], rel_resume: str, adresses: set[str],
                     source: str = SOURCE) -> set[str] | None:
    """Comptes ajoutés à la liste depuis le traitement du jour ET actifs ce jour-là (d'après le résumé de TOUS les
    comptes). ``None`` si on ne peut pas le savoir (ancienne liste ou résumé introuvable) : le jour est alors refait."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    ancienne = _liste_enregistree(root, str(fait.get("adresses_sha256")), source)
    resume = Path(root) / TD.DOSSIER / source / rel_resume
    if ancienne is None:
        return None
    if not resume.is_file():
        # 16/12/2026 (AJ) : retiré du disque mais en ligne, il est ramené ; avant, tout le jour était refait
        # (retéléchargé chez Hydromancer).
        sha = ((TD.manifeste(root, source).get("fichiers") or {}).get(rel_resume) or {}).get("sha256")
        if not PEL.present_ou_ramene(root, resume, sha256=sha):
            return None
    nouveaux = adresses - ancienne
    if not nouveaux:
        return set()
    actifs = pq.read_table(resume, columns=["address"]).column("address")
    return set(pc.filter(actifs, pc.is_in(actifs, value_set=pa.array(sorted(nouveaux)))).to_pylist())


def _telecharger_verifie(client: httpx.Client, depot: str, entree: dict[str, Any], cible: Path) -> bool:
    """Télécharge sous un nom temporaire et ne donne le nom final qu'à un fichier dont l'empreinte est celle publiée
    (LFS). Sinon le fichier est gardé à part (``.empreinte_fausse``), jamais lu ni inscrit, et la fonction rend False."""
    attendu = (entree.get("lfs") or {}).get("oid")
    tmp = cible.with_name(cible.name + ".verif")
    sha, _ = TD._telecharger_fichier(client, TD.url_fichier_hf(depot, entree["path"]), tmp)
    if attendu is not None and sha != attendu:
        os.replace(tmp, cible.with_name(cible.name + ".empreinte_fausse"))
        return False
    os.replace(tmp, cible)
    return True


#: places par volume de fills (mesuré sur la copie d'Hydromancer : principale 119,6 Go, xyz 63,9, cash 8,8...)
ORDRE_DES_PLACES = ("hyperliquid", "xyz", "cash", "io", "km", "hyna", "para", "flx", "mkts", "vntl")


def _jour_et_rang(e: dict[str, Any]) -> tuple[str, int]:
    chemin = str(e.get("path") or "")
    m = re.search(r"(\d{4}-\d{2}-\d{2})", chemin)
    place = chemin.split("/")[1] if chemin.count("/") >= 2 else ""
    return (m[1] if m else ""), (ORDRE_DES_PLACES.index(place) if place in ORDRE_DES_PLACES else len(ORDRE_DES_PLACES))


def _ordre_de_traitement(entrees: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Jour le plus récent d'abord ; dans un jour, les places par volume (tri stable en deux temps)."""
    par_place = sorted(entrees, key=lambda e: (_jour_et_rang(e)[1], str(e.get("path") or "")))
    return sorted(par_place, key=lambda e: _jour_et_rang(e)[0], reverse=True)


def executer(root: Path, client: httpx.Client, *, budget_octets: float, garder_bruts: bool = False,
             adresses: set[str] | None = None, motif: str | None = None, source: str = SOURCE, depot: str = DEPOT,
             prefixe: str = PREFIXE, avant: str | None = None, licence: str | None = None) -> dict[str, Any]:
    """Chaque jour pas encore traité, du plus récent au plus ancien ; reprise exacte au lancement suivant.

    Même traitement pour toute source au schéma d'Hydromancer (13/12 : ProbioticFarmer, MIT, un fichier par jour pour
    toutes les places : ``place = "tous"``). ``avant`` : seuls les jours strictement antérieurs sont pris."""
    import ingerer_hydromancer as IH

    licence = licence or IH.LICENCE
    root = Path(root)
    adresses = adresses_du_labo(root) if adresses is None else adresses
    if not adresses:
        return {"etat": "AUCUNE_ADRESSE", "message": "aucune adresse du labo dans config/"}
    empreinte = hashlib.sha256("\n".join(sorted(adresses)).encode()).hexdigest()
    _enregistrer_liste(root, empreinte, adresses, source)
    deja = TD.manifeste(root, source)["fichiers"]
    # 13/12 : jour le plus récent d'abord, et dans un jour la place principale en tête (la plupart des fills du labo) ;
    # le tri par chemin décroissant passait TOUS les jours de « xyz » avant elle
    entrees = _ordre_de_traitement(TD.lister_hf(client, depot, prefixe))
    compte = {"jours_traites": 0, "deja_faits": 0, "liste_elargie_sans_effet": 0, "refaits_liste_elargie": 0, "budget": 0,
              "hors_periode": 0, "empreintes_fausses": 0, "lignes_labo": 0, "octets_lus": 0}
    for e in entrees:
        if not e["path"].endswith(".parquet") or (motif and motif not in e["path"]):
            continue
        place = e["path"].split("/")[1] if e["path"].count("/") >= 2 else "inconnue"
        place = "tous" if place.startswith("date=") else place
        jour = (re.search(r"(\d{4}-\d{2}-\d{2})", e["path"]) or [None, "sans-date"])[1]
        if avant and not jour < avant:
            compte["hors_periode"] += 1
            continue
        rel_labo, rel_resume = f"comptes_du_labo/{place}/{jour}.parquet", f"resume_comptes/{place}/{jour}.parquet"
        sha_source = (e.get("lfs") or {}).get("oid")
        fait = deja.get(rel_labo)
        if fait and fait.get("statut") == TD.VALIDE and fait.get("source_sha256") == sha_source:
            manquants = (set() if fait.get("adresses_sha256") == empreinte
                         else _nouveaux_actifs(root, fait, rel_resume, adresses, source))
            if manquants == set():
                if fait.get("adresses_sha256") != empreinte:     # aucun compte ajouté n'a tradé ce jour : sortie exacte
                    man = TD.manifeste(root, source)
                    for rel in (rel_labo, rel_resume):
                        if rel in man["fichiers"]:
                            man["fichiers"][rel].update({"adresses_sha256": empreinte, "adresses": len(adresses)})
                    TD._ecrire_manifeste(root, source, man)
                    compte["liste_elargie_sans_effet"] += 1
                compte["deja_faits"] += 1
                continue
            compte["refaits_liste_elargie"] += 1
        taille = int(e.get("size") or 0)
        if compte["octets_lus"] + taille > budget_octets:
            compte["budget"] += 1
            continue
        pourquoi = _assez_de_place(root, taille)
        if pourquoi:
            compte["arret"] = pourquoi
            break
        brut = root / TAMPON / e["path"]
        t0 = time.time()
        compte["octets_lus"] += taille
        if not _telecharger_verifie(client, depot, e, brut):    # empreinte LFS vérifiée avant le renommage
            compte["empreintes_fausses"] += 1
            print(f"    [ECARTE] {e['path']} : empreinte différente de celle publiée, gardé à part", flush=True)
            continue
        sortie_labo, sortie_resume = root / TD.DOSSIER / source / rel_labo, root / TD.DOSSIER / source / rel_resume
        r = filtrer_jour(brut, adresses, sortie_labo, sortie_resume)
        commun = {"url": TD.url_fichier_hf(depot, e["path"]), "depot": depot, "source_sha256": sha_source,
                  "source_octets": taille, "adresses_sha256": empreinte, "adresses": len(adresses), "jour": jour,
                  "place": place, "licence": licence, "brut_conserve": garder_bruts, **r}
        TD.inscrire(root, source, rel_labo, TD.sha256_fichier(sortie_labo), sortie_labo.stat().st_size,
                    {**commun, "lignes": r["lignes_labo"], "contenu": "fills complets des comptes du labo"})
        TD.inscrire(root, source, rel_resume, TD.sha256_fichier(sortie_resume), sortie_resume.stat().st_size,
                    {**commun, "lignes": r["comptes_resumes"], "contenu": "résumé de chaque compte (tous les comptes)"})
        if not garder_bruts:
            brut.unlink(missing_ok=True)                 # republié et retéléchargeable à l'identique (empreinte au manifeste)
        compte["jours_traites"] += 1
        compte["lignes_labo"] += r["lignes_labo"]
        print(f"    {place:<12} {jour}  {r['lignes_source']:>10,} fills lus  {r['lignes_labo']:>8,} gardés  "
              f"{r['comptes_resumes']:>7,} comptes résumés  {time.time() - t0:5.0f} s", flush=True)
    compte["octets_lus"] = round(compte["octets_lus"] / 1e9, 2)
    compte["adresses"] = len(adresses)
    return compte

