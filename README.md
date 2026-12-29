# ALINA SMART FLOW

## Plateforme de haute ingénierie quantitative appliquée aux marchés numériques

**Recherche quantitative systématique · Microstructure de marché · Ingénierie des données à grande échelle · Simulation causale · Intelligence artificielle de recherche · Validation économique reproductible**

`PAPER` · `READ-ONLY` · `FAIL-CLOSED`

*État de référence documentaire : 29 décembre 2026.*

---

## Vision

Alina Smart Flow est une infrastructure logicielle de recherche quantitative consacrée à l'observation, à la reconstruction et à l'analyse des marchés d'actifs numériques. Elle associe l'ingénierie des systèmes distribués, la science des données, la microstructure financière, la modélisation de l'exécution et la recherche expérimentale systématique.

Ce projet dépasse le cadre d'un simple observateur de portefeuilles, d'un tableau de bord de marché ou d'un script de backtest. Il est conçu comme une **chaîne de recherche intégrée**, capable de relier une observation brute de marché à une décision simulée, en conservant les preuves nécessaires pour comprendre, reproduire et contester chaque étape.

L'ambition est de découvrir de véritables avantages statistiques et économiques, exploitables dans des conditions de simulation réalistes, puis de les soumettre à une validation indépendante. L'architecture privilégie l'intégrité, la causalité, la maîtrise du risque, la fiabilité et l'efficacité informatique plutôt qu'une performance artificiellement flatteuse.

> **La qualité d'une hypothèse quantitative se mesure à sa capacité à résister à la réalité du marché, aux coûts et à une évaluation indépendante.**

Alina Smart Flow est exclusivement un système d'observation et de simulation. Il ne détient pas de fonds, ne se connecte pas à un compte de trading pour agir et n'émet aucune transaction réelle, sur mainnet comme sur testnet. L'intelligence artificielle ne peut pas modifier ces invariants.

---

## 1. Vue d'ensemble de l'ingénierie

| Domaine | Responsabilité |
|---|---|
| Collecte distribuée | Acquérir les flux publics, organiser des campagnes bornées et résumables, mesurer les limites et la santé des sources. |
| Ingénierie des données | Normaliser, indexer, qualifier, compresser, sceller et restaurer les observations avec leur provenance. |
| Microstructure | Maintenir une représentation des carnets, des meilleurs prix, de la profondeur et des échanges observés. |
| Synchronisation temporelle | Distinguer heure de marché, réception observée, latence, ordre causal et incertitude. |
| Recherche quantitative | Construire des hypothèses mesurables, métasignaux et politiques de décision à partir de données admissibles. |
| Modélisation de l'exécution | Simuler des conditions de prix, de taille, de liquidité et de coûts compatibles avec les observations disponibles. |
| Laboratoire expérimental | Préparer les corpus, comparer les candidats, contrôler les biais, rejouer les politiques et archiver les essais. |
| Gestion du risque | Encadrer exposition, fraîcheur, concentration, capacité, sorties et refus d'exécution. |
| Intelligence artificielle | Assister la recherche, la synthèse des preuves et l'amélioration des hypothèses sans autorité d'exécution. |
| Contrôle et observabilité | Tracer campagnes, checkpoints, manifestes, décisions, incidents, refus et états de validation. |
| Sécurité | Séparer strictement observation, stockage de recherche et simulation de toute opération financière réelle. |

Chaque domaine repose sur des contrats vérifiables. La présence d'un composant ne suffit pas à démontrer sa disponibilité opérationnelle ; son branchement, ses tests, la couverture de ses entrées et les preuves de sa sortie sont évalués séparément.

---

## 2. Architecture fonctionnelle

