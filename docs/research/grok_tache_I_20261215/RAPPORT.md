# Tâche I : suivre la « smart money » et les vaults sur les DEX perp — état des preuves et hypothèses écrites à l'avance

Recherche du 15/12/2026, sources publiques uniquement (Exa, Tavily). Chaque chiffre cité vient d'une source listée dans `SOURCES.md`, avec un niveau de fiabilité. Aucun chiffre d'Alina n'est inventé. Les deux seuls chiffres d'Alina utilisés sont ceux que tu as donnés : −14,3 bp médian par trade après frais, et +12,1 bp pour le meilleur réglage, sur les seuls jours d'entraînement.

## 1. Réponse courte

- **Fait.** Copier naïvement ne bat pas 0 après frais dans aucune des études trouvées :
  - social trading classique : [S1] [S2] [S3] ;
  - vaults Hyperliquid : [S6] [S7] [S8] ;
  - réplication avec retard de comptes Hyperliquid : [S10] ;
  - Polymarket : [S13].
- **Fait.** Sur Hyperliquid, il existe une information persistante, mais de très courte durée :
  - les « markouts » à 10 s des portefeuilles les plus informés persistent d'une fenêtre à la suivante (corrélation de Spearman 0,52) ;
  - ils ne valent qu'environ 2 à 3 bp [S11], moins qu'un aller-retour taker au palier 0 (2 × 4,5 = 9 bp, [S15]).
  Ce signal ne se copie pas tel quel. Il peut au mieux servir de filtre.
- **Fait.** Les seuls résultats positifs publiés viennent du *filtrage* (screening) et des *horizons longs* :
  - un filtre de compte ≥ 100 k$ garde un Sharpe net d'environ 1,5 à 1,7, même à 9,5–20 bp de coût par trade [S9], contre 0,1 à 0,7 sans filtre ;
  - copier quatre heures plus tard coûte environ 3,5 bp par trade, contre environ 9,5 bp à l'heure même du leader [S9] ;
  - pour les vaults, seule une règle « historique ≥ 1 an, faibles baisses » termine positive dans le backtest de [S7].
  Fiabilité moyenne : ces sources ne sont pas revues par des pairs.
- **Inférence (pas un fait).** Ton −14,3 bp médian ressemble à ce que la littérature prédit pour une copie au fil des fills, côté taker :
  - réplication de 22 comptes avec 10 s de retard : −6,96 bp en moyenne par épisode, déjà net de 9 bp de frais aller-retour [S10] ;
  - si Alina paie 9 bp aller-retour en taker, il resterait environ −5 bp de coût de retard et de sélection adverse avant frais. Je n'ai pas pu vérifier la façon dont le moteur compte ses frais : « non vérifiable » d'ici.
- **Inférence.** Le +12,1 bp sur les jours d'entraînement est ce qu'on attend du meilleur de plusieurs réglages essayés, même sans aucun edge réel [S16] [S17]. Il ne vaut rien tant qu'il n'a pas passé un holdout jamais regardé et une correction pour le nombre d'essais (voir §4).

## 2. Ce que disent les sources

### 2.1 Social trading classique (eToro, ZuluTrade…) : pas d'alpha après coûts
- [S1] Dorfleitner et coll. (2018, QREF) :
  - investir dans les leaders aux plus forts rendements cumulés mène à de lourdes pertes ;
  - aucune stratégie ne montre d'alpha positif à 4 facteurs (Carhart) après coûts de transaction ;
  - une forte activité de trading va avec de *moins bons* rendements.
- [S2] eToro, 2013, 164 634 traders (arXiv 2507.01817) :
  - les trades copiés font en moyenne −61,24 bp, contre +1,15 bp pour les traders qui ne copient pas ;
  - la performance passée ne prédit pas la performance future ;
  - les « explorateurs » qui révisent souvent leurs choix font mieux.
