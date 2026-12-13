"""LANCEUR UNIQUE (2026-07-25) — `LANCER_HYPERSMART.cmd` absorbe tous les anciens .cmd racine.

Ce test garde la migration : un seul .cmd actif, un dispatcher qui route CHAQUE sous-commande,
aucune baisse du no-real-trade, et une archive legale complete (chaque ancien .cmd copie en
.cmd.txt avec SHA-256 verifiable). « Rien n'echappe aux tests. »
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from hl_observer.ops.entrypoint_topology import ENTRYPOINT_ROLES

RACINE = Path(__file__).resolve().parents[1]
LANCEUR = RACINE / "LANCER_HYPERSMART.cmd"
ARCHIVE = RACINE / "docs" / "archive" / "legacy_cmd" / "2026-07-25"

CANONIQUES = ["status", "stop", "restart", "restart-userfills", "collectors", "report",
              "test", "audit", "replay", "moisson", "verify-oos", "github-push", "menu", "self-test"]


def _txt() -> str:
    return LANCEUR.read_text(encoding="utf-8", errors="ignore")


# ------------------------------------------------------------------ 1. dispatcher

def test_le_lanceur_a_un_dispatcher_et_un_autopilot():
    t = _txt()
    assert 'if not "%~1"=="" goto :dispatch' in t, "double-clic sans argument doit tomber sur l'AUTOPILOT"
    assert re.search(r'(?m)^:autopilot\b', t)
    assert re.search(r'(?m)^:dispatch\b', t)
    assert re.search(r'(?m)^:fin\b', t)


@pytest.mark.parametrize("sub", CANONIQUES)
def test_chaque_sous_commande_canonique_est_routee(sub):
    """Le dispatcher doit avoir une ligne `if /I "%SUB%"=="<sub>" goto :cmd_...` ET la cible existe."""
    t = _txt()
    m = re.search(r'if /I "%%SUB%%"=="%s"\s+goto :(\S+)' % re.escape(sub), t)
    assert m, "sous-commande %r absente du dispatcher" % sub
    cible = m.group(1)
    assert re.search(r'(?m)^:%s\b' % re.escape(cible), t), "label %r introuvable pour %r" % (cible, sub)


def test_les_collecteurs_sont_une_source_unique_reutilisee():
    """L'autopilot ET `collectors` appellent la MEME sous-routine :demarrer_collecteurs
    (pas de duplication des lignes 'start ... boucle_collecteur')."""
    t = _txt()
    assert re.search(r'(?m)^:demarrer_collecteurs\b', t)
    assert t.count("call :demarrer_collecteurs") >= 2, "autopilot + collectors doivent la reutiliser"


# ------------------------------------------------------------------ 2. securite / no-real-trade

def test_no_real_trade_preserve():
    t = _txt()
    assert "HL_ENV=paper" in t
    assert "HL_ENABLE_MAINNET_EXECUTION=0" in t
    assert "HL_ENABLE_TESTNET_EXECUTION=0" in t
    assert "SIMULATION_ONLY_UNTIL_MANUAL_REVIEW" in t
    assert "/exchange" not in t, "aucun endpoint d'execution reelle dans le lanceur"


def test_pas_de_fenetre_cachee_ni_kill_global():
    t = _txt()
    assert "WindowStyle Hidden" not in t, "les processus du lanceur ne se cachent pas (test single_launcher)"
    assert "taskkill /im python" not in t.lower()
    assert "taskkill /f /im python" not in t.lower()


def test_github_push_AUCUN_force_fast_forward_seulement():
    """25/07 Fix 3 : plus AUCUN force-push. github-push affiche status/diff, pousse en FAST-FORWARD
    uniquement, et refuse proprement une divergence distante — jamais de --force nulle part."""
    t = _txt()
    assert "--force" not in t, "aucun --force ne doit subsister dans le lanceur"
    assert "push --force" not in t
    m = re.search(r'(?ms)^:cmd_github\b.*?(?=^goto :fin)', t)
    assert m, "bloc :cmd_github introuvable"
    bloc = m.group(0)
    assert "git push" not in bloc.lower()
    assert "git status" not in bloc.lower()
    assert "POUSSER-GITHUB.cmd" in bloc
    assert 'set "RC=%ERRORLEVEL%"' in bloc


def test_portable_check_revalide_obligatoirement_un_clone_complet():
    t = _txt()
    m = re.search(r'(?ms)^:cmd_portablecheck\b.*?(?=^:cmd_portableinstall\b)', t)
    assert m
    bloc = m.group(0)
    assert "PORTABLE_FULL_CLONE_MANIFEST.json" in bloc
    assert "hl_observer.ops.portable_clone --verify" in bloc
    assert "--fast-verify" not in bloc
    assert bloc.index("hl_observer.ops.portable_clone --verify") < bloc.index(
        "PORTABLE_LAUNCHER_CHECK_OK"
    )


def test_commandes_portables_propaguent_immediatement_errorlevel():
    t = _txt()
    for label in ("portableinstall", "portablebuild", "portablezip"):
        m = re.search(rf'(?ms)^:cmd_{label}\b.*?(?=^:cmd_|\Z)', t)
        assert m, label
        lines = [line.strip() for line in m.group(0).splitlines() if line.strip()]
        invocation = next(
            index
            for index, line in enumerate(lines)
            if ("powershell" in line.lower() or '"%HYPERSMART_PYTHON%"' in line)
        )
        assert lines[invocation + 1] == 'set "RC=%ERRORLEVEL%"', label


def test_verrou_instance_unique_et_registre_pid():
    t = _txt()
    assert "8794" in t and "Test-NetConnection" in t, "verrou d'instance unique (UI deja active -> refus)"
    assert "launcher_pids.json" in t, "registre PID/run_id du lanceur"


# ------------------------------------------------------------------ 3. archive legale complete

def test_archive_existe_avec_manifeste_et_sommes():
    assert (ARCHIVE / "MANIFEST_MIGRATION.md").exists()
    assert (ARCHIVE / "SHA256SUMS.txt").exists()
    txts = list(ARCHIVE.glob("*.cmd.txt"))
    assert len(txts) >= 28, "les 28 anciens .cmd racine doivent etre archives en .cmd.txt"


def test_chaque_archive_a_un_sha256_valide():
    sommes = (ARCHIVE / "SHA256SUMS.txt").read_text(encoding="utf-8").strip().splitlines()
    assert sommes, "SHA256SUMS.txt ne doit pas etre vide"
    for ligne in sommes:
        sha, nom = ligne.split("  ", 1)
        f = ARCHIVE / nom
        assert f.exists(), "archive manquante : %s" % nom
        calc = hashlib.sha256(f.read_bytes()).hexdigest()
        assert calc == sha, "SHA-256 divergent pour %s" % nom


def test_le_lanceur_unique_n_est_pas_archive():
    """On archive les ABSORBES, jamais le lanceur lui-meme."""
    assert not (ARCHIVE / "LANCER_HYPERSMART.cmd.txt").exists()


# ------------------------------------------------------------------ 4. racine nettoyee

def test_la_racine_contient_uniquement_les_lanceurs_principaux_et_alinasync():
    """La racine expose quatre rôles principaux et AlinaSync, plus les lanceurs d'appoint
    ENREGISTRÉS (certificateur = sixième module de l'opérateur, suivi du coffre ouvert par la
    fermeture des collecteurs, rapport, nœud, rattrapage, ETA de collecte). Tout autre .cmd à la
    racine reste interdit — la politique n'interdit pas un appoint, elle interdit un NON CLASSÉ.

    ⚠️ Un lanceur racine se déclare à QUATRE endroits : cet ensemble, `ENTRYPOINT_ROLES`,
    `ROOT_SUPPORT_ENTRYPOINTS` et le registre de `tools/tester_cmds.py`. Le 16/11 le travail est
    resté à moitié fait et l'audit est demeuré rouge en se croyant réparé ; le 22/11 un
    `ETA_COLLECTE.cmd` non classé a fait tomber cinq tests d'un coup."""
    cmd_racine = {p.name for p in RACINE.glob("*.cmd")}
    assert cmd_racine == {
        "ALINA_SYNC_COMPLETE.cmd",
        "LANCER_COLLECTEURS_COPY_VAULT.cmd",
        "LANCER_HYPERSMART.cmd",
        "LANCER_LAB_QUANT_COPY_VAULT.cmd",
        "POUSSER-GITHUB.cmd",
        "Certificateur Coffre Fort.cmd",
        "SUIVI_COFFRE.cmd",
        "RAPPORT-COLLECTEURS.cmd",
        "Noeud-HL.cmd",
        "Installer Noeud HL.cmd",
        # 16/11/2026 : les deux manquants. CERTIFIER_EN_CONTINU.cmd etait deja sur
        # origin/main sans role — ce test etait donc rouge sur le HEAD publie.
        "CERTIFIER_EN_CONTINU.cmd",
        "RATTRAPAGE.cmd",
        # 22/11/2026 : l'ETA de collecte (lecture seule, aucun collecteur demarre ni arrete).
        "ETA_COLLECTE.cmd",
        # 9/12/2026 : le tableau du labo (lecture seule, PAPER, il n'écrit que sa propre page).
        "TABLEAU-DU-LABO.cmd",
        # 23/11/2026 : donnees externes gratuites recoupees -> coffre (etiquetees EXTERNE, rien de payant).
        "COFFRE_DONNEES_EXTERNES.cmd",
        # 30/11/2026 : tout CryptoHFTData (source externe gratuite, compte de Florent) -> certification EXTERNE, jamais SAFE.
        "TELECHARGER_TOUT_CRYPTOHFTDATA.cmd",
        # 13/12/2026 : telecharger au lieu de collecter (copies publiques verifiees -> admission au coffre, rien de payant).
        "TELECHARGER_DONNEES.cmd",
        # 26/11/2026 : OPTIMISE.cmd -- RETIRE : OPTIMISE.cmd mis a la corbeille par Florent le 26/11/2026 a 22:07 (« laisse tomber ») ; tools/optimise.py garde, non branche.
    }
    assert {name for name in cmd_racine if name in ENTRYPOINT_ROLES} == cmd_racine   # tous classés
    assert (RACINE / "ALINA_SYNC_COMPLETE.sh").is_file()
    support_scripts = {
        path.relative_to(RACINE).as_posix()
        for path in (RACINE / "tools" / "launchers").glob("*.cmd")
    }
    assert support_scripts == {
        path for path in ENTRYPOINT_ROLES if path.startswith("tools/launchers/")
    }
