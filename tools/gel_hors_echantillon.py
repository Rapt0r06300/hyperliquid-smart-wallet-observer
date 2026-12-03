"""Rejoue UNE fois, hors echantillon, les candidats que le labo avait trouves positifs (1/12/2026). PAPER, lecture seule.

POURQUOI. Le 19/11 la recherche du labo a rendu trois essais a borne basse corrigee POSITIVE sur TRAIN (13 au 15/11),
bloques a l'epoque par deux portes non branchees. Ils n'ont jamais ete rejoues sur des jours qu'ils n'avaient pas vus.
Les rejouer est plus direct, et plus sobre, qu'une nouvelle recherche : les vingt parametres sont figes TELS QUELS, la
fenetre et le jugement sont ecrits AVANT le resultat, et les donnees neuves ne servent qu'a mesurer.

TROIS GESTES, DANS CET ORDRE.
  --pre-enregistrer  ecrit, une seule fois, les candidats (regle : borne basse corrigee > 0 dans la campagne d'origine),
                     la fenetre du test (les jours du corpus neuf, journees UTC entieres, strictement apres les jours
                     deja vus) et la regle de jugement. Le fichier porte son empreinte ; il ne se reecrit jamais.
  --reproduire       controle de l'instrument : rejoue chaque candidat sur SON corpus et SA fenetre TRAIN d'origine et
                     compare au chiffre archive. Ne lit aucune donnee neuve.
  --evaluer          rejoue chaque candidat sur la fenetre pre-enregistree, une seule fois : le resultat ne se reecrit
                     jamais non plus. Un second regard serait une seconde chance.

CE QUE CA NE PROUVE PAS. Trois candidats choisis parmi 12 610 essais : meme s'ils tiennent, c'est un gel EXPLORATOIRE
a suivre en avant, jamais un champion. S'ils ne tiennent pas, c'est un resultat aussi, et il est garde.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

SCHEMA_PRE = "hypersmart.gel_hors_echantillon.preenregistrement.v1"
SCHEMA_RESULTAT = "hypersmart.gel_hors_echantillon.resultat.v1"
PRE = "GEL_HORS_ECHANTILLON_PREENREGISTREMENT.json"
RESULTAT = "GEL_HORS_ECHANTILLON_RESULTAT.json"
REPRODUCTION = "GEL_HORS_ECHANTILLON_REPRODUCTION.jsonl"
JOUR_MS = 86_400_000

#: Le jugement, ecrit d'avance. Verrouille par ``tests/test_gel_hors_echantillon.py``.
REGLE: dict[str, int] = {"trades_min": 10, "jours_actifs_min": 3}
SELECTION = "daily_lcb_usd_per_active_day > 0 dans la campagne d'origine"
_GARDES = ("trial_number", "parameter_signature", "trial_receipt_sha256", "daily_lcb_usd_per_active_day",
           "daily_mean_usd_per_active_day", "closed_trade_count", "active_day_count", "train_reasons")


def candidats_positifs(essais: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Les essais a borne basse corrigee strictement positive, avec TOUS leurs parametres, tries par numero.

    Piege deja rencontre le 19/11 (``tools/sequence_held_out.py``) : ne recopier que trois parametres rejoue un autre
    candidat. Un candidat se rejoue avec l'integralite de ses parametres, ou pas du tout.
    """
    retenus: list[dict[str, Any]] = []
    for essai in essais:
        borne = essai.get("daily_lcb_usd_per_active_day")
        if isinstance(borne, bool) or not isinstance(borne, (int, float)) or not borne > 0:
            continue
        parametres = essai.get("parameters")
        if not isinstance(parametres, Mapping):
            continue
        candidat = {cle: essai.get(cle) for cle in _GARDES}
        candidat["parameters"] = dict(parametres)
        candidat["temporal_windows"] = dict(essai.get("temporal_windows") or {})
        retenus.append(candidat)
    return sorted(retenus, key=lambda c: c["trial_number"])


