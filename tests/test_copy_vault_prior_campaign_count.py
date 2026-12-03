"""Compter les tentatives d'une AUTRE campagne sans la charger en memoire.

DEFAUT MESURE LE 2/12/2026. Avant son premier essai, le moteur compte les essais deja faits ailleurs (correction des
essais multiples). Pour cela ``_prior_copy_vault_trial_count`` chargeait en entier ``TRIALS.jsonl`` et
``ATTEMPTS.jsonl`` de chaque autre campagne. Celle du 12/11 pese 1,33 Go sur disque (133 806 essais) : 5,2 Go en
memoire (facteur 3,9 mesure sur la campagne du 22/11), a CHAQUE lancement et quelle que soit la taille du corpus.
C'etait la vraie origine de « il faut 8 Go libres » : le moteur n'a jamais pu demarrer a cote des collecteurs.

LE CORRECTIF NE RETIRE AUCUN CONTROLE. Les lignes sont validees une a une par le MEME code (les deux chargeurs
deviennent des iterateurs), les chaines de recus par les MEMES fonctions, le recoupement et le point de reprise par
``_checkpoint_resume_state`` : seules les lignes ne sont plus gardees. Puis le compte valide est mis en cache, et
revalide des qu'un seul octet d'un recu change.

Ce qui est verifie ici : meme compte que l'ancien chemin (campagnes fabriquees et, quand elles sont la, campagnes
reelles) ; meme refus sur chaque corruption ; le compte n'appelle plus les chargeurs complets ; le cache ne sert que
des recus identiques octet pour octet.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from hl_observer.backtesting import copy_vault_local_lab as LL
from hl_observer.backtesting import copy_vault_prior_campaign_count as compte
from hl_observer.backtesting.copy_vault_local_lab import parameter_hash

DIGEST = "a" * 64
H = {"source_catalog_sha256": "1" * 64, "source_asset_inventory_sha256": "2" * 64, "engine_source_sha256": "3" * 64,
     "campaign_config_sha256": "4" * 64}
RACINE = Path(__file__).resolve().parents[1]


def _ancien(dossier: Path) -> int:
    """LA REFERENCE : le corps de ``_prior_copy_vault_trial_count`` tel qu'il etait avant le 2/12/2026."""
    digest = LL._digest_de_campagne(dossier.name)
    rows = LL._load_campaign_trials(dossier / "TRIALS.jsonl", digest)
    attempts = LL._load_campaign_attempts(dossier / "ATTEMPTS.jsonl", digest)
    checkpoint = None
    if (dossier / "CHECKPOINT.json").is_file():
        checkpoint = json.loads((dossier / "CHECKPOINT.json").read_text(encoding="utf-8"))
        if not isinstance(checkpoint, dict):
            raise ValueError("prior Copy-Vault checkpoint is invalid")
    source_row = (attempts or rows or [{}])[0]
    cle = lambda nom: str((checkpoint or {}).get(nom) or source_row.get(nom) or "")  # noqa: E731
    return LL._checkpoint_resume_state(
        checkpoint, rows, attempts=attempts, selection_digest=dossier.name,
        source_catalog_sha256=cle("source_catalog_sha256"),
        source_asset_inventory_sha256=cle("source_asset_inventory_sha256"),
        engine_source_sha256=cle("engine_source_sha256"), campaign_config_sha256=cle("campaign_config_sha256"),
    )["campaign_attempts"]


def _ecrire(chemin: Path, lignes: list[dict]) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with open(chemin, "w", encoding="utf-8", newline="") as flux:
        flux.writelines(json.dumps(ligne) + "\n" for ligne in lignes)


