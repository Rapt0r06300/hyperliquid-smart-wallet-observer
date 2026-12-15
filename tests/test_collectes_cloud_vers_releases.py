"""Les collectes cloud (artefacts GitHub Actions, effacés après 14 jours) sont copiées dans des releases permanentes,
chaque paquet vérifié par son empreinte avant ET après l'envoi ; le labo peut ensuite les relire à la demande."""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ccvr", RACINE / "tools" / "collectes_cloud_vers_releases.py")
CC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(CC)


def _sha(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()


class FauxGitHub:
    """Imite juste ce que l'outil demande à GitHub ; garde la trace de chaque envoi."""

    def __init__(self, artefacts, *, abime=(), digest_distant_faux=()):
        self.artefacts = artefacts            # run_id -> liste de dicts (name, id, digest, expired, contenu)
        self.releases: dict[str, dict[str, dict]] = {}
        self.envois: list[tuple[str, str]] = []
        self.abime, self.digest_distant_faux = set(abime), set(digest_distant_faux)

    def runs(self, workflow, depuis):
        return [{"id": rid, "cree": "2026-12-02T10:00:00Z", "workflow": workflow} for rid in self.artefacts
                if str(rid).startswith(workflow[:3])]

    def artefacts_du_run(self, run_id):
        return [{k: v for k, v in a.items() if k != "contenu"} for a in self.artefacts[run_id]]

    def telecharger_artefact(self, artefact_id, chemin: Path):
        for liste in self.artefacts.values():
            for a in liste:
                if a["id"] == artefact_id:
                    chemin.write_bytes(a["contenu"] + (b"!" if artefact_id in self.abime else b""))
                    return
        raise AssertionError("artefact inconnu")

    def pieces(self, tag):
        return self.releases.get(tag)

    def creer_release(self, tag, titre, notes):
        self.releases.setdefault(tag, {})

    def envoyer(self, tag, chemin: Path):
        donnees = chemin.read_bytes()
        digest = "sha256:" + "0" * 64 if chemin.name in self.digest_distant_faux else _sha(donnees)
        self.releases[tag][chemin.name] = {"taille": len(donnees), "digest": digest}
        self.envois.append((tag, chemin.name))


def _art(nom, aid, contenu, expired=False):
    return {"name": nom, "id": aid, "digest": _sha(contenu), "expired": expired, "contenu": contenu}


def test_un_paquet_neuf_est_copie_dans_la_release_du_mois_et_verifie(tmp_path):
    gh = FauxGitHub({"cop1": [_art("l2-shard-0", 11, b"carnets")]})
    bilan = CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path)
    tag = "collecte-cloud-copy-vault-l2-lanes-2026-12"
    assert gh.envois == [(tag, "copy-vault-l2-lanes__cop1__l2-shard-0.zip")]
    assert bilan["archives"] == 1 and bilan["refuses"] == 0
    assert not list(tmp_path.iterdir())                     # rien ne reste sur le disque


def test_un_paquet_deja_archive_identique_n_est_pas_renvoye(tmp_path):
    gh = FauxGitHub({"cop1": [_art("l2-shard-0", 11, b"carnets")]})
    CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path)
    bilan = CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path)
    assert len(gh.envois) == 1 and bilan["deja"] == 1 and bilan["archives"] == 0


def test_un_paquet_recu_different_de_son_empreinte_n_est_jamais_envoye(tmp_path):
    gh = FauxGitHub({"cop1": [_art("l2-shard-0", 11, b"carnets")]}, abime={11})
    bilan = CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path)
    assert gh.envois == [] and bilan["refuses"] == 1
    assert bilan["problemes"][0]["raison"] == "EMPREINTE_DIFFERENTE_AU_TELECHARGEMENT"


