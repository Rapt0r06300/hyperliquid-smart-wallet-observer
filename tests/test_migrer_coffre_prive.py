"""18/12/2026, Florent : « Oui » à « je copie aussi au dépôt privé les 30 anciennes releases ``coffre-local`` du dépôt
public, en vérifiant chaque empreinte, sans rien supprimer du public ».

``tools/migrer_coffre_prive.py`` reprend, pièce par pièce, chaque pièce du coffre que l'index
(``runtime/donnees_en_ligne/EN_LIGNE.ndjson``) dit au dépôt PUBLIC, et la recopie au dépôt PRIVÉ, dans
« <release>.prive », sous le même nom : là où l'envoi du labo met désormais les nouvelles. Chaque pièce est vérifiée
trois fois (empreinte publique = index ; octets téléchargés = index ; empreinte privée = index) avant qu'un reçu soit
écrit. Rien n'est supprimé du dépôt public, rien n'est retiré du disque, l'index n'est pas modifié."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import random
import sys
import time
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
REPO = Path(os.environ.get("MIGR_REPO") or RACINE)
for _p in (REPO / "src", REPO / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
MODULE = Path(os.environ.get("MIGR_MODULE") or REPO / "tools" / "migrer_coffre_prive.py")
_spec = importlib.util.spec_from_file_location("migrer_coffre_prive_teste", MODULE)
M = importlib.util.module_from_spec(_spec)
sys.modules["migrer_coffre_prive_teste"] = M
_spec.loader.exec_module(M)
DV, CEL = M.DV, M.CEL

PROPRIETAIRE = CEL.DEPOT_PRIVE.split("/")[0]


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class FauxDepot:
    def __init__(self, depot: str) -> None:
        self.depot = depot
        self.releases: dict[str, dict[str, dict]] = {}
        self.stock: dict[tuple[str, str], bytes] = {}
        self.appels: list[tuple] = []
        self.refus: str | None = None
        self.corrompre_au_telechargement = False

    def mettre(self, tag: str, nom: str, b: bytes) -> None:
        self.releases.setdefault(tag, {})[nom] = {"taille": len(b), "digest": "sha256:" + sha(b),
                                                  "id": 1000 + len(self.stock)}
        self.stock[(tag, nom)] = b

    def pieces(self, tag):
        self.appels.append(("pieces", tag))
        return None if tag not in self.releases else dict(self.releases[tag])

    def creer_release(self, tag, titre, notes):
        self.appels.append(("creer_release", tag))
        self.releases.setdefault(tag, {})

    def envoyer(self, tag, chemin):
        self.appels.append(("envoyer", tag, Path(chemin).name))
        if self.refus:
            raise RuntimeError(self.refus)
        self.mettre(tag, Path(chemin).name, Path(chemin).read_bytes())

    def renommer_piece(self, identifiant, nom):
        raise AssertionError("jamais de renommage")

    def telecharger_piece(self, tag, nom, chemin):
        self.appels.append(("telecharger", tag, nom))
        b = self.stock[(tag, nom)]
        Path(chemin).write_bytes(b + b"X" if self.corrompre_au_telechargement else b)


def api_prive(*, prive=True, forks=0, collaborateurs=(PROPRIETAIRE,), invitations=()):
    def api(chemin):
        depot = CEL.DEPOT_PRIVE
        if chemin == f"repos/{depot}":
            return {"private": prive, "owner": {"login": PROPRIETAIRE}, "forks_count": forks}
        if chemin.startswith(f"repos/{depot}/collaborators"):
            return [{"login": x} for x in collaborateurs]
        if chemin.startswith(f"repos/{depot}/invitations"):
            return list(invitations)
        raise AssertionError(chemin)
    return api


BBO_1 = b"bbo du 1er octobre" * 50
BBO_2A, BBO_2B = b"premier morceau " * 40, b"second morceau " * 30
CANDLE = b"bougies" * 20
TIERS = b"jamais au public"


def ecrire_index(root: Path, lignes: list[dict]) -> None:
    chemin = root / DV.INDEX
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with open(chemin, "w", encoding="utf-8", newline="\n") as f:
        for ligne in lignes:
            f.write(json.dumps(ligne) + "\n")


def ligne(tag, piece, contenu=None, morceaux=None):
    if morceaux:
        tout = b"".join(b for _, b in morceaux)
        return {"tag": tag, "piece": piece, "sha256_piece": sha(tout), "taille_piece": len(tout), "fichiers": [],
                "morceaux": [{"nom": n, "sha256": sha(b), "taille": len(b)} for n, b in morceaux]}
    return {"tag": tag, "piece": piece, "sha256_piece": sha(contenu), "taille_piece": len(contenu), "fichiers": []}


@pytest.fixture
def monde(tmp_path):
    root = tmp_path / "racine"
    public, prive = FauxDepot(CEL.DEPOT), FauxDepot(CEL.DEPOT_PRIVE)
    public.mettre("coffre-local-bbo", "bbo__2026-10-01__p1.tar", BBO_1)
    public.mettre("coffre-local-bbo", "bbo__2026-10-02__p1.tar.001", BBO_2A)
    public.mettre("coffre-local-bbo", "bbo__2026-10-02__p1.tar.002", BBO_2B)
    public.mettre("coffre-local-candle.suite2", "candle__2026-10-01__p1.tar", CANDLE)
    prive.mettre("coffre-local-bbo.prive", "bbo__2026-12-18__p1.tar", b"nouvelle piece deja envoyee au prive")
    ecrire_index(root, [
        ligne("coffre-local-bbo", "bbo__2026-10-01__p1.tar", BBO_1),
        ligne("coffre-local-bbo", "bbo__2026-10-02__p1.tar",
              morceaux=[("bbo__2026-10-02__p1.tar.001", BBO_2A), ("bbo__2026-10-02__p1.tar.002", BBO_2B)]),
        ligne("coffre-local-candle.suite2", "candle__2026-10-01__p1.tar", CANDLE),
        ligne("coffre-local-bbo.prive", "bbo__2026-12-18__p1.tar", b"nouvelle piece deja envoyee au prive"),
    ])
    gh = DV.GitHubDeuxDepots(public, prive, api=api_prive())
    return root, public, prive, gh, tmp_path / "tmp"


def copier(monde, **kw):
    root, _, _, gh, tmp = monde
    kw.setdefault("pause_s", 0.0)
    kw.setdefault("libre", lambda _p: 10**15)
    return M.copier(gh, root, tmp, **kw)


def recus(root):
    chemin = root / M.RECUS
    return [json.loads(x) for x in chemin.read_text(encoding="utf-8").splitlines()] if chemin.exists() else []


def test_seules_nos_pieces_du_depot_public_sont_a_copier_dans_leur_release_prive(monde):
    root = monde[0]
    morceaux, problemes = M.plan(root)
    assert problemes == []
    assert [(m["tag_source"], m["tag_prive"], m["nom"]) for m in morceaux] == [
        ("coffre-local-bbo", "coffre-local-bbo.prive", "bbo__2026-10-01__p1.tar"),
        ("coffre-local-bbo", "coffre-local-bbo.prive", "bbo__2026-10-02__p1.tar.001"),
        ("coffre-local-bbo", "coffre-local-bbo.prive", "bbo__2026-10-02__p1.tar.002"),
        ("coffre-local-candle.suite2", "coffre-local-candle.prive.suite2", "candle__2026-10-01__p1.tar"),
    ]
    assert morceaux[0]["sha256"] == sha(BBO_1) and morceaux[0]["taille"] == len(BBO_1)


def test_le_nom_prive_garde_la_famille_et_le_rang_et_refuse_le_reste():
    assert M.tag_prive_de("coffre-local-bbo") == "coffre-local-bbo.prive"
    assert M.tag_prive_de("coffre-local-bbo.suite3") == "coffre-local-bbo.prive.suite3"
    for tag in ("coffre-local-bbo.prive", "tiers-cryptohftdata-2026-12", "ticks-locaux-okx_public_ws"):
        with pytest.raises(ValueError):
            M.tag_prive_de(tag)
    assert DV.tag_de_base(M.tag_prive_de("coffre-local-bbo.suite3")) == "coffre-local-bbo"
    assert CEL.depot_du_tag(M.tag_prive_de("coffre-local-bbo.suite3")) == CEL.DEPOT_PRIVE


def test_chaque_piece_est_copiee_au_prive_a_l_identique_et_rien_n_est_supprime_du_public(monde):
    root, public, prive, _, tmp = monde
    avant_public = {k: dict(v) for k, v in public.releases.items()}
    bilan = copier(monde)
    assert bilan["arrete"] is None and bilan["problemes"] == []
    assert bilan["copies"] == 4 and bilan["octets"] == len(BBO_1) + len(BBO_2A) + len(BBO_2B) + len(CANDLE)
    assert prive.stock[("coffre-local-bbo.prive", "bbo__2026-10-01__p1.tar")] == BBO_1
    assert prive.stock[("coffre-local-bbo.prive", "bbo__2026-10-02__p1.tar.001")] == BBO_2A
    assert prive.stock[("coffre-local-bbo.prive", "bbo__2026-10-02__p1.tar.002")] == BBO_2B
    assert prive.stock[("coffre-local-candle.prive.suite2", "candle__2026-10-01__p1.tar")] == CANDLE
    assert public.releases == avant_public                                  # rien supprimé ni ajouté au public
    assert not [a for a in public.appels if a[0] in ("envoyer", "creer_release")]
    assert [p.name for p in tmp.iterdir()] == []                            # aucune copie de travail laissée
    r = recus(root)
    assert [(x["tag_source"], x["nom"], x["tag_prive"]) for x in r] == [
        ("coffre-local-bbo", "bbo__2026-10-01__p1.tar", "coffre-local-bbo.prive"),
        ("coffre-local-bbo", "bbo__2026-10-02__p1.tar.001", "coffre-local-bbo.prive"),
        ("coffre-local-bbo", "bbo__2026-10-02__p1.tar.002", "coffre-local-bbo.prive"),
        ("coffre-local-candle.suite2", "candle__2026-10-01__p1.tar", "coffre-local-candle.prive.suite2"),
    ]
    assert r[0]["sha256"] == sha(BBO_1) and r[0]["taille"] == len(BBO_1)
    assert r[0]["id_public"] and r[0]["id_prive"] and r[0]["public_supprime"] is False


def test_l_index_et_le_disque_ne_changent_pas(monde):
    root = monde[0]
    avant = (root / DV.INDEX).read_bytes()
    copier(monde)
    assert (root / DV.INDEX).read_bytes() == avant


def test_une_relance_ne_recopie_rien(monde):
    _, _, prive, _, _ = monde
    copier(monde)
    envois = [a for a in prive.appels if a[0] == "envoyer"]
    bilan = copier(monde)
    assert bilan["deja"] == 4 and bilan["copies"] == 0 and bilan["repris"] == 0
    assert [a for a in prive.appels if a[0] == "envoyer"] == envois
    assert len(recus(monde[0])) == 4


def test_une_piece_deja_recue_au_prive_a_l_identique_est_inscrite_sans_renvoi(monde):
    _, _, prive, _, _ = monde
    prive.mettre("coffre-local-bbo.prive", "bbo__2026-10-01__p1.tar", BBO_1)     # envoi coupé avant le reçu
    bilan = copier(monde)
    assert bilan["repris"] == 1 and bilan["copies"] == 3
    assert ("envoyer", "coffre-local-bbo.prive", "bbo__2026-10-01__p1.tar") not in prive.appels
    assert len(recus(monde[0])) == 4


def test_un_nom_pris_au_prive_par_un_autre_contenu_n_est_jamais_ecrase(monde):
    _, _, prive, _, _ = monde
    prive.mettre("coffre-local-bbo.prive", "bbo__2026-10-01__p1.tar", b"autre chose")
    bilan = copier(monde)
    assert [p["raison"] for p in bilan["problemes"]] == ["NOM_PRIS_AU_PRIVE_PAR_UN_AUTRE_CONTENU"]
    assert prive.stock[("coffre-local-bbo.prive", "bbo__2026-10-01__p1.tar")] == b"autre chose"
    assert "bbo__2026-10-01__p1.tar" not in [x["nom"] for x in recus(monde[0])]
    assert bilan["copies"] == 3


def test_une_piece_publique_differente_de_l_index_ne_part_pas(monde):
    _, public, prive, _, _ = monde
    public.mettre("coffre-local-bbo", "bbo__2026-10-01__p1.tar", b"pas ce que dit l'index")
    bilan = copier(monde)
    assert [p["raison"] for p in bilan["problemes"]] == ["PUBLIC_DIFFERENT_DE_L_INDEX"]
    assert ("coffre-local-bbo.prive", "bbo__2026-10-01__p1.tar") not in prive.stock
    assert ("telecharger", "coffre-local-bbo", "bbo__2026-10-01__p1.tar") not in public.appels


def test_un_telechargement_qui_ne_rend_pas_les_memes_octets_ne_part_pas(monde):
    _, public, prive, _, tmp = monde
    public.corrompre_au_telechargement = True
    bilan = copier(monde)
    assert {p["raison"] for p in bilan["problemes"]} == {"TELECHARGEMENT_DIFFERENT_DE_L_INDEX"}
    assert not [a for a in prive.appels if a[0] == "envoyer"]
    assert recus(monde[0]) == [] and [p.name for p in tmp.iterdir()] == []


def test_une_empreinte_privee_differente_n_est_pas_un_recu(monde):
    _, _, prive, _, _ = monde
    vrai = prive.envoyer

    def envoyer_mal(tag, chemin):
        vrai(tag, chemin)
        prive.releases[tag][Path(chemin).name]["digest"] = "sha256:" + "0" * 64
    prive.envoyer = envoyer_mal
    bilan = copier(monde)
    assert {p["raison"] for p in bilan["problemes"]} == {"EMPREINTE_DIFFERENTE_AU_PRIVE"}
    assert recus(monde[0]) == []


@pytest.mark.parametrize("api", [api_prive(prive=False), api_prive(forks=1), api_prive(collaborateurs=(PROPRIETAIRE, "x")),
                                 api_prive(invitations=({"id": 1},))])
def test_un_depot_prive_pas_exclusif_arrete_tout_avant_le_premier_telechargement(monde, api):
    root, public, prive, _, tmp = monde
    gh = DV.GitHubDeuxDepots(public, prive, api=api)
    bilan = M.copier(gh, root, tmp, pause_s=0.0, libre=lambda _p: 10**15)
    assert bilan["arrete"] and bilan["copies"] == 0
    assert not [a for a in public.appels if a[0] == "telecharger"]
    assert not [a for a in prive.appels if a[0] in ("envoyer", "creer_release")]


def test_un_refus_de_rythme_arrete_net(monde):
    _, _, prive, _, _ = monde
    prive.refus = "HTTP 403: You have exceeded a secondary rate limit"
    bilan = copier(monde)
    assert bilan["arrete"] and "rythme" in bilan["arrete"]
    assert len([a for a in prive.appels if a[0] == "envoyer"]) == 1
    assert recus(monde[0]) == []


def test_deux_envois_sont_separes_par_la_pause(monde):
    temps = [100.0]
    sommes = []

    def dormir(s):
        sommes.append(s)
        temps[0] += s
    copier(monde, pause_s=12.0, dormir=dormir, horloge=lambda: temps[0])
    assert len(sommes) == 3 and all(abs(s - 12.0) < 1e-9 for s in sommes)


def test_pas_assez_de_disque_arrete_avant_de_telecharger(monde):
    _, public, _, _, _ = monde
    bilan = copier(monde, libre=lambda _p: M.MARGE_DISQUE)
    assert bilan["arrete"] and "disque" in bilan["arrete"]
    assert not [a for a in public.appels if a[0] == "telecharger"]


def test_une_release_privee_pleine_arrete(monde):
    _, _, prive, _, _ = monde
    for k in range(DV.PIECES_PAR_RELEASE_PLEINE):
        prive.releases["coffre-local-bbo.prive"][f"x{k}.tar"] = {"taille": 1, "digest": "sha256:" + "1" * 64, "id": k}
    bilan = copier(monde)
    assert bilan["arrete"] and "pleine" in bilan["arrete"]
    assert not [a for a in prive.appels if a[0] == "envoyer"]


def test_la_limite_borne_le_nombre_de_pieces_copiees(monde):
    bilan = copier(monde, limite=2)
    assert bilan["copies"] == 2 and len(recus(monde[0])) == 2


def test_le_plan_seul_ne_touche_a_rien(monde):
    root, public, prive, _, _ = monde
    bilan = copier(monde, faire=False)
    assert bilan["a_copier"] == 4 and bilan["copies"] == 0
    assert not [a for a in public.appels + prive.appels if a[0] in ("telecharger", "envoyer", "creer_release")]
    assert recus(root) == []


def test_un_index_contradictoire_ne_copie_pas_la_piece(monde):
    root = monde[0]
    with open(root / DV.INDEX, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(ligne("coffre-local-bbo", "bbo__2026-10-01__p1.tar", b"autre version")) + "\n")
    morceaux, problemes = M.plan(root)
    assert [p["raison"] for p in problemes] == ["INDEX_CONTRADICTOIRE"]
    assert "bbo__2026-10-01__p1.tar" not in [m["nom"] for m in morceaux]


def test_la_relecture_retelecharge_au_moins_un_pour_cent_depuis_le_prive(monde):
    root, _, prive, gh, tmp = monde
    copier(monde)
    bilan = M.relire(gh, root, tmp, part=0.01, tirage=random.Random(1))
    assert bilan["relus"] == 1 and bilan["ecarts"] == []
    assert [a for a in prive.appels if a[0] == "telecharger"]
    lignes = (root / M.RELECTURES).read_text(encoding="utf-8").splitlines()
    assert len(lignes) == 1 and json.loads(lignes[0])["identique"] is True
    assert [p.name for p in tmp.iterdir()] == []


def test_la_relecture_voit_un_ecart(monde):
    root, _, prive, gh, tmp = monde
    copier(monde)
    prive.corrompre_au_telechargement = True
    bilan = M.relire(gh, root, tmp, part=1.0, tirage=random.Random(1))
    assert bilan["relus"] == 4 and len(bilan["ecarts"]) == 4


def test_main_refuse_une_seconde_copie_qui_tourne_deja(monde):
    root = monde[0]
    (root / M.VERROU).parent.mkdir(parents=True, exist_ok=True)
    (root / M.VERROU).write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}), encoding="utf-8")
    assert M.main(["--racine", str(root), "--faire"], fabrique=lambda depot: pytest.fail("aucun accès GitHub")) \
        == M.CODE_DEJA_EN_COURS


def test_main_sans_faire_ne_touche_ni_github_ni_le_verrou(monde, capsys):
    root = monde[0]
    assert M.main(["--racine", str(root)], fabrique=lambda depot: pytest.fail("aucun accès GitHub")) == 0
    assert not (root / M.VERROU).exists()
    assert "4" in capsys.readouterr().out
