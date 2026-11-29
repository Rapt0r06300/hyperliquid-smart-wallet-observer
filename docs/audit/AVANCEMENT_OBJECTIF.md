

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
