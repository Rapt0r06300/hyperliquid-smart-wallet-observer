"""Corpus PARTIEL : explorer les jours déjà préparés sans attendre la fin de la préparation (19/12/2026).

Florent, le 19/12/2026 : « C'est extrêmement lent, on ne peut pas se permettre d'attendre plusieurs journées avant que
le labo démarre ». La préparation du corpus du 23/11 au 14/12 (264 tranches de 2 h) avançait d'environ une tranche
toutes les 30 minutes (processeur saturé) : le moteur n'aurait rien exploré avant le 21/12.

Un corpus partiel est un corpus COMPLET à part entière, fait des N premières tranches déjà préparées d'une
préparation en cours :
  - son plan est celui de la préparation coupé à ses N premières tranches (mêmes bornes, même début, donc mêmes noms) ;
  - ses tranches sont les MÊMES octets, par liens durs : aucune copie, aucune place prise sur le disque ;
  - il garde la photo du catalogue SQD de la préparation ;
  - il est vérifié comme la phase 2 vérifie tout corpus (chaque tranche du plan présente, aucune étrangère, chaque
    ruban relu contre son empreinte, photo SQD à jour) AVANT d'être publié sous son nom définitif ;
  - rien n'est déplacé, modifié ni effacé dans la préparation, qui reprend ensuite là où elle s'est arrêtée.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

from labo_deux_phases import (  # noqa: E402
    DEMANDE,
    MARQUE_SANS_CARNETS,
    PREFIXE_REJEU,
    TranchePreparéeInvalide,
    _catalogue_sqd_du_corpus,
    _nom_de_tranche,
    _tranches_du_plan,
    _verifier_actualite_sqd,
    verifier_tranche_preparee,
)

from hl_observer.backtesting.copy_vault_labo_deux_phases import MANIFESTE  # noqa: E402
from hl_observer.backtesting.lecteur_telechargements import PHOTO_SQD  # noqa: E402

PLAN = "plan_tranches.json"
#: le chantier ne porte jamais un nom de corpus : ni la phase 2 ni le pilote ne le voient avant sa publication
EN_COURS = ".corpus_partiel_en_cours_"


class CorpusPartielRefuse(ValueError):
    """Le corpus partiel n'est pas publié ; la raison est dite et rien ne reste sous un nom de corpus."""


def _jour(ms: int) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ms / 1000))


def tranches_pretes(preparation: Path) -> int:
    """Combien de tranches de suite, depuis la première, portent leur manifeste (publié en dernier par la phase 1).
    Lecture des noms seulement : la vérification complète se fait à la création."""
    bornes = _tranches_du_plan(Path(preparation) / PLAN)
    pretes = 0
    for rang, (debut, fin) in enumerate(bornes, start=1):
        if not (Path(preparation) / "phase1" / _nom_de_tranche(rang, debut, fin) / MANIFESTE).is_file():
            break
        pretes = rang
    return pretes


def plan_partiel(plan: dict[str, Any], bornes: list[tuple[int, int]], n: int, *, preparation: str,
                 cree_le: str) -> dict[str, Any]:
    """Le plan de la préparation coupé à ses ``n`` premières tranches ; sa couverture est recalculée sur elles."""
    cle = "tranches" if "tranches" in plan else "plan"
    couverture = dict(plan.get("couverture") or {})
    if any(couverture.get(champ) for champ in ("trous", "recouvrements", "tranches_illisibles")) \
            or couverture.get("continue") is False:
        raise CorpusPartielRefuse("le plan de la préparation n'est pas continu : pas de corpus partiel")
    premier, dernier = bornes[0][0], bornes[n - 1][1]
    couverture.update(premier_ms=premier, dernier_ms=dernier, etendue_ms=dernier - premier + 1)
    jours = list(dict.fromkeys(_jour(debut) for debut, _fin in bornes[:n]))
    neuf = {**plan, cle: list(plan[cle][:n]), "couverture": couverture,
            "corpus_partiel": {"de": preparation, "tranches": n, "sur": len(bornes), "cree_le": cree_le}}
    if "jours" in plan:
        neuf["jours"] = jours
    return neuf


def verifier_comme_la_phase_2(workspace: Path, dossier: Path) -> int:
    """Les contrôles de la phase 2 (``labo_deux_phases.main``) sur ce dossier : rend le nombre de tranches vérifiées."""
    corpus = dossier / "phase1"
    bornes = _tranches_du_plan(dossier / PLAN)
    attendues = {_nom_de_tranche(i, d, f): (d, f) for i, (d, f) in enumerate(bornes, start=1)}
    presentes = {p.name for p in corpus.iterdir() if p.is_dir()}
    if presentes != set(attendues):
        raise CorpusPartielRefuse(f"absentes={sorted(set(attendues) - presentes)[:4]} ; "
                                  f"etrangeres={sorted(presentes - set(attendues))[:4]}")
    catalogue, consulte = None, False
    for nom, fenetre in attendues.items():
        if (corpus / nom / MARQUE_SANS_CARNETS).exists():
            raise CorpusPartielRefuse(f"{nom} : préparée sans carnets, le moteur refuse ce corpus")
        manifeste = verifier_tranche_preparee(corpus / nom, attendue=fenetre, identite=nom)
        if manifeste.get("source_du_corpus") == "TELECHARGEMENTS":
            if not consulte:
                catalogue, consulte = _catalogue_sqd_du_corpus(workspace, corpus), True
            if catalogue is not None:
                _verifier_actualite_sqd(corpus / nom, fenetre, catalogue)
    return len(attendues)


