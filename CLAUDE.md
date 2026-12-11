# CLAUDE.md — Alina Smart Flow

Dernière mise à jour : **2026-11-19**.

Ce fichier est volontairement **court**. Claude Code le charge à chaque session ; les détails permanents communs à tous les agents vivent dans `AGENTS.md` et la spec canonique.

## Avant toute modification

Lis dans cet ordre :

1. `SECURITY.md`
2. `AGENTS.md`
3. `docs/superpowers/specs/2026-09-25-manual-phase-orchestrator-design.md`
4. le HEAD courant et uniquement les fichiers/callers/tests/workflows utiles au bloc traité

Ne reconstruis pas l'état du projet depuis de vieux rapports ou conversations si le HEAD, les manifests ou les receipts fournissent l'état réel.

## Autorité

Ordre pratique :

`SECURITY.md > spec canonique > HEAD réel > AGENTS.md > CLAUDE.md > README.md`

La spec canonique est unique et se met à jour **en place**.

Ne crée jamais de nouvelle spec `V6.x`, `final`, `vNext`, `bis` ou parallèle.

## Repositories

Principal :

`Rapt0r06300/hyperliquid-smart-wallet-observer` — `main`

Runtime actif :

`src/hl_observer/`

Dataset/data plane :

Le dépôt de données externe est retiré. Code, collecte et preuves durables utilisent uniquement `Rapt0r06300/hyperliquid-smart-wallet-observer` — `main`.

`hyper_smart_observer/` est legacy/compatibilité : ne pas y construire une nouvelle architecture.

## Mission et scope

Famille économique active unique : **Copy-Vault**.

`Lead-Lag / Cross-Venue / arbitrage / Carry / Funding Carry / shadow / research-only = DISABLED_BY_SCOPE` pour simulation, labo, replay/backtest, OOS/forward, preuve PnL, certification et scoreboard. Préserver leur code et leurs preuves sans les exécuter. Aucune variable d'environnement ne peut élargir le scope.

**Exception du 11/12/2026** (décision déléguée par Florent : « Je te laisse choisir […] Peut-être que copie volt ne suffit pas ») : les **juges EN AVANT PAPER** du portage (Carry) et de HLP repassent, liste fermée `FORWARD_PAPER_JUDGES` de `src/hl_observer/strategies/active_scope.py`. Ils jugent leurs suivis écrits d'avance (`goal2_hlp.py` papier/prospectif, `portage_suivi_en_avant.py`, `portage_regle_gelee_en_avant.py`, `portage_marge_portefeuille_en_avant.py`), rien d'autre : ni moteur, ni intention d'ordre, ni PnL officiel, ni scoreboard. Le périmètre canonique reste `copy_vault` seul.

Capital paper opérationnel : **100 USD**. Il vient d'**une seule source**,
`PAPER_EQUITY_USD` dans `src/hl_observer/contrat_paper.py` : ne jamais recopier
la valeur dans du code ni dans un test (un nombre recopié devient faux au
prochain changement de contrat).

**Aucun objectif chiffré n'est actif.** L'objectif est de maximiser le PnL net
causal reproductible, sans cible fixe, sans plafond de profit ni seuil terminal,
sous contraintes de risque, coûts, drawdown, exposition, liquidité et capacité.
Le repère historique **+5 USD NET/jour** n'est qu'une référence d'affichage,
jamais une gate ; les anciennes références à 200 ou 350 USD paper sont
historiques et inactives, et ne peuvent pas assouplir les gates.

Les statuts honnêtes restent :

`PROVEN / PROMISING / MORE_DATA / UNMEASURABLE / REJECTED`.

Ne jamais modifier les coûts, les gates ou la méthodologie pour fabriquer un résultat positif.

## Repères opérateur à retenir

- Travail local directement dans `C:\Users\flo\Desktop\Projet invest` ; aucun worktree.
- `LANCER_COLLECTEURS_COPY_VAULT.cmd` collecte ; `LANCER_LAB_QUANT_COPY_VAULT.cmd` cherche et archive les améliorations par replay/backtest ; `LANCER_HYPERSMART.cmd` est le moteur avec affichage de simulation.
- `POUSSER-GITHUB.cmd` réconcilie/pousse le code sans force ; AlinaSync (`ALINA_SYNC_COMPLETE.cmd`) gère les shards SAFE.
- À la racine, garder ces quatre lanceurs, AlinaSync (`ALINA_SYNC_COMPLETE.cmd` et `.sh`) et les appoints **enregistrés** : `Certificateur Coffre Fort.cmd` (manuel), `CERTIFIER_EN_CONTINU.cmd` (alias manuel en une passe), `SUIVI_COFFRE.cmd`, `RAPPORT-COLLECTEURS.cmd`, `RATTRAPAGE.cmd`, `ETA_COLLECTE.cmd`, `COFFRE_DONNEES_EXTERNES.cmd` (données externes gratuites recoupées → coffre, étiquetées `EXTERNE`), `Noeud-HL.cmd`, `Installer Noeud HL.cmd`. **Tout autre `.cmd` à la racine est interdit** — la liste est fixée par `tests/test_launcher_unifie.py`. Le reste va sous `tools/launchers/`; la portabilité signifie qu'un clone fonctionne depuis son propre chemin.
- Le funding est **mesuré**, plus supposé : `copy_vault_funding_realise` chiffre le portage réellement payé depuis les règlements horaires observés du coffre. Un règlement manquant reste `UNMEASURABLE` avec sa raison — jamais un zéro favorable. **Un seul règlement par coin et par heure** : le coffre dédoublonne ruban par ruban, pas entre sources (444 073 doublons d'Alina le 23/11) ; Alina passe avant une source externe.
- **Coffre : rien n'est jamais redéposé ni perdu.** Le certificateur dédoublonne ruban par ruban, pas entre sources : une rotation ou une session sans preuve d'état est `A_PROUVER` (preuve par identité : `tools/prouver_scellement.py`), jamais rescellée à l'aveugle. Compression = archive gzip **par blocs indexée** (`datasets/archive_gzip_blocs.py`, relue à l'offset), vérifiée octet par octet avant de retirer le clair ; jamais sur un ruban qu'un écrivain relit. Recensement de tout le projet : `sceller_coffre_local.py --recensement` → `COUVERTURE_PROJET.json`. Quarantaine réparable : `tools/reparer_quarantaine.py` (recertifie, vérifie l'identité au coffre).
- Le labo ne doit jamais fabriquer de PnL. Les candidats restent distincts d'une preuve ; la chaîne canonique OOS/forward/PNL_PROOF décide.

