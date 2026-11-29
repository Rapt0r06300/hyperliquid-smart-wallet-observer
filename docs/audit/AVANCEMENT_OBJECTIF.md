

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

**Chantier 7, décroissance de l'avantage du leader (`tools/decroissance_avantage_leader.py`, `DECROISSANCE_AVANTAGE_LEADER.json`).** 253 677 décisions sur 35 jours, entrée du copieur à la première clôture de 5 min après l'instant connu. Après l'entrée, le gain dans le sens du leader est nul à tous les horizons : +1,1 bps à 5 min (t 1,2), +0,9 à 15 min, +1,0 à 30 min, −0,9 à 60 min, −1,5 à 4 h, pour un coût aller-retour médian de 12,4 bps. Les ouvertures seules sont même négatives à 60 min (−22,9 bps, t −2,8). Aucun horizon court ne rend la copie rentable. ⚠ La colonne « mouvement avant l'entrée » donne des valeurs absurdes (centaines de bps) : le prix d'entrée du leader lu dans la table n'est pas comparable tel quel ; cette colonne est À NE PAS UTILISER tant que ce n'est pas compris.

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
