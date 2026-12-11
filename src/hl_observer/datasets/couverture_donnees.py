"""Registre de couverture des données collectées : du producteur jusqu'au laboratoire.

Une ligne par TYPE de donnée réellement écrit par les collecteurs (relevé sur un run réel et
dans le code des producteurs). Pour chacun : qui l'écrit, où, sous quelle famille le
certificateur le dépose (ou pourquoi il l'écarte), et ce que le laboratoire en fait.

Ce registre est un CONTRAT vérifié par les tests : tout fichier connu du certificateur doit y
figurer, toute famille certifiée doit avoir un usage labo déclaré, et un fichier de collecte
absent d'ici est signalé ``INCONNU`` par le certificateur — plus rien ne disparaît en silence
entre la collecte et le laboratoire.

Usage labo (déclaré honnêtement, vérifiable dans le code cité) :

* ``CONSOMME``   : lu par un calcul du labo (parcours cité) ;
* ``DISPONIBLE`` : certifié et chargeable, pas encore exploité par un calcul économique ;
* ``AUXILIAIRE`` : volontairement secondaire (contexte d'une famille économique désactivée) ;
* ``NON_CERTIFIE`` : écarté par conception (inférence, dérivé, diagnostic...), jamais au coffre.
"""
from __future__ import annotations

from dataclasses import dataclass

CONSOMME = "CONSOMME"
DISPONIBLE = "DISPONIBLE"
AUXILIAIRE = "AUXILIAIRE"
NON_CERTIFIE = "NON_CERTIFIE"

DATA = "runtime/data"
LAB = "runtime/research_lab/data"
HISTORY = "runtime/history"
ETUDE = "tools/etude_copiabilite.py"
LABO_PRINCIPAL = "backtesting/copy_vault_tier_local.py:_charger_tier_local"


@dataclass(frozen=True, slots=True)
class Flux:
    """Un type de donnée collecté et son parcours déclaré."""

    fichier: str            # nom du ruban (ou motif pour le magasin de ticks)
    dossier: str            # où le collecteur l'écrit
    producteur: str         # script qui l'écrit
    contenu: str            # ce que c'est, en clair
    famille: str | None     # famille du coffre ; None = non certifié par conception
    labo: str               # CONSOMME / DISPONIBLE / AUXILIAIRE / NON_CERTIFIE
    usage: str              # parcours du labo qui le lit, ou raison


