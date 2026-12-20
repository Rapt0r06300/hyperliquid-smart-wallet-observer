"""Restauration isolee d'un lot certifie et plan de rattrapage, sans publication."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tempfile


def construire_index(root, inscrits, jour, familles, restaurer, sha256):
    if date.fromisoformat(jour).isoformat() != jour or not familles:
        raise ValueError("jour UTC et familles requis")
    cible = root / "runtime/coffre_certifie/LOCAL_INDEX.json"
    if cible.exists():
        raise ValueError("index deja present : dossier neuf requis")
    selection = {}
    presentes = set()
    for rel, entree in inscrits.items():
        famille = re.sub(r"\\.suite[0-9]+$", "", entree["tag"]).removeprefix("coffre-local-")
        if not entree["tag"].startswith("coffre-local-") or famille not in familles:
            continue
        parties = entree["piece"].split("__")
        if len(parties) < 3 or parties[:2] != [famille, jour]:
            continue
        chemin = PurePosixPath(rel)
        if (chemin.parts[:4] != ("runtime", "coffre_certifie", "local", "shards")
                or len(chemin.parts) <= 4 or any(not re.fullmatch(r"[A-Za-z0-9._-]+", p)
                or p in (".", "..") for p in chemin.parts) or chemin.as_posix() != rel
                or not (root / rel).resolve().is_relative_to(root.resolve())
                or (root / rel).exists()):
            raise ValueError("chemin hors corpus neuf")
        if (not re.fullmatch(r"[a-f0-9]{64}", str(entree.get("sha256")))
                or type(entree.get("octets")) is not int or entree["octets"] <= 0):
            raise ValueError("preuve fichier absente")
        selection[rel] = (famille, entree)
        presentes.add(famille)
    if familles - presentes:
        raise ValueError("absence de fichiers : " + ",".join(sorted(familles - presentes)))
    demandes = sorted(selection)
    rendus = restaurer(demandes)
    if sorted(rendus) != demandes:
        raise ValueError("restauration incomplete")
    for rel, (_, entree) in selection.items():
        fichier = root / rel
        if (not fichier.is_file() or fichier.is_symlink()
                or not fichier.resolve().is_relative_to(root.resolve())
                or fichier.stat().st_size != entree["octets"] or sha256(fichier) != entree["sha256"]):
            raise ValueError("empreinte fichier incorrecte")
    index = {"shards": [{"shard": rel, "famille": selection[rel][0]} for rel in demandes]}
    cible.parent.mkdir(parents=True, exist_ok=True)
    with cible.open("x", encoding="utf-8") as flux:
        json.dump(index, flux)
    return index


def _sha(fichier):
    with fichier.open("rb") as flux:
        return hashlib.file_digest(flux, "sha256").hexdigest()


def main():
    import carte_des_trous as carte
    import donnees_vers_releases as archives
    import rattrapage_trous as trous
    from collectes_cloud_vers_releases import GitHubParGh

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jour", required=True)
    p.add_argument("--famille", choices=["bbo", "book_l2", "micro_bbo", "micro_l2"], required=True)
    p.add_argument("--index", type=Path, required=True)
    p.add_argument("--sha256", required=True)
    a = p.parse_args()
    if a.index.stat().st_size > 32 << 20 or _sha(a.index) != a.sha256:
        raise SystemExit("Index absent, trop gros ou empreinte incorrecte")
    gh = GitHubParGh("Rapt0r06300/hyperliquid-smart-wallet-observer")
    with tempfile.TemporaryDirectory(prefix="alina-rattrapage-") as tmp:
        root = Path(tmp)
        inscrits = archives.lire_index(root, a.index.resolve())
        def restaurer(chemins):
            paquets = {}
            for chemin in chemins:
                entree = inscrits[chemin]
                morceaux = archives._morceaux(entree)
                paquets[entree["tag"], entree["piece"]] = sum(int(m["taille"]) for m in morceaux)
            if not paquets or any(s <= 0 for s in paquets.values()) or sum(paquets.values()) > 512 << 20:
                raise ValueError("budget de restauration pilote depasse")
            return archives.restaurer(gh, root, chemins, root / "tampon", a.index.resolve())
        index = construire_index(root, inscrits, a.jour, {a.famille}, restaurer, _sha)
        resultat = carte.construire(root, familles={a.famille}, travailleurs=0,
                                   journal=lambda *_: None, budget_s=90)
        if resultat.get("familles_incompletes") or not resultat.get("familles", {}).get(a.famille):
            raise SystemExit("Couverture non mesurable")
        print(json.dumps({"etat":"PLAN_SEUL", "jour":a.jour, "famille":a.famille,
                          "fragments_verifies":len(index["shards"]),
                          "trous_planifies":len(trous.plan(resultat)), "reparations":0}))


if __name__ == "__main__":
    main()
