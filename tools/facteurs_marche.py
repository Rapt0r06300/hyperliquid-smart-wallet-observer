r"""Facteurs de marche -- l'outil (28/11/2026). PAPER, lecture seule du coffre certifie, HORS famille CopyVault.

Etapes, dans cet ordre et jamais autrement :
  --couverture   compte les bougies, les coins eligibles et le funding ; AUCUN rendement n'est lu ;
  --geler        ecrit le protocole (univers, couts, grille, dates TRAIN / VALIDATION / OOS) avant toute mesure ;
  --campagne     mesure les 56 cellules sur TRAIN + VALIDATION seulement (le panel est BORNE a la date du verrou) ;
  --oos          le regard unique sur l'OOS, pour l'elu de la campagne seulement, journalise.
Rien n'est branche au moteur ; aucun ordre, aucune cle, aucun reseau.
"""
from __future__ import annotations

import argparse
import array
import datetime as dt
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from hl_observer.datasets.flux_compresse import ouvrir_lecture

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402
from hl_observer.backtesting import facteurs_marche_modeles as M  # noqa: E402

RAPPORTS = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche"
CACHE_DIR = Path("runtime") / "research_lab" / "data" / "decouverte_cache"
LIMITES = [
    "SURVIVANT : seuls les coins encore listes ont des bougies (flatte le retour a la moyenne, penalise le momentum)",
    "bougies et funding de backfill REST Hyperliquid, non enregistres en direct par Alina",
    "demi-ecart par defaut (8 bps) pour toutes les dates : prudent, non mesure avant novembre 2026",
    "le portage (carry_*) a deja ete regarde par l'etude portage_couvert du 26/11 : pas vierge",
    "poids non reequilibres entre deux rotations ; execution a la cloture t + 1 (un jour de retard)",
    "HORS famille CopyVault : recherche PAPER, jamais branchee au moteur ni au planificateur",
]


def _jour(j: int) -> str:
    return (dt.datetime(1970, 1, 1) + dt.timedelta(days=int(j))).strftime("%Y-%m-%d")


def _shards(root: Path, famille: str, motif: str) -> list[dict[str, Any]]:
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    return sorted((s for s in index.get("shards", []) if s.get("famille") == famille and motif in s["shard"]
                   and "externe" not in s["shard"]), key=lambda s: s["shard"])


def _lignes(root: Path, shards: list[dict[str, Any]]):
    for s in shards:
        with ouvrir_lecture(root / s["shard"], "rt", encoding="utf-8") as h:
            for ligne in h:
                if ligne.strip():
                    yield json.loads(ligne)


def bougies_1j(root: Path):
    for r in _lignes(root, _shards(root, "candle", "candles_1d")):
        if r.get("interval") == "1d" and "IRONFLOW" not in str(r.get("source") or "").upper():
            yield r


def funding(root: Path) -> dict[str, Any]:
    """Funding horaire -> journalier, en colonnes compactes ; cache derive, cle = contenu des shards."""
    shards = _shards(root, "funding_history", "funding_1h")
    cle = hashlib.sha256(json.dumps([s["sha256"] for s in shards]).encode()).hexdigest()[:24]
    cache = root / CACHE_DIR / f"facteurs-funding-v1-{cle}.npz"
    if cache.is_file():
        z = np.load(cache, allow_pickle=False)
        return {"jour0": int(z["jour0"]), "coins": [str(c) for c in z["coins"]], "somme": z["somme"],
                "heures": z["heures"]}
    par_coin: dict[str, tuple[array.array, array.array]] = {}
    for r in _lignes(root, shards):
        coin, ts, taux = r.get("coin"), r.get("ts_ms"), r.get("funding")
        if (r.get("interval") != "1h" or not isinstance(coin, str) or isinstance(ts, bool)
                or not isinstance(ts, (int, float)) or isinstance(taux, bool) or not isinstance(taux, (int, float, str))):
            continue
        try:
            valeur = float(taux)
        except ValueError:
            continue
        colonnes = par_coin.setdefault(coin, (array.array("q"), array.array("d")))
        colonnes[0].append(int(ts))
        colonnes[1].append(valeur)
    f = F.funding_par_jour({c: (np.frombuffer(a, dtype=np.int64), np.frombuffer(b, dtype=np.float64))
                            for c, (a, b) in par_coin.items()})
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cache, jour0=np.int64(f["jour0"]), coins=np.array(f["coins"]), somme=f["somme"],
                        heures=f["heures"])
    return f


def charger_panel(root: Path, protocole: F.Protocole, *, jusqu_a: int | None) -> F.Panel:
    """``jusqu_a`` est OBLIGATOIRE : seule l'etape --oos (apres controle) ou --couverture (comptes seuls) passe None."""
    panel = F.construire_panel(bougies_1j(root), funding(root), protocole=protocole)
    return panel if jusqu_a is None else F.borner(panel, jusqu_a)


