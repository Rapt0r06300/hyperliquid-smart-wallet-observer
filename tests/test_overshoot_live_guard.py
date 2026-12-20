"""Garde overshoot live : relie le champion déployé au flux asset_ctx réel.

Garde-fous vérifiés : OFF sans opt-in (ne lit même pas la tape), bloque le coin en
débordement quand opt-in, causal, fail-closed si le contexte n'est pas prouvablement frais.
"""
from __future__ import annotations

import json
from pathlib import Path

from hl_observer.backtesting.copy_vault_local_lab import (
    _ecrire_champion_deploye,
)
from hl_observer.copy_mode import overshoot_live_guard as G


def _deploie_champion(root, seuil):
    best = {
        "candidate_id": "c1",
        "candidate": {"overshoot_seuil_bps": seuil},
        "score_usd_per_active_day": "1",
        "train": {"daily_mean_net_pnl_usd": 1.0},
        "trial_number": 1,
    }
    return _ecrire_champion_deploye(root, best)


def _fournir_seuil_deja_verifie(monkeypatch, seuil):
    """Isolate the live-book guard from champion-proof admission in these unit tests."""
    monkeypatch.setattr(
        G,
        "seuil_overshoot_champion",
        lambda *_args, **_kwargs: None if seuil >= 1_000_000.0 else seuil,
    )


def _ecrire_tape(root, lignes):
    tape = root.joinpath(*G.TAPE_REL)
    tape.parent.mkdir(parents=True, exist_ok=True)
    tape.write_text(
        "\n".join(json.dumps({"source": "metaAndAssetCtxs", "received_at_ms": x["ts_ms"], **x})
                    for x in lignes) + "\n",
        encoding="utf-8",
    )


def test_inerte_sans_opt_in_ne_lit_pas_la_tape(tmp_path, monkeypatch):
    G.vider_cache()
    monkeypatch.delenv("HL_APPLY_CHAMPION", raising=False)
    _deploie_champion(tmp_path, 100.0)
    # tape présente avec gros overshoot, mais sans opt-in -> garde inerte
    _ecrire_tape(tmp_path, [{"ts_ms": 1000, "coin": "BTC", "mark": 110.0, "oracle": 100.0}])
    garde = G.charger_garde(tmp_path)
    assert garde.actif() is False
    assert garde.bloque("BTC", 2000) == (False, None)


def test_candidat_train_ne_peut_pas_activer_le_garde_meme_avec_opt_in(tmp_path, monkeypatch):
    G.vider_cache()
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    assert _deploie_champion(tmp_path, 100.0) is None
    _ecrire_tape(tmp_path, [{"ts_ms": 1000, "coin": "BTC", "mark": 110.0, "oracle": 100.0}])
    garde = G.charger_garde(tmp_path)
    assert garde.actif() is False
    assert garde.bloque("BTC", 2000) == (False, None)


def test_bloque_le_coin_en_debordement_avec_opt_in(tmp_path, monkeypatch):
    G.vider_cache()
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    _deploie_champion(tmp_path, 100.0)  # seuil 100 bps
    _fournir_seuil_deja_verifie(monkeypatch, 100.0)
    _ecrire_tape(tmp_path, [
        {"ts_ms": 1000, "coin": "BTC", "mark": 103.0, "oracle": 100.0},  # +300 bps
        {"ts_ms": 1000, "coin": "ETH", "mark": 50.0, "oracle": 50.0},    # 0 bps
    ])
    garde = G.charger_garde(tmp_path)
    assert garde.actif() is True
    bloque_btc, ov_btc = garde.bloque("BTC", 2000)
    assert bloque_btc is True and round(ov_btc) == 300
    assert garde.bloque("ETH", 2000) == (False, 0.0)
    # L'absence de mesure dans le garde actif refuse l'entrée sans inventer de valeur.
    assert garde.bloque("DOGE", 2000) == (True, None)


def test_causal_pas_de_futur(tmp_path, monkeypatch):
    G.vider_cache()
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    _deploie_champion(tmp_path, 100.0)
    _fournir_seuil_deja_verifie(monkeypatch, 100.0)
    _ecrire_tape(tmp_path, [
        {"ts_ms": 1000, "coin": "BTC", "mark": 100.0, "oracle": 100.0},  # 0
        {"ts_ms": 3000, "coin": "BTC", "mark": 110.0, "oracle": 100.0},  # +1000 (futur)
    ])
    garde = G.charger_garde(tmp_path)
    # Aucune observation passée n'est disponible : ne pas utiliser le futur et refuser.
    assert garde.bloque("BTC", 500)[0] is True
    # À t=2000, le snapshot causal est à zéro bps : l'entrée peut passer.
    assert garde.bloque("BTC", 2000) == (False, 0.0)


def test_seuil_off_grand_rend_inerte(tmp_path, monkeypatch):
    G.vider_cache()
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    _deploie_champion(tmp_path, 1_000_000.0)  # valeur « off »
    _fournir_seuil_deja_verifie(monkeypatch, 1_000_000.0)
    _ecrire_tape(tmp_path, [{"ts_ms": 1000, "coin": "BTC", "mark": 200.0, "oracle": 100.0}])
    garde = G.charger_garde(tmp_path)
    assert garde.actif() is False


def test_fail_closed_si_tape_absente(tmp_path, monkeypatch):
    G.vider_cache()
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    _deploie_champion(tmp_path, 100.0)
    _fournir_seuil_deja_verifie(monkeypatch, 100.0)
    # Tape absente : le garde actif refuse toute entrée faute de mesure causale.
    garde = G.charger_garde(tmp_path)
    assert garde.actif() is True
    assert garde.bloque("BTC", 2000) == (True, None)


