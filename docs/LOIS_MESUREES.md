# Les lois mesurées — ce que NOS chiffres ont déjà tranché

> Généré depuis `src/hl_observer/research/lois_mesurees.py` (source unique).
> Une loi n'est pas un interdit de penser : c'est un **chiffre à battre**, avec la
> **donnée** qui justifierait de rouvrir le dossier. Un argument neuf ne suffit pas.
> Les verdicts de mesure sont historiques; l'autorité `active_scope` décide de l'exécution.
> Carry et les autres familles désactivées restent `DISABLED_BY_SCOPE` ici.

## 🔴 Réfuté par la mesure (34)

### Lead-lag cross-venue Binance→HL en TAKER scalp : aucun edge (le choc ne précède pas HL) — `cross_venue_leadlag_taker_no_edge`

- **le chiffre** : sur données RÉELLES live (bbo_tape : BIN bookTicker + aggTrades + HL BBO, horloge locale recu_ns) : gross markout ~0,2 bps/épisode (AGG_IMBALANCE/TAKER_BURST) à ~1,5 (PRICE_SHOCK) vs coût A/R HL ~10-14 bps (spread plein ask-entrée/bid-sortie + 9 bps taker) → net ~−10 à −11 bps/épisode sur les 3 familles ET les 5 horizons (250 ms-5 s) ; placebo directionnel ≈ net ⇒ aucune directionnalité (coût pur). Ratio signal:coût ≈ 1:50.
- **mesuré le** : 2026-07-25
- **pour rouvrir** : entrée MAKER (post-only, éviter le spread) — MAIS MM HL mesuré 0/29 la rend improbable ; OU un choc bien plus rare/extrême dont le markout dépasse le coût A/R HL.
- **où vérifier** : `tools/rapid_alpha_run.py · src/hl_observer/experimental/cross_venue_events.py`

### Un gros écart entre venues est une grosse opportunité — `arb_ecart_fige`

- **le chiffre** : MKR affichait 71,44 bps sur **208 observations avec un écart-type de 0,0000** (min = max). Le seau 40+ bps convergeait à **0 %** sur 176 observations, quand le seau 10-20 bps convergeait à 86 %. Le plus gros écart de l'univers était le seul à franchir le seuil — et le seul à ne jamais bouger
- **mesuré le** : 2026-07-21
- **pour rouvrir** : aucune pour un écart figé : sigma nul = prix périmé, contrat différent ou mauvais appariement. Un écart CAPTURABLE fluctue
- **où vérifier** : `funding/arb_cout_all_in.ecart_vivant + arb_dislocation_paper.tick`

### Un carry au plancher protocolaire vaut la peine d'être ouvert — `carry_plancher_domine`

- **le chiffre** : 12/12 positions ouvertes et 580/580 lectures de scan au plancher (0,125 bps/h) → **APR net 2,65 %** contre **15-30 %** pour le vault HLP. Il faut **0,2660 bps/h, soit 2,13 × le plancher**, juste pour égaler la borne basse. 1 343,61 $ de marge dormaient sous l'alternative
- **mesuré le** : 2026-07-21
- **pour rouvrir** : un funding durablement au-dessus de 0,266 bps/h — le journal de scans le dira. Positif ne suffit pas : il faut battre l'alternative disponible
- **où vérifier** : `funding/carry_benchmark_gate.py (branché sur porte_risque_ouverture)`

### Suivre les wallets « smart money » en moyenne — `copy_global`

- **le chiffre** : −7,97 bps sur 24 133 signaux hors échantillon, MÊME à coût zéro
- **mesuré le** : 2026-07-11
- **pour rouvrir** : un sous-ensemble de leaders au markout forward POSITIF, prouvé sur ≥ 30 fills chacun (c'est ce que fait la whitelist)
- **où vérifier** : `tools/ecrire_copy_whitelist.py + copy_wallet/leader_markout.py`

### La CAUSE du précédent : le leader moyen est contrarien — `copy_leader_contrarien`

- **le chiffre** : le prix court CONTRE le leader de −7,75 bps AVANT même son fill
- **mesuré le** : 2026-07-14
- **pour rouvrir** : mesurer un leader dont le markout AVANT fill est positif — sinon la vitesse ne sert à rien, le problème est le CONTENU
- **où vérifier** : `docs/audit/ — Q1→Q3 edge mesuré`

### Être plus rapide améliorerait le copy — `latence`

- **le chiffre** : sur les 24 133 signaux, la courbe edge/horizon est PLATE : raccourcir l'horizon ne fait pas remonter l'edge au-dessus de 0
- **mesuré le** : 2026-07-11
- **pour rouvrir** : une courbe edge/horizon en PENTE sur des données neuves
- **où vérifier** : `mémoire projet : courbe edge/horizon`

### Suivre vite les fills agressifs (taker) des leaders — `copy_suivi_rapide_taker`

- **le chiffre** : 4 858 773 fills observés (218 adresses = 192 opérateurs, 24,9 h de mids, coffre LOCAL, exploratoire) : un fill taker d'ouverture est suivi de **+5,9 bps en 15 s**, mais **6,3 bps sont déjà pris avant notre observation** (retard médian 98 s). Depuis l'observation, la dérive reste sous **3,1 bps (borne haute IC 95 %)** à tout horizon ≤ 300 s, contre **9,0 bps de frais taker aller-retour** — spread supposé nul. Contre-épreuve directe : sur **33 745 ouvertures vues par WebSocket en moins de 2 s** (26 opérateurs), la dérive après observation plafonne à **+0,2 bps (borne haute IC 95 %)** : même une observation quasi instantanée ne laisse rien au copieur
- **mesuré le** : 2026-11-11
- **pour rouvrir** : une dérive APRÈS observation dont la borne basse d'IC dépasse frais + spread sur un corpus SAFE ; réduire la latence seule ne suffit pas (5,9 bps < 9,0 bps même observé à l'instant du fill)
- **où vérifier** : `backtesting/copy_vault_copiability.py + tools/etude_copiabilite.py (registre runtime/reports/copy_vault_quant_lab/copiabilite/EXPERIENCES.ndjson)`

### Copier en miroir chaque épisode d'un leader (entrée à l'ouverture, sortie à la clôture) — `copy_miroir_episodes`

- **le chiffre** : 205 601 épisodes reconstruits : **47,2 % étaient déjà clos quand leur ouverture est devenue observable** (rien à copier). Sur les 29 620 copiables et mesurables : brut +0,05 bps, coûts 12,3 bps, **net −12,2 bps**, 38,3 % gagnants ; net moyen par opérateur −8,0 bps, IC 95 % [−11,7 ; −3,8] sur 53 opérateurs. 61,8 % des fills collectés venaient d'opérateurs à haute fréquence, non copiables
- **mesuré le** : 2026-11-11
- **pour rouvrir** : un univers d'opérateurs LENTS (rotation ≤ 3× l'exposition par jour) dont la réplication d'inventaire gagne en marche avant sur ≥ 20 jours indépendants (aujourd'hui : MORE_DATA, 1 jour exploitable)
- **où vérifier** : `backtesting/copy_vault_copiability.py (mirror_copy_episodes, slow_replication_persistence)`

### Suivre OU inverser un signal de leader, entré 60 s après, tenu de 5 à 60 minutes, au preneur — `copy_signal_derive_5_a_60_min`

