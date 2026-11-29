# Tableau des pistes — état au 29/11/2026 (soir)

Une ligne par piste mesurée. PAPER uniquement, 100 USDC fictifs. Tous les chiffres sont **après coûts** sauf mention « brut ».
Règle commune : déclarée au registre avant la mesure ; suivi PAPER seulement si le gain net est positif avec t ≥ 3.
Détail de chaque mesure : `docs/audit/AVANCEMENT_OBJECTIF.md` ; fichiers de résultats : `runtime/reports/copy_vault_quant_lab/facteurs_marche/`.

**En une phrase : sur environ 85 pistes, aucune ne donne un avantage prouvé. Trois pistes modestes sont suivies en PAPER dans un compte unique, et une quatrième (choisir les leaders sur leur habileté à 24 h) est gelée pour un test en avant.**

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
| 99 et suivantes | Vraie dispersion d'habileté entre leaders | 4 h : 5,5 bps, aucun au-dessus du coût ; **24 h : 18 bps, 6 leaders au-dessus du coût**, tenue non prouvée (t 1,1) | **Ouverte : test en avant gelé le 29/11, jugement après 30 jours** |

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

## Ce que la journée a appris, en trois lignes

1. **Le coût décide de tout.** Les effets réels trouvés (retour après une poussée, retour vers l'oracle) font 5 à 15 bps ; un aller-retour coûte 11 bps sur les meilleurs coins et 30 à 60 sur les autres.
2. **Trois faux positifs ont été évités par un contrôle** : TWAP (+43 bps), ordres non servis (+56 bps), dépassements (+15 bps). Chaque fois, l'information utilisée n'était pas connue à l'entrée, ou le prix n'était pas un prix auquel on traite.
3. **Le magasin de données existe** (`tools/magasin_barres.py`) : transactions, carnets à la minute et à la seconde, intérêt ouvert, écart avec Binance, sources externes rangées à part.
