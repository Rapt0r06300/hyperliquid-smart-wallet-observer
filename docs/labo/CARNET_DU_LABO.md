# Carnet du labo — ce qu'il a essayé, ce qu'il a appris

Écrit par le labo lui-même (`tools/labo_cerveau.py`) après chaque série d'essais. PAPER : aucun ordre réel.

- **Le chiffre à suivre** : ce que rapporte un trade après frais, en points de base (pb) de la mise ; 1 pb = 0,01 %.
  Tant qu'il est négatif, aucune stratégie n'existe : ne rien faire (0 $) fait mieux.
- **Qui choisit les essais** : la statistique (ce qui a le moins perdu jusqu'ici), l'IA locale (ses propositions,
  vérifiées puis essayées), le hasard (pour découvrir ce que les deux autres ne voient pas), et l'hypothèse écrite
  d'avance. Chaque source est notée sur ses résultats ; sa part des essais suivants en dépend.
- **Niveau de preuve** : un progrès d'un passage au suivant se mesure sur les jours d'apprentissage. Ce n'est
  jamais une preuve de gain : seuls les jours tenus à l'écart, puis le suivi en avant, décident.
- La mémoire chiffrée correspondante : `docs/labo/MEMOIRE_DU_LABO.json`.

<!-- PASSAGES : le plus récent en premier -->

<!-- conclusion-labo:7a256a4c136ce0e3ee364acfb5b18bbc205500f6714b5e1b8108393f3cbb800f -->
## Passage du 13/12/2026 à 18:12 — lot n° 1 du cerveau (corpus du 22/11 au 13/12, 0 essais avant lui)

- **Essais du lot** : 64 (hasard 16, hypothèse écrite d'avance 13, statistique 35).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −14,3 pb, meilleur du lot +12,1 pb. Avant ce lot : médiane non mesuré, meilleur non mesuré sur 0 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 1 sur 16 ; hypothèse écrite d'avance 1 sur 13 ; statistique 14 sur 35.
- **Progrès** : le meilleur résultat par trade passe à +12,1 pb.
- **Ce qui perd le moins pour l'instant** : aucun réglage ne fait de différence nette. Les écarts entre valeurs restent dans ce que le hasard produit ; il faut plus d'essais, ou il n'y a rien à trouver ici.
- **L'IA locale** : pas de proposition pour ce lot (PAS_ENCORE_DE_LECONS) ; le lot s'est fait sans elle.
- **Niveau de preuve** : TRAIN uniquement : le meilleur score mesuré est +12,1 pb ; c'est exploratoire uniquement. Les résultats OOS/forward ne sont pas fournis dans ce résumé. Ce résumé d’apprentissage ne constitue pas une preuve de rentabilité.

<!-- conclusion-labo:d604030b02f6af3d495738de356f98a60cfe41fc8f688552cab1b66dc7282f10 -->
## Passage du 12/12/2026 à 13:24 — lot n° 4 du cerveau (corpus du 19/11 au 10/12, 192 essais avant lui)

- **Essais du lot** : 64 (hasard 24, hypothèse écrite d'avance 3, IA locale 1, statistique 36).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −12,4 pb, meilleur du lot −7,5 pb. Avant ce lot : médiane −13,6 pb, meilleur +17,7 pb sur 192 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 1 sur 24 ; hypothèse écrite d'avance 0 sur 3 ; IA locale 0 sur 1 ; statistique 15 sur 36.
- **Progrès** : aucun depuis 3 lot(s) ; le meilleur résultat par trade reste +17,7 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 30 s à 1 min (−12,7 pb) plutôt que 30 min à 1 h (−18,4 pb) ; mise par trade (`core_notional_usd`) : 70 $ à 80 $ (−12,3 pb) plutôt que 50 $ à 60 $ (−15,1 pb).
- **L'IA locale** (qwen3:14b) : 1 propositions essayées (toutes telles quelles), 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 106 s. Son idée (ses mots, non vérifiés) : « Combinaison basée sur le meilleur essai avec horizon_ms=180000 et vault_daily_limit=2, en variant la mise par trade à 70.0 ».
- **Niveau de preuve** : TRAIN uniquement : le meilleur score mesuré est +17,7 pb ; c'est exploratoire uniquement. Les résultats OOS/forward ne sont pas fournis dans ce résumé. Ce résumé d’apprentissage ne constitue pas une preuve de rentabilité.

<!-- conclusion-labo:2e5e4b4be9848560d7a4bb71bd6d4fa90be03355e7754296fb23f0d2c4fa96cf -->
## Passage du 12/12/2026 à 12:46 — lot n° 3 du cerveau (corpus du 19/11 au 10/12, 128 essais avant lui)

- **Essais du lot** : 64 (hasard 20, hypothèse écrite d'avance 12, statistique 32).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −13,5 pb, meilleur du lot −7,2 pb. Avant ce lot : médiane −13,6 pb, meilleur +17,7 pb sur 128 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 2 sur 20 ; hypothèse écrite d'avance 1 sur 12 ; statistique 12 sur 32.
- **Progrès** : aucun depuis 2 lot(s) ; le meilleur résultat par trade reste +17,7 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−12,9 pb) plutôt que 30 min à 1 h (−18,8 pb).
- **L'IA locale** : pas de proposition pour ce lot (PAS_DE_PLACE) ; le lot s'est fait sans elle.
- **Niveau de preuve** : TRAIN uniquement : le meilleur score mesuré est +17,7 pb ; c'est exploratoire uniquement. Les résultats OOS/forward ne sont pas fournis dans ce résumé. Ce résumé d’apprentissage ne constitue pas une preuve de rentabilité.

<!-- conclusion-labo:02a41116e288a97608d84e47980caf8d9cf05e857412c88c9cc3b8797b5c334e -->
## Passage du 12/12/2026 à 11:57 — lot n° 2 du cerveau (corpus du 19/11 au 10/12, 64 essais avant lui)

- **Essais du lot** : 64 (hasard 17, hypothèse écrite d'avance 13, IA locale 8, statistique 26).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −13,4 pb, meilleur du lot −7,4 pb. Avant ce lot : médiane −14,5 pb, meilleur +17,7 pb sur 64 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 2 sur 17 ; hypothèse écrite d'avance 1 sur 13 ; IA locale 3 sur 8 ; statistique 8 sur 26.
- **Progrès** : aucun depuis 1 lot(s) ; le meilleur résultat par trade reste +17,7 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−12,8 pb) plutôt que 30 min à 1 h (−17,7 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (50 % des 28 essais sans assez de trades).
- **L'IA locale** (qwen3:14b) : 8 propositions essayées (toutes telles quelles), 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 98 s. Son idée (ses mots, non vérifiés) : « Explore les combinaisons proches des meilleurs essais avec des ajustements ciblés sur les paramètres de durée et de mise. ».
- **Niveau de preuve** : TRAIN uniquement : le meilleur score mesuré est +17,7 pb ; c'est exploratoire uniquement. Les résultats OOS/forward ne sont pas fournis dans ce résumé. Ce résumé d’apprentissage ne constitue pas une preuve de rentabilité.

<!-- conclusion-labo:14e79493ac37bca6012f8741185542fea06386c8b6ca0405ffde1a05e1b9a705 -->
## Passage du 12/12/2026 à 11:03 — lot n° 1 du cerveau (corpus du 19/11 au 10/12, 0 essais avant lui)

- **Essais du lot** : 64 (hasard 21, hypothèse écrite d'avance 13, statistique 30).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −14,5 pb, meilleur du lot +17,7 pb. Avant ce lot : médiane non mesuré, meilleur non mesuré sur 0 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 2 sur 21 ; hypothèse écrite d'avance 1 sur 13 ; statistique 12 sur 30.
- **Progrès** : le meilleur résultat par trade passe à +17,7 pb.
- **Ce qui perd le moins pour l'instant** : aucun réglage ne fait de différence nette. Les écarts entre valeurs restent dans ce que le hasard produit ; il faut plus d'essais, ou il n'y a rien à trouver ici.
- **L'IA locale** : pas de proposition pour ce lot (PAS_ENCORE_DE_LECONS) ; le lot s'est fait sans elle.
- **Niveau de preuve** : TRAIN uniquement : le meilleur score mesuré est +17,7 pb ; c'est exploratoire uniquement. Les résultats OOS/forward ne sont pas fournis dans ce résumé. Ce résumé d’apprentissage ne constitue pas une preuve de rentabilité.

## Passage du 04/12/2026 à 14:18 — lot n° 6 du cerveau (corpus du 19/11 au 04/12, 320 essais avant lui)

- **Essais du lot** : 64 (hasard 23, statistique 41).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −14,8 pb, meilleur du lot −8,3 pb. Avant ce lot : médiane −15,2 pb, meilleur +3,5 pb sur 320 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 5 sur 23 ; statistique 11 sur 41.
- **Progrès** : aucun depuis 3 lot(s) ; le meilleur résultat par trade reste +3,5 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 30 s à 1 min (−14,6 pb) plutôt que 30 min à 1 h (−21,6 pb) ; trades par leader et par jour (`vault_daily_limit`) : 2 (−14,8 pb) plutôt que 4 (−16,2 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (55 % des 51 essais sans assez de trades).
- **L'IA locale** : pas de proposition pour ce lot (MUETTE) ; le lot s'est fait sans elle.
- **Niveau de preuve** : un essai rapporte plus qu'il ne coûte sur les jours d'apprentissage. Ce n'est pas une preuve : il doit encore tenir sur les jours tenus à l'écart, puis en suivi en avant.

## Passage du 04/12/2026 à 13:38 — lot n° 5 du cerveau (corpus du 19/11 au 04/12, 256 essais avant lui)

- **Essais du lot** : 64 (hasard 16, IA locale 22, statistique 26).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −14,9 pb, meilleur du lot −8,5 pb. Avant ce lot : médiane −15,2 pb, meilleur +3,5 pb sur 256 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 2 sur 16 ; IA locale 7 sur 22 ; statistique 7 sur 26.
- **Progrès** : aucun depuis 2 lot(s) ; le meilleur résultat par trade reste +3,5 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 30 s à 1 min (−14,6 pb) plutôt que 30 min à 1 h (−20,7 pb) ; trades par leader et par jour (`vault_daily_limit`) : 2 (−14,5 pb) plutôt que 4 (−16,1 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (56 % des 46 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 22 propositions essayées (11 telles quelles, les autres sur le point le plus proche de la suite du moteur), 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 54 s. Son idée (ses mots, non vérifiés) : « Combinez des prises de gain élevées, des durées de détention équilibrées, et des seuils de perte modérés pour maximiser le rendement tout en réduisant les risques. ».
- **L'IA a noté pour elle-même** (ses mots ; depuis le 4/12, gardés seulement si le labo les a vérifiés contre ses mesures ; elle les relira avant ses prochaines propositions) : « Les bonnes propositions combinent un take_profit_bps élevé, un stop_loss_bps bas et un vault_daily_limit=2 pour optimiser le ratio risque-récompense, contrairement aux mauvaises qui surestiment les seuils de stop et sous-estiment les gains. ».
- **Niveau de preuve** : un essai rapporte plus qu'il ne coûte sur les jours d'apprentissage. Ce n'est pas une preuve : il doit encore tenir sur les jours tenus à l'écart, puis en suivi en avant.

## Passage du 04/12/2026 à 13:02 — lot n° 4 du cerveau (corpus du 19/11 au 04/12, 192 essais avant lui)

- **Essais du lot** : 64 (hasard 14, hypothèse écrite d'avance 3, IA locale 21, statistique 26).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −15,4 pb, meilleur du lot −0,1 pb. Avant ce lot : médiane −15,1 pb, meilleur +3,5 pb sur 192 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 3 sur 14 ; hypothèse écrite d'avance 0 sur 3 ; IA locale 5 sur 21 ; statistique 7 sur 26.
- **Progrès** : aucun depuis 1 lot(s) ; le meilleur résultat par trade reste +3,5 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−14,7 pb) plutôt que 30 min à 1 h (−20,6 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (56 % des 45 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 21 propositions essayées (toutes telles quelles), 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 36 s. Son idée (ses mots, non vérifiés) : « Combinez les meilleurs horizons et prises de gain avec des ajustements ciblés pour maximiser la rentabilité tout en évitant les configurations trop conservatrices. ».
- **L'IA a noté pour elle-même** (ses mots ; depuis le 4/12, gardés seulement si le labo les a vérifiés contre ses mesures ; elle les relira avant ses prochaines propositions) : « Les bonnes propositions et les meilleurs essais utilisent un take_profit_bps plus élevé (400-490), un vault_daily_limit modéré (2-3), et un max_vault_trade_share de 0.6, combinés à un horizon_ms équilibré (120000-300000) pour optimiser le rendement. ».
- **Niveau de preuve** : un essai rapporte plus qu'il ne coûte sur les jours d'apprentissage. Ce n'est pas une preuve : il doit encore tenir sur les jours tenus à l'écart, puis en suivi en avant.

## Passage du 04/12/2026 à 12:03 — lot n° 3 du cerveau (corpus du 19/11 au 04/12, 128 essais avant lui)

- **Essais du lot** : 64 (hasard 12, hypothèse écrite d'avance 11, IA locale 19, statistique 22).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −16,2 pb, meilleur du lot +3,5 pb. Avant ce lot : médiane −14,8 pb, meilleur −0,1 pb sur 128 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 1 sur 12 ; hypothèse écrite d'avance 1 sur 11 ; IA locale 4 sur 19 ; statistique 9 sur 22.
- **Progrès** : le meilleur résultat par trade passe à +3,5 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−14,4 pb) plutôt que 30 min à 1 h (−20,4 pb) ; prise de gain d'un trade (`take_profit_bps`) : 290 pb à 410 pb (−14,1 pb) plutôt que 420 pb à 540 pb (−17,2 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (54 % des 39 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 19 propositions essayées (toutes telles quelles), 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 134 s. Son idée (ses mots, non vérifiés) : « Pour maximiser les gains tout en minimisant les risques, il est essentiel d'adopter une approche stratégique et diversifiée. Voici une proposition de paramètres pour optimiser votre portefeuille d'actifs : ».
- **Leçon de l'IA REJETÉE par le labo** (contraire à la mesure : take_profit_bps=490.0 perd plus (médiane -17.2 pb, meilleur groupe -14.1 pb)) : « Les bonnes propositions utilisent des prises de gain plus élevées (take_profit_bps) et des durées de détention plus longues (horizon_ms), ce que les meilleurs essais du labo ont et que mes propositions n'avaient pas. ». Elle n'est pas gardée ; l'IA lira ce rejet avant ses prochaines propositions.
- **Niveau de preuve** : un essai rapporte plus qu'il ne coûte sur les jours d'apprentissage. Ce n'est pas une preuve : il doit encore tenir sur les jours tenus à l'écart, puis en suivi en avant.

## Passage du 04/12/2026 à 11:09 — lot n° 2 du cerveau (corpus du 19/11 au 04/12, 64 essais avant lui)

- **Essais du lot** : 64 (hasard 12, hypothèse écrite d'avance 13, IA locale 18, statistique 21).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −14,4 pb, meilleur du lot −0,1 pb. Avant ce lot : médiane −15,6 pb, meilleur −5,7 pb sur 64 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 1 sur 12 ; hypothèse écrite d'avance 0 sur 13 ; IA locale 6 sur 18 ; statistique 7 sur 21.
- **Progrès** : le meilleur résultat par trade passe à −0,1 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−13,3 pb) plutôt que 30 min à 1 h (−20,5 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (54 % des 28 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 18 propositions essayées (toutes telles quelles), 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 67 s. Son idée (ses mots, non vérifiés) : « Combinez les meilleurs paramètres connus avec des variations ciblées pour tester des configurations optimisées. ».
- **L'IA a noté pour elle-même** (ses mots ; depuis le 4/12, gardés seulement si le labo les a vérifiés contre ses mesures ; elle les relira avant ses prochaines propositions) : « Les bonnes propositions combinent des horizons courts, des seuils de perte quotidiens faibles, des gains cibles élevés et une répartition modérée des positions, contrairement aux mauvaises qui surestiment les risques ou sous-estiment les profits. ».
- **Niveau de preuve** : aucun gain. Tous les essais perdent encore : ne rien faire (0 $) fait mieux. Perdre moins d'un passage au suivant n'est pas une preuve de gain.

## Passage du 04/12/2026 à 10:22 — lot n° 1 du cerveau (corpus du 19/11 au 04/12, 0 essais avant lui)

- **Essais du lot** : 64 (hasard 18, hypothèse écrite d'avance 13, statistique 33).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −15,6 pb, meilleur du lot −5,7 pb. Avant ce lot : médiane non mesuré, meilleur non mesuré sur 0 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 2 sur 18 ; hypothèse écrite d'avance 2 sur 13 ; statistique 11 sur 33.
- **Progrès** : le meilleur résultat par trade passe à −5,7 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−13,4 pb) plutôt que 30 min à 1 h (−25,6 pb).
- **L'IA locale** : pas de proposition pour ce lot (PAS_ENCORE_DE_LECONS) ; le lot s'est fait sans elle.
- **Niveau de preuve** : aucun gain. Tous les essais perdent encore : ne rien faire (0 $) fait mieux. Perdre moins d'un passage au suivant n'est pas une preuve de gain.

## Passage du 03/12/2026 à 15:49 — lot n° 8 du cerveau (corpus du 19/11 au 01/12, 640 essais avant lui)

- **Essais du lot** : 64 (hasard 16, IA locale 22, statistique 26).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −14,3 pb, meilleur du lot −5,7 pb. Avant ce lot : médiane −14,7 pb, meilleur +3,8 pb sur 640 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 2 sur 16 ; IA locale 6 sur 22 ; statistique 8 sur 26.
- **Progrès** : aucun depuis 3 lot(s) ; le meilleur résultat par trade reste +3,8 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−13,9 pb) plutôt que 30 min à 1 h (−22,8 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (51 % des 120 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 22 propositions essayées, 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 54 s. Son idée (ses mots, non vérifiés) : « Explorer des combinaisons variées en variant un ou deux paramètres parmi les meilleurs essais, en privilégiant les horizons de 900000 ms, des take_profit_bps élevés, des signed_depth_imbalance_minimum négatifs et des vault_daily_limit optimisés. ».
- **L'IA a noté pour elle-même** (ses mots, non vérifiés ; elle les relira avant ses prochaines propositions) : « Les bonnes propositions combinent un take_profit_bps élevé avec un signed_depth_imbalance_minimum plus négatif, ce qui permet de capturer des gains plus importants tout en entrant en position sur des signaux de profondeur plus forts, contrairement aux mauvaises configurations qui manquent de ce équi ».
- **Niveau de preuve** : un essai rapporte plus qu'il ne coûte sur les jours d'apprentissage. Ce n'est pas une preuve : il doit encore tenir sur les jours tenus à l'écart, puis en suivi en avant.

## Passage du 03/12/2026 à 15:04 — lot n° 7 du cerveau (corpus du 19/11 au 01/12, 576 essais avant lui)

- **Essais du lot** : 64 (hasard 16, IA locale 22, statistique 26).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −14,3 pb, meilleur du lot −2,1 pb. Avant ce lot : médiane −14,8 pb, meilleur +3,8 pb sur 576 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 2 sur 16 ; IA locale 5 sur 22 ; statistique 8 sur 26.
- **Progrès** : aucun depuis 2 lot(s) ; le meilleur résultat par trade reste +3,8 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−14,0 pb) plutôt que 30 min à 1 h (−22,8 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (54 % des 112 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 22 propositions essayées, 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 44 s. Son idée (ses mots, non vérifiés) : « Explorer des combinaisons variées en variant un ou deux paramètres clés, en privilégiant les meilleurs groupes pour les paramètres à différence nette et en testant des ajustements stratégiques. ».
- **L'IA a noté pour elle-même** (ses mots, non vérifiés ; elle les relira avant ses prochaines propositions) : « Les bonnes propositions utilisent des seuils de stop-loss plus agressifs, des limites quotidiennes plus élevées et des paramètres de profondeur de marché mieux alignés, contrairement aux miennes qui étaient trop conservatrices. ».
- **Niveau de preuve** : un essai rapporte plus qu'il ne coûte sur les jours d'apprentissage. Ce n'est pas une preuve : il doit encore tenir sur les jours tenus à l'écart, puis en suivi en avant.

## Passage du 03/12/2026 à 14:17 — lot n° 6 du cerveau (corpus du 19/11 au 01/12, 512 essais avant lui)

- **Essais du lot** : 64 (hasard 16, hypothèse écrite d'avance 1, IA locale 22, statistique 25).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −13,5 pb, meilleur du lot −7,0 pb. Avant ce lot : médiane −15,0 pb, meilleur +3,8 pb sur 512 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 2 sur 16 ; hypothèse écrite d'avance 0 sur 1 ; IA locale 5 sur 22 ; statistique 8 sur 25.
- **Progrès** : aucun depuis 1 lot(s) ; le meilleur résultat par trade reste +3,8 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−14,2 pb) plutôt que 30 min à 1 h (−23,6 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (54 % des 103 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 22 propositions essayées, 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 55 s. Son idée (ses mots, non vérifiés) : « Explorer des combinaisons de paramètres variées en restant dans les meilleures catégories pour horizon_ms et reference_lag_ms, tout en testant des variations de take_profit_bps et de signed_depth_imbalance_minimum. ».
- **L'IA a noté pour elle-même** (ses mots, non vérifiés ; elle les relira avant ses prochaines propositions) : « Les bonnes propositions incluent des valeurs plus élevées de take_profit_bps, des reference_lag_ms adaptés (300000 ou 120000), des signed_depth_imbalance_minimum plus négatifs et des vault_daily_limit optimisés, ce que mes paramètres initiaux n'ont pas systématiquement intégré. ».
- **Niveau de preuve** : un essai rapporte plus qu'il ne coûte sur les jours d'apprentissage. Ce n'est pas une preuve : il doit encore tenir sur les jours tenus à l'écart, puis en suivi en avant.

## Passage du 03/12/2026 à 05:09 — lot n° 5 du cerveau (corpus du 19/11 au 01/12, 448 essais avant lui)

- **Essais du lot** : 64 (hasard 16, hypothèse écrite d'avance 1, IA locale 22, statistique 25).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −15,0 pb, meilleur du lot +3,8 pb. Avant ce lot : médiane −15,0 pb, meilleur −6,2 pb sur 448 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 2 sur 16 ; hypothèse écrite d'avance 0 sur 1 ; IA locale 6 sur 22 ; statistique 7 sur 25.
- **Progrès** : le meilleur résultat par trade passe à +3,8 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−14,5 pb) plutôt que 30 min à 1 h (−23,8 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (55 % des 99 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 22 propositions essayées, 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 46 s. Son idée (ses mots, non vérifiés) : « Explorer des combinaisons de paramètres avec des horizons longs (900000 ms), des prises de gain élevées (150-390 bps), des limites de portefeuille basses (vault_daily_limit=2), et des délais de référence alignés avec l'horizon. ».
- **L'IA a noté pour elle-même** (ses mots, non vérifiés ; elle les relira avant ses prochaines propositions) : « Les bonnes propositions et les meilleurs essais du labo comprennent souvent une combinaison de paramètres variés (comme vault_daily_limit=4, take_profit_bps=210.0, ou reference_lag_ms=300000), alors que mes propositions initiales étaient plus rigides (ex. coin_daily_limit=2, reference_lag_ms=60000). ».
- **Niveau de preuve** : un essai rapporte plus qu'il ne coûte sur les jours d'apprentissage. Ce n'est pas une preuve : il doit encore tenir sur les jours tenus à l'écart, puis en suivi en avant.

## Passage du 03/12/2026 à 02:39 — lot n° 4 du cerveau (corpus du 19/11 au 01/12, 384 essais avant lui)

- **Essais du lot** : 64 (hasard 20, hypothèse écrite d'avance 3, IA locale 17, statistique 24).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −14,5 pb, meilleur du lot −8,4 pb. Avant ce lot : médiane −15,1 pb, meilleur −6,2 pb sur 384 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 1 sur 20 ; hypothèse écrite d'avance 0 sur 3 ; IA locale 7 sur 17 ; statistique 8 sur 24.
- **Progrès** : aucun depuis 4 lot(s) ; le meilleur résultat par trade reste −6,2 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−14,6 pb) plutôt que 30 min à 1 h (−24,9 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (57 % des 90 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 17 propositions essayées, 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 57 s. Son idée (ses mots, non vérifiés) : « Exploration de configurations optimisées avec horizon long, stop-loss serrés et ajustements précis. ».
- **L'IA a noté pour elle-même** (ses mots, non vérifiés ; elle les relira avant ses prochaines propositions) : « Les meilleures propositions utilisent des paramètres ajustés pour maximiser les gains (ex. take_profit_bps plus élevés, reference_lag_ms aligné avec l'horizon_ms) et des combinaisons de limites (coin_daily_limit, vault_daily_limit) optimisées, contrairement aux propositions initiales qui manquaient  ».
- **Niveau de preuve** : aucun gain. Tous les essais perdent encore : ne rien faire (0 $) fait mieux. Perdre moins d'un passage au suivant n'est pas une preuve de gain.

## Passage du 03/12/2026 à 02:08 — lot n° 3 du cerveau (corpus du 19/11 au 01/12, 320 essais avant lui)

- **Essais du lot** : 64 (hasard 17, hypothèse écrite d'avance 6, IA locale 14, statistique 27).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −14,3 pb, meilleur du lot −8,9 pb. Avant ce lot : médiane −15,3 pb, meilleur −6,2 pb sur 320 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 5 sur 17 ; hypothèse écrite d'avance 0 sur 6 ; IA locale 1 sur 14 ; statistique 9 sur 27.
- **Progrès** : aucun depuis 3 lot(s) ; le meilleur résultat par trade reste −6,2 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−14,4 pb) plutôt que 30 min à 1 h (−24,1 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (58 % des 83 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 14 propositions essayées, 0 refusées car hors du domaine, 0 écartées par le labo car contraires à ce qu'il a déjà mesuré, réponse en 54 s. Son idée (ses mots, non vérifiés) : « Explorer des combinaisons avec des horizons moyens, des stop-loss serrés et un équilibre entre notional et limites de trades. ».
- **L'IA a noté pour elle-même** (ses mots, non vérifiés ; elle les relira avant ses prochaines propositions) : « Les bonnes propositions et les meilleurs essais utilisent des horizons plus longs (comme 900000 ms), des limites de portefeuille plus basses (vault_daily_limit=2), des montants notional plus élevés (core_notional_usd=70-80) et des délais de référence ajustés, contrairement aux paramètres initiaux qu ».
- **Niveau de preuve** : aucun gain. Tous les essais perdent encore : ne rien faire (0 $) fait mieux. Perdre moins d'un passage au suivant n'est pas une preuve de gain.

## Passage du 03/12/2026 à 01:39 — lot n° 2 du cerveau (corpus du 19/11 au 01/12, 256 essais avant lui)

- **Essais du lot** : 64 (hasard 15, hypothèse écrite d'avance 13, IA locale 16, statistique 20).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −14,5 pb, meilleur du lot −7,3 pb. Avant ce lot : médiane −15,4 pb, meilleur −6,2 pb sur 256 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 2 sur 15 ; hypothèse écrite d'avance 0 sur 13 ; IA locale 4 sur 16 ; statistique 7 sur 20.
- **Progrès** : aucun depuis 2 lot(s) ; le meilleur résultat par trade reste −6,2 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−14,8 pb) plutôt que 30 min à 1 h (−24,0 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (55 % des 74 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 16 propositions essayées, 0 refusées car hors du domaine, réponse en 33 s. Son idée (ses mots, non vérifiés) : « Combinaisons optimisées en variant les paramètres clés pour maximiser la rentabilité tout en évitant les configurations à faible volume de trades. ».
- **L'IA a noté pour elle-même** (ses mots, non vérifiés ; elle les relira avant ses prochaines propositions) : « Les configurations optimales du laboratoire utilisent un horizon plus long (ex: 900000 ms), des stop-loss plus serrés (ex: 90 bps) et un équilibre entre core_notional_usd et coin_daily_limit, contrairement aux propositions initiales qui manquaient de ces ajustements clés. ».
- **Niveau de preuve** : aucun gain. Tous les essais perdent encore : ne rien faire (0 $) fait mieux. Perdre moins d'un passage au suivant n'est pas une preuve de gain.

## Passage du 03/12/2026 à 00:59 — lot n° 1 du cerveau (corpus du 19/11 au 01/12, 192 essais avant lui)

- **Essais du lot** : 64 (hasard 18, hypothèse écrite d'avance 13, IA locale 16, statistique 17).
- **Ce que rapporte un trade après frais** (il faut dépasser 0) : médiane du lot −15,7 pb, meilleur du lot −7,4 pb. Avant ce lot : médiane −15,3 pb, meilleur −6,2 pb sur 192 essais.
- **Qui a le mieux choisi** (essais dans le meilleur quart du lot) : hasard 3 sur 18 ; hypothèse écrite d'avance 1 sur 13 ; IA locale 5 sur 16 ; statistique 5 sur 17.
- **Progrès** : aucun depuis 1 lot(s) ; le meilleur résultat par trade reste −6,2 pb.
- **Ce qui perd le moins pour l'instant** (écarts au-dessus du bruit) : durée de détention (`horizon_ms`) : 2 min à 3 min (−15,0 pb) plutôt que 30 min à 1 h (−23,9 pb).
- **Ce qui ne produit rien** : durée de détention à 30 min à 1 h (52 % des 59 essais sans assez de trades).
- **L'IA locale** (qwen3:8b) : 16 propositions essayées, 0 refusées car hors du domaine, réponse en 60 s. Son idée (ses mots, non vérifiés) : « Combinaisons optimisées en priorisant les meilleurs groupes pour horizon_ms et signed_depth_imbalance_minimum, en variant les autres paramètres pour maximiser la diversité des essais ».
- **Niveau de preuve** : aucun gain. Tous les essais perdent encore : ne rien faire (0 $) fait mieux. Perdre moins d'un passage au suivant n'est pas une preuve de gain.

