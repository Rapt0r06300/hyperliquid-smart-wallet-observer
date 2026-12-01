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