- **le chiffre** : 92 317 signaux distincts (19 → 29/11/2026), 67 050 mesurables de la référence à l'entrée sur la même connexion. Mouvement du milieu de fourchette APRÈS l'entrée, dans le sens du leader : **+0,3 / +1,0 / +1,8 / −1,1 pb** à 5 / 15 / 30 / 60 min (6 jours de découverte), −0,4 / −0,6 / −0,7 / −4,0 pb (4 jours de confirmation) ; −0,7 pb pendant les 60 s du délai de copie. Coût d'un aller-retour : 9 pb de frais + 3 à 5 pb d'écart. Net par grappe (coin, fenêtre de la durée), IC 99 % : suivre **−13,8 [−14,8 ; −12,7] pb** à 5 min et −19,7 [−27,2 ; −12,8] à 60 min ; inverser −15,2 [−16,2 ; −14,2] à 5 min, et −7,2 [−14,3 ; +0,4] à 60 min qui retombe à −13,4 en confirmation. **0 case retenue sur 104** (penchant du carnet × majeurs/autres × taille du signal × 4 durées × 2 sens). La moins mauvaise : majeurs, carnet dans le sens, 5 min, −6,1 [−10,1 ; −2,1] pb
- **mesuré le** : 2026-12-02
- **pour rouvrir** : un coût d'aller-retour MESURÉ sous 2 pb (exécution passive observée, pas supposée), OU un signal dont le mouvement moyen après l'entrée dépasse 15 pb sur ≥ 1 000 grappes de jours neufs
- **où vérifier** : `tools/derive_apres_signal.py (pré-enregistrement et résultat : runtime/labo_deux_phases_20261201_230653/DERIVE_APRES_SIGNAL_*.json)`

### Ne copier un signal que dans de bonnes circonstances (accord entre leaders, taille, marché liquide, flux en direct, prix déjà parti), 5 à 60 minutes, au preneur — `copy_circonstances_du_signal`

- **le chiffre** : 92 317 signaux (19 → 29/11/2026), une circonstance à la fois, seuils fixés d'avance : **0 case retenue sur 112** (14 classes × 4 durées × 2 sens). L'information existe mais ne paie pas l'aller-retour : ordres ≥ 10 000 USD, mouvement dans le sens du leader **+2,3 / +4,3 / +9,8 / +14,6 pb** à 5 / 15 / 30 / 60 min, net −6,3 [−9,5 ; −3,1] pb à 5 min et −2,5 [−13,2 ; +8,6] à 30 min ; trois leaders d'accord dans la minute, +5,7 et +8,2 pb à 15 et 30 min, net −4,5 [−12,2 ; +3,0] et −9,1 ; marché serré (écart ≤ 1 pb), net −10,0 [−11,1 ; −8,9] à 5 min : il reste les 9 pb de frais. Le prix parti pendant le délai de copie revient ensuite de 3 à 9 pb, moins que le coût. Flux en direct : rien
- **mesuré le** : 2026-12-02
- **pour rouvrir** : des frais d'aller-retour sous 5 pb (exécution passive MESURÉE), ou le test en avant des gros ordres tenus 8 heures (loi copy_gros_ordres_tenus_8_heures)
- **où vérifier** : `tools/cases_fines_apres_signal.py (runtime/labo_deux_phases_20261201_230653/CASES_FINES_*.json)`

### Choisir le meilleur leader du tableau de réplication — `replication_meilleur_leader_du_tableau`