def _campagne_v2(dossier: Path, essais: int, *, tentatives: int | None = None,
                 digest: str = DIGEST) -> tuple[list[dict], list[dict]]:
    """Une campagne v2 VALIDE : des tentatives chainees, et un essai chaine pour les ``essais`` premieres."""
    tentatives = essais if tentatives is None else tentatives
    lignes_t, precedent = [], LL._TRIAL_CHAIN_GENESIS
    for n in range(1, tentatives + 1):
        parametres = {"stop_loss_bps": 10 * n}
        ligne = {"schema": "hypersmart.copy_vault_local_attempt.v1", "selection_digest": digest, "sequence_index": n,
                 "trial_number": n, "parameter_signature": parameter_hash(parametres), "parameters": parametres,
                 "paper_read_only": True, "real_execution": False, **H, "proposal_method": "HALTON_RADICAL_INVERSE_V1",
                 "proposal_seed": 0, "temporal_windows": {}, "previous_attempt_receipt_sha256": precedent}
        ligne["attempt_receipt_sha256"] = precedent = LL._canonical_json_sha256(ligne)
        lignes_t.append(ligne)
    lignes_e, precedent = [], LL._TRIAL_CHAIN_GENESIS
    for tentative in lignes_t[:essais]:
        ligne = {"schema": "hypersmart.copy_vault_local_trial.v2", "selection_digest": digest,
                 **{k: tentative[k] for k in ("sequence_index", "trial_number", "parameter_signature", "parameters",
                                              "paper_read_only", "real_execution", "proposal_method", "proposal_seed",
                                              "temporal_windows", "attempt_receipt_sha256")},
                 **H, "previous_trial_receipt_sha256": precedent}
        ligne["trial_receipt_sha256"] = precedent = LL._canonical_json_sha256(LL._trial_receipt_payload(ligne))
        lignes_e.append(ligne)
    _ecrire(dossier / "TRIALS.jsonl", lignes_e)
    _ecrire(dossier / "ATTEMPTS.jsonl", lignes_t)
    return lignes_e, lignes_t


def _campagne_v1(dossier: Path, essais: int) -> None:
    _ecrire(dossier / "TRIALS.jsonl", [
        {"schema": "hypersmart.copy_vault_local_trial.v1", "selection_digest": DIGEST, "sequence_index": n,
         "trial_number": n, "parameter_signature": parameter_hash({"stop_loss_bps": 10 * n}),
         "parameters": {"stop_loss_bps": 10 * n}, "paper_read_only": True, "real_execution": False}
        for n in range(1, essais + 1)])


# ------------------------------------------------------------------------------------ le meme compte

def test_le_compte_en_flux_est_celui_de_l_ancien_chemin(tmp_path: Path) -> None:
    _campagne_v1(tmp_path / DIGEST, 7)
    _campagne_v2(tmp_path / "v2" / DIGEST, 5)
    _campagne_v2(tmp_path / "inacheve" / DIGEST, 3, tentatives=6)          # trois tentatives sans essai : elles comptent
    (tmp_path / "vide" / DIGEST).mkdir(parents=True)
    for dossier, attendu in ((tmp_path / DIGEST, 7), (tmp_path / "v2" / DIGEST, 5), (tmp_path / "inacheve" / DIGEST, 6),
                             (tmp_path / "vide" / DIGEST, 0)):
        assert compte.tentatives_en_flux(dossier) == _ancien(dossier) == attendu, dossier


@pytest.mark.parametrize("nom", ["c7d71dd718d2f1ce520a39d25bebd7fca2bcc1fad599e882bad0ada56f5aa515",
                                 "297901767ceed2c6e3208396d90ad8f31d773fd33072f2a8672fc3259cd73848",
                                 "add32cbe7e784ce6cf3c0b9e78d49f2c0e3dd83ec8fd8081466041aa7403262b"])
def test_sur_les_campagnes_reelles_le_compte_est_identique(nom: str) -> None:
    """La preuve sur de VRAIS recus (12 610, 2 062 et 384 essais), quand ils sont sur cette machine."""
    dossier = RACINE / "runtime" / "codex_research" / "copy_vault_continuous_lab" / nom
    if not (dossier / "TRIALS.jsonl").is_file():
        pytest.skip("campagne absente de cette machine")
    assert compte.tentatives_en_flux(dossier) == _ancien(dossier) > 0


# ------------------------------------------------------------------------------------ les memes refus

def _corrompre(dossier: Path, quoi: str) -> None:
    essais, tentatives = _campagne_v2(dossier, 4)
    if quoi == "recu_d_essai_falsifie":
        essais[2]["trial_receipt_sha256"] = "f" * 64
    elif quoi == "essai_modifie_apres_coup":
        essais[1]["temporal_windows"] = {"train": [1, 2]}
    elif quoi == "essai_sans_tentative":
        tentatives = tentatives[:3]
    elif quoi == "tentative_falsifiee":
        tentatives[1]["trial_number"] = 99
    elif quoi == "sequence_en_double":
        essais[3]["sequence_index"] = essais[2]["sequence_index"]
    elif quoi == "autre_selection":
        essais[0]["selection_digest"] = "b" * 64
    elif quoi == "ligne_illisible":
        _ecrire(dossier / "ATTEMPTS.jsonl", tentatives)
        (dossier / "TRIALS.jsonl").write_text("{pas du json}\n", encoding="utf-8")
        return
    elif quoi == "point_de_reprise_en_avance":
        (dossier / "CHECKPOINT.json").write_text(json.dumps({
            "schema": "hypersmart.copy_vault_search_checkpoint.v1", "selection_digest": dossier.name,
            "campaign_trials": 9}), encoding="utf-8")
    elif quoi == "point_de_reprise_illisible":
        (dossier / "CHECKPOINT.json").write_text("[1, 2]", encoding="utf-8")
    _ecrire(dossier / "TRIALS.jsonl", essais)
    _ecrire(dossier / "ATTEMPTS.jsonl", tentatives)


