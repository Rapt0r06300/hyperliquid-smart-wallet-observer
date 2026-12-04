"""Marches a frais reduits : ce qu'un suiveur SANS DELAI aurait tire des salves PRENEUSES des leaders (3/12/2026). PAPER.

POURQUOI. Sur les contrats deployes par des tiers en mode « growth » (actions, indices, matieres premieres : ``xyz:``,
``io:``, ``para:``), un aller-retour au preneur coute environ 2,7 pb, contre 9 a 12 sur les cryptos. La loi
``copy_suivi_rapide_taker`` dit qu'un fill PRENEUR de leader est suivi de +5,9 pb en 15 s sur les cryptos, mais que
presque tout est pris avant que nous le voyions ; sur ces marches-ci, nous voyons les fills 153 s apres en mediane
(mesure le 3/12 sur 109 752 salves preneuses : 4,7 % seulement en moins de 15 s). La mesure du 2/12 (entree 60 s
apres NOTRE reception) n'a rien trouve (+0,1 pb). Reste une question qui decide d'une collecte : si nous voyions ces
fills en direct (tache n° 318, a proposer a Florent), le mouvement qui SUIT la salve paierait-il l'ecart et les frais ?

CE QUE CET OUTIL MESURE. Une BORNE HAUTE : l'origine est le PREMIER FILL du leader (heure de la bourse), l'entree la
premiere cotation au moins 2 s apres, la sortie 1, 5 ou 15 minutes apres l'entree, au preneur sur les deux jambes.
Aucun suiveur ne fait mieux aujourd'hui : si cette borne ne paie pas, la collecte en direct ne servirait pas la copie.
Si elle paie, ce n'est PAS une strategie : il faudrait collecter en direct, puis un test en avant sur des jours neufs.

    --pre-enregistrer   ecrit le protocole et les empreintes des entrees (signaux et table des frais du 2/12). Une fois.
    --mesurer           lit les cotations du coffre jour par jour et juge les 12 cases. Une seule fois.

Lecture seule : aucun ordre, aucune cle, aucune ecriture dans le coffre.
"""
from __future__ import annotations

import argparse
import bisect
import gzip
import hashlib
import json
import math
import sys
import time
from array import array
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from hl_observer.datasets.flux_compresse import ouvrir_lecture

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import derive_apres_signal as base  # noqa: E402

SCHEMA = "hypersmart.salves_preneuses_sans_delai.v1"
ESPACE_DU_2_12 = Path("runtime") / "reports" / "copy_vault_quant_lab" / "marches_frais_reduits"
SORTIE = ESPACE_DU_2_12 / "sans_delai"
SIGNAUX = "SIGNAUX.jsonl.gz"  # zstd-ok: fichier de sortie de cet outil
TABLE = "TABLE_DES_FRAIS.json"
PRE = "SANS_DELAI_PREENREGISTREMENT.json"
RESULTAT = "SANS_DELAI_RESULTAT.json"
LIGNES = "SANS_DELAI_LIGNES.jsonl.gz"  # zstd-ok: fichier de sortie de cet outil
FRAIS_PRENEUR_DE_BASE_PB = 4.5
JOUR_MS = 86_400_000

