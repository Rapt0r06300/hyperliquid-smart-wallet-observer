"""COPIE DU DÉPÔT PUBLIC VERS LE PRIVÉ, rangée et vérifiée (20/12/2026).

Florent : « Tout doit être envoyé sur github proprement et rapidement », « Aucune famille oubliée ni aucun octet ».
Le dépôt public garde 2,6 To de NOS données (ticks, collectes cloud, campagnes d'octobre, capsules de secours). Ce qui
est vérifié ici :
- chaque pièce copiée a, au privé, l'empreinte que GitHub publie au public (sinon rien n'est inscrit) ;
- ticks et collectes cloud gardent leur nom de pièce, dans ``<release>.prive`` (le labo les lit déjà ainsi) ;
- les campagnes et capsules (des dizaines de petites pièces par release) partent en UNE archive par release, avec son
  manifeste, dans des releases rangées par famille et par mois : GitHub n'accepte qu'environ 500 créations par heure ;
- une reprise ne recopie rien ; un contenu différent sous le même nom n'est jamais écrasé ;
- rien ne part si le dépôt privé n'est pas confirmé ; un refus de rythme fait attendre, pas abandonner ;
- rien n'est supprimé au public.
"""
from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import copier_public_vers_prive as C  # noqa: E402
import donnees_vers_releases as DV  # noqa: E402

CEL = DV.CEL


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class FauxGH:
    def __init__(self, publics: dict[str, dict[str, bytes]]) -> None:
        self.publics = publics
        self.prives: dict[str, dict[str, bytes]] = {}
        self.envois: list[tuple[str, str]] = []
        self.prive_confirme = True
        self.refus_restants = 0
        self.telechargement_force: dict[tuple[str, str], bytes] = {}

    def _store(self, tag: str) -> dict[str, dict[str, bytes]]:
        return self.prives if CEL.depot_du_tag(tag) == CEL.DEPOT_PRIVE else self.publics

    def _ecriture(self, tag: str | None = None) -> None:
        if not self.prive_confirme:
            raise DV.DepotPasPrive("dépôt privé non confirmé")

    def pieces(self, tag: str):
        store = self._store(tag)
        if tag not in store:
            return None
        return {n: {"digest": "sha256:" + _sha(b), "taille": len(b), "id": f"{tag}/{n}"} for n, b in store[tag].items()}

    def telecharger_piece(self, tag: str, nom: str, chemin: Path) -> None:
        chemin.write_bytes(self.telechargement_force.get((tag, nom), self.publics[tag][nom]))

    def creer_release(self, tag: str, titre: str, notes: str) -> None:
        assert CEL.depot_du_tag(tag) == CEL.DEPOT_PRIVE, "jamais de création au public"
        self.prives.setdefault(tag, {})

    def envoyer(self, tag: str, chemin: Path) -> None:
        assert CEL.depot_du_tag(tag) == CEL.DEPOT_PRIVE, "jamais d'envoi au public"
        if self.refus_restants:
            self.refus_restants -= 1
            raise RuntimeError("HTTP 403: You have exceeded a secondary rate limit")
        self.prives[tag][chemin.name] = chemin.read_bytes()
        self.envois.append((tag, chemin.name))


def _releases(gh: FauxGH, dates: dict[str, str] | None = None) -> list[dict]:
    return [{"tag": t, "cree_le": (dates or {}).get(t, "2026-10-08T10:00:00Z")} for t in gh.publics]


def _copier(tmp_path, gh, **kw):
    kw.setdefault("pause_s", 0.0)
    kw.setdefault("dormir", lambda s: None)
    kw.setdefault("fils_lecture", 1)          # ordre déterministe ; les tests « plusieurs fils » les fixent eux-mêmes
    kw.setdefault("fils_envoi", 1)
    return C.copier(gh, tmp_path, tmp_path / "tmp", releases=_releases(gh, kw.pop("dates", None)), **kw)


