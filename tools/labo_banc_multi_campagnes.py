"""Compare les méthodes existantes sur des journaux historiques, sans écrire ni lancer le labo."""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

from tools import labo_banc_prediction as banc  # noqa: E402
from tools import labo_cerveau as cerveau  # noqa: E402


def empreintes_code() -> dict[str, str]:
    """Identifie les composants qui produisent les scores de ce banc."""
    chemins = (
        "tools/labo_banc_multi_campagnes.py", "tools/labo_banc_prediction.py",
        "tools/labo_cerveau.py", "src/hl_observer/backtesting/copy_vault_labo_apprenant.py",
        "src/hl_observer/backtesting/copy_vault_labo_substitut.py",
    )
    return {nom: hashlib.sha256((RACINE / nom).read_bytes()).hexdigest() for nom in chemins}


def lire_journal(chemin: Path, limite: int) -> tuple[list[dict], str]:
    """Identifie tous les octets et conserve uniquement le préfixe demandé."""
    if limite < 1:
        raise ValueError("limite doit être positive")
    avant = chemin.stat()
    empreinte = hashlib.sha256()
    essais = []
    with chemin.open("rb") as flux:
        for numero, ligne in enumerate(flux, start=1):
            empreinte.update(ligne)
            if numero <= limite:
                objet = json.loads(ligne)
                if not isinstance(objet, dict):
                    raise ValueError(f"essai invalide à la ligne {numero}")
                essais.append(cerveau.alleger(objet))
    apres = chemin.stat()
    if (avant.st_size, avant.st_mtime_ns) != (apres.st_size, apres.st_mtime_ns):
        raise ValueError("journal modifié pendant la lecture")
    return essais, empreinte.hexdigest()


def comparer_blocs(methodes: dict) -> dict:
    """Compare uniquement les blocs mesurés par toutes les méthodes."""
    par_methode = {nom: {b["bloc"]: b for b in methode["par_bloc"]}
                   for nom, methode in methodes.items()}
    communs = set.intersection(*(set(blocs) for blocs in par_methode.values())) if par_methode else set()
    resultat = {}
    for mesure in ("rang", "quart"):
        blocs = sorted(i for i in communs if all(
            par_methode[nom][i].get(mesure) is not None for nom in par_methode))
        resultat[mesure] = {
            "blocs_communs": len(blocs),
            "moyennes": {nom: statistics.mean(valeurs[i][mesure] for i in blocs) if blocs else None
                         for nom, valeurs in par_methode.items()},
        }
    return resultat


def evaluer_campagnes(dossier: Path, *, limite: int = 384, bloc: int = 96,
                       max_mio: int = 128) -> dict:
    if min(limite, bloc, max_mio) < 1:
        raise ValueError("limite, bloc et max_mio doivent être positifs")
    domaines, _ = cerveau.moteur_du_labo()
    mesures, exclusions = [], []
    for journal in sorted(dossier.glob("*/TRIALS.jsonl")):
        identite = journal.parent.name
        if journal.stat().st_size > max_mio * 1024 * 1024:
            exclusions.append({"campagne": identite, "motif": "BUDGET_LECTURE"})
            continue
        try:
            essais, sha = lire_journal(journal, limite)
            rapport = banc.evaluer(essais, cerveau.domaines_utiles(domaines),
                                   strates=cerveau.strates(domaines), bloc=bloc, blocs_d_apprentissage=1)
            mesures.append({"campagne": identite, "sha256": sha,
                            "couverture": {k: v for k, v in rapport["couverture"].items() if k != "par_bloc"},
                            "comparaison": comparer_blocs(rapport["methodes"]),
                            "comparaison_rang_appariee": rapport["comparaison_rang_appariee"]})
        except (OSError, ValueError, TypeError) as exc:
            exclusions.append({"campagne": identite, "motif": type(exc).__name__})
    return {"schema": "alina.banc_multi_campagnes.v2", "code_sha256": empreintes_code(),
            "limite": limite, "bloc": bloc,
            "max_mio": max_mio, "campagnes": mesures, "exclusions": exclusions,
            "portee": "EXPLORATOIRE_CAMPAGNES_POTENTIELLEMENT_DEPENDANTES"}


def main() -> int:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--dossier", type=Path,
                         default=RACINE / "runtime/codex_research/copy_vault_continuous_lab")
    parseur.add_argument("--limite", type=int, default=384)
    parseur.add_argument("--bloc", type=int, default=96)
    parseur.add_argument("--max-mio", type=int, default=128)
    args = parseur.parse_args()
    print(json.dumps(evaluer_campagnes(args.dossier, limite=args.limite, bloc=args.bloc,
                                      max_mio=args.max_mio), ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