def _ecrire(chemin: Path, objet: Any) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(chemin.suffix + ".tmp")
    tmp.write_text(json.dumps(objet, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(chemin)


def couverture(root: Path, protocole: F.Protocole) -> dict[str, Any]:
    panel = charger_panel(root, protocole, jusqu_a=None)
    eligible = F.univers(panel, protocole)                 # volumes, anciennete, funding : aucun rendement
    par_jour = eligible.sum(axis=1)
    mesurables = panel.jours[par_jour >= 4 * protocole.par_jambe]
    fini = np.isfinite(panel.close)
    premier = np.array([int(panel.jours[np.argmax(fini[:, i])]) if fini[:, i].any() else -1
                        for i in range(len(panel.coins))])
    annees: dict[str, int] = {}
    for j in premier:
        annees[_jour(j)[:4]] = annees.get(_jour(j)[:4], 0) + 1
    f_ok = np.isfinite(panel.funding)
    premier_funding = [int(panel.jours[np.argmax(f_ok[:, i])]) for i in range(len(panel.coins)) if f_ok[:, i].any()]
    anciens = sorted(((int(premier[i]), panel.coins[i]) for i in range(len(panel.coins))))[:25]
    avant_funding = int((fini & ~f_ok).sum())
    par_an: dict[str, dict[str, float]] = {}
    for j, n in zip(panel.jours, par_jour):
        a = par_an.setdefault(_jour(j)[:4], {"jours": 0, "jours_mesurables": 0, "eligibles_somme": 0})
        a["jours"] += 1
        a["jours_mesurables"] += int(n >= 4 * protocole.par_jambe)
        a["eligibles_somme"] += int(n)
    for a in par_an.values():
        a["eligibles_moyenne"] = round(a.pop("eligibles_somme") / max(a["jours"], 1), 1)
    coupes = F.decouper(mesurables, protocole) if mesurables.size >= 40 else None
    return {"schema": F.SCHEMA, "protocole": protocole.as_dict(), "empreinte": protocole.empreinte(),
            "rejets": panel.rejets, "coins": len(panel.coins), "jours": int(panel.jours.size),
            "periode": [_jour(panel.jours[0]), _jour(panel.jours[-1])],
            "premiere_bougie_par_annee": dict(sorted(annees.items())),
            "plus_anciens_coins": [[_jour(j), c] for j, c in anciens],
            "coins_avec_funding": len(premier_funding),
            "premier_funding": _jour(min(premier_funding)) if premier_funding else None,
            "bougies_sans_funding_mesurable": avant_funding,
            "par_annee": par_an, "jours_mesurables": int(mesurables.size),
            "premier_jour_mesurable": _jour(mesurables[0]) if mesurables.size else None,
            "coupes": coupes, "coupes_dates": {k: _jour(v) for k, v in coupes.items()} if coupes else None,
            "rendements_lus": False}


def _suffixe(vague: int) -> str:
    return "" if vague == 1 else f"_V{vague}"


def geler(root: Path, protocole: F.Protocole, c: dict[str, Any], vague: int = 1) -> dict[str, Any]:
    chemin = root / RAPPORTS / f"PROTOCOLE_GELE{_suffixe(vague)}.json"
    if chemin.is_file():
        raise SystemExit(f"protocole deja gele ({chemin}) : il ne se reecrit pas")
    if not c.get("coupes"):
        raise SystemExit("trop peu de jours mesurables : rien a geler")
    cellules = F.generer_cellules(protocole)
    empreinte = protocole.empreinte()
    coupes, coupes_dates = c["coupes"], c["coupes_dates"]
    if vague >= 2:                                         # LE VERROU NE BOUGE PAS : dates du PREMIER gel, jamais
        premier = json.loads((root / RAPPORTS / "PROTOCOLE_GELE.json").read_text(encoding="utf-8"))   # recalculees
        coupes, coupes_dates = premier["coupes"], premier["coupes_dates"]
    if 2 <= vague <= 6:                                    # memes dates, memes couts ; 4 cellules de modeles en plus
        for nom, reb in M.CELLULES_MODELES:
            brut = json.dumps({"s": nom, "d": 1, "r": reb, "p": protocole.empreinte(), "g": M.REGLAGES}, sort_keys=True)
            cellules.append({"id": hashlib.sha256(brut.encode()).hexdigest()[:16], "signal": nom, "sens": 1,
                             "rebalancement": int(reb)})
    if 4 <= vague <= 6:                                    # signaux PREDICTIFS de la vague 3, dans le sens de leur IC
        pred = json.loads((root / RAPPORTS / "PREDICTIBILITE.json").read_text(encoding="utf-8"))
        sens_ic: dict[str, int] = {}
        for x in pred["resultats"]:
            if x["predictif"]:
                sens_ic[x["signal"]] = 1 if x["ic_moyen"] > 0 else -1
        for nom in sorted(sens_ic):
            for reb in protocole.rebalancements:
                for option in ({"tampon": 15}, {"equilibre_beta": True}):
                    brut = json.dumps({"s": nom, "d": sens_ic[nom], "r": reb, "p": protocole.empreinte(), **option},
                                      sort_keys=True)
                    cellules.append({"id": hashlib.sha256(brut.encode()).hexdigest()[:16], "signal": nom,
                                     "sens": sens_ic[nom], "rebalancement": int(reb), **option})
    if vague >= 5:                                         # composite « calme et fort », declare avant la vague 4
        for reb in protocole.rebalancements:
            for option in (({},) if vague in (7, 8) else ({}, {"equilibre_beta": True})):
                brut = json.dumps({"s": "calme_fort", "d": 1, "r": reb, "p": protocole.empreinte(), **option},
                                  sort_keys=True)
                cellules.append({"id": hashlib.sha256(brut.encode()).hexdigest()[:16], "signal": "calme_fort",
                                 "sens": 1, "rebalancement": int(reb), **option})
    demi_ecarts = None
    if vague in (6, 7, 8):                                 # cout par coin MESURE sur les carnets
        demi_ecarts = json.loads((root / RAPPORTS / "DEMI_ECARTS_MESURES.json").read_text(encoding="utf-8"))
        suffixe_id = "|couts_mesures" + ("|large" if vague in (7, 8) else "")
        cellules = [{**c, "id_origine": c["id"], "couts": "mesures", **({"large": True} if vague in (7, 8) else {}),
                     "id": hashlib.sha256((c["id"] + suffixe_id).encode()).hexdigest()[:16]} for c in cellules]
    if vague == 8:                                         # signaux PREDICTIFS, portefeuille large neutre au marche
        pred = json.loads((root / RAPPORTS / "PREDICTIBILITE.json").read_text(encoding="utf-8"))
        sens_pred = {x["signal"]: (1 if x["ic_moyen"] > 0 else -1) for x in pred["resultats"] if x["predictif"]}
        for nom in sorted(sens_pred):
            for reb in protocole.rebalancements:
                brut = json.dumps({"s": nom, "d": sens_pred[nom], "r": reb, "p": protocole.empreinte(),
                                   "large": True, "neutre": True}, sort_keys=True)
                cellules.append({"id": hashlib.sha256(brut.encode()).hexdigest()[:16], "signal": nom,
                                 "sens": sens_pred[nom], "rebalancement": int(reb), "large": True,
                                 "equilibre_beta": True, "couts": "mesures"})
    if vague >= 2:
        empreinte = hashlib.sha256(json.dumps([protocole.empreinte(), M.REGLAGES, M.CELLULES_MODELES, vague,
                                               [c["id"] for c in cellules]], sort_keys=True).encode()).hexdigest()[:24]
    gel = {"schema": F.SCHEMA, "famille": F.FAMILLE, "gele_a_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
           "vague": vague, "reglages_modeles": M.REGLAGES if vague >= 2 else None,
           "demi_ecarts_bps": demi_ecarts["demi_ecart_bps"] if demi_ecarts else None,
           "portefeuille": "LARGE : tous les coins classes, poids au rang (inference)" if vague in (7, 8) else "10 positions",
           "modele_de_cout": ("par coin : taker 4,5 + demi-ecart mesure (8 si absent) + glissement 1 bps"
                              if demi_ecarts else "uniforme : 13,5 bps par cote"),
           "empreinte_protocole": protocole.empreinte(),
           "protocole": protocole.as_dict(), "empreinte": empreinte, "garde_fous": F.GARDE_FOUS,
           "coupes": coupes, "coupes_dates": coupes_dates, "signaux": list(F.SIGNAUX),
           "cellules": cellules, "n_cellules": len(cellules),
           "regle_elu": "meilleur Sharpe TRAIN parmi les cellules de Sharpe > 0 en TRAIN et en VALIDATION ; un seul "
                        "elu ; un seul regard OOS ; preuve si moyenne OOS > 0 et p unilateral (bootstrap par blocs) "
                        "<= 5 %",
           "limites": LIMITES, "couverture": {k: c[k] for k in ("coins", "jours_mesurables", "par_annee", "rejets")},
           "paper_read_only": True, "real_execution": False}
    _ecrire(chemin, gel)
    return gel


def cout_par_coin(gel: dict[str, Any], coins: tuple[str, ...], protocole: F.Protocole) -> np.ndarray | None:
    """Cout par cote de chaque coin quand le gel porte des demi-ecarts MESURES ; None = cout uniforme du protocole."""
    mesures = gel.get("demi_ecarts_bps")
    if not mesures:
        return None
    return np.array([(protocole.frais_taker_bps + float(mesures.get(c, protocole.demi_ecart_bps))
                      + protocole.glissement_bps) / 1e4 for c in coins])


def campagne(root: Path, protocole: F.Protocole, gel: dict[str, Any], *, tirages: int, ecrire: bool) -> dict[str, Any]:
    suffixe = _suffixe(int(gel.get("vague", 1)))
    attendues = [c["id"] for c in F.generer_cellules(protocole)]
    if (gel.get("empreinte_protocole", gel["empreinte"]) != protocole.empreinte()
            or [c.get("id_origine", c["id"]) for c in gel["cellules"]][:len(attendues)] != attendues):
        raise SystemExit("le protocole du code ne correspond plus au protocole gele : rien n'est mesure")
    coupes = gel["coupes"]
    panel = charger_panel(root, protocole, jusqu_a=coupes["fin_valid"])          # LE VERROU : rien apres la validation
    assert int(panel.jours.max()) <= coupes["fin_valid"]
    cellules = gel["cellules"]
    if ecrire:                                                                    # pre-enregistrement AVANT la mesure
        with (root / RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "PRE_ENREGISTREMENT", "ts": time.time(), "empreinte": gel["empreinte"],
                                "cellules": [c["id"] for c in cellules]}) + chr(10))
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    if any(c["signal"] in M.MODELES for c in cellules):
        scores = {**scores, **M.scores_modeles(panel, eligible, scores)}
    r = F.rendements(panel)
    beta = F.beta_marche(panel, eligible) if any(c.get("equilibre_beta") for c in cellules) else None
    couts = cout_par_coin(gel, panel.coins, protocole)
    details, nets = {}, {}
    for c in cellules:
        s = F.simuler(panel, r, eligible, scores[c["signal"]], sens=c["sens"], rebalancement=c["rebalancement"],
                      protocole=protocole, tampon=c.get("tampon"), beta=beta if c.get("equilibre_beta") else None,
                      cout_par_coin=couts, large=bool(c.get("large")))
        nets[c["id"]] = s["net"]
        ok = np.isfinite(s["net"])
        details[c["id"]] = {"brut_bps": float(np.nanmean(s["brut"][ok]) * 1e4) if ok.any() else None,
                            "cout_bps": float(np.nanmean(s["cout"][ok]) * 1e4) if ok.any() else None,
                            "funding_bps": float(np.nanmean(s["funding"][ok]) * 1e4) if ok.any() else None,
                            "rotation_moyenne": float(np.nanmean(s["rotation"][ok])) if ok.any() else None,
                            "jours_non_mesurables": int((~ok & (panel.jours >= coupes["debut"])).sum())}
    t = time.time()
    nul = F.placebo_max(panel, r, eligible, scores, cellules, coupes, protocole, tirages=tirages, beta=beta,
                        cout_par_coin=couts)
    verdict = F.juger(nets, cellules, panel.jours, coupes, protocole, placebo=nul)
    for x in verdict["resultats"]:
        x.update(details[x["id"]])
    verdict.update({"empreinte": gel["empreinte"], "coupes": coupes,
                    "modele_de_cout": gel.get("modele_de_cout", "uniforme : 13,5 bps par cote"), "coupes_dates": gel["coupes_dates"],
                    "placebo": {"tirages": int(nul.size), "max_median": float(np.median(nul)) if nul.size else None,
                                "max_q95": float(np.quantile(nul, 0.95)) if nul.size else None,
                                "secondes": round(time.time() - t)},
                    "dernier_jour_lu": _jour(int(panel.jours.max())), "limites": LIMITES,
                    "paper_read_only": True, "real_execution": False})
    if ecrire:
        _ecrire(root / RAPPORTS / f"CAMPAGNE{suffixe}.json", verdict)
        _ecrire(root / RAPPORTS / f"ELU{suffixe}.json", {"elu_oos": verdict["elu_oos"], "empreinte": gel["empreinte"],
                                               "choisi_sans_voir_l_oos": True, "ts": time.time()})
        with (root / RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "CAMPAGNE", "ts": time.time(), "empreinte": gel["empreinte"],
                                "candidats": verdict["candidats"], "elu_oos": verdict["elu_oos"]}) + chr(10))
    return verdict


