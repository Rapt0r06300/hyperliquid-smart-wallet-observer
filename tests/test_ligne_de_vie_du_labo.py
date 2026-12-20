"""Le labo n'est plus muet pendant une étape longue (Grok Bot, tâche F, 15/12/2026, appliquée et ajustée par Claude).

Florent, 15/12/2026 : « Y'a rien qui va sur le labo ». Un juge écrit dans un fichier : l'écran restait vide 5 minutes.
Le pilote affiche donc, toutes les ``LIGNE_DE_VIE_S`` secondes, une ligne « étape | durée | RAM | dernière ligne de
l'outil ». Une étape qui écrit DÉJÀ dans la fenêtre (la phase 1, la phase 2) n'en reçoit pas : elle n'est pas muette,
et une ligne « (rien d'écrit encore) » toutes les 20 s pendant des heures serait fausse.
"""
from __future__ import annotations

import io
import sys
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import jours_avant_de_charger as avant  # noqa: E402
import labo_autonome_machine as machine  # noqa: E402

LENT = "import time\nfor k in range(4):\n    print(f'etape {k}', flush=True)\n    time.sleep(0.5)\n"


def _lancer(tmp_path: Path, monkeypatch, *, sortie: Path | None) -> tuple[dict, list[str]]:
    monkeypatch.setattr(machine, "LIGNE_DE_VIE_S", 0.5)
    script = tmp_path / "juge_lent.py"
    script.write_text(LENT, encoding="utf-8")
    ecran = io.StringIO()
    with redirect_stdout(ecran):
        r = machine.lancer_un_outil([sys.executable, script, "--mesurer", "--variante"], sortie=sortie,
                                    racine=tmp_path, periode_s=0.3)
    return r, [x for x in ecran.getvalue().splitlines() if "[vie " in x]


def test_une_etape_muette_qui_ecrit_dans_un_fichier_recoit_des_lignes_de_vie(tmp_path, monkeypatch):
    sortie = tmp_path / "juge.txt"
    r, vies = _lancer(tmp_path, monkeypatch, sortie=sortie)
    assert r["code"] == 0
    assert vies and all("juge_lent.py --mesurer --variante" in x and "RAM" in x for x in vies)
    assert any("etape" in x for x in vies)                       # l'avancement = la dernière ligne écrite par l'outil
    assert sortie.read_text().splitlines() == [f"etape {k}" for k in range(4)]   # le fichier de l'outil est intact


def test_une_etape_qui_ecrit_deja_dans_la_fenetre_ne_recoit_pas_de_ligne_de_vie(tmp_path, monkeypatch):
    r, vies = _lancer(tmp_path, monkeypatch, sortie=None)
    assert r["code"] == 0 and vies == []


def test_une_etape_courte_reste_muette_et_un_ecran_casse_ne_change_rien():
    ecrites: list[str] = []
    with avant.ligne_de_vie("courte", periode_s=0.5, ecrire=ecrites.append):
        pass
    assert ecrites == []

    def casse(_texte: str) -> None:
        raise OSError("écran fermé")

    with avant.ligne_de_vie("x", periode_s=0.05, ecrire=casse) as vie:
        vie.avancer(1, 2)
        total = sum(range(100_000))
    assert total == 4_999_950_000