```text
 PLACES DE MARCHÉ / ARCHIVES D'OBSERVATION
          │
          ▼
 Collecteurs natifs REST / WebSocket ── Rattrapage historique
          │
          ▼
 Normalisation · Identités · Horloges · Provenance · Continuité
          │
          ▼
 Contrôles de qualité · Déduplication · Qualification · Scellement
          │
          ├── Données partielles / quarantaine / refus documentés
          │
          ▼
 Catalogues versionnés · Coffre de données · Manifestes SHA-256
          │
          ▼
 Restauration vérifiée · Lecture à la demande · Cache de travail
          │
          ▼
 Reconstruction microstructure · Carnets L2 · BBO · Trades · Contexte
          │
          ▼
 Laboratoire quantitatif
 Préparation par tranches → Corpus vérifié → Recherche et validation
          │
          ▼
 Hypothèse → Signal causal → Portes de risque → Intention PAPER
          │
          ▼
 Simulation d'exécution → Fills simulés → Positions → Grand livre
          │
          ▼
 Contrôle des coûts · Attribution · Rapports · Registre de preuves
          │
          ▼
 Validation indépendante · Hors échantillon · Forward PAPER
```

La commande et le contrôle de cette chaîne sont séparés du chemin de calcul économique. Les rapports et les preuves sont rattachés au code, aux données et aux règles réellement évalués, afin qu'une expérience puisse être reproduite sans se fier à un état implicite de la machine.

---

## 3. Infrastructure d'acquisition multi-sources

Alina dispose d'adaptateurs et de chemins de collecte spécialisés pour plusieurs places de marché numériques : **Hyperliquid, Binance, Bybit, OKX, Gate et Bitget**. Des surfaces complémentaires sont étudiées pour accroître la couverture. Leur présence dans le système ne signifie pas que tous les marchés, canaux et intervalles temporels sont disponibles ou certifiés.

L'ingénierie de collecte couvre différents types de données :

- transactions et exécutions observées, identifiants natifs et chronologie ;
- carnets d'ordres L2, meilleurs prix acheteur/vendeur et profondeur disponible ;
- instantanés, mises à jour incrémentales et données haute fréquence lorsque la source les fournit ;
- bougies OHLCV, caractéristiques d'instruments, tailles de lots et pas de cotation ;
- taux de financement, contexte de marché et données d'intérêt ouvert lorsqu'ils sont disponibles ;
- observations publiques des positions et exécutions des portefeuilles étudiés ;
- informations de régime, contexte et événements externes utiles à la recherche.

Les règlements de financement des positions ne sont pas assimilés à de simples taux de financement de marché. Les familles de données sont qualifiées séparément et jointes uniquement lorsque le contrat temporel et économique le permet.

### 3.1 Collecte distribuée et reprise

Le plan de collecte est conçu autour de campagnes identifiables, de partitions indépendantes et de reçus durables. Les workflows de collecte cloud s'appuient sur des runners GitHub-hosted, indépendamment d'un ordinateur personnel.

Les primitives de contrôle permettent le partitionnement des univers, les checkpoints, les reprises, les délais de relance et la réconciliation. Pour les sources à débit limité, l'objectif est de respecter leurs contraintes tout en évitant les doublons, les recouvrements incontrôlés et la perte silencieuse de données.

Les archives historiques servent à compléter les lacunes lorsque leur provenance et leurs capacités le permettent. Télécharger une archive après les faits ne lui confère pas rétroactivement une horloge de réception locale. Un canal indisponible est distingué d'un canal observé mais exclu du corpus admissible.

### 3.2 Une échelle de données significative

À la date de référence, le catalogue public distingue **plus de 387 millions d'événements de marché rapportés par les checkpoints de collecte**, **1,85 million de fragments indexés** et **plus de 50 millions d'événements d'échange dans les fragments SAFE compatibles avec le rejeu**. Ces volumes témoignent de l'envergure de l'infrastructure ; ils ne représentent ni des transactions uniques globalement dédupliquées, ni des transactions exécutées par Alina. La couverture globale n'est pas attestée.

Les statistiques de collecte, de données indexées, de données qualifiées et de compatibilité au rejeu ont des périmètres différents. Les mesures d'intégrité et de couverture restent attachées à leurs catalogues de référence. Une observation présente dans les archives n'est pas automatiquement admissible à une expérience.

---

## 4. Gouvernance des données : du brut à la preuve

Le système distingue l'observation brute, l'intégrité informatique, la qualité de marché et la recevabilité économique.

