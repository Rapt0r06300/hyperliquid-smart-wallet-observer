"""Un dossier de rejeu = UNE campagne du moteur, meme quand le coffre se remplit a cote (2/12/2026).

LE DEFAUT MESURE. Le 2/12/2026, pendant que le certificateur remplissait le coffre, deux lots du moteur ont ete lances
sur le MEME corpus, dans le MEME dossier de rejeu, a 12:43 puis 13:04. Le manifeste de provenance, reecrit a chaque
lot, prenait l'empreinte de l'index du coffre A L'INSTANT : elle avait change entre les deux. L'empreinte de selection
aussi, donc le dossier de campagne : le second lot a ouvert une campagne neuve, repris la sequence au numero 1 et
refait les memes essais (51 configurations communes sur 51, resultats identiques au centime et au trade pres).
Vingt minutes perdues par lot, des essais comptes deux fois, et un juge qui ne voyait que le dernier morceau.

CE QUI EST EXIGE ICI.
  * Un dossier de rejeu garde l'index du coffre releve a SON premier manifeste pour ce corpus : la meme preparation
    redonne la meme empreinte, quoi que devienne le coffre ensuite.
  * Un corpus re-prepare (inventaire different) est une autre experience : l'index du moment est releve, l'ancien
    releve reste ecrit.
  * Le manifeste de la racine (sans dossier de rejeu) se comporte comme avant.
  * Deux selections d'ordres differentes ne se rangent jamais dans la meme campagne : le moteur continuerait la meme
    sequence de parametres sur d'autres signaux, sans que rien ne le dise.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

from hl_observer.backtesting import copy_vault_labo_identite as identite
from hl_observer.backtesting.copy_vault_labo_deux_phases import (
    manifeste_de_provenance_locale,
    preparer_tranche,
)

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("outil_labo_deux_phases_identite", RACINE / "tools" / "labo_deux_phases.py")
outil = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(outil)


def _corpus(racine: Path, *, notionnel: str = "40") -> Path:
    corpus = racine / "runtime" / "rejeu" / "phase1"
    preparer_tranche(
        metaordres=[{"coin": "BTC", "signal_ts_ms": 1_000, "side": "long", "notional_usd": notionnel}],
        carnets={"BTC": [{"ts_ms": 1_000, "bid": 100.0, "ask": 100.1, "bid_sz": 1.0, "ask_sz": 1.0}]},
        sortie=corpus / "t001_0_2499", identite="t001_0_2499", tranche=(0, 2_499))
    return corpus


def _index(racine: Path, contenu: str) -> None:
    chemin = racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(contenu, encoding="utf-8")


def _releves(espace: Path) -> list[dict]:
    return [json.loads(x) for x in (espace / identite.RELEVES).read_text(encoding="utf-8").splitlines() if x.strip()]


def test_un_dossier_de_rejeu_garde_son_empreinte_quand_l_index_du_coffre_change(tmp_path: Path) -> None:
    corpus, espace = _corpus(tmp_path), tmp_path / "runtime" / "rejeu"
    _index(tmp_path, '{"shards": [1]}')
    premier = manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=espace / "SAFE_INPUT_MANIFEST.json")
    _index(tmp_path, '{"shards": [1, 2]}')                              # le certificateur a scelle un jour de plus
    second = manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=espace / "SAFE_INPUT_MANIFEST.json")
    assert second["selection_digest"] == premier["selection_digest"], "meme corpus, meme dossier : meme campagne"
    assert second["source_index_sha256"] == premier["source_index_sha256"]
    assert premier["source_index_sha256"][:12] in second["provenance_note"]
    releves = _releves(espace)
    assert len(releves) == 1 and releves[0]["source_index_sha256"] == premier["source_index_sha256"]
    assert releves[0]["source_asset_inventory_sha256"] == premier["source_asset_inventory_sha256"]


def test_un_corpus_re_prepare_releve_l_index_du_moment_et_garde_l_ancien_releve(tmp_path: Path) -> None:
    corpus, espace = _corpus(tmp_path), tmp_path / "runtime" / "rejeu"
    _index(tmp_path, '{"shards": [1]}')
    premier = manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=espace / "SAFE_INPUT_MANIFEST.json")
    _index(tmp_path, '{"shards": [1, 2]}')
    _corpus(tmp_path, notionnel="55")                                   # une AUTRE preparation : une autre experience
    second = manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=espace / "SAFE_INPUT_MANIFEST.json")
    assert second["source_index_sha256"] != premier["source_index_sha256"]
    assert second["selection_digest"] != premier["selection_digest"]
    releves = _releves(espace)
    assert [r["source_index_sha256"] for r in releves] == [premier["source_index_sha256"], second["source_index_sha256"]]
    _index(tmp_path, '{"shards": [1, 2, 3]}')
    troisieme = manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=espace / "SAFE_INPUT_MANIFEST.json")
    assert troisieme["selection_digest"] == second["selection_digest"] and len(_releves(espace)) == 2


def test_le_manifeste_de_la_racine_suit_l_index_comme_avant(tmp_path: Path) -> None:
    corpus = _corpus(tmp_path)
    _index(tmp_path, '{"shards": [1]}')
    premier = manifeste_de_provenance_locale(tmp_path, corpus=corpus)
    _index(tmp_path, '{"shards": [1, 2]}')
    second = manifeste_de_provenance_locale(tmp_path, corpus=corpus)
    assert second["source_index_sha256"] != premier["source_index_sha256"]
    assert not (tmp_path / identite.RELEVES).exists(), "aucun releve hors d'un dossier de rejeu"


def test_chaque_dossier_de_rejeu_a_son_propre_releve(tmp_path: Path) -> None:
    corpus = _corpus(tmp_path)
    _index(tmp_path, '{"shards": [1]}')
    a = manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=tmp_path / "A" / "SAFE_INPUT_MANIFEST.json")
    _index(tmp_path, '{"shards": [1, 2]}')
    b = manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=tmp_path / "B" / "SAFE_INPUT_MANIFEST.json")
    assert a["selection_digest"] != b["selection_digest"]
    assert manifeste_de_provenance_locale(
        tmp_path, corpus=corpus, sortie=tmp_path / "A" / "SAFE_INPUT_MANIFEST.json")["selection_digest"] == a["selection_digest"]


def test_un_releve_illisible_bloque_un_nouveau_manifeste(tmp_path: Path) -> None:
    corpus, espace = _corpus(tmp_path), tmp_path / "runtime" / "rejeu"
    _index(tmp_path, '{"shards": [1]}')
    espace.mkdir(parents=True, exist_ok=True)
    (espace / identite.RELEVES).write_text("{illisible\n", encoding="utf-8")
    with pytest.raises(identite.IdentiteRejeuInvalide, match="RELEVE_INDEX_NON_PERSISTE_OU_ILLISIBLE"):
        manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=espace / "SAFE_INPUT_MANIFEST.json")
    assert (espace / identite.RELEVES).read_text(encoding="utf-8") == "{illisible\n"
    assert not (espace / "SAFE_INPUT_MANIFEST.json").exists()


# ------------------------------------------------------------------ une campagne = une selection d'ordres
def test_une_campagne_garde_la_selection_de_ses_premiers_essais(tmp_path: Path) -> None:
    campagne = tmp_path / "campagne"
    trois_mille = {"min_notionnel_leader_usd": 3000.0, "max_leaders": None}
    assert identite.selection_en_conflit(campagne, trois_mille) is None
    ecrit = json.loads((campagne / identite.SELECTION).read_text(encoding="utf-8"))
    assert ecrit["selection"] == trois_mille
    assert identite.selection_en_conflit(campagne, dict(trois_mille)) is None, "la meme selection continue sa campagne"
    (campagne / "ATTEMPTS.jsonl").write_text('{"sequence_index": 1}\n', encoding="utf-8")
    motif = identite.selection_en_conflit(campagne, {"min_notionnel_leader_usd": 10000.0, "max_leaders": None})
    assert motif is not None and "3000" in motif and "10000" in motif
    assert json.loads((campagne / identite.SELECTION).read_text(encoding="utf-8"))["selection"] == trois_mille


def test_une_campagne_vide_et_sans_reservation_active_peut_changer_de_selection(
    tmp_path: Path, monkeypatch
) -> None:
    """Tant qu'aucune tentative n'est ecrite, il n'y a aucune experience avec laquelle se melanger."""
    campagne = tmp_path / "campagne"
    assert identite.selection_en_conflit(campagne, {"min_notionnel_leader_usd": 3000.0, "max_leaders": None}) is None
    dix_mille = {"min_notionnel_leader_usd": 10000.0, "max_leaders": None}
    monkeypatch.setattr(identite, "_processus_actif", lambda _pid: False)
    assert identite.selection_en_conflit(campagne, dix_mille) is None
    assert json.loads((campagne / identite.SELECTION).read_text(encoding="utf-8"))["selection"] == dix_mille


