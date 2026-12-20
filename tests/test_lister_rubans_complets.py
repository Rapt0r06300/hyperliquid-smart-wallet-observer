"""15/12/2026 - audit D de Grok Bot (P4-P11) : 8 outils de mesure listaient les fragments du coffre SUR LE DISQUE
(`lister_rubans`). Un fragment parti sur GitHub n'apparaissait plus : moins de données, sans un mot. Correctif
unique : `lister_rubans_complets` ramène d'abord les fragments inscrits en ligne sous ce dossier, et refuse (échec
fermé) s'il en manque encore un. Ailleurs que dans le coffre, rien ne change."""
from __future__ import annotations

import ast
import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from hl_observer.datasets import coffre_en_ligne as CEL
from hl_observer.datasets import flux_compresse as FC

FAM = "runtime/coffre_certifie/local/shards/funding_history"
SUR_LE_DISQUE = f"{FAM}/l1__funding_a.jsonl.gz"
EN_LIGNE = f"{FAM}/l2__funding_b.jsonl.gz"
OUTILS = ("mesurer_strategie.py", "mesurer_carry_patient.py", "avancement_rattrapage.py", "mesurer_slippage.py",
          "mesurer_r789.py", "mesurer_maker_coffre.py", "goal2_depot_vaults.py")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _gz(texte: str) -> bytes:
    return gzip.compress(texte.encode("utf-8"), mtime=0)


class Depot:
    def __init__(self) -> None:
        self.pieces: dict[tuple[str, str], bytes] = {}
        self.appels: list[tuple[str, str]] = []

    def telecharger(self, tag: str, nom: str, chemin: Path) -> None:
        self.appels.append((tag, nom))
        chemin.write_bytes(self.pieces[(tag, nom)])


def _coffre(root: Path, *, abimer: bool = False) -> tuple[Depot, bytes]:
    """Un fragment resté sur le disque, un autre parti sur GitHub (inscrit à l'index, absent du disque)."""
    (root / FAM).mkdir(parents=True)
    (root / SUR_LE_DISQUE).write_bytes(_gz('{"coin":"BTC","ts_ms":3600000,"funding":1e-05}\n'))
    contenu = _gz('{"coin":"ETH","ts_ms":7200000,"funding":-2e-05}\n')
    tampon = io.BytesIO()
    with tarfile.open(fileobj=tampon, mode="w", format=tarfile.PAX_FORMAT) as tar:
        info = tarfile.TarInfo(EN_LIGNE)
        info.size, info.mtime = len(contenu), 1795000000
        tar.addfile(info, io.BytesIO(contenu))
    piece = tampon.getvalue()
    depot = Depot()
    depot.pieces[("coffre-local-funding_history", "funding__p1.tar")] = piece[:-1] + b"X" if abimer else piece
    ligne = {"tag": "coffre-local-funding_history", "piece": "funding__p1.tar", "sha256_piece": _sha(piece),
             "taille_piece": len(piece), "envoye_a": "2026-12-15T19:00:00+01:00",
             "fichiers": [{"chemin": EN_LIGNE, "octets": len(contenu), "sha256": _sha(contenu)}]}
    (root / CEL.INDEX).parent.mkdir(parents=True, exist_ok=True)
    (root / CEL.INDEX).write_text(json.dumps(ligne) + "\n", encoding="utf-8")
    return depot, contenu


def test_un_fragment_parti_sur_github_revient_avant_d_etre_liste(tmp_path, monkeypatch):
    depot, contenu = _coffre(tmp_path)
    monkeypatch.setattr(CEL, "telecharger_https", depot.telecharger)
    assert FC.lister_rubans(tmp_path / FAM) == [tmp_path / SUR_LE_DISQUE]          # l'ancien : perte silencieuse
    assert FC.lister_rubans_complets(tmp_path / FAM) == [tmp_path / SUR_LE_DISQUE, tmp_path / EN_LIGNE]
    assert (tmp_path / EN_LIGNE).read_bytes() == contenu and len(depot.appels) == 1


def test_un_fragment_qui_ne_revient_pas_identique_fait_refuser_la_liste(tmp_path, monkeypatch):
    depot, _ = _coffre(tmp_path, abimer=True)
    monkeypatch.setattr(CEL, "telecharger_https", depot.telecharger)
    with pytest.raises(FC.CoffreIncomplet, match="l2__funding_b"):
        FC.lister_rubans_complets(tmp_path / FAM)
    assert not (tmp_path / EN_LIGNE).exists()


