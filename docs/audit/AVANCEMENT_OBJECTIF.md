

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
