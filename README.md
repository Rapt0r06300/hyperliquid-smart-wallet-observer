# Alina Smart Flow

Dernière mise à jour : **2026-11-19**.

**Dataset principal** : données, manifestes, catalogues et preuves de collecte réunis dans **ce dépôt GitHub unique**, sur `main`. L'appellation historique « Dataset V2 » ne désigne pas un second dépôt actif ; les identifiants de format et les chemins techniques `v2` restent inchangés pour garantir la compatibilité.

**Moteur de recherche quantitative crypto strictement paper/read-only, conçu pour produire des preuves économiques reproductibles plutôt que de simples backtests positifs.**

Alina Smart Flow — nom historique : **HyperSmart** — collecte et normalise des données de marché réelles, reconstruit les conditions d'exécution, exécute replays/backtests/OOS/forward paper, mesure les coûts et la capacité, puis décide si un edge est réellement démontré.

> **Ligne rouge : aucune exécution réelle.**
>
> Aucun ordre mainnet. Aucun ordre testnet. Aucune clé privée. Aucune signature. Aucun dépôt, retrait ou transfert. Alina reste `PAPER / READ-ONLY / FAIL-CLOSED`.

---

## Repère opérateur permanent — Copy-Vault

Le fonctionnement attendu est organisé autour de trois blocs et de la synchronisation des données/code :

| Rôle | Lanceur de référence | Responsabilité attendue |
|---|---|---|
| Collecteurs | `LANCER_COLLECTEURS_COPY_VAULT.cmd` | Collecter les observations utiles à Copy-Vault, en préserver la provenance et les rendre admissibles SAFE avant leur usage économique. |
| Laboratoire | `LANCER_LAB_QUANT_COPY_VAULT.cmd` | Exploiter les shards SAFE importés par AlinaSync, chercher des améliorations par replay/backtest et conserver chaque essai/candidat de façon traçable et non écrasable. |
| Moteur simulé | `LANCER_HYPERSMART.cmd` | Afficher la simulation paper du bot ; son scope économique doit rester Copy-Vault seul. |
| Synchronisation du code | `POUSSER-GITHUB.cmd` | Réconcilier le code local et `main` puis pousser sans force, reset ni effacement. Ce lanceur ne transfère pas les shards. |
| Shards SAFE | AlinaSync / `ALINA_SYNC_COMPLETE.cmd` | Récupérer/restaurer les assets SAFE publiés sur GitHub, puis vérifier tailles, SHA-256 et reçus. |

À la racine restent ces quatre lanceurs, AlinaSync (`ALINA_SYNC_COMPLETE.cmd` et `.sh`) et les lanceurs d'appoint **enregistrés** : `Certificateur Coffre Fort.cmd` (certification manuelle) et `CERTIFIER_EN_CONTINU.cmd` (alias historique, une seule passe manuelle), `SUIVI_COFFRE.cmd`, `RAPPORT-COLLECTEURS.cmd`, `RATTRAPAGE.cmd`, `Noeud-HL.cmd`, `Installer Noeud HL.cmd`. **Tout autre `.cmd` à la racine est interdit** : la liste autorisée est fixée par `tests/test_launcher_unifie.py`, et un ajout non enregistré rend ce test rouge. Les outils de support sont rangés dans [`tools/launchers/README.md`](tools/launchers/README.md). « Portable » signifie qu'un clone fonctionne depuis son propre chemin local ; aucune archive séparée n'est requise pour utiliser le dépôt.

Le labo est le cerveau de recherche : chaque amélioration, même petite ou provisoire, reste inscrite avec son identité, ses données, ses paramètres et ses résultats ; les versions précédentes ne sont pas effacées lorsqu'un candidat ultérieur fait mieux. Un candidat TRAIN ou un score exploratoire n'est pas une preuve économique. **Aucun PnL, fill, coût, prix ou timestamp ne doit être inventé** ; une donnée manquante reste inconnue et peut rendre le résultat `UNMEASURABLE`.

### Nouveautés — collecte multi-IP, coffre-fort certifié, push rapide

**Lanes de collecte multi-IP (GitHub Actions).** Pour franchir les plafonds par IP
d'Hyperliquid (≈ 10 users `userFills`/IP, débit L2/poll borné), trois workflows collectent en
parallèle sur plusieurs runners = plusieurs IP distinctes, chaque lane ne suivant qu'une tranche
disjointe (`--shard-index`/`--shard-count`) :

| Workflow | Collecte | Config commitée |
|---|---|---|
| `userfills-live-lanes.yml` | fills `LIVE_WS` (WebSocket temps réel) | `config/copy_vault_leaders.json` |
| `copy-vault-poll-lanes.yml` | fills `LIVE_POLL` (REST forward causal) | `config/copy_vault_leaders.json` |
| `copy-vault-l2-lanes.yml` | carnets L2 complets + top-of-book BBO | `config/copy_vault_coins.json` |

Chaque lane publie ses observations **causales** en artefact (snapshot → high-water, forward
uniquement, gap-fill REST au reconnect, dédup par identité). `ALINA_SYNC_COMPLETE.cmd` rapatrie et
fusionne automatiquement les trois flux (dédup + gate de fraîcheur) dans `runtime/data/` via
`telecharger_fills_lanes_github.py`, `telecharger_fills_ws_lanes_github.py` et
`telecharger_l2_lanes_github.py`. Lecture seule / PAPER : endpoints publics, aucun secret, aucun ordre.