def test_une_selection_reservee_par_un_processus_actif_ne_peut_pas_changer(tmp_path: Path) -> None:
    campagne = tmp_path / "campagne"
    trois_mille = {"min_notionnel_leader_usd": 3000.0, "max_leaders": None}
    assert identite.selection_en_conflit(campagne, trois_mille) is None

    motif = identite.selection_en_conflit(
        campagne, {"min_notionnel_leader_usd": 10000.0, "max_leaders": None}
    )

    assert motif is not None and "SELECTION_EN_COURS" in motif
    assert json.loads((campagne / identite.SELECTION).read_text(encoding="utf-8"))["selection"] == trois_mille


def test_sonde_de_processus_actif_est_non_destructive() -> None:
    assert identite._processus_actif(os.getpid()) is True


def test_selection_absente_avec_des_tentatives_refuse_de_creer_une_nouvelle_population(tmp_path: Path) -> None:
    campagne = tmp_path / "campagne"
    campagne.mkdir()
    (campagne / "TRIALS.jsonl").write_text('{"sequence_index": 1}\n', encoding="utf-8")

    motif = identite.selection_en_conflit(
        campagne, {"min_notionnel_leader_usd": 10000.0, "max_leaders": None}
    )

    assert motif == "SELECTION_ORIGINALE_ABSENTE_AVEC_TENTATIVES"
    assert not (campagne / identite.SELECTION).exists()