def test_fail_closed_sur_snapshot_perime(tmp_path, monkeypatch):
    G.vider_cache()
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    _deploie_champion(tmp_path, 100.0)
    _fournir_seuil_deja_verifie(monkeypatch, 100.0)
    _ecrire_tape(tmp_path, [{"ts_ms": 1_000, "coin": "BTC", "mark": 100.0, "oracle": 100.0}])
    garde = G.charger_garde(tmp_path)

    assert garde.bloque("BTC", 1_000 + G.MAX_CONTEXT_AGE_MS + 1) == (True, None)


def test_fail_closed_sur_jsonl_corrompu_dans_la_queue(tmp_path, monkeypatch):
    G.vider_cache()
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    _deploie_champion(tmp_path, 100.0)
    _fournir_seuil_deja_verifie(monkeypatch, 100.0)
    tape = tmp_path.joinpath(*G.TAPE_REL)
    tape.parent.mkdir(parents=True, exist_ok=True)
    tape.write_text(
        json.dumps({"source": "metaAndAssetCtxs", "ts_ms": 1_000, "coin": "BTC", "mark": 100.0, "oracle": 100.0})
        + "\n{incomplete",
        encoding="utf-8",
    )
    garde = G.charger_garde(tmp_path)

    assert garde.bloque("BTC", 2_000) == (True, None)


def test_fail_closed_si_le_calcul_du_garde_leve_une_exception(monkeypatch):
    def _erreur(*_args, **_kwargs):
        raise OSError("lecture indisponible")

    monkeypatch.setattr(G, "overshoot_bps_at", _erreur)
    garde = G.GardeOvershootLive(seuil_bps=100.0, index={"BTC": ([1_000], [0.0])})

    assert garde.bloque("BTC", 2_000) == (True, None)


def test_lit_la_queue_sans_parcourir_le_fichier_entier(tmp_path, monkeypatch):
    tape = tmp_path / "tape.jsonl"
    row = json.dumps({"source": "metaAndAssetCtxs", "ts_ms": 1_000, "coin": "BTC", "mark": 100.0, "oracle": 100.0})
    tape.write_text((row + "\n") * 25_000 + (row + "\n") * G.DERNIERES_LIGNES, encoding="utf-8")
    total_bytes = tape.stat().st_size
    bytes_read = 0
    original_open = Path.open

    class _CountingReader:
        def __init__(self, handle):
            self._handle = handle

        def __enter__(self):
            self._handle.__enter__()
            return self

        def __exit__(self, *args):
            return self._handle.__exit__(*args)

        def seek(self, *args):
            return self._handle.seek(*args)

        def __iter__(self):
            return self

        def __next__(self):
            nonlocal bytes_read
            line = next(self._handle)
            bytes_read += len(line.encode("utf-8") if isinstance(line, str) else line)
            return line

        def read(self, size=-1):
            nonlocal bytes_read
            chunk = self._handle.read(size)
            bytes_read += len(chunk)
            return chunk

    def _tracked_open(path, *args, **kwargs):
        return _CountingReader(original_open(path, *args, **kwargs))

    monkeypatch.setattr(Path, "open", _tracked_open)
    rows = G._lire_tail_jsonl(tape, G.DERNIERES_LIGNES)

    assert len(rows) == G.DERNIERES_LIGNES
    assert bytes_read < total_bytes // 10


def test_cache_ttl_reutilise(tmp_path, monkeypatch):
    G.vider_cache()
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    _deploie_champion(tmp_path, 100.0)
    _fournir_seuil_deja_verifie(monkeypatch, 100.0)
    _ecrire_tape(tmp_path, [{"ts_ms": 1000, "coin": "BTC", "mark": 103.0, "oracle": 100.0}])
    g1 = G.charger_garde(tmp_path, maintenant_s=0.0)
    # même fenêtre TTL -> même objet (pas de relecture)
    g2 = G.charger_garde(tmp_path, maintenant_s=1.0)
    assert g1 is g2
    # au-delà du TTL -> reconstruit
    g3 = G.charger_garde(tmp_path, maintenant_s=G.TTL_S + 1.0)
    assert g3 is not g1


def test_cache_ne_reutilise_pas_un_champion_revoque_ou_modifie(tmp_path, monkeypatch):
    G.vider_cache()
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    seuil = [100.0]

    def verified_threshold(_root, *, respecter_opt_in=True):
        import os

        if respecter_opt_in and os.environ.get("HL_APPLY_CHAMPION") != "1":
            return None
        return seuil[0]

    monkeypatch.setattr(G, "seuil_overshoot_champion", verified_threshold)
    _ecrire_tape(tmp_path, [{"ts_ms": 1000, "coin": "BTC", "mark": 103.0, "oracle": 100.0}])
    first = G.charger_garde(tmp_path, maintenant_s=0.0)
    assert first.seuil_bps == 100.0
    seuil[0] = 200.0
    assert G.charger_garde(tmp_path, maintenant_s=1.0).seuil_bps == 200.0
    monkeypatch.delenv("HL_APPLY_CHAMPION")
    assert not G.charger_garde(tmp_path, maintenant_s=2.0).actif()
    assert G.charger_garde(tmp_path, respecter_opt_in=False, maintenant_s=3.0).actif()
    seuil[0] = None
    assert not G.charger_garde(tmp_path, respecter_opt_in=False, maintenant_s=4.0).actif()
    seuil[0] = 50.0
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    assert G.charger_garde(tmp_path, maintenant_s=5.0).seuil_bps == 50.0