| État | Interprétation |
|---|---|
| `SAFE` | Fragment qualifié selon son contrat de données ; des contrôles complémentaires peuvent être nécessaires avant un usage économique. |
| `PARTIAL` | Donnée partielle ou preuve insuffisante ; ne peut être assimilée à du SAFE. |
| `STALE` | Donnée trop ancienne ou fraîcheur non démontrée pour l'usage considéré. |
| `REJECT` | Donnée refusée ; conservation du motif et exclusion des chemins non autorisés. |
| `NO_DATA` | Absence d'observation exploitable ou non démontrée ; jamais convertie implicitement en zéro. |

Les contrôles portent notamment sur :

- identité de source, de marché, de canal et de fragment ;
- cohérence du format et des unités de mesure ;
- timestamps, identité d'événements, collisions et doublons ;
- intégrité cryptographique des conteneurs et des membres ;
- continuité temporelle, ruptures de connexion, trous et fraîcheur ;
- compatibilité au rejeu, causalité et disponibilité des coûts ;
- traçabilité de l'admission, de l'exclusion et des versions successives.

Le statut informatique d'un jeu de données et son admissibilité économique ne se confondent pas. Une preuve quantitative nécessite les fichiers précis, leurs empreintes, leurs bornes temporelles, leurs paramètres, les règles de décision et la version du moteur qui les a réellement consommés.

### 4.1 Coffre de données et restauration

L'architecture distingue le code et les catalogues, le stockage d'archives de recherche et le cache de travail local. Les données volumineuses sont gérées hors de l'historique Git, dans des conteneurs et assets vérifiables ; le mécanisme de récupération n'est pas fondé sur Git LFS.

La chaîne de préservation repose sur le scellement, les manifestes, les tailles exactes, SHA-256, le téléchargement reprenable et la vérification à froid. La migration vers un stockage d'archives privé a fait l'objet d'un travail de réconciliation et de contrôle ; le raccordement exhaustif au lecteur normal du laboratoire demeure un chantier distinct de la simple présence des copies.

La restauration doit vérifier le conteneur et le membre demandé avant de livrer ses octets au lecteur. Une référence absente, ambiguë, corrompue ou contradictoire ne doit pas produire un succès silencieux. Le nettoyage des copies de travail suppose une restauration vérifiée par le circuit normal et l'absence d'utilisation active.

### 4.2 Certification et reproductibilité

Le certificateur contrôle et qualifie les données, produit des reçus et conserve le motif d'un éventuel refus. Le laboratoire doit pouvoir rattacher ses entrées à un plan de rejeu précis, à la provenance des fragments et à leur identité immuable.

Les outils AlinaSync distinguent restauration du corpus admissible et restauration des archives historiques. Ils ne doivent pas déclarer une récupération complète à partir d'une extraction partielle, d'un cache préexistant ou d'un téléchargement seulement commencé.

---

## 5. Microstructure financière et reconstruction des carnets

Un prix de marché n'est pas nécessairement un prix auquel une position peut être simulée de façon crédible.

Alina développe une représentation des conditions d'exécution à partir de la microstructure observée :

| Élément | Utilité quantitative |
|---|---|
| BBO | Meilleurs prix acheteur et vendeur ; mesure du spread et premier niveau de liquidité. |
| L2 | Profondeur par niveau de prix et possibilité de calculer un prix moyen pondéré selon la taille de l'intention. |
| Snapshots / deltas | Reconstruction de l'état du carnet et contrôle de la continuité lorsque le protocole natif le permet. |
| Flux de transactions | Analyse des échanges, du mouvement des prix et des confirmations autour des signaux. |
| Époques de connexion et de trou | Refus des épisodes qui traversent des interruptions non prouvées. |
| Métadonnées de marché | Normalisation des contrats, pas de prix, tailles minimales et autres contraintes économiques. |
| Horloges | Alignement des événements et mesure de la fraîcheur utilisable pour la décision. |

