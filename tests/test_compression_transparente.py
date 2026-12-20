"""Compression TRANSPARENTE et SANS PERTE des rubans du labo (19/12/2026, Florent : « C'est trop lent »).

Mesure du 19/12 : le premier lot relit son corpus de 77 Go jusqu'à sept fois (deux contrôles, le choix de la taille,
le chargement) sur un disque que les collecteurs occupent sans arrêt ; en priorité disque très basse, le labo tombait
à 1-12 Mo/s. La compression intégrée à Windows (LZX) réduit les carnets ×9,6 : dix fois moins d'octets à lire, et tout
programme lit EXACTEMENT le même contenu (empreinte identique, même taille logique, fichier ordinaire).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from hl_observer.ops import compression_transparente as CT

windows = pytest.mark.skipif(os.name != "nt", reason="compression transparente de Windows")


def _ruban(chemin: Path, lignes: int = 40_000) -> str:
    contenu = b"".join(json.dumps({"coin": "BTC", "px": 100_000 + i % 97, "sz": i % 13}).encode() + b"\n"
                       for i in range(lignes))
    chemin.write_bytes(contenu)
    return hashlib.sha256(contenu).hexdigest()


def _tranche(dossier: Path) -> dict:
    dossier.mkdir(parents=True)
    manifeste = {"identite": dossier.name, "sha256_metaordres": _ruban(dossier / "metaordres.jsonl"),
                 "sha256_carnets": _ruban(dossier / "carnets.jsonl")}
    (dossier / "MANIFESTE.json").write_text(json.dumps(manifeste), encoding="utf-8")
    return manifeste


@windows
def test_une_tranche_compressee_garde_exactement_le_meme_contenu_et_prend_bien_moins_de_place(tmp_path):
    manifeste = _tranche(tmp_path / "t000")

    bilan = CT.compresser_tranche(tmp_path / "t000", manifeste)

    for nom, cle in CT.RUBANS.items():
        ruban = tmp_path / "t000" / nom
        assert hashlib.sha256(ruban.read_bytes()).hexdigest() == manifeste[cle]
        assert CT.est_compresse(ruban)
        assert ruban.is_file() and not ruban.is_symlink(), "le labo y voit un fichier ordinaire"
    assert bilan["compresses"] == 2
    assert bilan["sur_disque"] < bilan["taille"] / 3


@windows
def test_un_ruban_qui_ne_correspond_plus_a_son_manifeste_arrete_tout(tmp_path):
    manifeste = _tranche(tmp_path / "t000")
    manifeste["sha256_carnets"] = "0" * 64

    with pytest.raises(CT.EmpreinteDifferente):
        CT.compresser_tranche(tmp_path / "t000", manifeste)


def test_une_compression_refusee_par_le_systeme_laisse_le_fichier_tel_quel(tmp_path):
    ruban = tmp_path / "carnets.jsonl"
    empreinte = _ruban(ruban)

    def refuse(commande, **options):
        return subprocess.CompletedProcess(commande, 1, b"", b"")

    assert CT.compresser(ruban, lancer=refuse) is False
    assert hashlib.sha256(ruban.read_bytes()).hexdigest() == empreinte


def test_une_tranche_dont_la_compression_est_refusee_reste_une_tranche_valide(tmp_path, monkeypatch):
    manifeste = _tranche(tmp_path / "t000")
    monkeypatch.setattr(CT, "compresser", lambda chemin, **options: False)

    bilan = CT.compresser_tranche(tmp_path / "t000", manifeste)

    assert bilan["compresses"] == 0
    assert bilan["sur_disque"] == bilan["taille"]


@windows
def test_par_lien_dur_le_corpus_partiel_et_sa_preparation_partagent_la_compression(tmp_path):
    ruban = tmp_path / "carnets.jsonl"
    empreinte = _ruban(ruban)
    lien = tmp_path / "lien.jsonl"
    os.link(ruban, lien)

    assert CT.compresser(ruban)

    assert CT.est_compresse(lien)
    assert hashlib.sha256(lien.read_bytes()).hexdigest() == empreinte



@windows
def test_la_compression_part_en_priorite_disque_normale(tmp_path, monkeypatch):
    """19/12/2026 : Windows compresse avec la priorité disque de ``compact`` ; en basse, une compression restait bloquée
    plus de deux minutes derrière les collecteurs, en normale 7 s et aucun tick jeté (un sixième du ruban écrit)."""
    import sys

    import psutil

    attente = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        psutil.Process(attente.pid).ionice(psutil.IOPRIO_VERYLOW)
        CT._poser_priorite_normale(attente.pid)
        assert psutil.Process(attente.pid).ionice() == psutil.IOPRIO_NORMAL
    finally:
        attente.kill()
        attente.wait()
    ruban = tmp_path / "carnets.jsonl"
    _ruban(ruban)
    poses: list = []
    monkeypatch.setattr(CT, "_poser_priorite_normale", lambda pid: poses.append(psutil.Process(pid).name().lower()))

    assert CT.compresser(ruban)
    assert poses == ["compact.exe"]