def creer_corpus_partiel(workspace: Path, preparation: Path, n: int, *, horloge: Any = time.time) -> Path:
    """Publie ``runtime/labo_deux_phases_<date>`` : les ``n`` premières tranches de ``preparation``, vérifiées."""
    workspace, preparation = Path(workspace), Path(preparation)
    bornes = _tranches_du_plan(preparation / PLAN)
    if not 1 <= n <= len(bornes):
        raise CorpusPartielRefuse(f"{n} tranche(s) demandée(s) : le plan en a {len(bornes)}")
    plan = json.loads((preparation / PLAN).read_text(encoding="utf-8"))
    instant = horloge()
    marque = time.strftime("%Y%m%d_%H%M%S", time.localtime(instant))
    final = workspace / "runtime" / f"{PREFIXE_REJEU}{marque}"
    if final.exists():
        raise CorpusPartielRefuse(f"{final.name} existe déjà : jamais écrasé")
    chantier = workspace / "runtime" / f"{EN_COURS}{marque}_{os.getpid()}"
    chantier.mkdir(parents=True)
    try:
        for rang, (debut, fin) in enumerate(bornes[:n], start=1):
            nom = _nom_de_tranche(rang, debut, fin)
            source = preparation / "phase1" / nom
            if not (source / MANIFESTE).is_file():
                raise CorpusPartielRefuse(f"{nom} : pas encore préparée")
            cible = chantier / "phase1" / nom
            cible.mkdir(parents=True)
            for fichier in sorted(source.iterdir()):
                if not fichier.is_file():
                    raise CorpusPartielRefuse(f"{nom} : {fichier.name} n'est pas un fichier")
                os.link(fichier, cible / fichier.name)
        if (preparation / PHOTO_SQD).is_file():
            os.link(preparation / PHOTO_SQD, chantier / PHOTO_SQD)
        cree_le = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(instant))
        neuf = plan_partiel(plan, bornes, n, preparation=str(preparation), cree_le=cree_le)
        (chantier / PLAN).write_text(json.dumps(neuf, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        demande = {}
        if (preparation / DEMANDE).is_file():
            demande = json.loads((preparation / DEMANDE).read_text(encoding="utf-8"))
        (chantier / DEMANDE).write_text(json.dumps(
            {**demande, "cree_a": cree_le, "corpus_partiel_de": str(preparation)}, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8")
        verifier_comme_la_phase_2(workspace, chantier)
        os.rename(chantier, final)
    except (OSError, ValueError, TypeError, KeyError, TranchePreparéeInvalide) as erreur:
        # Le chantier ne contient que des liens et deux fichiers écrits ici : le retirer ne retire rien à la préparation.
        shutil.rmtree(chantier, ignore_errors=True)
        if isinstance(erreur, CorpusPartielRefuse):
            raise
        raise CorpusPartielRefuse(f"{type(erreur).__name__} : {erreur}") from erreur
    return final


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument("workspace", type=Path)
    parseur.add_argument("--preparation", type=Path, required=True, help="dossier labo_deux_phases_* en préparation")
    parseur.add_argument("--tranches", default="jours-entiers",
                         help="nombre de tranches, ou « jours-entiers » : les jours complets déjà prêts")
    args = parseur.parse_args(argv)
    try:
        if args.tranches == "jours-entiers":
            plan = json.loads((args.preparation / PLAN).read_text(encoding="utf-8"))
            par_jour = 24 // int(plan.get("heures_par_tranche") or 0) if plan.get("heures_par_tranche") else 0
            if par_jour <= 0:
                raise CorpusPartielRefuse("heures par tranche inconnues : donner --tranches N")
            n = tranches_pretes(args.preparation) // par_jour * par_jour
        else:
            n = int(args.tranches)
        dossier = creer_corpus_partiel(args.workspace, args.preparation, n)
    except (CorpusPartielRefuse, OSError, ValueError) as erreur:
        print(f"[REFUS] corpus partiel : {erreur}", flush=True)
        return 2
    plan = json.loads((dossier / PLAN).read_text(encoding="utf-8"))
    couverture = plan["couverture"]
    print(json.dumps({"dossier": str(dossier), "tranches": n, "du": _jour(couverture["premier_ms"]),
                      "au": _jour(couverture["dernier_ms"])}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
