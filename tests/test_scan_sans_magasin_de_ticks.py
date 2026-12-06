"""Le scan « --tout » du scellement ne descend plus dans ``market_ticks`` (5/12/2026).

Florent, photo de l'écran : « Pourquoi il rescanne encore ? ». Mesure du jour : l'étape 1/3 du scellement voit
9 675 000 entrées pour trouver 3 778 fichiers ; l'essentiel est le magasin de ticks natifs des autres bourses
(``runtime/data/market_ticks`` : ~17 000 fichiers par paire et par canal, plus d'un million de shards). Aucun de
ces fichiers n'a jamais été scellé par ce scan (``SOURCES_TRAITEES.json`` ne le nomme nulle part) : le magasin est
vérifié EN PLACE par sa propre étape (``_verifier_magasin_ticks``). Le parcourir ne change rien au résultat et
coûte une dizaine de minutes à chaque passage.
"""
from __future__ import annotations

import gzip
import importlib.util
import json
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]


def _sceller():
    spec = importlib.util.spec_from_file_location("sceller_scan_ticks", RACINE / "tools" / "sceller_coffre_local.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _arbre(racine: Path, n_ticks: int = 300) -> Path:
    data = racine / "runtime" / "data"
    data.mkdir(parents=True)
    ruban = data / "copy_vault_trades_lane.jsonl"
    ruban.write_text(json.dumps({"coin": "BTC", "tid": 1}) + "\n", encoding="utf-8")
    shards = data / "market_ticks" / "bybit_public_ws" / "l2Book" / "BTCUSDT" / "shards"
    shards.mkdir(parents=True)
    for i in range(n_ticks):
        nom = f"ticks.{i}-{i + 1}.{i + 2}.jsonl.gz"
        with gzip.open(shards / nom, "wt", encoding="utf-8") as f:
            f.write('{"topic":"orderbook.50.BTCUSDT","ts":1}\n')
        (shards / (nom + ".manifest.json")).write_text("{}", encoding="utf-8")
    return ruban


def test_le_scan_complet_ne_parcourt_plus_le_magasin_de_ticks(tmp_path: Path) -> None:
    SC = _sceller()
    ruban = _arbre(tmp_path)
    vus: list[dict] = []
    trouves = SC.collecter_fichiers(tmp_path, tout=True, progression_cb=vus.append)
    cles = {SC._cle_fichier(c) for c, _f, _s in trouves}
    assert SC._cle_fichier(ruban) in cles, "le ruban de collecte reste trouvé"
    assert not any("market_ticks" in str(c) for c, _f, _s in trouves)
    entrees = max(v["scan_entrees_vues"] for v in vus)
    assert entrees < 600, f"{entrees} entrées vues : le scan a encore parcouru les 600 fichiers du magasin de ticks"


def test_le_resultat_du_scan_est_le_meme_avec_ou_sans_le_magasin(tmp_path: Path) -> None:
    """Même liste de fichiers à sceller : les ticks n'y entraient déjà jamais (nom inconnu, trop petits à renifler)."""
    SC = _sceller()
    _arbre(tmp_path / "avec")
    _arbre(tmp_path / "sans", n_ticks=0)
    avec = sorted(str(c.relative_to(tmp_path / "avec")) for c, _f, _s in SC.collecter_fichiers(tmp_path / "avec", tout=True))
    sans = sorted(str(c.relative_to(tmp_path / "sans")) for c, _f, _s in SC.collecter_fichiers(tmp_path / "sans", tout=True))
    assert avec == sans


def test_aucune_source_scellee_n_est_jamais_venue_du_magasin_de_ticks() -> None:
    """Sur le coffre RÉEL : si un jour un fichier de ``market_ticks`` est scellé, l'exclusion doit être revue."""
    registre = RACINE / "runtime" / "coffre_certifie" / "SOURCES_TRAITEES.json"
    if not registre.exists():
        pytest.skip("coffre LOCAL absent de ce clone")
    assert "market_ticks" not in registre.read_text(encoding="utf-8")