def bornes_du_test(origine: Mapping[str, Any], *, debut_ms: int, fin_ms: int) -> dict[str, Any]:
    """Les fenetres TRAIN et VALIDATION d'origine, et la periode intacte REMPLACEE par les jours neufs.

    Journees UTC entieres, alignees vers l'INTERIEUR (un alignement vers l'exterieur inventerait de l'observation). La
    fenetre doit commencer strictement apres tout ce que les candidats ont pu voir, purge comprise : sinon on refuse.
    """
    debut = -(-int(debut_ms) // JOUR_MS) * JOUR_MS
    fin = ((int(fin_ms) + 1) // JOUR_MS) * JOUR_MS - 1
    deja_vus = max(int(origine[cle]) for cle in ("train_end_ms", "validation_end_ms", "oos_end_ms"))
    if debut <= deja_vus + int(origine.get("purge_ms") or 0):
        raise ValueError(f"FENETRE_SUR_DES_JOURS_DEJA_VUS: debut {debut} <= fin des jours vus {deja_vus} + purge")
    if fin <= debut:
        raise ValueError(f"FENETRE_VIDE: {debut} -> {fin}")
    bornes = dict(origine)
    bornes["oos_start_ms"], bornes["oos_end_ms"] = debut, fin
    return bornes


def au_contrat(parametres: Mapping[str, Any]) -> tuple[dict[str, Any], float]:
    """Les memes parametres, levier ramene a celui du contrat PAPER. Rend (parametres, levier d'origine).

    AMENDEMENT DU 1/12/2026, ecrit avant tout resultat hors echantillon. Les essais du 19/11 exploraient un levier
    de 1 a 10 ; le contrat impose depuis le levier 1 et le moteur refuse tout autre gel. Le levier ne changeait pas
    le notionnel (coeur + sonde <= capital) : on le ramene a 1, les dix-neuf autres parametres restent tels quels,
    et le controle de reproduction mesure si cela deplace le resultat TRAIN archive. Un candidat dont le notionnel
    depasse le capital ne serait PAS le meme a levier 1 : il est refuse, jamais retaille.
    """
    from hl_observer.contrat_paper import PAPER_EQUITY_USD, PAPER_LEVERAGE

    ramenes = dict(parametres)
    origine = float(ramenes.get("paper_leverage", PAPER_LEVERAGE))
    notionnel = float(ramenes.get("core_notional_usd") or 0) + float(ramenes.get("probe_notional_usd") or 0)
    if notionnel > PAPER_EQUITY_USD:
        raise ValueError(f"NOTIONNEL_AU_DESSUS_DU_CAPITAL: {notionnel} USD pour {PAPER_EQUITY_USD} USD a levier {PAPER_LEVERAGE}")
    ramenes["paper_leverage"] = PAPER_LEVERAGE
    return ramenes, origine


def _empreinte(contenu: Mapping[str, Any]) -> str:
    sans = {cle: valeur for cle, valeur in contenu.items() if cle != "empreinte_sha256"}
    return hashlib.sha256(json.dumps(sans, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def pre_enregistrer(espace: Path, *, campagne: str, candidats: list[dict[str, Any]], bornes: Mapping[str, Any],
                    maintenant: float | None = None) -> dict[str, Any]:
    """Ecrit le pre-enregistrement UNE fois. Un fichier deja present n'est jamais reecrit."""
    contenu: dict[str, Any] = {
        "schema": SCHEMA_PRE,
        "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(maintenant)),
        "campagne_d_origine": str(campagne),
        "regle_de_selection": SELECTION,
        "candidats": candidats,
        "multiplicite": len(candidats),
        "bornes": dict(bornes),
        "segment_rejoue": "oos",
        "regle_de_jugement": {
            **REGLE,
            "TIENT_HORS_ECHANTILLON": "trades >= trades_min ET jours actifs >= jours_actifs_min ET net > 0 ET placebo battu",
            "TROP_PEU_DE_TRADES": "en dessous de l'un des deux minimums : MORE_DATA, ni oui ni non",
            "NE_TIENT_PAS": "sinon",
        },
        "portee": "au mieux un gel EXPLORATOIRE a suivre en avant ; jamais un champion",
        "paper_read_only": True, "real_execution": False,
    }
    contenu["empreinte_sha256"] = _empreinte(contenu)
    espace.mkdir(parents=True, exist_ok=True)
    with (espace / PRE).open("x", encoding="utf-8", newline="\n") as flux:      # « x » : refuse d'ecraser
        flux.write(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return contenu


def lire_pre_enregistrement(espace: Path) -> dict[str, Any]:
    contenu = json.loads((espace / PRE).read_text(encoding="utf-8"))
    if contenu.get("empreinte_sha256") != _empreinte(contenu):
        raise ValueError("EMPREINTE_DU_PRE_ENREGISTREMENT_FAUSSE: le fichier a ete modifie apres son ecriture")
    return contenu


def fichier_du_resultat(espace: Path, amendement: int | None) -> Path:
    """Ou s'ecrit le resultat. Apres un amendement (instrument corrige), dans un fichier A PART, et seulement si
    l'amendement qui le justifie est deja ecrit : le premier resultat n'est jamais remplace."""
    if amendement is None:
        return espace / RESULTAT
    justification = espace / f"GEL_HORS_ECHANTILLON_AMENDEMENT_{int(amendement)}.json"
    if not justification.exists():
        raise FileNotFoundError(f"GEL_HORS_ECHANTILLON_AMENDEMENT_{int(amendement)}.json absent : rien ne justifie ce rejeu")
    return espace / f"GEL_HORS_ECHANTILLON_RESULTAT_APRES_AMENDEMENT_{int(amendement)}.json"


def _fichier_d_etape(espace: Path, amendement: int | None, numero: int) -> Path:
    suffixe = "" if amendement is None else f"_APRES_AMENDEMENT_{int(amendement)}"
    return espace / f"GEL_HORS_ECHANTILLON_ETAPE{suffixe}_CANDIDAT_{int(numero)}.json"


def sauvegarder_etape(espace: Path, amendement: int | None, mesure: Mapping[str, Any]) -> Path:
    """Ecrit la mesure d'UN candidat des qu'elle est faite, une seule fois. Le rejeu complet dure des dizaines de
    minutes a 4 Go : une coupure memoire ne doit rien faire perdre, et un candidat deja rejoue ne l'est plus."""
    chemin = _fichier_d_etape(espace, amendement, int(mesure["trial_number"]))
    espace.mkdir(parents=True, exist_ok=True)
    with chemin.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(dict(mesure), ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n")
    return chemin


def etapes_faites(espace: Path, amendement: int | None) -> dict[int, dict[str, Any]]:
    """Les candidats deja rejoues pour CET amendement, par numero d'essai."""
    suffixe = "" if amendement is None else f"_APRES_AMENDEMENT_{int(amendement)}"
    faites: dict[int, dict[str, Any]] = {}
    for chemin in sorted(espace.glob(f"GEL_HORS_ECHANTILLON_ETAPE{suffixe}_CANDIDAT_*.json")):
        mesure = json.loads(chemin.read_text(encoding="utf-8"))
        faites[int(mesure["trial_number"])] = mesure
    return faites


def restants(candidats: list[dict[str, Any]], faites: Mapping[int, Any]) -> list[dict[str, Any]]:
    return [c for c in candidats if int(c["trial_number"]) not in faites]


def dans_l_ordre(candidats: list[dict[str, Any]], faites: Mapping[int, dict[str, Any]]) -> list[dict[str, Any]]:
    return [faites[int(c["trial_number"])] for c in candidats]


def juger(mesure: Mapping[str, Any]) -> str:
    if (mesure.get("trades") or 0) < REGLE["trades_min"] or (mesure.get("jours") or 0) < REGLE["jours_actifs_min"]:
        return "TROP_PEU_DE_TRADES"
    net = mesure.get("net")
    if net is None or not float(net) > 0 or "PLACEBO_NOT_BEATEN" in (mesure.get("refus") or ()):
        return "NE_TIENT_PAS"
    return "TIENT_HORS_ECHANTILLON"


# --------------------------------------------------------------------------------------------- ce qui lit le corpus
def _lire_essais(campagne: Path) -> Iterable[dict[str, Any]]:
    with (campagne / "TRIALS.jsonl").open("r", encoding="utf-8") as flux:
        for ligne in flux:
            ligne = ligne.strip()
            if ligne:
                try:
                    essai = json.loads(ligne)
                except ValueError:
                    continue
                if isinstance(essai, dict):
                    yield essai


def _journees_completes(corpus: Path) -> list[int]:
    from hl_observer.backtesting.copy_vault_labo_deux_phases import jours_utc_complets_depuis_manifestes

    manifestes = [json.loads(m.read_text(encoding="utf-8")) for m in sorted(corpus.glob("*/MANIFESTE.json"))]
    if not manifestes:
        return []
    completes, statut = jours_utc_complets_depuis_manifestes(manifestes)
    return list(completes) if statut == "PROVEN_FROM_VERIFIED_PHASE1_MANIFESTS" else []


def _rejouer(racine: Path, corpus: Path, candidats: list[dict[str, Any]], bornes_de, segment: str,
             multiplicite: int, apres_chaque=None, avec_resultat=None) -> list[dict[str, Any]]:
    """Charge le corpus UNE fois, puis rejoue chaque candidat sur ``segment`` avec ses vingt parametres.

    ``avec_resultat(candidat, resultat, mesure)`` recoit tout ce que l'evaluateur rend (trades, jumeaux inverses...) :
    c'est par la que ``tools/decomposition_du_rejeu.py`` lit un rejeu sans refaire un calcul a cote.
    """
    from hl_observer.backtesting import copy_vault_funding_realise as fr
    from hl_observer.backtesting.copy_vault_labo_deux_phases import entrees_de_phase_2
    from hl_observer.backtesting.copy_vault_preuve_journaliere import _candidate
    from hl_observer.backtesting.copy_vault_v21_frozen import evaluate_frozen_v21_segment

    metaordres, carnets, _audit = entrees_de_phase_2(corpus, dire=lambda m: print(f"  {m}", flush=True))
    print(f"  corpus : {len(metaordres):,} metaordres, {sum(len(v) for v in carnets.values()):,} carnets", flush=True)
    journees = _journees_completes(corpus)
    gele_a_ms = max(int(m["signal_ts_ms"]) for m in metaordres) + 1
    sorties: list[dict[str, Any]] = []
    for candidat in candidats:
        # LES BORNES TELLES QUELLES. Premier controle du 1/12/2026 : alignees sur des journees UTC entieres, la fenetre
        # TRAIN d'origine (fin le 15/11 a 22:58) perdait le 15/11 -- 33 trades au lieu de 47, et un autre resultat.
        # Reproduire, c'est rejouer la MEME fenetre ; celle du test neuf est deja alignee par `bornes_du_test`.
        bornes = dict(bornes_de(candidat))
        taux, audit_funding = fr.taux_du_coffre(
            racine, coins=None, debut_ms=int(bornes[f"{segment}_start_ms"]) - 3_600_000,
            fin_ms=int(bornes[f"{segment}_end_ms"]) + 3_600_000)
        parametres_au_contrat, levier_d_origine = au_contrat(candidat["parameters"])
        # LE GEL DU MOTEUR LUI-MEME (`_candidate`), pas une reconstruction : c'est la fonction que la recherche du
        # labo appelle pour chaque essai. `trial_count` porte les regards comptes : un par candidat.
        gel = _candidate(parametres_au_contrat, bornes, gele_a_ms, f"gel-hors-echantillon-{candidat['trial_number']}",
                         int(multiplicite))
        r = evaluate_frozen_v21_segment(metaordres, carnets, gel, segment=segment,
                                        taux_funding_par_coin=taux, complete_utc_day_starts_ms=journees)
        stats = r.get("statistics") or {}
        recu = r.get("funding_receipt") or {}
        mesure = {
            "trial_number": candidat["trial_number"], "segment": segment,
            "levier_d_origine": levier_d_origine, "levier_rejoue": parametres_au_contrat["paper_leverage"],
            "trades": int(stats.get("sample_count") or 0), "jours": int(stats.get("distinct_days") or 0),
            "net": stats.get("net_pnl_usd"),
            "moyenne_par_jour_actif": r.get("active_day_mean_net_pnl_usd"),
            "par_jour": stats.get("daily_net_pnl_usd"),
            "eligible": r.get("eligible") is True, "refus": list(r.get("reasons") or []),
            "candidats_retenus": r.get("candidate_count"),
            "selection": r.get("candidate_audit"), "replay": r.get("replay_audit"),
            "funding_statut": recu.get("status"), "funding_usd": recu.get("carry_pnl_usd"),
            "funding_reglements": audit_funding.get("reglements_gardes"),
            "journees_completes_declarees": len(journees),
        }
        mesure["verdict"] = juger(mesure)
        sorties.append(mesure)
        if avec_resultat is not None:
            avec_resultat(candidat, r, mesure)
        if apres_chaque is not None:
            apres_chaque(mesure)
        print(f"  candidat n {candidat['trial_number']} rejoue a {time.strftime('%H:%M:%S')} : {mesure['trades']} trades", flush=True)
    return sorties


def _afficher(mesures: list[dict[str, Any]], candidats: list[dict[str, Any]], *, avec_verdict: bool = True) -> None:
    par_numero = {c["trial_number"]: c for c in candidats}
    for m in mesures:
        c = par_numero[m["trial_number"]]
        p = c["parameters"]
        net = "-" if m["net"] is None else f"{float(m['net']):+.4f}"
        print(f"  essai n {m['trial_number']} (duree {int(p['horizon_ms']) // 1000} s, desequilibre min "
              f"{p.get('signed_depth_imbalance_minimum')}, TRAIN d'origine {c['daily_mean_usd_per_active_day']:+.4f} USD/jour actif"
              f" sur {c['closed_trade_count']} trades)")
        print(f"      {m['segment']} : trades {m['trades']} | jours actifs {m['jours']} | net {net} USD | "
              f"funding {m['funding_statut']}" + (f" | {m['verdict']}" if avec_verdict else " | (controle, pas un jugement)"))
        print(f"      refus du moteur : {', '.join(m['refus']) or '(aucun)'}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--reproduire", action="store_true")
    geste.add_argument("--evaluer", action="store_true")
    ap.add_argument("--espace", type=Path, required=True, help="dossier du rejeu (pre-enregistrement, resultat)")
    ap.add_argument("--campagne", type=Path, default=None, help="campagne d'origine des candidats (pre-enregistrement)")
    ap.add_argument("--corpus", type=Path, default=None, help="corpus prepare (defaut : <espace>/phase1)")
    ap.add_argument("--corpus-origine", type=Path, default=RACINE / "runtime" / "labo_phase1")
    ap.add_argument("--root", type=Path, default=RACINE)
    ap.add_argument("--amendement", type=int, default=None,
                    help="avec --evaluer : rejeu apres l'amendement N (deja ecrit), resultat dans un fichier a part")
    a = ap.parse_args(argv)
    espace = a.espace.resolve()

    if a.pre_enregistrer:
        if a.campagne is None:
            print("[REFUS] --campagne est requis pour pre-enregistrer.")
            return 2
        candidats = candidats_positifs(_lire_essais(a.campagne))
        if not candidats:
            print("[MORE_DATA] Aucun essai a borne basse positive dans cette campagne : rien a rejouer.")
            return 3
        plan = json.loads((espace / "plan_tranches.json").read_text(encoding="utf-8"))["tranches"]
        try:
            bornes = bornes_du_test(candidats[0]["temporal_windows"], debut_ms=int(plan[0][0]), fin_ms=int(plan[-1][1]))
            contenu = pre_enregistrer(espace, campagne=str(a.campagne), candidats=candidats, bornes=bornes)
        except FileExistsError:
            print(f"[REFUS] Deja pre-enregistre : {espace / PRE} (un pre-enregistrement ne se reecrit jamais).")
            return 2
        except ValueError as exc:
            print(f"[REFUS] {exc}")
            return 2
        jour = lambda ms: time.strftime("%d/%m/%Y %H:%M", time.gmtime(ms / 1000))   # noqa: E731
        print(f"Pre-enregistre : {len(candidats)} candidat(s) {[c['trial_number'] for c in candidats]}")
        print(f"  fenetre du test : {jour(bornes['oos_start_ms'])} -> {jour(bornes['oos_end_ms'])} UTC")
        print(f"  empreinte : {contenu['empreinte_sha256']}")
        return 0

    try:
        pre = lire_pre_enregistrement(espace)
    except (OSError, ValueError) as exc:
        print(f"[REFUS] Pre-enregistrement absent ou altere : {exc}")
        return 2
    candidats = pre["candidats"]

    if a.reproduire:
        mesures = _rejouer(a.root, a.corpus_origine, candidats, lambda c: c["temporal_windows"], "train",
                           multiplicite=1)
        print("=== CONTROLE DE L'INSTRUMENT : chaque candidat sur son corpus et sa fenetre TRAIN d'origine ===")
        _afficher(mesures, candidats, avec_verdict=False)
        par_numero = {c["trial_number"]: c for c in candidats}
        for m in mesures:
            archive = par_numero[m["trial_number"]]
            m["archive_trades"] = archive["closed_trade_count"]
            m["archive_moyenne_par_jour_actif"] = archive["daily_mean_usd_per_active_day"]
            m["trades_identiques"] = m["trades"] == archive["closed_trade_count"]
            print(f"      n {m['trial_number']} : trades {m['trades']} contre {archive['closed_trade_count']} archives | "
                  f"moyenne {m['moyenne_par_jour_actif']} contre {archive['daily_mean_usd_per_active_day']} archivee")
        with (espace / REPRODUCTION).open("a", encoding="utf-8", newline="\n") as flux:
            flux.write(json.dumps({"reproduit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "corpus": str(a.corpus_origine),
                                   "mesures": mesures}, ensure_ascii=False, sort_keys=True, default=str) + "\n")
        return 0

    try:
        sortie = fichier_du_resultat(espace, a.amendement)
    except FileNotFoundError as exc:
        print(f"[REFUS] {exc}")
        return 2
    if sortie.exists():
        print(f"[REFUS] Deja evalue : {sortie}. Un second regard serait une seconde chance.")
        return 2
    corpus = (a.corpus or espace / "phase1").resolve()
    a_faire = restants(candidats, etapes_faites(espace, a.amendement))
    if a_faire:
        print(f"  {len(candidats) - len(a_faire)} candidat(s) deja rejoue(s), {len(a_faire)} a faire", flush=True)
        _rejouer(a.root, corpus, a_faire, lambda _c: pre["bornes"], pre["segment_rejoue"],
                 multiplicite=int(pre["multiplicite"]),
                 apres_chaque=lambda mesure: sauvegarder_etape(espace, a.amendement, mesure))
    mesures = dans_l_ordre(candidats, etapes_faites(espace, a.amendement))
    with sortie.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps({
            "schema": SCHEMA_RESULTAT, "evalue_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "corpus": str(corpus),
            "pre_enregistrement_sha256": pre["empreinte_sha256"], "bornes": pre["bornes"], "mesures": mesures,
            "apres_amendement": a.amendement,
            "regle_de_jugement": pre["regle_de_jugement"], "paper_read_only": True, "real_execution": False,
        }, ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n")
    print("=== HORS ECHANTILLON : chaque candidat fige, rejoue une fois sur les jours neufs ===")
    _afficher(mesures, candidats)
    tenus = [m["trial_number"] for m in mesures if m["verdict"] == "TIENT_HORS_ECHANTILLON"]
    print(f"  {len(tenus)} candidat(s) sur {len(mesures)} tiennent hors echantillon : {tenus or 'aucun'}")
    print("  Ce n'est jamais une preuve : au mieux un gel exploratoire a suivre en avant.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
