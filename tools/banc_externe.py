"""Le banc des hypothèses sur l'HISTORIQUE EXTERNE (4/12/2026). PAPER, lecture seule.

Florent, le 4/12/2026 : « J'ai l'impression qu'on utilise pas toutes les données que l'on a en notre possession ». Le
banc cherchait sur 3 à 4 semaines de nos collectes ; l'historique externe Hyperliquid (CryptoHFTData, transactions de
février à novembre 2026, converties par ``tools/magasin_externe.py``) lui donne dix mois.

CE QUI RESTE HONNÊTE :
  * pas de prix acheteur/vendeur dans l'externe : on part du DERNIER PRIX de la minute et on paie, à l'entrée et à la
    sortie, le DEMI-ÉCART MÉDIAN MESURÉ sur nos propres cotations du même marché ; un marché que nous n'avons jamais
    coté n'a pas de coût mesuré : il n'est pas mesuré ;
  * funding : le funding horaire RÉEL du coffre (famille ``funding_history``), rangé à la minute de l'heure pile (il
    n'est connu qu'une fois payé) ; une tenue d'un jour paie donc, à chaque heure, le taux de l'heure d'avant (les taux se
    suivent de près) — approximation écrite ;
  * une mesure externe porte ``"donnees": "externe"`` ; elle ne remplace jamais une mesure sur nos collectes ; ce qui
    passe est GELÉ au dernier jour externe et jugé seul sur NOS jours d'après (vrais prix acheteur/vendeur).
"""
from __future__ import annotations

import statistics
from collections.abc import Iterable, Mapping
from pathlib import Path

import magasin_externe as X
import numpy as np

from hl_observer.research import banc_hypotheses as B

MARCHES_MIN = 50


def externe_pret(racine: Path, *, minimum: int = MARCHES_MIN) -> bool:
    """L'historique externe est regroupé par marché (manifeste écrit à la fin du regroupement)."""
    dossier = racine / X.PAR_MARCHE
    return (dossier / "MANIFESTE.json").is_file() and sum(1 for _ in dossier.glob("*.npz")) >= minimum


def demi_ecarts(cache: Mapping[str, np.ndarray]) -> dict[str, float]:
    """Demi-écart médian (pb) de chaque marché, mesuré sur NOS cotations de fin de minute."""
    if "q_code" not in cache:
        return {}
    noms = cache["coins"].tolist()
    ecart = (cache["q_ask"] - cache["q_bid"]) / ((cache["q_ask"] + cache["q_bid"]) / 2.0) * 1e4
    sortie: dict[str, float] = {}
    bornes = np.searchsorted(cache["q_code"], np.arange(len(noms) + 1))
    for code, coin in enumerate(noms):
        valeurs = ecart[bornes[code]:bornes[code + 1]]
        valeurs = valeurs[np.isfinite(valeurs) & (valeurs >= 0)]
        if valeurs.size >= 100:
            sortie[coin] = float(np.median(valeurs)) / 2.0
    return sortie


def series_externes(racine: Path, demi: Mapping[str, float],
                    funding: Mapping[str, tuple[np.ndarray, np.ndarray, np.ndarray]]) -> Iterable[B.Serie]:
    """Un marché à la fois (mémoire bornée) : prix acheteur/vendeur = dernier prix ∓ demi-écart mesuré."""
    for fichier in sorted((racine / X.PAR_MARCHE).glob("*.npz")):
        if fichier.name.endswith(".tmp.npz"):
            continue
        with np.load(fichier, allow_pickle=False) as z:
            coin = str(z["coin"][0])
            if coin not in demi or z["minute"].size < B.JOUR_MIN:
                continue
            minute, prix = z["minute"].astype(np.int64), z["cloture"].astype(float)
            achat, vente, gros = (z[c].astype(float) for c in ("achat_usd", "vente_usd", "gros_usd"))
        d = float(demi[coin]) / 1e4
        etat = {}
        if coin in funding:
            heures, taux, prime = funding[coin]
            etat = {"a_minutes": heures, "funding": taux, "prime": prime}
        yield B.Serie.depuis(coin, minute, prix * (1 - d), prix * (1 + d), minute, achat, vente, gros, **etat)


def jours_externes(racine: Path, univers: str, part_decouverte: float) -> tuple[list[str], list[str]]:
    """Les jours de l'historique externe où l'univers a des transactions : 60 % découverte, le reste confirmation ; le
    dernier jour (souvent incomplet) est écarté."""
    jours: set[int] = set()
    for fichier in (racine / X.PAR_MARCHE).glob("*.npz"):
        with np.load(fichier, allow_pickle=False) as z:
            if (":" in str(z["coin"][0])) != (univers == "frais_reduits"):
                continue
            jours.update(np.unique(z["minute"] // B.JOUR_MIN).tolist())
    liste = [B.jour_de(j * B.JOUR_MIN) for j in sorted(jours)[:-1]]
    coupe = int(round(len(liste) * part_decouverte))
    return liste[:coupe], liste[coupe:]


def resume_des_demi_ecarts(demi: Mapping[str, float]) -> str:
    if not demi:
        return "aucun marché coté par nous"
    return f"{len(demi)} marchés cotés par nous, demi-écart médian {statistics.median(demi.values()):.1f} pb".replace(".", ",")
