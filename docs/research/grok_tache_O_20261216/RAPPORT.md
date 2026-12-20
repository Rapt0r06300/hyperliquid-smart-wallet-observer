# Tâche O : sources de ticks rejouables (recherche du 15/12/2026)

Tout ce qui suit est en lecture seule : aucun compte, aucune clé, aucun paiement. Seules les nouveautés sont listées ; ce que Florent connaît déjà est exclu.
« Vérifié » veut dire lu par moi aujourd'hui sur une source primaire (endpoint public, listing S3 ou capture). « Annoncé » veut dire écrit par le fournisseur ou sur X, sans vérification.

## 1. Les meilleures pistes, par ordre d'urgence

1. **Liquidations du 20/11/2026 : 0xArchive, compte gratuit, fenêtre glissante de 30 jours.** Vérifié par `/v1/capabilities` : liquidations Hyperliquid servies depuis le 22/12/2025.
   - Le 20/11 sort de la fenêtre gratuite vers le **20/12/2026**. Le 9-11/12 reste accessible jusqu'au 8-10/01/2027.
   - Il faut créer un compte gratuit et une clé : **décision de Florent**.
   - Ce que ça comble : le trou des liquidations 20/11 et 9-11/12.
2. **Carnet Hyperliquid en direct : `l2Book` avec `fast: true`.** Vérifié par une capture publique de 45 s sur BTC le 15/12/2026 à 22:58 UTC (fichier `preuves/capture_ws.txt`).
   - Avec `fast: true` : 83 messages, un toutes les 0,54 s, **5 niveaux** par côté.
   - Par défaut : 20 niveaux, un message toutes les 14 s environ.
   - `bbo` : un message toutes les 0,24 s environ.
   - Le flux `l2` en diffs annoncé par le blog Siebly (28/11/2026) est **refusé** par l'API publique (« Error parsing JSON »).
   - Ce que ça comble : l'enregistreur peut s'abonner aux deux modes à la fois, `fast` pour la cadence et le défaut pour la profondeur. Ça ne remplace pas un carnet complet.
3. **Lighter : trades gratuits sur AWS Open Data, liquidations comprises.** Vérifié par un listing S3 anonyme et la lecture du pied Parquet, sans télécharger de fichier complet.
   - Source : `https://aws-public-blockchain.s3.amazonaws.com/v1.1/lighter/core/mainnet/trades/date=YYYY-MM-DD/trades.parquet`, région us-east-2, sans clé.
   - Contenu : 43 colonnes, dont les comptes des deux côtés et `trade_type`, qui prend les valeurs trade, liquidation ou deleverage. On y trouve aussi les positions avant le trade et `transaction_time`.
   - Volume : 129 à 217 Mo par jour, environ 1,39 M lignes le 12/12. Le fichier publié le lendemain vers 07:03 UTC. Chaque objet a une empreinte SHA256 composite S3.
   - Couverture : depuis le 17/01/2025. Un fichier OI horaire existe aussi.
4. **Hydromancer reservoir S3** (`hydromancer-reservoir`, région ap-northeast-1, vérifiée par en-tête). Le paiement par le demandeur est vérifié ; le contenu est seulement annoncé.
   - Contenu annoncé : fills, dont liquidations, ADL et TWAP ; bougies 1 s ; carnet L2 sur 20 niveaux à la minute ; instantanés quotidiens des positions. Mise à jour quotidienne, historique jusqu'à août 2025.
   - Ce que ça pourrait combler : les liquidations 20/11 et 9-11/12, que le dépôt HF figé au 19/11 n'a pas. Aussi le L2 à la minute pour 17-22/10/2025 et 18-25/11/2025.
   - Non vérifié : il faut un compte AWS, donc une **décision de Florent**. Voir le coût réel en section 3.
5. **Dwellir, archive S3 de sorties hl-node.** Vérifié sur leur page de docs.
   - Statuts d'ordres de tous les comptes et diffs bruts du carnet depuis le 22/01/2026. Instantanés du carnet et états ABCI depuis le 14/04/2026, donc rejeu exact du carnet possible à partir de là. Fills par bloc depuis le 27/07/2025.
   - Enveloppe `{local_time, block_time, ...}` : l'heure de réception y est.
   - Payant, sur devis par email, puis clé S3 en lecture seule.
   - Ce que ça comble : les statuts d'ordres de tous les comptes, qui est le seul vrai trou sans autre solution.
6. **0xArchive, plans payants.** Vérifié.
   - L4 Hyperliquid depuis le 11/03/2026. L2 profondeur totale depuis le 01/04/2026. L2 sur 20 niveaux depuis le 15/04/2023.
   - Catalogue Parquet à l'unité : L4 4 $/Go avec un minimum de 12,50 $, L2 3 $/Go, liquidations 4 $/Go.
   - Couverture du L2 Oct/Nov 2025 : non vérifiable sans clé, car l'endpoint par symbole renvoie 401.
