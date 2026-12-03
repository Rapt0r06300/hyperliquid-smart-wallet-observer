"""Retraits par LEDGER (rectif Flo 23/07) : userNonFundingLedgerUpdates identifie les retraits ; les
REDUCE proches d'un retrait RÉEL sont marqués source='ledger' ; l'heuristique pro-rata ne sert qu'en
SECOURS. Aucun réseau (ledger injecté)."""
from __future__ import annotations

from hl_observer.collection import vault_ledger as VL
from hl_observer.collection import vault_fills_backfill as VB


def test_parser_ledger_detecte_les_retraits():
    rep = [{"time": 100, "delta": {"type": "deposit", "usdc": "1000"}},
           {"time": 200, "delta": {"type": "withdraw", "usdc": "-500"}},
           {"time": 300, "delta": {"type": "vaultWithdraw", "amount": "-200"}},
           {"bad": 1}]
    led = VL.parser_ledger(rep, vault="0xA")
    assert len(led) == 3
    assert [m["est_retrait"] for m in led] == [False, True, True]
    assert VL.horaires_retraits(led) == {"0xA": [200, 300]}


def test_marquer_retraits_ledger_prioritaire_sur_heuristique():
    # une position réduite JUSTE au moment d'un retrait ledger -> marquée source='ledger'
    fills = VB.parser_fills([
        {"time": 1, "coin": "SOL", "px": "100", "sz": "10", "side": "B", "dir": "Open Long", "startPosition": "0"},
        {"time": 500_000, "coin": "SOL", "px": "100", "sz": "5", "side": "A", "dir": "Close Long", "startPosition": "10"},
    ], vault="0xA")
    events = VB.reconstruire_episodes(fills)
    ledger = VL.parser_ledger([{"time": 500_000, "delta": {"type": "withdraw", "usdc": "-1000"}}], vault="0xA")
    VL.marquer_retraits_ledger(events, ledger, fenetre_ms=60_000, heuristique_secours=VB.marquer_retraits)
    red = [e for e in events if e["action"] == "REDUCE"][0]
    assert red["retrait_probable"] is True and red["retrait_source"] == "ledger"


def test_heuristique_en_secours_si_pas_de_ledger():
    # 3 coins réduits pro-rata sans ledger -> l'heuristique de secours les attrape (source='heuristique')
    fills = VB.parser_fills([
        {"time": 1, "coin": c, "px": "100", "sz": "10", "side": "B", "dir": "Open Long", "startPosition": "0"}
        for c in ("BTC", "ETH", "SOL")
    ] + [
        {"time": 100000 + i, "coin": c, "px": "100", "sz": "2", "side": "A", "dir": "Close Long", "startPosition": "10"}
        for i, c in enumerate(("BTC", "ETH", "SOL"))
    ], vault="0xA")
    events = VB.reconstruire_episodes(fills)
    VL.marquer_retraits_ledger(events, [], heuristique_secours=VB.marquer_retraits)   # ledger vide
    red = [e for e in events if e["action"] == "REDUCE"]
    assert red and all(e["retrait_probable"] and e["retrait_source"] == "heuristique" for e in red)


# --------------------------- lecture du montant (defaut mesure le 21/11/2026)
def test_une_seconde_clef_valide_n_est_plus_ignoree():
    """DEFAUT : le `break` se declenchait sur la premiere clef PRESENTE, meme illisible.

    Un delta `{"usdc": "n/a", "amount": "-250"}` rendait `delta_usd=None` et
    `est_retrait=False` : du capital SORTANT devenait invisible, et une absence prenait
    la valeur d'un zero favorable.
    """
    ligne = VL.parser_ledger([{"time": 1_700_000_000_000, "hash": "0xb",
                            "delta": {"type": "transfer", "usdc": "n/a",
                                      "amount": "-250"}}], vault="0xaa")[0]
    assert ligne["delta_usd"] == -250.0
    assert ligne["delta_clef"] == "amount"
    assert ligne["est_retrait"] is True, "un montant negatif est une sortie de capital"
    assert ligne["delta_illisible"] is False


def test_un_montant_illisible_se_DIT_au_lieu_de_valoir_zero():
    ligne = VL.parser_ledger([{"time": 1_700_000_000_000, "hash": "0xc",
                            "delta": {"type": "transfer", "usdc": "n/a"}}], vault="0xaa")[0]
    assert ligne["delta_usd"] is None
    assert ligne["delta_illisible"] is True
    assert ligne["delta_clef"] is None


def test_un_delta_sans_aucune_clef_de_montant_n_est_pas_dit_illisible():
    """`illisible` doit vouloir dire << des clefs existaient et aucune n'etait lisible >>."""
    ligne = VL.parser_ledger([{"time": 1_700_000_000_000, "hash": "0xd",
                            "delta": {"type": "deposit"}}], vault="0xaa")[0]
    assert ligne["delta_usd"] is None
    assert ligne["delta_illisible"] is False


def test_la_contrepartie_d_un_mouvement_est_conservee():
    """Sans elle, un transfert interne et un retrait vers l'exterieur se ressemblent."""
    ligne = VL.parser_ledger([{"time": 1_700_000_000_000, "hash": "0xe",
                            "delta": {"type": "internalTransfer", "usdc": "100",
                                      "destination": "0xdead"}}], vault="0xaa")[0]
    assert ligne["contrepartie"] == "0xdead"


