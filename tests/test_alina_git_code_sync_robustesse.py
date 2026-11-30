"""Robustesse du moteur POUSSER-GITHUB (30/11/2026) : reprise unique si git n'a pas DEMARRE, codes Windows traduits,
chemin git relatif resolu. Aucune commande git reelle n'est lancee ici."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import alina_git_code_sync as S  # noqa: E402


def _fini(code, sortie=b"", erreur=b""):
    return subprocess.CompletedProcess(["git"], code, sortie, erreur)


def test_un_demarrage_rate_est_repris_une_seule_fois(monkeypatch, tmp_path):
    appels = []
    reponses = iter([_fini(3221225794), _fini(0, b"ok")])
    monkeypatch.setattr(S, "_run_git_une_fois", lambda *a, **k: appels.append(a) or next(reponses))
    monkeypatch.setattr(S.time, "sleep", lambda _s: None)
    r = S._run_git(tmp_path, "git", ["add", "x"])
    assert r.returncode == 0 and len(appels) == 2


def test_un_vrai_echec_de_git_n_est_jamais_repris(monkeypatch, tmp_path):
    appels = []
    monkeypatch.setattr(S, "_run_git_une_fois", lambda *a, **k: appels.append(a) or _fini(128, b"", b"fatal: x"))
    assert S._run_git(tmp_path, "git", ["add", "x"]).returncode == 128 and len(appels) == 1
    appels.clear()
    # meme code « demarrage impossible », mais git a ECRIT quelque chose : il a donc demarre -> pas de reprise
    monkeypatch.setattr(S, "_run_git_une_fois", lambda *a, **k: appels.append(a) or _fini(3221225794, b"", b"msg"))
    assert S._run_git(tmp_path, "git", ["add", "x"]).returncode == 3221225794 and len(appels) == 1


def test_une_seconde_panne_de_demarrage_remonte_sans_boucler(monkeypatch, tmp_path):
    appels = []
    monkeypatch.setattr(S, "_run_git_une_fois", lambda *a, **k: appels.append(a) or _fini(3221225794))
    monkeypatch.setattr(S.time, "sleep", lambda _s: None)
    assert S._run_git(tmp_path, "git", ["add", "x"]).returncode == 3221225794 and len(appels) == 2


def test_les_codes_windows_sont_expliques():
    assert "0xC0000142" in S._explication_code_git(3221225794)
    assert "0xC0000142" in S._explication_code_git(-1073741502)
    assert "interrompu" in S._explication_code_git(3221225786)
    assert S._explication_code_git(1) is None and S._explication_code_git(None) is None


def test_un_chemin_git_relatif_devient_absolu_et_un_nom_nu_reste_dans_le_path(tmp_path, monkeypatch):
    (tmp_path / "tools" / "git" / "cmd").mkdir(parents=True)
    exe = tmp_path / "tools" / "git" / "cmd" / "git.exe"
    exe.write_bytes(b"")
    monkeypatch.chdir(tmp_path)
    assert S._chemin_git("tools/git/cmd/git.exe", tmp_path) == str(exe.resolve())
    assert S._chemin_git("git", tmp_path) == "git"
    assert S._chemin_git(str(exe), tmp_path) == str(exe)
    assert S._chemin_git("introuvable/git.exe", tmp_path) == "introuvable/git.exe"
