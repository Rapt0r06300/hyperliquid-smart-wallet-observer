"""18/12/2026, Florent : « l'objectif est de remplir le dépôt privé GitHub avec chaque seconde chaque tick chaque bougie
chaque donnée (l2, bbo etc ..) », puis « Oui » : l'envoi du labo met désormais le coffre et nos ticks au dépôt PRIVÉ.

Les nouvelles releases de nos données s'appellent « <release>.prive » (puis « .prive.suite2 »…), dans le dépôt privé :
le nom de release dit où est la pièce, l'index garde sa forme. Les anciennes pièces restent au dépôt public et se relisent
comme avant. Familles, jours, numérotation et retrait ne voient pas la marque (``tag_de_base``). Rien n'est supprimé du
dépôt public. Avant d'écrire au privé, l'envoi vérifie qu'il est bien privé, sans fork ni autre accès (comme dot)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
REPO = Path(os.environ.get("PRIVE_REPO") or RACINE)
for _p in (REPO / "src", REPO / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
COPIES = os.environ.get("PRIVE_COPIES")             # dossier de copies (coffre_en_ligne.py, donnees_vers_releases.py)
if COPIES:
    import hl_observer.datasets as _paquet

    _spec = importlib.util.spec_from_file_location("hl_observer.datasets.coffre_en_ligne",
                                                   Path(COPIES) / "coffre_en_ligne.py")
    CEL = importlib.util.module_from_spec(_spec)
    sys.modules["hl_observer.datasets.coffre_en_ligne"] = CEL
    _spec.loader.exec_module(CEL)
    _paquet.coffre_en_ligne = CEL
    MODULE = Path(COPIES) / "donnees_vers_releases.py"
else:
    from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402

    MODULE = REPO / "tools" / "donnees_vers_releases.py"
spec = importlib.util.spec_from_file_location("dvr_prive", MODULE)
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_prive"] = DV                       # une dataclass veut son module inscrit
spec.loader.exec_module(DV)
assert DV.CEL is CEL

PLACE = "okx_public_ws"
FLUX = f"runtime/data/market_ticks/{PLACE}/bbo/BTC-USDT-SWAP/shards"
A = f"{FLUX}/ticks.1795000000000-1795000001000.1.jsonl.gz"      # jour 2026-11-18
B = f"{FLUX}/ticks.1795000002000-1795000003000.2.jsonl.gz"      # même jour, arrivé après
PROPRIETAIRE = CEL.DEPOT_PRIVE.split("/")[0]


class FauxDepot:
    def __init__(self, depot: str | None) -> None:
        if depot is not None:
            self.depot = depot
        self.releases: dict[str, dict[str, dict]] = {}
        self.stock: dict[tuple[str, str], bytes] = {}
        self.renommes: list = []

    def pieces(self, tag):
        return self.releases.get(tag)

    def creer_release(self, tag, titre, notes):
        self.releases.setdefault(tag, {})

    def envoyer(self, tag, chemin):
        b = Path(chemin).read_bytes()
        self.releases[tag][Path(chemin).name] = {"taille": len(b), "digest": "sha256:" + hashlib.sha256(b).hexdigest(),
                                                 "id": len(self.stock) + 1}
        self.stock[(tag, Path(chemin).name)] = b

    def renommer_piece(self, identifiant, nom):
        self.renommes.append((identifiant, nom))

    def telecharger_piece(self, tag, nom, chemin):
        Path(chemin).write_bytes(self.stock[(tag, nom)])


def api_prive(depot=CEL.DEPOT_PRIVE, *, prive=True, forks=0, collaborateurs=(PROPRIETAIRE,), invitations=()):
    appels = []

    def api(chemin):
        appels.append(chemin)
        if chemin == f"repos/{depot}":
            return {"private": prive, "owner": {"login": PROPRIETAIRE}, "forks_count": forks}
        if chemin.startswith(f"repos/{depot}/collaborators"):
            return [{"login": x} for x in collaborateurs]
        if chemin.startswith(f"repos/{depot}/invitations"):
            return [{"id": 1, "invitee": {"login": x}} for x in invitations]
        raise AssertionError(chemin)
    api.appels = appels
    return api


def _poser(root: Path, rel: str, contenu: bytes) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(contenu)


def _routeur(public: FauxDepot | None, prive: FauxDepot, **k):
    return DV.GitHubDeuxDepots(public, prive, api=k.pop("api", api_prive()), **k)


# ------------------------------------------------------------------------------------------- le nom dit le dépôt
@pytest.mark.parametrize("tag, depot", [
    ("coffre-local-bbo", CEL.DEPOT), ("coffre-local-bbo.suite2", CEL.DEPOT), ("ticks-locaux-okx_public_ws", CEL.DEPOT),
    ("coffre-local-bbo.prive", CEL.DEPOT_PRIVE), ("ticks-locaux-okx_public_ws.prive.suite3", CEL.DEPOT_PRIVE),
    ("tiers-sqd_fills-2026-12", CEL.DEPOT_PRIVE), ("tiers-sqd_fills-2026-12.suite2", CEL.DEPOT_PRIVE),
])
def test_le_nom_de_release_dit_le_depot(tag, depot):
    assert CEL.depot_du_tag(tag) == depot


def test_la_marque_prive_ne_change_ni_la_famille_ni_le_jour_ni_les_suites():
    assert DV.tag_de_rang("coffre-local-bbo", 1, prive=True) == "coffre-local-bbo.prive"
    assert DV.tag_de_rang("coffre-local-bbo", 3, prive=True) == "coffre-local-bbo.prive.suite3"
    assert DV.tag_de_rang("coffre-local-bbo", 2) == "coffre-local-bbo.suite2"          # comme avant
    for tag in ("coffre-local-bbo.prive", "coffre-local-bbo.prive.suite3", "coffre-local-bbo.suite2"):
        assert DV.tag_de_base(tag) == "coffre-local-bbo"
        assert DV.cle_de_piece(tag, "bbo__2026-11-18__p4.tar") == ("coffre", "bbo", "2026-11-18")
    assert DV.cle_de_piece("ticks-locaux-okx_public_ws.prive", "bbo__2026-11-18__p2.tar") == (
        "ticks", "okx_public_ws/bbo", "2026-11-18")


# ----------------------------------------------------------------------------------------------- l'envoi
def test_nos_donnees_ne_partent_plus_au_depot_public(tmp_path):
    _poser(tmp_path, A, b"A" * 40)
    public = FauxDepot(CEL.DEPOT)
    b = DV.mettre_en_ligne(public, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert b["arrete"] and "privé" in b["arrete"] and public.releases == {}


def test_nos_donnees_partent_au_prive_sous_un_nom_marque_et_la_numerotation_continue(tmp_path):
    """Une pièce p1 déjà au public (ancien envoi) : le fichier neuf du même jour part au privé, en p2."""
    ancien = FauxDepot(None)                          # l'ancien envoi, avant le 18/12
    _poser(tmp_path, A, b"A" * 40)
    assert DV.mettre_en_ligne(ancien, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9),
                              tmp_path / "tmp")["envoyes"] == 1
    assert list(ancien.releases) == [f"ticks-locaux-{PLACE}"]
    _poser(tmp_path, B, b"B" * 30)
    prive = FauxDepot(CEL.DEPOT_PRIVE)
    paquets = DV.paquets_des_ticks(tmp_path, limite_octets=10**9)
    assert [(p.tag, p.nom, p.fichiers) for p in paquets] == [(f"ticks-locaux-{PLACE}", "bbo__2026-11-18__p2.tar", [B])]
    b = DV.mettre_en_ligne(_routeur(None, prive), tmp_path, paquets, tmp_path / "tmp")
    assert not b["problemes"] and not b["arrete"] and b["envoyes"] == 1
    assert prive.releases == {f"ticks-locaux-{PLACE}.prive": prive.releases[f"ticks-locaux-{PLACE}.prive"]}
    assert list(prive.releases[f"ticks-locaux-{PLACE}.prive"]) == ["bbo__2026-11-18__p2.tar"]
    lignes = [json.loads(x) for x in (tmp_path / CEL.INDEX_TICKS).read_text(encoding="utf-8").splitlines()]
    assert [x["tag"] for x in lignes] == [f"ticks-locaux-{PLACE}", f"ticks-locaux-{PLACE}.prive"]


def test_une_release_privee_pleine_passe_a_sa_suite_privee(tmp_path, monkeypatch):
    monkeypatch.setattr(DV, "PIECES_PAR_RELEASE_PLEINE", 1)
    prive = FauxDepot(CEL.DEPOT_PRIVE)
    prive.releases[f"ticks-locaux-{PLACE}.prive"] = {"bbo__2026-11-17__p1.tar": {"taille": 1, "digest": "sha256:0"}}
    _poser(tmp_path, A, b"A" * 40)
    b = DV.mettre_en_ligne(_routeur(None, prive), tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9),
                           tmp_path / "tmp")
    assert not b["problemes"] and b["envoyes"] == 1
    assert list(prive.releases[f"ticks-locaux-{PLACE}.prive.suite2"]) == ["bbo__2026-11-18__p1.tar"]


# ------------------------------------------------------------------------------------------- le client des deux dépôts
def test_le_client_lit_chaque_piece_dans_son_depot_et_n_ecrit_qu_au_prive(tmp_path):
    public, prive = FauxDepot(CEL.DEPOT), FauxDepot(CEL.DEPOT_PRIVE)
    public.releases["coffre-local-bbo"] = {"x": {}}
    prive.releases["coffre-local-bbo.prive"] = {"y": {}}
    prive.releases[DV.INDEX_TAG] = {"EN_LIGNE.ndjson": {}}
    gh = _routeur(public, prive)
    assert gh.depot == CEL.DEPOT_PRIVE
    assert gh.pieces("coffre-local-bbo") == {"x": {}} and gh.pieces("coffre-local-bbo.prive") == {"y": {}}
    assert gh.pieces(DV.INDEX_TAG) == {"EN_LIGNE.ndjson": {}}
    f = tmp_path / "p.tar"
    f.write_bytes(b"P")
    with pytest.raises(RuntimeError, match="public"):
        gh.envoyer("coffre-local-bbo", f)
    with pytest.raises(RuntimeError, match="public"):
        gh.creer_release("ticks-locaux-x", "t", "n")
    gh.creer_release("coffre-local-bbo.prive.suite2", "t", "n")
    gh.envoyer("coffre-local-bbo.prive.suite2", f)
    gh.renommer_piece(7, "EN_LIGNE.ndjson")
    assert public.releases == {"coffre-local-bbo": {"x": {}}} and public.stock == {}
    assert ("coffre-local-bbo.prive.suite2", "p.tar") in prive.stock and prive.renommes == [(7, "EN_LIGNE.ndjson")]


@pytest.mark.parametrize("defaut", [{"prive": False}, {"forks": 1}, {"collaborateurs": (PROPRIETAIRE, "quelquun")},
                                    {"invitations": ("quelquun",)}])
def test_rien_ne_part_si_le_depot_prive_n_est_plus_exclusif(tmp_path, defaut):
    prive = FauxDepot(CEL.DEPOT_PRIVE)
    _poser(tmp_path, A, b"A" * 40)
    b = DV.mettre_en_ligne(_routeur(None, prive, api=api_prive(**defaut)), tmp_path,
                           DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert b["arrete"] and "privé" in b["arrete"] and prive.releases == {} and prive.stock == {}


def test_sans_moyen_de_verifier_le_depot_prive_rien_ne_part(tmp_path):
    gh = DV.GitHubDeuxDepots(None, FauxDepot(CEL.DEPOT_PRIVE))      # un faux sans « _api »
    with pytest.raises(RuntimeError, match="privé"):
        gh.creer_release("coffre-local-bbo.prive", "t", "n")


def test_la_verification_du_depot_prive_n_a_lieu_qu_une_fois(tmp_path):
    api = api_prive()
    gh = _routeur(None, FauxDepot(CEL.DEPOT_PRIVE), api=api)
    gh.creer_release("coffre-local-bbo.prive", "t", "n")
    gh.creer_release("coffre-local-fills.prive", "t", "n")
    assert len(api.appels) == 3


def test_le_main_ecrit_au_prive_et_lit_aussi_le_public(monkeypatch):
    import collectes_cloud_vers_releases as CC

    vus = []

    class Gh(FauxDepot):
        def __init__(self, depot: str = CC.DEPOT) -> None:
            super().__init__(depot)
            vus.append(depot)

        def _api(self, chemin, *, paginer=False):
            return api_prive()(chemin)

    monkeypatch.setattr(CC, "GitHubParGh", Gh)
    gh = DV.client_github("ticks")
    assert sorted(vus) == sorted([CEL.DEPOT, CEL.DEPOT_PRIVE]) and gh.depot == CEL.DEPOT_PRIVE
    assert gh.public.depot == CEL.DEPOT and gh.prive.depot == CEL.DEPOT_PRIVE
    vus.clear()
    tiers = DV.client_github("tiers")
    assert vus == [CEL.DEPOT_PRIVE] and tiers.public is None
    with pytest.raises(RuntimeError):
        tiers.pieces("coffre-local-bbo")


# ------------------------------------------------------------------------------------------- relire, retirer, ramener
def test_bout_a_bout_envoi_verification_retrait_et_retour_avec_les_deux_depots(tmp_path, monkeypatch):
    """A part au public (ancien envoi), B au privé ; échantillon, retrait puis retour : chacune dans son dépôt."""
    public = FauxDepot(None)
    _poser(tmp_path, A, b"A" * 40)
    DV.mettre_en_ligne(public, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    public.depot = CEL.DEPOT
    _poser(tmp_path, B, b"B" * 30)
    prive = FauxDepot(CEL.DEPOT_PRIVE)
    gh = _routeur(public, prive)
    assert DV.mettre_en_ligne(gh, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9),
                              tmp_path / "tmp")["envoyes"] == 1
    v = DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1, index=DV.INDEX_TICKS)
    assert v["verifiees"] == 2 and v["ecarts"] == []
    r = DV.retirer(gh, tmp_path, faire=True, garder=lambda *_a: False, index=DV.INDEX_TICKS, dossier_tmp=tmp_path / "tmp")
    assert r["arrete"] is None and r["retires"] == 2 and not (tmp_path / A).exists() and not (tmp_path / B).exists()
    rendus = DV.restaurer(gh, tmp_path, [A, B], tmp_path / "tmp", DV.INDEX_TICKS)
    assert sorted(rendus) == [A, B] and (tmp_path / A).read_bytes() == b"A" * 40 and (tmp_path / B).read_bytes() == b"B" * 30


def test_le_labo_ramene_la_piece_privee_par_gh_et_l_ancienne_par_le_lien_public(tmp_path, monkeypatch):
    public = FauxDepot(None)
    _poser(tmp_path, A, b"A" * 40)
    DV.mettre_en_ligne(public, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    _poser(tmp_path, B, b"B" * 30)
    prive = FauxDepot(CEL.DEPOT_PRIVE)
    DV.mettre_en_ligne(_routeur(None, prive), tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9),
                       tmp_path / "tmp")
    (tmp_path / A).unlink()
    (tmp_path / B).unlink()
    https, gh_prive = [], []

    def par_https(tag, nom, chemin):
        https.append(tag)
        Path(chemin).write_bytes(public.stock[(tag, nom)])

    def par_gh(tag, nom, chemin):
        gh_prive.append(tag)
        Path(chemin).write_bytes(prive.stock[(tag, nom)])

    monkeypatch.setattr(CEL, "telecharger_https", par_https)
    monkeypatch.setattr(CEL, "telecharger_gh_prive", par_gh)
    bilan = CEL.ramener(tmp_path, [A, B], index=CEL.INDEX_TICKS, noter=False)
    assert sorted(bilan["rendus"]) == [A, B] and not bilan["refuses"]
    assert https == [f"ticks-locaux-{PLACE}"] and gh_prive == [f"ticks-locaux-{PLACE}.prive"]
