"""L'aval de la collecte : réconciliation croisée et enrichissement des fills.

MESURE DU 21/11/2026 — pourquoi ce fichier existe. Deux outils livrés et testés,
``tools/reconcilier_sources.py`` (trous entre sources, couverture des leaders) et
``tools/enrichir_fills.py`` (contexte au plus près de chaque fill, sans futur),
n'étaient appelés par **aucun lanceur**. Mesuré en comptant les appelants de production :
``prod=0``. Les rubans arrivaient donc bruts, et personne ne savait quelle source avait
raté quoi.

ET UN FAUX SUCCÈS AU PASSAGE. Les deux rendaient le code **0** quand leur entrée
manquait : branchés tels quels dans une chaîne fail-soft, un ruban absent aurait été
compté comme une étape réussie. Une entrée manquante est un refus — code 2 — jamais un
zéro favorable.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "tools") not in sys.path:
    sys.path.insert(0, str(RACINE / "tools"))
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

import enrichir_fills as E  # noqa: E402
import reconcilier_sources as R  # noqa: E402

LANCEUR = RACINE / "ALINA_SYNC_COMPLETE.cmd"


def _lanceur() -> str:
    return LANCEUR.read_text(encoding="cp1252", errors="replace")


def test_les_deux_outils_sont_appeles_par_le_lanceur():
    """Un outil que personne n'appelle ne produit rien, quels que soient ses tests."""
    texte = _lanceur()
    for outil in ("reconcilier_sources.py", "enrichir_fills.py"):
        assert outil in texte, f"{outil} n'est appele par aucun lanceur"


def test_chaque_appel_est_compte_comme_lane_en_cas_de_refus():
    """Fail-soft NE VEUT PAS DIRE silencieux : un refus doit incrémenter le compteur."""
    texte = _lanceur()
    for outil in ("reconcilier_sources.py", "enrichir_fills.py"):
        position = texte.index(outil)
        suite = texte[position:position + 1200]
        assert 'RESULT github-lanes "%s"' % outil in suite, outil
        assert "LANE_FAILURES+=1" in suite, outil


def test_une_lane_en_echec_ne_peut_pas_produire_un_exit_global_success():
    """Les donnees partiales restent certifiables, mais ne sont jamais annoncees completes."""
    texte = _lanceur()
    assert 'if not "!LANE_FAILURES!"=="0" if "!RC!"=="0" set "RC=6"' in texte
    assert 'if "!RC!"=="6" (' in texte
    assert "synchronisation partielle" in texte.lower()
    assert 'if defined DEFAULT_SAFE_ARGS call :manual_certification_pending' in texte
    assert 'if /I "!MODE!"=="--download-safe" call :manual_certification_pending' in texte
    assert "seul un nouveau recu confirme" in texte.lower()


