"""Le jour où la collecte s'arrête, le labo tient AUSSI le funding et les bougies d'une heure (19/12/2026).

Florent, 19/12/2026 : « J'aimerai qu'à la fin, nous n'ayons plus besoin de collecter, juste de télécharger les données
et de les réparer ». Mesuré le 19/12 à 22:14 : le funding horaire et les bougies 1 h / 4 h / 1 j ne sont tenus que par un
lanceur de la collecte (``run_bounded_collector --name backfill-candles-vaults``, toutes les 4 h, sous le bail
``economic_collection_lease.json``) ; le téléchargement du labo demande ``--sans-funding`` et le 5 min seul. Collecte
arrêtée = bail expiré : le labo prend alors le funding et le 1 h lui-même. Bail valide : rien ne change (pas de double
charge sur l'API). Seule l'échéance du bail est lue.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import telecharger_donnees as TD  # noqa: E402

MAINTENANT_MS = 1_797_714_000_000


def _bail(root: Path, expire_ms: int) -> None:
    p = root / TD.BAIL_COLLECTE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"expires_at_ms": expire_ms, "purpose": "economic_evidence_collection"}), encoding="utf-8")


def test_collecte_en_marche_le_labo_ne_double_pas_le_funding(tmp_path):
    _bail(tmp_path, MAINTENANT_MS + 60_000)
    assert TD.collecte_en_direct(tmp_path, maintenant_ms=MAINTENANT_MS) is True
    commande = TD.commande_des_bougies(tmp_path, maintenant_ms=MAINTENANT_MS)
    assert commande[commande.index("--intervalles") + 1] == "5m" and "--sans-funding" in commande


def test_collecte_arretee_le_labo_prend_le_funding_et_l_heure(tmp_path):
    _bail(tmp_path, MAINTENANT_MS - 1)
    assert TD.collecte_en_direct(tmp_path, maintenant_ms=MAINTENANT_MS) is False
    commande = TD.commande_des_bougies(tmp_path, maintenant_ms=MAINTENANT_MS)
    assert "--sans-funding" not in commande
    assert set(commande[commande.index("--intervalles") + 1].split(",")) == {"5m", "1h"}
    assert float(commande[commande.index("--budget-funding-s") + 1]) > 0
    assert commande[3].endswith("backfill_candles_vaults.py")


def test_sans_bail_ou_bail_illisible_le_labo_ne_compte_pas_sur_la_collecte(tmp_path):
    assert TD.collecte_en_direct(tmp_path, maintenant_ms=MAINTENANT_MS) is False
    p = tmp_path / TD.BAIL_COLLECTE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{pas du json", encoding="utf-8")
    assert TD.collecte_en_direct(tmp_path, maintenant_ms=MAINTENANT_MS) is False
    assert "--sans-funding" not in TD.commande_des_bougies(tmp_path, maintenant_ms=MAINTENANT_MS)
