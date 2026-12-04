"""Étape 1bis du Certificateur : les GARDES avant de publier le code puis de lancer AlinaSync (4/12/2026).

Florent, le 4/12/2026, devant « ATTENTION : [...] le SHA racine du reçu est ancien ; le labo reste fail-closed jusqu'à
actualisation AlinaSync » : « Alors modifie le certificateur pour que tout cela se fasse avant alinasync ! ».

AlinaSync refuse de synchroniser tant que le code local n'est pas publié (code 2, fail-closed, sans reset ni stash) :
l'ordre obligatoire est POUSSER-GITHUB.cmd PUIS ALINA_SYNC_COMPLETE.cmd, et le Certificateur scelle ENSUITE (son étape
2 vérifie le reçu AlinaSync et certifie dans le même passage ce qu'AlinaSync a rapatrié). Ce module ne pousse rien
lui-même : il dit seulement si le moment est sûr. Code 0 = on y va ; 1 = remis au passage suivant (raisons affichées).

Les gardes (règles de Florent et incidents vécus) :
  * le labo est ARRÊTÉ (1/12 : poussée + labo → creux de mémoire → collecteurs arrêtés) ;
  * aucune poussée ni AlinaSync déjà en cours (une poussée n'est jamais interrompue ni doublée) ;
  * au moins 4 Go de mémoire libre (les collecteurs d'abord) ;
  * jamais depuis un test (une suite de tests ne publie jamais rien).
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Iterable

#: Ce qui fait tourner le labo (lanceur, pilote, moteur, banc, études) — reconnu dans la ligne de commande.
LABO = ("lancer_lab_quant_copy_vault.cmd", "labo_autonome.py", "labo_deux_phases.py", "alina_quant_lab_console.py",
        "decouverte_copyvault.py", "etude_copiabilite.py", "garde_memoire_labo.py", "banc_des_hypotheses.py",
        "conduire_labo_par_tranches.py")
#: Une poussée ou un AlinaSync déjà en cours.
PUBLICATION = ("alina_git_code_sync.py", "sync_complete_clone.py", "pousser-github.cmd", "alina_sync_complete.cmd")
MEMOIRE_MIN_GO = 4.0


def _processus_en_cours() -> list[str]:
    import psutil

    moi, lignes = os.getpid(), []
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            if p.info["pid"] != moi and p.info["cmdline"]:
                lignes.append(" ".join(p.info["cmdline"]))
        except Exception:  # noqa: BLE001 - un processus disparu ou protégé ne compte pas
            continue
    return lignes


def _memoire_libre_go() -> float:
    import psutil

    return psutil.virtual_memory().available / 1e9


def gardes(*, processus: Iterable[str] | None = None, memoire_libre_go: float | None = None,
           sous_test: bool | None = None, memoire_min_go: float = MEMOIRE_MIN_GO) -> list[str]:
    """Les raisons de NE PAS publier maintenant (liste vide = on peut y aller)."""
    if sous_test is None:
        sous_test = "PYTEST_CURRENT_TEST" in os.environ
    lignes = [x.replace("\\", "/").lower() for x in (_processus_en_cours() if processus is None else processus)]
    libre = _memoire_libre_go() if memoire_libre_go is None else float(memoire_libre_go)
    raisons = []
    if sous_test:
        raisons.append("appel depuis un test : une suite de tests ne publie jamais rien")
    if any(m in x for x in lignes for m in LABO):
        raisons.append("le labo tourne (règle : jamais de poussée pendant le labo)")
    if any(m in x for x in lignes for m in PUBLICATION):
        raisons.append("une poussée ou un AlinaSync tourne déjà (jamais deux à la fois)")
    if libre < memoire_min_go:
        raisons.append(f"mémoire libre {libre:.1f} Go, sous le minimum de {memoire_min_go:.0f} Go (les collecteurs d'abord)")
    return raisons


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Gardes de l'étape 1bis du Certificateur (publier puis AlinaSync).")
    p.add_argument("--root", default=".")
    p.add_argument("--gardes", action="store_true", required=True)
    p.add_argument("--memoire-min-go", type=float, default=MEMOIRE_MIN_GO)
    args = p.parse_args(argv)
    raisons = gardes(memoire_min_go=args.memoire_min_go)
    if raisons:
        print("[REMIS] Publication du code et AlinaSync remis au passage suivant :")
        for r in raisons:
            print(f"        - {r}")
        print("        La certification continue avec le reçu AlinaSync actuel. Rien n'est supprimé.")
        return 1
    print(f"[OK] Labo arrêté, aucune poussée en cours, {_memoire_libre_go():.1f} Go libres : on publie le code "
          "(POUSSER-GITHUB), puis AlinaSync, puis on certifie.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