La conception tient compte de l'asymétrie réelle des carnets et de la liquidité disponible : la profondeur d'achat n'est pas nécessairement identique à la profondeur de vente. La reconstruction doit préserver les niveaux réellement observés et ne pas fabriquer de liquidité. Les développements de profondeur adaptative visent à prolonger le carnet lorsque ses premiers niveaux sont insuffisants pour simuler correctement une sortie, avec des plafonds propres à la source. Une profondeur non disponible reste absente.

### 5.1 Haute fidélité temporelle

Les développements récents approfondissent la reconstruction à granularité sub-seconde, notamment une grille de travail à 500 millisecondes pour les données compatibles. Ils portent également sur les deltas, la profondeur variable, les reprises après interruption et les sources de secours.

Ces capacités sont étudiées et testées par chemins distincts. Il ne s'agit pas d'une affirmation de couverture continue à 500 ms sur tous les marchés ou toutes les périodes. La densité d'un flux reste une propriété de ses preuves, et non de sa fréquence théorique.

Lorsque l'heure de réception d'un événement est calculée ou estimée pour l'exploration, elle doit rester identifiée comme telle et séparée des réceptions réellement observées. Les compléments de provenance et les estimations de délai ne doivent pas être confondus avec une preuve causale permettant de dater un signal en temps réel.

### 5.2 Continuité entre tranches

Le laboratoire travaille sur des fenêtres temporelles finies pour contenir le coût mémoire. La fusion de fenêtres doit conserver l'identité de la source, du marché et de la connexion. Un recouvrement identique peut constituer une preuve de continuité ; la simple égalité de deux compteurs locaux d'époque ne le peut pas.

Les travaux récents renforcent le rapprochement des époques L2, le contrôle des fenêtres préparées et la preuve de complétude d'une journée UTC. Un manque est enregistré avec son motif, et non avalé par un interpolateur.

---

## 6. Laboratoire de recherche quantitative

Le laboratoire est le centre de conception et de mise à l'épreuve des hypothèses. Il transforme des observations admissibles en corpus reproductibles, puis évalue les candidats selon des protocoles explicites.

Il distingue deux grandes étapes.

**Phase 1 — Préparation bornée.** Lecture des sources, contrôle de provenance, reconstruction des cycles des portefeuilles, regroupement des événements en épisodes, extraction des fenêtres de carnets utiles et création d'un manifeste de tranche.

**Phase 2 — Exploration et validation.** Réunion des tranches validées, contrôles de comparabilité, construction de candidats, simulation économique, sélection et validation selon les frontières temporelles prévues.

Découper la préparation ne doit pas découper artificiellement la preuve de généralisation. Les fenêtres hors échantillon et prospectives sont traitées selon un protocole indépendant de l'optimisation.

### 6.1 Ingénierie de performance

La recherche sur des volumes importants exige une architecture qui évite de relire, réallouer et reconvertir inutilement les mêmes données.

Les améliorations récentes du laboratoire travaillent notamment sur :

- préparation et lecture en colonnes, avec traitement vectorisé des données compatibles ;
- stockage compact des carnets, conservation exacte des décimales et lecture par marché ;
- compression Zstandard avec index de blocs et accès sélectif ;
- limitation des allocations d'objets Python lors des analyses de grands rubans ;
- sélection de fenêtres causales avant matérialisation des carnets ;
- préparation de plusieurs plans de recherche en une passe ;
- parallélisation bornée des contrôles indépendants ;
- index compact du coffre et accès ciblé aux références, pour ne pas matérialiser tous les chemins d'un catalogue massif ;
- lecture en flux, vérification des empreintes et limitation du cache de travail ;
- reprise d'une tranche à partir de son manifeste, sans assimiler un fichier présent à un travail terminé.

Le principe est l'**équivalence sémantique** : l'accélération ne doit ni modifier un signal, ni omettre un carnet nécessaire, ni affaiblir une vérification d'intégrité. Les chemins optimisés sont confrontés aux anciens chemins de référence, y compris les cas irréguliers et les refus.

Les optimisations en cours de développement ou de validation locale sont distinguées des capacités déjà intégrées à la branche principale. Le passage à l'échelle sur un corpus particulier doit être mesuré séparément.

### 6.2 Recherche systématique et maîtrise des biais

