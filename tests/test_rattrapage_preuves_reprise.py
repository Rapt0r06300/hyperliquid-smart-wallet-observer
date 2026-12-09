"""Régressions du rattrapage sur fichiers temporaires, sans réseau."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RACINE / "tools"), str(RACINE / "src")]

import carnets_externes as CE
import rattrapage_trous as RT
from hl_observer.ops import remplacement_patient

NOW_S = 1_796_300_000
H0 = (NOW_S // 86_400 - 2) * 86_400 + 3600


class Reprise(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.root = Path(dossier.name)

    def ecrire(self, path, data):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def catalogue(self, symboles):
        self.ecrire(CE.CATALOGUE, {"marches": {CE.MARCHE: {CE.TYPE: symboles}}})

    def carte(self, coins=("BTC",)):
        return {"familles": {"bbo": {"trous_s": [[H0, H0 + 1]], "coins_noms": list(coins)}}}

    def executer(self, carte, demander, **kw):
        opts = dict(budget_s=60, dormir=lambda _: None, maintenant=lambda: NOW_S, journal=lambda _: None)
        opts.update(kw)
        with patch.object(RT, "_espace_libre", return_value=2 * RT.RESERVE_DISQUE_OCTETS):
            return CE.executer(self.root, carte, telecharger=demander, **opts)

    def preuve(self):
        p = self.root / "archive.parquet"
        p.write_bytes(b"abc")
        r = {"octets": 3, "sha256": hashlib.sha256(b"abc").hexdigest(),
             "identite_locale": CE._etat_du_fichier(p)}
        return p, r

    def parquet(self, lire):
        pq = types.ModuleType("pyarrow.parquet")
        pq.read_table = lire
        pa = types.ModuleType("pyarrow")
        pa.parquet = pq
        return patch.dict(sys.modules, {"pyarrow": pa, "pyarrow.parquet": pq})

    def test_01_catalogue_pas_une_liste(self):
        self.catalogue("BTC")
        self.assertEqual(CE.symboles_du_site(self.root), {})

    def test_02_alias_ambigus_ecartes(self):
        self.catalogue(["BTC", "btc", "ETH", "ETH"])
        self.assertEqual(CE.symboles_du_site(self.root), {"eth": "ETH"})

    def test_03_entrees_catalogue_invalides_non_converties_en_symboles(self):
        self.catalogue([None, 42, "", "   ", "xyz:SPX"])
        self.assertEqual(CE.symboles_du_site(self.root), {"xyz:spx": "xyz:SPX"})

    def test_04_etat_carnets_racine_invalide(self):
        self.ecrire(CE.ETAT, [])
        self.assertEqual(CE.charger_etat(self.root), {"heures": {}})

    def test_05_etat_carnets_garde_seulement_les_reçus_objets(self):
        self.ecrire(CE.ETAT, {"heures": {"a": None, "b": {"statut": "ECHEC"}}})
        self.assertEqual(CE.charger_etat(self.root)["heures"], {"b": {"statut": "ECHEC"}})

    def test_06_compte_carnets_mal_type_ne_bloque_pas_le_rattrapage(self):
        self.catalogue(["BTC"])
        carte = self.carte()
        triplet, = CE.heures_a_chercher(carte, now_ms=NOW_S * 1000, symboles={"btc": "BTC"})
        p = CE.chemin(self.root, *triplet)
        p.parent.mkdir(parents=True)
        p.write_bytes(b"abc")
        self.ecrire(CE.ETAT, {"heures": {"|".join(triplet): {
            "statut": "COMBLE", "lignes": True, "octets": 3,
            "sha256": hashlib.sha256(b"abc").hexdigest(), "identite_locale": CE._etat_du_fichier(p)}}})
        demandes = []
        bilan = self.executer(carte, demandes.append)
        self.assertEqual(len(demandes), 1)
        self.assertEqual(bilan["deja_faites"], 0)

    def test_07_empreinte_non_hexadecimale_refusee_meme_avec_stat_identique(self):
        p, r = self.preuve()
        self.assertFalse(CE._fichier_toujours_rapatrie(p, {**r, "sha256": "z" * 64}))

    def test_08_identite_locale_booleenne_ne_court_circuite_pas_le_hash(self):
        p, r = self.preuve()
        r.update(identite_locale=[True, 2, 3, 4, 5], octets=1, sha256="0" * 64)
        with patch.object(CE, "_etat_du_fichier", return_value=[1, 2, 3, 4, 5]):
            self.assertFalse(CE._fichier_toujours_rapatrie(p, r))

    def test_09_migration_journal_empreintes_contradictoires(self):
        p = self.ecrire(CE.MANIFESTE, {})
        lignes = [{"fichier": "a", "octets": 3, "sha256": h * 64} for h in "ab"]
        p.write_text("".join(json.dumps(r) + "\n" for r in lignes), encoding="utf-8")
        self.assertEqual(CE._preuves_anciennes(self.root), {})

    def test_10_migration_ne_valide_pas_la_ligne_finale_non_terminee(self):
        self.ecrire(CE.MANIFESTE, {"fichier": "a", "octets": 3, "sha256": "a" * 64})
        self.assertEqual(CE._preuves_anciennes(self.root), {})

    def test_11_parquet_lisible_mais_pas_un_carnet(self):
        with self.parquet(lambda _: types.SimpleNamespace(num_rows=3, column_names=["close"])):
            with self.assertRaisesRegex(ValueError, "schéma"):
                CE._ranger(self.root, "2026-10-17", "00", "BTC", b"fixture", 0)
        self.assertFalse((self.root / CE.MANIFESTE).exists())

    def test_12_temps_archive_nettoye_apres_echec_du_remplacement(self):
        table = types.SimpleNamespace(num_rows=2, column_names=["event_time", "side", "price", "quantity"])
        p = CE.chemin(self.root, "2026-10-17", "00", "BTC")
        p.parent.mkdir(parents=True)
        p.write_bytes(b"ancien")
        with self.parquet(lambda _: table), patch("os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                CE._ranger(self.root, "2026-10-17", "00", "BTC", b"nouveau", 0)
        self.assertEqual(list(p.parent.iterdir()), [p])
        self.assertEqual(p.read_bytes(), b"ancien")

    def test_13_reçu_heure_synchronise_avant_son_remplacement(self):
        appels = []
        vrai = remplacement_patient.remplacer
        def remplacer(*a):
            appels.append("replace")
            return vrai(*a)
        with patch("os.fsync", side_effect=lambda _: appels.append("fsync")), patch.object(
            remplacement_patient, "remplacer", side_effect=remplacer
        ):
            CE.sauver_etat(self.root, {"heures": {}})
        self.assertEqual(appels, ["fsync", "replace"])

    def test_14_budget_recontrole_apres_la_pause(self):
        self.catalogue(["BTC", "ETH"])
        demandes = []
        horloge = [NOW_S]
        def dormir(_):
            horloge[0] += 2
        bilan = self.executer(self.carte(("BTC", "ETH")), demandes.append,
                              maintenant=lambda: horloge[0], dormir=dormir, budget_s=1.5)
        self.assertEqual((len(demandes), bilan["arret"]), (1, "BUDGET"))

    def test_15_arret_recontrole_apres_la_pause(self):
        self.catalogue(["BTC", "ETH"])
        demandes = []
        arret = threading.Event()
        bilan = self.executer(self.carte(("BTC", "ETH")), demandes.append,
                              dormir=lambda _: arret.set(), arret=arret)
        self.assertEqual((len(demandes), bilan["arret"]), (1, "ARRET_DEMANDE"))

    def test_16_lecture_symbole_canonique_en_priorite(self):
        self.catalogue(["BTC"])
        cherche = "bTc"
        canonique = CE.chemin(self.root, "2026-10-17", "00", "BTC")
        autre = CE.chemin(self.root, "2026-10-17", "00", cherche)
        canonique.parent.mkdir(parents=True)
        canonique.write_bytes(b"canonique")
        if autre.exists():  # volumes Windows insensibles à la casse
            self.skipTest("volume insensible à la casse")
        autre.write_bytes(b"autre")
        with self.parquet(lambda p: p):
            self.assertEqual(CE.lire_heure(self.root, "2026-10-17", "00", cherche), canonique)

    def plan(self, famille, serie, bornes):
        return RT.plan({"familles": {famille: {"trous_coins_min": {serie: bornes}}}})

    def test_17_bornes_malformees_invalident_la_serie(self):
        for bornes in ([[7, 8], [False, 9]], [[7, 6]], [[7]]):
            with self.assertRaises(ValueError):
                self.plan("candle", "BTC|1h", bornes)

    def test_18_funding_reste_horaire(self):
        self.assertEqual(self.plan("funding_history", "BTC|5m", [[7, 8]]), [])

    def test_19_tache_identique_planifiee_une_fois(self):
        self.assertEqual(len(self.plan("candle", "BTC|1h", [[7, 8], [7, 8]])), 1)

    def test_20_etat_rattrapage_permet_reprise_du_journal_complet_seulement(self):
        self.ecrire(RT.ETAT, {"taches": []})
        p = self.ecrire(RT.JOURNAL_ETAT, {})
        valide = json.dumps({"cle": "a", "resultat": {"statut": "COMBLE"}})
        incomplet = json.dumps({"cle": "b", "resultat": {"statut": "COMBLE"}})
        p.write_bytes(b"\xff\n" + (valide + "\n" + incomplet).encode())
        self.assertEqual(RT.charger_etat(self.root)["taches"], {"a": {"statut": "COMBLE"}})


if __name__ == "__main__":
    unittest.main()
