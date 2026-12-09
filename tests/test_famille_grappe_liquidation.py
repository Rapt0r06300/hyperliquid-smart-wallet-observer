"""9/12/2026 — tâche #364, règle de Florent du 4/12 : « TOUTE donnée (même dérivée) passe par le Certificateur ».

La carte des liquidations (``runtime/data/liquidation_map.sqlite3`` : 16 026 grappes au 8/12) vivait dans une base
SQLite que le Certificateur ne sait pas lire (« INCONNU » au recensement) : elle n'entrait jamais au coffre.
Désormais l'enregistreur VERSE chaque grappe, en ajout seul, dans un ruban JSONL
(``runtime/research_lab/data/liquidations/grappes_liquidation.jsonl``) ; le scelleur le trouve là, SUR PLACE, et le
scelle sous la famille ``grappe_liquidation`` ; la base est notée « source versée » au recensement. L'enregistreur ne
scelle jamais lui-même.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import sceller_coffre_local as SC  # noqa: E402

from hl_observer.datasets import coffre_certifie as CC  # noqa: E402
from hl_observer.datasets.coffre_registre_fichiers import motif_non_certifie  # noqa: E402
from hl_observer.market import liquidation_recorder as LR  # noqa: E402

MAINTENANT = 1_796_700_000_000
FAMILLE, SOURCE = "grappe_liquidation", "liquidation_map"
GRAPPE = {"schema_version": "grappe_liquidation.v1", "source": SOURCE, "id": 7, "ts_ms": 1_796_000_000_000,
          "session_id": "", "coin": "BTC", "prix": 83917.2, "sens": "BUY", "notionnel_usd": 33088597.5,
          "n_wallets": 2, "distance_bps": 441.2, "read_only": True, "real_execution": False}
DEUX = [{"coin": "BTC", "prix": 60000.0, "sens": "SELL", "notionnel_usd": 1e6, "n_wallets": 3, "distance_bps": 120.0},
        {"coin": "ETH", "prix": 3000.0, "sens": "BUY", "notionnel_usd": 5e5, "n_wallets": 1, "distance_bps": -80.0}]


def _certifier(rec: dict):
    return CC.certifier_record(rec, famille=FAMILLE, source=SOURCE, now_ms=MAINTENANT)


def _lignes(ruban: Path) -> list[dict]:
    return [json.loads(x) for x in ruban.read_text(encoding="utf-8").splitlines()]


def test_la_famille_est_reconnue_par_le_nom_et_par_le_contenu() -> None:
    assert CC.detecter_famille("grappes_liquidation.jsonl") == (FAMILLE, SOURCE)
    assert CC.sniffer_famille(GRAPPE) == (FAMILLE, SOURCE)


def test_une_grappe_valide_passe_datee_et_une_grappe_douteuse_va_en_quarantaine() -> None:
    norm, decision, raison = _certifier(GRAPPE)
    assert decision == CC.PASS, raison
    assert SC._ts_primaire(norm, FAMILLE) == GRAPPE["ts_ms"]
    for defaut in ({"ts_ms": None}, {"ts_ms": MAINTENANT + 86_400_000}, {"coin": ""}, {"sens": "HOLD"}, {"prix": 0},
                   {"prix": "nan"}, {"notionnel_usd": -1.0}, {"n_wallets": 0}, {"distance_bps": None}):
        assert _certifier({**GRAPPE, **defaut})[1] == CC.QUARANTAINE, defaut


def test_l_identite_ne_depend_pas_du_numero_de_ligne_et_ne_confond_jamais_deux_grappes() -> None:
    base = CC.identite(GRAPPE, FAMILLE)
    assert base[0] == FAMILLE
    assert CC.identite({**GRAPPE, "id": 99}, FAMILLE) == base, "la même grappe versée deux fois reste UNE grappe"
    for autre in ({"ts_ms": GRAPPE["ts_ms"] + 1}, {"coin": "ETH"}, {"prix": 80000.0}, {"sens": "SELL"}):
        assert CC.identite({**GRAPPE, **autre}, FAMILLE) != base, autre


def test_l_enregistreur_verse_chaque_grappe_une_fois_en_ajout_seul(tmp_path: Path) -> None:
    assert LR.enregistrer_grappes(DEUX, root=tmp_path, ts_ms=1_796_000_000_000, session_id="S1") == 2
    ruban = tmp_path / LR.RUBAN_RELPATH
    lignes = _lignes(ruban)
    assert [x["id"] for x in lignes] == [1, 2]
    assert all(_certifier(x)[1] == CC.PASS for x in lignes)
    avant = ruban.read_bytes()
    assert LR.synchroniser_ruban(root=tmp_path) == 0, "rien de neuf : rien d'ajouté"
    assert LR.enregistrer_grappes(DEUX[:1], root=tmp_path, ts_ms=1_796_000_060_000, session_id="S1") == 1
    apres = ruban.read_bytes()
    assert apres.startswith(avant), "ajout seul : le début du ruban ne change jamais"
    assert [x["id"] for x in _lignes(ruban)] == [1, 2, 3]


def test_l_historique_deja_en_base_est_verse_et_une_ligne_coupee_n_est_jamais_prolongee(tmp_path: Path) -> None:
    LR.enregistrer_grappes(DEUX, root=tmp_path, ts_ms=1_796_000_000_000, session_id="S1")
    ruban = tmp_path / LR.RUBAN_RELPATH
    ruban.unlink()                                   # la base existait AVANT le ruban (les 16 026 grappes du 8/12)
    assert LR.synchroniser_ruban(root=tmp_path) == 2
    with ruban.open("ab") as f:                      # arrêt brutal pendant l'écriture de la grappe n° 3
        f.write(b'{"id": 3, "coup')
    LR.enregistrer_grappes(DEUX[:1], root=tmp_path, ts_ms=1_796_000_060_000, session_id="S1")
    brut = ruban.read_text(encoding="utf-8").splitlines()
    assert brut[-2] == '{"id": 3, "coup', "la ligne coupée reste telle quelle (le Certificateur la refusera)"
    assert json.loads(brut[-1])["id"] == 3, "la grappe n° 3 est versée entière sur une ligne neuve"


def test_une_base_de_test_n_ecrit_jamais_dans_le_ruban_du_projet(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert LR.enregistrer_grappes(DEUX, ts_ms=1_796_000_000_000, session_id="", db_path=tmp_path / "essai.sqlite3") == 2
    assert not (tmp_path / LR.RUBAN_RELPATH).exists()


def test_le_scelleur_trouve_le_ruban_la_ou_il_vit(tmp_path: Path) -> None:
    ruban = tmp_path / LR.RUBAN_RELPATH
    ruban.parent.mkdir(parents=True, exist_ok=True)
    ruban.write_text(json.dumps(GRAPPE) + "\n", encoding="utf-8")
    trouves = {chemin.name: famille for chemin, famille, _s in SC.collecter_fichiers(tmp_path, tout=False)}
    assert trouves == {"grappes_liquidation.jsonl": FAMILLE}


def test_la_base_est_notee_source_versee_au_recensement() -> None:
    motif = motif_non_certifie("liquidation_map.sqlite3")
    assert motif is not None and motif[0] == "SOURCE_VERSEE" and "grappes_liquidation.jsonl" in motif[1]