@pytest.mark.parametrize("quoi", ["recu_d_essai_falsifie", "essai_modifie_apres_coup", "essai_sans_tentative",
                                  "tentative_falsifiee", "sequence_en_double", "autre_selection", "ligne_illisible",
                                  "point_de_reprise_en_avance", "point_de_reprise_illisible"])
def test_chaque_corruption_est_refusee_comme_avant(tmp_path: Path, quoi: str) -> None:
    dossier = tmp_path / DIGEST
    _corrompre(dossier, quoi)
    with pytest.raises(ValueError):
        _ancien(dossier)
    with pytest.raises(ValueError):
        compte.tentatives_en_flux(dossier)
    with pytest.raises(ValueError):
        compte.tentatives_verifiees(dossier)
    assert not (dossier / compte.CACHE).exists(), "un compte refuse n'est jamais mis en cache"


# ------------------------------------------------------------------------------------ plus de chargement complet

def test_le_compte_des_autres_campagnes_ne_charge_plus_les_recus_en_entier(tmp_path: Path, monkeypatch) -> None:
    base = tmp_path / "runtime" / "codex_research"
    (base / "HYPOTHESIS_LEDGER.jsonl").parent.mkdir(parents=True)
    (base / "HYPOTHESIS_LEDGER.jsonl").write_text("", encoding="utf-8")
    _campagne_v1(base / "copy_vault_continuous_lab" / DIGEST, 7)
    _campagne_v2(base / "copy_vault_continuous_lab" / ("c" * 64), 5, digest="c" * 64)
    attendu = LL._prior_copy_vault_trial_count(tmp_path, exclude_campaign_name="autre")

    def interdit(*_a, **_k):
        raise AssertionError("le compte ne doit plus charger un registre en entier")

    monkeypatch.setattr(LL, "_load_campaign_trials", interdit)
    monkeypatch.setattr(LL, "_load_campaign_attempts", interdit)
    for cache in (base / "copy_vault_continuous_lab").glob(f"*/{compte.CACHE}"):
        cache.unlink()                                                 # sans cache : le chemin en flux doit suffire
    assert LL._prior_copy_vault_trial_count(tmp_path, exclude_campaign_name="autre") == attendu == 12
    assert LL._prior_copy_vault_trial_count(tmp_path, exclude_campaign_name=DIGEST) == 5, "la campagne exclue ne compte pas"


def test_la_seconde_campagne_est_comptee_quand_son_digest_est_le_sien(tmp_path: Path) -> None:
    dossier = tmp_path / ("a" * 64)
    _campagne_v2(dossier, 5)
    assert compte.tentatives_verifiees(dossier) == 5


# ------------------------------------------------------------------------------------ le cache

def test_le_cache_ne_sert_que_des_recus_identiques_octet_pour_octet(tmp_path: Path) -> None:
    dossier = tmp_path / DIGEST
    _campagne_v1(dossier, 7)
    appels: list = []

    def calculer(campagne: Path) -> int:
        appels.append(campagne)
        return compte.tentatives_en_flux(campagne)

    assert compte.tentatives_verifiees(dossier, calculer=calculer) == 7 and len(appels) == 1
    ecrit = json.loads((dossier / compte.CACHE).read_text(encoding="utf-8"))
    assert ecrit["campaign_attempts"] == 7 and ecrit["recus"]["TRIALS.jsonl"]["octets"] > 0 and ecrit["recus"]["ATTEMPTS.jsonl"] is None
    assert compte.tentatives_verifiees(dossier, calculer=calculer) == 7 and len(appels) == 1, "recus inchanges : pas de relecture"
    _campagne_v1(dossier, 8)                                            # un essai de plus : les octets changent
    assert compte.tentatives_verifiees(dossier, calculer=calculer) == 8 and len(appels) == 2
    (dossier / compte.CACHE).write_text("{illisible", encoding="utf-8")
    assert compte.tentatives_verifiees(dossier, calculer=calculer) == 8 and len(appels) == 3, "cache illisible : on recompte"
    assert json.loads((dossier / compte.CACHE).read_text(encoding="utf-8"))["campaign_attempts"] == 8
