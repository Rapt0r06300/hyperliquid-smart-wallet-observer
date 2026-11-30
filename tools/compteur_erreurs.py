r"""Compteur de toutes les erreurs du bot (« Survie » 27, 30/11/2026). Lecture seule.

Lit SEULEMENT les octets ajoutes a chaque journal de ``runtime/logs`` depuis le passage precedent (decalage memorise par
fichier) : un vieux plantage n'est jamais recompte, et la premiere execution part de la fin actuelle (empreinte de
taille, sans rejouer le passe). Un journal tourne (plus court que le decalage) est relu depuis son debut.

Categories (une ligne compte une fois, dans la premiere categorie qui la reconnait) :
  plantage     Traceback, Exception, Error: (hors « 0 error »)
  echec        « echec(s) N » avec N > 0, ECHEC, FAILED
  refus        reponses HTTP 4xx ou 5xx, 429, « refus »
  reconnexion  reconnexions de websocket (normales en petit nombre ; suivies pour voir une derive)
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGS = Path("runtime") / "logs"
BASE = Path("runtime") / "reports" / "copy_vault_quant_lab"
ETAT, JOURNAL = BASE / "COMPTEUR_ERREURS_ETAT.json", BASE / "COMPTEUR_ERREURS.ndjson"
MAX_OCTETS = 50_000_000                                                # au-dela, on saute au dernier morceau et on le dit

MOTIFS = (
    ("plantage", re.compile(r"Traceback \(most recent call last\)|\b\w*(?:Exception|Error):", re.I)),
    ("echec", re.compile(r"\bechecs? [1-9]\d*|\bECHEC\b|\bFAILED\b")),
    ("refus", re.compile(r"\bHTTP [45]\d\d\b|\b429\b|\brefus", re.I)),
    ("reconnexion", re.compile(r"reconnect", re.I)),
)


def classer(ligne: str) -> str | None:
    for nom, motif in MOTIFS:
        if motif.search(ligne):
            return nom
    return None


def compter(root: Path, *, ecrire: bool, now: float | None = None) -> dict:
    t = time.time() if now is None else now
    dossier = root / LOGS
    etat_p = root / ETAT
    etat = json.loads(etat_p.read_text(encoding="utf-8")) if etat_p.is_file() else {}
    premiere = not etat
    par_fichier: dict[str, dict] = {}
    nouveaux: dict[str, int] = {}
    for f in sorted(dossier.glob("*")) if dossier.is_dir() else []:
        if not f.is_file() or f.suffix in (".gz", ".zip"):
            continue
        taille = f.stat().st_size
        depart = int(etat.get(f.name, taille if premiere else 0))
        if depart > taille:                                            # journal tourne : on repart du debut
            depart = 0
        saute = max(0, taille - depart - MAX_OCTETS)
        compte: dict[str, int] = {}
        if taille > depart:
            with f.open("rb") as h:
                h.seek(depart + saute)
                for brut in h.read(taille - depart - saute).splitlines():
                    c = classer(brut.decode("utf-8", errors="replace"))
                    if c:
                        compte[c] = compte.get(c, 0) + 1
        nouveaux[f.name] = taille
        if compte or saute:
            par_fichier[f.name] = {**compte, **({"octets_sautes": saute} if saute else {})}
    total: dict[str, int] = {}
    for c in par_fichier.values():
        for k, v in c.items():
            if k != "octets_sautes":
                total[k] = total.get(k, 0) + v
    sortie = {"ts": t, "premier_passage": premiere, "total": total, "par_fichier": par_fichier,
              "note": "premier passage : point de depart pose, rien de compte" if premiere else "octets ajoutes depuis le passage precedent"}
    if ecrire:
        etat_p.parent.mkdir(parents=True, exist_ok=True)
        etat_p.write_text(json.dumps(nouveaux, ensure_ascii=False), encoding="utf-8")
        with (root / JOURNAL).open("a", encoding="utf-8") as h:
            h.write(json.dumps(sortie, ensure_ascii=False) + "\n")
    return sortie


def depuis(root: Path, secondes: float, now: float | None = None) -> dict[str, int]:
    """Somme des erreurs comptees sur la periode (pour la revue hebdomadaire)."""
    t = time.time() if now is None else now
    total: dict[str, int] = {}
    p = root / JOURNAL
    if not p.is_file():
        return total
    for ligne in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(ligne)
        except ValueError:
            continue
        if r.get("ts", 0) >= t - secondes:
            for k, v in (r.get("total") or {}).items():
                total[k] = total.get(k, 0) + int(v)
    return total


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    print(json.dumps(compter(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
