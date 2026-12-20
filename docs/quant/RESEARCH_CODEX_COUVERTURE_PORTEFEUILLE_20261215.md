# Couverture des études de portefeuille Copy-Vault

## Disponibilité temporelle et seuil du signal

`RESEARCH_CODEX_PRECISION_CAUSALE_20261215_V1.json` examine la précision certifiée reçue au plus tard au signal. Sur les 4 169 candidats du témoin, 2 774 passent le contrôle indicatif et 1 395 restent sans précision prouvée à cet instant. Le contrôle sans cutoff en acceptait 2 791. Une observation ancienne ne garantit pas que la règle du marché est restée inchangée.

`RESEARCH_CODEX_SEUIL_SIGNAL_20261215_V1.json` compare le total d’audit et le montant disponible au premier signal pour 6 559 métaordres locaux copiables. Au seuil de 1 000 USD, 1 554 sont retenus uniquement par le total. Aux seuils de 100, 20 000 et 100 000 USD, ces nombres sont respectivement 867, 885 et 320. Il s’agit d’un diagnostic de sélection, sans mesure économique.

Le filtre `entrees_de_phase_2` dans `copy_vault_labo_deux_phases.py` et la préparation dans `tools/labo_deux_phases.py` lisent encore le total d’audit. Ces fichiers portent des modifications locales concurrentes. Leur raccordement au montant disponible au signal reste à faire après coordination. Une politique déclenchée plus tard au franchissement du seuil demanderait une reconstruction explicite de ce nouvel instant. Aucun résultat de cette sélection ne doit être présenté comme preuve causale.

## Contrôle exploratoire de précision

`RESEARCH_CODEX_PRECISION_DIMENSIONNEMENT_20261215_V2.json` rapproche les candidats du replay des métadonnées de taille certifiées actuelles. Sur les six tranches et pour chaque taille étudiée, 1 378 des 4 169 candidats n’ont pas de précision certifiée disponible. Les 2 791 autres passent le contrôle indicatif du notionnel après arrondi de la quantité. Le prix moyen du replay sert à cette estimation. Les règles historiques et les prix exécutables après arrondi ne sont pas établis par ce contrôle. Aucun PnL ni aucune promotion ne sont déduits de ce résultat.

Le validateur partagé refuse désormais une précision invalide, les valeurs non finies et les ordres post-only sans cotation opposée valide. Les tests de contraintes et les tests des appelants couvrent ces refus. Le rapport V2 conserve les empreintes des sources utilisées. La V1 reste disponible pour la traçabilité.

Le replay peut refuser un épisode faute de carnet, de continuité ou de funding. Écarter cet épisode après examen de sa sortie peut libérer artificiellement du capital pour les suivants. Un grand livre cohérent pour les seules positions retenues ne prouve donc pas la couverture du portefeuille.

`codex_portefeuille_delai.py` contrôle désormais les motifs de refus et la réconciliation des compteurs. Le PnL d’un ensemble censuré reste séparé dans `pnl_exploratoire_censure_usd`. Le champ `pnl_paper_partiel_usd` reste vide si la couverture est inconnue. Les études de délai exigent également une source locale reconnue pour leurs signaux déclarés en réception locale.

Le rapport `RESEARCH_CODEX_PORTEFEUILLE_DELAI_20261215_V4.json` reprend la prédéclaration existante sur six tranches historiques. Pour chacun des trois délais, les six tranches sont `UNPROVEN`. À 60 secondes, 6 566 métaordres ont été considérés et 630 positions retenues. Parmi les refus figurent 1 349 franchissements de rupture de connexion L2 et 134 absences de funding. Aucun PnL économique n’est démontré. Les positions des trois délais ne sont pas des échantillons indépendants.

Les rapports V1 et V2 sont conservés comme historique. Leur indicateur de réconciliation ne suffit pas à établir la couverture. Les résultats V3 et V4 sont identiques. V4 ajoute aux empreintes les modules de calcul, de coûts et de provenance explicitement recensés. Pour le reproduire, utiliser le dossier `runtime/labo_deux_phases_20261213_103553/phase1` et la prédéclaration `RESEARCH_CODEX_PORTEFEUILLE_DELai_20261215_PREDECLARATION.json` avec l’outil `tools/codex_portefeuille_delai.py` et un nouveau chemin `--sortie`.

