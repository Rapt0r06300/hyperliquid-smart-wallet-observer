"""Contrôles du cache des essais historiques du laboratoire."""
import json
import os

from tools import labo_cerveau as cerveau


def _journal(racine, nom, moyenne):
    chemin = racine / nom / "TRIALS.jsonl"
    chemin.parent.mkdir(parents=True)
    essai = {"parameters": {"core_notional_usd": 40.0},
             "daily_mean_usd_per_active_day": moyenne,
             "closed_trade_count": 100, "active_day_count": 2}
    chemin.write_text(json.dumps(essai) + "\n", encoding="utf-8")
    return chemin


def test_cache_refuse_journal_modifie_a_taille_et_date_identiques(tmp_path):
    journal = _journal(tmp_path / "source", "campagne", 1.0)
    noms = frozenset({"core_notional_usd"})
    premier = cerveau._passe_en_cache(tmp_path / "cache", journal, noms)
    date = journal.stat()
    contenu = journal.read_bytes().replace(b"1.0", b"2.0")
    assert len(contenu) == date.st_size
    journal.write_bytes(contenu)
    os.utime(journal, ns=(date.st_atime_ns, date.st_mtime_ns))
    second = cerveau._passe_en_cache(tmp_path / "cache", journal, noms)
    assert premier[0]["note"] is not None
    assert second[0]["note"] == 2 * premier[0]["note"]


def test_cache_corrompu_reconstruit_depuis_le_journal(tmp_path):
    journal = _journal(tmp_path / "source", "campagne", 1.0)
    racine = tmp_path / "cache"
    noms = frozenset({"core_notional_usd"})
    attendu = cerveau._passe_en_cache(racine, journal, noms)
    cache = next((racine / cerveau.CACHE_DU_PASSE).glob("*.json"))
    contenu = json.loads(cache.read_text(encoding="utf-8"))
    contenu["essais"][0]["note"] = 99999
    cache.write_text(json.dumps(contenu), encoding="utf-8")
    assert cerveau._passe_en_cache(racine, journal, noms) == attendu


def test_noms_de_campagnes_avec_meme_prefixe_ne_partagent_pas_le_cache(tmp_path):
    a = _journal(tmp_path / "source", "a" * 16 + "1", 1.0)
    b = _journal(tmp_path / "source", "a" * 16 + "2", 2.0)
    racine = tmp_path / "cache"
    noms = frozenset({"core_notional_usd"})
    assert cerveau._passe_en_cache(racine, a, noms) != cerveau._passe_en_cache(racine, b, noms)
    assert len(list((racine / cerveau.CACHE_DU_PASSE).glob("*.json"))) == 2