#: Tout ce qui pourrait se choisir apres coup. Verrouille par ``tests/test_salves_preneuses_sans_delai.py``.
PROTOCOLE: dict[str, Any] = {
    "population": "debuts de salves d'augmentation des leaders dont le premier fill est PRENEUR (crossed), sur les "
                  "marches a frais reduits ; signaux et table des frais GELES le 2/12/2026 (marches_frais_reduits.py)",
    "origine": "le PREMIER FILL du leader, a l'heure de la bourse : ce qu'aurait pu faire un suiveur sans aucun delai "
               "d'observation. BORNE HAUTE, inatteignable aujourd'hui (reception mediane 153 s apres le fill)",
    "delai_d_entree_ms": 2_000,
    "retard_max_reference_ms": 60_000, "retard_max_entree_ms": 30_000, "retard_max_sortie_ms": 60_000,
    "horizons_s": [60, 300, 900],
    "ecart_max_a_l_entree_pb": 3.0,
    "gros_ordre_usd": 10_000.0,
    "classes": ["TOUS", "GROS_ORDRE"],
    "sens": ["SUIVRE", "INVERSER"],
    "cotations": "famille bbo du coffre (lanes des marches tiers : meilleur acheteur et vendeur, observation causale), "
                 "horodatage de la bourse ; reference = derniere cotation au plus tard au premier fill (60 s au plus "
                 "avant) ; entree = premiere cotation au moins 2 s apres (30 s de retard au plus) ; sortie = premiere "
                 "cotation au moins la duree apres l'entree (60 s de retard au plus) ; meme connexion et meme epoque",
    "couts": "preneur sur les deux jambes : demi-ecart a l'entree + demi-ecart a la sortie + 2 x 4,5 pb x multiplicateur "
             "du marche (table gelee le 2/12)",
    "decouverte_jours_utc": [f"2026-11-{jour:02d}" for jour in range(13, 22)],
    "confirmation_jours_utc": [f"2026-11-{jour:02d}" for jour in range(22, 30)],
    "regle": {"niveau_decouverte": 0.99, "niveau_confirmation": 0.95, "tirages": 2000, "graine": 20261203,
              "grappes_min_decouverte": 100, "grappes_min_confirmation": 50},
    "lecture": "Deux classes x trois durees x deux sens = 12 tests, grappes (marche, fenetre de la duree). Une case est "
               "retenue si sa borne basse a 99 % est positive sur la decouverte (100 grappes au moins), PUIS a 95 % sur "
               "la confirmation (50 grappes au moins). Une case retenue est une BORNE HAUTE : elle justifie de proposer "
               "la collecte en direct de ces marches, jamais un gain. Aucune case retenue : la collecte en direct ne "
               "servirait pas a copier ces salves.",
    "deja_vu": "Les jours de confirmation ont deja servi aux mesures du 2/12 sur ces signaux (entree 60 s apres NOTRE "
               "reception, barres a la minute) : ils ne sont pas vierges. Une case retenue exige un test en avant sur "
               "des jours neufs, apres la collecte en direct.",
    "descriptif": "courbe du mouvement depuis la reference a 0, 2, 5, 10, 15, 30, 60, 120, 153 et 300 s apres le premier "
                  "fill, dans le sens du leader : decrire seulement, rien ne s'y choisit",
}
DELAIS_DE_LA_COURBE_S = (0, 2, 5, 10, 15, 30, 60, 120, 153, 300)


# ====================================================================================== les cotations d'un marche
class Cotations:
    """Les cotations d'UN marche, reduites a ce que la mesure lit : instant, acheteur, vendeur, connexion, epoque."""

    def __init__(self) -> None:
        self.ts, self.bid, self.ask = array("q"), array("d"), array("d")
        self.connexion, self.epoque = array("l"), array("q")
        self._identites: dict[Any, int] = {}

    def __len__(self) -> int:
        return len(self.ts)

    def ajouter(self, ts_ms: int, bid: float, ask: float, connexion: Any, epoque: Any) -> None:
        self.ts.append(int(ts_ms))
        self.bid.append(float(bid))
        self.ask.append(float(ask))
        self.connexion.append(self._identites.setdefault(connexion, len(self._identites)))
        self.epoque.append(epoque if type(epoque) is int else -1)

    def trier(self) -> None:
        ordre = sorted(range(len(self.ts)), key=self.ts.__getitem__)          # stable : l'ordre de lecture departage
        for nom in ("ts", "bid", "ask", "connexion", "epoque"):
            colonne = getattr(self, nom)
            setattr(self, nom, array(colonne.typecode, (colonne[i] for i in ordre)))

    def milieu(self, i: int) -> float | None:
        bid, ask = self.bid[i], self.ask[i]
        return (bid + ask) / 2.0 if bid > 0.0 and ask > bid else None            # comme le labo : carnet bloque illisible

    def meme_flux(self, i: int, j: int) -> bool:
        return self.connexion[i] == self.connexion[j] and self.epoque[i] == self.epoque[j]


def _reference(cot: Cotations, premier_fill_ms: int) -> tuple[int, float] | dict[str, str]:
    i = bisect.bisect_right(cot.ts, premier_fill_ms) - 1
    if i < 0 or premier_fill_ms - cot.ts[i] > PROTOCOLE["retard_max_reference_ms"]:
        return {"refus": "REFERENCE_ABSENTE_OU_PERIMEE"}
    milieu = cot.milieu(i)
    if milieu is None:
        return {"refus": "REFERENCE_ILLISIBLE"}
    return i, milieu


