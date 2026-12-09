from __future__ import annotations

import json

import pytest

from hl_observer.backtesting import copy_vault_contexte_tranchable as C
from hl_observer.backtesting import copy_vault_labo_identite as I
from hl_observer.backtesting import copy_vault_labo_serialisation as S


def test_temporaires_independants(tmp_path):
    p = tmp_path / "ruban"
    def exterieur():
        yield {"avant": True}
        S._ecrire_jsonl(p, [{"interieur": True}])
        assert S._lire_jsonl(p) == [{"interieur": True}]
        yield {"apres": True}
    assert S._ecrire_jsonl(p, exterieur()) == 2
    assert S._lire_jsonl(p) == [{"avant": True}, {"apres": True}]


def test_fsync_avant_publication(tmp_path, monkeypatch):
    ordre = []
    replace = S.os.replace
    monkeypatch.setattr(S.os, "fsync", lambda _fd: ordre.append("sync"))
    def publier(a, b):
        ordre.append("publication")
        replace(a, b)
    monkeypatch.setattr(S.os, "replace", publier)
    S._ecrire_jsonl(tmp_path / "actif", [{"n": 1}])
    assert ordre == ["sync", "publication"]


def test_echec_ecriture_ne_laissant_ni_ruban_altere_ni_temporaire(tmp_path):
    p = tmp_path / "actif"
    p.write_bytes(b"ancien")
    def interrompu():
        yield {"ok": 1}
        raise OSError("test")
    with pytest.raises(OSError):
        S._ecrire_jsonl(p, interrompu())
    assert p.read_bytes() == b"ancien" and list(tmp_path.iterdir()) == [p]


def test_ruban_refuse_les_nombres_non_finis_a_l_ecriture(tmp_path):
    with pytest.raises(ValueError):
        S._ecrire_jsonl(tmp_path / "actif", [{"prix": float("inf")}])


def test_ruban_refuse_un_non_objet_avec_numero_de_ligne(tmp_path):
    p = tmp_path / "actif"
    p.write_text("{}\n[]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="ligne 2"):
        S._lire_jsonl(p)


def _registre(tmp_path, *lignes):
    (tmp_path / I.RELEVES).write_text("\n".join(lignes) + "\n", encoding="utf-8")


def _ligne(inventaire="a", index="b"):
    return json.dumps({"schema": I.SCHEMA_RELEVE, "source_asset_inventory_sha256": inventaire * 64,
                       "source_index_sha256": index * 64})


def test_releve_refuse_digest_mal_forme(tmp_path):
    with pytest.raises(I.IdentiteRejeuInvalide, match="EMPREINTE"):
        I.index_du_rejeu(tmp_path, "illisible", "b"*64)


def test_releve_ne_saute_pas_une_ligne_illisible(tmp_path):
    _registre(tmp_path, _ligne(), "[")
    with pytest.raises(I.IdentiteRejeuInvalide, match="ILLISIBLE"):
        I.index_du_rejeu(tmp_path, "a"*64, "b"*64)


def test_releve_contradictoire_est_suspendu(tmp_path):
    _registre(tmp_path, _ligne(), _ligne(index="c"))
    with pytest.raises(I.IdentiteRejeuInvalide, match="CONTRADICTOIRE"):
        I.index_du_rejeu(tmp_path, "a"*64, "b"*64)


def test_releve_garde_une_seule_attribution_pour_le_meme_inventaire(tmp_path):
    assert I.index_du_rejeu(tmp_path, "a"*64, "b"*64) == "b"*64
    assert I.index_du_rejeu(tmp_path, "a"*64, "c"*64) == "b"*64
    assert len((tmp_path / I.RELEVES).read_text().splitlines()) == 1


def test_releve_non_persiste_ne_permet_pas_de_jouer(tmp_path, monkeypatch):
    def refus(*a, **k):
        raise OSError("test")
    monkeypatch.setattr(I, "jsonl_append_fsync", refus)
    with pytest.raises(I.IdentiteRejeuInvalide, match="NON_PERSISTE"):
        I.index_du_rejeu(tmp_path, "a"*64, "b"*64)


def test_selection_rejette_compteur_non_entier_et_minimum_non_fini(tmp_path):
    for dimensions in ({"max_leaders": True}, {"max_leaders": 1.5}, {"min_notionnel_leader_usd": "inf"}):
        assert I.selection_en_conflit(tmp_path, dimensions) == "SELECTION_DEMANDEE_INVALIDE"


def test_selection_ne_recree_pas_un_recu_manquant_avec_des_essais(tmp_path):
    (tmp_path / "TRIALS.jsonl").write_text("{}\n", encoding="utf-8")
    assert I.selection_en_conflit(tmp_path, {}) == "SELECTION_ORIGINALE_ABSENTE_AVEC_TENTATIVES"
    assert not (tmp_path / I.SELECTION).exists()


def test_selection_corrompue_reste_intacte(tmp_path):
    f = tmp_path / I.SELECTION
    f.write_text("[", encoding="utf-8")
    assert I.selection_en_conflit(tmp_path, {}) == "SELECTION_ORIGINALE_ILLISIBLE"
    assert f.read_text(encoding="utf-8") == "["


def test_selection_figee_des_la_premiere_reservation(tmp_path):
    assert I.selection_en_conflit(tmp_path, {"max_leaders": 2}) is None
    assert I.selection_en_conflit(tmp_path, {"max_leaders": 3}) == "SELECTION_DIFFERENTE_DANS_LA_MEME_CAMPAGNE"
    assert I.selection_en_conflit(tmp_path, {"max_leaders": 2}) is None


def test_selection_non_persistee_n_est_pas_acceptee(tmp_path, monkeypatch):
    from pathlib import Path
    def refus(*a):
        raise PermissionError("test")
    monkeypatch.setattr(Path, "replace", refus)
    assert I.selection_en_conflit(tmp_path, {}) == "SELECTION_NON_PERSISTEE_OU_JOURNAUX_INACCESSIBLES"


def _catalogue(tmp_path, objet):
    p = tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(objet), encoding="utf-8")
    return C.catalogue_tranchable(tmp_path)