FLUX: tuple[Flux, ...] = (
    # ------------------------------------------------------------------ fills des leaders
    Flux("vault_fills_poll.jsonl", DATA, "tools/collecter_userfills_poll.py",
         "fills des leaders vus par relevé REST (causal, retard ~100 s)", "fills_forward", CONSOMME,
         f"{ETUDE} (décroissance, épisodes, attribution) ; {LABO_PRINCIPAL}"),
    Flux("vault_fills_live.jsonl", DATA, "tools/collecter_userfills_vaults.py",
         "fills des leaders vus par WebSocket (causal, retard ~0,2 s)", "fills_forward", CONSOMME,
         f"{ETUDE} (segment « observation rapide ») ; {LABO_PRINCIPAL}"),
    Flux("copy_vault_twap_lane.jsonl", DATA, "tools/collecter_contexte_lane.py",
         "tranches TWAP des leaders (lane GitHub)", "fills_forward", CONSOMME, f"{ETUDE} ; {LABO_PRINCIPAL}"),
    Flux("vault_fills.jsonl", DATA, "tools/backfill_vault_fills.py",
         "historique REST des fills (récupéré après coup, non causal)", "fills_backfill", CONSOMME,
         f"{ETUDE} --retrospectif"),
    Flux("leader_fills_backfill.jsonl", DATA, "tools/backfill_vault_fills.py",
         "historique REST des fills des leaders lents (200 jours, côté agressif conservé, incrémental)",
         "fills_backfill", CONSOMME, f"{ETUDE} --ouvertures / --retrospectif"),
    Flux("rattrapage_fills_manquants.jsonl", DATA, "tools/verifier_fills.py",
         "fills des vaults suivis absents du coffre, retrouvés à la source (userFillsByTime) par le rattrapage",
         "fills_backfill", CONSOMME, f"{ETUDE} --ouvertures / --retrospectif"),
    Flux("rattrapage_ledger_manquants.jsonl", DATA, "tools/verifier_fills.py",
         "dépôts et retraits des vaults suivis absents du coffre, retrouvés à la source par le rattrapage",
         "vault_ledger", CONSOMME, f"{ETUDE} --ouvertures / --retrospectif"),
    Flux("vault_episodes.jsonl", DATA, "tools/backfill_vault_fills.py",
         "même historique, découpé par action (reconnu par son contenu)", "fills_backfill", CONSOMME,
         f"{ETUDE} --retrospectif"),
    Flux("node_fills_tape.jsonl", DATA, "tools/ingester_node_fills.py",
         "fills lus sur un nœud Hyperliquid local", "fills_backfill", CONSOMME, f"{ETUDE} --retrospectif"),
    # ------------------------------------------------------------------ positions, NAV, capital
    Flux("vault_snapshots.jsonl", DATA, "tools/collecter_vaults.py",
         "portefeuille complet + NAV de chaque vault suivi (toutes les 5 min)", "snapshot", CONSOMME,
         f"{ETUDE} --positions (réplication lente du portefeuille observé)"),
    Flux("copy_vault_snapshots_lane.jsonl", DATA, "tools/collecter_contexte_lane.py",
         "portefeuille complet + valeur du compte des leaders, par dex (lane GitHub, 24 h/24)", "snapshot", CONSOMME,
         f"{ETUDE} --positions (réplication lente ; dex principal — les portefeuilles HIP-3 sont écartés explicitement)"),
    Flux("copy_vault_positions_lane.jsonl", DATA, "tools/collecter_contexte_lane.py",
         "positions par coin (clearinghouseState, lane GitHub)", "position", DISPONIBLE,
         f"{LABO_PRINCIPAL} (signal de contexte) ; à fusionner avec les portefeuilles"),
    Flux("vault_ledger.jsonl", DATA, "tools/backfill_vault_fills.py",
         "dépôts et retraits des vaults", "vault_ledger", DISPONIBLE,
         "prochaine étape : rendement NAV du leader net des flux, comparé au copieur"),
    Flux("vault_portfolio_history.jsonl", DATA, "tools/collecter_vaults.py",
         "courbes valeur / PnL / volume de chaque vault (vaultDetails : jour, semaine, mois, vie entière)",
         "vault_portfolio", CONSOMME,
         f"{ETUDE} --persistance (le classement passé d'un leader prédit-il son rendement suivant ?)"),
    Flux("copy_vault_orders_lane.jsonl", DATA, "tools/collecter_contexte_lane.py",
         "ordres en attente des leaders : entrées limites, prises de profit, stops (openOrders, sur changement)",
         "leader_orders", CONSOMME,
         f"{ETUDE} --ordres (quelle part des exécutions d'un leader était visible à l'avance, et de combien ?)"),
    # ------------------------------------------------------------------ prix, spreads, funding
    Flux("hl_allmids_tape.jsonl", DATA, "tools/collecter_allmids.py",
         "mids de tous les coins, dex HIP-3 compris", "allmids", CONSOMME, f"{ETUDE} (prix de référence)"),
    Flux("asset_ctx_tape.jsonl", DATA, "tools/collecter_asset_ctx.py",
         "funding, open interest, mark, oracle par coin", "asset_ctx", CONSOMME,
         f"{ETUDE} (funding de la position répliquée) ; {LABO_PRINCIPAL} (overshoot)"),
    Flux("bbo_tape.jsonl", DATA, "tools/collecter_bbo.py",
         "cotations bid/ask Hyperliquid + transactions Binance", "bbo", CONSOMME,
         f"{ETUDE} (coût de spread) ; {LABO_PRINCIPAL} (cotations adaptées, une par coin et par seconde)"),
    Flux("copy_vault_bbo_tape.jsonl", DATA, "tools/telecharger_l2_lanes_github.py",
         "BBO Hyperliquid des lanes GitHub", "bbo", CONSOMME, f"{ETUDE} ; backtesting/copy_vault_book_loader.py"),
    Flux("copy_vault_bbo_lane.jsonl", DATA, "tools/collecter_l2_lane.py",
         "BBO Hyperliquid (lane L2)", "bbo", CONSOMME, f"{ETUDE} ; backtesting/copy_vault_book_loader.py"),
    Flux("copy_vault_l2_tape.jsonl", DATA, "tools/collecter_userfills_vaults.py",
         "carnets L2 à 5 niveaux des coins tradés par les leaders", "book_l2", CONSOMME,
         f"{ETUDE} (coût de spread) ; {LABO_PRINCIPAL} (carnets causaux)"),
    Flux("copy_vault_l2_lane.jsonl", DATA, "tools/collecter_l2_lane.py",
         "carnets L2 continus des coins tradés par les leaders, dex HIP-3 compris (collecteur local l2-leaders)",
         "book_l2", CONSOMME, f"{ETUDE} (coût de spread) ; {LABO_PRINCIPAL} (carnets causaux)"),
    Flux("copy_vault_candle_lane.jsonl", DATA, "tools/collecter_market_lane.py",
         "bougies 1 min (WebSocket)", "candle", DISPONIBLE, f"{LABO_PRINCIPAL} (signal de contexte)"),
    Flux("candles_5m.jsonl", HISTORY, "tools/backfill_candles_vaults.py",
         "bougies 5 min récupérées après coup (17 jours)", "candle", CONSOMME,
         f"{ETUDE} --positions / --retrospectif (prix)"),
    Flux("funding_1h.jsonl", HISTORY, "tools/backfill_candles_vaults.py",
         "funding horaire publié par coin, récupéré après coup (208 jours)", "funding_history", CONSOMME,
         f"{ETUDE} --replication-paper (alias historique --replication-350) / --positions / --retrospectif "
         "(coût de portage d'une position tenue)"),
    Flux("candles_1h.jsonl", HISTORY, "tools/backfill_candles_vaults.py",
         "bougies 1 h récupérées après coup (208 jours, dex HIP-3 compris)", "candle", CONSOMME,
         f"{ETUDE} --retrospectif --bougies 1h / --ouvertures (prix sur des mois)"),
    # 15/11/2026 — LE PAS JOURNALIER, et c'est le plus PROFOND des trois. Le plafond de
    # `candleSnapshot` est de 5 000 BOUGIES, pas de 208 jours : il depend donc du pas. Sonde sur
    # BTC : 1h -> 208 jours | 4h -> 833 | **1d -> 1 101 jours**, soit exactement la profondeur du
    # funding. Comme la strategie tient 24 h, **une bougie journaliere = une detention entiere** :
    # c'est ce pas qui donne un prix aux ~850 jours de funding rattrapes, que l'horaire laissait
    # sans contrepartie. Sans cette ligne, le test de couverture echoue — et il a raison : un
    # fichier connu du certificateur sans producteur declare est un fichier qu'on ne sait pas
    # expliquer.
    Flux("candles_1d.jsonl", HISTORY, "tools/backfill_candles_vaults.py",
         "bougies 1 j récupérées après coup (1 101 jours, la seule profondeur qui couvre "
         "le funding rattrapé)", "candle", CONSOMME,
         f"{ETUDE} --retrospectif (fenêtre mesurable sur ~3 ans, détention 24 h)"),
    # 15/11/2026 — LE PAS MANQUANT ENTRE 208 ET 1 101 JOURS. Le plafond de `candleSnapshot` est de
    # 5 000 BOUGIES : il dépend donc du pas, et 5 000 x 4 h = **833 jours**. C'est le compromis
    # exact dont la stratégie a besoin : le journalier couvre 1 101 jours mais à 1 point par jour,
    # ce qui efface l'HEURE d'entrée ; le 4 h en garde 6 par jour sur 4 fois plus d'histoire que
    # l'horaire.
    Flux("candles_4h.jsonl", HISTORY, "tools/backfill_candles_vaults.py",
         "bougies 4 h récupérées après coup (833 jours, le pas intermédiaire : assez fin pour "
         "placer une entrée horaire, assez profond pour quadrupler l'échantillon)", "candle",
         CONSOMME, f"{ETUDE} --retrospectif --bougies 4h (horizons 24-96 h sur ~2,3 ans)"),
    Flux("copy_vault_trades_lane.jsonl", DATA, "tools/collecter_market_lane.py",
         "transactions publiques Hyperliquid", "trades_marche", DISPONIBLE, f"{LABO_PRINCIPAL} (signal de contexte)"),
    # ------------------------------------------------------------------ microstructure dense
    Flux("micro_bbo.jsonl", LAB, "tools/collecter_lab_microstructure.py",
         "BBO Hyperliquid dense (séquence + somme de contrôle)", "micro_bbo", CONSOMME, f"{ETUDE} (coût de spread)"),
    Flux("micro_l2book.jsonl", LAB, "tools/collecter_lab_microstructure.py",
         "carnets L2 pleine profondeur", "micro_l2", DISPONIBLE, "prochaine étape : capacité réelle d'exécution"),
    Flux("micro_trades.jsonl", LAB, "tools/collecter_lab_microstructure.py",
         "transactions Hyperliquid (flux dense)", "micro_trades", DISPONIBLE, "contexte de flux ; non exploité"),
    # ------------------------------------------------------------------ événements et contexte
    Flux("liquidations_confirmees.jsonl", DATA, "tools/collecter_userfills_vaults.py",
         "liquidations confirmées", "liquidation", DISPONIBLE, f"{LABO_PRINCIPAL} (signal de contexte)"),
    Flux("overshoots_liquidation.jsonl", DATA, "tools/collecter_overshoots.py",
         "écarts oracle/mark mesurés", "overshoot", DISPONIBLE, f"{LABO_PRINCIPAL} (signal de contexte)"),
    Flux("explorer_tx_tape.jsonl", DATA, "tools/collecter_explorer_lane.py",
         "transactions de tous les utilisateurs vues sur l'explorer", "explorer_tx", DISPONIBLE,
         "sert la découverte de leaders côté collecte ; couverture d'univers à mesurer au labo"),
    Flux("carnet_venues.jsonl", DATA, "tools/collecter_carnet.py",
         "haut de carnet Hyperliquid contre Binance", "venue_book", AUXILIAIRE,
         f"{LABO_PRINCIPAL} (contexte ; famille Cross-Venue désactivée)"),
    Flux("dispersion_venues.jsonl", DATA, "tools/collecter_dispersion_venues.py",
         "écart de prix entre venues", "venue_dispersion", AUXILIAIRE,
         f"{LABO_PRINCIPAL} (contexte ; famille Cross-Venue désactivée)"),
    # ------------------------------------------------------------------ écartés par conception
    Flux("explorer_inferred_fills.jsonl", DATA, "tools/explorer_autonome.py",
         "fills DÉDUITS de l'explorer (estimation)", None, NON_CERTIFIE, "INFERENCE"),
    Flux("metaorder_shadow_ledger.jsonl", DATA, "experimental/metaorder_shadow.py",
         "registre de simulation « shadow »", None, NON_CERTIFIE, "DERIVE"),
    Flux("metaorder_l2_tape.jsonl", DATA, "experimental/metaorder_l2_tape.py",
         "jointure fill + carnet autour des métaordres", None, NON_CERTIFIE, "DERIVE"),
    Flux("leader_fills_bruts.jsonl", DATA, "strategies/fusion_runtime.py",
         "journal des votes de leaders du moteur (ni prix ni taille)", None, NON_CERTIFIE, "DERIVE"),
    Flux("fills_journal.jsonl", DATA, "tools/collecter_userfills_vaults.py",
         "journal des fills WebSocket", None, NON_CERTIFIE, "REDONDANT"),
    Flux("lead_lag_event_decisions.jsonl", DATA, "runtime/lead_lag_event_runtime.py",
         "décisions de la famille Lead-Lag", None, NON_CERTIFIE, "HORS_PERIMETRE"),
    Flux("bbo_synchro.jsonl", DATA, "tools/collecter_bbo.py",
         "paires de cotations Hyperliquid + Binance (Cross-Venue, source externe)", None, NON_CERTIFIE,
         "HORS_PERIMETRE"),
    Flux("cross_venue_atomic_bbo.jsonl", DATA, "tools/collecter_bbo.py",
         "paires de cotations Hyperliquid + Binance (Cross-Venue, source externe)", None, NON_CERTIFIE,
         "HORS_PERIMETRE"),
    Flux("raw_l2_lifecycle.jsonl", DATA, "tools/collecter_userfills_vaults.py",
         "journal technique des abonnements L2", None, NON_CERTIFIE, "DIAGNOSTIC"),
    Flux("userfills_integrity_diagnostics.jsonl", DATA, "tools/collecter_userfills_vaults.py",
         "diagnostics d'intégrité du collecteur", None, NON_CERTIFIE, "DIAGNOSTIC"),
    Flux("userfills_unclassified.jsonl", DATA, "tools/collecter_userfills_vaults.py",
         "trames userFills non classées", None, NON_CERTIFIE, "DIAGNOSTIC"),
    Flux("recap_historique.jsonl", DATA, "tools/tout_tester.py",
         "récapitulatif d'état du projet", None, NON_CERTIFIE, "DIAGNOSTIC"),
    # 9/12/2026 (#364) : la base de la carte des liquidations ; son contenu entre au coffre par grappes_liquidation.jsonl
    # 9/12/2026 : son producteur (ancien constructeur d'épisodes) n'existe plus ; l'outil qui en verse le contenu le remplace
    Flux("copy_vault_episode_stream_checkpoint.json.sqlite3", DATA, "tools/verser_point_de_reprise.py",
         "point de reprise du 30/10 : exécutions REST de 14 vaults (14 → 28/10) et leurs épisodes dérivés", None,
         NON_CERTIFIE, "SOURCE_VERSEE"),
    Flux("liquidation_map.sqlite3", DATA, "tools/collecter_liquidations.py",
         "base SQLite de la carte des liquidations, source du ruban grappes_liquidation.jsonl", None, NON_CERTIFIE,
         "SOURCE_VERSEE"),
    Flux("rattrapage_carte_cache.jsonl", DATA, "tools/carte_des_trous.py",
         "cache de travail de la carte des trous du coffre", None, NON_CERTIFIE, "DIAGNOSTIC"),
    Flux("raw_probe_ledger.jsonl", DATA, "experimental/rapport_raw.py",
         "journal de décisions du moteur PAPER", None, NON_CERTIFIE, "DERIVE"),
    Flux("exploratory_paper_ledger.jsonl", DATA, "experimental/exploratoire.py",
         "journal de décisions du moteur PAPER exploratoire", None, NON_CERTIFIE, "DERIVE"),
    Flux("discovery_probe_ledger.jsonl", DATA, "ui/cohorte_ledger_reader.py",
         "journal de décisions du moteur PAPER (découverte)", None, NON_CERTIFIE, "DERIVE"),
    # 23/11/2026 -- DONNÉES EXTERNES GRATUITES (COFFRE_DONNEES_EXTERNES.cmd). Une archive par fichier source,
    # `<nom>_<chiffres>.jsonl.gz`, versée seulement si son jeu est RECOUPÉ avec nos données, et seulement
    # là où le coffre n'a rien d'Alina (heure manquante, avant notre première observation). Étiquetées
    # `EXTERNE_*` dans l'index et `data_origin: EXTERNAL_HISTORICAL` ligne par ligne ; jamais causales.
    Flux("externe_ironflow_funding_1h.jsonl", HISTORY, "tools/coffre_donnees_externes.py",
         "funding horaire publié (Ironflow, CC BY 4.0), heures absentes de notre coffre", "funding_history",
         CONSOMME, "backtesting/copy_vault_funding_realise.py:taux_du_coffre (portage ; Alina prioritaire à la même heure)"),
    # 4/12/2026 — BOUGIES DU COMPTANT (Florent : « On ne peut pas le réparer avec rattrapage cmd via certification ? »).
    # Hyperliquid ne garde pas l'historique des prix acheteur/vendeur du comptant, seulement ses bougies : le rattrapage
    # du Certificateur les ramène, dans leur PROPRE famille (jamais mêlées aux bougies des contrats).
    Flux("candles_comptant_1h.jsonl", HISTORY, "tools/rattrapage_comptant.py",
         "bougies 1 h du COMPTANT (paires « @N » du portage, 208 jours), récupérées après coup", "candle_comptant",
         DISPONIBLE, "portage couvert : jambe comptant (prix et volume ; pas d'écart acheteur/vendeur)"),
    Flux("copy_vault_comptant_trades_lane.jsonl", DATA, "tools/collecter_market_lane.py --comptant",
         "transactions du COMPTANT en direct (paires « @N » du portage, config/comptant_coins.json)", "trades_comptant",
         DISPONIBLE, "portage couvert : coût réel de la jambe comptant (servi ou non d'un ordre posé)"),
    Flux("copy_vault_comptant_bbo_lane.jsonl", DATA, "tools/collecter_market_lane.py --comptant",
         "cotations (meilleurs prix acheteur/vendeur) du COMPTANT en direct", "bbo_comptant", DISPONIBLE,
         "portage couvert : écart acheteur/vendeur et ordres posés de la jambe comptant"),
    # 8/12/2026 — « Répare tout » : les TWAP étaient des données SANS FAMILLE (sous-dossier jamais visité par le scelleur).
    Flux("twap_historique.jsonl", f"{LAB}/twap", "tools/collecter_twap.py",
         "statuts des TWAP des comptes suivis (twapHistory : activé, fini, interrompu…), collecte unique du 29/11 ; "
         "le collecteur relit ce fichier, il est scellé SUR PLACE", "twap", DISPONIBLE,
         "aucun calcul ne le lit encore (exclu du rejeu avec motif : copy_vault_tier_local.FAMILLES_EXCLUES_DU_REPLAY)"),
    # 9/12/2026 — #364 : la carte des liquidations vivait dans une base SQLite que le Certificateur ne lit pas.
    Flux("grappes_liquidation.jsonl", f"{LAB}/liquidations", "tools/collecter_liquidations.py",
         "grappes de prix de liquidation des comptes SUIVIS (borgne par construction), versées en ajout seul par "
         "l'enregistreur depuis runtime/data/liquidation_map.sqlite3 ; scellé SUR PLACE", "grappe_liquidation",
         DISPONIBLE, "aucun calcul du rejeu ne le lit (famille hors périmètre CopyVault)"),
    # 10/12/2026 — collecte UNIQUE autorisée par Florent : issues des marchés HIP-4 réglés (le coffre ne gardait que les
    # règlements gagnants, le lecteur de fills jetant ceux à prix 0).
    Flux("issues_hip4_reglees.jsonl", DATA, "tools/collecter_issues_hip4.py",
         "issues (settleFraction) et descriptions des marchés à issue HIP-4 réglés, réponses brutes de settledOutcome, "
         "collecte unique en lecture seule", "issue_hip4", DISPONIBLE,
         "recherche hors Copy-Vault : calibration des marchés à issue (test pré-enregistré du 10/12) ; exclu du rejeu"),
    # 8/12/2026 — « on invente pas on rattrape ! » : positions des fenêtres sans photo, rattrapées depuis les fills avec
    # double preuve (chaîne startPosition + photos observées avant et après), dans leur PROPRE famille.
    Flux("rattrapage_positions.jsonl", DATA, "tools/rattraper_positions.py",
         "positions des vaults RATTRAPÉES depuis les fills de la source (taille seulement, aucune heure de réception)",
         "position_rattrapee", DISPONIBLE,
         "pas encore lue : l'étude de réplication lente doit joindre positions observées + rattrapées (dites telles)"),
    Flux("externe_ironflow_candles_1h.jsonl", HISTORY, "tools/coffre_donnees_externes.py",
         "bougies 1 h (Ironflow), heures absentes de notre coffre", "candle", DISPONIBLE,
         f"{LABO_PRINCIPAL} (signal de contexte compté À PART : signaux_externes_par_famille)"),
    Flux("externe_ironflow_asset_ctx.jsonl", HISTORY, "tools/coffre_donnees_externes.py",
         "open interest + mark/oracle (Ironflow), avant notre première observation", "asset_ctx", DISPONIBLE,
         f"{LABO_PRINCIPAL} (signal de contexte compté À PART : signaux_externes_par_famille)"),
    Flux("externe_ironflow_liquidations.jsonl", HISTORY, "tools/coffre_donnees_externes.py",
         "liquidations de tout le marché, une par position (Ironflow, avec wallet)", "liquidation", DISPONIBLE,
         f"{LABO_PRINCIPAL} (signal de contexte compté À PART : signaux_externes_par_famille)"),
    Flux("externe_tardis_trades.jsonl", HISTORY, "tools/coffre_donnees_externes.py",
         "trades publics des 1ers du mois gratuits (Tardis), avant notre première observation", "trades_marche",
         DISPONIBLE, f"{LABO_PRINCIPAL} (signal de contexte compté À PART : signaux_externes_par_famille)"),
    Flux("externe_cryptohftdata_trades.jsonl", HISTORY, "tools/rattrapage_trous.py",
         "trades rebouchés dans les minutes vides du coffre, depuis le tiroir externe CryptoHFTData", "trades_marche",
         DISPONIBLE, f"{LABO_PRINCIPAL} (signal de contexte compté À PART : signaux_externes_par_famille)"),
    Flux("externe_cryptohftdata_asset_ctx.jsonl", HISTORY, "tools/rattrapage_trous.py",
         "contextes (mark, oracle, funding, OI) rebouchés dans les minutes vides, depuis CryptoHFTData", "asset_ctx",
         DISPONIBLE, f"{LABO_PRINCIPAL} (signal de contexte compté À PART : signaux_externes_par_famille)"),
)