def test_selection_illisible_avec_tentatives_refuse_sans_ecraser_la_preuve(
    tmp_path: Path, monkeypatch
) -> None:
    campagne = tmp_path / "campagne"
    campagne.mkdir()
    selection = campagne / identite.SELECTION
    selection.write_text("{illisible", encoding="utf-8")
    (campagne / "ATTEMPTS.jsonl").write_text('{"sequence_index": 1}\n', encoding="utf-8")
    read_text = Path.read_text

    def lecture(*args, **kwargs):
        if args[0] == selection:
            raise PermissionError("selection inaccessible")
        return read_text(*args, **kwargs)

    monkeypatch.setattr(Path, "read_text", lecture)
    motif = identite.selection_en_conflit(
        campagne, {"min_notionnel_leader_usd": 10000.0, "max_leaders": None}
    )

    assert motif == "SELECTION_ORIGINALE_ILLISIBLE"
    assert selection.read_bytes() == b"{illisible"


def test_echec_de_sauvegarde_de_selection_est_un_refus(tmp_path: Path, monkeypatch) -> None:
    campagne = tmp_path / "campagne"
    selection = campagne / identite.SELECTION
    remplacer = identite.os.replace

    def ecriture(source, destination):
        if Path(destination) == selection:
            raise PermissionError("ecriture interdite")
        return remplacer(source, destination)

    monkeypatch.setattr(identite.os, "replace", ecriture)
    motif = identite.selection_en_conflit(
        campagne, {"min_notionnel_leader_usd": 3000.0, "max_leaders": None}
    )

    assert motif is not None and "SELECTION_ECRITURE_REFUSEE" in motif
    assert not selection.exists()


