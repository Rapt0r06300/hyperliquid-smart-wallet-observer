"""Étape zstd du Certificateur : convertit le coffre du gzip au zstd, SANS PERTE (4/12/2026, n° 270).

DEMANDE DE FLORENT, le 4/12/2026 : « pour le ztd ou un truc comme ça pour la compression je suis ok », puis
« met le dans le certificateur ». Lancée par ``Certificateur Coffre Fort.cmd`` après le scellement, sous le verrou du
Certificateur, dans un budget de temps : ce qui n'est pas fait reprend au passage suivant. Le détail (garanties,
exclusions, reprise) est dans ``src/hl_observer/datasets/coffre_zstd.py``.

    tools\\python\\python.exe tools\\coffre_zstd.py --audit          liste les lecteurs du coffre pas encore prêts
    tools\\python\\python.exe tools\\coffre_zstd.py --budget-s 2700  convertit pendant 45 minutes au plus

Codes de sortie : 0 = fait, budget atteint ou refus prudent (lecteurs pas prêts) ; 2 = verrou tenu ailleurs ;
1 = index illisible ; 3 = ``--audit`` a trouvé des lecteurs pas prêts. PAPER : aucune requête réseau, aucun ordre.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE, RACINE / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.datasets import coffre_zstd as Z  # noqa: E402

RAPPORT = Path("runtime") / "coffre_certifie" / "ZSTD_DERNIER_PASSAGE.json"


def _priorite_basse() -> None:
    """Les collecteurs passent d'abord : la conversion tourne en priorité « inférieure à la normale »."""
    try:
        import ctypes

        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    except (AttributeError, OSError):
        pass


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(description="Étape zstd du Certificateur (sans perte, sous verrou, avec budget).")
    parseur.add_argument("--root", default=str(RACINE))
    parseur.add_argument("--budget-s", type=float, default=2700.0, help="durée maximale de conversion (défaut 45 min)")
    parseur.add_argument("--niveau", type=int, default=Z.NIVEAU)
    parseur.add_argument("--fils", type=int, default=0, help="cœurs pour la compression (0 = un seul)")
    # 5/12/2026 — Florent : « Je crois qu'il n'a rien compressé (attention pas de perte de données !!) », « Fais tout ».
    # L'étape n'avait jamais tourné dans un passage (217 fragments sur 18 867 en zstd) : tout le coffre en un passage,
    # le travail de chaque fragment réparti sur plusieurs fils, dans le budget CPU du Certificateur (6 cœurs, 60 %).
    parseur.add_argument("--jusqu-au-bout", action="store_true", help="aucune limite de temps : tout le coffre éligible")
    parseur.add_argument("--travailleurs", type=int, default=1,
                         help="fils de conversion (fragments traités en même temps) ; > 1 seulement dans le budget CPU")
    parseur.add_argument("--audit", action="store_true", help="liste les lecteurs pas encore prêts, sans rien convertir")
    args = parseur.parse_args(argv)
    root = Path(args.root).resolve()

    if args.audit:
        trouves = Z.lecteurs_pas_prets(root)
        fichiers = sorted({t["fichier"] for t in trouves})
        for t in trouves:
            print(f"  {t['fichier']}:{t['ligne']}  [{t['motif']}]  {t['extrait']}")
        print(f"{len(trouves)} lecture(s) gzip ou motif(s) « .gz » dans {len(fichiers)} module(s) du coffre."
              if trouves else "Tous les lecteurs du coffre savent lire le zstd.")
        return 3 if trouves else 0

    _priorite_basse()
    travailleurs = max(1, int(args.travailleurs))
    if travailleurs > 1:
        try:
            from hl_observer.ops import budget_cpu_certificateur as B

            B.borner_ce_processus()            # 6 cœurs physiques, 60 % : la limite fixée par Florent pour le Certificateur
        except (ImportError, OSError) as exc:
            print(f"[INFO] budget CPU non posé ({type(exc).__name__}) : conversion sur un seul fil.", flush=True)
            travailleurs = 1
    budget = None if args.jusqu_au_bout else args.budget_s
    debut = time.time()
    print(f"Conversion zstd niveau {args.niveau}, "
          + ("jusqu'au bout" if budget is None else f"budget {budget / 60:.0f} min")
          + f", {travailleurs} fil(s) ; rien n'est retiré avant relecture identique et inscription dans l'index.",
          flush=True)
    bilan = Z.convertir_le_coffre(root, budget_s=budget, niveau=args.niveau, fils=args.fils,
                                  dire=lambda texte: print(texte, flush=True), travailleurs=travailleurs)
    bilan["duree_s"] = round(time.time() - debut, 1)
    rapport = root / RAPPORT
    rapport.parent.mkdir(parents=True, exist_ok=True)
    rapport.write_text(json.dumps(bilan, ensure_ascii=False, indent=2), encoding="utf-8")
    statut = bilan["statut"]
    gagne = (bilan["octets_avant"] - bilan["octets_apres"]) / 1e9
    if statut == "REFUS_LECTEURS":
        print(f"[ATTENTE] Rien converti : {bilan['lecteurs_pas_prets']} lecture(s) du coffre ne savent pas encore lire le "
              "zstd (liste : tools\\coffre_zstd.py --audit). Le coffre reste en gzip, intact.")
        return 0
    if statut == "VERROU_PRIS":
        print(f"[ATTENTE] Rien converti : {bilan.get('explication')}.")
        return 2
    if statut == "INDEX_ILLISIBLE":
        print("[ERREUR] LOCAL_INDEX.json illisible : rien converti.")
        return 1
    ecartes = ", ".join(f"{k} {v}" for k, v in sorted(bilan["ecartes"].items())) or "aucun"
    print(f"[OK] {bilan['convertis']} fragment(s) convertis, {gagne:.2f} Go gagnés ; écartés : {ecartes}"
          + (f" ; {bilan['restants']} à faire au prochain passage." if statut == "BUDGET_ATTEINT" else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