def mesurer_sans_delai(cot: Cotations, premier_fill_ms: int, sens: int, *, horizons_ms: Sequence[int]) -> dict[str, Any]:
    """Reference, entree 2 s apres le premier fill, sorties apres chaque duree : mouvements en pb dans le sens du leader."""
    reference = _reference(cot, premier_fill_ms)
    if isinstance(reference, dict):
        return reference
    i, milieu_reference = reference
    cible = premier_fill_ms + int(PROTOCOLE["delai_d_entree_ms"])
    j = bisect.bisect_left(cot.ts, cible)
    if j >= len(cot) or cot.ts[j] - cible > PROTOCOLE["retard_max_entree_ms"]:
        return {"refus": "ENTREE_ABSENTE_OU_PERIMEE"}
    if not cot.meme_flux(i, j):
        return {"refus": "CONNEXION_CHANGEE_AVANT_L_ENTREE"}
    milieu_entree = cot.milieu(j)
    if milieu_entree is None:
        return {"refus": "ENTREE_ILLISIBLE"}
    demi_ecart_entree = (cot.ask[j] - cot.bid[j]) / 2.0 / milieu_entree * 1e4
    horizons: dict[int, dict[str, float] | None] = {}
    for horizon in horizons_ms:
        sortie = cot.ts[j] + int(horizon)
        k = bisect.bisect_left(cot.ts, sortie)
        milieu_sortie = None
        if k < len(cot) and cot.ts[k] - sortie <= PROTOCOLE["retard_max_sortie_ms"] and cot.meme_flux(j, k):
            milieu_sortie = cot.milieu(k)
        if milieu_sortie is None:
            horizons[int(horizon)] = None
            continue
        horizons[int(horizon)] = {
            "mouvement_pb": sens * (milieu_sortie - milieu_entree) / milieu_entree * 1e4,
            "ecart_pb": demi_ecart_entree + (cot.ask[k] - cot.bid[k]) / 2.0 / milieu_sortie * 1e4,
        }
    return {"entree_ms": int(cot.ts[j]), "delai_pb": sens * (milieu_entree - milieu_reference) / milieu_reference * 1e4,
            "demi_ecart_entree_pb": demi_ecart_entree, "horizons": horizons}


def courbe_depuis_la_reference(cot: Cotations, premier_fill_ms: int, sens: int, *,
                               delais_ms: Sequence[int]) -> dict[int, float | None]:
    """DESCRIPTIF : le mouvement du milieu depuis la reference jusqu'a la premiere cotation au moins ``delai`` apres le
    premier fill (30 s de retard au plus, meme flux), dans le sens du leader. Rien ne s'y choisit."""
    reference = _reference(cot, premier_fill_ms)
    if isinstance(reference, dict):
        return {int(d): None for d in delais_ms}
    i, milieu_reference = reference
    courbe: dict[int, float | None] = {}
    for delai in delais_ms:
        cible = premier_fill_ms + int(delai)
        j = bisect.bisect_left(cot.ts, cible)
        milieu = None
        if j < len(cot) and cot.ts[j] - cible <= PROTOCOLE["retard_max_entree_ms"] and cot.meme_flux(i, j):
            milieu = cot.milieu(j)
        courbe[int(delai)] = None if milieu is None else sens * (milieu - milieu_reference) / milieu_reference * 1e4
    return courbe


