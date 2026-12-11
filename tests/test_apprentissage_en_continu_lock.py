from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "apprentissage_en_continu.py"


def _module():
    spec = importlib.util.spec_from_file_location("apprentissage_en_continu_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_un_pid_actif_d_une_ancienne_version_interdit_la_double_instance(tmp_path):
    module = _module()
    lock = tmp_path / "apprentissage.lock"
    lock.write_text(f"{os.getpid()}\n", encoding="utf-8")

    assert module._acquerir_verrou(lock, pid=os.getpid() + 1) is None
    assert lock.read_text(encoding="utf-8").strip() == str(os.getpid())


def test_point_entree_refuse_le_pid_legacy_actif_sans_lancer_une_passe(tmp_path, monkeypatch):
    module = _module()
    monkeypatch.setattr(module, "MODULE_AUTONOME_DESACTIVE", False)
    lock = tmp_path / module.VERROU
    lock.parent.mkdir(parents=True)
    owner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("the active learner must not run a second pass")

    monkeypatch.setattr(module.AP, "une_passe", fail_if_called)
    try:
        lock.write_text(f"{owner.pid}\n", encoding="ascii")
        assert module.main(["--racine", str(tmp_path)]) == 3
    finally:
        owner.terminate()
        owner.wait(timeout=5)


def test_un_pid_dont_la_vivacite_est_inconnue_ne_peut_pas_etre_remplace(tmp_path, monkeypatch):
    module = _module()
    lock = tmp_path / "apprentissage.lock"
    lock.write_text("424242\n", encoding="utf-8")

    def unknown(_pid):
        raise RuntimeError("liveness unavailable")

    monkeypatch.setattr(module, "_vivant", unknown)
    assert module._acquerir_verrou(lock, pid=os.getpid()) is None
    assert lock.read_text(encoding="utf-8").strip() == "424242"


def test_un_contenu_de_verrou_corrompu_est_refuse_sans_ecrasement(tmp_path):
    module = _module()
    lock = tmp_path / "apprentissage.lock"
    lock.write_text("pid-invalide\n", encoding="ascii")

    assert module._acquerir_verrou(lock, pid=os.getpid()) is None
    assert lock.read_text(encoding="ascii").strip() == "pid-invalide"


def test_un_pid_nul_est_refuse_comme_verrou_invalide(tmp_path):
    module = _module()
    lock = tmp_path / "apprentissage.lock"
    lock.write_text("0\n", encoding="ascii")

    assert module._acquerir_verrou(lock, pid=os.getpid()) is None
    assert lock.read_text(encoding="ascii").strip() == "0"


def test_un_verrou_stale_est_repris_sans_supprimer_le_fichier(tmp_path, monkeypatch):
    module = _module()
    lock = tmp_path / "apprentissage.lock"
    lock.write_text("424242\n", encoding="utf-8")
    monkeypatch.setattr(module, "_vivant", lambda _pid: False)

    handle = module._acquerir_verrou(lock, pid=os.getpid())
    assert handle is not None
    try:
        handle.seek(0)
        assert handle.read().decode("ascii").strip() == str(os.getpid())
    finally:
        module._liberer_verrou(handle)


def test_verrou_os_exclusif_empeche_deux_nouveaux_lanceurs(tmp_path):
    module = _module()
    lock = tmp_path / "apprentissage.lock"
    handle = module._acquerir_verrou(lock, pid=os.getpid())
    assert handle is not None
    code = (
        "import os, runpy, sys; from pathlib import Path; "
        "ns=runpy.run_path(sys.argv[1]); fn=ns['_acquerir_verrou']; "
        "fn.__globals__['_vivant']=lambda pid: False; "
        "h=fn(Path(sys.argv[2]), pid=os.getpid()); "
        "(ns['_liberer_verrou'](h), sys.exit(9)) if h is not None else sys.exit(0)"
    )
    try:
        child = subprocess.run(
            [sys.executable, "-c", code, str(SCRIPT), str(lock)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert child.returncode == 0, child.stderr
    finally:
        module._liberer_verrou(handle)


def test_arret_propre_libere_le_marqueur_et_conserve_le_fichier(tmp_path):
    module = _module()
    lock = tmp_path / "apprentissage.lock"
    pid = os.getpid()

    handle = module._acquerir_verrou(lock, pid=pid)
    assert handle is not None
    module._liberer_verrou(handle, pid=pid)

    assert lock.exists()
    assert lock.read_text(encoding="ascii").strip() == ""


def test_module_autonome_desactive_ne_prend_pas_de_verrou(tmp_path, monkeypatch, capsys):
    module = _module()

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("a retired learner must not acquire a lock or run a pass")

    monkeypatch.setattr(module, "_acquerir_verrou", fail_if_called)
    monkeypatch.setattr(module.AP, "une_passe", fail_if_called)
    assert module.main(["--racine", str(tmp_path)]) == 0
    assert "module autonome desactive" in capsys.readouterr().out
    assert not (tmp_path / module.VERROU).exists()
