"""Régressions de la vérification des fills et du ledger, sans REST réel."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RACINE / "tools"), str(RACINE / "src")]
import backfill_vault_fills as B
import verifier_fills as V
from hl_observer.collection import collecte_fiable as C
from hl_observer.collection import vault_fills_backfill as F
from hl_observer.ops import remplacement_patient

VAULT = "0x" + "a" * 40
T = 1_796_000_000_000


class Integrite(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.root = Path(dossier.name)
        self.idx = Path("runtime/coffre_certifie/LOCAL_INDEX.json")

    def ecrire(self, path, value):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(value), encoding="utf-8")
        return p

    def fragment(self, lignes, **bornes):
        self.ecrire(self.idx, {"shards": [{"famille": "fills_forward", "shard": "f.jsonl", **bornes}]})
        (self.root / "f.jsonl").write_text(
            "".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lignes), encoding="utf-8")

    def index(self):
        return V.index_tids(self.root, {VAULT}, T, T + 10)

    def brut(self, **kw):
        return {"time": T, "coin": "BTC", "px": "1", "sz": "1", "side": "B", "tid": 1, **kw}

    def verifier(self, rows, info=None):
        with patch.object(B, "_paginer_en_avant", return_value=(rows, info or {"etat": "COMPLET", "pages": 1})):
            return V.verifier_un_vault(self.root, VAULT, T, T + 10, tids=[2], poster=None, limiteur=None, now_ms=T + 20)

    def ledger(self, rows, *, fin=T + 10):
        with patch.object(C, "ceder_au_direct"), patch.object(C, "prendre_la_pause"):
            return V.verifier_ledger_un_vault(self.root, VAULT, T, fin, connus=set(),
                                              poster=lambda *_: rows, limiteur=None, now_ms=fin + 20)

    def mouvement(self, **kw):
        return {"time": T, "hash": "0xaa", "delta": {"type": "vaultDeposit", "usdc": "5"}, **kw}

    def test_01_catalogue_pas_un_dictionnaire_d_adresses(self):
        self.ecrire(V.SUIVIS, {"vaults": {VAULT: True}})
        self.assertEqual(V.vaults_suivis(self.root), [])

    def test_02_adresses_normalisees_et_malformees_ecartees(self):
        self.ecrire(V.SUIVIS, [VAULT.upper(), "0x1234"])
        self.assertEqual(V.vaults_suivis(self.root), [VAULT])

    def test_03_inventaire_absent_n_est_pas_un_coffre_vide(self):
        self.ecrire(self.idx, {})
        with self.assertRaisesRegex(ValueError, "inventaire"):
            self.index()

    def test_04_entree_invalide_dans_inventaire(self):
        self.ecrire(self.idx, {"shards": [None]})
        with self.assertRaisesRegex(ValueError, "entrée"):
            self.index()

    def test_05_bornes_absentes_ne_sautent_pas_un_fragment(self):
        self.fragment([{"vault": VAULT, "ts_ms": T, "tid": 2}])
        self.assertEqual(self.index()[VAULT].tolist(), [2])

    def test_06_bornes_inversees_refusees(self):
        self.fragment([], ts_min_ms=T + 5, ts_max_ms=T + 1)
        with self.assertRaisesRegex(ValueError, "inversées"):
            self.index()

    def test_07_ligne_invalide_du_coffre_non_ignoree(self):
        self.fragment(["{"], ts_min_ms=T, ts_max_ms=T + 5)
        with self.assertRaisesRegex(ValueError, "JSON"):
            self.index()

    def test_08_ligne_non_objet_du_coffre_non_ignoree(self):
        self.fragment(["[]"], ts_min_ms=T, ts_max_ms=T + 5)
        with self.assertRaisesRegex(ValueError, "non objet"):
            self.index()

    def test_09_identifiants_invalides_du_coffre_ne_sont_pas_convertis(self):
        for tid in (True, -1, 2 ** 63):
            self.fragment([{"vault": VAULT, "ts_ms": T, "tid": tid}], ts_min_ms=T, ts_max_ms=T + 5)
            with self.assertRaisesRegex(ValueError, "identifiant"):
                self.index()

    def test_10_etat_checkpoint_aux_sections_non_objets(self):
        self.ecrire(V.ETAT, {"vaults": [], "ledger": None})
        etat = V.charger_etat(self.root)
        self.assertEqual((etat["vaults"], etat["ledger"]), ({}, {}))

    def test_11_curseur_hors_fenetre_ne_saute_pas_le_travail(self):
        for curseur in (True, "200", T + 50):
            self.assertEqual(V._reprise({"verifie_jusqu_a_ms": curseur}, T, T + 10), T)
        r = self.verifier([self.brut()], {"etat": "QUOTA_EPUISE", "pages": 1, "curseur": T + 10})
        self.assertEqual(r["verifie_jusqu_a_ms"], T)

    def test_12_checkpoint_apres_fsync_et_nettoye_si_remplacement_echoue(self):
        p = self.ecrire(V.ETAT, {"vaults": {"v": {}}})
        operations = []
        def echec(*_):
            operations.append("replace")
            raise OSError("remplacement")
        with patch.object(remplacement_patient, "remplacer", side_effect=echec), patch(
            "os.fsync", side_effect=lambda _: operations.append("fsync")
        ):
            with self.assertRaises(OSError):
                V.sauver_etat(self.root, {"vaults": {}})
        self.assertEqual(operations, ["fsync", "replace"])
        self.assertEqual(list(p.parent.iterdir()), [p])
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"vaults": {"v": {}}})

    def test_13_rejet_du_parseur_ne_devient_pas_fenetre_complete(self):
        r = self.verifier([self.brut(px="illisible"), self.brut(tid=3)])
        self.assertEqual((r["etat"], r["verifie_jusqu_a_ms"], r["manquants_ajoutes"]), ("ECHEC", T, 0))

    def test_14_fill_source_hors_fenetre_refuse(self):
        self.assertEqual(self.verifier([self.brut(time=T + 11)])["motif"], "FILL_HORS_FENETRE")

    def test_15_tid_contradictoire_pas_de_premiere_reponse_faisant_foi(self):
        self.assertEqual(self.verifier([self.brut(), self.brut(sz="2")])["motif"], "FILL_SOURCE_CONTRADICTOIRE")

    def test_16_copie_identique_ne_gonfle_pas_le_nombre_de_fills(self):
        r = self.verifier([self.brut(), self.brut(), self.brut(tid=2)])
        self.assertEqual((r["source"], r["deja_au_coffre"], r["manquants_ajoutes"]), (2, 1, 1))

    def test_17_limite_de_retention_pas_de_preuve_complete(self):
        with patch.object(F, "RETENTION_USERFILLS", 2):
            r = self.verifier([self.brut(), self.brut(tid=2)])
        self.assertEqual((r["etat"], r["verifie_jusqu_a_ms"]), ("RETENTION_SOURCE_ATTEINTE", T))

    def test_18_ledger_non_liste_pas_un_jour_sans_mouvement(self):
        self.assertEqual(self.ledger({"error": "indisponible"})["etat"], "ECHEC_PARTIEL")

    def test_19_ledger_sature_meme_apres_decoupage(self):
        with patch.object(B, "CAP_LEDGER", 1):
            r = self.ledger([self.mouvement()])
        self.assertEqual((r["etat"], r["manquants_ajoutes"]), ("ECHEC_PARTIEL", 0))

    def test_20_ledger_hors_fenetre_et_conflit_ne_sont_pas_absorbes(self):
        for rows in ([self.mouvement(time=T + 11)],
                     [self.mouvement(), self.mouvement(delta={"type": "vaultDeposit", "usdc": "9"})]):
            r = self.ledger(rows)
            self.assertEqual((r["etat"], r["manquants_ajoutes"]), ("ECHEC_PARTIEL", 0))


if __name__ == "__main__":
    unittest.main()