Le laboratoire est pensé pour explorer des familles de modèles et de paramètres en gardant la mémoire des essais, y compris ceux qui échouent aux portes de validation. Les résultats sélectionnés ne sont pas les seuls conservés.

Le protocole de recherche sépare :

1. les données d'apprentissage et de sélection ;
2. les contrôles de validation prévus ;
3. le gel de la politique ;
4. l'évaluation hors échantillon (OOS) ;
5. l'observation prospective en simulation après gel ;
6. la synthèse des preuves et des limites.

L'évaluation traite le risque de surapprentissage, la dépendance entre observations, la stabilité des paramètres, les changements de régime, les tests placebo et les différences de couverture. Les méthodes statistiques avancées ne doivent être invoquées que lorsque leurs entrées et leurs hypothèses sont réunies.

---

## 7. Copy-Vault : cœur économique canonique

**Copy-Vault est la seule famille autorisée à matérialiser des effets économiques dans le moteur PAPER officiel**, selon le registre de périmètre du code.

Son principe n'est pas de sélectionner mécaniquement des portefeuilles au meilleur rendement apparent, mais d'étudier si une activité observée fournit un signal qui reste exploitable après disponibilité réelle de l'information, délais, coûts, liquidité et risque.

La chaîne comporte des mécanismes pour traiter :

- les ouvertures, renforcements, réductions et clôtures de positions ;
- l'identité des événements et la reconstruction des positions sources ;
- les réamorçages, recouvrements après reconnect et divergences entre observations ;
- les métasignaux regroupant des événements liés sans double comptage ;
- le vieillissement du signal et la confirmation de la disponibilité du carnet ;
- la qualité des leaders, la copiabilité, l'attribution et l'érosion de l'avantage ;
- les règles de taille, la capacité visible, la concentration et les sorties ;
- la comparaison de politiques dans des conditions identiques d'information et de coût.

Une reconnaissance correcte des ouvertures et renforcements est nécessaire avant une comparaison économique équitable. Une hypothèse qui dépend d'une donnée future, d'un prix devenu inaccessible ou d'une liquidité fictive est exclue de la preuve.

### 7.1 Capital de référence

Le contrat PAPER centralise un capital simulé de **100 dollars**, sans levier. Cette unité de mesure est indépendante du capital réel, de toute mise financière et de toute promesse de résultat. Les diagnostics de capacité à d'autres tailles doivent être isolés et identifiés.

Le système n'optimise pas ses règles pour atteindre artificiellement un objectif journalier prédéterminé. Il recherche une espérance nette défendable sous contraintes. Aucune valeur de performance financière n'est publiée dans ce document.

### 7.2 Familles complémentaires

Alina possède également des briques de recherche pour d'autres approches de microstructure. Leur existence ne les rend pas actives dans le grand livre officiel.

| Famille | Périmètre canonique |
|---|---|
| Copy-Vault | Active en PAPER ; validation économique distincte. |
| Lead-Lag | Recherche historique, désactivée dans le moteur officiel. |
| Cross-Venue Dislocation | Infrastructure d'analyse des écarts inter-places ; désactivée dans le moteur officiel. |
| TWAP / métasignaux, OFI / microprice, consensus d'entités | Observation ou recherche en mode SHADOW, sans PnL canonique. |
| Arbitrage triangulaire, tenue de marché | Recherche uniquement. |
| Carry / Funding Carry | Désactivé ; le financement reste un coût pertinent de la simulation. |

Les travaux inter-places doivent conserver la différence entre un écart théorique au prix médian et une dislocation exécutable après profondeur des deux jambes, frais, synchronisation, mouvements adverses et risque d'exécution non atomique. Aucune réactivation ne peut être déduite d'un projet d'amélioration ou d'une présence de code.

---

## 8. Modélisation de l'exécution et grand livre PAPER

La chaîne économique utilise une représentation contrôlée des intentions et des opérations simulées :

```text
Observation admissible
        → signal connu au moment de la décision
        → contrôles de fraîcheur et de risque
        → intention PAPER
        → simulation au prix et à la taille admissibles
        → fill total, partiel ou refus
        → suivi de position
        → réduction ou sortie simulée
        → écritures du grand livre et attribution économique
```

