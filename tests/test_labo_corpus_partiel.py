"""Le corpus PARTIEL (19/12/2026) : explorer les jours déjà préparés sans attendre la fin de la préparation.

Florent : « C'est extrêmement lent, on ne peut pas se permettre d'attendre plusieurs journées avant que le labo
démarre ». Ce qui est vérifié ici : le corpus partiel reprend EXACTEMENT les N premières tranches (mêmes noms, mêmes
octets, par liens, sans copie), passe les contrôles de la phase 2, n'est jamais publié s'il est faux, et la
préparation n'est jamais touchée.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

from hl_observer.backtesting.copy_vault_labo_deux_phases import preparer_tranche  # noqa: E402

_MODULE = os.environ.get("PARTIEL_MODULE")
if _MODULE:   # pour éprouver une copie de travail (mutations) sans toucher à tools/
    _spec = importlib.util.spec_from_file_location("labo_corpus_partiel", _MODULE)
    partiel = importlib.util.module_from_spec(_spec)
    sys.modules["labo_corpus_partiel"] = partiel
    _spec.loader.exec_module(partiel)
else:
    import labo_corpus_partiel as partiel  # noqa: E402

import labo_autonome  # noqa: E402

BORNES = [(0, 999), (1_000, 1_999), (2_000, 2_999), (3_000, 3_999)]


def _nom(rang: int) -> str:
    debut, fin = BORNES[rang - 1]
    return f"t{rang:03d}_{debut}_{fin}"


def _preparation(racine: Path, *, pretes: int = 3) -> Path:
    dossier = racine / "runtime" / "labo_deux_phases_20261215_200026"
    (dossier / "phase1").mkdir(parents=True)
    (dossier / "plan_tranches.json").write_text(json.dumps({
        "schema": "hypersmart.plan_tranches_telechargements.v1", "source": "TELECHARGEMENTS", "depuis_utc": "1970-01-01",
        "jours": ["1970-01-01"], "heures_par_tranche": 2, "tranches": [list(b) for b in BORNES],
        "couverture": {"continue": True, "raison": None, "tranches_illisibles": [], "trous": [], "recouvrements": [],
                       "premier_ms": 0, "dernier_ms": 3_999, "etendue_ms": 4_000},
        "paper_read_only": True, "real_execution": False}), encoding="utf-8")
    (dossier / "DEMANDE.json").write_text(json.dumps({"depuis_utc": "1970-01-01", "cree_a": "x"}), encoding="utf-8")
    for rang in range(1, pretes + 1):
        debut, fin = BORNES[rang - 1]
        preparer_tranche(
            metaordres=[{"coin": "BTC", "signal_ts_ms": debut + 10, "metaorder_id": f"m{rang}", "side": "long"}],
            carnets={"BTC": [{"ts_ms": debut + 10, "bid": 100.0, "ask": 100.1, "bid_sz": 1.0, "ask_sz": 1.0}]},
            sortie=dossier / "phase1" / _nom(rang), identite=_nom(rang), tranche=(debut, fin))
    return dossier


def _photo(dossier: Path) -> dict[str, tuple[int, bytes]]:
    """Chaque fichier du dossier : sa taille et ses octets (pour prouver que la préparation n'a pas bougé)."""
    return {str(p.relative_to(dossier)): (p.stat().st_size, p.read_bytes()) for p in sorted(dossier.rglob("*")) if p.is_file()}


def _corpus_publies(racine: Path) -> list[Path]:
    return sorted(p for p in (racine / "runtime").iterdir() if p.name.startswith("labo_deux_phases_")
                  and p.name != "labo_deux_phases_20261215_200026")


def test_le_corpus_partiel_reprend_les_n_premieres_tranches_par_liens_sans_copie(tmp_path: Path) -> None:
    preparation = _preparation(tmp_path)
    avant = _photo(preparation)
    dossier = partiel.creer_corpus_partiel(tmp_path, preparation, 2, horloge=lambda: 1_797_700_000.0)
    assert dossier.parent == tmp_path / "runtime" and dossier.name.startswith("labo_deux_phases_")
    assert sorted(p.name for p in (dossier / "phase1").iterdir()) == [_nom(1), _nom(2)]
    for rang in (1, 2):
        for fichier in (preparation / "phase1" / _nom(rang)).iterdir():
            assert os.path.samefile(fichier, dossier / "phase1" / _nom(rang) / fichier.name), "un lien, jamais une copie"
    plan = json.loads((dossier / "plan_tranches.json").read_text(encoding="utf-8"))
    assert plan["tranches"] == [[0, 999], [1_000, 1_999]]
    assert plan["couverture"]["premier_ms"] == 0 and plan["couverture"]["dernier_ms"] == 1_999
    assert plan["couverture"]["etendue_ms"] == 2_000
    assert plan["corpus_partiel"]["de"] == str(preparation) and plan["corpus_partiel"]["sur"] == 4
    assert plan["paper_read_only"] is True and plan["real_execution"] is False
    demande = json.loads((dossier / "DEMANDE.json").read_text(encoding="utf-8"))
    assert demande["depuis_utc"] == "1970-01-01" and demande["corpus_partiel_de"] == str(preparation)
    assert _photo(preparation) == avant, "la préparation n'est ni déplacée, ni modifiée, ni effacée"
    assert not [p for p in (tmp_path / "runtime").iterdir() if p.name.startswith(partiel.EN_COURS)], "aucun chantier laissé"


def test_le_corpus_partiel_passe_les_controles_de_la_phase_2_et_le_pilote_le_trouve(tmp_path: Path) -> None:
    preparation = _preparation(tmp_path)
    dossier = partiel.creer_corpus_partiel(tmp_path, preparation, 3, horloge=lambda: 1_797_700_000.0)
    assert partiel.verifier_comme_la_phase_2(tmp_path, dossier) == 3
    trouve = labo_autonome.trouver_le_corpus(tmp_path)
    assert trouve is not None and trouve[0] == dossier / "phase1", "la préparation incomplète n'est pas un corpus"


def test_une_tranche_pas_encore_preparee_refuse_tout_le_corpus(tmp_path: Path) -> None:
    preparation = _preparation(tmp_path, pretes=3)
    avant = _photo(preparation)
    with pytest.raises(partiel.CorpusPartielRefuse, match="pas encore"):
        partiel.creer_corpus_partiel(tmp_path, preparation, 4, horloge=lambda: 1_797_700_000.0)
    assert _corpus_publies(tmp_path) == [] and _photo(preparation) == avant
    assert not [p for p in (tmp_path / "runtime").iterdir() if p.name.startswith(partiel.EN_COURS)]


def test_un_ruban_modifie_n_est_jamais_publie(tmp_path: Path) -> None:
    preparation = _preparation(tmp_path)
    with (preparation / "phase1" / _nom(2) / "metaordres.jsonl").open("a", encoding="utf-8") as flux:
        flux.write('{"altere": true}\n')
    avant = _photo(preparation)
    with pytest.raises(partiel.CorpusPartielRefuse):
        partiel.creer_corpus_partiel(tmp_path, preparation, 2, horloge=lambda: 1_797_700_000.0)
    assert _corpus_publies(tmp_path) == [] and _photo(preparation) == avant, "le chantier retiré, la préparation intacte"


def test_une_tranche_sans_carnets_n_entre_jamais_dans_un_corpus_du_moteur(tmp_path: Path) -> None:
    preparation = _preparation(tmp_path)
    (preparation / "phase1" / _nom(1) / "SANS_CARNETS.json").write_text("{}", encoding="utf-8")
    with pytest.raises(partiel.CorpusPartielRefuse, match="sans carnets"):
        partiel.creer_corpus_partiel(tmp_path, preparation, 2, horloge=lambda: 1_797_700_000.0)
    assert _corpus_publies(tmp_path) == []


def test_un_corpus_deja_publie_sous_ce_nom_n_est_jamais_ecrase(tmp_path: Path) -> None:
    preparation = _preparation(tmp_path)
    premier = partiel.creer_corpus_partiel(tmp_path, preparation, 1, horloge=lambda: 1_797_700_000.0)
    avant = _photo(premier)
    with pytest.raises(partiel.CorpusPartielRefuse, match="jamais écrasé"):
        partiel.creer_corpus_partiel(tmp_path, preparation, 2, horloge=lambda: 1_797_700_000.0)
    assert _photo(premier) == avant


def test_un_nombre_hors_du_plan_est_refuse(tmp_path: Path) -> None:
    preparation = _preparation(tmp_path)
    for n in (0, 5):
        with pytest.raises(partiel.CorpusPartielRefuse):
            partiel.creer_corpus_partiel(tmp_path, preparation, n, horloge=lambda: 1_797_700_000.0)
    assert _corpus_publies(tmp_path) == []


def test_un_plan_avec_un_trou_ne_donne_pas_de_corpus_partiel(tmp_path: Path) -> None:
    preparation = _preparation(tmp_path)
    plan = json.loads((preparation / "plan_tranches.json").read_text(encoding="utf-8"))
    plan["couverture"]["trous"] = [[4_000, 4_999]]
    (preparation / "plan_tranches.json").write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(partiel.CorpusPartielRefuse, match="continu"):
        partiel.creer_corpus_partiel(tmp_path, preparation, 2, horloge=lambda: 1_797_700_000.0)
    assert _corpus_publies(tmp_path) == []


def test_les_tranches_pretes_se_comptent_de_suite_depuis_la_premiere(tmp_path: Path) -> None:
    preparation = _preparation(tmp_path, pretes=3)
    assert partiel.tranches_pretes(preparation) == 3
    (preparation / "phase1" / _nom(2) / "MANIFESTE.json").rename(preparation / "phase1" / _nom(2) / "MANIFESTE.json.x")
    assert partiel.tranches_pretes(preparation) == 1, "un trou arrête le compte"


def test_la_commande_publie_les_jours_entiers_et_le_dit(tmp_path: Path, capsys) -> None:
    preparation = _preparation(tmp_path, pretes=3)
    plan = json.loads((preparation / "plan_tranches.json").read_text(encoding="utf-8"))
    plan["heures_par_tranche"] = 12                          # deux tranches par jour : 3 prêtes -> 2 (un jour entier)
    (preparation / "plan_tranches.json").write_text(json.dumps(plan), encoding="utf-8")
    assert partiel.main([str(tmp_path), "--preparation", str(preparation)]) == 0
    sortie = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert sortie["tranches"] == 2 and Path(sortie["dossier"]).is_dir()
    assert partiel.main([str(tmp_path), "--preparation", str(preparation), "--tranches", "9"]) == 2
    assert "[REFUS]" in capsys.readouterr().out
