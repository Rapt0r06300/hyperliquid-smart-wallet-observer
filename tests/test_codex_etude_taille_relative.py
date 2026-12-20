import io
import json
from decimal import Decimal

from tools import codex_etude_taille_relative as etude
from tools import codex_etude_taille_relative_30s as variante

VAULT = "0x" + "a" * 40


def signal(ts, ident, taille):
    source = "TELECHARGE_RECU_EXTERNE"
    return {"action": "ADD", "vault": VAULT, "signal_ts_ms": ts, "first_event_id": ident,
            "signal_source": source, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
            "causal_forward_eligible": True, "leader_notional_usd_at_signal": taille,
            "leader_notional_usd": 999999, "member_events": [
                {"event_id": ident, "source": source, "ts_ms": ts - 1,
                 "local_receipt_at_ms": ts, "causal_forward_eligible": True}]}


def test_taille_relative_utilise_seulement_le_passe_et_la_valeur_au_signal():
    cible = signal(4_000_000, "cible", 150)
    passe = [(3_900_000 + i, str(i), Decimal(100)) for i in range(5)]
    passe += [(4_000_000, "simultane", Decimal(9999)), (4_000_001, "futur", Decimal(9999))]
    assert etude.classer(cible, passe, 1_000_000) == "RELATIF"
    cible["leader_notional_usd_at_signal"] = 149
    assert etude.classer(cible, passe, 1_000_000) == "ORDINAIRE"
    assert etude.classer(cible, passe, 2_500_000) == "FENETRE_INCOMPLETE"
    assert etude.classer(cible, passe[:4], 1_000_000) == "HISTORIQUE_INSUFFISANT"


def test_revisions_tardives_ne_modifient_pas_la_premiere_observation():
    cible = signal(4_000_000, "cible", 150)
    lignes = [signal(3_900_000, "a", 100), signal(3_950_000, "a", 500),
              signal(3_910_000, "b", 100), signal(3_910_000, "b", 200)]
    flux = io.StringIO("".join(json.dumps(r) + "\n" for r in lignes))
    assert etude.historiques(flux, [cible])[VAULT] == [(3_900_000, "a", Decimal(100))]


def test_taille_absente_non_finie_ou_source_non_prouvee_rejetee():
    for valeur in (None, "NaN", "Infinity", -1, True):
        assert etude.valeur_signal(signal(4_000_000, "x", valeur)) is None
    ligne = signal(4_000_000, "x", 100)
    ligne["member_events"][0]["local_receipt_at_ms"] += 1
    assert etude.valeur_signal(ligne) is None


def test_variante_restaure_les_parametres_meme_en_cas_derreur(monkeypatch):
    def echec(_tranche):
        assert etude.PARAMETRES_ETUDE["horizon_ms"] == 30_000
        raise ValueError("interruption")

    monkeypatch.setattr(etude, "etudier", echec)
    try:
        variante.etudier(None)
    except ValueError:
        pass
    else:
        raise AssertionError("erreur attendue")
    assert etude.PARAMETRES_ETUDE["horizon_ms"] == 300_000
