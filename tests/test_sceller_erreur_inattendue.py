"""Une erreur inattendue du scellement laisse une trace LISIBLE (4/12/2026).

Deux passages du Certificateur (2/12 à 20:03 et 4/12 à 06:07, après 90 et 109 minutes) sont sortis en code 1 sans
aucune trace : la fenêtre du Certificateur se referme à la fin de sa chaîne et emporte le message d'erreur. Désormais
la trace complète est écrite dans ``runtime/coffre_certifie/CERTIF_ERREUR_<date>.txt``, l'écran de suivi le dit, le
verrou est rendu et le code de sortie reste 1 (le lanceur continue de signaler l'échec).
"""
from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
sys.path.insert(0, str(RACINE / "tools"))

import sceller_coffre_local as S  # noqa: E402


def test_une_erreur_inattendue_est_ecrite_dans_un_fichier_date_et_rend_le_code_1(tmp_path: Path, monkeypatch) -> None:
    def panne(_args):
        raise RuntimeError("panne simulée au fichier 147")

    monkeypatch.setattr(S, "_aiguiller", panne)
    code = S._point_d_entree(["--root", str(tmp_path)])
    assert code == 1
    traces = list((tmp_path / "runtime" / "coffre_certifie").glob("CERTIF_ERREUR_*.txt"))
    assert len(traces) == 1
    texte = traces[0].read_text(encoding="utf-8")
    assert "RuntimeError" in texte and "panne simulée au fichier 147" in texte and "Traceback" in texte
    suivi = json.loads((tmp_path / "runtime" / "coffre_certifie" / "SUIVI_COFFRE.json").read_text(encoding="utf-8"))
    assert suivi["code"] == 1 and suivi["termine"] is True and "ERREUR INATTENDUE" in suivi["stage"]
    assert not (tmp_path / S.VERROU_RELPATH).exists(), "le verrou est rendu"


def test_ctrl_c_reste_un_arret_propre_et_n_ecrit_pas_de_trace_d_erreur(tmp_path: Path, monkeypatch) -> None:
    def interrompu(_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(S, "_aiguiller", interrompu)
    with contextlib.suppress(KeyboardInterrupt):
        S._point_d_entree(["--root", str(tmp_path)])
    assert not list((tmp_path / "runtime" / "coffre_certifie").glob("CERTIF_ERREUR_*.txt"))
    assert not (tmp_path / S.VERROU_RELPATH).exists()


# ---------------------------------------------------------------- 4/12/2026 : LA cause des trois plantages en code 1
# Trace écrite à 07:34:18 : PermissionError [WinError 5] « Accès refusé » au renommage LOCAL_INDEX.json.partial ->
# LOCAL_INDEX.json. Sous Windows, un fichier ne peut pas être remplacé pendant qu'un autre programme le lit ; le labo,
# qui préparait son corpus, relit cet index de 34 Mo à chaque tranche. Le scellement ne réessayait pas : il tombait.
def test_un_lecteur_qui_tient_l_index_ouvert_ne_fait_plus_tomber_le_scellement(tmp_path: Path) -> None:
    import threading

    cible = tmp_path / "LOCAL_INDEX.json"
    cible.write_text("{}", encoding="utf-8")
    lecteur = cible.open("rb")                         # comme le labo qui lit l'index à ce moment-là
    threading.Timer(0.8, lecteur.close).start()
    S._ecrire_json_atomique(cible, {"shards": [1]})
    assert json.loads(cible.read_text(encoding="utf-8")) == {"shards": [1]}
    assert not cible.with_suffix(".json.partial").exists()


def test_un_fichier_tenu_trop_longtemps_finit_par_une_erreur_claire_sans_rien_perdre(tmp_path: Path, monkeypatch) -> None:
    import sys as _sys

    if _sys.platform != "win32":
        return
    monkeypatch.setattr(S, "ESSAIS_DE_REMPLACEMENT", 3)
    monkeypatch.setattr(S.time, "sleep", lambda _s: None)
    cible = tmp_path / "LOCAL_INDEX.json"
    cible.write_text('{"ancien": true}', encoding="utf-8")
    with cible.open("rb"):
        try:
            S._ecrire_json_atomique(cible, {"nouveau": True})
        except PermissionError:
            pass
        else:
            raise AssertionError("un fichier tenu en permanence doit finir par une erreur, pas un succès inventé")
    assert json.loads(cible.read_text(encoding="utf-8")) == {"ancien": True}, "l'ancien index reste intact"
