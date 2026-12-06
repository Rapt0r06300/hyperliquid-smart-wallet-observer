"""Écriture refusée pour morcellement (WinError 665) : la collecte continue dans un ruban de SUITE (5/12/2026).

Mesuré le 5/12 : `copy_vault_trades_lane.jsonl` (15,1 Go, 1 650 747 morceaux) refuse toute écriture depuis le 1/12 ;
le collecteur « marché » (trades + bougies 1 min) n'écrit plus rien. Le fichier est tenu ouvert par l'affichage
suspendu des collecteurs (qu'on ne ferme pas : sa fin arrête la collecte) : on ne peut ni le renommer ni le refaire.
Florent : « Oula répare tout ».

Verrouille :
- une écriture normale ne change pas ;
- une écriture refusée pour morcellement part dans ``<ruban>_<chiffres>.jsonl`` (même famille pour le Certificateur),
  annoncée dans ``runtime/alertes_ecriture/<ruban>.suite`` ; le processus n'y revient plus ; un AUTRE processus
  (collecteur relancé) retrouve la même suite au lieu d'en créer une autre ;
- une écriture coupée en cours de route ne perd ni ne double aucune ligne ;
- toute autre erreur remonte comme avant, sans suite ;
- une suite elle-même refusée en reçoit une nouvelle ;
- à la session suivante (ruban neuf, écrivable), l'écriture revient au ruban normal.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.collection import collecte_fiable as CF  # noqa: E402
from hl_observer.datasets import coffre_certifie as C  # noqa: E402

VRAIE = CF._ecrire_en_fin


def _refus(p: Path, deja: int = 0, code: int = 665) -> OSError:
    e = OSError(22, "limitation du système de fichiers", str(p), code)
    e.octets_ecrits = deja
    return e


@pytest.fixture(autouse=True)
def _cache_vide():
    CF._SUITES.clear()
    CF._ALERTES_ECRITURE.clear()
    yield
    CF._SUITES.clear()
    CF._ALERTES_ECRITURE.clear()


def _ruban(tmp_path: Path) -> Path:
    p = tmp_path / "data" / "copy_vault_trades_lane.jsonl"
    p.parent.mkdir(parents=True)
    p.write_bytes(b'{"tid":0}\n')
    return p


def _refuser(monkeypatch, refuses: set[str], appels: list[str], partiel: dict[str, int] | None = None) -> None:
    def ecrire(p, donnees, fsync):
        appels.append(Path(p).name)
        if Path(p).name in refuses:
            deja = (partiel or {}).get(Path(p).name, 0)
            if deja:
                VRAIE(Path(p), donnees[:deja], fsync)
            raise _refus(Path(p), deja)
        return VRAIE(Path(p), donnees, fsync)

    monkeypatch.setattr(CF, "_ecrire_en_fin", ecrire)


def _lignes(dossier: Path) -> list[bytes]:
    out: list[bytes] = []
    for f in sorted(dossier.glob("*.jsonl")):
        out += f.read_bytes().splitlines()
    return out


def test_une_ecriture_normale_ne_change_pas(tmp_path, monkeypatch):
    p = _ruban(tmp_path)
    appels: list[str] = []
    _refuser(monkeypatch, set(), appels)
    CF.ajouter_atomique(p, '{"tid":1}\n', fins_texte=False)
    assert p.read_bytes() == b'{"tid":0}\n{"tid":1}\n'
    assert [x.name for x in p.parent.iterdir()] == [p.name]
    assert not (tmp_path / CF.DOSSIER_ALERTES_ECRITURE).exists()


def test_un_ruban_trop_morcele_continue_dans_sa_suite(tmp_path, monkeypatch):
    p = _ruban(tmp_path)
    appels: list[str] = []
    _refuser(monkeypatch, {p.name}, appels)
    assert CF.ajouter_atomique(p, '{"tid":1}\n', fins_texte=False) == len(b'{"tid":1}\n')
    CF.ajouter_atomique(p, '{"tid":2}\n', fins_texte=False)
    suites = [x for x in p.parent.glob("copy_vault_trades_lane_*.jsonl")]
    assert len(suites) == 1 and suites[0].read_bytes() == b'{"tid":1}\n{"tid":2}\n'
    assert C.detecter_famille(suites[0].name) == C.detecter_famille(p.name)      # même famille au Certificateur
    assert p.read_bytes() == b'{"tid":0}\n'                                       # l'ancien n'est pas touché
    assert appels == [p.name, suites[0].name, suites[0].name]                     # le refusé n'est plus retenté
    marque = tmp_path / CF.DOSSIER_ALERTES_ECRITURE / f"{p.name}.suite"
    assert marque.read_text(encoding="utf-8").strip() == suites[0].name
    alerte = (tmp_path / CF.DOSSIER_ALERTES_ECRITURE / f"{p.name}.json").read_text(encoding="utf-8")
    assert suites[0].name in alerte


def test_un_collecteur_relance_retrouve_la_meme_suite(tmp_path, monkeypatch):
    p = _ruban(tmp_path)
    appels: list[str] = []
    _refuser(monkeypatch, {p.name}, appels)
    CF.ajouter_atomique(p, '{"tid":1}\n', fins_texte=False)
    CF._SUITES.clear()                                                            # un autre processus
    CF.ajouter_atomique(p, '{"tid":2}\n', fins_texte=False)
    suites = list(p.parent.glob("copy_vault_trades_lane_*.jsonl"))
    assert len(suites) == 1 and suites[0].read_bytes() == b'{"tid":1}\n{"tid":2}\n'


@pytest.mark.parametrize("deja", [len(b'{"tid":1}\n{"tid":2}\n'), len(b'{"tid":1}\n{"tid":2}\n{"ti')])
def test_une_ecriture_coupee_ne_perd_ni_ne_double_aucune_ligne(tmp_path, monkeypatch, deja):
    p = _ruban(tmp_path)
    appels: list[str] = []
    _refuser(monkeypatch, {p.name}, appels, partiel={p.name: deja})
    CF.ajouter_atomique(p, '{"tid":1}\n{"tid":2}\n{"tid":3}\n', fins_texte=False)
    completes = [x for x in _lignes(p.parent) if x.startswith(b'{"tid"') and x.endswith(b"}")]
    assert sorted(completes) == [b'{"tid":0}', b'{"tid":1}', b'{"tid":2}', b'{"tid":3}']   # chacune UNE fois


def test_une_autre_erreur_remonte_comme_avant(tmp_path, monkeypatch):
    p = _ruban(tmp_path)

    def ecrire(p, donnees, fsync):
        raise _refus(Path(p), 0, code=5)

    monkeypatch.setattr(CF, "_ecrire_en_fin", ecrire)
    with pytest.raises(OSError):
        CF.ajouter_atomique(p, '{"tid":1}\n', fins_texte=False)
    assert not list(p.parent.glob("copy_vault_trades_lane_*.jsonl")) and not CF._SUITES


def test_une_suite_refusee_a_son_tour_en_recoit_une_nouvelle(tmp_path, monkeypatch):
    p = _ruban(tmp_path)
    appels: list[str] = []
    _refuser(monkeypatch, {p.name}, appels)
    CF.ajouter_atomique(p, '{"tid":1}\n', fins_texte=False)
    premiere = CF._SUITES[str(p)]
    _refuser(monkeypatch, {p.name, premiere.name}, appels)
    CF.ajouter_atomique(p, '{"tid":2}\n', fins_texte=False)
    seconde = CF._SUITES[str(p)]
    assert seconde != premiere and seconde.read_bytes() == b'{"tid":2}\n'
    assert C.detecter_famille(seconde.name) == C.detecter_famille(p.name)
    assert seconde.name.count("_") == p.name.count("_") + 1                      # pas de suffixe empilé
    assert (tmp_path / CF.DOSSIER_ALERTES_ECRITURE / f"{p.name}.suite").read_text(encoding="utf-8").strip() == seconde.name


def test_a_la_session_suivante_l_ecriture_revient_au_ruban_normal(tmp_path, monkeypatch):
    p = _ruban(tmp_path)
    appels: list[str] = []
    _refuser(monkeypatch, {p.name}, appels)
    CF.ajouter_atomique(p, '{"tid":1}\n', fins_texte=False)
    # relance des collecteurs : les rubans scellés partent aux archives, un ruban neuf, écrivable, prend leur place
    for f in list(p.parent.glob("*.jsonl")):
        f.unlink()
    CF._SUITES.clear()
    _refuser(monkeypatch, set(), appels)
    CF.ajouter_atomique(p, '{"tid":9}\n', fins_texte=False)
    assert p.read_bytes() == b'{"tid":9}\n' and not list(p.parent.glob("copy_vault_trades_lane_*.jsonl"))
