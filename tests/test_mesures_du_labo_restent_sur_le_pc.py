"""15/12/2026, Florent : « Les mesures et les gains doivent rester sur le pc pour amélioration du labo ».

Seules les DONNÉES BRUTES (coffre LOCAL, ticks) partent en ligne et peuvent quitter le disque. Une mesure ou un gain du
labo (essais, jugements, cerveau, comptes papier, bilans) n'est ni empaqueté ni retiré, même si un index le citait."""
from __future__ import annotations

import json

from tests.test_donnees_vers_releases import (  # noqa: F401 - le module de l'outil et son faux GitHub
    DV,
    _en_ligne,
)

MESURE = "runtime/labo_autonome/ESSAIS_ET_GAINS.jsonl"
A = "runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"


def test_seules_les_donnees_brutes_sont_retirables():
    assert DV.donnee_brute(A)
    assert DV.donnee_brute("runtime/data/market_ticks/okx_public_ws/bbo/BTC/shards/t.jsonl.gz")
    for chemin in (MESURE, "runtime/reports/x.json", "catalog/campaigns/c/TRIALS.jsonl", "docs/labo/CARNET_DU_LABO.md",
                   "runtime/coffre_certifie/local/shards/../../../labo_autonome/x", "runtime/coffre_certifie/local/shards",
                   "C:/runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"):
        assert not DV.donnee_brute(chemin), chemin


def test_une_mesure_citee_par_l_index_du_coffre_n_est_jamais_empaquetee(tmp_path):
    from tests.test_donnees_vers_releases import _coffre

    _coffre(tmp_path)
    (tmp_path / MESURE).parent.mkdir(parents=True)
    (tmp_path / MESURE).write_bytes(b"gains")
    index = json.loads((tmp_path / DV.COFFRE_INDEX).read_text(encoding="utf-8"))
    index["shards"].append({"famille": "bbo", "shard": MESURE, "sha256": "0" * 64, "octets": 5,
                            "ts_min_ms": 1795000000000, "jours": []})
    (tmp_path / DV.COFFRE_INDEX).write_text(json.dumps(index), encoding="utf-8")
    chemins = {c for p in DV.paquets_du_coffre(tmp_path, limite_octets=10**9) for c in p.fichiers}
    assert A in chemins and MESURE not in chemins


def test_une_mesure_citee_par_l_index_en_ligne_n_est_jamais_retiree(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    index = tmp_path / DV.INDEX
    index.write_text(index.read_text(encoding="utf-8").replace(A, MESURE), encoding="utf-8")
    # 16/12/2026 : la vérification est liée à l'empreinte de l'index (contrat plus strict, venu après ce test). L'index
    # étant réécrit ici pour citer une mesure (un index d'avant la règle), la dernière vérification est reliée à ce
    # nouvel index ; sinon le retrait s'arrête AVANT la garde testée (la mesure restait sur le PC, mais sans la garde).
    verifs = tmp_path / DV.VERIFICATIONS
    lignes = [json.loads(x) for x in verifs.read_text(encoding="utf-8").splitlines() if x.strip()]
    lignes[-1]["index_empreinte"] = DV._empreinte_pieces(DV._pieces_de_l_index(tmp_path, DV.INDEX))
    verifs.write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    (tmp_path / MESURE).parent.mkdir(parents=True)
    (tmp_path / MESURE).write_bytes(b"A" * 50)                 # même contenu, même empreinte que la pièce en ligne
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False)
    assert (tmp_path / MESURE).read_bytes() == b"A" * 50
    assert any(g["chemin"] == MESURE and "reste sur le PC" in g["motif"] for g in bilan["gardes"])
    assert MESURE not in {x["chemin"] for x in bilan["plan"]}


def test_le_menage_garde_les_essais_passes_dont_le_cerveau_apprend(tmp_path):
    """Le cerveau relit à chaque lot les TRIALS.jsonl de toutes les campagnes passées : le ménage n'y touche jamais."""
    import os
    import time

    import labo_menage

    essais = tmp_path / "runtime/codex_research/copy_vault_continuous_lab/abc123/TRIALS.jsonl"
    essais.parent.mkdir(parents=True)
    essais.write_bytes(b'{"trial": 1}\n' * 1000)
    os.utime(essais, (1_700_000_000, 1_700_000_000))              # très vieux
    labo_menage.passer(tmp_path, faire=True, maintenant=time.time(), seuil_octets=1)
    assert essais.read_bytes() == b'{"trial": 1}\n' * 1000
    assert sorted(p.name for p in essais.parent.iterdir()) == ["TRIALS.jsonl"]


def test_les_petits_index_rapports_et_sceaux_restent_sur_le_pc():
    """Recommandation 4 de l'audit D (Grok Bot, 15/12/2026) : les index, rapports et sceaux, petits, restent sur le PC.
    Sans eux, ni le labo ni le Certificateur ne sauraient ce qui est en ligne, ni le prouver."""
    for chemin in ("runtime/coffre_certifie/LOCAL_INDEX.json", "runtime/coffre_certifie/COFFRE_INDEX.json",
                   "runtime/coffre_certifie/MARKET_TICKS_INDEX.json", "runtime/coffre_certifie/PREUVES_SCELLEMENT.json",
                   "runtime/coffre_certifie/ticks_verifies.sqlite3", "runtime/coffre_certifie/local/manifests/bbo/m.json",
                   "runtime/donnees_en_ligne/EN_LIGNE.ndjson", "runtime/donnees_en_ligne/EN_LIGNE_TICKS.ndjson",
                   "runtime/recovery/RECOVERY_REPORT.json", "runtime/safe/SAFE_SHARDS.sqlite3"):
        assert not DV.donnee_brute(chemin), chemin
