"""Ordre passif RÉAJUSTÉ CHAQUE SECONDE contre un mouvement rapide, simulé transaction par transaction (4/12/2026).

DEMANDE DE FLORENT, le 4/12/2026 : « Continue » (chantier n° 334, l'exécution passive). Le registre des lois dit ce qui
reste ouvert après l'épreuve « fin de file » (−5,0 / −4,3 pb, ordre posé UNE fois à la minute) : « un simulateur de
cotation continue (transactions et cotations une à une) montrant un net positif pour un ordre recoté chaque seconde,
PUIS un test en avant ». Règle de remplissage PRUDENTE : à chaque réajustement l'ordre repasse en fin de file ; il n'est
servi, à son prix, que si les agresseurs traitent STRICTEMENT au-delà de son prix pour au moins sa taille.
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

import cotation_continue_contre_un_mouvement as M  # noqa: E402

S = 1000


def _marche(cotations, transactions):
    return M.Marche.depuis(cotations, transactions)


def test_un_mouvement_de_20_pb_en_cinq_minutes_declenche_une_seule_fois_par_fenetre() -> None:
    cot = [(t * S, 100.0, 100.02) for t in range(0, 300)] + [(t * S, 100.30, 100.32) for t in range(300, 900)]
    declencheurs = M.declencheurs(_marche(cot, []), seuil_pb=20.0)
    assert [d.sens_du_mouvement for d in declencheurs] == [1], "une hausse, une fois (puis la pause de 300 s)"
    assert declencheurs[0].seconde_ms == 300 * S


def test_un_ecart_trop_large_ne_declenche_pas() -> None:
    cot = [(t * S, 100.0, 100.02) for t in range(0, 300)] + [(t * S, 100.30, 100.40) for t in range(300, 400)]
    assert M.declencheurs(_marche(cot, []), seuil_pb=20.0) == []


def test_servi_seulement_si_les_agresseurs_traversent_strictement_le_prix_pour_au_moins_la_taille() -> None:
    cot = [(t * S, 100.30, 100.32) for t in range(0, 400)]
    # vente posée à 100.32 : achats AU prix (pas au-delà) puis achats au-delà mais trop petits, puis assez
    tr = [(10 * S + 500, 100.32, 5000.0, 1), (11 * S + 500, 100.33, 100.0, 1), (12 * S + 500, 100.33, 400.0, 1)]
    service = M.servir(_marche(cot, tr), M.Declencheur("X", 10 * S, 1), taille_usd=350.0, attente_s=60)
    assert service is not None and service.prix == 100.32 and service.instant_ms == 13 * S


def test_l_ordre_suit_le_meilleur_prix_a_chaque_seconde() -> None:
    cot = [(t * S, 100.30, 100.32) for t in range(0, 20)] + [(t * S, 100.40, 100.42) for t in range(20, 400)]
    tr = [(25 * S + 100, 100.43, 1000.0, 1)]
    service = M.servir(_marche(cot, tr), M.Declencheur("X", 10 * S, 1), taille_usd=350.0, attente_s=60)
    assert service is not None and service.prix == 100.42, "réajusté au nouveau prix vendeur, servi à son prix"


def test_jamais_servi_au_dela_de_l_attente() -> None:
    cot = [(t * S, 100.30, 100.32) for t in range(0, 400)]
    tr = [(80 * S, 100.40, 1000.0, 1)]
    assert M.servir(_marche(cot, tr), M.Declencheur("X", 10 * S, 1), taille_usd=350.0, attente_s=60) is None


def test_le_net_compte_la_sortie_au_marche_et_les_frais_et_refuse_une_cotation_perimee() -> None:
    cot = [(t * S, 100.0, 100.02) for t in range(0, 2000)]
    marche = _marche(cot, [])
    vente = M.Service("X", 1, 100.10, 100 * S)
    net = M.net_apres(marche, vente, duree_s=300, frais_pb=1.2)
    assert abs(net - ((100.10 - 100.02) / 100.10 * 1e4 - 1.2)) < 1e-9, "vente rachetée au prix vendeur"
    vieux = _marche([(0, 100.0, 100.02)], [])
    assert M.net_apres(vieux, vente, duree_s=300, frais_pb=1.2) is None, "cotation de plus de 30 s : sortie refusée"


def test_aucune_cotation_du_futur_n_est_lue() -> None:
    cot = [(t * S, 100.30, 100.32) for t in range(0, 10)] + [(10 * S + 1, 999.0, 999.02)]
    marche = _marche(cot, [])
    assert marche.cotation_au_plus_tard(10 * S) == (100.30, 100.32)


def test_la_lecture_s_arrete_proprement_si_la_memoire_manque(tmp_path: Path) -> None:
    import json

    import pytest

    index = tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps({"shards": [{"famille": "bbo", "shard": "x.jsonl.gz", "coins": ["io:A"], "jours": ["2026-11-15"]}]}),
                     encoding="utf-8")
    with pytest.raises(M.MemoireInsuffisante):
        M.charger(tmp_path, "2026-11-13", "2026-11-29", dire=lambda _t: None, memoire_libre=lambda: 0.5)


def test_les_lignes_json_compactes_et_espacees_sont_lues_toutes_les_deux(tmp_path: Path) -> None:
    """4/12/2026 : les fragments récents écrivent « "coin":"xyz:CL" » (sans espace) ; un filtre qui cherchait la forme
    espacée sautait TOUS les jours de confirmation. Les deux formes doivent être lues."""
    import gzip
    import json

    base = tmp_path / "runtime" / "coffre_certifie"
    (base / "local").mkdir(parents=True)
    lignes = ['{"coin": "io:A", "exchange_ts_ms": 1000, "bid_px": 10.0, "ask_px": 10.01}\n',
              '{"coin":"io:A","exchange_ts_ms":2000,"bid_px":10.1,"ask_px":10.11}\n']
    (base / "local" / "b.jsonl.gz").write_bytes(gzip.compress("".join(lignes).encode()))
    tr = ['{"coin":"io:A","exchange_ts_ms":1500,"price":10.05,"size":2.0,"aggressor_side":"BUY"}\n']
    (base / "local" / "t.jsonl.gz").write_bytes(gzip.compress("".join(tr).encode()))
    (base / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"famille": "bbo", "shard": "runtime/coffre_certifie/local/b.jsonl.gz", "coins": ["io:A"], "jours": ["2026-11-15"]},
        {"famille": "trades_marche", "shard": "runtime/coffre_certifie/local/t.jsonl.gz", "coins": ["io:A"], "jours": ["2026-11-15"]}]}),
        encoding="utf-8")
    marches = M.charger(tmp_path, "2026-11-13", "2026-11-29", dire=lambda _t: None, memoire_libre=lambda: 99.0)
    assert list(marches["io:A"].t_cot) == [1000, 2000] and list(marches["io:A"].t_tr) == [1500]
