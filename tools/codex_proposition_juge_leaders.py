"""Prépare un correctif isolé du reçu du juge des leaders, sans modifier son code."""
from __future__ import annotations

import argparse
import difflib
import hashlib
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
CIBLE = RACINE / "tools/talent_des_leaders.py"
SOURCE_SHA256 = "2221a542c46f7229f1190fedea64e7c5503dbfc44f02d078487be83ed95d4f77"


def proposer(source: str) -> str:
    if hashlib.sha256(source.encode("utf-8")).hexdigest() != SOURCE_SHA256:
        raise ValueError("La source du juge a changé. Revoir le correctif proposé.")

    def remplacer(avant: str, apres: str) -> None:
        nonlocal source
        if source.count(avant) != 1:
            raise ValueError("La source du juge a changé. Revoir le correctif proposé.")
        source = source.replace(avant, apres, 1)

    remplacer("def main(argv: list[str] | None = None) -> int:\n", '''def _lire_recu(chemin: Path) -> dict[str, Any]:
    def objet_unique(paires: list[tuple[str, Any]]) -> dict[str, Any]:
        objet = dict(paires)
        if len(objet) != len(paires):
            raise ValueError("clés répétées")
        return objet

    def nombre_invalide(valeur: str) -> None:
        raise ValueError("nombre non fini")

    contenu = json.loads(chemin.read_text(encoding="utf-8"), object_pairs_hook=objet_unique,
                         parse_constant=nombre_invalide)
    if not isinstance(contenu, dict):
        raise ValueError("reçu invalide")
    return contenu


def _empreinte_valide(recu: Mapping[str, Any]) -> bool:
    contenu = dict(recu)
    empreinte = contenu.pop("empreinte_sha256", None)
    return isinstance(empreinte, str) and empreinte == base._empreinte(contenu)


def _verifier_resultat(recu: Mapping[str, Any], pre: Mapping[str, Any], variante: str,
                       protocole: Mapping[str, Any]) -> str:
    horizons = recu.get("horizons")
    couples = recu.get("couples_retenus")
    signaux, leaders = recu.get("signaux"), recu.get("leaders")
    if (recu.get("schema") != SCHEMA or recu.get("variante") != variante
            or recu.get("pre_enregistrement_sha256") != pre.get("empreinte_sha256")
            or recu.get("paper_read_only") is not True or recu.get("real_execution") is not False
            or type(signaux) is not int or type(leaders) is not int or not 0 <= leaders <= signaux
            or not isinstance(horizons, Mapping) or set(horizons) != {str(h) for h in protocole["horizons_s"]}
            or not isinstance(couples, list)
            or recu.get("conclusion") != ("COUPLES_A_TESTER" if couples else "AUCUN_COUPLE")):
        raise ValueError("résultat incompatible avec le préenregistrement")
    if "empreinte_sha256" not in recu:
        return "HISTORIQUE_SANS_EMPREINTE"
    if not _empreinte_valide(recu):
        raise ValueError("empreinte du résultat invalide")
    return "VERIFIE"


def main(argv: list[str] | None = None) -> int:
''')
    remplacer('''    pre = json.loads((espace / nom_pre).read_text(encoding="utf-8"))
    if pre["protocole"] != protocole:
        print("[REFUS] le protocole du code n'est plus celui du pre-enregistrement.")
        return 2
    sortie = espace / nom_resultat
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
''', '''    try:
        pre = _lire_recu(espace / nom_pre)
        if (pre.get("schema") != SCHEMA or pre.get("variante") != a.variante
                or pre.get("protocole") != protocole or pre.get("paper_read_only") is not True
                or pre.get("real_execution") is not False or not _empreinte_valide(pre)):
            raise ValueError("préenregistrement invalide ou incompatible")
    except (OSError, ValueError, TypeError) as exc:
        print(f"[REFUS] {exc}")
        return 2
    sortie = espace / nom_resultat
    if sortie.exists():
        try:
            statut = _verifier_resultat(_lire_recu(sortie), pre, a.variante, protocole)
        except (OSError, ValueError, TypeError) as exc:
            print(f"[REFUS] résultat existant invalide : {exc}. Aucun nouveau regard.")
            return 2
        print(f"[DEJA FAIT] {sortie.name} : {statut}. La mesure ne se refait pas.")
        return 0
''')
    remplacer('''    with sortie.open("x", encoding="utf-8", newline="\\n") as flux:
        flux.write(json.dumps(resultat, ensure_ascii=False, indent=1, sort_keys=True) + "\\n")
''', '''    resultat["corpus_lu"] = str(corpus)
    resultat["empreinte_sha256"] = base._empreinte(resultat)
    with sortie.open("x", encoding="utf-8", newline="\\n") as flux:
        flux.write(json.dumps(resultat, ensure_ascii=False, indent=1, sort_keys=True) + "\\n")
''')
    return source


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sortie", required=True, type=Path)
    args = parser.parse_args()
    source = CIBLE.read_text(encoding="utf-8")
    nouvelle = proposer(source)
    compile(nouvelle, str(CIBLE), "exec")
    if CIBLE.read_text(encoding="utf-8") != source:
        raise ValueError("Le fichier du juge a changé pendant la préparation.")
    patch = "".join(difflib.unified_diff(source.splitlines(keepends=True), nouvelle.splitlines(keepends=True),
                                         fromfile="a/tools/talent_des_leaders.py",
                                         tofile="b/tools/talent_des_leaders.py"))
    with args.sortie.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(patch)
    print("source_sha256=" + hashlib.sha256(source.encode()).hexdigest())
    print("patch_sha256=" + hashlib.sha256(patch.encode()).hexdigest())


if __name__ == "__main__":
    main()