**Coffre-fort « données certifiées » (2 tiers).** `Certificateur Coffre Fort.cmd` (lancement
**manuel**, affichage étape par étape avec % et ETA) fait passer toutes les données locales par un
module de certification (`src/hl_observer/datasets/coffre_certifie.py`) : il ne garde que ce qui est
**replayable / backtestable** (il **répare** ou **salvage** ce qui est récupérable, sinon met en
**quarantaine** avec la raison — jamais de suppression silencieuse), scelle les passants en shards
gzip SHA-256 sous `runtime/coffre_certifie/` (tier **LOCAL**), et référence le tier **SAFE-cloud**
(shards certifiés publiés sur GitHub). Le labo charge les deux tiers du coffre
(`materialize_safe_workspace` → `_charger_tier_local`, SHA-256 revérifié à l'injection). **La preuve
économique reste SAFE-only par conception** : le tier LOCAL nourrit la recherche exploratoire mais ne
peut jamais être estampillé « prouvé » (aucune fausse certification).
La collecte et l'import de données externes ne déclenchent pas le Certificateur et ne purgent pas les
rubans en transit : leur certification se fait uniquement après ton double-clic sur le lanceur.

**Push rapide par défaut.** `POUSSER-GITHUB.cmd` (double-clic, sans argument) pousse désormais
**le code seul**, en quelques minutes, sans re-télécharger le corpus SAFE. L'ancien comportement
(push du code *puis* téléchargement SAFE complet) reste accessible via `--full`.

### Vitesse du laboratoire sans affaiblir les contrôles

Le lanceur conserve deux comportements distincts :

```cmd
LANCER_LAB_QUANT_COPY_VAULT.cmd       rem mode safe continu, par défaut
LANCER_LAB_QUANT_COPY_VAULT.cmd once  rem un passage borné puis sortie
LANCER_LAB_QUANT_COPY_VAULT.cmd preflight
LANCER_LAB_QUANT_COPY_VAULT.cmd tests
```

Le mode `safe` exécute le batch puis reste ouvert pour détecter une nouvelle
version SAFE ; cette attente est intentionnelle et n'est pas un blocage. Le
mode `once` est le mode recommandé pour mesurer une exécution terminée. Le
mode `preflight` ne lance ni replay ni recherche économique. Aucun mode ne
lance de collecte, de téléchargement, d'ordre ou d'exécution réelle.

Le principal coût du mode `once` est l'audit cryptographique des shards. Le
code réalise maintenant les vérifications SHA-256 exactes dans un pool borné
de quatre workers CPU (`ALINA_QUANT_HASH_WORKERS=4`). Chaque shard admissible
est toujours relu intégralement ; le cache de taille/date/inode ne peut jamais
remplacer un hash. Les résultats sont réunis dans l'ordre déterministe et
rejetés en cas de modification, d'octet illisible, de taille différente ou de
SHA différent. La parallélisation porte uniquement sur des lectures
indépendantes : elle ne réduit ni le corpus, ni l'espace de stratégies, ni le
nombre d'essais.

Mesure locale de référence du 5 novembre 2026 sur le corpus présent :

- `15 256/15 256` shards SAFE vérifiés et `15 256` hashes recalculés ;
- `128` nouveaux essais de stratégie dans le run borné ;
- espace de recherche inchangé : `6 072 920 000 000` configurations ;
- environ `4 min 48 s` avant l'optimisation, puis `1 min 44 s` avec le même
  corpus et les mêmes essais, soit environ 64 % de réduction du temps d'audit ;
- exécution vérifiée en `PAPER / READ-ONLY`, sans modification des octets SAFE.

Les rapports horodatés sous `runtime/reports/copy_vault_quant_lab/` enregistrent
notamment `hash_workers`, `hashing_mode`, `hashes_recomputed`, le nombre de
shards attendu/vérifié et le code retour. Un run rapide ne constitue pas une
preuve de rentabilité : les résultats restent soumis aux gates causales,
replay, validation, OOS et forward.

La preuve Copy-Vault passe par le control plane canonique : `IDLE → COLLECT → ANALYZE`, puis `DRAIN → QUALITY → REPLAY → BACKTEST → OOS → FORWARD_PAPER → PNL_PROOF → SCOREBOARD → DONE`. Le capital paper opérationnel est **100 USD**, défini en une seule source (`PAPER_EQUITY_USD` dans `src/hl_observer/contrat_paper.py`). **Aucun objectif chiffré n'est actif** : on cherche le plus grand PnL net causal reproductible, sans cible fixe, sans plafond de profit ni seuil terminal, sous contraintes de risque, coûts, drawdown, exposition, liquidité et capacité. Le repère historique de +5 USD nets/jour n'est qu'une référence d'affichage, jamais une gate. Copy-Vault est la seule famille économique active ; les autres restent désactivées.

Ces noms fixent le rôle opérateur attendu, pas la preuve que le code actuel est déjà conforme : toute divergence entre un lanceur et ce contrat doit être réparée avant d'annoncer une simulation ou une preuve valide. Les rapports et candidats historiques restent conservés.

---

## Travail sur PC avec Codex : sauvegarder puis resynchroniser

Depuis le dépôt local, utiliser **`POUSSER-GITHUB.cmd`** lorsque les changements de code doivent être réconciliés avec GitHub et publiés. Ce lanceur ne télécharge ni ne pousse les shards : leur récupération reste réservée à AlinaSync. Le nom historique FORCE est trompeur : le bouton
contrôle que `origin` désigne le dépôt Alina principal, ajoute les fichiers
de code/docs/config admissibles, crée un commit non vide si nécessaire,
intègre les nouveaux commits distants et exécute un `git push origin
HEAD:refs/heads/main` **sans `--force`**. Il vérifie ensuite le SHA réellement présent
sur GitHub. En cas de conflit, fichier secret ou fichier trop gros, il
échoue sans écraser les commits des collecteurs. Une alternative Git système
est admise quand le Git portable n'est pas installé.

Le lanceur est compatible avec un travail local en parallèle : les changements
de données protégées restent hors du push code-only ; si un fichier de code est
modifié pendant la synchronisation, le moteur conserve le contenu et termine en
`NO_GO` plutôt que de publier un état partiel. Chaque run laisse son reçu dans
`runtime/reports/git-sync/LAST_SYNC.json` et son historique borné associé.

**Pour les preuves ignorées/locales produites par Codex**, lancer
`tools/launchers/BACKUP_LOCAL_ALINA.cmd` lorsque leur conservation sur GitHub est souhaitée.
Ce bouton crée une sauvegarde en GitHub Releases du **même dépôt** avec
chunks et SHA-256 ; les secrets sont exclus. Le bouton de push Git ne
téléverse PAS implicitement des centaines de Go de runtime vers l'historique
Git. Cela ne sauvegarde pas rétroactivement les artifacts Actions expirés.

Après publication, **`ALINA_SYNC_COMPLETE.cmd`** sous Windows lance sans
argument la restauration complète des assets SAFE puis leur décompression
JSONL, après contrôle du disque et des SHA-256. Pour ne faire qu'un inventaire,
passer `--preflight-only` ou `--catalog-budget`. Sous Linux/macOS,
**`ALINA_SYNC_COMPLETE.sh`** sans argument effectue toujours un préflight :
le téléchargement exige `--download-safe`. Les téléchargements bornés
restent disponibles avec `--max-download-gib`.
C'est aussi l'unique commande à relancer dans un dossier déjà cloné.
Un checkpoint `runtime/recovery/full/SYNC_REPORT.json` lie le HEAD Git
au résultat exact de `RESTORE_REPORT.json`.
Il refuse d'effacer silencieusement des modifications de code locales non
publiées. La restauration complète n'est certifiée que si l'inventaire des
données publiées est intégralement vérifié ; sinon, le résultat est INCOMPLETE.

---

## Clone principal + corpus replay/backtest propre (sans Git LFS)

**Un simple `git clone` ne télécharge pas les GitHub Releases.** Un clone
véritablement complet exige donc un second téléchargement **du même dépôt**,
incorporé ci-dessous dans une seule commande. Les données lourdes ne sont pas
placées dans l'historique Git (cela rendrait le dépôt inexploitable). Aucun
quota Git LFS n'est nécessaire pour cette restauration.

Windows CMD (Git, Python 3.10+ et place disque suffisante) :

```cmd
set "GIT_LFS_SKIP_SMUDGE=1" && git clone --branch main --single-branch https://github.com/Rapt0r06300/hyperliquid-smart-wallet-observer.git && cd hyperliquid-smart-wallet-observer && ALINA_SYNC_COMPLETE.cmd --download-safe --all-safe
```

Linux/macOS :

```bash
GIT_LFS_SKIP_SMUDGE=1 git clone --branch main --single-branch https://github.com/Rapt0r06300/hyperliquid-smart-wallet-observer.git && cd hyperliquid-smart-wallet-observer && bash ALINA_SYNC_COMPLETE.sh --download-safe --all-safe
```

L'option `--all-safe` ne peut pas être combinée avec `--max-download-gib`. Elle désactive uniquement le plafond de transfert ; elle ne contourne aucun contrôle de SHA-256, de taille, de qualité ou de disponibilité. Elle peut demander un volume disque et un temps réseau considérables. Un échec laisse le statut incomplet et les données déjà vérifiées sont réutilisables au prochain lancement.\n\nLa commande explicite ci-dessus récupère le code, les catalogues et workflows
de `main`, puis **uniquement les assets nécessaires à toutes les lignes `SAFE` et
`replay_compatible` du catalogue courant**. Elle vérifie d'abord le SHA-256 et
la taille du conteneur Release, puis décompresse les conteneurs ZIP et vérifie
la taille et le SHA-256 de chaque shard extrait. Les fichiers matérialisés dans
`runtime/recovery/full/usable/shards/` restent au format canonique `.jsonl.gz` :
les lecteurs de replay/backtest les ouvrent en gzip en streaming. Les gonfler
une seconde fois en `.jsonl` pourrait approcher **2,38 To** pour le catalogue
actuel, sans ajouter un seul octet d'information ni renforcer la preuve SHA.
Les lignes
`PARTIAL`/`REJECT`, les anciennes capsules `alina-recovery-*` et l'ancien
bundle complet ne polluent plus le corpus de backtest. Elles restent publiées
et récupérables volontairement avec `python tools/restore_alina.py
--everything ...`; rien n'est supprimé à l'aveugle.

La synchronisation normale conserve toutes les copies locales historiques.
Le nettoyage du cache nécessite l'option distincte `--prune-cache-only` et
reste limité aux copies dont la taille et le SHA-256 correspondent à un asset
toujours publié. Les fichiers inconnus, partiels, corrompus ou personnels
ne doivent jamais être supprimés automatiquement.

Le certificat normal est `REPLAY_READY_COMPLETE` : il signifie 100 % du
catalogue SAFE/replayable courant, pas 100 % de l'archive historique. Le mode
`--everything` conserve le certificat distinct `RESTORE_COMPLETE` et exige la
capacité nécessaire à tous les assets publiés. Les transferts sont reprenables
et les fichiers SAFE déjà vérifiés sont conservés.

Comme GitHub limite son endpoint REST `list releases` aux 1 000 résultats les
plus récents, le workflow GitHub-hosted `publish-restore-inventory` publie
toutes les six heures un `RESTORE_INVENTORY.json.gz` vérifié. Le restaurateur
fusionne cet inventaire historique avec la fenêtre live afin que le clone ne
perde aucune Release ancienne et reste utilisable sans Git LFS.

**100 % replay = `REPLAY_READY_COMPLETE` et code de sortie zéro**, sans un seul
shard SAFE/replayable manquant ou corrompu. **100 % archive =
`RESTORE_COMPLETE` en mode `--everything`**. Les deux preuves ne sont jamais
confondues. Les archives historiques `starter` ou privées d'empreinte SHA-256
ne sont pas magiquement récupérables.
`--recover-verifiable` sauvegarde tout ce qui est prouvable, mais retourne un
code non nul tant que des éléments manquent : ne jamais l'appeler « 100 % ».
Le rapport détaillé est `runtime/recovery/full/RESTORE_REPORT.json`.

Pour connaître la place nécessaire sans télécharger de données :
`Alina-restore.cmd --preflight-only --recover-verifiable` sous Windows
(équivalent `tools/launchers/RESTORE_ALINA.sh` sous Linux/macOS).

La collecte cloud continue indépendamment du PC et de cette restauration.
Les nouveaux fichiers publiés après l'inventaire initial nécessitent une
nouvelle synchronisation. Seuls les octets déjà sauvegardés sur GitHub
peuvent être récupérés après perte d'un disque local.

**Décision : Git LFS est abandonné pour le mécanisme de récupération.**
Le dossier `.git` n'est pas nécessairement physiquement identique octet
pour octet (Git recompresse ses packfiles) ; les fichiers et les archives
restaurées, eux, doivent avoir des tailles et SHA-256 identiques.

---

## 1. Source de vérité

La spécification canonique actuelle est :

`docs/superpowers/specs/2026-09-25-manual-phase-orchestrator-design.md`

Elle est mise à jour **en place**. Les anciens labels `V6.x` présents dans l'historique sont des marqueurs de tranches de recherche ; ils ne constituent pas des specs concurrentes.

Ordre d'autorité pratique :

1. `SECURITY.md`
2. la **spec canonique**
3. le **HEAD courant** : code, tests, workflows, manifests et receipts réellement présents
4. `AGENTS.md`
5. `CLAUDE.md`
6. ce README et les autres documents ciblés

Un ancien rapport, une ancienne conversation ou un ancien `DONE` ne l'emporte jamais sur l'état réel du code et des preuves du HEAD courant.

---

## 2. Objectif économique

Alina ne cherche pas à maximiser un PnL brut. Elle cherche à démontrer un résultat **net, causal, exécutable et reproductible**.

Le périmètre opérationnel actuel est **Copy-Vault uniquement**. Une seule famille peut
actuellement créer des effets paper canoniques dans AlinaSmartFlow, le laboratoire, les
simulations, les replays et les backtests :

| Famille | Statut | But |
|---|---|---|
| **Copy-Vault** | `ACTIVE` | Mesurer si les mouvements de leaders/vaults restent copiables après latence, coûts, capacité et exits. |
| **Lead-Lag** | `DISABLED` | En pause ; aucune exécution par le moteur principal ou la simulation UI. |
| **Cross-Venue Dislocation** | `DISABLED` | En pause ; aucune exécution par le moteur principal ou la simulation UI. |

Autres statuts encodés dans `src/hl_observer/strategies/active_scope.py` :

- `twap_metaorder`, `ofi_microprice`, `entity_consensus` : `SHADOW`
- `triangular_arbitrage`, `market_making` : `RESEARCH_ONLY`
- `funding_carry`, `external_github_profiles` : `DISABLED`

**Carry / Funding Carry reste `DISABLED_BY_SCOPE`.**

À ne pas confondre : le funding est désormais **mesuré comme un coût** des épisodes
Copy-Vault, depuis les règlements horaires observés du coffre (famille
`funding_history`, module `copy_vault_funding_realise`). Chiffrer ce que coûte un
portage n'active pas la famille Carry : aucune stratégie ne cherche à *encaisser* le
funding, il est seulement déduit comme frais. Un règlement manquant garde le statut
`UNMEASURABLE` avec sa raison, jamais un zéro favorable.

### Cible opérationnelle actuelle

La cible courante est :

**démontrer Copy-Vault seul en PAPER, avec des données SAFE, causales, exécutables,
backtestables et replayables, sur 100 USD de capital paper.**

Lead-Lag, Cross-Venue, arbitrage et les autres modules ne peuvent ni contribuer au PnL,
ni compenser Copy-Vault, ni être lancés implicitement. Leur éventuelle réactivation exigera
un changement explicite de `active_scope.py` et des tests associés.

Les conclusions honnêtes sont :

- `PROVEN`
- `PROMISING`
- `MORE_DATA`
- `UNMEASURABLE`
- `REJECTED`

**Aucun objectif chiffré n'est actif** : on cherche la plus grande croissance nette
reproductible du capital, sans cible fixe de dollars par jour, sans plafond de profit
et sans seuil terminal, en maîtrisant perte, drawdown, liquidité et risque de ruine.
Le repère historique de +5 USD nets/jour, sur 200 ou 350 USD paper, ne survit que
comme référence d'affichage — jamais comme gate, et une preuve produite dans ces
anciennes conditions ne démontre pas le contrat actuel. Le moteur de découverte reste
le couple **backtest + replay** du laboratoire, qui doit produire des variantes et ne
garder que celles qui battent le meilleur courant après coûts. Les versions précédentes
ne sont pas écrasées et toute preuve reste soumise à OOS/forward.

Un progrès monotone-positif n'est jamais obtenu en abaissant artificiellement les frais, le slippage, la latence, l'impact, les exigences statistiques ou les gates de qualité.

---

## 3. Architecture générale

Alina fonctionne désormais en **repository unique**. Le code, le control plane, les campagnes,
les manifests, les receipts, les tests et les GitHub Actions vivent tous dans :

`Rapt0r06300/hyperliquid-smart-wallet-observer` — branche `main`.

~~~text
                 OPERATOR INTENT
        ChatGPT / Work / CLI / GitHub API
                         |
                         v
+------------------------------------------------+
| Alina Smart Flow — repository unique           |
|                                                |
| - phase / orchestration / campaign state       |
| - collectors / quality / replay-grade gates    |
| - replay / backtest / OOS / forward paper      |
| - PnL proof / scoreboard / receipts            |
| - manifests / indexes / durable checkpoints    |
| - GitHub Actions GitHub-hosted                  |
+------------------------------------------------+
                         |
                         v
             GITHUB-HOSTED WORKERS
                         |
                         v
        immutable heavy data in GitHub Releases
                         |
                         v
        COLLECT -> QUALITY -> REPLAY -> BACKTEST
                         |
                         v
       OOS -> FORWARD_PAPER -> PNL_PROOF
                         |
                         v
                    SCOREBOARD
~~~

Les gros shards de marché ne sont pas ajoutés à l'historique Git : ils sont publiés comme
**assets immuables de GitHub Releases du même repository**. Git `main` conserve les manifests,
hashes, index, états qualité, leases/checkpoints et receipts nécessaires pour les retrouver et
les valider de façon déterministe.

---

## 4. Dépôt unique et Dataset principal

### Repository actif — code, data plane, orchestration et économie

`Rapt0r06300/hyperliquid-smart-wallet-observer`

Branche source de vérité : `main`.

Responsabilités :

- runtime Python actif sous `src/hl_observer/`;
- control plane `IDLE / COLLECT / ANALYZE`;
- collecte replay-grade, manifests, catalogues et quality receipts;
- GitHub Releases pour les shards lourds;
- replays et backtests;
- OOS / forward paper;
- Copy-Vault comme seule famille économique active ; Lead-Lag et Cross-Venue restent désactivées, avec leur code et leurs preuves historiques conservés ;
- PnL proof et scoreboard;
- tests et GitHub Actions;
- sécurité paper/read-only et interdiction d'exécution réelle.

Le package historique `hyper_smart_observer/` reste présent pour compatibilité/audit. **Il ne
doit pas devenir une architecture concurrente.**

### Ancien dépôt de données (retiré)

`Rapt0r06300/alina-smartflow-datasets-v2` est **retiré de l'architecture active** et peut être
supprimé sans interrompre Alina. Aucun workflow ni chemin de données actif ne doit en dépendre.
Toute nouvelle collecte, publication de shards, replay, backtest, OOS/forward, preuve PnL ou
scoreboard part du repository Alina unique ci-dessus et de sa branche `main`.

---

## 5. Phase Orchestrator : IDLE / COLLECT / ANALYZE

L'architecture canonique remplace le mélange de campagnes continues par une autorité de phase explicite.

### `IDLE`

- ne crée aucun nouveau travail lourd ;
- laisse l'evidence durable intacte ;
- autorise les opérations de statut/lecture.

### `COLLECT`

- crée uniquement le travail de collecte autorisé ;
- lie le travail à un `phase_epoch` ;
- n'ouvre pas de nouveau replay/backtest/PnL proof.

### `ANALYZE`

- arrête la création de nouvelles collectes ;
- fige un `collection_cutoff` ;
- lie l'analyse au `source_collection_epoch` ;
- draine le travail déjà revendiqué ;
- déroule la chaîne d'analyse.

Pipeline canonique :

`DRAIN -> QUALITY -> REPLAY -> BACKTEST -> OOS -> FORWARD_PAPER -> PNL_PROOF -> SCOREBOARD -> DONE`

### Fondation déjà présente dans le HEAD

`src/hl_observer/control_plane/` contient notamment :

- `phase_state.py`
- `phase_controller.py`
- `phase_cli.py`
- `resumable_campaign.py`
- `dispatch_receipt.py`
- `campaign_adapters.py`
- `module_pnl_proof.py`
- `typed_events.py`

Le campaign schema v2 ajoute les identités de phase/epoch, les checkpoints et les preuves de terminaison nécessaires à l'orchestration durable.

**Important :** la présence de ces fondations ne signifie pas que tous les `OPEN-*`, `WKR-*` et contrats de fermeture de la spec sont déjà terminés. La spec canonique reste l'autorité sur le travail restant.

---

## 6. Cloud-first, GitHub-hosted only

Toute automatisation cloud canonique doit fonctionner sans le PC de l'utilisateur.

### Autorisé

- ChatGPT Work en Cloud
- GitHub API
- GitHub Actions avec runners GitHub-hosted
- `workflow_dispatch`
- `repository_dispatch`
- checkpoints/manifests/receipts persistés dans les repos ou releases autorisés

### Interdit

- `runs-on: self-hosted`
- réveiller le PC utilisateur
- utiliser le PC comme runner
- SSH/tunnel vers le PC
- dépendre d'un fichier ou processus local utilisateur
- exiger que le PC reste allumé
- créer un nouveau service local pour soutenir une automatisation GitHub

Les runners GitHub-hosted standard utilisent des environnements frais pour les jobs. La conception Alina ne suppose donc jamais qu'un fichier local au runner survivra au job suivant : l'état nécessaire doit être persisté durablement.

Les schedules sont traités comme des **watchdogs**, pas comme une horloge exacte. L'absence ou le retard d'une invocation doit changer la latence, pas la correction du résultat.

### Workflows historiques self-hosted

Le dépôt contient encore quelques anciens noms de workflows comportant `self-hosted`/PC. Les versions actuellement inspectées de ces anciens chemins sont **hard-disabled** par `if: false` et utilisent un runner hébergé dans leur job désactivé. Ils sont des artefacts historiques, pas une architecture à réactiver.

Toute nouvelle chaîne canonique doit rester GitHub-hosted.

Références externes vérifiées :

- GitHub-hosted runners : https://docs.github.com/en/actions/reference/runners/github-hosted-runners
- événements `workflow_dispatch` / `repository_dispatch` : https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows

---

## 7. Data plane : une donnée n'est utile que si elle est replay-grade

Un workflow vert ne prouve pas qu'une donnée est utilisable économiquement.

Selon la famille et la venue, Alina cherche à préserver ou dériver :

- exchange timestamp
- receive wall-clock timestamp
- monotonic receive timestamp
- clock offset
- RTT
- clock uncertainty
- BBO
- L2
- trades
- snapshot/delta semantics
- sequence IDs
- gaps
- out-of-order events
- duplicates
- native trade IDs
- fallback event identity lorsque nécessaire
- fee provenance
- tick size
- lot size
- minimum notional
- contract multiplier
- quote currency
- depth curves
- VWAP
- capacity
- quote age
- source health
- venue status
- immutable manifests
- checksums

**Missing != 0.**

**Unknown != healthy.**

**Process alive != source healthy.**

---

## 8. Venues et sources de marché

Le code actuel contient des chemins natifs ou dédiés pour :

| Venue | Exemples de surfaces présentes | Rôle |
|---|---|---|
| **Hyperliquid** | REST `/info`, WebSocket, clock evidence, pagination, rate weights | Source principale + Copy-Vault + destination fréquente Lead-Lag/Cross-Venue |
| **Binance** | clock sync, depth/L2, aggTrades, funding/context | Lead-Lag, Cross-Venue, référence marché |
| **Bybit** | native market-data adapter + venue adapter | Cross-Venue / couverture multi-venue |
| **OKX** | native market-data adapter + venue adapter | Cross-Venue / couverture multi-venue |
| **Gate** | market-data adapter + venue adapter | extension native multi-venue |
| **Bitget** | market-data adapter + venue adapter | extension native multi-venue |

La présence du code n'est **pas** une certification automatique de santé : la spec demande encore une matrice de capacité fondée sur l'evidence réellement collectée.

### Hyperliquid

Le runtime officiel utilise les surfaces publiques/read-only. L'API Hyperliquid distingue l'endpoint `/info` utilisé pour lire les données de l'endpoint `/exchange` utilisé pour agir/trader.

Alina n'active jamais ce second chemin.

Les endpoints temporels `/info` doivent être paginés correctement ; la documentation officielle indique qu'une requête de plage temporelle peut être bornée à 500 éléments/blocs distincts.

Références officielles :

- API : https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers
- Info endpoint : https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
- WebSocket : https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket

### Archives officielles / fallback

Le système possède également des chemins de backfill historique, notamment pour **Binance USD-M** et **Bybit**, afin de compléter des périodes lorsque certaines surfaces live sont indisponibles depuis l'infrastructure GitHub.

Une archive historique ne reçoit jamais artificiellement un receive timestamp ou un monotonic timestamp qu'elle ne possède pas réellement. Elle reste `PARTIAL` tant qu'un chemin de qualification n'a pas démontré le niveau de preuve requis.

---

## 9. CCXT : discovery only

CCXT est volontairement isolé de l'installation runtime par défaut.

Dans `pyproject.toml`, il se trouve dans l'extra :

`discovery`

Raison : CCXT expose également des APIs d'ordre. Alina n'a besoin de lui que pour la **découverte de marchés/univers** lorsqu'aucun chemin natif n'est requis.

CCXT ne doit pas remplacer :

- les collecteurs natifs
- les horloges de venue
- les reconstructions L2
- les contrats d'exécution
- les preuves replay-grade

---

## 10. Dataset principal : cycle de vie et preuves

Cycle conceptuel du Dataset principal (format interne V2) :

~~~text
incoming
   |
   v
quarantine
   | \
   |  \--> rejected
   v
 safe
   |
   +--> replay-compatible ?
   |
   +--> exact selected evidence for one experiment
   |
   +--> economic proof eligibility
~~~

`SAFE` n'est pas synonyme de `PROVEN`.

Une preuve PnL doit être attachée à une **sélection immuable précise** :

- exact shard IDs
- hashes
- time bounds
- schema/version
- dataset/index/catalog hashes
- replay compatibility
- cost evidence
- temporal split evidence

Une qualité globale du repository ne doit jamais remplacer les preuves spécifiques requises par une expérience.

---

## 11. Copy-Vault

Copy-Vault ne cherche pas les leaders au meilleur PnL brut. Il cherche les leaders **copiables par Alina**.

Le code actuel couvre de nombreux problèmes opérationnels, notamment :

- position lifecycle `OPEN / ADD / REDUCE / CLOSE`
- startup/rebootstrap
- state versioning
- exactly-once source fill handling
- reconnect overlap/backfill
- WS/REST disagreement quarantine
- stale open/add rejection
- partial close ratios
- leader state TTL
- per-vault queues
- source execution style
- maker/taker classification
- price-quality attribution
- visible-liquidity sizing
- capacity
- margin/leverage gates
- concentration ceilings
- exit/reduce-only invariants
- copyability erosion
- drift/reconciliation

La preuve finale doit encore démontrer que ces mécanismes produisent un résultat net causal et généralisable sur des données adéquates, avec OOS/forward post-freeze.

---

## 12. Lead-Lag

Lead-Lag vise des relations **causales court-terme**, pas une corrélation rétrospective.

L'architecture comporte notamment :

- Hyperliquid/Binance lead-lag research
- multi-asset tape/scoring
- clock certification
- BBO repricing
- L2/book confirmation
- queue-aware execution
- maker/taker timing experiments
- source alignment
- causal diagnostics/autopsy
- restart/recovery
- effective-independence controls
- measured replay
- shadow economics

La preuve valide doit respecter :

- ordre temporel causal
- horloges/uncertainty
- no-lookahead
- missed fills
- latency
- spread/slippage
- effective-N
- OOS
- forward post-freeze

---

## 13. Cross-Venue Dislocation — code historique désactivé

Cette famille reste documentée pour conserver son historique. Elle est
`DISABLED_BY_SCOPE` : aucun collecteur économique, replay, backtest, score ou
promotion Cross-Venue ne participe au runtime actif Copy-Vault.

Cross-Venue ne juge pas un “spread” au mid-price comme un profit.

L'evidence doit pouvoir inclure :

- BBO simultanés/synchronisés
- L2 reconstructible
- profondeur des deux jambes
- VWAP au notionnel testé
- fees
- tick/lot/min-notional
- contract multiplier
- quote age
- capacity
- non-atomic execution risk
- adverse movement
- convergence/exit rules

Le dépôt contient des composants dédiés de capacity, quotes simultanées, roundtrip, state machine, quote skew, instruments mapping, certified backtests et paper execution.

Un spread observé qui disparaît après coûts est un résultat utile : il doit être rejeté, pas transformé en faux edge.

---

## 14. Event Intelligence — 120 idées

Le dépôt contient un sous-système `src/hl_observer/event_intelligence/` couvrant notamment :

- `ExternalEvent`
- provenance
- archivage
- sources directes
- WorldMonitor
- macro/event clocks
- regimes
- features
- corroboration
- prediction shifts
- price discovery
- market context
- module bridges
- validation/placebos
- outcomes
- scoreboard
- Intégration du Dataset principal

Le registre humain actuel couvre techniquement les **120 idées** :

`docs/event-intelligence-120-coverage.md`

Mais :

**implémentation technique != wiring live != edge économique prouvé.**

La spec canonique impose une classification machine de chaque idée, par exemple :

- `IMPLEMENTED_AND_WIRED`
- `IMPLEMENTED_BUT_PARTIAL`
- `IMPLEMENTED_BUT_NOT_WIRED`
- `BROKEN`
- `MISSING`
- `NOT_APPLICABLE`

`PROVEN_EDGE` reste une dimension séparée.

---

## 15. Market Truth et canonical paper execution

L'objectif d'Alina est que replay, backtest et forward parlent autant que possible le **même langage économique**.

Chaîne conceptuelle :

`Signal -> Gate -> PaperIntent -> Canonical Execution -> Fill -> Position -> Ledger -> Liquidatable Equity`

Prix et fills ne doivent pas reposer sur un simple mid-price lorsqu'une preuve d'exécution plus réaliste est requise.

Selon la stratégie, le moteur doit tenir compte de :

- BBO/L2 causal
- VWAP
- depth consumption
- partial fills
- missed fills
- latency
- queue model lorsque maker
- fees
- funding pertinent
- exits
- liquidation/capacity constraints

---

## 16. Replay, backtest, OOS et forward

Un résultat économique officiel ne doit pas utiliser une seule période optimisée de bout en bout.

Le pipeline doit distinguer explicitement :

- TRAIN / sélection
- validation lorsque prévue
- OOS
- post-freeze forward/paper
- final economic proof

Le freeze boundary doit être immuable.

Une OOS ou un forward observé puis utilisé pour retuner devient du feedback de recherche ; il ne peut plus être présenté comme une preuve untouched.

Alina contient aujourd'hui de nombreux modules spécialisés sous :

- `src/hl_observer/backtest/`
- `src/hl_observer/backtesting/`
- `src/hl_observer/replay/`
- `src/hl_observer/research/`
- `src/hl_observer/market_truth/`
- `src/hl_observer/simulation/`

---

## 17. Vérité du PnL

Un backtest brut positif ne vaut pas certification.

La preuve économique peut devoir intégrer :

- fees
- spread
- slippage
- latency
- partial fills
- missed fills
- liquidity
- depth
- capacity
- funding lorsqu'il est réellement applicable
- exits
- drawdown
- causal ordering
- no-lookahead
- cluster dependence
- effective sample size
- OOS
- forward post-freeze

Les métriques et le scoreboard doivent être rattachés à la période, aux données et au SHA exacts qui les ont produits.

---

## 18. État d'implémentation — lecture correcte

Ce tableau décrit l'état structurel actuel sans transformer un composant présent en faux “DONE global”.

| Surface | État |
|---|---|
| Scope économique Copy-Vault-only | **Implémenté et autoritaire** |
| Sécurité paper/read-only | **Invariant canonique** |
| Control plane IDLE/COLLECT/ANALYZE | **Fondation implémentée dans le repo principal** |
| Campaign schema v2 / phase epoch | **Fondation implémentée** |
| Dispatch receipts / idempotency primitives | **Fondation implémentée** |
| Dataset principal : manifestes, leases et checkpoints résumables | **Actif** |
| Data collection multi-venue | **Code natif présent sur les venues prioritaires** |
| Hyperliquid/Binance clock evidence | **Implémenté dans le code de collecte** |
| Replay data contracts | **Présents** |
| Event Intelligence 1..120 | **Couverture technique présente ; wiring économique à classifier** |
| Exact global unique trade closure | **Ne pas considérer fermé tant que la preuve de complétude n'est pas produite** |
| Whole-corpus SAFE -> replay-compatible closure | **Ne pas considérer fermé tant que le backlog n'est pas classifié** |
| Real two-segment fresh-runner resume proof | **Contrat final requis par la spec** |
| OOS + forward + preuve PnL Copy-Vault | **Doit être certifié par evidence, pas supposé** |
| Ordres réels/testnet | **Interdits** |
| Self-hosted / PC cloud dependency | **Interdits** |

Pour connaître le statut exact d'un chantier : lire le HEAD, les manifests/receipts et les sections `OPEN-*` / `WKR-*` de la spec.

---

## 19. Installation développement

Python requis :

**Python >= 3.11**

Depuis la racine du repo :

~~~bash
python -m pip install -e ".[dev]"
python -m hl_observer doctor
python -m hl_observer safety-audit
python -m hl_observer --help
~~~

Le point d'entrée console installé est également :

~~~bash
hl-observer --help
~~~

### Discovery CCXT optionnelle

Seulement si la découverte univers est nécessaire :

~~~bash
python -m pip install -e ".[discovery]"
python -m hl_observer discover-ccxt-universe
~~~

Cette commande sert à la découverte de marchés, pas au hot path d'exécution.

---

## 20. Commandes utiles

### Sécurité

~~~bash
python -m hl_observer doctor
python -m hl_observer safety-audit
python -m hl_observer audit-safety
~~~

### Collecte / marché

~~~bash
python -m hl_observer collect-once --help
python -m hl_observer discover-markets --help
python -m hl_observer scan-markets --help
python -m hl_observer live-user-fills-stream --help
~~~

### Replay / validation / recherche

~~~bash
python -m hl_observer replay-quality --help
python -m hl_observer realtime-replay --help
python -m hl_observer closed-ledger-replay --help
python -m hl_observer walk-forward-profit-validation --help
python -m hl_observer out-of-sample-report --help
~~~

### Diagnostics économiques

~~~bash
python -m hl_observer profitability-diagnostics --help
python -m hl_observer cost-drag-diagnostics --help
python -m hl_observer loss-attribution --help
python -m hl_observer ledger-pnl-calibration --help
~~~

### Control plane — fondation actuelle

~~~bash
python -m hl_observer.control_plane.phase_cli --help
python -m hl_observer.control_plane.phase_cli status
~~~

Cette surface est une **fondation de contrôle**. Le statut cloud final doit refléter l'autorité durable du repository Alina unique, ses manifestes et preuves du Dataset principal (format V2 interne) et la spécification canonique, pas une approximation locale.

---

## 20.1 Restauration replay-ready sur une nouvelle machine

La procédure canonique de clone et restauration des archives, sans LFS, est
définie au début du README et dans `docs/DISASTER_RECOVERY.md`.
Elle récupère les fichiers suivis par `main` puis chaque asset exigé par le
catalogue SAFE/replayable, avec vérification taille/SHA-256 du conteneur et du
shard. Un simple clone Git ne suffit pas. Seul `REPLAY_READY_COMPLETE` + code
de sortie 0 certifie ce corpus. L'archive publiée intégrale reste disponible
avec `--everything` et son certificat distinct `RESTORE_COMPLETE`.


## 21. Tests et CI

Suite locale :

~~~bash
python -m pytest -q
~~~

Lint :

~~~bash
ruff check .
~~~

Le workflow principal `.github/workflows/ci.yml` utilise actuellement des runners GitHub-hosted et contient notamment :

- gate sécurité/imports
- tests Linux shardés
- tests Windows critiques
- replay/runtime parity
- contrôles de portabilité et de wiring

Les actions sont épinglées par SHA dans la CI inspectée.

Pour une mission agent explicitement configurée en **“implémentation totale puis validation finale”**, les tests peuvent être écrits pendant la phase d'implémentation et exécutés ensemble à la fin. Cela ne supprime pas les gates : cela change uniquement leur ordre d'exécution pour économiser quota et temps.

---

## 22. Structure du repository

~~~text
src/hl_observer/
├── control_plane/       # phases, campaigns, receipts, typed control events
├── collection/          # collectors, clocks, books, market data
├── hyperliquid/         # read-only HL REST/WS contracts
├── data_sources/        # acquisition/backfill/provider infrastructure
├── datasets/            # espace replay / contrats internes du Dataset principal
├── market_truth/        # executable market truth / replay
├── copy_vault/          # robust Copy-Vault semantics
├── copying/             # leader/copy support
├── arbitrage/           # Cross-Venue components
├── backtest/            # replay/backtest primitives
├── backtesting/         # family-specific research/backtests
├── replay/              # replay data quality
├── paper_trading/       # canonical paper mechanics
├── simulation/          # economics, scoreboard, measured simulation
├── research/            # frozen/causal research surfaces
├── event_intelligence/  # external events / 120-idea system
├── risk/                # risk gates
├── security/            # no-real-trade controls
└── ops/                 # operational deterministic tooling
~~~

Legacy :

`hyper_smart_observer/`

Ne pas étendre comme nouvelle architecture.

---

## 23. Instructions pour agents de code

Documents obligatoires :

- `AGENTS.md`
- `CLAUDE.md`
- `SECURITY.md`
- spec canonique

Principes :

- **un seul agent principal** par défaut
- pas de swarm/subagents sauf demande explicite
- minimum de quota modèle
- calcul déterministe dès que possible
- ne pas relire les gros documents inutilement
- réutiliser les composants existants
- éviter toute architecture en double
- un commit n'est pas une condition d'arrêt
- deux échecs identiques => changer de méthode
- ne jamais prétendre qu'un travail est sauvegardé sans vrai diff/commit
- ne jamais déclarer `DONE` sur simple présence d'un fichier

Le runbook détaillé pour agents de code se trouve directement dans la spec canonique.

---

## 24. Invariants anti-mensonge

Alina refuse les raccourcis suivants :

- donnée synthétique présentée comme vraie
- timestamp fabriqué
- zéro utilisé à la place d'une donnée inconnue
- mid-price présenté comme fill exécutable
- PnL brut présenté comme net
- train présenté comme OOS
- OOS réutilisé pour retuning puis encore appelé untouched
- nombre de fills présenté comme nombre d'observations indépendantes
- workflow “success” présenté comme preuve économique
- module présent présenté comme module câblé
- SAFE global présenté comme autorisation PnL
- profit d'une famille utilisé pour masquer l'échec d'une autre
- suppression/skip/xfail d'un test pour obtenir du vert
- baisse d'une gate pour fabriquer un résultat positif

---

## 25. Ce qu'Alina n'est pas

Alina n'est pas :

- un bot de trading live
- un exécuteur testnet
- un wallet
- un système de copy-trading réel
- une promesse de rendement
- un moteur qui suppose qu'un backtest positif continuera dans le futur

C'est un **système de recherche, de collecte, de simulation paper et de preuve économique**.

---

## 26. Documents clés

| Document | Fonction |
|---|---|
| `docs/superpowers/specs/2026-09-25-manual-phase-orchestrator-design.md` | Spec canonique + backlog + runbook + closure matrix |
| `SECURITY.md` | Invariants de sécurité |
| `AGENTS.md` | Routeur compact pour agents |
| `CLAUDE.md` | Instructions de compatibilité agents |
| `docs/event-intelligence-120-coverage.md` | Registre technique Event Intelligence |
| `src/hl_observer/strategies/active_scope.py` | Autorité code du scope économique |
| `src/hl_observer/control_plane/` | Fondation phase/campaign control plane |
| Dataset principal | Preuves durables de collecte et des campagnes |

---

## Principe directeur

> **Mesurer l'edge réel sans se mentir.**

La réussite d'Alina ne sera pas “le logiciel tourne”.

Elle sera atteinte lorsque Copy-Vault disposera d'une preuve indépendante, causale, reproductible, nette de coûts, avec données SAFE fiables, capacité, replays rigoureux et preuve OOS/forward post-freeze — ou lorsque le résultat reste honnêtement `MORE_DATA`, `UNMEASURABLE` ou `REJECTED`.
