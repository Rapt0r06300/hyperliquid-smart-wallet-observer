"""Les mots du cerveau du labo : la consigne donnee a l'IA locale, le carnet du labo, les lignes du bilan. PAPER.

Tout ce qui est ECRIT ici vient de nombres mesures par le moteur : aucune phrase n'est redigee par l'IA, sauf son
« idee », citee entre guillemets et dite non verifiee. Aucun texte ne presente un progres sur les jours
d'apprentissage comme un gain.
"""
from __future__ import annotations

import math
import statistics
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import manuel_ia  # noqa: E402

#: En mots simples, ce que regle chaque parametre du moteur (le nom technique reste a cote : c'est lui que l'IA rend).
LIBELLES: dict[str, str] = {
    "core_notional_usd": "mise par trade",
    "probe_notional_usd": "mise de test",
    "minimum_leader_fill_notional_usd": "taille minimale de l'ordre du leader",
    "signed_depth_imbalance_minimum": "penchant du carnet exigé dans le sens du trade",
    "stop_loss_bps": "stop (perte maximale d'un trade)",
    "take_profit_bps": "prise de gain d'un trade",
    "horizon_ms": "durée de détention",
    "vault_daily_limit": "trades par leader et par jour",
    "coin_daily_limit": "trades par marché et par jour",
    "max_open_positions": "positions ouvertes en même temps",
    "daily_loss_cap_usd": "perte maximale par jour",
    "vol_target_move_frac": "mise ajustée à la volatilité",
    "overshoot_seuil_bps": "seuil d'emballement du prix",
    "max_coin_trade_share": "part maximale d'un seul marché",
    "max_vault_trade_share": "part maximale d'un seul leader",
    "max_top_positive_share": "part maximale du meilleur trade",
    "reference_lag_ms": "ancienneté tolérée du prix de référence",
    "leader_min_prior_closed_pnl_usd": "gain passé exigé du leader",
}
NOMS_DES_SOURCES = {"statistique": "statistique", "ia": "IA locale", "hasard": "hasard", "gelee": "voisins des gels",
                    "hypothese": "hypothèse écrite d'avance", "suite": "suite du moteur"}
MARQUE = "<!-- PASSAGES : le plus récent en premier -->"
ENTETE = "\n".join([
    "# Carnet du labo — ce qu'il a essayé, ce qu'il a appris",
    "",
    "Écrit par le labo lui-même (`tools/labo_cerveau.py`) après chaque série d'essais. PAPER : aucun ordre réel.",
    "",
    "- **Le chiffre à suivre** : ce que rapporte un trade après frais, en points de base (pb) de la mise ; 1 pb = 0,01 %.",
    "  Tant qu'il est négatif, aucune stratégie n'existe : ne rien faire (0 $) fait mieux.",
    "- **Qui choisit les essais** : la statistique (ce qui a le moins perdu jusqu'ici), l'IA locale (ses propositions,",
    "  vérifiées puis essayées), le hasard (pour découvrir ce que les deux autres ne voient pas), et l'hypothèse écrite",
    "  d'avance. Chaque source est notée sur ses résultats ; sa part des essais suivants en dépend.",
    "- **Niveau de preuve** : un progrès d'un passage au suivant se mesure sur les jours d'apprentissage. Ce n'est",
    "  jamais une preuve de gain : seuls les jours tenus à l'écart, puis le suivi en avant, décident.",
    "- La mémoire chiffrée correspondante : `docs/labo/MEMOIRE_DU_LABO.json`.",
    "",
    MARQUE,
    "",
])


def _fr(nombre: float, decimales: int = 1) -> str:
    return f"{nombre:.{decimales}f}".replace(".", ",")


def pb(valeur: float | None) -> str:
    return "non mesuré" if valeur is None else f"{valeur:+.1f}".replace(".", ",").replace("-", "−") + " pb"


