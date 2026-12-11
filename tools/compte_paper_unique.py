r"""COMPTE PAPER UNIQUE (29/11/2026) -- un seul chiffre : le PnL du bot. PAPER, lecture seule.

Definition ecrite (« Survie 21 ») : le PnL du bot est le gain NET, apres tous les frais, d'un compte fictif de 100 USDC
(``PAPER_EQUITY_USD``, source unique du contrat) reparti entre les pistes gelees, mesure UNIQUEMENT sur ce qui s'est
passe apres leur gel. Aucun resultat historique n'y entre. « Positif » se juge sur 30 jours glissants.

Repartition gelee le 29/11 (ecrite une seule fois ; la changer = nouveau gel date, l'ancien reste) :
  40 % depot HLP            -- seule serie positive longue, presque plate depuis six mois
  30 % portage couvert      -- HYPE, ZEC, BTC ; funding encaisse, deux jambes aux prix reels
  20 % surprise de volume   -- bougies 4 h ; non prouvee hors echantillon (+3,9 % en 9 mois)
  10 % reserve              -- non investie
Une piste sans mesure posterieure a son gel ne vaut jamais zero : le total et les tests statistiques restent inconnus ;
seul le sous-total des pistes mesurables est affiche, avec le capital réellement couvert.

NOUVEAU GEL (V2), 30/11/2026, decide par Florent (choix « 50 HLP + 40 portage ») : Hyperliquid refuse tout ordre de moins de
10 $ ; a 100 USDC, le portage de la V1 (5 USDC par jambe) et la piste volume 4 h (0,41 USDC par position) n'etaient PAS
executables. Repartition V2, entierement executable :
  50 % depot HLP
  40 % portage couvert sur 2 coins seulement (HYPE et ZEC, 10 USDC par jambe)
  10 % reserve
La piste volume 4 h sort du compte (son propre suivi PAPER continue pour la recherche). Les fichiers V1 restent tels quels
(archive, jamais supprimes) ; la V2 ecrit dans ses propres fichiers.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import facteurs_marche as T  # noqa: E402
import portage_couvert_suivi as PC  # noqa: E402
import regle_selection_vaults as V  # noqa: E402
import regles_de_survie as RS  # noqa: E402
import executabilite_petit_compte as EX  # noqa: E402

from hl_observer.contrat_paper import PAPER_EQUITY_USD  # noqa: E402
from hl_observer.strategies.active_scope import strategy_can_materialize  # noqa: E402

BASE = Path("runtime") / "reports" / "copy_vault_quant_lab"
#: V1 (29/11) : archive. Ses fichiers ``COMPTE_PAPER_UNIQUE_GEL.json``, ``COMPTE_PAPER_UNIQUE.json`` et ``.ndjson`` restent.
REPARTITION_V1 = {"hlp": 0.40, "portage_couvert": 0.30, "surprise_de_volume_4h": 0.20, "reserve": 0.10}
#: V2 (30/11), en vigueur : uniquement des ordres d'au moins 10 $ a 100 USDC.
GEL, ETAT, JOURNAL = BASE / "COMPTE_PAPER_UNIQUE_GEL_V2.json", BASE / "COMPTE_PAPER_UNIQUE_V2.json", BASE / "COMPTE_PAPER_UNIQUE_V2.ndjson"
REPARTITION = {"hlp": 0.50, "portage_couvert": 0.40, "reserve": 0.10}
COINS_PORTAGE = ("HYPE", "ZEC")
REGLES = BASE / "COMPTE_PAPER_UNIQUE_REGLES.json"
#: Second jeu, ecrit le 30/11 avant tout resultat (les regles du 29/11 restent en vigueur) : voir ``regles_de_survie``.
REGLES_SURVIE = BASE / "COMPTE_PAPER_UNIQUE_REGLES_30_11.json"
#: Pires journees connues de chaque piste AVANT son gel (rendements en %), produites par ``regles_de_survie_pires_journees``.
PIRES_JOURNEES = BASE / "PIRES_JOURNEES_DES_PISTES.json"
#: Regles d'arret et de promotion, ECRITES AVANT de regarder le resultat (« Survie » 13 et 22). Ecrites une seule fois.
REGLES_DE_RISQUE = {
    "arret_total_si_le_pnl_de_30_jours_descend_a_usdc": -5.0,             # -5 % du compte : tout s'arrete, on reexamine
    "arret_d_une_piste_si_son_rendement_depuis_le_gel_descend_a_pct": -10.0,
    "promotion": "jamais automatique : une piste ne recoit plus de capital qu'apres 30 jours mesures et une decision de l'utilisateur",
    "hlp": "part plafonnee a celle du gel ; delai de blocage des retraits a verifier avant tout depot reel",
}
HORIZONS_JOURS = (1, 7, 30)
#: Registre papier du depot HLP : une marque toutes les ~20 minutes par le moteur, chaine d'empreintes (``goal2_hlp.PAPIER``).
#: Depuis le 2/12/2026 c'est LA source de la jambe HLP. Le suivi de la selection de vaults (``V.SUIVI``) ne voit que le
#: coffre certifie : entre deux passages du certificateur il ne mesure rien (0 vault sur 29 du 29/11 au 2/12/2026), et
#: la moitie du compte restait « non mesuree ». Il reste la source de repli. Aucun chiffre deja publie n'est remplace :
#: la jambe HLP du compte V2 n'avait encore jamais ete mesuree.
REGISTRE_HLP = BASE / "goal2" / "HLP_PAPIER.ndjson"


def _lire(chemin: Path):
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def rendement_hlp_au_registre(root: Path, depuis_ms: int) -> dict | None:
    """Rendement du depot HLP entre sa derniere marque CONNUE au gel et sa derniere marque, lu dans le registre papier.
    ``None`` s'il n'y a pas de marque de chaque cote du gel : jamais de point de depart suppose. Une ligne illisible ou
    sans valeur est ignoree."""
    try:
        lignes = (Path(root) / REGISTRE_HLP).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    marques: list[tuple[int, float]] = []
    for ligne in lignes:
        try:
            m = json.loads(ligne)
        except ValueError:
            continue
        if (isinstance(m, dict) and isinstance(m.get("ts_ms"), (int, float)) and not isinstance(m.get("ts_ms"), bool)
                and isinstance(m.get("capital_usd"), (int, float)) and not isinstance(m.get("capital_usd"), bool)
                and m["capital_usd"] > 0):
            marques.append((int(m["ts_ms"]), float(m["capital_usd"])))
    marques.sort()
    avant = [x for x in marques if x[0] <= depuis_ms]
    apres = [x for x in marques if x[0] > depuis_ms]
    if not avant or not apres:
        return None
    (t0, c0), (t1, c1) = avant[-1], apres[-1]
    return {"ret": c1 / c0 - 1.0, "du_ms": t0, "au_ms": t1, "jours": round((t1 - t0) / 86_400_000, 1)}


def _hlp_au_registre(root: Path) -> dict | None:
    """La jambe HLP mesuree au registre papier depuis le gel de la selection de vaults (le meme instant qu'avant)."""
    gel = (_lire(Path(root) / V.GEL) or {}).get("gele_a_ms")
    if isinstance(gel, bool) or not isinstance(gel, (int, float)):
        return None
    return rendement_hlp_au_registre(root, int(gel))


def age_de_la_jambe_hlp(root: Path, t: float) -> float | None:
    """Age, en heures, de ce que la jambe HLP mesure : celui de sa derniere marque au registre ; a defaut, celui du suivi
    de la selection de vaults."""
    registre = _hlp_au_registre(root)
    if registre is not None:
        return round((t - registre["au_ms"] / 1000.0) / 3600, 1)
    return _age_h(Path(root) / V.SUIVI, t)


def rendements_des_pistes(root: Path, coins_portage: list[str] | tuple[str, ...] | None = None) -> dict[str, dict]:
    """Rendement en % de chaque piste depuis son gel, lu dans les suivis ; ``None`` si rien n'est encore mesurable.
    ``coins_portage`` : le portage ne compte que ces coins (capital = deux fois le notionnel, parts egales)."""
    pistes: dict[str, dict] = {}
    s = _lire(root / V.SUIVI) or {}
    hlp = next((x for x in s.get("detail", []) if x.get("vault") == V.HLP), None)
    pistes["hlp"] = {"rendement_pct": None if not hlp or hlp.get("ret") is None else float(hlp["ret"]) * 100,
                     "jours": (hlp or {}).get("jours"), "source": V.SUIVI.name}
    registre = _hlp_au_registre(root)                                  # 2/12/2026 : le registre papier d'abord
    if registre is not None:
        pistes["hlp"] = {"rendement_pct": round(registre["ret"] * 100, 4), "jours": registre["jours"],
                         "source": REGISTRE_HLP.name}
    s = _lire(root / PC.SUIVI) or {}
    rendement = s.get("net_pct_du_capital") if s.get("etat") == "MESURE" else None
    if coins_portage and s.get("etat") == "MESURE":
        pos = s.get("positions") or {}
        connus = [float(pos[c]["net_pct_du_notionnel"]) for c in coins_portage
                  if isinstance((pos.get(c) or {}).get("net_pct_du_notionnel"), (int, float))]
        rendement = round(sum(connus) / len(coins_portage) / 2, 4) if len(connus) == len(coins_portage) else None
    pistes["portage_couvert"] = {"rendement_pct": rendement, "etat": s.get("etat"), "coins": list(coins_portage or []),
                                 "source": PC.SUIVI.name}
    s = _lire(root / T.RAPPORTS / "SUIVI_ECHELLE_4H.json") or {}
    pistes["surprise_de_volume_4h"] = {"rendement_pct": s.get("cumul_pct"), "jours": s.get("jours_de_suivi"),
                                       "source": "SUIVI_ECHELLE_4H.json"}
    pistes["reserve"] = {"rendement_pct": 0.0, "source": "non investie"}
    return pistes


def _nombre_fini(value) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def calculer(repartition: dict[str, float], pistes: dict[str, dict], capital: float) -> dict:
    lignes, total_partiel, capital_couvert, non_mesurees = {}, 0.0, 0.0, []
    for nom, part in repartition.items():
        r_brut = (pistes.get(nom) or {}).get("rendement_pct")
        r = None
        if _nombre_fini(r_brut):
            r = float(r_brut)
        gain = None if r is None else capital * part * r / 100.0
        if r is None:
            non_mesurees.append(nom)
        else:
            total_partiel += gain
            capital_couvert += capital * part
        lignes[nom] = {"part": part, "capital_usdc": round(capital * part, 2), "rendement_pct": r,
                       "gain_usdc": None if gain is None else round(gain, 4)}
    complet = not non_mesurees
    return {
        "capital_usdc": capital,
        "pnl_usdc": round(total_partiel, 4) if complet else None,
        "pnl_pct": round(total_partiel / capital * 100, 4) if complet and capital > 0 else None,
        "pnl_partiel_usdc": round(total_partiel, 4),
        "capital_couvert_usdc": round(capital_couvert, 2),
        "capital_couvert_pct": round(capital_couvert / capital * 100, 4) if capital > 0 else None,
        "pnl_total_disponible": complet,
        "etat": "MESURE" if complet else "PARTIEL",
        "pistes": lignes,
        "pistes_non_mesurees": non_mesurees,
    }


def ecarts(historique: list[dict], etat: dict, t: float, horizons: tuple[int, ...] = HORIZONS_JOURS) -> dict[str, dict | None]:
    """Variation du compte et de chaque piste depuis la derniere ligne du journal vieille d'au moins 1, 7 et 30 jours.
    ``None`` tant que le journal ne remonte pas assez loin : jamais une variation supposee."""
    sortie: dict[str, dict | None] = {}
    for h in horizons:
        anciens = [x for x in historique if x.get("ts") is not None and x["ts"] <= t - h * 86_400
                   and _nombre_fini(x.get("pnl_usdc")) and not x.get("non_mesurees")]
        if not anciens:
            sortie[f"{h} j"] = None
            continue
        ref = anciens[-1]
        if etat.get("pnl_usdc") is None:
            sortie[f"{h} j"] = {"pnl_usdc": None, "par_piste_usdc": None, "etat": "UNMEASURABLE"}
            continue
        par_piste = None
        if isinstance(ref.get("gains"), dict):
            if all(l.get("gain_usdc") is not None and ref["gains"].get(nom) is not None
                   for nom, l in etat["pistes"].items()):
                par_piste = {nom: round(l["gain_usdc"] - float(ref["gains"][nom]), 4)
                             for nom, l in etat["pistes"].items()}
        sortie[f"{h} j"] = {"pnl_usdc": round(etat["pnl_usdc"] - float(ref["pnl_usdc"]), 4), "par_piste_usdc": par_piste}
    return sortie


def alertes(etat: dict, regles: dict) -> list[str]:
    """Regles d'arret ecrites a l'avance. Une alerte est un constat a montrer, jamais une action automatique."""
    sortie = []
    trente = (etat.get("variations") or {}).get("30 j")
    pnl_30 = trente.get("pnl_usdc") if isinstance(trente, dict) else None
    if _nombre_fini(pnl_30) \
            and pnl_30 <= float(regles["arret_total_si_le_pnl_de_30_jours_descend_a_usdc"]):
        sortie.append("ARRET TOTAL : %.2f USDC sur 30 jours" % pnl_30)
    seuil = float(regles["arret_d_une_piste_si_son_rendement_depuis_le_gel_descend_a_pct"])
    for nom, l in etat["pistes"].items():
        if l.get("rendement_pct") is not None and float(l["rendement_pct"]) <= seuil:
            sortie.append("ARRETER LA PISTE %s : %.1f %% depuis son gel" % (nom, float(l["rendement_pct"])))
    return sortie


def _age_h(chemin: Path, t: float) -> float | None:
    """Age de la source : le plus vieux entre son dernier calcul et ses DONNEES (« derniere_barre », un jour UTC). Un suivi
    recalcule a neuf sur des donnees arretees reste une source en retard (« Survie » 17 : en retard OU trouee)."""
    d = _lire(chemin) or {}
    ts = d.get("calcule_a")
    if not isinstance(ts, (int, float)):
        return None
    age = (t - float(ts)) / 3600
    barre = d.get("derniere_barre")
    if isinstance(barre, str) and len(barre) == 10:
        try:
            import datetime as _dt

            fin = _dt.datetime.fromisoformat(barre).replace(tzinfo=_dt.timezone.utc).timestamp() + 86_400
            age = max(age, (t - fin) / 3600)
        except ValueError:
            pass
    return round(age, 1)


REVUE = BASE / "REVUE_HEBDOMADAIRE.ndjson"


def revue_hebdomadaire(root: Path, etat: dict, t: float, *, ecrire: bool) -> dict | None:
    """« Survie » 28 et « Labo » 50 : une fois par semaine, une ligne qui classe les pistes par preuve accumulee (borne
    basse de la sequence de confiance, puis moyenne), avec leurs verdicts, les alertes et les erreurs du bot sur 7 jours.
    Rien n'est decide : c'est la page a relire, pas une promotion."""
    p = root / REVUE
    derniere = 0.0
    if p.is_file():
        for ligne in p.read_text(encoding="utf-8").splitlines():
            try:
                derniere = max(derniere, float(json.loads(ligne).get("ts", 0)))
            except ValueError:
                continue
    if t - derniere < 7 * 86_400:
        return None
    import compteur_erreurs as CE

    seqs = (etat.get("survie") or {}).get("tests_sequentiels") or {}
    cle = lambda n: (seqs[n].get("borne_basse") if seqs[n].get("borne_basse") is not None else float("-inf"),  # noqa: E731
                     seqs[n].get("moyenne") if seqs[n].get("moyenne") is not None else float("-inf"))
    classement = [{"piste": n, "verdict": seqs[n]["verdict"], "jours": seqs[n]["jours"], "moyenne_usdc_par_jour": seqs[n].get("moyenne"),
                   "borne_basse": seqs[n].get("borne_basse")} for n in sorted((n for n in seqs if n != "total"), key=cle, reverse=True)]
    revue = {"ts": t, "jour": T._jour(int(t // 86_400)), "pnl_usdc": etat["pnl_usdc"], "total": seqs.get("total"),
             "classement_par_preuve": classement, "alertes": etat.get("alertes") or [],
             "erreurs_du_bot_7_jours": CE.depuis(root, 7 * 86_400, now=t),
             "a_faire": "relire ; toute decision (arret, promotion, nouvelle repartition) revient a l'utilisateur"}
    if ecrire:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as h:
            h.write(json.dumps(revue, ensure_ascii=False) + chr(10))
    return revue


def survie(root: Path, etat: dict, historique: list[dict], t: float, *, ecrire: bool) -> dict:
    """Regles du 30/11 (``regles_de_survie``) appliquees au compte : des CONSTATS, jamais une action ni un changement de
    repartition. Ce qui ne se mesure pas encore le dit, sans chiffre suppose."""
    if not _nombre_fini(etat.get("pnl_usdc")):
        return {
            "etat": "UNMEASURABLE",
            "motif": "pnl_total_incomplet",
            "tests_sequentiels": {},
            "alertes": ["PNL total non mesuré : la couverture du portefeuille est incomplète."],
        }
    rs = RS.ecrire_une_fois(root / REGLES_SURVIE, t) if ecrire else {**RS.REGLES_SURVIE, "calendrier_a_risque": RS.CALENDRIER_A_RISQUE}
    capital = float(etat["capital_usdc"])
    courant = {"ts": t, "pnl_usdc": etat["pnl_usdc"], "gains": {n: l["gain_usdc"] for n, l in etat["pistes"].items()}}
    historique_complet = [x for x in historique if _nombre_fini(x.get("pnl_usdc")) and not x.get("non_mesurees")]
    series = RS.series_journalieres([*historique_complet, courant])
    seqs = {n: RS.sequence_de_confiance(v, rs["niveau_sequentiel"], rs["jours_de_reglage"], rs["jours_minimum"])
            for n, v in series.items() if n != "reserve"}
    ages = {"hlp": age_de_la_jambe_hlp(root, t), "portage_couvert": _age_h(root / PC.SUIVI, t),
            "surprise_de_volume_4h": _age_h(root / T.RAPPORTS / "SUIVI_ECHELLE_4H.json", t)}
    # portage couvert : capital immobilise = deux fois le notionnel, parts egales entre les coins geles
    pc = (_lire(root / PC.SUIVI) or {}).get("positions") or {}
    if etat.get("portage_coins"):
        pc = {c: x for c, x in pc.items() if c in etat["portage_coins"]}
    part_pc = capital * float(etat["pistes"].get("portage_couvert", {}).get("part", 0.0))
    notionnel = part_pc / (2 * len(pc)) if pc else 0.0
    perte_max = capital * float(rs["perte_max_par_position_pct_du_capital"]) / 100
    positions = {c: round(notionnel * float(p.get("net_pct_du_notionnel") or 0.0) / 100, 4) for c, p in pc.items()}
    jours = max(float(etat.get("jours_depuis_le_gel") or 0.0), 0.0)
    pj = _lire(root / PIRES_JOURNEES) or {}
    pires = pj.get("pires_journees_pct") or {}
    ecarts = pj.get("ecarts_types_quotidiens_pct") or {}
    parts = {n: l["capital_usdc"] for n, l in etat["pistes"].items()}
    s = {"tests_sequentiels": seqs,
         "mises_selon_borne_basse": RS.mises_selon_borne_basse({n: v for n, v in seqs.items() if n != "total"}),
         "pire_jour": RS.pire_jour(series.get("total", []), float(rs["pire_jour_max_en_jours_de_gain_moyen"])),
         "au_dessus_du_placement_sans_risque_usdc": round(etat["pnl_usdc"] - capital * float(rs["cout_du_capital_pct_par_an"]) / 100 * jours / 365, 4),
         "cout_du_capital_hypothese_pct_an": rs["cout_du_capital_pct_par_an"],
         "sources_en_retard": RS.sources_en_retard(ages, float(rs["source_en_retard_heures"])),
         "annonces_proches": RS.annonces_proches(t, float(rs["fenetre_avant_annonce_heures"]), rs["calendrier_a_risque"]),
         "plafonds": RS.depassements_de_plafond({c: notionnel for c in pc}, capital, float(rs["plafond_par_coin_pct_du_capital"]),
                                                float(rs["plafond_par_groupe_pct_du_capital"]), rs["groupes_de_coins_lies"]),
         "plafonds_non_mesures": ["surprise_de_volume_4h : le suivi ne garde pas les positions par coin"],
         "positions_du_portage_usdc": positions, "perte_max_par_position_usdc": round(perte_max, 4),
         "stress_pires_journees": RS.stress_des_pires_journees(pires, parts) if pires else "PAS ENCORE MESURE : pires journees absentes",
         "parite_de_risque": RS.parite_de_risque(ecarts) or "PAS ENCORE MESURE : ecarts types absents",
         "executabilite_a_ce_capital": EX.executabilite(
             capital, {n: float(l.get("part", 0.0)) for n, l in etat["pistes"].items()}, coins_portage=len(pc),
             positions_4h=float((_lire(root / T.RAPPORTS / "ECHELLE_4H.json") or {}).get("eligibles_par_barre") or 0.0)),
         "reglage_selon_le_bruit": {n: RS.reglage_selon_le_bruit([x / max(parts.get(n, 0.0), 1e-9) * 100 for x in v], ecarts.get(n))
                                    for n, v in series.items() if n in ecarts},
         "alertes": []}
    s["alertes"] += [f"SOURCE EN RETARD, aucune nouvelle position : {x}" for x in s["sources_en_retard"]]
    s["alertes"] += [f"ANNONCE A RISQUE, aucune nouvelle position : {x}" for x in s["annonces_proches"]]
    s["alertes"] += [f"PLAFOND DEPASSE : {x}" for x in s["plafonds"]]
    s["alertes"] += [f"NON EXECUTABLE A {capital:.0f} USDC : {n} (minimum 10 par ordre)" for n, x in s["executabilite_a_ce_capital"].items()
                     if not x.get("executable")]
    s["alertes"] += [f"PERTE PAR POSITION : {c} {v:+.2f} USDC (limite {-perte_max:.2f})" for c, v in positions.items() if v < -perte_max]
    if s["pire_jour"].get("etat") == "ALERTE":
        s["alertes"].append(f"PIRE JOUR : {s['pire_jour']['pire_usdc']} USDC efface {s['pire_jour']['jours_effaces']} jours de gain moyen")
    s["alertes"] += [f"TEST SEQUENTIEL : {n} PROUVE NEGATIF" for n, v in seqs.items() if v["verdict"] == "PROUVE_NEGATIF"]
    stress = s["stress_pires_journees"]
    if isinstance(stress, dict) and stress["toutes_le_meme_jour_usdc"] <= float(REGLES_DE_RISQUE["arret_total_si_le_pnl_de_30_jours_descend_a_usdc"]):
        s["alertes"].append(f"STRESS : les pires journees reunies feraient {stress['toutes_le_meme_jour_usdc']} USDC")
    return s


def mettre_a_jour(root: Path, *, ecrire: bool = True, now: float | None = None) -> dict:
    t = time.time() if now is None else now
    gel_path = root / GEL
    if not gel_path.is_file():
        if not ecrire:
            return {"gel": "ABSENT"}
        gel_path.parent.mkdir(parents=True, exist_ok=True)
        gel_path.write_text(json.dumps({"gele_a": t, "capital_usdc": PAPER_EQUITY_USD, "repartition": REPARTITION,
                                        "portage_coins": list(COINS_PORTAGE), "version": 2,
                                        "decide_par": "Florent, 30/11/2026 (choix « 50 HLP + 40 portage »)",
                                        "remplace": "COMPTE_PAPER_UNIQUE_GEL.json du 29/11 (archive) : portage a 5 USDC par jambe et "
                                                    "volume 4 h a 0,41 USDC par position, sous le minimum de 10 $ par ordre",
                                        "definition": "gain net apres frais d'un compte fictif, mesure apres le gel de chaque piste ; "
                                                      "positif = sur 30 jours glissants",
                                        "note": "ecrit une seule fois ; jamais modifie", "paper_read_only": True,
                                        "real_execution": False}, ensure_ascii=False, indent=1), encoding="utf-8")
    gel = json.loads(gel_path.read_text(encoding="utf-8"))
    etat = calculer(gel["repartition"], rendements_des_pistes(root, gel.get("portage_coins")), float(gel["capital_usdc"]))
    etat["portage_coins"] = gel.get("portage_coins")
    etat.update({"gele_le": T._jour(int(gel["gele_a"] // 86_400)), "jours_depuis_le_gel": round((t - gel["gele_a"]) / 86_400, 2),
                 "calcule_a": t, "paper_read_only": True, "real_execution": False})
    # 30 jours glissants : ecart avec la valeur du journal la plus proche de t - 30 jours (None tant que le journal est court)
    historique = []
    if (root / JOURNAL).is_file():
        for ligne in (root / JOURNAL).read_text(encoding="utf-8").splitlines():
            try:
                historique.append(json.loads(ligne))
            except ValueError:
                continue
    anciens = [h for h in historique if h.get("ts") is not None and h["ts"] <= t - 30 * 86_400
               and _nombre_fini(h.get("pnl_usdc")) and not h.get("non_mesurees")]
    etat["pnl_30_jours_usdc"] = (round(etat["pnl_usdc"] - float(anciens[-1]["pnl_usdc"]), 4)
                                 if _nombre_fini(etat.get("pnl_usdc")) and anciens else None)
    etat["variations"] = ecarts(historique, etat, t)                      # hier, 7 jours, 30 jours ; total et par piste
    regles_path = root / REGLES
    if not regles_path.is_file() and ecrire:
        regles_path.write_text(json.dumps({"ecrites_a": t, **REGLES_DE_RISQUE, "note": "ecrites une seule fois, avant le resultat"},
                                          ensure_ascii=False, indent=1), encoding="utf-8")
    regles = _lire(regles_path) or REGLES_DE_RISQUE
    etat["alertes"] = alertes(etat, regles)
    etat["survie"] = survie(root, etat, historique, t, ecrire=ecrire)
    etat["alertes"] += etat["survie"]["alertes"]
    etat["revue_hebdomadaire_ecrite"] = revue_hebdomadaire(root, etat, t, ecrire=ecrire) is not None
    if ecrire:
        (root / ETAT).write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
        with (root / JOURNAL).open("a", encoding="utf-8") as h:
            h.write(json.dumps({"ts": t, "pnl_usdc": etat["pnl_usdc"], "pnl_partiel_usdc": etat["pnl_partiel_usdc"],
                                "capital_couvert_usdc": etat["capital_couvert_usdc"],
                                "non_mesurees": etat["pistes_non_mesurees"],
                                "gains": {nom: l["gain_usdc"] for nom, l in etat["pistes"].items()}}) + "\n")
    return etat


def ligne_du_jour(etat: dict) -> str:
    """Une ligne lisible : le compte, puis hier, 7 jours, 30 jours (« Survie » 24)."""
    def f(x):
        if x is None:
            return "pas encore mesurable"
        if not _nombre_fini(x.get("pnl_usdc")):
            return "non mesuré (couverture incomplète)"
        return "%+.2f USDC" % x["pnl_usdc"]
    v = etat.get("variations") or {}
    if _nombre_fini(etat.get("pnl_usdc")):
        texte = "Compte PAPER : %+.2f USDC sur %.0f | hier %s | 7 jours %s | 30 jours %s" % (
            etat["pnl_usdc"], etat["capital_usdc"], f(v.get("1 j")), f(v.get("7 j")), f(v.get("30 j")))
    else:
        texte = ("Compte PAPER : PNL total NON MESURÉ | sous-total connu %+.2f USDC | capital couvert %.2f/%.2f USDC | "
                 "hier %s | 7 jours %s | 30 jours %s" % (
                     etat["pnl_partiel_usdc"], etat["capital_couvert_usdc"], etat["capital_usdc"],
                     f(v.get("1 j")), f(v.get("7 j")), f(v.get("30 j"))))
    if etat.get("pistes_non_mesurees"):
        texte += " | pas encore mesurees : " + ", ".join(etat["pistes_non_mesurees"])
    seq = ((etat.get("survie") or {}).get("tests_sequentiels") or {}).get("total")
    if seq:
        texte += " | preuve : " + {"TROP_COURT": "trop tot (%d j)" % seq["jours"], "EN_COURS": "en cours", "PROUVE_POSITIF": "POSITIF PROUVE",
                                   "PROUVE_NEGATIF": "NEGATIF PROUVE"}[seq["verdict"]]
    for a in etat.get("alertes") or []:
        texte += " | ALERTE : " + a
    return texte


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    if not strategy_can_materialize("carry"):
        print("DISABLED_BY_SCOPE: le compte PAPER V2 multi-famille HLP/portage n'est pas un compte Copy-Vault actif.", file=sys.stderr)
        return 3
    etat = mettre_a_jour(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps(etat, ensure_ascii=False, indent=1))
    if "pnl_usdc" in etat:
        print(ligne_du_jour(etat))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
