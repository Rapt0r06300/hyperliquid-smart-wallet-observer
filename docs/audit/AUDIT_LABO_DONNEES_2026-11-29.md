# Audit du labo : se sert-il vraiment des données du coffre ? (29/11/2026, soir)

Demande de Florent. Tout est mesuré sur le coffre local, le registre des études et le code ; rien n'est supposé.

## Le constat en une phrase

Le coffre contient **45,8 Go** (16 278 shards, 22 familles). Le labo en tire trois choses : les décisions des leaders, des prix à l'heure, et **un seul nombre par coin** (le demi-écart médian) à partir de 32,4 Go de carnets. **7,4 Go ne sont lus par aucune étude.**

## Ce que chaque famille devient

| Famille | Taille | Depuis | Ce que le labo en fait aujourd'hui | Verdict |
|---|---:|---|---|---|
| bbo | 24,5 Go | 26/10 | demi-écart médian par coin (1 ligne sur 5 lue) | **gâchée** : 1 nombre par coin |
| micro_bbo | 4,7 Go | 10/11 | idem | **gâchée** |
| book_l2 | 3,2 Go | 01/10 | idem | **gâchée** : la profondeur n'est jamais lue |
| fills_forward | 3,8 Go | 13/04/2025 | décisions des leaders | utilisée (études lourdes hors mémoire) |
| trades_marche | 2,9 Go | 01/05 | rien | **jamais lue** |
| explorer_tx | 1,9 Go | 08/11 | rien | **jamais lue** |
| micro_l2 | 1,2 Go | 07/11 | rien | **jamais lue** |
| micro_trades | 1,0 Go | 07/11 | rien | **jamais lue** |
| fills_backfill | 0,5 Go | 2023 | décisions reconstruites | utilisée |
| asset_ctx | 0,5 Go | 01/04 | lue par une étude, intérêt ouvert non exploité | sous-utilisée |
| snapshot | 0,4 Go | 26/10 | réplication lente | utilisée, trop peu de jours |
| candle | 0,4 Go | 2020 | prix à 1 h (moteur), 5 min, 4 h, 1 j | utilisée |
| allmids | 0,3 Go | 26/10 | prix milieu | utilisée |
| venue_book, venue_dispersion | 0,3 Go | 26/10 | rien | **jamais lues** |
| liquidation | 0,08 Go | 10/10/2025 | un test journalier (mon outil) | sous-utilisée |
| position | 0,08 Go | 11/11 | réplication lente | sous-utilisée (levier, prix de liquidation non lus) |
| funding_history | 0,07 Go | 11/2023 | portage, coûts | utilisée |
| vault_portfolio | 0,02 Go | 11/11 | persistance, règle des vaults | utilisée |
| leader_orders | 0,01 Go | 11/11 | étude « ordres » (30 % du notionnel visible à l'avance) | sous-utilisée |
| overshoot, vault_ledger | 0,02 Go | 26/10, 10/08 | rien | **jamais lues** |

## Les douze défauts mesurés

1. **Le carnet est réduit à un nombre.** `load_half_spreads` lit une ligne sur cinq des carnets et n'en garde que la médiane par coin. Ni l'écart à l'instant du fill, ni la profondeur, ni le déséquilibre ne sont jamais joints à une décision.
2. **7,4 Go ne sont lus par aucune étude** : transactions de marché, carnets fins, transactions de l'explorateur, écarts entre places, retraits des vaults.
3. **Le moteur ne voit que des étiquettes.** Ses 8 647 cellules croisent action, agressivité, tendance, session, taille, consensus, funding payé ou reçu. Aucune donnée de carnet, de flux, d'intérêt ouvert ni de liquidation.
4. **Il juge trop tard et trop loin.** Une décision n'est utilisable que 6 minutes après le dernier fill (`t_available − t_last` = 360 s, constant) ; les horizons sont 4, 12, 24 et 48 heures. Rien à la minute.
5. **Sa preuve est à zéro.** Le juge v8 exige un marqueur de clôture que rien n'écrit : la table du 28/11 à 11 h 59 n'a plus de population de validation (265 275 décisions « exclues »). Les tables de la veille en avaient 174 687.
6. **Les études ne tournent plus.** Neuf études au registre, dernier passage entre le 24 et le 28/11, toutes « plus de données » ou « non prouvé ». « Ouvertures » charge 44,6 M de fills : elle dépasse la mémoire de la machine.
7. **Le compte PAPER en direct n'a jamais traité.** Aucun registre pour ALPHA ni PROBE ; cinq refus pour RAW_PROBE le 25/11 (`EDGE_UNMEASURABLE`). Aucune preuve en avant ne s'accumule de ce côté.
8. **Chaque étude relit le coffre à sa façon.** Pas de base commune légère : des minutes à des heures de lecture, et la mémoire qui déborde. C'est la cause des points 1, 2 et 6.
9. **Un seul modèle d'exécution** (ordre agressif, 12,4 bps aller-retour médian). L'entrée passive, mesurée 2,1 à 2,6 bps moins chère par côté, n'existe pas dans le moteur.
10. **Le prix d'entrée du leader est incohérent** avec les bougies dans la table (écarts de centaines de bps en moyenne).
11. **67 tests rouges** sur 21 663 (suite complète du 29/11), dont une partie déjà sur GitHub.
12. **L'historique est court là où il est riche** : les familles fines commencent entre le 26/10 et le 11/11 (cinq semaines). C'est beaucoup pour des questions à la minute, peu pour des questions au jour.

## La correction de fond

Construire **une fois** un magasin de barres à la minute, par coin et par jour, alimenté par toutes les familles (prix, écart, profondeur, flux signé, liquidations, intérêt ouvert, prime, écart entre places, flux des leaders). Chaque étude et le moteur liraient ce magasin au lieu du coffre : quelques secondes, peu de mémoire, et toutes les données enfin utilisables. Un test garde-fou échouerait dès qu'une famille du coffre n'alimente rien.

Les 50 tâches correspondantes sont dans la liste des tâches (#166 à #215) et résumées dans la feuille de route.