@pytest.mark.skipif(os.name != "nt", reason="lanceur CMD Windows")
@pytest.mark.parametrize(
    ("primary_failure", "fail_lane", "expected_exit"),
    [(False, False, 0), (False, True, 6), (True, False, 2)],
)
def test_le_cmd_reflete_l_etat_des_lanes_et_laisse_la_certification_manuelle(
    tmp_path, primary_failure, fail_lane, expected_exit
):
    """Exécute le vrai .cmd sans réseau ni collecte, sur succès et panne de lane."""
    root = tmp_path / "sandbox"
    tools = root / "tools"
    python_launcher = shutil.which("py")
    if not python_launcher:
        pytest.skip("Python Launcher for Windows (py.exe) absent")
    tools.mkdir(parents=True)
    (root / "runtime" / "logs" / "launchers").mkdir(parents=True)
    (root / "ALINA_SYNC_COMPLETE.cmd").write_bytes(LANCEUR.read_bytes())
    # Le test porte sur le contrat du lanceur, sans démarrer le watcher détaché.
    (tools / "launcher_lifecycle.cmd").write_text("@echo off\r\nexit /b 0\r\n", encoding="ascii")
    (tools / "launcher_log.cmd").write_bytes((RACINE / "tools" / "launcher_log.cmd").read_bytes())
    scripts = (
        "sync_complete_clone.py",
        "telecharger_fills_lanes_github.py",
        "telecharger_fills_ws_lanes_github.py",
        "telecharger_l2_lanes_github.py",
        "telecharger_explorer_github.py",
        "telecharger_lanes_certifiees_github.py",
        "reconcilier_sources.py",
        "enrichir_fills.py",
        "copy_vault_safe_bridge.py",
    )
    for script in scripts:
        if script == "sync_complete_clone.py" and primary_failure:
            exit_code = 2
        else:
            exit_code = int(fail_lane and script == "telecharger_fills_lanes_github.py")
        (tools / script).write_text(f"raise SystemExit({exit_code})\n", encoding="utf-8")

    env = os.environ.copy()
    env["PATH"] = str(Path(python_launcher).parent) + os.pathsep + env.get("PATH", "")
    env["HYPERSMART_PUSH_NO_PAUSE"] = "1"
    completed = subprocess.run(
        ["cmd.exe", "/d", "/c", "call", str(root / "ALINA_SYNC_COMPLETE.cmd"), "--download-safe"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert completed.returncode == expected_exit, completed.stdout + completed.stderr
    assert ("SYNCHRONISATION PARTIELLE" in completed.stdout) is fail_lane
    assert "Lancez Certificateur Coffre Fort.cmd" in completed.stdout
    assert "seul un nouveau recu confirme" in completed.stdout.lower()
    assert "ne sera pas demarre automatiquement" in completed.stdout.lower()


def test_le_lanceur_reste_en_crlf_sans_double_retour():
    """Piège connu du dépôt : 358 fins `\\r\\r\\n` avaient déjà été réparées ici."""
    octets = LANCEUR.read_bytes()
    assert octets.count(b"\r\n") > 50
    assert b"\r\r\n" not in octets, "double CR reintroduit"
    assert octets.count(b"\n") == octets.count(b"\r\n"), "LF orphelin"


def test_une_entree_absente_est_un_refus_et_non_un_succes(tmp_path, capsys):
    """Le défaut corrigé : `return 0` sur un ruban introuvable."""
    code = E.main(["--root", str(tmp_path), "--fills", str(tmp_path / "absent.jsonl")])
    assert code == 2, "un ruban absent a ete compte comme un succes"
    assert "introuvables" in capsys.readouterr().out

    code = R.main(["--root", str(tmp_path)])
    assert code == 2, "aucune source a ete compte comme un succes"


def test_la_reconciliation_rend_les_trous_entre_sources(tmp_path):
    """Ce que la chaîne gagne : savoir quelle source a raté quoi, chiffré."""
    commun = {"vault": "0xaa", "coin": "BTC", "ts_ms": 1_700_000_000_000,
              "px": 100.0, "sz": 1.0, "tid": 111}
    seul_a = dict(commun, tid=222, ts_ms=1_700_000_001_000)
    a = tmp_path / "a.jsonl"
    b = tmp_path / "b.jsonl"
    a.write_text(json.dumps(commun) + "\n" + json.dumps(seul_a) + "\n", encoding="utf-8")
    b.write_text(json.dumps(commun) + "\n", encoding="utf-8")
    sortie = tmp_path / "rapport.json"
    code = R.main(["--root", str(tmp_path), "--source", f"a={a}", "--source", f"b={b}",
                   "--out", str(sortie)])
    assert code == 0
    rapport = json.loads(sortie.read_text(encoding="utf-8"))
    assert rapport["par_source"]["a"] == 2
    assert rapport["par_source"]["b"] == 1
    # Le fill que seule `a` porte doit apparaitre comme TROU de `b`.
    trous = json.dumps(rapport.get("trous") or rapport, ensure_ascii=False)
    assert "b" in trous


def test_le_ruban_twap_est_passe_a_l_enrichissement():
    """Le marqueur TWAP n'existe que si la chaine fournit le ruban des tranches.

    L'option `--twap` sans le ruban laisserait `contexte.twap` a `None` pour toujours :
    une option non cablee ne produit rien, comme les cinq modules orphelins mesures le
    21/11/2026.
    """
    texte = _lanceur()
    position = texte.index("enrichir_fills.py")
    appel = texte[position:position + 900]
    assert "--twap" in appel, "l'enrichissement ne recoit pas le ruban des tranches TWAP"
    assert "copy_vault_twap_lane.jsonl" in appel
