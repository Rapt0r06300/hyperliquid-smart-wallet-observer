"""Suivi francais du labo, lecture seule et ETA fondee sur les tranches observees."""
from __future__ import annotations

import argparse
from collections import deque
from pathlib import Path
from statistics import median
import time

import os
import re


def instantane_journal(chemin, limite=256 * 1024):
    """Lit seulement la fin stable du journal sans recompter tout l'historique."""
    with chemin.open("rb") as f:
        taille = f.seek(0, 2)
        debut = max(0, taille - limite)
        f.seek(debut)
        donnees = f.read(limite)
        modifie = os.fstat(f.fileno()).st_mtime
    lignes = donnees.split(b"\n")
    if debut:
        lignes = lignes[1:]
    lignes = lignes[:-1]  # la derniere ligne doit etre terminee
    phase, tranche, cles = "non identifiee dans les lignes recentes", None, {}
    for brut in lignes:
        ligne = brut.decode("utf-8", "replace").strip()
        if "PHASE 1" in ligne:
            phase, tranche, cles = "1 - preparation des tranches", None, {}
        elif "PHASE 2" in ligne:
            phase, tranche, cles = "2 - exploration des candidats", None, {}
        m = re.match(r"^\[(\d+)/(\d+)\]", ligne)
        if m and 0 < int(m[1]) <= int(m[2]):
            tranche = int(m[1]), int(m[2])
        m = re.match(r"^(statut|raison)\s*:\s*(.+)$", ligne)
        if m:
            cles[m[1]] = "".join(c for c in m[2] if c.isprintable())[:240]
    return {"phase": phase, "tranche": tranche, "cles": cles, "age_s": max(0, time.time() - modifie)}


def estimation_tranches(points, maintenant, *, attente=False):
    """Les compteurs designent la tranche qui commence, pas une tranche terminee."""
    if attente:
        return None, None, "calcul en attente"
    pts = list(points)[-6:]
    if len(pts) < 3:
        return None, None, "pas encore assez de tranches mesurees"
    dernier_t, dernier_i, total = pts[-1]
    if total < dernier_i or dernier_i < 1:
        return None, None, "plan non mesurable"
    durees = []
    for (t1, i1, n1), (t2, i2, n2) in zip(pts, pts[1:]):
        if n1 != total or n2 != total or i2 != i1 + 1 or t2 <= t1:
            return None, None, "compteur ou plan modifie"
        durees.append(t2 - t1)
    if max(durees) > 3 * min(durees):
        return None, None, "debit encore instable"
    duree = median(durees)
    age = max(0, maintenant - dernier_t)
    if age >= duree:
        return duree, None, "tranche actuelle plus longue que la mesure"
    return duree, max(1, round((total - dernier_i + 1) * duree - age)), "mesure"


def _temps(s):
    minutes, secondes = divmod(int(s),60)
    heures, minutes = divmod(minutes,60)
    return (f"{heures} h " if heures else "") + (f"{minutes} min " if minutes else "") + f"{secondes} s"


def rendre(etat, points, maintenant):
    cles = etat.get("cles", {})
    statut = cles.get("statut", "")
    fermeture = statut.casefold()
    attente = any(x in fermeture for x in ("attente", "pause", "wait", "stop", "fail", "erreur"))
    _, reste, raison = estimation_tranches(points, maintenant, attente=attente)
    lignes = [f"Phase : {etat['phase']}"]
    if etat.get("tranche") and etat["phase"].startswith("1"):
        i,n = etat["tranche"]
        lignes += [f"Tranche annoncee : {i} sur {n}",
                   f"Fin de preparation : environ {_temps(reste)}" if reste is not None
                   else f"Fin de preparation : estimation indisponible ({raison})"]
    else:
        lignes.append("Temps restant : pas de fin mesurable pour cette phase")
    lignes.append("Derniere ecriture du journal : il y a " + _temps(max(0, etat["age_s"])))
    if statut:
        lignes.append("Statut signale : " + statut)
    if cles.get("raison"):
        lignes.append("Raison signalee : " + cles["raison"])
    return "\n".join(lignes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--une-fois", action="store_true")
    args = parser.parse_args()
    points = deque(maxlen=6)
    try:
        while True:
            try:
                etat = instantane_journal(args.journal)
            except OSError:
                print("Journal indisponible : aucune progression prouvee.", flush=True)
                return 2
            maintenant = time.monotonic()
            tranche = etat.get("tranche") if etat["phase"].startswith("1") else None
            if tranche and (not points or tranche != points[-1][1:]):
                if points and (tranche[1] != points[-1][2] or tranche[0] != points[-1][1] + 1):
                    points.clear()
                points.append((maintenant, *tranche))
            print(rendre(etat, points, maintenant), flush=True)
            if args.une_fois:
                return 0
            time.sleep(3)
    except KeyboardInterrupt:
        print("Suivi ferme ; le labo n'a pas recu de commande.", flush=True)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
