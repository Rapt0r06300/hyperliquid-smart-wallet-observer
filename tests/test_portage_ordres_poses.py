"""Portage couvert en ORDRES POSÉS : la jambe « contrat » coûte-t-elle moins cher posée que traversée ? (4/12/2026)

Florent, le 4/12/2026, sur l'idée « 2 + 4 » (portage intelligent en ordres posés) : « Oui ». Les tests de l'ordre posé
avaient échoué sur les mouvements rapides (servi au pire moment) ; pour le portage, qui se rééquilibre rarement et dont
les deux jambes se couvrent, la question est seulement le COÛT d'un passage. Règle prudente de service : réajusté au
meilleur prix chaque seconde, servi seulement si des agresseurs traitent STRICTEMENT au-delà pour au moins sa taille ;
pas servi à temps = on traverse, et le mouvement subi pendant l'attente est COMPTÉ.
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import cotation_continue_contre_un_mouvement as C  # noqa: E402
import portage_ordres_poses as P  # noqa: E402

S = 1000


def _marche(cot, tr) -> C.Marche:
    return C.Marche.depuis(cot, tr, coin="BTC")


def test_traverser_tout_de_suite_coute_le_demi_ecart_et_les_frais_de_preneur() -> None:
    m = _marche([(t * S, 99.99, 100.01) for t in range(0, 4000)], [])
    assert abs(P.cout_preneur(m, 100 * S, achat=True) - (0.01 / 100.0 * 1e4 + 4.5)) < 1e-9


def test_pose_et_servi_on_gagne_le_demi_ecart_et_on_paie_les_frais_de_teneur() -> None:
    cot = [(t * S, 99.99, 100.01) for t in range(0, 4000)]
    tr = [(110 * S + 500, 99.98, 1000.0, -1)]                     # des vendeurs traversent l'achat posé à 99,99
    cout, servi, attente_s = P.cout_pose(_marche(cot, tr), 100 * S, achat=True, attente_s=300)
    assert servi and attente_s == 11 and abs(cout - ((99.99 - 100.0) / 100.0 * 1e4 + 1.5)) < 1e-9


def test_pas_servi_a_temps_on_traverse_et_on_paie_le_mouvement_subi() -> None:
    cot = [(t * S, 99.99, 100.01) for t in range(0, 160)] + [(t * S, 100.09, 100.11) for t in range(160, 4000)]
    cout, servi, _ = P.cout_pose(_marche(cot, []), 100 * S, achat=True, attente_s=60)
    assert not servi and abs(cout - ((100.11 - 100.0) / 100.0 * 1e4 + 4.5)) < 1e-9, "acheté au vendeur de t + 60 s"


def test_une_vente_posee_se_sert_au_prix_vendeur() -> None:
    cot = [(t * S, 99.99, 100.01) for t in range(0, 4000)]
    tr = [(105 * S + 1, 100.02, 1000.0, 1)]
    cout, servi, _ = P.cout_pose(_marche(cot, tr), 100 * S, achat=False, attente_s=300)
    assert servi and abs(cout - ((100.0 - 100.01) / 100.0 * 1e4 + 1.5)) < 1e-9


def test_les_instants_sont_les_heures_pile_ou_une_cotation_fraiche_existe() -> None:
    m = _marche([(t * S, 99.99, 100.01) for t in range(1, 7300)], [])
    assert P.instants(m) == [3_600_000, 7_200_000], "l'heure 0 précède la première cotation"
    trou = _marche([(t * S, 99.99, 100.01) for t in range(1, 3000)] + [(t * S, 99.99, 100.01) for t in range(7100, 7300)], [])
    assert P.instants(trou) == [7_200_000], "pas de cotation fraîche à 1 h : pas d'instant"


def test_garder_la_derniere_cotation_de_chaque_seconde_ne_change_aucune_lecture_aux_secondes_rondes() -> None:
    import random

    hasard = random.Random(7)
    brut = sorted((hasard.randrange(0, 200_000), round(100 + hasard.random(), 3)) for _ in range(3000))
    cot = [(t, b, b + 0.02) for t, b in brut]
    complet, reduit = _marche(cot, []), P.construire("BTC", *P.derniere_de_chaque_seconde(*zip(*cot, strict=True)), [], [], [], [])
    assert len(reduit.t_cot) < len(complet.t_cot)
    for s in range(0, 201_000, 1000):
        assert complet.cotation_au_plus_tard(s, age_max_ms=30_000) == reduit.cotation_au_plus_tard(s, age_max_ms=30_000)


def test_le_chargeur_lit_le_coffre_aux_bons_champs(tmp_path: Path) -> None:
    import json

    coffre = tmp_path / "runtime" / "coffre_certifie"
    (coffre / "f").mkdir(parents=True)
    bbo = [{"coin": "BTC", "exchange_ts_ms": 1_795_000_000_000 + k * 400, "bid": 100.0 + k, "ask": 100.5 + k} for k in range(5)]
    bbo.append({"coin": "DOGE", "exchange_ts_ms": 1_795_000_000_000, "bid": 1.0, "ask": 1.1})
    trades = [{"coin": "BTC", "ts_ex": 1_795_000_000_100, "px": 100.2, "sz": 2.0, "side": -1}]
    (coffre / "f" / "b.jsonl").write_text("\n".join(json.dumps(x, separators=(",", ":")) for x in bbo) + "\n", encoding="utf-8")
    (coffre / "f" / "t.jsonl").write_text("\n".join(json.dumps(x) for x in trades) + "\n", encoding="utf-8")
    jour = "2026-11-18"
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"famille": "micro_bbo", "coins": ["BTC", "DOGE"], "jours": [jour], "shard": "runtime/coffre_certifie/f/b.jsonl"},
        {"famille": "micro_trades", "coins": ["BTC"], "jours": [jour], "shard": "runtime/coffre_certifie/f/t.jsonl"}]}), encoding="utf-8")
    marches = P.charger(tmp_path, "2026-11-07", "2026-12-04", dire=lambda _t: None)
    m = marches["BTC"]
    assert list(m.t_cot) == [1_795_000_000_000, 1_795_000_000_800, 1_795_000_001_600], "dernière de chaque seconde"
    assert (m.bid[1], m.ask[1]) == (102.0, 102.5)
    assert list(m.t_tr) == [1_795_000_000_100] and m.cote[0] == -1 and abs(m.usd[0] - 200.4) < 1e-9
    assert "DOGE" not in marches


def _coffre_melange(tmp_path: Path) -> list[tuple[int, float, float]]:
    """Trois fragments micro_bbo qui se recouvrent, lus dans le désordre, avec des instants égaux : le pire cas."""
    import json
    import random

    hasard = random.Random(11)
    coffre = tmp_path / "runtime" / "coffre_certifie"
    (coffre / "f").mkdir(parents=True)
    lus: list[tuple[int, float, float]] = []
    shards = []
    for k in range(3):
        lignes = []
        for _ in range(400):
            t = 1_795_000_000_000 + hasard.randrange(0, 60_000) // 7 * 7          # instants souvent égaux
            b = round(100 + hasard.random(), 4)
            lignes.append({"coin": "BTC", "exchange_ts_ms": t, "bid": b, "ask": b + 0.5})
        lignes.sort(key=lambda x: x["exchange_ts_ms"]) if k == 1 else None       # un trié, deux en désordre
        (coffre / "f" / f"b{k}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
        lus += [(x["exchange_ts_ms"], x["bid"], x["ask"]) for x in lignes]
        shards.append({"famille": "micro_bbo", "coins": ["BTC"], "jours": ["2026-11-18"],
                       "shard": f"runtime/coffre_certifie/f/b{k}.jsonl"})
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")
    return lus


def test_reduire_par_paquets_donne_exactement_la_reduction_unique(tmp_path: Path) -> None:
    """5/12/2026 (« le plus intelligent ») : la mémoire bornée ne change AUCUNE cotation gardée, même avec des fragments
    qui se recouvrent, lus dans le désordre, et des instants égaux (le dernier lu l'emporte, comme avant)."""
    lus = _coffre_melange(tmp_path)
    t, b, a = P.derniere_de_chaque_seconde(*zip(*lus, strict=True))                # référence : tout, puis une réduction
    for paquet in (1, 7, 50, 1_000_000):
        m = P.charger(tmp_path, "2026-11-07", "2026-12-04", dire=lambda _t: None, compacter_tous=paquet)["BTC"]
        assert list(m.t_cot) == list(t) and list(m.bid) == list(b) and list(m.ask) == list(a), paquet


def test_la_lecture_attend_que_la_memoire_revienne_au_lieu_de_mourir(tmp_path: Path, monkeypatch) -> None:
    import types

    _coffre_melange(tmp_path)
    libres = iter([1e9, 1e9, 9e9] + [9e9] * 100)
    attentes: list[float] = []
    import psutil

    monkeypatch.setattr(psutil, "virtual_memory", lambda: types.SimpleNamespace(available=next(libres)))
    monkeypatch.setattr(P.time, "sleep", lambda s: attentes.append(s))
    dits: list[str] = []
    m = P.charger(tmp_path, "2026-11-07", "2026-12-04", dire=dits.append)["BTC"]
    assert attentes == [10, 10] and any("attend" in d for d in dits) and len(m.t_cot) > 0
