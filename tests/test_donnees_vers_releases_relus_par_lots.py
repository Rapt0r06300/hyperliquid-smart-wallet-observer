"""20/12/2026 : l'envoi du labo listait nos ticks à 377 fichiers/s. Depuis 01:45, la première place n'était pas finie à
03:30. Cause mesurée : 0,02 s de calcul en 15 s, mais 11 311 petites lectures disque en 30 s. Pour chacun des 5,8 millions
de fichiers, une recherche AU HASARD dans ``DEJA_RELUS.sqlite`` (707 Mo, clés = empreintes de chemin), à très basse
priorité disque, pendant que les collecteurs écrivent ~40 Mo/s.

Désormais, ce que la base sait des fichiers d'un lot est lu D'UN COUP, dans l'ordre des clés (pages voisines). Les
réponses sont exactement les mêmes qu'avant : un fichier déjà relu identique n'est pas relu, un fichier changé ou jamais
relu l'est."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from tools import donnees_vers_releases as DV

TAG = "coffre-local-bbo"


def _poser(tmp_path: Path, n: int) -> list[tuple[str, bytes]]:
    fichiers = []
    lignes = []
    t = time.time_ns() - 3600 * 10**9
    for i in range(n):
        rel = f"runtime/coffre_certifie/local/shards/bbo/f{i:04d}.jsonl.zst"
        contenu = f"contenu {i}".encode()
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(contenu)
        os.utime(f, ns=(t, t))
        fichiers.append((rel, contenu))
        lignes.append({"tag": TAG, "piece": f"bbo__2026-12-15__p{i + 1}.tar", "fichiers": [
            {"chemin": rel, "octets": len(contenu), "sha256": hashlib.sha256(contenu).hexdigest()}]})
    (tmp_path / DV.INDEX).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / DV.INDEX).write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    return fichiers


def _groupes(fichiers):
    return {(TAG, "bbo__2026-12-15"): [(rel, len(c)) for rel, c in fichiers]}


def _espions(monkeypatch):
    lus: list[str] = []
    requetes: list[str] = []
    vrai_sha = DV._sha256_fichier

    def sha(p):
        lus.append(Path(p).name)
        return vrai_sha(p)

    vrai_init = DV._DejaRelus.__init__

    def init(self, root):
        vrai_init(self, root)
        if self.cx is not None:
            self.cx.set_trace_callback(lambda sql: requetes.append(sql) if sql.lstrip().upper().startswith("SELECT") else None)

    monkeypatch.setattr(DV, "_sha256_fichier", sha)
    monkeypatch.setattr(DV._DejaRelus, "__init__", init)
    return lus, requetes


def test_les_fichiers_deja_relus_sont_reconnus_en_quelques_lectures_groupees(tmp_path, monkeypatch) -> None:
    fichiers = _poser(tmp_path, 2000)
    assert DV._paquets_neufs(tmp_path, _groupes(fichiers), 10**9) == []        # 1er passage : tout est relu, retenu
    lus, requetes = _espions(monkeypatch)
    assert DV._paquets_neufs(tmp_path, _groupes(fichiers), 10**9) == []
    assert lus == [], "rien n'est relu"
    assert len(requetes) <= 5, f"{len(requetes)} requêtes pour 2 000 fichiers (une par fichier avant)"


def test_les_reponses_restent_les_memes_fichier_change_ou_jamais_relu(tmp_path, monkeypatch) -> None:
    fichiers = _poser(tmp_path, 3)
    DV._paquets_neufs(tmp_path, _groupes(fichiers[:2]), 10**9)                 # f0 et f1 relus et retenus
    t = time.time_ns() - 1800 * 10**9
    os.utime(tmp_path / fichiers[1][0], ns=(t, t))                            # f1 : même contenu, autre date
    lus, _ = _espions(monkeypatch)
    assert DV._paquets_neufs(tmp_path, _groupes(fichiers), 10**9) == []
    assert sorted(lus) == ["f0001.jsonl.zst", "f0002.jsonl.zst"], "seuls le changé et le jamais relu sont relus"
    lus.clear()
    assert DV._paquets_neufs(tmp_path, _groupes(fichiers), 10**9) == [] and lus == []


def test_un_contenu_different_de_l_index_part_toujours(tmp_path, monkeypatch) -> None:
    fichiers = _poser(tmp_path, 2)
    DV._paquets_neufs(tmp_path, _groupes(fichiers), 10**9)
    f = tmp_path / fichiers[0][0]
    f.write_bytes(b"contenu X")                                               # même taille, autre contenu, autre date
    t = time.time_ns() - 900 * 10**9
    os.utime(f, ns=(t, t))
    groupes = {(TAG, "bbo__2026-12-15"): [(fichiers[0][0], f.stat().st_size), (fichiers[1][0], len(fichiers[1][1]))]}
    paquets = DV._paquets_neufs(tmp_path, groupes, 10**9)
    assert [p.fichiers for p in paquets] == [[fichiers[0][0]]]


def test_un_fichier_retenu_pendant_le_passage_est_reconnu_meme_apres_le_prechargement(tmp_path) -> None:
    fichiers = _poser(tmp_path, 1)
    rel, contenu = fichiers[0]
    sha = hashlib.sha256(contenu).hexdigest()
    st = os.stat(tmp_path / rel)
    relus = DV._DejaRelus(tmp_path)
    try:
        relus.precharger([rel])
        assert not relus.identique(rel, st, sha)
        relus.retenir(rel, st, sha)
        assert relus.identique(rel, st, sha)
    finally:
        relus.fermer()
