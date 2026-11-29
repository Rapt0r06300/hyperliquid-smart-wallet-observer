r"""Passage quotidien LEGER du labo (29/11/2026). PAPER, lecture seule ; moins de 1 Go de memoire.

Ce que le labo complet ne peut plus faire a cote des collecteurs (ses etudes prennent ~9 Go), ce passage le fait en
quelques minutes : (1) recompter les journees observees en direct, pour que l'ecran de suivi dise ou en est la
collecte ; (2) faire avancer le suivi PAPER des strategies gelees des facteurs de marche (jours posterieurs au gel).
(3) mesurer ce qu'a rapporte, depuis son gel, un depot egal dans les vaults retenus par la regle de selection.
Il n'ouvre JAMAIS le hors-echantillon, ne promeut rien et ne touche a aucun collecteur.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))


MARQUEUR = Path("runtime") / "reports" / "copy_vault_quant_lab" / "SUIVI_QUOTIDIEN_DERNIER.json"
LANCEMENT = MARQUEUR.with_name("SUIVI_QUOTIDIEN_LANCEMENT.json")
AGE_MIN_H, DELAI_RELANCE_H = 20.0, 1.0


def _ts(chemin: Path) -> float | None:
    try:
        return float(json.loads(chemin.read_text(encoding="utf-8"))["ts"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def a_lancer(root: Path, maintenant: float) -> bool:
    """Vrai si le dernier passage TERMINE a plus de 20 h (ou n'existe pas) et qu'aucun lancement n'a moins d'une heure
    (un passage en cours, ou qui vient d'echouer, n'est pas relance en rafale)."""
    fini, lance = _ts(root / MARQUEUR), _ts(root / LANCEMENT)
    if lance is not None and maintenant - lance < DELAI_RELANCE_H * 3600:
        return False
    return fini is None or maintenant - fini >= AGE_MIN_H * 3600


def lancer_si_du(root: Path, *, popen=None, maintenant: float | None = None) -> bool:
    """Lance le passage en arriere-plan (processus detache, priorite basse, sans fenetre) s'il est du. Le temoin de
    lancement est ecrit AVANT : quoi qu'il arrive ensuite, pas de second lancement avant une heure."""
    import subprocess

    t = time.time() if maintenant is None else maintenant
    if not a_lancer(root, t):
        return False
    (root / LANCEMENT).parent.mkdir(parents=True, exist_ok=True)
    (root / LANCEMENT).write_text(json.dumps({"ts": t}), encoding="utf-8")
    journal = root / "runtime" / "logs" / "suivi-quotidien-labo.log"
    journal.parent.mkdir(parents=True, exist_ok=True)
    drapeaux = 0                                                       # Windows : sans fenetre, priorite basse, console a part
    for nom in ("BELOW_NORMAL_PRIORITY_CLASS", "CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
        drapeaux |= int(getattr(subprocess, nom, 0))
    with journal.open("ab") as sortie:
        (popen or subprocess.Popen)([sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--root", str(root)],
                                    stdout=sortie, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    creationflags=drapeaux, cwd=str(root))
    return True


def passage(root: Path, *, memoire_min_go: float = 2.0) -> dict:
    import psutil

    import compter_jours_observes as C
    import facteurs_marche as T

    bilan: dict = {"debut": time.time(), "etapes": {}}
    libre = psutil.virtual_memory().available / 1e9
    if libre < memoire_min_go:
        bilan["etapes"]["tout"] = f"REPORTE : {libre:.1f} Go libres, il en faut {memoire_min_go} (les collecteurs passent avant)"
        return bilan
    bilan["etapes"]["jours_observes"] = "code " + str(C.main(["--root", str(root), "--memoire-min-go", str(memoire_min_go)]))
    gels = sorted((root / T.RAPPORTS).glob("PROTOCOLE_GELE*.json"))
    gels = [g for g in gels if g.name.count(".") == 1]                 # les gels perimes gardent un second point
    if gels:
        dernier = max(gels, key=lambda g: json.loads(g.read_text(encoding="utf-8")).get("vague", 1))
        vague = int(json.loads(dernier.read_text(encoding="utf-8")).get("vague", 1))
        bilan["etapes"]["suivi_facteurs"] = f"vague {vague} : code " + str(
            T.main(["--root", str(root), "--suivi", "--vague", str(vague)]))
    import regle_selection_vaults as V

    if (root / V.GEL).exists():                                       # liste de vaults gelee : suivi PAPER du depot
        s = V.suivre(root, ecrire=True)
        bilan["etapes"]["suivi_vaults"] = (f"{s['vaults_mesures']}/{s['vaults_geles']} vaults mesures, "
                                           f"{s['jours_de_suivi']} j, net moyen {s['net_moyen_pct']} %")
    import facteurs_marche_listings as L

    if (root / T.RAPPORTS / "LISTINGS_GEL.json").exists():            # nouveaux listings posterieurs au gel
        s = L.suivre(root, ecrire=True)
        bilan["etapes"]["suivi_listings"] = (f"{s['listings_depuis_le_gel']} listing(s) depuis le gel, "
                                             f"{s['evenements_termines']} termine(s), net moyen {s['net_moyen_pct']} %")
    import facteurs_marche_4h as Q

    if (root / T.RAPPORTS / "ECHELLE_4H_GEL.json").exists():          # cellule candidate a l'echelle 4 heures
        s = Q.suivre(root, ecrire=True)
        bilan["etapes"]["suivi_4h"] = (f"{s['jours_de_suivi']} j de suivi, net {s['net_bps_par_jour']} bps/jour "
                                       f"(attendu {s['attendu_bps_par_jour']})")
    import portage_couvert_suivi as PC

    if (root / PC.GEL).exists():                                      # portage couvert : vrais prix des deux jambes
        s = PC.suivre(root, ecrire=True)
        bilan["etapes"]["suivi_portage"] = f"{s['etat']} ; net {s.get('net_pct_du_capital')} % du capital"
    import compte_paper_unique as CU

    e = CU.mettre_a_jour(root)                                        # le chiffre unique : PnL du bot depuis le gel
    bilan["etapes"]["compte_paper_unique"] = (f"PnL {e['pnl_usdc']} USDC sur {e['capital_usdc']:.0f} ({e['jours_depuis_le_gel']} j) ; "
                                              f"30 jours : {e['pnl_30_jours_usdc']} ; non mesurees : {e['pistes_non_mesurees']}")
    import habilete_des_leaders as HL

    if (root / HL.GEL).exists():                                      # leaders geles le 29/11 : test en avant, jours d'apres seulement
        s = HL.suivre(root, ecrire=True)
        bilan["etapes"]["suivi_habilete"] = (f"{s['jours_depuis_le_gel']} j depuis le gel ; meilleurs {s['meilleurs'].get('moyenne_bps')} bps, "
                                             f"pires {s['pires'].get('moyenne_bps')} bps ; {s['etat']}")
    bilan["etapes"]["magasin"] = completer_le_magasin(root)             # en dernier : le plus long, jamais bloquant
    bilan["secondes"] = round(time.time() - bilan.pop("debut"))
    return bilan


def completer_le_magasin(root: Path, *, plafond: int = 150) -> str:
    """Ajoute au magasin de barres les shards arrives depuis hier (« Labo » 15). Incremental : un shard deja traite
    n'est jamais relu ; au plus ``plafond`` shards nouveaux par brique et par passage ; chaque brique s'arrete d'elle-meme
    si la memoire manque (les collecteurs passent avant). Une brique en echec n'empeche pas les autres."""
    import magasin_barres as MB

    briques = {"flux": lambda: MB.produire_flux(root, maximum=plafond),
               "etat_asset_ctx": lambda: MB.produire_etats(root, "asset_ctx", maximum=plafond),
               "etat_venue_dispersion": lambda: MB.produire_etats(root, "venue_dispersion", maximum=plafond),
               "secondes": lambda: MB.produire_secondes(root, maximum=plafond),
               "carnet_bbo": lambda: MB.produire_carnet(root, maximum=plafond)}
    morceaux = []
    for nom, faire in briques.items():
        try:
            b = faire()
            morceaux.append(f"{nom} +{b['nouveaux']}" + (" (memoire : reporte)" if b.get("arret") else ""))
        except Exception as exc:  # noqa: BLE001 -- le magasin est un confort : jamais il ne fait echouer le passage
            morceaux.append(f"{nom} ECHEC {type(exc).__name__}")
    return " ; ".join(morceaux)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--memoire-min-go", type=float, default=2.0)
    args = ap.parse_args(argv)
    bilan = passage(Path(args.root), memoire_min_go=args.memoire_min_go)
    print(json.dumps(bilan, ensure_ascii=False))
    if "tout" not in bilan["etapes"]:                                 # un passage REPORTE ne compte pas comme fait
        cible = Path(args.root) / MARQUEUR
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(json.dumps({"ts": time.time(), **bilan}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