- [S3] Nasr, Pecchioli et Huck (2026, FRL) : +2 % anormal avant un pic de popularité, aucune persistance ensuite.
- [S4] Apesteguia et coll. (2020, Management Science), expérience : montrer les meilleurs et permettre de les copier augmente la prise de risque.

### 2.2 Vaults Hyperliquid : le classement est un piège de survie
- [S5] Documentation Hyperliquid : le leader garde 10 % des profits du suiveur et doit détenir ≥ 5 % du vault. Le blocage est d'1 jour pour un vault utilisateur et de 4 jours pour HLP.
- [S6] Neutralis (30/11/2026) :
  - 74,2 % des vaults à PnL non nul sont en perte ; le solde net est d'environ −98,8 M$ ;
  - part encore ouverte selon l'année de création : 2023 21 %, 2024 23 %, 2025 44 %, 2026 62 % ;
  - parmi les 20 vaults au plus fort APR, 12 ont un PnL cumulé négatif ;
  - l'APR affiché correspond à peu près au dernier mois annualisé ;
  - créer un vault coûte 10 000 USDC.
- [S7] Botsfolio (2/11/2026), 9 470 vaults, dont environ 2/3 fermés et 58 % n'ayant jamais tenu 1 k$. Sur les 1 815 vaults ayant tenu ≥ 10 k$ :
  - 33 % ont gagné ; rendement médian sur leur vie −37,3 % ; pire baisse médiane 61 % ;
  - seuls 56 sur 1 814 (3,1 %) battent régulièrement leur référence, qui est leur propre produit ;
  - top 10 par rendement à 30 jours, suivi un an : −49,3 % médian, 74 % en perte, 0 % encore dans le top 10 ;
  - top 10 par solde : −11,7 % ;
  - « suivre le n° 1 » : 10 000 $ devenus 0 $ ;
  - règle « historique ≥ 1 an, faibles baisses » : 10 000 $ devenus 12 510 $, 67 % des cas gagnants.
- [S8] Bitquery (20/11/2026) :
  - 64 % des portefeuilles déposants en vaults utilisateurs sont en perte ;
  - sur les 17 929 portefeuilles qui ont essayé HLP et des vaults utilisateurs, 91 % gagnent dans HLP et 62 % perdent avec les leaders ;
  - les leaders eux-mêmes ont perdu 55,9 M$ sur leur propre part.

### 2.3 Copier des comptes Hyperliquid : le coût du retard
- [S10] Rodríguez Vargas (SSRN, 2/11/2026, non revu par des pairs), 22 comptes choisis sur les mêmes périodes que le test (pas de holdout), retard de 10 s, tolérance de prix de 60 s :
  - épisode entier : **−6,96 bp** de moyenne nette sur 540 452 épisodes (frais suiveur de 9 bp aller-retour) ;
  - copie fill par fill : +4,5 M$ à l'échelle des leaders, mais deux comptes rejetés par les propres critères de l'étude portent plus de 100 % du profit. Les 20 autres font ≈ −13 k$ ensemble ;
  - un seul compte fournit 90 % des épisodes ;
  - **piège mesuré** : les épisodes exclus faute de prix sous 60 s portaient 41,3 % du PnL d'origine. Exclure ce qu'on ne sait pas prix-er change le résultat ;
  - dépôts et gains doivent être séparés ;
  - une couverture du leader sur un autre marché, copiée sur un seul marché, devient une exposition directionnelle.