def test_un_montant_non_fini_est_refuse_et_non_propage():
    """`inf` dans une comptabilite contamine toute somme qui le touche."""
    ligne = VL.parser_ledger([{"time": 1_700_000_000_000, "hash": "0xf",
                            "delta": {"type": "deposit", "usdc": "inf",
                                      "amount": "42"}}], vault="0xaa")[0]
    assert ligne["delta_usd"] == 42.0
    assert ligne["delta_clef"] == "amount"


# 3/12/2026 -- 18 632 retraits de vaults au coffre, montant connu pour AUCUN : un retrait de vault ne porte pas `usdc`
# mais `requestedUsd`, `commission`, `closingCost`, `basis` et `netWithdrawnUsd` (documentation Hyperliquid, abonnement
# `userNonFundingLedgerUpdates`, type `WsVaultWithdrawal` ; exemple réel dans le ticket ccxt n° 26952).
RETRAIT_DE_VAULT = {"time": 1736972839974, "hash": "0xcb678fc1", "delta": {
    "type": "vaultWithdraw", "vault": "0xdfc24b07", "user": "0xa140ba70", "requestedUsd": "1000.50",
    "commission": "10.00", "closingCost": "5.25", "basis": "950.00", "netWithdrawnUsd": "985.25"}}


def test_le_montant_d_un_retrait_de_vault_est_lu_net_et_compte_en_sortie():
    (ligne,) = VL.parser_ledger([RETRAIT_DE_VAULT], vault="0xdfc24b07")
    assert ligne["delta_usd"] == -985.25, "ce qui sort vraiment du vault, après commission et frais de fermeture"
    assert ligne["delta_clef"] == "netWithdrawnUsd" and ligne["est_retrait"] is True and ligne["delta_illisible"] is False
    assert ligne["contrepartie"] == "0xa140ba70"


def test_sans_montant_net_lisible_le_montant_demande_sert_et_reste_une_sortie():
    delta = {**RETRAIT_DE_VAULT["delta"], "netWithdrawnUsd": "n/a"}
    (ligne,) = VL.parser_ledger([{**RETRAIT_DE_VAULT, "delta": delta}], vault="0xdfc24b07")
    assert ligne["delta_usd"] == -1000.5 and ligne["delta_clef"] == "requestedUsd"


def test_un_retrait_de_vault_sans_aucun_montant_lisible_le_dit():
    delta = {**RETRAIT_DE_VAULT["delta"], "netWithdrawnUsd": "n/a", "requestedUsd": None}
    (ligne,) = VL.parser_ledger([{**RETRAIT_DE_VAULT, "delta": delta}], vault="0xdfc24b07")
    assert ligne["delta_usd"] is None and ligne["delta_illisible"] is True and ligne["est_retrait"] is True


def test_un_retrait_de_vault_garde_le_montant_demande_la_commission_et_les_frais_de_fermeture():
    """3/12 : `closingCost` > 0 = le vault a dû FERMER des positions pour payer le retrait (vente forcée). C'est la
    donnée de la piste « pression des retraits » : elle est gardée telle que l'API la donne (positive), à côté du net."""
    (ligne,) = VL.parser_ledger([RETRAIT_DE_VAULT], vault="0xdfc24b07")
    assert ligne["retrait_demande_usd"] == 1000.5
    assert ligne["retrait_commission_usd"] == 10.0
    assert ligne["retrait_frais_fermeture_usd"] == 5.25
    assert ligne["delta_usd"] == -985.25, "le montant net ne change pas"


def test_des_frais_de_fermeture_illisibles_valent_none_jamais_zero():
    for illisible in ("n/a", None, "nan", "inf"):
        delta = {**RETRAIT_DE_VAULT["delta"], "closingCost": illisible}
        (ligne,) = VL.parser_ledger([{**RETRAIT_DE_VAULT, "delta": delta}], vault="0xdfc24b07")
        assert ligne["retrait_frais_fermeture_usd"] is None, illisible
        assert ligne["delta_usd"] == -985.25


def test_un_retrait_sans_frais_de_fermeture_les_dit_absents():
    delta = {k: v for k, v in RETRAIT_DE_VAULT["delta"].items() if k != "closingCost"}
    (ligne,) = VL.parser_ledger([{**RETRAIT_DE_VAULT, "delta": delta}], vault="0xdfc24b07")
    assert ligne["retrait_frais_fermeture_usd"] is None


def test_les_autres_mouvements_ne_portent_pas_les_champs_d_un_retrait_de_vault():
    """Leurs lignes gardent exactement les mêmes champs : pas de nouvelle version au coffre pour rien."""
    for delta in ({"type": "vaultDeposit", "vault": "0xv", "usdc": "50.0"},
                  {"type": "withdraw", "usdc": "20.0", "fee": "1.0"},
                  {"type": "vaultDistribution", "vault": "0xv", "usdc": "3.5"}):
        (ligne,) = VL.parser_ledger([{"time": 1, "hash": "0x1", "delta": delta}], vault="0xv")
        assert not [k for k in ligne if k.startswith("retrait_")], delta["type"]


def test_un_depot_dans_un_vault_garde_son_montant_positif():
    (ligne,) = VL.parser_ledger([{"time": 1, "hash": "0x1", "delta": {"type": "vaultDeposit", "vault": "0xv", "usdc": "50.0"}}],
                                vault="0xv")
    assert ligne["delta_usd"] == 50.0 and ligne["delta_clef"] == "usdc" and ligne["est_retrait"] is False
