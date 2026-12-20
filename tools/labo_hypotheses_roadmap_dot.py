"""Catalogue Copy-Vault: exemples de recherche, pas une liste fermee."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import unicodedata


def _normalise(s):
    s = unicodedata.normalize("NFKD", s.casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", s))


def lire_catalogue(texte, *, attendu=1000):
    ouvert = False
    famille = None
    lignes = []
    for l in texte.splitlines():
        if l.startswith("### "):
            if ouvert:
                break
            ouvert = l.startswith("### Copy-Vault — 1 000 hypothèses")
            continue
        if not ouvert:
            continue
        f = re.fullmatch(r"\*\*Famille ([0-9]{2}) : (.+?)\.\*\*", l)
        if f:
            famille = (int(f[1]), f[2])
        h = re.fullmatch(r"- \[[ x]\] \*\*(HCV-[0-9]{4})\*\* \(([GCVLM])/([BZTS])\) : (.+)", l)
        if h:
            if famille is None:
                raise ValueError("hypothese orpheline")
            lignes.append({"id":h[1], "famille":famille[0], "hypothese":famille[1],
                           "contexte":h[2], "mesure":h[3], "protocole":h[4]})
    if [ligne["id"] for ligne in lignes] != [f"HCV-{i:04d}" for i in range(1,attendu+1)]:
        raise ValueError("identifiants incomplets, repetes ou hors ordre")
    signatures = {(r["famille"],r["contexte"],r["mesure"]) for r in lignes}
    if len(signatures) != len(lignes):
        raise ValueError("couple contexte-mesure repete")
    return lignes


def verifier_proposition(proposition, catalogue, faits_admis, historique=()):
    """Prouve la nouveaute textuelle et le lien au fait, pas la rentabilite."""
    if not isinstance(proposition, dict):
        return "PROPOSITION_INCOMPLETE"
    for cle in ("hypothese","mecanisme","temoin","falsification","source","fait_id"):
        v=proposition.get(cle)
        if not isinstance(v,str) or not v.strip() or len(v)>350:
            return "PROPOSITION_INCOMPLETE"
    if proposition["fait_id"] not in faits_admis.get(proposition["source"], ()):
        return "PREUVE_ABSENTE"
    proposition_normale = _normalise(proposition["hypothese"])
    if not proposition_normale or proposition_normale == _normalise(proposition["falsification"]):
        return "PROPOSITION_INCOMPLETE"
    if proposition_normale in {_normalise(r["hypothese"]) for r in catalogue}:
        return "DEJA_AU_CATALOGUE"
    if proposition_normale in {_normalise(s) for s in historique if isinstance(s,str)}:
        return "DEJA_TESTEE"
    return "NOUVELLE"


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("feuille", type=Path)
    a=p.parse_args()
    c=lire_catalogue(a.feuille.read_text(encoding="utf-8-sig"))
    print(json.dumps({"hypotheses":len(c),"familles":len({h["famille"] for h in c})}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
