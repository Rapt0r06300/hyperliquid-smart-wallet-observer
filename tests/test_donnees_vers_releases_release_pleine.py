"""17/12/2026 : GitHub refuse plus de 1 000 pièces par release. Un envoi en ajoutait ≈ 20 par place (collecteurs EN
DIRECT : jour en cours, fichiers vivants « sans-date ») ; ``ticks-locaux-binance_usdm_public`` en avait déjà 219 et
``ticks-locaux-bitget_public_ws`` 183. La garde d'avant ne comptait que les pièces d'UN envoi, pas celles déjà en ligne.

Une release qui serait trop pleine passe la main à sa suite (« <tag>.suite2 », « .suite3 »…). L'index inscrit la
release réelle de chaque pièce ; la numérotation des pièces continue d'une release à sa suite (un nom n'existe que dans
une seule) ; le groupe d'une pièce (``cle_de_piece``) ne change pas : le labo ramène et le retrait garde comme avant."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if not (RACINE / "src" / "hl_observer").is_dir():          # copie de travail hors du dépôt
    RACINE = Path(r"C:\Users\flo\Desktop\Projet invest")
sys.path.insert(0, str(RACINE / "src"))
MODULE = Path(os.environ.get("SUITE_MODULE") or RACINE / "tools" / "donnees_vers_releases.py")
spec = importlib.util.spec_from_file_location("dvr_suite", MODULE)
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_suite"] = DV                     # une dataclass veut son module inscrit
spec.loader.exec_module(DV)

TAG = "ticks-locaux-okx_public_ws"


class FauxGitHub:
    def __init__(self) -> None:
        self.releases: dict[str, dict[str, dict]] = {}
        self.stock: dict[tuple[str, str], bytes] = {}
        self.envois: list[tuple[str, str]] = []

    def pieces(self, tag):
        return None if tag not in self.releases else dict(self.releases[tag])

    def creer_release(self, tag, titre, notes):
        self.releases.setdefault(tag, {})

    def envoyer(self, tag, chemin: Path):
        assert tag in self.releases, f"release {tag} absente"
        assert len(self.releases[tag]) < 1000, "GitHub refuse la 1001e pièce"
        b = chemin.read_bytes()
        self.stock[(tag, chemin.name)] = b
        self.releases[tag][chemin.name] = {"taille": len(b), "digest": "sha256:" + hashlib.sha256(b).hexdigest()}
        self.envois.append((tag, chemin.name))

    def telecharger_piece(self, tag, nom, chemin: Path):
        chemin.write_bytes(self.stock[(tag, nom)])


def _morceau(root: Path, coin: str, jour: int, k: int = 1) -> Path:
    d = root / "runtime/data/market_ticks/okx_public_ws/bbo" / coin / "shards"
    d.mkdir(parents=True, exist_ok=True)
    debut = 1795000000000 + 86_400_000 * jour + 1000 * k
    m = d / f"ticks.{debut}-{debut + 500}.{k}.jsonl.gz"
    m.write_bytes(f"{coin} {jour} {k}".encode() * 4)
    os.utime(m, (1795000000, 1795000000))
    return m


def _envoyer(root: Path, gh: FauxGitHub) -> dict:
    return DV.mettre_en_ligne(gh, root, DV.paquets_des_ticks(root, limite_octets=10**9), root / "tmp")


def _index(root: Path) -> list[dict]:
    return [json.loads(x) for x in (root / DV.INDEX_TICKS).read_text(encoding="utf-8").splitlines() if x.strip()]


def test_une_release_pleine_passe_la_main_a_sa_suite(tmp_path, monkeypatch):
    monkeypatch.setattr(DV, "PIECES_PAR_RELEASE_PLEINE", 3)
    gh = FauxGitHub()
    gh.releases[TAG] = {f"ancienne{k}.tar": {"taille": 1, "digest": "sha256:" + "0" * 64} for k in range(3)}
    _morceau(tmp_path, "BTC", 0)
    bilan = _envoyer(tmp_path, gh)
    assert bilan["problemes"] == [] and bilan["envoyes"] == 1
    assert gh.envois == [(f"{TAG}.suite2", "bbo__2026-11-18__p1.tar")]
    assert [x["tag"] for x in _index(tmp_path)] == [f"{TAG}.suite2"]
    assert len(gh.releases[TAG]) == 3                      # la release pleine n'a rien reçu


def test_la_suite_se_remplit_puis_passe_a_la_suivante_et_les_noms_continuent(tmp_path, monkeypatch):
    monkeypatch.setattr(DV, "PIECES_PAR_RELEASE_PLEINE", 2)
    gh = FauxGitHub()
    for jour in range(5):                                  # 5 envois, une pièce nouvelle chacun
        _morceau(tmp_path, "BTC", 0, k=jour + 1)
        assert _envoyer(tmp_path, gh)["problemes"] == []
    assert [(t, n) for t, n in gh.envois] == [
        (TAG, "bbo__2026-11-18__p1.tar"), (TAG, "bbo__2026-11-18__p2.tar"),
        (f"{TAG}.suite2", "bbo__2026-11-18__p3.tar"), (f"{TAG}.suite2", "bbo__2026-11-18__p4.tar"),
        (f"{TAG}.suite3", "bbo__2026-11-18__p5.tar")]
    assert all(len(v) <= 2 for v in gh.releases.values())
    assert DV.paquets_des_ticks(tmp_path, limite_octets=10**9) == []     # tout est reconnu en ligne


def test_cle_de_piece_ignore_la_suite() -> None:
    assert DV.cle_de_piece(f"{TAG}.suite2", "bbo__2026-11-18__p7.tar") == ("ticks", "okx_public_ws/bbo", "2026-11-18")
    assert DV.cle_de_piece("coffre-local-bbo.suite12", "bbo__2026-11-18__p3.tar") == ("coffre", "bbo", "2026-11-18")
    assert DV.cle_de_piece(TAG, "bbo__2026-11-18__p7.tar") == ("ticks", "okx_public_ws/bbo", "2026-11-18")


def test_verification_retrait_et_ramener_depuis_une_suite(tmp_path, monkeypatch):
    monkeypatch.setattr(DV, "PIECES_PAR_RELEASE_PLEINE", 1)
    gh = FauxGitHub()
    a = _morceau(tmp_path, "BTC", 0)
    _envoyer(tmp_path, gh)
    b = _morceau(tmp_path, "BTC", 0, k=2)
    _envoyer(tmp_path, gh)
    assert {x["tag"] for x in _index(tmp_path)} == {TAG, f"{TAG}.suite2"}
    v = DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1, index=DV.INDEX_TICKS)
    assert v["ecarts"] == [] and v["verifiees"] == 2
    gardes = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: groupe == "okx_public_ws/bbo",
                        index=DV.INDEX_TICKS, dossier_tmp=tmp_path / "tmp")
    assert gardes["retires"] == 0 and a.exists() and b.exists()          # le groupe garde AUSSI la pièce de la suite
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False, index=DV.INDEX_TICKS,
                       dossier_tmp=tmp_path / "tmp")
    assert bilan["retires"] == 2 and not a.exists() and not b.exists()
    rendus = DV.ramener(gh, tmp_path, [("ticks", "okx_public_ws/bbo", "2026-11-18")], tmp_path / "tmp")
    assert sorted(rendus) == sorted(x.relative_to(tmp_path).as_posix() for x in (a, b))
    assert b.read_bytes() == b"BTC 0 2" * 4


def test_une_piece_recue_dans_une_suite_sans_index_est_inscrite_sans_renvoi(tmp_path, monkeypatch):
    """Envoi coupé entre la réception par GitHub (dans la suite) et l'écriture de l'index."""
    monkeypatch.setattr(DV, "PIECES_PAR_RELEASE_PLEINE", 1)
    gh = FauxGitHub()
    _morceau(tmp_path, "BTC", 0)
    _envoyer(tmp_path, gh)
    _morceau(tmp_path, "BTC", 0, k=2)
    index = (tmp_path / DV.INDEX_TICKS).read_bytes()
    _envoyer(tmp_path, gh)
    (tmp_path / DV.INDEX_TICKS).write_bytes(index)        # l'index perd la 2e pièce, GitHub l'a
    envois = len(gh.envois)
    bilan = _envoyer(tmp_path, gh)
    assert bilan["problemes"] == [] and bilan["repris"] == 1 and len(gh.envois) == envois
    assert [x["tag"] for x in _index(tmp_path)] == [TAG, f"{TAG}.suite2"]