def _compteur_entier(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def resume_preuve_apprentissage(
    meilleur_pb: Any, *, essais: Any = None, mesures: Any = None
) -> str:
    """Describe TRAIN evidence without turning missing or zero scores into losses."""
    nombre: float | None = None
    if isinstance(meilleur_pb, (int, float)) and not isinstance(meilleur_pb, bool):
        try:
            candidat = float(meilleur_pb)
        except (OverflowError, TypeError, ValueError):
            candidat = math.nan
        if math.isfinite(candidat):
            nombre = candidat

    oos_absent = "Les résultats OOS/forward ne sont pas fournis dans ce résumé."
    mention_non_preuve = "Ce résumé d’apprentissage ne constitue pas une preuve de rentabilité."
    if nombre is None:
        return (
            "Pas de résultat mesurable en apprentissage (TRAIN) dans ce résumé ; "
            "le résultat est inconnu, ce n'est pas une perte."
            f" {oos_absent} {mention_non_preuve}"
        )

    n_essais = _compteur_entier(essais)
    n_mesures = _compteur_entier(mesures)
    compteurs_valides = (
        n_essais is not None
        and n_mesures is not None
        and n_essais > 0
        and 0 < n_mesures <= n_essais
    )
    compteurs_incoherents = (
        (essais is not None and n_essais is None)
        or (mesures is not None and n_mesures is None)
        or (
            n_essais is not None
            and n_mesures is not None
            and n_mesures > n_essais
        )
    )

    if nombre > 0:
        conclusion = (
            f"TRAIN uniquement : le meilleur score mesuré est {pb(nombre)} ; "
            "c'est exploratoire uniquement."
        )
    elif nombre == 0:
        conclusion = (
            f"TRAIN : résultat mesuré nul ({pb(nombre)}) ; aucun avantage positif "
            "n'est mesuré, sans démontrer une perte."
        )
    elif compteurs_valides and n_mesures == n_essais:
        conclusion = (
            f"TRAIN : les {n_essais} essais mesurés sont négatifs ; meilleur score "
            f"{pb(nombre)}. Ce constat ne valide pas les résultats OOS/forward."
        )
    elif compteurs_valides:
        non_mesures = n_essais - n_mesures
        conclusion = (
            f"TRAIN : {n_mesures}/{n_essais} essais mesurés ; le meilleur score est "
            f"{pb(nombre)}. {non_mesures} essais non mesurés, donc on ne conclut pas "
            "sur l'ensemble du lot."
        )
    else:
        conclusion = (
            f"TRAIN : le meilleur score mesuré est négatif ({pb(nombre)}), mais le "
            "nombre d'essais non mesurés n'est pas établi ; on ne conclut pas que tous perdent."
        )

    if compteurs_incoherents:
        conclusion += " Les compteurs fournis sont incomplets ou incohérents."
    return f"{conclusion} {oos_absent} {mention_non_preuve}"


def dire_valeur(nom: str, valeur: Any) -> str:
    """Une valeur de reglage, en mots : 3600000 -> « 1 h », 1000000.0 -> « désactivé »."""
    if not isinstance(valeur, (int, float)) or isinstance(valeur, bool):
        return str(valeur)
    if nom.endswith("_ms"):
        secondes = valeur / 1000.0
        if secondes >= 3600:
            return f"{_fr(secondes / 3600, 0 if secondes % 3600 == 0 else 1)} h"
        return f"{secondes / 60:.0f} min" if secondes >= 60 else f"{secondes:.0f} s"
    if abs(valeur) >= 1e5:
        return "désactivé" if valeur > 0 else "aucun filtre"
    if nom.endswith("_usd"):
        return f"{valeur:.0f} $"
    if nom.endswith("_bps"):
        return f"{valeur:.0f} pb"
    if nom.endswith("_share"):
        return f"{100 * valeur:.0f} %"
    if nom == "vol_target_move_frac":
        return "non" if valeur == 0 else f"oui, cible {_fr(100 * valeur, 1)} %"
    return _fr(valeur, 2).rstrip("0").rstrip(",") if isinstance(valeur, float) and valeur != int(valeur) else f"{valeur:.0f}"


def classement(lecon: Mapping[str, Any]) -> tuple[list[list[Any]], list[list[Any]]]:
    """Les groupes de valeurs d'un reglage, du MEILLEUR au PIRE (mediane par trade), puis ceux jamais notes assez."""
    groupes = lecon.get("groupes") or []
    notes = sorted((g for g in groupes if g.get("mediane") is not None), key=lambda g: -float(g["mediane"]))
    return [list(g["valeurs"]) for g in notes], [list(g["valeurs"]) for g in groupes if g.get("mediane") is None]


def _ecrire_groupe(valeurs: Sequence[Any]) -> str:
    return str(valeurs[0]) if len(valeurs) == 1 else "{" + ", ".join(str(v) for v in valeurs) + "}"


def dire_plage(nom: str, valeurs: Sequence[Any]) -> str:
    """Un groupe de valeurs, en mots : « 30 s à 2 min », ou la valeur seule."""
    if len(valeurs) == 1:
        return dire_valeur(nom, valeurs[0])
    return f"{dire_valeur(nom, valeurs[0])} à {dire_valeur(nom, valeurs[-1])}"


# ====================================================================================== la consigne de l'IA
#: Les facons de questionner le modele : seule la DERNIERE consigne change, les lecons donnees sont les memes. Le banc
#: d'essai (``tools/labo_ia_banc.py``) les compare sur la vraie tache du labo ; la meilleure est mise en service.
STYLES: dict[str, str] = {
    "actuel": ("CONSIGNE. Propose {n} combinaisons DIFFÉRENTES : pour chaque réglage, UNE valeur exacte de sa liste. "
               "Pour les réglages à différence nette, reste le plus souvent dans le meilleur groupe. Pour les autres, varie "
               "franchement d'une proposition à l'autre : ne recopie pas l'ordre des listes. Pars des meilleurs essais déjà "
               "trouvés et de ce que tes propositions passées ont donné, en changeant un ou deux réglages à la fois pour "
               "voir ce qui améliore. Dans « idee », dis en une phrase ce que tu cherches."),
    "raison": ("CONSIGNE. Propose {n} combinaisons DIFFÉRENTES : pour chaque réglage, UNE valeur exacte de sa liste. Pour chacune, "
               "écris D'ABORD dans « raison », en une courte phrase, de quel meilleur essai tu pars et ce que tu changes, PUIS les "
               "valeurs. Pour les réglages à différence nette, reste dans le meilleur groupe. N'utilise jamais une valeur qui ne "
               "produit presque aucun trade. Dans « idee », dis en une phrase ce que tu cherches."),
    "voisinage": ("CONSIGNE. Propose {n} combinaisons DIFFÉRENTES en partant des MEILLEURS ESSAIS ci-dessus : recopie le n° 1 en "
                  "changeant UN SEUL réglage (une valeur voisine dans sa liste), puis encore le n° 1 en changeant un AUTRE réglage, "
                  "puis fais de même avec le n° 2, le n° 3, et ainsi de suite. Pour un réglage à différence nette, ne sors pas du "
                  "meilleur groupe. N'utilise jamais une valeur qui ne produit presque aucun trade. Dans « idee », dis en une phrase "
                  "ce que tu cherches."),
}


def schema_des_propositions(noms: Sequence[str], domaines: Mapping[str, Sequence[Any]], *, combien: int,
                            style: str = "actuel") -> dict[str, Any]:
    """Le format impose a l'IA : chaque reglage ne peut prendre QUE les valeurs du domaine du moteur. Avec la facon
    « raison », chaque proposition commence par une courte phrase (le modele raisonne AVANT de donner ses valeurs)."""
    reglages: dict[str, Any] = {nom: {"enum": list(domaines[nom])} for nom in noms}
    requis = list(noms)
    if style == "raison":
        reglages, requis = {"raison": {"type": "string"}, **reglages}, ["raison", *requis]
    return {"type": "object", "required": ["idee", "propositions"], "properties": {
        "idee": {"type": "string"},
        "propositions": {"type": "array", "minItems": 1, "maxItems": int(combien), "items": {
            "type": "object", "required": requis, "properties": reglages}}}}


def consigne_pour_l_ia(lecons: Mapping[str, Mapping[str, Any]], noms: Sequence[str], domaines: Mapping[str, Sequence[Any]],
                       historique: Sequence[Mapping[str, Any]], *, combien: int,
                       meilleurs: Sequence[Mapping[str, Any]] = (), notes: Sequence[str] = (),
                       style: str = "actuel") -> list[dict[str, str]]:
    """Ce que le labo dit a l'IA. MESURE DU 2/12/2026 : le modele local se trompe 4 fois sur 18 quand il compare des
    chiffres, jamais quand les valeurs lui arrivent deja classees. Il ne recoit donc QUE des classements."""
    lignes = ["RÉGLAGES. Pour chacun, ses valeurs (ou groupes de valeurs voisines, entre accolades) classées de la MEILLEURE "
              "à la PIRE d'après les essais déjà faits. « différence nette » = l'écart dépasse ce que le hasard produit :"]
    muettes: list[str] = []
    for nom in noms:
        lecon = lecons.get(nom) or {}
        classes, inconnus = classement(lecon)
        marque = "différence nette" if lecon.get("net") else "pas de différence nette : explore librement"
        ligne = f"- {nom} ({LIBELLES.get(nom, nom)}) [{marque}] : " + " > ".join(_ecrire_groupe(g) for g in classes)
        if not classes:
            ligne += ", ".join(str(v) for v in domaines[nom])
        if inconnus:
            ligne += " ; jamais essayées assez : " + ", ".join(_ecrire_groupe(g) for g in inconnus)
        lignes.append(ligne)
        for groupe in lecon.get("groupes") or []:
            if (groupe.get("sans_resultat") or 0.0) >= 0.5 and int(groupe.get("essayes") or 0) >= 5:
                muettes.append(f"{nom} = {_ecrire_groupe(groupe['valeurs'])}")
    if muettes:
        lignes += ["", "VALEURS QUI NE PRODUISENT PRESQUE AUCUN TRADE (à éviter) : " + " ; ".join(muettes)]
    if meilleurs:                                    # du meilleur au moins bon : un classement, aucun chiffre a comparer
        lignes += ["", "LES MEILLEURS ESSAIS DÉJÀ TROUVÉS, du meilleur au moins bon (tous choix confondus) :"]
        lignes += [f"{rang}. " + ", ".join(f"{nom}={valeur}" for nom, valeur in essai.items())
                   for rang, essai in enumerate(meilleurs, start=1)]
    lignes += ["", "TES PROPOSITIONS PASSÉES ET LEUR RÉSULTAT MESURÉ :"]
    if historique:
        for passee in historique:
            reglages = ", ".join(f"{nom}={valeur}" for nom, valeur in (passee.get("proposition") or {}).items())
            lignes.append(f"- {reglages} : {passee.get('verdict')}")
    else:
        lignes.append("- aucune encore : c'est ta première série.")
    if notes:                                        # ce qu'elle s'est ecrit a elle-meme apres ses lots precedents
        lignes += ["", "TES NOTES (écrites par toi après tes lots précédents) :"] + [f"- {note}" for note in notes]
    lignes += ["", STYLES[style].format(n=int(combien))]
    return [
        {"role": "system", "content": manuel_ia.avec_manuel(
            "Tu aides uniquement le laboratoire Copy-Vault à choisir ses prochains essais, "
            "en PAPER/read-only : tu proposes des paramètres de recherche, tu ne passes jamais "
            "d'ordre et tu ne peux jamais promouvoir une stratégie. Le contrat de référence est "
            "de 100 USD, levier x1, exposition brute maximale de 100 USD. Copy-Vault suit les "
            "décisions observées de leaders, mais le but est le PnL net robuste du portefeuille "
            "après frais, spread, slippage et autres coûts applicables, pas de gagner sur chaque "
            "trade : des trades perdants sont normaux. Les essais actuels se classent à taille de "
            "mise égale sur le résultat net par trade, car les mesures montrent qu'un classement "
            "en dollars par jour favorise la réduction de la mise. Si aucune configuration ne "
            "montre un résultat net positif suffisamment étayé, le meilleur essai reste seulement "
            "le moins mauvais et ne prouve aucun edge ; ne présente jamais une perte comme un "
            "profit. Propose des hypothèses admissibles dans les domaines fournis ; le moteur, et "
            "lui seul, mesure les résultats et applique les garde-fous. Réponds uniquement avec "
            "le JSON demandé.")},
        {"role": "user", "content": "\n".join(lignes)},
    ]


#: Le format de la lecon que l'IA s'ecrit a elle-meme apres un lot.
#: 4/12/2026 (n° 329) : la leçon vient avec ses AFFIRMATIONS (réglage, valeur préférée), que le labo vérifie.
SCHEMA_DE_LA_LECON = {"type": "object", "required": ["lecon", "affirmations"], "properties": {
    "lecon": {"type": "string"},
    "affirmations": {"type": "array", "items": {"type": "object", "required": ["reglage", "valeur"], "properties": {
        "reglage": {"type": "string"}, "valeur": {"type": ["number", "string"]}}}}}}


def consigne_de_bilan_pour_l_ia(verdicts: Sequence[Mapping[str, Any]], meilleurs: Sequence[Mapping[str, Any]],
                               mesures: Mapping[str, Mapping[str, Any]] | None = None) -> list[dict[str, str]]:
    """Apres un lot : l'IA relit le verdict de SES propositions et s'ecrit une lecon courte pour la suite."""
    lignes = ["TES PROPOSITIONS DE CE LOT ET LEUR RÉSULTAT MESURÉ (bonne = dans le meilleur quart du lot) :"]
    for passee in verdicts:
        reglages = ", ".join(f"{nom}={valeur}" for nom, valeur in (passee.get("proposition") or {}).items())
        lignes.append(f"- {reglages} : {passee.get('verdict')}")
    if meilleurs:
        lignes += ["", "LES MEILLEURS ESSAIS DU LABO, du meilleur au moins bon (tous choix confondus) :"]
        lignes += [f"{rang}. " + ", ".join(f"{nom}={valeur}" for nom, valeur in essai.items())
                   for rang, essai in enumerate(meilleurs, start=1)]
    nets = [(nom, m) for nom, m in (mesures or {}).items() if m.get("net")]
    if nets:
        lignes += ["", "CE QUE LE LABO A MESURÉ (effets nets, au-dessus du bruit ; résultat médian par trade, en pb) :"]
        for nom, m in nets:
            bon, pire = m["groupes"][m["meilleur"]], m["groupes"][m["pire"]]
            lignes.append(f"- {LIBELLES.get(nom, nom)} ({nom}) : perd le MOINS avec {bon['valeurs']} ({bon['mediane']:.1f}), "
                          f"le PLUS avec {pire['valeurs']} ({pire['mediane']:.1f})")
    lignes += ["", "Écris UNE leçon courte (une phrase) que tu veux te rappeler pour tes prochaines propositions : ce qui "
               "distingue tes bonnes propositions des mauvaises, ou ce que les meilleurs essais ont et que les tiennes n'avaient pas.",
               "Puis, dans « affirmations », chaque réglage dont parle ta leçon avec la valeur que tu préfères (une valeur de son "
               "domaine). Le laboratoire vérifie chaque affirmation contre SES MESURES : une leçon contraire aux mesures est rejetée."]
    return [
        {"role": "system", "content": manuel_ia.avec_manuel(
            "Tu aides un laboratoire de trading SUR PAPIER (aucun ordre réel). Tu as proposé des réglages ; le laboratoire les a "
            "essayés sur des données réelles. Tu t'écris une note pour faire mieux la prochaine fois. Réponds uniquement avec le JSON demandé.")},
        {"role": "user", "content": "\n".join(lignes)},
    ]


# ====================================================================================== le carnet et le bilan
def _qui_a_le_mieux_choisi(par_source: Mapping[str, Mapping[str, Any]]) -> str:
    return " ; ".join(f"{NOMS_DES_SOURCES.get(source, source)} {ligne['dans_le_meilleur_quart']} sur {ligne['essais']}"
                      for source, ligne in sorted(par_source.items()))


def ce_qui_marche_en_mots(lecons: Mapping[str, Mapping[str, Any]], ordre: Sequence[str], *, combien: int = 4) -> list[str]:
    """Les lecons NETTES (``ordre`` = les reglages dont l'ecart depasse le bruit) : meilleur groupe contre pire groupe."""
    phrases = []
    for nom in list(ordre)[:combien]:
        lecon = lecons[nom]
        meilleur, pire = lecon["groupes"][lecon["meilleur"]], lecon["groupes"][lecon["pire"]]
        phrases.append(f"{LIBELLES.get(nom, nom)} (`{nom}`) : {dire_plage(nom, meilleur['valeurs'])} ({pb(meilleur['mediane'])}) "
                       f"plutôt que {dire_plage(nom, pire['valeurs'])} ({pb(pire['mediane'])})")
    return phrases


def ce_qui_ne_produit_rien(lecons: Mapping[str, Mapping[str, Any]], *, seuil: float = 0.5, essayes_min: int = 5) -> list[str]:
    return [f"{LIBELLES.get(nom, nom)} à {dire_plage(nom, groupe['valeurs'])} ({100 * groupe['sans_resultat']:.0f} % des "
            f"{groupe['essayes']} essais sans assez de trades)"
            for nom, lecon in sorted(lecons.items()) for groupe in lecon.get("groupes") or []
            if (groupe.get("sans_resultat") or 0.0) >= seuil and int(groupe.get("essayes") or 0) >= essayes_min]


def reglages_nets(lecons: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Les reglages dont l'ecart depasse le bruit, du plus net au moins net (relu depuis la memoire du labo)."""
    return sorted((nom for nom, lecon in lecons.items() if lecon.get("net")),
                  key=lambda nom: -float(lecons[nom].get("ecart") or 0.0) / max(float(lecons[nom].get("bruit") or 0.0), 1e-9))


def entree_du_carnet(bilan: Mapping[str, Any], lecons: Mapping[str, Mapping[str, Any]], ordre: Sequence[str]) -> str:
    """Un passage du labo, en clair, ecrit a partir des seuls nombres mesures."""
    avant, ia = bilan.get("avant") or {}, bilan.get("ia") or {}
    essais_par_source = ", ".join(f"{NOMS_DES_SOURCES.get(source, source)} {ligne['essais']}"
                                  for source, ligne in sorted((bilan.get("par_source") or {}).items()))
    lignes = [
        f"## Passage du {bilan['heure']} — lot n° {bilan['lot']} du cerveau (corpus {bilan.get('corpus') or bilan.get('campagne')}, "
        f"{avant.get('essais', 0)} essais avant lui)",
        "",
        f"- **Essais du lot** : {bilan['essais_du_lot']} ({essais_par_source}).",
        *(f"- **Gelé (positif, même minime ; jours d'apprentissage, pas une preuve)** : {g['id']}, "
          f"{g['usd_par_jour']:+.3f} $ par jour sur {g['trades']} trades." for g in (bilan.get("gels_positifs") or [])),
        *(f"- **Nouveau gel (exploratoire, pas une preuve)** : {f['gel']}, voisin du gel {f['parent']} "
          f"({f['reglage']} : {f['de']} → {f['a']})." for f in (bilan.get("filiation") or [])),
        f"- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot {pb(bilan.get('mediane_pb_du_lot'))}, "
        f"meilleur du lot {pb(bilan.get('meilleur_pb_du_lot'))}. Avant ce lot : médiane {pb(avant.get('mediane_pb'))}, "
        f"meilleur {pb(avant.get('meilleur_pb'))} sur {avant.get('essais', 0)} essais.",
        f"- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : {_qui_a_le_mieux_choisi(bilan.get('par_source') or {})}.",
    ]
    if bilan.get("lots_sans_progres"):
        lignes.append(f"- **Progrès** : aucun depuis {bilan['lots_sans_progres']} lot(s) ; le meilleur résultat par trade reste "
                      f"{pb(bilan.get('meilleur_pb'))}.")
    else:
        lignes.append(f"- **Progrès** : le meilleur résultat par trade passe à {pb(bilan.get('meilleur_pb'))}.")
    marche = ce_qui_marche_en_mots(lecons, ordre)
    if marche:
        lignes.append("- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : " + " ; ".join(marche) + ".")
    else:
        lignes.append("- **Ce qui perd le moins pour l'instant** : aucun réglage ne fait de différence nette. Les écarts "
                      "entre valeurs restent dans ce que le hasard produit ; il faut plus d'essais, ou il n'y a rien à trouver ici.")
    rien = ce_qui_ne_produit_rien(lecons)
    if rien:
        lignes.append("- **Ce qui ne produit rien** : " + " ; ".join(rien[:6]) + ".")
    if ia.get("etat") == "OK":
        exactes = ia.get("exactes")
        telles = "" if exactes is None else (f" ({exactes} telles quelles, les autres sur le point le plus proche de la "
                                              f"suite du moteur)" if exactes < int(ia.get("retenues") or 0) else " (toutes telles quelles)")
        lignes.append(f"- **L'IA locale** ({ia.get('modele')}) : {ia.get('retenues', 0)} propositions essayées{telles}, "
                      f"{ia.get('refusees', 0)} refusées car hors du domaine, {ia.get('contraires', 0)} écartées par le labo car "
                      f"contraires à ce qu'il a déjà mesuré, réponse en {_fr(float(ia.get('duree_s') or 0), 0)} s. "
                      f"Son idée (ses mots, non vérifiés) : « {ia.get('idee') or 'non dite'} ».")
    elif ia:
        lignes.append(f"- **L'IA locale** : pas de proposition pour ce lot ({ia.get('etat')}) ; le lot s'est fait sans elle.")
    if bilan.get("ia_lecon"):
        lignes.append(f"- **L'IA a noté pour elle-même** (ses mots ; depuis le 4/12, gardés seulement si le labo les a vérifiés "
                      f"contre ses mesures ; elle les relira avant ses prochaines propositions) : « {bilan['ia_lecon']} ».")
    if bilan.get("ia_lecon_rejetee"):
        rejet = bilan["ia_lecon_rejetee"]
        lignes.append(f"- **Leçon de l'IA REJETÉE par le labo** ({rejet.get('raison')}) : « {rejet.get('lecon')} ». "
                      "Elle n'est pas gardée ; l'IA lira ce rejet avant ses prochaines propositions.")
    lignes.append(
        "- **Niveau de preuve** : "
        + resume_preuve_apprentissage(
            bilan.get("meilleur_pb"),
            essais=bilan.get("essais_du_lot"),
            mesures=bilan.get("notes_du_lot"),
        )
    )
    return "\n".join(lignes) + "\n"


def lignes_pour_le_bilan(memoire: Mapping[str, Any]) -> list[str]:
    """Ce que le pilote affiche dans « OU EN EST LE LABO » : le dernier passage appris, en quelques lignes."""
    lots = [lot for campagne in (memoire.get("campagnes") or {}).values() for lot in campagne.get("lots") or []]
    if not lots:
        return []
    dernier = max(lots, key=lambda lot: str(lot.get("conclu_le") or ""))
    lignes = [f"Dernier lot appris (n° {dernier.get('lot')} du cerveau) : chaque trade rapporte {pb(dernier.get('mediane_pb_du_lot'))} après frais "
              f"(médiane), meilleur réglage {pb(dernier.get('meilleur_pb'))}. Il faut dépasser 0.",
              f"Qui choisit le mieux (essais dans le meilleur quart) : {_qui_a_le_mieux_choisi(dernier.get('par_source') or {})}."]
    lignes.append(
        resume_preuve_apprentissage(
            dernier.get("meilleur_pb"),
            essais=dernier.get("essais_du_lot", dernier.get("essais")),
            mesures=dernier.get("notes_du_lot", dernier.get("notes")),
        )
    )
    lecons = memoire.get("lecons") or {}
    marche = ce_qui_marche_en_mots(lecons, reglages_nets(lecons), combien=2)
    lignes.append("Ce qui perd le moins : " + (" ; ".join(marche) if marche else "aucun réglage ne fait de différence nette pour l'instant") + ".")
    lignes.append("Le carnet complet : docs/labo/CARNET_DU_LABO.md")
    return lignes


def mediane(valeurs: Sequence[float]) -> float | None:
    return statistics.median(valeurs) if valeurs else None
