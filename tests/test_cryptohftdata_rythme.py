"""Rythme COMMUN du site CryptoHFTData : tous les programmes du labo ensemble, jamais plus de 60 fichiers par minute.

14/12/2026 : le pilote du labo (pont, lecture à la demande) et le téléchargement des prix de marque des juges (toutes les
6 h, détaché) lisent le même site, chacun à son rythme. Ensemble, ils doublaient la limite publique : refus du site,
pauses, et une lecture du pont refusée six fois arrêtait la tranche (et le pilote après cinq erreurs de suite)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RACINE / "src"), str(RACINE / "tools")]

import cryptohftdata_rythme as RY  # noqa: E402


def test_les_creneaux_se_reservent_l_un_apres_l_autre(tmp_path: Path) -> None:
    attentes = [RY.reserver(tmp_path, pas_s=1.05, maintenant=100.0) for _ in range(3)]
    assert [round(a, 2) for a in attentes] == [0.0, 1.05, 2.1]
    assert RY.reserver(tmp_path, pas_s=1.05, maintenant=200.0) == 0.0, "rien d'attendu quand le site est libre"
    assert json.loads((tmp_path / RY.FICHIER).read_text(encoding="utf-8"))["prochain"] == 201.05


def test_un_creneau_reserve_trop_loin_ne_bloque_pas_sans_fin(tmp_path: Path) -> None:
    (tmp_path / RY.FICHIER).parent.mkdir(parents=True)
    (tmp_path / RY.FICHIER).write_text(json.dumps({"prochain": 10_000.0}), encoding="utf-8")
    assert RY.reserver(tmp_path, pas_s=1.0, maintenant=100.0) == 0.0
    (tmp_path / RY.FICHIER).write_text("illisible", encoding="utf-8")
    assert RY.reserver(tmp_path, pas_s=1.0, maintenant=100.0) == 0.0


def test_la_lecture_attend_son_tour_puis_lit(tmp_path: Path) -> None:
    dormis: list[float] = []
    lus: list[str] = []
    lire = RY.au_rythme_commun(lambda cle: lus.append(cle) or b"x", tmp_path, pas_s=5.0, dormir=dormis.append)
    assert lire("a") == b"x" and lire("b") == b"x"
    assert lus == ["a", "b"] and len(dormis) == 1 and 4.0 < dormis[0] <= 5.0


def test_deux_programmes_partagent_le_meme_rythme(tmp_path: Path) -> None:
    code = (f"import sys, time; sys.path.insert(0, {str(RACINE / 'tools')!r}); import cryptohftdata_rythme as RY\n"
            f"lire = RY.au_rythme_commun(lambda c: time.time(), {str(tmp_path)!r}, pas_s=0.3)\n"
            "print(' '.join(repr(lire(str(i))) for i in range(3)))")
    procs = [subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True) for _ in range(2)]
    instants = sorted(float(x) for p in procs for x in p.communicate(timeout=60)[0].split())
    assert len(instants) == 6
    assert min(b - a for a, b in zip(instants, instants[1:], strict=False)) >= 0.25, instants


def test_sans_le_verrou_on_attend_et_on_ne_lit_jamais_hors_rythme(tmp_path, monkeypatch):
    """15/12/2026, contre-audit de Grok Bot (n° 9) : après 30 s sans verrou, la lecture continuait SANS lui, et deux
    programmes pouvaient alors dépasser la limite. Désormais : on attend ; au-delà de la limite, erreur, rien n'est lu."""
    import os

    import pytest

    chemin = tmp_path / RY.FICHIER
    chemin.parent.mkdir(parents=True)
    chemin.write_text(json.dumps({"prochain": 0.0}), encoding="utf-8")
    fd = os.open(chemin, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        assert RY._verrouiller(fd)
        monkeypatch.setattr(RY, "ATTENTE_DU_VERROU_S", 0.2)
        with pytest.raises(TimeoutError):
            RY.reserver(tmp_path, pas_s=1.0, maintenant=100.0)
        lus: list[str] = []
        with pytest.raises(TimeoutError):
            RY.au_rythme_commun(lambda c: lus.append(c), tmp_path, pas_s=1.0)("a")
        assert lus == []
    finally:
        RY._deverrouiller(fd)
        os.close(fd)
    assert json.loads(chemin.read_text(encoding="utf-8")) == {"prochain": 0.0}, "rien écrit sans le verrou"
