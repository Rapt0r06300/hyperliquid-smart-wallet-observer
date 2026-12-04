"""LES MOTS DU PILOTE DU LABO : le bilan en clair, les candidats du compte papier, les aides d'ecriture.

Separe de ``labo_autonome.py`` (2/12/2026) : la decision et la conduite d'un cote, ce qui s'ecrit pour Florent de
l'autre. Tout ici est pur : des etats en entree, du texte en sortie. Une perte est dite comme une perte ; un gain sur
les jours d'apprentissage est dit « pas encore une preuve » ; un fichier absent est dit, jamais devine.
"""
from __future__ import annotations

import contextlib
import json
import sys
import time
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import meilleure_strategie  # noqa: E402
import replication_region_essais as juge  # noqa: E402

#: Un corpus neuf coute plusieurs heures de preparation : il en faut au moins deux jours de plus.
JOURS_NEUFS_MIN = 2.0
#: Le nom de chaque juge, tel qu'il se lit dans le bilan.
NOMS_DES_JUGES = {
    "hlp_papier": "dépôt HLP, registre papier", "hlp_prospectif": "dépôt HLP, test prospectif",
    "portage_lots": "portage, lots ouverts le 1/12", "portage_regle_gelee": "portage, règle gelée",
    "leaders_5_min": "leaders suivis 5 minutes", "gros_ordres_8h": "gros ordres tenus 8 heures (28 jours)",
    "gros_ordres_8h_90_jours": "gros ordres tenus 8 heures (90 jours)",
}


# ====================================================================================== petites aides d'ecriture
def _fr(nombre: float, decimales: int = 1) -> str:
    return f"{nombre:.{decimales}f}".replace(".", ",")


def _signe(nombre: Any) -> str:
    return f"{float(nombre):+.2f}".replace(".", ",")


def _milliers(nombre: float) -> str:
    return f"{nombre:,.0f}".replace(",", " ")


