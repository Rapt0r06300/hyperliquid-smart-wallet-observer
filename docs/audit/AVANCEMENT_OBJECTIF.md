

### 2026-11-28, 06:18 UTC — allocation des signaux simultanés selon la politique

Le test adversarial du replay de portefeuille reproduisait une mauvaise allocation : deux candidats au même instant d’entrée/signal se disputaient la réserve de frais, et le trade_id alphabétiquement premier obtenait le capital même si le filtre avait classé l’autre en tête. Le replay conserve maintenant le rang du filtre comme priorité après l’instant d’entrée et le timestamp causal; le trade_id ne sert qu’au dernier départage stable.

Le test échouait avant correction (`a-lower-score` retenu au lieu de `z-higher-score`) et passe ensuite; le scénario existant de réserve/chevauchement passe aussi. Validation des deux modules découverte + replay : **161 passed en 3,74 s**; Ruff et `py_compile` ciblés réussis. Fixtures synthétiques seulement : aucun résultat économique réel. La matrice ajoute AD031. Total à ce point : 120 obligations, 31 tâches additionnelles (28 implémentées/vérifiées, 3 bloquées), 43 tâches vérifiées sur 151 (**28 %** arrondi).

### 28/11, 12 h 45 — état du moteur de copie à midi, et nouvelle recherche « facteurs de marché » (hors famille CopyVault)

**Moteur de copie : ce qui a changé ce matin (constaté, pas fait par moi).**
- Codex a passé le juge en v8 et les sources en v4 : une décision ne compte comme preuve que si un marqueur de clôture de l'agrégat (`aggregation_closed_at_ms`) a été observé. Les collecteurs ne le produisent pas encore pour l'historique : **la population de preuve est tombée à 0 décision** (857 173 écartées) dans la campagne de 12 h 16.
- À chaque changement de sources, les challengers sont périmés puis re-gelés : 6 → 2 (01 h 03) → 1 (12 h 16). Il reste l'hypothèse déclarée « suivre 24 h, tendance contre », 0 jour de suivi. Tant que le code du moteur bouge, le compteur des 30 jours repart à chaque fois.
- La boucle légère que j'avais lancée (PID 24996) ne tourne plus à 12 h 33 ; son dernier passage s'est terminé à 12 h 16 (code 0). Je ne l'ai pas relancée : Codex modifie ces fichiers en ce moment.
- Nouveau lot du Certificateur vu : fills des leaders jusqu'au 28/11 11 h 53.

**Nouvelle recherche, demandée par Florent le 28/11 (« chercher toutes les pistes, deviner le marché ») : facteurs de marché.** Recherche PAPER, HORS famille CopyVault, jamais branchée au moteur, au planificateur ni à `CANONICAL_FAMILIES`. Fichiers NEUFS uniquement : `src/hl_observer/backtesting/facteurs_marche.py`, `facteurs_marche_modeles.py`, `tools/facteurs_marche.py`, `tests/test_facteurs_marche.py` (15 tests). Sorties : `runtime/reports/copy_vault_quant_lab/facteurs_marche/`.

*Pourquoi cette piste.* La copie n'a que 18 jours de preuve ; le coffre contient 3 ans de bougies journalières et de funding. Les essais de juillet (carnet, latence, écarts entre places) étaient à l'échelle de la seconde, où 9 bps de coûts mangent tout ; à l'échelle du jour, les mouvements sont 50 fois plus grands que les coûts.

*Protocole gelé avant toute mesure de rendement (`PROTOCOLE_GELE.json`, 12 h 32).*
- Univers à date : 50 perps les plus liquides (volume médian 30 j ≥ 1 M USD, 90 jours d'ancienneté, funding mesurable) ; perps d'actions `xyz:` exclus. 1 097 jours mesurables du 17/11/2023 au 27/11/2026, 44 à 50 coins par jour.
- Portefeuille du contrat PAPER : 100 USDC, levier 1, 5 longs + 5 courts de 10 USDC.
- Signal à la clôture du jour t, exécution à la clôture du jour t + 1 ; coût 13,5 bps par côté (frais 4,5 + demi-écart par défaut 8 + glissement 1) ; funding porté, jamais supposé nul.
- TRAIN 17/11/2023 → 27/05/2025, VALIDATION → 25/02/2026, **OOS verrouillé 26/02/2026 → 27/11/2026** : le chargeur coupe le panel à la date du verrou.
- Juge réutilisé (DSR, PBO, Benjamini-Hochberg, bootstrap par blocs) + un test placebo du maximum : chaque coin reçoit le signal d'un autre (même rotation, mêmes coûts), 200 tirages ; une stratégie n'est candidate que si elle dépasse 95 % des « meilleurs du hasard ».
- Un seul élu (meilleur Sharpe TRAIN parmi les cellules positives en TRAIN et en VALIDATION), un seul regard hors échantillon.

*Banc à vérité connue.* Un avantage planté est retrouvé et prouvé hors échantillon ; un marché sans avantage ne donne aucun candidat ; sur 30 marchés sans avantage, le test hors échantillon ne « prouve » à tort qu'une fois (3 %, pour 5 % attendus). Défaut trouvé et corrigé avant le réel : la variance des Sharpe mesurée entre cellules rejetait même un Sharpe de 0,67 par jour (chaque cellule a un miroir) ; remplacée par la variance théorique et le test placebo.

*Vague 1 — 56 stratégies simples (14 signaux × 2 sens × rotation 1 j ou 7 j), 820 jours, coûts déduits.*

| Stratégie | Brut | Coût | Funding | Net bps/jour | Sharpe annualisé | TRAIN | VALIDATION |
|---|---:|---:|---:|---:|---:|---:|---:|
| Surprise de volume, long sur le haut, 1 j | +12,8 | −4,6 | +0,4 | +8,6 | 0,94 | +10,1 | +5,6 |
| Rendement 30 j (momentum), 7 j | +9,3 | −1,8 | +0,3 | +7,7 | 0,71 | +13,9 | −4,5 |
| Rendement 14 j (momentum), 7 j | +10,9 | −2,5 | −0,9 | +7,5 | 0,70 | +9,5 | +3,6 |
| Funding du jour, long sur le haut, 1 j | +18,1 | −11,9 | −8,4 | −2,2 | −0,25 | −3,9 | +1,3 |
| Rendement 1 j, long sur les perdants (retour à la moyenne), 1 j | −5,1 | −22,4 | +0,6 | −26,9 | −2,41 | −38,2 | −4,3 |

- **Verdict : MORE_DATA, 0 candidat.** Le meilleur Sharpe obtenu par pur hasard vaut 0,056 par jour en médiane (1,07 annualisé) ; la meilleure vraie stratégie est à 0,049. Elle ne se distingue donc pas du hasard (p placebo 0,65 ; DSR 0,18).
- Ce que les chiffres bruts montrent quand même : les effets sont de la famille du momentum (30 j, 14 j, résidu, volume, funding élevé) et valent 9 à 18 bps par jour avant coûts ; le retour à la moyenne à 1 jour n'existe pas sur ces données ; le portage non couvert perd.
- Élu de la vague 1 (pas encore regardé hors échantillon) : surprise de volume, 1 j.

*Vague 2 — modèles (protocole `PROTOCOLE_GELE_V2.json`, 12 h 38, réglages fixés avant lecture des résultats de la vague 1).* Combinaison ridge des 14 signaux, réapprise chaque semaine sur 365 jours avec purge de la cible ; arbitrage statistique par composantes principales (Avellaneda-Lee, résidu ajusté par un processus d'Ornstein-Uhlenbeck). 4 cellules de plus, mêmes dates, même juge. Résultats : voir l'entrée suivante.


### 2026-11-28, 11:41 UTC — comparaison appariée des candidats (Q102)

Le registre de gel ne calcule plus d'écart économique en soustrayant deux moyennes portant seulement le même nom de segment. Il accepte un résultat comparatif uniquement si les séries exactes de journées UTC, la fenêtre, le corpus/catalogue et inventaire SAFE, le fingerprint du moteur, le capital/levier, les coûts/funding et le budget d'essais sont appariés; les identités de paramètres des deux politiques sont recalculées depuis leurs configurations gelées. Les comparaisons TRAIN portent le statut exploratoire et ne sont jamais promouvables. Un digest forward auto-déclaré reste refusé; aucun champion n'est promu.

Régression reproduite : le test de reprise local injectait des statistiques calendaires `UNMEASURABLE` tout en attendant un écart de 1,0/1,5/0,5 USD/jour calculé depuis des moyennes TRAIN actives. L'historique reçoit désormais `None` pour ces écarts, et le test vérifie cette absence. Validation locale : `tests/test_copy_vault_local_lab.py` — **63 passed**; Ruff, `py_compile` et le contrôle de diff compatible CRLF passent. Aucun replay de marché supplémentaire ni calcul économique OOS/forward n'a été exécuté; aucune preuve de rentabilité n'en découle.

Matrice Q102 : `IMPLEMENTED_AND_VERIFIED`. Sur les 120 obligations principales : 15 implémentées et vérifiées, 3 vérifiées existantes, 2 bloquées par les données, 100 non commencées (**15 %**). Le producteur de reçu forward authentifié demeure absent; promotion et preuve économique restent fermées.

**28/11, 12 h 44 — condition du regard hors échantillon, écrite AVANT de lire les résultats de la vague 2.** Le regard unique n'est ouvert que si l'élu de la vague 2 passe la porte placebo (p ≤ 0,05). Sinon l'OOS reste fermé et intact. Raison : 275 jours ne détectent qu'un Sharpe d'environ 0,10 par jour ; l'élu de la vague 1 est à 0,049, sous le « meilleur du hasard » médian (0,056). Un échec ne réfuterait rien, et le regard serait perdu. La règle gelée fixe QUI a droit au regard et combien de fois, pas quand.

### 28/11, 12 h 55 — facteurs de marché : vague 2 (modèles) perdante, hors-échantillon laissé fermé

*Vague 2 — 60 cellules (les 56 + 4 de modèles), mêmes dates, mêmes coûts.*

| Modèle | Rotation | Jours | Brut | Coût | Funding | Net bps/jour | TRAIN | VALIDATION |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Ridge, cible 7 j | 7 j | 642 | −9,8 | −2,6 | −2,2 | −14,6 | −22,5 | −3,8 |
| Ridge, cible 1 j | 1 j | 649 | +5,3 | −12,7 | −2,7 | −10,1 | −11,6 | −7,9 |
| Arbitrage statistique ACP | 1 j | 820 | +0,1 | −8,5 | −0,3 | −8,7 | −5,3 | −15,6 |
| Arbitrage statistique ACP | 7 j | 817 | −3,6 | −2,8 | −0,3 | −6,7 | −3,7 | −12,6 |

- **Les deux modèles perdent, et font moins bien que les signaux simples.** La ridge apprend des relations qui ne tiennent pas d'une année sur l'autre (le momentum gagne en TRAIN et perd en VALIDATION) ; l'arbitrage statistique ne trouve aucun retour à la moyenne à l'échelle du jour. La ridge n'a que 642 à 649 jours mesurables (ses 180 premiers jours servent à apprendre).
- Verdict de la vague 2 : MORE_DATA, 0 candidat sur 60. L'élu reste « surprise de volume, 1 j » (p placebo 0,67).
- **Hors-échantillon : NON ouvert.** La condition a été écrite à 12 h 45 dans `REGISTRE.ndjson` et dans cette feuille, sans que le fichier de résultats de la vague 2 ait été lu (il existait depuis 12 h 44 min 57 s ; l'entrée précédente dit « 12 h 44 », l'heure exacte est 12 h 45). L'élu ne passe pas la porte placebo : le regard unique est conservé, intact, pour une stratégie qui le mérite.
- **Calibrage du placebo (mesuré).** Les portefeuilles placebo ont 593 à 789 jours mesurables contre 820 pour les vrais : un coin reçoit parfois le score d'un coin pas encore listé. Leur Sharpe est donc un peu plus dispersé (environ +7 %) : le test est légèrement trop sévère, pas trop laxiste. Cela ne change aucun verdict ici (0,049 contre 0,057).
- **Outil testé de bout en bout** sur un faux coffre (`tests/test_facteurs_marche_outil.py`) : gel obligatoire avant mesure, panel coupé à la date du verrou, regard hors échantillon unique (un second est refusé, y compris pour une autre vague), fichier de gel modifié refusé. 31 tests passent.
- Ce que cela veut dire : avec 10 positions de 10 USDC, le bruit du portefeuille (environ 1,7 % par jour) ne laisse prouver en 3 ans qu'un Sharpe d'environ 2 annualisé. D'où la vague 3, qui pose la question autrement.

### 28/11, 13 h 13 — recherche par les connecteurs, puis vague 3 : PREMIER SIGNAL PRÉDICTIF

**Recherche web (demande de Florent : « utilise tous tes connecteurs »).** Tavily et TinyFish ont répondu ; Exa (les deux connecteurs) renvoie « crédits épuisés » (erreur 402) : le recharger serait payant, non fait. SSRN bloque la lecture automatique : seuls les résumés des moteurs sont cités pour ces deux articles.

| Source | Ce qu'elle mesure | Rapport avec nos mesures |
|---|---|---|
| Arefev, SSRN 7404139 (2026), momentum transversal sur les perps Binance 2020-2026, net de coûts | Écart brut +0,57 % par semaine, du même ordre que les coûts (0,40) ; rien de distinguable de zéro en net | Identique à notre vague 1 (momentum : +9 à +12 bps/jour brut, non distinguable du hasard en net) |
| Étude AUT/ACFR, momentum sur les futures Binance 2020-2023, coût 15 bps | Le momentum des grosses capitalisations s'efface après début 2021 | Cohérent |
| Botsfolio (11/2026), les 9 470 vaults d'Hyperliquid, argent réel | 31 % des suiveurs en gain après la part du leader ; suiveur médian −25,2 % ; les 10 premiers du classement à 30 jours perdent 49 % en médiane l'année suivante | Confirme « copier perd » ; le classement récent est un anti-signal |
| Botsfolio, même étude | **Règle simple : un an d'historique, pire chute < 30 %, six derniers mois positifs → en gain 67 % du temps l'année suivante (38 % pour BTC + ETH)** | PISTE NEUVE, dans la famille CopyVault ; testable sur notre coffre (2 333 vaults avec historique complet, dont 1 859 fermés) |
| Bitquery (11/2026) | 64 % des portefeuilles déposants en perte (−32,3 M USD) ; déposants de HLP +140,7 M USD | Confirme notre mesure : dépôt en vault perdant, HLP seul positif |
| SSRN 7684880 (11/2026), réplication retardée de comptes Hyperliquid | Rendement net moyen −6,96 bps | Même signe que notre copie naïve (−15 à −44 bps) |
| AIJMR (2026), funding extrême sur BTC, Binance 2019-2026 | Funding extrême NÉGATIF (décile bas sur 180 jours) → +0,51 % en moyenne sur 24 h ; rien pour l'extrême positif | PISTE NEUVE, testable sur le funding horaire depuis 2023 |
| Presto Research (2024) | Signal transversal de funding à 5 minutes : prometteur avant coûts, rotation extrême | Explique notre « funding du jour » : +18 bps/jour brut, mangé par les coûts |
| MDPI (2026), saisonnalité intrajournalière du funding | 2,5 bps entre heures de pointe et heures creuses | Trop petit devant les coûts : non retenu |
| Wang et Pang, SSRN 7556359 (2026) | La prédictibilité « migre » d'un signal à l'autre selon la période | Cohérent avec l'échec de notre ridge |

**Vague 3 — le signal prédit-il les rendements ? (IC de rang sur tous les coins éligibles, 28 tests, 820 jours, OOS non lu.)** Protocole `PROTOCOLE_GELE_V3.json` ; placebo : le plus grand |t| du hasard vaut 2,49 en médiane et 3,68 au 95e centile.

| Signal | Horizon | IC moyen | t | IC TRAIN | IC VALIDATION | p placebo | Statut |
|---|---:|---:|---:|---:|---:|---:|---|
| Volatilité 30 j | 1 j | −0,076 | −7,97 | −0,062 | −0,106 | 0,005 | PRÉDICTIF |
| Plus forte hausse 30 j | 1 j | −0,065 | −7,91 | −0,050 | −0,094 | 0,005 | PRÉDICTIF |
| Volatilité 30 j | 7 j | −0,132 | −5,77 | −0,086 | −0,228 | 0,005 | PRÉDICTIF |
| Plus forte hausse 30 j | 7 j | −0,111 | −5,62 | −0,067 | −0,204 | 0,005 | PRÉDICTIF |
| Proximité du plus haut 60 j | 7 j | +0,071 | +3,29 | +0,049 | +0,115 | 0,14 | non retenu |

- **Ce qui est établi :** sur Hyperliquid, du 17/11/2023 au 25/02/2026, les coins les plus volatils et ceux qui viennent de connaître une très forte hausse journalière font ensuite MOINS bien que les autres, le lendemain comme sur la semaine, en TRAIN et en VALIDATION. C'est l'« anomalie de faible volatilité » et l'« effet loterie », connus sur les actions. Les deux signaux sont très liés entre eux : c'est une seule information, pas deux.
- **Ce qui ne l'est pas :** qu'on en tire un gain après coûts. Le portefeuille de la vague 1 (long sur les calmes, court sur les volatils, 7 j) gagne +5,3 bps/jour en net, mais −5,1 en TRAIN et +25,9 en VALIDATION : il est court en risque de marché (les coins volatils amplifient le marché), donc il perd quand le marché monte.
- Momentum, retour à la moyenne, funding, volume : aucune prédictibilité à 1 j ni à 7 j.

**Vague 4 (en cours de calcul, `PROTOCOLE_GELE_V4.json`, 68 cellules).** Pour ces deux signaux seulement, dans le sens de leur IC : 4 cellules à tampon (déclarées dans le registre AVANT la lecture de la vague 3) et 4 cellules équilibrées en bêta (déclarées APRÈS, au vu du constat ci-dessus, et notées comme telles) : toujours 10 positions de 10 USDC, mais 3 à 7 longs contre 7 à 3 courts pour annuler l'exposition au marché.

**28/11, 13 h 15 — vague 4 pré-enregistrée mais NON mesurée.** La commande d'arrière-plan a été arrêtée par le système vers 13 h 14 parce que la mémoire de la machine était trop basse (4,8 Go libres sur 34,3 au contrôle suivant). Le calcul lui-même n'est pas en cause (environ 250 Mo). Vérifié : plus aucun processus de la campagne en vie, aucun fichier `CAMPAGNE_V4.json` écrit, donc aucun résultat produit ni lu ; seule la ligne de pré-enregistrement des 68 cellules existe (13 h 12), suivie d'une ligne `CAMPAGNE_INTERROMPUE`. Je ne la relance pas de moi-même (les collecteurs passent avant). Commande à rejouer telle quelle, sur demande : `tools/python/python.exe -X utf8 tools/facteurs_marche.py --campagne --vague 4 --tirages 200`, puis `--rapport --vague 4`.

**28/11, 16 h 20 — reprise sur demande de Florent (« recherche encore davantage de edge »).** Mémoire vérifiée (6,4 Go libres) ; vague 4 relancée à l'identique. Recherche complémentaire (Tavily, TinyFish) sur le signal trouvé :

| Source | Ce qu'elle dit | Conséquence pour nous |
|---|---|---|
| Emerald, « Intraday lottery demands in cryptocurrency market » (2025), 100 cryptos les plus liquides | Une forte hausse récente (MAX) annonce un rendement plus FAIBLE ensuite | Même signe que notre vague 3 |
| Springer (2021) et ScienceDirect « MAX momentum » (2014-2020), univers large de petites cryptos | Signe INVERSE : les fortes hausses continuent | Le signe dépend de l'univers et de l'époque : notre résultat vaut pour les 50 perps les plus liquides d'Hyperliquid en 2023-2026, pas au-delà |
| Dashyan, SSRN 7353678 (2026), « A real edge that loses » | Un portefeuille de perps penché vers le court hérite d'un bêta court : il gagne quand le marché baisse, pas par talent | C'est exactement le piège signalé sur notre portefeuille long calmes / court volatils ; d'où les cellules équilibrées en bêta |
| Dashyan, SSRN 7345542 (2026) | Le seul volet dont le gain net survit hors échantillon est le portage neutre au marché | Cohérent avec notre portage couvert (7 à 8 % par an sur les gros coins, mesure du 26/11) |
| Castellanos Macias, SSRN 7085378 (2026), 18 familles pré-enregistrées, perps 2018-2026 | Résultat nul pour un opérateur de détail aux frais taker | Même conclusion que nos vagues 1 et 2 |

**HLP, d'après deux sources tierces (Hydromancer et CoinGecko, 2026) — à rapprocher de notre mesure « dépôt HLP : seul positif ».** Pas de frais ni de part du leader ; blocage de 4 jours après chaque dépôt ; rendement annualisé affiché à un instant donné : 18,5 % (chiffre glissant, pas une promesse). Le gain est très irrégulier : deux événements (krach du 10/10/2025, environ +10 % pour les déposants ; liquidation du 31/01/2026, +5,8 %) font environ 41 % du gain de toute la vie du vault ; des semaines entières ne rapportent rien. Deux tentatives de manipulation en 2025 (26/03 et 12/11) ont été absorbées ; le PnL cumulé n'est jamais passé sous zéro. L'encours a baissé de plus de moitié entre 09/2025 et 06/2026. Non vérifié par nous : ces chiffres viennent des sources, pas du coffre.

**28/11, 16 h 22 — vague 5 déclarée avant la lecture de la vague 4, puis les deux fusionnées en UN calcul.**
- *Vague 5 (`PROTOCOLE_GELE_V5.json`, 72 cellules).* Score composite « calme et fort » = rang(−volatilité 30 j) + rang(proximité du plus haut 60 j) : deux informations de nature différente que la vague 3 fait ressortir (IC très négatif pour la volatilité ; IC positif, t = 3,3, non retenu seul, pour la proximité du plus haut). 4 cellules : rotation 1 j et 7 j, portefeuille standard et équilibré en bêta. Déclaration écrite dans `REGISTRE.ndjson` à 16 h 20, avant tout résultat de la vague 4 ; elle vient en revanche APRÈS la lecture des vagues 1 à 3, et c'est dit dans le registre.
- *Un seul calcul.* La vague 5 contient les 68 cellules de la vague 4. J'ai donc arrêté moi-même la vague 4 relancée à 16 h 19 (aucun fichier écrit, aucun résultat lu ; ligne `CAMPAGNE_REMPLACEE`) et lancé la vague 5 seule : une exposition mémoire au lieu de deux, et un juge plus sévère (72 essais au lieu de 68).
- *Maladresse d'outillage, sans conséquence.* Ma commande d'arrêt cherchait les processus dont la ligne de commande contenait le nom de l'outil ; le texte de la commande elle-même le contenait, donc elle s'est arrêtée elle-même (code 15) après avoir fait son travail. Vérifié ensuite : plus aucun processus de la vague 4, registre correctement écrit.
- Mémoire de la machine pendant ces opérations : 6,4 puis 4,1 Go libres ; le calcul occupe environ 250 Mo.

### 28/11, 16 h 28 — vague 5 (72 cellules) : le signal prédictif ne devient pas une stratégie prouvée

La commande d'arrière-plan a été signalée « arrêtée faute de mémoire » par le système à 16 h 27, mais le calcul avait fini une seconde avant : `CAMPAGNE_V5.json` et `ELU_V5.json` sont écrits (écriture atomique, 16 h 27 min 34 s), la ligne `CAMPAGNE` est au registre, et plus aucun processus ne tourne. Les résultats sont donc complets. Rien n'a été relancé.

| Stratégie (signal prédictif de la vague 3) | Rotation | Brut | Coût | Funding | Net bps/jour | Sharpe annualisé | TRAIN | VALIDATION | p placebo |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Volatilité 30 j, équilibré en bêta | 7 j | +8,6 | −1,0 | −2,1 | +5,5 | 0,69 | +3,1 | +10,3 | 0,92 |
| Plus forte hausse 30 j, à tampon | 7 j | +7,3 | −0,7 | −0,7 | +5,9 | 0,60 | −2,7 | +23,1 | 0,96 |
| Plus forte hausse 30 j, équilibré en bêta | 7 j | +7,2 | −1,2 | −2,0 | +4,0 | 0,50 | 0,0 | +11,8 | 0,99 |
| Volatilité 30 j, à tampon | 7 j | +5,8 | −0,5 | −0,9 | +4,4 | 0,41 | −4,9 | +23,0 | 1,00 |
| Composite « calme et fort » | 7 j | +5,8 | −1,2 | −1,0 | +3,6 | 0,30 | −2,4 | +15,5 | 1,00 |
| Composite, équilibré en bêta | 7 j | +3,6 | −1,1 | −1,9 | +0,6 | 0,07 | −3,5 | +8,6 | 1,00 |

- **Verdict : MORE_DATA, 0 candidat sur 72.** Le meilleur du hasard vaut 0,059 de Sharpe par jour en médiane (1,13 annualisé) et 0,118 au 95e centile ; aucune stratégie n'en approche. L'élu reste « surprise de volume, 1 j » (p placebo 0,67). **Le hors-échantillon reste fermé et intact.**
- **Ce que l'équilibrage en bêta apporte :** la stratégie « volatilité, 7 j » devient positive sur les DEUX périodes (+3,1 puis +10,3 bps/jour) au lieu de perdre en TRAIN. C'est cohérent avec le signal, mais c'est petit : environ +5,5 bps par jour, soit 15 à 20 USDC par an sur 100 USDC, avec un Sharpe de 0,7.
- **Pourquoi un signal aussi net (t de −6 à −8) donne si peu :** l'IC mesure un classement sur 50 coins ; le portefeuille n'en tient que 10, à 10 USDC chacun, et paie 27 bps l'aller-retour. Le bruit de 10 positions (environ 1,7 % par jour) noie un avantage de 5 à 8 bps par jour. Avec ce capital et ces coûts, l'information existe mais n'est pas prouvable comme gain en 3 ans.
- Bilan des cinq vagues : 72 stratégies de portefeuille et 28 tests de prédictibilité pré-enregistrés ; 1 information établie (les coins volatils / qui viennent de flamber sous-performent) ; 0 stratégie rentable prouvée ; 1 regard hors échantillon toujours disponible.


### 28/11, 18 h 52 UTC — checkpoint local Codex, reprise du laboratoire Copy-Vault

- Dépôt de travail vérifié : `C:\Users\flo\Desktop\Projet invest`, branche `main`, HEAD local `15528214cd6e85fdf32d4c2eb9656114de385ac6`. Aucun commit ni push effectué. Collecteurs et campagnes existants laissés intacts.
- Évaluateur Copy-Vault : résultats `BLOCKED` séparés des résultats mesurés négatifs `REJECT`; contrôle strict des identités de données (`dataset_fingerprint`, cutoff UTC) avant chargement, y compris en cas de cache. Le rapport local observé reste vide (0 trade/fill/metaorder causal), ancien et sans identité compatible : aucun PnL ni verdict économique ne peut en être tiré.
- Registre runtime vérifié antérieurement par son checkpoint/chaînage : 15 280 événements, dont 7 640 préenregistrements et 7 640 résultats pour `copy_vault_decouverte`. Ce sous-registre ne prouve pas l’exhaustivité de toutes les recherches Copy-Vault; `family_trial_count` reste déclaratif et la tâche AD104 est `NOT_STARTED`. Aucun compte statistique exhaustif n’est revendiqué.
- Raccordement tournoi → replay (Q003) toujours `NOT_STARTED`: aucun appelant de production ni ExperimentSpec correspondant n’a été trouvé; aucune chaîne E2E économique n’a été exécutée. La donnée disponible ne permet pas de débloquer ce point sans inventer ou promouvoir des observations.
- Validation disponible : 122 tests ciblés du tournoi/runner/planner/matrice et 51 tests campagnes/données passent; 4 tests de matrice passent après mise à jour; Ruff ciblé passe; diff check ciblé passe. Aucune suite complète ni CI GitHub n’est revendiquée.
- Matrice : 120 chantiers principaux (19 implémentés/vérifiés, 20 existants vérifiés, 76 non commencés, 5 bloqués par données); 105 tâches additionnelles (87 implémentées/vérifiées, 4 existantes vérifiées, 3 non commencées, 1 échouée et 10 bloquées par données/environnement). L’échec AD064 et les blocages liés aux fichiers partagés restent à traiter après stabilisation et réconciliation.
- Prochaine action : reprendre par une tâche indépendante non bloquée, examiner ses références et usages avant toute modification; AD104 nécessite de définir une preuve de couverture globale des recherches avant de fournir un décompte utilisable par le contrôle de multiplicité.


### 28/11, 19 h 04 UTC — comptes de lignes vs échantillon économique

- Défaut reproduit en TDD : les branches `BLOCKED` sur identité/feature/ledger annonçaient `sample_count=0`; après erreur de finalisation PAPER, des trades déjà sélectionnés étaient ainsi présentés comme un échantillon nul. Le résumé convertissait aussi `entry_capacity_usd` absente en `capacity=0.0`. Les six tests de régression échouaient avant correction.
- Correctif : `sample_count=null` si le replay n’a pas abouti; colonnes distinctes `train_row_count` et `feature_row_count`. Un nombre nul est conservé seulement quand le replay se termine effectivement sans trade finançable. La capacité agrégée reste null si au moins une mesure est absente, non finie ou négative. Contrat ajouté à la spec canonique et tâche AD106 créée dans la matrice.
- Vérification : six tests ciblés passent; suites ciblées tournoi/runner/planner/matrice/scope = 125 passed; campagnes/plan de collecte/wiring = 51 passed; test matrice après correction des totaux/références = 4 passed; Ruff ciblé = All checks passed; diff check ciblé = exit 0. Une première validation matrice a échoué sur le compteur `NOT_STARTED` et une chaîne de tests mal formée; les deux erreurs de documentation ont été corrigées puis revérifiées.
- État mission : matrice 120 tâches principales (19 IMPLEMENTED_AND_VERIFIED, 20 VERIFIED_EXISTING, 76 NOT_STARTED, 5 BLOCKED_BY_DATA) et 106 supplémentaires (88 implémentées/vérifiées, 4 existantes vérifiées, 3 non commencées, 1 échouée, 10 bloquées données/environnement). Aucun test économique de marché ajouté. Rapport Copy-Vault observé toujours vide/incompatible; PnL reste non mesurable. Q003 (intégration réelle) et AD104 (multiplicité exhaustive) restent ouverts.
- Aucun commit/push, aucun changement de données, aucun arrêt/redémarrage de collecteurs; HEAD reste `15528214cd6e85fdf32d4c2eb9656114de385ac6`. CI GitHub non vérifiée.
- Prochaine action : continuer sur un défaut indépendant non bloqué, après vérification de son appelant réel; ne pas déclarer l’intégration, la validation OOS/forward ou le verdict économique tant que les preuves correspondantes sont absentes.


### 28/11, 19 h 08 UTC — cloisonnement des phases du tournoi TRAIN

- Défaut reproduit : le runner acceptait un `ExperimentSpec` de phase `oos`, `forward` ou `certification` pour `tools.copy_vault_discovery_evaluator:evaluate`, alors que ce module ne sélectionne que les lignes TRAIN. Avant le garde, les quatre phases testées atteignaient le chargeur de rapport; quatre tests adversariaux échouaient.
- Correction : l’évaluateur exige exactement `context.phase=train_search` et bloque avant I/O pour phase absente ou différente. Le runner reconnaît cet évaluateur TRAIN-only et rejette le spec incompatible avant la configuration CPU et avant toute création d’artefact. Contrat ajouté en place dans la spec canonique et matrice (AD107).
- Vérification : 5 cas adversariaux de phase passent; le test du runner confirme le refus de `forward` sans configuration CPU ni écriture. Suite ciblée tournoi/runner/planner/matrice/scope : 131 passed; Ruff ciblé : All checks passed; diff check ciblé : exit 0.
- Limite : le tournoi reste sans appelant statique/runtime et le rapport local observé reste vide; ce correctif protège le contrat de phase, mais ne valide ni replay OOS, ni forward, ni PnL. Q003, AD104 et les blocages données restent ouverts.
- HEAD local toujours `15528214cd6e85fdf32d4c2eb9656114de385ac6`; aucun commit/push ou changement de données; collecteurs intacts; CI distante non vérifiée.


### 28/11, 19 h 13 UTC — admission des lignes avant les caractéristiques causales

- Défaut reproduit sur 7 variantes : ligne brute sans signal timestamp, leader, coin/direction valides ou segment walk-forward reconnu atteignait `_enrich`. Les valeurs de repli zéro/chaîne vide pouvaient donc participer à consensus, rotation ou historique d’un autre trade.
- Correctif : `_load_rows` vérifie les identités causales avant toute construction de caractéristique et refuse la ligne/rapport en `RAW_REPORT_CAUSAL_ROW_INVALID`. `evaluate` expose ce cas comme `BLOCKED`, sans sample ni PnL; les tests d’intégration confirment l’absence d’appel à l’enrichisseur. Les anciennes fixtures légitimes ont été complétées avec leurs champs d’identité obligatoires. Règle normative ajoutée à la spec; tâche AD108 inscrite dans la matrice.
- Vérification finale : 139 tests passent dans les suites ciblées évaluateur/runner/planner/matrice/scope; Ruff ciblé passe; `git diff --check` ciblé passe. La première exécution complète a fait ressortir 4 fixtures historiques qui n’exprimaient pas le nouveau contrat; elles ont été corrigées, puis toute la suite a été relancée avec succès.
- Limite : le contrôle logiciel ne certifie pas que les sources réelles ont une couverture complète. Le rapport runtime précédemment inspecté reste vide/incompatible; aucun PnL réel, replay/OOS/forward ou champion n’est validé. Q003/AD104 restent ouverts.
- Aucun changement de données, collecteur, commit ou push. HEAD local `15528214cd6e85fdf32d4c2eb9656114de385ac6`; CI GitHub non vérifiée.

### 28/11, 19 h 20 UTC — cohérence des lignes TRAIN avec le replay canonique

- Défaut reproduit en test adversarial : une ligne horodatée avant `train_start_ms` mais portant `walk_forward_segment=train` était acceptée par `_load_rows`; le test échouait avant correction.
- Correction : si le rapport contient des trades TRAIN, le chargeur exige `walk_forward.bounds.train_start_ms` et `train_end_ms` entiers, positifs et ordonnés, puis vérifie chaque `signal_ts_ms` dans l’intervalle inclusif. Bornes absentes/invalides ou ligne hors fenêtre -> `BLOCKED`, sans échantillon ni PnL. Contrat ajouté à la spec et AD109 inscrite à la matrice.
- Vérification : évaluateur dédié 63 passed; suites évaluateur/runner/planner/matrice/scope 141 passed; suites campagnes/plan de collecte/wiring 51 passed; Ruff ciblé `All checks passed`; `git diff --check` ciblé exit 0. Le test adversarial prouve qu’il échouait avant le garde.
- Limite : validation logicielle sur rapport synthétique seulement. Elle ne certifie pas la provenance cryptographique ni l’admission SAFE des données; le rapport runtime observé précédemment reste vide/non mesurable, aucun PnL/OOS/forward/champion n’est démontré. Q003 et AD104 restent ouverts.
- HEAD local inchangé `15528214cd6e85fdf32d4c2eb9656114de385ac6`; aucun commit/push, aucune modification de données, aucun arrêt/redémarrage de collecteurs; CI GitHub non vérifiée.

### 28/11, 19 h 29 UTC — multiplicité Bonferroni strictement conservatrice

- Défaut reproduit : `summarize_train_rows` coercissait le nombre d’essais, ramenait 0/négatif à 1 et clampait l’alpha corrigé à `1e-12`. Le test `10^16` essais recevait ainsi un seuil 200 000 fois trop grand; des quotients flottants pouvaient également arrondir l’alpha vers le haut. Les 19 cas adversariaux échouaient avant correction.
- Correction : nombre d’essais exact `int > 0`; `family_alpha` numérique fini dans `(0, 0.5)`; division Decimal vers le bas puis conversion flottante conservatrice, aucun plancher qui relève l’alpha; erreur fermée en cas de sous-débordement; quantile certifié étendu à `z=40`, avec vérification de queue. La spec décrit ce contrat; AD110 ajoutée à la matrice.
- Vérification : `tests/test_train_statistics.py` 52 passed; suite combinée statistiques/Copy-Vault v4/vNext/Cross-Venue historique/Deflated Sharpe 101 passed. Le majorant de queue est comparé à l’alpha réellement utilisé.
- Limite : preuve mathématique et logicielle sur les calculateurs/tests, pas une validation de stratégie de marché. Les modules Cross-Venue ont été testés comme consommateurs techniques; aucune famille désactivée n’a été exécutée ni réactivée.
- HEAD toujours `15528214cd6e85fdf32d4c2eb9656114de385ac6`; aucun commit/push ou changement de données; collecteurs actifs et laissés en marche; CI GitHub non vérifiée.



## Reprise 2026-11-28 — inventaire DATA_INDEX et benchmark du profiler

- HEAD local vérifié: 15528214cd6e85fdf32d4c2eb9656114de385ac6 sur main; aucun commit ni push.
- catalog/DATA_INDEX.json SHA-256 95edfd41755d9d55f4ade5a976b7571764b86b0df4e0f2f42a9157dfc78ba60d: les 222 partitions sont présentes sous catalog/data-index-parts/, total déclaré/présent 1 855 263 378 octets; le lecteur canonique a reconstruit 1 853 164 lignes sans erreur.
- Familles et statuts: 1 792 577 SAFE, 45 535 PARTIAL, 15 052 REJECT; comptes exactement égaux à DATA_QUALITY_REGISTRY.json, lié au même SHA. Copy-Vault SAFE logique: 15 456 (fills 5, L2 14 642, positions 100, sélection 100, snapshots 609).
- REPLAY_COMPATIBILITY_REASONS.json est lié au même index, mais sa couverture globale d’identités uniques est false et global_unique_trades est null; aucune preuve économique globale n’est autorisée. Le reçu local SAFE du 28 octobre est intègre mais explicitement lié à un ancien SHA/HEAD et ne prouve pas la matérialisation physique courante.
- Correction d’une erreur d’inspection: les chemins des partitions sont relatifs à catalog/, non à la racine du dépôt; aucune partition n’était manquante.
- catalog/COLLECTION_METRICS.json est modifié en parallèle par Claude; son diff observé pointe vers le SHA index bc1c682f…, différent de l’index vérifié. Aucun régénérateur ni correctif n’a été lancé sur ce fichier. Reprendre cette réconciliation après stabilisation du diff concurrent.
- Benchmark du profiler sur 200 000 lignes, 3 répétitions: ancienne méthode 2.103969 s médian, candidat heap 2.232306 s (+6.1 %), sorties identiques. Candidat rejeté, implémentation initiale restaurée. Test d’ordre stable conservé; deux alertes Ruff préexistantes corrigées. Ciblés: 24 passed; suite index/metrics/replay: 45 passed, 3 skipped; Ruff OK; diff-check OK.
- Collecteurs et fichiers de données non touchés. CI, replay économique réel et proof-of-PnL non exécutés. Matrice mise à jour avec AD111–AD113; Q021 vérifié, Q022 bloqué par l’absence d’une réconciliation physique actuelle liée au SHA courant.


## Reprise 2026-11-28 — HEAD GitHub et collecteurs

- GitHub compare_commits confirme que le main distant c2d6b3eb776291e321ab34404f6810335d19f9e0 descend du HEAD local 15528214cd6e85fdf32d4c2eb9656114de385ac6: 178 commits distants supplémentaires, 0 commit local manquant au remote. La comparaison locale de graphes a dépassé 30 s; aucune autre analyse git lourde n’a été relancée.
- HEAD local/branche restent 15528214…/main. Le worktree est modifié et contient du travail concurrent; aucune synchronisation, réécriture d’historique, commit ou publication n’a été faite.
- Au relevé GitHub: checks resilience, advance et generate queued pour c2d6b3e; copy-vault-market-lanes in_progress sur d3d5fd3; backfill-replay-compatibility avait failure sur e573137. Ces runs ne sont pas des validations du diff local. Aucun run n’a été relancé ni annulé.
- Deux processus git.exe préexistants ont été observés (démarrés le 24/11); ils n’ont pas été touchés. Matrice complétée par AD114, BLOCKED_BY_ENVIRONMENT en attendant la stabilisation du travail concurrent et une intégration non destructive.

### 29/11, 13 h 00 — POUSSÉ sur GitHub (demande de Florent : « pousse tout »)

- Moteur habituel (`tools/alina_git_code_sync.py`), statut `SYNCHRONIZED`, code 0, 555,6 s. Commit `5fbebcb82388` « chore(repository): update synchronization safeguards (224 paths) », posé au-dessus des points de reprise de campagne que GitHub avait reçus entre-temps (`976c02f5b8de`). Vérifié à part : `git rev-parse HEAD` = `git ls-remote origin main` = `5fbebcb823884d7bdf69c575e161775359607d2f`. Poussée sans force.
- Parti : tout le code en attente depuis `15528214` — moteur de découverte (dont les corrections de causalité de Codex, juges v7 et v8), recherche « facteurs de marché » (5 fichiers neufs), chantier en cours de Codex, feuille de route. Les données (`runtime/`, shards) ne voyagent pas.
- Contrôles avant la poussée : aucun fichier sensible, aucune clé ni phrase secrète, aucun drapeau d'exécution réelle dans les ajouts ; le seul changement de réglage ramène le levier de simulation par défaut de 5 à celui du contrat PAPER (1).
- **Deux tests rouges sont partis avec, tous deux dans le chantier de Codex** (dit à Florent) :
  1. `tests/test_decouverte_copyvault_outil.py::test_campagne_et_suivi_ecrivent_registre_memoire_et_recommandation` : au tout premier passage sur un coffre, la clé de données change entre la première et la deuxième campagne ; la seconde n'est donc pas reconnue comme « rien de neuf » et rejoue une campagne (des essais comptés une fois de trop : sévère, pas dangereux).
  2. `tests/test_paper_engine_ledger_wiring.py::test_status_paper_ledger_projection_reconciles_and_flags_large_jumps` : la projection de statut (lecture seule) rend « rien » là où le test attend une valeur.
  Le reste : 183 réussis sur mes suites et celles du moteur (9 échecs de plus n'apparaissent qu'en exécution parallèle et disparaissent en exécution simple), 406 réussis sur les 12 fichiers de Codex.
- Le moteur de poussée écrit lui-même ses messages de commit : pas de ligne d'attribution ajoutée.

**29/11, 14 h 05 — compteur « 19/30 jours » de l'écran de suivi : cause établie, relance impossible aujourd'hui.** Le chiffre vient de l'étude « ouvertures » (`copy_vault_aggressive_open_drift`), qui compte un jour par journée observée en direct : 4 le 11/11, 16 le 23/11, 18 le 24/11, 19 le 25/11 (dernier calcul, 22 h 24 UTC). Elle n'a pas été relancée depuis, donc les journées du 26 au 29/11 ne sont pas comptées ; le compte à rebours, lui, avance seul. Relance tentée à 14 h 02 (6,0 Go libres au départ) : l'étude a occupé jusqu'à 8,9 Go et la machine est tombée à 1,1 Go libre ; mon garde l'a arrêtée par son numéro de processus au bout de 140 s, pour protéger les collecteurs. Aucun rapport écrit. Conclusion : cette étude ne peut pas tourner à côté des collecteurs sur cette machine tant qu'elle lit tout en mémoire ; c'est la vraie raison pour laquelle le compteur reste figé.

### 29/11, 14 h 20 — compteur de jours : écran corrigé, compte léger mesuré (23/30), étude lourde diagnostiquée

Demande de Florent : « les deux » (corriger l'écran ET alléger l'étude).

- **Écran (`tools/eta_donnees_labo.py`).** La ligne « mesurés / requis » dit maintenant de quand date le chiffre et ne laisse plus croire à un compteur vivant. Sur le vrai coffre : « 19/30 jours (63,3 %) au 25/11 ; compté depuis, le 29/11 : 23/30 (lecture légère) ». Sans lecture légère récente, elle affiche une estimation déclarée (« estimé ≈ 22/30 aujourd'hui (non recalculé) »). Le chiffre de l'étude n'est jamais réécrit. Effet au prochain lancement de l'écran.
- **Compte léger (`tools/compter_jours_observes.py`, nouveau).** Même définition que l'étude (ouverture agressive observée au plus 5 minutes après son exécution), mais un fichier de fills à la fois : 1 037 fichiers lus en 90 s, sans pression mémoire. **Résultat : 23 jours distincts, du 07/11 au 29/11** (le jour en cours est partiel) ; 24 jours pour l'ensemble des fills observés en direct. Sortie : `runtime/reports/copy_vault_quant_lab/copiabilite/JOURS_OBSERVES_EN_DIRECT.json`. Il dit où en est la collecte ; il ne remplace pas le verdict statistique de l'étude.
- **Pourquoi l'étude « ouvertures » prend 9 Go (diagnostic, non corrigé).** `load_fills` charge d'un coup les 44,6 millions de fills des 1 037 fichiers (un seul en contient 10,6 millions), à environ 113 octets par ligne, puis `pd.concat` les recopie : 5 Go de données, près de 10 Go au pic. Le filtre de dates n'enlève rien (aucun fill n'est antérieur au début des prix). Un vrai allègement demande de traiter par groupes de vaults, comme le moteur de découverte (1,6 Go au pic pour les mêmes données) ; c'est une réécriture du chemin de données de `tools/etude_copiabilite.py`, fichier du chantier en cours de Codex (son point Q113, « optimiser dynamiquement la RAM »). Non entreprise ici pour ne pas entrer en collision.
- Tests : 62 réussis (`test_eta_donnees_labo.py`, `test_compter_jours_observes.py`). Rien de cela n'est poussé.

**29/11, 14 h 35 — espace disque (question de Florent : « assez d'espace pendant 7 j 9 h ? »).** Disque C: 1 999 Go, **551 Go libres** (27,6 %). Croissance mesurée de deux façons : (1) fichiers créés par tranche de 24 h sur six jours : `runtime/data` 5,7 à 7,1 Go, `runtime/coffre_certifie` 2,2 à 8,2 Go, soit 9 à 14 Go par jour ; (2) comparaison avec l'inventaire du 26/11 : `runtime/data` 136,5 → 175,5 Go et coffre 35,1 → 54,5 Go, soit environ 19 Go par jour (cette mesure compte aussi les fichiers qui grossissent). `runtime/recovery` ne bouge pas. Besoin pour 7,4 jours : environ 140 Go à 19 Go par jour ; il en resterait 400. Observation : l'espace libre oscille de quelques Go en quelques minutes (−4 Go puis +2 Go pendant mes mesures) ; c'est du travail temporaire, pas une tendance.

### 29/11, 14 h 50 — programme « tout faire pour un PnL positif » : 30 chantiers + audit ; chantier 1 (vrais coûts) en cours

Demandes de Florent du 29/11 : audit quantitatif du labo, « fais les 5 », « rajoute toutes les tâches nécessaires », « finis tous les chantiers ». Les 30 chantiers et l'audit sont dans la liste de tâches de la session (n° 26 à 56). L'advisor n'est plus utilisé (interrompu par Florent).

**Chantier 1 — coûts mesurés.** Demi-écart médian par coin lu sur les carnets du coffre (4 851 fichiers sur 5 516, ceux déjà en cache ; `DEMI_ECARTS_MESURES.json`). Sur les 75 coins de l'univers récent des facteurs : **médiane 1,90 bps, moyenne 2,36, 90e centile 4,83, maximum 15,84** (BTC 0,08 ; ETH 0,28 ; SOL 0,07). Le protocole supposait 8 bps pour tous : le coût par côté réel est d'environ 7,5 bps au lieu de 13,5, soit 45 % de moins.
- Vague 6 déclarée dans le registre AVANT mesure : les 72 cellules rejouées avec un coût par coin (taker 4,5 + demi-écart mesuré + glissement 1), mêmes dates, même juge, placebo sur 72 cellules. Limite écrite : l'écart n'est mesuré que sur octobre-novembre 2026 et appliqué à tout l'historique ; un test à coûts doublés est exigé avant toute promotion.
- **Défaut trouvé et corrigé avant toute mesure :** le gel d'une vague recalculait les dates de découpage sur le panel du jour ; avec la bougie du 28/11, le verrou passait du 25/02 au 26/02/2026 (un jour de hors-échantillon dans la sélection). Le gel fautif est conservé sous `PROTOCOLE_GELE_V6.perime-dates-decalees.json`, l'outil reprend désormais les dates du PREMIER gel pour toute vague suivante, et un test le vérifie (`test_les_vagues_suivantes_gardent_les_dates_du_premier_gel`).
- Simulateur : option `cout_par_coin`, testée (coût uniforme identique au bit près ; coût moitié = coûts divisés par deux, brut inchangé).

### 29/11, 15 h 05 — chantier 1 terminé : avec les coûts mesurés, les gains montent mais le verdict ne change pas

Vague 6 (`PROTOCOLE_GELE_V6.json`, `CAMPAGNE_V6.json`, `RAPPORT_V6.md`) : les 72 cellules, coût par coin mesuré, 820 jours, OOS non lu.

| Stratégie | Coût avant | Coût mesuré | Net avant | Net mesuré | Sharpe annualisé | TRAIN | VALIDATION | p placebo |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Surprise de volume, long sur le haut, 1 j (élu) | −4,6 | −2,7 | +8,6 | **+10,4** | 1,14 | +11,9 | +7,4 | 0,64 |
| Rendement 14 j (momentum), 7 j | −2,5 | −1,5 | +7,5 | +8,5 | 0,79 | +10,5 | +4,4 | 0,94 |
| Volatilité 30 j, équilibré en bêta, 7 j | −1,0 | −0,6 | +5,5 | +5,9 | 0,74 | +3,5 | +10,6 | 0,96 |

- **12 stratégies sont maintenant positives sur les deux périodes** (6 avec les coûts supposés). La meilleure rapporte +10,4 bps par jour net, soit environ 38 % par an sur 100 USDC si cela durait.
- **Verdict : MORE_DATA, 0 candidat.** Le meilleur du hasard vaut 1,25 de Sharpe annualisé en médiane et 2,35 au 95e centile ; l'élu est à 1,14. Les coûts n'étaient donc pas le verrou principal : c'est le bruit de 10 positions. Le hors-échantillon reste fermé.
- Contrôle des bougies (chantier 23 a) sur la même période : aucun trou, aucune bougie à volume nul dans l'univers, aucun rendement journalier au-delà de +100 % ou −50 % ; trois journées au-delà de 60 % (ADA 02/03/2025, SNX 12/10/2025, BERA 11/02/2026), plausibles. Aucune bougie de coin retiré : le biais du survivant reste entier et non chiffré.
- Chantier 22 : ordre minimum de 10 $ confirmé par la documentation officielle.
- Audit écrit : `docs/audit/AUDIT_LABO_QUANT_2026-11-29.md` (8 constats mesurés, les 30 chantiers et leur état).
- Nouveau : `tools/suivi_quotidien_labo.py` (passage quotidien léger : compte des jours + suivi PAPER des stratégies gelées), testé pour le report quand la mémoire manque ; pas encore exécuté en vrai.

**Suite décidée (chantier 10 b) :** juger chaque signal sur un portefeuille LARGE (tous les coins éligibles, pondérés par leur rang), où le bruit est bien plus faible, pour savoir si l'avantage existe vraiment ; le portefeuille de 10 positions en est un tirage plus bruité. À déclarer dans le registre avant mesure.

**29/11, 15 h 20 — chantier 10 b : vague 7, portefeuille LARGE (en calcul).** Déclarée dans le registre avant mesure : 58 cellules (14 signaux × 2 sens × rotation 1 j ou 7 j, plus le composite « calme et fort »), tous les coins éligibles pondérés par leur rang centré (somme nulle, exposition brute 1), coûts mesurés par coin, mêmes dates gelées. Portée écrite : ce portefeuille demande environ 500 USDC (50 positions de 10) ; il dit si l'avantage existe à l'échelle du signal, le portefeuille de 10 positions en est la version exécutable à 100 USDC, plus bruitée. Simulateur : option `large`, testée (même information, bruit inférieur de plus de 30 %, neutre en dollars, comptabilité exacte). Défaut attrapé par les tests avant toute mesure : une variable locale du tampon portait le même nom que la nouvelle option et la basculait en cours de simulation ; renommée.

### 29/11, 15 h 30 — vague 7 (portefeuille large) : le meilleur résultat à ce jour, pas encore une preuve

`PROTOCOLE_GELE_V7.json`, `CAMPAGNE_V7.json`, `RAPPORT_V7.md` ; 58 cellules, coûts mesurés, 820 jours, OOS non lu.

| Stratégie (portefeuille large) | Brut | Coût | Net bps/jour | Sharpe annualisé | TRAIN | VALIDATION | p placebo |
|---|---:|---:|---:|---:|---:|---:|---:|
| Surprise de volume, long sur le haut, 1 j | +9,3 | −1,8 | **+7,6** | **1,52** | +6,9 | +9,1 | 0,21 |
| Rendement 14 j (momentum), 7 j (élu par la règle) | +8,9 | −1,1 | +7,4 | 1,18 | +9,5 | +3,1 | 0,45 |
| Surprise de volume, 7 j | +6,2 | −1,0 | +5,2 | 1,01 | +4,4 | +6,8 | 0,66 |

- **Ce qui progresse :** la surprise de volume passe d'un Sharpe de 1,14 (10 positions) à 1,52 (portefeuille large), stable entre TRAIN (+6,9) et VALIDATION (+9,1) ; la probabilité que le meilleur de 58 tirages au hasard fasse aussi bien tombe de 0,64 à 0,21. Le PBO de la rotation journalière descend à 0,17.
- **Ce qui manque :** il faut p ≤ 0,05 (Sharpe ≈ 1,9 annualisé) pour ouvrir le hors-échantillon. Verdict : MORE_DATA, 0 candidat. OOS toujours fermé.
- **Constat :** les signaux de volatilité et de forte hausse, pourtant les plus prédictifs (t = −8), ne ressortent pas ici : le portefeuille large au rang reste exposé au marché (les coins volatils ont un bêta élevé).
- **Suite (vague 8, à déclarer avant mesure) :** pour ces deux signaux, portefeuille large NEUTRE au marché ET en dollars (poids projetés hors de l'espace engendré par le vecteur unité et les bêtas connus à la date), rotation 1 j et 7 j ; placebo sur l'ensemble des 62 cellules (les 58 de la vague 7 + 4).

### 29/11, 15 h 45 — vague 8 (large, neutre au marché) : gain régulier mais petit ; point d'étape des chantiers

`PROTOCOLE_GELE_V8.json`, `CAMPAGNE_V8.json`, `RAPPORT_V8.md` ; 62 cellules, OOS non lu.

| Stratégie (large, neutre au marché et en dollars) | Net bps/jour | Sharpe annualisé | TRAIN | VALIDATION | p placebo |
|---|---:|---:|---:|---:|---:|
| Volatilité 30 j, long sur les calmes, 7 j | +4,1 | 0,75 | +3,6 | +5,0 | 0,90 |
| Plus forte hausse 30 j, 7 j | +3,1 | 0,64 | +2,3 | +4,6 | 0,96 |

- Le signal le plus prédictif en classement (t = −8) ne rapporte que 3 à 4 bps par jour une fois neutralisé : son effet porte sur le rang (la plupart des jours les coins volatils font moins bien), pas sur la moyenne (leurs rares envolées compensent). C'est une information vraie mais peu monnayable seule ; elle reste utile comme filtre (chantier 3).
- Meilleure piste inchangée : surprise de volume, portefeuille large, 1 j : +7,6 bps/jour, Sharpe 1,52, p placebo 0,21.
- Verdict : MORE_DATA, 0 candidat sur 62. OOS fermé et intact.

**État des chantiers à 15 h 45.** Faits : audit, 1 (coûts mesurés), 22 (règles Hyperliquid), 23 a (bougies propres), 10 b (portefeuille large, vagues 7 et 8). En cours : 26 (panier de stratégies, avec un placebo de la PROCÉDURE entière). Ensuite, dans l'ordre : 18 (combinaison par IC glissant), 17 (régime), 24 (échelle 4 h), 21 puis 2 et 11 à 14 (signaux des données inutilisées), 20 (passage quotidien à exécuter en vrai), 5 (allègement de l'étude lourde), 4 (portage couvert et prix au comptant), 3, 6, 7, 8, 9, 15, 16, 19, 25, 27, 28, 29, 30. La liste complète et son état sont dans `docs/audit/AUDIT_LABO_QUANT_2026-11-29.md`.

### 29/11, 16 h 00 — chantier 26 (panier de stratégies) : pas mieux que le hasard ; décision sur le verrou pour les données de 2026

**Panier (`PANIER_V8.json`).** Règle déclarée avant mesure : moyenne équipondérée des cellules de la vague 8 positives en TRAIN et en VALIDATION. 11 cellules retenues (momentum 14 j, surprise de volume, proximité du plus haut, résidu 7 j, volatilité et forte hausse neutres). Net **+4,3 bps/jour**, TRAIN +3,7, VALIDATION +5,6, Sharpe 1,26 annualisé. Placebo de la procédure entière (200 tirages : mêmes 62 simulations, même règle de choix) : un panier formé sur du hasard atteint 1,02 de Sharpe en médiane et 1,69 au 95e centile ; **p = 0,31**. Le panier ne franchit donc pas la barre, et il fait moins bien que sa meilleure composante (surprise de volume seule : 1,52) parce qu'il dilue. Enseignement utile : choisir « ce qui a gagné sur les deux périodes » fabrique à lui seul un Sharpe de 1 ; aucun résultat de ce niveau ne doit être pris pour une preuve.

**Bilan des bougies journalières après 8 vagues et un panier (une centaine de stratégies pré-enregistrées).** Meilleur résultat : surprise de volume en portefeuille large, +7,6 bps/jour net, Sharpe 1,52, p placebo 0,21. Rien ne passe p ≤ 0,05. Continuer à fouiller ces mêmes 820 jours n'apporterait plus d'information : la suite doit venir de données NOUVELLES.

**Chantier 21 — décision sur le verrou (prise par moi, à contester si Florent n'est pas d'accord).** Les données inutilisées (flux d'ordres, intérêt ouvert, liquidations propres, positions) ne commencent qu'en 2026, à l'intérieur du hors-échantillon des facteurs (26/02 → 27/11/2026). Aucune stratégie n'ayant gagné le droit de l'ouvrir, je le scinde, par écrit et avant toute mesure :
- **26/02/2026 → 27/08/2026 : fenêtre d'EXPLORATION** pour les signaux tirés des données nouvelles uniquement ;
- **28/08/2026 → 27/11/2026 : hors-échantillon COMMUN, toujours fermé**, pour tout le monde (facteurs journaliers compris : si l'un d'eux gagne un jour le regard, il portera sur ces trois mois) ;
- la preuve finale reste le suivi PAPER des jours à venir.

### 29/11, 16 h 20 — chantiers 11, 12, 13, 14 : les données nouvelles n'apportent pas de signal journalier

**Ce que ces familles contiennent vraiment (mesuré dans l'index du coffre).** Flux d'ordres (`trades_marche`) et positions des leaders : données propres pour l'ensemble des coins seulement depuis novembre 2026 (trois semaines) ; l'historique externe du flux ne couvre que 3 coins. Liquidations et intérêt ouvert : historique externe IronFlow d'avril à octobre 2026 sur 230 à 390 coins.

**Chantiers 11 et 12 — liquidations, intérêt ouvert, prime (`tools/facteurs_marche_nouveaux.py`, `facteurs_marche_flux.py`, 3 tests).** Fenêtre d'exploration 09/04 → 27/08/2026 (141 jours), 7 signaux × horizons 1 j et 7 j, IC de rang, placebo du maximum (200 tirages : le plus grand |t| du hasard vaut 1,58 en médiane, 2,99 au 95e centile).
- **Aucun signal prédictif.** Le plus fort : liquidations nettes sur 3 jours → rendement à 7 jours, t = +1,17, p placebo 0,98, signe différent sur les deux moitiés. Variation d'intérêt ouvert, prime, liquidations totales : |t| < 1.
- Premier passage rejoué : les 8 cellules d'intérêt ouvert étaient vides (le fichier externe nomme ses champs autrement) ; lecteur corrigé, test ajouté, correction inscrite au registre avant le second passage.
- Non testé ici : l'effet « funding extrême négatif → hausse à 24 h » de la littérature, qui demande des données horaires.

**Chantiers 13 et 14 — bloqués par les données, pas par le code.** Trois semaines de flux d'ordres et de positions ne permettent aucun test ; il faut laisser la collecte courir (au moins trois à six mois). Rien à faire d'autre qu'attendre.

**Où cela nous laisse.** Sur les bougies journalières comme sur les données nouvelles, une seule piste tient debout sans être prouvée : la surprise de volume (portefeuille large, Sharpe 1,52, p placebo 0,21). Les autres familles testées n'ajoutent rien.

**Rectificatif d'horodatage (heure lue à l'horloge : 15:38 le 29/11).** Les entrées ci-dessus datées « 15 h 05 », « 15 h 20 », « 15 h 30 », « 15 h 45 », « 16 h 00 » et « 16 h 20 » portent des heures que j'ai estimées au lieu de les lire : elles ont en réalité été écrites entre 14 h 55 et 15 h 35 environ. L'ordre des événements et les chiffres sont exacts ; seules ces heures sont fausses. Les horodatages du registre (`REGISTRE.ndjson`) sont, eux, pris à l'horloge.

### 29/11, 15:38 — chantier 20 : le passage quotidien léger tourne pour de bon

`tools/suivi_quotidien_labo.py` exécuté en vrai : 98 secondes, sans pression sur la mémoire. Il a recompté les journées observées en direct (**23**, 1 041 fichiers lus) et écrit le suivi PAPER des 62 cellules de la vague 8 (`SUIVI_V8.json`) : gel du 29/11, dernière bougie du 28/11, donc 0 jour de suivi pour l'instant ; les jours s'ajouteront à chaque passage après une nouvelle bougie certifiée. Il n'ouvre jamais le hors-échantillon et se reporte de lui-même si la mémoire libre passe sous 2 Go. À lancer une fois par jour : `tools\python\python.exe -X utf8 tools\suivi_quotidien_labo.py`.

### 29/11, 15:42 — chantier 25 : le suivi de tendance bat « détenir », sans dépasser le hasard ; point d'étape

**Suivi de tendance directionnel (`tools/facteurs_marche_tendance.py`, `TENDANCE.json`).** Six cellules déclarées avant mesure, 831 jours, coûts mesurés, OOS non lu. Simulateur générique `simuler_poids` vérifié identique au simulateur principal sur les mêmes poids.

| Règle (10 coins les plus liquides, rotation 7 j) | Net bps/jour | Sharpe annualisé | TRAIN | VALIDATION | Excès sur « détenir » | p placebo |
|---|---:|---:|---:|---:|---:|---:|
| Détenir les 10 coins (référence) | +1,1 | 0,05 | +12,9 | −23,0 | — | — |
| Tendance 60 j, long/court | +8,5 | 0,49 | +13,4 | −1,5 | +7,4 | 0,32 |
| Tendance 90 j, long/court | +6,7 | 0,39 | +5,1 | +10,2 | +5,7 | 0,40 |
| Tendance 60 j, long seulement | +5,0 | 0,33 | +14,1 | −12,2 | +6,0 | 0,42 |

- La tendance protège en marché baissier (VALIDATION : −1,5 contre −23,0 pour « détenir ») et fait mieux que détenir de 5 à 7 bps par jour, mais son Sharpe reste sous 0,5 : le meilleur d'un décalage au hasard atteint 1,03 au 95e centile. Verdict : MORE_DATA.

**Point d'étape des 30 chantiers (15:42).**
- **Faits (14) :** audit ; 1 coûts mesurés ; 2, 11, 12 données nouvelles testables (aucun signal) ; 10 portefeuille large ; 20 passage quotidien ; 21 plan de validation ; 22 règles Hyperliquid ; 23 a bougies ; 25 tendance ; 26 panier ; 13 et 14 constatés bloqués par les données.
- **Meilleure piste, non prouvée :** surprise de volume en portefeuille large : +7,6 bps/jour net, Sharpe 1,52, p placebo 0,21. Tout le reste est au niveau du hasard.
- **Restent :** 3 filtre de la copie et 7 décroissance de l'avantage (dépendent du moteur de copie, en réécriture par Codex et à 0 preuve) ; 4 portage couvert (collecte des prix au comptant à écrire, puis Certificateur) ; 5 allègement de l'étude lourde (fichier de Codex) ; 6 ordres passifs ; 8 puissance dans les rapports ; 9 comptage des essais ; 15 sélection des vaults et HLP ; 16 listings et déblocages ; 17 régime ; 18 combinaison ; 19 gestion du risque ; 24 échelle 4 heures ; 27 hors-échantillon (aucun élu ne l'a gagné) ; 28 intégration au lanceur du labo ; 29 Codex ; 30 poussée.

### 29/11/2026 — Certificateur manuel, visibilité SAFE et état de collecte

- **État de départ/final de ce checkpoint :** branche `main`, HEAD `5fbebcb823884d7bdf69c575e161775359607d2f`; aucun commit ni push.
- **Certificateur :** retrait de `coffre-certificateur` du registre/supervision périodique ; `CERTIFIER_EN_CONTINU.cmd` reste un alias manuel d'une seule passe. L'import externe laisse les rubans en transit et n'appelle ni le scellement ni une purge. L'ancien CLI `tools/optimise.py` ne déclenche plus de synchronisation/certification/collecte. Le contrôle qualité ne déduit désormais une passe manuelle que des journaux `certif_*.log`, jamais de l'ancien journal de boucle.
- **Vérification de non-régression :** `tools/python/python.exe -m pytest -q tests/test_collecteurs_exploitation.py tests/test_certification_en_continu.py tests/test_coffre_donnees_externes.py tests/test_optimise.py` — 84 passed, 1 skipped. Une invocation via `pytest` non présente dans PATH a échoué avant lancement ; l'interpréteur embarqué a exécuté la suite avec succès. `git diff --check` ciblé est propre.
- **Collecte observée :** bail `lease-a87ef991a45a8b66`, `PAPER=True`, `REAL=False`; reçu 19/19 PID vivants; un watcher Python actif. Deux consoles CMD de superviseur sont visibles, laissées intactes car leur rôle exact et leur éventuel chevauchement ne justifient pas une interruption pendant la collecte.
- **Mesure de qualité actuelle :** watchdog `ACTIVE`, aucun collecteur manquant; protocole causal `OK`, mais preuve causale `GAPS_REPORTED`, 1 221 observations invalides/rejetées (1 nouvelle depuis le démarrage du compteur), reçu de couverture `UNMEASURABLE / GAPS_PRESENT`. Ne pas présenter la collecte comme certifiée sans trous.
- **Certificateur local :** la dernière passe journalisée s'est terminée avec code 0. Le rapport couvre 51 984 fichiers locaux à 99,9846 %; 8 fichiers BBO sont `A_PROUVER` après rotation. Les fichiers existent toujours; aucune donnée n'a été supprimée. La preuve doit être renouvelée par une passe manuelle, sans certification automatique.
- **SAFE cloud :** dernier catalogue observé : 1 853 164 lignes, 1 792 577 entrées SAFE (142 923 240 926 octets logiques), 21 400 assets externes, 18 familles; sous-ensemble Copy-Vault : 15 456 shards. Le reçu AlinaSync de restauration/décompression est ancien par rapport au catalogue actif : le labo refuse correctement l'admission (`NOT_CERTIFIED`). Les comparaisons catalogue/reçu ne constituent pas un nouveau re-hash physique.
- **Limite volontaire :** aucun AlinaSync complet ni préflight SHA massif n'a été lancé pendant que les 19 collecteurs écrivent. Le préflight exact peut imposer plus de 82 minutes de lecture disque; le lancer maintenant ajouterait une forte charge et mélangerait les instantanés. Ne pas fabriquer ni éditer les reçus.
- **Étape de reprise sûre :** après arrêt/drain normal de la campagne par son opérateur, exécuter le flux officiel `ALINA_SYNC_COMPLETE.cmd` pour réconcilier le catalogue actif, vérifier les hashes, restaurer/décompresser les SAFE disponibles selon son périmètre, puis relancer manuellement le Certificateur local et vérifier les reçus/consommateurs du labo. Jusque-là, les données cloud présentes au catalogue ne sont pas toutes garanties physiquement restaurées/localement admissibles.
- **Portée :** ce checkpoint ferme les corrections ciblées Certificateur/coffre ; la mission quantitative globale, la validation OOS/forward et la preuve de PnL restent ouvertes (`MORE_DATA`/`UNMEASURABLE`).
### 29/11, 15:57 — chantier 27 (tests de résistance) sur la meilleure piste ; chantier 8 (puissance affichée)

**Surprise de volume, portefeuille large, rotation 1 j (`tools/facteurs_marche_stress.py`, `STRESS_volume_surprise_haut_1j_V8.json`).** Période 17/11/2023 → 25/02/2026, hors-échantillon non lu.

| Hypothèse | Net bps/jour | Sharpe annualisé | Perte maximale |
|---|---:|---:|---:|
| Référence (coûts mesurés, exécution le lendemain) | +7,6 | 1,52 | 8,8 % |
| Coûts doublés | +5,9 | 1,16 | 11,4 % |
| Coûts triplés | +4,1 | 0,81 | 13,9 % |
| Exécution deux jours après le signal | +5,0 | 0,99 | 13,1 % |

| Sous-période | Net bps/jour | Sharpe annualisé |
|---|---:|---:|
| 17/11/2023 → 11/06/2024 | +9,2 | 1,47 |
| 12/06/2024 → 05/01/2025 | +2,4 | 0,47 |
| 06/01/2025 → 01/08/2025 | +12,3 | 2,66 |
| 02/08/2025 → 25/02/2026 | +6,8 | 1,67 |

- **Positive sur les quatre sous-périodes**, et encore positive avec des coûts triplés ou un jour de retard supplémentaire : ce n'est pas un artefact de coûts ni de vitesse.
- Monte-Carlo sur un an (2 000 tirages par blocs de 10 jours, sur les jours déjà vus) : gain médian +28,7 %, 5e centile +1,7 %, 4 % d'années perdantes, perte maximale médiane 10,4 % (19,3 % au 95e centile).
- **Limites à garder en tête :** ces chiffres sont tirés de la période de sélection (ils ne remplacent pas un hors-échantillon) ; ils valent pour le portefeuille large (≈ 500 USDC), la version à 10 positions est plus bruitée (Sharpe 1,14) ; le test placebo donne toujours p = 0,21. Le regard hors échantillon n'est pas gagné ; la preuve viendra du suivi PAPER quotidien, qui a démarré ce jour.

### 29/11, 15:58 — chantiers 17, 18, 19 : régime, combinaison, gestion du risque (`tools/facteurs_marche_variantes.py`, `VARIANTES.json`)

Cinq cellules déclarées avant mesure, portefeuille large, coûts mesurés, mêmes dates. Barre du meilleur hasard (vague 8, 95e centile) : Sharpe annualisé 1,96.

| Variante de la surprise de volume | Net bps/jour | Sharpe annualisé | TRAIN | VALIDATION |
|---|---:|---:|---:|---:|
| Référence | +7,6 | 1,52 | +6,9 | +9,1 |
| **Exposition réduite quand le bruit dépasse 0,5 % par jour** | +5,2 | **1,85** | +4,5 | +6,7 |
| Tenue seulement si BTC a monté sur 60 jours | +5,4 | 1,31 | +3,8 | +8,7 |
| Tenue seulement si BTC a baissé sur 60 jours | +1,1 | 0,37 | +1,8 | −0,4 |
| Combinaison des 14 signaux pondérés par leur IC, 1 j | −1,0 | −0,15 | −9,4 | +12,9 |
| Combinaison, 7 j | +0,6 | 0,09 | −6,9 | +12,9 |

- **Gestion du risque (chantier 19) : seul vrai progrès.** Réduire l'exposition dans les périodes bruyantes fait passer le Sharpe de 1,52 à 1,85, positif sur les deux périodes. Il manque encore 0,11 pour atteindre la barre : aucun placebo complet n'a donc été lancé.
- **Régime (chantier 17) :** l'avantage vient surtout des phases où BTC monte ; mais couper la stratégie le reste du temps fait baisser le Sharpe. Pas retenu.
- **Combinaison (chantier 18) :** échec, comme la ridge : les pondérations apprises sur les 180 derniers jours ne tiennent pas (négatif en TRAIN). Les signaux de ce marché ne se combinent pas de façon stable.

### 29/11, 16:03 — chantier 15 : la règle de sélection des vaults, c'est surtout HLP (`tools/regle_selection_vaults.py`, `REGLE_SELECTION_VAULTS.json`)

Règle externe (étude Botsfolio) rejouée telle quelle, un seul essai déclaré avant mesure : un an d'historique, pire chute sous 30 %, six derniers mois positifs. Courbes `vault_portfolio` du coffre (1 121 vaults avec courbe, dont 510 fermés : le biais du survivant est limité), marche avant mois par mois, rendement de Dietz (un dépôt n'est pas un gain), part du leader de 10 % retirée. Aucune lecture du futur : la valeur à une borne est toujours le dernier point connu avant elle.

| Dépôt égal dans… | Mois | Net moyen par mois | Mois gagnants |
|---|---:|---:|---:|
| **Les vaults qui passent la règle** | 30 | **+0,99 %** | 23/30 |
| Tous les vaults d'au moins un an | 31 | −1,55 % | 35 % |
| Tous les vaults | 31 | −5,27 % | 26 % |
| **HLP seul** | 31 | **+1,28 %** | 28/31 |
| La règle sans HLP | 19 | +0,83 % | 53 % |

- La règle gagne (t = 2,11 ; test des signes p = 0,003), **mais elle retient HLP 29 mois sur 31, avec 3 vaults en médiane** : l'essentiel du résultat est HLP. Sans HLP, il reste +0,83 % par mois sur 19 mois, t = 0,91 : pas distinguable du hasard.
- **HLP seul : +1,28 % par mois sur 31 mois (≈ 16 % par an), t = 3,65.** C'est le résultat le plus solide de tout le labo, et il confirme la mesure précédente (+230 bps sur 28 jours). Limites : une seule série, relue après coup ; un accident de HLP (mars 2025) est dans la série mais un pire reste possible ; retrait bloqué 4 jours.
- Sensibilité : 4 mois suivants sont inconnus pour des vaults retenus (courbe arrêtée). Comptés à −50 %, la règle tombe à +0,23 % par mois ; à −100 %, à −0,56 %. L'avantage hors HLP ne résiste donc pas au pire cas.
- Écart règle − « vaults d'un an » : +2,59 points par mois, intervalle [−3,9 ; +7,7], p = 0,19.
- **Suivi PAPER lancé :** les 29 vaults ouverts qui passent la règle aujourd'hui sont figés dans `SELECTION_VAULTS_GELEE.json` (écrit une seule fois, un second gel est refusé). Le passage quotidien mesure désormais ce qu'un dépôt égal aurait rapporté depuis le gel (`SUIVI_SELECTION_VAULTS.json`).
- Verdict : **PROMISING pour le dépôt HLP, MORE_DATA pour la règle hors HLP.** Rien n'est promu.

### 29/11, 16:10 — chantier 9 : nombre d'essais effectif (`--essais`, `ESSAIS_EFFECTIFS_V6.json`, `_V8.json`)

| Vague | Cellules déclarées | Essais indépendants équivalents | Sharpe annualisé attendu du meilleur hasard (brut → effectif) | Placebo du maximum : médiane / 95e centile |
|---|---:|---:|---:|---:|
| 6 (10 positions) | 72 | 27 | 1,82 → 1,53 | 1,25 / 2,34 |
| 8 (portefeuille large) | 62 | 21 | 1,63 → 1,33 | 1,13 / 1,96 |

- Les cellules se recoupent (sens opposés, deux rythmes du même signal) : 62 cellules ne valent que 21 essais indépendants (méthode de Li et Ji sur les corrélations). La barre théorique baisse d'autant, mais **le juge reste le placebo du maximum**, qui tient déjà compte de ces liens : 1,96 au 95e centile.
- Lecture : avec 21 essais sur 761 jours, le meilleur hasard atteint en moyenne un Sharpe de 1,33. La surprise de volume (1,52 ; 1,85 à exposition réduite) est au-dessus de cette moyenne, en dessous du 95e centile. C'est exactement la zone « prometteur, non prouvé ».
- Côté moteur de copie (8 647 cellules, fichiers de Codex) : même calcul à faire, non fait ici (chantier 29).

### 29/11, 16:12 — chantier 16 : les nouveaux listings baissent après leur lancement (`tools/facteurs_marche_listings.py`, `LISTINGS.json`)

Étude d'événement déclarée avant mesure, jamais regardée auparavant (les autres stratégies exigent 90 jours d'historique). Règle : vendre le coin à la clôture de son deuxième jour, acheter autant de BTC, tenir 7 ou 30 jours ; coûts des deux jambes et funding portés ; période 17/11/2023 → 25/02/2026, hors-échantillon non lu. 93 perps listés dans la période, 59 retenus (volume du deuxième jour ≥ 1 M USD).

| Tenue | Événements | Net moyen par événement | Médiane | Gagnants | Pire | Intervalle à 95 % | p |
|---|---:|---:|---:|---:|---:|---:|---:|
| **7 jours** | 59 | **+9,3 %** | +17,3 % | 71 % | −63,9 % | [+0,9 ; +17,7] | 0,028 |
| 30 jours | 58 | +10,3 % | +29,3 % | 81 % | −358 % | [−8,5 ; +26,7] | 0,25 |

- **À 7 jours l'effet est gros et positif sur les deux moitiés de la période (+5,8 % puis +12,7 %)**, mais p = 0,028 pour un seuil déclaré de 0,025 (deux horizons testés). Je m'en tiens à la règle écrite : **prometteur, non prouvé**, pas de regard hors échantillon.
- Le risque est asymétrique : une vente à découvert peut perdre plus que sa mise (−358 % sur un événement à 30 jours). La tenue de 30 jours n'est pas défendable ; celle de 7 jours demanderait un arrêt de perte, non testé.
- Le funding coûte au vendeur (−0,45 % en moyenne sur 7 jours) : il est compté.
- Biais connu, dans le sens prudent : les coins retirés depuis sont absents du coffre, et un coin retiré a le plus souvent chuté.
- Environ 2 événements par mois : à 10 USDC par jambe, l'ordre de grandeur serait +2 USDC par mois si l'effet tient.
- **Suivi PAPER lancé** (`LISTINGS_GEL.json`, écrit une fois ; `SUIVI_LISTINGS.json`) : seuls les coins dont la première bougie est postérieure au 29/11 compteront. Branché dans le passage quotidien.
- Déblocages de tokens : non fait, il faut un calendrier externe (à décider avec Florent).

### 29/11, 16:18 — chantier 6 : l'exécution en ordres passifs coûte presque moitié moins (`tools/execution_passive.py`, `EXECUTION_PASSIVE.json`)

Mesure déclarée avant calcul, sur les meilleurs prix enregistrés en direct (`micro_bbo` : 24 coins, 28 heures, environ 16 000 décisions, achat et vente). Règle de service prudente : l'ordre posé n'est servi que si le prix traverse son niveau ; sinon on rattrape au prix du marché à l'horizon.

| Délai accordé à l'ordre passif | Ordres servis | Coût agressif immédiat | Coût « passif puis rattrapage » | Économie par côté |
|---|---:|---:|---:|---:|
| 1 minute | 73 % | 5,5 bps | 3,4 bps | 2,1 bps (± 0,05) |
| 5 minutes | 88 % | 5,5 bps | 3,0 bps | 2,5 bps (± 0,08) |
| 1 heure | 97 % | 5,5 bps | 2,9 bps | 2,6 bps (± 0,13) |

- Servi, l'ordre coûte 0,5 bps (frais 1,5 moins le demi-écart gagné). Non servi, il coûte cher (11 à 74 bps : le prix a filé), mais c'est rare : au total le passif gagne sur les 24 coins à 1 et 5 minutes.
- Ce résultat ne contredit pas « l'exécution passive est réfutée » du labo de copie : là-bas il fallait entrer vite derrière un leader. Ici la stratégie est quotidienne et n'est pas pressée.
- Effet sur la meilleure piste (scénario, pas un nouveau test) : surprise de volume, portefeuille large, +7,6 → +8,2 bps par jour, Sharpe 1,52 → 1,63 ; en 10 positions, +10,4 → +11,3 bps, Sharpe 1,14 → 1,24. Gain réel mais modeste : cette stratégie tourne peu.
- Limite : une seule journée d'enregistrement et des coins liquides. À refaire quand plusieurs semaines seront au coffre.

### 29/11, 16:20 — chantiers 24 et 7 mesurés ; ARRÊT sur limite d'usage (reprise à faire)

**Chantier 24, échelle 4 heures (`tools/facteurs_marche_4h.py`, `ECHELLE_4H.json`).** 24 cellules déclarées, bougies 4 h du 02/11/2024 au 25/02/2026, OOS non lu. Meilleure : surprise de volume, rotation quotidienne : +8,6 bps/jour net, Sharpe 1,83, TRAIN +10,5 / VALIDATION +5,8, **placebo p = 0,059 avec 100 tirages** (seuil 0,05). Toutes les rotations à chaque barre perdent (les coûts mangent tout). Un placebo à 500 tirages, déclaré au registre, tournait en arrière-plan à l'arrêt : il réécrit `ECHELLE_4H.json` (la version à 100 tirages est gardée dans `ECHELLE_4H_100_tirages.json`). **À LIRE À LA REPRISE**, résultat retenu quel qu'il soit.

**Chantier 7, décroissance de l'avantage du leader (`tools/decroissance_avantage_leader.py`, `DECROISSANCE_AVANTAGE_LEADER.json`).** 253 677 décisions sur 35 jours, entrée du copieur à la première clôture de 5 min après l'instant connu. Après l'entrée, le gain dans le sens du leader est nul à tous les horizons : +1,1 bps à 5 min (t 1,2), +0,9 à 15 min, +1,0 à 30 min, −0,9 à 60 min, −1,5 à 4 h, pour un coût aller-retour médian de 12,4 bps. Les ouvertures seules sont même négatives à 60 min (−22,9 bps, t −2,8). Aucun horizon court ne rend la copie rentable. ⚠ La colonne « mouvement avant l'entrée » donne des valeurs absurdes (centaines de bps) : le prix d'entrée du leader lu dans la table n'est pas comparable tel quel ; cette colonne est À NE PAS UTILISER tant que ce n'est pas compris. **→ Compris le 30/11 :** l'étude divisait un instant (ms) par un prix ; corrigé, voir la section du 30/11 « moteur ».

**Restent à faire :** 3 (filtre de la copie), 4 (portage couvert et collecte des prix au comptant), 5 (alléger l'étude lourde), 28 (intégration au lanceur, recensement), 29 (Codex : 2 tests rouges, marqueur de clôture), 30 (pousser sur « pousse »). Suite complète des tests non rejouée après les derniers ajouts (tests unitaires de chaque outil : verts).

### 29/11, 16:35 — chantier 24, placebo à 500 tirages LU : première cellule CANDIDATE du labo

Résultat retenu comme annoncé au registre : surprise de volume (long les coins au volume inhabituel, rotation quotidienne sur bougies 4 h, portefeuille large) : +8,6 bps/jour net, Sharpe 1,83, TRAIN +10,5 / VALIDATION +5,8, **p placebo = 0,026 (13 tirages sur 500 font mieux)** ; meilleur hasard : médiane 0,65, 95e centile 1,65. Elle remplit la règle déclarée (p ≤ 0,05 et positive sur les deux périodes) : **CANDIDATE**, pas prouvée.

- Réserves : le seuil ne corrige pas les autres familles testées le même jour (journalier, tendance, listings, vaults) ; la série 4 h partage son histoire de prix avec les essais journaliers (p = 0,21 en journalier) ; une seule période de 16 mois.
- **Le hors-échantillon commun (28/08 → 27/11/2026) n'a PAS été ouvert.** C'est un regard unique et irréversible : à décider par Florent, et l'étape `--oos` actuelle ne sait lire que les vagues journalières (à adapter à la grille 4 h avant).
- Rien n'est promu ni branché au moteur.

### 29/11, 17:48 — reprise ; suivi de la candidate 4 h gelé ; chantier 3 : le filtre par la volatilité ne sauve pas la copie

**Candidate 4 heures.** Gelée une fois dans `ECHELLE_4H_GEL.json` (surprise de volume, rotation quotidienne, p placebo 0,026 à 500 tirages). Son suivi PAPER (`SUIVI_ECHELLE_4H.json`, barres postérieures au gel uniquement) est branché dans le passage quotidien. Hors-échantillon commun toujours fermé : sur trois mois, un Sharpe de 1,8 ne donnerait qu'un t attendu de 0,9, soit environ une chance sur quatre de passer le seuil même si l'avantage est réel. Recommandation : ne pas le brûler maintenant, laisser le suivi PAPER accumuler.

**Chantier 3 (`tools/filtre_copie_volatilite.py`, `FILTRE_COPIE_VOLATILITE.json`).** Table de décisions du moteur de copie (lecture seule, moteur non modifié), 123 539 décisions dans l'univers, 96 à 109 jours. « Aligné » = achat d'un coin calme ou vente d'un coin agité (rang de la veille).

| Signal | Décisions | Horizon | Net aligné | Net opposé | Écart (t) |
|---|---|---:|---:|---:|---:|
| Volatilité 30 j | toutes | 4 h | −5,9 bps | −10,8 | +4,9 (0,8) |
| Volatilité 30 j | toutes | 48 h | +8,4 | −22,9 | +31,3 (1,0) |
| Volatilité 30 j | ouvertures et renforts | 24 h | +5,0 | +8,7 | −3,7 (−0,2) |
| Plus forte hausse 30 j | toutes | 12 h | −3,8 | −17,6 | +13,9 (1,2) |
| Plus forte hausse 30 j | ouvertures et renforts | 12 h | +11,0 | −3,9 | +14,9 (1,2) |

- Sur les 16 comparaisons, aucun écart ne dépasse t = 1,23 (il fallait 2,7) et aucun net « aligné » n'est significativement positif (t ≤ 1,2). Le sens est celui attendu sur « toutes les décisions », mais le bruit de la copie (écart-type journalier de plusieurs dizaines de bps) le noie. Verdict : **NO_EDGE prouvable à ce jour** ; à remesurer quand la table couvrira plus de jours observés en direct. Le moteur de Codex n'est pas touché.
- Exception au verrou déclarée au registre : les rangs de volatilité ont été calculés après le 25/02/2026 (la copie n'a de données qu'à ces dates), sans aucun rendement de portefeuille de facteurs.

### 29/11, 17:59 — chantier 5 (étude lourde) et chantier 4 (portage couvert, prix au comptant)

**Chantier 5 — l'étude « ouvertures » ne peut plus tourner sur ce PC ; lecture légère en place.**
- Mesuré sur les caches (lecture légère) : **44,6 M de fills observés en 34 jours** (26/10 → 29/11, 1 041 shards, 1,3 M par jour), tous dans la fenêtre de prix, 94 octets par ligne en format compact, soit 4,2 Go avant toute copie. `prepare_fills` en fait trois copies transitoires. Le pic était de 18 Go à 25 M de lignes le 25/11 : à 44,6 M il dépasse la mémoire de la machine (31,9 Go), collecteurs arrêtés ou non. Filtrer par date n'y change rien.
- Lecture légère de la même hypothèse (`tools/decroissance_avantage_leader.py`, < 1 Go, table du moteur) : 2 880 ouvertures agressives observées en direct sur 20 jours ; net après coûts −14 bps à 4 h (t −1,1), −14 à 12 h, −78 à 24 h, +21 à 48 h (t 0,5). Aucun avantage.
- Non fait, volontairement : la réécriture de l'étude canonique par groupes de vaults. Elle touche trois modules partagés (`prepare_fills`, regroupement des comptes jumeaux, étude d'événements) dont le résultat doit rester identique, et l'équivalence ne peut plus se vérifier contre l'étude complète. À faire avec Codex sur ses caches par shard (chantier 29).

**Chantier 4 — collecte des prix au comptant et suivi PAPER du portage couvert.**
- `tools/collecter_spot_ctx.py` : lecture seule d'un endpoint public (`spotMetaAndAssetCtxs`), un relevé par minute, paires ≥ 100 000 USD par jour (18 aujourd'hui), un fichier par jour sous `runtime/research_lab/data/spot_ctx/` (flux de recherche, hors coffre certifié). Testé sans réseau, puis une vraie passe : 18 paires. **Il n'est pas lancé en boucle** (c'est Florent qui lance) : `tools\python\python.exe -X utf8 tools\collecter_spot_ctx.py`. Pour l'ajouter au lanceur des collecteurs, 3 lignes à poser après le bloc ASSET-CTX **quand les collecteurs sont arrêtés** (modifier un .cmd en cours d'exécution le casse) : `if exist "%CV_ROOT%tools\collecter_spot_ctx.py" ( start "ALINA-SPOT-CTX" /B "%CV_ROOT%tools\_run_spot_ctx.cmd" )`.
- `tools/portage_couvert_suivi.py` : règle déclarée au registre puis gelée une fois (`PORTAGE_COUVERT_GEL.json`) avec les vrais prix des deux jambes lus au même instant. Cinq coins couvrables sur Hyperliquid ; funding des 30 derniers jours : HYPE +0,97 %, ZEC +0,87 %, BTC +0,59 %, ETH +0,32 %, SOL +0,17 %. Positions PAPER : HYPE, ZEC, BTC, parts égales. Ordre de grandeur attendu : environ 5 % par an du capital avant frais (27 bps aller-retour), soit un petit revenu régulier, pas un fort gain.
- Suivi branché dans le passage quotidien (`SUIVI_PORTAGE_COUVERT.json`) : funding des jours complets postérieurs au gel + variation de l'écart contrat / comptant − frais. Premier relevé : −0,14 % du capital (les frais d'entrée et de sortie, provisionnés d'emblée).

### 29/11, 18:05 — chantiers 28 et 29 : intégration, et points à l'attention de Codex

**Chantier 28 — intégration.**
- Le passage quotidien enchaîne maintenant six étapes (jours observés, suivi des 62 cellules journalières, vaults gelés, listings, candidate 4 h, portage couvert) : 121 secondes, toutes mesurées, exécuté en vrai.
- **Il se lance tout seul** : l'écran de suivi (`ETA_COLLECTE.cmd`), quand il reste ouvert, le déclenche en arrière-plan au plus une fois par 20 heures (sans fenêtre, priorité basse, témoin écrit avant le lancement, pas de relance avant une heure). Jamais en mesure unique (`--une-fois`, `--tours`) : les tests et les autres outils ne lancent rien. Aucun nouveau lanceur à la racine (pas de classement de topologie à refaire).
- Recensement des données : le dossier des prix au comptant tombe dans la zone COLLECTE du labo, déjà connue ; le Certificateur le scellera comme les rubans de microstructure.
- Règles du dépôt vérifiées sur les fichiers ajoutés : recensement, topologie des lanceurs, fins de ligne des scripts Windows, exploitation des collecteurs, aucun ordre réel : 83 tests verts. La suite complète (≈ 31 min, à rejouer jusqu'au point fixe) reste à passer avant une poussée.

**Chantier 29 — à l'attention de Codex (constats revérifiés le 29/11 à 18:05, fichiers du moteur inchangés depuis la poussée `5fbebcb` de 12 h 53).**
1. **Deux tests rouges, toujours rouges.** `tests/test_decouverte_copyvault_outil.py::test_campagne_et_suivi_ecrivent_registre_memoire_et_recommandation` : le second passage n'affiche pas « rien de neuf » (la clé des données change entre deux campagnes sur les mêmes données). `tests/test_paper_engine_ledger_wiring.py::test_status_paper_ledger_projection_reconciles_and_flags_large_jumps` : la projection rend `None` (`TypeError: 'NoneType' object is not subscriptable`).
2. **La population de preuve reste à zéro.** Le juge v8 exige `aggregation_closed_at_ms` ; cette colonne n'est produite nulle part (5 occurrences, toutes dans `copy_vault_decouverte.py` ; aucune dans `copy_vault_decouverte_sources.py` ni dans un collecteur). La table en cache le dit : 674 404 agrégats « sans clôture observée », 0 décision « post-entrée observée en direct ». Tant que les sources n'écrivent pas ce marqueur, aucun challenger ne peut accumuler ses 30 jours.
3. **L'étude canonique « ouvertures » ne tient plus en mémoire** (44,6 M de fills, voir l'entrée du chantier 5). Proposition : la reconstruire sur les caches par shard du moteur (`dfills-v1-*.npz`), qui produisent déjà la table de décisions en 164 secondes.
4. **Nombre d'essais.** Sur les facteurs, 62 cellules ne valent que 21 essais indépendants (Li et Ji). Le même calcul sur les 8 647 cellules du moteur baisserait la barre du DSR sans rien céder à la rigueur ; `F.essais_effectifs` est réutilisable.
5. **Trois lectures faites sur la table en cache, sans toucher au moteur** : décroissance (gain nul de 5 min à 4 h après l'entrée), filtre par la volatilité (aucun écart significatif), ouvertures agressives en direct (net −14 bps à 4 h). ⚠ La colonne `entree` de la table n'est pas comparable telle quelle au prix des bougies (écarts de plusieurs centaines de bps en moyenne) : unité ou sens à vérifier.
6. La boucle légère du moteur n'est pas relancée : elle n'apporterait rien tant que le point 2 n'est pas réglé.

### 29/11, 18:09 — bilan : les 30 chantiers sont traités ; rien n'est poussé

- Lancement réel du passage quotidien en arrière-plan, tel que l'écran de suivi le fera : processus détaché, 149 secondes, six étapes mesurées, témoin écrit, relance immédiate refusée.
- 221 tests verts (tout le code de la journée + règles du dépôt), contrôle de style propre. Suite complète non rejouée : à passer jusqu'au point fixe avant une poussée.
- **État des hypothèses (PAPER, rien n'est promu) :**
  - CANDIDATE : surprise de volume sur bougies 4 h (+8,6 bps/jour net, Sharpe 1,83, p placebo 0,026). Suivi quotidien lancé ; hors-échantillon commun fermé.
  - PROMISING : dépôt HLP (+1,28 % par mois sur 31 mois, t 3,65) ; vente des nouveaux listings à 7 jours (+9,3 % par événement, p 0,028 pour un seuil de 0,025). Suivis lancés.
  - Petit revenu attendu : portage couvert HYPE / ZEC / BTC (≈ 5 % par an du capital avant frais), suivi avec les vrais prix des deux jambes.
  - NO_EDGE à ce jour : copie des leaders (de 5 min à 48 h, avec ou sans filtre de volatilité), suivi de tendance, régime, combinaison des signaux, liquidations / intérêt ouvert / prime.
- **Restent, hors de ma main :** chantier 30 (pousser : attend le « pousse » de Florent) ; les 6 points de Codex ; le lancement du collecteur des prix au comptant par Florent ; la décision d'ouvrir ou non le hors-échantillon ; les déblocages de tokens (calendrier externe).

### 29/11, 18:50 — déblocages de tokens (fin du chantier 16) : un effet visible, pas prouvé une fois la dérive de fond retirée

**Source (accord de Florent : « oui »).** Recherche Tavily + TinyFish (Exa sans crédits). DefiLlama vend l'accès groupé à ses calendriers (refus 402) mais sert un fichier public par protocole, sans clé. `tools/calendrier_deblocages.py` : 92 fichiers téléchargés une fois (133 Mo, une requête par seconde), rangés à part sous `runtime/reports/…/facteurs_marche/externe_deblocages/` avec leur `MANIFESTE.json` (source, taille, SHA-256). **Donnée externe, publiée par un tiers et relue après coup : jamais un historique d'Alina, jamais SAFE ; recherche privée, sans rediffusion.** Correspondance coin → protocole faite à la main (92 coins, noms vérifiés un par un) ; 12 732 déblocages datés pour 84 coins.

**Étude (`tools/facteurs_marche_deblocages.py`, `DEBLOCAGES.json`), règle déclarée avant mesure.** Événement = jour où les déblocages vers l'équipe et les investisseurs atteignent 0,5 % de l'offre maximale ; coin coté depuis 30 jours, volume ≥ 1 M USD ; vente du coin, achat d'autant de BTC, coûts et funding portés ; 17/11/2023 → 25/02/2026, hors-échantillon non lu.

| Fenêtre | Événements (coins) | Net moyen | Médiane | Gagnants | Test déclaré (p) | Dérive de fond des mêmes coins | Excès | Contrôle par dates au hasard (p) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 8 jours avant → la veille | 182 (28) | **+2,6 %** | +3,8 % | 65 % | 0,0015 | +0,9 % | +1,7 % | **0,11** |
| La veille → 6 jours après | 165 (28) | +1,3 % | +3,1 % | 63 % | 0,36 | +0,6 % | +0,7 % | 0,35 |

- Le test déclaré passe pour la fenêtre « avant » (p 0,0015, positif sur les deux moitiés : +3,8 % puis +1,4 %). **Mais vendre un alt contre BTC gagnait déjà en moyenne sur cette période** (+0,9 % par semaine pour ces mêmes coins à des dates au hasard). J'ai donc ajouté, en le déclarant au registre, un contrôle plus sévère : les vraies dates font-elles mieux que des dates au hasard pour les mêmes coins ? Réponse : +1,7 % d'excès, 11 % de chances que ce soit du hasard. **Pas candidate : PROMISING au mieux.**
- La même réserve vaut pour les nouveaux listings, mais l'ordre de grandeur n'est pas le même : +9,3 % en 7 jours contre une dérive de l'ordre de +1 %.
- Autres limites : dates finales (un déblocage reporté figure à sa nouvelle date), coins retirés absents, pire événement −50 % (vente à découvert).
- Erreur de méthode de ma part, sans conséquence : l'étude s'est lancée alors qu'un de ses tests venait d'échouer (l'attente du test était fausse, pas le code) ; test corrigé, résultats identiques au rejeu.

### 29/11, 19:04 — poussé sur GitHub (`b239579775a0`, puis `113fcff27742`) ; suite complète : 67 rouges, aucun dans mon code

- `POUSSER-GITHUB.cmd` : 79 chemins de code, 7 min 59, SHA local = SHA GitHub, parité vérifiée. Tout le travail de la journée est parti (facteurs, suivis PAPER, collecteur des prix au comptant, déblocages, feuille de route, audit). `runtime/` ne voyage pas (registre, gels, fichiers externes).
- Le moteur pousse tout l'arbre : le chantier en cours de Codex (certification rendue manuelle, lanceurs, recensement) est parti avec, **inachevé**.
- Suite complète juste avant : **67 échecs sur 21 663**, 47 min, collecteurs en marche. Aucun dans les fichiers de cette session (127 tests verts à part). Deux familles :
  - chantier en cours de Codex : `CERTIFIER_EN_CONTINU.cmd` appelle une cible introuvable (« Fort.cmd », chemin à espaces), `_aiguiller()` n'accepte plus l'argument que son test lui passe, le lanceur annonce un nombre de collecteurs qui ne correspond plus au registre, trois `except: pass` muets dans `recensement_donnees.py` et `archive_gzip_blocs.py` ;
  - déjà rouges sur GitHub avant cette poussée (fichiers non modifiés localement) : `DISABLED_BY_SCOPE:cross_venue_dislocation` (10 tests d'invariants économiques), garde-fous de risque du moteur PAPER (`PAPER_CAPITAL_CONTRACT_MISMATCH`, un module « dans l'entre-deux »), `notional_max doit rester dans ]0, 100.00] USD`, 14 fichiers au-dessus du plafond de 800 lignes, les 10 tests du moteur de découverte.
- Journal : `runtime/logs/tests/suite_20261129_soir.log`.

### 29/11, 19:16 — le compte PAPER principal revient au capital du contrat : 100 USD (demande de Florent)

- Constat : `runtime/data/exploratory_paper_status.json` affichait un budget de 300 USD. Le contrat (`PAPER_EQUITY_USD` dans `src/hl_observer/contrat_paper.py`) est à 100 depuis le 18/11, mais la cohorte ALPHA de `src/hl_observer/experimental/cohortes.py` avait gardé son ancien budget écrit en dur (300, positions de 60).
- Correction : ALPHA prend son budget à la source unique (`PAPER_EQUITY_USD`) et ses positions passent à 20 % du capital (20 USD, 3 au maximum, soit 60 % exposé au plus, même proportion qu'avant ; au-dessus du minimum de 10 USD d'Hyperliquid). Rien à migrer : le solde se recalcule à chaque lecture (budget + gains réalisés − marge engagée), et le compte n'a ni position ni gain.
- Test ajouté ; 30 tests de cohortes verts, 89 avec les tests voisins (les 2 rouges restants sont ceux de Codex déjà notés). Le fichier reste sous son plafond de lignes (1 403 pour 1 404).
- **Effet au prochain lancement des collecteurs** : le processus en cours garde l'ancienne valeur en mémoire et je ne le redémarre pas. Les deux petits comptes d'observation (PROBE 100 USD, RAW_PROBE 20 USD) ne sont pas touchés. Changement local, non poussé.

### 29/11, 20:20 — HORS-ÉCHANTILLON OUVERT (accord de Florent : « oui ») : la candidate 4 h n'est PAS prouvée

Règle écrite au registre avant la lecture (`AMENDEMENT_2_DU_VERROU`) : regard unique sur toutes les barres jamais lues, du 26/02/2026 au gel du 29/11/2026 (276 jours), pour la seule cellule gelée « surprise de volume, rotation quotidienne, bougies 4 h ». Résultat dans `OOS_4H.json` ; `REGARDS_OOS.ndjson` ferme désormais tout autre regard.

| Fenêtre | Jours | Net par jour | Cumul | Sharpe annualisé | p unilatéral |
|---|---:|---:|---:|---:|---:|
| **Les 9 mois entiers** | 276 | **+1,4 bps** | **+3,9 %** | 0,33 | 0,40 |
| 26/02 → 27/08 (6 premiers mois) | 183 | +7,2 bps | +13,1 % | 1,75 | 0,11 |
| 28/08 → 29/11 (3 derniers mois) | 93 | −9,8 bps | −9,1 % | −2,12 | 0,92 |

- Attendu d'après la période de sélection : +8,6 bps par jour. Obtenu : +1,4. **Verdict selon le critère déclaré : non prouvé** (moyenne positive, mais p = 0,40 pour un seuil de 0,05).
- La stratégie a tenu sa promesse pendant six mois (+13 %), puis a rendu 9 % sur les trois derniers. Sur 100 USDC, cela fait +3,9 USDC en 9 mois, soit environ +0,4 USDC par mois : très en dessous des 2 à 3 annoncés à partir de l'historique.
- Conséquences : elle n'est plus « candidate » ; son suivi PAPER quotidien continue (il ne coûte rien et dira si les trois derniers mois étaient un accident ou la fin de l'effet) ; aucune promotion. Le hors-échantillon du labo des facteurs est consommé.
- Leçon : le test placebo à p = 0,026 sur la période de sélection n'a pas protégé contre un changement de régime. Un avantage qui dépend d'une période ne se prouve que hors de cette période.

### 29/11, 20:25 — SECOND ET DERNIER REGARD hors échantillon (accord de Florent) : les listings ne sont PAS prouvés

Règle écrite au registre avant la lecture (`AMENDEMENT_3_SECOND_REGARD_LISTINGS`) : règle des listings inchangée, perps listés après le 26/02/2026, seuil divisé par deux (0,025), comparaison à la dérive du marché, au moins 10 événements. Résultat dans `OOS_LISTINGS.json`.

| Coin | Entrée | Net de l'opération | Même opération sur le marché | Excès |
|---|---|---:|---:|---:|
| CHIP | 23/04 | +33,0 % | +0,3 % | +32,7 % |
| GRAM | 03/07 | +5,1 % | +5,2 % | 0,0 % |
| CASHCAT | 12/07 | +52,0 % | +2,2 % | +49,9 % |
| PONS | 01/09 | **−75,7 %** | −9,2 % | −66,5 % |
| USELESS | 09/09 | −5,5 % | +1,5 % | −7,0 % |

- **5 événements seulement en 9 mois** (6 listings, dont 1 sans volume), pour un minimum déclaré de 10 : **non prouvé, faute d'échantillon**. Moyenne des cinq : +1,8 % ; 3 gagnants sur 5 ; une perte de 76 % efface les deux meilleurs gains.
- Deux enseignements : (1) le risque de la vente à découvert d'un coin neuf n'est pas théorique ; (2) **l'occasion elle-même s'est tarie** : 93 listings en 27 mois sur la période de sélection (3,4 par mois), 6 en 9 mois ensuite (0,7 par mois), les nouveaux marchés d'Hyperliquid sortant désormais sous des espaces de noms que le panel exclut. Même avec un avantage réel, ce serait une demi-douzaine d'opérations de 10 USDC par an.
- **Le hors-échantillon du labo des facteurs est entièrement consommé** (`REGARDS_OOS.ndjson` : 2 lignes). Plus aucun regard possible ; toute preuve future viendra des suivis PAPER en avant.

**État au soir du 29/11 : aucune stratégie n'est prouvée rentable.** Vivantes et non prouvées : dépôt HLP (+1,28 % par mois sur 31 mois d'historique), portage couvert (≈ 5 % par an), surprise de volume (+3,9 % sur 9 mois hors échantillon, en baisse sur la fin). Écartées ou sans échantillon : copie des leaders, listings, déblocages, tendance, régime, combinaisons.

### 29/11, 20:32 — 17 pistes d'avantage pour CopyVault (demande de Florent ; idées seulement, rien d'implémenté)

Point de départ mesuré : on entre 6 minutes après le leader (`t_available − t_last` = 360 s) et on paie 12,4 bps aller-retour ; après l'entrée il ne reste rien, de 5 minutes à 48 heures. Coupe exploratoire de la table du moteur (nets après coûts, 19 à 21 jours) : suivre ET contrer perdent à 4 h dans presque tous les groupes, signe que le mouvement brut est plus petit que les coûts ; contrer une ouverture à 24 h : +27 bps (passive) et +60 bps (agressive), non significatif (t ≈ 1). Recherche Tavily + TinyFish (Exa sans crédits).

**A. Entrer avant le leader ou en même temps que lui**
1. Ordres en attente : ses ordres limites sont publics avant exécution ; poser le même ordre au même prix (même prix que lui, frais passifs, aucun retard). Donnée déjà collectée (`leader_orders`).
2. TWAP annoncés : un TWAP publie dès son départ adresse, sens, taille totale et durée (source : documentation et guides Hyperliquid) ; flux connu d'avance. `metaorder_shadow_ledger` existe (1,36 M de lignes), résidu non mesuré.
3. Première tranche : entrer au premier fill (1 à 5 s) et non à la clôture de l'agrégat ; mesurer la demi-vie de l'avantage en secondes.
4. Sorties forcées : un gros retrait oblige le vault à couper 20 % de ses positions si la marge manque (règle officielle) ; vente prévisible. `vault_ledger` + positions.

**B. Mieux choisir quoi copier**
5. Taille inhabituelle pour ce leader (conviction) : les gros ordres étaient positifs à tous les horizons (+2,6 à +4,5 bps, t ≤ 1,3).
6. Leaders payés par le funding : avantage insensible au retard.
7. Réplication lente des leaders à faible rotation (une photo par jour).
8. Tri par modèle régularisé (méta-étiquetage), validation en marche avant purgée ; ne copier que le meilleur dixième.
9. Accord du carnet au moment du fill (déséquilibre de la dernière minute).

**C. Copier à l'envers**
10. Contrer les ouvertures, en entrée passive (coûts divisés par deux).
11. Contrer les perdants chroniques (64 % des portefeuilles perdent ; les 10 meilleurs du mois font −49 % ensuite).
12. Contrer la foule des déposants : afflux après un bon mois, part du leader qui baisse (l'avantage se divise par deux quand le capital suiveur atteint 10 fois celui du leader, selon une source de vulgarisation à vérifier).

**D. Le vault comme produit**
13. HLP à contre-courant de sa taille : son gain se partage entre les dépôts ; TVL passée de 269 à 184 M USD (source Datawallet), donc chaque dollar restant pèse plus.
14. HLP et le levier du marché : 41 % de son gain total vient de deux cascades de liquidations ; y être quand le marché est tendu.
15. Suivre l'inventaire de HLP par coin (public) : la maison est en face des particuliers.
16. Carte des liquidations : niveaux regroupés près du prix à partir des positions publiques.

**E. Exécution**
17. Entrée passive pour toutes les copies non pressées (économie mesurée : 2,1 à 2,6 bps par côté).

Écarté par la recherche : prédire l'effondrement d'un leader par son comportement (étude pré-enregistrée sur tout Hyperliquid, arXiv 2611.27988 : le signal n'arrive pas avant les dégâts). À retenir aussi : le rendement récent de HLP est plat (APR affiché −0,11 % le 02/11/2026) ; les +1,28 % par mois sur 31 mois viennent en grande partie de quelques journées.
Ordre proposé : 1, 2, 13, 10.

### 29/11, 20:37 — 53 pistes supplémentaires (idées 18 à 70, demande de Florent) ; tâches #63 à #115

Hypothèses à tester, aucune promesse de gain. Les 17 premières sont en cours de test (« fais tout »).
- **F. Signaux tirés de l'ensemble des leaders (18-27) :** flux net par coin et par heure ; largeur du consensus ; désaccord HLP / leaders ; retournement complet ; réduction en gain ou en perte ; première entrée sur un coin ; fermetures simultanées ; levier à l'entrée ; spécialistes par paire leader-coin ; heures et jours où chaque leader est bon.
- **G. Choisir les leaders (28-35) :** régularité ; ancienneté sans grosse chute ; gain par risque de liquidation ; gains répartis ; poids des résultats récents ; changement de style ; un leader par groupe ; comptes du classement public (hors périmètre, à valider).
- **H. Moment d'entrée et de sortie (36-43) :** retour au prix du leader ; sortie avec lui ; gain pris avant lui ; coupe au temps ; pas après un mouvement violent ; écart bas ; entrée en trois ordres passifs ; renfort seulement en gain.
- **I. Vaults comme placements (44-52) :** rotation HLP / vaults réguliers ; arrêt à −10 % ; part du leader ; profil régulier ou directionnel ; gain concentré sur un mois ; 3 mois contre 1 mois ; nouveaux marchés ; HLP par jour de semaine ; HLP après perte ou gros gain.
- **J. Marché et carnet (53-60) :** funding très négatif ; écart avec Binance et Bybit (filtre seulement) ; contre-cascade de liquidations ; intérêt ouvert contre leaders ; prime extrême ; volume inhabituel et leaders actifs ; achats sur coins calmes ; heures d'ouverture.
- **K. Portefeuille et risque (61-65) :** taille selon la force ; couverture BTC ; plafond de perte ; mélange à risque égal ; exposition réduite quand le bruit monte.
- **L. Données qui débloquent le reste (66-70) :** état des TWAP ; carnet à l'instant du fill ; tous les vaults actifs ; délai bout en bout ; tableau unique des pistes.

### 29/11, 20:46 — 50 pistes de plus (71 à 120), puis audit du labo sur l'usage des données et 50 tâches de correction

**Pistes 71 à 120 (tâches #116 à #165), après une recherche large (Tavily + TinyFish, Exa sans crédits).** Sources qui changent les priorités :
- Barone et Lillo 2026 (arXiv 2606.15715), 4,3 M d'ordres cachés et 465 000 TWAP sur Hyperliquid : les TWAP annoncés coûtent moins et laissent moins d'impact permanent, la profondeur monte en face ; un ordre caché de même sens paie plus. Conséquence : faire face aux TWAP plutôt que les suivre (71), suivre le flux caché qui les accompagne (72).
- Étude sur 40 562 comptes Hyperliquid : corrélation de rang 0,058 entre gain passé et gain du mois ; 28 % des meilleurs restent en tête, 27 % tombent tout en bas ; 3,2 % gagnent sur deux fenêtres (98, 102).
- arXiv 2611.27988 (pré-enregistré) : le comportement d'un leader ne prévient pas son effondrement (AUC 0,49) ; un simple arrêt sur la chute fait aussi bien.
- arXiv 2608.03616 : 88 % des ventes forcées d'une cascade tombent dans les 30 minutes, 63 % absorbées par HLP (76). arXiv 2603.09164 : indicateur de stress tiré du carnet (77).
- Anastasopoulos et al. 2026 (Journal of Financial Markets) : le flux d'ordres par coin explique et prédit les rendements (91) ; **le coffre a les transactions de marché depuis le 01/05/2026**, pas depuis novembre comme je l'avais écrit au chantier 13.
- Formule officielle du funding : moyenne d'échantillons pris toutes les 5 secondes sur l'heure, intérêt fixe de 0,01 % par 8 h versé aux vendeurs (80, 81). Barème des frais : 4,5 / 1,5 bps, remises de staking et de parrainage, frais doubles sur les marchés à espace de noms (113).
- Marchés d'actions d'Hyperliquid : dérive quand la bourse est fermée (86 à 89, hors périmètre CopyVault, à valider).

**Audit du labo (`docs/audit/AUDIT_LABO_DONNEES_2026-11-29.md`).** Coffre : 45,8 Go, 22 familles. Les 32,4 Go de carnets (bbo, micro_bbo, book_l2) ne servent qu'à calculer un demi-écart médian par coin. 7,4 Go ne sont lus par aucune étude (transactions de marché, carnets fins, explorateur, écarts entre places, retraits des vaults). Le moteur ne croise que des étiquettes, attend 6 minutes, juge de 4 à 48 heures, et sa population de preuve est à zéro. Neuf études au registre, dernier passage du 24 au 28/11. Le compte PAPER en direct n'a jamais traité. Douze défauts chiffrés dans le document.

**50 tâches de correction (#166 à #215).** Socle : un magasin de barres à la minute alimenté par toutes les familles, avec un test qui échoue si une famille n'alimente rien (1 à 15). Moteur : joindre carnet, flux, intérêt ouvert, liquidations, ordres en attente et position à chaque décision ; horizons courts ; entrée à la première tranche ; exécution passive ; marqueur de clôture (16 à 30). Études : passage en flux, budget mémoire, verdicts datés et recalculés, tableau unique, registre unique (31 à 38). Compte PAPER en direct : pourquoi il ne traite jamais, pistes gelées en direct, délai mesuré (39 à 42). Santé : 67 tests rouges, suite quotidienne, couverture des données (43 à 48). Intelligence : recherche automatique de signaux et classement hebdomadaire (49, 50).

### 29/11, 20:50 — 50 améliorations « si c'était mon bot » (tâches #216 à #265)

Demande de Florent : ce que je ferais si ma survie dépendait d'un PnL positif. Ordre de priorité, pas une promesse de gain.
- **A. Arrêter de perdre (1-5) :** geler la copie à 6 minutes ; ordre agressif interdit par défaut ; liste blanche de coins ; plafond de frais ; seulement des hypothèses prouvables en 30 jours.
- **B. Revenus de structure (6-12) :** part fixe en HLP ; portage BTC et ETH quand la prime n'est pas négative (intérêt fixe versé aux vendeurs) ; ordres passifs ; rotation hebdomadaire avec marge ; levier 2 au plus ; liquidité fournie sur 2 ou 3 coins ; remises chiffrées.
- **C. Ne jamais mourir (13-20) :** arrêt à −5 % sur 30 jours ; 0,5 % par position ; plafonds par coin ; rejeu quotidien des deux pires journées ; coupe-circuit de données ; moments à risque ; part bloquée dans HLP ; risque de queue.
- **D. Savoir vite (21-28) :** définition écrite du PnL positif ; règles d'arrêt avant lancement ; compte PAPER unique ; ligne quotidienne ; attribution ; contrôle contre le carnet ; compteur d'erreurs ; revue hebdomadaire.
- **E. Exécution sans se mentir (29-34) :** file d'attente, délai, arrondis, funding horaire, minimums, capital immobilisé.
- **F. Concentration (35-40) :** une question par semaine ; trois pistes ; réplication ailleurs ; contre-exemple d'abord ; mécanisme exigé ; pas de course de vitesse.
- **G. Un bot qui tourne (41-46) :** compte en direct sur la piste la plus sûre ; état rejouable ; battements de cœur ; rejeu d'une journée ; zéro rouge sur grand livre et risque ; une source par paramètre.
- **H. Garder l'avantage (47-50) :** valeur de chaque famille de données ; base des échecs ; veille mensuelle ; second regard.

Total des listes au 29/11 soir : 120 pistes (#57 à #165), 50 tâches labo (#166 à #215), 50 tâches « survie » (#216 à #265). Reprise des tests : lot A (table du moteur).

### 29/11, 20:53 — lot A : sept pistes de copie sur la table du moteur (`tools/pistes_copie_table.py`, `PISTES_COPIE_TABLE.json`)

Table du 28/11 (275 986 décisions, 111 jours), bougies 5 min (35 jours). Règle déclarée : suivi PAPER seulement si net positif et |t| ≥ 3. **Aucune piste ne passe.**

| Piste | Résultat | Lecture |
|---|---|---|
| 3. Entrer au premier fill | +5 min : −0,6 bps contre 0,0 à la clôture de l'agrégat ; +60 min : −3,3 contre −4,5 | **Le retard de 6 minutes n'est pas le problème** : même sans retard, il n'y a pas de gain brut à suivre |
| 5. Taille inhabituelle (z ≥ 2) | −6,3 bps à 4 h (t −0,6), −28 à 24 h | rien |
| 6. Position qui encaisse le funding | −5,6 bps à 24 h contre +1,5 quand elle paie | rien |
| 8. Tri par modèle, meilleur dixième | −5,7 bps à 4 h ; +39,4 à 24 h (t 1,3) | pas significatif |
| 9. Prix récent dans le sens du leader | **−15,0 bps dans l'heure (t −2,94)**, contre +4,8 quand il va contre | le prix revient après la poussée |
| 10. Contrer les ouvertures en passif | +34 à +58 bps à 24 h sur 19 jours (t ≈ 1) ; −45 sur 101 jours | incohérent, rien |
| 11. Contrer les perdants chroniques | +64,5 bps à 24 h (t 1,5, 15 jours) | pas significatif |

- **Le seul motif net** : quand un leader entre et que le prix vient de bouger dans son sens, le prix revient de 15 bps dans l'heure. Contrôle sans leader (475 020 barres) : le même calcul ne donne que −0,6 bps (−2,4 après un gros mouvement). L'effet est donc lié aux leaders, cohérent avec l'impact transitoire des ordres cachés décrit par Barone et Lillo. Il reste sous le seuil (2,94 pour 3) et ne vaut que 15 bps bruts pour 12,4 bps de coûts agressifs : à remesurer à la minute, en entrée passive, quand le magasin de barres existera. Pas de suivi PAPER selon la règle.
- Les ouvertures seules confirment : −20,5 bps à 60 minutes même en entrant au premier fill (t −2,9).
- Conclusion pour la copie directe : elle ne manque pas de vitesse, elle manque d'avantage. C'est un argument de plus pour « Survie 1 » (la geler).

### 29/11, 20:55 — lot B : pistes sur les vaults (`tools/pistes_vaults.py`, `PISTES_VAULTS.json`) ; HLP est presque plat depuis six mois

1 121 vaults, 43 mois, marche avant, part du leader retirée. Règle : |t| ≥ 3 pour mériter un suivi. **Aucune piste ne passe.**

| Piste | Groupe A | Groupe B | Écart (t) |
|---|---:|---:|---:|
| 12. Afflux de dépôts ≥ 20 % le mois d'avant | −1,3 % | −2,2 % | +0,9 (0,1) |
| 12. Retraits ≤ −20 % | −7,0 % | −5,4 % | −1,6 (−0,7) |
| 45. Plus de 10 % sous son plus haut | −7,2 % | −2,0 % | **−5,2 (−2,3)** |
| 48. Gain d'un an concentré sur un mois | −3,3 % | +0,8 % | −4,1 (−1,2) |
| 49. Meilleur tiers contre pire tiers, 3 mois | −3,6 % | −8,4 % | +4,8 (1,5) |
| 49. Meilleur tiers contre pire tiers, 1 mois | +1,2 % | −9,9 % | **+11,2 (2,1)** |

- Les flux de dépôts ne prédisent rien. Deux indications cohérentes, sous le seuil : un vault en chute continue de perdre (un arrêt à −10 % aurait évité 5 points par mois), et les perdants du mois restent perdants.
- **HLP.** Rendement contre funding moyen du marché le mois précédent : corrélation +0,57 (t 3,5, 28 mois). Contrôles : sur les variations d'un mois à l'autre, +0,14 (t 0,7) ; tendance retirée, +0,44 (t 2,5) ; règle en marche avant, +2,4 % les 6 mois « tenus » contre +1,3 % les 16 mois « hors ». C'est surtout un régime commun, pas un signal de calendrier : **non prouvé**. Rendement contre taille : −0,43 (t −3,0), −0,45 tendance retirée : HLP rapporte moins par dollar quand il est gros.
- **⚠ Correction importante : les six derniers mois connus de HLP valent +0,08, +0,03, −0,03, +0,48, +0,30 et +0,07 %, soit environ +0,15 % par mois (2 % par an).** Les « +1,28 % par mois sur 31 mois » sont vrais mais datés ; ne plus les présenter comme le rendement attendu aujourd'hui. Seul motif d'espoir mesuré : sa taille baisse (269 → 184 M USD selon une source externe), et il rapporte davantage quand il est petit.

### 29/11, 21:03 — lot C : huit pistes de plus sur la table du moteur (`tools/pistes_copie_table_2.py`) ; idée 1 déjà tranchée ; magasin de barres commencé

**Idée 1 (ordres en attente) : déjà étudiée par le labo le 24/11 et rejetée.** 96 047 ordres de 61 leaders sur 14 jours : 30 % seulement du notionnel exécuté était visible à l'avance ; un ordre jumeau n'est servi que 5,8 % du temps et rend −13,7 bps bruts à 1 h (intervalle [−44 ; +15]), +20,0 à 4 h (non significatif). Cohérent avec le lot A : le prix va contre le leader dans l'heure.

**Lot C (aucune piste ne passe |t| ≥ 3).**
- **102, combien de leaders ont un vrai avantage ?** 35 leaders ont au moins 20 jours de décisions. À suivre, après coûts : 2 dépassent t = 2 (0,8 attendu par hasard), 3 sont nettement perdants, le meilleur est à 2,4 et la moyenne des t vaut −0,73. Avant coûts la moyenne est légèrement positive (+0,39) : **le peu d'avantage brut est mangé par les frais ; aucun leader n'a d'avantage net démontrable.**
- 19, largeur du consensus : 2 ou 3 leaders ensemble, +33,7 bps à 24 h (t 1,6) ; rien de significatif.
- 23, premier trade sur un coin ; 26, spécialistes par paire ; 27, session : rien (toutes les sessions sont négatives).
- 40, après un mouvement de plus de 10 % : +47 bps à 24 h (t 1,4) contre −12 par temps calme ; non significatif.
- 41, écart bas : non testable, la table ne porte qu'un écart moyen par coin (défaut n° 1 de l'audit).
- **98, double fenêtre : −21,4 bps à 4 h (t −2,6).** Les leaders gagnants sur deux mois de suite font moins bien ensuite ; avec le lot A (gagnants chroniques : −15 et −40 bps), c'est l'inverse d'une persistance.

**Magasin de barres (tâches Labo 1 et 5) : première brique en service.** `tools/magasin_barres.py` lit chaque shard de `trades_marche` une fois (un fichier par SHA-256 sous `runtime/research_lab/magasin_barres/flux/`, zone dérivée) et garde par coin et par minute : achats, ventes, nombre, dernier prix, plus grosse transaction. 0,4 seconde par shard. C'est la première lecture de cette famille par le labo. Étude branchée dessus : `tools/flux_ordres_facteur.py` (idée 91), déclarée.

**TWAP (idées 2, 66, 71) :** les leaders suivis n'utilisent pas de TWAP (0 sur 226 019 fills récents). Le coffre voit 34 adresses en placer sur tout Hyperliquid ; `tools/collecter_twap.py` récupère leur historique public (lecture seule, une requête toutes les 10 secondes). Étude prête : `tools/twap_annonces.py`, déclarée.

### 29/11, 21:07 — TWAP annoncés (idées 2, 66, 71) : un faux positif évité ; compte PAPER unique en service

**Collecte.** `tools/collecter_twap.py` : 34 adresses lues dans `explorer_tx`, 31 760 TWAP récupérés par l'API publique (`twapHistory`), 0 refus, une requête toutes les 10 secondes. Archive : `runtime/research_lab/data/twap/twap_historique.jsonl`. Les leaders de vaults suivis, eux, n'utilisent pas de TWAP.

**Première mesure (`TWAP_ANNONCES.json`) : +43 bps dans le sens du TWAP pendant son exécution, t = 3,06 au-dessus de 50 000 USD.** Elle passait le seuil. **Elle était fausse** : je n'avais gardé que les TWAP allés jusqu'au bout et filtré sur le notionnel exécuté, deux choses qu'on ne connaît pas au départ. Un TWAP qui va au bout est souvent un TWAP dont le prix est allé dans le bon sens.

**Mesure corrigée (contrôle déclaré au registre) : tous les statuts, taille annoncée seulement, sortie à la fin prévue ou à l'arrêt observé.**

| | TWAP | Dans le sens du TWAP, pendant | Même fenêtre la veille (placebo) |
|---|---:|---:|---:|
| Annoncés ≥ 5 000 USD | 731 | +13,5 bps (t 0,8) | +0,6 bps |
| Annoncés ≥ 50 000 USD | 486 | +8,6 bps (t 1,0) | +10,8 bps |
| ≥ 50 000 USD, entrée 5 min plus tard | 486 | +3,2 bps (t 0,4) | |
| ≥ 50 000 USD, annulés en route | 363 | −2,1 bps | |

- Rien : ni à suivre (t ≤ 1, pas mieux que le placebo), ni à leur faire face (−23 à −50 bps dans la première mesure, déjà biaisée). Sans l'adresse la plus active : +3,5 bps.
- **Leçon : ne filtrer un événement que sur ce qui est connu à l'instant de la décision.** Elle rejoint celle des déblocages (comparer aux mêmes coins à d'autres dates).
- L'idée 72 (ordre caché à côté d'un TWAP) reste à tester ; elle demande de joindre ces TWAP aux fills.

**Compte PAPER unique (« Survie » 21, 23, 24 ; `tools/compte_paper_unique.py`).** Définition écrite et gelée : PnL du bot = gain net d'un compte fictif de 100 USDC réparti entre les pistes gelées (HLP 40 %, portage couvert 30 %, surprise de volume 4 h 20 %, réserve 10 %), mesuré seulement après leur gel, jugé sur 30 jours glissants. Branché dans le passage quotidien ; journal `COMPTE_PAPER_UNIQUE.ndjson`. Premier relevé : −0,04 USDC (frais du portage provisionnés), deux pistes pas encore mesurables. Attendu d'après les mesures : de l'ordre de 0,3 USDC par mois, sans garantie.

### 29/11, 21:08 — idée 91 : le flux d'ordres explique les prix mais ne les prédit pas (`tools/flux_ordres_facteur.py`, `FLUX_ORDRES.json`)

Magasin construit : 544 shards de `trades_marche`, 3,72 M de barres, 0 rejet, 470 secondes, 86 Mo. Données réellement denses sur 19 jours (les dates de mai du coffre ne portent que quelques transactions).

| Fenêtre | Lien avec le rendement de la même période | Lien avec le rendement suivant | Écart cinquième haut − bas, suivant |
|---|---:|---:|---:|
| 1 heure | IC +0,19 (t 15,3) | IC −0,020 (t −2,1) | −4,3 bps (t −1,5) |
| 4 heures | IC +0,17 (t 10,9) | IC −0,003 (t −0,2) | +9,7 bps (t 0,8) |
| 24 heures | trop peu de périodes | | |

- Comme dans l'article, le flux explique le mouvement en cours. Mais il ne dit rien de la suite : un léger retour à 1 heure (les coins les plus achetés font un peu moins bien l'heure d'après), très en dessous des coûts. **Rien d'exploitable sur 19 jours.** À remesurer au jour quand l'historique aura plusieurs mois.

### 29/11, 21:14 — lot « funding et heure » (idées 53, 80, 81, 84, 96) : une piste à contrôler (`tools/pistes_funding.py`, `PISTES_FUNDING.json`)

Données : funding horaire, bougies 1 h (226 jours, 179 coins), bougies 5 min (36 jours). Déclaré au registre avant mesure. Exploratoire.

| Piste | Résultat | Verdict |
|---|---|---|
| 53/84 — funding très négatif (≤ −2 bps/h), on ACHÈTE pour encaisser, 24 h | 579 épisodes : prix −148 bps, funding encaissé +51, **net −168 bps (t −3,3)** ; placebo une semaine plus tôt −17 (t −0,5) | L'idée de départ est FAUSSE : le coin continue de baisser. Son miroir (vendre) est à contrôler |
| 84 — funding très positif (≥ +2 bps/h), on VEND, 24 h | 292 épisodes : net +1,5 bps (t 0,0) | Rien |
| 80 — 10 minutes autour du règlement horaire | +2,1 bps avant (t 1,3), +4,0 après (t 1,9) | Sous les frais, rien |
| 96 — même heure les jours précédents | IC 0,002 (t 1,1) | Rien |
| 81 — portage seulement si le funding des 7 derniers jours ≥ l'intérêt de base | Semaine suivante : BTC 0,45 % contre 0,14 % sinon ; ETH 0,47 / 0,13 ; SOL 0,63 / 0,05 ; HYPE 0,48 / 0,20 | Le funding est persistant : la règle triple le rendement des semaines tenues. À chiffrer net des frais d'entrée et de sortie |

- **Seul chiffre au-dessus de 3 de la journée**, mais dans le mauvais sens pour l'idée : acheter un coin au funding très négatif perd. Le miroir (le vendre) donnerait environ +78 bps par épisode après funding payé et frais, t voisin de 2,5. **Pas une preuve** : il faut d'abord vérifier que ce n'est pas simplement « un coin qui chute continue de chuter », que ce n'est pas porté par 2 ou 3 coins, et le refaire sur une autre période.

### 29/11, 21:20 — contrôle du funding très négatif : NON retenu ; portage conditionnel : NON retenu

**Vendre un coin au funding très négatif (miroir de l'idée 53), `PISTES_FUNDING_CONTROLE.json`.** Contrôle et critère déclarés au registre avant la mesure.

| | Avril → novembre 2026 (bougies 1 h) | Août 2024 → avril 2026 (bougies 4 h) |
|---|---:|---:|
| Épisodes (funding ≤ −2 bps/h) | 590, 114 coins | 1 924, 161 coins |
| Net par épisode (prix − funding payé − coût mesuré) | +61 bps (prix +134, funding −51) | −45 bps (prix +24, funding −49) |
| t par jour | 2,3 | −1,6 |
| Excès sur les témoins à chute égale | +154 bps par jour (t 2,95) | −44 bps par jour (t −1,3) |
| Mois positifs | 6 sur 8 | 8 sur 21 |
| Pire épisode / 1 épisode sur 20 | −107 % / −11,5 % | −128 % / −15 % |

- Ce n'est pas un simple « ce qui chute continue de chuter » (l'excès reste après comparaison aux témoins), ni l'effet de cinq coins (t 2,6 sans eux).
- **Mais l'effet n'existe pas sur les 20 mois précédents** (signe inverse). Vérification de méthode : la même grille 4 h appliquée à 2026 redonne +118 bps (t 2,3) ; c'est donc bien la période qui change, pas la méthode.
- Et le risque est celui d'un vendeur : la médiane gagne (+54 à +110 bps), quelques épisodes perdent plus de 100 %. Sur 100 USDC, un seul suffit.
- **Critère déclaré non rempli (t < 3 et pas de réplication) → pas de suivi PAPER.** L'idée 53 d'origine (acheter pour encaisser le funding) est réfutée : −168 bps.

**Portage conditionnel (idée 81), `PORTAGE_CONDITIONNEL.json`.** Ne tenir le portage que les semaines qui suivent un funding supérieur à l'intérêt de base.

| Coin | Toujours tenu (net, par an, sur le notionnel) | Conditionnel (net passif) | 26 dernières semaines : toujours / conditionnel |
|---|---:|---:|---:|
| BTC | 14,4 % | 9,6 % | 7,9 % / 0,5 % |
| ETH | 13,5 % | 8,9 % | 7,0 % / 0,8 % |
| SOL | 13,9 % | 11,8 % | 4,6 % / 0,1 % |
| HYPE | 18,8 % | 13,7 % | 10,6 % / 2,2 % |

- La règle concentre le gain (23 à 32 % par an pendant les semaines tenues) mais **rapporte moins au total** : les semaines écartées paient encore un peu, et chaque entrée-sortie coûte. **On garde le portage tenu en continu.** Sur le capital (deux jambes), diviser par deux : 3,5 à 5 % par an au rythme récent.

### 29/11, 21:25 — troisième lot sur la table des décisions (idées 18, 21, 22, 24, 32, 37, 43, 59, 62, 90) : rien (`tools/pistes_copie_table_3.py`, `PISTES_COPIE_TABLE_3.json`)

Dix tests déclarés avant mesure, 275 986 décisions, 111 jours. Rien de postérieur à une décision ne sert à la trier. Net après coûts, t calculé sur les jours.

| Idée | Mesure | Verdict |
|---|---|---|
| 18 — dans le sens du flux des leaders de l'heure précédente | −4 bps à 4 h (t −0,2), +55 à 24 h (t 1,5) | Rien |
| 21 — retournement complet d'un leader | 7 cas | Pas mesurable |
| 22 — réduction d'une position en gain | suivre −30 bps (t −3,9), contrer +4 (t 0,5) | Le prix ne baisse pas après une prise de gain, mais rien à gagner |
| 24 — réductions par 3 leaders ou plus dans l'heure | suivre −24 (t −1,0), contrer 0 | Rien |
| 32 — note récente du leader (demi-vie 7 jours) | bien notés −4 bps (t −1,2), mal notés −15 | Rien |
| 37 — sortir en même temps que le leader | 536 positions : −45 bps (t −0,9) contre −50 en sortie fixe à 4 h | Rien |
| 43 — renfort d'une position en gain | −21 bps (t −2,6) ; en perte −5 | Rien |
| 59 — achats ou ventes, coin calme ou agité | de −17 à +2 bps, \|t\| < 2 | Rien |
| 62 — copie couverte par du BTC | brut +0,5 bps ; net −23 (t −12) | La couverture ajoute un coût, pas d'avantage |
| 90 — marchés cotés depuis moins de 60 jours | −28 bps à 4 h, +223 à 24 h (t 1,25) | Trop bruité, rien |

- Constat inchangé : **aucun tri des décisions des leaders ne fait apparaître un avantage après coûts** (trois lots, 26 tests).
- Attention à une ligne trompeuse du fichier : « tenue < 4 h : +38 bps ». La durée de tenue n'est connue qu'à la sortie ; ce n'est pas une règle utilisable.

### 29/11, 21:27 — règles d'entrée et de sortie qui dépendent du chemin (idées 36, 38, 39, 63) : rien (`tools/pistes_copie_chemin.py`, `PISTES_COPIE_CHEMIN.json`)

122 873 entrées de leaders avec un chemin complet de 4 h en bougies 5 min (35 jours). Référence : sortie fixe à 4 h, **net −21,8 bps** (brut −8,0).

| Règle | Net | Remarque |
|---|---:|---|
| 38 — prendre le gain à +50 bps | −18,6 bps (t −3,0) | 67 % des copies sortent tôt ; la médiane devient positive, la moyenne reste négative |
| 38 — prendre le gain à +100 bps | −23,5 bps | |
| 39 — couper à 60 min si rien ne bouge | −20,9 bps | 12,5 % des copies coupées ; aucune différence |
| 63 — arrêt à −100 bps | −21,5 bps | 48 % des copies arrêtées ; ne coûte rien, ne rapporte rien |
| 36 — ordre passif au prix de départ du leader | servi 60 % du temps : **−35 bps (t −3,0)** | L'ordre est servi quand le prix repart dans le mauvais sens |

- **Faux ami évité.** Les ordres non servis « auraient gagné +56 bps (t 4,3) » en entrant au marché tout de suite. Mais on ne sait qu'un ordre ne sera pas servi qu'une heure plus tard. Version honnête, déclarée puis mesurée : entrer au bout de l'heure si le prix n'est jamais revenu → **−2 bps net (t −0,1)**. Les +56 bps étaient entièrement dans l'heure d'attente (+65 bps), impossible à capturer.
- Conclusion : aucune règle de sortie ni d'entrée différée ne crée d'avantage quand l'entrée n'en a pas. Elles changent la forme des gains, pas leur moyenne.

### 29/11, 21:33 — défaut corrigé dans MON magasin : des sources externes étaient mêlées à nos enregistrements

- **Constat.** `tools/magasin_barres.py` lisait tous les shards d'une famille. Or cinq familles du coffre contiennent des fichiers venus d'un jeu de données externe (IRONFLOW) : `trades_marche` 21, `asset_ctx` 7, `candle` 7, `funding_history` 7, `liquidation` 7. Le magasin en avait donc absorbé 28 (21 de transactions, 7 d'états) comme s'ils étaient les nôtres — contraire à la règle « une source externe se valide à part ».
- **Correction.** Le magasin n'ouvre plus que nos enregistrements ; les externes ne se lisent que sur demande explicite et vont dans des dossiers `*_externe`. Les 28 fichiers déjà produits ont été **déplacés, pas effacés** (`flux_externe`, `etat_asset_ctx_externe`). Test de garde ajouté. Le laboratoire des facteurs (`tools/facteurs_marche.py`) excluait déjà les externes : ses résultats ne sont pas touchés. La famille `bbo` n'en contient aucun.
- **Effet sur l'idée 91 (flux d'ordres), refaite sur nos seules données (08/11 → 29/11, 19 jours) :** même conclusion. Lien avec la même heure IC +0,19 (t 14,9) ; avec l'heure suivante IC −0,015 (t −1,4, au lieu de −2,1) ; à 4 h rien. Les « dates de mai » vues plus tôt étaient les fichiers externes.
- **Ce que j'ai appris sur `asset_ctx` :** nos relevés (intérêt ouvert, prime, funding prévu, prix d'impact) n'existent que depuis le 07/11, toutes les 5 minutes, 242 coins. L'historique d'avril à octobre est externe (intérêt ouvert horaire) : utilisable pour explorer, jamais comme preuve.

### 29/11, 21:36 — intérêt ouvert, prime et prix d'impact (idées 56, 57, 95, 114 ; « Labo » 7 et 26) : pas d'avantage, mais une carte des coûts (`tools/pistes_etat_marche.py`, `PISTES_ETAT_MARCHE.json`, `COUTS_IMPACT_PAR_COIN.json`)

Brique du magasin : `etat_asset_ctx` (nos relevés du 07/11 au 29/11, toutes les 5 minutes, 242 coins) ; l'historique externe est à part (`etat_asset_ctx_externe`).

| Idée | Mesure | Verdict |
|---|---|---|
| 57 — prime extrême (contrat loin de l'oracle), on traite vers l'oracle aux prix exécutables | 4 085 épisodes : **−50 bps net à 1 h (t −14)** ; placebo la veille : −52 | La prime ne se referme pas : on ne fait que payer l'écart du carnet. Réfuté |
| 56 — intérêt ouvert en hausse ou en baisse quand un leader agit | suivre un achat : −194 et −175 bps à 24 h ; suivre une vente : +153 et +108 | Même signe dans les deux cas : c'est la baisse du marché de novembre, pas l'intérêt ouvert. Rien |
| 95 — foule et funding (**source externe**, 206 jours) | IC −0,006 (t −0,8) ; meilleur écart +24 bps par jour (t 2,1) | Sous le seuil, et source externe : rien |
| 114 — coût par coin et par heure | voir ci-dessous | Utile |

**Carte des coûts (demi-écart entre prix d'impact, borne haute pour une petite mise).**
- Médiane 11,3 bps ; le dixième le moins cher 2,5 bps ; le dixième le plus cher 26 bps. **Dix fois d'écart entre coins.**
- Par heure : de 10,8 à 12,4 bps (le plus cher vers 15 h UTC). **L'heure ne change presque rien ; le coin change tout.**
- 15 coins sous 2 bps (SOL, BTC, ETH, XRP, HYPE, ZEC, DOGE, BNB, NEAR, PAXG, SUI, AVAX, TRX, UNI, LINK), 44 sous 5 bps, sur 185.
- Conséquence pour le bot : une **liste blanche de coins** (« Survie » 3) vaut plus qu'un choix d'heure.

### 29/11, 21:43 — liquidations et dépassements de prix (idées 16, 55, 75, 76) : un retour réel avant coûts, mangé par les coûts (`tools/pistes_liquidations.py`, `PISTES_LIQUIDATIONS.json`, `PISTES_LIQUIDATIONS_COUT.json`)

**Dépassements (famille `overshoot`, 26 jours, 46 138 épisodes sur 201 coins).** Le collecteur est causal : il note l'instant où le prix du carnet s'écarte de l'oracle de plus de 30 bps, puis les prix 15 à 120 secondes après. On traite contre l'écart.

| Écart à l'oracle | Épisodes | Retour brut à 60 s (milieu à milieu) |
|---|---:|---:|
| 20 à 50 bps | 41 865 | +9,0 bps (t 3,8) |
| 50 à 100 bps | 3 478 | +20,1 bps (t 5,1) |
| 100 à 300 bps | 676 | +35,3 bps (t 3,6) |

- **Premier effet net de la journée avant coûts.** Mais contrôle déclaré, coût de chaque coin retiré (9 bps de frais + son écart achat-vente) :

| Coin | Écart 20-50 bps | Écart 50-100 bps |
|---|---:|---:|
| Peu cher (demi-écart ≤ 2 bps), 43 coins | brut +15,6 (t 4,6) → **net +4,0 (t 1,2)** ; 2 598 épisodes | net +15 (t 1,3) ; 225 épisodes |
| Moyen (2 à 5 bps) | net −8,6 (t −4,1) | net +6,6 (t 1,1) |
| Cher (> 5 bps) | net −16,9 (t −6,3) | net −27,6 (t −7,7) |

- **Critère déclaré non rempli** (aucune case à t ≥ 3 nette et positive sur les deux moitiés) → pas de suivi PAPER. Sur les coins chers, là où l'écart est le plus fréquent, on perd nettement : le « retour » y est en grande partie l'écart du carnet lui-même.
- **Reste une piste ouverte, la seule de la journée :** sur les coins liquides le retour brut est solide. La mesure aux vrais prix acheteur et vendeur, à la seconde (famille `micro_bbo`, 24 coins, 19 jours), dira s'il en reste quelque chose. Brique en préparation.

**Rafales de liquidations (famille `liquidation`, 1 882 fills, 31 vaults, 6,3 M USD).** 73 rafales d'au moins 10 000 USD : rebond contre l'ordre forcé +9 bps à 5 min (t 1,5), +23 à 60 min (t 0,7). Trop peu de cas, rien de significatif. Nos vaults y sont presque toujours la contrepartie (97 %), rarement le liquidé.

### 29/11, 21:52 — se placer en face avec des ordres passifs (idées 78, 111, 112 ; « Survie » 11) : rien à gagner (`tools/marquage_passif.py`, `MARQUAGE_PASSIF.json`)

Hors famille CopyVault, mesure seule. Nos transactions de marché du 08/11 au 29/11 (180 coins, 113 milliards de dollars traités), brique de flux refaite avec les quantités. On calcule ce que gagne le dollar passif moyen (celui d'en face), au prix 5, 30 et 60 minutes plus tard, 1,5 bps de frais retirés.

| Coins | À 5 min | À 30 min | À 60 min |
|---|---:|---:|---:|
| Écart serré (≤ 2 bps), 15 coins | −1,4 bps (t −1,9) | +1,5 (t 0,6) | +1,9 (t 0,7) |
| Écart moyen (2 à 10 bps), 60 coins | −2,0 (t −1,6) | −2,0 | −1,3 |
| Écart large (> 10 bps), 45 coins | +0,3 | +3,1 (t 1,4) | +5,9 (t 1,9) |
| Tous | **−1,9 (t −2,6)** | +0,1 | +0,7 |

- Aucun coin au net positif avec t ≥ 3 (0 sur 180). **Et c'est une borne haute** : un petit ordre arrivé en fin de file est servi plus souvent quand le prix part contre lui.
- Conclusion : l'écart du carnet paie juste le risque d'être servi au mauvais moment. Fournir de la liquidité avec 100 USDC et nos frais ne rapporte rien. Pas de simulateur de file d'attente à construire pour cette piste.

### 29/11, 21:52 — contexte d'une décision : levier, perte du vault, écart avec Binance (idées 25, 29, 54) : rien (`tools/pistes_copie_contexte.py`, `PISTES_COPIE_CONTEXTE.json`)

Briques : `etat_venue_dispersion` (518 shards, 5 M de relevés) ; instantanés des vaults lus directement. Chaque décision reçoit le dernier relevé strictement antérieur.

| Idée | Mesure (net, suivre) | Verdict |
|---|---|---|
| 25 — levier du vault ≥ 3 à l'entrée | −14 bps à 4 h (t −1,3) ; levier < 1 : −21 (t −3,9) | Rien |
| 29 — vault à −20 % ou pire sous son plus haut | −26 bps à 4 h (t −3,3), −77 à 24 h (t −3,7) ; le contrer : +50 à 24 h (t 2,4) | Suivre un vault en forte perte est pire que tout ; le contrer reste sous le seuil |
| 54 — le leader referme un écart d'au moins 5 bps avec Binance | −15 bps à 4 h (t −1,6) ; il l'ouvre : −6 | Rien |

- Aucun vault n'était à moins de 2 % de son plus haut sur la période : le marché baissait, tous étaient en perte.

### 29/11, 21:55 — dépassements de prix, mesure décisive aux vrais prix : piste CLOSE, et un défaut de mesure trouvé (`PISTES_LIQUIDATIONS_PRIX_REELS.json`)

Brique du magasin : `seconde_micro_bbo` (dernière cotation de chaque seconde, 24 coins liquides, 19 jours, 22 M de cotations, 0 rejet, 448 s). Règle déclarée avant la mesure : entrée 2 secondes après la détection au vrai prix du carnet, sortie 15 à 120 secondes plus tard au prix opposé, 9 bps de frais.

| Tenue | Épisodes | Net aux vrais prix | Référence de milieu à milieu, avec NOS cotations |
|---|---:|---:|---:|
| 15 s | 1 067 | **−14,4 bps (t −8,3)** | +0,1 bps (t 0,0) |
| 60 s | 1 064 | −13,2 bps (t −3,5) | +1,1 bps (t 0,3) |
| 120 s | 1 064 | −13,6 bps (t −2,8) | +0,5 bps (t 0,1) |

- **Avec les vraies cotations, il n'y a aucun retour, même avant coûts.** Le « +15 bps » lu dans la famille `overshoot` n'existe pas dans le carnet.
- **Pourquoi (vérifié).** Au même instant, le prix noté par le collecteur (`mid_at_event`, tiré de `allMids`) s'écarte du vrai milieu du carnet de **24 bps en médiane**, entièrement dans le sens du « retour » ; cinq secondes avant, l'écart n'est que de 15 bps. Le prix noté est donc **en retard** : pendant un mouvement rapide, il traîne, et son rattrapage ressemble à un retour vers l'oracle. Recalculé avec nos cotations, l'écart à l'oracle n'est que de 11 bps (le collecteur notait 33).
- **Conséquences.** (1) Piste close selon le critère déclaré. (2) **Toute mesure de « fade » fondée sur les prix de la famille `overshoot` est à revoir** (l'expérience du 23/07, `fade_liquidation_backtest.py`) : elle lit un artefact. (3) Point pour Codex : horodater `allMids` à la réception réelle, ou lire le carnet par le flux temps réel.
- Leçon de méthode : un prix « au milieu » relevé par sondage n'est pas un prix auquel on traite. Toute piste à moins de quelques minutes se juge sur les prix acheteur et vendeur enregistrés en continu.

### 29/11, 21:58 — « le prix revient après la poussée d'un leader », remesuré aux vrais prix : vrai mais plus petit que les frais (`tools/poussee_des_leaders.py`, `POUSSEE_DES_LEADERS.json`)

C'était la seule régularité vue côté copie (premier lot, t −2,94, prix de clôture 5 min). Remesure déclarée : 49 032 décisions sur les 24 coins liquides, cotations à la seconde, on contre le leader aux vrais prix acheteur et vendeur, 9 bps de frais.

| Cas | Décisions | Contrer, 15 min | Contrer, 60 min |
|---|---:|---:|---:|
| Le leader a poussé le prix d'au moins 10 bps | 5 787 | −9,8 bps (t −2,4) | −5,5 bps (t −1,5) |
| D'au moins 20 bps | 3 552 | −9,4 | −1,7 (t −0,3) |
| Témoin : pas de poussée | 17 011 | −10,9 | −10,3 |
| Le prix est allé contre le leader | 10 094 | −15,1 (t −5,0) | −17,2 (t −6,1) |

- Lecture : le témoin donne le coût pur d'un aller-retour sur ces coins, environ **11 bps**. Après une poussée, on perd 5 bps de moins que le témoin à 60 min (9 de moins au-delà de 20 bps) : **le retour existe, de 5 à 9 bps, mais il est plus petit que le coût.** Entrer 5 secondes après le leader au lieu de 6 minutes ne change rien.
- Autrement dit, l'impact d'un leader sur un coin liquide est en grande partie durable (idée 74) : moins de la moitié se défait dans l'heure.
- **Critère déclaré non rempli → pas de suivi.** La dernière régularité côté copie est close : réelle, mais non rentable même sur les coins les moins chers.

### 29/11, 21:59 — tableau unique des pistes (idée 70, « Labo » 36)

`docs/audit/TABLEAU_DES_PISTES_2026-11-29.md` : une ligne par piste mesurée (environ 80), chiffre clé et verdict, plus les trois pistes suivies dans le compte PAPER unique. À tenir à jour à chaque nouvelle mesure.

### 29/11, 22:01 — portage : quels coins porter, quand changer (idée 82, « Survie » 7, 8, 9) : la règle gelée tient (`tools/pistes_funding.py --rotation`, `PORTAGE_ROTATION.json`)

Chiffrage sur le passé (154 semaines, coins couvrables du gel : HYPE, BTC, ETH, SOL, ZEC ; hypothèse écrite : les paires au comptant auraient existé tout du long). Cinq règles comparées — la meilleure est donc flattée. Net par an **sur le notionnel**, ordres passifs ; sur le capital, diviser par deux.

| Règle | Tout l'historique | 52 dernières semaines | 26 dernières | Changements par an |
|---|---:|---:|---:|---:|
| Tous les coins, toujours | 14,9 % | 5,7 % | 7,8 % | 2 |
| **Règle gelée : 3 meilleurs sur 30 jours** | 15,7 % | 7,3 % | 8,9 % | 15 à 30 |
| Idem, avec une marge avant de changer | 15,8 % | 7,5 % | 8,9 % | 12 à 22 |
| 3 meilleurs sur 7 jours | 15,6 % | 5,4 % | 7,2 % | 50 à 100 |
| Le meilleur seul sur 30 jours | 20,6 % | 8,8 % | 9,4 % | 13 |

- La règle gelée est dans le bon paquet : la marge ou le choix d'un seul coin n'apportent que 0 à 1,5 point de plus récemment, au prix d'un risque concentré. **On ne change rien au suivi gelé.**
- Tourner chaque semaine sur 7 jours est la pire idée : les frais mangent le gain.
- Avec l'idée 81 (tenir en continu plutôt que par intermittence), la conclusion sur le portage est : le garder simple, tenu, en ordres passifs. **Attendu au rythme récent : 3,5 à 4,5 % par an sur le capital de ce poste.**

### 29/11, 22:03 — compte PAPER unique : ligne du jour, règles d'arrêt écrites à l'avance, borne de HLP (« Survie » 6, 13, 19, 22, 24, 25)

`tools/compte_paper_unique.py` (testé) :
- **Ligne du jour** : le compte, puis hier, 7 jours, 30 jours, au total et par piste (le journal garde maintenant le gain de chaque piste). Tant que le journal est trop court : « pas encore mesurable », jamais un chiffre supposé. Aujourd'hui : −0,04 USDC sur 100 ; HLP et surprise de volume pas encore mesurées.
- **Règles écrites une fois, avant le résultat** (`COMPTE_PAPER_UNIQUE_REGLES.json`) : arrêt total si le compte perd 5 USDC sur 30 jours ; arrêt d'une piste si elle perd 10 % depuis son gel ; aucune promotion automatique (30 jours mesurés puis décision de Florent). Une alerte est un constat affiché, jamais une action.

**HLP, chiffré pour borner sa part (42 mois connus) :** médiane +0,94 % par mois, 4 mois négatifs, **pire mois −6,0 %**. Les six derniers mois : +0,08, +0,03, −0,03, +0,48, +0,30, +0,07 %.
- Sur les 40 USDC du compte : pire mois connu **−2,4 USDC** (sous la limite d'arrêt de 5), gain récent **+0,06 USDC par mois**.
- **Point à trancher par Florent** (la répartition est gelée, la changer est un nouveau gel daté) : au rythme récent, HLP rapporte très peu pour un mauvais mois possible de −2,4 USDC. Le portage rapporte plus par dollar (3,5 à 4,5 % par an sur son capital) avec un risque d'une autre nature.

### 29/11, 22:03 — le magasin se complète seul chaque jour (« Labo » 15)

`tools/suivi_quotidien_labo.py` : dernière étape du passage quotidien, `completer_le_magasin`. Chaque brique (flux, intérêt ouvert, écart avec Binance, cotations à la seconde, carnets à la minute) ajoute les shards arrivés depuis la veille, au plus 150 par brique et par passage ; un shard déjà traité n'est jamais relu ; arrêt de soi-même si la mémoire manque ; une brique en échec n'arrête pas les autres. Testé. Aucun lanceur n'est modifié : le passage est déjà lancé par l'écran de collecte.

### 29/11, 22:04 — couverture du coffre : qui lit quoi (« Labo » 14 et 45)

`tools/magasin_barres.py --couverture` écrit `runtime/research_lab/magasin_barres/COUVERTURE_DU_COFFRE.json` : par famille, taille, nos jours, shards externes, et ce qui la lit. Une famille absente du registre ressort « INCONNUE » (testé) : une nouvelle collecte ne peut plus rester ignorée en silence.

| | Ce matin (audit) | Ce soir |
|---|---|---|
| Carnets (`bbo`, `micro_bbo`) : 29 Go | un demi-écart médian par coin | barres à la minute (deux places) et cotations à la seconde |
| Familles jamais lues | 7,4 Go | **2,7 Go** : `micro_l2`, `micro_trades`, `allmids`, `venue_book`, `position`, `vault_ledger` |
| Sources externes | mêlées aux nôtres dans mon magasin | rangées à part, exclues par défaut |

- Les six familles restantes sont nommées avec leur raison (doublon plus grossier d'une famille déjà lue, ou aucune piste ne les demande).
- `book_l2` (3,2 Go) reste « partiel » : pas encore de brique de profondeur.

### 29/11, 22:20 — magasin de carnets terminé ; Hyperliquid contre Binance à la minute : l'écart se referme trop peu (« Labo » 2 et 20, `tools/ecart_entre_places.py`, `ECART_ENTRE_PLACES.json`)

**Brique `carnet_bbo` : 3 311 shards (24,5 Go) → 6,4 M de barres à la minute, deux places, 0 rejet, 59 minutes.** Le magasin entier pèse 0,7 Go. Chargeur allégé (les noms voyagent en codes entiers), testé.

**Étude déclarée :** quand le prix d'Hyperliquid s'écarte de Binance (écart anormal = écart moins sa médiane d'une heure), revient-il ? 40 coins communs, 206 580 minutes, **5 jours** seulement où les deux places ont une cotation fraîche en fin de minute.

| Écart anormal | Part des minutes | Retour d'Hyperliquid à 1 min | À 5 min | À 15 min |
|---|---:|---:|---:|---:|
| ≥ 3 bps | 33 % | +0,4 bps (t 1,6) | +0,7 (t 1,4) | +2,0 (t 3,7) |
| ≥ 5 bps | 18 % | +0,4 | +0,5 | +3,1 (t 3,6) |
| ≥ 10 bps | 6 % | +0,6 | +1,1 | +4,4 (t 2,6) |

- L'écart se referme, lentement et de peu : **2 à 4 bps en un quart d'heure**, contre 9 bps de frais plus 2,8 bps d'écart achat-vente. Rien à traiter, et comme filtre d'entrée d'une copie le gain serait du même ordre (quelques bps), déjà couvert par l'idée 54.
- À refaire quand il y aura plus de 5 jours communs ; le magasin se complète maintenant seul chaque jour.

### 29/11, 22:39 — carnet d'Hyperliquid à la minute, 317 coins (idées 41 et 79) : rien (`tools/pistes_carnet.py`, `PISTES_CARNET.json`)

| Idée | Mesure | Verdict |
|---|---|---|
| 79 — déséquilibre du carnet (un côté domine nettement au meilleur prix), 619 560 minutes | de milieu à milieu : **+0,6 bps à 1 min (t 9,1)**, +1,0 à 5 min ; aux vrais prix : **−15 bps (t −23)** | L'effet existe mais vaut vingt fois moins que le coût |
| 41 — copier quand l'écart achat-vente est bas, 89 507 entrées | net réel à 4 h : −9,2 bps sous la médiane du coin, −5,5 au-dessus | Aucun avantage à attendre un écart bas |

- Écart achat-vente médian sur Hyperliquid : 5,4 bps tous coins confondus ; 1,2 bps à l'instant où les leaders traitent (ils traitent surtout des coins liquides).
- Avec l'écart réellement mesuré à la décision, la copie à 4 h perd 5 à 9 bps au lieu des 13 à 22 du coût forfaitaire : toujours négatif.

### 29/11, 22:39 — y a-t-il une vraie dispersion d'habileté entre leaders ? Oui à 24 h, trop peu pour conclure ; test EN AVANT gelé (`tools/habilete_des_leaders.py`, `HABILETE_DES_LEADERS.json`, `HABILETE_GEL.json`)

Mesure directe pour toutes les idées « choisir les bons leaders » (99, 100, 101, 103, 104, 30, 31, 33, 34) : modèle à effets aléatoires sur le rendement brut d'une copie, par leader, marché du jour retiré.

| | À 4 h | À 24 h |
|---|---:|---:|
| Leaders notés (au moins 10 jours) | 182 | 176 |
| Dispersion observée / bruit de mesure typique | 28,7 / 15,2 bps | 70,7 / 42,1 bps |
| **Vraie dispersion** (sens du marché retiré) | 5,5 bps (p 0,02) | **18,4 bps (p 0,0001)** |
| Meilleur leader observé → sa meilleure estimation honnête | +204 → +4 bps | +225 → +19 bps |
| Leaders dont l'habileté estimée dépasse le coût (12,4 bps) | **0** | **6** |
| Tenue d'une moitié de la période à l'autre (27 leaders) | écart +27 bps (t 1,2) | écart +55 bps (t 1,1) |

- À 4 h, c'est tranché : le meilleur leader, une fois le bruit retiré, ne vaut pas le coût d'une copie.
- **À 24 h, c'est la première piste de la journée qui ne meurt pas tout de suite** : la dispersion est réelle et survit au contrôle « il vendait pendant la baisse ». Mais 27 leaders seulement permettent de vérifier qu'elle dure, et le résultat (t 1,1) ne suffit pas. Critère déclaré non rempli.
- **Décision : test en avant, écrit une seule fois aujourd'hui.** `HABILETE_GEL.json` fige le meilleur quart (44 leaders) et le pire quart. Le passage quotidien mesure ce que rend leur copie à 24 h, après coûts, sur les seuls jours postérieurs. Jugement après 30 jours : candidate seulement si le net des meilleurs est positif avec t ≥ 3.
- **Ce dont ce test a besoin :** que la table des décisions du moteur de découverte continue de grandir (elle s'arrête au 28/11). Tant qu'elle n'est pas reconstruite, le suivi affiche « en attente de données ».

### 29/11, 22:40 — registre des essais et seuil global (idée 119, « Labo » 37) ; liste blanche de coins (« Survie » 3)

- `tools/registre_des_essais.py` (testé) → `REGISTRE_BILAN.json` : le registre compte 87 lignes, dont **46 mesures déclarées avant d'être faites** (71 lignes le 29/11). Chaque mesure porte plusieurs tests : environ 250 au total.
- **Seuil global** (pour que le risque total de faux positif reste à 5 %) : \|t\| ≥ 3,3 en comptant 46 essais, **≥ 3,7 en comptant 250**. Notre seuil de travail (\|t\| ≥ 3) laisserait passer 0,7 faux positif sur 250 tests. Aucun résultat net positif ne l'a franchi : la question ne se pose pas encore, mais tout futur « t = 3 » isolé sera une indication à contrôler, pas une preuve.
- **Liste blanche** : `LISTE_BLANCHE_COINS.json`, 15 coins dont le demi-écart d'impact médian est ≤ 2 bps (SOL, BTC, ETH, XRP, HYPE, ZEC, DOGE, BNB, NEAR, PAXG, SUI, AVAX, TRX, UNI, LINK), 29 autres jusqu'à 5 bps. Par défaut, toute piste future qui prend de la liquidité s'y limite. À recalculer chaque mois.

### 29/11, 22:42 — pourquoi le compte PAPER « en direct » du moteur ne traite jamais (« Labo » 39 et 42) (`tools/diagnostic_paper_direct.py`, `DIAGNOSTIC_PAPER_DIRECT.json`)

Lecture seule, rien n'est modifié dans le moteur. État relevé ce soir :

| Cohorte | Positions | Événements | Ce que disent ses fichiers |
|---|---:|---:|---|
| ALPHA_PAPER | 0 | 1 (ouverture de session) | Aucun journal : elle n'a jamais écrit un seul événement |
| DISCOVERY_PROBE | 0 | 1 | Idem |
| RAW_PROBE | 0 | 1 | 5 refus, tous le 25/11 |

**Trois causes, toutes lisibles :**
1. **Pas de table d'avantage fraîche.** ALPHA et PROBE n'ouvrent que sur un coin qui figure dans une table d'avantage mesuré. `copy_prelim_gele_v1.json` est absente ; `copy_prelim_edge.json` et `copy_prelim_probe.json` datent du 02/11 (28 jours).
2. **La grille de contrôle du moteur lui-même est négative partout** : 21 cases, de −69 à −147 bps net à une heure. C'est le même constat que mes mesures.
3. **Motifs écrits par le moteur quand un candidat arrive** : avantage non mesurable (5), note du compte non mesurable (5), écart non sûr (5), signal trop vieux (3), avantage restant négatif (2).

- **Ce n'est pas une panne : la garde fait son travail.** Elle refuse de traiter sans avantage mesuré, et il n'y en a pas. La desserrer fabriquerait des trades perdants.
- Défaut d'observation réel : ALPHA et PROBE n'écrivent **aucun motif** quand elles ne traitent pas ; seul RAW_PROBE le fait. L'ajouter demande de toucher `cohortes.py`, qui est à une ligne de son plafond : à faire avec Codex.
- Le budget affiché d'ALPHA est encore 300 : le passage à 100 USDC prendra effet au prochain lancement des collecteurs (déjà noté).
- Le diagnostic est refait à chaque passage quotidien.

### 29/11, 22:56 — le test le plus sérieux : recopier chaque jour les positions des meilleurs leaders, en marche avant → NÉGATIF (`tools/replication_quotidienne.py`, `REPLICATION_QUOTIDIENNE.json`)

Demande de Florent : « il faut trouver un vrai gain ». C'était la dernière piste ouverte (habileté des leaders à 24 h). Jugée sur tout l'historique de leurs transactions au lieu d'attendre 30 jours. Règle et critère déclarés au registre avant la mesure ; aucun paramètre réglé après coup.

- **Données :** 4,95 M de transactions de 633 leaders (famille `fills_backfill`, nos enregistrements, 0 rejet, lues en 21 s) → positions de fin de jour (`magasin_barres/positions_leaders.npz`). 119 leaders ont au moins 60 jours connus. L'historique dense fait 218 jours, avec une traîne mince depuis 2023 (j'avais annoncé 956 jours à tort).
- **Règle :** chaque jour à 00 h UTC on recopie le portefeuille du leader (exposition brute ramenée à 1), on tient un jour ; prix, funding et frais sur ce qui change. Tous les 30 jours, les leaders sont notés sur leurs 90 jours passés et on copie le meilleur quart pendant les 30 jours suivants.

| Hors échantillon, 753 jours | Net par jour | t | Par an | Sur 100 USDC, par mois |
|---|---:|---:|---:|---:|
| **Meilleur quart (ceux qu'on aurait copiés)** | **−10,7 bps** | −1,1 | −39 % | **−3,20 USDC** |
| Pire quart | +0,2 bps | 0,0 | +1 % | +0,05 USDC |
| Tous les leaders notés | −3,8 bps | −0,5 | −14 % | −1,15 USDC |

- **Les leaders les mieux notés font ensuite pire que les moins bien notés** (écart −10,9 bps par jour, t −1,3). C'est le même signe que les idées 98 et 105 : un bon passé n'annonce pas un bon futur, plutôt l'inverse. 48 % des leaders seulement ont un net positif sur toute la période, moyenne −3 bps par jour.
- **Critère déclaré non rempli → piste close.** Le suivi en avant gelé (`HABILETE_GEL.json`) reste en place pour mémoire, mais l'attente est désormais négative.
- **Conclusion sur la copie de vaults, toutes mesures confondues :** choisir les leaders, choisir le moment, choisir la sortie, changer l'exécution, ajouter le contexte du marché — rien ne fait apparaître un gain après frais dans nos données. Ce n'est pas un réglage qui manque.
- La petite mesure « flux d'ordres au moment où un leader agit » (idée 58, « Labo » 17) est écrite et déclarée mais n'a pas tourné (interrompue deux fois) : `tools/pistes_copie_flux.py`.

### 29/11, 22:59 — DÉCISION de Florent : chercher aussi hors de la copie de vaults

Après le résultat négatif de la réplication quotidienne, je lui ai proposé deux suites. Sa réponse, mot pour mot : « 1 et aussi ne pas oublier de Finir les task ». L'option 1 était : chercher hors de la copie de vaults (jusque-là interdit par ses règles, « à valider »).
- **Ce que ça autorise :** la recherche et la mesure, en PAPER et en lecture seule, de familles hors CopyVault (funding entre places, portage, marchés d'actions d'Hyperliquid…).
- **Ce que ça ne change pas :** aucun ordre réel, aucune clé, aucune dépense, aucun push sans son accord ; rien n'est branché au moteur ni promu automatiquement ; les collecteurs passent avant.

### 29/11, 23:04 — hors copie de vaults : funding entre Hyperliquid et Binance → PREMIÈRE PISTE POSITIVE, une seule semaine de données (`tools/portage_entre_places.py`, `PORTAGE_ENTRE_PLACES.json`)

Déclaré au registre avant mesure. Idée 83, autorisée par Florent le 29/11.

**Le principe.** Quand le funding d'un contrat est très différent entre les deux places, on prend le contrat sur la place où il rapporte et l'inverse sur l'autre : le prix du coin ne compte plus, on encaisse l'écart de funding.

**Ce que disent nos relevés (famille `venue_dispersion`, 208 coins).**
- Sur les grands coins, l'écart est minuscule : BTC +1 % par an, ETH +0,3, SOL +0,3, HYPE +5, XRP −2,5, DOGE −3,5. Rien à prendre là.
- Sur quelques petits coins en tension, il est énorme. Semaine du 16/11 → semaine suivante :

| Coin | Funding Hyperliquid / Binance (par an) | Funding encaissé en une semaine | Écart de prix entre places : entrée → sortie | Total de la semaine |
|---|---|---:|---|---:|
| INIT | −722 % / −91 % | +619 bps | −4,1 % → +0,4 % (gain +454 bps) | **+1 072 bps** |
| SOPH | −242 % / −34 % | +204 bps | −0,5 % → +0,2 % (+69) | +272 bps |
| SKR | −255 % / −147 % | +105 bps | −0,8 % → 0 (+79) | +184 bps |
| BERA | −32 % / −24 % | +7 bps | stable | +5 bps |
| CYBER | — | — | écart de 158 % : deux jetons différents sous le même nom | **à exclure (erreur de données)** |

- **Les 5 coins retenus par la règle : +198 bps sur la semaine** (environ +2 USDC pour 100 USDC), contrôle « le prix mange-t-il le funding ? » inclus : non, sur cette semaine le prix a même aidé.
- **Tous les 34 coins au-delà de 10 % par an : +50 bps en moyenne, médiane +12 bps**, 35 % seulement gagnent après 22 bps de frais. Le gain est concentré sur deux ou trois coins extrêmes ; l'écart garde le même signe la semaine suivante dans 88 % des cas.

**Ce que ça vaut aujourd'hui : une piste, pas une preuve.**
- **Une seule semaine exploitable** (les trois autres ont moins de 51 % de relevés). Un coin (INIT) fait la moitié du résultat.
- Risques réels : l'écart de prix peut s'élargir avant de se refermer (INIT était à −4 %), petits coins peu liquides, marge à déplacer d'une place à l'autre, et il faut un compte de contrats sur Binance (disponibilité depuis la France à vérifier par Florent).
- **Pour trancher il faut l'historique long** : le funding et les prix de Binance sont publics et gratuits ; avec notre historique Hyperliquid (2023-2026), la même règle peut être rejouée sur un à trois ans. Cela demande un téléchargement → accord de Florent.

### 29/11, 23:04 — levier sur la jambe vendeuse du portage (« Survie » 10) : petit gain, par coin seulement

Pire bond en un jour (plus haut du jour contre la clôture de la veille) : BTC +36 %, ETH +32 %, HYPE +29 %, SOL +63 %. En gardant la liquidation à 1,5 fois ce pire bond : levier 1,7 sur BTC, 1,9 sur ETH, 2,1 sur HYPE, aucun sur SOL.
- Capital immobilisé : environ 1,5 fois le notionnel au lieu de 2 sur BTC, ETH et HYPE. Le portage passerait de **3,7 % à environ 4,9 % par an sur le capital** au rythme récent (7,9 % → 10,5 % sur l'historique). Gain réel mais modeste, contre un risque de liquidation si un bond dépasse tout ce qu'on a vu. La marge de maintien de 5 % est une hypothèse prudente à vérifier par coin.

### 29/11, 23:10 — flux d'ordres au moment où un leader agit (idée 58, « Labo » 17) : rien (`tools/pistes_copie_flux.py`, `PISTES_COPIE_FLUX.json`)

Mesure interrompue trois fois, terminée sur accord de Florent. 100 747 entrées avec flux connu.

| Idée | Mesure (net, suivre à 4 h) | Verdict |
|---|---|---|
| 58 — volume de l'heure ≥ 3 fois l'habituel | −49 bps (t −1,7) ; calme : −9 (t −2,6) | Rien |
| 17 — le marché pousse dans le sens du leader depuis 15 min | −28 bps (t −2,3) ; à contre-sens −5 ; flux équilibré +2 | Rien |

### 29/11, 23:10 — téléchargement de l'historique Binance : REFUSÉ par la place, arrêté sans insister

- Florent a dit oui au téléchargement (« Oui tu as tous les droits »). `tools/collecter_binance_funding.py` (testé : pagination, reprise, arrêt au premier refus) a reçu un **refus (HTTP 418) dès sa première requête** et s'est arrêté : 0 fichier écrit, seul un manifeste vide existe sous `externe_binance/`.
- Vérifié : nos collecteurs continuent d'écrire leurs relevés Binance (dernier à 23 h 08) ; l'adresse n'est donc pas bannie pour eux. Une requête simple de contrôle a répondu normalement.
- **Je n'ai pas cherché à contourner ce refus** (changer la façon de se présenter à la place serait le contourner). Voie propre : l'archive publique officielle de Binance (`data.binance.vision`), prévue pour les historiques. C'est une autre source que celle approuvée → accord de Florent à redemander.
- L'outil de rejeu sur l'historique long est écrit et testé (`tools/portage_entre_places_long.py`) ; il attend les données.

### 29/11, 23:11 — hors copie : funding des contrats d'actions d'Hyperliquid (idées 86 à 89, première description) (`FUNDING_WEEKEND_ACTIONS.json`)

Funding horaire relevé par nous, 131 marchés d'actions, d'indices et de matières premières, du 13/10/2025 au 29/11/2026. Description seule, déclarée au registre.

| | Lun | Mar | Mer | Jeu | Ven | Sam | Dim |
|---|---:|---:|---:|---:|---:|---:|---:|
| Funding moyen, % par an | 15,1 | 13,8 | 13,3 | 11,5 | 9,9 | 4,1 | 6,8 |

- **En semaine, les acheteurs de ces contrats paient en médiane 13,8 % par an aux vendeurs** ; le week-end 3,3 %. Exemples (semaine / week-end) : NVDA 13,1 / 3,3 ; GOOGL 13,1 / 3,7 ; AMZN 10,8 / 2,6 ; META 9,6 / 1,4 ; MSFT 8,3 / 3,4.
- Lecture : vendre le contrat et détenir la vraie action en face rapporterait de l'ordre de **10 % par an sur le notionnel** (environ 5 à 7 % sur le capital), plus que le portage sur BTC ou ETH aujourd'hui. Mais il faut un compte de Bourse en plus d'Hyperliquid, les frais de ces marchés sont doublés, et le contrat bouge le week-end pendant que l'action est fermée.
- Pas encore un test de gain : il faudrait rejouer la position avec les prix (écart contrat / action). Piste de rendement modeste, pas une piste de gros gain.

### 30/11, 01:32 — archive publique de Binance : téléchargement commencé, coupé deux fois par le manque de mémoire du PC

- Florent a confirmé (« Va s'y ») : téléchargement depuis l'archive officielle `data.binance.vision` (funding et clôture du jour, un zip par contrat et par mois, lus en mémoire comme du texte), `tools/collecter_binance_archive.py` (testé, 4 fichiers à la fois, reprise par contrat, arrêt au premier refus).
- **État : 30 contrats reçus sur environ 300** (de 0G à BRETT, 100 877 règlements de funding, 6 Mo), 1 absent de Binance. Rangés à part sous `externe_binance/`.
- Le téléchargement a été **arrêté par Claude Code faute de mémoire** (4,5 Go libres sur 34 ; WSL en occupe 4,2). Ce n'est pas une panne de l'outil. Il reprend où il s'est arrêté : `tools/python/python.exe -I -X utf8 tools/collecter_binance_archive.py`. Je ne le relance pas sans accord.
- La mesure sur deux ans est déclarée au registre (`DECLARATION_PORTAGE_ENTRE_PLACES_LONG`) et son outil est prêt (`tools/portage_entre_places_long.py`) ; elle n'a pas encore tourné.
- Recherche de sources pour ne pas attendre le 6/12 (journées entières de carnets) : 0xArchive (30 derniers jours gratuits, compte à créer), CryptoHFTData (carnets gratuits depuis le 29/09/2025, clé à créer), archive S3 officielle d'Hyperliquid (transfert Amazon gratuit jusqu'à 100 Go par mois, compte Amazon avec carte). Rien d'installé ; création de compte = Florent.

### 30/11, 01:34 — recherche : sources GRATUITES avec plusieurs mois complets de données Hyperliquid (demande de Florent, pour ne pas attendre le 6/12)

Recherche web (Tavily, TinyFish), pages des fournisseurs lues. Rien n'est installé ni téléchargé. Informations tirées de leurs sites, à vérifier à l'usage.

| Source | Ce qu'elle donne | Depuis | Gratuit ? | Ce qu'il faut |
|---|---|---|---|---|
| **CryptoHFTData** | Carnets complets (20 niveaux), transactions, intérêt ouvert, funding ; un fichier par coin et par heure ; 466 contrats | 29/09/2025 (14 mois) | Oui, sans carte | Compte gratuit (clé) ; fichiers isolés possibles sans clé, à débit limité |
| **Hydromancer « Reservoir »** | Bougies à la SECONDE de tous les coins ; tous les fills PAR PORTEFEUILLE ; photo quotidienne de toutes les positions ouvertes ; carnets (20 niveaux) chaque minute | 28-31/07/2025 (16 mois) ; carnets depuis le 15/12/2025 | Données gratuites ; transfert Amazon gratuit jusqu'à 100 Go par mois, puis ~0,11 $ par Go | Compte Amazon (carte) |
| **Archive officielle Hyperliquid (S3)** | Carnets deux fois par seconde, par coin et par heure | Avril 2023 | Idem (0,09 $ par Go au-delà de 100 Go par mois) ; mise à jour environ mensuelle | Compte Amazon (carte) |
| **Zenodo, « An Open Book »** (jeu de données universitaire) | Toutes les transactions de 250+ contrats ; carnet ordre par ordre de BTC, ETH, SOL | Transactions oct. 2025 → janv. 2026 ; carnets déc. 2025 | Oui, sans compte | 195 Go à télécharger |
| 0xArchive | Carnets depuis 2023 | 30 derniers jours gratuits (+ une semaine d'essai sur Hugging Face) | Partiel | Compte gratuit |
| Bitquery, Tardis, Imbalance Labs, datastore.sh | — | 30 jours glissants / 1er du mois / échantillons | Non pour plusieurs mois | — |

- **Ce que ça changerait.** Nos fills de leaders couvrent 218 jours denses. Avec les carnets de CryptoHFTData (14 mois), l'étude qui attend 30 journées complètes en aurait environ 200 tout de suite — en source EXTERNE, donc validation séparée, jamais mêlée à nos enregistrements.
- **Le plus intéressant pour chercher un gain :** Hydromancer donne les fills de TOUS les portefeuilles depuis 16 mois, pas seulement ceux de nos 633 leaders. Tester si l'habileté dure sur des dizaines de milliers de comptes aurait une puissance sans commune mesure avec nos 119 leaders (idée 35).
- Limites : je ne crée pas de compte et je ne manipule pas de clé ou de carte ; c'est à Florent. Une clé se range dans un fichier local qu'il remplit lui-même.

### 30/11, 01:37 — CryptoHFTData testé sans compte (choix de Florent : « La 1 ») : ça marche

- Un seul fichier téléchargé, sans compte ni clé : carnet de BTC, 20/11/2026, 12 h UTC → **93 Ko, reçu en 1 seconde** (`externe_cryptohftdata/`, dossier à part). Adresse : `api.cryptohftdata.com/v1/download?file=hyperliquid_futures/<jour>/<heure>/<COIN>_orderbook.parquet`.
- Contenu vérifié : **292 photos complètes du carnet dans l'heure, soit une toutes les 12 secondes**, 20 niveaux de chaque côté, avec le nombre d'ordres. Assez fin pour la règle du labo (un carnet de moins de 30 secondes avant chaque signal).
- D'après leur site : sans compte, 60 fichiers par minute et par adresse ; avec un compte gratuit (sans carte), aucune limite.
- **Ordres de grandeur :** un fichier par coin et par heure, environ 90 Ko. 30 jours pleins × 40 coins = 28 800 fichiers, 2,6 Go, environ 8 heures sans compte. 200 jours × 60 coins = 288 000 fichiers, 26 Go, plus de 3 jours sans compte.
- Reste une source EXTERNE : elle sert à une validation séparée ; le compteur officiel du labo (journées de NOS enregistrements) ne change pas.

### 30/11, 01:42 — deux téléchargements en cours (accords de Florent) et deux études prêtes, déclarées avant mesure

| Téléchargement | Source | Quoi | État |
|---|---|---|---|
| Funding et prix Binance | archive officielle `data.binance.vision` | un zip par contrat et par mois, août 2024 → octobre 2026 | en cours, repris après une coupure mémoire |
| Carnets Hyperliquid | CryptoHFTData, sans compte | 30 jours d'octobre 2026 × 40 coins × 24 h = 28 800 fichiers, réduits à une ligne par photo du carnet | lancé (« Oui pour le téléchargement »), environ 8 heures |

- Les 40 coins : ceux où les leaders ont été le plus souvent actifs en octobre (BTC, HYPE, ETH, SOL, NEAR, XRP, LINK, ZEC…), liste figée dans `externe_cryptohftdata/MANIFESTE.json`.
- **Étude 1, prête :** `tools/portage_entre_places_long.py` — la règle du funding entre places rejouée sur deux ans (`DECLARATION_PORTAGE_ENTRE_PLACES_LONG`).
- **Étude 2, prête :** `tools/copie_vrais_prix_externe.py` — la copie des leaders aux vrais prix du carnet sur les 30 journées (`DECLARATION_COPIE_VRAIS_PRIX_EXTERNE`), validation séparée.
- Les deux sources sont EXTERNES, rangées à part ; les fichiers sont lus en mémoire comme des données, jamais exécutés.
- Si la mémoire du PC manque, Claude Code coupe ces téléchargements ; ils reprennent où ils en étaient (`tools/collecter_binance_archive.py`, `tools/collecter_cryptohftdata.py`).

### 30/11, 12:56 — funding entre Hyperliquid et Binance rejoué sur deux ans : CLOSE

Données : 173 contrats présents des deux côtés, funding et prix quotidiens Binance tirés de l'archive officielle (`data.binance.vision`, source externe), funding et bougies Hyperliquid de nos relevés. Règle déclarée avant la mesure (`DECLARATION_PORTAGE_ENTRE_PLACES_LONG`) : chaque semaine, les 5 coins où l'écart de funding dépasse 10 %/an, écart de prix plafonné à 10 %, frais aux tarifs publics.

| Période | Semaines investies | Net par semaine | t | Sur 100 USDC par mois |
|---|---|---|---|---|
| Deux ans | 117 sur 159 | +10,2 bps | 2,81 | +0,44 |
| 2024 | 21 | +12,7 bps | 2,79 | +0,54 |
| 2025 | 53 | +23,3 bps | 2,64 | +1,00 |
| **2026** | 43 | **−6,1 bps** | −1,46 | **−0,26** |
| Tous les candidats à parts égales | 117 | −0,8 bps | −0,24 | −0,03 |

- Le funding rapporte 32 bps par semaine, les frais en mangent 23 : la rotation hebdomadaire coûte trop cher.
- Le gain est réparti (MOVE, MELANIA, TRB… ; le premier coin pèse 13 %), mais il a **disparu en 2026**.
- La semaine du 16/11 (+198 bps) était une bonne semaine isolée, pas la règle.
- **Verdict : critère déclaré non atteint (t 2,81 < 3, 2026 négatif) → piste CLOSE, aucun suivi PAPER.** Registre : `RESULTAT_PORTAGE_ENTRE_PLACES_LONG`.
- Couverture : seulement 20 % des fenêtres de 8 h connues des deux côtés (notre historique de funding Hyperliquid est troué avant août 2024).

### 30/11, 12:56 — téléchargement des carnets : avec le compte de Florent

- Florent a créé un compte gratuit CryptoHFTData et rangé lui-même sa clé dans `C:\Users\flo\.alina_secrets\cryptohftdata_cle.txt` (hors du projet, jamais poussée).
- `tools/collecter_cryptohftdata.py --fichier-cle` : la clé est lue dans ce fichier, échangée contre un jeton de 4 h par un en-tête (jamais dans une adresse), jamais affichée ni écrite. Sans limite de débit : 4 fichiers à la fois.
- **C'est Florent qui lance** : `TELECHARGER_CARNETS_AVEC_MON_COMPTE.cmd` sur son Bureau (testé par une copie pointant vers un fichier absent : message clair, rien téléchargé).
- Le téléchargement sans compte (60 fichiers/min) a été coupé une fois par le manque de mémoire, puis relancé sur sa demande (« finis ce que tu faisais ») ; les deux peuvent tourner ensemble, un coin-jour déjà écrit n'est jamais refait.

### 30/11, 13:05 — règles de survie du compte PAPER, pires journées, puissance des tests

**Règles écrites avant tout résultat** (le compte a un jour) dans `COMPTE_PAPER_UNIQUE_REGLES_30_11.json`, à côté de celles du 29/11 qui restent en vigueur. Module `tools/regles_de_survie.py`, branché sur `tools/compte_paper_unique.py`. Chaque règle produit un **constat** dans la ligne du jour, jamais une action ni un changement de répartition.

| Règle | Chantier | Ce qui est vérifié chaque jour |
|---|---|---|
| Test séquentiel à 95 % (mélange normal de Robbins), regardable chaque jour sans fausser l'erreur | idée 116, Labo 38 | verdict TROP_COURT / EN_COURS / PROUVÉ POSITIF / PROUVÉ NÉGATIF, par piste et au total (fausse alarme mesurée ≤ 8 % sur 300 séries nulles regardées 24 fois) |
| Mise selon la borne basse | idée 117 | part que mériterait chaque piste ; zéro tant que la borne basse est ≤ 0 |
| Perte max 0,5 % du capital par position | Survie 14 | positions du portage en USDC contre −0,50 |
| Plafond 30 % par coin, 50 % par groupe lié | Survie 15 | portage mesuré ; volume 4 h non mesurable (le suivi ne garde pas les positions par coin) — dit tel quel |
| Rejouer les deux pires journées connues | Survie 16 | `tools/pires_journees_des_pistes.py` → `PIRES_JOURNEES_DES_PISTES.json` |
| Source en retard > 30 h → aucune nouvelle position | Survie 17 | âge du dernier calcul de chaque suivi |
| Annonces à risque (Fed 9/12 et 27/01, inflation US 10/12, 13/01, 11/02 ; calendriers officiels) | Survie 18 | alerte 4 h avant |
| Pire jour ≤ 3 jours de gain moyen | Survie 20 | dès 5 jours de journal |
| Frais ≤ moitié du gain brut ; ordres passifs par défaut | Survie 4 et 2 | règle écrite |
| Coût du capital : 4 %/an (hypothèse, dépôt USDC sans risque de marché) | Survie 34 | « au-dessus du placement sans risque » en USDC |
| Méthode : une question par semaine, calcul aux 3 meilleures pistes, qui paie en face, pas de vitesse, second regard avant promotion | Survie 35, 36, 39, 40, 50 | écrites dans le fichier de règles |

**Pires journées connues avant le gel** (en % de la part de chaque piste) :

| Piste | Journées lues | Deux pires | Sur la répartition d'aujourd'hui |
|---|---|---|---|
| HLP | 22 (courbe quotidienne seulement depuis novembre) | −0,31 %, +0,01 % | −0,13 USDC |
| Portage couvert (funding seul ; écart comptant-contrat non mesuré) | 66 | −0,18 %, −0,15 % | −0,05 USDC |
| Volume 4 h (période de sélection seulement) | 479 | −2,93 %, −2,77 % | −0,59 USDC |
| **Les trois le même jour** | | | **≈ −0,77 USDC**, loin de l'arrêt à −5 |

**Puissance (idée 118, `tools/puissance_des_tests.py`)** — la piste volume 4 h a un bruit d'environ 78 bps par jour :

| Si elle gagne vraiment… | Chance de le prouver en 30 jours | Jours nécessaires (80 % de chances) |
|---|---|---|
| 8,6 bps/jour (ce qu'elle promettait à la sélection) | 1 % | ≈ 1 200 jours (3,3 ans) |
| 1,4 bps/jour (ce qu'elle a fait hors échantillon) | 0 % | jamais (plus de 10 ans) |

**Conséquence honnête :** 30 jours de PAPER ne peuvent ni prouver ni réfuter ces pistes ; seule une piste à gros effet (plusieurs fois son bruit quotidien) serait prouvable en un mois. Le compte PAPER reste utile pour attraper les **pannes et les pertes**, pas pour prouver un petit gain.

### 30/11, 13:16 — idée 85 (fermeture d'office de la jambe courte) et idée 51 (HLP selon le jour)

**Idée 85.** Nos relevés de liquidations (leaders suivis, 10/10/2025 → 29/11/2026, 523 fichiers) contiennent 369 lignes « Auto-Deleveraging » qui ne font que **3 fermetures d'office distinctes**, toutes le **10/10/2025** (le krach), sur POPCAT, VIRTUAL et AI16Z (600 à 2 500 USD). **Aucune sur HYPE, ZEC, BTC ou ETH.** Limite : ce sont les comptes que nous suivons, pas tout le marché.
- Conséquence pour le portage couvert : une fermeture d'office ferme la jambe courte au prix de marque, **le gain reste acquis**, mais la jambe longue reste seule tant qu'on n'a pas recouvert.
- Coût borné : un aller-retour de plus (≈ 11 bps) plus le mouvement pendant la recouverture.
- Règle ajoutée au registre : recouvrir immédiatement après une fermeture d'office. **Risque rare, coût borné : idée close, rien à changer au portage.**

**Idée 51.** La courbe quotidienne de HLP n'a que **22 journées** lisibles dans nos relevés (points espacés d'un jour seulement depuis novembre), donc environ 3 par jour de la semaine. **Non mesurable : il faut plus de données.** Il faudrait au moins 90 journées, soit vers fin février 2027.

### 30/11, 13:20 — six façons de choisir les leaders : toutes closes ; un défaut corrigé dans la réplication quotidienne

**Défaut trouvé et corrigé.** Quand le modèle à rétrécissement estime qu'aucun leader n'a plus d'habileté qu'un autre (dispersion nulle), toutes les notes sont égales. Le « meilleur quart » retombait alors sur **l'ordre des leaders dans le fichier** : un choix arbitraire. Correction : à note égale, la moyenne brute départage (`replication_quotidienne`, `leaders_variantes`, et `habilete_des_leaders.classer` pour les futurs gels). Le gel du 29/11 n'est pas touché : sa dispersion était de 18 bps, donc sans égalités.

| Réplication quotidienne (753 jours, 119 leaders) | Avant | Après correction |
|---|---|---|
| Meilleur quart | −10,7 bps/jour | **−5,2 bps/jour** (t −0,50), soit −1,55 USDC par mois sur 100 |
| Pire quart | +0,2 | −2,3 |
| Tous | −3,8 | −3,8 (inchangé) |

Conclusion inchangée : copier les leaders les mieux notés ne rapporte rien. L'ancien fichier est gardé (`REPLICATION_QUOTIDIENNE.avant_correction_egalites_2026-11-30.json`).

**Six variantes déclarées avant mesure** (`tools/leaders_variantes.py`, `DECLARATION_LEADERS_VARIANTES`), toutes sur le même cadre :

| Note utilisée pour choisir | Idée | Meilleur quart | t | Verdict |
|---|---|---|---|---|
| Moyenne rétrécie (témoin) | — | −5,2 bps/jour | −0,50 | — |
| Gain / pire journée | 30, 104 | +0,5 | 0,05 | close |
| Part de jours gagnants | 31 | −10,3 | −0,98 | close |
| Sans les leaders qui changent de coins | 33 | −4,1 | −0,44 | close |
| Un seul par groupe corrélé | 34 | −5,4 | −0,62 | close |
| Plus gros comptes | 103 | **−23,3** | **−2,22** | close (nettement pire) |

Avant la correction, la variante « un par groupe » affichait +5,7 bps/jour : c'était le même effet d'ordre du fichier. **Leçon : avec un modèle à rétrécissement, vérifier la dispersion ; à dispersion nulle, un classement n'est qu'un ordre arbitraire.**

### 30/11, 13:21 — dépôts en vault : trois variantes (idées 44, 47, 50) et une non mesurable (46)

Même matrice que la règle de sélection des vaults (1 121 vaults, 43 mois, rendement de Dietz, 10 % de part du leader retirée), marche avant mensuelle, déclarée avant mesure (`DECLARATION_VAULTS_VARIANTES`, `tools/vaults_variantes.py`).

| Règle | 31 mois | t | Verdict |
|---|---|---|---|
| **HLP seul** (référence) | **+1,28 %/mois**, 90 % de mois gagnants, pire mois −0,86 % | 3,65 | — |
| Rotation HLP / vaults réguliers (idée 44) | +1,08 %/mois, pire mois −5,7 % | 2,65 | close : moins bien que HLP seul |
| Quart le plus calme (idée 47) | −1,02 %/mois | −1,39 | close : perd aussi |
| Quart le plus agité | −7,96 %/mois | −1,73 | à fuir (déjà dans la règle) |
| Actifs sur les nouveaux marchés (idée 50) | 2 mois exploitables | — | non concluant |

- **Ce qui ressort :** HLP seul reste, de loin, la meilleure série mesurée (+1,28 %/mois en moyenne sur 31 mois, t 3,65). Mais il ne fait qu'environ **+0,15 %/mois** ces six derniers mois : la moyenne longue vient surtout de 2024-2025.
- **Idée 46 non mesurable :** nos collecteurs enregistrent la commission du leader, pas la part de son propre argent dans le vault. Il faudrait ajouter ce champ à la collecte, et je ne touche pas aux collecteurs pendant qu'ils tournent.

### 30/11, 13:23 — répartition entre pistes (idées 61, 64, 65) et idées non mesurables avec la collecte actuelle

**Répartition** (constats ajoutés au compte PAPER, la répartition gelée ne change pas) :
- Idée 61 (taille selon la force mesurée) = idée 117, déjà en place : part proportionnelle à la borne basse ; **zéro partout aujourd'hui**, aucune piste n'étant prouvée.
- Idée 64 (risque égal) : bruit quotidien mesuré avant le gel : HLP 0,28 % (22 jours seulement), portage 0,05 % (funding seul), volume 4 h 0,91 %. À risque égal, la part investie irait à **82 % portage, 14 % HLP, 4 % volume 4 h**, contre 30/40/20 aujourd'hui. Le volume 4 h porte l'essentiel du risque du compte.
- Idée 65 (baisser l'exposition quand le bruit monte) : réglage calculé chaque jour dès 10 jours de suivi.

**Non mesurables avec ce que nous collectons :**

| Idée | Pourquoi | Ce qu'il faudrait |
|---|---|---|
| 20 — HLP contre les leaders | Les positions de HLP sont dans ses sous-vaults, absents de nos relevés | Collecter les positions des sous-vaults de HLP |
| 106, 107 — dépôts sur le pont | L'explorateur ne couvre que 18 jours (11/11 → 29/11) ; un vote de dépôt ne donne ni déposant ni montant | Historique des mouvements de compte de chaque leader (`userNonFundingLedgerUpdates`) |
| 108, 109 — staking et rachats de HYPE | Aucune action de staking dans nos relevés ; achats du fonds d'assistance non suivis | Historique des délégations et des fills du fonds |
| 110 — retraits de HLP | HLP n'est pas dans le registre des dépôts-retraits | Suivre les mouvements de HLP |

**Couverte ailleurs :** idée 93 (prime de saut). C'est l'effet « loterie » de la vague 3 : les coins qui viennent de faire un grand saut font ensuite **moins** bien (établi en TRAIN et en VALIDATION), mais le portefeuille qui en est tiré ne gagne pas de façon stable après coûts.

### 30/11, 13:26 — à 100 USDC, deux des trois pistes gelées ne sont pas exécutables

Règles officielles d'Hyperliquid (documentation et messages d'erreur) : **10 $ minimum par ordre** sur les contrats, 10 USDC au comptant, 100 $ pour un TWAP ; prix à 5 chiffres significatifs ; tailles au pas du marché. Outil : `tools/executabilite_petit_compte.py`, branché sur le compte PAPER (alerte « NON EXÉCUTABLE »).

| Piste | Ce que le suivi simule | Règle | Verdict |
|---|---|---|---|
| Portage couvert (30 USDC) | 3 coins, **5 USDC par jambe** | 10 minimum par jambe | **non exécutable** ; 1 coin possible (15 par jambe), 3 coins demandent 60 USDC |
| Volume 4 h (20 USDC) | ≈ 48 positions, **0,41 USDC en moyenne** | 10 minimum par ordre | **non exécutable** ; au moins 483 USDC à parts égales, plusieurs milliers en pratique |
| HLP (40 USDC) | un dépôt | — | exécutable |

**Conséquence :** le compte PAPER mesure en partie des positions qu'aucun compte de 100 USDC ne peut tenir. Une répartition exécutable doit être gelée à nouveau ; c'est la décision de Florent.

### 30/11, 13:28 — **nouvelle répartition du compte PAPER (V2), décidée par Florent**

Florent : « Chaque centime est bon à prendre », puis choix « 50 HLP + 40 portage » (la répartition recommandée).

| Part | Piste | Ordre le plus petit |
|---|---|---|
| 50 USDC | Dépôt HLP | un dépôt |
| 40 USDC | Portage couvert sur **HYPE et ZEC** (comptant acheté, contrat vendu) | **10 USDC par jambe**, pile au minimum |
| 10 USDC | Réserve | — |

- Tout est exécutable : le compte ne signale plus rien de « non exécutable ».
- La piste volume 4 h sort du compte ; son propre suivi PAPER continue pour la recherche.
- Gel : `COMPTE_PAPER_UNIQUE_GEL_V2.json`, état `COMPTE_PAPER_UNIQUE_V2.json`, journal `COMPTE_PAPER_UNIQUE_V2.ndjson`. La V1 reste intacte, marquée périmée (`COMPTE_PAPER_UNIQUE.V1_PERIME.txt`). Registre : `GEL_COMPTE_PAPER_V2`.
- Prudence : à 10 USDC pile, une jambe qui baisse passe sous le minimum, donc aucun ajustement partiel n'est possible ; on garde la position ou on la ferme.
- **Ordre de grandeur attendu :** ≈ 0,2 USDC par mois au rythme récent de HLP, jusqu'à ≈ 0,7 si HLP revient à sa moyenne longue. Aucune garantie, et ce n'est **pas un revenu** : c'est un compte fictif.

### 30/11, 13:30 — remises de frais (Survie 12), chiffrées sur le compte V2

Barème officiel lu le 30/11 (documentation Hyperliquid, page « Fees ») : contrats 4,5 bps preneur / 1,5 bps passif ; comptant 7 / 4 ; paliers de volume à partir de 5 M$ sur 14 jours ; réduction par staking de HYPE à partir de plus de 10 HYPE (−5 %) ; remise passive négative seulement au-delà de 0,5 % du volume passif de toute la place.

| Portage V2 (2 coins, 20 USDC de notionnel) | Par aller-retour | Sur un an (≈ 15 changements, rythme de la règle gelée) |
|---|---|---|
| Ordres preneurs (frais du gel : 27 bps) | 0,054 USDC | 0,81 USDC |
| **Ordres passifs (11 bps)** | **0,022 USDC** | **0,33 USDC** |
| Staking de plus de 10 HYPE (−5 %) | — | 0,04 USDC de moins, mais il faut immobiliser ≈ 650 $ de HYPE : sans intérêt à 100 USDC |

**Ce qui compte : passer en ordres passifs (règle Survie 8, déjà écrite) économise ≈ 0,5 USDC par an**, soit à peu près deux mois du gain attendu du compte. Les paliers de volume et les remises sont hors de portée d'un compte de 100 USDC.

### 30/11, 13:38 — une seule source par paramètre (Survie 46) et familles qui ont servi à un gain (Survie 47)

**Survie 46.** La source unique existe : `src/hl_observer/fees/hyperliquid_fees.py` (`nos_frais()`, `MIN_ORDER_VALUE_USD`). Relue contre le barème officiel du 30/11 : **identique** (paliers 0 à 6, contrats et comptant, remises de staking). Un test la fige désormais (`tests/test_executabilite_petit_compte.py`).
- Mais **36 fichiers** d'outils ou de rejeu recopient leurs propres frais en dur (souvent « 9 », « 11 », « 12 » ou « 19 » bps aller-retour, écart du carnet compris). Ce sont des études closes : les modifier changerait des résultats archivés, donc je les laisse et je les signale.
- **Règle pour tout nouvel outil : lire `nos_frais()` et `MIN_ORDER_VALUE_USD`, ne jamais recopier un chiffre.** Appliquée aujourd'hui à `tools/executabilite_petit_compte.py`.

**Survie 47.** Aucune piste n'a de gain prouvé, donc aucune famille de données n'a « servi à un gain ». Les deux pistes du compte V2 lisent :
- HLP : `vault_portfolio` (courbes publiées du vault) ;
- portage : `funding_history` et les prix comptant et contrat lus en direct (API publique, lecture seule).

Les familles fines (carnets, transactions, liquidations, ordres des leaders, explorateur) ont servi à **réfuter** plus de 80 idées, ce qui est aussi leur utilité.

### 30/11, 13:39 — battement de cœur par composant (Survie 43) : le certificateur ne tourne plus depuis 22 h

`tools/battements.py` (lecture seule) donne, pour chaque morceau du bot, l'âge de sa dernière écriture comparé à son rythme normal. Premier passage :
- Collecteurs, passage quotidien, compte PAPER V2, suivis, compteur d'erreurs, revue : **OK**.
- **Certificateur du coffre : EN RETARD**. Dernière passe terminée normalement le 29/11 vers 15 h 30 (code 0, 99,98 % de couverture), aucun certificateur en marche depuis.
- **Conséquence :** le labo lit le coffre certifié, donc tout ce qui a été collecté depuis 22 h n'y est pas encore. C'est pourquoi le suivi volume 4 h s'arrête au 28/11 et pourquoi HLP n'a pas encore de point après son gel.
- **À faire par Florent :** lancer `CERTIFIER_EN_CONTINU.cmd`. Je ne lance pas moi-même les programmes de collecte ou de certification.

### 30/11, 13:40 — Survie 45 : tests du grand livre et du risque, 362 verts, 11 rouges (moteur PAPER, non modifié)

53 fichiers de tests dont le nom contient ledger, risk ou risque, en un seul passage : **362 verts, 11 rouges**. Aucun ne touche les fichiers modifiés aujourd'hui (outils de recherche et compte PAPER unique seulement).

| Tests rouges | Cause lue dans l'erreur |
|---|---|
| `test_engine_risk_budget` (2), `test_risk_guards_no_limbo` (6 sur 7) | La garde **PAPER_CAPITAL_CONTRACT_MISMATCH** refuse d'abord : les montages de test utilisent un capital différent du contrat PAPER de 100 USDC. Les gardes qu'ils veulent prouver (corrélation, budget de trades, sortie à perte garantie) ne sont donc jamais atteintes. |
| `test_risk_guards_no_limbo[paper_trading]` | Le module `cross_venue_execution` n'est ni appelé en production ni déclaré mort : il faut le brancher ou l'enterrer. |
| `test_paper_engine_ledger_wiring` | `TypeError: 'NoneType' object is not subscriptable` dans la projection du grand livre PAPER. |

Ces fichiers sont dans le moteur PAPER, où Codex écrit aussi : **je ne les modifie pas sans accord.** Le premier groupe se répare probablement en alignant le capital des montages de test sur le contrat, mais il faut le décider en connaissant l'intention de ces tests.

### 30/11, 13:48 — ⭐ **écart de funding Hyperliquid–Binance en position FIXE : le critère déclaré est atteint**

Piste issue de la veille (Lau, SSRN 6993978), lancée sur « Fini tous les chantiers ». Règle déclarée avant mesure (`DECLARATION_PORTAGE_ENTRE_PLACES_FIXE`, `tools/portage_entre_places_fixe.py`) : **toujours vendeur du contrat sur Hyperliquid, acheteur du contrat sur Binance**, parts égales, univers figé d'avance (BTC, ETH, SOL, XRP, DOGE, BNB, ADA, LINK, AVAX, LTC), sans rotation, frais seulement quand un coin entre ou sort. Mêmes données que la règle close du matin (funding et prix Hyperliquid de nos relevés, Binance de l'archive officielle).

| Règle | Net par semaine | t | 2024 | 2025 | 2026 | Par an (notionnel) | Sur 100 USDC par mois |
|---|---|---|---|---|---|---|---|
| **10 grandes, fixe** | **+6,7 bps** | **5,42** | +8,2 (t 3,47) | +10,0 (t 5,8) | +2,1 (t 0,87) | 3,5 % | ≈ 0,29 USDC |
| BTC + ETH seuls | +7,6 bps | 7,95 | +7,7 | +10,8 | **+5,1 (t 4,61)** | 3,9 % | ≈ 0,32 USDC |
| Tous les coins communs | −15,2 bps | −0,76 | +6,9 | +6,1 | −67 | perd | — |

- 116 semaines investies (depuis août 2024), **87 % de semaines gagnantes**, pire recul **1,04 %**, aucun coin au-dessus de 14 % du gain.
- **Critère déclaré atteint** : net > 0 avec t ≥ 3, positif en 2025 et en 2026, gain réparti. Le t de 5,4 passe aussi le seuil global d'environ 3,7.
- Pourquoi ça marche quand la règle du matin échouait : position **fixe** sur les **grandes** cryptos, donc presque aucun frais (0,7 bps par semaine contre 23). Sur les petits coins, des jetons différents sous un même nom et les changements font tout perdre.
- **Les limites, honnêtement :**
  - c'est petit (environ 3,5 % par an), du même ordre que le portage couvert, et **plus faible en 2026** (+1,1 % par an pour les 10 grandes, +2,6 % pour BTC + ETH) ;
  - c'est sous l'hypothèse de coût du capital de 4 % par an (Survie 34) ;
  - il faut un **compte Binance pour les contrats** en plus d'Hyperliquid ; leur disponibilité pour un particulier en France est à vérifier ;
  - à 100 USDC, il faut 10 USDC par jambe : 10 coins prennent tout le compte, BTC + ETH demandent 20 USDC.
- **Suivi PAPER gelé** (`PORTAGE_ENTRE_PLACES_FIXE_GEL.json`), calculé chaque jour dans le passage quotidien sur **nos propres relevés** (`venue_dispersion`), frais d'entrée et de sortie compris. **Séparé du compte V2** : aucune part de capital sans décision de Florent. Il démarre dès que le certificateur aura rangé les données après le 29/11 à 14 h.

### 30/11, 13:51 — Labo 29 et 30 : essais effectifs (déjà là) et puissance à côté des rapports du moteur

- **Labo 29 :** le juge du moteur sait déjà estimer le nombre effectif d'essais (méthode de Li et Ji, `copy_vault_decouverte_stats.essais_effectifs_li_ji`), en option que le banc peut adopter. Rien à ajouter.
- **Labo 30 :** `tools/puissance_du_moteur.py` lit le dernier rapport du moteur **sans toucher au moteur** et écrit `decouverte/PUISSANCE_DU_DERNIER_RAPPORT.json`, chaque jour dans le passage quotidien.
- **Premier constat (rapport du 28/11, 232 cellules) : 48 cellules ont une moyenne positive, aucune n'est prouvable dans les 30 jours de suivi que le moteur exige.**
  - La meilleure (« suivre » à 12 h, fermetures contre la tendance : +45 bps par jour, bruit 210) n'a que 3,5 % de chances d'être prouvée en 30 jours ; il faudrait **317 jours**.
  - Les suivantes demandent de 347 à plus de 1 000 jours.
- Même leçon que pour les pistes du compte PAPER : à ce niveau de bruit, un suivi d'un mois ne tranche rien.

### 30/11, 14:04 — magasin : quatre tables d'événements (Labo 4, 10, 11, 12), et deux excès de mémoire arrêtés à temps

`tools/magasin_barres.py --evenements <brique>` range quatre familles du coffre en tables, une ligne par événement, avec reprise et sans zéro inventé. Les quatre briques sont aussi complétées chaque jour par le passage quotidien.

| Brique | Famille | Contenu | Lignes |
|---|---|---|---|
| `carnet_signal` | book_l2 | carnet à 5 niveaux au moment de chaque signal de leader : profondeur en dollars de chaque côté | en cours |
| `ordres_leaders` | leader_orders | ordres en attente de chaque vault, dollars par coin et par côté | 350 238 |
| `positions_vaults` | snapshot | positions de chaque vault (taille, prix d'entrée, levier) et état du vault | 16 297 439 |
| `mouvements_vaults` | vault_ledger | dépôts, retraits, transferts ; montant vide quand il est inconnu | 56 969 |

**Deux excès de mémoire, arrêtés avant de gêner les collecteurs :**
1. La brique des carnets gardait tout un gros fichier en mémoire avant d'écrire (8,2 Go). Elle écrit maintenant **par paquets de 100 000 lignes** et contrôle la mémoire à chaque paquet. Le défaut est corrigé **avant** que le passage quotidien ne le lance.
2. L'indicateur de stress chargeait tout le magasin des carnets d'un coup (8 Go). Il agrège maintenant **fichier par fichier**, avec un point de contrôle à chaque fichier ; un test vérifie que le résultat est le même.

Le garde mémoire (`tools/budget_memoire.py`) a aussi arrêté proprement une étude quand la machine est descendue sous 1,5 Go libres. **Leçon : un garde qui ne vérifie qu'entre deux étapes ne protège pas d'une seule étape énorme ; il faut des points de contrôle à l'intérieur des boucles.**

### 30/11, 14:06 — indicateur de stress (idée 77) validé comme alerte ; recherche automatique (Labo 49) : rien

**Indicateur de stress** (`tools/indicateur_de_stress.py`, déclaré avant mesure). Chaque heure, on prend la médiane, sur les coins d'Hyperliquid, de l'écart achat-vente rapporté à l'écart habituel du coin. On l'a mesuré sur 322 heures (14 jours) :

| Cas | Agitation de l'heure suivante | t (jours) |
|---|---|---|
| **Heure calme mais carnets élargis partout** | **103,5 bps contre 62,6** | **3,55** |
| Stress haut, toutes heures | 102,3 contre 62,2 | 2,45 |
| Témoin : heure déjà agitée | 92,3 contre 62,8 | 1,29 |

- **Critère déclaré atteint, comme alerte de risque, pas comme source de gain** : quand les carnets s'élargissent partout alors que les prix sont calmes, l'heure suivante est beaucoup plus agitée. C'est utile pour ne pas ouvrir de position à ce moment-là.
- Prudence : 10 à 14 jours seulement, à revoir chaque mois. Pic de mémoire : 0,26 Go.

**Recherche automatique** (`tools/recherche_automatique.py`, procédure déclarée avant de tourner). 8 signaux horaires (prime, funding, intérêt ouvert, retours, écart d'impact, surprise de volume), choisis sur les deux premiers tiers des jours puis testés une seule fois sur le dernier tiers :
- 19 jours (12 de choix, 7 de test) ;
- **aucun signal n'atteint |t| ≥ 3 au choix, donc aucun candidat** ;
- à relancer avec une nouvelle déclaration quand l'historique sera plus long. Pas chaque jour : ce serait regarder plusieurs fois le même test.

### 30/11, 14:14 — tests rouges du grand livre et du risque : cause trouvée, fichiers laissés intacts

- **Cause (lecture du code) :** le 28/11, la porte d'ouverture du moteur PAPER (`src/hl_observer/ui/fusion_persistent_adapter.py`, `_portfolio_open_refusal`) a reçu de nouvelles gardes, dans cet ordre :
  1. **PAPER_CAPITAL_CONTRACT_MISMATCH** : le capital de départ doit être exactement 100 USD, le contrat PAPER ;
  2. **PAPER_EQUITY_UNAVAILABLE** : une photo de la valeur du compte est exigée.
- Les tests `test_risk_guards_no_limbo` et `test_engine_risk_budget` montent encore un faux portefeuille de 1 000 USD sans photo de valeur : ils sont refusés **avant** d'atteindre ce qu'ils veulent prouver (corrélation, budget de trades, sortie à perte garantie, budgets par moteur).
- **Essai :** mettre ces montages à 100 USD, en gardant les proportions, lève la première garde mais pas la seconde. J'ai remis les deux fichiers **à l'identique** (vérifié octet par octet) : c'est la zone où Codex travaille, et la réparation demande de connaître l'intention de toute sa chaîne de gardes.
- **Pour réparer :** dans ces montages, capital = `PAPER_EQUITY_USD`, une photo de valeur fournie, et les montants divisés par 10.
- Restent aussi `cross_venue_execution` (module ni appelé ni enterré) et un `TypeError` dans `test_paper_engine_ledger_wiring`.
- **Les gardes sont justes ; ce sont les tests qui sont en retard. Aucun risque réel : rien ne trade.**

**Magasin :** la table `evenements_carnet_signal` est complète (1 024 fichiers ; dernier passage 109 s avec 0,23 Go de mémoire). `micro_l2` reste non lu : aucune piste ne le demande.

### 30/11, 14:18 — Labo 19, 21, 22 : trois contextes de plus pour chaque décision de leader, aucun ne passe

`tools/pistes_copie_evenements.py` (déclaré avant mesure, budget mémoire 5 Go, pic réel 1,7 Go). Chaque entrée de leader de la table du moteur reçoit le **dernier relevé antérieur** des nouvelles tables d'événements.

| Contexte | Meilleure lecture | t | Verdict |
|---|---|---|---|
| Position du leader déjà forte (≥ 20 % du vault, même sens) | suivre 4 h −2,7 bps ; contrer 4 h −20,8 | −0,37 / −2,84 | clos |
| Position nulle avant | — | — | non observable : les photos ne listent que les positions ouvertes |
| Ordres en attente du leader dans le même sens | contrer 24 h +102 bps | 1,58 (16 jours) | clos |
| Plus de 50 000 $ liquidés sur le coin dans l'heure | suivre 24 h +130 bps | 1,39 (13 jours) | clos pour l'instant ; trop peu de jours |

Aucune catégorie n'a un gain positif avec t ≥ 3. **La copie des leaders reste sans gain mesurable**, même avec ces contextes. Deux corrections de mémoire en chemin : les positions sont réduites sur leurs changements de **taille**, et les fichiers sont filtrés à la lecture.

### 30/11, 14:27 — idées 86, 87, 89 (contrats d'actions)

- **Idée 86, dérive du week-end** (`tools/derive_week_end_actions.py`, déclarée avant mesure). On utilise nos bougies à la minute des contrats `xyz`. Le mouvement du contrat entre le vendredi 21 h et le dimanche 22 h UTC se prolonge-t-il jusqu'au lundi 15 h, après l'ouverture de Wall Street ? Un seul week-end est complet dans nos données (13-16/11, 56 contrats) : suivre ce mouvement aurait fait **+263 bps net**. **Un week-end ne prouve rien : il faut plus de données.** Chaque nouveau week-end certifié s'ajoutera.
- **Idée 87, contrats à terme américains à leur réouverture :** nos relevés n'ont pas les contrats à terme du CME. **Non mesurable** sans source externe.
- **Idée 89, résultats d'entreprise hors séance :** il faut un calendrier des résultats. **Non mesurable** sans source externe.

### 30/11, 14:33 — idées 35 et 68 : listes publiques d'Hyperliquid (accord de Florent : « Oui, les deux »)

`tools/listes_publiques_hl.py`, chaque jour dans le passage quotidien, en lecture seule. Le classement public (environ 39 Mo) et la liste de tous les vaults (environ 14 Mo) sont rangés compressés dans `listes_publiques/<jour>/`, soit 5,7 Mo par jour.

- **Idée 68, tous les vaults :** un tableau quotidien de **9 480 vaults** (3 042 ouverts) : valeur, rendement affiché, fermé ou non, leader. Nos courbes n'en couvraient que 1 121. Les études de dépôt pourront s'étendre à tous les vaults à mesure que les jours s'accumulent.
- **Idée 35, meilleurs comptes hors vaults :** 20 comptes gelés aujourd'hui (`COMPTES_PUBLICS_GEL.json`). Ce sont ceux au meilleur gain du mois rapporté au capital, avec au moins 100 000 $ de capital et une rotation entre 1 et 200 : on écarte ceux qui n'échangent pas et les teneurs de marché. Chaque ouverture **après le gel** est copiée 6 minutes plus tard, tenue 4 h et 24 h, avec 11 bps de frais. Le test séquentiel tranchera après au moins 30 jours. Premier passage : l'API répond, une ouverture depuis le gel.
- **Défaut corrigé avant toute mesure :** le « rendement » publié par Hyperliquid est faussé par les dépôts (82 000 % pour un compte parti de presque rien puis alimenté), et des comptes sans aucun échange étaient retenus. Le premier gel est gardé, marqué périmé ; registre : `CORRECTION_COMPTES_PUBLICS_AVANT_MESURE`.
- **Prudence :** le classement est un palmarès du passé. Seul le suivi après le gel dira si ces comptes continuent de gagner, et la recherche publique montre que leur avantage se joue en secondes, pas en minutes.

### 30/11, fin d'après-midi — moteur (accord de Florent : « Oui, tout ») : grand livre, risque, prix du leader, clôture

- **Bug du moteur PAPER corrigé** (`src/hl_observer/ui/fusion_persistent_adapter.py`, `_day_pnl_pct`) : le verrou de gain journalier lisait `simulation_realized_pnl_usdt`, un attribut qui n'existe pas (l'état porte `_usdc`). Le PnL du jour valait toujours 0 : **le verrou ne pouvait jamais se déclencher**. Corrigé ; copie de l'ancien fichier gardée hors du dépôt.
- **Tests du risque remis d'aplomb** (`tests/test_risk_guards_no_limbo.py`, `tests/test_engine_risk_budget.py`, `tests/test_paper_engine_ledger_wiring.py`). Leurs données dataient d'avant les portes du 28/11 : capital de 1 000 au lieu de 100, aucune photo de valeur entièrement marquée, valeur non déclarée complète. Les données suivent maintenant le contrat PAPER de 100 USDC. Un test vérifie en plus que la projection **refuse de conclure** quand la valeur n'est pas complète.
- **`cross_venue_execution` déclaré** dans `src/hl_observer/risk/tombstones.py` (motif `REALISME_PAS_GARDE_FOU`). Ce module exécute en PAPER les deux jambes d'un arbitrage entre places. Il n'est appelé que par l'étage de recherche `mega_cablage.cross_venue_paper_stage` : c'est du réalisme, pas une protection. Le cliquet du test est daté : `paper_trading` passe à 10 tombes, 46 au total.
- **Résultat : 373 tests sur 373** passent pour le grand livre et le risque (53 fichiers). Zéro rouge (Survie 45).
- **Labo 27, « prix d'entrée du leader incohérent » : ce n'était pas la table.** `tools/decroissance_avantage_leader.py` divisait la colonne `entree`, un **instant en millisecondes** et non un prix, comme si c'était un prix : d'où les « centaines de bps ». La table du moteur n'a pas de colonne de prix du leader. Le mouvement avant l'entrée se mesure désormais depuis le prix de marché au dernier fill du leader (`t_last`). Les trois tests sont adaptés. La colonne « mouvement avant l'entrée » du 29/11 reste fausse : à refaire en relançant l'étude.
- **Labo 28, marqueur de clôture produit par les sources** (`copy_vault_decouverte_sources.py` : `fenetres_depuis_lignes`, `clotures_observees`, `fusionner_fenetres` ; `tools/decouverte_copyvault.py` : `_fenetres_du_shard`, sources v5).
  - Le juge n'admet une décision en preuve directe que si sa clôture a été observée. Rien ne l'écrivait, d'où une population de preuve vide depuis le 28/11.
  - **Seule preuve honnête :** un relevé REST complet du même leader, dont la fenêtre couvre [dernier fill, dernier fill + 5 min]. Ce relevé rend tous les fills de cette période. La clôture est datée à la fin de la fenêtre, jamais avant.
  - Les relevés vides ne laissent aucune trace. La clôture prouvée peut donc être plus tardive que la vraie, jamais plus tôt.
  - 4 tests (`tests/test_decouverte_sources_cloture.py`).
  - **⚠ Limite : effet nul aujourd'hui.** Le collecteur REST écrit la fenêtre sur chaque fill depuis le code du 29/11 (`5fbebcb`), mais celui qui tourne a été lancé avant : ni le ruban en direct ni les shards n'ont encore ce champ. Il faut **relancer le collecteur REST** (c'est Florent qui lance les collecteurs) pour que les clôtures apparaissent et que la preuve directe se remplisse.
- **Rouge hérité du moteur réparé : la campagne ne disait jamais « rien de neuf ».** L'empreinte de code de la table (`_modules_locaux_table`) prenait aussi les bibliothèques de l'interpréteur embarqué (`tools/python/`). Or celles-ci n'étaient comptées que si elles étaient déjà importées, et pyarrow ne l'est qu'à la première écriture de parquet. Deux passages identiques donnaient donc deux clés : la table était recalculée et la campagne relancée.
  - Seul le code du projet entre désormais dans l'empreinte ; les bibliothèques sont suivies par leur version (pyarrow ajoutée).
  - `tests/test_decouverte_copyvault_outil.py` : 24 tests sur 24.
  - Signe du défaut : **39 tables en cache (0,5 Go), dont des séries de copies au même nombre de lignes**. Rien n'est supprimé.
- **Labo 47, index des tables du moteur** (`tools/index_tables_moteur.py`, branché dans le passage quotidien). Il lit seulement les métadonnées parquet : lignes, colonnes, jours couverts, taille, reçu. Il désigne la table la plus récente qui soit lisible ; une table cassée est signalée, pas ignorée. Aujourd'hui : 39 tables, la courante a 275 986 décisions (jours 20675 à 20785). `table_courante()` est prête pour les 13 études qui trient encore les fichiers par date.
- **Survie 30, délai réseau et traitement : déjà dans chaque décision, mesuré sur la table courante** (275 986 décisions).
  - Réception réelle du dernier fill du leader : 10 / 88 / 284 / 513 s (p10 / p50 / p90 / p99).
  - Décision disponible : dernier fill + 360 s (5 min de regroupement + 60 s de retard supposé).
  - Puis **60 s de réaction** (réseau et traitement, `reaction_ms`), et l'entrée à la clôture de la **bougie d'une heure** suivante.
  - Au total, l'entrée simulée arrive **2 650 s (44 min) en médiane** après le dernier fill, dont 38 min dues à la seule granularité horaire. C'est très prudent : avec les barres à la minute du magasin, l'entrée pourrait avoir lieu vers 7 min.
  - Garde-fous : le test existant (`test_entree_du_replay_ne_precede_jamais_la_reception_du_groupe`) et un nouveau pour la clôture observée (l'entrée n'est jamais avant clôture + 60 s).
- **Labo 25, exécution passive dans le moteur : close par son plafond** (`tools/plafond_execution_passive.py`, déclarée au registre avant la mesure, `PLAFOND_EXECUTION_PASSIVE.json`).
  - Hypothèse la plus favorable : on retire tout le coût agressif (12,4 bps en médiane aller-retour) et on ne paie que 2 × 1,5 bps, comme si chaque ordre passif était servi sans sélection adverse.
  - Table courante, 275 986 décisions, statistique par jour (110 jours) :

    | Horizon | Copie agressive | Plafond passif |
    |---|---|---|
    | 4 h | −8,8 bps (t −4,1) | **+1,3 bps (t 0,6)** |
    | 12 h | −13,1 | −3,0 |
    | 24 h | −8,3 | +1,9 (t 0,4) |
    | 48 h | −13,6 | −3,3 |

  - Sur les seules décisions observées en direct (22 jours), le plafond est négatif partout.
  - **Verdict : même gratuite et toujours servie, l'exécution passive ne rend pas la copie rentable.** Le modèle passif (file d'attente, sélection adverse) n'est pas construit dans le moteur : il ne pourrait que baisser ce plafond.
- **Étude de décroissance relancée avec la correction** (`DECROISSANCE_AVANTAGE_LEADER.json` ; l'ancien résultat est gardé sous `…avant_correction_instant_pris_pour_un_prix_2026-11-30.json`). Colonne « avant » : mouvement du prix entre le dernier fill du leader et notre entrée, compté dans le sens du leader.
  - Toutes décisions (253 677) : **−11,1 bps (t −5,3)**. Le prix revient contre le leader avant qu'on entre : copier plus tard donne un meilleur prix que le sien.
  - Ouvertures agressives (3 055) : +5,2 bps (t 2,3). Là, le prix part dans son sens et on paie le mouvement.
  - Les horizons après l'entrée sont inchangés : environ 0 à tous les horizons, toujours sous le coût de 12,4 bps.
- **Labo 31 et 32 (réécrire « ouvertures », copiabilité, ordres et rétrospective en flux) : NON faits, par prudence.**
  - Ces études vivent dans `tools/etude_copiabilite.py` (2 455 lignes, zone de Codex).
  - Leur version actuelle ne peut pas tourner en entier sur cette machine : une réécriture ne pourrait pas être vérifiée contre elle sur toutes les données, seulement sur un sous-ensemble.
  - Garder les colonnes en catégories ne suffit pas : `prepare_fills` les reconvertit et trie dessus.
  - La bonne méthode : profiler la mémoire, filtrer les lignes par shard, et un banc d'égalité ancien/nouveau sur une semaine.
  - Leur question (la copie garde-t-elle de la valeur après observation ?) est déjà tranchée ailleurs. Le moteur la traite sur les mêmes 32,6 M de fills avec un pic de 1,6 Go, et la décroissance ci-dessus aussi.
- **Labo 40 et Survie 41, PAPER en direct :**
  - Les pistes gelées tournent en PAPER chaque jour dans le passage quotidien : compte V2 (50 HLP + 40 portage HYPE/ZEC, gelé le 30/11 à 13 h 28 ; premier relevé −0,04 USDC sur le portage, HLP non mesuré tant que le certificateur est arrêté), écart de funding entre places, comptes publics.
  - Faire traiter le compte du **moteur** avec le portage ou HLP contredirait la règle « CopyVault SEUL, jamais câblé à `CANONICAL_FAMILIES` ». Le moteur refuse d'ouvrir car aucun avantage n'est prouvé (Labo 39) : c'est le comportement voulu.
  - La piste la plus sûre est donc traitée en PAPER dans le compte unique, hors du moteur.
- **Labo 31 et 32, mis à jour le même soir (objectif « finir toutes les tâches ») : réglés autrement qu'en réécrivant.**
  - **Garde mémoire** dans `tools/etude_copiabilite.py` (`_garde_memoire`, réserve 1,2 Go, réglable par `ALINA_RESERVE_MEMOIRE_GO`). Elle est vérifiée à chaque shard chargé et entre les étapes d'« ouvertures ». En dessous de la réserve, l'étude s'arrête proprement avec le code 3, sans rien écrire, et ne peut plus affamer les collecteurs. 2 tests.
  - **Les quatre questions posées à la table du moteur** (`tools/etudes_copie_legeres.py`, règle déclarée au registre, `ETUDES_COPIE_LEGERES.json`, chaque jour dans le passage quotidien) : 20 Mo lus au lieu de 44,6 M de fills.
    - **Ouvertures agressives observées en direct** (2 880, environ 20 jours) : 4 h −14,4 bps (t −1,1) ; 12 h −14,4 ; 24 h −78 ; 48 h +21 (t 0,5). **Il faut plus de données.**
    - **Copiabilité, toutes les décisions observées en direct** (207 085, 21 à 23 jours) : 4 h −11,2 (t −8,4) ; 12 h −12,0 ; 24 h −19,1 (t −4,4) ; 48 h −38,3. **Pas d'avantage.**
    - **Rétrospective, décisions reconstruites** (68 901, 110 jours) : négative à tous les horizons. Sans verdict par principe : ces décisions sont flatteuses.
    - **Ordres en attente :** relu depuis `PISTES_COPIE_EVENEMENTS.json` (Labo 21, clos).
- **Suite complète du 30/11** (2 processus, 55 min) : **51 rouges, 18 547 verts**, 34 sautés. Le 29/11 : 67 rouges.
  - Un processus de test est tombé (« node down ») et pytest n'a pas pu écrire les noms des rouges à la fin.
  - Relance en mode détaillé (`suite_complete_v.log`) pour les trier un par un (Labo 43).
- **Relance détaillée de la suite :** arrêtée par Claude Code dès le départ, faute de mémoire sur la machine. Aucun résultat écrit. Elle ne sera relancée que sur le feu vert de Florent. Le tri des 51 rouges (Labo 43) attend donc cette relance.
- **Téléchargement d'octobre sans compte :** arrêté par Claude Code le 30/11 au soir, faute de mémoire sur la machine. Les fichiers déjà reçus sont gardés et la reprise repart de là. Il ne sera relancé que sur le feu vert de Florent, ou par lui avec sa clé (`TELECHARGER_CARNETS_AVEC_MON_COMPTE.cmd`).

### 30/11, soir — Labo 43 : tri des tests rouges (fait au premier plan, sans relancer la suite)

Méthode : rejouer les 67 rouges nommés du 29/11 (`rouges.txt`) au premier plan, en petits lots. Peu de mémoire, et l'arrêt automatique ne vise que l'arrière-plan.

- **23 sont déjà verts** : corrections du 29 et du 30/11.
- **14 sont réglés ce soir** : les tests sont mis en accord avec deux décisions déjà prises.
  - *Arbitrage entre places désactivé par le périmètre « CopyVault seul »* : `test_invariants_economiques`. L5 vérifie que le refus `DISABLED_BY_SCOPE` a bien lieu, ce qui est la forme la plus forte de « jamais d'ouverture ». Les 4 cas de L6 sont sautés avec un motif écrit : aucun aller-retour n'est possible.
  - *Notionnel plafonné à 100 $* : `test_cache_invalidation_complete` (2), `test_espace_versionne`, `test_lab_adverse_reel` (1 sur 2). Les valeurs de 300 et 999 $ passent à 30 et 99,5 $.
- **30 restent rouges, classés par cause** (aucun ne vient du code modifié aujourd'hui) :

  | Cause | Tests | Correction à faire |
  |---|---|---|
  | **Données de test d'avant les portes du 28/11 et le contrat de 100 USDC** (moteur PAPER) | `test_copy_vault_daily_loss_cap` (3), `test_grinder_preset`, `test_q265_runtime_flags_safe_defaults` (1,0 attendu 5), `test_status_get_is_pure_read_only` (valeur attendue 1 003 : époque 1 000 $), `test_ui_simulation_persistence` (2), `test_dashboard_v2_carry` (2), `test_lab_adverse_reel` (données jugées « non mesurables »), `test_copy_vault_latency_study`, `test_copy_vault_stressed_exit_slippage`, `test_copy_vault_book_index`, `test_v12_discovery_activity_forward` — **15** | Même réparation que pour le risque : capital de 100, photo de valeur entièrement marquée, valeur déclarée complète |
  | **Lanceurs `.cmd`** | `test_lanceurs_cibles_existantes` et `test_launcher_lifecycle` (`CERTIFIER_EN_CONTINU.cmd` appelle `Certificateur Coffre Fort.cmd`, nom à espaces, et n'enregistre pas la garde partagée), `test_lanceur_6_jours_couvre_le_registre` (le `.cmd` doit annoncer 19 collecteurs) — **3** | Corriger les `.cmd` puis les valider comme un double-clic |
  | **Hygiène du code** | `test_echec_silencieux` (5 `except: pass` dans `datasets/recensement_donnees.py`, modifié non commité, et `archive_gzip_blocs.py`), `test_invariants_architecture` (fichiers qui ont grossi : `copy_vault_decouverte` 899, `copy_vault_local_lab` 5 575…), `test_archive_gzip_blocs` (la signature de `_aiguiller` a changé) — **3** | Tracer les exceptions ; découper les gros fichiers ; aligner l'appel |
  | **État local des reçus et des données** (pas du code) | `test_asf_hvr_int_0821_0840` (2, REJECTED au lieu de PROVEN), `test_asf_rig_001_020` (rig_020, connu : il rougit sur l'état LOCAL), `test_campaign_adapter_diagnostics` (2, PARTIAL au lieu de COMPLETE), `test_lab_quant_matrix` (preuve Q021), `test_market_truth_pipeline`, `test_mega_cablage_real_logs_report` (2, HISTORICAL_REPLAY_ONLY au lieu de REEL) — **9** | Rejouer puis réécrire les reçus (méthode de [[receipts_rig020_et_catalogue_local]]) ; jamais en forçant le test |

- La suite du 30/11 comptait 51 rouges : environ 7 sont nouveaux et hors de la liste du 29/11. Leurs noms ont été perdus avec le processus tombé ; ils sortiront à la prochaine suite complète.
- **Labo 46, téléchargement d'octobre : décision de Florent (30/11 au soir), « je lance avec ma clé ».**
  - Il double-clique sur `TELECHARGER_CARNETS_AVEC_MON_COMPTE.cmd` (Bureau). Le fichier de clé est présent ; je ne l'ai pas lu.
  - Les 236 jours-coins déjà reçus sont gardés, la reprise repart de là.
  - Une fois le téléchargement fini : lancer l'étude déjà déclarée `tools/copie_vrais_prix_externe.py` (copie aux vrais prix des carnets externes).
- **Suite du tri, même soir : 14 rouges de plus réparés** (catégorie « données de test d'avant le 28/11 »). Chaque test est mis en accord avec une règle déjà en vigueur, sans affaiblir ce qu'il vérifie.
  - `test_copy_vault_daily_loss_cap` (3) : le faux exécuteur fournit une comptabilité complète (brut, frais, coûts, réserve) ; la perte nette reste −12 %.
  - `test_q265_runtime_flags_safe_defaults` : levier 1,0, comme le contrat « aucun levier » (le test attendait 5).
  - `test_grinder_preset` : 3 entrées de 30 $ sans levier (avant : 40 $ × 10).
  - `test_status_get_is_pure_read_only` : capital 100 ; une position sans prix de marque frais ne publie aucune valeur (fail-closed).
  - `test_ui_simulation_persistence` (2) : capital 100 (avant : 1 000 et 10 000, refusés à l'ouverture).
  - `test_dashboard_v2_carry` (2) : l'écran dit « carry désactivé par le périmètre », sans faux zéro.
  - `test_copy_vault_stressed_exit_slippage` : premier niveau du carnet aminci pour que la position de 50 $ marche toujours le carnet stressé.
  - `test_copy_vault_latency_study` : bps rapportés au notionnel du protocole.
  - `test_copy_vault_book_index` : le placebo n'a plus forcément le même nombre de trades, car l'admission dépend du capital restant.
  - `test_v12_discovery_activity_forward` : un relevé périmé perd ses points d'activité, règle du code du 26/11.
  - Un `except: pass` silencieux de `archive_gzip_blocs.py` est désormais compté (`_noter_echec`).
  - Les 15 fichiers repassés ensemble : 133 verts, 4 sautés (motif écrit), 2 rouges attendus.
- **Il reste 16 rouges, tous classés, aucun ne vient du code d'aujourd'hui :**
  - **1, données de test :** `test_lab_adverse_reel::test_stress_adverse…` demande des reçus de coûts mesurés (sélection adverse, latence, impact résiduel, fraîcheur du carnet). Les événements synthétiques ont maintenant la provenance des prix de marque, mais pas ces reçus.
  - **3, lanceurs `.cmd` :** à corriger puis valider par un double-clic, ce qui lancerait le certificateur (c'est Florent qui le lance).
  - **3, hygiène :**
    - 4 `except: pass` dans `recensement_donnees.py` ;
    - `_aiguiller` dans `sceller_coffre_local.py`. Ces deux fichiers sont en cours de modification par quelqu'un d'autre et non commités : je n'y touche pas.
    - Fichiers géants à découper.
  - **9, état local des reçus :** à rejouer puis réécrire, jamais en forçant le test.
- **Tri, suite (30/11 au soir) : 5 rouges de plus réglés.**
  - **Lanceurs (3).**
    - `LANCER_COLLECTEURS_COPY_VAULT.cmd` affichait « 20 collecteurs actifs » alors que le gardien en lance 19. Seuls 2 octets changent (« 20 » devient « 19 ») ; fins de ligne Windows et encodage intacts, vérifiés par comparaison d'octets. ⚠ Pas validé par un double-clic : il lancerait les collecteurs, c'est Florent qui les lance.
    - `CERTIFIER_EN_CONTINU.cmd` était correct. Le test lisait mal un nom entre guillemets avec espaces (« Fort.cmd »), et il ne connaissait pas un alias qui ne fait qu'appeler un lanceur gardé. Les deux tests ont été corrigés. 18 tests sur 18.
  - **Étude adverse (1).** Le carnet synthétique porte maintenant la provenance des prix de marque. Le test vérifie qu'aucun stress ne fabrique un chiffre quand le brut n'est pas mesurable.
    - ⚠ **Constat :** le rejeu MegaCablage ne fournit jamais les coûts mesurés (sélection adverse, latence, impact résiduel, fraîcheur du carnet). **Le labo de recherche `lab_recherche` rend donc « non mesurable » sur toute donnée**, réelle comprise, tant que ces coûts n'y sont pas branchés. C'est voulu (fail-closed), mais aucun chiffre ne peut en sortir aujourd'hui.
  - **Faux rouges :** une suite complète au premier plan, en lots de moins de 10 minutes, avance trop lentement (20 % d'un lot en 9 min, collecteurs actifs). Les 2 « nouveaux » rouges qu'elle a sortis passent seuls : ils avaient été coupés net par la limite de temps.
- **Reçus (9 rouges) :** `tools/revalider_receipts.py` est lancé. 392 reçus sont périmés, en 70 groupes de tests. Le registre est sauvegardé avant tout. Un reçu n'est rafraîchi que si ses tests passent ; sinon il est marqué `REVALIDATION_FAILED`.
- **Tri, fin (30/11 au soir) : les 9 rouges « reçus » sont réglés.** Ma première classification était fausse pour 8 d'entre eux : ce n'était pas l'état des reçus.
  - **Reçus :** `tools/revalider_receipts.py` a rejoué les tests de 392 reçus périmés : 391 rafraîchis, 1 échec ; puis, après mes dernières retouches de tests, 21 rafraîchis et 0 échec. Registre sauvegardé dans `runtime/roadmap/backups/`. **rig_020 passe.**
  - `test_mega_cablage_real_logs_report` (2) : renommage voulu du 29/11, un rejeu de logs réels est `HISTORICAL_REPLAY_ONLY` et jamais une preuve.
  - `test_market_truth_pipeline` : 100 $ plus les frais dépassaient le capital de 100 USDC (`CAPITAL_AVAILABLE_EXCEEDED`). Montants passés à 40 et 20 $.
  - `test_asf_hvr_int_0821_0840` (2) : l'empreinte de test `"p" * 64` n'est pas hexadécimale (contrôle durci), remplacée par `"e" * 64`.
  - `test_campaign_adapter_diagnostics` (2) : le paquet de test reçoit le rapprochement des trames et le bilan d'admission que la publication exige maintenant.
  - `test_lab_quant_matrix` : 7 références de tests collées à leur résultat (« fichier : 45 passed ») dans `LAB_QUANT_120_CHANTIERS.json`, découpées en chemins plus une note. Rien n'est perdu.
- **Un rouge causé par moi, corrigé :** `test_etude_source_de_prix` lisait le code de `main()` dans `etude_copiabilite.py`. Ce code vit maintenant dans `_main()` depuis l'ajout de la garde mémoire ; le test lit `_main`.
- **Suite complète :** au premier plan, en lots, elle n'avance pas assez vite (tests de 3 à 8 minutes sous la charge des collecteurs). Les rouges qu'elle sortait (`test_conduire_labo_par_tranches`, `test_capacite_parallele`, `test_audit_perimetre_et_horloges`, `test_decouverte_copyvault_outil`, `test_pas_de_nouvel_orphelin`, …) passent tous seuls, ou ne font que dépasser le temps. Ce sont des coupures sous charge, pas des défauts. C'est sans doute l'origine des environ 7 rouges sans nom.
- **Bilan des 67 rouges du 29/11 : 64 réglés. Il en reste 3, d'hygiène,** et aucun n'est réglable sans toucher au travail d'un autre :
  - `test_echec_silencieux` : 4 `except: pass` dans `datasets/recensement_donnees.py`, en cours de modification et non commité par un autre agent ;
  - `test_archive_gzip_blocs::test_aiguillage…` : `_aiguiller` dans `tools/sceller_coffre_local.py`, même situation, avec le code mort F821 déjà signalé ;
  - `test_invariants_architecture::test_pas_de_nouveau_fichier_geant` : des modules du moteur ont dépassé leur plafond de lignes. Il faut les découper ; remonter le plafond pour faire taire le test est interdit.
- **2 rouges d'hygiène de plus réglés (30/11, tard).**
  - Les 4 `except: pass` de `recensement_donnees.py` étaient dans le code **commité**, pas dans les modifications en cours d'un autre agent. Ils sont désormais comptés (`_noter_echec`), sans toucher aux lignes non commitées. `test_echec_silencieux` : vert.
  - `test_archive_gzip_blocs` appelait `_aiguiller(args, 0)` : la signature commitée ne prend qu'un argument, et `test_certification_en_continu` l'appelle déjà ainsi. Appel aligné, 25 tests sur 25.
- **Reste 1 rouge sur les 67 : `test_pas_de_nouveau_fichier_geant`.** 15 modules dépassent leur plafond de lignes, pour environ 2 500 lignes en trop au total (`copy_vault_local_lab` +631, `copy_vault_executable` +503, `copy_vault_v21_frozen` +457, `recensement_donnees` +383, `copy_vault_decouverte` +99…).
  - La seule correction honnête est de **découper ces modules**, en préservant chaque point que les tests remplacent par des faux (par exemple `V21.cv.execute_metaorder`).
  - C'est un chantier à part entière, à faire module par module avec la suite verte entre chaque étape. Ni ce soir, ni sous la charge des collecteurs.
- **Décisions de Florent (30/11, tard) :**
  - **Suite complète : relancée maintenant**, en mode détaillé pour que les noms des rouges soient écrits au fil de l'eau, avec 2 processus et une limite de 600 s par test (au lieu de 300 : les tests lents ne seront plus coupés à tort sous la charge).
  - **Modules trop longs : on garde ce rouge.** Le découpage est un chantier à part, dans la zone de Codex.
  - **Téléchargement d'octobre :** Florent le lance avec sa clé. Une attente surveille `MANIFESTE.json` (champ `dernier_bilan`). Une fois le téléchargement fini, lancer l'étude déclarée `tools/copie_vrais_prix_externe.py`.
- **30/11, tard :** la suite complète relancée et l'attente de fin du téléchargement ont été **arrêtées toutes les deux par Claude Code faute de mémoire**, avant le moindre résultat. Ni l'une ni l'autre ne sera relancée sans un nouveau feu vert. Le téléchargement n'a pas commencé : toujours 236 fichiers sur 1 200.

### 30/11, nuit — suite complète vérifiée, au premier plan (feu vert de Florent : « Maintenant »)

- **Méthode.** La suite en arrière-plan était coupée par Claude Code dès que la mémoire baissait. Elle a donc tourné **au premier plan, par tranches de moins de 10 minutes**, avec trois pilotes en parallèle (`pilote_suite.py`, dans le dossier temporaire de la session). Chaque pilote a sa file de fichiers, reprend là où il s'est arrêté, et écrit le statut de chaque test au fil de l'eau. Un fichier qui bloque seul une tranche est mis de côté puis rejoué seul.
- **Résultat : 21 324 tests verts, 57 sautés, 1 « échec attendu » (xfail), 11 rouges.** Parmi ces 11 :
  - 7 dans `test_conduire_labo_par_tranches`. Sans gouverneur injecté, la conduite lisait la **vraie** mémoire de la machine : sous charge, elle mettait en pause et les tests rougissaient selon l'état du PC. Un fixture leur donne désormais une RAM saine par défaut, sauf au test qui vérifie justement le vrai gouverneur. 45 tests sur 45.
  - 3 d'encodage (`test_backtest_legacy_scope`, `test_copy_vault_campaign_scope`, `test_hypersmart_code_first_cli`) : sous-processus Python dont la sortie contient des accents. Sans encodage imposé, `stdout` revient à `None` quand pytest tourne en mode UTF-8. UTF-8 imposé des deux côtés ; verts dans les deux modes. 37 autres fichiers ont des appels du même type, mais leur sortie est en ASCII : non modifiés.
  - 1 gardé, `test_pas_de_nouveau_fichier_geant` (choix de Florent : pas de découpage des 15 modules).
- **Tests très lents** rejoués seuls : `test_quality_gates_report_is_safe` et `test_quality_gates_cli` (7 min 22 chacun), `test_explain_decision_commands`, `test_dynamic_async_callables…`, `test_dynamic_literal_branches…` : verts. `test_dynamic_cli_and_argparse_paths…` dépasse 10 min sous la charge et tourne seul avec 30 min de marge.
- **Erreur de ma part, réparée :** mes scripts écrivaient avec `Path.write_text`, qui met des fins de ligne CRLF sous Windows. 52 fichiers étaient passés de LF à CRLF (`core.autocrlf=false`, donc tels quels dans Git). Ils sont remis en LF, avec une copie de sauvegarde ; leurs diffs ne montrent plus que les vraies modifications. Leçon en mémoire.
- **Reçus :** 71 périmés par ces corrections, rejoués : 71 rafraîchis, 0 échec, 0 restant.
- **Dernier test très lent** (`test_dynamic_cli_and_argparse_paths_are_finite_and_offline`, plus de 10 min sous charge) : lancé seul en arrière-plan avec 30 min de marge, puis **arrêté par Claude Code faute de mémoire** avant la fin. Pas de verdict ; il ne sera relancé que sur le feu vert de Florent. Les autres tests lents de son fichier sont verts.

### 30/11, nuit — CryptoHFTData : le maximum du site et le maximum utile

- **Site** (documentation officielle, lue le 30/11) : Hyperliquid, perpétuels et spot, **depuis le 29/09/2025** jusqu'à l'heure close la plus récente, soit environ 427 jours. Chaque heure est publiée environ 15 min après sa clôture. **Compte gratuit : aucune limite de débit**, plus un accès direct à leur stockage ; sans compte : 60 fichiers par minute et par adresse IP.
- **Maximum utile pour nos études :** la table du moteur a des décisions de leaders sur **111 jours (10/08 → 28/11/2026) et 315 coins**. Part des décisions couvertes selon les coins gardés (les plus actifs) :

  | Coins gardés | Part des décisions |
  |---|---|
  | 40 | 53,9 % |
  | 60 | 66,8 % |
  | 100 | 82,5 % |
  | 150 | 91,8 % |
  | 200 | 96,4 % |

  Les carnets d'avant le 10/08 ne serviraient à aucune décision.
- **Recommandation : 111 jours × 100 coins**, environ 11 000 jours-coins et 24 Go en brut (moins sur le disque, une ligne par photo). En attente du choix de Florent ; le téléchargement d'octobre (30 jours × 40 coins) est toujours à 236 sur 1 200.

### 30/11, 21 h — envoi sur GitHub (demande de Florent) et diagnostic de POUSSER-GITHUB

- **Envoi fait avec `POUSSER-GITHUB.cmd`** (lancé comme un double-clic) : `statut=SYNCHRONIZED`. 145 fichiers de code commités et poussés sur `main` sans forcer (`88a988e`, local = GitHub). 62 chemins de données SAFE sont restés en local, hors du commit.
- Avant l'envoi : le contrôle du dépôt (E9, F63, F7, F82) passait sur les 218 fichiers Python modifiés depuis le 29/11. Le second `return` impossible à atteindre de `sceller_coffre_local.py` (F821) a été passé en commentaire, sans être effacé.
- **Où passent les 17 minutes** (journal `LAST_SYNC.json`, 160 commandes git) :

  | Étape | Appels | Temps |
  |---|---|---|
  | `ls-files` (« Inventaire Git cible ») | ×30 | 243 s |
  | `diff` (« Comparer les fichiers suivis ») | ×16 | 163 s |
  | commandes de contrôle | ×23 | 157 s |
  | push | ×1 | 131 s |
  | `status` (« Inventaire des modifications locales ») | ×7 | 77 s |

  Cause : l'index suit **1 947 249 fichiers, dont 1 894 887 sous `datasets/`**, contre environ 5 000 fichiers de code. Chaque commande relit les 2 millions d'entrées, soit 5 à 10 s à chaque fois.
- **Améliorations faites** (`tools/alina_git_code_sync.py`, 143 tests sur 143, dont 5 nouveaux dans `tests/test_alina_git_code_sync_robustesse.py`) :
  - **Une seule reprise** quand git n'a pas pu démarrer (Windows 0xC0000142, appel de moins de 5 s, aucune sortie). Rien n'a été exécuté, donc la reprise est sans risque. Tout autre échec remonte tel quel.
  - Les codes Windows connus sont traduits en clair, au lieu de « aucun détail Git récupéré ».
  - Un chemin `--git` relatif est résolu ; avant, le moteur échouait sur `WinError 2` sans explication.
- **Amélioration proposée, non faite** (chemin critique de l'envoi) : diviser par environ 3 le nombre de relectures complètes de l'index. Il faudrait un seul `ls-files` par état de l'index, filtré en Python, au lieu de lots de 150 chemins, et regrouper les `diff`. Gain attendu : environ 8 à 10 minutes par envoi. À faire comme un chantier à part, avec ses tests, en vérifiant que la sémantique des chemins (dossiers, motifs) reste exactement la même.

### 30/11, 21 h 30 — CryptoHFTData : téléchargement MAXIMAL et certification EXTERNE (demande de Florent)

- **Ce que le site publie pour Hyperliquid** (leur liste publique `api.cryptohftdata.com/v1/symbols`, relue à chaque lancement) :

  | Marché | Types publiés | Symboles |
  |---|---|---|
  | `hyperliquid_futures` | prix de marque, funding et oracle (`mark_price`) ; intérêt ouvert ; transactions ; carnets L2 complets | 470 chacun |
  | `hyperliquid_spot` | `mark_price` | 368 |
  | | transactions | 352 |
  | | carnets | 367 |

  Pas de « ticker » ni de liquidations : Hyperliquid n'a pas de flux public pour ça. Archive depuis le 29/09/2025, soit 427 jours au 29/11/2026. Compte gratuit : aucune limite de débit.
- **`TELECHARGER_TOUT_HYPERLIQUID_CRYPTOHFTDATA.cmd`** (Bureau ; validé comme un double-clic en mode `--plan`, qui ne lit pas la clé et ne télécharge aucune donnée) → `tools/telecharger_cryptohftdata_max.py`.
  - **Rangement :** fichiers gardés octet pour octet, un ZIP par (marché, type, jour) sous `externe_cryptohftdata/brut/`, avec un `MANIFESTE.json` (SHA-256 et taille de chaque fichier, heures absentes, erreurs réseau consignées et jamais prises pour des absences).
  - **Ordre :** `mark_price` → intérêt ouvert → transactions → carnets ; spot ensuite. Toujours des jours récents aux anciens.
  - **Fenêtre de cotation** de chaque symbole trouvée par dichotomie : aucune requête pour les jours où il n'existait pas.
  - **Sécurité :** reprise sans rien refaire ; écriture atomique ; arrêt propre sous 120 Go libres ; arrêt au premier refus de la source.
  - **Volume :** plusieurs centaines de Go, sans doute plus que les 395 Go disponibles au-dessus de la réserve. La garde arrête proprement et garde le plus utile.
- **Certification EXTERNE** (`tools/certifier_externe_cryptohftdata.py`, appelée automatiquement à la fin du `.cmd`).
  - Vérifie l'intégrité du ZIP, la SHA-256 et la taille de chaque fichier, sa lecture en Parquet (zstd compris pour les objets d'avant le 19/08/2026), des horodatages dans leur heure (unité reconnue s/ms/µs/ns), un symbole conforme, et consigne le schéma par type.
  - Verdict `CERTIFIE_EXTERNE` ou `ANOMALIES`, palier **EXTERNE**, `jamais_safe: true`. Règle de Florent : une source externe se valide à part et n'est jamais comptée comme un historique reçu par Alina.
  - 9 tests (`tests/test_telecharger_cryptohftdata_max.py`, `tests/test_certifier_externe_cryptohftdata.py`) sur de vrais fichiers Parquet : sain, altéré, hors de l'heure, mauvais symbole, zstd.
  - Pour l'intégrer au certificateur principal avec une étiquette EXTERNE, il faudra une décision et un chantier à part : le coffre d'Alina ne doit jamais mélanger les deux.
- **Test très lent vérifié :** `test_dynamic_cli_and_argparse_paths_are_finite_and_offline` est **vert**, mais met 52 min sous la charge des collecteurs. À alléger (amélioration notée).
- **Vérification finale (30/11, 22 h).** J'ai rejoué tous les tests touchés par ce qui a changé depuis la dernière suite complète : 25 modules modifiés, donc 106 fichiers de tests (les tests modifiés et ceux qui importent ces modules).
  - Résultat : **1 398 verts**, 7 sautés, 2 rouges. Le premier rouge est `test_pas_de_nouveau_fichier_geant`, gardé par choix de Florent. Le second est `rig_020` : 51 reçus étaient périmés, parce que l'autre agent a modifié `sceller_coffre_local.py` après l'envoi. Revalidés en rejouant leurs tests : 51 rafraîchis, 0 échec ; `rig_020` est vert (20 sur 20).
  - **Restent hors de ma main :** le lancement du `.cmd` maximal avec la clé de Florent ; la décision sur le découpage des modules trop longs ; les modifications en cours de l'autre agent dans `sceller_coffre_local.py` (prochain envoi).
- **30/11, 22 h 30 — lanceur racine `TELECHARGER_TOUT_CRYPTOHFTDATA.cmd`** (demande de Florent : « je n'ai pas le cmd à la racine »). Même gabarit que `COFFRE_DONNEES_EXTERNES.cmd` : garde de cycle de vie, Python embarqué, `%*` transmis, clé lue depuis `%USERPROFILE%\.alina_secrets\`, puis certification EXTERNE.
  - Déclaré aux **quatre endroits** (`ENTRYPOINT_ROLES`, `ROOT_SUPPORT_ENTRYPOINTS`, le test de politique, le registre de `tools/tester_cmds.py` : `--plan --hors-ligne` en `sur`, le téléchargement en `danger`). Le décompte de `test_launcher_lifecycle` passe à 15.
  - Validé comme un double-clic en `--plan --hors-ligne` (sans réseau, sans clé) : 374 tests sur 374 (lanceurs, topologie, harnais, téléchargement, certification).
  - Piège évité : ma première version, écrite avec des chaînes Python non brutes, transformait `tools\telecharger` en tabulation et `\reports`, `\facteurs`, `\brut` en caractères de contrôle. Vérification octet par octet ajoutée, puis régénération avec des chaînes brutes.
- **Téléchargeur amélioré :** `--hors-ligne` pour le plan ; les fenêtres de cotation sont enregistrées tous les 20 symboles, au lieu d'une seule fois à la fin de chaque marché.
- **Relation avec `COFFRE_DONNEES_EXTERNES`.** Ce pipeline existant recoupe les sources externes avec nos données et ne verse au coffre, étiqueté EXTERNE, que ce qu'Alina n'a pas. Il **refuse les carnets externes** (pas d'heure de réception par Alina). Il promet aussi « aucune clé », d'où le lanceur séparé. Suite logique, à décider : brancher le funding, le prix de marque et l'intérêt ouvert de CryptoHFTData dans ce recoupement, comme Ironflow. Les carnets et les transactions restent dans leur réserve externe certifiée à part.
- Le téléchargement maximal a été **lancé par Florent à 22 h 20** depuis le Bureau : première étape en cours, chaque symbole est situé dans le temps.

### 30/11/2026 — Liaison des reçus AlinaSync et admission Certificateur → labo

- **Code courant observé :** `main`, `HEAD=origin/main=981e4b0b7c24d8aa5d8c6bbc5998b1f98534a3f0`. Le changement de contrat AlinaSync est présent sur le HEAD partagé. Une correction locale de style dans `tools/sceller_coffre_local.py` (imports triés et variable inutilisée retirée) reste non commitée.
- **Contrôle runtime en lecture seule :** `catalog/DATA_INDEX.json` SHA-256 `c1dcbc8e095b4a84a89336a0c3b23a3bd8e5fd4c478fd956ff45f6d8abd9c7b7`; `RESTORE_REPORT.json` et `UNPACK_REPORT.json` déclarent l'ancien SHA catalogue `6280142643d83a89ecd1606b49a4d1e06c825626e013447a6325f112f241a53b`. `SYNC_REPORT.json` est aussi ancien et ne lie pas les SHA exacts des reçus RESTORE/UNPACK.
- Les anciens reçus rapportent 1 792 577 shards restaurés et 15 456 JSONL déballés, mais ces nombres ne sont **pas admis comme état courant vérifié**. L'ETA retourne `restore_verified=false`, `unpack_verified=false`, `CATALOG_SHA_MISMATCH` et aucun compte vérifié. Aucun shard n'a été promu et aucun reçu runtime n'a été réécrit.
- **Contrat désormais câblé :** AlinaSync produit un UNPACK versionné avec compte de portée, disponibilité physique/streaming et SHA du reçu RESTORE; SYNC lie les octets exacts RESTORE et UNPACK au catalogue et reprend leurs compteurs normalisés. Le recensement/Certificateur et le pont Copy-Vault refusent les reçus absents, périmés ou divergents. L'extraction physique Copy-Vault reste distincte de l'ensemble SAFE restauré; SEAL_ONLY n'affirme jamais que des JSONL physiques existent.
- **Validation :** suites ciblées initiales — 500 passed, 9 skipped; après la correction de lint locale — 249 passed, 1 skipped. `py_compile` passe; Ruff ciblé (`E9,F63,F7,F821,F822,F823,F841,I001`) passe. Ces validations logicielles n'établissent ni la restauration physique de tout le catalogue ni une preuve économique.
- **Non exécuté volontairement :** AlinaSync complet, recensement/scellement Certificateur et rattrapage, afin de ne pas réécrire des données/reçus ni charger davantage le disque pendant que le dépôt montre de nombreux changements locaux de manifests/données. Le Certificateur reste manuel. Une nouvelle exécution officielle AlinaSync doit produire les reçus frais; le prochain lancement manuel du Certificateur vérifiera leur chaîne et leur présence physique.
- **Git/données :** aucune publication Git effectuée par ce checkpoint. De nombreux manifests/datasets locaux sont modifiés; ils n'ont pas été touchés. Aucun résultat PnL nouveau n'a été mesuré.
- **30/11, 23 h — le téléchargement lancé à 22 h 20 s'est arrêté pendant sa première étape**, sans rien écrire. La cause s'est affichée dans la fenêtre de Florent, que je ne vois pas.
  - Fragilité trouvée et corrigée : **la moindre erreur HTTP autre que 404 sur une seule sonde arrêtait tout**, comme un refus.
  - Désormais (`lecteur_robuste`) : seuls 401, 403 et 418 arrêtent, et sur 401 le jeton est d'abord renouvelé une fois. 429 : attente puis reprise. 5xx, 400, délais et coupures réseau : nouveaux essais, puis erreur consignée pour ce seul fichier (`ErreurFichier`) ; la recherche de la période de cotation passe à l'heure suivante. 12 tests.
  - Vérifié en direct, une requête par cas : les 270 symboles à deux-points (marchés d'actions et de matières premières, préfixes CASH, FLX, HYNA, IO, KM, MKTS, PARA, VNTL, XYZ) se téléchargent sous leur nom exact, et le préfixe est accepté dans les deux casses. Les « absents » sont des heures sans données, pas un bug de nommage.
- **1/12, 0 h — affichage du téléchargement refait** (remarque de Florent : « on ne sait pas ce qu'il se passe, pas d'ETA »).
  - En-tête et 3 étapes annoncées : (1) liste des symboles, chaque lecture et son résultat ; (2) période de cotation ; (3) téléchargement.
  - Pour les étapes 2 et 3, une ligne vivante : barre, pourcentage, fait/total, Go reçus, débit glissant sur 2 min, **temps restant**, disque libre, type et jour en cours.
  - État écrit dans `brut/ETAT_TELECHARGEMENT.json`, lisible sans voir la fenêtre. Plan des jours calculé d'avance (`plan_des_jours`), ce qui donne le total à faire. 15 tests.
- **1/12, 0 h 55 — téléchargement CryptoHFTData : la vraie cause de l'arrêt trouvée, réseau réécrit, relancé et surveillé.**
  - **Cause** (prouvée sans la clé) : l'API répond 302 vers un lien signé du stockage Cloudflare R2. urllib recopiait l'en-tête Authorization (le jeton) en suivant la redirection, et R2 refuse une double authentification (HTTP 400). Avec la clé, **chaque fichier présent échouait**, et seuls les absents (404) répondaient. D'où l'arrêt du 30/11 à 22 h 20, les tâches endormies et l'étape 2 muette.
  - **Preuve** : le lien signé lu sans en-tête renvoie 200 (Parquet), le même avec `Authorization` renvoie 400 `InvalidRequest`. Le même défaut existait dans `collecter_cryptohftdata.telecharger` : corrigé (`_RedirectionSansJeton`, qui retire le jeton quand l'hôte change).
  - **Mesures** (1/12) : fichiers horaires petits (prix de marque ~5 Ko, transactions 10 à 216 Ko, carnets 41 à 92 Ko). L'API met ~0,9 s à préparer chaque lien, le stockage répond en 0,05 à 0,1 s, un absent répond en 0,1 s. La vitesse vient donc du parallélisme. Les accès S3 directs ne se créent que dans le tableau de bord et expirent en 4 h : écartés pour un téléchargement de plusieurs jours sans surveillance.
  - **Nouveau réseau** (`ClientCHD`, `Regulateur`) :
    - redirection suivie à la main, stockage lu sans jeton, une session gardée ouverte par fil ;
    - parallélisme réglé seul, de 16 à 160 : il monte tant que le site suit, se divise par 2 avec une pause commune à la moindre saturation, respecte `Retry-After` et `RateLimit-*`, et ralentit si le site devient lent ;
    - erreurs notées dans `brut/ERREURS_RESEAU.ndjson`.
  - **Complétude** :
    - une période de cotation n'est enregistrée que si sa recherche n'a eu aucune erreur ;
    - chaque symbole est sondé sur le premier type qui le publie : l'ancienne version sondait tout sur les prix de marque, et un symbole publié seulement en transactions n'aurait jamais été pris ;
    - un jour écrit avec des heures en erreur est réparé au lancement suivant : fichiers recopiés du zip existant, seules les heures manquantes sont redemandées.
  - **Disque** : volume estimé ~687 Go pour ~420 Go utilisables, donc arrêt propre vers ~61 %. L'ordre est maintenant par type, les deux marchés ensemble, le plus léger d'abord. Avant, aucune donnée du comptant n'aurait été prise.
  - **Garde-fous** : un seul téléchargement à la fois (les tests ne comptent pas). La certification se reporte tant qu'un téléchargement tourne. Les temporaires d'une fenêtre fermée en pleine écriture sont nettoyés. La liste des symboles de moins de 24 h est reprise, et ses 12 lectures se font en parallèle.
  - **Affichage** : ligne vivante rafraîchie chaque seconde, jamais plus large que la fenêtre, avec barre, %, temps restant, compte, pause éventuelle et sa raison, débit et parallélisme. Une ligne s'affiche au début de chaque type. Le tableau du volume estimé par type est affiché au départ.
  - **Résultat en vrai** (relancé à 0 h 51 dans une fenêtre visible) :
    - étape 2 en ~1 min 30 : 839 symboles situés, 834 avec des données ;
    - étape 3 : 17,95 millions de fichiers horaires, environ 100 à 130 fichiers/s, temps de réponse 1,0 s, **0 erreur réseau**, processeur ~80 % d'un cœur, ~530 Mo de mémoire.
  - **Tests** : 32 au vert, dont un test de bout en bout sur un faux site qui, comme R2, refuse tout jeton envoyé au stockage.
- **1/12, 3 h 40 — suite complète repassée proprement** après la réécriture du téléchargeur. Trois pilotes au premier plan, en **priorité basse** : à 100 % des 16 cœurs, le téléchargement était tombé de 152 à 79 fichiers/s ; en priorité basse il est remonté à ~155/s.
  - Files : **21 299 verts**, 57 ignorés, 1 xfail, **0 rouge**.
  - Fichiers lents passés seuls : tombes (6), ui_routes (2), audit_cablage_modules (3), capacite_parallele (14), invariants_architecture (2 verts plus le rouge connu « fichier géant » dans `src/`, gardé par choix de Florent). Total **21 326 verts, 0 rouge nouveau**.
  - **Non passés, pour protéger les collecteurs** : `test_metagraph_and_quality_gates` (le garde l'a arrêté quand la mémoire libre est tombée à 1,5 Go) et `test_coverage_closure_dynamic_edges`. Ils demandent plusieurs Go libres ; à repasser quand la mémoire le permet, avec le même garde (il connaît le PID de son enfant et n'arrête que lui).
  - Découpe : `tools/cryptohftdata_reseau.py` (308 lignes) sorti du téléchargeur (794 lignes), pour respecter la règle n°13 des 800 lignes.
- **1/12, 13 h 50 — place disque : compression SANS PERTE de CryptoHFTData, en parallèle du téléchargement.** Demandes de Florent : « compressé et lisible », « compresser au maximum sans dégrader les données », « ranger pour que le labo les lise », « il ne faut casser aucun fichier », « pas limiter la taille mais compresser ».
  - **Disque** (inventaire en lecture seule, 1/12) : 368 Go libres sur 1,81 To. Gros postes : `runtime/reports` 219 Go (dont 127 Go CryptoHFTData), `.git` 179 Go, `runtime/recovery` 146 Go, `runtime/data` ≥ 99 Go, `AppData` 130 Go, `.gemini` 39 Go, `.codex` 38 Go, `runtime/coffre_certifie` 55 Go.
  - **Dans `.git`** : `gc.auto 0`, 1 814 paquets, ~2 millions d'objets non regroupés, 5 Go de paquets temporaires abandonnés (18 au 28/11). Ménage Git **proposé, non retenu** par Florent pour l'instant.
  - **Mesures de compression** (jours réels, chaque essai relu à l'identique) :
    - un jour récent de prix de marque passe de 45,7 à 5,2 Mo (×8,75) ;
    - le plus gros jour du comptant : ×1,8 ;
    - le plus gros jour du perpétuel : ×0,99, donc on garde l'original ;
    - carnets : ×1,22 au niveau 9, ×1,30 au niveau 15, ×1,32 au niveau 19 (trois fois plus lent) ; le niveau 22 ne fait pas mieux que 19 ;
    - les encodages « par différences » de Parquet font PIRE que dictionnaire + zstd ;
    - transactions : ×1,0 à ×1,03.
  - **`tools/cryptohftdata_compacteur.py`**, pour chaque jour :
    - vérification d'abord (empreintes du site, lecture, certification EXTERNE) ; un jour incomplet ou un fichier à l'empreinte fausse n'est jamais compacté ;
    - écriture d'un Parquet par jour (zstd 19, 15 pour les carnets), plus la colonne `heure_fichier` ;
    - **relecture et comparaison de chaque fichier horaire à l'identique** ;
    - seulement ensuite : manifeste du site gardé à côté (gzip), ligne d'index, retrait de l'original. Un Parquet pas strictement plus petit est jeté et l'original gardé.
  - **Fonctionnement** : arrêt possible à tout moment ; les temporaires d'un travailleur mort sont nettoyés ; un ZIP resté après un arrêt n'est retiré que si son empreinte correspond. Il tourne en continu à côté du téléchargement (fenêtre « Compression », priorité basse, 3 jours à la fois, pause sous 3 Go de mémoire libre). Le téléchargeur la lance s'il ne la trouve pas, et ne retélécharge jamais un jour compacté.
  - **Labo** : `charger(root, marché, type, debut, fin, symboles, colonnes)` donne le même résultat, jour compacté ou brut (test de bout en bout). `en_millisecondes` gère les horodatages (le site a changé d'unité en octobre 2026).
  - **Noms des symboles** : la liste du site écrit `KPEPE` et `XYZ:TSLA`, les données portent les vrais noms Hyperliquid `kPEPE` et `xyz:TSLA`. La recherche ignore la casse, et la certification ne compte plus une simple différence de majuscules comme anomalie (il y en avait 4 272 sur 8 568 fichiers un jour donné).
  - **Validation réelle** : le jour du 29/11 est COMPACTÉ, et le lecteur du labo redonne exactement les 1 023 162 lignes de l'original ; le jour du 02/02 est gardé brut (le compacté était plus gros de 0,3 %).
  - **Réorganisation** : `cryptohftdata_affichage.py` (ligne vivante partagée) ; le téléchargeur tombe à 635 lignes ; le certificateur n'importe plus le téléchargeur (plus de boucle d'imports). 43 tests au vert.
  - **Relancé à 13 h 51** : compression (902 jours, 133,7 Go bruts) puis téléchargement (intérêt ouvert, transactions, puis carnets jusqu'à la réserve disque, sans autre limite).
- **1/12, 14 h 05 — audit INDÉPENDANT du compactage**, demandé par Florent : « les données ne doivent pas être dégradées ». J'ai tiré au hasard 3 jours déjà compactés et dont l'original a été retiré, puis 12 fichiers horaires par jour. Chaque fichier a été retéléchargé du site en anonyme ; son empreinte SHA-256 est d'abord vérifiée égale à celle notée au téléchargement, puis il est comparé valeur par valeur au compacté. **36 fichiers sur 36 sont IDENTIQUES**, dont des symboles HIP-3 (`XYZ:…`, `HYNA:…`, `PARA:…`). Script : `audit_independant.py`, dans le dossier temporaire de la session.
- **1/12, 15 h 30 — « toutes nos données compressées via le certificateur » ; le coffre, source unique du labo.** Demandes de Florent : le certificateur doit compresser TOUTES les données, y compris CryptoHFTData ; vérifier que son propre coffre est compressé au maximum sans perte (« je m'en fous qu'il rescanne partout ») ; devenir le maître des données du labo, avec un rangement spécialisé ; « ne casse rien, tout doit être parfait ».
  - **Fait :**
    - `Certificateur Coffre Fort.cmd`, ÉTAPE 2bis : certification EXTERNE et compression sans perte de CryptoHFTData (`cryptohftdata_compacteur.py`), sans doublon si la fenêtre de compression tourne déjà. Bloc validé sous `cmd` ; 137 tests des lanceurs au vert.
    - Compacteur, réglage v2 (mesuré, relu identique) : dictionnaire seulement sur les colonnes très répétitives ; transactions ×1,03 → ×1,46, carnets ×1,32 → ×1,45 ; groupes de lignes d'environ 256 Mo (le gros jour du perpétuel passe de ×0,99 à ×1,10).
    - La version du réglage est notée dans l'index : un jour jugé avec un ancien réglage est retenté.
    - Couverture des jours entiers dans l'index (symboles complets 24 h sur 24, heures que le site n'a jamais publiées). 46 tests.
  - **Mesures en lecture seule (1/12) :**
    - coffre : 16 879 `.jsonl.gz` pour 50,8 Go. gzip niveau 9 ne gagne que +0,4 % (le coffre est déjà au maximum de gzip) ; **zstd 19 gagne +30,8 %** (~15,7 Go), mais c'est un changement de format (tous les lecteurs du coffre à adapter) et c'est lent (environ 1 Mo/s par cœur) ;
    - quarantaine en clair : 2 059 `.jsonl` pour 3,3 Go ;
    - `runtime/data` (parcours partiel) : 4 475 `.jsonl` en clair pour **63,9 Go**, 2,56 millions de `.jsonl.gz` de ticks pour 22,6 Go, 6 `.bak` pour 5,1 Go, 10 `.tmp` pour 1,2 Go ;
    - archives figées déjà compressées par le certificateur : 79,6 Go → 8,5 Go (×9,3).
  - **Refusé par sûreté :** `--reset` (vider les rubans vivants après scellage). Une ligne écrite entre le scellement et la troncature serait perdue (quasi-incident du 19/11). Les rubans se compressent par le circuit existant (session terminée → archive → `--compresser`).
  - **Plan suivant, à valider avec Florent :**
    - A. Un tiroir EXTERNE dans `COFFRE_INDEX.json`, plus un **catalogue du labo** (où est chaque famille, son format, sa période, son lecteur) et un lecteur unique pour le labo.
    - B. CryptoHFTData rangé physiquement dans le coffre (`runtime/coffre_certifie/externe/cryptohftdata/...`).
    - C. Quarantaine compressée par le circuit gzip par blocs existant.
    - D. Passage du coffre en zstd (+31 %), en mesurant d'abord les niveaux rapides et avec tous les lecteurs adaptés et testés.
- **1/12, 15 h 20 — le coffre devient la source rangée du labo (étapes A et B faites).**
  - **B, fait :** les jours CryptoHFTData compressés sont rangés DANS le coffre, tiroir EXTERNE : `runtime/coffre_certifie/externe/cryptohftdata/<marché>/<type>/<jour>.parquet`. Avant comme après : 342 Parquet, 342 manifestes, même octets (3 985 811 352) ; index fusionné sans perte. `ranger_dans_le_coffre()` n'écrase jamais rien et tourne à chaque démarrage.
  - **A, fait :**
    - `EXTERNE_INDEX.json`, écrit par le compacteur après chaque série : jeux, jours compressés ou encore bruts, période, volume, couverture en jours entiers, emplacement, lecteur.
    - **`tools/catalogue_labo.py`** écrit `CATALOGUE_LABO.json` (lecture seule sur les données) : pour chaque famille, le tiroir (SAFE_CLOUD, LOCAL, MARKET_TICKS_STORE, EXTERNE), l'origine (ALINA ou EXTERNE, jamais mêlées), l'emplacement, le format, la période, le volume et le LECTEUR. Il inscrit le tiroir EXTERNE dans `COFFRE_INDEX.json` après le scellement ; les autres tiroirs ont été vérifiés identiques à la sauvegarde.
    - `Certificateur Coffre Fort.cmd` gagne une ÉTAPE 2ter (catalogue), validée sous `cmd` ; 137 tests des lanceurs, 3 du catalogue et 18 du compacteur au vert.
  - **Premier catalogue réel : 49 familles.**
    - SAFE_CLOUD / ALINA : 18 familles, 142,9 Go ;
    - ticks / ALINA : 82,6 Go ;
    - LOCAL / ALINA : 22 familles, 45,5 Go ;
    - EXTERNE (CryptoHFTData) : 3 jeux, 129,8 Go ;
    - LOCAL / EXTERNE (IRONFLOW, à part) : 5 familles, 0,24 Go.
  - **Mémoire :** compression ramenée à 2 jours à la fois, avec pause sous 4 Go libres (il en restait 2,9 Go sur 34 ; les collecteurs passent d'abord).
- **1/12, 16 h 45 — le labo utilisé pour de bon : trois expériences sur les données neuves, et la fusion du rattrapage dans le certificateur.**
  - **Problème vu en utilisant le labo.** Le passage quotidien léger (`suivi_quotidien_labo.py`) a tourné, mais « 0 jour de suivi possible » : les bougies du coffre s'arrêtent au 28/11 alors que le gel du compte PAPER date du 29/11. Compte PAPER V2 : −0,05 USDC après 1 jour (coût d'entrée du portage ; preuve « trop tôt »). La cause n'est pas dans le labo : le coffre n'avait pas été rafraîchi (rattrapage puis certification).
  - **FUSION (demande de Florent : « le fusionner, mettre rattrapage dans certificateur », « dans le bon ordre »).**
    - `Certificateur Coffre Fort.cmd` est le seul lanceur, étapes numérotées : **1/5 compléter** (bougies et funding, `rattrapage_complet.py`) → **2/5 certifier et sceller** → **3/5 sources externes** (CryptoHFTData) → **4/5 catalogue du labo** → **5/5 plan du prochain rejeu**. Pourquoi cet ordre : on ne scelle pas un trou qu'une requête publique comble, on ne catalogue pas avant que le scellement ait reconstruit l'index, on n'annonce pas un plan sur un coffre périmé.
    - Nouveau : option `--rattrapage-tres-long` (12 h) ; un Ctrl+C ou un rattrapage déjà en cours sont expliqués à l'écran au lieu d'un avertissement vague.
    - `RATTRAPAGE.cmd` n'est plus qu'un renvoi vers le certificateur (texte d'origine conservé en commentaire, rien n'est effacé). Correspondance : défaut 6 h → `--rattrapage-long` ; `--court` → budget par défaut ; `--long` → `--rattrapage-tres-long` ; `--plan` → `--plan`. Un plan n'est jamais annoncé comme une certification.
    - Le certificateur ne lance toujours PAS le labo (test existant respecté).
    - Tests : `tests/test_fusion_rattrapage_certificateur.py` (9, dont l'exécution réelle du renvoi avec ses 5 combinaisons d'options) ; 206 tests des lanceurs, du certificateur et du rattrapage au vert. Validé en vrai : aide des deux lanceurs, puis `RATTRAPAGE.cmd --plan` dans une fenêtre visible.
  - **Expérience 1 — Labo 50, écart de funding entre deux bourses HIP-3 sur la même action** (`tools/etude_hip3_funding.py`) : 47 paires, 228 jours, 12 réglages, découpage 50/25/25. Test : +0,20 bps/jour à 10 bps de coût (t 0,55). **Close.**
  - **Expérience 2 — piste 86, dérive du week-end**, rejouée avec l'outil du labo (`derive_week_end_actions.py --externe`, règle et frais inchangés) sur **32 week-ends** au lieu d'un : suivre −51,7 bps (t −1,67), contrer +1,7 bps (t 0,05). **Réfutée.** Vérifié avant : le prix de marque reste à moins de 10 bps de l'oracle le week-end (pas de faux « retour » par prix en retard).
  - **Expérience 3 — portage couvert élargi** (`tools/etude_portage_elargi.py`), en cours :
    - recensement sur 7 dates : 123 paires « comptant + contrat » (84 jetons, 62 contrats), dont des actions tokenisées (`EQNVDA`, `EQMU`, `EQMETA`, `EQGOOG`…) face à des contrats HIP-3 ;
    - persistance du funding payé par les acheteurs : `xyz` 6 à 25 %/an, positif chaque mois depuis avril (91 à 93 % des heures positives sur GOOGL, META, AMZN) ; `io` 13 à 29 %/an ; `para` 18 à 26 %/an ;
    - règle déclarée avant de regarder le test : 4 places, signal = funding moyen des L jours précédents, coûts des deux jambes, capital 2 unités par place, référence HYPE + ZEC.
- **1/12, 17 h 20 — le labo utilisé PAR SON LANCEUR (`LANCER_LAB_QUANT_COPY_VAULT.cmd`), et ce qu'il a montré.**
  - **Shells vérifiés d'abord** (demande de Florent) : 10 surveillances `tail | grep` orphelines de mes sessions (1 à 8 jours) et 10 processus de calcul orphelins (29 et 30/11) fermés un par un, après vérification de leur appartenance (variable `CLAUDE_JOB_DIR`). Aucun collecteur touché.
  - **`preflight`** (2 s) : « AUCUNE STRATÉGIE MEILLEURE N'EST PROUVÉE GELÉE ». Le gel physique `COPY_V21` est REJETÉ (`COPY_V21_PAPER_GROSS_EXPOSURE_LIMIT_EXCEEDED`) : il est réglé pour 600 $ de notionnel plus 75 $ de sonde, alors que la limite vaut le capital PAPER sans levier, soit 100 $. Le cache CopyVault local est lié à un ancien catalogue (non admis). Il n'existe donc aucune stratégie de copie gelée valide pour un compte de 100 $.
  - **Historique du labo** : 17/11, passage complet en 15 min (81 920 scénarios rejoués, rien de mieux, `MORE_DATA`) ; 27/11, deux passages jamais finis (38 min à « mémoire toujours tendue », 0 shard vérifié sur 15 256).
  - **`once`, premier essai** : l'étape de copiabilité (`etude_copiabilite.py`) a pris 4,65 Go en 45 s et la mémoire libre de la machine est tombée à **0,0 Go**. Arrêt immédiat de mon passage. Les collecteurs ont survécu (mêmes PID, Windows a paginé leur mémoire), mais le lanceur n'a AUCUNE garde mémoire sur cette étape.
  - **Nouveau : `tools/garde_memoire_labo.py`** (3 tests) : on lui donne le PID de la fenêtre du lanceur ; sous le seuil de mémoire libre, il n'arrête que les processus Python descendants de cette fenêtre (il ne cherche personne par son nom).
  - **`once`, second essai, sous garde (seuil 2,5 Go)** :
    - copiabilité : 6,9 Go plus 8 processus de calcul ; mémoire libre à 1,32 Go → arrêtée par le garde ;
    - moteur principal (`labo_materialiser_safe.py`) : 2 878 262 fills chargés, 6,73 Go stables, environ 4 000 shards lus ; mémoire libre à 2,46 Go → arrêté par le garde après 8 min ; le lanceur rend « NO_GO, code 15 ».
    - collecteurs vérifiés vivants après coup, mémoire revenue à la normale.
  - **Conclusion mesurée** : à côté des collecteurs (34 Go de RAM), le labo principal ne peut pas finir un passage. Le blocage est la mémoire : environ 2,3 Ko par fill gardé en mémoire, soit 6,7 Go avant même le rejeu. Ce qu'il faut améliorer, dans l'ordre :
    1. brancher le garde dans le lanceur du labo (il doit continuer à veiller après une intervention) ;
    2. faire passer le mode `once` par les tranches (`conduire_labo_par_tranches.py`), prévues pour cette limite ;
    3. regeler un candidat de copie compatible avec 100 $ — sachant que la copie n'a montré aucun avantage (mission 2).
- **1/12, 17 h 55 — portage couvert élargi : résultat (partiel, jusqu'au 18/10) et preuve hors échantillon préparée.**
  - **État des données.** L'extraction a été arrêtée par Claude Code (mémoire de la machine au plus bas) à 385 jours de contrats sur 427. Je ne l'ai pas relancée. L'analyse tourne sur le cache seul (`--cache-seulement`, 1 minute, peu de mémoire) et écrit `RESULTAT_PARTIEL.json` (un partiel n'écrase jamais un complet).
  - **Trois défauts de MON étude, trouvés et corrigés avant de conclure (un test par défaut, 28 tests au vert) :**
    1. prix fictifs d'un jeton pas encore ouvert (SPYX à 1,00, puis 428,50, puis 30, avant de coter 776) : cela donnait un « gain » de 45 000 %. La couverture se mesure maintenant entre deux fins de journée, et une paire n'est admise que si elle a réellement suivi son contrat les 30 jours précédents ;
    2. référence fausse : « HYPE + ZEC » ramassait 5 paires (HYPE coté en USDT0 et en USDE, KHYPE) rapportées au capital de 4, donc gonflée de 25 %. C'est maintenant exactement `@107|HYPE` et `@272|ZEC`, rapportées à leur propre capital ;
    3. « mieux que la référence » durci avant de relire le résultat : écart apparié positif ET t ≥ 2.
  - **Test principal (règle gelée du labo, aucun réglage, 38 semaines).** Univers du labo : +2,30 %/an du capital (t 4,73, pire baisse −0,125 %). Univers élargi (43 paires) : +2,09 %/an (t 2,31), −0,61 %/an à coûts doublés. Écart : −0,21 %/an (t −0,28). **Élargir n'apporte rien.**
  - **Test secondaire (9 réglages choisis sur la première moitié ; TEST = 09/08 → 18/10/2026, 71 jours, regardé une fois).**

    | Sur les 71 jours de TEST, net de coûts | %/an du capital | t |
    |---|---|---|
    | Tenir HYPE + ZEC (ce que fait le compte PAPER V2) | +6,06 | 5,85 |
    | Rotation choisie (14 jours, seuil 12 %/an, 4 places, 43 paires) | +5,88 | 4,47 |
    | La même à coûts doublés | +4,49 | 2,61 |
    | Règle hebdomadaire « 3 meilleurs » du labo | +4,60 | 4,70 |

    Rotation moins référence : −0,18 %/an (t −0,16). Verdict écrit : `POSITIF_HORS_ECHANTILLON_PAS_MIEUX_QUE_LA_REFERENCE`.
  - **Lecture.** Le portage couvert est positif hors échantillon, net de coûts, avec les prix réels des DEUX jambes (mesure neuve : l'étude du 26/11 n'avait pas la jambe au comptant). Mais aucune amélioration : ni l'univers élargi ni la rotation ne battent « tenir HYPE + ZEC », déjà dans le compte PAPER V2. La règle hebdomadaire « 3 meilleurs » perd environ 1,5 point par an face à la simple détention (36 changements par an).
  - **En dollars.** 6 %/an du capital, c'est environ 2,4 $ par an sur les 40 $ de portage du compte PAPER. Positif, robuste, petit.
  - **Limites.** Prix de marque (pas des prix exécutés) et écarts de carnet mesurés un seul jour (1/12) ; univers retenu d'après les carnets d'aujourd'hui ; référence non mesurable avant juin (prix fictifs de ZEC au comptant avant son ouverture : pire baisse apparente de −16,6 %).
  - **Preuve hors échantillon préparée : le gel.** `runtime/reports/copy_vault_quant_lab/facteurs_marche/portage_elargi/PORTAGE_ELARGI_GEL.json`, écrit une seule fois (empreinte `b303afbb5c88f03801f1ddcb08c5dd18446da3fe2dc0759d06b962be94ab8501`) :
    - règle : funding moyen des 14 jours précédents > 12 %/an, 4 places, sortie sous 6 %/an ;
    - univers : 75 paires avec leurs coûts mesurés, dont 27 sur actions, indices et or tokenisés (`EQNVDA`, `EQMU`, `EQMETA`, `NVDAX`, `SPYX`…) ;
    - référence : HYPE + ZEC ;
    - fenêtre **jamais regardée** : du 19/10/2026 à la fin des données ;
    - critère : net total > 0 aux coûts mesurés ET doublés, départ à plat, entrée et sortie payées ; au moins 28 jours ;
    - le premier jugement sera consigné une seule fois (`PORTAGE_ELARGI_VERDICT_FENETRE.json`).
  - **Pour juger la fenêtre** (42 jours à extraire, environ 8 minutes ; à lancer avec l'accord de Florent, la mémoire étant tendue) : `tools\python\python.exe -X utf8 tools\etude_portage_elargi.py --root . --paires runtime\reports\copy_vault_quant_lab\facteurs_marche\portage_elargi\PAIRES_CANDIDATES.json`. Ne pas modifier `tools/etude_portage_elargi.py` avant : le gel garde l'empreinte du code qui jugera.
- **1/12, 18 h 30 — la fenêtre jamais regardée est jugée : le portage couvert est CONFIRMÉ hors échantillon. Petite piste nouvelle : DRV.**
  - **Décisions prises pour Florent** (« je te laisse gérer, choisis pour moi ») : relancer l'extraction des 42 jours (faite, 2 minutes) ; brancher le garde mémoire au lanceur du labo (fait) ; pousser (à la fin).
  - **Jugement** (`PORTAGE_ELARGI_VERDICT_FENETRE.json`, consigné une seule fois à 18 h 20 ; code identique au gel) — fenêtre du 19/10 au 29/11/2026, 42 jours, départ à plat, entrée et sortie payées :

    | Sur 42 jours jamais regardés | Net total (% du capital) | Annualisé |
    |---|---|---|
    | Règle gelée, coûts mesurés | +0,400 | +3,5 %/an |
    | Règle gelée, coûts doublés | +0,010 | +0,1 %/an |
    | Tenir HYPE + ZEC (compte PAPER V2) | +0,509 | +4,4 %/an |

    Critère déclaré avant de regarder (net > 0 aux coûts mesurés ET doublés) : **atteint**. Verdict : `CONFIRME_SUR_FENETRE_JAMAIS_REGARDEE`.
  - **Lecture honnête.** C'est une vraie validation hors échantillon d'un PnL net positif. Elle confirme ce que fait déjà le compte PAPER (tenir HYPE + ZEC fait un peu mieux que la rotation : +0,51 contre +0,40). Elle est petite : environ 0,20 $ en 42 jours sur les 40 $ de portage, soit 4 à 5 $ par an si les 100 $ étaient en portage. À coûts doublés, la rotation passe de justesse.
  - **Historique complet (44 semaines).** Règle gelée du labo : +2,63 %/an du capital (t 5,97). Univers élargi : +3,04 %/an (t 2,83) ; écart +0,42 (t 0,43) : toujours pas d'avantage prouvé à élargir.
  - **Paires tenues par la règle dans la fenêtre :** FARTCOIN 42 j, HYPE 30 j, XPL 16 j, HYPE/USDE 15 j, PURR 8 j, DRV 7 j, NVDA tokenisée 7 j. Les actions tokenisées suivent bien leur contrat (rapport 0,999 à 1,002, 94 à 100 % de jours calmes), avec un funding de 5 à 16 %/an.
  - **Piste nouvelle, vue APRÈS COUP (donc PAS une preuve) : DRV** (jeton `@700` acheté, contrat `para:DRV` vendu).
    - Funding réellement payé, lu dans l'historique officiel d'Hyperliquid (`RECOUPEMENT_FUNDING_OFFICIEL_2026-12-01.json`) : 96 %/an en moyenne du 20/10 au 1/12, 90 % des heures positives. La donnée externe disait 91 % : les deux sources concordent.
    - Tenir la paire sur la fenêtre (41 jours, aller-retour payé) : **+4,83 % du capital**, pire baisse −0,34 %. HYPE sur la même période : +0,52 %.
    - Réserves : 6 semaines d'existence seulement ; très irrégulier (de 7 % à 260 %/an selon la semaine ; 6,6 %/an à l'instant de la mesure) ; marché à marge isolée d'une bourse HIP-3 (`para`) ; carnet mince (76 $ au meilleur prix, écarts de 31 et 18 bps).
  - **Suivi EN AVANT déclaré aujourd'hui** (`PISTES_A_SUIVRE_EN_AVANT_2026-12-01.json`, prix d'entrée capturés dans les carnets le 1/12 vers 18 h 25 : comptant acheté au prix vendeur, contrat vendu au prix acheteur) :
    - quatre portages : DRV, NVDA par `EQNVDA`, NVDA par `NVDAX`, et HYPE comme référence ;
    - mesure : funding officiel payé depuis la capture + variation du rapport comptant/contrat − aller-retour complet (frais et écarts) ;
    - critère : au bout de 28 jours au moins, net > 0 ET supérieur à celui de HYPE ; sinon la piste est close ;
    - aucune entrée dans le compte PAPER avant ce jugement.
- **1/12, 18 h 30 — labo par son lanceur, avec le garde branché.**
  - `LANCER_LAB_QUANT_COPY_VAULT.cmd` démarre maintenant `tools\garde_memoire_labo.cmd` (garde `tools/garde_memoire_labo.py --parent`, seuil 3 Go, lecture chaque seconde) et affiche à la fin ce que le garde a arrêté. Le garde identifie la fenêtre par son numéro ET son instant de création, n'arrête que l'étape lourde du labo avec son arbre, jamais lui-même ni le surveillant de fermeture, et s'arrête avec la fenêtre.
  - Tests : 16 pour le garde et son branchement (dont 2 exécutions réelles du fichier d'aide), 133 tests des lanceurs au vert à 18 h 05. Les tests de portabilité n'ont pas été rejoués après la modification (deux séries interrompues par Florent) : à rejouer avant de pousser.
  - Validé en vrai : `preflight` (affichage normal, garde lié à la fenêtre 28780, arrêté seul à la fermeture) ; puis `once` sans l'étude consultative (option `ALINA_LAB_COPIABILITE=0`), compression en pause : le moteur a chargé 2,2 M de fills (4 Go) puis le garde l'a arrêté à 2,7 Go libres après 2 min 50. Le lanceur a affiché « [MEMOIRE] Le labo a ete arrete pour proteger les collecteurs… Rien n'est casse ».
  - **Pourquoi le labo ne finit pas aujourd'hui :** la machine garde ~26 Go occupés alors que les programmes n'en tiennent que ~12. Le reste est pris par le système, très probablement à cause des millions de petits fichiers du téléchargement en cours. Un passage complet du moteur (≥ 7 Go) sera possible quand le téléchargement et la compression seront finis.
- **1/12, 18 h 03 — incident à signaler : un collecteur a redémarré.**
  - `collecter_userfills_vaults` (en marche depuis 3 jours) s'est arrêté à 18:03:53 sur `COLLECTOR_LEASE_UNREADABLE` (son fichier de bail illisible un instant) et son superviseur l'a relancé dans la même seconde. Tous les autres collecteurs ont gardé leur ancienneté.
  - Cause exacte non prouvée. Coïncidence à dire : une série de 133 tests venait de démarrer 11 secondes plus tôt, en plus du téléchargement et de la compression. La charge de la machine a pu élargir une course sur ce fichier.
  - À faire (non fait) : rendre la lecture du bail tolérante (quelques essais sur une demi-seconde avant de conclure « illisible »).
- **1/12, 18 h 40 — poussée faite, et le suivi en avant des pistes tourne.**
  - Poussée par `POUSSER-GITHUB.cmd` (7 min 17, code retour 0) : commit `82de6b670f14`, identique en local et sur GitHub, 17 fichiers. GitHub avait 2 commits venus d'ailleurs (15 h 02 et 16 h 17) : rejoués sans fusion par le pousseur.
  - Nouvel outil `tools/portage_suivi_en_avant.py` (6 tests sur une fausse API) : funding officiel payé depuis la capture (`fundingHistory`, pagination de 500 sans perte ni doublon) + prix de sortie lus dans les carnets − frais d'aller-retour ; états `TROP_COURT`, `REFERENCE`, `CANDIDAT`, `CLOSE`, `NON_MESURABLE` ; premier jugement écrit une seule fois.
  - Premier passage réel (jour 0, 18 h 39) : DRV −0,357 % du capital, NVDA −0,211 % et −0,246 %, HYPE −0,136 % — c'est le coût d'entrée et de sortie, comme attendu. Jugement possible à partir du **29/12/2026**.
  - Pour suivre : `tools\python\python.exe -X utf8 tools\portage_suivi_en_avant.py --root .` (une douzaine de requêtes publiques espacées). Pas encore branché au passage quotidien du labo.
- **1/12, 19 h 30 — nouveau cap (mission de R&D) : état de départ, et test PURR déclaré AVANT de regarder.**
  - **Lu avant d'agir :** `CLAUDE.md`, `AGENTS.md`, `docs/LOIS_MESUREES.md`. Seule famille active : Copy-Vault. Le portage (« Carry ») est `DISABLED_BY_SCOPE` : tout ce qui suit sur le portage est de la RECHERCHE ISOLÉE, sans activation, comme le demande l'objectif (« isole les nouvelles familles en recherche sans activation opérationnelle »).
  - **État de départ (baseline), commit `e3f58dc542fb`, tableau des verdicts du labo du 1/12 à 18 h 58 :** compte PAPER V2 −0,044 USDC (preuve trop courte) ; portage couvert du labo −0,11 % du capital (coût d'entrée) ; portage jugé hors échantillon : confirmé, +0,40 % en 42 jours (HYPE + ZEC +0,51 %) ; pistes en avant : trop court ; habileté des leaders : en attente de données ; moteur de découverte : 0 cellule prouvable en 30 jours sur 48 ; gel de copie `COPY_V21` rejeté (réglé pour 600 $).
  - **Barre à franchir, fixée par le projet lui-même le 21/07 (`carry_plancher_domine`, `hlp_benchmark`) :** un portage au plancher (0,125 bps/h) est dominé par un dépôt HLP ; la piste ne se rouvre que si le funding tient durablement au-dessus de **0,266 bps/h** (23,3 %/an).
  - **Piste PURR (vue le 1/12 sur mai → novembre 2026) :** funding moyen 25,0 %/an (0,285 bps/h), 98 % des jours positifs ; PURR − HYPE = +14,3 %/an, t hebdomadaire 4,84, 96 % des semaines ; tenue simple, coûts payés : +5,72 % du capital en 189 jours (HYPE +3,85 % en 289 jours).
  - **TEST DÉCLARÉ (un seul regard) sur des données jamais regardées pour cette hypothèse : le funding de PURR AVANT le 1/05/2026, lu dans le coffre du labo (`facteurs_marche.funding`).**
    - C1 : funding moyen de PURR ≥ 0,266 bps/h sur toute la période d'avant mai 2026 ;
    - C2 : PURR > HYPE sur leurs jours communs d'avant mai 2026, t apparié hebdomadaire ≥ 3 ;
    - si C1 et C2 passent : PURR devient la référence à battre du portage et entre en suivi en avant ; sinon, la prime de 2026 est un régime récent et on le dit.
- **1/12, 19 h 15 — test PURR : les deux critères déclarés sont ATTEINTS sur la période jamais regardée.**
  - Commandes (CMD) : `tools\python\python.exe -X utf8 <purr_coffre.py> vue` puis `… jamais_vue` ; source : funding du coffre du labo (`facteurs_marche.funding`, 317 coins, 11/11/2023 → 29/11/2026).
  - Contrôle sur la période déjà vue (mai → novembre 2026, 212 jours) : PURR 24,8 %/an, HYPE 10,3 %/an, écart +14,4 %/an (t 4,26). La source externe disait 25,0 / 9,7 / +14,3 : les deux sources concordent.
  - **Période jamais regardée (5/11/2024 → 30/04/2026, 542 jours) :**
    - C1 : PURR 0,458 bps/h = **40,1 %/an** en moyenne (barre : 0,266 bps/h) → **atteint** ; 96,7 % de jours positifs ;
    - C2 : PURR − HYPE = +10,0 %/an sur 511 jours communs, 73 semaines, **t 3,49** → **atteint** (mais 59 % des semaines seulement : l'écart vient de pointes) ;
    - par mois (%/an) : 138, 165, 74 (trois premiers mois, euphorie du lancement), puis 18, 12, 15, 32, 22, 38, 32, 26, 20, 31, 14, 11, 35, 29, 21.
  - **Lecture honnête.** Hors les trois premiers mois, PURR paie environ 24 %/an depuis 22 mois, sans un seul mois sous 11 % : c'est à la barre du projet (23,3 %/an), pas loin au-dessus. HYPE payait 23,5 %/an avant mai 2026 et n'en paie plus que 10 : sa prime s'est tassée, celle de PURR a tenu.
  - **Mécanisme économique.** PURR est un jeton dont les acheteurs à crédit sont structurellement nombreux, et dont le marché au comptant est mince (569 $ à 0,5 % du prix le 1/12) : les gros capitaux ne peuvent pas venir encaisser cette prime, elle reste donc ouverte aux très petits comptes. C'est exactement la taille d'un compte de 100 $.
  - **Ce qui n'est PAS encore prouvé :** la jambe au comptant avant mai 2026 (prix réels des deux jambes vérifiés seulement de mai à novembre 2026) ; et la comparaison avec un dépôt HLP, que le projet tient pour l'alternative à battre.
- **1/12, 19 h 35 — PURR avec les DEUX jambes sur toute son histoire, risque de pointe, et HLP (l'alternative à battre).**
  - Commande (CMD) : `tools\python\python.exe -X utf8 <purr_deux_jambes.py>` ; funding du coffre du labo + bougies journalières officielles du jeton et du contrat ; résultat : `PURR_DEUX_JAMBES_2026-12-01.json`.

    | Portage tenu simplement, coûts payés | PURR | HYPE |
    |---|---|---|
    | Jours mesurés | 754 (5/11/2024 → 28/11/2026) | 723 |
    | Funding | 35,8 %/an du notionnel | 19,6 %/an |
    | Écart de prix entre les deux jambes, cumulé | −0,54 % | +0,16 % |
    | Net par semestre (%/an) : 2024-S2, 2025-S1, 2025-S2, 2026-S1, 2026-S2 | 152 ; 28,8 ; 27,2 ; 21,7 ; 26,4 | 115 ; 29,3 ; 15,3 ; 8,8 ; 10,4 |
    | Pire baisse | −3,5 % du notionnel | −0,7 % |
    | Sur le capital, sans levier (2 × le notionnel), depuis 2025 | ≈ 11 à 14 %/an | ≈ 4,5 à 5 %/an aujourd'hui |

  - **HLP mesuré le 1/12 (lecture publique `vaultDetails`, méthode approchée : gain / valeur moyenne) :** +1,8 % sur 30 jours ; +2,0 % sur 90 jours (8 %/an) ; +2,1 % sur 180 jours (4,4 %/an) ; +8,1 % sur un an ; +27,6 % sur deux ans (14 %/an) ; taux affiché 11,2 %. HLP n'est pas neutre au marché.
  - **Le risque : les pointes.** Plus forte hausse du contrat en un jour : +113 % (12/12/2024) ; +93 % puis clôture à −10 % (19/01/2025). Jours où le plus haut dépasse +25 % : 5 en 2024, 12 en 2025, 11 en 2026. Pendant ces pointes le jeton au comptant suit (écart de 1 à 3 % entre les deux plus hauts, 19 % le 12/12/2024). Prix de marque horaire depuis fin septembre 2025 : hausse maximale de +21,5 % en 1 h, +27,1 % en 4 h, +68,7 % en 24 h.
  - **Conséquence.** PURR n'accepte qu'un levier de 3 (marge de maintien 16,7 %). Sans levier, la jambe vendue est liquidée à +71 % depuis le dernier complément de marge ; avec un levier de 2, à +29 % : intenable. La piste ne vaut donc que **sans levier, avec une marge complétée d'heure en heure** dès que le prix a monté de 20 %. Ma première simulation (bougies journalières, complément en fin de journée seulement) trouvait 5 liquidations en deux ans : c'est ce qu'un suivi une fois par jour donnerait.
  - **Classement provisoire, rendement annuel sur le capital, net :**
    1. portage PURR sans levier : 11 à 14 %/an depuis 2025 — prime prouvée hors échantillon, deux jambes vérifiées sur deux ans, **pas encore suivi en avant** ;
    2. dépôt HLP : 8 %/an sur un an, 14 %/an sur deux ans — non neutre, déjà 50 % du compte PAPER ;
    3. portage HYPE + ZEC : 4,4 à 6 %/an — confirmé hors échantillon le 1/12, déjà 40 % du compte PAPER ;
    4. portage DRV : ≈ 48 %/an sur six semaines — vu après coup, en suivi en avant, jugement le 29/12.
  - Pour 100 $ : le meilleur prouvé à ce jour vaut environ 11 à 14 $ par an. Rien de « méga » n'existe dans nos données.
- **1/12, 20 h 00 — PURR en suivi en avant dans le labo ; défaut des collecteurs réparé ; état de Copy-Vault.**
  - **Lot PURR capturé à 19 h 59** (`PISTES_A_SUIVRE_EN_AVANT_2026-12-01-PURR.json`) : jeton acheté 0,079304, contrat vendu 0,079909 (le contrat cote 0,76 % au-dessus du jeton), écarts de 12,9 et 6,6 bps, 80 $ au meilleur prix, 4 278 $ à 0,5 % ; HYPE capturé au même instant comme référence. Critère : au bout de 28 jours (≈ 29/12), net > 0 ET supérieur à HYPE ; sans levier.
  - **Le labo suit les pistes tout seul.** `tools/portage_suivi_en_avant.py` gère plusieurs lots, chacun jugé contre SA référence depuis SON instant de capture ; le passage quotidien (`suivi_quotidien_labo.py`) les suit, et le tableau des verdicts (`verdicts_du_jour.py`) garde trois lignes nouvelles : « portage jugé hors échantillon » (résultat prouvé, conservé), « pistes de portage en avant », « portage PURR en avant ». Requêtes espacées de 2 s (débit partagé avec les collecteurs). Lancé par CMD à 20 h : jour 0, PURR −0,28 % du capital (coût d'aller-retour).
  - **Défaut réparé : la lecture du bail des collecteurs.** L'écriture du bail réessayait 20 fois sur un verrou Windows passager, la lecture jamais : c'est ce qui a arrêté `collecter_userfills_vaults` à 18:03:53. `collector_lease.validate_lease` relit maintenant jusqu'à 10 fois (0,5 s au plus) sur les mêmes codes ; un bail absent ferme toujours tout de suite. 3 tests neufs, 148 tests du bail et des collecteurs au vert. Effet à la prochaine relance de chaque collecteur ; aucune relance forcée.
  - **Copy-Vault (famille prioritaire) : où en est le labo, d'après son propre passage du 1/12.**
    - aucune table d'avantage fraîche : le moteur PAPER ne traite rien (`EDGE_UNMEASURABLE`, `WALLET_SCORE_UNMEASURABLE`, signal trop vieux) ;
    - moteur de découverte : 48 cellules à moyenne positive, **0 prouvable en 30 jours** ; études légères : ouvertures `PLUS_DE_DONNEES`, copiabilité `PAS_D_AVANTAGE` ;
    - gel `COPY_V21` rejeté (réglé pour 600 $, contrat à 100 $) : il n'existe aucun candidat de copie gelé valide ;
    - suivis à « 0 jour » (habileté des leaders, vaults, HLP du compte PAPER) : les bougies du coffre s'arrêtent au 28/11, avant les gels.
  - **Lecture.** Pour Copy-Vault, ce qui manque aujourd'hui n'est pas une idée mais des journées indépendantes et un moteur qui tourne : statut `MORE_DATA`. Ce qui le fera avancer, dans l'ordre : (1) rafraîchir le coffre par le certificateur ; (2) un passage complet du moteur quand le téléchargement sera fini (mémoire) ; (3) un nouveau gel de copie compatible avec 100 $.
- **1/12, 19 h 27 — CORRECTION des heures des cinq entrées précédentes (elles étaient estimées, pas lues à l'horloge).**
  - Heures réelles, relevées dans les fichiers : déclaration du test PURR écrite à 19 h 10 min 51 s (entrée datée à tort « 19 h 30 ») ; regard unique sur la période jamais regardée vers 19 h 12 (« 19 h 15 ») ; deux jambes et HLP écrits à 19 h 14 min 37 s (« 19 h 35 ») ; balayage des contrats à 18 h 59 ; **lot PURR capturé à 19 h 18 min 53 s** (et non « 19 h 59 ») ; premier suivi du lot PURR à 19 h 19 min 18 s (et non « 20 h ») ; correction du bail vers 19 h 21.
  - L'ordre des faits est inchangé et il est le bon : la déclaration (19 h 10) précède le regard (19 h 12), qui précède la capture du lot (19 h 18). Le jugement du lot PURR sera possible à partir du 29/12/2026 vers 19 h 19.
  - Poussée demandée à 19 h 23 : **refusée** par le garde-fou automatique de Claude Code (elle n'était pas demandée dans le dernier message de Florent). Tout ce qui suit le commit `e3f58dc542fb` est donc en local seulement : `collector_lease.py`, `portage_suivi_en_avant.py`, `verdicts_du_jour.py`, `suivi_quotidien_labo.py`, leurs tests et ces notes.
  - À ne pas confondre au moment de pousser : trois fichiers sont modifiés par un autre agent (pas par moi) : la spécification canonique, `src/hl_observer/datasets/recensement_donnees.py` et `tests/test_alinasync_registry_recensement.py`.
- **1/12, 19:41 (heure lue à l'horloge) — LE MOTEUR DU LABO TOURNE ENFIN À CÔTÉ DES COLLECTEURS : conduite par tranches.**
  - **Constat.** Le passage `once` charge tout le corpus d'un bloc (16 Go de pic notés le 12/11) : arrêté deux fois ce soir par le garde mémoire. Mais le labo possède `tools/conduire_labo_par_tranches.py`, écrit pour cela, et un espace de travail déjà matérialisé le 21/11 (`runtime/labo_tranches_20261121/workspace`, 17 Go, 13 → 20/11, 8 journées UTC).
  - **Plan** (CMD, 21 s) : `tools\python\python.exe tools\conduire_labo_par_tranches.py runtime\labo_tranches_20261121\workspace --plan-seulement --budget 150000` → 91 tranches, couverture continue de 182 h.
  - **Essai d'une tranche** (19 h 29 → 19 h 38, fenêtre visible, priorité basse, garde mémoire attaché) : `[1/1] 2026-11-13 00:00 → 00:59 : MORE_DATA en 493 s · +0,15 Go`. Le moteur a tourné jusqu'au bout avec 0,4 Go de mémoire. Verdict global de l'essai : `MORE_DATA`, non exploitable par construction (1 jour sur 6 requis, 1 tranche sur 91).
  - **Passage complet lancé à 19 h 40** : 42 tranches de 300 000 lignes au plus, 1 essai par tranche (réglage par défaut du pilote), journal de reprise `runtime/reports/copy_vault_quant_lab/tranches_20261201/JOURNAL_COMPLET.jsonl`, agrégat `AGREGAT_COMPLET.json`. Durée attendue : 5 à 6 heures. La commande exacte est conservée dans `…/tranches_20261201/conduire_tranches.cmd.txt`.
  - **Pour reprendre après une coupure** : relancer la même commande ; les tranches déjà faites sont reprises du journal.
  - **Pendant ce passage la compression CryptoHFTData est en pause** (elle reprend sans perte) : la relancer dès qu'il est fini.
  - **Limite.** Cet espace de travail s'arrête au 20/11. Pour des données plus récentes il faut matérialiser un nouvel espace, et c'est justement l'étape qui demande 16 Go : à alléger (lecture en flux) pour que le labo puisse se nourrir seul des journées neuves.
- **1/12, 19:47 (heure lue à l'horloge) — le rejeu par tranches devient un mode du lanceur du labo.**
  - `LANCER_LAB_QUANT_COPY_VAULT.cmd tranches` : le même moteur, tranche par tranche, sur le dernier espace de travail matérialisé (`runtime\labo_tranches_*`), journal de reprise et agrégat sous `runtime\reports\copy_vault_quant_lab\tranches`. `… tranches-plan` : le découpage seul. Sans espace de travail : `[MORE_DATA]` et code 3, jamais un succès. Le garde mémoire couvre ces modes comme les autres.
  - Tests : `tests/test_lanceur_labo_tranches.py` (4) ; 165 tests des lanceurs et de portabilité au vert à 19 h 46 (1 ignoré, comme avant).
  - Validé en vrai à 19 h 44 : `tranches-plan` dans une fenêtre visible → 42 tranches, couverture continue de 182 h, 18 s, `[FIN]`.
  - Le passage complet lancé à 19 h 40 tourne par la commande conservée dans `…/tranches_20261201/conduire_tranches.cmd.txt` (même outil, mêmes options) ; son journal est `tranches_20261201/JOURNAL_COMPLET.jsonl`. À 19 h 46 : première tranche (3 heures de marché) en cours depuis 7 minutes, 0,9 Go de mémoire.
- **1/12, 19:51 (heure lue à l'horloge) — CORRECTION À LA BAISSE du rendement de PURR : simulation heure par heure, coûts de sécurité compris.**
  - Commande (CMD) : `tools/python/python.exe -X utf8 <purr_heure_par_heure.py>` ; résultat : `PURR_HEURE_PAR_HEURE_2026-12-01.json`. Prix de marque et funding horaires du cache externe, 29/09/2025 → 29/11/2026 (10 236 heures, 1,17 an).
  - **Règle simulée (sans levier) :** dès que le prix s'écarte de la bande depuis le dernier recalage, on ramène les deux jambes au même montant en dollars ; chaque recalage paie frais et demi-écart sur le montant déplacé (comptant 22 bps, contrat 8,5 bps : volontairement prudents).

    | Bande de recalage | Recalages par an | Coût des recalages | Liquidations | Marge la plus basse (limite 16,7 %) | Net sur le capital |
    |---|---|---|---|---|---|
    | 10 % | 154 | 5,6 %/an du notionnel | 0 | 62,8 % | 7,4 %/an |
    | 20 % | 44,5 | 3,0 %/an | 0 | 49,7 % | 8,6 %/an |
    | 30 % | 17 | 1,7 %/an | 0 | 37,0 % | 9,0 %/an |

  - **Biais connu, dans le sens prudent :** le cache externe n'a pas de mesure pour 1 280 heures sur 10 236 (funding compté à zéro) ; sur les jours pleins il totalise 24,05 % de funding contre 27,66 % pour le coffre du labo (officiel). Remis à l'échelle du funding officiel, le net vaut environ **10 %/an du capital**.
  - **Ce que cela corrige.** J'avais écrit « 11 à 14 %/an du capital » en divisant par deux le funding net d'une simple détention : c'était sans le coût des recalages, indispensables pour ne jamais approcher la liquidation. Le chiffre honnête est **environ 9 à 10 %/an du capital**, soit 9 à 10 $ par an sur 100 $. Par moitié de période : 7,3 puis 10,4 à 11,3 %/an.
  - **Classement inchangé mais plus serré :** portage PURR ≈ 9-10 %/an (neutre au marché) ; HLP 8 %/an sur un an, 14 %/an sur deux ans (non neutre) ; portage HYPE + ZEC 4,4 à 6 %/an.
- **1/12, 19:52 (heure lue à l'horloge) — littérature scientifique : le mécanisme vu sur PURR est connu, et son risque aussi.**
  - Recherche faite avec trois moteurs (Exa, Tavily, TinyFish). Références retenues :
    1. Schmeling, Schrimpf et Todorov, « Crypto Carry » (document de travail BIS n° 1087, avril 2023 ; publié dans Management Science en 2026) — https://www.bis.org/publications/working-paper-1087-crypto-carry.pdf. Le portage crypto vaut environ 10 %/an en moyenne (avril 2019 → janvier 2022), avec des pointes à 40-60 %/an. Deux causes : de petits investisseurs qui suivent la tendance et veulent de l'exposition à crédit ; et trop peu de capital pour prendre l'autre côté, à cause des règles de marge. Il est persistant au jour le jour et très variable sur la durée. **Quand il monte, les liquidations de positions VENDEUSES augmentent le mois suivant** : ce n'est pas un arbitrage sans risque.
    2. He, Manela, Ross et von Wachter, « Fundamentals of Perpetual Futures » — bornes de non-arbitrage d'un contrat perpétuel en présence de coûts.
    3. Lau (2026), « The Funding Carry and a Cross-Venue Spread on Perpetual Futures: A Significance-Tested Study of Hyperliquid and Centralized Venues » — https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6993978 : à rapprocher de notre piste 83 bis (écart de funding Hyperliquid–Binance).
    4. Krestenko et al. (2026), « Dynamic Collateral Control for Permissionless Spot Perpetual Basis Trading » — https://arxiv.org/abs/2605.05089 : pilotage dynamique de la bande de recalage et des coûts d'exécution, c'est-à-dire exactement notre règle de marge.
  - **Ce que cela change pour nous.** (a) Le mécanisme de PURR (acheteurs à crédit nombreux, comptant mince, peu de capital en face) est celui que décrit la littérature : la prime n'est pas un hasard de nos données. (b) Le risque décrit — liquidation de la jambe vendue pendant une pointe — est celui que nos bougies montrent : la règle « sans levier, marge recalée » n'est pas une option. (c) La bande de recalage (20 ou 30 %) est fixée à la main : la référence 4 donne une piste pour la choisir mieux, à tester plus tard sur données indépendantes.
  - À noter aussi : le funding « plancher » de 11 %/an que nous voyons sur la plupart des coins correspond à la composante d'intérêt fixe du calcul (0,01 % par 8 heures), plate tant que l'écart de prix reste dans une bande étroite.
- **1/12, 20:23 (heure lue à l'horloge) — rejeu Copy-Vault par le chemin EN DEUX PHASES du labo : phase 1 en cours, phase 2 à lancer.**
  - **Pourquoi.** Le passage « par tranches » lancé à 19 h 40 a été arrêté à 20 h 01 après 2 tranches sur 42 : chaque tranche rend TEMPORAL_SPLIT_INVALID_AFTER_PURGE avec 0 candidat essayé (une tranche de 2 à 3 heures ne peut pas former un découpage TRAIN/OOS). Ce chemin ne peut pas rendre de verdict ; le mode « tranches » du lanceur ne sert donc que de contrôle du moteur. Le chemin fait pour conclure est tools/labo_deux_phases.py (préparer par tranches depuis le coffre, puis explorer une seule fois sur l'ensemble).
  - **Trou d'intégrité trouvé et fermé.** Le SAFE_INPUT_MANIFEST.json de la racine (19/11 à 01:08 : 8 708 métaordres, 513 204 carnets) ne décrivait plus le corpus préparé sur le disque (runtime/labo_phase1, re-préparé du 19/11 13:25 au 20/11 16:09 : 18 602 et 331 484), et le moteur ne compare jamais les deux. Les passages de phase 2 faits après le 19/11 13:25 ont donc exploré un corpus sous l'empreinte d'un autre (essais rangés dans la campagne de l'ancien). Correctif : ecart_avec_le_manifeste (module copy_vault_labo_deux_phases, 734 lignes) ; l'outil refuse la phase 2 si le manifeste ne décrit pas le corpus.
  - **Outil complété (16 tests neufs, tests/test_outil_labo_deux_phases.py ; 36 verts avec les 20 existants ; lint propre).** Options nouvelles : --journal (tout ce qui s'affiche est gardé), --espace (le manifeste de CE corpus est écrit dans le dossier du rejeu, celui de la racine n'est pas touché), --resultats (le résultat de la phase 2 est ajouté à un journal au lieu d'être seulement affiché), --rangs DEBUT-FIN (deux fenêtres se partagent le plan avec les mêmes noms de dossiers), --max-leaders. Refus neuf : un dossier qui porte les tranches d'un autre plan. La note de provenance ne cite plus une date figée.
  - **Rejeu en cours.** Dossier runtime/labo_deux_phases_20261201 : plan neuf lu dans l'index du coffre (92 tranches, 13/11 00:00 → 29/11 14:59, 38,8 M de lignes de fills, couverture continue). Une tranche = 3 min 30 et 0,84 Go de pic (mesuré). Deux fenêtres lancées à 20 h 23 avec le garde mémoire : PHASE1_A.cmd (rangs 1-46, journal phase1_a.log) et PHASE1_B.cmd (rangs 47-92, journal phase1_b.log) ; fin attendue vers 23 h 15. Tranches 1 à 3 déjà préparées.
  - **Reste à faire.** (1) Quand les 92 tranches sont préparées : phase 2, commande : tools/python/python.exe -X utf8 -W ignore tools/labo_deux_phases.py . --phase 2 --sortie runtime/labo_deux_phases_20261201/phase1 --espace runtime/labo_deux_phases_20261201 --resultats runtime/labo_deux_phases_20261201/RESULTATS_PHASE2.jsonl --journal runtime/labo_deux_phases_20261201/phase2.log (mémoire inconnue sur 16 jours : la lancer sous le garde mémoire ; si elle manque, --max-leaders). (2) Lire le verdict : candidats essayés, épisodes complets ou non (la collecte L2 a été corrigée le 22/11 : c'est le premier rejeu sur des jours d'après), PnL net. (3) Mode « deux-phases » du lanceur du labo, pas encore écrit. (4) Relancer la compression CryptoHFTData, en pause depuis 19 h 29.
  - **Rouge préexistant, pas de mon fait.** tests/test_invariants_architecture.py::test_pas_de_nouveau_fichier_geant : 15 fichiers dépassent leur plafond de lignes, tous déjà au dernier commit (copy_vault_local_lab.py 5 576 pour 4 944, copy_vault_executable.py 1 797 pour 1 294, copy_vault_v21_frozen.py 1 973 pour 1 516, recensement_donnees.py 1 493 pour 800, etc.). Non corrigé.
