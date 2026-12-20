# Changements prêts, à appliquer quand leur fenêtre est fermée

Règle : on ne modifie jamais un `.cmd` pendant qu'il tourne (cmd.exe relit le fichier en cours de route).
Chaque script REFUSE tant que sa fenêtre tourne ; `--bac` l'essaie sur une copie.

| Script | Attend | Ce qu'il change | Validé le |
|---|---|---|---|
| `appliquer_lanceur_collecteurs_telecharge.py` | aucune fenêtre `LANCER_COLLECTEURS_COPY_VAULT.cmd` | double-clic de LANCER_COLLECTEURS = TELECHARGER_DONNEES.cmd, puis un nouveau passage toutes les 6 h tant que la fenêtre est ouverte (30 min si un autre téléchargement tient le verrou ; choix de Florent, 13/12 23:4x : « Lancer collecteurs cmd lancera les téléchargements ») ; la collecte en direct reste avec `--direct` ; harnais + son test ; ajoute `tests/test_lanceur_collecteurs_telecharge.py` | 13/12 23:50, copie isolée : 26 tests verts (dont 3 passages réels de la boucle) ; mutation « 30 min » détectée |
| `appliquer_aide_telecharger_donnees.py` | aucune fenêtre `TELECHARGER_DONNEES.cmd` NI `LANCER_COLLECTEURS_COPY_VAULT.cmd` (une fois patché, ce lanceur appelle TELECHARGER_DONNEES.cmd dans sa propre fenêtre) | commentaires + `--help` : jobs `sqd cryptohftdata probioticfarmer positions_api positions gionuibk`, budgets `--max-heures-chd` / `--max-heures-gionuibk` | 13/12 23:13, copie : CRLF gardés, `--help` code 0 |

Lancer depuis la racine du projet :

    tools\python\python.exe -I docs\audit\a_appliquer\appliquer_lanceur_collecteurs_telecharge.py .
    tools\python\python.exe -I docs\audit\a_appliquer\appliquer_aide_telecharger_donnees.py .

Puis : `tests/test_lanceur_collecteurs_telecharge.py` et `tests/test_tester_cmds_couvre_tout.py` ; et le lanceur
validé comme un double-clic (`--status`).

⚠ Une fois le lanceur patché, `TELECHARGER_DONNEES.cmd` est exécuté DANS la fenêtre LANCER_COLLECTEURS, qui ne
porte pas son nom : ne modifier `TELECHARGER_DONNEES.cmd` que si AUCUNE des deux fenêtres n'est ouverte (cmd.exe
relit un .cmd par position d'octet ; un fichier changé en plein passage casse ce passage).

> **PÉRIMÉ le 16/12/2026 14:5x : `appliquer_aide_telecharger_donnees.py`.** `TELECHARGER_DONNEES.cmd` a été mis à jour le 14/12 avec les mêmes informations (jobs `sqd`, `positions`, `gionuibk`…). Le script refuse donc (son ancre n'existe plus) : ne pas l'appliquer. Le 16/12, ce .cmd a reçu la garde commune `launcher_lifecycle.cmd` (test `test_every_root_cmd_registers_the_shared_guard`, 17 lanceurs).

> **DÉJÀ APPLIQUÉ le 14/12/2026 à 11:50 : `appliquer_lanceur_collecteurs_telecharge.py`** (voir `docs/audit/AVANCEMENT_OBJECTIF.md`, entrée du 14/12 11:50). Revérifié le 16/12 à 15:28 : bloc `:cv_telecharger` présent dans `LANCER_COLLECTEURS_COPY_VAULT.cmd` (CRLF propre), entrées `COLLECTEUR` (`--direct`, long) et `COLLECTEUR_telecharge` (danger) dans `tools/tester_cmds.py`, test identique à celui de ce dossier ; `tests/test_lanceur_collecteurs_telecharge.py` + `tests/test_tester_cmds_couvre_tout.py` : 26 verts ; `--status` lancé comme un double-clic : écran en 10 s, aucun collecteur démarré, aucun orphelin. Ne pas le relancer (ses ancres n'existent plus). Rien n'est supprimé de ce dossier.
