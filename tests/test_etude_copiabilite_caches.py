"""Caches des études de copiabilité (24/11/2026) : plus rapides, résultats IDENTIQUES.

Mesuré sur le coffre réel : demi-spreads ~15 min et panneau de mids 4 min 33 PAR étude, refaits par 7 études sur 8.
Verrouille :
- les demi-spreads lus via le cache par shard sont égaux, au bit près, à la lecture directe ;
- un shard déjà lu n'est plus relu ; seul un shard nouveau l'est ;
- le panneau de mids relu du cache est égal au panneau reconstruit, et un autre ensemble de shards le reconstruit ;
- la vérification SHA-256 (parallèle) écarte toujours un shard modifié.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
import tracemalloc
from pathlib import Path

import numpy as np
import pandas as pd

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import etude_copiabilite as E  # noqa: E402


def test_filtre_temporel_reutilise_le_dataframe_si_tout_est_dans_la_fenetre():
    frame = pd.DataFrame({"time": pd.Series([10, 20, 30], dtype="Int64")})
    mask = frame["time"].between(0, 30)
    assert E.filtrer_observations_entre_bornes(frame, mask) is frame


def test_filtre_temporel_exclut_fail_closed_les_timestamps_inconnus():
    frame = pd.DataFrame({"time": pd.Series([10, pd.NA, 30], dtype="Int64")})
    mask = (frame["time"] >= 0) & (frame["time"] <= 30)
    resultat = E.filtrer_observations_entre_bornes(frame, mask)
    assert resultat["time"].tolist() == [10, 30]


def _shard(dossier: Path, nom: str, lignes: list[dict]) -> dict:
    p = dossier / f"{nom}.jsonl.gz"
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as g:
        g.writelines(json.dumps(x) + "\n" for x in lignes)
    return {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "shard": nom}


def _fill_parseable() -> dict:
    return {"vault": "0x" + "1" * 40, "coin": "BTC", "time": 1_795_000_000_000,
            "observed_at_ms": 1_795_000_000_010, "side": "B", "px": "100", "sz": "0.01",
            "dir": "Open Long", "startPosition": "0", "tid": 7, "oid": 8, "fee": "0.001"}


def test_cache_parseur_fills_invalide_apres_changement_de_version(tmp_path, monkeypatch):
    shard = _shard(tmp_path / "fills", "fills", [_fill_parseable()])
    job = (shard["path"], shard["sha256"], str(tmp_path / "cache"), None)
    premier = E._parse_fills_shard(job)[0]
    monkeypatch.setattr(E, "PARSER_VERSION", f"{E.PARSER_VERSION}-test-change")

    second = E._parse_fills_shard(job)[0]

    assert second != premier
    assert pd.read_pickle(second).shape[0] == 1


def test_cache_parseur_fills_corrompu_est_reconstruit(tmp_path):
    shard = _shard(tmp_path / "fills", "fills", [_fill_parseable()])
    job = (shard["path"], shard["sha256"], str(tmp_path / "cache"), None)
    cache, n, rejets = E._parse_fills_shard(job)
    Path(cache).write_bytes(b"pickle tronque")

    reparsed, n2, rejets2 = E._parse_fills_shard(job)

    assert reparsed == cache and n == n2 == 1 and rejets == rejets2 == {}
    assert pd.read_pickle(reparsed).shape[0] == 1


def _cotations(graine: int, n: int = 400) -> list[dict]:
    rng = np.random.default_rng(graine)
    lignes = []
    for i in range(n):
        coin = ["BTC", "ETH", "SOL"][i % 3]
        mid = 100.0 + float(rng.normal())
        ecart = abs(float(rng.normal(0.02, 0.01))) + 1e-4
        lignes.append({"coin": coin, "bid": mid - ecart, "ask": mid + ecart, "venue": "HL", "ts_ms": i})
    lignes.append({"coin": "BTC", "bid": 1.0, "ask": 2.0, "venue": "BINANCE"})      # autre venue : ignorée
    lignes.append({"coin": "ETH", "bid": 2.0, "ask": 1.0})                           # croisée : ignorée
    return lignes


def test_le_cache_des_demi_spreads_rend_exactement_la_lecture_directe(tmp_path):
    shards = [_shard(tmp_path / "s", f"bbo_{k}", _cotations(k)) for k in range(4)]
    direct = E.load_half_spreads(shards)
    en_ligne = E.load_half_spreads(shards, cache_dir=tmp_path / "cache", workers=1)
    en_parallele = E.load_half_spreads(shards, cache_dir=tmp_path / "cache2", workers=2)
    assert direct and direct == en_ligne == en_parallele                             # égalité au bit près
    assert E.load_half_spreads(shards, cache_dir=tmp_path / "cache", workers=1) == direct   # relu du cache


def test_cache_demi_spreads_change_si_le_producteur_change(tmp_path, monkeypatch):
    shards = [_shard(tmp_path / "s", "bbo", _cotations(2))]
    cache_dir = tmp_path / "cache"
    attendu = E.load_half_spreads(shards, cache_dir=cache_dir, workers=1)
    ancien = next((cache_dir / "demi_spreads").glob("*.npz"))
    avant = set((cache_dir / "demi_spreads").glob("*.npz"))
    producteur = E._spreads_observes

    def producteur_revision(path, sample_every):
        return producteur(path, sample_every)

    monkeypatch.setattr(E, "_spreads_observes", producteur_revision)
    recalcul = E.load_half_spreads(shards, cache_dir=cache_dir, workers=1)
    nouveaux = set((cache_dir / "demi_spreads").glob("*.npz")) - avant

    assert recalcul == attendu and len(nouveaux) == 1 and ancien not in nouveaux


def test_un_shard_deja_lu_n_est_plus_relu_seul_le_nouveau_l_est(tmp_path, monkeypatch):
    shards = [_shard(tmp_path / "s", f"bbo_{k}", _cotations(k)) for k in range(3)]
    E.load_half_spreads(shards, cache_dir=tmp_path / "cache", workers=1)
    nouveau = _shard(tmp_path / "s", "bbo_nouveau", _cotations(9))
    lus: list[str] = []
    vraie_ouverture = E.gzip.open

    def ouvrir_trace(path, *args, **kwargs):
        if str(path).endswith(".jsonl.gz"):
            lus.append(Path(path).name)
        return vraie_ouverture(path, *args, **kwargs)

    monkeypatch.setattr(E.gzip, "open", ouvrir_trace)
    avec = E.load_half_spreads([*shards, nouveau], cache_dir=tmp_path / "cache", workers=1)
    assert lus == ["bbo_nouveau.jsonl.gz"]
    assert avec == E.load_half_spreads([*shards, nouveau])


def test_cache_demi_spreads_corrompu_est_reconstruit(tmp_path):
    shards = [_shard(tmp_path / "s", "bbo", _cotations(2))]
    attendu = E.load_half_spreads(shards, cache_dir=tmp_path / "cache", workers=1)
    cache = next((tmp_path / "cache" / "demi_spreads").glob("*.npz"))
    cache.write_bytes(b"npz tronque")

    reconstruit = E.load_half_spreads(shards, cache_dir=tmp_path / "cache", workers=1)

    assert reconstruit == attendu


def _mids(debut: int, n: int = 50) -> list[dict]:
    return [{"ts_ms": debut + i * 1000, "mids": {"BTC": str(100 + i), "ETH": str(10 + i), "@1": "5", "#2": "1"}}
            for i in range(n)]


def test_le_panneau_relu_du_cache_est_le_panneau_reconstruit(tmp_path, monkeypatch):
    shards = [_shard(tmp_path / "m", "allmids_a", _mids(1_000)), _shard(tmp_path / "m", "allmids_b", _mids(90_000))]
    frais = E.load_mid_panel(shards, 120_000)
    premier = E.load_mid_panel(shards, 120_000, cache_dir=tmp_path / "cache")
    monkeypatch.setattr(E, "_construire_panneau", lambda *a, **k: (_ for _ in ()).throw(AssertionError("reconstruit")))
    relu = E.load_mid_panel(shards, 120_000, cache_dir=tmp_path / "cache")
    for p in (premier, relu):
        assert np.array_equal(p.ts, frais.ts) and np.array_equal(p.px, frais.px, equal_nan=True)
        assert p.coins == frais.coins and p.provenance == frais.provenance and p.stale_ms == frais.stale_ms
    monkeypatch.undo()
    autre = [*shards, _shard(tmp_path / "m", "allmids_c", _mids(500_000))]
    assert len(E.load_mid_panel(autre, 120_000, cache_dir=tmp_path / "cache").ts) == 150   # autre ensemble : refait


def test_la_verification_sha256_parallele_ecarte_toujours_un_shard_modifie(tmp_path):
    racine = tmp_path
    dossier = racine / "runtime" / "coffre_certifie" / "local" / "shards" / "bbo"
    bons = [_shard(dossier, f"lot__bbo_{k}", _cotations(k, 20)) for k in range(5)]
    index = [{"famille": "bbo", "shard": str(Path(b["path"]).relative_to(racine).as_posix()), "sha256": b["sha256"]}
             for b in bons]
    index[2]["sha256"] = "0" * 64                                                       # shard modifié
    (racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(
        json.dumps({"shards": index}), encoding="utf-8")
    choisis, ecartes = E.select_shards(racine, {"bbo": ""})
    assert len(choisis["bbo"]) == 4
    assert [e["reason"] for e in ecartes] == ["sha256_different_de_l_index"]
    assert ecartes[0]["shard"] == index[2]["shard"]


def _funding(dossier: Path, nom: str, lignes: list[dict]) -> dict:
    return _shard(dossier, nom, lignes)


def test_le_cache_du_funding_rend_exactement_les_memes_tuples(tmp_path):
    """25/11/2026 : 102 s de JSON (12,5 M lignes) refaites par 4 etudes. Memes tuples, memes types, meme ordre."""
    exact = [{"coin": "BTC", "ts_ms": 1_795_000_000_000 + i, "funding": 1e-5 * i} for i in range(50)]
    exact.append({"coin": "ETH", "ts_ms": 1_795_000_000_500, "funding": None})          # ignoree
    melange = [{"coin": "SOL", "ts_ms": 1_795_000_000_000, "funding": 0},                 # int : shard relu
               {"coin": "", "ts_ms": None, "funding": "0.0001"},                          # str et ts absent
               {"funding": 2e-6}]                                                         # coin absent
    shards = [_funding(tmp_path / "f", "asset_ctx_a", exact), _funding(tmp_path / "f", "asset_ctx_b", melange)]
    direct = list(E.load_funding(shards))
    for workers in (1, 2):
        cache = tmp_path / f"cache{workers}"
        premier = list(E.load_funding(shards, cache_dir=cache, workers=workers))
        relu = list(E.load_funding(shards, cache_dir=cache, workers=workers))
        assert premier == direct and relu == direct
        assert [tuple(map(type, x)) for x in relu] == [tuple(map(type, x)) for x in direct]


def test_cache_panneau_mids_corrompu_est_reconstruit(tmp_path):
    shards = [_shard(tmp_path / "m", "allmids_a", _mids(1_000)), _shard(tmp_path / "m", "allmids_b", _mids(90_000))]
    cache_dir = tmp_path / "cache"
    attendu = E.load_mid_panel(shards, 120_000, cache_dir=cache_dir)
    (cache_dir / "panneau_mids.npz").write_bytes(b"panneau tronque")

    reconstruit = E.load_mid_panel(shards, 120_000, cache_dir=cache_dir)

    assert np.array_equal(reconstruit.ts, attendu.ts)
    assert np.array_equal(reconstruit.px, attendu.px, equal_nan=True)
    assert reconstruit.coins == attendu.coins


def test_cache_shard_mids_corrompu_est_reconstruit(tmp_path):
    shard = _shard(tmp_path / "m", "allmids_a", _mids(1_000))
    cache_dir = tmp_path / "cache"
    path = Path(E._mids_d_un_shard((shard["path"], shard["sha256"], str(cache_dir))))
    with np.load(path, allow_pickle=False) as archive:
        attendu = {name: archive[name].copy() for name in archive.files}
    path.write_bytes(b"shard mids tronque")

    reconstruit = Path(E._mids_d_un_shard((shard["path"], shard["sha256"], str(cache_dir))))

    with np.load(reconstruit, allow_pickle=False) as archive:
        for name, values in attendu.items():
            actual = archive[name]
            if np.issubdtype(values.dtype, np.inexact):
                assert np.array_equal(actual, values, equal_nan=True)
            else:
                assert np.array_equal(actual, values)


def test_le_funding_n_est_relu_que_pour_un_shard_marque_a_relire(tmp_path, monkeypatch):
    exact = [{"coin": "BTC", "ts_ms": 1_795_000_000_000 + i, "funding": 1e-5} for i in range(5)]
    melange = [{"coin": "SOL", "ts_ms": 1_795_000_000_000, "funding": 0}]
    shards = [_funding(tmp_path / "f", "a", exact), _funding(tmp_path / "f", "b", melange)]
    list(E.load_funding(shards, cache_dir=tmp_path / "cache", workers=1))
    lus: list[str] = []
    vraie_ouverture = E.gzip.open

    def ouvrir_trace(path, *args, **kwargs):
        if str(path).endswith(".jsonl.gz"):
            lus.append(Path(path).name)
        return vraie_ouverture(path, *args, **kwargs)

    monkeypatch.setattr(E.gzip, "open", ouvrir_trace)
    list(E.load_funding(shards, cache_dir=tmp_path / "cache", workers=1))
    assert lus == ["b.jsonl.gz"]                                  # seul le shard non exact est relu


def test_cache_funding_corrompu_est_reconstruit(tmp_path):
    lignes = [{"coin": "BTC", "ts_ms": 1_795_000_000_000 + i, "funding": float(i) / 1e6} for i in range(5)]
    shards = [_funding(tmp_path / "f", "a", lignes)]
    attendu = list(E.load_funding(shards, cache_dir=tmp_path / "cache", workers=1))
    cache = next((tmp_path / "cache" / "funding").glob("*.npz"))
    cache.write_bytes(b"npz tronque")

    reconstruit = list(E.load_funding(shards, cache_dir=tmp_path / "cache", workers=1))

    assert reconstruit == attendu


# 9/12/2026 (« aucun écran ne doit bug ») : sur le coffre, les demi-écarts prennent 10 à 15 minutes et le panneau de mids
# plusieurs minutes ; la fenêtre restait muette tout ce temps. Les lignes d'avancement ne changent aucun résultat.
def test_la_lecture_des_demi_spreads_dit_ce_qu_elle_lit_et_ce_qui_vient_du_cache(tmp_path, capsys):
    shards = [_shard(tmp_path / "s", f"bbo_{k}", _cotations(k)) for k in range(4)]
    direct = E.load_half_spreads(shards)
    E.load_half_spreads(shards[:1], cache_dir=tmp_path / "cache", workers=1)
    capsys.readouterr()
    assert E.load_half_spreads(shards, cache_dir=tmp_path / "cache", workers=1) == direct
    sortie = capsys.readouterr().out
    assert "[demi-écarts] 4 lots : 1 déjà en cache, 3 à lire" in sortie
    assert "[demi-écarts] 3/3 lots lus" in sortie


def test_le_panneau_de_mids_dit_s_il_est_relu_ou_construit(tmp_path, capsys):
    shards = [_shard(tmp_path / "m", "allmids_a", _mids(1_000)), _shard(tmp_path / "m", "allmids_b", _mids(90_000))]
    E.load_mid_panel(shards, 120_000, cache_dir=tmp_path / "cache")
    construit = capsys.readouterr().out
    assert "[prix] panneau de mids : construction depuis 2 lots" in construit
    assert "[prix] panneau de mids : 100 instants x 2 coins" in construit
    E.load_mid_panel(shards, 120_000, cache_dir=tmp_path / "cache")
    assert "[prix] panneau de mids relu du cache (2 lots)" in capsys.readouterr().out


def test_la_lecture_du_funding_dit_ce_qu_elle_lit_et_ce_qui_vient_du_cache(tmp_path, capsys):
    """9/12/2026 (« aucun écran ne doit bug ») : la relance de 21:43 est restée muette pendant tout le funding."""
    lignes = [{"coin": "BTC", "ts_ms": 1_795_000_000_000 + i, "funding": 1e-5 * i} for i in range(20)]
    shards = [_funding(tmp_path / "f", f"asset_ctx_{k}", lignes) for k in range(3)]
    direct = list(E.load_funding(shards))
    list(E.load_funding(shards[:1], cache_dir=tmp_path / "cache", workers=1))
    capsys.readouterr()
    assert list(E.load_funding(shards, cache_dir=tmp_path / "cache", workers=1)) == direct
    sortie = capsys.readouterr().out
    assert "[funding] 3 lots : 1 déjà en cache, 2 à lire" in sortie
    assert "[funding] 2/2 lots lus" in sortie


# 9/12/2026 : deux lots externes asset_ctx (3,99 et 2,21 Go compressés, ~1 ligne/s/coin) demandaient ~75 Go en tuples
# Python ; la réplication papier a été coupée deux fois. Voir aussi tests/test_funding_fenetre_utile.py.
def _signature(lignes) -> list[tuple]:
    return [(c, type(t).__name__, t, type(f).__name__, f.hex() if type(f) is float else f) for c, t, f in lignes]


def test_le_chargeur_du_funding_ne_rend_que_les_lignes_utiles_de_la_fenetre(tmp_path):
    rng = np.random.default_rng(7)
    a = 1_795_000_000_000

    def lignes() -> list[dict]:
        out = [{"coin": ["BTC", "ETH", "SOL", ""][int(rng.integers(0, 4))], "ts_ms": int(a + rng.integers(-5e7, 5e7)),
                "funding": float(rng.choice([0.0, -0.0, float(rng.normal(0, 1e-5))]))} for _ in range(300)]
        out.append({"coin": "ADA", "ts_ms": a - 90_000_000, "funding": 1e-5})        # vu seulement hors fenêtre
        out.append({"coin": "ETH", "ts_ms": a + 99_000_000, "funding": float("inf")})   # hors fenêtre, invalide
        return out

    melange = [{"coin": "SOL", "ts_ms": a, "funding": 0}, {"coin": "XRP", "ts_ms": a + 60_000_000, "funding": 2e-6},
               {"coin": "XRP", "ts_ms": a + 1, "funding": "0.0001"}]               # types mêlés : relu directement
    shards = [_funding(tmp_path / "f", f"asset_ctx_{k}", lignes()) for k in range(3)]
    shards.append(_funding(tmp_path / "f", "asset_ctx_melange", melange))
    fenetre = (a - 10_000_000, a + 10_000_000)
    attendu = _signature(E.cop.funding_utile(E.load_funding(shards), fenetre))
    assert 0 < len(attendu) < sum(1 for _ in E.load_funding(shards))
    assert _signature(E.load_funding(shards, fenetre=fenetre)) == attendu
    for workers in (1, 2):
        cache = tmp_path / f"cache{workers}"
        assert _signature(E.load_funding(shards, cache_dir=cache, workers=workers, fenetre=fenetre)) == attendu
        assert _signature(E.load_funding(shards, cache_dir=cache, workers=workers, fenetre=fenetre)) == attendu  # relu
        assert _signature(E.load_funding(shards, cache_dir=cache, workers=workers)) == _signature(E.load_funding(shards))


def test_le_processus_de_lecture_du_funding_ne_garde_pas_un_tuple_python_par_ligne(tmp_path):
    lignes = [{"coin": f"C{i % 40}", "ts_ms": 1_795_000_000_000 + i, "funding": 1e-6 * (i % 97)} for i in range(200_000)]
    shard = _funding(tmp_path / "f", "asset_ctx_gros", lignes)
    tracemalloc.start()
    try:
        E._funding_d_un_shard((shard["path"], shard["sha256"], str(tmp_path / "cache")))
        _, pic = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert pic < 12 * 1024 * 1024, f"pic {pic / 1024 ** 2:.1f} Mo"   # tuples Python : ~35 Mo ; tableaux compacts : ~5 Mo
    assert _signature(E.load_funding([shard], cache_dir=tmp_path / "cache", workers=1)) == _signature(
        E.load_funding([shard]))


# 9/12/2026 (soir) : troisième coupure de la réplication (22:36). Le cache d'UN lot externe (324 M lignes) tenait ~6,5 Go
# de tableaux d'un seul tenant, et sa relecture rechargeait tout pour n'en garder qu'une fenêtre. Le lot est maintenant
# mis en cache par PARTIES de taille bornée, relues une à une : mêmes lignes, même ordre, mêmes types.
def test_un_tres_gros_lot_de_funding_est_mis_en_cache_et_relu_par_parties_en_memoire_bornee(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "LIGNES_PAR_PARTIE", 20_000)
    a = 1_795_000_000_000
    lignes = [{"coin": f"C{i % 40}", "ts_ms": a + i, "funding": 1e-6 * (i % 97)} for i in range(200_000)]
    shard = _funding(tmp_path / "f", "asset_ctx_geant", lignes)
    job = (shard["path"], shard["sha256"], str(tmp_path / "cache"))
    tracemalloc.start()
    try:
        E._funding_d_un_shard(job)
        _, pic_ecriture = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert pic_ecriture < 2.5 * 1024 * 1024, f"écriture : pic {pic_ecriture / 1024 ** 2:.1f} Mo"
    fenetre = (a + 150_000, a + 160_000)
    tracemalloc.start()
    try:
        utiles = sum(1 for _ in E.load_funding([shard], cache_dir=tmp_path / "cache", workers=1, fenetre=fenetre))
        _, pic_lecture = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert utiles == 10_001 + 40
    assert pic_lecture < 2.5 * 1024 * 1024, f"relecture : pic {pic_lecture / 1024 ** 2:.1f} Mo"
    direct = _signature(E.load_funding([shard]))
    assert _signature(E.load_funding([shard], cache_dir=tmp_path / "cache", workers=1)) == direct
    assert _signature(E.load_funding([shard], cache_dir=tmp_path / "cache", workers=2, fenetre=fenetre)) == _signature(
        E.cop.funding_utile(E.load_funding([shard]), fenetre))


def test_une_partie_abimee_d_un_gros_lot_fait_reconstruire_tout_le_lot(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "LIGNES_PAR_PARTIE", 3)
    lignes = [{"coin": "BTC", "ts_ms": 1_795_000_000_000 + i, "funding": float(i) / 1e6} for i in range(10)]
    shards = [_funding(tmp_path / "f", "a", lignes)]
    attendu = list(E.load_funding(shards, cache_dir=tmp_path / "cache", workers=1))
    fichiers = sorted((tmp_path / "cache" / "funding").glob("*.npz"))
    assert len(fichiers) == 1 + 4, [f.name for f in fichiers]           # un sommaire et quatre parties
    fichiers[2].write_bytes(b"partie tronquee")
    assert list(E.load_funding(shards, cache_dir=tmp_path / "cache", workers=1)) == attendu
