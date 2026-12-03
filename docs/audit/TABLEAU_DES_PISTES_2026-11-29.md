# Tableau des pistes — état au 29/11/2026 (soir)

Une ligne par piste mesurée. PAPER uniquement, 100 USDC fictifs. Tous les chiffres sont **après coûts** sauf mention « brut ».
Règle commune : déclarée au registre avant la mesure ; suivi PAPER seulement si le gain net est positif avec t ≥ 3.
Détail de chaque mesure : `docs/audit/AVANCEMENT_OBJECTIF.md` ; fichiers de résultats : `runtime/reports/copy_vault_quant_lab/facteurs_marche/`.

**En une phrase : sur environ 85 pistes, aucune ne donne un avantage prouvé. Trois pistes modestes sont suivies en PAPER dans un compte unique. La dernière piste ouverte (choisir les leaders sur leur habileté) a été jugée sur le long historique : négative.**

## Ce qui est suivi en PAPER (compte unique de 100 USDC)

| Piste | Part | Ce qu'on en attend, sans garantie | État |
|---|---:|---|---|
| Dépôt dans HLP | 40 % | +1,28 % par mois sur 31 mois, mais ≈ +0,15 % par mois sur les six derniers | Gelé, suivi |
| Portage couvert (achat au comptant + vente du contrat) | 30 % | 3,5 à 5 % par an sur le capital au rythme récent | Gelé, suivi |
| Surprise de volume, 4 heures | 20 % | Non prouvée hors échantillon (+3,9 % sur 276 jours, p 0,40) | Gelée, suivie |
| Réserve | 10 % | 0 | — |

Premier relevé du compte : −0,04 USDC (frais du portage provisionnés). Ordre de grandeur attendu : 0,3 USDC par mois.

Règles écrites à l'avance : arrêt total si le compte perd 5 USDC sur 30 jours ; arrêt d'une piste à −10 % ; aucune promotion automatique.
HLP : pire mois connu −6,0 % (soit −2,4 USDC sur sa part), gain récent +0,06 USDC par mois.

## Copier les leaders (275 986 décisions, 111 jours)

