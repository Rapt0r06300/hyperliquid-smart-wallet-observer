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

