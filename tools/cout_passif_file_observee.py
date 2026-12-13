"""COÛT D'UN ALLER-RETOUR POSÉ, FILE D'ATTENTE OBSERVÉE (12/12/2026). PAPER, lecture seule du coffre, aucun ordre.

DEMANDE DE FLORENT, le 12/12/2026 : « il faut beaucoup plus de tests qui nous rapprocheront de notre PNL positif ».
L'audit du même jour : le mur est le COÛT du preneur (9 à 12 pb l'aller-retour sur les cryptos) ; cinq lois du registre
(``docs/LOIS_MESUREES.md``) ne se rouvrent qu'avec « un coût d'aller-retour passif MESURÉ (exécution passive observée,
pas supposée) », sous 2 pb (signaux de leaders) ou 5 pb. Cette épreuve MESURE ce coût, avec la file lue dans le carnet.

L'ÉPREUVE, ÉCRITE AVANT DE LA FAIRE (``PROTOCOLE``, gelé par ``--preenregistrer``, empreintes du protocole et du code).
  * Données : carnets à 5 niveaux (famille ``book_l2``, source ``copy_vault_l2_lane``) et transactions avec le côté du
    preneur (``trades_marche``, ``copy_vault_trades_lane``) du coffre, du 20/11 au 8/12/2026. Transactions dédoublonnées
    par identifiant (les rejeux à l'abonnement redonnent les mêmes).
  * Décisions à heures FIXES (chaque quart d'heure UTC), indépendantes du prix, DANS LES DEUX SENS (la dérive du marché
    s'annule) ; seulement si le marché a eu au moins une transaction dans l'heure d'avant (collecte vivante, passé seul).
  * Aller-retour de 350 USD : entrée à la décision, sortie décidée 30 minutes plus tard. Deux façons, mêmes décisions :
    au preneur (référence) ; posé (``hl_observer.research.file_passive`` : latence 300 ms, fin de file, avance par les
    seules transactions, reste au preneur après 10, 60 ou 300 s d'attente).
  * Coût = écart payé contre le milieu de chaque décision, entrée + sortie, + frais (compte neuf : 1,5 pb posé, 4,5 pb
    preneur, × le multiplicateur du marché de la table des frais mesurée). Pour des décisions au hasard des deux côtés,
    le gain moyen vaut MOINS le coût moyen : c'est le coût réel d'exécution, sans signal.
  * Classes : cryptos ; marchés à frais réduits (table des frais, ``reduit``). Les autres sont écartés.
  * Jours de découverte puis de confirmation : le découpage du banc (60 % / 40 %). L'attente retenue par classe est la
    moins chère en DÉCOUVERTE ; la confirmation la juge seule.
  * Verdict par classe et tranche d'écart (tous, ≤ 1, 1-3, 3-10, > 10 pb : 10 cases) : la borne HAUTE du coût posé
    (risque 1 % partagé entre les 10 cases ; la plus large de trois façons de grouper : marché × heure, marché × jour,
    jour) sous 2 pb puis sous 5 pb. Sous le seuil = la porte des lois correspondantes se rouvre pour un test des signaux
    AVEC l'exécution posée, sur des jours jamais regardés ; ce n'est pas un gain.
  * Les allers-retours posés à 60 s d'attente sont aussi jugés par le banc comme piste libre
    (``libre:aller_retour_pose_file_observee``) : la tenue de marché honnête, file observée, rapporte-t-elle ?

    python tools/cout_passif_file_observee.py --preenregistrer
    python tools/cout_passif_file_observee.py --mesurer

Codes : 0 fait ; 2 refusé (déjà fait, protocole ou code modifié, table des frais changée) ; 3 mémoire insuffisante.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from array import array
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

from hl_observer.research import file_passive as F  # noqa: E402
from hl_observer.research import pistes_libres as P  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "cout_passif_file_observee"
TABLE_DES_FRAIS = Path("runtime") / "reports" / "copy_vault_quant_lab" / "marches_frais_reduits" / "TABLE_DES_FRAIS.json"
IDENT_PISTE = "libre:aller_retour_pose_file_observee"
PROTOCOLE: dict[str, Any] = {
    "version": 1,
    "carnets": {"famille": "book_l2", "source": "copy_vault_l2_lane"},
    "transactions": {"famille": "trades_marche", "source": "copy_vault_trades_lane"},
    "premier_jour": "2026-11-20", "dernier_jour": "2026-12-08",
    "pas_des_decisions_s": 900, "tenue_s": 1800, "attentes_s": [10, 60, 300], "attente_de_la_piste_libre_s": 60,
    "latence_ms": 300, "age_max_ms": 10_000, "transaction_recente_s": 3600, "taille_usd": 350.0,
    "frais_de_base_pb": {"passif": 1.5, "preneur": 4.5},
    "table_des_frais_empreinte": "eb2e0ac63fa910102f62554f829e23c2a9b4f34f9fb4defd1805c681eaaecef6",
    "tranches_d_ecart_pb": [1.0, 3.0, 10.0], "seuils_pb": [2.0, 5.0], "risque": 0.01,
}
CLASSES = ("crypto", "frais_reduits")
CELLULES = ("tous", "ecart<=1", "1<ecart<=3", "3<ecart<=10", "ecart>10")
JOUR_MS = 86_400_000
MEMOIRE_LIBRE_MIN_GO = 3.0


class MemoireInsuffisante(RuntimeError):
    """La machine manque de mémoire : la mesure s'arrête pour protéger la collecte (rien n'est écrit)."""


# ====================================================================================== lecture du coffre
_CLE_INSTANT = '"exchange_ts_ms":'


def instant_de(ligne: str) -> int | None:
    """L'instant d'échange d'une ligne JSON, lu sans la décoder (JSON compact ou espacé)."""
    k = ligne.find(_CLE_INSTANT)
    if k < 0:
        return None
    k += len(_CLE_INSTANT)
    while k < len(ligne) and ligne[k] == " ":
        k += 1
    fin = k
    while fin < len(ligne) and ligne[fin].isdigit():
        fin += 1
    return int(ligne[k:fin]) if fin > k else None


