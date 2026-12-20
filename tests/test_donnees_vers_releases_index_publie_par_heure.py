"""20/12/2026 : après CHAQUE place de ticks qui avait envoyé quelque chose, l'envoi republiait l'index des ticks
(3,1 Go) : compression zstd, double relecture pour vérifier, envoi, et l'ancienne version gardée en ligne. Pour 18
places : ~18 x 12 Go traités sur le disque et 18 versions archivées par passage.

Désormais, l'index d'une famille est publié tout de suite au premier lot qui a inscrit quelque chose, puis au plus une
fois par heure, et TOUJOURS à la fin (même après un arrêt) s'il reste des inscriptions non publiées. L'index local,
lui, est écrit à chaque pièce, comme avant."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("dvr_idx", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_idx"] = DV
spec.loader.exec_module(DV)

sys.path.insert(0, str(RACINE / "tests"))
from test_donnees_vers_releases_emballe_pendant_l_envoi import FauxGitHub as _Base  # noqa: E402


class FauxGitHub(_Base):
    def envoyer(self, tag, chemin: Path):
        if chemin.name in self.releases.get(tag, {}):
            raise RuntimeError(f"HTTP 422: asset under the same name already exists: [{chemin.name}]")
        super().envoyer(tag, chemin)
        self.releases[tag][chemin.name]["id"] = len(self.envois)

    def renommer_piece(self, identifiant, nom):
        for pieces in self.releases.values():
            for ancien, asset in list(pieces.items()):
                if asset.get("id") == identifiant:
                    pieces[nom] = pieces.pop(ancien)
                    return
        raise RuntimeError("asset introuvable")

    def publications(self) -> int:
        return sum(1 for t, n in self.envois if t == DV.INDEX_TAG and n.startswith("EN_LIGNE_DOSSIERS"))


def _lots(root: Path, n: int) -> list[tuple[str, list]]:
    lots = []
    for k in range(n):
        rel = f"runtime/reports/g{k}/f.json"
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(f"lot {k}".encode() * 10)
        lots.append((f"place{k}", [DV.Paquet(tag=f"dossier-g{k}-2026-12", nom="f__2026-12.tar", fichiers=[rel],
                                             octets=60)]))
    return lots


def _horloge(pas_s: float):
    t = [0.0]

    def lire():
        t[0] += pas_s
        return t[0]

    return lire


def test_l_index_n_est_pas_republie_apres_chaque_lot_mais_au_plus_une_fois_par_heure_et_a_la_fin(tmp_path) -> None:
    gh = FauxGitHub()
    bilan = DV.envoyer_par_lots(gh, tmp_path, iter(_lots(tmp_path, 6)), tmp_path / "tmp", horloge=_horloge(600))
    assert bilan["envoyes"] == 6 and bilan["index_publie"] is True
    assert gh.publications() == 2, "au 1er lot, puis à la fin (les 5 autres lots tiennent dans la même heure)"
    en_ligne = gh.contenus[(DV.INDEX_TAG, "EN_LIGNE_DOSSIERS.ndjson.pending-" + _sha(tmp_path))]
    assert len(en_ligne.decode().splitlines()) == 6, "la dernière publication contient les 6 inscriptions"


def test_au_dela_d_une_heure_l_index_repart(tmp_path) -> None:
    gh = FauxGitHub()
    DV.envoyer_par_lots(gh, tmp_path, iter(_lots(tmp_path, 3)), tmp_path / "tmp", horloge=_horloge(3601))
    assert gh.publications() == 3


def test_apres_un_arret_les_inscriptions_non_publiees_partent_quand_meme(tmp_path) -> None:
    gh = FauxGitHub()
    vrai_env = gh.envoyer

    def env(tag, chemin):
        if tag.startswith("dossier-g2"):
            raise RuntimeError("HTTP 403: You have exceeded a secondary rate limit")
        vrai_env(tag, chemin)

    gh.envoyer = env
    bilan = DV.envoyer_par_lots(gh, tmp_path, iter(_lots(tmp_path, 4)), tmp_path / "tmp", horloge=_horloge(60))
    assert bilan["arrete"] and bilan["envoyes"] == 2 and bilan["index_publie"] is True
    assert gh.publications() == 2, "au 1er lot, puis le 2e (pas encore publié) après l'arrêt"
    dernier = [n for t, n in gh.envois if t == DV.INDEX_TAG][-1]
    assert len(gh.contenus[(DV.INDEX_TAG, dernier)].decode().splitlines()) == 2


def _sha(root: Path) -> str:
    import hashlib

    return hashlib.sha256((root / DV.INDEX_DOSSIERS).read_bytes()).hexdigest()


def test_le_lot_sans_inscription_ne_publie_rien(tmp_path) -> None:
    gh = FauxGitHub()
    lots = _lots(tmp_path, 1)
    DV.envoyer_par_lots(gh, tmp_path, iter(lots), tmp_path / "tmp", horloge=_horloge(60))
    avant = gh.publications()
    lignes = (tmp_path / DV.INDEX_DOSSIERS).read_text(encoding="utf-8").splitlines()
    assert len(lignes) == 1 and json.loads(lignes[0])["piece"] == "f__2026-12.tar"
    DV.envoyer_par_lots(gh, tmp_path, iter(lots), tmp_path / "tmp", horloge=_horloge(60))   # tout est déjà en ligne
    assert gh.publications() == avant
