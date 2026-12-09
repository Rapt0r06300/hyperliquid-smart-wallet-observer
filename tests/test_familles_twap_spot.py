"""8/12/2026 — Florent : « Répare tout ». Les TWAP (`collecter_twap.py`) et le contexte du comptant étaient des données
SANS FAMILLE : rangées dans des sous-dossiers de `runtime/research_lab/data` que le scelleur ne visitait pas, et d'une
forme qu'il ne savait pas reconnaître. 31 760 TWAP n'étaient donc jamais entrés au coffre. Deux familles : ``twap`` et
``spot_ctx`` — validées, identifiées sans jamais confondre deux événements différents, datées, et trouvées par le
scelleur là où elles vivent (sans être déplacées : le collecteur des TWAP relit son fichier)."""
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

MAINTENANT = 1_796_700_000_000
TWAP = {"user": "0xfd4f218b62f35eb5140d43e9e37ec6e1557ad852", "twap_id": 2895697, "coin": "DOGE", "sens": -1,
        "taille": 2000.0, "taille_executee": 0.0, "notionnel_execute": 0.0, "minutes": 5, "reduce_only": False,
        "aleatoire": False, "debut_ms": 1795982320424, "statut": "activated", "statut_s": 1795982320,
        "collecte_ms": 1795982331724, "source": "twapHistory", "read_only": True, "real_execution": False}
SPOT = {"ts_ms": 1795971455085, "paire": "@107", "base": "HYPE", "cote": "USDC", "mark": 65.418, "mid": 65.4175,
        "vol24h": 22271559.44, "source": "spotMetaAndAssetCtxs", "read_only": True, "real_execution": False}


def test_les_deux_familles_sont_reconnues_par_le_nom_ou_le_contenu() -> None:
    assert CC.detecter_famille("twap_historique.jsonl") == ("twap", "twapHistory")
    assert CC.sniffer_famille(TWAP) == ("twap", "twapHistory")
    assert CC.sniffer_famille(SPOT) == ("spot_ctx", "spotMetaAndAssetCtxs")


def test_un_twap_valide_passe_date_par_son_statut_et_un_twap_incomplet_va_en_quarantaine() -> None:
    norm, decision, _ = CC.certifier_record(TWAP, famille="twap", source="twapHistory", now_ms=MAINTENANT)
    assert decision == CC.PASS and norm["ts_ms"] == TWAP["statut_s"] * 1000
    assert SC._ts_primaire(norm, "twap") == TWAP["statut_s"] * 1000
    # 9/12/2026 : 570 vraies TWAP (actives, finies, interrompues ; 284 ont exécuté) n'ont AUCUN identifiant à la
    # source : elles passent (l'identité reste unique sans lui, mesuré sur les 31 760) ; un identifiant FAUX, non.
    sans_id, decision, raison = CC.certifier_record({**TWAP, "twap_id": None}, famille="twap", source="twapHistory",
                                                    now_ms=MAINTENANT)
    assert decision == CC.PASS and sans_id["twap_id"] is None, raison
    for defaut in ({"user": None}, {"twap_id": -5}, {"twap_id": "abc"}, {"statut": ""}, {"statut_s": None},
                   {"statut_s": MAINTENANT // 1000 + 86_400}, {"taille": -1.0}, {"coin": ""}):
        assert CC.certifier_record({**TWAP, **defaut}, famille="twap", source="twapHistory",
                                   now_ms=MAINTENANT)[1] == CC.QUARANTAINE, defaut


def test_un_contexte_du_comptant_valide_passe_et_sans_prix_va_en_quarantaine() -> None:
    norm, decision, _ = CC.certifier_record(SPOT, famille="spot_ctx", source="spotMetaAndAssetCtxs",
                                            now_ms=MAINTENANT)
    assert decision == CC.PASS and SC._ts_primaire(norm, "spot_ctx") == SPOT["ts_ms"]
    for defaut in ({"paire": ""}, {"ts_ms": None}, {"mark": None, "mid": None}):
        assert CC.certifier_record({**SPOT, **defaut}, famille="spot_ctx", source="spotMetaAndAssetCtxs",
                                   now_ms=MAINTENANT)[1] == CC.QUARANTAINE, defaut


def test_deux_evenements_differents_n_ont_jamais_la_meme_identite() -> None:
    base = CC.identite(TWAP, "twap")
    assert base[0] == "twap"
    assert CC.identite({**TWAP, "statut": "finished"}, "twap") != base
    assert CC.identite({**TWAP, "taille_executee": 5.0}, "twap") != base
    assert CC.identite({**TWAP, "collecte_ms": 1}, "twap") == base, "relu plus tard : c'est le même événement"
    assert CC.identite(SPOT, "spot_ctx") != CC.identite({**SPOT, "paire": "@142"}, "spot_ctx")


def test_le_scelleur_trouve_les_deux_fichiers_la_ou_ils_vivent(tmp_path: Path) -> None:
    twap = tmp_path / "runtime/research_lab/data/twap/twap_historique.jsonl"
    spot = tmp_path / "runtime/research_lab/data/spot_ctx/spot_ctx_20261129.jsonl"
    for chemin, ligne in ((twap, TWAP), (spot, SPOT)):
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(json.dumps(ligne) + "\n", encoding="utf-8")
    trouves = {chemin.name: famille for chemin, famille, _s in SC.collecter_fichiers(tmp_path, tout=False)}
    assert trouves == {"twap_historique.jsonl": "twap", "spot_ctx_20261129.jsonl": "spot_ctx"}
    assert {c.name for c, _f, _s in SC.collecter_fichiers(tmp_path, tout=True)} >= set(trouves)
