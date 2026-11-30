# Le labo en une page (30/11/2026)

Ce que fait le labo d'Alina, avec quoi, et où en est la recherche d'un gain. **PAPER, lecture seule** : aucun ordre réel ni testnet, aucune clé de place de marché, aucun transfert.

## 1. Les données

| Couche | Où | Ce qu'il y a |
|---|---|---|
| Coffre certifié | `runtime/coffre_certifie/local` (+ copie SAFE-cloud) | Tout ce que les collecteurs enregistrent : transactions des leaders, carnets, contextes de marché, funding, liquidations, courbes des vaults. Scellé, jamais modifié. |
| Magasin de barres | `runtime/research_lab/magasin_barres` (0,7 Go) | Le coffre réduit en barres à la minute ou à la seconde : flux d'ordres, carnets (317 coins), états de marché, positions des leaders (4,95 M transactions, 633 leaders). Construit par `tools/magasin_barres.py`, complété chaque jour. |
| Sources externes | `runtime/reports/copy_vault_quant_lab/facteurs_marche/externe_*` | Archive publique de Binance (funding et prix, 173 contrats depuis août 2024) ; carnets d'octobre 2026 de CryptoHFTData. **Toujours rangées à part, jamais mêlées à nos enregistrements ni comptées dans les journées du labo.** |

Les 28 fichiers externes « IRONFLOW » trouvés dans le coffre sont exclus par défaut.

## 2. La méthode (non négociable)

1. **Déclarer avant de mesurer** : une ligne dans `REGISTRE.ndjson` (règle, paramètres, critère de réussite).
2. **Unité = le jour** (ou la semaine). Seuil de travail |t| ≥ 3 ; seuil global ≈ 3,3 à 3,7 selon le nombre d'essais.
3. **Contrôles** : dates placebo, témoins à mouvement égal, coûts réels par coin, prix exécutables du carnet, rien d'inconnu à l'entrée, refaire sur une autre période.
4. **Puissance d'abord** (`tools/puissance_des_tests.py`) : une mesure qui ne peut rien conclure n'est pas lancée.
5. **Hors échantillon une seule fois** ; ensuite, seul le suivi PAPER après gel compte.

## 3. Le compte PAPER unique

`tools/compte_paper_unique.py` additionne les pistes gelées sur un compte fictif de 100 USDC :

**Répartition V2, gelée le 30/11 par Florent** (la V1 du 29/11 n'était pas exécutable : Hyperliquid refuse tout ordre de moins de 10 $) :

| Part | Piste | Statut |
|---|---|---|
| 50 % | Dépôt HLP | meilleure série mesurée (+1,28 %/mois sur 31 mois), mais ≈ +0,15 %/mois récemment |
| 40 % | Portage couvert sur HYPE et ZEC, 10 USDC par jambe | 3,5 à 4,5 %/an sur le capital attendus |
| 10 % | Réserve | non investie |

La piste « surprise de volume 4 h » sort du compte (≈ 48 positions de 0,41 USDC : impossible à 100 USDC) ; son suivi PAPER continue pour la recherche.

Règles d'arrêt écrites avant (29/11) : arrêt total à −5 USDC sur 30 jours ; arrêt d'une piste à −10 %. Règles de survie du 30/11 (`tools/regles_de_survie.py`) : test séquentiel, perte par position, plafonds, pires journées, sources en retard, annonces à risque, coût du capital. **Tout est constat, jamais action automatique ; aucune promotion sans décision de Florent.**

Ordre de grandeur attendu : **≈ 0,3 USDC par mois sur 100**, et 30 jours de suivi ne suffisent pas à le prouver.

## 4. Ce qui a été mesuré

Environ 90 idées, une ligne chacune dans `docs/audit/TABLEAU_DES_PISTES_2026-11-29.md`. **Aucune n'est prouvée rentable.**

- **Copie des vaults** : testée sous tous les angles (choix des leaders, moment, sortie, exécution, contexte, prix réels, rejeu quotidien en avant). Pas de gain après coûts.
- **Hors copie** : funding, liquidations, carnet, écarts entre places, tendances, saisonnalités… Des effets réels existent mais sont plus petits que les frais (exemple : 5 à 9 bps de retour contre 11 bps de coût).
- **Dernier clos (30/11)** : écart de funding entre Hyperliquid et Binance, +198 bps sur une semaine mais +10 bps/semaine et négatif en 2026 sur deux ans.

## 5. Le passage quotidien

`tools/suivi_quotidien_labo.py` (lancé par le labo quand il est dû, en priorité basse, jamais si moins de 2 Go libres) : jours observés → suivis des pistes gelées → compte PAPER unique → habileté des leaders → diagnostic du PAPER en direct → magasin de barres.

## 6. Les contrôles (ajoutés le 30/11)

| Outil | Ce qu'il vérifie |
|---|---|
| `tools/regles_de_survie.py` | Test séquentiel, perte par position, plafonds, pires journées, sources en retard, annonces à risque, coût du capital, parité de risque : des constats chaque jour |
| `tools/executabilite_petit_compte.py` | Minimum de 10 $ par ordre, prix et tailles au pas d'Hyperliquid ; lit la source unique `hl_observer/fees/hyperliquid_fees.py` |
| `tools/puissance_des_tests.py` | Combien de jours il faut pour pouvoir prouver un gain, avant de lancer un suivi |
| `tools/pires_journees_des_pistes.py` | Les deux pires journées connues de chaque piste et son bruit quotidien |
| `tools/compteur_erreurs.py` | Plantages, échecs, refus et reconnexions dans les journaux (octets nouveaux seulement) |
| `tools/battements.py` | Depuis quand chaque composant n'a rien écrit (collecteurs, certificateur, passage quotidien, compte PAPER) |
| `tools/verdicts_du_jour.py` | Chaque verdict vivant avec sa date de calcul et la date de ses données |
| `tools/verifier_prix_paper.py` | Chaque prix d'entrée PAPER confronté au carnet enregistré |
| `tools/suite_du_jour.py` | Tests du labo, du grand livre et du risque, chaque jour s'il reste au moins 6 Go libres |
| `tools/budget_memoire.py` | Budget mémoire déclaré par étude ; arrêt propre sous 1,5 Go libres |
| `tools/puissance_du_moteur.py` | Puissance de chaque cellule du moteur de découverte, sans toucher au moteur |
| `tools/indicateur_de_stress.py` | Alerte de risque : carnets élargis partout alors que les prix sont calmes (validée, t 3,55) |
| `tools/recherche_automatique.py` | Recherche de signaux déclarée d'avance : choix sur 2/3 des jours, test unique sur le dernier tiers |
| `tools/portage_entre_places_fixe.py` | ⭐ Écart de funding Hyperliquid–Binance en position fixe sur 10 grandes cryptos : critère atteint, suivi PAPER gelé |

## 7. Où lire

| Question | Fichier |
|---|---|
| Où en est-on ? | `docs/audit/AVANCEMENT_OBJECTIF.md` (la feuille de route, tout y est écrit au fil de l'eau) |
| Quelle idée a donné quoi ? | `docs/audit/TABLEAU_DES_PISTES_2026-11-29.md` |
| Quels essais ont été faits ? | `runtime/reports/copy_vault_quant_lab/facteurs_marche/REGISTRE.ndjson` |
| Le compte PAPER aujourd'hui | `runtime/reports/copy_vault_quant_lab/COMPTE_PAPER_UNIQUE_V2.json` (la V1 sans « _V2 » est une archive) |
