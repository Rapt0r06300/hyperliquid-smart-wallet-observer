"""⛔ 10/12/2026 — PONT DU LABO ABANDONNÉ (Florent : « laisse tomber l'idée du pont, revient à la normale »). Plus
branché sur ``coffre_tranches.flux`` ni produit par le Certificateur ; le labo relit les lots du coffre comme avant.
Le branchement retiré est gardé dans ``docs/audit/PONT_DU_LABO_ABANDONNE_20261210.patch``. Ce module reste, inerte.

PREUVE : le pont du labo transporte TOUT le coffre, rien n'est mis de côté (10/12/2026).

DEMANDE DE FLORENT, 10/12/2026 : « aucune donnée ne doit etre mit de coté, c'est juste un pont c'est tout tout doit
passer du coffre pour le labo ».

Deux preuves, en lecture seule :

1. TOUTES les tables du pont : lignes lues dans le lot = lignes blanches + illisibles + rangées, et rangées = lignes
   réellement présentes dans les trames. (Blanches et illisibles : ``flux`` ne les rend pas non plus ; elles sont
   comptées et affichées, jamais tues. Sur le vrai coffre le 10/12 : 0 et 0.)
2. Un ÉCHANTILLON de lots tirés au hasard (graine fixe), relus EN ENTIER des deux côtés : chaque ligne du lot du coffre
   doit se retrouver dans le pont à son rang, octet pour octet, et le pont ne doit rien contenir de plus. Comparaison
   par empreinte (nombre de lignes + somme des empreintes blake2b de « rang + ligne ») : mémoire constante, même pour
   un lot de 900 Mo ; une ligne retirée, ajoutée, déplacée ou modifiée change le résultat.

Usage : ``tools/python/python.exe tools/verifier_pont_du_labo.py [--echantillon 40]`` (code 0 = complet, 1 = écart).
PAPER / lecture seule : n'écrit rien.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting import pont_du_labo as P  # noqa: E402
from hl_observer.datasets.flux_compresse import ouvrir_lecture  # noqa: E402

MASQUE = (1 << 64) - 1
GRAINE = 20261210


def _empreinte(rang: int, ligne: bytes) -> int:
    return int.from_bytes(hashlib.blake2b(rang.to_bytes(8, "little") + ligne, digest_size=8).digest(), "little")


def _cote_coffre(source: Path) -> tuple[int, int]:
    """Les lignes que ``flux`` rendrait (objets JSON), avec leur rang : nombre et somme des empreintes. Lues par la
    MÊME porte que ``flux`` (``ouvrir_lecture`` en texte, fins de ligne universelles), jamais par le code du pont :
    la preuve ne dépend pas de ce qu'elle vérifie."""
    n = s = 0
    with ouvrir_lecture(source, "rt", encoding="utf-8") as fh:
        for rang, texte in enumerate(fh):
            if not texte.strip():
                continue
            try:
                objet = json.loads(texte)
            except ValueError:
                continue
            if isinstance(objet, dict):
                ligne = texte[:-1] if texte.endswith("\n") else texte
                n += 1
                s = (s + _empreinte(rang, ligne.encode("utf-8"))) & MASQUE
    return n, s


def _cote_pont(pont: Path, contenu: dict[str, Any]) -> tuple[int, int]:
    n = s = 0
    with pont.open("rb") as fh:
        for cadre in contenu.get("cadres") or ():
            fh.seek(int(cadre[P._DEBUT]))
            brut = P._decompresser(fh.read(int(cadre[P._LONGUEUR])))
            k = int(cadre[P._N])
            rangs = P._rangs_depuis_octets(brut[: 8 * k])
            lignes = brut[8 * k:].split(b"\n") if k else []
            if len(lignes) != len(rangs):
                return -1, -1
            for r, ligne in zip(rangs, lignes, strict=True):
                n += 1
                s = (s + _empreinte(int(r), ligne)) & MASQUE
    return n, s