def test_un_envoi_que_github_ne_restitue_pas_identique_est_signale(tmp_path):
    gh = FauxGitHub({"cop1": [_art("l2-shard-0", 11, b"carnets")]},
                    digest_distant_faux={"copy-vault-l2-lanes__cop1__l2-shard-0.zip"})
    bilan = CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path)
    assert bilan["archives"] == 0 and bilan["problemes"][0]["raison"] == "EMPREINTE_DIFFERENTE_SUR_GITHUB"


def test_les_paquets_de_couverture_et_les_paquets_expires_sont_ignores(tmp_path):
    gh = FauxGitHub({"cop1": [_art("coverage-l2-shard-0", 12, b"c"), _art("l2-shard-1", 13, b"x", expired=True)]})
    bilan = CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path)
    assert gh.envois == [] and bilan["vus"] == 0


def test_sans_faire_rien_n_est_envoye_mais_le_plan_est_dit(tmp_path):
    gh = FauxGitHub({"cop1": [_art("l2-shard-0", 11, b"carnets")]})
    bilan = CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path, faire=False)
    assert gh.envois == [] and bilan["a_archiver"] == 1


def test_le_labo_rapatrie_une_piece_archivee_et_la_refuse_si_elle_differe(tmp_path):
    gh = FauxGitHub({"cop1": [_art("l2-shard-0", 11, b"carnets")]})
    CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path)
    tag, nom = gh.envois[0]

    def telecharger_piece(tag_, nom_, chemin):
        chemin.write_bytes(b"carnets")

    gh.telecharger_piece = telecharger_piece
    chemin = CC.rapatrier(gh, tag, nom, tmp_path / "cache")
    assert chemin.read_bytes() == b"carnets"

    gh.telecharger_piece = lambda t, n, c: c.write_bytes(b"autre chose")
    with pytest.raises(CC.PieceRefusee):
        CC.rapatrier(gh, tag, nom, tmp_path / "cache2")
    assert not (tmp_path / "cache2" / nom).exists()


def test_un_refus_pour_rythme_de_github_arrete_tout_sans_insister(tmp_path):
    gh = FauxGitHub({"cop1": [_art("l2-shard-0", 11, b"a"), _art("l2-shard-1", 12, b"b"), _art("l2-shard-2", 13, b"c")]})
    telecharges = []

    def envoyer(tag, chemin):
        raise RuntimeError("HTTP 403: You have exceeded a secondary rate limit")

    vrai = gh.telecharger_artefact
    gh.telecharger_artefact = lambda aid, ch: (telecharges.append(aid), vrai(aid, ch))
    gh.envoyer = envoyer
    bilan = CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path)
    assert telecharges == [11] and "rate limit" in bilan["arrete"]


def test_les_envois_sont_espaces(tmp_path):
    gh = FauxGitHub({"cop1": [_art("l2-shard-0", 11, b"a"), _art("l2-shard-1", 12, b"b")]})
    pauses = []
    CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path, pause_s=7, dormir=pauses.append)
    assert pauses == [7, 7] and len(gh.envois) == 2


def _zip(contenu: dict[str, bytes]) -> bytes:
    import io
    import zipfile
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        for nom, octets in contenu.items():
            z.writestr(nom, octets)
    return tampon.getvalue()


class FauxGitHubFenetre(FauxGitHub):
    def __init__(self, artefacts, dates):
        super().__init__(artefacts)
        self.dates, self.telecharges = dates, []

    def runs(self, workflow, depuis):
        return [{"id": rid, "cree": self.dates[rid], "workflow": workflow} for rid in self.artefacts
                if self.dates[rid][:10] >= depuis]

    def telecharger_artefact(self, artefact_id, chemin):
        self.telecharges.append(("artefact", artefact_id))
        super().telecharger_artefact(artefact_id, chemin)

    def telecharger_piece(self, tag, nom, chemin):
        self.telecharges.append(("piece", nom))
        chemin.write_bytes(self.stock[(tag, nom)])

    def envoyer(self, tag, chemin):
        self.stock = getattr(self, "stock", {})
        self.stock[(tag, chemin.name)] = chemin.read_bytes()
        super().envoyer(tag, chemin)


