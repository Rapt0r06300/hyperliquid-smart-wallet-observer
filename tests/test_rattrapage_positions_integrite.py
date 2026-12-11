"""Régressions de reconstruction historique. Aucun lancement, aucun ordre, aucun réseau."""
import json
import sys
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RACINE / "tools"), str(RACINE / "src")]
import rattraper_positions as R

VAULT = "0x0000000000000000000000000000000000000001"
T0, T1 = 1_795_200_000_000, 1_795_201_000_000
T = T0 + 500_000


class Integrite(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.root = Path(dossier.name)
        self.index = self.root / "runtime/coffre_certifie/LOCAL_INDEX.json"
        self.index.parent.mkdir(parents=True)
        self.photos = [self.photo(T0, "0"), self.photo(T1, "1")]

    def photo(self, ts, szi, **opts):
        return {"vault": VAULT, "coin": "BTC", "szi": szi, "exchange_ts_ms": ts, **opts}

    def fill(self, **opts):
        return {"vault": VAULT, "coin": "BTC", "ts_ms": T, "tid": 1, "hash": "a",
                "signe": 1, "sz": "1", "startPosition": "0", **opts}

    def sources(self, *, fills=(), photos=None):
        shards = []
        for f, lignes in (("position", self.photos if photos is None else photos), ("fills_backfill", fills)):
            shards.append({"famille": f, "shard": f + ".jsonl"})
            (self.root / (f + ".jsonl")).write_text(
                "".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lignes), encoding="utf-8")
        self.index.write_text(json.dumps({"shards": shards}), encoding="utf-8")

    def verifie_rejet(self, *fills):
        self.sources(fills=fills)
        r = R.executer(self.root, dire=lambda _: None, ecrire=False)
        self.assertEqual((r["rattrapees"], r["rejetees"]), (0, 1))
        self.assertFalse((self.root / R.SORTIE).exists())

    def test_01_pas_de_detour_float_pour_entier_exact(self):
        n = 2 ** 53 + 1
        self.assertEqual(R._d(n), D(n))

    def test_02_nombres_non_finis_refuses(self):
        for v in ("NaN", "Infinity", float("-inf")):
            self.assertIsNone(R._d(v))

    def test_03_grosse_position_ne_masque_pas_un_ecart_reel(self):
        n = D("1000000000")
        self.assertFalse(R.egal(n, n + D("0.5")))

    def test_04_deux_ordres_possibles_non_departages_par_fichier(self):
        fills = [(T, D(0), D(1)), (T + 1, D(1), D(0)),
                 (T + 2, D(0), D(2)), (T + 3, D(2), D(0))]
        for groupe in (fills, list(reversed(fills))):
            ok, _, raison = R.enchainer(D(0), D(0), groupe, T0, T1)
            self.assertFalse(ok)
            self.assertIn("ambigu", raison)

    def test_05_bornes_inversees_ne_donnent_pas_une_preuve_vide(self):
        self.assertFalse(R.enchainer(D(0), D(0), [], T1, T0)[0])

    def test_06_ancre_non_finie_refusee_sans_exception(self):
        self.assertEqual(R.enchainer(D("NaN"), D(0), [], T0, T1)[0], False)

    def test_07_taille_non_representable_ne_sort_pas_en_infinity(self):
        taille = D("1e400")
        ok, lignes, _ = R.rattraper_fenetre(VAULT, {"BTC": D(0)}, {"BTC": taille},
                                            {"BTC": [(T, D(0), taille)]}, T0, T1)
        self.assertFalse(ok)
        self.assertFalse(lignes)

    def test_08_booleen_pas_un_instant(self):
        self.assertIsNone(R._instant_photo({"exchange_ts_ms": True, "received_at_ms": T}))

    def test_09_horloge_de_marche_invalide_pas_un_champ_absent(self):
        self.assertIsNone(R._instant_photo({"exchange_ts_ms": 0, "received_at_ms": T}))
        self.assertEqual(R._instant_photo({"received_at_ms": T}), T)

    def test_10_index_avec_inventaire_absent_refuse(self):
        self.index.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "inventaire"):
            R.instants_observes(self.root)

    def test_11_ligne_source_illisible_ne_disparait_pas(self):
        self.sources(photos=[self.photos[0], "{", self.photos[1]])
        with self.assertRaisesRegex(ValueError, "JSON"):
            R.instants_observes(self.root)

    def test_12_ligne_source_non_objet_ne_disparait_pas(self):
        self.sources(photos=[self.photos[0], "[]", self.photos[1]])
        with self.assertRaisesRegex(ValueError, "non objet"):
            R.instants_observes(self.root)

    def test_13_vault_absent_ne_cree_pas_d_ancre(self):
        self.sources(photos=[self.photo(T0, "0", vault="")])
        self.assertEqual(R.instants_observes(self.root), {})

    def test_14_photo_spot_non_utilisee_comme_ancre_perp(self):
        self.sources(photos=[self.photo(T0, "0", coin="@12")])
        self.assertEqual(R.instants_observes(self.root), {})

    def test_15_fill_non_datable_ne_disparait_pas_pour_un_vault_suivi(self):
        self.sources(fills=[self.fill(ts_ms="non datable"), self.fill()])
        with self.assertRaisesRegex(ValueError, "instant"):
            R.executer(self.root, dire=lambda _: None, ecrire=False)

    def test_16_signe_booleen_ne_devient_pas_un_achat(self):
        self.verifie_rejet(self.fill(signe=True))

    def test_17_taille_nulle_ou_negative_refuse_la_fenetre(self):
        for taille in ("0", "-1"):
            self.verifie_rejet(self.fill(sz=taille), self.fill(tid=2))

    def test_18_identite_fill_exigee_et_conflit_ne_prend_pas_la_premiere_copie(self):
        self.verifie_rejet(self.fill(tid=None))
        self.verifie_rejet(self.fill(), self.fill(hash="autre", sz="2"))
        self.sources(fills=[self.fill(), self.fill(hash="autre")])
        r = R.executer(self.root, dire=lambda _: None, ecrire=False)
        self.assertEqual((r["rattrapees"], r["rejetees"]), (1, 0))

    def test_19_taille_ancre_invalide_ne_devient_pas_zero(self):
        self.sources(photos=[self.photo(T0, "indisponible"), self.photos[1]], fills=[self.fill()])
        with self.assertRaisesRegex(ValueError, "ancre"):
            R.executer(self.root, dire=lambda _: None, ecrire=False)

    def test_20_ancres_a_meme_heure_en_conflit_refusees(self):
        self.sources(photos=[self.photos[0], self.photo(T0, "2"), self.photos[1]], fills=[self.fill()])
        with self.assertRaisesRegex(ValueError, "contradictoires"):
            R.executer(self.root, dire=lambda _: None, ecrire=False)


if __name__ == "__main__":
    unittest.main()
