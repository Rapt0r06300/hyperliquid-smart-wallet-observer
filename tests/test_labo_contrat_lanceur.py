"""Régressions du lanceur deux phases, sans données, transactions ni Ollama."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import labo_deux_phases as lab


class ContratDuLanceur(unittest.TestCase):
    def setUp(self):
        rep = tempfile.TemporaryDirectory()
        self.addCleanup(rep.cleanup)
        self.root = Path(rep.name)
        self.plan = self.root / "plan.json"

    def poser(self, p, obj):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj), encoding="utf-8")
        return p

    def lire_plan(self, **champs):
        return lab._tranches_du_plan(self.poser(self.plan, {"tranches": [[1, 5]], **champs}))

    def test_01_pas_de_cle_json_dupliquee(self):
        self.plan.write_text('{"tranches":[[2,5]],"tranches":[[1,5]]}')
        with self.assertRaises(ValueError):
            lab._tranches_du_plan(self.plan)

    def test_02_pas_de_constante_json_non_finie(self):
        with self.assertRaises(ValueError):
            self.lire_plan(mesure=float("nan"))

    def test_03_deux_listes_contradictoires(self):
        with self.assertRaises(ValueError):
            self.lire_plan(plan=[[2, 5]])

    def test_04_deux_debuts_contradictoires(self):
        with self.assertRaises(ValueError):
            self.lire_plan(tranches=[{"debut_ms": 1, "depuis_ms": 2, "fin_ms": 5}])

    def test_05_deux_fins_contradictoires(self):
        with self.assertRaises(ValueError):
            self.lire_plan(tranches=[{"debut_ms": 1, "fin_ms": 5, "jusqu_a_ms": 4}])

    def test_06_ne_pas_lire_un_plan_execution_reelle(self):
        with self.assertRaises(ValueError):
            self.lire_plan(real_execution=True)

    def test_07_ne_pas_lire_un_plan_hors_paper(self):
        with self.assertRaises(ValueError):
            self.lire_plan(paper_read_only=False)

    def test_08_phase_2_sans_plan_ne_commence_pas_la_provenance(self):
        sortie = self.root / "runtime/labo_phase1"
        sortie.mkdir(parents=True)
        with patch.object(lab, "manifeste_de_provenance_locale") as provenance:
            lab.main([str(self.root), "--phase", "2", "--espace", str(self.root / "autre")])
        provenance.assert_not_called()

    def test_09_phase_2_ne_rend_pas_un_plan_canonique_perime_utilisable(self):
        p = self.root / "runtime/reports/plan_tranches.json"
        coffre = self.root / "runtime/coffre_certifie"
        self.poser(coffre / "LOCAL_INDEX.json", {"nouvelle_generation": True})
        catalogue = self.poser(coffre / "COFFRE_INDEX.json", {"fragments": []})
        self.poser(p, {"tranches": [[1, 5]], "local_index_sha256": "a" * 64,
                       "catalogue_coffre_sha256": hashlib.sha256(catalogue.read_bytes()).hexdigest()})
        sortie = self.root / "runtime/labo_phase1"
        (sortie / "t001_1_5").mkdir(parents=True)
        with patch.object(lab, "_tranche_prete", return_value=True), \
                patch.object(lab, "manifeste_de_provenance_locale") as provenance:
            lab.main([str(self.root), "--phase", "2", "--plan", str(p),
                      "--espace", str(self.root / "autre")])
        provenance.assert_not_called()

    def test_10_neuf_dans_la_meme_seconde_preserve_le_premier_rejeu(self):
        a = lab.dossier_du_rejeu(self.root, neuf=True, maintenant=100)
        b = lab.dossier_du_rejeu(self.root, neuf=True, maintenant=100, depuis_utc="2026-10-17")
        self.assertNotEqual(a, b)
        self.assertEqual(lab._demande_de(a), "")
        self.assertEqual(lab._demande_de(b), "2026-10-17")

    def test_11_une_demande_sans_debut_n_est_pas_la_fenetre_entiere(self):
        self.poser(self.root / lab.DEMANDE, {"cree_a": "date"})
        self.assertIsNone(lab._demande_de(self.root))

    def test_12_une_date_impossible_ne_reserve_pas_un_rejeu(self):
        with self.assertRaises(ValueError):
            lab.dossier_du_rejeu(self.root, depuis_utc="2026-02-30", maintenant=200)

    def test_13_ne_pas_reprendre_une_fenetre_via_un_lien(self):
        cible = self.root / "hors_runtime"
        self.poser(cible / lab.DEMANDE, {"depuis_utc": ""})
        runtime = self.root / "runtime"
        runtime.mkdir()
        try:
            (runtime / (lab.PREFIXE_REJEU + "lien")).symlink_to(cible, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"liens indisponibles : {exc}")
        self.assertFalse(lab.dossier_du_rejeu(self.root, maintenant=200).is_symlink())

    def rubrique(self, version=None, digest="a" * 64):
        tranche = self.root / "t001_1_5"
        self.poser(tranche / lab.MANIFESTE, {
            "format_version": lab.FORMAT_VERSION if version is None else version,
            "identite": tranche.name, "tranche_debut_ms": 1, "tranche_fin_ms": 5,
            "sha256_carnets": digest, "sha256_metaordres": "b" * 64,
        })
        (tranche / lab.FICHIER_CARNETS).touch()
        (tranche / lab.FICHIER_METAORDRES).touch()
        return tranche

    def test_14_entete_de_tranche_n_accepte_pas_un_faux_sha(self):
        self.assertFalse(lab._tranche_prete(self.rubrique(digest="g"*64), 1, 5, verifier_octets=False))

    def test_15_la_version_ne_se_convertit_pas_depuis_un_decimal(self):
        self.assertFalse(lab._tranche_prete(self.rubrique(version=float(lab.FORMAT_VERSION)), 1, 5,
                                          verifier_octets=False))

    def test_16_pas_de_notionnel_infini_dans_un_signal(self):
        self.assertIsNone(lab._nombre("inf"))

    def test_17_le_choix_ne_tronque_pas_un_numero_decimal(self):
        self.poser(self.plan, {"choix": [{"indice": 3.9}]})
        with self.assertRaises(ValueError):
            lab.lire_les_indices_choisis(self.plan)

    def test_18_un_choix_explicite_absent_n_est_pas_l_ordre_par_defaut(self):
        with self.assertRaises(ValueError):
            lab.lire_les_indices_choisis(self.plan)

    def test_19_deux_sources_de_choix_sont_ambigues(self):
        sortie = self.root / "runtime/labo_phase1"
        (sortie / "t001_1_5").mkdir(parents=True)
        self.poser(self.root / "choix.json", {"choix": [{"indice": 3}]})
        self.lire_plan()
        with patch.object(lab, "_tranche_prete", return_value=True), \
                patch.object(lab, "manifeste_de_provenance_locale") as provenance:
            lab.main([str(self.root), "--phase", "2", "--cerveau", "--plan", str(self.plan),
                      "--indices-choisis", str(self.root / "choix.json"), "--espace", str(self.root / "autre")])
        provenance.assert_not_called()

    def test_20_zero_essai_ne_lance_pas_le_travail(self):
        with patch.object(lab, "phase_1") as phase:
            phase.return_value = dict(tranches_preparees=1, tranches_deja_faites=0, metaordres=0,
                                      carnets_gardes=0, lignes_lues_au_coffre=0, allegement=None, arret=None)
            self.lire_plan()
            lab.main([str(self.root), "--phase", "tout", "--max-trials", "0", "--plan", str(self.plan)])
        phase.assert_not_called()

    def test_positif_phase_2_sur_un_plan_canonique_a_jour(self):
        p = self.root / "runtime/reports/plan_tranches.json"
        coffre = self.root / "runtime/coffre_certifie"
        index = self.poser(coffre / "LOCAL_INDEX.json", {"shards": []})
        catalogue = self.poser(coffre / "COFFRE_INDEX.json", {"fragments": []})
        self.poser(p, {"tranches": [[1, 5]], "local_index_sha256": hashlib.sha256(index.read_bytes()).hexdigest(),
                       "catalogue_coffre_sha256": hashlib.sha256(catalogue.read_bytes()).hexdigest()})
        sortie = self.root / "runtime/labo_phase1"
        (sortie / "t001_1_5").mkdir(parents=True)
        with patch.object(lab, "verifier_tranche_preparee", return_value={}), \
                patch.object(lab, "manifeste_de_provenance_locale") as provenance, \
                patch.object(lab, "ecart_avec_le_manifeste", return_value=None), \
                patch.object(lab, "phase_2", return_value={"candidates_tested": 1}) as moteur:
            self.assertEqual(lab.main([str(self.root), "--phase", "2", "--espace", str(self.root / "autre")]), 0)
        provenance.assert_called_once()
        moteur.assert_called_once()

    def test_positif_alias_identiques(self):
        self.assertEqual(self.lire_plan(plan=[[1, 5]]), [(1, 5)])

    def test_positif_reprise_de_la_meme_demande(self):
        a = lab.dossier_du_rejeu(self.root, depuis_utc="2026-10-17", maintenant=200)
        self.assertEqual(a, lab.dossier_du_rejeu(self.root, depuis_utc="2026-10-17", maintenant=201))

    def test_positif_points_valides(self):
        self.poser(self.plan, {"choix": [{"indice": 3}, {"indice": 2}]})
        self.assertEqual(lab.lire_les_indices_choisis(self.plan), [2, 3])
