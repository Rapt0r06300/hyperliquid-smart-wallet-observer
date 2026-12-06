"""Combinaison des circonstances d'un signal Copy-Vault, apprise en marche avant (4/12/2026). PAPER, lecture seule.

DEMANDE DE FLORENT, le 4/12/2026 : « Il reste des choses à améliorer sur l'IA pour trouver de meilleures stratégies
financières ». ANGLE MORT trouvé dans le registre des lois : les circonstances d'un signal (accord entre leaders, taille,
élan, écart, carnet, source) n'ont été testées qu'UNE À LA FOIS, à seuils fixes (``cases_fines_apres_signal`` : 0 case
sur 112). Un avantage trop faible pour une circonstance seule peut exister dans leur COMBINAISON : c'est le travail d'un
modèle. Ici, une régression pénalisée apprend le mouvement du prix après l'entrée (dans le sens du leader) à partir des
indices connus AU MOMENT D'ENTRER et de leurs produits deux à deux ; elle n'apprend que sur les jours PASSÉS et juge le
jour suivant ; elle ne traite que si sa prévision dépasse le coût estimé (2 × demi-écart d'entrée + frais) plus une marge.

DISCIPLINE. Construire le jeu de données (aucun modèle) → pré-enregistrer ce protocole (empreinte gelée) → mesurer UNE
fois. Les jours du corpus (19/11 → 01/12) ont déjà servi à d'autres hypothèses : une case retenue ici n'est qu'une
piste, à geler pour un test en avant sur des jours neufs. Rien ne passe d'ordre ; aucune clé ; mêmes carnets, mêmes coûts
et même lecture des signaux que ``derive_apres_signal`` (la mesure de fond).

    tools\\python\\python.exe tools\\combinaison_des_circonstances.py --construire     --corpus runtime\\labo_deux_phases_<date>
    tools\\python\\python.exe tools\\combinaison_des_circonstances.py --preenregistrer --corpus ...
    tools\\python\\python.exe tools\\combinaison_des_circonstances.py --mesurer        --corpus ...
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import statistics
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from hl_observer.datasets import flux_compresse as F

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

DONNEES = "COMBINAISON_SIGNAUX.jsonl.zst"
PREENREGISTREMENT = "COMBINAISON_PREENREGISTREMENT.json"
RESULTAT = "COMBINAISON_RESULTAT.json"

#: Tout ce qui pourrait se choisir après coup. Gelé par le pré-enregistrement (empreinte vérifiée avant la mesure).
PROTOCOLE: dict[str, Any] = {
    "horizons_s": [300, 900, 1800, 3600],
    "frais_aller_retour_pb": 9.0,
    "marge_pb": 3.0,
    "jours_d_apprentissage_min": 4,
    "penalites": [1.0, 10.0, 100.0, 1000.0],
    "niveau": 0.99,
    "trades_min": 100,
    "regle": "Pour chaque durée : marche avant jour par jour (apprentissage sur les seuls jours passés, pénalité choisie "
             "sur le dernier jour d'apprentissage), décision par signal (suivre si prévu > coût estimé + marge, inverser "
             "si prévu < −(coût + marge), sinon rien). RETENUE si au moins 100 trades et si la borne basse du net moyen "
             "(grappes coin × fenêtre de la durée) au niveau 99 % corrigé de Bonferroni pour les 4 durées est positive. "
             "Une durée retenue reste une PISTE : modèle gelé, test en avant sur des jours neufs.",
}

_NUMERIQUES = ["log_taille", "elan_pb", "demi_ecart_pb", "penche", "log_consensus", "en_direct", "achat"]
_CONTEXTE = ["heure_sin", "heure_cos", "btc", "eth", "sol"]


def noms_des_indices() -> list[str]:
    produits = [f"{a}*{b}" for i, a in enumerate(_NUMERIQUES) for b in _NUMERIQUES[i + 1:]]
    return [*_NUMERIQUES, *_CONTEXTE, *produits]


def indices(ligne: Mapping[str, Any]) -> list[float]:
    """Les indices d'un signal, tous connus au moment d'entrer (signal + délai de copie)."""
    taille = ligne.get("notionnel_usd")
    taille = float(taille) if isinstance(taille, (int, float)) and not isinstance(taille, bool) and math.isfinite(taille) else 0.0
    base = {"log_taille": math.log10(max(taille, 1.0)), "elan_pb": float(ligne.get("delai_pb") or 0.0),
            "demi_ecart_pb": float(ligne.get("demi_ecart_entree_pb") or 0.0), "penche": float(ligne.get("penche") or 0.0),
            "log_consensus": math.log(max(1, int(ligne.get("consensus") or 1))),
            "en_direct": 1.0 if ligne.get("source") == "LIVE_WS" else 0.0, "achat": 1.0 if ligne.get("sens") == 1 else 0.0}
    heure = (int(ligne.get("entree_ms") or 0) // 1000 % 86_400) / 3600.0
    coin = str(ligne.get("coin") or "")
    contexte = [math.sin(2 * math.pi * heure / 24), math.cos(2 * math.pi * heure / 24),
                float(coin == "BTC"), float(coin == "ETH"), float(coin == "SOL")]
    valeurs = [base[n] for n in _NUMERIQUES]
    produits = [valeurs[i] * valeurs[j] for i in range(len(valeurs)) for j in range(i + 1, len(valeurs))]
    return [*valeurs, *contexte, *produits]


class _Ridge:
    def __init__(self, penalite: float) -> None:
        self.penalite = float(penalite)

    def ajuster(self, x: np.ndarray, y: np.ndarray) -> _Ridge:
        self.moy, self.ech = x.mean(axis=0), x.std(axis=0)
        self.ech[self.ech == 0] = 1.0
        z = (x - self.moy) / self.ech
        self.y0 = float(y.mean())
        a = z.T @ z + self.penalite * np.eye(z.shape[1])
        self.w = np.linalg.solve(a, z.T @ (y - self.y0))
        return self

    def prevoir(self, x: np.ndarray) -> np.ndarray:
        return ((x - self.moy) / self.ech) @ self.w + self.y0


def _utilisables(lignes: Sequence[Mapping[str, Any]], horizon: str) -> list[Mapping[str, Any]]:
    return [ligne for ligne in lignes if isinstance((ligne.get("mouvements_pb") or {}).get(horizon), (int, float))
            and isinstance((ligne.get("ecarts_pb") or {}).get(horizon), (int, float))]


def _decisions(modele: _Ridge, lignes: Sequence[Mapping[str, Any]], horizon: str, marge_pb: float,
               frais_pb: float) -> list[tuple[Mapping[str, Any], float]]:
    """(ligne, net réalisé) des signaux traités : suivre ou inverser quand la prévision dépasse coût estimé + marge."""
    if not lignes:
        return []
    prevu = modele.prevoir(np.array([indices(ligne) for ligne in lignes]))
    sortie = []
    for ligne, p in zip(lignes, prevu, strict=True):
        seuil = 2.0 * float(ligne.get("demi_ecart_entree_pb") or 0.0) + frais_pb + marge_pb
        mouvement, cout = float(ligne["mouvements_pb"][horizon]), float(ligne["ecarts_pb"][horizon]) + frais_pb
        if p > seuil:
            sortie.append((ligne, mouvement - cout))
        elif p < -seuil:
            sortie.append((ligne, -mouvement - cout))
    return sortie


def _borne_basse(nets: Sequence[tuple[Mapping[str, Any], float]], horizon_s: int, niveau: float) -> tuple[float, int]:
    """Borne basse du net moyen sur des GRAPPES (coin, fenêtre de la durée) : des signaux serrés voient le même mouvement."""
    grappes: dict[tuple[str, int], list[float]] = {}
    for ligne, net in nets:
        grappes.setdefault((str(ligne.get("coin")), int(ligne.get("entree_ms") or 0) // (horizon_s * 1000)), []).append(net)
    moyennes = [statistics.mean(v) for v in grappes.values()]
    if len(moyennes) < 3:
        return float("-inf"), len(moyennes)
    z = statistics.NormalDist().inv_cdf(niveau)
    return statistics.mean(moyennes) - z * statistics.stdev(moyennes) / math.sqrt(len(moyennes)), len(moyennes)


def marche_en_avant(lignes: Sequence[Mapping[str, Any]], *, horizon: str, jours_d_apprentissage: int = 4,
                    marge_pb: float = PROTOCOLE["marge_pb"], frais_pb: float = PROTOCOLE["frais_aller_retour_pb"],
                    penalites: Sequence[float] = tuple(PROTOCOLE["penalites"]), niveau: float = PROTOCOLE["niveau"],
                    espion: Callable[[list[str], str], None] | None = None) -> dict[str, Any]:
    """Jour par jour : apprendre sur les jours PASSÉS seulement, décider sur le jour suivant ; bilan des trades décidés."""
    utiles = _utilisables(lignes, horizon)
    jours = sorted({str(ligne["jour"]) for ligne in utiles})
    par_jour = {jour: [ligne for ligne in utiles if ligne["jour"] == jour] for jour in jours}
    nets: list[tuple[Mapping[str, Any], float]] = []
    par_jour_net: dict[str, float] = {}
    for rang in range(int(jours_d_apprentissage), len(jours)):
        appris, juge = jours[:rang], jours[rang]
        if espion is not None:
            espion(list(appris), juge)
        passe = [ligne for jour in appris for ligne in par_jour[jour]]
        x = np.array([indices(ligne) for ligne in passe])
        y = np.array([float(ligne["mouvements_pb"][horizon]) for ligne in passe])
        # pénalité choisie sur le DERNIER jour d'apprentissage, appris sur les jours d'avant (jamais sur le jour jugé)
        avant = np.array([ligne["jour"] != appris[-1] for ligne in passe])
        meilleure, score = penalites[0], -math.inf
        if avant.sum() >= 50 and (~avant).sum() >= 20:
            for penalite in penalites:
                essai = _Ridge(penalite).ajuster(x[avant], y[avant])
                gains = [net for _l, net in _decisions(essai, [passe[i] for i in np.flatnonzero(~avant)], horizon, marge_pb, frais_pb)]
                valeur = sum(gains)
                if valeur > score:
                    meilleure, score = penalite, valeur
        modele = _Ridge(meilleure).ajuster(x, y)
        du_jour = _decisions(modele, par_jour[juge], horizon, marge_pb, frais_pb)
        nets += du_jour
        par_jour_net[juge] = round(sum(net for _l, net in du_jour), 2)
    borne, grappes = _borne_basse(nets, int(horizon), niveau)
    valeurs = [net for _l, net in nets]
    return {"horizon_s": int(horizon), "trades": len(valeurs), "grappes": grappes,
            "net_moyen_pb": round(statistics.mean(valeurs), 3) if valeurs else None,
            "borne_basse_pb": round(borne, 3) if math.isfinite(borne) else None,
            "jours_juges": len(par_jour_net), "net_par_jour_pb": par_jour_net}


# ====================================================================================== jeu de données et mesure
def construire(corpus: Path, dire: Callable[[str], None] = print) -> Path:
    """Chaque signal mesurable : indices au moment d'entrer + mouvement et coût réel à chaque durée. Aucun modèle."""
    import cases_fines_apres_signal as fines
    import derive_apres_signal as base

    # comme la mesure de fond : les tranches préparées sont dans <dossier du rejeu>/phase1
    signaux, compacts = base._lire_le_corpus(corpus / "phase1" if (corpus / "phase1").is_dir() else corpus, dire)
    consensus = fines.consensus_des_signaux(signaux, fenetre_ms=int(fines.PROTOCOLE["fenetre_du_consensus_ms"]))
    horizons_ms = [int(h) * 1000 for h in PROTOCOLE["horizons_s"]]
    sortie = corpus / DONNEES
    partiel = sortie.with_name(sortie.name + ".partiel")
    vide, gardes = base.CarnetsCompacts(), 0
    with io.TextIOWrapper(F.ouvrir_ecriture_zstd(partiel, niveau=3), encoding="utf-8") as flux:
        for (coin, signal_ms, direction, notionnel, leader, *reste), nombre in zip(signaux, consensus, strict=True):
            mesure = base.mesurer_un_signal(compacts.get(coin, vide), signal_ms, direction, horizons_ms=horizons_ms)
            if "refus" in mesure:
                continue
            sorties = {str(h // 1000): s for h, s in mesure["horizons"].items() if s is not None}
            flux.write(json.dumps({
                "coin": coin, "vault": leader, "jour": base._jour(mesure["entree_ms"]), "entree_ms": mesure["entree_ms"],
                "signal_ms": signal_ms, "sens": direction, "notionnel_usd": notionnel, "source": reste[0] if reste else "",
                "delai_pb": mesure["delai_pb"], "demi_ecart_entree_pb": mesure["demi_ecart_entree_pb"],
                "penche": mesure["penche"], "consensus": nombre,
                "mouvements_pb": {h: s["mouvement_pb"] for h, s in sorties.items()},
                "ecarts_pb": {h: s["ecart_pb"] for h, s in sorties.items()}}, ensure_ascii=False) + "\n")
            gardes += 1
    partiel.replace(sortie)
    dire(f"{gardes:,} signaux mesurables écrits dans {sortie}".replace(",", " "))
    return sortie


def _empreinte(objet: Any) -> str:
    return hashlib.sha256(json.dumps(objet, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _lire_les_donnees(corpus: Path) -> list[dict[str, Any]]:
    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    with ouvrir_lecture(corpus / DONNEES, "rt", encoding="utf-8") as flux:
        return [json.loads(ligne) for ligne in flux if ligne.strip()]


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(description="Combinaison des circonstances d'un signal, en marche avant (PAPER).")
    parseur.add_argument("--corpus", required=True)
    action = parseur.add_mutually_exclusive_group(required=True)
    action.add_argument("--construire", action="store_true")
    action.add_argument("--preenregistrer", action="store_true")
    action.add_argument("--mesurer", action="store_true")
    args = parseur.parse_args(argv)
    corpus = Path(args.corpus).resolve()
    if args.construire:
        construire(corpus)
        return 0
    pre = corpus / PREENREGISTREMENT
    if args.preenregistrer:
        if pre.exists():
            print(f"[REFUS] déjà pré-enregistré : {pre}")
            return 2
        pre.write_text(json.dumps({"protocole": PROTOCOLE, "empreinte_protocole": _empreinte(PROTOCOLE),
                                   "indices": noms_des_indices(), "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                   "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                   "paper_read_only": True}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"pré-enregistré : {pre}")
        return 0
    resultat = corpus / RESULTAT
    if resultat.exists():
        print(f"[REFUS] déjà mesuré une fois : {resultat}")
        return 2
    gele = json.loads(pre.read_text(encoding="utf-8")) if pre.exists() else None
    if not gele or gele.get("empreinte_protocole") != _empreinte(PROTOCOLE):
        print("[REFUS] pas de pré-enregistrement, ou protocole modifié depuis : rien n'est mesuré.")
        return 2
    lignes = _lire_les_donnees(corpus)
    niveau = 1.0 - (1.0 - PROTOCOLE["niveau"]) / len(PROTOCOLE["horizons_s"])      # Bonferroni sur les 4 durées
    bilans = {}
    for h in PROTOCOLE["horizons_s"]:
        bilan = marche_en_avant(lignes, horizon=str(h), jours_d_apprentissage=PROTOCOLE["jours_d_apprentissage_min"],
                                niveau=niveau)
        bilan["retenue"] = bool(bilan["trades"] >= PROTOCOLE["trades_min"] and (bilan["borne_basse_pb"] or -1) > 0)
        bilans[str(h)] = bilan
        print(f"{h // 60:>3} min : {bilan['trades']:>6} trades, net moyen {bilan['net_moyen_pb']} pb, borne basse "
              f"{bilan['borne_basse_pb']} pb -> {'RETENUE (piste à geler)' if bilan['retenue'] else 'non retenue'}")
    resultat.write_text(json.dumps({"protocole_empreinte": gele["empreinte_protocole"], "signaux": len(lignes),
                                    "niveau_corrige": niveau, "bilans": bilans,
                                    "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
