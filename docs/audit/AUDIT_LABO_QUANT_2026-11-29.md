# Audit quantitatif du labo — 29/11/2026

Demandé par Florent le 29/11. Chaque constat est mesuré sur le dépôt ou le coffre ; aucun n'est une opinion.
Il ne reprend pas les 120 chantiers de Codex (`LAB_QUANT_120_CHANTIERS.json`), qui portent sur le moteur de copie.
Les suites données à chaque constat sont dans la feuille de route (`AVANCEMENT_OBJECTIF.md`).

## Constats, du plus lourd au plus léger

| n° | Constat | Mesure | Conséquence | Suite |
|---|---|---|---|---|
| 1 | Les coûts simulés sont presque deux fois trop élevés | Demi-écart mesuré sur les carnets : médiane 1,90 bps sur les 75 coins traités (90e centile 4,83) ; le protocole supposait 8 bps. Coût par côté réel ≈ 7,5 bps au lieu de 13,5 | Des stratégies jugées nulles peuvent être positives ; tout résultat « après coûts » d'avant le 29/11 est pessimiste | Chantier 1 : vague 6 à coûts mesurés |
| 2 | Le moteur de copie ne peut plus rien prouver | Le juge v8 exige le marqueur `aggregation_closed_at_ms` ; il n'apparaît QUE dans le fichier du juge, aucun collecteur ne l'écrit. Campagne du 28/11 12 h 16 : 0 décision de preuve, 857 173 écartées | Le compteur des 30 jours de suivi ne peut pas démarrer, quelle que soit la durée de collecte | Chantier 29 : à remonter à Codex ; chantier 20 |
| 3 | Les études du labo ne tournent plus | L'étude « ouvertures » charge 44,6 M de fills d'un coup (≈ 9 Go) ; dernier calcul le 25/11 ; les verdicts affichés datent du 24-25/11 | Les jours collectés depuis ne sont pas comptés (19 affichés, 23 réels) | Chantier 5 ; compte léger déjà en place |
| 4 | 7 Go de données certifiées ne nourrissent aucune étude | Lues seulement par le chargeur générique : `trades_marche` 2,85 Go, `explorer_tx` 1,93, `micro_l2` 1,23, `micro_trades` 0,96, `venue_book`, `venue_dispersion`, `liquidation`, `overshoot`, `vault_ledger` | Flux d'ordres, liquidations, écarts entre places : aucun signal n'en est tiré | Chantiers 2, 11, 12, 13, 21 |
| 5 | Dix positions de 10 USDC ne permettent de prouver qu'un très gros avantage | Bruit du portefeuille ≈ 1,7 % par jour ; sur 820 jours et 72 essais, le meilleur du hasard atteint 1,13 de Sharpe annualisé en médiane, 2,25 au 95e centile | Un signal net en classement (t = −8) ne devient pas un gain prouvable | Chantiers 8, 10, 26 |
| 6 | Le nombre d'essais compté par le moteur de copie relève fortement la barre | N = 8 647 contre 205 la veille ; barre du Sharpe attendu sous l'hypothèse nulle : voir tableau ci-dessous | Un candidat doit dépasser une barre bien plus haute qu'avant | Chantier 9 |
| 7 | Le verrou hors échantillon pouvait glisser d'un jour par jour | Le gel d'une nouvelle vague recalculait les dates sur le panel du jour | Un jour d'OOS serait entré dans la sélection ; trouvé avant toute mesure | Corrigé le 29/11, test ajouté |
| 8 | L'entrée de la copie attend la bougie d'une heure | Jusqu'à 61 minutes après l'observation, alors que des bougies 5 minutes existent depuis le 24/10 | L'avantage éventuel des premières minutes est invisible | Chantier 7 |

## Barre du Sharpe attendu sous l'hypothèse nulle, selon le nombre d'essais

Calculé avec `sharpe_max_attendu` du dépôt, variance théorique 1 / (T − 1).

| Jours de sélection | N = 36 | N = 72 | N = 205 | N = 8 647 |
|---|---:|---:|---:|---:|
| 108 jours (moteur de copie) | 3,97 | 4,46 | 5,12 | 7,06 |
| 820 jours (facteurs de marché) | 1,43 | 1,61 | 1,85 | 2,55 |

Sharpe annualisé qu'un candidat doit dépasser rien que pour égaler le meilleur du hasard. Lecture : avec 108 jours, le moteur de copie ne peut retenir qu'un avantage gigantesque (Sharpe > 5), quel que soit le soin du comptage ; c'est la durée de la collecte qui commande, bien plus que le nombre d'essais. Les facteurs de marché, avec 820 jours, ont une barre trois fois plus basse : c'est là que la recherche a le plus de chances d'aboutir.

## Ce que l'audit recommande, dans l'ordre

1. Rejouer tout avec les coûts mesurés (en cours).
2. Tirer des signaux des 7 Go de données inutilisées, avec un découpage déclaré avant mesure.
3. Faire émettre le marqueur de clôture par la collecte, sinon le moteur de copie reste à zéro preuve.
4. Alléger les études pour qu'elles tournent chaque jour à côté des collecteurs.
5. Juger chaque signal sur un portefeuille large pour la preuve, et n'exécuter que les 10 positions.

## Les 30 chantiers ouverts le 29/11 (état à tenir à jour ici)