- **le chiffre** : réplication 350 USD, prix observés, 105 comptes sur 5 jours : le meilleur leader du tableau affiche **+18,85 USD/jour**, mais le meilleur leader SOUS PLACEBO (le même portefeuille confronté au chemin de prix d'un autre jour, 6 décalages) fait en moyenne **+19,16** et jusqu'à **+34,63** (p95). Écart au p95 du hasard : **−15,78 USD/jour** pour une marge de bruit de 1,06. Net d'ensemble −0,19 USD/jour, IC 95 % [−1,31 ; +0,81]. Le sommet du tableau est du bruit de sélection
- **mesuré le** : 2026-11-17
- **pour rouvrir** : un leader désigné EX ANTE (sur des jours antérieurs à ceux où on le mesure) dont le net dépasse le p95 du placebo plus la marge de bruit, sur ≥ 20 jours indépendants
- **où vérifier** : `tools/etude_copiabilite.py --replication-paper (alias historique --replication-350; borne_du_hasard_replication) + backtesting/overfit_selection.py`

### Utiliser la famille `overshoot` du coffre comme entrée de décision — `famille_overshoot_comme_entree`

- **le chiffre** : 175 238 lignes : **100 %** portent `mid_fwd_15s…120s` et `reversion_bps`, des prix POSTÉRIEURS à l'événement — s'en servir comme caractéristique est un look-ahead par construction. De plus **67,3 %** des lignes viennent de 8 perps délistés aux prix figés (RNDR, FTM, FXS, HPOS, UNIBOT, OX, FRIEND, SHIA), que le collecteur prenait pour des événements à chaque cycle
- **mesuré le** : 2026-11-17
- **pour rouvrir** : aucune pour un usage en entrée (look-ahead par construction) ; comme étiquette de résultat seulement, sur des lignes collectées après la correction du collecteur (`isDelisted` écarté) et non marquées `prix_fige`
- **où vérifier** : `tools/collecter_overshoots.py + backtesting/copy_vault_roles_familles.py (resultat_overshoot)`

### Faire le marché à l'intérieur du spread (T1/T1b) — `market_making_spread`

- **le chiffre** : 0 gagnant sur 29 coins, mesuré à 100 % de fill (borne HAUTE, impossible en vrai) ; le prix bouge 5 à 30× le spread
- **mesuré le** : 2026-07-13
- **pour rouvrir** : un marché où le prix bouge MOINS que le spread — aucun de nos 29 coins n'était dans ce cas
- **où vérifier** : `mémoire projet : T1b fermé, 0/29`

### Le spread est un revenu à capter — `spread_prix_du_risque`

- **le chiffre** : corollaire du 0/29 de T1b : le spread n'est jamais un cadeau, c'est le PRIX du risque d'inventaire — le prix bouge 5 à 30× le spread encaissé
- **mesuré le** : 2026-07-13
- **pour rouvrir** : un modèle qui montre l'inventaire couvert à coût nul
- **où vérifier** : `mémoire projet : T1b`

### Arbitrer le funding entre deux perps (X-04) — `funding_perp_perp`

- **le chiffre** : 0 opportunité nette sur 120 mesurées
- **mesuré le** : 2026-07-13
- **pour rouvrir** : deux perps du MÊME actif (une couverture ne vaut que si c'est le même sous-jacent — loi `couverture_meme_actif`)
- **où vérifier** : `funding/funding_spread_perp_perp.py`

### Couvrir un actif par un actif corrélé — `couverture_meme_actif`

- **le chiffre** : corollaire du 0/120 de X-04 : une couverture ne vaut QUE si c'est le même actif — sinon la base résiduelle dépasse l'edge visé
- **mesuré le** : 2026-07-13
- **pour rouvrir** : jamais sur corrélation seule ; seulement sur identité d'actif
- **où vérifier** : `X-04 / #242`

### BTC mène, les alts suivent (tradeable) — `lead_lag`

- **le chiffre** : 0 sur 66 paires ; BNB : corrélation instantanée +0,83 vs corrélation à 2 h −0,03. Les alts bougent AVEC BTC, ils ne le SUIVENT pas
- **mesuré le** : 2026-07-14
- **pour rouvrir** : une corrélation DÉCALÉE significative, mesurée hors échantillon
- **où vérifier** : `mémoire projet : #549`

### Une stratégie à rendement négatif peut être sauvée par le sizing — `rendement_negatif_domine`

- **le chiffre** : arithmétique : −1 bps × n'importe quelle taille reste sous les 0 bps du cash — le sizing multiplie, il ne change pas le signe
- **mesuré le** : 2026-07-13
- **pour rouvrir** : aucune — c'est de l'arithmétique
- **où vérifier** : `mémoire projet : benchmark CASH`

### Le vault HLP comme référence à battre — `hlp_benchmark`

- **le chiffre** : 🔴 CORRIGÉ le 21/07 : notre mesure interne disait −0,01 % APR — elle portait sur une fenêtre trop courte. La donnée PUBLIQUE 2026 dit **15 à 30 % APR** sur la plupart des fenêtres trimestrielles (drawdowns 5-12 %). Notre carry vaut ~12,9 %/an : **un dépôt passif dans HLP nous bat**. La stratégie est DOMINÉE par une alternative sans code, sans surveillance et sans risque d'exécution
- **mesuré le** : 2026-07-21
- **pour rouvrir** : que le carry dépasse durablement 30 % APR net, OU que HLP s'effondre. Attention : HLP n'est PAS delta-neutre (il porte du risque directionnel et de liquidation) — la comparaison est brutale mais pas parfaitement égale à risque
- **où vérifier** : `defillama.com/protocol/hyperliquid-hlp (public) + carry_backtest`

### Le z-score du funding comme signal de taille — `zscore_au_plancher`

- **le chiffre** : corrélation −0,596 entre le facteur de taille et le rendement net : on finançait le PLUS les coins les MOINS rentables. Au plancher protocolaire, tous les coins sont au même taux par construction — le z-score y mesure du bruit
- **mesuré le** : 2026-07-21
- **pour rouvrir** : un funding franchement AU-DESSUS du plancher (le garde du plancher réactive alors le z-score automatiquement)
- **où vérifier** : `funding/carry_optimizer.py:facteur_zscore + carry_allocation_nette.py`

### Copier (ou inverser) un signal de leader sur les marchés à frais réduits, 5 à 60 minutes, au preneur — `copy_marches_a_frais_reduits`

- **le chiffre** : 398 520 signaux (13 → 29/11/2026, 105 leaders, 121 marchés), 244 421 mesurés aux vraies cotations, protocole écrit avant de lire un prix : mouvement dans le sens du leader **+0,1 pb** à 5, 15, 30 et 60 min (+0,2 à +0,9 pb après un ordre ≥ 10 000 USD), pour un coût de 2,7 pb ; net suivre **−2,7 [−2,9 ; −2,5] pb** à 5 min, inverser −2,9 [−3,1 ; −2,7] ; confirmation −2,8 / −3,4. **0 case retenue sur 24** (tous, gros ordres, trois leaders d'accord × 4 durées × 2 sens). Ce n'est pas le coût qui tue la copie : c'est l'absence de mouvement après le signal, ici comme sur les cryptos
- **mesuré le** : 2026-12-02
- **pour rouvrir** : un mouvement moyen après l'entrée d'au moins 3 pb sur ≥ 1 000 grappes de jours neufs ; ou des fills de ces marchés reçus en direct (aujourd'hui : interrogation périodique, retard médian de 2 à 3 minutes)
- **où vérifier** : `tools/marches_frais_reduits.py (runtime/reports/copy_vault_quant_lab/marches_frais_reduits/MARCHES_FRAIS_REDUITS_RESULTAT.json)`

### Poser un ordre passif contre un mouvement rapide pour capter le retour (marchés à frais réduits) — `liquidite_passive_contre_un_mouvement`

- **le chiffre** : le dollar passif MOYEN qui s'oppose à un mouvement ≥ 20 pb gagne **+2,3 [+0,6 ; +4,0] puis +5,5 [+3,7 ; +7,4] pb** en 30 minutes, sortie au marché et frais compris (58 marchés, 13 → 29/11/2026) : seule case positive des 69 tests de la soirée, et c'est une BORNE HAUTE. **En fin de file** (un ordre au meilleur prix à la fin de la minute du mouvement, servi seulement si les agresseurs traitent en moyenne au-delà de son prix, et servi à son prix ; 252 757 ordres posés, 33,7 % servis) : **−5,0 [−7,2 ; −2,9] puis −4,3 [−6,6 ; −1,9] pb**, 0 case sur 12. Quand le niveau est traversé, le prix continue de 8 à 14 pb dans la minute avant de revenir. Sans condition, le dollar passif vaut +0,4 à +0,6 pb au milieu de fourchette : ses frais
- **mesuré le** : 2026-12-02
- **pour rouvrir** : un simulateur de cotation continue (transactions et cotations une à une) montrant un net positif pour un ordre recoté chaque seconde, PUIS un test en avant ; une moyenne du dollar passif ne suffit jamais
- **où vérifier** : `tools/liquidite_frais_reduits.py + tools/fin_de_file_frais_reduits.py (runtime/reports/copy_vault_quant_lab/marches_frais_reduits/LIQUIDITE_FRAIS_REDUITS_RESULTAT.json, FIN_DE_FILE_RESULTAT.json)`

### Classer les essais du moteur par leur gain en dollars par jour, pour choisir les essais suivants — `note_d_un_essai_par_trade`

- **le chiffre** : 370 essais notés (campagnes des corpus du 19 au 29/11 et du 19/11 au 01/12/2026) : le lien de rang entre l'estimation prudente du gain par jour et les dollars traités par jour vaut **−0,53** dans chacune. Le meilleur quart traite 1 068 et 1 272 USD par jour, les autres 1 698 et 2 185, pour presque la même perte par trade (−13,6 et −13,9 pb contre −15,6 et −15,4). Apprendre sur les dollars du jour, c'est apprendre à moins jouer. Même piège, mesuré le même soir, avec la « mise ajustée à la volatilité » (mise réelle de 0,5 à 1,5 fois la mise réglée) : −12,5 pb par trade sans, −17,5 pb avec la cible la plus haute — la perte grossit avec la mise, le trade ne vaut ni plus ni moins
- **mesuré le** : 2026-12-02
- **pour rouvrir** : un essai dont le résultat PAR TRADE est positif : ce jour-là seulement les dollars par jour redeviennent le bon objectif. D'ici là un essai se note par trade (points de base de la mise, au moins 30 trades), à taille de mise égale
- **où vérifier** : `src/hl_observer/backtesting/copy_vault_labo_apprenant.py:pb_par_trade + tools/labo_cerveau.py`

### Suivre (ou contrer) SANS DÉLAI la salve agressive d'un leader sur les marchés à frais réduits (actions, indices, matières premières en mode « growth ») — `copy_salves_preneuses_sans_delai_frais_reduits`

- **le chiffre** : protocole écrit avant tout regard (3/12/2026, 15:51), un seul regard : 106 757 salves dont le premier fill est preneur (signaux gelés le 2/12), 55 702 mesurées sur les cotations du coffre à l'heure de la bourse ; entrée 2 s après le premier fill — BORNE HAUTE, nous les voyons 153 s après en médiane. **0 case retenue sur 12** : net de −2,1 à −3,2 pb par trade en suivant, −2,8 à −4,5 en contrant, à 1, 5 et 15 minutes, découverte (13-21/11) comme confirmation (22-29/11). Le prix bouge de **+2,2 pb dans le sens du leader dès son propre ordre**, puis plus du tout jusqu'à 5 minutes (+2,2 à 0 s, 15 s, 60 s, 153 s, 300 s) : l'ordre emporte son effet, rien ne le suit
- **mesuré le** : 2026-12-03
- **pour rouvrir** : une mesure à l'instant même du fill (cotations à la seconde) montrant un mouvement APRÈS l'entrée dont la borne basse dépasse l'écart et les frais ; la vitesse ne suffit pas : à 2 s, il ne reste rien à prendre
- **où vérifier** : `tools/salves_preneuses_sans_delai.py (runtime/reports/copy_vault_quant_lab/marches_frais_reduits/sans_delai/SANS_DELAI_RESULTAT.json)`

### Acheter les contrats au funding le plus élevé et vendre ceux au funding le plus bas (livre « inversé » à cinq horizons, de 24 heures à 14 jours, en 8 tranches) — `livre_funding_inverse_multi_horizons`

- **le chiffre** : protocole v2 gelé le 14/11/2026 avant tout regard (empreinte f42302da…), jugé UNE fois le 3/12/2026 par son juge à configuration figée, décisions à partir du 15/11 : 382 marchés de funding, coût preneur mesuré 17,3 pb par jambe, les 5 horizons jugeables. Portefeuille complet sur 436 instants : **brut −36,2 %/an, repli 11,44 %, levier 1,72× → −0,60 $/jour sur 350 $** (cible 5 $ ; attendus écrits d'avance +3,78 / +4,56 / +5,19). Les +43 %/an mesurés sur 211 jours d'historique ne se sont pas reproduits. Réserve : l'univers est passé de 90 marchés au gel à 382
- **mesuré le** : 2026-12-03
- **pour rouvrir** : un NOUVEAU protocole écrit avant tout regard (univers fixé à l'avance, coût, horizons), jugé sur une fenêtre jamais regardée d'au moins 30 jours ; ne jamais rejuger celui-ci en changeant l'univers ou les horizons
- **où vérifier** : `tools/juger_preenregistrement.py (docs/PREENREGISTREMENT_5USD_V2.md ; runtime/reports/livre_funding_inverse_v2/JUGEMENT_20261203T171811.txt)`

### Laisser un modèle apprendre la COMBINAISON des circonstances d'un signal de leader (taille, élan, écart, carnet, accord entre leaders, source, sens, heure, coin) pour suivre ou inverser, au preneur — `copy_combinaison_des_circonstances`

- **le chiffre** : pré-enregistré le 4/12/2026 à 15:49:35 (empreinte 63967cd7…) avant de construire les données, mesuré UNE fois : 67 050 signaux du 19/11 au 01/12/2026, régression pénalisée sur 12 indices connus à l'entrée et leurs 21 produits deux à deux, apprise jour après jour sur le seul passé, trade seulement si la prévision dépasse le coût estimé + 3 pb. **Net moyen par trade : 5 min −57,5 pb (179 trades) ; 15 min −21,9 pb (1 329) ; 30 min −7,4 pb (9 342) ; 60 min −27,0 pb (6 898)**, bornes basses toutes négatives. Les prévisions les plus sûres sont les pires trades : le modèle prend du bruit pour un signal. Combiner les circonstances ne fait pas mieux que les tester une à une (0 case sur 112)
- **mesuré le** : 2026-12-04
- **pour rouvrir** : un indice NOUVEAU, connu à l'entrée et absent de cette liste (pas une autre forme du même modèle sur les mêmes jours), ou un coût d'aller-retour passif MESURÉ sous 5 pb ; nouveau pré-enregistrement, jours jamais regardés
- **où vérifier** : `tools/combinaison_des_circonstances.py (runtime/labo_deux_phases_20261201_230653/COMBINAISON_PREENREGISTREMENT.json et COMBINAISON_RESULTAT.json)`

### Poser un ordre passif contre un mouvement rapide en le RÉAJUSTANT chaque seconde (simulation continue, transaction par transaction, marchés à frais réduits) — `liquidite_passive_recotee_chaque_seconde`

- **le chiffre** : pré-enregistré le 4/12/2026 à 17:01:32 avant toute lecture ; 60 marchés io:/xyz:, 13 → 29/11/2026. Ordre de 350 USD au meilleur prix du côté qui s'oppose au mouvement (≥ 10 ou ≥ 20 pb en 5 min, écart ≤ 3 pb), réajusté chaque seconde 60 s, en fin de file ; servi à son prix seulement si les agresseurs traitent STRICTEMENT au-delà pour ≥ 350 USD ; sortie au marché, frais 0,3 + 0,9 pb. **16 000 à 24 000 ordres servis par période : net −1,1 à −4,7 pb en découverte (bornes basses −2,9 à −5,3), −1,2 à −6,9 pb en confirmation ; 0 case sur 6.** Suivre le prix ne sauve pas l'ordre posé : il est servi quand le mouvement continue. (Une première lecture, qui sautait le JSON compact des jours récents, a été invalidée et gardée sous un nom explicite.)
- **mesuré le** : 2026-12-04
- **pour rouvrir** : une file d'attente OBSERVÉE (position réelle dans le carnet, pas supposée) ou un rabais de frais pour l'ordre posé ; nouveau pré-enregistrement, jours jamais regardés
- **où vérifier** : `tools/cotation_continue_contre_un_mouvement.py (runtime/reports/copy_vault_quant_lab/marches_frais_reduits/cotation_continue/COTATION_CONTINUE_RESULTAT.json)`

### Parier que le contrat d'une action « xyz: » se recolle (ou continue) à l'ouverture de Wall Street après avoir bougé pendant la fermeture (nuit, week-end) — `actions_hors_seance_recollement`

- **le chiffre** : pré-enregistré le 4/12/2026 à 21:56:35, mesuré UNE fois le 5/12/2026 à 18:38 ; 80 marchés « xyz: » (actions et fonds), 1/04 → 4/12/2026, découverte jusqu'au 14/08, confirmation dès le 17/08 ; décision 30 min avant l'ouverture, tenue 1, 2 ou 7 h, mouvement ≥ 0 ou ≥ 100 pb, sens contrer ou suivre, nuit ou week-end. **0 case retenue sur 24** : en confirmation, de −73,4 à +56,8 pb par trade ; toutes les bornes basses de découverte sont négatives (−30,6 à −156,8 pb) ; quelques centimes par jour au mieux, dans un sens ou dans l'autre.
- **mesuré le** : 2026-12-05
- **pour rouvrir** : une cotation de la référence pendant la fermeture (marché avant ouverture) ou un rabais de frais ; nouveau pré-enregistrement, jours jamais regardés
- **où vérifier** : `tools/actions_hors_seance.py (runtime/reports/copy_vault_quant_lab/actions_hors_seance/ACTIONS_HORS_SEANCE_RESULTAT.json)`

### Améliorer le portage couvert en prévoyant mieux le funding (moyenne exponentielle, moyenne rétrécie vers le marché) et en n'entrant que si la prévision paie le passage — `portage_prevision_du_funding_et_entree_qui_paie`

- **le chiffre** : pré-enregistré le 6/12/2026 avant toute lecture, mesuré UNE fois le 6/12 à 00:07 ; mêmes paires, coûts mesurés et filtres que la règle gelée ; 3 prévisions × 2 règles d'entrée ; découverte avant le 20/10/2026, confirmation ensuite. Référence (moyenne 14 j, seuil 12 %/an) : **+2,49 %/an en découverte (borne basse +1,39), +5,8 %/an en confirmation (t 2,46)**. Réglage choisi d'avance par la meilleure borne basse (moyenne exponentielle + entrée qui paie ses coûts, borne +1,56) : **+4,51 %/an en confirmation, MOINS que la référence → non retenu**. Le portage reste positif ; prévoir plus finement ne l'améliore pas. (Un autre réglage fait +6,35 %/an en confirmation mais n'était pas le choix déclaré : le retenir serait choisir après coup.)
- **mesuré le** : 2026-12-06
- **pour rouvrir** : une prévision du funding nourrie d'une information NOUVELLE (carnet, positions ouvertes, funding prévu par la bourse), nouveau pré-enregistrement, jours jamais vus
- **où vérifier** : `tools/portage_optimal.py (runtime/reports/copy_vault_quant_lab/facteurs_marche/portage_optimal/PORTAGE_OPTIMAL_RESULTAT.json)`

### Suivre l'élan (20 ou 60 jours, comparé entre marchés) ou la tendance (20 jours, marché par marché) des contrats xyz: à frais réduits, à l'horizon quotidien — `elan_et_tendance_quotidiens_frais_reduits`

- **le chiffre** : pré-enregistré le 9/12/2026 à 18:03:03 avant tout regard (empreinte 9241fe56…), un seul regard ; 125 contrats xyz:, bougies 1 j closes du coffre, 13/10/2025 → 7/12/2026 ; décision à la clôture, tenu le lendemain, inverse de la volatilité, funding heure par heure et 2,7 pb l'aller-retour comptés. Net par jour : élan 20 j **+3,7 pb en découverte (borne 99 % −9,5) puis −0,1 en confirmation** ; élan 60 j +0,6 puis **−8,6** ; tendance 20 j +2,5 puis **−1,6**. 0 cellule sur 3
- **mesuré le** : 2026-12-09
- **pour rouvrir** : au moins 250 jours NEUFS (après le 7/12/2026) et un nouveau pré-enregistrement ; ou un historique plus long des sous-jacents passé par le Certificateur
- **où vérifier** : `tools/strategies_lentes_frais_reduits.py (runtime/reports/copy_vault_quant_lab/strategies_lentes_frais_reduits/STRATEGIES_LENTES_RESULTAT.json)`

### Réagir à la minute à un signal de marché (mouvement, déséquilibre des agresseurs, pic de volume, grosse transaction, prime, funding) en prenant le prix d'en face, tenue de 15 min à 3 jours — `banc_minute_le_cout_decide`

- **le chiffre** : banc des hypothèses, 1 186 mesures (4-9/12/2026, choix écrit avant chaque mesure, découverte puis confirmation sur d'autres jours) : **0 gelée**. Médiane du net en confirmation **−16 pb par trade sur les cryptos, −5,6 sur les frais réduits : à peu près le coût** (frais + écart) — le signal brut est nul. **La découverte ne prédit pas la confirmation : corrélation −0,02 (603 cryptos) et −0,07 (572 frais réduits)** ; les « voisines des meilleures » font +133 pb en découverte puis −20 en confirmation. Le choix de l'IA ne bat pas la suite systématique (−18,0 contre −16,3 pb sur les cryptos, −4,3 contre −5,9 sur les frais réduits). Seule piste qui revient : contrer sur 4 h les frais réduits (+5 à +11 pb en confirmation, mais négatif en découverte)
- **mesuré le** : 2026-12-09
- **pour rouvrir** : les tenues d'1 à 3 jours sur les frais réduits (ouvertes au banc le 9/12/2026, funding réel compté) ou une exécution passive qui ne paie pas l'écart ; la preuve ne vient que des jours APRÈS un gel
- **où vérifier** : `tools/banc_des_hypotheses.py --etat (runtime/research_lab/banc_hypotheses/REGISTRE.jsonl)`

### Vendre le contrat Hyperliquid et acheter le même sur Binance, sur TOUTES les pièces communes aux deux places à parts égales (ou les plus gros écarts chaque semaine), pour encaisser l'écart de funding — `funding_entre_places_hl_binance`

- **le chiffre** : trois mesures concordantes. (1) 30/11/2026, deux ans d'archive officielle Binance : « les 5 plus gros écarts chaque semaine » +10,2 pb/semaine mais t 2,81 < 3 et 2026 −6,1 pb/semaine → close ; « tous les coins communs » −15,2 pb/semaine. (2) Piste libre n° 1234, déclarée le 11/12/2026 AVANT mesure, mesurée UNE fois sur nos relevés (famille venue_dispersion, 2 114 jours-pièces, 163 pièces, 10/11 → 7/12/2026, prix compté, 22 pb l'aller-retour sur 30 jours) : **découverte −0,5 pb par pièce et par jour, confirmation −1,7 : RIEN** ; écart moyen −0,35 pb/jour, médiane 0. (3) L'article (Lau) : +14,7 %/an en 2024, +4,6 % en 2025. NE COUVRE PAS la variante FIXE sur 10 grandes cryptos (30/11 : critère historique atteint, +6,7 pb/semaine, t 5,4, mais 2026 +2,1, t 0,87 ; suivi en avant à 0 heure, périmètre). Piège : le collecteur divisait toujours le taux Binance par 8, or 1 731 jours-pièces sur 2 114 sont à 4 h (collecteur réparé le 11/12 ; les 10 grandes sont à 8 h, non touchées)
- **mesuré le** : 2026-12-11
- **pour rouvrir** : des jours jamais regardés (collecteurs rallumés) où l'écart moyen redevient positif sur l'ensemble des pièces ; nouveau pré-enregistrement
- **où vérifier** : `tools/piste_funding_entre_places.py + tools/piste_libre.py (runtime/research_lab/banc_hypotheses/pistes_libres/funding_entre_places.trades.jsonl) ; RESULTAT_PORTAGE_ENTRE_PLACES_LONG (PORTAGE_ENTRE_PLACES_LONG.json)`

### Remplacer le preneur par un ordre POSÉ (file d'attente lue dans le carnet, avance par les seules transactions) pour faire tomber le coût d'un aller-retour sous 2 ou 5 pb — `cout_aller_retour_pose_file_observee`

- **le chiffre** : pré-enregistré le 12/12/2026 à 19:07:32 avant toute mesure, mesuré UNE fois ; carnets à 5 niveaux et transactions du coffre, 20/11 → 8/12/2026, 179 cryptos et 111 marchés à frais réduits ; décisions à heures fixes dans les deux sens, 350 USD, tenue 30 min, latence 300 ms, fin de file à la taille affichée, avance par les seules transactions (jamais par une annulation), reste au preneur ; coût contre le milieu des décisions, frais compris. **Cryptos : posé 12,1 à 16,0 pb en découverte selon l'attente (preneur 16,3) ; confirmation, attente de 300 s retenue d'avance, 14,7 pb (borne haute 34,6 ; preneur 16,9). Frais réduits : posé 5,5 à 6,8 pb en découverte (preneur 4,6) ; confirmation, 10 s, 5,0 pb (borne haute 6,6 ; preneur 4,4). 0 case sur 10 sous 5 pb, ni sous 2 pb**, même sur les marchés les plus serrés (écart ≤ 1 pb : cryptos 10,8 posé contre 10,4 au preneur ; frais réduits 3,5 contre 2,7). L'ordre posé est servi quand le prix vient contre lui ; quand il ne l'est pas, le prix est parti et la reprise au preneur coûte cher : ce que l'écart fait gagner, la sélection le reprend. Piste libre n° 2005 (tenue de marché, attente 60 s) : −13,1 pb par trade en découverte, −14,0 en confirmation. Limites : file prudente (les annulations devant ne font pas avancer) ; la moitié des simulations écartées faute d'un carnet de moins de 10 s ; confirmation sur 4 jours (transactions absentes du 2 au 4/12)
- **mesuré le** : 2026-12-12
- **pour rouvrir** : un ordre SEUL à son prix (améliorer l'écart d'un cran : file vide, observée) ou la vraie place dans la file (données ordre par ordre), mesuré sur des jours jamais regardés (après le 11/12) ; ou un rabais de frais pour l'ordre posé
- **où vérifier** : `tools/cout_passif_file_observee.py + src/hl_observer/research/file_passive.py (runtime/reports/copy_vault_quant_lab/cout_passif_file_observee/RESULTAT.json)`

### Après un mouvement rapide, poser un ordre CONTRE le mouvement (file d'attente observée) pour capter le retour sur les marchés à frais réduits — `contre_mouvement_pose_file_observee`

- **le chiffre** : pré-enregistré le 12/12/2026 à 23:54 avant toute mesure, déclaré au banc (piste libre n° 2006), mesuré UNE fois ; 121 marchés au multiplicateur de frais ≤ 0,25, carnets à 5 niveaux et transactions du coffre, 20/11 → 8/12/2026 ; décision à la minute pleine après un mouvement ≥ 20 pb en 5 min (écart ≤ 3 pb, ≥ 1 000 USD échangés la minute d'avant), 350 USD posés contre le mouvement, reste au preneur après 60 s, sortie posée 30 min après, aucun chevauchement par marché. **Découverte −5,8 pb par trade (5 429 trades, médiane −2,4, part posée 0,55 ; la même décision au preneur −1,6) ; confirmation −7,7 pb (1 139 trades, médiane −4,8 ; preneur −3,9)** ; 47,7 % de trades gagnants ; verdict du banc TROP_PEU. Le retour existe (+1,7 pb de milieu dans le sens du trade en 30 min) mais il est plus petit que l'écart et les frais, et l'ordre posé est servi surtout quand le prix continue contre lui. Limites : ordre posé une fois (pas recoté chaque seconde) ; annulations devant lui jamais comptées ; 4 943 décisions sur 11 511 écartées faute d'un carnet de moins de 10 s
- **mesuré le** : 2026-12-13
- **pour rouvrir** : un ordre recoté chaque seconde au meilleur prix, ou la vraie place dans la file (données ordre par ordre), montrant un net positif sur des jours jamais regardés (après le 8/12) ; ou un rabais de frais pour l'ordre posé
- **où vérifier** : `tools/contre_mouvement_pose.py + tools/piste_libre.py (runtime/reports/copy_vault_quant_lab/contre_mouvement_pose/RESULTAT.json, CONTRE_MOUVEMENT_POSE_TRADES.jsonl)`

## 🟠 Réel mais insuffisant en l'état (12)

### Le coût all-in d'un aller-retour d'arbitrage vaut 16 bps, pas 8 — `arb_dislocation_cout_all_in`

- **le chiffre** : le forfait `COUT_AR_BPS = 8` ne comptait que 2 exécutions sur 4 et oubliait les frais de la 2ᵉ venue. Coût all-in réel : **16,0 bps** (13 de frais + 2 de spread + 1 d'adverse selection). C'est un FAIT de coût — le moteur price désormais juste. Ce que ce coût implique pour la RENTABILITÉ est une autre question, tranchée trade par trade par les portes (cf. `arbitrage_cross_venue`)
- **mesuré le** : 2026-07-22
- **pour rouvrir** : aucune — arithmétique de frais (doc HL tier 0). Si HL change ses frais, on re-mesure
- **où vérifier** : `funding/arb_cout_all_in.py`

### Ne suivre que les leaders dont le net passé était positif (talent des leaders, 1 à 60 minutes) — `copy_talent_des_leaders_1_a_60_min`

- **le chiffre** : 120 leaders, 92 317 signaux (19 → 29/11/2026), marche en avant jour par jour (leaders choisis sur les jours d'avant, ≥ 20 grappes). **Aucune persistance du rang** : corrélation entre le mouvement moyen d'un leader sur 6 jours et sur les 4 suivants de −0,26 à +0,40 selon la durée, tous les intervalles à 99 % contiennent 0 (13 à 34 leaders). Net après coûts des leaders choisis : **−11,7 [−18,6 ; −5,1] pb à 15 min** (801 grappes), −9,3 à 30 min, −13,6 à 60 min, −5,1 [−9,3 ; −0,9] à 2 min ; à 5 min **+2,8 [−13,3 ; +17,8] pb sur 91 grappes** (1 à 4 leaders par jour). Les choisis font mieux que les autres de +8,2 [+3,6 ; +12,9] pb à 2 min et +16,3 [+1,6 ; +33,6] pb à 5 min : un avantage relatif, trop petit pour payer 12 à 14 pb d'aller-retour. Inverser les choisis : rien
- **mesuré le** : 2026-12-02
- **pour rouvrir** : le test en avant gelé le 2/12/2026 (suivre, 5 minutes, jours à partir du 29/11) : ≥ 100 grappes et borne basse à 99 % du net au-dessus de 0
- **où vérifier** : `tools/talent_des_leaders.py (pré-enregistrements et résultats : runtime/labo_deux_phases_20261201_230653/TALENT_DES_LEADERS*.json)`

### Suivre les ordres d'au moins 10 000 USD des leaders et tenir 8 heures — `copy_gros_ordres_tenus_8_heures`

- **le chiffre** : mesure écrite d'avance sur les bougies de 5 minutes du coffre, 92 282 signaux, 48 tests : **aucune case retenue**. Gros ordres à 8 h : net **+18,7 [−36,6 ; +76,4] pb** (216 grappes, 19-24/11) puis **+27,6 [−36,9 ; +100,4] pb** (181 grappes, 25-28/11) ; à 1, 2 et 4 h rien de stable (+5,3 / −4,7 / −4,1 puis −8,7 / −14,0 / +9,0). Diagnostic hors protocole : par rapport au BTC sur la même fenêtre, **+35,1 [−13 ; +81] puis +28,3 [−21 ; +86] pb** (2 511 signaux hors BTC, 1 150 achats et 1 361 ventes ; ETH, HYPE, ZEC, SOL). Positif deux fois mais intervalle énorme : une grappe de 8 h a un écart-type d'environ 260 pb, et ces deux périodes ont été vues après 290 tests. **Contrôle hors échantillon écrit d'avance sur 13-18/11** (jours jamais regardés pour cette piste, 1 186 gros ordres, 24 leaders) : net **+19,4 [−44,4 ; +79,4] pb** (98 grappes), +26,1 par rapport au BTC — même signe, non significatif. Les signaux ne sont collectés qu'APRÈS l'ajout d'un leader à la liste : pas de biais de sélection rétrospectif. **Études publiques lues le 2/12** : sur 14 mois de données Hyperliquid, le prix va de +2,3 pb dans le sens des meilleurs comptes une heure après leurs ordres ≥ 25 000 USD et de RIEN à 4 heures (QuantumFlow, 6/11/2026) ; à 1, 4 et 8 h les contrats perpétuels ne se prévoient pas hors échantillon (Zhang et al., 2026). +30 pb à 8 h serait dix fois ce qu'elles voient : le plus probable est du bruit. Si la piste était vraie, le compte de 100 USD gagnerait ~0,6 USD par jour (~230 USD par an) : un chiffre trop beau, raison de plus de douter. **Relecture du 2/12 (05:26)** : la moyenne par grappe vient ENTIÈREMENT des 82 coins les moins traités ; sur BTC, ETH, SOL et HYPE (84 % des gros ordres) le net vaut +4,2 [−30,7 ; +39,5] pb, par ordre +6,8 pb ; **le compte de 100 USD simulé (5 emplacements, sans levier) perd 9 à 13 USD en 16 jours** ; aux mêmes instants une règle naïve de prix fait autant que les leaders (+30,4 contre +31,0 pb), et cette règle ne marche pas ailleurs (−4,4 [−27,5 ; +21,0] pb sur 17 jours neufs, 321 coins). Très probablement un effet de la façon de faire la moyenne
- **mesuré le** : 2026-12-02
- **pour rouvrir** : le test en avant gelé le 2/12/2026 : jours à partir du 3/12, 120 leaders gelés, ≥ 28 jours et ≥ 1 000 grappes, borne basse à 99 % du net (mouvement − 11 pb) au-dessus de 0 (ce premier regard ne voit un net de +21 pb que 4 fois sur 10 à 28 jours) ; sinon le second et dernier regard écrit d'avance à 90 jours exactement (niveau 0,96, ≥ 2 000 grappes, risque total ≤ 2,5 %, puissance 98 %), vers le 3/03/2027 ; ET un compte de 100 USD simulé positif sur les mêmes jours (une moyenne par grappe n'est pas le gain d'un compte) ; puis un rejeu sur de vrais carnets, ce qui demande d'étendre le moteur (durées jusqu'à 8 h, taille ≥ 10 000 USD)
- **où vérifier** : `tools/derive_longue_apres_signal.py + tools/gros_ordres_tenus_8_heures.py (runtime/labo_deux_phases_20261201_230653/DERIVE_LONGUE_*.json, GROS_ORDRES_8H_*.json)`

### Conditionner les entrées Copy-Vault sur la microstructure (OFI, carnet fin) — `conditionnement_microstructure`

- **le chiffre** : les flux `micro_l2` / `micro_trades` couvrent 24 coins ; sur 67 367 ouvertures copiables (fills WS non-snapshot, 15–17/11), seules **10 739 (15,9 %)** tombent sur ces coins. Un conditionnement de microstructure est structurellement aveugle aux 84 % restants, quelle que soit sa qualité
- **mesuré le** : 2026-11-17
- **pour rouvrir** : une couverture `micro_l2` / `micro_trades` étendue aux coins qui portent la majorité des ouvertures copiables, ET une hypothèse préenregistrée avec ablation
- **où vérifier** : `tools/matrice_coffre.py --roles (applicabilite_microstructure)`

### Supposer qu'un ordre paper de 350 USD passe sans impact — `capacite_ordre_paper`

- **le chiffre** : 13 291 471 trades de marché sur 180 coins (15–17/11) : pour le coin médian, une minute de marché n'échange que **1,51 fois** l'ordre de 350 USD, et 5 % des coins seulement dépassent 100 fois. Confronté au volume réellement répliqué (366 192 USD, 99 coins) : **2,8 %** du volume sur des coins où une minute médiane échange moins que l'ordre, 0,6 % de capacité inconnue, 96,7 % mesurée suffisante. Le coût simulé (frais taker + demi-écart) ne contient pas d'impact
- **mesuré le** : 2026-11-17
- **pour rouvrir** : un modèle d'impact calibré sur les trades de marché, ou une stratégie dont la part étroite + inconnue dépasse 10 % du volume
- **où vérifier** : `backtesting/copy_vault_roles_familles.py (capacite_par_coin, exposition_a_la_capacite)`

### Portage PURR (jeton acheté, contrat vendu) : sans levier ne suffit pas, il faut une marge double — `portage_purr_marge_de_securite`

- **le chiffre** : toute l'histoire (754 jours, 4/11/2024 → 2/12/2026), bougies officielles de 4 h, funding officiel, recalage à 30 %, coûts 30,5 pb par recalage. **Marge simple (capital 2× le notionnel) : 3 liquidations** (12 et 14/12/2024, 19/01/2025 ; +104,5 % en une bougie de 4 h), net +2,9 %/an du capital, IC 95 % [−14,2 ; +15,8], pire baisse −20,1 %, Sharpe dégonflé 0,03. **Marge double (capital 3×) : 0 liquidation**, marge minimale 39,1 % (limite 16,7 %), net **+10,2 %/an du capital, IC 95 % [+6,9 ; +14,2]**, pire baisse −1,4 %, Sharpe 2,8, dégonflé 0,96 (37 paires regardées) à 0,83 (358 contrats) ; sur les 12 derniers mois +6,5 %/an [+3,9 ; +9,2]. Référence HYPE, marge simple : 0 liquidation, +9,4 %/an [+6,9 ; +12,8] sur 723 jours, +4,8 %/an [+4,0 ; +5,6] sur 12 mois, pire baisse −0,4 %. Surapprentissage du réglage (9 réglages, 12 870 découpages) : 24,9 %. La simulation horaire du 1/12 (« 9-10 %/an, 0 liquidation ») ne couvrait que 14 mois calmes
- **mesuré le** : 2026-12-02
- **pour rouvrir** : 28 jours de suivi en avant avec la marge double (net rapporté à 3× le notionnel) au-dessus de zéro et de la référence HYPE ; ou des prix plus fins que 4 h sur les pointes de décembre 2024 et janvier 2025
- **où vérifier** : `runtime/reports/copy_vault_quant_lab/facteurs_marche/portage_elargi/PURR_RISQUE_4H_2026-12-02.json et PURR_MARGE_DOUBLE_GEL_EXPLORATOIRE_2026-12-02.json (code : provenance/purr_risque_4h.py)`

### Arbitrer une dislocation de prix Hyperliquid ↔ Binance — `arbitrage_cross_venue`

- **le chiffre** : **réalisé PAPER : +0,54 $ sur 15 trades, 13 gagnants / 2 perdants** (les 2 perdants = MKR figé, désormais bloqué par la porte de vivacité). La population moyenne des signaux est négative (coût all-in 16 bps > convergence ~3,4 bps), MAIS le moteur ne trade que le sous-ensemble filtré (vivacité + convergence capturée) et ce sous-ensemble est positif. Échantillon petit — à confirmer
- **mesuré le** : 2026-07-22
- **pour rouvrir** : RESTE OUVERTE : accumuler plus de trades GATÉS (pas la population) et vérifier que le profit factor tient au-dessus de 1 sur ≥ 50 trades. Le sous-ensemble filtré est ce qui compte, jamais la population brute que le moteur refuse
- **où vérifier** : `ledger arbitrage (13/15 gagnants) + backtesting/arb_backtest.py`

### Un aller-retour sur les contrats d'actions, d'indices et de matières premières en mode « growth » coûte 2,7 pb, pas 12 — `frais_des_marches_en_mode_growth`

- **le chiffre** : barème officiel d'Hyperliquid (page « Fees », relue le 2/12/2026) : le mode « growth » des contrats déployés par des tiers retire 90 % des frais. Vérifié sur les fills des leaders (13 → 21/11/2026, rapport entre le taux payé sur le marché et le taux du MÊME leader sur les cryptos) : **121 marchés à exactement 0,20** (96 `xyz:`, 14 `io:`, 11 `para:`), soit **0,9 pb par jambe au preneur et 0,3 pb en passif pour un compte neuf** ; 5 marchés à exactement 2,00 (GOLD, MSTR, BMNR, STRC, PURRDAT : l'or et les produits adossés à des cryptos n'y ont pas droit). Écart acheteur-vendeur moyen payé : 0,9 pb (132 000 trades simulés, entrée refusée au-delà de 3 pb). **Coût total mesuré : 2,7 pb**, contre 9,2 à 12 pb sur les cryptos. Le rejeu du labo applique 4,5 pb par jambe à tous les marchés et ne voit aucun signal sur ceux-ci (la famille `position` du coffre ne les couvre pas)
- **mesuré le** : 2026-12-02
- **pour rouvrir** : aucune — fait de coût. À re-mesurer si un déployeur change de mode (30 jours de délai par marché) ; reste à porter au rejeu un barème PAR MARCHÉ et à collecter les positions de ces marchés
- **où vérifier** : `tools/marches_frais_reduits.py (runtime/reports/copy_vault_quant_lab/marches_frais_reduits/TABLE_DES_FRAIS.json)`

### Traiter contre un mouvement rapide (≥ 10 pb en cinq minutes) et attendre que le prix revienne, au preneur — `retour_apres_mouvement_rapide`

- **le chiffre** : marchés à frais réduits, 13 → 29/11/2026, vraies cotations, écrit d'avance : 569 994 déclencheurs sur le prix seul et 165 846 aux instants des signaux de leaders. **Le prix revient** : brut du retour de +1,0 à +6,6 pb selon la durée (15, 30, 60 min) et le seuil (10, 20 pb), positif dans 22 lignes de période sur 24 ; traiter DANS le sens du mouvement est toujours pire (−3,1 à −8,6 pb). Mais le coût au preneur vaut 2,9 à 4 pb : net de −5 à +2 pb, **0 case retenue sur 24** ; meilleure ligne (instants des leaders, ≥ 20 pb, 60 min) : +2,1 [−1,2 ; +5,3] pb puis −3,7 en confirmation. Même régularité que sur 24 cryptos le 29/11/2026 (retour de 4 à 6 pb pour 11 pb de coût). Relue par séance (24 tests de plus) : rien hors séance américaine ; en séance, aux instants des leaders, ≥ 20 pb à 30 min : **+11,0 [+4,3 ; +17,6] pb en découverte puis −8,0 [−12,1 ; −4,2] en confirmation** — le signe s'inverse d'une période à l'autre
- **mesuré le** : 2026-12-02
- **pour rouvrir** : un coût d'aller-retour sous 1,5 pb sur ces marchés, ou un retour brut d'au moins 6 pb stable sur deux périodes de jours neufs
- **où vérifier** : `tools/retour_apres_mouvement.py (runtime/reports/copy_vault_quant_lab/marches_frais_reduits/RETOUR_APRES_MOUVEMENT_RESULTAT.json) ; tools/poussee_des_leaders.py`

### Trouver, en réglant les vingt paramètres du moteur Copy-Vault, un réglage où chaque trade rapporte plus qu'il ne coûte — `reglages_du_moteur_et_resultat_par_trade`

- **le chiffre** : 370 essais notés sur deux corpus (19 → 29/11 et 19/11 → 01/12/2026) : chaque trade perd **−15,0 pb de la mise** en médiane (quartiles −17,3 et −12,8 ; meilleur essai d'au moins 100 trades : −6,2 pb ; un seul essai positif, +0,1 pb sur 50 trades). C'est le coût d'un aller-retour (12 pb de frais, plus l'écart) : le brut est nul. Sur les 192 essais du second corpus, valeurs voisines regroupées et écart comparé à 200 mélanges au hasard des mêmes notes, **un seul réglage sur 17 a un effet net** : la durée — tenir 30 minutes à 1 heure perd PLUS (−21,4 pb, 25 essais notés) que tenir 15 minutes ou moins (−14,6 à −15,1 pb). Exploratoire, sur les jours d'apprentissage ; ni le stop, ni la prise de gain, ni la taille minimale de l'ordre du leader ne changent ce que vaut un trade
- **mesuré le** : 2026-12-02
- **pour rouvrir** : un essai d'au moins 100 trades au résultat par trade positif, retrouvé sur un corpus de jours neufs. Le cerveau du labo cherche dans cette direction lot après lot et l'écrit dans docs/labo/CARNET_DU_LABO.md ; à défaut, il faut un signal dont le brut dépasse 12 pb, ou des marchés dont l'aller-retour coûte moins
- **où vérifier** : `tools/labo_cerveau.py (docs/labo/CARNET_DU_LABO.md, docs/labo/MEMOIRE_DU_LABO.json)`

### Vendre les contrats d'actions au funding le plus élevé et acheter ceux au funding le plus bas, à montants égaux (bourse « xyz ») — `funding_en_coupe_contrats_d_actions`

- **le chiffre** : protocole écrit avant tout rendement (3/12/2026, 00:43), 234 jours (9/04 → 29/11/2026), 48 à 125 contrats, douze cases (signal de 1, 3 ou 7 jours × tiers ou cinquième × tenue de 1 ou 7 jours), frais de 2,5 pb par côté : **0 case retenue sur 12**. Découverte (136 premiers jours) : le funding rapporte bien +2,9 à +6,6 pb par jour, le prix en reprend 0,6 à 7,8 ; net de −3,8 à +4,5 pb par jour, intervalles à cheval sur zéro. Confirmation (92 derniers jours) : +9,7 à +20,3 pb par jour, mais ce gain vient du PRIX (+18 pb pour +3,6 de funding) : le portefeuille vend surtout des titres à effet de levier sur les semi-conducteurs, qui ont chuté en octobre-novembre. **Défaut de données trouvé** : le panneau ne corrige pas les fractionnements d'actions (SNDK le 20/11 : 755 → 92, indice compris ; KIOXIA le 28/9) ; ajustements neutralisés, hors protocole : découverte −0,2 pb par jour, confirmation +11,9 en moyenne (médiane de −1,4 à +9,2 selon la case)
- **mesuré le** : 2026-12-03
- **pour rouvrir** : un suivi en avant d'au moins 90 jours neufs, fractionnements corrigés, dont la borne basse du net par jour est au-dessus de zéro pour la MOYENNE des douze cases (aucune case choisie après coup) ; et un net qui vienne du funding, pas d'un pari de secteur
- **où vérifier** : `tools/funding_transversal.py (runtime/reports/copy_vault_quant_lab/facteurs_marche/funding_transversal/FUNDING_TRANSVERSAL_RESULTAT.json)`

### Retour à la moyenne QUOTIDIEN sur les contrats xyz: à frais réduits (acheter les perdants de la veille, vendre les gagnants, neutre en dollars) — `retour_a_la_moyenne_quotidien_frais_reduits`

- **le chiffre** : même épreuve pré-enregistrée (9/12/2026, 18:03:03, un seul regard). Retour à 1 jour : **+6,3 pb par jour net en découverte (16/12/2025 → 30/06/2026, 197 j, ~25 marchés ; borne 99 % −6,2) puis +12,7 pb en confirmation (1/07 → 7/12/2026, 160 j, ~66 marchés ; borne 95 % −0,4 ; +10,7 à coût doublé)**. Brut 8 à 15 pb, rotation 2 pb, funding ~0. Positif DEUX fois mais NON RETENU : l'écart-type quotidien (97 à 134 pb) noie l'effet. Retour à 5 jours : +1,1 puis +6,4 pb, bornes −11 et −8. Pas une stratégie : à 100 USD, ~22 positions par côté sont sous le minimum de 10 USD par ordre
- **mesuré le** : 2026-12-09
- **pour rouvrir** : un suivi en avant de la règle gelée telle quelle (retour à 1 jour, décision à la clôture) sur des jours NEUFS : il en faut de l'ordre de 400 pour qu'un effet de 12 pb par jour sorte du bruit ; jamais un nouveau réglage choisi sur ces 357 jours
- **où vérifier** : `tools/strategies_lentes_frais_reduits.py (runtime/reports/copy_vault_quant_lab/strategies_lentes_frais_reduits/STRATEGIES_LENTES_RESULTAT.json)`

## 🟢 Mesure positive historique — sans autorisation d'exécution (1)

### Carry delta-neutre (long spot + short perp) sur Hyperliquid — `carry_delta_neutre`

- **le chiffre** : le SEUL chiffre positif du projet : ~2 % APR mesuré sur HYPE (13/07) ; +0,35 $/j sur 11 positions au 21/07, coûts payés. **1-2/12/2026 (source externe au coffre, exploratoire)** : règle gelée (funding moyen des 14 jours > 12 %/an, 4 places, choisie parmi 9 réglages) **confirmée sur 42 jours jamais regardés : +0,40 % du capital, +0,01 % à coûts doublés** ; sur les 282 jours d'avant : +2,53 %/an [+0,60 ; +4,52] à 99 %, +4,45 %/an [+1,62 ; +7,09] sur la moitié jamais utilisée pour choisir, pire baisse −0,22 %, Sharpe dégonflé 0,93 à 1,00 pour 9 essais, **probabilité de sur-ajustement 5,5 à 10,7 %**. En dollars : 2,5 à 4,5 USD par an pour 100 USD. Suivi en avant papier jugé le 29/12/2026. **9/12/2026 (protocole écrit le 4/12, un seul regard)** : la jambe CONTRAT en ordre posé coûte 3,83 à 4,19 pb par passage au lieu de 4,68 pb en traversant (BTC, ETH, SOL, XRP, 100 USD, attente 1 à 60 min puis on traverse, mouvement subi compté) ; économie RETENUE dans les 4 attentes, 0,51 à 0,87 pb par passage sur les 12 jours jamais regardés (23/11 → 4/12), soit ~1,7 pb sur les 27 pb d'un aller-retour ; la jambe comptant n'est pas encore mesurable ; le 20/11 manque (trou permanent du coffre)
- **mesuré le** : 2026-07-13
- **pour rouvrir** : preuve historique conservée; carry est actuellement DISABLED_BY_SCOPE et ce registre ne l'active pas. Toute réévaluation exige une réactivation explicite du scope canonique et de nouvelles preuves causales. **Décision de Florent du 2/12/2026 (11:44)** : le portage et le dépôt HLP sont candidats officiels du compte PAPER de 100 USD, promus seulement si leur suivi en avant passe (règle gelée : ≥ 28 jours à partir du 3/12, net > 0 aux coûts mesurés et doublés) ; le périmètre du MOTEUR reste Copy-Vault seul, aucun ancien pipeline de carry n'est réactivé (docs/audit/CANDIDATS_OFFICIELS_DU_COMPTE_PAPIER.md)
- **où vérifier** : `funding/delta_neutral_carry.py + backtesting/carry_backtest.py + tools/portage_ordres_poses.py (runtime/reports/copy_vault_quant_lab/portage_ordres_poses/PORTAGE_ORDRES_POSES_RESULTAT.json)`

---

**Sécurité : 0 ordre réel · 0 argent réel · 0 clé privée · 0 signature · 0 dépôt/retrait.**