def lignes_d_un_signal(signal: Mapping[str, Any], cot: Cotations, *, frais_pb: float,
                       horizons_ms: Sequence[int]) -> tuple[list[dict[str, Any]], str | None]:
    """Une ligne par duree mesurable : mouvement, ecart, frais, net du suiveur et de l'inverse ; ou la raison du refus."""
    premier_fill = int(signal["premier_fill_ms"])
    mesure = mesurer_sans_delai(cot, premier_fill, int(signal["sens"]), horizons_ms=horizons_ms)
    if "refus" in mesure:
        return [], mesure["refus"]
    if 2.0 * mesure["demi_ecart_entree_pb"] > PROTOCOLE["ecart_max_a_l_entree_pb"]:
        return [], "ECART_TROP_LARGE_A_L_ENTREE"
    lignes = []
    for horizon, sortie in mesure["horizons"].items():
        if sortie is None:
            continue
        cout = sortie["ecart_pb"] + float(frais_pb)
        lignes.append({
            "coin": signal["coin"], "vault": signal.get("vault"), "sens": int(signal["sens"]), "usd": float(signal["usd"]),
            "premier_fill_ms": premier_fill, "horizon_ms": int(horizon),
            "retard_d_observation_s": (int(signal["signal_ms"]) - premier_fill) / 1000.0,
            "entree_ms": mesure["entree_ms"], "jour": base._jour(mesure["entree_ms"]),
            "delai_pb": mesure["delai_pb"], "mouvement_pb": sortie["mouvement_pb"], "ecart_pb": sortie["ecart_pb"],
            "frais_pb": float(frais_pb), "net_suivi_pb": sortie["mouvement_pb"] - cout,
            "net_inverse_pb": -sortie["mouvement_pb"] - cout,
        })
    return lignes, None


def classes(ligne: Mapping[str, Any]) -> list[str]:
    return ["TOUS", "GROS_ORDRE"] if float(ligne["usd"]) >= PROTOCOLE["gros_ordre_usd"] else ["TOUS"]


def juger(decouverte: Mapping[str, Any], confirmation: Mapping[str, Any]) -> str:
    regle = PROTOCOLE["regle"]
    if decouverte["n"] < regle["grappes_min_decouverte"]:
        return "TROP_PEU_DE_GRAPPES"
    if decouverte["bas"] is None or decouverte["bas"] <= 0.0:
        return "RIEN"
    if (confirmation["n"] >= regle["grappes_min_confirmation"] and confirmation["bas"] is not None
            and confirmation["bas"] > 0.0):
        return "BORNE_HAUTE_POSITIVE"
    return "NON_CONFIRMEE"


