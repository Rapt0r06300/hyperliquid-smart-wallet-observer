r"""Six facons de choisir les leaders a copier, en marche avant (30/11/2026). PAPER, lecture seule.

Idees 30, 31, 33, 34, 103, 104 du tableau. Meme cadre que ``replication_quotidienne`` : gain net quotidien du copieur
de chaque leader (positions lues chaque jour a 00 h UTC, frais et ecart du carnet par coin, funding) ; tous les 30 jours,
chaque leader est note sur les 90 jours PASSES (au moins 30 jours connus) ; on copie le meilleur quart pendant les 30
jours SUIVANTS, a parts egales. Seule la NOTE change :

  base               moyenne retrecie (effets aleatoires) -- la regle deja mesuree, sert de temoin
  calmar             moyenne / pire journee (gain rapporte au risque de grosse perte : idees 30 et 104)
  regularite         part des jours gagnants (gains faits de nombreux petits jours : idee 31)
  style_stable       base, sans les leaders dont les coins des 30 derniers jours recouvrent moins de 30 % de ceux des
                     60 precedents (remise a zero quand le style change : idee 33)
  un_par_groupe      base, en sautant un leader correle a plus de 0,5 avec un deja choisi (idee 34)
  gros_comptes       valeur moyenne du compte sur la fenetre (taille du compte : idee 103)

Declare au registre avant mesure (``DECLARATION_LEADERS_VARIANTES``).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Callable

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import facteurs_marche as T  # noqa: E402
import habilete_des_leaders as H  # noqa: E402
import replication_quotidienne as R  # noqa: E402

SORTIE = T.RAPPORTS.parent / "LEADERS_VARIANTES.json"
FENETRE, PAS, JOURS_MIN = R.FENETRE, R.PAS, R.JOURS_MIN


def _base(passe: np.ndarray, ok: np.ndarray, nb: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        m = np.nanmean(passe[ok], axis=1)
        e = np.nanstd(passe[ok], axis=1, ddof=1) / np.sqrt(nb[ok])
    e = np.where(np.isfinite(e) & (e > 0), e, np.nan)
    sortie = np.full(ok.size, -np.inf)
    bon = np.isfinite(e)
    if bon.sum() >= 2:
        sortie[bon] = H.effets_aleatoires(m[bon], e[bon])["retrecies"]
    return sortie


def _calmar(passe, ok, nb):
    with np.errstate(invalid="ignore"):
        m, pire = np.nanmean(passe[ok], axis=1), np.nanmin(passe[ok], axis=1)
    return np.where(m > 0, m / np.maximum(-pire, 1e-6), m)


def _regularite(passe, ok, nb):
    x = passe[ok]
    connus = np.isfinite(x).sum(axis=1)
    return np.where(connus > 0, (np.nan_to_num(x) > 0).sum(axis=1) / np.maximum(connus, 1), -np.inf)


NOTES: dict[str, Callable] = {"base": _base, "calmar": _calmar, "regularite": _regularite}


def recouvrement_de_style(actifs: list[tuple[np.ndarray, np.ndarray]], d0: int, fenetre: int = FENETRE) -> np.ndarray:
    """Pour chaque leader : part commune (Jaccard) des coins des 30 derniers jours de la fenetre et des 60 d'avant ;
    NaN si l'une des deux periodes est vide."""
    sortie = np.full(len(actifs), np.nan)
    for i, (jours, coins) in enumerate(actifs):
        recent = set(coins[(jours >= d0 - 30) & (jours < d0)].tolist())
        avant = set(coins[(jours >= d0 - fenetre) & (jours < d0 - 30)].tolist())
        if recent and avant:
            sortie[i] = len(recent & avant) / len(recent | avant)
    return sortie


def decorreles(ordre: np.ndarray, passe: np.ndarray, k: int, seuil: float = 0.5) -> list[int]:
    """Dans l'ordre donne (meilleur d'abord), garde un leader s'il est correle a moins de ``seuil`` avec chacun des deja
    gardes, jusqu'a ``k`` leaders."""
    x = np.nan_to_num(passe)
    gardes: list[int] = []
    for i in ordre:
        if all(abs(np.corrcoef(x[i], x[g])[0, 1]) < seuil if x[i].std() > 0 and x[g].std() > 0 else True for g in gardes):
            gardes.append(int(i))
        if len(gardes) == k:
            break
    return gardes