#: Magasin de ticks natifs : pas un ruban mais un arbre auto-manifesté, vérifié et référencé en place.
MAGASIN_TICKS = Flux(
    "market_ticks/<source>/<canal>/<instrument>/shards/*.jsonl.gz", "runtime/data",
    "tools/collecter_native_venues.py ; tools/collecter_bbo.py",
    "ticks natifs par venue (Hyperliquid, Binance, Bybit, Bitget, Gate) : BBO, L2, trades, funding",
    "MARKET_TICKS_STORE", DISPONIBLE,
    "vérifié par SHA-256 et référencé (tools/verifier_store_ticks.py) ; le BBO Hyperliquid depuis le "
    "28/10 est exploitable comme prix observé ; les autres venues sont un contexte auxiliaire",
)


#: Équivalent SAFE-cloud de chaque famille du coffre LOCAL (familles du catalogue restauré par
#: AlinaSync). Tuple vide = la donnée n'existe QUE sur ce PC : elle nourrit la recherche
#: exploratoire mais ne peut jamais porter un verdict PROVEN (la preuve exige SAFE).
EQUIVALENT_SAFE: dict[str, tuple[str, ...]] = {
    "fills_forward": ("copy_vault_fills",),
    "fills_backfill": (),
    "snapshot": ("copy_vault_snapshot",),
    "position": ("copy_vault_positions",),
    "vault_ledger": (),
    "vault_portfolio": (),
    "leader_orders": (),
    "funding_history": (),
    "allmids": (),
    "asset_ctx": ("activeAssetCtx", "funding", "mark_price", "open_interest"),
    "bbo": ("bbo",),
    "book_l2": ("copy_vault_l2", "l2Book"),
    "candle": (),
    "candle_comptant": (),                 # 4/12/2026 : rattrapé sur ce PC seulement, aucune contrepartie cloud
    "trades_comptant": (),                 # 4/12/2026 : enregistré sur ce PC seulement
    "bbo_comptant": (),
    "twap": (),                            # 8/12/2026 : collecté sur ce PC seulement
    "spot_ctx": (),                        # 8/12/2026 : reconnu par son contenu (tools/collecter_spot_ctx.py), ce PC seul
    "grappe_liquidation": (),              # 9/12/2026 : versée sur ce PC seulement (liquidation_recorder.py)
    "issue_hip4": (),                      # 10/12/2026 : collecte unique sur ce PC (collecter_issues_hip4.py)
    "position_rattrapee": (),              # 8/12/2026 : rattrapée sur ce PC depuis les fills, aucune contrepartie cloud
    "trades_marche": ("trades",),
    "micro_bbo": ("bbo",),
    "micro_l2": ("l2Book",),
    "micro_trades": ("trades",),
    "liquidation": ("liquidations",),
    "overshoot": (),
    "explorer_tx": (),
    "venue_book": ("cross_venue_capacity_tape",),
    "venue_dispersion": (),
}


def flux_par_fichier() -> dict[str, Flux]:
    return {f.fichier: f for f in FLUX}


def usage_par_famille() -> dict[str, str]:
    """Meilleur usage labo déclaré pour chaque famille certifiée (CONSOMME > DISPONIBLE > AUXILIAIRE)."""
    ordre = {CONSOMME: 0, DISPONIBLE: 1, AUXILIAIRE: 2}
    usage: dict[str, str] = {}
    for flux in FLUX:
        if flux.famille and (flux.famille not in usage or ordre[flux.labo] < ordre[usage[flux.famille]]):
            usage[flux.famille] = flux.labo
    return usage


__all__ = [
    "AUXILIAIRE", "CONSOMME", "DISPONIBLE", "EQUIVALENT_SAFE", "FLUX", "Flux", "MAGASIN_TICKS", "NON_CERTIFIE",
    "flux_par_fichier", "usage_par_famille",
]