| n° | Chantier | État au 29/11, 15 h |
|---|---|---|
| 1 | Mesurer les vrais coûts (écarts des carnets) et rejouer les stratégies | FAIT : coût réel ≈ 7,5 bps par côté ; meilleur net +10,4 bps/jour ; toujours 0 candidat (bruit, pas coût) |
| 2 | Signaux tirés des données inutilisées (liquidations, intérêt ouvert, flux, positions) | FAIT pour ce qui est testable (voir 11 et 12) ; le reste attend des mois de collecte |
| 3 | Signal volatilité / forte hausse comme filtre de la copie | FAIT sur la table en cache (moteur non modifié) : aucun écart significatif (|t| ≤ 1,2 sur 16 comparaisons) |
| 4 | Portage couvert, avec collecte des prix au comptant | FAIT : collecteur des prix au comptant écrit et validé (à lancer par Florent) ; règle gelée (HYPE, ZEC, BTC), suivi PAPER quotidien avec les vrais prix des deux jambes |
| 5 | Alléger les études du labo | compte léger, écran et lecture légère de l'hypothèse FAITS ; l'étude canonique (44,6 M de fills) ne tient plus en mémoire : réécriture par shard à faire avec Codex |
| 6 | Exécution en ordres passifs (maker) | FAIT : économie mesurée de 2,1 à 2,6 bps par côté (24 coins, 28 h) ; meilleure piste Sharpe 1,52 → 1,63 |
| 7 | Courbe de décroissance de l'avantage du leader (5 à 60 min) | FAIT : gain nul après l'entrée à 5, 15, 30, 60 min et 4 h ; coût aller-retour 12,4 bps |
| 8 | Puissance statistique affichée dans chaque rapport | FAIT pour les rapports des facteurs |
| 9 | Nombre d'essais effectif et barre DSR | FAIT pour les facteurs : 62 cellules = 21 essais indépendants ; barre théorique 1,33, placebo 1,96 |
| 10 | Placebo sans biais et portefeuille d'inférence diversifié | portefeuille large FAIT (vagues 7 et 8) : meilleur Sharpe 1,52, p placebo 0,21 ; placebo sans biais à faire |
| 11 | Signal de cascade de liquidations | FAIT (journalier, avril-août 2026, source externe) : aucun signal prédictif (|t| ≤ 1,2) |
| 12 | Intérêt ouvert, prime et funding (dont funding extrême négatif) | FAIT pour OI et prime : aucun signal ; funding extrême à 24 h non testé (données horaires) |
| 13 | Flux d'ordres agressifs agrégé | BLOQUÉ PAR LES DONNÉES : 3 semaines de collecte propre seulement |
| 14 | Positions et ordres en attente des leaders, agrégés par coin | BLOQUÉ PAR LES DONNÉES : collecte depuis le 11/11 seulement |
| 15 | Règle de sélection des vaults et dépôt HLP | FAIT : règle +0,99 %/mois (t 2,11) mais c'est surtout HLP ; HLP seul +1,28 %/mois sur 31 mois (t 3,65) ; 29 vaults gelés et suivis |
| 16 | Nouveaux listings et déblocages de tokens | listings : +9,3 % par événement sur la sélection, mais **hors échantillon (second regard, 29/11) : 5 événements seulement, moyenne +1,8 %, une perte de −76 % → NON PROUVÉ**, et l'occasion s'est tarie (0,7 listing par mois) ; déblocages : excès +1,7 %, p 0,11 → non prouvé |
| 17 | Filtre de régime de marché | FAIT : n'améliore pas (Sharpe 1,31 contre 1,52) |
| 18 | Combinaison simple des signaux (pondération par IC glissant) | FAIT : échec (Sharpe −0,15 et 0,09) |
| 19 | Gestion du risque et taille des positions | FAIT : exposition réduite en période bruyante → Sharpe 1,85 (barre 1,96) |
| 20 | Suivi PAPER quotidien et tableau de bord des hypothèses | passage quotidien FAIT et exécuté (`tools/suivi_quotidien_labo.py`) ; page unique à faire |
| 21 | Plan de validation pour les données qui ne commencent qu'en 2026 | FAIT : exploration 26/02 → 27/08/2026, OOS commun fermé 28/08 → 27/11/2026 (registre) |
| 22 | Règles et frais Hyperliquid vérifiés à la source | FAIT : perps 4,5 / 1,5 bps ; comptant 7 / 4 ; ordre minimum 10 $ confirmé (doc officielle) |
| 23 | Qualité des bougies et biais du survivant | bougies contrôlées : propres ; biais du survivant non chiffré |
| 24 | Rejouer les signaux à l'échelle 4 heures | FAIT : surprise de volume Sharpe 1,83, p placebo 0,026 sur la sélection ; **hors-échantillon ouvert le 29/11 (9 mois) : +1,4 bps/jour, +3,9 %, p 0,40 → NON PROUVÉE** (+13 % sur 6 mois puis −9 % sur 3) ; suivi PAPER maintenu |
| 25 | Suivi de tendance directionnel à volatilité ciblée | FAIT : meilleur +8,5 bps/jour, Sharpe 0,49, p placebo 0,32 ; bat « détenir » mais pas le hasard |
| 26 | Portefeuille de stratégies | FAIT : panier de 11 cellules, Sharpe 1,26, p placebo 0,31 → pas mieux que le hasard |
| 27 | Regard hors échantillon et tests de résistance avant toute promotion | tests de résistance FAITS ; **regard hors échantillon UTILISÉ le 29/11 pour la candidate 4 h : non prouvée** ; plus aucun regard possible pour ce labo |
| 28 | Intégration au labo, tests et recensement des données | FAIT : passage quotidien à 6 étapes, lancé seul par l'écran de suivi (une fois par 20 h) ; recensement et règles du dépôt vérifiés ; suite complète à passer avant poussée |
| 29 | Coordination avec Codex et relance de la boucle | FAIT : 6 points revérifiés et écrits dans la feuille de route ; boucle non relancée (preuve à zéro tant que le marqueur de clôture manque) |
| 30 | Pousser sur GitHub et bilan régulier | bilans faits ; poussée en attente du « pousse » de Florent (suite complète à passer avant) |
