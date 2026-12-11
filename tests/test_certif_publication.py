"""Le Certificateur publie le code PUIS lance AlinaSync, AVANT de sceller (4/12/2026).

Florent, le 4/12/2026, devant « ATTENTION : [...] le SHA racine du reçu est ancien ; le labo reste fail-closed jusqu'à
actualisation AlinaSync » : « Alors modifie le certificateur pour que tout cela se fasse avant alinasync ! ». AlinaSync
refuse de tourner tant que le code local n'est pas publié (code 2) : l'ordre obligatoire est POUSSER-GITHUB puis
AlinaSync, puis la certification. Gardes : jamais pendant que le labo tourne (incident du 1/12 : poussée + labo →
creux de mémoire → collecteurs arrêtés), jamais deux poussées à la fois, jamais sous 4 Go libres, jamais depuis un test.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
CERTIFICATEUR = RACINE / "Certificateur Coffre Fort.cmd"
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import certif_publication as P  # noqa: E402


def test_les_gardes_laissent_passer_quand_tout_est_calme() -> None:
    assert P.gardes(processus=["python collecter_market_lane.py", "cmd /c Certificateur Coffre Fort.cmd"],
                    memoire_libre_go=8.0, sous_test=False) == []


def test_jamais_pendant_que_le_labo_tourne_ni_pendant_une_autre_poussee() -> None:
    r = P.gardes(processus=["python tools/labo_autonome.py --boucle"], memoire_libre_go=8.0, sous_test=False)
    assert len(r) == 1 and "labo" in r[0]
    r = P.gardes(processus=["python tools/alina_git_code_sync.py --root ."], memoire_libre_go=8.0, sous_test=False)
    assert len(r) == 1 and "déjà" in r[0]
    r = P.gardes(processus=["python tools/sync_complete_clone.py --download-safe"], memoire_libre_go=8.0, sous_test=False)
    assert len(r) == 1 and "déjà" in r[0]


def test_jamais_sous_quatre_go_libres_ni_depuis_un_test() -> None:
    r = P.gardes(processus=[], memoire_libre_go=3.9, sous_test=False)
    assert len(r) == 1 and "mémoire" in r[0]
    assert any("test" in x for x in P.gardes(processus=[], memoire_libre_go=8.0, sous_test=True))
    assert P.gardes(processus=[], memoire_libre_go=8.0) != [], "sous pytest, la garde se lève toute seule"


def _bloc_1bis() -> list[str]:
    lignes = [x.strip() for x in CERTIFICATEUR.read_text(encoding="utf-8").splitlines()
              if x.strip() and not x.strip().lower().startswith("rem")]
    debut = next(i for i, x in enumerate(lignes) if x.startswith("echo === ETAPE 1bis"))
    fin = next(i for i, x in enumerate(lignes) if x.startswith("echo === ETAPE 2/5"))
    return lignes[debut:fin]


def test_l_etape_1bis_publie_puis_lance_alinasync_seulement_si_la_publication_a_reussi() -> None:
    bloc = _bloc_1bis()
    gardes = next(i for i, x in enumerate(bloc) if "certif_publication.py" in x and "--gardes" in x)
    sans_pause = next(i for i, x in enumerate(bloc) if x == 'set "HYPERSMART_PUSH_NO_PAUSE=1"')
    pousser = next(i for i, x in enumerate(bloc) if x == 'call "%CV_ROOT%POUSSER-GITHUB.cmd"')
    condition = next(i for i, x in enumerate(bloc) if x == 'if "!RC_PUB!"=="0" (')
    alina = next(i for i, x in enumerate(bloc) if x == 'call "%CV_ROOT%ALINA_SYNC_COMPLETE.cmd"')
    assert gardes < sans_pause < pousser < condition < alina
    texte = CERTIFICATEUR.read_text(encoding="utf-8")
    assert 'if /I "%%~A"=="--sans-publication" set "PUBLIER="' in texte
    assert 'if "%CV_SANS_PUBLICATION%"=="1" set "PUBLIER="' in texte
    assert all(x.isascii() for x in bloc), "l'étape 1bis est écrite en ASCII (console du Certificateur)"
    brut = CERTIFICATEUR.read_bytes().decode("utf-8")
    assert "\n" not in brut.replace("\r\n", ""), "fins de ligne CRLF partout"


def test_le_harnais_des_lanceurs_ne_publie_jamais() -> None:
    import tester_cmds as T

    assert T.ENV_NO_PAUSE.get("CV_SANS_PUBLICATION") == "1"


def _faux_certificateur(
    tmp_path: Path, *, gardes_rc: int, pousser_rc: int, alina_rc: int = 0
) -> tuple[Path, Path, dict[str, str]]:
    shutil.copy(CERTIFICATEUR, tmp_path / CERTIFICATEUR.name)
    tools = tmp_path / "tools"
    tools.mkdir()
    for launcher in ("launcher_lifecycle.cmd", "launcher_log.cmd"):
        (tools / launcher).write_text("@echo off\r\nexit /b 0\r\n", encoding="utf-8")
    stub = """import os, sys
