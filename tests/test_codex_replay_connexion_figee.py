from tools.codex_replay_connexion_figee import selecteur


def carnet(ts, connexion="native", epoch=1, **champs):
    return {"ts_ms": ts, "connection_id": connexion, "l2_gap_epoch": epoch,
            "causal_observation": True, "data_origin": "REAL_OBSERVED", **champs}


def test_selection_causale_ne_change_pas_avec_les_carnets_futurs():
    appels = []

    def executer(ordre, livres, **options):
        appels.append(livres)
        return "ok", "OK"

    selectionner = selecteur(executer)
    ordre = {"signal_ts_ms": 30_000}
    prefixe = [carnet(20_000), carnet(30_000)]
    assert selectionner(ordre, prefixe) == ("ok", "OK")
    assert selectionner(ordre, [*prefixe, carnet(31_000, "autre")]) == ("ok", "OK")
    assert all(r["connection_id"] == "native" for r in appels[-1])


def test_aucun_repli_sur_une_connexion_future_ou_synthetique():
    def interdit(*args, **kwargs):
        raise AssertionError("exécution inattendue")

    selectionner = selecteur(interdit)
    assert selectionner({"signal_ts_ms": 30_000}, [carnet(31_000)]) == (
        None, "REFERENCE_CONNECTION_UNPROVEN")
    assert selectionner({"signal_ts_ms": 30_000}, [carnet(30_000, "chaine:synthetique")]) == (
        None, "REFERENCE_CONNECTION_UNPROVEN")
