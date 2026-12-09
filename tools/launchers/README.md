# Lanceurs de support

Les lanceurs destinés au double-clic restent à la racine :

- `LANCER_COLLECTEURS_COPY_VAULT.cmd`
- `LANCER_LAB_QUANT_COPY_VAULT.cmd`
- `LANCER_HYPERSMART.cmd`
- `POUSSER-GITHUB.cmd`
- `ALINA_SYNC_COMPLETE.cmd` et `ALINA_SYNC_COMPLETE.sh`

Les scripts ci-dessous sont conservés pour les workflows, les diagnostics, la restauration et la compatibilité. Ils ne remplacent pas les quatre outils principaux. Leur bootstrap remonte de `tools/launchers/` à la racine du clone ; aucun chemin `C:\Users\...` n'est requis.
- `Alina-restore.cmd`
- `ANALYSE_HISTORIQUE_COMPLETE.cmd`
- `ANALYSER_BACKTESTS_REPLAYS.cmd`
- `ANALYSER_DONNEES_HYPERSMART.cmd`
- `BACKUP_LOCAL_ALINA.cmd`
- `CREER_ARCHIVE_PORTABLE.cmd`
- `CREER_RELEASE_COMPLETE.cmd`
- `DIAGNOSTIC_LANCEUR.cmd`
- `INSTALLER_ALINA_RUNNER_FINAL_V1.cmd`
- `INSTALLER_ALINA_RUNNER_WINDOWS.cmd`
- `LANCER_COCKPIT_ALINA.cmd`
- `LANCER_HYPERLAB.cmd`
- `LANCER_LABO_180GO.cmd`
- `LANCER_LABO.cmd`
- `LANCER_MICRO.cmd`
- `LANCER_OBJECTIF_4USD.cmd`
- `LANCER_REPLAY_176GO.cmd`
- `LANCER-CODEX-RESEARCH.cmd`
- `LANCER-RECHERCHE-14H.cmd`
- `LANCER-RECHERCHE-MISSION-BORNEE.cmd`
- `LANCER-RECHERCHE-CONTINUE-ADMIN.cmd`
- `LANCER-RECHERCHE-CONTINUE.cmd`
- `POUSSER_TOUT_LE_TRAVAIL.cmd`
- `PREPARER_DONNEES_HYPERSMART.cmd`
- `PREPARER_EXPERIENCE_FULL_COLD.cmd`
- `PREPARER_GIT_PORTABLE.cmd`
- `PREPARER_PC_ALINA.cmd`
- `RECETTE-LANCEUR.cmd`
- `RECETTE-WINDOWS.cmd`
- `REPARER_ET_POUSSER.cmd`
- `RESTORE_ALINA.cmd`
- `VERIFIER_LAB_AUTONOME_ALINA.cmd`
- `VERIFIER_REPARER_L2_LOCAL.cmd`
- `RESTORE_ALINA.sh`

- `Certificateur Coffre Fort.cmd` (utilitaire historique, relocalisé depuis la racine ; la copie de la racine, enregistrée dans `entrypoint_topology.ROOT_SUPPORT_ENTRYPOINTS`, reste le lanceur utilisé par l'opérateur, comme `SUIVI_COFFRE.cmd`, `RAPPORT-COLLECTEURS.cmd`, `Noeud-HL.cmd` et `Installer Noeud HL.cmd`)
- `Installer Noeud HL.cmd` (utilitaire historique, relocalisé depuis la racine)
- `LANCER_COLLECTEURS.cmd` (utilitaire historique, relocalisé depuis la racine)
- `Noeud-HL.cmd` (utilitaire historique, relocalisé depuis la racine)
- `RAPPORT-COLLECTEURS.cmd` (utilitaire historique, relocalisé depuis la racine)
- `SUIVI_COFFRE.cmd` (utilitaire historique, relocalisé depuis la racine)
- `SUIVI_LABO.cmd` (écran de suivi du labo, **déplacé depuis la racine le 19/11/2026** : il y vivait sans aucun rôle enregistré, ce qui laissait `test_launcher_unifie.py` rouge. Contrairement aux cinq ci-dessus, il ne garde **pas** de copie à la racine — décision de l'opérateur : un écran de suivi n'est pas un lanceur principal.)