def test_rien_d_inscrit_ou_hors_du_coffre_donne_la_meme_liste_sans_telecharger(tmp_path, monkeypatch):
    depot, _ = _coffre(tmp_path)
    (tmp_path / CEL.INDEX).unlink()
    monkeypatch.setattr(CEL, "telecharger_https", depot.telecharger)
    assert FC.lister_rubans_complets(tmp_path / FAM) == FC.lister_rubans(tmp_path / FAM)
    ailleurs = tmp_path / "autre"
    ailleurs.mkdir()
    (ailleurs / "x.jsonl.gz").write_bytes(_gz("{}\n"))
    assert FC.lister_rubans_complets(ailleurs) == [ailleurs / "x.jsonl.gz"]
    assert FC.lister_rubans_complets(tmp_path / "absent") == [] and depot.appels == []


def test_un_dossier_vide_sur_le_disque_mais_inscrit_en_ligne_revient_aussi(tmp_path, monkeypatch):
    depot, _ = _coffre(tmp_path)
    (tmp_path / SUR_LE_DISQUE).unlink()
    (tmp_path / FAM).rmdir()
    monkeypatch.setattr(CEL, "telecharger_https", depot.telecharger)
    assert FC.lister_rubans_complets(tmp_path / FAM) == [tmp_path / EN_LIGNE]


def test_les_outils_de_mesure_ne_listent_plus_le_coffre_sans_le_ramener():
    racine = Path(__file__).resolve().parents[1] / "tools"
    for nom in OUTILS:
        arbre = ast.parse((racine / nom).read_text(encoding="utf-8"))
        nus = [n.lineno for n in ast.walk(arbre) if isinstance(n, ast.Call)
               and getattr(n.func, "id", getattr(n.func, "attr", None)) == "lister_rubans"]
        assert nus == [], f"{nom} liste encore le disque seul (lignes {nus})"


def test_la_piste_funding_entre_places_ne_liste_plus_le_disque_seul():
    # audit D, P9 : `lire` parcourait le dossier venue_dispersion avec iterdir (même perte silencieuse).
    arbre = ast.parse((Path(__file__).resolve().parents[1] / "tools" / "piste_funding_entre_places.py")
                      .read_text(encoding="utf-8"))
    lire = next(n for n in ast.walk(arbre) if isinstance(n, ast.FunctionDef) and n.name == "lire")
    appels = {getattr(n.func, "attr", getattr(n.func, "id", None)) for n in ast.walk(lire) if isinstance(n, ast.Call)}
    assert "lister_rubans_complets" in appels          # ramène d'abord, puis la même liste qu'avant (clair compris)


def test_un_outil_de_mesure_rend_la_meme_sortie_avant_et_apres_le_retrait(tmp_path, monkeypatch):
    # audit D, recommandation 5 : même sortie, octet pour octet, avant retrait puis après retrait avec la porte ;
    # porte coupée (pièce abîmée) : l'outil refuse au lieu de rendre un résultat plus petit.
    import sys

    outils = str(Path(__file__).resolve().parents[1] / "tools")
    if outils not in sys.path:
        sys.path.insert(0, outils)
    import mesurer_carry_patient as M

    depot, _ = _coffre(tmp_path)
    (tmp_path / EN_LIGNE).parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(depot.pieces[("coffre-local-funding_history", "funding__p1.tar")])) as tar:
        (tmp_path / EN_LIGNE).write_bytes(tar.extractfile(EN_LIGNE).read())
    avant = json.dumps(M.charger(tmp_path / FAM), default=sorted, sort_keys=True)
    assert '"ETH"' in avant and '"BTC"' in avant
    (tmp_path / EN_LIGNE).unlink()                                          # le retrait
    monkeypatch.setattr(CEL, "telecharger_https", depot.telecharger)
    assert json.dumps(M.charger(tmp_path / FAM), default=sorted, sort_keys=True) == avant
    (tmp_path / EN_LIGNE).unlink()
    abime, _ = _coffre(tmp_path / "b", abimer=True)
    (tmp_path / "b" / EN_LIGNE).parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(CEL, "telecharger_https", abime.telecharger)
    with pytest.raises(FC.CoffreIncomplet):
        M.charger(tmp_path / "b" / FAM)
