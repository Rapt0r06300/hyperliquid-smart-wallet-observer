"""Rendu Markdown du registre scientifique des lois mesurées."""

from __future__ import annotations

from hl_observer.research.lois_mesurees import (
    VERDICT_CONFIRME,
    VERDICT_LIMITE,
    VERDICT_REFUTE,
    par_verdict,
)


def markdown() -> str:
    """Produit le document Markdown depuis le registre canonique."""
    icones = {VERDICT_REFUTE: "🔴", VERDICT_LIMITE: "🟠", VERDICT_CONFIRME: "🟢"}
    lignes = [
        "# Les lois mesurées — ce que NOS chiffres ont déjà tranché",
        "",
        "> Généré depuis `src/hl_observer/research/lois_mesurees.py` (source unique).",
        "> Une loi n'est pas un interdit de penser : c'est un **chiffre à battre**, avec la",
        "> **donnée** qui justifierait de rouvrir le dossier. Un argument neuf ne suffit pas.",
        "> Les verdicts de mesure sont historiques; l'autorité `active_scope` décide de l'exécution.",
        "> Carry et les autres familles désactivées restent `DISABLED_BY_SCOPE` ici.",
        "",
    ]
    sections = (
        (VERDICT_REFUTE, "Réfuté par la mesure"),
        (VERDICT_LIMITE, "Réel mais insuffisant en l'état"),
        (VERDICT_CONFIRME, "Mesure positive historique — sans autorisation d'exécution"),
    )
    for verdict, titre in sections:
        lois = par_verdict(verdict)
        if not lois:
            continue
        lignes += [f"## {icones[verdict]} {titre} ({len(lois)})", ""]
        for item in lois:
            lignes += [
                f"### {item.titre} — `{item.cle}`",
                "",
                f"- **le chiffre** : {item.chiffre}",
                f"- **mesuré le** : {item.date}",
                f"- **pour rouvrir** : {item.condition_de_reouverture}",
                f"- **où vérifier** : `{item.ou_verifier or '—'}`",
                "",
            ]
    lignes += [
        "---",
        "",
        "**Sécurité : 0 ordre réel · 0 argent réel · 0 clé privée · 0 signature · "
        "0 dépôt/retrait.**",
        "",
    ]
    return "\n".join(lignes)