def _shard(**changements):
    return {"famille":"book_l2", "shard":"btc", "deposes":1, "octets":2,
            "ts_min_ms":100, "ts_max_ms":101, **changements}


def test_catalogue_reconnait_entrees_sans_prendre_un_tableau_pour_un_index(tmp_path):
    assert not _catalogue(tmp_path, [])["disponible"]
    cat = _catalogue(tmp_path, {"entrees":{"btc":_shard()}})
    assert cat["familles"]["book_l2"]["lignes"] == 1


def test_catalogue_ne_present_pas_des_compteurs_invalides_comme_zero(tmp_path):
    for valeur in (True, -1, "1"):
        assert _catalogue(tmp_path, {"shards":[_shard(deposes=valeur)]})["raison"] == "COMPTE_FRAGMENT_INVALIDE"


def test_catalogue_des_bornes_inversees_n_est_pas_complet(tmp_path):
    cat = _catalogue(tmp_path, {"shards":[_shard(ts_min_ms=200)]})
    assert cat["familles"]["book_l2"]["tranchable"] == "AUCUNE"


def test_catalogue_distingue_copies_et_conflits(tmp_path):
    cat = _catalogue(tmp_path, {"shards":[_shard(),_shard()]})
    assert cat["fragments_dupliques_ecartes"] == 1 and cat["familles"]["book_l2"]["lignes"] == 1
    assert _catalogue(tmp_path, {"shards":[_shard(),_shard(deposes=2)]})["raison"] == "FRAGMENT_INDEX_CONTRADICTOIRE"


def test_catalogue_planifie_sans_confondre_une_chaine_et_une_preuve(tmp_path, monkeypatch):
    from hl_observer.backtesting import plan_de_fouille as P
    monkeypatch.setattr(P, "budget_lignes", lambda:{"lignes":10, "niveau_ram":"test"})
    monkeypatch.setattr(P, "galeries", lambda *a,**k:{"lignes_indexees":1, "galeries":[]})
    monkeypatch.setattr(P, "couverture", lambda _p:{"complete":"false"})
    c = _catalogue(tmp_path, {"shards":[_shard()]})
    assert c["fouille"]["disponible"] and not c["fouille"]["couverture_complete"]
    monkeypatch.setattr(P, "couverture", lambda _p:{"complete":True})
    c = _catalogue(tmp_path, {"shards":[_shard(ts_min_ms=None)]})
    assert not c["fouille"]["couverture_complete"]