## Sécurité non négociable

Alina reste :

**PAPER / READ-ONLY / FAIL-CLOSED**

Interdit :

- ordre réel ;
- ordre testnet ;
- `/exchange` opérationnel ;
- clé privée / seed / mnemonic ;
- signature ;
- dépôt / retrait / transfert ;
- activation d'un chemin réel par SDK tiers.

Doctrine runtime :

`HL_ENABLE_MAINNET_EXECUTION=0`

`HL_ENABLE_TESTNET_EXECUTION=0`

Une donnée absente, stale, contradictoire ou incertaine reste inconnue/partielle : jamais de zéro ou timestamp inventé.

## Work/GitHub : cloud uniquement

Pour une mission Work Cloud ou GitHub :

- GitHub-hosted uniquement ;
- aucun self-hosted runner ;
- ne jamais utiliser, réveiller ou dépendre du PC utilisateur ;
- aucun SSH/tunnel/service/fichier local utilisateur requis.

Les anciens workflows self-hosted/PC présents dans l'historique sont des artefacts désactivés : ne jamais les réactiver.

## Architecture à réutiliser

Le control plane existe déjà sous :

`src/hl_observer/control_plane/`

avec notamment phase state/controller, phase CLI, resumable campaigns, dispatch receipts, campaign adapters, typed events et module PnL proof.

Phases :

`IDLE -> COLLECT -> ANALYZE`

Analyse :

`DRAIN -> QUALITY -> REPLAY -> BACKTEST -> OOS -> FORWARD_PAPER -> PNL_PROOF -> SCOREBOARD -> DONE`

Ne crée pas de deuxième orchestrateur, phase controller, replay engine, PnL engine, ledger, RiskEngine, scoreboard ou Dataset system.

## Quota minimal

Par défaut : **un seul agent principal**.

Pas de swarm/subagents/multi-agent sauf demande explicite de l'utilisateur.

Privilégie :

- `git`
- `rg/grep`
- scripts/parsers
- JSON/jq
- hashes/checksums
- calculs déterministes
- tests/replays/backtests déterministes

Ne relis pas la spec entière après chaque étape. Travaille par sections ciblées.

## Mission longue

Quand l'utilisateur demande d'implémenter/finir/continuer :

- considère la demande comme une mission complète ;
- ne t'arrête pas après un plan, un fichier, un test, un commit ou une PR ;
- continue tant qu'il reste du travail autorisé et réalisable ;
- après deux échecs identiques, change de méthode ;
- si une vraie limite persiste, finis tout le travail indépendant puis laisse un checkpoint exact.

Si l'utilisateur demande explicitement **implémentation totale puis tests à la fin**, respecte cet ordre : code/wiring d'abord, campagne de validation globale ensuite. Cela ne supprime jamais les exigences finales de preuve.

## Git

`main` est la source de vérité finale.

Avant d'annoncer un travail sauvegardé ou terminé :

- relis le HEAD ;
- vérifie les fichiers réellement modifiés ;
- vérifie le diff réel ;
- refuse tout commit vide.

Évite `reset --hard`, clean/rebase destructifs et branches parallèles inutiles.

## Definition of Done

Ne déduis jamais `DONE` de la présence d'un fichier, d'un workflow vert, d'un SAFE, d'un backtest positif ou d'un commit.

La fermeture globale est celle de la spec canonique : cohérence des deux repos, data/replay evidence, OOS/forward, PnL proof, scoreboard, receipts, paper/read-only, aucun self-hosted et aucune exécution réelle atteignable.

Pour tous les détails opérationnels, suis `AGENTS.md` puis la spec canonique.

## Portage externe et vérité des preuves

Ne pas copier en aveugle. Toute idée externe est classée exactement comme `COPY_DIRECT`, `COPY_ADAPTED`, `PORT_BEHAVIOR`, `INSPIRE_ONLY`, `SKIP_WITH_REASON` ou `DEFERRED_WITH_PLAN`.

Aucun repo externe ne bypasse le RiskEngine, `PaperIntent`, les gates fail-closed ou le verdict `NO_TRADE`. Ne jamais prétendre avoir lu un fichier non lu, ni porté un comportement sans test et sans branchement vérifiable.

Jamais de promesse de PnL. Aucune donnée fabriquée. Aucun ordre réel.
