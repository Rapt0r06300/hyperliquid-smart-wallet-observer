"""Une taille identique ne suffit pas à prouver la synchronisation d'un shard."""

import hashlib
import json

from tools import donnees_vers_releases as publications


def test_un_contenu_modifie_a_taille_egale_part_dans_une_nouvelle_piece(tmp_path):
    relatif = "runtime/shard.jsonl.zst"
    fichier = tmp_path / relatif
    fichier.parent.mkdir(parents=True)
    fichier.write_bytes(b"ancienne")
    index = tmp_path / publications.INDEX
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps({
        "tag": "coffre-local-bbo", "piece": "bbo__2026-12-15__p1.tar",
        "fichiers": [{"chemin": relatif, "octets": 8, "sha256": hashlib.sha256(b"ancienne").hexdigest()}],
    }) + "\n", encoding="utf-8")
    groupes = {("coffre-local-bbo", "bbo__2026-12-15"): [(relatif, 8)]}
    assert publications._paquets_neufs(tmp_path, groupes, 100) == []

    fichier.write_bytes(b"nouvelle")
    (paquet,) = publications._paquets_neufs(tmp_path, groupes, 100)
    assert paquet.nom == "bbo__2026-12-15__p2.tar"
    assert paquet.fichiers == [relatif]


def test_une_empreinte_absente_ne_valide_pas_la_copie(tmp_path):
    relatif = "shard"
    (tmp_path / relatif).write_bytes(b"abc")
    index = tmp_path / publications.INDEX
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps({
        "tag": "coffre-local-bbo", "piece": "bbo__jour__p1.tar",
        "fichiers": [{"chemin": relatif, "octets": 3}],
    }) + "\n", encoding="utf-8")
    groupes = {("coffre-local-bbo", "bbo__jour"): [(relatif, 3)]}
    assert len(publications._paquets_neufs(tmp_path, groupes, 100)) == 1


class ReleasesSansEcrasement:
    def __init__(self):
        self.pieces_par_nom = {}
        self.numero = 0
        self.echec_promotion = False

    def pieces(self, _tag):
        return {nom: dict(piece) for nom, piece in self.pieces_par_nom.items()}

    def envoyer(self, _tag, chemin):
        if chemin.name in self.pieces_par_nom:
            raise RuntimeError("nom déjà présent")
        self.numero += 1
        self.pieces_par_nom[chemin.name] = {
            "id": self.numero, "digest": "sha256:" + hashlib.sha256(chemin.read_bytes()).hexdigest()
        }

    def renommer_piece(self, identifiant, nom):
        if nom in self.pieces_par_nom:
            raise RuntimeError("nom déjà présent")
        if self.echec_promotion and nom == "index.ndjson" and identifiant == 2:
            raise RuntimeError("promotion interrompue")
        ancien = next(n for n, p in self.pieces_par_nom.items() if p["id"] == identifiant)
        self.pieces_par_nom[nom] = self.pieces_par_nom.pop(ancien)


def test_publication_index_conserve_ancienne_version_et_supporte_les_relances(tmp_path):
    gh = ReleasesSansEcrasement()
    index = tmp_path / "index.ndjson"
    index.write_bytes(b"premier")
    assert publications.publier_index(gh, tmp_path, index)
    assert publications.publier_index(gh, tmp_path, index)
    assert gh.numero == 1
    index.write_bytes(b"second")
    assert publications.publier_index(gh, tmp_path, index)
    assert gh.pieces_par_nom["index.ndjson"]["id"] == 2
    assert gh.pieces_par_nom["index.ndjson.archive-1"]["id"] == 1


def test_echec_de_promotion_restaure_le_nom_sans_effacer(tmp_path):
    import pytest

    gh = ReleasesSansEcrasement()
    index = tmp_path / "index.ndjson"
    index.write_bytes(b"premier")
    assert publications.publier_index(gh, tmp_path, index)
    index.write_bytes(b"second")
    gh.echec_promotion = True
    with pytest.raises(RuntimeError, match="promotion interrompue"):
        publications.publier_index(gh, tmp_path, index)
    assert gh.pieces_par_nom["index.ndjson"]["id"] == 1
    assert len(gh.pieces_par_nom) == 2
    gh.echec_promotion = False
    assert publications.publier_index(gh, tmp_path, index)
    assert gh.numero == 2