def test_impossibilite_de_verifier_les_journaux_est_un_refus(tmp_path: Path, monkeypatch) -> None:
    campagne = tmp_path / "campagne"
    selection = campagne / identite.SELECTION
    selection.parent.mkdir()
    selection.write_text(
        json.dumps({"schema": identite.SCHEMA_SELECTION, "selection": {
            "min_notionnel_leader_usd": 3000.0, "max_leaders": None
        }}),
        encoding="utf-8",
    )
    journal = campagne / "TRIALS.jsonl"
    journal.write_text("", encoding="utf-8")
    stat = Path.stat

    def statut(*args, **kwargs):
        if args[0] == journal:
            raise PermissionError("journal inaccessible")
        return stat(*args, **kwargs)

    monkeypatch.setattr(Path, "stat", statut)
    motif = identite.selection_en_conflit(
        campagne, {"min_notionnel_leader_usd": 10000.0, "max_leaders": None}
    )

    assert motif is not None and "TENTATIVES_ILLISIBLES" in motif


def test_verrou_occupe_refuse_la_selection(tmp_path: Path, monkeypatch) -> None:
    class VerrouOccupe:
        def __init__(self, _path):
            pass

        def __enter__(self):
            raise identite.WriterBusy("writer busy")

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr(identite, "SingleWriterFileLock", VerrouOccupe)
    motif = identite.selection_en_conflit(
        tmp_path / "campagne", {"min_notionnel_leader_usd": 3000.0, "max_leaders": None}
    )

    assert motif is not None and "SELECTION_VERROU_OCCUPE" in motif


def test_la_phase_2_refuse_de_ranger_une_autre_selection_dans_la_meme_campagne(tmp_path: Path, capsys, monkeypatch) -> None:
    corpus = _corpus(tmp_path)
    _index(tmp_path, '{"shards": [1]}')
    lances: list = []

    def faux_moteur(espace, _corpus, **options):
        lances.append(Path(espace).name)
        journal = options["journal_des_essais"]
        journal.parent.mkdir(parents=True, exist_ok=True)
        with journal.open("a", encoding="utf-8") as flux:
            flux.write('{"sequence_index": 1}\n')
        return {"status": "MORE_DATA", "candidates_tested": 1}

    monkeypatch.setattr(outil, "phase_2", faux_moteur)
    base = [str(tmp_path), "--phase", "2", "--sortie", str(corpus)]
    assert outil.main([*base, "--espace", str(tmp_path / "A"), "--min-notionnel", "3000"]) == 0
    assert outil.main([*base, "--espace", str(tmp_path / "A"), "--min-notionnel", "3000"]) == 0, "le meme rejeu continue"
    capsys.readouterr()
    code = outil.main([*base, "--espace", str(tmp_path / "B"), "--min-notionnel", "10000"])
    affiche = capsys.readouterr().out
    assert code == 2 and lances == ["A", "A"], "le moteur n'est pas lance : il continuerait la sequence sur d'autres signaux"
    assert "[REFUS]" in affiche and "3000" in affiche and "10000" in affiche


def test_la_phase_2_refuse_si_les_essais_perdent_leur_selection(tmp_path: Path, capsys, monkeypatch) -> None:
    corpus = _corpus(tmp_path)
    _index(tmp_path, '{"shards": [1]}')
    lances: list[str] = []

    def faux_moteur(espace, _corpus, **options):
        lances.append(Path(espace).name)
        journal = options["journal_des_essais"]
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text('{"sequence_index": 1}\n', encoding="utf-8")
        return {"status": "MORE_DATA", "candidates_tested": 1}

    monkeypatch.setattr(outil, "phase_2", faux_moteur)
    base = [str(tmp_path), "--phase", "2", "--sortie", str(corpus)]
    assert outil.main([*base, "--espace", str(tmp_path / "A"), "--min-notionnel", "3000"]) == 0
    capsys.readouterr()

    digest = json.loads(
        (tmp_path / "A" / "SAFE_INPUT_MANIFEST.json").read_text(encoding="utf-8")
    )["selection_digest"]
    selection_file = (
        tmp_path / "runtime" / "codex_research" / "copy_vault_continuous_lab"
        / digest / identite.SELECTION
    )
    selection_file.unlink()
    code = outil.main([*base, "--espace", str(tmp_path / "A"), "--min-notionnel", "10000"])
    affiche = capsys.readouterr().out

    assert code == 2 and lances == ["A"]
    assert "SELECTION_ORIGINALE_ABSENTE_AVEC_TENTATIVES" in affiche and not selection_file.exists()