L'exécution simulée doit traduire les contraintes réelles des observations, sans jamais prétendre avoir effectué une opération sur une place.

Les modèles et contrôles couvrent, selon la politique et les données admissibles, le spread, le prix moyen pondéré (VWAP), les frais maker/taker, le glissement, la latence, les fills partiels ou manqués, la capacité, les coûts du financement et les conditions de sortie. L'incertitude d'une file d'attente ou d'un impact de marché doit rester visible, et ne doit pas être remplacée par une hypothèse favorable non justifiée.

### Vérité économique

Le résultat net se définit à partir des entrées et sorties exécutables simulées, frais et financement inclus. Le spread et le glissement doivent être intégrés dans les prix simulés ou dans les coûts de manière cohérente, sans les compter deux fois.

Le grand livre rapproche soldes, positions, expositions et événements économiques. Une mesure non calculable est documentée avec son motif ; un prix ou un coût absent ne devient pas un zéro.

---

## 9. Intelligence artificielle et intelligence événementielle

Alina Smart Flow associe des mécanismes déterministes à des outils d'assistance à la recherche. Les composants d'apprentissage, d'analyse, de mémoire, de collecte d'échantillons et de promotion sont séparés de l'autorité économique du moteur.

### 9.1 Assistance quantitative locale

Les travaux d'assistance par modèle de langage local, notamment sur une classe de modèles de 14 milliards de paramètres, visent à structurer les connaissances du laboratoire, synthétiser les essais, analyser les refus, détecter les incohérences et proposer de nouvelles hypothèses testables.

Les travaux portent aussi sur la sélection d'horizons effectivement évaluables, la mémoire des motifs de refus et la comparaison de recommandations à des témoins indépendants.

L'IA n'est pas une preuve en soi. Ses recommandations nécessitent des données admissibles, une expérience identifiée, des contrôles déterministes et une validation indépendante de la recommandation.

Elle ne peut notamment pas :

- inventer des observations, des coûts, des résultats ou des horodatages ;
- modifier une politique gelée en fonction d'un segment réservé ;
- transformer un diagnostic en certificat économique ;
- autoriser un ordre ou un transfert ;
- contourner une porte de risque ou une règle de provenance.

Le degré d'intégration et l'efficacité d'assistance font l'objet d'évaluations distinctes. La simple disponibilité d'un modèle ne démontre ni sa supériorité ni son aptitude à piloter le moteur.

### 9.2 Event Intelligence

Le sous-système Event Intelligence structure les observations d'événements, les sources directes, les signaux macro, les régimes, les features, les corrélations temporelles, les mécanismes de corroboration et les ponts expérimentaux vers les familles de recherche.

Il dispose d'un registre de **120 idées** et d'une classification distinguant l'implémentation, le branchement, l'état des données et la recevabilité des preuves. La présence structurelle d'une idée ne vaut pas démonstration de son apport économique.

---

## 10. Gestion du risque et sécurité par conception

Le système maintient la séparation entre acquisition de données, prédiction, décision simulée, exécution PAPER et preuve.

Les invariants sont non négociables :

- aucune clé privée de portefeuille, seed phrase ou signature de transaction ;
- aucun ordre réel, aucun ordre testnet, aucun chemin transactionnel opérationnel ;
- aucun dépôt, retrait, transfert ou mise de fonds ;
- aucun SDK de trading réel activé dans le chemin canonique ;
- aucun contournement de la causalité ou des limites de risque ;
- aucun élargissement de stratégie par changement implicite de configuration ;
- aucun secret exposé dans les catalogues ou rapports publics.

Le moteur officiel utilise les interfaces publiques d'observation. Les adaptateurs historiques et modules de recherche éventuels ne sont pas une autorisation de câblage transactionnel. Le périmètre canonique est déterminé par les contrats de sécurité et le registre de stratégies, pas par le nom d'un fichier.

La logique `FAIL-CLOSED` impose la prudence lorsque l'identité, l'état, le prix, le coût ou la continuité nécessaires ne sont pas démontrés. La sécurité économique comprend aussi le refus d'une information future, d'un double comptage ou d'un coût tronqué.