def utile(instant_ms: int, protocole: Mapping[str, Any] = PROTOCOLE) -> bool:
    """Seules servent les lignes autour des décisions : les ``age_max`` d'avant (le carnet de la décision) et jusqu'à la
    fin de la plus longue attente (prise au preneur comprise). Ne change aucun résultat : un carnet plus vieux que
    ``age_max`` n'est jamais utilisé."""
    pas = int(protocole["pas_des_decisions_s"]) * 1000
    phase = int(instant_ms) % pas
    apres = max(protocole["attentes_s"]) * 1000 + 2 * int(protocole["latence_ms"])
    return phase <= apres or phase >= pas - int(protocole["age_max_ms"])


def classe_de(coin: str, reduits: Mapping[str, float]) -> str | None:
    if ":" not in coin:
        return "crypto"
    return "frais_reduits" if coin in reduits else None


def multiplicateur(coin: str, reduits: Mapping[str, float]) -> float:
    return 1.0 if ":" not in coin else float(reduits[coin])


def reduits_de_la_table(table: Mapping[str, Any]) -> dict[str, float]:
    return {coin: float(v["multiplicateur"]) for coin, v in (table.get("table") or {}).items()
            if isinstance(v, Mapping) and v.get("reduit") is True}


class Seaux:
    """Lignes utiles rangées par jour UTC (numéro de jour) puis par marché, en tableaux compacts."""

    def __init__(self) -> None:
        self.carnets: dict[int, dict[str, tuple[array, array]]] = {}
        self.transactions: dict[int, dict[str, tuple[array, array, array, array, array]]] = {}
        self.sans_identifiant = 0

    def carnet(self, coin: str, instant: int, bids: Sequence[Sequence[Any]], asks: Sequence[Sequence[Any]]) -> None:
        valeurs = [math.nan] * 20
        for base, niveaux in ((0, bids), (10, asks)):
            for n, niveau in enumerate(list(niveaux)[:F.NIVEAUX]):
                valeurs[base + n], valeurs[base + 5 + n] = float(niveau[0]), float(niveau[1])
        t, v = self.carnets.setdefault(instant // JOUR_MS, {}).setdefault(coin, (array("q"), array("d")))
        t.append(instant)
        v.extend(valeurs)

    def transaction(self, coin: str, instant: int, prix: float, taille: float, cote: int, ident: int | None) -> None:
        if ident is None:
            self.sans_identifiant += 1
            ident = -self.sans_identifiant
        t, px, sz, c, ids = self.transactions.setdefault(instant // JOUR_MS, {}).setdefault(
            coin, (array("q"), array("d"), array("d"), array("b"), array("q")))
        t.append(instant)
        px.append(prix)
        sz.append(taille)
        c.append(cote)
        ids.append(ident)

    def oublier_avant(self, jour: int) -> None:
        for seaux in (self.carnets, self.transactions):
            for j in [j for j in seaux if j < jour]:
                del seaux[j]


def lire_fragment(chemin: Path, famille: str, seaux: Seaux, reduits: Mapping[str, float],
                  protocole: Mapping[str, Any] = PROTOCOLE) -> int:
    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    gardees = 0
    with ouvrir_lecture(chemin, "rt", encoding="utf-8", errors="replace") as flux:
        for ligne in flux:
            instant = instant_de(ligne)
            if instant is None or not utile(instant, protocole):
                continue
            try:
                d = json.loads(ligne)
            except ValueError:
                continue
            coin = str(d.get("coin") or "")
            if classe_de(coin, reduits) is None:
                continue
            if famille == "carnets":
                bids, asks = d.get("bids5"), d.get("asks5")
                if isinstance(bids, list) and isinstance(asks, list) and (bids or asks):
                    seaux.carnet(coin, instant, bids, asks)
                    gardees += 1
            else:
                cote = {"BUY": 1, "SELL": -1}.get(str(d.get("aggressor_side") or "").upper())
                if cote and d.get("price") and d.get("size"):
                    tid = d.get("tid")
                    seaux.transaction(coin, instant, float(d["price"]), float(d["size"]), cote,
                                      int(tid) if isinstance(tid, int) and not isinstance(tid, bool) else None)
                    gardees += 1
    return gardees


def carnet_de(seaux: Seaux, coin: str, jours: Sequence[int]) -> F.Carnet | None:
    t, v = array("q"), array("d")
    for j in jours:
        morceau = seaux.carnets.get(j, {}).get(coin)
        if morceau:
            t.extend(morceau[0])
            v.extend(morceau[1])
    if not t:
        return None
    tt = np.frombuffer(t, dtype=np.int64).copy()
    vv = np.frombuffer(v, dtype=np.float64).reshape(-1, 20)
    ordre = np.argsort(tt, kind="stable")
    tt, vv = tt[ordre], vv[ordre]
    return F.Carnet(tt, vv[:, 0:5], vv[:, 5:10], vv[:, 10:15], vv[:, 15:20])


def transactions_de(seaux: Seaux, coin: str, jours: Sequence[int], *, jour_compte: int | None = None,
                    ) -> tuple[F.Transactions, int]:
    """Les transactions du marché sur ces jours, une fois chacune (même identifiant = même transaction), et le nombre
    de doublons retirés (ceux du seul ``jour_compte`` s'il est donné : chaque jour est relu avec ses voisins)."""
    cols = [array("q"), array("d"), array("d"), array("b"), array("q")]
    for j in jours:
        morceau = seaux.transactions.get(j, {}).get(coin)
        if morceau:
            for c, m in zip(cols, morceau, strict=True):
                c.extend(m)
    t, px, sz, cote, ids = (np.frombuffer(c, dtype=d).copy() if len(c) else np.zeros(0, dtype=d)
                            for c, d in zip(cols, ("i8", "f8", "f8", "i1", "i8"), strict=True))
    _, premiers = np.unique(ids, return_index=True)
    garder = np.sort(premiers)
    retires = np.setdiff1d(np.arange(ids.shape[0]), garder)
    if jour_compte is not None:
        retires = retires[(t[retires] // JOUR_MS) == jour_compte]
    doublons = int(retires.shape[0])
    t, px, sz, cote = t[garder], px[garder], sz[garder], cote[garder]
    ordre = np.argsort(t, kind="stable")
    return F.Transactions(t[ordre], px[ordre], sz[ordre], cote[ordre]), doublons


# ====================================================================================== mesure
def cellule_d_ecart(ecart_pb: float, tranches: Sequence[float]) -> int:
    """1 à 4 : la tranche d'écart (0 est réservé à « tous »)."""
    for k, borne in enumerate(tranches, start=1):
        if ecart_pb <= borne:
            return k
    return len(tranches) + 1


class Resultats:
    """Une ligne par aller-retour simulé, en colonnes compactes."""

    COLONNES = (("variante", "b"), ("classe", "b"), ("cellule", "b"), ("sens", "b"), ("coin", "l"), ("jour", "l"),
                ("instant", "q"), ("cout", "d"), ("net", "d"), ("mouvement", "d"), ("part", "d"))

    def __init__(self) -> None:
        self.c = {nom: array(code) for nom, code in self.COLONNES}

    def ajouter(self, **valeurs: Any) -> None:
        for nom, _ in self.COLONNES:
            self.c[nom].append(valeurs[nom])

    def tableaux(self) -> dict[str, np.ndarray]:
        return {nom: np.array(self.c[nom]) for nom, _ in self.COLONNES}


def mesurer_le_jour(seaux: Seaux, jour: int, reduits: Mapping[str, float], coins: dict[str, int], res: Resultats,
                    comptes: dict[str, int], protocole: Mapping[str, Any] = PROTOCOLE) -> None:
    pas, tenue = int(protocole["pas_des_decisions_s"]) * 1000, int(protocole["tenue_s"]) * 1000
    recente = int(protocole["transaction_recente_s"]) * 1000
    base = protocole["frais_de_base_pb"]
    regles = {"latence_ms": int(protocole["latence_ms"]), "age_max_ms": int(protocole["age_max_ms"]),
              "taille_usd": float(protocole["taille_usd"]), "tenue_ms": tenue}
    voisins = (jour - 1, jour, jour + 1)
    for coin in sorted(seaux.carnets.get(jour, {})):
        carnet = carnet_de(seaux, coin, voisins)
        transactions, doublons = transactions_de(seaux, coin, voisins, jour_compte=jour)
        comptes["doublons_retires"] += doublons
        if carnet is None:
            continue
        classe = CLASSES.index(classe_de(coin, reduits) or "")
        mult = multiplicateur(coin, reduits)
        frais = {"frais_passif_pb": float(base["passif"]) * mult, "frais_preneur_pb": float(base["preneur"]) * mult}
        ident = coins.setdefault(coin, len(coins))
        for m in range(jour * JOUR_MS, (jour + 1) * JOUR_MS, pas):
            a = int(np.searchsorted(transactions.t, m - recente, side="left"))
            b = int(np.searchsorted(transactions.t, m, side="left"))
            if b <= a:
                comptes["sans_transaction_recente"] += 1
                continue
            comptes["decisions"] += 1
            for sens in (1, -1):
                variantes = [(0, False, max(protocole["attentes_s"]))]
                variantes += [(k, True, w) for k, w in enumerate(protocole["attentes_s"], start=1)]
                for variante, passif, attente_s in variantes:
                    r = F.aller_retour(carnet, transactions, m, sens, passif=passif, attente_ms=attente_s * 1000,
                                       **regles, **frais)
                    if r is None:
                        comptes["ecartes_carnet_vieux_ou_court"] += 1
                        continue
                    res.ajouter(variante=variante, classe=classe,
                                cellule=cellule_d_ecart(r.ecart_pb, protocole["tranches_d_ecart_pb"]), sens=sens,
                                coin=ident, jour=jour, instant=m, cout=r.cout_pb, net=r.net_pb,
                                mouvement=r.mouvement_pb, part=r.part_passive)


def borne_haute(valeurs: np.ndarray, grappes: Mapping[str, np.ndarray], *, niveau: float) -> dict[str, Any]:
    """Moyenne et borne HAUTE unilatérale : erreur type groupée (somme des écarts par grappe), la plus large des façons
    de grouper ; quantile de Student à G − 1 degrés pour les jours (peu nombreux), normal sinon."""
    from scipy import stats

    n = int(valeurs.shape[0])
    if n == 0:
        return {"n": 0, "moyenne_pb": None, "borne_haute_pb": None}
    m = float(valeurs.mean())
    largeurs: dict[str, float] = {}
    nombres: dict[str, int] = {}
    for nom, cles in grappes.items():
        _, inverse = np.unique(cles, return_inverse=True)
        g = int(inverse.max()) + 1
        nombres[nom] = g
        if g < 2:
            largeurs[nom] = math.inf
            continue
        sommes = np.bincount(inverse, weights=valeurs - m)
        erreur = math.sqrt(float((sommes ** 2).sum()) * g / (g - 1)) / n
        q = float(stats.t.ppf(niveau, g - 1)) if nom == "jour" else float(stats.norm.ppf(niveau))
        largeurs[nom] = q * erreur
    pire = max(largeurs, key=lambda k: largeurs[k])
    return {"n": n, "moyenne_pb": round(m, 3), "borne_haute_pb": round(m + largeurs[pire], 3) if math.isfinite(
        largeurs[pire]) else None, "groupement_le_plus_large": pire, "grappes": nombres}


def juger(tab: Mapping[str, np.ndarray], jours_decouverte: Sequence[int], jours_confirmation: Sequence[int],
          protocole: Mapping[str, Any] = PROTOCOLE) -> dict[str, Any]:
    nb_cases = len(CLASSES) * len(CELLULES)
    niveau = 1.0 - float(protocole["risque"]) / nb_cases
    heure = tab["instant"] // 3_600_000

    def grappes(masque: np.ndarray) -> dict[str, np.ndarray]:
        coin = tab["coin"][masque].astype(np.int64)
        return {"marche_x_heure": coin * 10_000_000 + heure[masque], "marche_x_jour": coin * 100_000 + tab["jour"][masque],
                "jour": tab["jour"][masque]}

    dec, conf = np.isin(tab["jour"], list(jours_decouverte)), np.isin(tab["jour"], list(jours_confirmation))
    sortie: dict[str, Any] = {"niveau_unilateral": niveau, "cases": nb_cases}
    for k_classe, classe in enumerate(CLASSES):
        de_la_classe = tab["classe"] == k_classe
        decouverte = {}
        for variante in range(len(protocole["attentes_s"]) + 1):
            masque = de_la_classe & dec & (tab["variante"] == variante)
            nom = "preneur" if variante == 0 else f"pose_{protocole['attentes_s'][variante - 1]}s"
            decouverte[nom] = {"n": int(masque.sum()),
                               "cout_moyen_pb": round(float(tab["cout"][masque].mean()), 3) if masque.any() else None,
                               "part_posee": round(float(tab["part"][masque].mean()), 3) if masque.any() else None}
        candidates = [(v["cout_moyen_pb"], int(nom.split("_")[1][:-1])) for nom, v in decouverte.items()
                      if nom != "preneur" and v["cout_moyen_pb"] is not None]
        if not candidates:
            sortie[classe] = {"decouverte": decouverte, "attente_retenue_s": None, "confirmation": None}
            continue
        attente = min(candidates)[1]
        variante = 1 + list(protocole["attentes_s"]).index(attente)
        confirmation = {}
        for k_cell, cellule in enumerate(CELLULES):
            dans = de_la_classe & conf & ((tab["cellule"] == k_cell) if k_cell else True)
            pose, preneur = dans & (tab["variante"] == variante), dans & (tab["variante"] == 0)
            b_pose = borne_haute(tab["cout"][pose], grappes(pose), niveau=niveau)
            b_preneur = borne_haute(tab["cout"][preneur], grappes(preneur), niveau=niveau)
            haute = b_pose.get("borne_haute_pb")
            confirmation[cellule] = {
                "pose": b_pose, "preneur": b_preneur,
                "part_posee": round(float(tab["part"][pose].mean()), 3) if pose.any() else None,
                "net_moyen_usd_par_aller_retour": round(float(tab["net"][pose].mean()) * float(
                    protocole["taille_usd"]) / 1e4, 4) if pose.any() else None,
                **{f"sous_{seuil:g}pb": bool(haute is not None and haute < seuil) for seuil in protocole["seuils_pb"]},
            }
        sortie[classe] = {"decouverte": decouverte, "attente_retenue_s": attente, "confirmation": confirmation}
    return sortie


# ====================================================================================== conduite
def _empreinte(objet: Any) -> str:
    return hashlib.sha256(json.dumps(objet, sort_keys=True).encode("utf-8")).hexdigest()


def _empreintes_du_code() -> dict[str, str]:
    return {nom: hashlib.sha256(chemin.read_bytes()).hexdigest()
            for nom, chemin in (("outil", Path(__file__).resolve()), ("simulateur", Path(F.__file__).resolve()))}


def _memoire_libre_go() -> float:
    import psutil

    return psutil.virtual_memory().available / 2 ** 30


def jours_du_protocole(protocole: Mapping[str, Any] = PROTOCOLE) -> tuple[list[str], list[str]]:
    return P.decouper(P.jours_du_protocole(protocole["premier_jour"], protocole["dernier_jour"]))


def _numero(jour: str) -> int:
    """Le numéro du jour UTC (jours depuis le 1/1/1970)."""
    return int(np.datetime64(jour, "D").astype(np.int64))


def mesurer_tout(racine: Path, reduits: Mapping[str, float], *, dire: Callable[[str], None] = print,
                 protocole: Mapping[str, Any] = PROTOCOLE, memoire_libre: Callable[[], float] = _memoire_libre_go,
                 piste: Path | None = None) -> dict[str, Any]:
    from hl_observer.datasets.index_local import shards_de_l_index

    jours_dec, jours_conf = jours_du_protocole(protocole)
    numeros = [_numero(j) for j in jours_dec + jours_conf]
    premier, dernier = min(numeros), max(numeros)
    fragments = []
    for s in shards_de_l_index(racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"):
        for genre in ("carnets", "transactions"):
            regle = protocole[genre]
            if s.get("famille") != regle["famille"] or regle["source"] not in str(s.get("shard")):
                continue
            jours = {_numero(j) for j in s.get("jours") or []}
            if jours and min(jours) <= dernier + 1 and max(jours) >= premier - 1:
                fragments.append((int(s.get("ts_min_ms") or 0), genre, s["shard"], jours))
    fragments.sort()
    besoin = {j: {k for k, f in enumerate(fragments) if (j in f[3] or j + 1 in f[3])} for j in numeros}
    dire(f"{len(fragments)} fragments à lire ({sum(1 for f in fragments if f[1] == 'carnets')} carnets) ; "
         f"{len(numeros)} jours")
    seaux, res, coins = Seaux(), Resultats(), {}
    comptes = {"decisions": 0, "sans_transaction_recente": 0, "ecartes_carnet_vieux_ou_court": 0,
               "doublons_retires": 0, "lignes_gardees": 0}
    lus: set[int] = set()
    a_mesurer = sorted(numeros)
    for k, (_, genre, shard, _) in enumerate(fragments):
        if memoire_libre() < MEMOIRE_LIBRE_MIN_GO:
            raise MemoireInsuffisante(f"moins de {MEMOIRE_LIBRE_MIN_GO} Go libres : arrêt pour protéger la collecte")
        comptes["lignes_gardees"] += lire_fragment(racine / shard, genre, seaux, reduits, protocole)
        lus.add(k)
        while a_mesurer and besoin[a_mesurer[0]] <= lus:
            jour = a_mesurer.pop(0)
            mesurer_le_jour(seaux, jour, reduits, coins, res, comptes, protocole)
            seaux.oublier_avant(jour)
            dire(f"   jour {np.datetime64(int(jour), 'D')} mesuré ({k + 1}/{len(fragments)} fragments lus ; "
                 f"{comptes['decisions']} décisions ; {memoire_libre():.1f} Go libres)")
    for jour in a_mesurer:
        mesurer_le_jour(seaux, jour, reduits, coins, res, comptes, protocole)
    tab = res.tableaux()
    if piste is not None:
        variante = 1 + list(protocole["attentes_s"]).index(int(protocole["attente_de_la_piste_libre_s"]))
        inverse = {v: c for c, v in coins.items()}
        with piste.open("w", encoding="utf-8", newline="\n") as h:
            for i in np.flatnonzero(tab["variante"] == variante):
                h.write(json.dumps({"coin": inverse[int(tab["coin"][i])], "minute": int(tab["instant"][i]) // 60_000,
                                    "sens": int(tab["sens"][i]), "net_pb": round(float(tab["net"][i]), 6),
                                    "marche_pb": round(float(tab["mouvement"][i]), 6)}) + "\n")
    verdict = juger(tab, [_numero(j) for j in jours_dec], [_numero(j) for j in jours_conf], protocole)
    return {"comptes": comptes, "marches": {c: len([1 for x in coins if classe_de(x, reduits) == c]) for c in CLASSES},
            "jours_decouverte": jours_dec, "jours_confirmation": jours_conf, "verdict": verdict}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Coût d'un aller-retour posé, file d'attente observée (PAPER).")
    groupe = p.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--preenregistrer", action="store_true")
    groupe.add_argument("--mesurer", action="store_true")
    args = p.parse_args(argv)
    dossier = RACINE / SORTIE
    pre, res = dossier / "PREENREGISTREMENT.json", dossier / "RESULTAT.json"
    table = json.loads((RACINE / TABLE_DES_FRAIS).read_text(encoding="utf-8"))
    if table.get("empreinte_sha256") != PROTOCOLE["table_des_frais_empreinte"]:
        print("[REFUS] la table des frais a changé depuis l'écriture du protocole : rien n'est fait.")
        return 2
    if args.preenregistrer:
        if pre.exists():
            print(f"[REFUS] déjà pré-enregistré : {pre}")
            return 2
        dossier.mkdir(parents=True, exist_ok=True)
        pre.write_text(json.dumps({"protocole": PROTOCOLE, "empreinte": _empreinte(PROTOCOLE),
                                   "code": _empreintes_du_code(), "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                   "paper_read_only": True, "real_execution": False},
                                  ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"pré-enregistré : {pre}")
        return 0
    if res.exists():
        print(f"[REFUS] déjà mesuré une fois : {res}")
        return 2
    gele = json.loads(pre.read_text(encoding="utf-8")) if pre.exists() else {}
    if gele.get("empreinte") != _empreinte(PROTOCOLE) or gele.get("code") != _empreintes_du_code():
        print("[REFUS] pas de pré-enregistrement, ou protocole ou code modifié depuis : rien n'est mesuré.")
        return 2
    try:
        import psutil

        psutil.Process().nice(psutil.IDLE_PRIORITY_CLASS if hasattr(psutil, "IDLE_PRIORITY_CLASS") else 19)
    except (ImportError, OSError):
        pass
    debut = time.time()
    piste = dossier / "ALLERS_RETOURS_POSES_60S.jsonl"
    try:
        bilan = mesurer_tout(RACINE, reduits_de_la_table(table), dire=lambda t: print(t, flush=True), piste=piste)
    except MemoireInsuffisante as e:
        print(f"[ARRÊT] {e} ; rien n'est écrit, la mesure pourra être lancée plus tard.")
        piste.unlink(missing_ok=True)
        return 3
    for classe in CLASSES:
        v = bilan["verdict"].get(classe) or {}
        print(f"{classe} : attente retenue en découverte {v.get('attente_retenue_s')} s")
        for cellule, c in (v.get("confirmation") or {}).items():
            print(f"   {cellule:>12} : posé {c['pose'].get('moyenne_pb')} pb (borne haute {c['pose'].get('borne_haute_pb')}"
                  f", n={c['pose'].get('n')}, part posée {c['part_posee']}) | preneur {c['preneur'].get('moyenne_pb')} "
                  f"pb | sous 2 pb : {c['sous_2pb']} ; sous 5 pb : {c['sous_5pb']}")
    res.write_text(json.dumps({"empreinte": gele["empreinte"], "code": gele["code"], **bilan,
                               "duree_s": round(time.time() - debut), "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                               "paper_read_only": True, "real_execution": False},
                              ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"résultat : {res}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
