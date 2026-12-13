r"""CATALOGUE DU LABO (1/12/2026) : le coffre, source unique et rangee de tout ce que le labo lit. LECTURE SEULE.

Demande de Florent (1/12) : « le certificateur doit devenir le fichier maitre des donnees via le coffre fort de tout ce
que le labo a besoin. Le labo doit savoir parfaitement lire absolument toutes les donnees du coffre fort, et le
certificateur doit apporter toutes les donnees necessaires, bien rangees de facon a ce que le labo sache deja ou se
trouve la donnee [...] un vrai rangement specialise pour le labo. »

Ce que fait cet outil (appele par ``Certificateur Coffre Fort.cmd`` APRES le scellement, qui reconstruit l'index) :
  * ecrit ``runtime/coffre_certifie/CATALOGUE_LABO.json`` : pour CHAQUE famille, son tiroir (SAFE_CLOUD, LOCAL,
    MARKET_TICKS_STORE, EXTERNE), son origine (ALINA ou EXTERNE, jamais melangees), ou elle est, son format, sa
    periode, son volume et le LECTEUR a utiliser ;
  * inscrit le tiroir EXTERNE dans ``runtime/coffre_certifie/COFFRE_INDEX.json`` (les autres tiroirs intacts).
Aucune donnee n'est lue ni modifiee : seulement les index du coffre. Le labo demande ``ou_est(root, famille)``.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from hl_observer.datasets.index_local import shards_de_l_index
from hl_observer.ops import remplacement_patient

ROOT = Path(__file__).resolve().parents[1]
COFFRE = Path("runtime") / "coffre_certifie"
CATALOGUE = COFFRE / "CATALOGUE_LABO.json"
#: 5/12/2026, Florent : « remplir le coffre fort de données compressées sans pertes et facilement lisibles pour l'IA et
#: pour le labo ». La même carte que CATALOGUE_LABO.json, en clair : une IA ou une personne sait en une lecture ce que
#: contient le coffre, depuis quand, combien, où, et par quel lecteur passer. Réécrite à chaque passage (étape 4).
LISEZ_MOI = COFFRE / "LISEZ_MOI_DU_COFFRE.md"


def _nombre(n: object) -> str:
    try:
        return f"{int(n):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "?"


def rendre_lisez_moi(catalogue: dict) -> str:
    """La carte du coffre en Markdown, tirée du catalogue (aucune autre source : elle ne peut pas le contredire)."""
    import time as _t

    quand = _t.strftime("%d/%m/%Y %H:%M", _t.localtime(int(catalogue.get("genere_ms") or 0) / 1000))
    lignes = ["# Coffre-fort des données : ce qu'il contient et comment le lire", "",
         f"Écrit par le Certificateur à chaque passage (étape 4, catalogue du labo), le {quand}. Source : "
         f"`{CATALOGUE.as_posix()}` (même contenu, en JSON). Les preuves d'intégrité (SHA-256) sont dans les index du "
         "coffre, pas ici.", "",
         "## Comment lire une donnée", "",
         "- Tout fichier du coffre est compressé SANS PERTE (gzip `.jsonl.gz` ou zstd `.jsonl.zst`), une ligne JSON par "  # zstd-ok: texte d'aide, cite les deux formes
         "enregistrement. Toujours l'ouvrir par la porte commune : "
         "`from hl_observer.datasets.flux_compresse import ouvrir_lecture` puis "
         "`with ouvrir_lecture(chemin, \"rt\", encoding=\"utf-8\") as f: for ligne in f: ...`.",
         "- Chaque famille indique son LECTEUR : passer par lui plutôt que relire les fichiers à sa façon.",
         "- Le labo ne fait que LIRE le coffre ; tout ce qui y entre passe par le Certificateur.", "",
         "## Règles", ""]
    lignes += [f"- {r}" for r in catalogue.get("regles") or []]
    lignes += ["", "## Volume par tiroir", "", "| Tiroir / origine | Familles | Taille |", "|---|---:|---:|"]
    for nom, t in sorted((catalogue.get("par_tiroir") or {}).items()):
        lignes.append(f"| {nom} | {t.get('familles', '?')} | {int(t.get('octets') or 0) / 1e9:.2f} Go |")
    lignes += ["", "## Familles", "",
          "| Famille | Tiroir | Origine | Du | Au | Lignes | Taille | Où | Lecteur |", "|---|---|---|---|---|---:|---:|---|---|"]
    for e in sorted(catalogue.get("familles") or [], key=lambda x: (str(x.get("tiroir")), str(x.get("famille")))):
        cellules = [e.get("famille"), e.get("tiroir"), e.get("origine"), e.get("premier_jour") or "?",
                    e.get("dernier_jour") or "?", _nombre(e.get("lignes")), f"{int(e.get('octets') or 0) / 1e9:.2f} Go",
                    f"`{e.get('ou')}`" if e.get("ou") else "?", e.get("lecteur") or "?"]
        lignes.append("| " + " | ".join(str(c).replace("|", "/").replace(chr(10), " ") for c in cellules) + " |")
    return chr(10).join(lignes) + chr(10)
SCHEMA = "hypersmart.catalogue_labo.v1"
REGLES = [
    "Origine ALINA = enregistre par nos collecteurs ; origine EXTERNE = source externe validee a part, JAMAIS SAFE, "
    "jamais presentee comme un historique recu par Alina. Ne jamais melanger les deux dans une meme etude.",
    "Chaque famille indique son lecteur : passer par lui, jamais relire les fichiers a sa facon.",
    "Le catalogue decrit, il ne prouve pas : la preuve d'integrite est dans les index du coffre (empreintes SHA-256).",
]


def _lire(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _ecrire_atomique(cible: Path, donnees: dict) -> None:
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_name(cible.name + f".{os.getpid()}.tmp")
    tmp.write_bytes(json.dumps(donnees, ensure_ascii=False, indent=1).encode("utf-8"))
    remplacement_patient.remplacer(tmp, cible)


def _jour(ms) -> str | None:
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(int(ms) / 1000))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def familles_locales(root: Path) -> dict[tuple[str, bool], dict]:
    """Tiroir LOCAL, d'apres ``LOCAL_INDEX.json`` : par (famille, externe ?) le nombre de shards, octets, lignes,
    coins et la periode. Un shard externe (IRONFLOW...) n'est jamais compte avec ceux d'Alina."""
    try:    # 12/12/2026 : la seule liste des shards (l'index pèse 2,7 Go, dont 37 Mo de shards)
        shards = shards_de_l_index(Path(root) / COFFRE / "LOCAL_INDEX.json")
    except (OSError, ValueError):
        shards = []
    sortie: dict[tuple[str, bool], dict] = {}
    for s in shards:
        nom = str(s.get("shard") or "").lower()
        cle = (str(s.get("famille")), "externe" in nom or "ironflow" in nom)
        f = sortie.setdefault(cle, {"shards": 0, "octets": 0, "lignes": 0, "coins": set(), "ts_min": None, "ts_max": None})
        f["shards"] += 1
        f["octets"] += int(s.get("octets") or 0)
        f["lignes"] += int(s.get("deposes") or 0)
        f["coins"].update(s.get("coins") or [])
        for cle_ts, choix in (("ts_min_ms", min), ("ts_max_ms", max)):
            v = s.get(cle_ts)
            if v is not None:
                courant = f["ts_min" if cle_ts == "ts_min_ms" else "ts_max"]
                f["ts_min" if cle_ts == "ts_min_ms" else "ts_max"] = v if courant is None else choix(courant, v)
    return {k: {"shards": v["shards"], "octets": v["octets"], "lignes": v["lignes"], "coins": len(v["coins"]),
                "premier_jour": _jour(v["ts_min"]), "dernier_jour": _jour(v["ts_max"])} for k, v in sortie.items()}


def construire(root: Path) -> dict:
    root = Path(root)
    coffre = root / COFFRE
    tiers = (_lire(coffre / "COFFRE_INDEX.json") or {}).get("tiers") or {}
    entrees: list[dict] = []
    for (famille, externe), st in sorted(familles_locales(root).items()):
        entrees.append({
            "famille": famille, "tiroir": "LOCAL", "origine": "EXTERNE" if externe else "ALINA",
            "ou": f"{COFFRE.as_posix()}/local/shards/{famille}/ (liste exacte : LOCAL_INDEX.json, champ shards)",
            "format": "lignes JSON compressees sans perte : gzip (.jsonl.gz) ou zstd (.jsonl.zst) - lire avec hl_observer.datasets.flux_compresse.ouvrir_lecture",  # zstd-ok: texte descriptif du format
            "lecteur": f"tools/magasin_barres.py : _shards(root, {famille!r}, externes={externe}) puis gzip ligne a ligne ; "
                       "barres a la minute : charger_flux / charger_carnet / charger_etats",
            **st})
    safe = tiers.get("SAFE_CLOUD") or {}
    for famille, st in sorted((safe.get("catalogue_safe_par_famille") or {}).items()):
        entrees.append({
            "famille": famille, "tiroir": "SAFE_CLOUD", "origine": "ALINA",
            "ou": "runtime/recovery/full (catalogue : catalog/DATA_INDEX.json ; audit SHA-256 du labo)",
            "format": "shards SAFE certifies cloud, references en place",
            "lecteur": "src/hl_observer/backtesting/copy_vault_local_lab.py : materialize_safe_workspace",
            "shards": st.get("shards"), "octets": st.get("octets")})
    ticks = tiers.get("MARKET_TICKS_STORE")
    if isinstance(ticks, dict):
        entrees.append({
            "famille": "ticks_marche", "tiroir": "MARKET_TICKS_STORE", "origine": "ALINA",
            "ou": "runtime/data (magasin de ticks natifs, reference en place ; liste : MARKET_TICKS_INDEX.json)",
            "format": "petits fichiers .jsonl.gz + manifestes, verifies par SHA-256",  # zstd-ok: magasin de ticks, hors coffre converti
            "lecteur": f"{COFFRE.as_posix()}/MARKET_TICKS_INDEX.json + ticks_verifies.sqlite3",
            "shards": ticks.get("shards_verifies"), "octets": ticks.get("octets_verifies"),
            "complet": ticks.get("complet")})
    externe = _lire(coffre / "EXTERNE_INDEX.json") or {}
    for source, s in sorted((externe.get("sources") or {}).items()):
        for jeu, st in sorted((s.get("jeux") or {}).items()):
            entrees.append({"famille": f"{source}/{jeu}", "tiroir": "EXTERNE", "origine": "EXTERNE",
                            "ou": s.get("emplacement"), "format": s.get("format"), "lecteur": s.get("lecteur"),
                            "remarques": s.get("remarques"), **st})
    # 4/12/2026 : tiroir DERIVES (barres à la minute, historique externe en barres, funding horaire, cache du banc),
    # déposé par le Certificateur seul (étape 3ter, tools/coffre_derives.py).
    derives = _lire(coffre / "derives" / "DERIVES_INDEX.json") or {}
    statut_derives = derives.get("statut", "INCONNU")
    for nom, t in sorted((derives.get("tiroirs") or {}).items()):
        entrees.append({"famille": f"derives/{nom}", "tiroir": "DERIVES", "origine": t.get("origine"),
                        "ou": f"{COFFRE.as_posix()}/derives/{nom}/ (déposé par le Certificateur, étape 3ter)",
                        "format": "tableaux numpy (.npz) ou parquet, dérivés et reconstructibles depuis le coffre",
                        "lecteur": t.get("lecteur"), "source": t.get("source"), "fichiers": t.get("fichiers"),
                        "octets": t.get("octets"), "statut": statut_derives,
                        "admission_labo": "ELIGIBLE" if statut_derives == "TERMINE" else "BLOQUEE",
                        "incomplets": derives.get("incomplets", [])})
    par_tiroir: dict[str, dict] = {}
    for e in entrees:
        t = par_tiroir.setdefault(f"{e['tiroir']} / {e['origine']}", {"familles": 0, "octets": 0})
        t["familles"] += 1
        t["octets"] += int(e.get("octets") or 0)
    return {"schema": SCHEMA, "genere_ms": int(time.time() * 1000), "regles": REGLES, "par_tiroir": par_tiroir,
            "familles": entrees, "statut_derives": statut_derives,
            "admission_labo_derives": "ELIGIBLE" if statut_derives == "TERMINE" else "BLOQUEE",
            "incomplets_derives": derives.get("incomplets", [])}


def inscrire_tiroir_externe(root: Path) -> bool:
    """Ajoute (ou met a jour) le tiroir EXTERNE de ``COFFRE_INDEX.json`` d'apres ``EXTERNE_INDEX.json`` ; les autres
    tiroirs ne sont pas touches. A appeler APRES le scellement (qui reconstruit l'index)."""
    coffre = Path(root) / COFFRE
    externe = _lire(coffre / "EXTERNE_INDEX.json")
    index = _lire(coffre / "COFFRE_INDEX.json")
    if not isinstance(externe, dict) or not isinstance(index, dict) or not isinstance(index.get("tiers"), dict):
        return False
    resume = {}
    for source, s in (externe.get("sources") or {}).items():
        jeux = s.get("jeux") or {}
        resume[source] = {"jeux": len(jeux), "jours_compactes": sum(int(j.get("jours_compactes") or 0) for j in jeux.values()),
                          "jours_bruts": sum(int(j.get("jours_bruts") or 0) for j in jeux.values()),
                          "octets": sum(int(j.get("octets") or 0) for j in jeux.values()), "lecteur": s.get("lecteur")}
    index["tiers"]["EXTERNE"] = {"index": f"{COFFRE.as_posix()}/EXTERNE_INDEX.json", "palier": "EXTERNE",
                                 "jamais_safe": True,
                                 "note": "sources externes validees a part, jamais SAFE, jamais un historique recu par Alina",
                                 "sources": resume}
    _ecrire_atomique(coffre / "COFFRE_INDEX.json", index)
    return True


def inscrire_tiroir_derives(root: Path) -> bool:
    """Ajoute (ou met à jour) le tiroir DERIVES de ``COFFRE_INDEX.json`` d'après ``derives/DERIVES_INDEX.json`` ; les
    autres tiroirs ne sont pas touchés. À appeler APRÈS le scellement (qui reconstruit l'index)."""
    coffre = Path(root) / COFFRE
    derives = _lire(coffre / "derives" / "DERIVES_INDEX.json")
    index = _lire(coffre / "COFFRE_INDEX.json")
    if not isinstance(derives, dict) or not isinstance(index, dict) or not isinstance(index.get("tiers"), dict):
        return False
    statut = derives.get("statut", "INCONNU")
    index["tiers"]["DERIVES"] = {"index": f"{COFFRE.as_posix()}/derives/DERIVES_INDEX.json", "palier": "DERIVES",
                                 "statut": statut,
                                 "admission_labo": "ELIGIBLE" if statut == "TERMINE" else "BLOQUEE",
                                 "incomplets": derives.get("incomplets", []),
                                 "note": "données dérivées du coffre, déposées par le Certificateur seul (étape 3ter) ; "
                                         "le labo les lit, il n'y écrit jamais",
                                 "tiroirs": {nom: {"fichiers": t.get("fichiers"), "octets": t.get("octets"),
                                                   "origine": t.get("origine")}
                                             for nom, t in (derives.get("tiroirs") or {}).items()}}
    _ecrire_atomique(coffre / "COFFRE_INDEX.json", index)
    return True


def ou_est(root: Path, famille: str) -> list[dict]:
    """Entrees du catalogue pour ``famille`` (nom exact, ou prefixe : ``cryptohftdata`` donne tous ses jeux)."""
    catalogue = _lire(Path(root) / CATALOGUE) or construire(root)
    return [e for e in catalogue.get("familles", []) if e["famille"] == famille or e["famille"].startswith(famille + "/")]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    a = ap.parse_args(argv)
    root = Path(a.root)
    catalogue = construire(root)
    _ecrire_atomique(root / CATALOGUE, catalogue)
    carte = root / LISEZ_MOI
    carte.parent.mkdir(parents=True, exist_ok=True)
    provisoire = carte.with_name(carte.name + ".tmp")
    provisoire.write_text(rendre_lisez_moi(catalogue), encoding="utf-8", newline=chr(10))
    provisoire.replace(carte)
    inscrit = inscrire_tiroir_externe(root)
    derives = inscrire_tiroir_derives(root)
    print(f"CATALOGUE DU LABO : {len(catalogue['familles'])} famille(s) -> {CATALOGUE}", flush=True)
    print(f"   carte en clair pour l'IA et le labo : {LISEZ_MOI}", flush=True)
    for tiroir, t in sorted(catalogue["par_tiroir"].items()):
        print(f"   {tiroir:30s} {t['familles']:4d} famille(s) {t['octets'] / 1e9:9.2f} Go", flush=True)
    print(f"   tiroir EXTERNE dans COFFRE_INDEX.json : {'inscrit' if inscrit else 'rien a inscrire'}", flush=True)
    print(f"   tiroir DERIVES dans COFFRE_INDEX.json : {'inscrit' if derives else 'rien a inscrire'}", flush=True)
    statut_derives = catalogue.get("statut_derives", "INCONNU")
    if statut_derives != "TERMINE":
        print(f"[INCOMPLET] Admission du labo bloquée : DERIVES_INDEX={statut_derives}; "
              "reprendre le Certificateur avant toute analyse.", flush=True)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