---

## 11. Orchestration, observabilité et traçabilité

Le logiciel possède un plan de contrôle canonique, des campagnes identifiées, des reçus d'étape, des mécanismes d'idempotence, des checkpoints et des états explicites.

```text
IDLE → COLLECT → ANALYZE → DRAIN → QUALITY → REPLAY
     → BACKTEST → OOS → FORWARD_PAPER → PNL_PROOF → SCOREBOARD → DONE
```

Ce schéma respecte le contrat de progression du projet ; le passage effectif d'une porte dépend de ses preuves et non de la simple présence d'un état.

Les rapports permettent de dissocier :

- progression d'une campagne et disponibilité effective de sa source ;
- collecte observée et données durablement conservées ;
- intégrité d'octets et qualification de leur contenu ;
- quantité de données et nombre de décisions évaluables ;
- candidat recherché et politique gelée ;
- tests techniques, compatibilité de rejeu et preuve économique.

L'observabilité vise à fournir une explication exploitable d'une interruption, d'un manque et d'un refus, afin que le prochain travail s'attaque à la cause plutôt qu'à une répétition aveugle.

---

## 12. Assurance qualité et recherche reproductible

Le projet recourt aux contrôles unitaires, tests de régression, tests de contrats, tests d'intégration, tests de chemins de reprise, validations de données et audits de sécurité. Les tests de parité surveillent notamment les divergences introduites par des optimisations de format et de lecture.

Les preuves doivent être rattachées à un SHA ou à une version de travail identifiée, à un corpus précis et aux paramètres effectivement utilisés. Un succès sur un échantillon synthétique ne constitue pas un résultat empirique. Une suite de tests réussie ne certifie pas à elle seule une chaîne opérationnelle complète ni une rentabilité.

Les campagnes cloud utilisent des workflows GitHub-hosted. L'exécution du laboratoire et l'outillage opérateur disposent de leurs propres contraintes de ressources. Les fonctions de reprise ne doivent pas introduire de dépendance à un ordinateur personnel pour le contrôle cloud.

---

## 13. Organisation du code

Le runtime de référence est organisé en modules Python spécialisés. Les anciens noms HyperSmart et certains identifiants historiques sont conservés pour préserver la compatibilité des interfaces et des formats.

```text
src/hl_observer/
  collection/          Acquisition, horloges et carnets
  data_sources/        Sources et rattrapage
  datasets/            Manifestes, qualification, coffre et restauration
  market_truth/        Contrats et représentation des conditions de marché
  copy_vault/          Sémantique Copy-Vault
  backtesting/         Laboratoire, corpus et recherche expérimentale
  replay/              Rejeu et qualité de données
  paper_trading/       Mécanique d'exécution simulée
  ledger/              Grand livre et rapprochement
  simulation/          Simulation et mesures économiques
  strategies/          Autorité de périmètre économique
  risk/                Contrôles de risque
  event_intelligence/  Contexte événementiel et régimes
  ml/                  Composants d'apprentissage et d'analyse
  research/            Expérimentations quantitatives
  arbitrage/           Briques de recherche inter-places
  control_plane/       Orchestration et reçus
  security/            Contrats et audits de sécurité
  ops/                 Outillage opérationnel

config/                Configurations versionnées
catalog/               Catalogues et métriques de référence
tools/                 Outillage de restauration et de diagnostic
tests/                 Contrats, régressions et validations
docs/                  Spécifications, registres et feuilles de route
.github/workflows/      Campagnes cloud et intégration continue
```

### Envergure du développement

L'inventaire statique de la copie de travail du 29 décembre 2026 recense **plus de 2 300 fichiers Python dans le runtime**, **plus de 3 300 fichiers Python dans les tests** et **plus de 26 000 définitions de tests**. Le runtime et les tests représentent ensemble plus de 870 000 lignes de sources Python, commentaires et lignes vides compris. Ces chiffres décrivent la taille de l'architecture locale inspectée ; ils ne signifient pas que chaque fichier ou test est déjà publié, exécuté ou fonctionnel dans toutes les configurations.