def verifier(racine: str | Path, *, echantillon: int = 40, dire=lambda _t: None) -> dict[str, Any]:
    racine = Path(racine).resolve()
    index = json.loads((racine / P.INDEX_LOCAL).read_text(encoding="utf-8"))
    par_sha = {(e.get("famille"), e.get("sha256")): e for e in index.get("shards", []) if isinstance(e, dict)}
    r: dict[str, Any] = {"tables": 0, "tables_illisibles": 0, "lignes": 0, "vides": 0, "invalides": 0, "rangees": 0,
                         "dans_les_trames": 0, "lots_compares": 0, "lignes_comparees": 0, "lots_differents": []}
    tables: list[tuple[str, str]] = []
    for famille in P.FAMILLES_DU_PONT:
        for table in sorted((racine / P.DOSSIER / famille).glob("*.json")):
            try:
                c = json.loads(table.read_text(encoding="ascii"))
            except (OSError, ValueError):
                r["tables_illisibles"] += 1        # table en cours d'écriture ou abîmée : le labo relit alors le lot
                continue
            r["tables"] += 1
            for k in ("lignes", "vides", "invalides", "rangees"):
                r[k] += int(c.get(k) or 0)
            r["dans_les_trames"] += sum(int(cadre[P._N]) for cadre in c.get("cadres") or ())
            tables.append((famille, table.stem))
    hasard = random.Random(GRAINE)
    choisis: list[tuple[str, str]] = []
    for famille in P.FAMILLES_DU_PONT:
        de_la_famille = [t for t in tables if t[0] == famille]
        hasard.shuffle(de_la_famille)
        choisis += de_la_famille[: max(1, echantillon // len(P.FAMILLES_DU_PONT))]
    for famille, sha in choisis:
        entree = par_sha.get((famille, sha))
        if entree is None:
            continue
        pont, table = P.chemins(racine, famille, sha)
        coffre = _cote_coffre(racine / str(entree["shard"]))
        cote_pont = _cote_pont(pont, json.loads(table.read_text(encoding="ascii")))
        r["lots_compares"] += 1
        r["lignes_comparees"] += coffre[0]
        pareil = coffre == cote_pont
        if not pareil:
            r["lots_differents"].append({"famille": famille, "sha256": sha, "coffre": coffre[0], "pont": cote_pont[0]})
        dire(f"   {famille:15s} {sha[:12]} {float(entree.get('octets') or 0) / 1e6:8.1f} Mo   coffre {coffre[0]:>11} "
             f"lignes   pont {cote_pont[0]:>11}   {'IDENTIQUE' if pareil else 'DIFFÉRENT'}")
    r["complet"] = (r["lignes"] == r["vides"] + r["invalides"] + r["rangees"] and r["rangees"] == r["dans_les_trames"]
                    and not r["lots_differents"] and r["lots_compares"] > 0)
    return r


def _fr(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--echantillon", type=int, default=40, help="lots relus en entier des deux côtés (5 par famille)")
    a = p.parse_args(argv)
    print("Preuve « rien n'est mis de côté » : le pont du labo contre le coffre (lecture seule).", flush=True)
    r = verifier(a.racine, echantillon=a.echantillon, dire=lambda t: print(t, flush=True))
    print(f"1) Toutes les tables : {_fr(r['tables'])} lots rangés ; {_fr(r['lignes'])} lignes lues dans le coffre ; "
          f"{_fr(r['rangees'])} rangées ; {_fr(r['dans_les_trames'])} présentes dans les trames ; "
          f"{_fr(r['vides'])} blanches et {_fr(r['invalides'])} illisibles (que le labo n'aurait pas lues non plus)"
          + (f" ; {r['tables_illisibles']} table(s) en cours d'écriture, non comptées" if r["tables_illisibles"] else "") + ".")
    print(f"2) Échantillon : {r['lots_compares']} lots relus en entier, {_fr(r['lignes_comparees'])} lignes ; "
          f"{len(r['lots_differents'])} différent(s).")
    print("VERDICT : COMPLET — tout le coffre passe par le pont, rien n'est mis de côté." if r["complet"] else
          "VERDICT : ÉCART — ne pas faire confiance au pont avant d'avoir compris (le labo peut relire le coffre).")
    return 0 if r["complet"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
