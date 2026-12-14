"""TELECHARGER_DONNEES.cmd : commentaires et aide à jour (nouvelles sources du 13/12). CRLF gardé.
À lancer seulement fenêtre FERMÉE (refuse sinon, sauf --bac sur une copie).
Usage : python -I appliquer_quand_36160_ferme.py <racine> [--bac]
"""
import subprocess
import sys
from pathlib import Path

racine = Path(sys.argv[1])
# 13/12 23:5x : LANCER_COLLECTEURS (patché) APPELLE TELECHARGER_DONNEES.cmd dans SON cmd.exe, dont la ligne de
# commande ne nomme pas TELECHARGER_DONNEES : sa fenêtre ouverte compte donc aussi comme « tourne encore ».
ps = ("Get-CimInstance Win32_Process -Filter \"Name='cmd.exe'\" | Where-Object { $_.CommandLine -match "
      "'TELECHARGER_DONNEES|LANCER_COLLECTEURS_COPY_VAULT' } | ForEach-Object { $_.ProcessId }")
encore = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout.split()
if encore and "--bac" not in sys.argv:
    raise SystemExit(f"REFUS : TELECHARGER_DONNEES (ou LANCER_COLLECTEURS) tourne encore (cmd.exe {encore}) : rien n'est modifié")

p = racine / "TELECHARGER_DONNEES.cmd"
t = p.read_bytes().decode("utf-8")
assert "\r\n" in t and "\n" not in t.replace("\r\n", "")
N = "\r\n"
rempl = [
 ("rem           - Hydromancer : fills spot, HIP-4, TWAP et journee du krach, gardes entiers" + N,
  "rem           - Hydromancer : fills spot, HIP-4, TWAP et journee du krach, gardes entiers" + N +
  "rem           - SQD Portal : fills complets des comptes suivis APRES Hydromancer (sans cle)" + N +
  "rem           - ProbioticFarmer : photos QUOTIDIENNES des positions, fills d'avant Hydromancer," + N +
  "rem             contextes de marche (asset_ctxs), liquidations" + N +
  "rem           - CryptoHFTData sans compte : carnets, trades, prix mark, interet ouvert manquants" + N +
  "rem           - gionuibk : carnets L2 officiels du 28/07 au 28/09/2025, recompresses, relus identiques" + N +
  "rem           - photo des positions de tous les comptes par l'API publique (une par jour, lecture seule)" + N +
  "rem           - positions des jours sans photo : PROUVEES par la chaine des fills entre deux photos" + N +
  "rem           - couverture du labo jour par jour (runtime\\history\\telechargements\\COUVERTURE_LABO.json)" + N),
 ("rem     --jobs stats contexte binance chainticks hydromancer fills fills_entiers   (defaut : tout)" + N,
  "rem     --jobs stats contexte binance chainticks hydromancer sqd cryptohftdata fills fills_entiers" + N +
  "rem            probioticfarmer positions_api positions gionuibk   (defaut : tout)" + N +
  "rem     --max-heures-chd N / --max-heures-gionuibk N : budget en heures (defaut 3)" + N),
 ("echo   Sources et secours : config\\sources_donnees.json" + N,
  "echo   Sources et secours : config\\sources_donnees.json" + N +
  "echo   --jobs : stats contexte binance chainticks hydromancer sqd cryptohftdata fills fills_entiers" + N +
  "echo            probioticfarmer positions_api positions gionuibk ^(defaut : tous^)" + N +
  "echo   --max-heures-chd N, --max-heures-gionuibk N : budget en heures ^(defaut 3^)" + N +
  "echo   Couverture jour par jour : runtime\\history\\telechargements\\COUVERTURE_LABO.json" + N),
]
for a, b in rempl:
    assert t.count(a) == 1, a[:70]
    t = t.replace(a, b)
p.write_bytes(t.encode("utf-8"))
print("appliqué : TELECHARGER_DONNEES.cmd (commentaires + aide)")