from pathlib import Path
name = Path(__file__).name
with Path(os.environ['FAKE_CERT_CALLS']).open('a', encoding='utf-8') as calls:
    calls.write(name + '\\n')
raise SystemExit(int(os.environ['FAKE_GARDES_RC']) if name == 'certif_publication.py' else 0)
"""
    for script in ("rattrapage_complet.py", "certif_publication.py", "sceller_coffre_local.py",
                   "cryptohftdata_compacteur.py", "catalogue_labo.py", "conduire_labo_par_tranches.py",
                   "coffre_derives.py"):  # 10/12/2026 : scellé sans les dérivés du labo, le Certificateur rend 35 (Codex)
        (tools / script).write_text(stub, encoding="utf-8")
    calls = tmp_path / "calls.txt"
    for nom, rc in (("POUSSER-GITHUB.cmd", pousser_rc), ("ALINA_SYNC_COMPLETE.cmd", alina_rc)):
        (tmp_path / nom).write_text(
            f'@echo off\r\n>>"%FAKE_CERT_CALLS%" echo {nom} pause=%HYPERSMART_PUSH_NO_PAUSE%\r\nexit /b {rc}\r\n',
            encoding="ascii")
    env = {**os.environ, "CV_NO_OPEN": "1", "FAKE_CERT_CALLS": str(calls), "FAKE_GARDES_RC": str(gardes_rc),
           "PATH": os.pathsep.join((str(Path(sys.executable).parent), str(Path(os.environ["SYSTEMROOT"]) / "System32"),
                                    os.environ.get("PATH", "")))}
    env.pop("CV_SANS_PUBLICATION", None)
    return tmp_path / CERTIFICATEUR.name, calls, env


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
@pytest.mark.parametrize("gardes_rc,pousser_rc,options,attendu", [
    (0, 0, [], ["rattrapage_complet.py", "certif_publication.py", "POUSSER-GITHUB.cmd pause=1",
                "ALINA_SYNC_COMPLETE.cmd pause=1", "sceller_coffre_local.py"]),
    (0, 3, [], ["rattrapage_complet.py", "certif_publication.py", "POUSSER-GITHUB.cmd pause=1", "sceller_coffre_local.py"]),
    (1, 0, [], ["rattrapage_complet.py", "certif_publication.py", "sceller_coffre_local.py"]),
    (0, 0, ["--sans-publication"], ["rattrapage_complet.py", "sceller_coffre_local.py"]),
])
def test_le_vrai_lanceur_enchaine_publication_alinasync_puis_scellement(tmp_path, gardes_rc, pousser_rc, options,
                                                                         attendu) -> None:
    cmd, calls, env = _faux_certificateur(tmp_path, gardes_rc=gardes_rc, pousser_rc=pousser_rc)
    r = subprocess.run(["cmd", "/c", str(cmd), *options], cwd=tmp_path, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    vus = calls.read_text(encoding="utf-8").splitlines()
    assert vus[:len(attendu)] == attendu, r.stdout[-1500:]
    assert r.returncode == 0, "une publication ou un AlinaSync manqué n'échoue jamais la certification"
    if pousser_rc:
        assert "Publication du code non faite (code 3)" in r.stdout


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_une_synchro_alinasync_partielle_n_empeche_pas_le_scellement(tmp_path: Path) -> None:
    """Le code 6 garde le défaut visible et permet au certificateur de scanner ce qui est déjà là."""
    cmd, calls, env = _faux_certificateur(tmp_path, gardes_rc=0, pousser_rc=0, alina_rc=6)
    r = subprocess.run(
        ["cmd", "/c", str(cmd)], cwd=tmp_path, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )

    sequence = calls.read_text(encoding="utf-8").splitlines()
    assert sequence[:5] == [
        "rattrapage_complet.py",
        "certif_publication.py",
        "POUSSER-GITHUB.cmd pause=1",
        "ALINA_SYNC_COMPLETE.cmd pause=1",
        "sceller_coffre_local.py",
    ], r.stdout[-1600:]
    assert "AlinaSync non termine (code 6)" in r.stdout
    assert "on certifie quand meme" in r.stdout
    assert r.returncode == 0


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_le_drapeau_d_environnement_coupe_la_publication(tmp_path) -> None:
    cmd, calls, env = _faux_certificateur(tmp_path, gardes_rc=0, pousser_rc=0)
    env["CV_SANS_PUBLICATION"] = "1"
    subprocess.run(["cmd", "/c", str(cmd)], cwd=tmp_path, env=env, capture_output=True, timeout=60)
    assert "certif_publication.py" not in calls.read_text(encoding="utf-8")