NOMS = {"ret_1": "rendement 1 j", "ret_3": "rendement 3 j", "ret_7": "rendement 7 j", "ret_14": "rendement 14 j",
        "ret_30": "rendement 30 j", "ret_60": "rendement 60 j", "vol_30": "volatilite 30 j", "carry_1": "funding du jour",
        "carry_7": "funding 7 j", "volume_surprise": "surprise de volume", "max_30": "plus forte hausse 30 j",
        "proche_haut_60": "proximite du plus haut 60 j", "resid_7": "residu au marche 7 j",
        "resid_30": "residu au marche 30 j", "ridge_h7": "MODELE ridge (cible 7 j)",
        "ridge_h1": "MODELE ridge (cible 1 j)", "acp_ou": "MODELE arbitrage statistique ACP",
        "calme_fort": "COMPOSITE calme et fort"}


def _f(x: Any, nd: int = 1) -> str:
    return "n/a" if x is None or (isinstance(x, float) and x != x) else f"{x:+.{nd}f}"


def rendre_rapport(v: dict[str, Any], oos_resultat: dict[str, Any] | None = None) -> str:
    """Rapport lisible de la campagne (TRAIN + VALIDATION) ; l'OOS n'y figure que s'il a ete ouvert."""
    res = sorted(v["resultats"], key=lambda r: -(r["selection"].get("sharpe_jour") or -9.0)
                 if r["selection"].get("sharpe_jour") == r["selection"].get("sharpe_jour") else 9.0)
    par_id = {r["id"]: r for r in v["resultats"]}
    elu = par_id.get(v.get("elu_oos") or "")
    positifs = [r for r in v["resultats"] if (r["train"].get("moyenne_bps") or -1) > 0
                and (r["valid"].get("moyenne_bps") or -1) > 0]
    lignes = [
        "# Facteurs de marche -- campagne (PAPER, hors famille CopyVault)", "",
        f"- Verdict : **{'CANDIDAT(S) : ' + str(len(v['candidats'])) if v['candidats'] else 'MORE_DATA'}** -- "
        f"{len(v['candidats'])} candidat(s) sur {v['n_essais']} cellules pre-enregistrees ; "
        f"{len(positifs)} cellule(s) positives a la fois en TRAIN et en VALIDATION.",
        f"- Periodes : TRAIN {v['coupes_dates']['debut']} -> {v['coupes_dates']['fin_train']} ({v['jours_train']} j), "
        f"VALIDATION -> {v['coupes_dates']['fin_valid']} ({v['jours_valid']} j) ; dernier jour lu : "
        f"{v['dernier_jour_lu']} ; OOS verrouille jusqu'au {v['coupes_dates']['fin']}.",
        f"- Placebo ({v['placebo']['tirages']} tirages) : le MEILLEUR Sharpe obtenu par hasard vaut "
        f"{_f(v['placebo']['max_median'], 3)} par jour en mediane, {_f(v['placebo']['max_q95'], 3)} au 95e centile.",
        f"- PBO par frequence : {json.dumps({k: x['pbo'] for k, x in v['pbo'].items()})}.",
        (f"- PUISSANCE : pour sortir du hasard il faut un Sharpe annualise d'au moins "
         f"{_f((v['placebo']['max_q95'] or float('nan')) * 365 ** 0.5, 2)} (95e centile du meilleur hasard) ; la meilleure "
         f"cellule est a {_f(max((r['selection'].get('sharpe_jour') or float('-inf')) for r in v['resultats']) * 365 ** 0.5, 2)}."),
        "- Portefeuille : 5 longs + 5 courts de 10 USDC sur 100, levier 1 ; execution a la cloture du lendemain ; "
        f"cout {v.get('modele_de_cout', 'uniforme : 13,5 bps par cote')} ; funding porte.", ""]
    if elu:
        lignes += ["## L'elu pour le regard unique hors echantillon", "",
                   f"`{elu['id']}` : {NOMS[elu['signal']]}{' [tampon]' if elu.get('tampon') else ''}"
                   f"{' [equilibre beta]' if elu.get('equilibre_beta') else ''}, sens {'haut = long' if elu['sens'] > 0 else 'bas = long'}, "
                   f"rotation tous les {elu['rebalancement']} j -- TRAIN {_f(elu['train'].get('moyenne_bps'))} bps/j, "
                   f"VALIDATION {_f(elu['valid'].get('moyenne_bps'))} bps/j, DSR {elu['dsr']}, "
                   f"p placebo {elu['p_max_placebo']}.", ""]
    else:
        lignes += ["## Aucun elu", "", "Aucune cellule n'est positive a la fois en TRAIN et en VALIDATION : l'OOS "
                   "reste ferme et intact.", ""]
    if oos_resultat:
        o = oos_resultat["oos"]
        lignes += ["## Hors echantillon (regard unique)", "",
                   f"- Periode {oos_resultat['periode_oos'][0]} -> {oos_resultat['periode_oos'][1]} : "
                   f"{o.get('n_jours')} jours, net {_f(o.get('moyenne_bps'))} bps/j, Sharpe "
                   f"{_f((o.get('sharpe_jour') or float('nan')) * 365 ** 0.5, 2)} annualise, IC95 {o.get('ic95')}, "
                   f"p unilateral {o.get('p_un_cote')} -> **{'TIENT HORS ECHANTILLON : passe en suivi PAPER (pas une preuve finale)' if o.get('prouve') else 'NE TIENT PAS hors echantillon'}**.", ""]
    lignes += [f"## Les {v['n_essais']} cellules (triees par Sharpe de selection ; jamais une preuve)", "",
               "| signal | sens | rot. | jours | brut | cout | funding | net bps/j | Sharpe an. | TRAIN | VALID | DSR | "
               "p placebo | statut |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for r in res:
        s = r["selection"]
        statut = "CANDIDAT" if r["candidat"] else ("ELU OOS" if elu and r["id"] == elu["id"] else "")
        lignes.append(
            f"| {NOMS[r['signal']]}{' [tampon]' if r.get('tampon') else ''}"
            f"{' [equilibre beta]' if r.get('equilibre_beta') else ''}{' [large]' if r.get('large') else ''} | "
            f"{'haut' if r['sens'] > 0 else 'bas'} | {r['rebalancement']} j | "
            f"{s.get('n_jours', 0)} | {_f(r.get('brut_bps'))} | {_f(-(r.get('cout_bps') or 0.0))} | "
            f"{_f(-(r.get('funding_bps') or 0.0))} | {_f(s.get('moyenne_bps'))} | "
            f"{_f((s.get('sharpe_jour') or float('nan')) * 365 ** 0.5, 2)} | {_f(r['train'].get('moyenne_bps'))} | "
            f"{_f(r['valid'].get('moyenne_bps'))} | {r['dsr']} | {r['p_max_placebo']} | {statut} |")
    lignes += ["", "## Limites declarees", ""] + [f"- {x}" for x in v["limites"]]
    return chr(10).join(lignes) + chr(10)


def oos(root: Path, protocole: F.Protocole, gel: dict[str, Any]) -> dict[str, Any]:
    suffixe = _suffixe(int(gel.get("vague", 1)))
    elu_path, regards = root / RAPPORTS / f"ELU{suffixe}.json", root / RAPPORTS / "REGARDS_OOS.ndjson"
    if not elu_path.is_file():
        raise SystemExit("aucun elu : la campagne d'abord")
    elu = json.loads(elu_path.read_text(encoding="utf-8"))
    if elu["empreinte"] != gel["empreinte"] or gel.get("empreinte_protocole", gel["empreinte"]) != protocole.empreinte():
        raise SystemExit("elu, gel et code ne correspondent pas : l'OOS reste ferme")
    if regards.is_file() and regards.read_text(encoding="utf-8").strip():
        raise SystemExit("l'OOS a deja ete regarde une fois : il ne se rouvre pas")
    if not elu.get("elu_oos"):
        raise SystemExit("la campagne n'a designe aucun elu : l'OOS reste ferme et intact")
    cellule = next(c for c in gel["cellules"] if c["id"] == elu["elu_oos"])
    with regards.open("a", encoding="utf-8") as h:                                # journalise AVANT de regarder
        h.write(json.dumps({"ts": time.time(), "elu": elu["elu_oos"], "empreinte": gel["empreinte"]}) + chr(10))
    panel = charger_panel(root, protocole, jusqu_a=None)
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    if cellule["signal"] in M.MODELES:
        scores = M.scores_modeles(panel, eligible, scores)
    s = F.simuler(panel, F.rendements(panel), eligible, scores[cellule["signal"]],
                  sens=cellule["sens"], rebalancement=cellule["rebalancement"], protocole=protocole,
                  tampon=cellule.get("tampon"),
                  beta=F.beta_marche(panel, eligible) if cellule.get("equilibre_beta") else None,
                  cout_par_coin=cout_par_coin(gel, panel.coins, protocole), large=bool(cellule.get("large")))
    resultat = {"cellule": cellule, "oos": F.evaluer_oos(s["net"], panel.jours, gel["coupes"], protocole),
                "periode_oos": [_jour(gel["coupes"]["fin_valid"] + 1), _jour(int(panel.jours.max()))],
                "empreinte": gel["empreinte"], "paper_read_only": True, "real_execution": False}
    _ecrire(root / RAPPORTS / f"OOS{suffixe}.json", resultat)
    return resultat


def predictibilite(root: Path, protocole: F.Protocole, gel1: dict[str, Any], *, tirages: int,
                   ecrire: bool) -> dict[str, Any]:
    """Vague 3 : le signal PREDIT-il les rendements (IC de rang sur tous les coins eligibles) ? TRAIN + VALIDATION
    seulement ; son protocole est gele ici, avant la mesure, s'il ne l'est pas deja."""
    if gel1["empreinte"] != protocole.empreinte():
        raise SystemExit("le protocole du code ne correspond plus au protocole gele : rien n'est mesure")
    coupes, cellules = gel1["coupes"], F.generer_cellules_ic(protocole)
    chemin_gel = root / RAPPORTS / "PROTOCOLE_GELE_V3.json"
    if ecrire and not chemin_gel.is_file():
        _ecrire(chemin_gel, {
            "schema": F.SCHEMA, "famille": F.FAMILLE, "vague": 3, "gele_a_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "empreinte_protocole": protocole.empreinte(), "coupes": coupes, "coupes_dates": gel1["coupes_dates"],
            "cellules": cellules, "n_cellules": len(cellules), "horizons_jours": list(F.HORIZONS_IC),
            "statistique": "IC de rang (Spearman) journalier entre le score a la cloture t et le rendement de la "
                           "cloture t+1 a la cloture t+1+h, parmi les coins eligibles (>= 20) ; moyenne testee par "
                           "bootstrap par blocs (bloc = max(5, 2h+1) jours), test bilateral",
            "regle": "PREDICTIF si |t| depasse 95 % des maxima placebo (permutation des coins, toutes cellules), "
                     "Benjamini-Hochberg 10 %, et meme signe d'IC en TRAIN et en VALIDATION",
            "portee": "dit si l'information existe, PAS qu'une strategie gagne apres couts ; l'OOS n'est pas lu",
            "limites": LIMITES, "paper_read_only": True, "real_execution": False})
    panel = charger_panel(root, protocole, jusqu_a=coupes["fin_valid"])          # LE VERROU
    assert int(panel.jours.max()) <= coupes["fin_valid"]
    if ecrire:
        with (root / RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "PRE_ENREGISTREMENT_IC", "ts": time.time(),
                                "cellules": [c["id"] for c in cellules]}) + chr(10))
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    ics = {c["id"]: F.ic_journalier(panel, eligible, scores[c["signal"]], horizon=c["horizon"],
                                    decalage=protocole.decalage_execution_jours) for c in cellules}
    t0 = time.time()
    nul = F.placebo_ic_max(panel, eligible, scores, cellules, coupes, protocole, tirages=tirages)
    verdict = F.juger_ic(ics, cellules, panel.jours, coupes, protocole, placebo=nul)
    verdict.update({"coupes_dates": gel1["coupes_dates"], "dernier_jour_lu": _jour(int(panel.jours.max())),
                    "placebo": {"tirages": int(nul.size), "t_max_median": float(np.median(nul)),
                                "t_max_q95": float(np.quantile(nul, 0.95)), "secondes": round(time.time() - t0)},
                    "paper_read_only": True, "real_execution": False})
    if ecrire:
        _ecrire(root / RAPPORTS / "PREDICTIBILITE.json", verdict)
        lignes = ["# Facteurs de marche -- predictibilite (IC de rang ; PAPER, hors famille CopyVault)", "",
                  f"- {len(verdict['predictifs'])} signal(aux) PREDICTIF(S) sur {verdict['n_essais']} tests ; periode "
                  f"{gel1['coupes_dates']['debut']} -> {verdict['dernier_jour_lu']} ; OOS non lu.",
                  f"- Placebo ({nul.size} tirages) : le plus grand |t| du hasard vaut {np.median(nul):.2f} en mediane, "
                  f"{np.quantile(nul, 0.95):.2f} au 95e centile.", "",
                  "| signal | horizon | jours | IC moyen | t | IC TRAIN | IC VALID | p placebo | statut |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|---|"]
        for r in sorted(verdict["resultats"], key=lambda r: -abs(r["t"]) if r["t"] == r["t"] else 0.0):
            lignes.append(f"| {NOMS[r['signal']]} | {r['horizon']} j | {r['n_jours']} | {_f(r['ic_moyen'], 4)} | "
                          f"{_f(r['t'], 2)} | {_f(r['ic_train'], 4)} | {_f(r['ic_valid'], 4)} | {r['p_max_placebo']} | "
                          f"{'PREDICTIF' if r['predictif'] else ''} |")
        (root / RAPPORTS / "RAPPORT_PREDICTIBILITE.md").write_text(chr(10).join(lignes) + chr(10), encoding="utf-8")
        with (root / RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "PREDICTIBILITE", "ts": time.time(),
                                "predictifs": verdict["predictifs"]}) + chr(10))
    return verdict