| N° | Piste | Chiffre clé | Verdict |
|---|---|---|---|
| — | Copie simple, sortie à 4 h | −13 à −22 bps | Perd ses coûts |
| 3 | Entrer au premier fill du leader | −0,6 bps contre 0,0 à 5 min | Le retard n'est pas la cause |
| 5, 6, 8, 9 | Taille inhabituelle, funding encaissé, tri par modèle, accord du prix récent | Aucun \|t\| ≥ 3 positif | Rien |
| 10, 11, 105 | Contrer les ouvertures ; contrer les perdants ; suivre les leaders bien notés | Bien notés : −15 bps ensuite | Rien |
| 102 | Combien de leaders ont un vrai avantage ? | 2 sur 35 à t ≥ 2 (0,8 attendu par hasard) | Aucun démontrable |
| 98 | Leaders gagnants sur deux fenêtres | −21 bps (t −2,6) | L'inverse d'une persistance |
| 32 | Note récente du leader | −4 bps (t −1,2) | Rien |
| 19, 18, 24 | Consensus large ; flux des leaders de l'heure précédente ; réductions simultanées | −4 à +6 bps, \|t\| < 2 | Rien |
| 23, 26, 27 | Coin nouveau pour le leader ; spécialistes ; session | +6 (t 0,3) ; −33 ; toutes négatives | Rien |
| 40, 59, 90 | Après un mouvement violent ; coin calme ou agité ; marché jeune | \|t\| < 2 | Rien |
| 21 | Retournement complet d'un leader | 7 cas | Pas mesurable |
| 22, 43 | Réduction ou renfort d'une position en gain | −30 (t −3,9) ; −21 (t −2,6) | Rien à gagner |
| 37, 38, 39, 63 | Sortir avec le leader ; prise de gain ; couper si rien ne bouge ; arrêt à −100 bps | −45 ; −19 ; −21 ; −21 (référence −22) | Aucune sortie ne crée d'avantage |
| 36 | Ordre passif au prix du leader | −35 bps (t −3,0) ; version « confirmée » −2 | Servi quand le prix repart contre nous |
| 62 | Copie couverte par du BTC | Net −23 bps (t −12) | Ajoute un coût |
| 25, 29 | Levier du vault ; vault en forte perte | −14 ; −26 (t −3,3) | Rien ; un vault en perte est pire |
| 54, 56 | Écart avec Binance ; intérêt ouvert | −15 ; effet de marché | Rien |
| 74 | Le prix revient après la poussée d'un leader (vrais prix) | Retour de 5 à 9 bps, coût 11 bps | Réel mais non rentable |
| 1 | Ordres en attente des leaders | Déjà rejeté par le labo le 24/11 | Rien |
| 2, 66, 71 | TWAP annoncés | +8,6 bps (t 1,0), placebo +10,8 | Rien (un faux positif écarté) |
| 41 | Copier quand l'écart achat-vente est bas (écart réel) | −9 bps sous la médiane du coin, −5 au-dessus | Rien |
| 99 et suivantes | Vraie dispersion d'habileté entre leaders | 4 h : 5,5 bps, aucun au-dessus du coût ; **24 h : 18 bps, 6 leaders au-dessus du coût**, tenue non prouvée (t 1,1) | Jugée sur le long historique, ligne suivante |
| 7 | **Recopier chaque jour les positions des meilleurs leaders, en marche avant (753 jours)** | Meilleur quart ~~−10,7 bps par jour (−3,20 USDC par mois sur 100) ; pire quart +0,2~~ **corrigé le 30/11 : −5,2 bps par jour (−1,55 USDC par mois), pire quart −2,3** (le tri retombait sur l'ordre du fichier quand toutes les notes étaient égales) | **Close : les mieux notés font ensuite pire** |

## Choisir des vaults

| N° | Piste | Chiffre clé | Verdict |
|---|---|---|---|
| 45 | Sortir d'un vault à −10 % de son plus haut | −7,2 % le mois suivant contre −2,0 % (t −2,3) | Indication, sous le seuil |
| 48 | Éviter les gains concentrés sur un mois | −3,3 % contre +0,8 % (t −1,2) | Rien |
| 49 | Tendance des vaults à 1 et 3 mois | +11,2 points (t 2,1) ; +4,8 (t 1,5) | Sous le seuil |
| 13, 14, 52 | HLP : taille, mois précédent | Rend moins quand il est gros (corr. −0,43) ; +0,18 (t 1,1) | À surveiller, rien à exploiter |

## Facteurs de marché (hors famille CopyVault, recherche seule)

| N° | Piste | Chiffre clé | Verdict |
|---|---|---|---|
| — | Surprise de volume, 4 h (hors échantillon) | +3,9 % en 276 jours, p 0,40 | Non prouvée, suivie en PAPER |
| — | Nouvelles cotations (hors échantillon) | 5 événements, moyenne +1,8 % | Non prouvée |
| — | Déblocages de jetons | Excès +1,7 % (p 0,11) | Rien |
| 91 | Flux d'ordres | Explique l'heure en cours (IC 0,19), pas la suivante (t −1,4) | Rien |
| 96, 80 | Heure de la journée ; règlement horaire du funding | IC 0,002 ; +4 bps (t 1,9) | Rien |
| 53 | Acheter un funding très négatif | −168 bps (t −3,3) | Réfutée |
| 53 miroir | Vendre un funding très négatif | +61 bps en 2026, −45 sur 2024-2026 ; pertes > 100 % | Non répliquée |
| 84 | Vendre un funding très positif | +1,5 bps (t 0,0) | Rien |
| 81 | Portage seulement après une bonne semaine | BTC 9,6 % contre 14,4 % par an tenu en continu | On garde le portage continu |
| 57 | Prime extrême, retour vers l'oracle | −50 bps (t −14) | Réfutée |
| 95 | Foule et funding (source externe) | IC −0,006 | Rien |
| 55, 75 | Dépassements de prix (vrais prix, à la seconde) | −14 bps (t −8) ; le « retour » venait d'un prix noté en retard | Close |
| 76 | Rafales de liquidations | +23 bps à 60 min (t 0,7), 73 cas | Trop peu de cas |
| 78, 111, 112 | Se placer en face (ordres passifs) | −1,9 bps à 5 min (t −2,6), borne haute | Rien |
| 79 | Déséquilibre du carnet | +0,6 bps à 1 min (t 9,1) de milieu à milieu ; −15 bps aux vrais prix | Réel, vingt fois plus petit que le coût |
| — | Hyperliquid contre Binance à la minute | L'écart se referme de 2 à 4 bps en 15 min (t 3,6), 5 jours | Trop peu |
| 82 | Portage : quels coins, quand changer | Règle gelée 7,3 % par an sur 52 semaines ; rotation sur 7 jours 5,4 % | On garde la règle gelée |
| 114 | Coût par coin et par heure | 15 coins sous 2 bps ; l'heure ne change presque rien | Utile : liste blanche de coins |

## Hors copie de vaults (autorisé par Florent le 29/11)

| N° | Piste | Chiffre clé | Verdict |
|---|---|---|---|
| 83 | Funding entre Hyperliquid et Binance, petits coins en tension | Une semaine : +198 bps sur 5 coins. **Rejoué sur deux ans (30/11, 173 contrats, archive officielle Binance)** : +10,2 bps par semaine, t = 2,81 ; 2024 +12,7, 2025 +23,3, **2026 −6,1** ; tous les candidats −0,8 bps | **CLOSE : critère déclaré non atteint** (t < 3 et 2026 négatif) ; ≈ 0,44 USDC par mois sur 100 en moyenne, négatif cette année |
| 83 | Même chose sur les grands coins | Écart de 0 à 5 % par an | Rien |
| — | Levier sur la jambe vendeuse du portage | 3,7 % → 4,9 % par an sur le capital | Petit gain, risque de liquidation à surveiller |
| 86-89 | Contrats d'actions d'Hyperliquid : funding payé par les acheteurs | 13,8 % par an en semaine, 3,3 % le week-end (131 marchés) | Rendement possible ≈ 10 % par an en vendant le contrat face à la vraie action ; demande un compte de Bourse ; pas encore rejoué avec les prix |
| 58, 17 | Volume inhabituel ; flux des 15 minutes avant la décision d'un leader | −49 bps ; −28 bps | Rien |

## Ce que la journée a appris, en trois lignes

1. **Le coût décide de tout.** Les effets réels trouvés (retour après une poussée, retour vers l'oracle) font 5 à 15 bps ; un aller-retour coûte 11 bps sur les meilleurs coins et 30 à 60 sur les autres.
2. **Trois faux positifs ont été évités par un contrôle** : TWAP (+43 bps), ordres non servis (+56 bps), dépassements (+15 bps). Chaque fois, l'information utilisée n'était pas connue à l'entrée, ou le prix n'était pas un prix auquel on traite.
3. **Le magasin de données existe** (`tools/magasin_barres.py`) : transactions, carnets à la minute et à la seconde, intérêt ouvert, écart avec Binance, sources externes rangées à part.


## Ajouts du 30/11/2026

| N° | Idée | Résultat mesuré | Verdict |
|---|---|---|---|
| 30, 104 | Leaders notés sur gain rapporté à la pire journée | +0,5 bps/jour, t 0,05 | **Close** |
| 31 | Leaders aux jours gagnants les plus fréquents | −10,3 bps/jour, t −0,98 | **Close** |
| 33 | Écarter un leader qui change de coins | −4,1 bps/jour, t −0,44 | **Close** |
| 34 | Un seul leader par groupe corrélé | −5,4 bps/jour, t −0,62 | **Close** |
| 103 | Les plus gros comptes | **−23,3 bps/jour, t −2,22** : nettement pire que les autres | **Close** |
| 51 | HLP selon le jour de la semaine | 22 journées quotidiennes seulement | **Il faut plus de données** (≥ 90 j, fin février 2027) |
| 85 | Fermeture d'office de la jambe courte du portage | 3 cas en 14 mois, tous le 10/10/2025, aucun sur HYPE/ZEC/BTC/ETH | **Close** : risque rare, coût borné ; recouvrir aussitôt |
| 44 | Chaque mois, HLP ou les vaults réguliers selon les 3 derniers mois | +1,08 %/mois (t 2,65) contre **HLP seul +1,28 %/mois (t 3,65)** sur 31 mois | **Close** : HLP seul fait mieux |
| 47 | Vaults calmes contre vaults agités | calmes −1,02 %/mois, agités −7,96 %/mois | **Close** : les calmes perdent aussi (fuir les agités, déjà dans la règle) |
| 50 | Vaults actifs sur les nouveaux marchés | 2 mois exploitables seulement | **Non concluant** |
| 46 | Vaults où le leader a beaucoup de son propre argent | la part du leader n'est pas collectée (seule sa commission l'est) | **Non mesurable** sans changer la collecte |
| 83 bis | **Écart de funding Hyperliquid–Binance en position FIXE, 10 grandes cryptos** | **+6,7 bps/semaine, t 5,42**, 87 % de semaines gagnantes ; 2024 +8,2, 2025 +10,0, 2026 +2,1 ; BTC+ETH +7,6 (t 7,95) | **Critère déclaré atteint : suivi PAPER gelé** (petit : ≈ 3,5 %/an ; compte Binance nécessaire) |
| Labo 22 | Copier quand le leader avait déjà une forte position (≥ 20 % du vault) | suivre 4 h −2,7 bps (t −0,37) ; contrer 4 h −20,8 | **Close** |
| Labo 21 | Copier quand le leader a des ordres en attente dans le même sens | suivre 24 h −129,9 (t −2,01) ; contrer 24 h +102 (t 1,58, 16 j) | **Close** (trop peu de jours) |
| Labo 19 | Copier après plus de 50 000 $ de liquidations sur le coin dans l'heure | suivre 24 h +130 (t 1,39, 13 j) | **Close** pour l'instant ; à revoir avec plus de jours |
| 77 | Indicateur de stress des carnets | heure calme + carnets élargis → heure suivante 103,5 bps contre 62,6 (t 3,55) | **Validé comme alerte de risque** (pas un gain) |
| Labo 49 | Recherche automatique de signaux (8 signaux, procédure déclarée) | aucun signal à \|t\| ≥ 3 sur 12 jours de choix | **Aucun candidat** |
| 86 | Dérive du week-end sur les contrats d'actions (suivre ou contrer, dimanche 22 h → lundi 15 h UTC) | 1 seul week-end complet (13-16/11, 56 contrats) : suivre +263 bps net | **Il faut plus de données** |
| 87 | Suivre les vrais contrats à terme américains à leur réouverture | nos relevés n'ont pas les contrats à terme du CME | **Non mesurable** sans source externe |
| 89 | Écart après des résultats d'entreprise hors séance | il faut le calendrier des résultats | **Non mesurable** sans source externe |
| Labo 25 | Copie en ordres passifs : plafond (aucun coût agressif, 1,5 bps par côté, toujours servie) | 4 h : +1,3 bps (t 0,6) ; 12 h : −3,0 ; 24 h : +1,9 (t 0,4) ; 48 h : −3,3 — 110 jours | **Close** : même gratuite, elle ne rend pas la copie rentable |
| Chantier 7 | Décroissance de l'avantage du leader après notre entrée (corrigée le 30/11 : l'instant n'est plus pris pour un prix) | avant notre entrée : −11,1 bps (t −5,3) dans le sens du leader ; après : ≈ 0 à 5, 15, 30, 60 et 240 min (253 677 décisions, 35 jours) | **Close** : aucun horizon court ne couvre 12,4 bps de coût |
| 86 (suite, 1/12) | Dérive du week-end sur les contrats d'actions, **rejouée sur 32 week-ends** (123 contrats `xyz`, prix de marque CryptoHFTData depuis le 9/04/2026, même règle, mêmes 25 bps) | suivre **−51,7 bps** par week-end (t −1,67) ; contrer +1,7 bps (t 0,05) | **Réfutée** : le seul week-end vu le 30/11 était une exception |
| Labo 50 (1/12) | Écart de funding entre deux bourses HIP-3 sur la MÊME action (vendre le funding haut, acheter le bas) ; 47 paires, 228 jours, 12 réglages, découpage 50/25/25 | test : +0,20 bps/jour à 10 bps de coût (t 0,55) ; apprentissage ≈ 0 ou négatif pour les 12 réglages | **Close** : les fundings des deux bourses sont trop proches |
| Labo 51 (1/12) | Portage couvert élargi à toutes les paires « comptant + contrat » d'Hyperliquid (43 paires négociables : cryptos, actions et or tokenisés) ; règle gelée du labo sans réglage, puis 9 réglages choisis sur la première moitié ; prix réels des deux jambes, coûts mesurés dans les carnets | élargir : −0,21 %/an du capital (t −0,28) ; rotation choisie, TEST de 71 jours : +5,88 %/an (t 4,47), +4,49 à coûts doublés, mais −0,18 %/an face à « tenir HYPE + ZEC » (+6,06 %/an, t 5,85) | **Portage confirmé positif hors échantillon avec les deux jambes ; aucune amélioration trouvée.** Données jusqu'au 18/10 ; règle gelée, fenêtre du 19/10 jamais regardée, en attente d'extraction |
| Labo 51 (suite, 1/12 soir) | Le portage couvert jugé sur une fenêtre JAMAIS REGARDÉE (règle, univers de 75 paires et coûts gelés avant ; 19/10 → 29/11/2026, 42 jours, départ à plat, entrée et sortie payées) | règle gelée +0,40 % du capital (≈ +3,5 %/an), +0,01 % à coûts doublés ; « tenir HYPE + ZEC » +0,51 % (≈ +4,4 %/an) | **Confirmé hors échantillon** (critère déclaré atteint) ; petit ; la rotation ne bat pas la simple détention |
| Labo 52 (1/12) | Portage à petite capacité : jeton DRV acheté, contrat `para:DRV` vendu (vu après coup dans la fenêtre) | funding officiel payé 96 %/an depuis le 20/10 (90 % des heures) ; tenir 41 jours : +4,83 % du capital, pire baisse −0,34 % ; mais 6,6 %/an le 1/12, carnet mince, marge isolée | **Non prouvé (a posteriori)** : suivi en avant déclaré le 1/12, jugement après 28 jours, référence HYPE |
| Labo 53 (1/12) | Portage PURR (jeton acheté, contrat vendu), sans levier. Test déclaré avant de regarder, sur le funding du coffre d'avant mai 2026 (542 jours jamais regardés) | C1 : 0,458 bps/h, soit 40 %/an (barre du projet : 0,266) ; C2 : PURR − HYPE +10 %/an, t 3,49. Deux jambes réelles sur 754 jours : 26 à 29 %/an du notionnel à chaque semestre depuis 2025, écart de prix cumulé −0,54 %. Sur le capital : 11 à 14 %/an (HLP : 8 %/an sur un an) | **Prime prouvée hors échantillon (critères atteints)** ; risque : pointes de +90 à +113 % en un jour, donc sans levier et marge complétée d'heure en heure ; suivi en avant lancé le 1/12, jugement ≈ 29/12 |
| Labo 53 (correction, 1/12 soir) | Portage PURR simulé heure par heure sur 14 mois, sans levier, avec recalage des deux jambes dès que le prix bouge de 20 ou 30 % (coûts comptés) | net 8,6 à 9,0 %/an du capital (≈ 10 % remis à l'échelle du funding officiel) ; 17 à 45 recalages par an ; 0 liquidation ; marge minimale 37 à 50 % (limite 16,7 %) | **Le rendement réaliste est ≈ 9-10 %/an du capital**, pas 11-14 % : la ligne précédente ne comptait pas les recalages |
| Labo 54 (1/12 soir) | Copy-Vault : les trois essais du 19/11 à borne basse positive (n° 148777, 148823, 149161), rejoués sur LEUR corpus et LEUR fenêtre TRAIN avec le moteur d'aujourd'hui, levier ramené à 1 (contrat PAPER) | archivé +0,68 / +0,67 / +1,48 USD par jour actif (leviers 2, 1, 5) ; rejoué −0,88 / −0,08 / +0,23 USD par jour actif (39, 6 et 19 trades, 3 jours actifs) | **Non reproduits** : le levier gonflait l'exposition et le moteur ne réservait pas encore frais et glissement sur le capital ; un seul reste positif, six fois plus petit, sans borne basse positive |
| Labo 55 (1/12 soir) | Continuité des carnets après la correction des collecteurs du 22/11 : part des signaux suivis de l'entrée à la sortie sur la même connexion | 19/11 : 22 % à 15 min, 0 % à 30 min, 0 % à 1 h ; 23/11 : 37 à 62 % à 15 min, 24 à 55 % à 30 min, 6 à 44 % à 1 h | **Les durées longues sont enfin mesurables** depuis le 23/11 ; il faut une dizaine de jours de cette qualité pour conclure (≈ 8/12) |
| Labo 56 (1/12 soir) | Copy-Vault, hypothèse pré-enregistrée « durée ≥ 15 min ET carnet penchant dans le sens du trade ET stop ≥ 90 bps », à rejouer sur des jours jamais vus (19 → 29/11) | sur les essais déjà vus (ancien moteur) : 77 essais, médiane +0,14 USD par jour actif contre −0,56 pour les témoins | **En cours** (rejeu lancé le 1/12 à 23 h 07 par le lanceur du labo) ; chiffres d'origine gonflés par l'ancien moteur, donc attente basse |
| Labo 57 (2/12 nuit) | Copy-Vault : les trois mêmes essais (n° 148777, 148823, 149161), gelés puis rejoués UNE fois sur dix jours jamais vus (19 → 28/11), levier 1, test écrit avant de regarder | 287 / 30 / 45 trades sur 8 / 7 / 7 jours actifs ; net −25,44 / −8,69 / −16,17 USD sur 100 USD, soit −3,18 / −1,24 / −2,31 USD par jour actif ; 2 jours positifs sur 22 | **Réfutés hors échantillon** : aucun ne tient, le témoin inversé fait au moins aussi bien. Au passage, deux défauts du labo corrigés : le moteur annulait tout un segment à la première inversion d'entrée (règle « un seul ordre en vol »), et le chargement prenait 4,3 Go (2,6 Go maintenant, données identiques) |
| Labo 58 (2/12 nuit) | Pourquoi les trois candidats perdent : décomposition par l'évaluateur lui-même (brut, frais, écart, glissement, prix parti pendant le délai), pour le trade suivi et pour son jumeau en sens inverse | 287 trades : mouvement après l'entrée −2,7 pb, coûts 18,9 pb (frais 9,0 ; écart 3,2 ; délai 6,4), net −15,2 pb ; sens inverse −8,4 pb. Sur 30 et 45 trades : mouvement −23 et −36 pb, sens inverse +8,1 et +1,2 pb | **Ce sont les coûts, pas le sens.** Sur le seul échantillon assez grand le prix ne va nulle part ; les « retours » vus sur 30 et 45 trades ne résistent pas à la mesure sur tous les signaux (Labo 60) |
| Labo 59 (2/12 nuit) | Défaut du labo : le chargeur de phase 2 dédoublonnait les signaux sur (coin, instant de réception) parce que sa clé lisait deux champs absents des vrais signaux | corpus 19-29/11 : 92 317 signaux distincts, 47 591 gardés, **44 726 écartés à tort (48 %)**, 10 856 clés mêlant des vaults différents ; corpus 13-18/11 : 8 % perdus | **Corrigé** (identité = identifiant du signal ; carnets inchangés, empreintes identiques). Tous les essais du labo passés par ce chemin avaient vu environ la moitié des signaux. Contrôle des trois candidats sur le corpus complet (86 731 signaux au lieu de 45 140) : −25,95 / −7,12 / −11,56 USD sur 294 / 28 / 93 trades — aucun ne tient, et le sens inverse perd aussi (−16,81 / −0,16 / −5,99 USD) |
| Labo 60 (2/12 nuit) | Copy-Vault, mesure de fond écrite d'avance : après l'entrée d'un suiveur (signal + 60 s), le prix bouge-t-il de plus que le coût d'un aller-retour, dans un sens ou dans l'autre ? Tous les signaux, 5 / 15 / 30 / 60 min, 12 cases | 92 317 signaux, 67 050 mesurés. Mouvement dans le sens du leader : +0,3 / +1,0 / +1,8 / −1,1 pb (6 jours), −0,4 / −0,6 / −0,7 / −4,0 pb (4 jours). Coût 12 à 14 pb. Net en suivant −13,8 [−14,8 ; −12,7] pb à 5 min ; en inversant −15,2 [−16,2 ; −14,2] | **Réfuté au preneur, dans les deux sens : 0 case retenue sur 104.** La moins mauvaise (majeurs, 5 min) reste à −6,1 pb. Inscrit aux lois mesurées. Rouvrir seulement avec un coût mesuré sous 2 pb ou un signal qui déplace le prix de plus de 15 pb |
| Labo 61 (2/12 nuit) | Copy-Vault : le talent d'un leader persiste-t-il ? Rang des leaders d'une période à l'autre, puis marche en avant (chaque jour, ne garder que les leaders au net passé positif), 1 à 60 minutes, suivre et inverser ; écrit d'avance | 120 leaders. Corrélations de rang de −0,26 à +0,40, toutes compatibles avec zéro. Net des leaders choisis : −11,7 [−18,6 ; −5,1] pb à 15 min ; +2,8 [−13,3 ; +17,8] pb à 5 min sur 91 grappes ; choisis moins témoins : +8,2 pb à 2 min, +16,3 pb à 5 min | **Pas de persistance, aucun couple retenu sur 14.** Un avantage relatif à 2-5 minutes, trop petit pour payer les coûts. Test en avant gelé (suivre, 5 min, jours à partir du 29/11) |
| Labo 62 (2/12 nuit) | Portage PURR et HYPE sur toute leur histoire par pas de 4 heures, avec risque de ruine, pire baisse, intervalles en blocs, Sharpe dégonflé et surapprentissage du réglage | PURR marge simple : 3 liquidations, +2,9 %/an [−14,2 ; +15,8], pire baisse −20,1 %. PURR marge double : 0 liquidation, +10,2 %/an [+6,9 ; +14,2], pire baisse −1,4 %, dégonflé 0,96. HYPE marge simple : 0 liquidation, +9,4 %/an [+6,9 ; +12,8], +4,8 %/an sur 12 mois, pire baisse −0,4 % | **Correction du 1/12 : « sans levier » ne suffit pas pour PURR** (+104,5 % en 4 heures le 12/12/2024). HYPE est la piste la plus solide ; PURR à marge double est gelé en exploratoire. Recherche isolée, hors périmètre |
| Labo 63 (2/12 nuit) | Copy-Vault : un signal vaut-il par ses circonstances ? Accord entre leaders, taille, source, marché serré, prix déjà parti ; une à la fois, seuils fixés d'avance, 5 à 60 minutes | 112 tests, 0 case retenue. Ordre ≥ 10 000 USD : +2,3 / +4,3 / +9,8 / +14,6 pb à 5 / 15 / 30 / 60 min, net −2,5 [−13,2 ; +8,6] pb à 30 min ; trois leaders d'accord : +5,7 / +8,2 pb, net −4,5 pb ; marché serré : net −8,2 pb ; le prix parti pendant le délai se défait de 3 à 9 pb | **Réfuté au preneur** : l'information existe (8 à 15 pb en une heure après un gros ordre) mais elle vaut le coût d'un aller-retour, pas plus |
| Labo 64 (2/12 nuit) | Copy-Vault : suivre les ordres ≥ 10 000 USD des leaders et tenir 1 à 8 heures ; prix lus dans les bougies de 5 minutes du coffre ; écrit d'avance | 48 tests, 0 case retenue. À 8 h : net +18,7 [−36,6 ; +76,4] pb puis +27,6 [−36,9 ; +100,4] ; par rapport au BTC +35,1 puis +28,3 pb (2 511 gros ordres, autant de ventes que d'achats) ; à 1-4 h rien de stable | **Première piste cohérente, pas une preuve** : positive deux fois, mais intervalle énorme, 290 tests sur les mêmes jours, leaders peut-être choisis sur leurs gains. Contrôle hors échantillon écrit d'avance sur 13-18/11 (1 186 gros ordres jamais regardés) : +19,4 [−44,4 ; +79,4] pb, +26,1 par rapport au BTC — même signe, non significatif ; trois périodes ensemble : +21,4 pb net (erreur-type 13,8). Gelée en exploratoire ; test en avant écrit (jours à partir du 3/12, ≥ 28 jours et 1 000 grappes, jugeable vers le 31/12). Si elle est vraie : de l'ordre de +20 USD par an sur 100 USD, avec de fortes variations. **[ERRATUM 2/12 05:17 : facteur dix, lire ≈ +230 USD par an — un chiffre trop beau, raison de douter. Études publiques sur 14 mois de données Hyperliquid : +2 pb à 1 h, rien à 4 h. Le test gelé ne verrait un effet de +21 pb que 4 fois sur 10 à 28 jours : second et dernier regard écrit d'avance à 90 jours (vers le 3/03/2027).]** Le moteur ne sait pas la rejouer : à étendre |
| Labo 65 (2/12 nuit) | Gros ordres tenus 8 h, relecture : compte de 100 USD simulé (5 emplacements, sans levier), composition de la moyenne par coin, leaders contre une règle naïve de prix aux mêmes instants, puis cette règle sur tous les coins et 17 jours neufs ; tout déclaré d'avance sauf la composition | Compte simulé : −10,0 USD en 16 jours (−12,6 à −9,2 selon l'heure de départ) quand la moyenne laissait attendre +8. BTC, ETH, SOL, HYPE (84 % des ordres) : +4,2 [−30,7 ; +39,5] pb ; les 82 coins les moins traités apportent toute la moyenne (+22 pb). Règle naïve +30,4 pb, leaders +31,0 ; règle naïve partout, jours neufs : −4,4 [−27,5 ; +21,0] pb | **Très probablement un effet de moyenne, pas une stratégie.** Rien pour un compte de 100 USD. Les deux regards en avant restent gelés (28 jours, puis 90 jours vers le 3/03/2027) ; un « candidat » ne vaudra que si le compte simulé est positif |
| Labo 66 (2/12 après-midi) | Moteur de recherche du labo, conduit par le pilote autonome : ordres de leaders d'au moins 3 000 USD (23 684 signaux, 111 leaders), corpus du 19/11 au 29/11, 20 paramètres tirés par suite de Halton, capital PAPER de 100 USD | Clos à 14:49 après 4 lots : 256 essais, tous rejetés aux portes d'apprentissage ; 227 comptés, de −6,27 à +0,005 USD par jour actif (médiane −2,27). 1 essai en gain en moyenne (n° 149493 : +0,005 USD par jour, estimation prudente −0,95 ; gelé en exploratoire), 0 dont l'estimation prudente soit positive. Par durée : de −3,13 (30 s) à −1,52 (30 min). Hypothèse des durées longues : 12 essais sur 30, médiane −1,16 contre −1,88 et −2,51 pour ses témoins (à 14:11, sur 128 essais : 4 essais, −1,24 contre −1,41 et −2,79) | **Rien de solide.** Le meilleur de 128 essais sans effet tombe près de zéro par hasard. Le corpus (5 jours actifs) ne peut pas juger l'hypothèse (6 exigés) : le pilote l'a fermé de lui-même après 4 lots et repartira sur le corpus suivant. ⚠ Un second lot lancé à 13:04 avait refait les 64 mêmes essais (campagne rouverte par l'index du coffre) : corrigé le jour même. |
| Labo 67 (2/12 soir) | Frais par marché : le rejeu compte 4,5 pb par jambe partout ; barème officiel relu et rapport mesuré sur les fills des leaders (taux du marché ÷ taux du même leader sur les cryptos, 13 → 21/11) | 121 marchés d'actions, d'indices et de matières premières (« xyz », « io », « para ») à exactement 0,20 : 0,9 pb au preneur, 0,3 pb en passif ; 5 marchés à 2,00 (GOLD, MSTR, BMNR, STRC, PURRDAT) ; écart payé 0,9 pb ; **aller-retour à 2,7 pb, contre 9,2 à 12 sur les cryptos** | **Fait de coût** : à porter au rejeu (barème par marché) et à la collecte (positions de ces marchés) |
| Labo 68 (2/12 soir) | Copier ou inverser un signal de leader sur les marchés à frais réduits, 5 à 60 minutes, au preneur ; écrit d'avance, 24 tests (tous, ordres ≥ 10 000 USD, trois leaders d'accord) | 398 520 signaux, 244 421 mesurés : mouvement après le signal +0,1 pb ; net suivre −2,7 [−2,9 ; −2,5] pb, inverser −2,9 ; confirmation −2,8 / −3,4 | **Réfutée** (0 case sur 24) : ce n'est pas le coût, c'est l'absence de mouvement |
| Labo 69 (2/12 soir) | Traiter contre un mouvement d'au moins 10 ou 20 pb en cinq minutes, au preneur, sortie à 15, 30, 60 minutes ; prix seul et instants des leaders ; écrit d'avance, 24 tests | le prix revient : brut +1,0 à +6,6 pb (22 lignes sur 24) ; coût 2,9 à 4 pb ; net de −5 à +2 pb ; meilleure ligne +2,1 [−1,2 ; +5,3] puis −3,7 | **Réelle mais égale au coût** (0 case sur 24) |
| Labo 70 (2/12 soir) | Être celui d'en face : le dollar passif sur ces marchés à 0,3 pb de frais, sortie au marché ; puis l'épreuve « fin de file » (ordre servi seulement si le prix traverse son niveau, à son prix) ; écrits d'avance, 9 + 12 tests | dollar passif moyen contre un mouvement ≥ 20 pb, 30 min : **+2,3 [+0,6 ; +4,0] puis +5,5 [+3,7 ; +7,4] pb** (borne haute) ; en fin de file : **−5,0 [−7,2 ; −2,9] puis −4,3 [−6,6 ; −1,9] pb** (252 757 ordres, 33,7 % servis) ; sans condition : +0,4 à +0,6 pb au milieu, soit les frais | **Réfutée en fin de file** : le gain est celui des teneurs de marché qui recotent en continu |
| Labo 71 (3/12 après-midi) | Marchés à frais réduits : suivre ou contrer la salve AGRESSIVE d'un leader SANS DÉLAI (entrée 2 s après son premier fill, à l'heure de la bourse — borne haute, nous la voyons 153 s après en médiane) ; écrit d'avance, 12 tests, un seul regard | 106 757 salves, 55 702 mesurées : net −2,1 à −3,2 pb en suivant, −2,8 à −4,5 en contrant (1, 5, 15 min) ; le prix bouge de +2,2 pb dans le sens du leader DÈS son ordre, puis plus rien jusqu'à 5 min | **Réfutée, 0 sur 12** : la collecte en direct de ces marchés (n° 318) ne servirait pas à copier |
| Labo 72 (3/12 après-midi) | Ventes forcées après un gros retrait des déposants d'un vault (le gérant doit alléger ses positions : pression sur les prix de ses grosses lignes) | 18 632 retraits enregistrés depuis le 10/08, **montant connu pour aucun** : le collecteur cherchait `usdc` alors qu'un retrait de vault porte `netWithdrawnUsd` et `requestedUsd` (documentation Hyperliquid) | **Non mesurable au 3/12** ; lecteur corrigé le 3/12 (4 tests, 4 fautes attrapées) ; le collecteur relit 90 jours à chaque passage : mesurable après son prochain passage et un passage du certificateur |
