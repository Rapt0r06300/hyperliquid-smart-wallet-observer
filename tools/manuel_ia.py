"""Le manuel de l'IA du labo : ce que Claude sait, donné EN TÊTE de chaque question posée à l'IA locale (5/12/2026).

Florent : « C'est toi le cerveau de qwen3:14b lui il agit c'est tout, apprend lui tout ». Claude écrit dans
``docs/labo/MANUEL_DE_L_IA.md`` (lisible par Florent) la mission, la façon dont le labo juge, les coûts réels, ce qui est
déjà réfuté, la méthode de choix pas à pas, la façon d'écrire une raison chiffrée, des exemples et la relecture. Le banc
des hypothèses et le cerveau du moteur le placent en tête de leur consigne. Pour enseigner autre chose à l'IA, on
corrige ce fichier : il est relu à chaque question.
"""
from __future__ import annotations

from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
MANUEL = Path("docs") / "labo" / "MANUEL_DE_L_IA.md"
#: Si le fichier manque, l'essentiel reste dit (jamais une IA sans règles).
MINIMAL = ("MANUEL DE L'IA DU LABO (version minimale : le fichier docs/labo/MANUEL_DE_L_IA.md manque).\n"
           "- PAPER : aucun ordre réel. Tu ne promets aucun gain et tu n'inventes aucune donnée.\n"
           "- Lis la BORNE BASSE (le pire plausible), pas la moyenne : une belle découverte est le plus souvent de la chance.\n"
           "- Les coûts : environ 10 à 12 pb l'aller-retour sur les cryptos, environ 2,7 pb sur les marchés à frais réduits.\n"
           "- Écarte ce qu'une loi réfute déjà ; chaque « pourquoi » cite le chiffre qui décide.")


def manuel(racine: Path | None = None) -> str:
    """Le texte du manuel, relu à chaque appel (une correction prend effet à la question suivante)."""
    chemin = (racine or RACINE) / MANUEL
    try:
        texte = chemin.read_text(encoding="utf-8").strip()
    except OSError:
        return MINIMAL
    return texte or MINIMAL


def avec_manuel(role: str, racine: Path | None = None) -> str:
    """Le message « système » d'une consigne : le manuel d'abord, puis le rôle de cette question-là."""
    return manuel(racine) + "\n\n## Ta tâche maintenant\n" + role