def panier(root: Path, protocole: F.Protocole, gel: dict[str, Any], *, tirages: int, ecrire: bool) -> dict[str, Any]:
    """Panier des cellules positives en TRAIN et en VALIDATION, juge par un placebo de la PROCEDURE entiere."""
    if gel.get("empreinte_protocole", gel["empreinte"]) != protocole.empreinte():
        raise SystemExit("le protocole du code ne correspond plus au protocole gele : rien n'est mesure")
    coupes, cellules = gel["coupes"], gel["cellules"]
    panel = charger_panel(root, protocole, jusqu_a=coupes["fin_valid"])          # LE VERROU
    assert int(panel.jours.max()) <= coupes["fin_valid"]
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    if any(c["signal"] in M.MODELES for c in cellules):
        scores = {**scores, **M.scores_modeles(panel, eligible, scores)}
    r = F.rendements(panel)
    beta = F.beta_marche(panel, eligible) if any(c.get("equilibre_beta") for c in cellules) else None
    couts = cout_par_coin(gel, panel.coins, protocole)
    nets = {c["id"]: F.simuler(panel, r, eligible, scores[c["signal"]], sens=c["sens"],
                               rebalancement=c["rebalancement"], protocole=protocole, tampon=c.get("tampon"),
                               beta=beta if c.get("equilibre_beta") else None, cout_par_coin=couts,
                               large=bool(c.get("large")))["net"] for c in cellules}
    serie, retenus = F.panier(nets, cellules, panel.jours, coupes)
    vrai = F.sharpe_de_selection(serie, panel.jours, coupes)
    t0 = time.time()
    nul = F.placebo_panier(panel, r, eligible, scores, cellules, coupes, protocole, tirages=tirages, beta=beta,
                           cout_par_coin=couts)
    train = (panel.jours >= coupes["debut"]) & (panel.jours <= coupes["fin_train"]) & np.isfinite(serie)
    valid = (panel.jours > coupes["fin_train"]) & (panel.jours <= coupes["fin_valid"]) & np.isfinite(serie)
    par_id = {c["id"]: c for c in cellules}
    resultat = {
        "vague": gel.get("vague", 1), "empreinte": gel["empreinte"], "dernier_jour_lu": _jour(int(panel.jours.max())),
        "retenus": [{k: par_id[i].get(k) for k in ("id", "signal", "sens", "rebalancement", "large", "equilibre_beta")}
                    for i in retenus],
        "net_bps_jour": float(np.nanmean(serie[train | valid]) * 1e4) if retenus else None,
        "train_bps": float(serie[train].mean() * 1e4) if retenus else None,
        "valid_bps": float(serie[valid].mean() * 1e4) if retenus else None,
        "sharpe_jour": vrai, "sharpe_annualise": vrai * 365 ** 0.5 if retenus else None,
        "placebo": {"tirages": int(nul.size), "sans_panier": int((nul == float("-inf")).sum()),
                    "mediane": float(np.median(nul[np.isfinite(nul)])) if np.isfinite(nul).any() else None,
                    "q95": float(np.quantile(nul[np.isfinite(nul)], 0.95)) if np.isfinite(nul).any() else None,
                    "secondes": round(time.time() - t0)},
        "p_placebo": float((1 + int((nul >= vrai).sum())) / (1 + nul.size)),
        "paper_read_only": True, "real_execution": False}
    if ecrire:
        _ecrire(root / RAPPORTS / f"PANIER{_suffixe(int(gel.get('vague', 1)))}.json", resultat)
        with (root / RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "PANIER", "ts": time.time(), "vague": gel.get("vague", 1),
                                "retenus": retenus, "p_placebo": resultat["p_placebo"]}) + chr(10))
    return resultat


