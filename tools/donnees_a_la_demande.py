r"""DONNÉES À LA DEMANDE (14/12/2026) : un téléchargement re-téléchargeable quitte le disque AVEC SA PREUVE, et ne revient
que si le labo le demande, identique à sa preuve.

    tools\python\python.exe tools\donnees_a_la_demande.py               (plan : dit ce qui partirait, ne touche à rien)
    tools\python\python.exe tools\donnees_a_la_demande.py --faire
    tools\python\python.exe tools\donnees_a_la_demande.py --demander 2025-10-10 2025-10-11 --motif "banc"

Florent, 14/12/2026 : « le but final, ça serait de ne plus avoir aucune donnée sur l'ordinateur et que le labo
télécharge précisément ce qu'il a besoin à chaque fois qu'il en a besoin » ; « et que ça soit resupprimé aussi quand on
n'en a plus besoin » ; « on ne doit pas dégrader les résultats ».

Un fichier du ``PERIMETRE`` peut partir seulement si : il est VALIDÉ au manifeste de sa source avec son adresse et son
empreinte ; il est relu intact (taille et SHA-256) juste avant ; il n'est pas lié au coffre (un lien physique ne
libérerait rien) ; aucun besoin ne le réclame (les ``JOURS_GARDES`` derniers jours sont toujours voulus, plus les jours
demandés par ``demander``). Sa preuve reste au manifeste (``a_la_demande``) et au registre ``REGISTRE``. Le manifeste
est écrit AVANT le retrait : un arrêt entre les deux laisse un fichier présent et intact, retiré au passage suivant.

Le retour : ``telecharger_donnees.deja_la`` ne redemande un fichier retiré que s'il est voulu ; ``inscrire`` compare le
fichier revenu à sa preuve et le REJETTE s'il diffère (rien de modifié ne se fait passer pour l'original).
L'admission au coffre compte un fichier à la demande comme tel, jamais comme refusé.

PÉRIMÈTRE (14/12) : seulement des fichiers bruts copiés tels quels depuis Hugging Face (empreinte LFS officielle
vérifiée au téléchargement) qu'AUCUN outil du labo ni aucune dérivation ne lit : Chainticks, les fills Hydromancer
« entiers », les valeurs de comptes de ProbioticFarmer. Les sources sans licence (gionuibk) ou figées, et tout ce
qu'une dérivation relit (photos de positions, fills des comptes), restent sur le disque.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import stat
import sys
import time
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import telecharger_donnees as TD  # noqa: E402

#: (source, préfixe des fichiers) que l'on peut laisser hors du disque
PERIMETRE = (("chainticks", ""), ("hydromancer_fills_entiers", ""), ("probioticfarmer", "account_values/"))
JOURS_GARDES = 45
DUREE_D_UNE_DEMANDE_S = 7 * 86400.0
BESOINS = TD.DOSSIER / "BESOINS_DU_LABO.json"
REGISTRE = TD.DOSSIER / "A_LA_DEMANDE.ndjson"


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t))


def _lire_besoins(root: Path) -> dict[str, Any]:
    try:
        b = json.loads((Path(root) / BESOINS).read_text(encoding="utf-8"))
        return b if isinstance(b, dict) and isinstance(b.get("demandes"), list) else {"demandes": []}
    except (OSError, ValueError):
        return {"demandes": []}


def demander(root: Path, jours: list[str], *, motif: str, maintenant: float | None = None,
             duree_s: float = DUREE_D_UNE_DEMANDE_S) -> None:
    """Le labo (ou une étude) dit qu'il a besoin de ces jours : ils seront gardés, et re-téléchargés s'ils sont partis."""
    t = time.time() if maintenant is None else maintenant
    b = _lire_besoins(root)
    b["demandes"] = [d for d in b["demandes"] if float(d.get("jusqu_au") or 0) > t]
    b["demandes"].append({"jours": sorted(set(jours)), "motif": motif, "le": _iso(t), "jusqu_au": t + duree_s})
    cible = Path(root) / BESOINS
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_suffix(".tmp")
    tmp.write_text(json.dumps(b, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, cible)


def jours_voulus(root: Path, *, maintenant: float | None = None) -> set[str]:
    t = time.time() if maintenant is None else maintenant
    aujourdhui = dt.date.fromtimestamp(t)
    voulus = {(aujourdhui - dt.timedelta(days=i)).isoformat() for i in range(JOURS_GARDES + 1)}
    for d in _lire_besoins(root)["demandes"]:
        if float(d.get("jusqu_au") or 0) > t:
            voulus.update(str(j) for j in d.get("jours") or [])
    return voulus


def voulu(root: Path, entree: dict[str, Any], *, maintenant: float | None = None) -> bool:
    jour = entree.get("jour")
    return bool(jour) and str(jour)[:10] in jours_voulus(root, maintenant=maintenant)


def dans_le_perimetre(source: str, rel: str) -> bool:
    return any(source == s and rel.startswith(p) for s, p in PERIMETRE)


def _inscrire(root: Path, ligne: dict[str, Any]) -> None:
    cible = Path(root) / REGISTRE
    cible.parent.mkdir(parents=True, exist_ok=True)
    with open(cible, "a", encoding="utf-8", newline="\n") as h:
        h.write(json.dumps(ligne, ensure_ascii=False, sort_keys=True) + "\n")
        h.flush()
        os.fsync(h.fileno())


def _retirer(p: Path) -> None:
    try:
        os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    p.unlink()


def ranger(root: Path, *, faire: bool, maintenant: float | None = None) -> dict[str, Any]:
    """Un passage : ce qui peut partir part (``faire``), avec sa preuve ; sinon le plan seul."""
    root = Path(root)
    t = time.time() if maintenant is None else maintenant
    voulus = jours_voulus(root, maintenant=t)
    bilan: dict[str, Any] = {"plan": [], "retires": 0, "octets": 0, "refus": []}
    for source in sorted({s for s, _p in PERIMETRE}):
        if not TD.chemin_manifeste(root, source).is_file():
            continue
        man = TD.manifeste(root, source)
        partants: list[tuple[str, Path, dict[str, Any]]] = []
        for rel, m in sorted(man.get("fichiers", {}).items()):
            if not dans_le_perimetre(source, rel) or m.get("statut") != TD.VALIDE or "/versions/" in rel:
                continue
            if not (m.get("url") and m.get("sha256")) or str(m.get("jour") or "")[:10] in voulus or not m.get("jour"):
                continue
            f = root / TD.DOSSIER / source / rel
            if not f.is_file():
                continue
            st = f.stat()
            if st.st_nlink > 1:
                bilan["refus"].append({"fichier": f"{source}/{rel}", "motif": "lié au coffre : le retirer ne libérerait rien"})
                continue
            if st.st_size != m.get("octets") or TD.sha256_fichier(f) != m.get("sha256"):
                bilan["refus"].append({"fichier": f"{source}/{rel}", "motif": "différent de son manifeste : gardé"})
                continue
            bilan["plan"].append({"fichier": f"{source}/{rel}", "octets": st.st_size, "jour": m.get("jour")})
            partants.append((rel, f, m))
        if not (faire and partants):
            continue
        for rel, _f, m in partants:
            m.setdefault("a_la_demande", {"sha256": m["sha256"], "octets": m["octets"], "retire_le": _iso(t)})
        TD._ecrire_manifeste(root, source, man)           # la preuve d'abord, le retrait ensuite
        for rel, f, m in partants:
            _inscrire(root, {"source": source, "fichier": rel, "url": m.get("url"), "sha256": m["sha256"],
                             "octets": m["octets"], "jour": m.get("jour"), "retire_le": m["a_la_demande"]["retire_le"]})
            _retirer(f)
            bilan["retires"] += 1
            bilan["octets"] += int(m["octets"])
    return bilan


def phrase(bilan: dict[str, Any]) -> str:
    if not bilan["retires"]:
        return ""
    return (f"{bilan['retires']} téléchargements re-téléchargeables rangés hors du disque ({bilan['octets'] / 1e9:.1f} Go), "
            "preuve gardée : ils reviennent identiques si le labo les demande.")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--faire", action="store_true")
    p.add_argument("--demander", nargs="+", metavar="AAAA-MM-JJ")
    p.add_argument("--motif", default="demande à la main")
    a = p.parse_args(argv)
    root = Path(a.racine)
    if a.demander:
        demander(root, a.demander, motif=a.motif)
        print(f"Demandé : {len(a.demander)} jours, gardés 7 jours ; le prochain téléchargement les ramène s'ils sont partis.")
        return 0
    bilan = ranger(root, faire=a.faire)
    total = sum(x["octets"] for x in bilan["plan"])
    print(f"DONNÉES À LA DEMANDE : {len(bilan['plan'])} fichiers pourraient quitter le disque ({total / 1e9:.1f} Go).")
    if a.faire:
        print(phrase(bilan) or "Rien n'est parti.")
    else:
        print("PLAN SEUL : rien n'a été touché (ajouter --faire pour agir).")
    for r in bilan["refus"][:20]:
        print(f"  GARDÉ : {r['fichier']} : {r['motif']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
