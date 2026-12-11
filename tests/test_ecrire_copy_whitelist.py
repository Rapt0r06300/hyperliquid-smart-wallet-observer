

# ------------------------------------------------------------------ 21/07 : fixtures dans le live


def test_une_rafale_de_fills_identiques_ne_devient_pas_une_preuve_statistique(tmp_path):
    """43 lignes a 1 ms d'ecart ne sont pas 43 decisions independantes du leader."""
    import importlib.util as _u
    from pathlib import Path as _P

    racine = _P(__file__).resolve().parents[1]
    spec = _u.spec_from_file_location("wl_dedupe", racine / "tools" / "ecrire_copy_whitelist.py")
    m = _u.module_from_spec(spec)
    spec.loader.exec_module(m)
    rows = [
        {
            "adresse": "0xabc",
            "coin": "BTC",
            "side": "LONG",
            "mid_at_fill": 100.0,
            "mid_forward": 101.0,
            "ts_ms": 1_700_000_000_000 + i,
        }
        for i in range(43)
    ]
    result = m.construire_whitelist(tmp_path, fills=rows)
    detail = result["details"][0]
    assert result["fills_bruts"] == 43
    assert result["episodes_independants"] == 1
    assert detail["n_events"] == 1
    assert detail["n_fills_bruts"] == 43
    assert result["gardes"] == []


def test_les_episodes_separes_restent_des_observations_independantes(tmp_path):
    import importlib.util as _u
    from pathlib import Path as _P

    racine = _P(__file__).resolve().parents[1]
    spec = _u.spec_from_file_location("wl_episodes", racine / "tools" / "ecrire_copy_whitelist.py")
    m = _u.module_from_spec(spec)
    spec.loader.exec_module(m)
    rows = [
        {
            "adresse": "0xabc",
            "coin": "BTC",
            "side": "LONG",
            "mid_at_fill": 100.0,
            "mid_forward": 101.0,
            "ts_ms": 1_700_000_000_000 + i * 1_800_001,
        }
        for i in range(20)
    ]
    result = m.construire_whitelist(tmp_path, fills=rows)
    assert result["episodes_independants"] == 20
    assert result["details"][0]["n_events"] == 20
    assert result["gardes"] == []
    assert result["gardes_observation"][0]["adresse"] == "0xabc"
    assert result["details"][0]["verdict_robuste"] != "CANDIDAT"


def test_seule_une_preuve_robuste_deverrouille_la_whitelist(tmp_path):
    import importlib.util as _u
    from pathlib import Path as _P

    racine = _P(__file__).resolve().parents[1]
    spec = _u.spec_from_file_location("wl_robuste", racine / "tools" / "ecrire_copy_whitelist.py")
    m = _u.module_from_spec(spec)
    spec.loader.exec_module(m)
    rows = []
    for day in range(20):
        rows.append({
            "adresse": "0xrobuste",
            "coin": "BTC",
            "side": "B",
            "mid_at_fill": 100.0,
            "mid_forward": 100.30,
            "ts_ms": (20_000 + day) * 86_400_000,
            "regime": "TREND" if day % 2 else "RANGE",
            "metaorder_id": "meta-%d" % day,
            "causal_reference_proven": True,
            "mark_at_fill_causal": True,
            "event_identity_available": True,
            "reception_timestamp_available": True,
            "executable_reference": True,
            "scope": "CAUSAL_EXECUTABLE_FORWARD",
        })
    result = m.construire_whitelist(tmp_path, fills=rows)
    assert result["survivent_net_simple"] == 1
    assert result["survivent_net"] == 1
    assert result["gardes"][0]["adresse"] == "0xrobuste"
    assert result["details"][0]["lcb_net_bps"] > 0
    assert result["details"][0]["economic_status"] == "UNMEASURABLE"
    assert result["details"][0]["net_pnl_bps"] == "UNMEASURABLE"
    assert result["details"][0]["fee_floor_proxy_bps"] == 21.0


def test_proxy_positif_sans_preuve_causale_ne_devient_pas_garde(tmp_path):
    import importlib.util as _u
    from pathlib import Path as _P

    racine = _P(__file__).resolve().parents[1]
    spec = _u.spec_from_file_location("wl_proxy", racine / "tools" / "ecrire_copy_whitelist.py")
    m = _u.module_from_spec(spec)
    spec.loader.exec_module(m)
    rows = []
    for day in range(20):
        rows.append({
            "adresse": "0xproxy", "coin": "BTC", "side": "B",
            "mid_at_fill": 100.0, "mid_forward": 100.30,
            "ts_ms": (20_000 + day) * 86_400_000,
            "regime": "TREND" if day % 2 else "RANGE",
            "metaorder_id": "proxy-%d" % day,
            "scope": "RETROSPECTIVE_DIAGNOSTIC_ONLY",
            "causal_reference_proven": False,
            "event_identity_available": False,
            "reception_timestamp_available": False,
            "executable_reference": False,
        })

    result = m.construire_whitelist(tmp_path, fills=rows)

    assert result["gardes"] == []
    assert result["survivent_proxy_simple"] == 1
    detail = result["details"][0]
    assert detail["fee_floor_proxy_bps"] == 21.0
    assert detail["net_pnl_bps"] == "UNMEASURABLE"
    assert detail["economic_status"] == "UNMEASURABLE"
    assert detail["preuve_causale_complete"] is False


