# Prix d'exécution Copy-Vault

Le replay canonique consomme les niveaux opposés du carnet à l'entrée et à la sortie et applique le taux taker du registre économique. En mode exploratoire, il peut utiliser le meilleur niveau seul. Le mode certifiable exige les niveaux L2 exacts. Le profil de protocole indique désormais `taker` et chaque reçu distingue le parcours L2 du seul meilleur niveau.

Ce changement du profil modifie la signature de protocole. Les anciens reçus restent conservés. Leur compatibilité doit être vérifiée par les contrôles de signature existants avant toute réutilisation.

Les frais maker restent réservés aux simulations passives dont les conditions d'exécution et le passage en file sont prouvés. Les travaux sur l'incertitude de file et les écarts entre exécution attendue et observée motivent cette prudence. Ils ne prouvent aucun avantage économique sur Hyperliquid.

- [Yueshen, Queuing Uncertainty of Limit Orders](https://doi.org/10.1287/mnsc.2023.03371)
- [The good, the bad, and latency: exploratory trading on Bybit and Binance](https://doi.org/10.1080/14697688.2025.2515933)

Les tests `tests/test_codex_execution_style_receipt.py` vérifient les deux directions, les frais et les prix pour les reçus de profondeur et de meilleur niveau. Ils utilisent des données synthétiques.