- [S9] Nguyen et Chan, « Screening beats ranking » (Zenodo et page de recherche Talyxion, en révision, non revu par des pairs) :
  - 47 220 portefeuilles du leaderboard : Sharpe 3,4 choisi avec le recul, 1,41 brut et 1,22 net choisi sur le seul passé (corrigé en 11/2026 après un défaut d'échantillonnage de la série allTime qui avait fait perdre 5 446 historiques) ;
  - copier à la clôture de l'heure du leader coûte environ 9,5 bp par trade, contre environ 3,5 bp quatre heures après (19 543 fills de 20 leaders) ;
  - panier de 20 portefeuilles non filtrés : Sharpe net 1,25 à coût nul, 0,73 à 9,5 bp, 0,12 à 20 bp. Avec le filtre « compte ≥ 100 k$ » : 1,89, 1,71 et 1,53 ;
  - rang du Sharpe passé contre rendement sur 9 semaines : +0,09 seulement, contre +0,54 pour le bêta de marché. Ce qui « marche » est surtout de l'exposition au marché ;
  - une règle plus belle (Sharpe brut 3,06), choisie sur les mêmes 66 semaines que le test, a été retirée : Sharpe dégonflé net de 0,29.
- [S11] Ding et Zhai (ICAIF 2026), données L4 Hyperliquid de juillet 2026 :
  - classement des portefeuilles par markout à 10 s : persistance de Spearman 0,52 ;
  - décile du haut : 2,20 bp en validation ; ventile du haut : 3,11 bp ; déciles 1 à 8 : ≤ 0,60 bp ;
  - le markout du décile du haut passe de 1,25 bp à 0,5 s à 2,11 bp à 10 s et reste élevé à 5 min ;
  - l'avantage tient sous des retards de 200 à 300 ms ;
  - ce n'est pas de l'arbitrage de latence entre places, et la spécification a été choisie après coup.
- [S12] Jia, Moallemi et coll. (AFT 2026), 729 540 portefeuilles :
  - les traders passant par l'interface perdent 1,11 Md$ (dont 725 M$ de frais et 226 M$ de sorties forcées) ;
  - les teneurs de marché gagnent 208 M$ ;
  - les algorithmes preneurs sont à peu près à l'équilibre ;
  - les ouvertures « front-end » suivent les rendements récents ; les autres groupes ouvrent à contre-courant.
- [S14] Albers et coll. (SSRN 2026) : les ordres post-only rejetés prédisent le mid à 10 s, mais l'effet total le plus favorable vaut ≈ 0,72 bp, sous le frais taker minimal (lecture de [S14b]). Ce n'est pas une piste pour Alina.

### 2.4 Ailleurs (Polymarket, meme coins)
- [S13] Jia et Sun (arXiv 2610.34754) :
  - 68,66 % des portefeuilles en perte ; le top 1 % porte 89,2 % des profits ;
  - un vrai essai de copie : +44,18 en papier, mais −11,89 sans un seul trade, et −3,04 en réel ;
  - les achats réels sont exécutés au-dessus du prix source 13 fois sur 20.
- [S13b] Oliphant (SSRN 2026) : sur Polymarket, les trades copiés battent de 1,62 point les trades propres du même suiveur. Seul résultat positif trouvé, sur un autre type de marché.
- [S13c] Luo et coll. (WWW 2026) : il existe une « pénalité d'imitation » mécanique. Le copieur perd même quand la smart money gagne, sauf avec le meilleur filtre.

## 3. Les pièges, et comment le labo doit les fermer

| Piège | Ce qui le prouve dans les sources | Garde-fou à exiger dans le labo |
|---|---|---|
| Survie | Environ 2/3 des vaults fermés [S7] ; biais de survie documenté dans les données de social trading [S19] ; série allTime qui perdait 5 446 historiques [S9] | Univers figé à la date de décision, avec les comptes fermés ou vidés. Un instantané de l'univers par jour, haché. Pas de liste du leaderboard « d'aujourd'hui » pour un jour passé. |
| Look-ahead (sélection) | Mêmes périodes pour choisir et pour valider [S10] ; Sharpe 3,4 avec le recul contre 1,4 point-in-time [S9] | Choix du leader au temps t avec des données < t − purge. Train, validation et holdout chronologiques. Le holdout ne s'ouvre qu'une fois. |
| Look-ahead (temps) | Spécification choisie après coup [S11] ; `userFillsByTime` limité aux 10 000 derniers fills [S15b] | Tout signal en `LOCAL_RECEIPT` mesuré (déjà en place : `signal_time_basis`). Un historique tronqué rend le compte inéligible, pas « partiellement connu ». |
| Coût du retard | −6,96 bp à 10 s [S10] ; 9,5 contre 3,5 bp selon l'heure [S9] | Grille de retard {mesuré, +1 s, +10 s, +60 s, +1 h, +4 h}. Le prix du suiveur vient du carnet au moment du suiveur, jamais du fill du leader. |
| Sélection par prix manquant | 41 % du PnL dans les épisodes exclus [S10] | Épisode sans prix exécutable = trade raté, compté, jamais écarté en silence (fail-closed : « inconnu n'est pas zéro »). |
| Frais | Palier 0 : taker 4,5 bp, maker 1,5 bp [S15] ; les frais sont le premier canal de perte [S12] | Toujours les frais du palier d'Alina (palier 0 pour 100 $). Grille maker / taker. |
| Funding, liquidation, ADL | Sorties forcées : 226 M$ [S12] ; funding exclu chez [S10] | Funding réel heure par heure. À levier x1, pas de liquidation, mais l'exposition reste limitée à 100 $. |
| Couverture partielle et grappes | Jambe de couverture copiée seule [S10] ; corrélation médiane entre portefeuilles +0,05 [S9] | Ne copier que l'exposition nette de tous les marchés du leader. Les grappes liées comptent pour un seul trader. |
| Tests multiples | t > 3 [S17] ; Sharpe dégonflé, PBO [S16] ; 75 % des fonds à alpha nul [S18] | Compter **tous** les réglages essayés, y compris celui à +12,1 bp. Sharpe dégonflé ≥ 0,95 ou t ≥ 3 sur le holdout. |
| Bêta déguisé | Rang du bêta 0,54 contre Sharpe passé 0,09 [S9] | Comparer chaque hypothèse à « tenir BTC/ETH à x1 » aux mêmes dates, et régresser sur le marché. |

## 4. Hypothèses testables, écrites à l'avance

Le détail exact (unité, mesure, seuils, critère d'abandon) est dans `hypotheses_preenregistrees.json`. Son SHA-256 sert de scellé : calcule-le et enregistre-le **avant** toute exécution. Le protocole commun est au §5. Les priorités sont mon jugement, pas un fait.

- **H1 Copie lente** (priorité 1) : n'entrer qu'au moins 4 h après l'ouverture du leader, sur les épisodes qu'il tient encore, avec un ordre maker (post-only) au meilleur prix. Ça s'appuie sur [S9] (3,5 bp à 4 h), sur le fait que les leaders utiles tiennent des heures, et sur [S12] (le taker est le premier canal de perte).
- **H2 Filtrer plutôt que classer** (priorité 1) : un filtre fixe (compte ≥ 100 k$, ancienneté ≥ 180 jours, pire baisse ≤ 30 %, pas plus de X % du PnL dans une seule semaine) avec des poids égaux bat le top N par PnL récent. Ça s'appuie sur [S7] et [S9].
- **H3 Position nette plutôt que fills** (priorité 1) : répliquer la position nette du leader tous marchés confondus, à pas horaire, avec une bande morte. On réduit ainsi le nombre de trades et les jambes de couverture isolées. Ça s'appuie sur [S10] et [S9].
- **H4 Consensus d'une cohorte** (priorité 2) : la position nette agrégée d'au moins N grappes indépendantes filtrées (H2), utilisée comme signal directionnel à 4–24 h, avec une entrée maker.
- **H5 Filtre « flux informé »** (priorité 2) : ne pas copier les portefeuilles toxiques de [S11], mais *suspendre* les entrées maker d'Alina quand leur flux va contre elles dans la seconde. La mesure est la sélection adverse des fills maker, avec et sans ce filtre.
- **H6 Contrôles négatifs** (obligatoires) : top 10 par rendement à 30 jours, et portefeuilles tirés au hasard à activité égale. **Ces bras doivent perdre.** S'ils gagnent dans le labo, le labo a un biais, et tout le reste est suspendu.
- **H7 Vaults sur longue durée** (priorité 3) : répliquer, en papier, les vaults qui passent la règle « ≥ 1 an, faibles baisses » de [S7], avec le blocage d'un jour comme retard minimal.

Hypothèses écartées d'avance, avec la raison :
- copier les fills à la seconde : coût de 7 à 10 bp attendu, contre un edge de 2 à 3 bp ;
- ordres rejetés : 0,72 bp au mieux [S14b] ;
- suivre la popularité : aucun pouvoir prédictif [S2] [S3].

## 5. Protocole commun
1. **Scellé.** Calculer le SHA-256 de `hypotheses_preenregistrees.json` et l'écrire dans le journal **avant** le premier calcul. Toute modification ultérieure crée une nouvelle version et compte comme un essai de plus.
2. **Données point-in-time.** Univers et métriques des leaders reconstruits à chaque date de décision avec les seules données reçues avant cette date (`LOCAL_RECEIPT`). Les comptes fermés ou vidés restent dans l'univers.
3. **Découpage.** Train, puis validation, puis holdout, dans l'ordre du temps, avec une purge égale au plus long horizon de détention. Le holdout n'est ouvert qu'une fois, pour toutes les hypothèses en même temps.
4. **Unité.** L'épisode copié (de plat à plat) chez Alina, à 100 $ et levier x1. Mesures : bp nets par épisode (médiane et moyenne) et PnL en dollars.
5. **Coûts.** Frais du palier 0, au maker ou au taker selon l'ordre réellement simulé. Glissement lu dans le carnet (BBO/L2) au moment du suiveur. Funding réel.
6. **Retards.** Retard mesuré, plus la grille de H1 si l'hypothèse le prévoit.
7. **Statistique.** Bootstrap par blocs d'une semaine. Une hypothèse est retenue seulement si la borne basse à 95 % de la moyenne nette est > 0 sur le holdout ET si le t est ≥ 3 ou le Sharpe dégonflé ≥ 0,95. Le Sharpe dégonflé est calculé avec N = nombre total d'essais du registre (réglage à +12,1 bp inclus). Il faut aussi au moins 200 épisodes et au moins 8 semaines.
8. **Robustesse.** Le signe doit rester positif sans la meilleure semaine, sans le meilleur leader et avec +2 bp de coût. Il faut aussi battre « tenir BTC/ETH à x1 » aux mêmes dates.
9. **Contrôles.** H6 tourne dans la même passe. Si un contrôle négatif est positif au-delà de son intervalle, le labo est suspect et rien n'est retenu.
10. **Sortie.** Un verdict par hypothèse : RETENUE, REJETÉE ou NON CONCLUANTE (pas assez de données). Le champion par défaut reste `AUCUN_TRADE`. Une hypothèse retenue passe ensuite au journal `DIRECT_LIVE_PAPER`, et rien n'est promu sans lui.

## 6. Ce qui reste non vérifiable d'ici
- La façon dont le moteur compte les frais (maker ou taker, palier), et donc la décomposition exacte du −14,3 bp.
- Le nombre de réglages essayés avant le +12,1 bp. Il faut ce nombre pour le Sharpe dégonflé.
- Si les données du labo contiennent les comptes et vaults fermés (biais de survie) et l'historique complet au-delà des 10 000 fills de l'API.
- Les sources [S6] à [S10] ne sont pas revues par des pairs. [S6], [S7] et [S8] sont des analyses d'entreprises du secteur, avec un intérêt commercial possible. Je ne cite leurs chiffres que comme ordres de grandeur.