def test_les_ticks_gardent_leur_nom_dans_la_release_privee_et_chaque_empreinte_est_verifiee(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-okx-2026-12": {"a.tar": b"A" * 10, "b.tar": b"B" * 7}})
    bilan = _copier(tmp_path, gh)
    assert gh.prives["ticks-locaux-okx-2026-12.prive"] == gh.publics["ticks-locaux-okx-2026-12"]
    assert bilan["copies"] == 2 and bilan["octets"] == 17 and not bilan["problemes"]
    recus = [json.loads(x) for x in (tmp_path / C.RECUS).read_text(encoding="utf-8").splitlines()]
    assert {(r["src"], r["nom"], r["dst"]) for r in recus} == {("ticks-locaux-okx-2026-12", "a.tar", "ticks-locaux-okx-2026-12.prive"),
                                                              ("ticks-locaux-okx-2026-12", "b.tar", "ticks-locaux-okx-2026-12.prive")}
    assert all(r["digest"] == "sha256:" + _sha(gh.publics[r["src"]][r["nom"]]) for r in recus)
    assert not list((tmp_path / "tmp").iterdir()), "rien ne reste sur le disque"


def test_une_reprise_ne_recopie_rien(tmp_path) -> None:
    gh = FauxGH({"collecte-cloud-x-2026-12": {"a.zip": b"1", "b.zip": b"22"}})
    _copier(tmp_path, gh)
    gh.envois.clear()
    bilan = _copier(tmp_path, gh)
    assert gh.envois == [] and bilan["deja"] == 2 and bilan["copies"] == 0


def test_une_piece_telechargee_differente_du_public_ne_part_pas(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"vrai"}})
    gh.telechargement_force[("ticks-locaux-x", "a.tar")] = b"abime"
    bilan = _copier(tmp_path, gh)
    assert gh.envois == [] and not (tmp_path / C.RECUS).exists()
    assert bilan["problemes"][0]["raison"] == "TELECHARGEMENT_DIFFERENT_DU_PUBLIC"