Les tests ciblés couvrent les refus inconnus, les décomptes incohérents, les refus de capacité et les valeurs monétaires invalides. Ces tests sont synthétiques. Le rapport reste exploratoire et ne remplace aucune preuve SAFE, OOS ou forward.

## Diagnostic des refus

`RESEARCH_CODEX_DIAGNOSTIC_COUVERTURE_20261215_V3.json` localise les refus avant admission par marché et heure UTC. Les décomptes sont réconciliés avec le replay V4 pour chaque tranche. À 60 secondes, les franchissements de connexion L2 concernent notamment BTC (167 signaux), HYPE (152), ZEC (129) et ETH (96). Les ruptures d’époque L2 sont comptées séparément.

Ces nombres décrivent les six tranches historiques examinées. Ils ne mesurent ni le gain attendu d’une collecte supplémentaire ni sa disponibilité actuelle. Les priorités sont des pistes d’investigation, sans modification automatique des collecteurs. L’outil `tools/codex_diagnostic_couverture.py` exige le rapport V4, sa prédéclaration et les mêmes empreintes de sources et de tranches.

Le diagnostic `RESEARCH_CODEX_DIAGNOSTIC_COUVERTURE_20261215_V4.json` localise aussi les changements d’identité sur les triplets effectivement sélectionnés par le moteur. Sur 1 349 refus de connexion, 672 se situent entre référence et entrée, 491 entre entrée et sortie, 186 aux deux transitions. Sur 135 refus d’époque, les nombres sont respectivement 23, 55 et 57. Il s’agit de changements d’identité observés dans les tranches préparées. Ils ne suffisent pas à établir une panne physique du marché ou à prouver qu’une autre connexion aurait permis un replay continu. Les gardes du moteur restent inchangés.

## Expérience de sélection à la référence

L’hypothèse préenregistrée dans `RESEARCH_CODEX_PORTEFEUILLE_REFERENCE_20261215_PREDECLARATION.json` fixe la connexion et l’époque de la dernière référence disponible au signal. Les observations suivantes doivent appartenir à cette identité. Les points de contrôle exacts restent autoritatifs. La sélection est étudiée hors ligne et ne modifie ni le labo actif ni les collecteurs.

Sur les 6 566 métaordres des six tranches, 726 refus de connexion deviennent des candidats individuels. Le replay avec capital de 100 USD et contraintes habituelles donne 641 positions clôturées contre 630 pour le témoin. Les six tranches restent `UNPROVEN` en couverture, donc aucun PnL de portefeuille n’est validé. La sélection est issue de l’exploration de ces mêmes données et exige une évaluation indépendante avant toute adoption.

`RESEARCH_CODEX_PORTEFEUILLE_REFERENCE_20261215_V2.json` contient les décomptes par tranche, les empreintes des sources et les paramètres. V1 et V2 donnent les mêmes mesures. Pour reproduire, exécuter `tools/codex_portefeuille_reference.py` avec le dossier `runtime/labo_deux_phases_20261213_103553/phase1`, le rapport de référence `RESEARCH_CODEX_PORTEFEUILLE_DELAI_20261215_V4.json` via `--reference`, la prédéclaration via `--predeclaration` et un nouveau chemin `--sortie`. Les deux fichiers JSON sont dans `docs/quant`.

La comparaison `RESEARCH_CODEX_DEPLACEMENT_CAPITAL_20261215_V1.json` retrouve les décomptes des deux replays. 604 métaordres sont admis dans les deux méthodes, 37 seulement dans la nouvelle et 26 seulement dans le témoin. Parmi les 37 nouveaux, 36 étaient refusés pour changement de connexion. Le reste était déjà candidat. Cette comparaison décrit les admissions, sans démontrer leur rentabilité.

## Taille des positions

Une seconde expérience préenregistrée teste des notionnels de 24, 40, 49 et 50 USD avec la sélection canonique des carnets, le même délai de 60 s et un horizon de 120 s. Sur les six tranches, les nombres de positions clôturées sont respectivement 1 395, 1 022, 691 et 630. Le témoin à 50 USD retrouve exactement les compteurs du replay précédent.

La couverture reste `UNPROVEN` sur les six tranches pour chaque taille. Aucun PnL net validé ni classement économique ne découle de ces nombres. Les minimums et arrondis propres à chaque marché doivent encore être prouvés pour une politique déployable. Aucune taille n’est activée automatiquement. Voir `RESEARCH_CODEX_DIMENSIONNEMENT_20261215_V1.json` et sa prédéclaration pour les compteurs et empreintes.

