"""Decompose le resultat d'un rejeu DEJA JUGE : d'ou vient la perte ? (2/12/2026). PAPER, lecture seule.

POURQUOI. Les trois candidats du 19/11 perdent hors echantillon -22, -36 et -60 points de base du notionnel par trade,
pour environ 9 points de base de frais : la perte depasse les frais. Deux explications ne demandent pas la meme suite :
  * les COUTS (ecart acheteur-vendeur, glissement sur de petits coins) : alors aucun sens du trade ne gagne ;
  * le SENS : le prix part contre le trade apres le signal, et c'est le trade inverse qui aurait gagne.

L'evaluateur du labo calcule deja, pour chaque trade admis, son jumeau en sens inverse (le « placebo »), avec ses
propres couts et sa propre sortie. Cet outil ne refait aucun calcul economique : il rejoue les MEMES gels sur la MEME
fenetre avec le MEME evaluateur, verifie qu'il retrouve le net du verdict publie, puis lit ce que l'evaluateur rend.

CE QUE CA NE PROUVE PAS. C'est une lecture d'apres verdict, sur des jours deja regardes. Une idee qui en sort (par
exemple « prendre le sens inverse ») est une hypothese NEUVE : a ecrire avant de la tester, et a tester sur d'autres
jours. Le jumeau inverse n'est pas une strategie rejouee : il herite du choix et de la taille du trade suivi.

Chaque candidat est sauvegarde des qu'il est decompose : une coupure memoire ne fait perdre que le candidat en cours.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

SCHEMA = "hypersmart.decomposition_du_rejeu.v1"
ETIQUETTE = "DECOMPOSITION"
COUTS = ("fees_usd", "spread_cost_usd", "slippage_cost_usd", "latency_cost_usd")
JOUR_MS = 86_400_000
TOLERANCE_RECONCILIATION_USD = 1e-6


def _nombre(valeur: Any) -> float | None:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)) or not math.isfinite(valeur):
        return None
    return float(valeur)


def _resultat_apres_funding(trade: Mapping[str, Any]) -> tuple[float, float, float] | None:
    """Retourne net avant funding, funding signé (crédit positif) et net final, uniquement réconciliés."""
    net_avant = _nombre(trade.get("net_pnl_usd"))
    funding = _nombre(trade.get("funding_pnl_usd"))
    net_final = _nombre(trade.get("net_after_funding_usd"))
    reconciliation = trade.get("funding_reconciliation_ok")
    if (net_avant is None or funding is None or net_final is None
            or (reconciliation is not None and reconciliation is not True)):
        return None
    if abs((net_avant + funding) - net_final) > TOLERANCE_RECONCILIATION_USD:
        return None
    return net_avant, funding, net_final


def _bps(montant: float, notionnel: float) -> float | None:
    return montant / notionnel * 1e4 if notionnel > 0 else None


def decomposer(trades: Sequence[Mapping[str, Any]], *, inverse: bool = False, coins_max: int = 8) -> dict[str, Any]:
    """Brut, coûts, net pré-funding et net final réconcilié ; par coin, jour de sortie et motif de sortie.

    `inverse=True` pour la liste des jumeaux en sens inverse : leur motif de sortie est dans
    ``placebo_risk_exit_trigger`` (l'evaluateur range celui du trade suivi dans ``risk_exit_trigger`` des deux listes).
    Un trade dont un montant manque est compte dans ``illisibles`` et n'entre dans aucune somme.
    """
    cle_sortie = "placebo_risk_exit_trigger" if inverse else "risk_exit_trigger"
    notionnel = brut = net_avant_funding = funding_partiel = net_final_partiel = 0.0
    couts = dict.fromkeys(COUTS, 0.0)
    illisibles = funding_non_mesure = gagnants_avant_funding = gagnants_final_partiel = 0
    sorties: Counter[str] = Counter()
    par_coin: dict[str, dict[str, Any]] = {}
    par_jour: dict[int, list[float | int]] = {}
    for trade in trades:
        montants = {cle: _nombre(trade.get(cle)) for cle in ("notional_usd", "gross_pnl_usd", "net_pnl_usd", *COUTS)}
        if any(v is None for v in montants.values()) or montants["notional_usd"] <= 0:
            illisibles += 1
            continue
        cout_du_trade = sum(montants[cle] for cle in COUTS)
        avant_funding = float(montants["net_pnl_usd"])
        financement = _resultat_apres_funding(trade)
        notionnel += montants["notional_usd"]
        brut += montants["gross_pnl_usd"]
        net_avant_funding += avant_funding
        gagnants_avant_funding += avant_funding > 0
        if financement is None:
            funding_non_mesure += 1
        else:
            _, funding_signe, net_final = financement
            funding_partiel += funding_signe
            net_final_partiel += net_final
            gagnants_final_partiel += net_final > 0
        for cle in COUTS:
            couts[cle] += montants[cle]
        sorties[str(trade.get(cle_sortie))] += 1
        coin = par_coin.setdefault(str(trade.get("coin")), {"coin": str(trade.get("coin")), "trades": 0, "brut_usd": 0.0,
                                                           "couts_usd": 0.0, "net_avant_funding_usd": 0.0,
                                                           "funding_pnl_usd_partiel": 0.0, "net_final_partiel_usd": 0.0,
                                                           "funding_non_mesure": 0})
        coin["trades"] += 1
        coin["brut_usd"] += montants["gross_pnl_usd"]
        coin["couts_usd"] += cout_du_trade
        coin["net_avant_funding_usd"] += avant_funding
        if financement is None:
            coin["funding_non_mesure"] += 1
        else:
            coin["funding_pnl_usd_partiel"] += financement[1]
            coin["net_final_partiel_usd"] += financement[2]
        sortie_ms = trade.get("exit_ts_ms")
        if type(sortie_ms) is int:
            jour = par_jour.setdefault(sortie_ms // JOUR_MS, [0, 0.0, 0.0, 0.0, 0])
            jour[0] += 1
            jour[1] += avant_funding
            if financement is None:
                jour[4] += 1
            else:
                jour[2] += financement[1]
                jour[3] += financement[2]
    couts_total = sum(couts.values())
    financement_complet = illisibles == 0 and funding_non_mesure == 0
    net_final = net_final_partiel if financement_complet else None
    for coin in par_coin.values():
        complet = coin["funding_non_mesure"] == 0 and illisibles == 0
        coin["net_usd"] = coin["net_final_partiel_usd"] if complet else None
        coin["funding_pnl_usd"] = coin["funding_pnl_usd_partiel"] if complet else None
        coin["net_avant_funding_complet_usd"] = coin["net_avant_funding_usd"] if illisibles == 0 else None
    par_jour_usd = []
    for jour, (compte, avant, funding, final, incomplets) in sorted(par_jour.items()):
        complet = incomplets == 0 and illisibles == 0
        par_jour_usd.append({
            "jour_utc": dt.datetime.fromtimestamp(jour * 86_400, dt.timezone.utc).strftime("%Y-%m-%d"),
            "trades": compte,
            "net_avant_funding_usd": avant if illisibles == 0 else None,
            "funding_pnl_usd": funding if complet else None,
            "net_usd": final if complet else None,
            "funding_non_mesure": incomplets,
        })
    return {
        "trades": len(trades), "illisibles": illisibles,
        "funding_non_mesure": funding_non_mesure,
        "financement_reconcilie": financement_complet,
        "gagnants": int(gagnants_final_partiel) if financement_complet else None,
        "gagnants_avant_funding": int(gagnants_avant_funding) if illisibles == 0 else None,
        "notionnel_total_usd": notionnel,
        "notionnel_moyen_usd": notionnel / (len(trades) - illisibles) if len(trades) > illisibles else None,
        "brut_usd": brut, "couts_usd": couts, "couts_total_usd": couts_total,
        "net_avant_funding_usd": net_avant_funding if illisibles == 0 else None,
        "net_avant_funding_partiel_usd": net_avant_funding,
        "funding_pnl_usd": funding_partiel if financement_complet else None,
        "funding_pnl_usd_partiel": funding_partiel,
        "net_apres_funding_usd": net_final, "net_usd": net_final,
        "net_apres_funding_partiel_usd": net_final_partiel,
        "brut_bps": _bps(brut, notionnel), "couts_bps": _bps(couts_total, notionnel),
        "net_avant_funding_bps": _bps(net_avant_funding, notionnel) if illisibles == 0 else None,
        "net_bps": _bps(net_final, notionnel) if net_final is not None else None,
        "sorties": dict(sorties),
        "par_coin": sorted(
            par_coin.values(),
            key=lambda c: (c["net_usd"] is None, -abs(c["net_usd"]) if c["net_usd"] is not None else 0.0,
                           c["coin"]),
        )[:int(coins_max)],
        "par_jour_usd": par_jour_usd,
    }


def ecart_avec_le_verdict(trades: Sequence[Mapping[str, Any]], publie: Mapping[str, Any],
                          tolerance_usd: float = 1e-6) -> str | None:
    """None si ce rejeu rend le nombre de trades et le net du verdict publie ; sinon la phrase qui dit l'ecart.

    Sans ce controle, on decomposerait un AUTRE calcul que celui qui a ete juge (moteur modifie entre-temps,
    corpus different) en croyant expliquer le verdict.
    """
    trades_publies = publie.get("trades")
    if type(trades_publies) is not int or trades_publies < 0:
        return "nombre de trades publie absent ou invalide"
    if len(trades) != trades_publies:
        return f"trades : {len(trades)} rejoues pour {publie.get('trades')} publies"
    nets_finaux = []
    for numero, trade in enumerate(trades, 1):
        resultat = _resultat_apres_funding(trade)
        if resultat is None:
            return f"funding non mesure ou non reconcilie pour le trade {numero}"
        nets_finaux.append(resultat[2])
    net = sum(nets_finaux)
    attendu = _nombre(publie.get("net"))
    if attendu is None:
        return "net final publie absent ou invalide"
    if abs(net - attendu) > tolerance_usd:
        return f"net : {net:.6f} USD rejoue pour {attendu:.6f} USD publie"
    return None


def lecture(suivi: Mapping[str, Any], inverse: Mapping[str, Any]) -> str:
    """Classe la décomposition sans seuil ; une mesure de funding incomplète interdit tout signe final."""
    if not suivi.get("trades"):
        return "AUCUN_TRADE"
    if suivi.get("net_usd") is None:
        return "FUNDING_NON_MESURE"
    net_avant = suivi.get("net_avant_funding_usd")
    net_final = suivi.get("net_usd")
    if net_avant is not None and ((net_avant > 0 >= net_final) or (net_avant <= 0 < net_final)):
        return "FUNDING_INVERSE_LE_SENS_NET"
    if suivi["net_usd"] > 0:
        return "SENS_SUIVI_POSITIF_APRES_COUTS"
    if inverse.get("trades") and inverse.get("net_usd") is None:
        return "SENS_INVERSE_NON_MESURABLE_APRES_FUNDING"
    if inverse.get("trades") and inverse["net_usd"] > 0:
        return "SENS_INVERSE_POSITIF_APRES_COUTS"
    return "BRUT_POSITIF_MANGE_PAR_LES_COUTS" if suivi["brut_usd"] > 0 else "BRUT_NEGATIF_MAIS_SOUS_LES_COUTS"


def _etiquette(etiquette: str) -> str:
    """Une etiquette nomme des fichiers : lettres capitales, chiffres et tirets bas, rien d'autre."""
    if not etiquette or any(not (c.isascii() and (c.isupper() or c.isdigit() or c == "_")) for c in etiquette):
        raise ValueError(f"etiquette refusee : {etiquette!r}")
    return etiquette


def fichier_final(espace: Path, etiquette: str = ETIQUETTE) -> Path:
    return espace / f"{_etiquette(etiquette)}_DU_REJEU.json"


def _fichier_d_etape(espace: Path, numero: int, etiquette: str = ETIQUETTE) -> Path:
    return espace / f"{_etiquette(etiquette)}_ETAPE_CANDIDAT_{int(numero)}.json"


def sauvegarder_etape(espace: Path, etape: Mapping[str, Any], etiquette: str = ETIQUETTE) -> Path:
    chemin = _fichier_d_etape(espace, int(etape["trial_number"]), etiquette)
    espace.mkdir(parents=True, exist_ok=True)
    with chemin.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(dict(etape), ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n")
    return chemin


def etapes_faites(espace: Path, etiquette: str = ETIQUETTE) -> dict[int, dict[str, Any]]:
    faites: dict[int, dict[str, Any]] = {}
    for chemin in sorted(espace.glob(f"{_etiquette(etiquette)}_ETAPE_CANDIDAT_*.json")):
        etape = json.loads(chemin.read_text(encoding="utf-8"))
        faites[int(etape["trial_number"])] = etape
    return faites


def _verdict_publie(espace: Path) -> tuple[Path, dict[int, dict[str, Any]]]:
    """Le dernier resultat ecrit pour ce pre-enregistrement (celui d'apres le dernier amendement, sinon le premier)."""
    amendes = sorted(espace.glob("GEL_HORS_ECHANTILLON_RESULTAT_APRES_AMENDEMENT_*.json"),
                     key=lambda p: int(p.stem.rsplit("_", 1)[1]))
    chemin = amendes[-1] if amendes else espace / "GEL_HORS_ECHANTILLON_RESULTAT.json"
    contenu = json.loads(chemin.read_text(encoding="utf-8"))
    return chemin, {int(m["trial_number"]): m for m in contenu["mesures"]}


def _montrer(etape: Mapping[str, Any]) -> None:
    for nom in ("suivi", "inverse"):
        d = etape[nom]
        if not d["trades"] or d["brut_bps"] is None:
            print(f"      {nom:<8}: aucun trade decomposable")
            continue
        c = d["couts_usd"]
        net_avant = (f"{d['net_avant_funding_usd']:+.2f} USD"
                     if d.get("net_avant_funding_usd") is not None else "n/d (décomposition incomplète)")
        funding = (f"{d['funding_pnl_usd']:+.2f} USD"
                   if d.get("funding_pnl_usd") is not None else "n/d (règlement absent/incohérent)")
        net_final = (f"{d['net_usd']:+.2f} USD ({d['net_bps']:+.1f} pb)"
                     if d.get("net_usd") is not None else "n/d (funding non réconcilié)")
        print(f"      {nom:<8}: {d['trades']} trades ({d['gagnants']} gagnants), notionnel moyen {d['notionnel_moyen_usd']:.0f} USD | "
              f"brut {d['brut_usd']:+.2f} USD ({d['brut_bps']:+.1f} pb) | couts {d['couts_total_usd']:.2f} USD ({d['couts_bps']:.1f} pb : "
              f"frais {c['fees_usd']:.2f}, ecart {c['spread_cost_usd']:.2f}, glissement {c['slippage_cost_usd']:.2f}, "
              f"latence {c['latency_cost_usd']:.2f}) | net avant funding {net_avant} | "
              f"funding signé {funding} | net final {net_final}")
        print(f"                sorties : {d['sorties']}")
    print(f"      lecture : {etape['lecture']}")


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Decompose un rejeu deja juge : brut, couts, sens inverse. PAPER.")
    ap.add_argument("--espace", type=Path, required=True, help="dossier du rejeu (pre-enregistrement et verdict)")
    ap.add_argument("--corpus", type=Path, default=None, help="corpus prepare (defaut : <espace>/phase1)")
    ap.add_argument("--root", type=Path, default=RACINE)
    ap.add_argument("--etiquette", default=ETIQUETTE, help="nom des fichiers ecrits (defaut : DECOMPOSITION)")
    ap.add_argument("--corpus-corrige", action="store_true",
                    help="le corpus rendu par le chargeur a change depuis le verdict : noter l'ecart au lieu de refuser")
    a = ap.parse_args(argv)
    espace = a.espace.resolve()
    sortie = fichier_final(espace, a.etiquette)
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la decomposition ne se refait pas.")
        return 0

    import gel_hors_echantillon as gel

    pre = gel.lire_pre_enregistrement(espace)
    fichier_verdict, publie = _verdict_publie(espace)
    candidats = list(pre["candidats"])
    a_faire = [c for c in candidats if int(c["trial_number"]) not in etapes_faites(espace, a.etiquette)]
    print("=== DECOMPOSITION D'UN REJEU DEJA JUGE - PAPER / LECTURE SEULE ===", flush=True)
    print(f"  verdict explique : {fichier_verdict.name} | {len(candidats) - len(a_faire)} candidat(s) deja fait(s), "
          f"{len(a_faire)} a faire", flush=True)

    def lire_le_resultat(candidat: Mapping[str, Any], resultat: Mapping[str, Any], mesure: Mapping[str, Any]) -> None:
        numero = int(candidat["trial_number"])
        trades = list(resultat.get("trades") or [])
        inverses = list(resultat.get("placebos") or [])
        ecart = ecart_avec_le_verdict(trades, publie[numero])
        if ecart is not None and not a.corpus_corrige:
            raise RuntimeError(f"REJEU_DIFFERENT_DU_VERDICT pour le candidat n {numero} : {ecart}")
        suivi, inverse = decomposer(trades), decomposer(inverses, inverse=True)
        sauvegarder_etape(espace, {
            "trial_number": numero, "segment": pre["segment_rejoue"], "decompose_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "net_du_verdict_usd": publie[numero].get("net"), "ecart_avec_le_verdict": ecart,
            "mesure": {cle: mesure.get(cle) for cle in ("trades", "jours", "net", "moyenne_par_jour_actif", "par_jour",
                                                        "eligible", "refus", "verdict", "candidats_retenus",
                                                        "selection", "replay")},
            "suivi": suivi, "inverse": inverse, "lecture": lecture(suivi, inverse),
        }, a.etiquette)

    if a_faire:
        gel._rejouer(a.root, (a.corpus or espace / "phase1").resolve(), a_faire, lambda _c: pre["bornes"],
                     pre["segment_rejoue"], multiplicite=int(pre["multiplicite"]), avec_resultat=lire_le_resultat)
    faites = etapes_faites(espace, a.etiquette)
    etapes = [faites[int(c["trial_number"])] for c in candidats]
    with sortie.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps({
            "schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "verdict_explique": fichier_verdict.name,
            "etiquette": a.etiquette, "corpus_corrige_depuis_le_verdict": bool(a.corpus_corrige),
            "pre_enregistrement_sha256": pre["empreinte_sha256"], "bornes": pre["bornes"], "etapes": etapes,
            "portee": "Lecture d'apres verdict sur des jours deja regardes. Le jumeau inverse herite du choix et de la "
                      "taille du trade suivi : ce n'est pas une strategie rejouee. Toute hypothese qui en sort se "
                      "pre-enregistre et se teste sur d'autres jours.",
            "paper_read_only": True, "real_execution": False,
        }, ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n")
    for etape in etapes:
        print(f"  candidat n {etape['trial_number']} (net du verdict {float(etape['net_du_verdict_usd']):+.2f} USD)"
              + (f" | {etape['ecart_avec_le_verdict']}" if etape.get("ecart_avec_le_verdict") else ""))
        _montrer(etape)
    print(f"  ecrit : {sortie}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