7. **Annoncés, non vérifiés :**
   - Hypedexer : liquidations par adresse ; CSV par wallet gratuit sans compte sur https://trade-export.hypedexer.com/.
   - CoinAPI : fichiers plats L4, payants.
   - MarketLens : L4 et liquidations, en direct seulement.
   - Convex Lake : Bybit, OKX et Binance ; prix non lu.
   - Hyperdash Data API.

## 2. Nœud non-validateur et rejeu
- **Qui publie les sorties :**
  - Hyperliquid, dans `hl-mainnet-node-data`, déjà connu.
  - Dwellir : replica_cmds, statuts, diffs, instantanés et états ABCI ; payant.
  - Hydromancer, qui publie des sous-produits.
- **Rejeu exact :**
  - Dwellir écrit que « stock hl-node has no offline replica_cmds replay command ».
  - Le carnet exact se reconstruit avec un instantané plus les diffs, d'après les docs Dwellir, à partir du 14/04/2026.
  - Pistes non officielles : [lastdotnet/hyperliquid-rust-docs](https://github.com/lastdotnet/hyperliquid-rust-docs), un hl-node rétro-documenté, et [justinalick/hl-replay](https://github.com/justinalick/hl-replay) v0.1, BTC sur données Oxford seulement. Non vérifié.
- **Limite connue :** [issue #81](https://github.com/hyperliquid-dex/node/issues/81), les ordres placés via `modify` manquent dans node_order_statuses.

## 3. Coût réel du paiement par le demandeur
Ces prix viennent des fichiers de prix publics AWS, publiés le 10/12/2026, lus le 15/12/2026.

| Région | Sortie internet, 0-10 To/mois | 10-50 To | 50-150 To | >150 To | GET |
|---|---|---|---|---|---|
| ap-northeast-1 (Hydromancer, hl-mainnet-node-data) | 0,114 $/Go | 0,089 | 0,086 | 0,084 | 0,0037 $ / 10 000 |
| us-east-1 (hyperliquid-archive) | 0,090 $/Go | 0,085 | 0,070 | 0,050 | 0,004 $ / 10 000 |

- Les 100 premiers Go sortants par mois sont à 0 $ (palier « 0-100 » dans le fichier).
- Exemple de calcul : 1 To depuis Tokyo coûte (1 024 − 100) × 0,114, soit environ 105 $. Les requêtes GET sont négligeables.
- Lire depuis une machine AWS de la même région éviterait ces frais de sortie. C'est la règle AWS habituelle, mais je ne l'ai pas vérifiée dans le fichier.

## 4. État des trous
| Trou | Meilleure piste | Statut |
|---|---|---|
| Liquidations 20/11/2026 | 0xArchive gratuit, **avant ~20/12** ; Hydromancer S3 | vérifié pour 0xArchive (couverture) ; décision compte |
| Liquidations 9-11/12/2026 | idem, plus Dwellir node_fills_by_block | idem |
| L2 17-22/10/2025 et 18-25/11/2025 | Hydromancer S3 (L2 à la minute) ; 0xArchive L2 | **non vérifiable** sans compte |
| Statuts d'ordres de tous les comptes | Dwellir (depuis 22/01/2026), ou notre propre nœud pour la suite | vérifié (Dwellir), payant |
| Liquidations Lighter | AWS Open Data, gratuit | **vérifié** |

## 5. Ce que le labo peut faire seul dès maintenant, sans compte
- Ajouter `l2Book fast:true` et `bbo` à l'enregistreur Hyperliquid, avec l'heure de réception locale.
- Télécharger chaque jour les trades Lighter depuis l'URL publique, et contrôler l'empreinte S3.

## 6. Liens X cités
- https://x.com/hydromancerxyz/status/2132864509270466789
- https://x.com/grok/status/2124064196539085060
- https://x.com/HypedLaunches/status/2132951150085517599
- https://x.com/0xArchiveIO/status/2126395276869218355
- https://x.com/silverlakerfan/status/2033803300269957588
- https://x.com/hypedexer/status/2129128378858979592
- https://x.com/hypedexer/status/2126717256017252603
- https://x.com/hypedexer/status/2130358244124008799
- https://x.com/Hyperliquid_Hub/status/2132109534105911764
- https://x.com/realCoinAPI/status/2117988517867405467
- https://x.com/convexlake/status/2122979585138770164
- https://x.com/convexlake/status/2122575535763320834
- https://x.com/0xJaehaerys/status/2124347650279678348
- https://x.com/jamzxy/status/2124896103074050237
- https://x.com/hypurrdash/status/2131044312184189399

## 7. Non couvert, faute de temps ou de source
- Aster : aucune source publique d'archive trouvée.
- Binance, Bybit et OKX : rien de nouveau au-delà des sources déjà connues, sauf Convex Lake (payant, non vérifié).
- Torrents, IPFS et miroirs : rien trouvé de fiable.