def test_la_fenetre_prend_l_archive_sinon_l_artefact_vivant_et_deballe(tmp_path):
    z1, z2 = _zip({"copy_vault_l2_lane.jsonl": b'{"a":1}\n'}), _zip({"copy_vault_l2_lane.jsonl": b'{"b":2}\n'})
    gh = FauxGitHubFenetre({"cop1": [_art("l2-shard-0", 11, z1)], "cop2": [_art("l2-shard-0", 21, z2)]},
                           {"cop1": "2026-12-03T10:00:00Z", "cop2": "2026-12-05T10:00:00Z"})
    CC.archiver(gh, ["copy-vault-l2-lanes"], depuis="2026-12-01", dossier=tmp_path / "a")
    gh.artefacts["cop1"][0]["expired"] = True                      # l'artefact du 3/12 a disparu, l'archive reste
    gh.releases["collecte-cloud-copy-vault-l2-lanes-2026-12"].pop("copy-vault-l2-lanes__cop2__l2-shard-0.zip")
    gh.telecharges.clear()
    bilan = CC.rapatrier_fenetre(gh, "copy-vault-l2-lanes", depuis="2026-12-01", dossier=tmp_path / "f")
    assert sorted(gh.telecharges) == [("artefact", 21), ("piece", "copy-vault-l2-lanes__cop1__l2-shard-0.zip")]
    assert (tmp_path / "f/copy-vault-l2-lanes__cop1__l2-shard-0/copy_vault_l2_lane.jsonl").read_bytes() == b'{"a":1}\n'
    assert (tmp_path / "f/copy-vault-l2-lanes__cop2__l2-shard-0/copy_vault_l2_lane.jsonl").read_bytes() == b'{"b":2}\n'
    assert len(bilan["dossiers"]) == 2 and bilan["refuses"] == [] and not list((tmp_path / "f").glob("*.zip"))


def test_la_fenetre_respecte_ses_bornes(tmp_path):
    z = _zip({"x.jsonl": b"1\n"})
    gh = FauxGitHubFenetre({"cop1": [_art("l2-shard-0", 11, z)], "cop2": [_art("l2-shard-0", 21, z)]},
                           {"cop1": "2026-12-03T10:00:00Z", "cop2": "2026-12-05T10:00:00Z"})
    bilan = CC.rapatrier_fenetre(gh, "copy-vault-l2-lanes", depuis="2026-12-04", jusqu_a="2026-12-05",
                                 dossier=tmp_path / "f")
    assert gh.telecharges == [("artefact", 21)] and len(bilan["dossiers"]) == 1


def test_un_artefact_vivant_abime_est_refuse_et_rien_n_est_deballe(tmp_path):
    z = _zip({"x.jsonl": b"1\n"})
    gh = FauxGitHubFenetre({"cop1": [_art("l2-shard-0", 11, z)]}, {"cop1": "2026-12-03T10:00:00Z"})
    gh.abime = {11}
    bilan = CC.rapatrier_fenetre(gh, "copy-vault-l2-lanes", depuis="2026-12-01", dossier=tmp_path / "f")
    assert bilan["dossiers"] == [] and bilan["refuses"][0]["piece"] == "copy-vault-l2-lanes__cop1__l2-shard-0.zip"
    assert not list((tmp_path / "f").iterdir())


def test_un_zip_qui_veut_ecrire_hors_de_son_dossier_est_refuse(tmp_path):
    z = _zip({"../../evade.txt": b"x"})
    gh = FauxGitHubFenetre({"cop1": [_art("l2-shard-0", 11, z)]}, {"cop1": "2026-12-03T10:00:00Z"})
    bilan = CC.rapatrier_fenetre(gh, "copy-vault-l2-lanes", depuis="2026-12-01", dossier=tmp_path / "f")
    assert bilan["dossiers"] == [] and not (tmp_path / "evade.txt").exists()
