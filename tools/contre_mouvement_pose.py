"""CONTRE-MOUVEMENT POSÉ, FILE OBSERVÉE (13/12/2026). PAPER, lecture seule du coffre, aucun ordre.

DEMANDE DE FLORENT, le 12/12/2026 vers 23:50 : « Trouve de meilleures stratégies financières ».

POURQUOI CETTE PISTE (et pas une autre). La loi ``liquidite_passive_contre_un_mouvement`` (``docs/LOIS_MESUREES.md``)
est la seule case positive sur 69 tests des marchés à frais réduits : le dollar passif MOYEN qui s'oppose à un mouvement
d'au moins 20 pb en cinq minutes gagne +5,5 pb [+3,7 ; +7,4] en 30 minutes, sortie au marché et frais compris (13 → 29/11).
C'est une BORNE HAUTE (un petit ordre en fin de file est servi plus souvent quand le prix part contre lui). Sa condition
de réouverture : « un simulateur de cotation continue montrant un net positif ». Ce simulateur existe depuis le 12/12
(``hl_observer.research.file_passive``, déjà employé par ``tools/cout_passif_file_observee.py``). Les idées « même
action chez deux émetteurs » et « hors séance » sont déjà tranchées (1/12, 4/12, 10/12) ; la littérature 2026 (Jia,
Moallemi et al. ; Lau, SSRN 6993978) dit que seuls la fourniture de liquidité et le portage statique durent.

L'ÉPREUVE, ÉCRITE AVANT DE LA FAIRE (``PROTOCOLE``, gelé par ``--preenregistrer`` avec les empreintes du code) :
  * Marchés : ceux de la table des frais mesurée dont le multiplicateur est au plus 0,25 (l'univers de la loi).
  * Données : carnets à 5 niveaux (``book_l2``, ``copy_vault_l2_lane``) et transactions avec le côté du preneur
    (``trades_marche``, ``copy_vault_trades_lane``) du coffre, du 20/11 au 8/12/2026 (les jours de l'épreuve du 12/12).
  * Décision à chaque minute pleine ``t`` : milieu du dernier carnet ≤ t (au plus 60 s d'âge) contre celui ≤ t − 5 min ;
    écart acheteur-vendeur ≤ 3 pb à ``t`` ; au moins 1 000 USD échangés dans la minute d'avant ; mouvement ≥ 20 pb en
    valeur absolue → décision CONTRE le mouvement (achat après une baisse, vente après une hausse). Puis plus aucune
    décision sur ce marché pendant la tenue (30 min) : des trades qui ne se chevauchent pas.
  * Exécution : ``file_passive.aller_retour`` à l'identique du 12/12 — 350 USD, latence 300 ms, ordre posé au meilleur
    prix de son côté, fin de file, avance par les seules transactions, reste au preneur après 60 s ; sortie décidée
    30 min après, posée de la même façon ; frais 1,5 pb posé / 4,5 pb preneur × le multiplicateur du marché. La même
    décision au preneur est calculée pour information (jamais jugée).
  * Jugement : le banc, par la piste libre ``libre:contre_mouvement_pose`` (découverte 60 % des jours, correction pour
    TOUTES les mesures du banc ; confirmation 40 %). Un gel n'est pas une preuve : seuls des jours d'après le prouveraient.
  * Limite écrite d'avance : l'ordre n'est pas recoté chaque seconde (posé une fois, 60 s) ; les annulations devant lui
    ne le font jamais avancer (prudent) ; une partie des jours de découverte recoupe les jours de la loi (13 → 29/11).

    python tools/contre_mouvement_pose.py --preenregistrer
    python tools/contre_mouvement_pose.py --mesurer

Codes : 0 fait ; 2 refusé (déjà fait, protocole ou code modifié, table des frais changée) ; 3 mémoire insuffisante.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import cout_passif_file_observee as cp  # noqa: E402

from hl_observer.research import file_passive as F  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "contre_mouvement_pose"
IDENT_PISTE = "libre:contre_mouvement_pose"
MINUTE_MS = 60_000
PROTOCOLE: dict[str, Any] = {
    "version": 1,
    "loi": "liquidite_passive_contre_un_mouvement (APRES_UN_MOUVEMENT_DE_20_PB, 30 min : borne haute positive)",
    "carnets": {"famille": "book_l2", "source": "copy_vault_l2_lane"},
    "transactions": {"famille": "trades_marche", "source": "copy_vault_trades_lane"},
    "premier_jour": "2026-11-20", "dernier_jour": "2026-12-08",
    "multiplicateur_max": 0.25, "seuil_pb": 20.0, "recul_min": 5, "age_max_decision_ms": 60_000,
    "ecart_max_avant_pb": 3.0, "dollars_min_par_minute": 1_000.0,
    "tenue_s": 1800, "attente_s": 60, "latence_ms": 300, "age_max_ms": 10_000, "taille_usd": 350.0,
    "frais_de_base_pb": {"passif": 1.5, "preneur": 4.5},
    "table_des_frais_empreinte": cp.PROTOCOLE["table_des_frais_empreinte"],
}


# ====================================================================================== décision (pure)
def decisions_du_marche(carnet: F.Carnet, transactions: F.Transactions, debut_ms: int, fin_ms: int,
                        protocole: Mapping[str, Any] = PROTOCOLE) -> list[tuple[int, int, float]]:
    """(instant, sens, mouvement_pb) des décisions d'un marché sur [debut, fin[ : minute pleine, mouvement ≥ seuil sur
    ``recul_min`` minutes, écart ≤ max, assez d'échanges dans la minute d'avant ; sens CONTRE le mouvement ; aucune
    décision pendant la tenue d'une précédente. Rien d'après ``t`` n'entre dans la décision."""
    age = int(protocole["age_max_decision_ms"])
    recul = int(protocole["recul_min"]) * MINUTE_MS
    tenue = int(protocole["tenue_s"]) * 1000
    seuil, ecart_max = float(protocole["seuil_pb"]), float(protocole["ecart_max_avant_pb"])
    minimum = float(protocole["dollars_min_par_minute"])
    sortie: list[tuple[int, int, float]] = []
    libre_a_partir = -1
    premier = -(-int(debut_ms) // MINUTE_MS) * MINUTE_MS
    for t in range(premier, int(fin_ms), MINUTE_MS):
        if t < libre_a_partir:
            continue
        i, j = carnet.indice(t, age), carnet.indice(t - recul, age)
        if i is None or j is None:
            continue
        maintenant, avant = carnet.milieu(i), carnet.milieu(j)
        if not (math.isfinite(maintenant) and math.isfinite(avant)) or maintenant <= 0 or avant <= 0:
            continue
        if not (float(carnet.ask_px[i, 0]) - float(carnet.bid_px[i, 0])) / maintenant * 1e4 <= ecart_max:
            continue
        a = int(np.searchsorted(transactions.t, t - MINUTE_MS, side="left"))
        b = int(np.searchsorted(transactions.t, t, side="left"))
        if float(np.dot(transactions.px[a:b], transactions.sz[a:b])) < minimum:
            continue
        mouvement = (maintenant - avant) / avant * 1e4
        if abs(mouvement) < seuil:
            continue
        sortie.append((t, -1 if mouvement > 0 else 1, mouvement))
        libre_a_partir = t + tenue
    return sortie


# ====================================================================================== lecture du coffre
def lire_fragment(chemin: Path, famille: str, seaux: cp.Seaux, marches: Mapping[str, float]) -> int:
    """Comme ``cout_passif_file_observee.lire_fragment``, sans filtre d'heure (une décision peut tomber à toute minute)
    et pour les seuls marchés de l'univers."""
    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    gardees = 0
    with ouvrir_lecture(chemin, "rt", encoding="utf-8", errors="replace") as flux:
        for ligne in flux:
            instant = cp.instant_de(ligne)
            if instant is None:
                continue
            try:
                d = json.loads(ligne)
            except ValueError:
                continue
            coin = str(d.get("coin") or "")
            if coin not in marches:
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


def univers(table: Mapping[str, Any], protocole: Mapping[str, Any] = PROTOCOLE) -> dict[str, float]:
    return {c: m for c, m in cp.reduits_de_la_table(table).items() if m <= float(protocole["multiplicateur_max"])}


# ====================================================================================== mesure
def mesurer_le_jour(seaux: cp.Seaux, jour: int, marches: Mapping[str, float], lignes: list[dict[str, Any]],
                    comptes: dict[str, int], protocole: Mapping[str, Any] = PROTOCOLE) -> None:
    base = protocole["frais_de_base_pb"]
    regles = {"latence_ms": int(protocole["latence_ms"]), "age_max_ms": int(protocole["age_max_ms"]),
              "taille_usd": float(protocole["taille_usd"]), "tenue_ms": int(protocole["tenue_s"]) * 1000,
              "attente_ms": int(protocole["attente_s"]) * 1000}
    voisins = (jour - 1, jour, jour + 1)
    for coin in sorted(seaux.carnets.get(jour, {})):
        carnet = cp.carnet_de(seaux, coin, voisins)
        transactions, doublons = cp.transactions_de(seaux, coin, voisins, jour_compte=jour)
        comptes["doublons_retires"] += doublons
        if carnet is None:
            continue
        mult = float(marches[coin])
        frais = {"frais_passif_pb": float(base["passif"]) * mult, "frais_preneur_pb": float(base["preneur"]) * mult}
        for t, sens, mouvement in decisions_du_marche(carnet, transactions, jour * cp.JOUR_MS, (jour + 1) * cp.JOUR_MS,
                                                      protocole):
            comptes["decisions"] += 1
            pose = F.aller_retour(carnet, transactions, t, sens, passif=True, **regles, **frais)
            preneur = F.aller_retour(carnet, transactions, t, sens, passif=False, **regles, **frais)
            if pose is None:
                comptes["ecartes_carnet_vieux_ou_court"] += 1
                continue
            lignes.append({"coin": coin, "jour": jour, "t": t, "sens": sens, "mouvement_avant_pb": mouvement,
                           "net_pb": pose.net_pb, "cout_pb": pose.cout_pb, "part_posee": pose.part_passive,
                           "marche_pb": pose.mouvement_pb, "net_preneur_pb": preneur.net_pb if preneur else None})


def resume(lignes: Sequence[Mapping[str, Any]], jours: Sequence[int]) -> dict[str, Any]:
    choisies = [x for x in lignes if x["jour"] in set(jours)]
    if not choisies:
        return {"trades": 0}
    net = np.array([x["net_pb"] for x in choisies])
    preneur = np.array([x["net_preneur_pb"] for x in choisies if x["net_preneur_pb"] is not None])
    return {"trades": len(choisies), "jours": len({x["jour"] for x in choisies}),
            "marches": len({x["coin"] for x in choisies}), "net_pose_moyen_pb": round(float(net.mean()), 3),
            "net_pose_median_pb": round(float(np.median(net)), 3),
            "part_posee_moyenne": round(float(np.mean([x["part_posee"] for x in choisies])), 3),
            "net_preneur_moyen_pb": round(float(preneur.mean()), 3) if preneur.size else None,
            "usd_par_aller_retour_350": round(float(net.mean()) * 350.0 / 1e4, 4)}


def mesurer_tout(racine: Path, marches: Mapping[str, float], *, dire: Callable[[str], None] = print,
                 protocole: Mapping[str, Any] = PROTOCOLE,
                 memoire_libre: Callable[[], float] = cp._memoire_libre_go) -> tuple[list[dict[str, Any]], dict]:
    from hl_observer.datasets.index_local import shards_de_l_index

    jours_dec, jours_conf = cp.jours_du_protocole(protocole)
    numeros = [cp._numero(j) for j in jours_dec + jours_conf]
    premier, dernier = min(numeros), max(numeros)
    fragments = []
    for s in shards_de_l_index(racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"):
        for genre in ("carnets", "transactions"):
            regle = protocole[genre]
            if s.get("famille") != regle["famille"] or regle["source"] not in str(s.get("shard")):
                continue
            jours = {cp._numero(j) for j in s.get("jours") or []}
            if jours and min(jours) <= dernier + 1 and max(jours) >= premier - 1:
                fragments.append((int(s.get("ts_min_ms") or 0), genre, s["shard"], jours))
    fragments.sort()
    besoin = {j: {k for k, f in enumerate(fragments) if (j in f[3] or j + 1 in f[3])} for j in numeros}
    dire(f"{len(fragments)} fragments à lire ; {len(numeros)} jours ; {len(marches)} marchés dans l'univers")
    seaux, lignes, lus = cp.Seaux(), [], set()
    comptes = {"decisions": 0, "ecartes_carnet_vieux_ou_court": 0, "doublons_retires": 0, "lignes_gardees": 0}
    a_mesurer = sorted(numeros)
    for k, (_, genre, shard, _) in enumerate(fragments):
        if memoire_libre() < cp.MEMOIRE_LIBRE_MIN_GO:
            raise cp.MemoireInsuffisante(f"moins de {cp.MEMOIRE_LIBRE_MIN_GO} Go libres : arrêt pour protéger la collecte")
        comptes["lignes_gardees"] += lire_fragment(racine / shard, genre, seaux, marches)
        lus.add(k)
        while a_mesurer and besoin[a_mesurer[0]] <= lus:
            jour = a_mesurer.pop(0)
            mesurer_le_jour(seaux, jour, marches, lignes, comptes, protocole)
            seaux.oublier_avant(jour)
            dire(f"   jour {np.datetime64(int(jour), 'D')} mesuré ({k + 1}/{len(fragments)} fragments ; "
                 f"{comptes['decisions']} décisions ; {memoire_libre():.1f} Go libres)")
    for jour in a_mesurer:
        mesurer_le_jour(seaux, jour, marches, lignes, comptes, protocole)
    bilan = {"comptes": comptes, "jours_decouverte": jours_dec, "jours_confirmation": jours_conf,
             "decouverte": resume(lignes, [cp._numero(j) for j in jours_dec]),
             "confirmation": resume(lignes, [cp._numero(j) for j in jours_conf])}
    return lignes, bilan


# ====================================================================================== conduite
def _empreinte(objet: Any) -> str:
    return hashlib.sha256(json.dumps(objet, sort_keys=True).encode("utf-8")).hexdigest()


def _empreintes_du_code() -> dict[str, str]:
    return {nom: hashlib.sha256(chemin.read_bytes()).hexdigest()
            for nom, chemin in (("outil", Path(__file__).resolve()), ("simulateur", Path(F.__file__).resolve()),
                                ("chargeurs", Path(cp.__file__).resolve()))}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Contre-mouvement posé, file d'attente observée (PAPER).")
    groupe = p.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--preenregistrer", action="store_true")
    groupe.add_argument("--mesurer", action="store_true")
    args = p.parse_args(argv)
    dossier = RACINE / SORTIE
    pre, res = dossier / "PREENREGISTREMENT.json", dossier / "RESULTAT.json"
    table = json.loads((RACINE / cp.TABLE_DES_FRAIS).read_text(encoding="utf-8"))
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
    try:
        lignes, bilan = mesurer_tout(RACINE, univers(table), dire=lambda t: print(t, flush=True))
    except cp.MemoireInsuffisante as e:
        print(f"[ARRÊT] {e} ; rien n'est écrit, la mesure pourra être lancée plus tard.")
        return 3
    piste = dossier / "CONTRE_MOUVEMENT_POSE_TRADES.jsonl"
    with piste.open("w", encoding="utf-8", newline="\n") as h:
        for x in lignes:
            h.write(json.dumps({"coin": x["coin"], "minute": int(x["t"]) // MINUTE_MS, "sens": int(x["sens"]),
                                "net_pb": round(float(x["net_pb"]), 6), "marche_pb": round(float(x["marche_pb"]), 6)})
                    + "\n")
    for nom in ("decouverte", "confirmation"):
        print(f"{nom} : {bilan[nom]}")
    res.write_text(json.dumps({"empreinte": gele["empreinte"], "code": gele["code"], **bilan, "trades": str(piste),
                               "duree_s": round(time.time() - debut), "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                               "paper_read_only": True, "real_execution": False},
                              ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"résultat : {res} ; trades pour le banc : {piste}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