def test_deja_au_prive_identique_est_inscrit_et_un_autre_contenu_n_est_jamais_ecrase(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A", "b.tar": b"B"}})
    gh.prives["ticks-locaux-x.prive"] = {"a.tar": b"A", "b.tar": b"AUTRE"}
    bilan = _copier(tmp_path, gh)
    assert gh.envois == [] and bilan["repris"] == 1
    assert gh.prives["ticks-locaux-x.prive"]["b.tar"] == b"AUTRE"
    assert [p["raison"] for p in bilan["problemes"]] == ["NOM_PRIS_AU_PRIVE_PAR_UN_AUTRE_CONTENU"]


def test_une_campagne_part_en_une_archive_rangee_par_famille_et_par_mois_avec_son_manifeste(tmp_path) -> None:
    pieces = {f"packed-shards-{i:04d}.zip": bytes([i]) * (i + 3) for i in range(5)}
    pieces["RUN_MANIFEST.json"] = b'{"ok": true}'
    gh = FauxGH({"data-v2-campaign-market-7-2026100104-v7-u1": pieces})
    bilan = _copier(tmp_path, gh, dates={"data-v2-campaign-market-7-2026100104-v7-u1": "2026-10-01T05:00:00Z"})
    groupe = "archive-data-v2-campaign-2026-10.prive"
    assert list(gh.prives) == [groupe] and list(gh.prives[groupe]) == ["data-v2-campaign-market-7-2026100104-v7-u1.tar"]
    with tarfile.open(fileobj=io.BytesIO(gh.prives[groupe]["data-v2-campaign-market-7-2026100104-v7-u1.tar"])) as archive:
        manifeste = json.loads(archive.extractfile(C.MANIFESTE).read())
        assert manifeste["source"] == {"depot": CEL.DEPOT, "tag": "data-v2-campaign-market-7-2026100104-v7-u1"}
        assert {m["nom"]: m["digest"] for m in manifeste["pieces"]} == {n: "sha256:" + _sha(b) for n, b in pieces.items()}
        for nom, contenu in pieces.items():
            assert archive.extractfile(nom).read() == contenu, "chaque pièce, octet pour octet"
    assert bilan["copies"] == 1 and bilan["octets"] == sum(map(len, pieces.values()))


def test_une_archive_est_reproductible_donc_une_reprise_la_reconnait(tmp_path) -> None:
    gh = FauxGH({"alina-recovery-ee07": {"ALINA_RECOVERY_BUNDLE.part000.tar": b"x" * 50, "INDEX.json": b"{}"}})
    _copier(tmp_path / "a", gh)
    (tmp_path / "a" / C.RECUS).unlink()          # reçus perdus : la pièce déjà au privé doit être reconnue
    gh.envois.clear()
    bilan = _copier(tmp_path / "a", gh)
    assert gh.envois == [] and bilan["repris"] == 1


def test_une_grosse_release_est_coupee_en_parties_sous_la_limite_de_github(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(C, "LIMITE_ARCHIVE_O", 40)
    pieces = {f"p{i}.zip": bytes([65 + i]) * 15 for i in range(5)}
    gh = FauxGH({"alina-recovery-big": pieces})
    _copier(tmp_path, gh)
    noms = sorted(gh.prives["archive-alina-recovery-2026-10.prive"])
    assert noms == ["alina-recovery-big__p1.tar", "alina-recovery-big__p2.tar", "alina-recovery-big__p3.tar"]
    vus = {}
    for nom in noms:
        with tarfile.open(fileobj=io.BytesIO(gh.prives["archive-alina-recovery-2026-10.prive"][nom])) as archive:
            for m in json.loads(archive.extractfile(C.MANIFESTE).read())["pieces"]:
                vus[m["nom"]] = archive.extractfile(m["nom"]).read()
    assert vus == pieces, "toutes les pièces, une seule fois"


def test_une_release_privee_pleine_continue_dans_sa_suite(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(C, "PIECES_PAR_RELEASE", 2)
    gh = FauxGH({"ticks-locaux-x": {f"{c}.tar": c.encode() for c in "abcde"}})
    _copier(tmp_path, gh)
    assert {t: sorted(v) for t, v in gh.prives.items()} == {
        "ticks-locaux-x.prive": ["a.tar", "b.tar"], "ticks-locaux-x.prive.suite2": ["c.tar", "d.tar"],
        "ticks-locaux-x.prive.suite3": ["e.tar"]}
    assert all(CEL.depot_du_tag(t) == CEL.DEPOT_PRIVE for t in gh.prives)


def test_rien_ne_part_si_le_depot_prive_n_est_pas_confirme(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A"}})
    gh.prive_confirme = False
    bilan = _copier(tmp_path, gh)
    assert gh.envois == [] and "privé" in bilan["arrete"]


def test_un_refus_de_rythme_fait_attendre_puis_reprendre(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A", "b.tar": b"B"}})
    gh.refus_restants = 1
    attentes = []
    bilan = _copier(tmp_path, gh, dormir=attentes.append)
    assert attentes == [C.ATTENTE_RYTHME_S] and bilan["copies"] == 2 and bilan["arrete"] is None


def test_l_ordre_met_les_ticks_d_abord_et_ne_recopie_pas_le_coffre_deja_migre(tmp_path) -> None:
    gh = FauxGH({"alina-recovery-1": {"x": b"x"}, "data-v2-campaign-1": {"y": b"y"}, "coffre-local-bbo": {"z": b"z"},
                 "collecte-cloud-l2-2026-12": {"w": b"w"}, "ticks-locaux-okx-2026-12": {"v": b"v"}})
    ordre = [t["src"] for t in C.plan(_releases(gh))]
    assert ordre == ["ticks-locaux-okx-2026-12", "collecte-cloud-l2-2026-12", "data-v2-campaign-1", "alina-recovery-1"]


def test_une_limite_arrete_proprement(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {f"{c}.tar": c.encode() for c in "abc"}})
    bilan = _copier(tmp_path, gh, limite=2)
    assert len(gh.envois) == 2 and bilan["copies"] == 2
    assert not list((tmp_path / "tmp").iterdir()), "la pièce déjà téléchargée d'avance ne reste pas sur le disque"


@pytest.mark.parametrize("libre", [0])
def test_sans_place_sur_le_disque_rien_n_est_telecharge(tmp_path, libre) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A"}})
    bilan = _copier(tmp_path, gh, libre=lambda p: libre)
    assert gh.envois == [] and "disque" in bilan["arrete"]


def test_une_piece_abimee_a_l_arrivee_au_prive_n_est_pas_inscrite(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A" * 9}})
    vrai_envoyer = gh.envoyer

    def abime(tag, chemin):
        vrai_envoyer(tag, chemin)
        gh.prives[tag][chemin.name] = b"tronque"

    gh.envoyer = abime
    bilan = _copier(tmp_path, gh)
    assert bilan["copies"] == 0 and not (tmp_path / C.RECUS).exists()
    assert [p["raison"] for p in bilan["problemes"]] == ["EMPREINTE_DIFFERENTE_AU_PRIVE"]


def test_une_piece_abimee_au_telechargement_ne_part_pas_dans_une_archive(tmp_path) -> None:
    gh = FauxGH({"data-v2-campaign-z": {"a.zip": b"a" * 5, "b.zip": b"b" * 5}})
    gh.telechargement_force[("data-v2-campaign-z", "b.zip")] = b"abime"
    bilan = _copier(tmp_path, gh)
    assert gh.envois == [] and not (tmp_path / C.RECUS).exists()
    assert bilan["problemes"][0] == {"piece": "data-v2-campaign-z/b.zip", "raison": "TELECHARGEMENT_DIFFERENT_DU_PUBLIC"}


def test_la_liste_des_releases_publiques_retente_une_page_qui_echoue_et_s_arrete_a_la_page_vide() -> None:
    pages = {1: [{"tag": "a", "cree_le": "2026-10-01"}, {"tag": "b", "cree_le": "2026-10-02"}],
             2: [{"tag": "c", "cree_le": "2026-10-03"}], 3: []}
    appels = []

    def executer(page: int) -> str:
        appels.append(page)
        if page == 2 and appels.count(2) == 1:
            raise RuntimeError("HTTP 502: We couldn't respond to your request in time")
        return "\n".join(json.dumps(x) for x in pages[page])

    attentes = []
    assert [r["tag"] for r in C.releases_publiques(executer=executer, dormir=attentes.append)] == ["a", "b", "c"]
    assert appels == [1, 2, 2, 3] and len(attentes) == 1


def test_les_suites_publiques_et_les_pieces_deja_envoyees_par_le_labo_ne_font_jamais_deborder_une_release(
        tmp_path, monkeypatch) -> None:
    """L'envoi du labo dépose aussi ses nouveaux ticks dans ``<release>.prive`` : la copie prend la première release
    de la suite qui n'est pas pleine, et range les suites du public (``X.suite2``) dans celles du privé."""
    monkeypatch.setattr(C, "PIECES_PAR_RELEASE", 2)
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"a", "b.tar": b"b"}, "ticks-locaux-x.suite2": {"c.tar": b"c"}})
    gh.prives["ticks-locaux-x.prive"] = {"neuf.tar": b"n"}          # déjà là, envoyé par le labo
    _copier(tmp_path, gh)
    assert {t: sorted(v) for t, v in gh.prives.items()} == {
        "ticks-locaux-x.prive": ["a.tar", "neuf.tar"], "ticks-locaux-x.prive.suite2": ["b.tar", "c.tar"]}


class FauxDepot:
    """Un seul dépôt, comme ``GitHubParGh`` : la vraie aiguille ``GitHubDeuxDepots`` choisit entre deux."""

    def __init__(self, depot: str, releases: dict[str, dict[str, bytes]]) -> None:
        self.depot, self.releases = depot, releases

    def pieces(self, tag: str):
        if tag not in self.releases:
            return None
        return {n: {"digest": "sha256:" + _sha(b), "taille": len(b), "id": n} for n, b in self.releases[tag].items()}

    def telecharger_piece(self, tag: str, nom: str, chemin: Path) -> None:
        chemin.write_bytes(self.releases[tag][nom])

    def creer_release(self, tag: str, titre: str, notes: str) -> None:
        self.releases.setdefault(tag, {})

    def envoyer(self, tag: str, chemin: Path) -> None:
        self.releases[tag][chemin.name] = chemin.read_bytes()


def test_l_ancien_index_du_public_est_lu_au_public_meme_si_l_index_vivant_est_au_prive(tmp_path, monkeypatch) -> None:
    """``GitHubDeuxDepots`` lit l'index (``donnees-en-ligne-index``) au PRIVÉ : la copie doit lire la source au public."""
    monkeypatch.setattr(DV, "verifier_depot_prive", lambda api: None)
    public = FauxDepot(CEL.DEPOT, {DV.INDEX_TAG: {"ancien.ndjson.gz": b"public"}})
    prive = FauxDepot(CEL.DEPOT_PRIVE, {DV.INDEX_TAG: {"vivant.ndjson.gz": b"prive"}})
    gh = DV.GitHubDeuxDepots(public, prive, api=object())
    bilan = C.copier(gh, tmp_path, tmp_path / "tmp", releases=[{"tag": DV.INDEX_TAG, "cree_le": "2026-12-01T00:00:00Z"}],
                     pause_s=0.0, dormir=lambda s: None)
    assert prive.releases[DV.INDEX_TAG + ".prive"] == {"ancien.ndjson.gz": b"public"} and bilan["copies"] == 1
    assert prive.releases[DV.INDEX_TAG] == {"vivant.ndjson.gz": b"prive"} and public.releases[DV.INDEX_TAG] == {
        "ancien.ndjson.gz": b"public"}


def test_un_rate_passager_de_github_a_la_confirmation_fait_attendre_mais_un_vrai_refus_arrete_tout(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A"}})
    vraie = gh._ecriture
    rates = ["gh: Requires authentication (HTTP 401)"]

    def ecriture(tag=None):
        if rates:
            raise RuntimeError(rates.pop())
        return vraie(tag)

    gh._ecriture = ecriture
    attentes = []
    bilan = _copier(tmp_path, gh, dormir=attentes.append)
    assert bilan["copies"] == 1 and bilan["arrete"] is None and attentes[:1] == [C.ATTENTE_CONFIRMATION_S]

    gh2 = FauxGH({"ticks-locaux-y": {"a.tar": b"A"}})

    def pas_prive(tag=None):
        raise DV.DepotPasPrive("dépôt ouvert à d'autres comptes")

    gh2._ecriture = pas_prive
    attentes2 = []
    bilan2 = _copier(tmp_path / "b", gh2, dormir=attentes2.append)
    assert gh2.envois == [] and attentes2 == [] and "privé" in bilan2["arrete"]


def _envoi_attend(gh: FauxGH, piece_envoyee: str, telechargement_attendu: str) -> None:
    """L'envoi de ``piece_envoyee`` ne finit que si ``telechargement_attendu`` a commencé PENDANT cet envoi."""
    commence = threading.Event()
    vrai_tel, vrai_env = gh.telecharger_piece, gh.envoyer

    def tel(tag, nom, chemin):
        if nom == telechargement_attendu:
            commence.set()
        vrai_tel(tag, nom, chemin)

    def env(tag, chemin):
        if chemin.name == piece_envoyee and not commence.wait(5):
            raise AssertionError(f"{telechargement_attendu} n'a pas été téléchargé pendant l'envoi de {piece_envoyee}")
        vrai_env(tag, chemin)

    gh.telecharger_piece, gh.envoyer = tel, env


def test_la_piece_suivante_se_telecharge_pendant_l_envoi_de_la_precedente(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A" * 5, "b.tar": b"B" * 5}})
    _envoi_attend(gh, "a.tar", "b.tar")
    bilan = _copier(tmp_path, gh)
    assert bilan["copies"] == 2 and not bilan["problemes"]
    assert gh.prives["ticks-locaux-x.prive"] == {"a.tar": b"A" * 5, "b.tar": b"B" * 5}
    assert not list((tmp_path / "tmp").iterdir())


def test_l_archive_suivante_se_prepare_pendant_l_envoi_de_la_precedente(tmp_path) -> None:
    gh = FauxGH({"data-v2-campaign-1": {"x.zip": b"x" * 4}, "data-v2-campaign-2": {"y.zip": b"y" * 4}})
    _envoi_attend(gh, "data-v2-campaign-1.tar", "y.zip")
    bilan = _copier(tmp_path, gh)
    assert bilan["copies"] == 2 and not bilan["problemes"]
    assert sorted(gh.prives["archive-data-v2-campaign-2026-10.prive"]) == ["data-v2-campaign-1.tar",
                                                                          "data-v2-campaign-2.tar"]
    assert not list((tmp_path / "tmp").iterdir())


def test_un_envoi_qui_echoue_n_arrete_pas_les_autres_et_ne_laisse_rien_sur_le_disque(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A", "b.tar": b"B"}})
    vrai_env = gh.envoyer

    def env(tag, chemin):
        if chemin.name == "a.tar":
            raise RuntimeError("HTTP 502: connexion coupée")
        vrai_env(tag, chemin)

    gh.envoyer = env
    bilan = _copier(tmp_path, gh)
    assert gh.envois == [("ticks-locaux-x.prive", "b.tar")] and bilan["copies"] == 1
    assert [p["piece"] for p in bilan["problemes"]] == ["ticks-locaux-x.prive/a.tar"]
    assert not list((tmp_path / "tmp").iterdir())


def test_un_envoi_interrompu_reste_sans_empreinte_au_prive_la_piece_va_dans_la_suite_sans_rien_effacer(tmp_path) -> None:
    """20/12/2026 02:33 : une copie arrêtée en plein envoi a laissé au privé une pièce « commencée » (taille annoncée,
    AUCUNE empreinte) ; GitHub refuse un second envoi sous ce nom dans cette release. La pièce part dans la suite,
    rien n'est effacé, et le reçu dit où elle est."""
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A" * 9}})
    gh.prives["ticks-locaux-x.prive"] = {}
    vrai_pieces = gh.pieces

    def pieces(tag):
        p = vrai_pieces(tag)
        if tag == "ticks-locaux-x.prive":
            p = {**(p or {}), "a.tar": {"digest": None, "taille": 9, "id": "commence"}}
        return p

    gh.pieces = pieces
    bilan = _copier(tmp_path, gh)
    assert not bilan["problemes"] and bilan["copies"] == 1
    assert gh.prives["ticks-locaux-x.prive.suite2"] == {"a.tar": b"A" * 9}
    recu = json.loads((tmp_path / C.RECUS).read_text(encoding="utf-8"))
    assert recu["dst"] == "ticks-locaux-x.prive.suite2"


def test_deux_envois_partent_en_meme_temps(tmp_path) -> None:
    """20/12/2026 : un envoi plafonnait à 16-19 Mo/s et un téléchargement à 10-12 Mo/s : deux de chaque à la fois."""
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A" * 5, "b.tar": b"B" * 5}})
    b_commence = threading.Event()
    vrai_env = gh.envoyer

    def env(tag, chemin):
        if chemin.name == "b.tar":
            b_commence.set()
        elif not b_commence.wait(5):
            raise AssertionError("b.tar n'est pas parti pendant l'envoi de a.tar")
        vrai_env(tag, chemin)

    gh.envoyer = env
    bilan = _copier(tmp_path, gh, fils_lecture=2, fils_envoi=2)
    assert bilan["copies"] == 2 and not bilan["problemes"]


def test_avec_plusieurs_fils_chaque_piece_part_une_fois_et_aucune_release_ne_deborde(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(C, "PIECES_PAR_RELEASE", 3)
    noms = {f"{i:02d}.tar": bytes([65 + i]) * (i + 1) for i in range(10)}
    gh = FauxGH({"ticks-locaux-x": dict(noms)})
    vrai_env = gh.envoyer

    def env(tag, chemin):
        time.sleep(0.01 * (int(chemin.name[:2]) % 3))
        vrai_env(tag, chemin)

    gh.envoyer = env
    bilan = _copier(tmp_path, gh, fils_lecture=3, fils_envoi=3)
    assert bilan["copies"] == 10 and not bilan["problemes"]
    assert all(len(v) <= 3 for v in gh.prives.values()), {k: sorted(v) for k, v in gh.prives.items()}
    vus = [n for v in gh.prives.values() for n in v]
    assert sorted(vus) == sorted(noms) and {n: c for v in gh.prives.values() for n, c in v.items()} == noms
    assert len((tmp_path / C.RECUS).read_text(encoding="utf-8").splitlines()) == 10
    assert not list((tmp_path / "tmp").iterdir())


def test_la_limite_reste_exacte_avec_plusieurs_fils(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {f"{i}.tar": b"x" * (i + 1) for i in range(6)}})
    bilan = _copier(tmp_path, gh, limite=2, fils_lecture=2, fils_envoi=2)
    assert len(gh.envois) == 2 and bilan["copies"] == 2
    assert not list((tmp_path / "tmp").iterdir())


def test_une_piece_prete_ne_part_pas_si_les_envois_en_cours_atteignent_deja_la_limite(tmp_path) -> None:
    """Limite 2, deux envois. c.tar est en préparation AVANT que a et b partent, et n'est prête qu'une fois a.tar
    arrivée, pendant que b.tar est encore en route : c.tar ne part pas, la pièce en route compte déjà."""
    gh = FauxGH({"ticks-locaux-x": {f"{n}.tar": n.encode() * 3 for n in "abc"}})
    c_commence, a_envoye, b_part, troisieme = (threading.Event() for _ in range(4))
    vrai_tel, vrai_env = gh.telecharger_piece, gh.envoyer

    def tel(tag, nom, chemin):
        if nom == "a.tar":
            assert c_commence.wait(5)
        elif nom == "c.tar":
            c_commence.set()
            assert a_envoye.wait(5)
        vrai_tel(tag, nom, chemin)

    def env(tag, chemin):
        if chemin.name == "a.tar":
            assert b_part.wait(5)
            vrai_env(tag, chemin)
            a_envoye.set()
            return
        if chemin.name == "b.tar":
            b_part.set()
            troisieme.wait(5)                          # b.tar reste en route ; un 3e envoi le libérerait
        else:
            troisieme.set()
        vrai_env(tag, chemin)

    gh.telecharger_piece, gh.envoyer = tel, env
    bilan = _copier(tmp_path, gh, limite=2, fils_lecture=3, fils_envoi=2)
    assert sorted(n for _, n in gh.envois) == ["a.tar", "b.tar"] and bilan["copies"] == 2
    assert not bilan["problemes"]
    assert not list((tmp_path / "tmp").iterdir())


@pytest.mark.parametrize("envoi_du_labo, attendu", [(False, 12.0), (True, C.PAUSE_PENDANT_ENVOI_S)])
def test_pendant_un_envoi_du_labo_la_copie_espace_ses_envois_pour_partager_la_limite_de_github(
        tmp_path, envoi_du_labo, attendu) -> None:
    """20/12/2026 : la copie (12 s) et l'envoi du labo (12 s) partagent la limite de GitHub (~500 créations par heure).
    Un refus arrête net l'envoi des données locales : pendant qu'il tourne, la copie espace ses débuts d'envoi."""
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A", "b.tar": b"B", "c.tar": b"C"}})
    horloge, attentes = [0.0], []

    def dormir(s):
        attentes.append(s)
        horloge[0] += s

    bilan = _copier(tmp_path, gh, pause_s=12.0, dormir=dormir, horloge=lambda: horloge[0],
                    envoi_du_labo=lambda: envoi_du_labo)
    assert bilan["copies"] == 3
    assert attentes == [attendu, attendu]


def test_la_copie_cede_processeur_et_disque_aux_collecteurs_avant_tout(tmp_path, monkeypatch) -> None:
    """20/12/2026 05:25 : relancée, la copie tournait en priorité disque normale (2) pendant que l'envoi du labo cédait
    tout (processeur basse, disque très basse). Elle cède désormais d'elle-même, avant la moindre lecture."""
    vus: list[str] = []
    monkeypatch.setattr(C, "ceder_aux_collecteurs", lambda: vus.append("cédé"))
    monkeypatch.setattr(C, "releases_publiques", lambda **_k: vus.append("liste") or (_ for _ in ()).throw(SystemExit(0)))
    with pytest.raises(SystemExit):
        C.main(["--racine", str(tmp_path), "--faire"])
    assert vus == ["cédé", "liste"]


def test_la_liste_des_releases_publiques_reprend_son_cache_des_qu_une_page_est_toute_connue(tmp_path) -> None:
    """20/12/2026 05:31 : chaque lancement relisait les 5 769 releases publiques (≈ 190 pages, 8 min). Le dépôt public
    ne reçoit plus rien depuis le 18/12 : la liste est gardée sur le disque ; une relecture s'arrête à la première page
    déjà toute connue (GitHub liste les plus récentes d'abord)."""
    def r(tag):
        return {"tag": tag, "cree_le": "2026-10-08T10:00:00Z"}

    pages, appels = {1: [r("c"), r("b")], 2: [r("a")], 3: []}, []

    def executer(page):
        appels.append(page)
        return "\n".join(json.dumps(x) for x in pages[page])

    cache = tmp_path / "RELEASES_PUBLIQUES.ndjson"
    assert [x["tag"] for x in C.releases_publiques(executer=executer, cache=cache)] == ["c", "b", "a"]
    assert appels == [1, 2, 3]
    pages, appels[:] = {1: [r("d"), r("c")], 2: [r("b"), r("a")], 3: []}, []      # une release de plus : « d »
    assert [x["tag"] for x in C.releases_publiques(executer=executer, cache=cache)] == ["d", "c", "b", "a"]
    assert appels == [1, 2]
    appels.clear()
    assert [x["tag"] for x in C.releases_publiques(executer=executer, cache=cache)] == ["d", "c", "b", "a"]
    assert appels == [1]
    cache.write_text("pas du json\n", encoding="utf-8")                           # cache abîmé : tout est relu
    appels.clear()
    assert [x["tag"] for x in C.releases_publiques(executer=executer, cache=cache)] == ["d", "c", "b", "a"]
    assert appels == [1, 2, 3]
