"""16/12/2026 : chaque envoi relisait TOUT ce qui est déjà en ligne pour en refaire l'empreinte (180 Go relus en
16 min à 16:02, ≈ 560 Go par passage avec les tiers, toutes les 6 h, en concurrence avec le labo).

Comme l'index de git : un fichier déjà relu identique à l'index est retenu avec (taille, date à la ns, empreinte) ; au
passage suivant, s'il a la même taille, la même date et la même empreinte d'index, il n'est pas relu. Une date récente
(moins de 2 s au moment de la lecture) n'est jamais retenue (réécriture dans le même tic d'horloge). Le retrait, lui,
relit TOUJOURS le fichier avant de le retirer : ce raccourci ne peut faire perdre aucune donnée."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from tools import donnees_vers_releases as DV

REL = "runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"
CLE = ("coffre-local-bbo", "bbo__2026-12-15")


def _ligne(contenu: bytes, piece: str = "bbo__2026-12-15__p1.tar") -> str:
    return json.dumps({"tag": CLE[0], "piece": piece, "fichiers": [
        {"chemin": REL, "octets": len(contenu), "sha256": hashlib.sha256(contenu).hexdigest()}]}) + "\n"


def _vieillir(f: Path, age_s: float) -> None:
    t = time.time_ns() - int(age_s * 1e9)
    os.utime(f, ns=(t, t))


def _preparer(tmp_path: Path, contenu: bytes = b"ancienne", age_s: float = 3600) -> Path:
    f = tmp_path / REL
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(contenu)
    _vieillir(f, age_s)
    index = tmp_path / DV.INDEX
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(_ligne(contenu), encoding="utf-8")
    return f


def _lectures(monkeypatch) -> list[Path]:
    lus: list[Path] = []
    vrai = DV._sha256_fichier

    def compte(p):
        lus.append(Path(p))
        return vrai(p)

    monkeypatch.setattr(DV, "_sha256_fichier", compte)
    return lus


def _neufs(tmp_path: Path, taille: int = 8):
    return DV._paquets_neufs(tmp_path, {CLE: [(REL, taille)]}, 10**9)


def test_un_fichier_deja_relu_identique_n_est_plus_relu(tmp_path, monkeypatch):
    _preparer(tmp_path)
    lus = _lectures(monkeypatch)
    assert _neufs(tmp_path) == [] and len(lus) == 1
    assert _neufs(tmp_path) == [] and len(lus) == 1          # 2e passage : rien relu
    assert (tmp_path / DV.DEJA_RELUS).is_file()


def test_un_contenu_change_avec_une_autre_date_repart(tmp_path, monkeypatch):
    f = _preparer(tmp_path)
    lus = _lectures(monkeypatch)
    assert _neufs(tmp_path) == []
    f.write_bytes(b"nouvelle")                                # même taille
    _vieillir(f, 1800)
    (paquet,) = _neufs(tmp_path)
    assert paquet.nom == "bbo__2026-12-15__p2.tar" and paquet.fichiers == [REL] and len(lus) == 2


def test_une_date_recente_n_est_jamais_retenue(tmp_path, monkeypatch):
    _preparer(tmp_path, age_s=0)
    lus = _lectures(monkeypatch)
    assert _neufs(tmp_path) == [] and _neufs(tmp_path) == []
    assert len(lus) == 2


def test_une_autre_empreinte_dans_l_index_fait_relire(tmp_path, monkeypatch):
    _preparer(tmp_path)
    lus = _lectures(monkeypatch)
    assert _neufs(tmp_path) == []
    # Une pièce plus récente inscrit une autre empreinte pour ce chemin : le retenu ne vaut plus.
    with open(tmp_path / DV.INDEX, "a", encoding="utf-8") as idx:
        idx.write(_ligne(b"autre!!!", "bbo__2026-12-15__p2.tar"))
    (paquet,) = _neufs(tmp_path)
    assert paquet.nom == "bbo__2026-12-15__p3.tar" and len(lus) == 2


def test_un_retenu_illisible_fait_tout_relire_sans_planter(tmp_path, monkeypatch):
    _preparer(tmp_path)
    (tmp_path / DV.DEJA_RELUS).write_bytes(b"pas une base sqlite" * 100)
    lus = _lectures(monkeypatch)
    assert _neufs(tmp_path) == [] and _neufs(tmp_path) == []
    assert len(lus) == 2


def test_une_empreinte_absente_ne_valide_toujours_pas_la_copie(tmp_path, monkeypatch):
    _preparer(tmp_path)
    (tmp_path / DV.INDEX).write_text(json.dumps({"tag": CLE[0], "piece": "bbo__2026-12-15__p1.tar",
                                                  "fichiers": [{"chemin": REL, "octets": 8}]}) + "\n", encoding="utf-8")
    assert len(_neufs(tmp_path)) == 1 and len(_neufs(tmp_path)) == 1


def test_la_base_reste_petite_meme_avec_des_chemins_longs(tmp_path):
    """16/12/2026 17:15 : 17,6 Mo pour 50 570 fichiers du coffre (350 octets par fichier, le chemin en texte) ; pour
    les 9,3 millions de ticks, ≈ 3,3 Go sur le PC. La clé est une empreinte courte du chemin : moins de 120 octets."""
    lignes, groupe = [], []
    for k in range(2000):
        rel = f"runtime/market_ticks/binance_usdm_public/bookTicker/2026-12-{k % 28 + 1:02d}/{'x' * 90}_{k:05d}.jsonl.zst"
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"%05d" % k)
        _vieillir(f, 3600)
        lignes.append({"chemin": rel, "octets": 5, "sha256": hashlib.sha256(b"%05d" % k).hexdigest()})
        groupe.append((rel, 5))
    (tmp_path / DV.INDEX).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / DV.INDEX).write_text(json.dumps({"tag": CLE[0], "piece": "bbo__2026-12-15__p1.tar",
                                                  "fichiers": lignes}) + "\n", encoding="utf-8")
    assert DV._paquets_neufs(tmp_path, {CLE: groupe}, 10**9) == []
    assert (tmp_path / DV.DEJA_RELUS).stat().st_size / 2000 < 120