## Marquage après signal et identité des sources

`RESEARCH_CODEX_MARQUAGE_APRES_SIGNAL_20261215_V5.json` décrit les mouvements observables sur six tranches. Sur 6 559 signaux locaux, 4 910 ont une entrée mesurable. Les sorties manquantes restent comptabilisées. `RESEARCH_CODEX_SYNTHESE_MARKOUT_20261215_V4.json` fournit les moyennes descriptives par case et horizon, ainsi que le résultat du retrait d’une tranche à la fois. Les frais et spreads indicatifs ne couvrent pas la profondeur ni le funding.

La case `DANS_LE_SENS/MAJEUR/GROS` à une heure mérite une étude sur des jours neufs. Elle a été choisie après examen des résultats et ne démontre aucun PnL. La prédéclaration exploratoire `RESEARCH_CODEX_HYPOTHESE_L2_MAJOR_20261215_V3.json` conserve cette limite et la fenêtre prévue. Aucun candidat n’est activé par ce document.

Les rapports V5 de marquage et V4 de précision incluent une empreinte conservatrice du code Python du runtime, des outils concernés et de `pyproject.toml`. Une modification de source pendant l’étude interrompt sa publication. Cette empreinte ne remplace pas l’identité des données ni les reçus de certification. Les versions antérieures sont conservées pour la traçabilité.

## Replays exploratoires du 15 décembre

`RESEARCH_CODEX_REPLAY_HYPOTHESE_L2_20261215_V2.json` rejoue l’hypothèse à une heure. Sur six tranches, 604 signaux sont retenus, mais aucune position n’est clôturée de façon mesurable. Les refus comprennent les ruptures de connexion, les carnets manquants et le funding non fourni. La prédéclaration historique ne suffit pas à valider la stratégie.

`RESEARCH_CODEX_HYPOTHESE_HORAIRE_20261215_PREDECLARATION.json` fixe une expérience distincte à quinze minutes. Elle exclut à l’instant du signal les fenêtres susceptibles de traverser un règlement horaire, en incluant les retards maximaux du replay. Le témoin reçoit le même filtre horaire. `RESEARCH_CODEX_REPLAY_HYPOTHESE_HORAIRE_20261215_V1.json` compte 431 signaux retenus et 54 positions clôturées. Les six tranches restent `UNPROVEN`. Les résultats partiels sont censurés et ne démontrent aucun PnL économique.

`RESEARCH_CODEX_TAILLES_HORAIRE_20261215_V1.json` compare les tailles 24, 40, 50 et 75 USD. Les nombres de positions clôturées sont respectivement 114, 78, 54 et 51 pour le candidat. À 50 USD, les résultats reproduisent exactement le replay précédent, candidat et témoin. Aucune tranche n’a une couverture complète pour ces tailles. Le nombre de clôtures ne suffit pas à choisir une taille rentable.

Les paramètres sont exploratoires et sélectionnés après observation de l’historique. Une validation indépendante nécessitera des données horodatées, une couverture L2 continue et des coûts complets. Les outils restent hors du moteur actif.

Les recherches bibliographiques ont notamment orienté les contrôles de coûts et de causalité. Voir [Fee Structure and Order Flow Informativeness](https://link.springer.com/chapter/10.1007/978-3-032-18109-1_13) et [Microstructure alpha](https://www.frontiersin.org/journals/blockchain/articles/10.3389/fbloc.2026.1811716/full). Ces études portent sur d’autres marchés ou horizons et ne valident pas Copy-Vault.

## Connexion observée au signal

`RESEARCH_CODEX_CONNEXION_HORAIRE_20261215_V1.json` compare la sélection habituelle à la connexion et l’époque observées au signal. La sélection exige maintenant une réception explicite, un horodatage exchange cohérent et une observation réelle. Une heure reconstruite à partir du seul timestamp du carnet ne suffit plus.

Sur l’hypothèse à quinze minutes, les clôtures du candidat passent de 54 à 61 et celles du témoin de 98 à 103. Les refus changent de nature, notamment vers les carnets d’entrée ou de sortie absents. Aucune des six tranches ne présente une couverture complète. Cette comparaison ne prouve aucun avantage économique. Les rapports antérieurs utilisant la sélection de référence sont historiques et doivent être reproduits avec le nouveau contrôle avant réutilisation.