def marche_avant(net: np.ndarray, variante: str, *, actifs=None, taille=None,
                 fenetre: int = FENETRE, pas: int = PAS, jours_min: int = JOURS_MIN) -> dict[str, np.ndarray]:
    n_j = net.shape[1]
    sortie = {"meilleurs": np.full(n_j, np.nan), "tous": np.full(n_j, np.nan)}
    for d0 in range(fenetre, n_j, pas):
        passe = net[:, d0 - fenetre:d0]
        nb = np.isfinite(passe).sum(axis=1)
        ok = np.flatnonzero(nb >= jours_min)
        if ok.size < 8:
            continue
        quart = max(2, ok.size // 4)
        if variante == "gros_comptes":
            note = np.array([np.nanmean(taille[i, d0 - fenetre:d0]) if np.isfinite(taille[i, d0 - fenetre:d0]).any() else -np.inf for i in ok])
        else:
            note = NOTES.get(variante, _base)(passe, ok, nb)
        if variante == "style_stable":
            rec = recouvrement_de_style([actifs[i] for i in ok], d0, fenetre)
            note = np.where(np.isfinite(rec) & (rec < 0.3), -np.inf, note)
        with np.errstate(invalid="ignore"):
            brute = np.nan_to_num(np.nanmean(passe[ok], axis=1), nan=-np.inf)
        ordre = np.lexsort((-brute, -note))                           # a note egale : la moyenne brute departage
        ordre = ordre[np.isfinite(note[ordre])]
        if ordre.size < 2:
            continue
        choisis = (np.array(decorreles(ordre, passe[ok], quart)) if variante == "un_par_groupe" else ordre[:quart])
        futur = np.nan_to_num(net[:, d0:d0 + pas])
        sortie["meilleurs"][d0:d0 + pas] = futur[ok[choisis]].mean(axis=0)
        sortie["tous"][d0:d0 + pas] = futur[ok].mean(axis=0)
    return sortie


def tailles(root: Path, noms: list[str], j0: int, n: int) -> np.ndarray:
    """Valeur du compte de chaque leader en fin de jour (dernier point publie de sa courbe, NaN si aucun)."""
    import etude_copiabilite as E

    from hl_observer.collection.vault_portfolio_history import fusionner_points

    voulus = set(noms)
    shards, _ = E.select_shards(root, {"vault_portfolio": ""})
    courbes = fusionner_points([r for r in E.load_snapshots(shards["vault_portfolio"]) if str(r.get("vault") or "").strip().lower() in voulus])
    fins = (np.arange(n) + j0 + 1) * R.JOUR_MS
    sortie = np.full((len(noms), n), np.nan)
    for i, nom in enumerate(noms):
        pts = [(int(t), v) for t, v, _ in courbes.get(nom, ()) if v is not None]
        if not pts:
            continue
        ts = np.array([p[0] for p in pts])
        vals = np.array([p[1] for p in pts], dtype=float)
        k = np.searchsorted(ts, fins, "right") - 1
        sortie[i] = np.where(k >= 0, vals[np.maximum(k, 0)], np.nan)
    return sortie


def mesurer(root: Path, *, ecrire: bool) -> dict:
    d = R.nets_des_leaders(root)
    net = d["net"]
    taille = tailles(root, d["noms"], d["j0"], d["n"])
    resultats = {}
    for v in ("base", "calmar", "regularite", "style_stable", "un_par_groupe", "gros_comptes"):
        s = marche_avant(net, v, actifs=d["actifs"], taille=taille)
        resultats[v] = {"meilleur_quart": R.resume(s["meilleurs"]), "tous_les_leaders_notes": R.resume(s["tous"]),
                        "meilleur_quart_moins_tous": R.resume(s["meilleurs"] - s["tous"])}
    sortie = {"du": T._jour(d["j0"]), "au": T._jour(d["j1"]), "leaders": len(d["noms"]),
              "leaders_avec_une_taille_connue": int(np.isfinite(taille).any(axis=1).sum()),
              "regle": "note sur 90 jours passes, copie du meilleur quart pendant 30 jours, parts egales",
              "critere_declare": "une variante n'est candidate que si son meilleur quart a un net > 0 avec t >= 3 ET bat tous les leaders (t >= 2)",
              "variantes": resultats, "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "variantes"}, ensure_ascii=False))
    for v, r in s["variantes"].items():
        print(f"  {v:<14} meilleur quart {r['meilleur_quart']}")
        print(f"  {'':<14} moins tous     {r['meilleur_quart_moins_tous']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