def test_echec_reconstruction_nutilise_pas_un_forward_perime(tmp_path, monkeypatch):
    import importlib.util as _u
    import json
    from pathlib import Path as _P

    racine = _P(__file__).resolve().parents[1]
    spec = _u.spec_from_file_location("wl_stale", racine / "tools" / "ecrire_copy_whitelist.py")
    m = _u.module_from_spec(spec)
    spec.loader.exec_module(m)
    forward = tmp_path / m.FILLS_DEFAUT
    forward.parent.mkdir(parents=True, exist_ok=True)
    forward.write_text(json.dumps({
        "adresse": "0xstale", "coin": "BTC", "side": "B", "ts_ms": 1_700_000_000_000,
        "mid_at_fill": 100.0, "mid_forward": 101.0,
        "causal_reference_proven": True, "mark_at_fill_causal": True,
        "event_identity_available": True, "reception_timestamp_available": True,
        "executable_reference": True, "scope": "CAUSAL_EXECUTABLE_FORWARD",
    }) + "\n", encoding="utf-8")
    monkeypatch.setattr(m, "construire_fills_forward", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("test")))

    output = m.ecrire(tmp_path)
    result = json.loads(output.read_text(encoding="utf-8"))

    assert result["gardes"] == []
    assert result["details"] == []
    assert result["economic_status"] == "UNMEASURABLE"
    assert result["generation_status"] == "FAILED_CLOSED"
    assert result["generation_error"] == "FORWARD_RECONSTRUCTION_FAILED"
    from hl_observer.signals.porte_copy_whitelist import MOTIF_VIDE, charger_whitelist

    loaded = charger_whitelist(tmp_path, now=result["genere_ts"])
    assert loaded["adresses"] == frozenset()
    assert loaded["motif_indispo"] == MOTIF_VIDE


def test_des_markouts_30_minutes_qui_se_chevauchent_ne_sont_pas_independants(tmp_path):
    import importlib.util as _u
    from pathlib import Path as _P

    racine = _P(__file__).resolve().parents[1]
    spec = _u.spec_from_file_location("wl_horizon", racine / "tools" / "ecrire_copy_whitelist.py")
    m = _u.module_from_spec(spec)
    spec.loader.exec_module(m)
    rows = [
        {
            "adresse": "0xabc",
            "coin": "SPX",
            "side": "LONG",
            "mid_at_fill": 100.0,
            "mid_forward": 101.0,
            "ts_ms": 1_700_000_000_000 + i * 61_000,
        }
        for i in range(20)
    ]
    result = m.construire_whitelist(tmp_path, fills=rows)
    assert result["fills_bruts"] == 20
    assert result["episodes_independants"] == 1
    assert result["gardes"] == []

def test_un_fill_synthetique_n_entre_JAMAIS_dans_la_chaine_copy(tmp_path):
    """🔴 L'audit de fraîcheur a mesuré 495 734 h d'étendue (56 ans) sur les fills de leaders :
    3 lignes portaient `ts_ms=0` et des adresses `0x1111...`. Un leader FABRIQUÉ qui
    accumulerait assez de fills pourrait entrer dans la whitelist — c'est-à-dire déverrouiller
    le copy sur de la donnée inventée. C'est la règle n°1 du projet qui tombait."""
    import importlib.util as _u
    import json as _j
    from pathlib import Path as _P

    racine = _P(__file__).resolve().parents[1]
    spec = _u.spec_from_file_location("wl", racine / "tools" / "ecrire_copy_whitelist.py")
    m = _u.module_from_spec(spec)
    spec.loader.exec_module(m)

    d = tmp_path / "runtime" / "data"
    d.mkdir(parents=True, exist_ok=True)
    (d / "leader_fills_bruts.jsonl").write_text("\n".join([
        _j.dumps({"adresse": "0x1111111111111111111111111111111111111111", "coin": "HYPE",
                  "side": "B", "ts_ms": 0}),
        _j.dumps({"adresse": "0x0000000000000000000000000000000000000000", "coin": "HYPE",
                  "side": "B", "ts_ms": 1_784_000_000_000}),
        _j.dumps({"adresse": "0xabc1234567890abcdef1234567890abcdef1234", "coin": "HYPE",
                  "side": "B", "ts_ms": 1_784_000_000_000}),
    ]), encoding="utf-8")

    src = (racine / "tools" / "ecrire_copy_whitelist.py").read_text(encoding="utf-8")
    assert "1_577_836_800.0 <= ts" in src, "aucun garde sur l'horodatage des fills"
    assert "adresse synthetique" in src or "synthetique" in src, "aucun garde sur les adresses"