def essais(root: Path, protocole: F.Protocole, gel: dict[str, Any], *, ecrire: bool) -> dict[str, Any]:
    """Nombre effectif d'essais de la vague et barre du Sharpe correspondante (aucun placebo, aucun OOS)."""
    coupes = gel["coupes"]
    panel = charger_panel(root, protocole, jusqu_a=coupes["fin_valid"])          # LE VERROU
    assert int(panel.jours.max()) <= coupes["fin_valid"]
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    if any(c["signal"] in M.MODELES for c in gel["cellules"]):
        scores = {**scores, **M.scores_modeles(panel, eligible, scores)}
    r = F.rendements(panel)
    beta = F.beta_marche(panel, eligible) if any(c.get("equilibre_beta") for c in gel["cellules"]) else None
    couts = cout_par_coin(gel, panel.coins, protocole)
    nets = {c["id"]: F.simuler(panel, r, eligible, scores[c["signal"]], sens=c["sens"], rebalancement=c["rebalancement"],
                               protocole=protocole, tampon=c.get("tampon"), beta=beta if c.get("equilibre_beta") else None,
                               cout_par_coin=couts, large=bool(c.get("large")))["net"] for c in gel["cellules"]}
    sel = (panel.jours >= coupes["debut"]) & (panel.jours <= coupes["fin_valid"])
    e = F.essais_effectifs(nets, sel)
    an = 365 ** 0.5
    sortie = {**e, "vague": int(gel.get("vague", 1)),
              "barre_sharpe_annualise_si_essais_bruts": round(F.sharpe_max_attendu(e["essais"], e["jours"]) * an, 2),
              "barre_sharpe_annualise_si_essais_effectifs": round(F.sharpe_max_attendu(e["essais_effectifs"], e["jours"]) * an, 2),
              "note": "esperance du meilleur Sharpe sans aucun avantage ; le placebo du maximum (95e centile) reste le juge",
              "paper_read_only": True, "real_execution": False}
    campagne_ecrite = root / RAPPORTS / f"CAMPAGNE{_suffixe(sortie['vague'])}.json"
    if campagne_ecrite.is_file():
        pl = json.loads(campagne_ecrite.read_text(encoding="utf-8")).get("placebo") or {}
        if pl.get("max_median") is not None:
            sortie["placebo_max_median_annualise"] = round(pl["max_median"] * an, 2)
            sortie["placebo_max_q95_annualise"] = round(pl["max_q95"] * an, 2)
    if ecrire:
        _ecrire(root / RAPPORTS / f"ESSAIS_EFFECTIFS{_suffixe(sortie['vague'])}.json", sortie)
    return sortie


