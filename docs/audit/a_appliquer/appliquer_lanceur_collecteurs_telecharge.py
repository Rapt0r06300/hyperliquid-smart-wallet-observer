"""À lancer quand la fenêtre LANCER_COLLECTEURS (43536) est FERMÉE : double-clic = télécharger.

1. LANCER_COLLECTEURS_COPY_VAULT.cmd : bloc de routage (patch_lanceur_collecteurs.py) ;
2. tests/test_lanceur_collecteurs_telecharge.py : copié depuis le dossier de travail ;
3. tools/tester_cmds.py : COLLECTEUR = ["--direct"] (collecte, `long`) + COLLECTEUR_telecharge = [] (`danger`) ;
4. tests/test_tester_cmds_couvre_tout.py : un service continu n'a AUCUNE entrée `sur` (au lieu de « la dernière
   entrée vaut long »), et son entrée --direct reste `long`.
Refuse si un cmd.exe exécute encore LANCER_COLLECTEURS_COPY_VAULT.cmd.
"""
import shutil
import subprocess
import sys
from pathlib import Path

racine = Path(sys.argv[1])
ici = Path(__file__).resolve().parent

ps = ("Get-CimInstance Win32_Process -Filter \"Name='cmd.exe'\" | Where-Object { $_.CommandLine -match "
      "'LANCER_COLLECTEURS_COPY_VAULT' } | ForEach-Object { $_.ProcessId }")
encore = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout.split()
if encore and "--bac" not in sys.argv:          # --bac : essai sur une COPIE (bac à sable), jamais sur le vrai dépôt
    raise SystemExit(f"REFUS : LANCER_COLLECTEURS tourne encore (cmd.exe {encore}) : rien n'est modifié")

subprocess.run([sys.executable, "-I", str(ici / "patch_lanceur_collecteurs.py"), str(racine)], check=True)
shutil.copyfile(ici / "test_lanceur_collecteurs_telecharge.py", racine / "tests" / "test_lanceur_collecteurs_telecharge.py")

p = racine / "tools" / "tester_cmds.py"
t = p.read_bytes().decode("utf-8")
crlf = "\r\n" in t
nl = "\r\n" if crlf else "\n"
a = '    ("COLLECTEUR",            "LANCER_COLLECTEURS_COPY_VAULT.cmd", [],          1800,   "long"),'
assert t.count(a) == 1
b = nl.join([
    "    # 13/12/2026 — double-clic de LANCER_COLLECTEURS = TÉLÉCHARGER (TELECHARGER_DONNEES.cmd, réseau + écritures) :",
    "    # `danger`, jamais lancé par le harnais. La collecte en direct se teste avec `--direct`, comme avant.",
    '    ("COLLECTEUR",            "LANCER_COLLECTEURS_COPY_VAULT.cmd", ["--direct"], 1800,  "long"),',
    '    ("COLLECTEUR_telecharge", "LANCER_COLLECTEURS_COPY_VAULT.cmd", [],             0,   "danger"),'])
t = t.replace(a, b)
p.write_bytes(t.encode("utf-8"))

p = racine / "tests" / "test_tester_cmds_couvre_tout.py"
t = p.read_bytes().decode("utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
a = nl.join([
    "    par_fichier = {e[1]: e[4] for e in harnais.REGISTRE}",
    '    for fichier in ("LANCER_COLLECTEURS_COPY_VAULT.cmd", "LANCER_HYPERSMART.cmd"):',
    '        assert par_fichier.get(fichier) == "long", ('])
assert t.count(a) == 1
b = nl.join([
    "    # 13/12/2026 : un lanceur peut avoir plusieurs entrées (LANCER_COLLECTEURS : --direct = collecte `long`,",
    "    # double-clic = téléchargement `danger`) : AUCUNE ne doit être `sur`, et la collecte reste `long`.",
    "    par_fichier: dict[str, set[str]] = {}",
    "    for e in harnais.REGISTRE:",
    "        par_fichier.setdefault(e[1], set()).add(e[4])",
    '    for fichier in ("LANCER_COLLECTEURS_COPY_VAULT.cmd", "LANCER_HYPERSMART.cmd"):',
    '        assert "long" in par_fichier.get(fichier, set()) and "sur" not in par_fichier[fichier], ('])
t = t.replace(a, b)
p.write_bytes(t.encode("utf-8"))
print("appliqué : lanceur, test du lanceur, harnais et son test")
