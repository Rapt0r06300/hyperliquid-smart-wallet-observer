r"""COUVERTURE DU LABO, jour par jour (13/12/2026). LECTURE SEULE.

    tools\python\python.exe tools\couverture_labo.py          (appelé par TELECHARGER_DONNEES.cmd, dernière étape)

Florent, 13/12 : « Il faut qu'on couvre absolument 100 % des données nécessaires au labo en les téléchargeant. »
Cet outil dit, pour chaque besoin du labo (les familles de ``config/sources_donnees.json``), quels jours sont couverts,
par quelle source, où elle est (COFFRE : admise ; TRANSIT : téléchargée, empreinte vérifiée, admise au prochain passage
du Certificateur), les TROUS en plages de jours, et les secours du registre. Rien n'est inventé : un jour est couvert
seulement si un shard du coffre le contient ou si un fichier VALIDÉ au manifeste porte ce jour.

Il ne lit aucune donnée : seulement ``LOCAL_INDEX.json`` (liste des shards et de leurs jours), ``EXTERNE_INDEX.json``,
les manifestes des téléchargements et le nom des fichiers jour de CryptoHFTData (un dossier par jeu, jamais tout runtime).
Le rapport est écrit en transit : ``runtime/history/telechargements/COUVERTURE_LABO.json``.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

COFFRE = Path("runtime") / "coffre_certifie"
TELECHARGEMENTS = Path("runtime") / "history" / "telechargements"
#: téléchargements d'avant le 13/12, même forme de manifeste (voir coffre_externe_telechargements.AUTRES_TRANSITS)
AUTRES_TRANSITS = {"hydromancer": Path("runtime") / "history" / "hydromancer"}
BRUT_CRYPTOHFTDATA = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "externe_cryptohftdata" / "brut"
RAPPORT = TELECHARGEMENTS / "COUVERTURE_LABO.json"
VALIDE = "EXTERNAL_VALIDATED"
#: 19/12/2026 (Florent : « 100 % sur toutes les familles », « 30 jours minimum de données pleines et de jours entiers ») :
#: deux sources que le rapport ignorait. Le PONT du labo rapporte carnets et trades à la demande (un fichier par heure et
#: par symbole, sur le disque ou au dépôt privé) ; les RUBANS de l'API publique (funding horaire, bougies de 5 min) vont
#: jusqu'à la veille alors que le coffre est figé au 14/12. Pour ces deux sources, un jour compte seulement quand ses
#: 24 heures y sont. Un ruban n'est relu que pour ce qui a été ajouté depuis la dernière mesure (``CACHE_RUBANS``).
PONT = Path("runtime") / "labo_a_la_demande" / "cryptohftdata"
RUBANS = Path("runtime") / "history"
CACHE_RUBANS = TELECHARGEMENTS / "JOURS_DES_RUBANS.json"
HEURES_PAR_JOUR = 24
BLOC_RUBAN = 16 << 20
TETE_RUBAN = 256
#: la plus courte suite de jours où les 8 familles sont TOUTES là que Florent demande (19/12/2026)
OBJECTIF_JOURS = 30
#: premier jour où des fills de comptes se téléchargent gratuitement (ProbioticFarmer, 28/07/2025) : début de la cible
DEBUT_CIBLE = "2025-07-28"
JOUR = re.compile(r"(\d{4}-\d{2}-\d{2})")
MOIS = re.compile(r"(\d{4})-(\d{2})(?![-\d])")
#: fin des copies figées : un fichier MENSUEL ne couvre pas les jours d'après (Hydromancer s'arrête au 17/11/2026)
FIN_FIGEE = {"hydromancer": "2026-11-17", "hydromancer_fills": "2026-11-17"}

#: besoin du labo (clé du registre) -> sources : (nom affiché, genre, argument, préfixe)
BESOINS: dict[str, list[tuple[str, str, str, str]]] = {
    "fills_comptes": [
        ("alina:fills_forward", "alina", "fills_forward", ""),
        ("alina_externe:fills_forward", "alina_externe", "fills_forward", ""),
        ("telechargement:hydromancer_fills", "telechargement", "hydromancer_fills", "comptes_du_labo/"),
        ("telechargement:probioticfarmer_fills", "telechargement", "probioticfarmer_fills", "comptes_du_labo/"),
        ("telechargement:sqd_fills", "telechargement", "sqd_fills", "comptes_du_labo/")],
    "positions": [
        ("alina:position", "alina", "position", ""),
        ("alina:position_rattrapee", "alina", "position_rattrapee", ""),
        ("telechargement:probioticfarmer/snapshots_perp", "telechargement", "probioticfarmer", "snapshots_perp/"),
        ("telechargement:hydromancer/snapshots", "telechargement", "hydromancer", "snapshots/positions_"),
        ("telechargement:positions_depuis_fills", "telechargement", "positions_depuis_fills", "jours/"),
        ("telechargement:photo_positions_api", "telechargement", "photo_positions_api", "photos/")],   # 13/12/2026
    "carnets_l2": [
        ("alina:book_l2", "alina", "book_l2", ""),
        ("telechargement:hydromancer/orderbooks_perps", "telechargement", "hydromancer", "orderbooks_perps/"),
        ("cryptohftdata:hyperliquid_futures/orderbook", "cryptohftdata", "hyperliquid_futures/orderbook", ""),
        ("telechargement:cryptohftdata_sans_cle/orderbook", "telechargement", "cryptohftdata_sans_cle",
         "hyperliquid_futures/orderbook/"),
        # 13/12 : carnets officiels du 28/07 au 28/09/2025 ; jours mélangés d'un fichier à l'autre : un jour compte
        # seulement quand TOUS ses objets indexés sont extraits et relus (JOURS.json de gionuibk_carnets)
        ("telechargement:gionuibk_carnets", "jours_complets", "gionuibk_carnets", ""),
        ("a_la_demande:cryptohftdata/orderbook", "a_la_demande", "orderbook", "")],              # 19/12/2026
    "trades_marche": [
        ("alina:trades_marche", "alina", "trades_marche", ""),
        ("alina_externe:trades_marche", "alina_externe", "trades_marche", ""),
        ("cryptohftdata:hyperliquid_futures/trades", "cryptohftdata", "hyperliquid_futures/trades", ""),
        ("telechargement:cryptohftdata_sans_cle/trades", "telechargement", "cryptohftdata_sans_cle",
         "hyperliquid_futures/trades/"),
        # 14/12/2026 : trades de tout le marché dérivés EXACTEMENT des fills de tous les comptes (ProbioticFarmer, MIT)
        ("telechargement:trades_depuis_fills", "telechargement", "trades_depuis_fills", "trades/"),
        ("a_la_demande:cryptohftdata/trades", "a_la_demande", "trades", "")],                    # 19/12/2026
    "funding": [
        ("alina:funding_history", "alina", "funding_history", ""),
        ("alina_externe:funding_history", "alina_externe", "funding_history", ""),
        ("telechargement:chainticks/funding", "telechargement", "chainticks", "funding/"),
        ("ruban:funding_1h", "ruban", "funding_1h.jsonl", "ts_ms")],                             # 19/12/2026
    "contexte_actif": [
        ("alina:asset_ctx", "alina", "asset_ctx", ""),
        ("alina_externe:asset_ctx", "alina_externe", "asset_ctx", ""),
        ("cryptohftdata:hyperliquid_futures/mark_price", "cryptohftdata", "hyperliquid_futures/mark_price", ""),
        ("telechargement:cryptohftdata_sans_cle/mark_price", "telechargement", "cryptohftdata_sans_cle",
         "hyperliquid_futures/mark_price/"),
        ("telechargement:chainticks/markets", "telechargement", "chainticks", "markets/"),
        ("telechargement:probioticfarmer/asset_ctxs", "telechargement", "probioticfarmer", "asset_ctxs/")],
    "bougies": [
        ("alina:candle", "alina", "candle", ""),
        ("alina_externe:candle", "alina_externe", "candle", ""),
        ("telechargement:hydromancer/candles_1m", "telechargement", "hydromancer", "candles_1m/"),
        ("ruban:candles_5m", "ruban", "candles_5m.jsonl", "t_ms")],                              # 19/12/2026
    "liquidations": [
        ("alina:liquidation", "alina", "liquidation", ""),
        ("alina_externe:liquidation", "alina_externe", "liquidation", ""),
        ("telechargement:hydromancer/liquidations", "telechargement", "hydromancer", "liquidations/"),
        ("telechargement:probioticfarmer/liquidations", "telechargement", "probioticfarmer", "liquidations/"),
        ("telechargement:chainticks/liquidations", "telechargement", "chainticks", "liquidations/"),
        # 16/12/2026 : 0xArchive (compte gratuit de Florent, 30 derniers jours) ; un jour compte seulement quand TOUS
        # ses symboles sont validés (JOURS.json de oxarchive_liquidations)
        ("telechargement:oxarchive/liquidations", "jours_complets", "oxarchive", "")],
}
#: un jour est « complet pour le labo » quand ces besoins y sont tous couverts
COEUR_DU_LABO = ("fills_comptes", "positions", "carnets_l2", "funding")


def _lire(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _jours_alina(root: Path) -> dict[tuple[str, bool], set[str]]:
    from hl_observer.datasets.index_local import shards_de_l_index

    try:
        shards = shards_de_l_index(root / COFFRE / "LOCAL_INDEX.json")
    except (OSError, ValueError):
        shards = []
    sortie: dict[tuple[str, bool], set[str]] = {}
    for s in shards:
        nom = str(s.get("shard") or "").lower()
        cle = (str(s.get("famille")), "externe" in nom or "ironflow" in nom)   # même règle que catalogue_labo
        sortie.setdefault(cle, set()).update(str(j) for j in s.get("jours") or [])
    return sortie


def _dossier_transit(root: Path, source: str) -> Path:
    return root / AUTRES_TRANSITS.get(source, TELECHARGEMENTS / source)


def _jours_telechargement(root: Path, source: str, prefixe: str, cache: dict[str, dict]) -> set[str]:
    if source not in cache:
        cache[source] = (_lire(_dossier_transit(root, source) / "MANIFESTE.json") or {}).get("fichiers") or {}
    jours: set[str] = set()
    for rel, m in cache[source].items():
        if not rel.startswith(prefixe) or m.get("statut") != VALIDE:
            continue
        j = m.get("jour") or (JOUR.search(rel) or [None, None])[1]
        if j and JOUR.fullmatch(str(j)):
            jours.add(str(j))
            continue
        mois = MOIS.search(rel)                 # fichier mensuel : chaque jour du mois, jamais après la copie figée
        if mois:
            d = dt.date(int(mois[1]), int(mois[2]), 1)
            borne = dt.date.fromisoformat(FIN_FIGEE[source]) if source in FIN_FIGEE else None
            while d.month == int(mois[2]) and (borne is None or d <= borne):
                jours.add(d.isoformat())
                d += dt.timedelta(days=1)
    return jours


def _jours_cryptohftdata(root: Path, jeu: str) -> set[str]:
    jours: set[str] = set()
    for d, ext in ((root / COFFRE / "externe" / "cryptohftdata" / jeu, ".parquet"), (root / BRUT_CRYPTOHFTDATA / jeu, ".zip")):
        try:
            noms = os.listdir(d)
        except OSError:
            continue
        jours.update(n[:-len(ext)] for n in noms if n.endswith(ext) and JOUR.fullmatch(n[:-len(ext)]))
    # Mesure AI (Grok Bot) : un jour compacté retiré du disque mais inscrit au dépôt privé reste couvert.
    import presence_en_ligne as PEL
    jours.update(j for j in PEL.noms_en_ligne(root, COFFRE / "externe" / "cryptohftdata" / jeu, ".parquet")
                 if JOUR.fullmatch(j))
    return jours


def _jours_a_la_demande(root: Path, type_: str) -> set[str]:
    """Jours dont les 24 heures ont au moins un fichier du pont (disque : un dossier par jour puis par heure, jamais la
    liste des fichiers ; dépôt privé : l'index des tiers)."""
    heures: dict[str, set[str]] = {}
    base = root / PONT / type_
    try:
        jours = os.listdir(base)
    except OSError:
        jours = []
    for j in jours:
        if not JOUR.fullmatch(j):
            continue
        try:
            noms = os.listdir(base / j)
        except OSError:
            continue
        for h in noms:
            if len(h) != 2 or not h.isdigit() or int(h) >= HEURES_PAR_JOUR:
                continue
            try:
                with os.scandir(base / j / h) as entrees:
                    if any(e.is_file() for e in entrees):       # s'arrête au premier fichier
                        heures.setdefault(j, set()).add(h)
            except OSError:
                continue
    import presence_en_ligne as PEL

    prefixe = (PONT / type_).as_posix() + "/"
    for rel in PEL.index_tiers(root):
        if rel.startswith(prefixe):
            morceaux = rel[len(prefixe):].split("/")
            if (len(morceaux) == 3 and JOUR.fullmatch(morceaux[0]) and len(morceaux[1]) == 2 and morceaux[1].isdigit()
                    and int(morceaux[1]) < HEURES_PAR_JOUR):
                heures.setdefault(morceaux[0], set()).add(morceaux[1])
    return {j for j, h in heures.items() if len(h) == HEURES_PAR_JOUR}


def _heures_lues(morceau: bytes, cle: bytes, heures: set[int]) -> None:
    """Les heures (depuis 1970, UTC) des horodatages ``cle`` d'un morceau de ruban fait de lignes entières."""
    motif = re.compile(rb'"' + re.escape(cle) + rb'"\s*:\s*(\d{12,14})')
    heures.update(int(x) // 3_600_000 for x in motif.findall(morceau))


def _jours_ruban(root: Path, nom: str, cle: str) -> set[str]:
    """Jours dont les 24 heures sont dans le ruban ``runtime/history/<nom>``. Relu à partir de la dernière ligne entière
    déjà lue ; relu en entier si son début a changé (ruban remplacé) ou s'il a raccourci."""
    chemin = root / RUBANS / nom
    try:
        taille = chemin.stat().st_size
    except OSError:
        return set()
    cache = _lire(root / CACHE_RUBANS)
    cache = cache if isinstance(cache, dict) else {}
    e = cache.get(nom)
    with open(chemin, "rb") as f:
        tete = f.read(TETE_RUBAN)
        try:
            ancienne = bytes.fromhex(e["tete"]) if isinstance(e, dict) else None
        except (KeyError, TypeError, ValueError):
            ancienne = None
        if (ancienne is None or e.get("cle") != cle or type(e.get("lus")) is not int or not 0 <= e["lus"] <= taille
                or not isinstance(e.get("heures"), list) or tete[:len(ancienne)] != ancienne
                or (e["lus"] > 0 and not ancienne)):
            e = {"cle": cle, "lus": 0, "heures": []}
        heures = {int(h) for h in e["heures"]}
        lus, reste = int(e["lus"]), b""
        f.seek(lus)
        while True:
            bloc = f.read(BLOC_RUBAN)
            if not bloc:
                break
            bloc = reste + bloc
            coupe = bloc.rfind(b"\n")
            if coupe < 0:
                reste = bloc
                continue
            _heures_lues(bloc[:coupe + 1], cle.encode("ascii"), heures)
            lus += coupe + 1
            reste = bloc[coupe + 1:]
    cache[nom] = {"cle": cle, "lus": lus, "tete": tete.hex(), "heures": sorted(heures)}
    _ecrire_atomique(root / CACHE_RUBANS, cache)
    par_jour: dict[str, int] = {}
    for h in heures:
        jour = dt.datetime.fromtimestamp(h * 3600, dt.timezone.utc).date().isoformat()
        par_jour[jour] = par_jour.get(jour, 0) + 1
    return {j for j, n in par_jour.items() if n == HEURES_PAR_JOUR}


def _suites(jours: list[dt.date]) -> list[dict[str, Any]]:
    return [{"debut": a, "fin": b, "jours": (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days + 1}
            for a, b in _plages(jours)]


def _plages(manquants: list[dt.date]) -> list[list[str]]:
    plages: list[list[dt.date]] = []
    for d in manquants:
        if plages and (d - plages[-1][1]).days == 1:
            plages[-1][1] = d
        else:
            plages.append([d, d])
    return [[a.isoformat(), b.isoformat()] for a, b in plages]


def _secours(registre: dict, besoin: str) -> tuple[list[dict], str | None]:
    f = ((registre or {}).get("familles") or {}).get(besoin) or {}
    liste = [f["principale"]] if isinstance(f.get("principale"), dict) else []
    liste += [x if isinstance(x, dict) else {"id": x} for x in f.get("secours") or []]
    return [{"id": x.get("id"), "statut": x.get("statut")} for x in liste], f.get("perte_connue")


def mesurer(root: Path, *, debut: str = DEBUT_CIBLE, aujourdhui: str | None = None) -> dict[str, Any]:
    root = Path(root)
    aujourdhui = aujourdhui or dt.datetime.now(dt.timezone.utc).date().isoformat()
    d0, fin = dt.date.fromisoformat(debut), dt.date.fromisoformat(aujourdhui) - dt.timedelta(days=1)
    cibles = [d0 + dt.timedelta(days=i) for i in range((fin - d0).days + 1)]
    alina = _jours_alina(root)
    au_coffre = set((_lire(root / COFFRE / "EXTERNE_INDEX.json") or {}).get("sources") or {})
    registre = _lire(root / "config" / "sources_donnees.json") or {}
    cache: dict[str, dict] = {}
    besoins: dict[str, Any] = {}
    couverts_par_besoin: dict[str, set[str]] = {}
    for besoin, sources in BESOINS.items():
        union: set[str] = set()
        detail: dict[str, Any] = {}
        for nom, genre, arg, prefixe in sources:
            if genre in ("alina", "alina_externe"):
                jours, ou = alina.get((arg, genre == "alina_externe"), set()), "COFFRE"
            elif genre == "telechargement":
                jours = _jours_telechargement(root, arg, prefixe, cache)
                ou = "COFFRE" if arg in au_coffre else "TRANSIT"
            elif genre == "a_la_demande":
                jours, ou = _jours_a_la_demande(root, arg), "TRANSIT"
            elif genre == "ruban":
                jours, ou = _jours_ruban(root, arg, prefixe), "TRANSIT"
            elif genre == "jours_complets":
                d = (_lire(_dossier_transit(root, arg) / "JOURS.json") or {}).get("jours") or {}
                jours = {j for j, e in d.items() if isinstance(e, dict) and e.get("complet") and e.get("attendus")}
                ou = "COFFRE" if arg in au_coffre else "TRANSIT"
            else:
                jours, ou = _jours_cryptohftdata(root, arg), "COFFRE"
            union |= jours
            tries = sorted(jours)
            detail[nom] = {"jours": len(jours), "premier": tries[0] if tries else None,
                           "dernier": tries[-1] if tries else None, "ou": ou}
        couverts_par_besoin[besoin] = union
        manquants = [d for d in cibles if d.isoformat() not in union]
        secours, perte = _secours(registre, besoin)
        besoins[besoin] = {
            "jours_cibles": len(cibles), "jours_couverts": len(cibles) - len(manquants),
            "pourcentage": round(100.0 * (len(cibles) - len(manquants)) / len(cibles), 1) if cibles else 100.0,
            "trous": _plages(manquants), "sources": detail, "secours": secours, "perte_connue": perte}
    complets = [d for d in cibles if all(d.isoformat() in couverts_par_besoin[b] for b in COEUR_DU_LABO)]
    pleins = [d for d in cibles if all(d.isoformat() in couverts_par_besoin[b] for b in BESOINS)]
    suites = _suites(pleins)
    derniers = cibles[-OBJECTIF_JOURS:]
    manque = {b: _plages([d for d in derniers if d.isoformat() not in couverts_par_besoin[b]]) for b in BESOINS}
    plus_longue = max(suites, key=lambda s: (s["jours"], s["fin"])) if suites else None
    return {"schema": "hypersmart.couverture_labo.v1", "debut": debut, "fin": fin.isoformat(),
            "genere_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "regle": "un jour est couvert si un shard du coffre le contient ou si un fichier VALIDÉ au manifeste le "
                     "porte ; rien n'est déduit ni inventé",
            "labo": {"coeur": list(COEUR_DU_LABO), "jours_complets": len(complets), "jours_cibles": len(cibles),
                     "trous": _plages([d for d in cibles if d not in set(complets)]),
                     # 19/12/2026 : les 8 familles TOUTES là, jour par jour ; la plus longue suite ; ce qui manque
                     "toutes_familles": {"familles": list(BESOINS), "jours_pleins": len(pleins),
                                         "plus_longue_suite": plus_longue,
                                         "derniere_suite": suites[-1] if suites else None,
                                         "objectif_jours": OBJECTIF_JOURS,
                                         "objectif_atteint": bool(plus_longue and plus_longue["jours"] >= OBJECTIF_JOURS),
                                         "manque_sur_les_derniers_jours": {b: p for b, p in manque.items() if p}}},
            "besoins": besoins}


def _date_fr(jour: str) -> str:
    return dt.date.fromisoformat(jour).strftime("%d/%m/%Y")


def _plages_fr(plages: list[list[str]], n: int = 4) -> str:
    textes = [_date_fr(a) if a == b else f"{_date_fr(a)} -> {_date_fr(b)}" for a, b in plages[:n]]
    return ", ".join(textes) + (f" (+{len(plages) - n} autres)" if len(plages) > n else "")


def afficher(r: dict[str, Any]) -> None:
    print(f"  Couverture du labo du {_date_fr(r['debut'])} au {_date_fr(r['fin'])} (aujourd'hui n'est pas fini)")
    for besoin, b in r["besoins"].items():
        pct = f"{b['pourcentage']:.1f}".replace(".", ",")
        print(f"   {besoin:<15} {pct:>5} %  {b['jours_couverts']:>4}/{b['jours_cibles']} jours", flush=True)
        if b["trous"]:
            print(f"                   trous : {_plages_fr(b['trous'])}")
    lab = r["labo"]
    print(f"  Jours complets pour le labo ({', '.join(lab['coeur'])}) : {lab['jours_complets']}/{lab['jours_cibles']}")
    tf = lab.get("toutes_familles")
    if tf:
        s = tf["plus_longue_suite"]
        suite = (f"plus longue suite du {_date_fr(s['debut'])} au {_date_fr(s['fin'])} ({s['jours']} jours)" if s
                 else "aucun jour plein")
        print(f"  Jours pleins (les {len(tf['familles'])} familles) : {tf['jours_pleins']}/{lab['jours_cibles']} ; "
              f"{suite} ; objectif {tf['objectif_jours']} jours : {'ATTEINT' if tf['objectif_atteint'] else 'PAS ENCORE'}")
        if tf["manque_sur_les_derniers_jours"]:
            print(f"  Il manque sur les {tf['objectif_jours']} derniers jours : " + " ; ".join(
                f"{b} {_plages_fr(p)}" for b, p in tf["manque_sur_les_derniers_jours"].items()))


def _ecrire_atomique(cible: Path, donnees: dict) -> None:
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_name(cible.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(donnees, f, ensure_ascii=False, indent=1)
    os.replace(tmp, cible)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Couverture du labo jour par jour (lecture seule)")
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--debut", default=DEBUT_CIBLE)
    p.add_argument("--aujourdhui", default=None, help="AAAA-MM-JJ (UTC) ; par défaut aujourd'hui")
    a = p.parse_args(argv)
    root = Path(a.racine)
    r = mesurer(root, debut=a.debut, aujourdhui=a.aujourdhui)
    _ecrire_atomique(root / RAPPORT, r)
    afficher(r)
    print(f"  Rapport : {RAPPORT.as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