class Cumul:
    """Une case (classe, duree) sans garder ses lignes : une somme par grappe (marche, fenetre de la duree)."""

    def __init__(self, horizon_ms: int) -> None:
        self.horizon_ms = int(horizon_ms)
        self._jours = {"decouverte": frozenset(PROTOCOLE["decouverte_jours_utc"]),
                       "confirmation": frozenset(PROTOCOLE["confirmation_jours_utc"])}
        self._periodes: dict[str, dict[str, Any]] = {
            nom: {"grappes": {}, "signaux": 0, "mouvement": 0.0, "ecart": 0.0, "frais": 0.0, "delai": 0.0,
                  "jours": set(), "marches": set()} for nom in self._jours}

    def ajouter(self, ligne: Mapping[str, Any]) -> None:
        for nom, jours in self._jours.items():
            if ligne["jour"] not in jours:
                continue
            periode = self._periodes[nom]
            somme = periode["grappes"].setdefault((ligne["coin"], int(ligne["entree_ms"]) // self.horizon_ms), [0.0, 0.0, 0.0])
            somme[0] += ligne["net_suivi_pb"]
            somme[1] += ligne["net_inverse_pb"]
            somme[2] += 1.0
            periode["signaux"] += 1
            periode["mouvement"] += ligne["mouvement_pb"]
            periode["ecart"] += ligne["ecart_pb"]
            periode["frais"] += ligne["frais_pb"]
            periode["delai"] += float(ligne.get("delai_pb") or 0.0)
            periode["jours"].add(ligne["jour"])
            periode["marches"].add(ligne["coin"])
            return

    def resume(self) -> dict[str, Any]:
        regle = PROTOCOLE["regle"]
        niveaux = {"decouverte": regle["niveau_decouverte"], "confirmation": regle["niveau_confirmation"]}
        sortie: dict[str, Any] = {}
        for nom, periode in self._periodes.items():
            n = periode["signaux"]
            options = {"niveau": niveaux[nom], "tirages": regle["tirages"], "graine": regle["graine"]}
            sortie[nom] = {
                "signaux": n, "jours": len(periode["jours"]), "marches": len(periode["marches"]),
                "mouvement_moyen_pb": periode["mouvement"] / n if n else None,
                "ecart_moyen_pb": periode["ecart"] / n if n else None,
                "frais_moyens_pb": periode["frais"] / n if n else None,
                "pris_avant_l_entree_pb": periode["delai"] / n if n else None,
                "suivi": base.intervalle([s[0] / s[2] for s in periode["grappes"].values()], **options),
                "inverse": base.intervalle([s[1] / s[2] for s in periode["grappes"].values()], **options),
            }
        return sortie


# ====================================================================================== les entrees gelees
def charger_la_table(espace_du_2_12: Path) -> dict[str, Any]:
    return json.loads((Path(espace_du_2_12) / TABLE).read_text(encoding="utf-8")).get("table") or {}


def frais_du_marche(coin: str, table: Mapping[str, Mapping[str, Any]]) -> float | None:
    ligne = table.get(coin)
    if not ligne or ligne.get("reduit") is not True:
        return None
    return 2.0 * FRAIS_PRENEUR_DE_BASE_PB * float(ligne["multiplicateur"])


def charger_les_signaux(espace_du_2_12: Path) -> list[dict[str, Any]]:
    """Les salves dont le premier fill est PRENEUR, sur un marche a frais reduits, dans l'ordre du premier fill."""
    table = charger_la_table(espace_du_2_12)
    gardes = []
    with ouvrir_lecture(Path(espace_du_2_12) / SIGNAUX, "rt", encoding="utf-8") as flux:
        for ligne in flux:
            signal = json.loads(ligne)
            if signal.get("preneur") is True and frais_du_marche(str(signal.get("coin")), table) is not None:
                gardes.append(signal)
    gardes.sort(key=lambda s: (int(s["premier_fill_ms"]), str(s.get("vault")), str(s["coin"])))
    return gardes


def empreinte_du_protocole() -> str:
    return hashlib.sha256(json.dumps(PROTOCOLE, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _sha256(chemin: Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as flux:
        for bloc in iter(lambda: flux.read(4 * 1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()


def _ecrire_une_fois(chemin: Path, contenu: Mapping[str, Any]) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    provisoire = chemin.with_name(chemin.name + ".tmp")
    provisoire.write_text(json.dumps(contenu, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    provisoire.replace(chemin)


def pre_enregistrer(espace_du_2_12: Path, sortie: Path) -> dict[str, Any]:
    chemin = Path(sortie) / PRE
    if chemin.exists():
        raise SystemExit(f"pre-enregistrement deja ecrit ({chemin}) : il ne se reecrit jamais")
    pre = {"schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "protocole": PROTOCOLE,
           "protocole_sha256": empreinte_du_protocole(),
           "signaux_sha256": _sha256(Path(espace_du_2_12) / SIGNAUX), "table_sha256": _sha256(Path(espace_du_2_12) / TABLE),
           "paper_read_only": True, "real_execution": False}
    _ecrire_une_fois(chemin, pre)
    return pre


def verifier_avant_de_mesurer(espace_du_2_12: Path, sortie: Path) -> dict[str, Any]:
    chemin = Path(sortie) / PRE
    if not chemin.is_file():
        raise SystemExit("aucun pre-enregistrement : lancer --pre-enregistrer d'abord, avant tout regard")
    pre = json.loads(chemin.read_text(encoding="utf-8"))
    if pre.get("protocole_sha256") != empreinte_du_protocole():
        raise SystemExit("le protocole a change depuis le pre-enregistrement : mesure refusee")
    for nom, cle in ((SIGNAUX, "signaux_sha256"), (TABLE, "table_sha256")):
        if _sha256(Path(espace_du_2_12) / nom) != pre.get(cle):
            raise SystemExit(f"les entrées ont changé depuis le pré-enregistrement ({nom}) : mesure refusée")
    if (Path(sortie) / RESULTAT).exists():
        raise SystemExit("regard unique deja consomme : le resultat existe et ne se recalcule pas")
    return pre


# ====================================================================================== la lecture du coffre
def _shards_de_cotations(racine: Path) -> list[dict[str, Any]]:
    index = json.loads((racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    return sorted((s for s in index.get("shards", []) if s.get("famille") == "bbo" and isinstance(s.get("ts_min_ms"), int)
                   and isinstance(s.get("ts_max_ms"), int) and any(":" in str(c) for c in (s.get("coins") or []))),
                  key=lambda s: s["ts_min_ms"])


def cotations_de_la_fenetre(racine: Path, shards: Sequence[Mapping[str, Any]], coins: set[str], debut_ms: int,
                            fin_ms: int, comptes: Counter) -> dict[str, Cotations]:
    """Les cotations causales des marches demandes entre deux instants (heure de la bourse), triees par marche."""
    try:
        import orjson
        lire = orjson.loads
    except ImportError:                                            # pragma: no cover - orjson est dans tools/python
        lire = json.loads
    par_marche: dict[str, Cotations] = {}
    for shard in shards:
        if shard["ts_max_ms"] < debut_ms - 600_000 or shard["ts_min_ms"] > fin_ms + 600_000:
            continue
        if not coins.intersection(shard.get("coins") or ()):
            continue
        with ouvrir_lecture(racine / shard["shard"], "rb") as flux:
            for brut in flux:
                try:
                    ligne = lire(brut)
                    coin = ligne["coin"]
                    if coin not in coins:
                        continue
                    ts = int(ligne["exchange_ts_ms"])
                    if not debut_ms <= ts <= fin_ms or ligne.get("causal_observation") is False:
                        continue
                    bid, ask = float(ligne["bid_px"]), float(ligne["ask_px"])
                except (KeyError, TypeError, ValueError):
                    comptes["COTATION_ILLISIBLE"] += 1
                    continue
                if not (math.isfinite(bid) and math.isfinite(ask)):
                    comptes["COTATION_ILLISIBLE"] += 1
                    continue
                par_marche.setdefault(coin, Cotations()).ajouter(ts, bid, ask, ligne.get("connection_id"),
                                                                  ligne.get("l2_gap_epoch"))
                comptes["COTATIONS_LUES"] += 1
    for cotations in par_marche.values():
        cotations.trier()
    return par_marche


def _attendre_la_memoire(minimum_go: float = 2.0) -> None:
    try:
        import psutil
    except ImportError:                                            # pragma: no cover
        return
    while psutil.virtual_memory().available / 1e9 < minimum_go:
        print(f"   (memoire) {psutil.virtual_memory().available / 1e9:.1f} Go libres : j'attends {minimum_go} Go", flush=True)
        time.sleep(20)


def mesurer(racine: Path, espace_du_2_12: Path, sortie: Path) -> dict[str, Any]:
    pre = verifier_avant_de_mesurer(espace_du_2_12, sortie)
    table = charger_la_table(espace_du_2_12)
    signaux = charger_les_signaux(espace_du_2_12)
    jours_juges = set(PROTOCOLE["decouverte_jours_utc"]) | set(PROTOCOLE["confirmation_jours_utc"])
    par_jour: dict[str, list[dict[str, Any]]] = {}
    for signal in signaux:
        jour = base._jour(int(signal["premier_fill_ms"]))
        if jour in jours_juges:
            par_jour.setdefault(jour, []).append(signal)
    horizons_ms = [int(h) * 1000 for h in PROTOCOLE["horizons_s"]]
    cumuls = {(classe, h): Cumul(h) for classe in PROTOCOLE["classes"] for h in horizons_ms}
    comptes: Counter = Counter()
    courbe = {d * 1000: [0.0, 0] for d in DELAIS_DE_LA_COURBE_S}
    shards = _shards_de_cotations(racine)
    debut = time.time()
    sortie.mkdir(parents=True, exist_ok=True)
    with gzip.open(sortie / (LIGNES + ".tmp"), "wt", encoding="utf-8") as flux_lignes:
        for jour in sorted(par_jour):
            _attendre_la_memoire()
            du_jour = par_jour[jour]
            debut_ms = min(int(s["premier_fill_ms"]) for s in du_jour) - PROTOCOLE["retard_max_reference_ms"]
            fin_ms = (max(int(s["premier_fill_ms"]) for s in du_jour) + PROTOCOLE["delai_d_entree_ms"]
                      + PROTOCOLE["retard_max_entree_ms"] + max(horizons_ms) + PROTOCOLE["retard_max_sortie_ms"])
            cotations = cotations_de_la_fenetre(racine, shards, {s["coin"] for s in du_jour}, debut_ms, fin_ms, comptes)
            vide = Cotations()
            for signal in du_jour:
                cot = cotations.get(signal["coin"], vide)
                lignes, refus = lignes_d_un_signal(signal, cot, frais_pb=frais_du_marche(signal["coin"], table) or 0.0,
                                                   horizons_ms=horizons_ms)
                if refus:
                    comptes[refus] += 1
                    continue
                if not lignes:
                    comptes["AUCUNE_SORTIE"] += 1
                    continue
                comptes["MESURE"] += 1
                for delai, valeur in courbe_depuis_la_reference(cot, int(signal["premier_fill_ms"]), int(signal["sens"]),
                                                                 delais_ms=list(courbe)).items():
                    if valeur is not None:
                        courbe[delai][0] += valeur
                        courbe[delai][1] += 1
                for ligne in lignes:
                    for classe in classes(ligne):
                        cumuls[(classe, ligne["horizon_ms"])].ajouter(ligne)
                    flux_lignes.write(json.dumps(ligne, ensure_ascii=False) + "\n")
            print(f"   {jour} : {len(du_jour):,} salves preneuses, {sum(len(c) for c in cotations.values()):,} cotations "
                  f"lues, {comptes['MESURE']:,} mesurees en tout ({time.time() - debut:.0f} s)".replace(",", " "), flush=True)
            del cotations
    (sortie / (LIGNES + ".tmp")).replace(sortie / LIGNES)
    cases = []
    for (classe, horizon), cumul in cumuls.items():
        resume = cumul.resume()
        for sens, cle in (("SUIVRE", "suivi"), ("INVERSER", "inverse")):
            verdict = juger(resume["decouverte"][cle], resume["confirmation"][cle])
            cases.append({"classe": classe, "duree_s": horizon // 1000, "sens": sens, "verdict": verdict,
                          "decouverte": {k: v for k, v in resume["decouverte"].items() if k not in ("suivi", "inverse")}
                          | {"net": resume["decouverte"][cle]},
                          "confirmation": {k: v for k, v in resume["confirmation"].items() if k not in ("suivi", "inverse")}
                          | {"net": resume["confirmation"][cle]}})
    resultat = {
        "schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "pre_enregistrement": pre["ecrit_a"],
        "protocole_sha256": pre["protocole_sha256"], "signaux_preneurs_lus": len(signaux),
        "jours": sorted(par_jour), "comptes": dict(comptes),
        "courbe_descriptive_pb": {str(d // 1000): (s / n if n else None) for d, (s, n) in courbe.items()},
        "courbe_effectifs": {str(d // 1000): n for d, (_s, n) in courbe.items()},
        "cases": cases, "retenues": [c for c in cases if c["verdict"] == "BORNE_HAUTE_POSITIVE"],
        "lecture": PROTOCOLE["lecture"], "deja_vu": PROTOCOLE["deja_vu"],
        "paper_read_only": True, "real_execution": False, "duree_s": round(time.time() - debut, 1),
    }
    _ecrire_une_fois(sortie / RESULTAT, resultat)
    return resultat


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    groupe = ap.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--pre-enregistrer", action="store_true")
    groupe.add_argument("--mesurer", action="store_true")
    ap.add_argument("--root", type=Path, default=RACINE)
    a = ap.parse_args(argv)
    espace_du_2_12, sortie = a.root / ESPACE_DU_2_12, a.root / SORTIE
    if a.pre_enregistrer:
        pre = pre_enregistrer(espace_du_2_12, sortie)
        print(f"Pre-enregistre a {pre['ecrit_a']} : protocole {pre['protocole_sha256'][:16]}, signaux {pre['signaux_sha256'][:16]}")
        return 0
    resultat = mesurer(a.root, espace_du_2_12, sortie)
    print(f"\n{resultat['signaux_preneurs_lus']:,} salves preneuses ; comptes : {resultat['comptes']}".replace(",", " "))
    print("courbe (pb dans le sens du leader, depuis la cotation d'avant le fill) :",
          {k: (round(v, 2) if v is not None else None) for k, v in resultat["courbe_descriptive_pb"].items()})
    for case in resultat["cases"]:
        d, c = case["decouverte"], case["confirmation"]
        print(f"   {case['classe']:<10} {case['duree_s']:>4} s {case['sens']:<8} : decouverte net {d['net']['moyenne']} "
              f"[{d['net']['bas']} ; {d['net']['haut']}] n={d['net']['n']} | confirmation net {c['net']['moyenne']} "
              f"[{c['net']['bas']}] n={c['net']['n']} -> {case['verdict']}")
    print(f"Cases retenues (BORNE HAUTE, pas un gain) : {len(resultat['retenues'])} sur {len(resultat['cases'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