Les surfaces historiques de compatibilité ne doivent pas créer une deuxième autorité économique ni une nouvelle architecture concurrente.

---

## 14. Exploitation et développement

Prérequis de développement : Python 3.11 ou supérieur, Git et ressources disque/mémoire adaptées au périmètre d'expérience.

Installation et contrôles initiaux depuis une copie du dépôt :

```bash
python -m pip install -e ".[dev]"
python -m hl_observer doctor
python -m hl_observer safety-audit
python -m hl_observer --help
```

Les outils de découverte optionnels sont isolés du chemin canonique. Les connecteurs ne doivent être utilisés que pour les lectures compatibles avec les règles du projet.

### Lanceurs opérateur

| Lanceur | Responsabilité |
|---|---|
| `LANCER_COLLECTEURS_COPY_VAULT.cmd` | Collecte des observations utiles au périmètre Copy-Vault. |
| `RATTRAPAGE.cmd` | Rattrapage des données selon le circuit autorisé et existant. |
| `Certificateur Coffre Fort.cmd` | Qualification manuelle, contrôles de données et préparation des preuves. |
| `ALINA_SYNC_COMPLETE.cmd` / `.sh` | Synchronisation et restauration selon le contrat d'entrée utilisé. |
| `LANCER_LAB_QUANT_COPY_VAULT.cmd` | Recherche quantitative et simulation sur les corpus préparés. |
| `LANCER_HYPERSMART.cmd` | Interface du moteur de simulation canonique. |
| `POUSSER-GITHUB.cmd` | Réconciliation et publication du code sans forcer l'historique. |

La disponibilité et les modes de chaque lanceur doivent être vérifiés au SHA courant avant son exécution. Le lancement d'une étape n'autorise pas celui des autres. Une collecte, une restauration massive et une analyse de données ne doivent pas être déclenchées automatiquement à partir de ce document.

Le contrat de référence se trouve dans `SECURITY.md`, la spécification canonique et le code du périmètre actif. Les règles opératoires, paramètres précis et preuves techniques détaillées sont conservés dans les documents spécialisés.

---

## 15. État de maturité et axes d'amélioration

L'envergure de la plateforme repose sur une infrastructure distribuée, des catalogues de grande taille, des protections d'intégrité, une chaîne de microstructure et un laboratoire conçu pour la recherche reproductible.

| Axe | Lecture de maturité |
|---|---|
| Collecte et qualification multi-sources | Composants et campagnes présents ; couverture réelle à qualifier par canal et période. |
| Catalogues et preuves d'intégrité | Architecture en place ; complétude globale, déduplication et restauration restent des preuves distinctes. |
| Coffre privé et lecture à la demande | Migration et vérification avancées ; raccordement complet au lecteur canonique à certifier. |
| Laboratoire haute fidélité | Architecture en deux phases et outils spécialisés ; améliorations récentes de profondeur, reconstruction et performance en validation. |
| Modélisation Copy-Vault | Périmètre canonique défini, moteur et contrôles spécialisés ; évaluation économique indépendante requise. |
| Intelligence artificielle de recherche | Outils et travaux d'assistance ; efficacité et intégration à évaluer sans déplacer les garde-fous. |
| Familles complémentaires | Briques expérimentales hors du périmètre actif ; aucune activation implicite. |

Cette évolution est guidée par la qualité croissante des données, l'amélioration des performances informatiques et la réduction des ambiguïtés de preuve. Les travaux en cours restent identifiés comme tels. La rentabilité n'est pas affirmée dans cette documentation.

---

## Conclusion

**Alina Smart Flow incarne une approche de haute ingénierie quantitative : l'union de la microstructure financière, de l'infrastructure de données, du calcul déterministe, de l'intelligence artificielle de recherche et de la validation scientifique appliquée aux marchés numériques.**

Le projet est construit pour progresser par des preuves, conserver la mémoire des expériences, améliorer ses capacités techniques et repousser les limites de la recherche reproductible, tout en restant strictement dans un environnement de simulation.

**Observer. Comprendre. Reconstruire. Tester. Vérifier. Améliorer.**