def suivi(root: Path, protocole: F.Protocole, gel: dict[str, Any], *, ecrire: bool) -> dict[str, Any]:
    """Suivi PAPER apres gel : seuls les jours STRICTEMENT posterieurs au jour du gel sortent d'ici (ni TRAIN, ni
    VALIDATION, ni OOS historique). C'est la seule preuve qui restera une fois l'OOS regarde."""
    if gel.get("empreinte_protocole", gel["empreinte"]) != protocole.empreinte():
        raise SystemExit("le protocole du code ne correspond plus au protocole gele : rien n'est mesure")
    jour_gel = int(dt.datetime.fromisoformat(gel["gele_a_utc"]).timestamp() // 86_400)
    panel = charger_panel(root, protocole, jusqu_a=None)
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    if any(c["signal"] in M.MODELES for c in gel["cellules"]):
        scores = {**scores, **M.scores_modeles(panel, eligible, scores)}
    r = F.rendements(panel)
    apres = panel.jours > jour_gel
    beta = F.beta_marche(panel, eligible) if any(c.get("equilibre_beta") for c in gel["cellules"]) else None
    lignes = []
    for c in gel["cellules"]:
        net = F.simuler(panel, r, eligible, scores[c["signal"]], sens=c["sens"], rebalancement=c["rebalancement"],
                        protocole=protocole, tampon=c.get("tampon"),
                        beta=beta if c.get("equilibre_beta") else None,
                        cout_par_coin=cout_par_coin(gel, panel.coins, protocole), large=bool(c.get("large")))["net"]
        x = net[apres & np.isfinite(net)] * 1e4
        lignes.append({**c, "suivi": F.resumer(x, protocole) if x.size else {"n_jours": 0}})
    resultat = {"gele_le": _jour(jour_gel), "dernier_jour_de_bougie": _jour(int(panel.jours.max())),
                "jours_de_suivi_possibles": int(apres.sum()), "cellules": lignes, "empreinte": gel["empreinte"],
                "paper_read_only": True, "real_execution": False}
    if ecrire:
        _ecrire(root / RAPPORTS / f"SUIVI{_suffixe(int(gel.get('vague', 1)))}.json", resultat)
    return resultat


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    for nom in ("couverture", "geler", "campagne", "oos", "rapport", "suivi", "predictibilite", "panier", "essais",
                "sans-ecriture"):
        ap.add_argument(f"--{nom}", action="store_true")
    ap.add_argument("--tirages", type=int, default=200)
    ap.add_argument("--vague", type=int, default=1, choices=(1, 2, 4, 5, 6, 7, 8))
    args = ap.parse_args(argv)
    root, protocole = Path(args.root), F.Protocole()
    suffixe = _suffixe(args.vague)
    gel_path = root / RAPPORTS / f"PROTOCOLE_GELE{suffixe}.json"
    if args.couverture or args.geler:
        c = couverture(root, protocole)
        if not args.sans_ecriture:
            _ecrire(root / RAPPORTS / "COUVERTURE.json", c)
        print(json.dumps({k: v for k, v in c.items() if k != "protocole"}, ensure_ascii=False, indent=1))
        if args.geler:
            g = geler(root, protocole, c, args.vague)
            print(f"[GELE] {g['n_cellules']} cellules, empreinte {g['empreinte']}, coupes {g['coupes_dates']}")
        return 0
    if not gel_path.is_file():
        raise SystemExit("protocole non gele : --couverture puis --geler d'abord")
    gel = json.loads(gel_path.read_text(encoding="utf-8"))
    if args.rapport:                                       # rendu seul : aucune mesure
        v = json.loads((root / RAPPORTS / f"CAMPAGNE{suffixe}.json").read_text(encoding="utf-8"))
        o_path = root / RAPPORTS / f"OOS{suffixe}.json"
        texte = rendre_rapport(v, json.loads(o_path.read_text(encoding="utf-8")) if o_path.is_file() else None)
        (root / RAPPORTS / f"RAPPORT{suffixe}.md").write_text(texte, encoding="utf-8")
        print(texte)
        return 0
    if args.campagne:
        v = campagne(root, protocole, gel, tirages=args.tirages, ecrire=not args.sans_ecriture)
        print(json.dumps({k: v[k] for k in ("n_essais", "candidats", "elu_oos", "pbo", "placebo", "jours_train",
                                            "jours_valid", "dernier_jour_lu")}, ensure_ascii=False))
        return 0
    if args.predictibilite:
        gel1 = json.loads((root / RAPPORTS / "PROTOCOLE_GELE.json").read_text(encoding="utf-8"))
        v = predictibilite(root, protocole, gel1, tirages=args.tirages, ecrire=not args.sans_ecriture)
        print(json.dumps({"n_essais": v["n_essais"], "predictifs": v["predictifs"], "placebo": v["placebo"]}))
        return 0
    if args.panier:
        print(json.dumps(panier(root, protocole, gel, tirages=args.tirages, ecrire=not args.sans_ecriture),
                         ensure_ascii=False))
        return 0
    if args.essais:
        print(json.dumps(essais(root, protocole, gel, ecrire=not args.sans_ecriture), ensure_ascii=False))
        return 0
    if args.suivi:
        s = suivi(root, protocole, gel, ecrire=not args.sans_ecriture)
        print(json.dumps({k: v for k, v in s.items() if k != "cellules"}, ensure_ascii=False))
        return 0
    if args.oos:
        print(json.dumps(oos(root, protocole, gel), ensure_ascii=False, indent=1))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