def _jour(ms: Any) -> str | None:
    try:
        return datetime.fromtimestamp(float(ms) / 1000.0, UTC).strftime("%d/%m")
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _lire_json(chemin: Path) -> Any:
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _derniere_ligne(chemin: Path) -> str | None:
    try:
        lignes = [x.strip() for x in Path(chemin).read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
    except OSError:
        return None
    return lignes[-1][:300] if lignes else None


def _selection(expl: Mapping[str, Any]) -> str:
    if "selection_min_usd" not in expl:
        return "taille choisie selon la mémoire au premier lot"
    minimum = expl["selection_min_usd"]
    return "tous les ordres des leaders" if minimum is None else f"ordres de leaders d'au moins {_milliers(minimum)} $"


# ====================================================================================== le bilan en clair
def _verdict_lisible(expl: Mapping[str, Any]) -> str | None:
    if expl.get("essais_R") is None:
        return None
    etat = {"TROP_PEU_D_ESSAIS": "pas encore jugeable", "NON_REPLIQUEE": "non répliquée", "TEMOINS_ABSENTS": "témoins absents",
            "REPLIQUEE": "répliquée sur les jours d'apprentissage (pas encore une preuve)"}.get(str(expl.get("verdict_R")), "pas encore jugée")
    texte = (f"Hypothèse des durées longues (écrite d'avance) : {expl['essais_R']} essai{'s' if int(expl['essais_R']) > 1 else ''} "
             f"sur {juge.HYPOTHESE['essais_min']} dans sa région, {etat}.")
    jours, exiges = expl.get("jours_actifs_max"), juge.HYPOTHESE["jours_actifs_min"]
    if jours is not None and jours < exiges:
        texte += f" Ce corpus n'offre que {jours} jours actifs, il en faut {exiges} : elle se jugera sur un corpus plus long."
    return texte


def _en_ce_moment(etat: Mapping[str, Any], action: Mapping[str, Any]) -> str:
    expl = etat.get("exploration") or {}
    if action["action"] == "EXPLORER":
        duree = expl.get("duree_lot_s")
        return (f"Je cherche : lot n° {int(expl.get('lots') or 0) + 1} du moteur sur le corpus du {expl.get('du')} au "
                f"{expl.get('au')} ({_selection(expl)})."
                + (f" Un lot dure environ {duree / 60:.0f} min." if duree else ""))
    if action["action"] == "JUGER_EN_AVANT":
        return "Je passe les juges des tests en avant (une fois par jour ; ils répondent « trop tôt » tant que leurs jours manquent)."
    if action["action"] == "PREPARER_CORPUS":
        return ("Je prépare un corpus neuf à partir du coffre (plusieurs heures, tranche par tranche ; ce qui est fait est "
                "gardé si la fenêtre se ferme).")
    if action["action"] == "BANC_DES_HYPOTHESES":
        return ("Je cherche ailleurs : passage du banc des hypothèses (l'IA choisit les stratégies à mesurer ; chaque résultat "
                "est noté dans docs/labo/REGISTRE_DES_STRATEGIES.md et .csv).")
    return f"J'attends : {action.get('pourquoi')}."


def _ce_qui_depend_de_florent(contexte: Mapping[str, Any]) -> list[str]:
    """Les donnees que seul Florent fait entrer (certificateur, telechargement) : dites quand elles ont au moins deux
    jours de retard, avec leur date. Rien n'est affirme quand la fraicheur n'est pas connue."""
    def retard(jour: Any) -> int | None:
        try:
            return (datetime.strptime(str(contexte.get("aujourd_hui")), "%Y-%m-%d") - datetime.strptime(str(jour), "%Y-%m-%d")).days
        except ValueError:
            return None

    def court(jour: str) -> str:
        return f"{int(jour[8:10])}/{int(jour[5:7])}"

    lignes: list[str] = []
    coffre, externe = contexte.get("coffre_jusqu_au"), contexte.get("externe_jusqu_au")
    if coffre and (retard(coffre) or 0) >= 2:
        lignes.append(f"  - Le coffre s'arrête au {court(coffre)} ({retard(coffre)} jours) : les tests en avant se jugent sur le coffre, et "
                      "seul le certificateur y fait entrer des jours.")
    if externe and (retard(externe) or 0) >= 2:
        lignes.append(f"  - Les prix externes s'arrêtent au {court(externe)} ({retard(externe)} jours) : le jugement du portage (règle "
                      "gelée, jours à partir du 3/12) attend leur téléchargement.")
    return lignes


#: Les mesures de la recherche faites HORS du moteur, dans l'ordre ou elles se lisent : fichier de resultat -> titre.
MESURES_HORS_MOTEUR = (
    ("MARCHES_FRAIS_REDUITS_RESULTAT.json", "Copier les leaders sur ces marchés"),
    ("RETOUR_APRES_MOUVEMENT_RESULTAT.json", "Traiter contre un mouvement rapide"),
    ("RETOUR_PAR_SEANCE_RESULTAT.json", "Le même, séance par séance"),
    ("LIQUIDITE_FRAIS_REDUITS_RESULTAT.json", "Être celui d'en face (ordre passif, en moyenne)"),
    ("FIN_DE_FILE_RESULTAT.json", "L'épreuve « fin de file »"),
)


def _jour_ecrit(contenu: Mapping[str, Any]) -> str:
    ecrit = str(contenu.get("ecrit_a") or "")
    return f"{ecrit[8:10]}/{ecrit[5:7]}" if len(ecrit) >= 10 else "date inconnue"


def mesures_hors_moteur(racine: Path) -> list[str]:
    """Ce que la recherche a mesure a cote du moteur (protocole ecrit d'avance, un seul regard), en clair. Une borne
    haute positive est dite telle : ce n'est pas une strategie. Un resultat absent ne s'invente pas."""
    dossier = Path(racine) / "runtime" / "reports" / "copy_vault_quant_lab" / "marches_frais_reduits"
    lignes: list[str] = []
    table = _lire_json(dossier / "TABLE_DES_FRAIS.json")
    if isinstance(table, Mapping) and isinstance(table.get("table"), Mapping):
        reduits = [float(v["multiplicateur"]) for v in table["table"].values()
                   if isinstance(v, Mapping) and v.get("reduit") is True and isinstance(v.get("multiplicateur"), (int, float))]
        if reduits:
            par_jambe = 4.5 * sorted(reduits)[len(reduits) // 2]
            lignes.append(f"- Frais mesurés le {_jour_ecrit(table)} : {len(reduits)} marchés d'actions, d'indices et de matières "
                          f"premières à {_fr(par_jambe)} pb par jambe au lieu de 4,5 sur les cryptos (soit {_fr(2 * par_jambe)} pb de "
                          "frais l'aller-retour, plus l'écart acheteur-vendeur).")
    for nom, titre in MESURES_HORS_MOTEUR:
        resultat = _lire_json(dossier / nom)
        if not isinstance(resultat, Mapping) or "conclusion" not in resultat:
            continue
        tests, conclusion = int(resultat.get("tests") or 0), str(resultat["conclusion"])
        if conclusion in ("AUCUNE_CASE", "AUCUNE_BORNE_HAUTE_POSITIVE"):
            verdict = f"rien (0 case sur {tests})"
        elif conclusion == "AUCUNE_CASE_NE_PASSE":
            verdict = f"réfutée (0 case sur {tests})"
        elif conclusion == "BORNE_HAUTE_POSITIVE":
            n = len(resultat.get("bornes_hautes_positives") or [])
            verdict = (f"borne haute positive ({n} case{'s' if n > 1 else ''} sur {tests}) : pas une stratégie, c'est le gain moyen "
                       "de tous les ordres passifs, pas celui d'un ordre servi en dernier")
        elif conclusion in ("CASES_A_GELER", "DES_CASES_PASSENT_L_EPREUVE"):
            n = len(resultat.get("cases_retenues") or resultat.get("cases_qui_passent") or [])
            verdict = f"{n} case{'s' if n > 1 else ''} sur {tests} à juger sur des jours neufs (rien n'est prouvé)"
        else:
            verdict = conclusion
        lignes.append(f"- {titre} : {verdict}, le {_jour_ecrit(resultat)}.")
    # 3/12/2026 : le funding des contrats d'actions, en coupe (tools/funding_transversal.py) a son dossier et son format.
    funding = _lire_json(Path(racine) / "runtime" / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "funding_transversal"
                         / "FUNDING_TRANSVERSAL_RESULTAT.json")
    if isinstance(funding, Mapping) and isinstance(funding.get("cases_testees"), int):
        retenues, tests = len(funding.get("retenues") or []), int(funding["cases_testees"])
        verdict = (f"rien (0 case sur {tests})" if not retenues else
                   f"{retenues} case{'s' if retenues > 1 else ''} sur {tests} à juger sur des jours neufs (rien n'est prouvé)")
        lignes.append(f"- Vendre le funding élevé des contrats d'actions, acheter le bas : {verdict}, "
                      f"le {_jour_ecrit({'ecrit_a': funding.get('mesure_le')})}.")
    # 4/12/2026 : deux mesures pré-enregistrées, chacune avec son dossier et son format (cases « retenue(s) » ou non).
    combinaisons = sorted((Path(racine) / "runtime").glob("labo_deux_phases_*/COMBINAISON_RESULTAT.json"))
    continu = (Path(racine) / "runtime" / "reports" / "copy_vault_quant_lab" / "marches_frais_reduits" / "cotation_continue"
               / "COTATION_CONTINUE_RESULTAT.json")
    for chemin, cle, titre in ((combinaisons[-1] if combinaisons else None, "bilans",
                                "Combinaison des circonstances d'un signal de leader (modèle appris en marche avant)"),
                               (continu, "resultats", "Ordre passif réajusté chaque seconde contre un mouvement rapide")):
        resultat = _lire_json(chemin) if chemin is not None else None
        if not isinstance(resultat, Mapping) or not isinstance(resultat.get(cle), Mapping) or not resultat[cle]:
            continue
        cases = [c for c in resultat[cle].values() if isinstance(c, Mapping)]
        retenues = sum(1 for c in cases if c.get("retenue") is True or c.get("retenu") is True)
        verdict = (f"réfutée (0 case sur {len(cases)})" if not retenues else
                   f"{retenues} case{'s' if retenues > 1 else ''} sur {len(cases)} à juger sur des jours neufs (rien n'est prouvé)")
        lignes.append(f"- {titre} : {verdict}, le {_jour_ecrit({'ecrit_a': resultat.get('mesure_le')})}.")
    banc = _resume_du_banc(Path(racine))
    if banc:
        lignes.append(banc)
    return lignes


#: 4/12/2026 : le banc des hypotheses (``tools/banc_des_hypotheses.py``) cherche quand le moteur a fini ; sa grammaire
#: (1 440 hypotheses, puis 2 520 avec les familles lentes au funding compte).
try:
    from hl_observer.research.banc_hypotheses import toutes_les_hypotheses as _toutes

    HYPOTHESES_DU_BANC = len(_toutes())
except Exception:  # noqa: BLE001 - la page du labo s'ecrit meme si le module manque
    HYPOTHESES_DU_BANC = 2520


def _resume_du_banc(racine: Path) -> str | None:
    """Une ligne : combien d'hypotheses le banc a mesurees, gelees, prometteuses en avant, la meilleure en confirmation
    (dite « pas une preuve ») et ou tout est note. Rien tant que le banc n'a rien mesure."""
    chemin = racine / "runtime" / "research_lab" / "banc_hypotheses" / "REGISTRE.jsonl"
    try:
        brutes = chemin.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    lignes = []
    for brut in brutes:
        try:
            lignes.append(json.loads(brut))
        except ValueError:
            continue
    mesures = {str(x.get("ident")) + ("@externe" if x.get("donnees") == "externe" else ""): x
               for x in lignes if x.get("type") == "MESURE"}
    externes = sum(1 for m in mesures.values() if m.get("donnees") == "externe")
    if not mesures:
        return None
    gelees = {str(x.get("ident")) for x in lignes if x.get("type") == "GEL"}
    avant = {str(x.get("ident")): (x.get("jugement") or {}).get("verdict") for x in lignes if x.get("type") == "EN_AVANT"}
    prometteuses = sum(1 for v in avant.values() if v == "PROMETTEUSE_EN_AVANT")

    def net(m: Mapping[str, Any], periode: str) -> float | None:
        valeur = (((m.get("bilan") or {}).get(periode) or {}).get("net_moyen_pb"))
        return float(valeur) if isinstance(valeur, (int, float)) else None

    def fr(x: float) -> str:
        return f"{x:+.2f}".rstrip("0").rstrip(".").replace(".", ",").replace("-", "−")

    # La plus SOLIDE = le meilleur « plus mauvais des deux » : une hypothese positive sur une seule periode n'est pas
    # « la meilleure » (4/12/2026 : la n° 1 faisait +39 pb en confirmation et −15 en decouverte).
    notees = [m for m in mesures.values() if net(m, "decouverte") is not None and net(m, "confirmation") is not None]
    texte = (f"- Banc des hypothèses (le labo cherche ailleurs quand le moteur a fini) : {len(mesures)} mesurées sur "
             f"{HYPOTHESES_DU_BANC:,}".replace(",", " ")
             + (f" (dont {externes} sur l'historique externe de dix mois)" if externes else "")
             + f" ; {len(gelees)} gelée{'s' if len(gelees) > 1 else ''} ; "
             f"{prometteuses} prometteuse{'s' if prometteuses > 1 else ''} en avant")
    if notees:
        m = max(notees, key=lambda x: min(net(x, "decouverte") or 0.0, net(x, "confirmation") or 0.0))
        texte += (f" ; la plus solide sur les deux périodes : « {m.get('en_clair')} » découverte {fr(net(m, 'decouverte') or 0.0)} "
                  f"pb, confirmation {fr(net(m, 'confirmation') or 0.0)} pb par trade (pas une preuve)")
    return texte + ". Tout est noté dans docs/labo/REGISTRE_DES_STRATEGIES.md (et .csv pour Excel)."


def ce_que_le_cerveau_a_appris(racine: Path) -> list[str]:
    """Le dernier passage appris par le cerveau du labo, lu dans sa memoire (``docs/labo/MEMOIRE_DU_LABO.json``).
    Rien tant qu'il n'a conclu aucun lot ; une memoire illisible ne fait jamais tomber le bilan."""
    try:
        import labo_cerveau_textes

        memoire = _lire_json(Path(racine) / "docs" / "labo" / "MEMOIRE_DU_LABO.json")
        return labo_cerveau_textes.lignes_pour_le_bilan(memoire) if isinstance(memoire, dict) else []
    except Exception:  # noqa: BLE001 - le bilan doit s'ecrire meme si la memoire du cerveau est abimee
        return []


def bilan_en_clair(etat: Mapping[str, Any], action: Mapping[str, Any], *, heure: str, contexte: Mapping[str, Any],
                   candidats: Iterable[str], mesures: Iterable[str] = (), appris: Iterable[str] = ()) -> str:
    """Ou en est le labo, pour quelqu'un qui n'a pas suivi : en clair, en dollars, sans presenter une perte en gain."""
    lignes = [f"OÙ EN EST LE LABO — {time.strftime('%d/%m/%Y')} à {heure} — PAPER, aucun ordre réel",
              "(ce fichier est réécrit par le labo à chaque étape)", "", "EN CE MOMENT", f"  {_en_ce_moment(etat, action)}", ""]
    pause = contexte.get("pause_memoire")
    if isinstance(pause, Mapping):
        depuis = (time.strftime("%H:%M", time.localtime(float(pause["depuis"])))
                  if isinstance(pause.get("depuis"), (int, float)) else "tout à l'heure")
        lignes[-1:] = [f"  EN PAUSE depuis {depuis} : il ne restait que {_fr(float(pause.get('libre_go') or 0.0))} Go de mémoire libre. "
                       f"Il reprendra seul à {_fr(float(pause.get('reprise_a_go') or 0.0))} Go ; rien n'est arrêté.", ""]
    expl = etat.get("exploration")
    lignes.append("LE MOTEUR COPY-VAULT (recherche : suivre ou contrer les ordres des leaders)")
    if expl:
        lots = int(expl.get("lots") or 0)
        lignes.append(f"  Corpus du {expl.get('du')} au {expl.get('au')}, {_selection(expl)} : "
                      + ("aucun lot fait." if not lots else "1 lot fait." if lots == 1 else f"{lots} lots faits."))
        lignes.append("  " + meilleure_strategie.phrase({"essais": int(expl.get("essais") or 0), "comptes": int(expl.get("comptes") or 0),
                                                         "positifs": int(expl.get("positifs") or 0), "meilleur": expl.get("meilleur")}))
        verdict = _verdict_lisible(expl)
        if verdict:
            lignes.append(f"  {verdict}")
        if not expl.get("ouverte"):
            lignes.append(f"  Recherche fermée sur ce corpus : {expl.get('raison') or 'remplacée'}.")
    else:
        lignes.append("  Aucun corpus prêt pour l'instant.")
    appris = list(appris)
    if appris:
        lignes += ["", "CE QUE LE LABO A APPRIS DE SES ESSAIS (chaque lot est choisi d'après les précédents ; ce n'est pas une preuve de gain)"]
        lignes += [f"  {ligne}" for ligne in appris]
    lignes += ["", "LE COMPTE PAPIER DE 100 $ ET SES CANDIDATS (rien n'est promu avant son critère écrit d'avance)"]
    lignes += [f"  {ligne}" for ligne in candidats] or ["  (aucun lu)"]
    mesures = list(mesures)
    if mesures:
        lignes += ["", "CE QUE LA RECHERCHE A MESURÉ HORS DU MOTEUR (protocole écrit d'avance, un seul regard par mesure)"]
        lignes += [f"  {ligne}" for ligne in mesures]
    neufs, remplissage = contexte.get("jours_neufs"), contexte.get("coffre_en_remplissage")
    fait = contexte.get("coffre_pct")
    avancement = f" (remplissage fait à {_fr(float(fait))} %)" if remplissage and isinstance(fait, (int, float)) else ""
    stable, scelle_a = contexte.get("coffre_utile_stable"), contexte.get("coffre_utile_scelle_a")
    if remplissage or neufs:
        lignes += ["", "LE COFFRE"]
        if remplissage and stable:
            depuis = (f" depuis le {time.strftime('%d/%m à %H:%M', time.localtime(float(scelle_a)))}"
                      if isinstance(scelle_a, (int, float)) else "")
            lignes.append(f"  Le certificateur tourne encore{avancement}, mais sur des fichiers que le corpus ne lit pas : les ordres, les "
                          f"positions et les carnets dont le labo a besoin sont scellés et n'ont plus bougé{depuis}."
                          + (f" Le coffre porte {_fr(neufs)} jours neufs : je prépare le corpus sans attendre."
                             if neufs is not None and neufs >= JOURS_NEUFS_MIN else ""))
        elif remplissage and neufs is not None and neufs >= JOURS_NEUFS_MIN:
            lignes.append(f"  Il contient déjà {_fr(neufs)} jours neufs ; je prépare le corpus neuf dès qu'il a fini de se remplir{avancement}.")
        elif remplissage:
            lignes.append(f"  Il se remplit (certificateur en marche){avancement} ; je n'y touche pas.")
        elif neufs is not None:
            lignes.append(f"  Il porte {_fr(neufs)} jour(s) de plus que le corpus ; à partir de {JOURS_NEUFS_MIN:.0f}, je prépare un corpus neuf.")
    a_faire = _ce_qui_depend_de_florent(contexte)
    if a_faire:
        lignes += ["", "CE QUI DÉPEND DE TOI (le labo ne scelle ni ne télécharge rien à ta place)", *a_faire]
    appris = [f"  - corpus du {h.get('du')} au {h.get('au')} : {_milliers(h.get('essais') or 0)} essais, "
              f"{int(h.get('positifs') or 0)} en gain — {h.get('raison') or 'remplacé par un corpus plus récent'}."
              for h in etat.get("historique") or []]
    if expl and not expl.get("ouverte") and expl.get("raison"):
        appris.append(f"  - corpus du {expl.get('du')} au {expl.get('au')} : {expl['raison']}.")
    if appris:
        lignes += ["", "CE QUE LE LABO A APPRIS", *appris]
    juges = etat.get("juges") or {}
    if juges:
        lignes += ["", f"LES JUGES DES TESTS EN AVANT (dernier passage : {etat.get('jugements_en_avant_le')})"]
        lignes += [f"  - {NOMS_DES_JUGES.get(nom, nom)} : {j.get('derniere_ligne') or 'rien affiché'}"
                   + ("" if j.get("code") in (0, 3) else f" [code {j.get('code')}]") for nom, j in juges.items()]
    lignes += ["", "Pour l'arrêter proprement : créer le fichier ARRET.txt à côté de celui-ci, ou fermer sa fenêtre.", ""]
    return "\n".join(lignes)


def _compte_papier_unique(base: Path) -> str:
    """LE compte papier de 100 USD (gele le 30/11/2026 par Florent : 50 HLP + 40 portage HYPE et ZEC + 10 de reserve),
    tel que le passage quotidien du labo l'a calcule : un seul montant en dollars, puis chaque jambe."""
    compte = _lire_json(base / "COMPTE_PAPER_UNIQUE_V2.json")
    try:
        pistes, non_mesurees = compte["pistes"], set(compte.get("pistes_non_mesurees") or [])
        gel = str(compte["gele_le"])
        jours = float(compte["jours_depuis_le_gel"])
        parts = (f"{float(pistes['hlp']['capital_usdc']):.0f} $ en HLP, {float(pistes['portage_couvert']['capital_usdc']):.0f} $ en portage "
                 f"{' + '.join(compte.get('portage_coins') or [])}, {float(pistes['reserve']['capital_usdc']):.0f} $ de réserve")

        def jambe(nom: str, cle: str) -> str:
            return f"{nom} pas encore mesuré" if cle in non_mesurees else f"{nom} {_signe(pistes[cle]['gain_usdc'])} $"

        trente = compte.get("pnl_30_jours_usdc")
        return (f"- Compte papier de {float(compte['capital_usdc']):.0f} $ ({parts} ; tenu depuis le {int(gel[8:10])}/{int(gel[5:7])}) : "
                f"{_signe(compte['pnl_usdc'])} $ après {_fr(jours)} jour{'s' if jours >= 2 else ''} "
                f"({jambe('HLP', 'hlp')} ; {jambe('portage', 'portage_couvert')}). Critère écrit d'avance : positif sur 30 jours glissants — "
                + ("pas encore 30 jours." if trente is None else f"sur les 30 derniers jours : {_signe(trente)} $."))
    except (TypeError, KeyError, ValueError, IndexError):
        return "- Compte papier de 100 $ : pas encore lu."


def candidats_du_compte_papier(racine: Path) -> list[str]:
    """Les candidats officiels du compte papier, lus sur leurs propres fichiers. Un fichier absent est dit, jamais devine."""
    base = Path(racine) / "runtime" / "reports" / "copy_vault_quant_lab"
    lignes: list[str] = [_compte_papier_unique(base)]
    try:
        marques = [json.loads(x) for x in (base / "goal2" / "HLP_PAPIER.ndjson").read_text(encoding="utf-8").splitlines() if x.strip()]
        debut, fin = marques[0], marques[-1]
        jours = (float(fin["ts_ms"]) - float(debut["ts_ms"])) / 86_400_000.0
        lignes.append(f"- Dépôt HLP (papier) : {_fr(float(debut['capital_usd']), 2)} $ → {_fr(float(fin['capital_usd']), 2)} $ "
                      f"en {_fr(jours)} jours.")
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        lignes.append("- Dépôt HLP (papier) : pas encore lu.")
    portage = base / "facteurs_marche" / "portage_elargi"
    fenetre, protocole = _lire_json(portage / "PORTAGE_ELARGI_VERDICT_FENETRE.json"), _lire_json(portage / "PORTAGE_ELARGI_EN_AVANT_PREENREGISTREMENT.json")
    en_avant = _lire_json(portage / "PORTAGE_ELARGI_VERDICT_EN_AVANT.json")
    try:
        couts = fenetre["regle"]["couts_mesures"]
        texte = (f"- Portage couvert, règle gelée : confirmée sur {int(fenetre['jours'])} jours jamais regardés "
                 f"({_signe(couts['net_total_pct'])} %, soit {_signe(couts['annualise_pct'])} $ par an pour 100 $).")
    except (TypeError, KeyError, ValueError):
        texte = "- Portage couvert, règle gelée : pas encore lu."
    if isinstance(en_avant, dict) and en_avant.get("verdict"):
        texte += f" Suivi en avant : {en_avant['verdict']}."
    elif isinstance(protocole, dict):
        with contextlib.suppress(TypeError, KeyError, ValueError):
            du = str(protocole["protocole"]["du"])
            texte += (f" Suivi en avant à partir du {int(du[8:10])}/{int(du[5:7])} : "
                      f"{int(protocole['protocole']['jours_minimum'])} jours au moins avant le jugement.")
    lignes.append(texte)
    suivi = _lire_json(portage / "SUIVI_PISTES_EN_AVANT.json")
    try:
        pistes = suivi["pistes"]
        detail = ", ".join(f"{nom} {_signe(p['net_pct_du_capital'])} % en {_fr(float(p['jours']))} j" for nom, p in pistes.items())
        lignes.append(f"- Portage, lots ouverts le 1/12 : {str(suivi.get('etat')).replace('_', ' ').lower()} "
                      f"(il faut {float(suivi['jours_minimum']):.0f} jours) — {detail}.")
    except (TypeError, KeyError, ValueError):
        lignes.append("- Portage, lots ouverts le 1/12 : pas encore lu.")
    return lignes
