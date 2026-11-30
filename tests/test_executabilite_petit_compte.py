"""Règles d'ordre d'Hyperliquid : exemples de la documentation officielle, et constat sur un compte de 100 USDC."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import executabilite_petit_compte as X  # noqa: E402


def test_les_exemples_de_la_documentation():
    assert X.arrondir_prix(1234.5, 0) == 1234.5
    assert X.arrondir_prix(1234.56, 0) == 1234.6                       # 5 chiffres significatifs
    assert X.arrondir_prix(0.001234, 0) == 0.001234
    assert X.arrondir_prix(0.0012345, 0) in (0.001234, 0.001235)       # 6 décimales au plus
    assert X.arrondir_prix(0.012345, 1) in (0.01234, 0.01235)          # 6 - szDecimals = 5 décimales
    assert X.arrondir_prix(123456.0, 0) == 123456.0                    # un prix entier est toujours accepté
    assert X.arrondir_taille(1.0019, 3) == 1.001 and X.arrondir_taille(0.99, 0) == 0.0
    assert X.ordre_valide(60000.0, 0.00017) and not X.ordre_valide(60000.0, 0.00016)


def test_un_compte_de_100_usdc_ne_peut_pas_tenir_les_pistes_telles_que_simulees():
    e = X.executabilite(100.0, {"portage_couvert": 0.30, "surprise_de_volume_4h": 0.20}, coins_portage=3, positions_4h=48.3)
    assert e["portage_couvert"]["notionnel_par_jambe_usdc"] == 5.0 and not e["portage_couvert"]["executable"]
    assert e["portage_couvert"]["coins_possibles_avec_cette_part"] == 1
    assert e["surprise_de_volume_4h"]["taille_moyenne_usdc"] == 0.41 and not e["surprise_de_volume_4h"]["executable"]
    assert e["surprise_de_volume_4h"]["capital_minimum_a_parts_egales_usdc"] == 483


def test_une_seule_source_pour_le_minimum_et_les_frais_conformes_au_bareme_officiel():
    from hl_observer.fees.hyperliquid_fees import GRILLE_PERPS, GRILLE_SPOT, MIN_ORDER_VALUE_USD, REMISES_STAKING

    assert X.MIN_ORDRE_USD["perp"] is MIN_ORDER_VALUE_USD or X.MIN_ORDRE_USD["perp"] == MIN_ORDER_VALUE_USD == 10.0
    # barème officiel relu le 30/11/2026 (docs Hyperliquid, page « Fees ») : palier 0 et palier 6
    assert GRILLE_PERPS[0][2:] == (4.5, 1.5) and GRILLE_PERPS[-1][2:] == (2.4, 0.0)
    assert GRILLE_SPOT[0][2:] == (7.0, 4.0) and GRILLE_SPOT[-1][2:] == (2.5, 0.0)
    assert REMISES_STAKING[0] == ("Wood", 10.0, 0.05) and REMISES_STAKING[-1] == ("Diamond", 500_000.0, 0.40)
