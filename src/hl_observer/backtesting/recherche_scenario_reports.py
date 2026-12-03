"""French recommendations and durable scenario research reports."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def recommandation(strat: str, r: dict[str, Any]) -> str:
    """La CONCLUSION en français, dérivée des résultats, jamais inventée. Quatre cas : pépite OR
    (à câbler en paper), ARGENT (à surveiller), espace épuisé (le réglage n'existe pas dans ces
    données), données insuffisantes."""
    if str(strat).strip().lower() not in {"copy", "copy_vault"}:
        return "BLOQUÉ PAR LE PÉRIMÈTRE : seule Copy-Vault est autorisée; cette famille ne peut " \
            "pas être présentée comme une stratégie économique active."
    if r.get("statut") == "DISABLED_BY_SCOPE":
        return "BLOQUÉ PAR LE PÉRIMÈTRE : aucun résultat économique n'a été calculé."
    # 21/07 — LES LOIS MESUREES : une pépite qui retombe sur un mécanisme déjà RÉFUTÉ par nos
    # chiffres le dit ICI (le chiffre à battre, pas un interdit) — sinon on ré-implémente un perdant.
    rappel = ""
    try:
        from hl_observer.research.lois_mesurees import avertissement as _avert
        a = _avert(strat)
        if a:
            rappel = " ⚠️ RAPPEL — %s" % a
    except Exception:  # noqa: BLE001 — un rappel absent ne casse jamais une recommandation
        rappel = ""
    # 22/07 — GARDE-FOU PBO : une recherche extrême peut promouvoir par pure chance. Si la
    # PROCÉDURE sur-ajuste, AUCUN « FAIS ÇA » même avec un beau net (la barre monte avec l'ambition).
    rob = r.get("robustesse") or {}
    if rob.get("pbo") is not None and rob.get("verdict") == "SUR_AJUSTE":
        return ("NE FAIS RIEN ENCORE : la recherche SUR-AJUSTE (PBO %.0f%% > 50%% sur %d essais) "
                "— le meilleur calibrage ne généralise pas hors échantillon. Élargis les données "
                "ou réduis l'espace de recherche avant de croire un promu.%s"
                % (100.0 * rob["pbo"], rob.get("n_essais") or 0, rappel))
    promus = sorted((r.get("promus") or []),
                    key=lambda p: (p.get("rang") != "OR",
                                   -float((p.get("nets") or {}).get("stress") or 0.0)))
    if promus:
        p = promus[0]
        return ("CANDIDAT EXPLORATOIRE Copy-Vault : `%s` (rang %s, nets %s%s). Ce résultat "
                "de recherche ne suffit pas à autoriser une exécution PAPER; exiger le replay "
                "canonique, OOS indépendant et forward post-gel.%s"
                % (p["config"], p.get("rang", "?"), p.get("nets"),
                   ", folds %s" % p["folds_vivants"] if p.get("folds_vivants") else "", rappel))
    if r.get("statut") == "ERREUR":
        return "PANNE À RÉPARER : ce module a explosé (%s) — envoie ça à Claude." \
            % (r.get("motif") or "?")
    if r.get("statut") == "INSUFFISANT":
        return "PATIENCE : %s — laisse les collecteurs accumuler, relance demain." \
            % (r.get("motif") or "données insuffisantes")
    essais = r.get("essais") or []
    if essais:
        pires = [e for e in essais if e.get("nets")]
        if pires and all(float(e["nets"].get("moitie_1") or 0)
                         + float(e["nets"].get("moitie_2") or 0) < 0 for e in pires):
            return ("ARRÊTE DE CHERCHER ICI : aucun réglage ne rend ce module positif dans "
                    "ces données (%d essais, tous négatifs) — le verrou actuel est la bonne "
                    "décision ; la voie passe par un AUTRE mécanisme, pas un autre réglage."
                    % len(essais))
        return ("PRESQUE : %d essais jugés, des configs frôlent les portes — regarde les "
                "presque-promus ci-dessus, et relance après 24 h de données en plus."
                % len(essais))
    if int(r.get("n_candidats") or 0) > 0 and r.get("statut") == "ESPACE_EPUISE":
        return ("LE CRIBLE A TOUT ÉLIMINÉ : sur les %d candidats, AUCUNE des ~600 combinaisons "
                "n'est même positive sur l'époque récente — ce module n'a pas de réglage, il a "
                "un verrou justifié. La voie passe par un autre mécanisme."
                % int(r["n_candidats"]))
    return "RIEN À JUGER ce tour-ci."

def _ecrire_resultats_md(root: str | Path, resultats: dict[str, Any]) -> None:
    """Le rapport COMPLET : profil de données, pépites OR/ARGENT (nets + folds), meilleurs
    presque-promus avec la porte qui les a tués, et un bloc JSON machine-lisible. Écriture atomique."""
    import datetime as _dt
    import json as _json
    import os as _os
    lignes = ["# RÉSULTATS DE RECHERCHE — replay multi-modules",
              "", "_Généré le %s. Portes : 2 moitiés purgées+embargo, coûts ×1,5, plateau "
              "des voisins ; rang OR = net>0 sur ≥3/4 folds purgés (CPCV) en plus. "
              "Crible multi-fidélité sur les grosses populations. AUCUNE promesse : une "
              "pépite est un candidat à valider en paper._"
              % _dt.datetime.now().strftime("%d/%m/%Y %H:%M"), ""]
    for strat, r in resultats.items():
        lignes.append("## Module `%s` — statut %s" % (strat, r.get("statut")))
        lignes.append("- candidats évalués : %s · essais jugés : %d"
                      % (r.get("n_candidats", "?"), len(r.get("essais") or [])))
        promus = sorted((r.get("promus") or []),
                        key=lambda p: (p.get("rang") != "OR",
                                       -float((p.get("nets") or {}).get("stress") or 0.0)))
        if promus:
            lignes.append("- **%d pépite(s)** :" % len(promus))
            for i, p in enumerate(promus[:8], 1):
                lignes.append("  %d. [%s] `%s` — nets %s%s"
                              % (i, p.get("rang", "?"), p["config"], p.get("nets"),
                                 (" · folds %s %s" % (p.get("folds_vivants"),
                                                      p.get("folds_nets"))
                                  if p.get("folds_nets") else "")))
        elif r.get("motif"):
            lignes.append("- %s" % r["motif"])
        # les presque-promus les plus instructifs (la porte tueuse est ecrite dans l'essai)
        rates = [e for e in (r.get("essais") or [])
                 if e.get("verdict") == "REJETE" and e.get("nets")]
        rates.sort(key=lambda e: float((e.get("nets") or {}).get("moitie_1") or 0.0)
                   + float((e.get("nets") or {}).get("moitie_2") or 0.0), reverse=True)
        if rates:
            lignes.append("- presque-promus (à comprendre, pas à repêcher) :")
            for e in rates[:3]:
                lignes.append("  - `%s` — nets %s%s"
                              % (e["config"], e.get("nets"),
                                 " · %s" % e["instabilite"] if e.get("instabilite") else ""))
        if r.get("honnetete"):
            lignes.append("- ⚠️ %s" % r["honnetete"])
        lignes.append("- **👉 RECOMMANDATION : %s**" % recommandation(strat, r))
        lignes.append("")
    lignes.append("## En une phrase par module")
    lignes.append("")
    for strat, r in resultats.items():
        lignes.append("- **%s** → %s" % (strat, recommandation(strat, r)))
    lignes.append("")
    lignes.append("<!-- JSON_RESULTATS")
    lignes.append(_json.dumps(
        {s: {k: v for k, v in r.items() if k != "essais"} for s, r in resultats.items()},
        ensure_ascii=False, default=str))
    lignes.append("-->")
    p = Path(root) / "runtime" / "replay" / "RESULTATS_RECHERCHE.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".md.tmp")
    tmp.write_text("\n".join(lignes), encoding="utf-8")
    _os.replace(tmp, p)

def _ecrire_pepites(root: str | Path, resultats: dict[str, Any]) -> None:
    lignes = ["# PÉPITES — recherche de scénarios par module", "",
              "_Replay sur données enregistrées : un PROMU a survécu à deux moitiés "
              "temporelles disjointes (embargo), aux coûts ×1,5 et au plateau des voisins. "
              "Ce n'est PAS une promesse de PnL : c'est un candidat à valider en paper._", ""]
    for strat, r in resultats.items():
        lignes.append("## %s — %s" % (strat, r.get("statut")))
        promus = sorted((r.get("promus") or []),
                        key=lambda p: float((p.get("nets") or {}).get("stress") or 0.0),
                        reverse=True)
        if promus:
            lignes.append("- **%d pépite(s)**, classées par net SOUS STRESS ×1,5 :" % len(promus))
            for i, p in enumerate(promus[:5], 1):
                lignes.append("  %d. `%s` — nets %s" % (i, p["config"], p.get("nets")))
        elif r.get("gagnant"):
            lignes.append("- **PÉPITE** : `%s`" % r["gagnant"])
        if r.get("motif"):
            lignes.append("- %s" % r["motif"])
        if r.get("honnetete"):
            lignes.append("- ⚠️ %s" % r["honnetete"])
        lignes.append("- essais jugés : %d" % len(r.get("essais") or []))
        lignes.append("")
    p = Path(root) / "runtime" / "replay" / "PEPITES.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".md.tmp")
    tmp.write_text("\n".join(lignes), encoding="utf-8")
    import os as _os
    _os.replace(tmp, p)
