"""Le lanceur du labo sait lancer le PILOTE AUTONOME (2/12/2026).

Florent : « Ameliore a bloc le labo il doit tout gerer seul il doit etre autonome et s'ameliorer tout seul ». Le pilote
(``tools/labo_autonome.py``) est un mode du lanceur officiel, pas un labo a cote : memes variables PAPER, meme journal
de lancement, meme garde memoire -- en mode ADAPTE (« Adapte-toi toujours a ma RAM ») : le labo est mis en pause et
rend sa memoire au lieu d'etre arrete.
"""
from __future__ import annotations

from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
LANCEUR = RACINE / "LANCER_LAB_QUANT_COPY_VAULT.cmd"


def _actives() -> list[str]:
    return [x.strip() for x in LANCEUR.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.strip().lower().startswith("rem")]


def test_le_mode_autonome_est_dans_l_aiguillage_et_lance_le_pilote() -> None:
    actives = _actives()
    mode = actives.index(') else if /I "%ALINA_LAB_MODE%"=="autonome" (')
    assert mode < actives.index(') else if /I "%ALINA_LAB_MODE%"=="safe" ('), "avant le mode par defaut"
    assert actives[mode + 1].startswith('call "%~dp0tools\\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "autonomous-pilot"')
    assert actives[mode + 2] == '"%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\\labo_autonome.py" "%~dp0."'
    assert (RACINE / "tools" / "labo_autonome.py").is_file()


def test_le_mode_autonome_est_annonce_a_l_ecran_et_dans_le_message_de_mode_inconnu() -> None:
    texte = LANCEUR.read_text(encoding="utf-8")
    assert "autonome" in next(x for x in texte.splitlines() if x.strip().startswith("echo   Modes :"))
    assert "autonome" in next(x for x in texte.splitlines() if "Mode inconnu" in x)
    brut = LANCEUR.read_bytes()
    assert brut.count(b"\n") == brut.count(b"\r\n"), "lanceur Windows : fins de ligne CRLF partout"
    assert all(octet < 128 for octet in brut), "lanceur en ASCII pur : cmd.exe le lit dans la page de codes du moment"


def test_en_mode_autonome_le_garde_memoire_met_en_pause_au_lieu_d_arreter() -> None:
    """Le garde est arme AVANT l'aiguillage : la variable doit donc etre posee avant son appel, et seulement pour ce mode
    (les modes safe et once chargent 16 Go d'un bloc : les mettre en pause les laisserait suspendus sans fin)."""
    actives = _actives()
    pose = actives.index('if /I "%ALINA_LAB_MODE%"=="autonome" set "ALINA_LAB_GARDE_ADAPTE=1"')
    garde = actives.index('call "%~dp0tools\\garde_memoire_labo.cmd" "%ALINA_LAB_GARDE_MARQUEUR%"')
    assert pose < garde
    assert sum("ALINA_LAB_GARDE_ADAPTE=1" in x for x in actives) == 1, "aucun autre mode ne passe en garde adapte ici"


def test_le_double_clic_lance_le_labo_autonome() -> None:
    """11/12/2026, Florent : « Met le à la racine mais on avait déjà un labo » → UN SEUL labo à la racine. Le double-clic
    nu lance le pilote autonome (il s'adapte à la RAM) ; le moteur en continu se demande par son nom (`safe`)."""
    actives = _actives()
    assert 'if not defined ALINA_LAB_MODE set "ALINA_LAB_MODE=autonome"' in actives
    assert sum("if not defined ALINA_LAB_MODE" in x for x in actives) == 1, "un seul défaut"
    assert ') else if /I "%ALINA_LAB_MODE%"=="safe" (' in actives, "safe reste disponible par son nom"
