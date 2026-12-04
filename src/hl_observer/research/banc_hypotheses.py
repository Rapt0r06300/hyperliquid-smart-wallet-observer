"""BANC DES HYPOTHÈSES — le cœur pur (4/12/2026). PAPER, lecture seule, aucun ordre.

DEMANDE DE FLORENT, le 4/12/2026 : « quand je lance le labo il ne doit jamais s'arrêter, toujours s'auto améliorer avec
l'aide de l'IA de re tester des stratégies, apprendre, comprendre (...) Et tout doit être noté, les stratégies utilisées,
les résultats, tout doit être lisible et exploitable ».

POURQUOI. Le moteur Copy-Vault épuise vite un corpus (chaque trade perd ≈ −15 pb après frais, quel que soit le réglage)
puis le labo attendait des jours neufs. Le banc lui donne autre chose à chercher pendant ce temps : une GRAMMAIRE de
stratégies simples sur les barres à la minute du coffre (cotations Hyperliquid + flux d'ordres), dans laquelle l'IA et
le labo choisissent quoi mesurer ensuite. Une hypothèse = univers × déclencheur × seuil × fenêtre × sens × durée × filtre
(1 440 en tout).

CE QUI REND LA MESURE HONNÊTE (chaque point a son test dans ``tests/test_banc_hypotheses.py``) :
  * la décision de la minute t ne lit que des barres ≤ t ; l'entrée se fait à la fin de la minute t + 1, au prix VENDEUR
    pour un achat (acheteur pour une vente), la sortie ``duree`` minutes plus tard au prix d'en face : l'écart est payé
    deux fois, en vrais prix, et les frais de preneur deux fois ;
  * une seule position à la fois par marché ; pas de cotation pour entrer ou sortir = pas de trade (compté) ;
  * découverte puis confirmation sur des jours DIFFÉRENTS (ordre chronologique), bornes par grappes marché × jour ;
  * la découverte est corrigée pour TOUTES les hypothèses déjà mesurées par le banc (Bonferroni) : plus le banc cherche,
    plus la barre monte ;
  * une hypothèse qui passe les deux est GELÉE et jugée seule sur les jours d'après le gel : c'est la seule preuve. Rien
    n'est jamais activé : le banc est de la recherche.
LIMITE ÉCRITE : le funding des contrats n'est pas compté (tenues de 15 min à 4 h : quelques pb au plus).
"""
from __future__ import annotations

import math
import random
import statistics
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

UNIVERS = ("crypto", "frais_reduits")
DECLENCHEURS: dict[str, tuple[float, ...]] = {
    "mouvement": (10.0, 25.0, 50.0),            # pb de mouvement du milieu sur la fenêtre
    "desequilibre": (0.3, 0.5, 0.7),            # (achats − ventes) / (achats + ventes) des agresseurs sur la fenêtre
    "pic_volume": (3.0, 5.0, 10.0),             # volume de la fenêtre / volume normal du jour d'avant
    "grosse_transaction": (5.0, 10.0, 20.0),    # plus grosse transaction de la fenêtre / normale du jour d'avant
    # 4/12/2026 — familles LENTES (Florent : « fais tout le nécessaire ») : là où le labo a trouvé son seul positif, le
    # funding. Mesurés seulement sur les cryptos (le coffre n'a le funding minute par minute que pour elles, depuis le 7/11).
    "funding": (20.0, 50.0, 100.0),             # funding prévu, en % par an (|taux horaire| × 24 × 365 × 100)
    "prime": (10.0, 25.0, 50.0),                # écart prix du contrat / prix de référence (oracle), en pb
}
FENETRES = (5, 30)
SENS = ("suivre", "contrer")
DUREES = (15, 60, 240, 1440, 4320)
#: Déclencheurs et tenues qui exigent le funding mesuré : cryptos seulement.
DECLENCHEURS_CRYPTO = frozenset({"funding", "prime"})
DUREE_LENTE_MIN = 1440
#: Le taux appliqué à une heure est le dernier funding prévu connu avant elle, s'il a au plus 2 heures.
FRAICHEUR_FUNDING_MIN = 120
FILTRES = ("aucun", "ecart_serre", "tendance_du_jour_avec", "tendance_du_jour_contre", "volume_eleve")
JOUR_MIN = 1440
ECART_SERRE_PB = 3.0
FRAICHEUR_MIN = 2                 # une cotation de référence a au plus 2 minutes
SORTIE_TOLEREE_MIN = 5            # sortie : la première cotation dans les 5 minutes qui suivent l'heure prévue
#: L'ordre « systématique » de la grammaire, fixé une fois pour toutes (il ne dépend d'aucun résultat).
GRAINE_DE_LA_SUITE = 20261204
RISQUE_FAMILLE = 0.05


@dataclass(frozen=True)
class Hypothese:
    univers: str
    declencheur: str
    seuil: float
    fenetre_min: int
    sens: str
    duree_min: int
    filtre: str

    @property
    def ident(self) -> str:
        return f"{self.univers}|{self.declencheur}|{self.seuil:g}|{self.fenetre_min}|{self.sens}|{self.duree_min}|{self.filtre}"

    def en_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def depuis(cls, d: Mapping[str, Any]) -> Hypothese | None:
        """Une hypothèse de la grammaire, ou ``None`` si un seul champ en sort (ce que l'IA propose est filtré ici)."""
        try:
            h = cls(str(d["univers"]), str(d["declencheur"]), float(d["seuil"]), int(d["fenetre_min"]), str(d["sens"]),
                    int(d["duree_min"]), str(d.get("filtre") or "aucun"))
        except (KeyError, TypeError, ValueError):
            return None
        ok = (h.univers in UNIVERS and h.declencheur in DECLENCHEURS and h.seuil in DECLENCHEURS[h.declencheur]
              and h.fenetre_min in FENETRES and h.sens in SENS and h.duree_min in DUREES and h.filtre in FILTRES
              and (h.univers == "crypto" or (h.declencheur not in DECLENCHEURS_CRYPTO and h.duree_min < DUREE_LENTE_MIN)))
        return h if ok else None

    def en_clair(self) -> str:
        quoi = {"crypto": "Cryptos (frais 4,5 pb par passage)",
                "frais_reduits": "Actions, indices et matières premières (frais réduits)"}[self.univers]
        L, s = self.fenetre_min, self.seuil
        quand = {"mouvement": f"le prix a bougé d'au moins {s:g} pb en {L} min",
                 "desequilibre": f"le déséquilibre acheteurs/vendeurs pressés atteint {s:g} sur {L} min (volume au moins normal)",
                 "pic_volume": f"le volume des {L} dernières minutes vaut au moins {s:g} fois la normale du jour d'avant",
                 "grosse_transaction": f"une transaction {s:g} fois plus grosse que la normale du jour d'avant passe dans "
                                       f"les {L} dernières minutes",
                 "funding": f"le funding prévu dépasse {s:g} % par an (dans un sens ou dans l'autre)",
                 "prime": f"le prix du contrat s'écarte d'au moins {s:g} pb du prix de référence"}[self.declencheur]
        sens = "dans le sens du signal" if self.sens == "suivre" else "contre le signal"
        filtre = {"aucun": "", "ecart_serre": f" ; seulement si l'écart acheteur-vendeur vaut au plus {ECART_SERRE_PB:g} pb",
                  "tendance_du_jour_avec": " ; seulement si le prix va dans le même sens sur 24 h",
                  "tendance_du_jour_contre": " ; seulement si le prix va dans l'autre sens sur 24 h",
                  "volume_eleve": " ; seulement si le volume de la dernière heure vaut au moins 2 fois la normale"}[self.filtre]
        duree = {1440: "1 jour", 4320: "3 jours"}.get(self.duree_min, f"{self.duree_min} min")
        funding = " (funding compté)" if self.duree_min >= DUREE_LENTE_MIN else ""
        return f"{quoi} : quand {quand}, entrer {sens} à la minute suivante (prix d'en face), sortir {duree} après{funding}{filtre}."


def toutes_les_hypotheses() -> list[Hypothese]:
    produit = (Hypothese(u, d, s, L, sens, H, f) for u in UNIVERS for d, seuils in DECLENCHEURS.items() for s in seuils
               for L in FENETRES for sens in SENS for H in DUREES for f in FILTRES)
    return [h for h in produit if Hypothese.depuis(h.en_dict()) is not None]


def concerne(h: Hypothese, coin: str) -> bool:
    return (":" in coin) == (h.univers == "frais_reduits")


def jour_de(minute: int) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(int(minute) * 60))


# ====================================================================================== les données d'un marché
@dataclass
class Serie:
    """Un marché sur une grille de minutes CONTIGUË : cotation de fin de minute (NaN sans barre), flux des agresseurs."""
    coin: str
    debut: int
    bid: np.ndarray
    ask: np.ndarray
    achat: np.ndarray
    vente: np.ndarray
    gros: np.ndarray
    funding: np.ndarray | None = None      # taux horaire prévu (NaN : inconnu) — 4/12/2026
    prime: np.ndarray | None = None        # écart contrat / oracle en pb (NaN : inconnu)

    @classmethod
    def depuis(cls, coin: str, q_minutes: Sequence[int], bid: Sequence[float], ask: Sequence[float], f_minutes: Sequence[int],
               achat: Sequence[float], vente: Sequence[float], gros: Sequence[float], *, a_minutes: Sequence[int] | None = None,
               funding: Sequence[float] | None = None, prime: Sequence[float] | None = None) -> Serie:
        qm, fm = np.asarray(q_minutes, dtype=np.int64), np.asarray(f_minutes, dtype=np.int64)
        bornes = [x for x in (qm.min() if qm.size else None, fm.min() if fm.size else None) if x is not None]
        fins = [x for x in (qm.max() if qm.size else None, fm.max() if fm.size else None) if x is not None]
        debut, n = int(min(bornes)), int(max(fins)) - int(min(bornes)) + 1
        b, a = np.full(n, np.nan), np.full(n, np.nan)
        b[qm - debut], a[qm - debut] = np.asarray(bid, dtype=float), np.asarray(ask, dtype=float)
        mauvais = ~((b > 0) & (a > 0) & (a >= b))
        b[mauvais], a[mauvais] = np.nan, np.nan
        fa, fv, fg = np.zeros(n), np.zeros(n), np.zeros(n)
        fa[fm - debut], fv[fm - debut], fg[fm - debut] = (np.nan_to_num(np.asarray(x, dtype=float)) for x in (achat, vente, gros))
        grilles: list[np.ndarray | None] = [None, None]
        if a_minutes is not None:
            am = np.asarray(a_minutes, dtype=np.int64) - debut
            dedans = (am >= 0) & (am < n)
            for k, valeurs in enumerate((funding, prime)):
                if valeurs is not None:
                    grilles[k] = np.full(n, np.nan)
                    grilles[k][am[dedans]] = np.asarray(valeurs, dtype=float)[dedans]
        return cls(coin, debut, b, a, fa, fv, fg, grilles[0], grilles[1])


@dataclass(frozen=True)
class Trade:
    coin: str
    minute: int          # minute de la DÉCISION (fin de minute) ; l'entrée est à la fin de la minute suivante
    sens: int            # +1 achat, −1 vente
    net_pb: float


def _somme_glissante(cumul: np.ndarray, i: np.ndarray, debut_excl: np.ndarray) -> np.ndarray:
    """Somme sur (debut_excl, i] avec ``cumul`` = [0, cumsum...]."""
    return cumul[i + 1] - cumul[np.maximum(debut_excl + 1, 0)]


def _reference(valide: np.ndarray, valeur: np.ndarray, j: np.ndarray) -> np.ndarray:
    """La valeur de la dernière barre valide ≤ j, si elle a au plus ``FRAICHEUR_MIN`` minutes (sinon NaN)."""
    idx = np.maximum.accumulate(np.where(valide, np.arange(valide.size), -1))
    sortie = np.full(j.size, np.nan)
    ok = j >= 0
    k = np.where(ok, idx[np.clip(j, 0, None)], -1)
    ok &= (k >= 0) & (j - k <= FRAICHEUR_MIN)
    sortie[ok] = valeur[k[ok]]
    return sortie


def trades_de(h: Hypothese, s: Serie, *, frais_pb: float) -> list[Trade]:
    """Les trades qu'aurait faits l'hypothèse sur ce marché, une position à la fois, aux vrais prix d'en face."""
    n = s.bid.size
    if n <= JOUR_MIN + 2:
        return []
    L, H = h.fenetre_min, h.duree_min
    valide = ~np.isnan(s.bid)
    mid = (s.bid + s.ask) / 2.0
    i = np.arange(JOUR_MIN, n - 1)
    i = i[valide[i]]
    if not i.size:
        return []
    cA, cV, cG = (np.concatenate(([0.0], np.cumsum(x))) for x in (s.achat, s.vente, s.gros))
    A, V = _somme_glissante(cA, i, i - L), _somme_glissante(cV, i, i - L)
    vol = A + V
    base_vol = (_somme_glissante(cA, i - L, i - JOUR_MIN) + _somme_glissante(cV, i - L, i - JOUR_MIN)) * L / (JOUR_MIN - L)
    ref = _reference(valide, mid, i - L)
    ret = (mid[i] / ref - 1.0) * 1e4
    with np.errstate(invalid="ignore", divide="ignore"):
        if h.declencheur == "mouvement":
            cond, direction = np.abs(ret) >= h.seuil, np.sign(ret)
        elif h.declencheur == "desequilibre":
            imb = np.where(vol > 0, (A - V) / np.where(vol > 0, vol, 1.0), 0.0)
            cond, direction = (np.abs(imb) >= h.seuil) & (vol >= base_vol) & (vol > 0), np.sign(imb)
        elif h.declencheur == "pic_volume":
            cond, direction = (base_vol > 0) & (vol >= h.seuil * base_vol), np.sign(ret)
        elif h.declencheur in DECLENCHEURS_CRYPTO:
            serie = s.funding if h.declencheur == "funding" else s.prime
            if serie is None:
                return []
            valeur = np.nan_to_num(_reference(~np.isnan(serie), serie, i))
            mesure = valeur * 24 * 365 * 100 if h.declencheur == "funding" else valeur
            cond, direction = np.abs(mesure) >= h.seuil, np.sign(valeur)
        else:
            fenetres = np.lib.stride_tricks.sliding_window_view(np.concatenate((np.zeros(L - 1), s.gros)), L)
            gmax = fenetres[i]
            gmax = gmax.max(axis=1)
            base_g = _somme_glissante(cG, i - L, i - JOUR_MIN) / (JOUR_MIN - L)
            cond, direction = (base_g > 0) & (gmax >= h.seuil * base_g), np.sign(A - V)
        direction = np.nan_to_num(direction)
        trade = direction * (1 if h.sens == "suivre" else -1)
        if h.filtre == "ecart_serre":
            cond &= (s.ask[i] - s.bid[i]) / mid[i] * 1e4 <= ECART_SERRE_PB
        elif h.filtre in ("tendance_du_jour_avec", "tendance_du_jour_contre"):
            jour = np.sign(mid[i] / _reference(valide, mid, i - JOUR_MIN) - 1.0)
            cond &= jour == (trade if h.filtre == "tendance_du_jour_avec" else -trade)
        elif h.filtre == "volume_eleve":
            v60 = _somme_glissante(cA, i, i - 60) + _somme_glissante(cV, i, i - 60)
            b60 = (_somme_glissante(cA, i - 60, i - JOUR_MIN) + _somme_glissante(cV, i - 60, i - JOUR_MIN)) * 60 / (JOUR_MIN - 60)
            cond &= (b60 > 0) & (v60 >= 2.0 * b60)
    cond &= (trade != 0) & np.isfinite(trade)
    candidats, sens_des_candidats = i[cond], trade[cond].astype(int)
    lente = H >= DUREE_LENTE_MIN
    connu = (np.maximum.accumulate(np.where(~np.isnan(s.funding), np.arange(n), -1))
             if lente and s.funding is not None else None)
    sortie: list[Trade] = []
    libre_a, k = -1, 0
    while k < candidats.size:
        k = int(np.searchsorted(candidats, libre_a, side="left")) if candidats[k] < libre_a else k
        if k >= candidats.size:
            break
        t, sens = int(candidats[k]), int(sens_des_candidats[k])
        e = t + 1
        if not valide[e]:
            k += 1
            continue
        x = e + H
        while x < n and x <= e + H + SORTIE_TOLEREE_MIN and not valide[x]:
            x += 1
        if x >= n or x > e + H + SORTIE_TOLEREE_MIN:
            k += 1
            continue
        if sens > 0:
            net = (s.bid[x] / s.ask[e] - 1.0) * 1e4 - 2.0 * frais_pb
        else:
            net = (s.bid[e] - s.ask[x]) / s.bid[e] * 1e4 - 2.0 * frais_pb
        if lente:
            paye = _funding_paye(s, connu, e, x)
            if paye is None:                 # funding inconnu pendant la tenue : le trade n'est pas compté
                k += 1
                continue
            net -= sens * paye               # funding positif : l'acheteur paie, le vendeur reçoit
        sortie.append(Trade(s.coin, s.debut + t, sens, float(net)))
        libre_a, k = x, k + 1
    return sortie


def _funding_paye(s: Serie, connu: np.ndarray | None, e: int, x: int) -> float | None:
    """Funding payé par un ACHETEUR entre la fin de la minute ``e`` et la fin de la minute ``x`` (en pb) : à chaque heure
    pile franchie, le dernier taux prévu connu avant elle (au plus 2 h). ``None`` si un seul taux manque."""
    if s.funding is None or connu is None:
        return None
    total = 0.0
    premiere = ((s.debut + e) // 60 + 1) * 60
    for heure in range(premiere, s.debut + x + 1, 60):
        avant = heure - 1 - s.debut
        k = int(connu[avant]) if 0 <= avant < connu.size else -1
        if k < 0 or avant - k > FRAICHEUR_FUNDING_MIN:
            return None
        total += float(s.funding[k]) * 1e4
    return total


# ====================================================================================== la statistique
def _resume(trades: Sequence[Trade], z: float, nb_jours: int) -> dict[str, Any]:
    grappes: dict[tuple[str, str], list[float]] = {}
    for t in trades:
        grappes.setdefault((t.coin, jour_de(t.minute)), []).append(t.net_pb)
    moyennes = [statistics.fmean(v) for v in grappes.values()]
    sortie: dict[str, Any] = {"trades": len(trades), "grappes": len(moyennes), "jours": nb_jours,
                              "net_moyen_pb": round(statistics.fmean(t.net_pb for t in trades), 3) if trades else None,
                              "borne_basse_pb": None,
                              "trades_par_jour": round(len(trades) / nb_jours, 3) if nb_jours else None}
    if len(moyennes) >= 3:
        m = statistics.fmean(moyennes)
        sortie["borne_basse_pb"] = round(m - z * statistics.stdev(moyennes) / math.sqrt(len(moyennes)), 3)
    return sortie


def bilan(trades: Sequence[Trade], *, jours_decouverte: Sequence[str], jours_confirmation: Sequence[str],
          hypotheses_mesurees: int) -> dict[str, Any]:
    """Découverte (corrigée pour toutes les hypothèses déjà mesurées) puis confirmation sur d'autres jours."""
    jd, jc = set(jours_decouverte), set(jours_confirmation)
    z_dec = statistics.NormalDist().inv_cdf(1.0 - RISQUE_FAMILLE / max(1, int(hypotheses_mesurees)))
    dec = _resume([t for t in trades if jour_de(t.minute) in jd], z_dec, len(jd))
    conf = _resume([t for t in trades if jour_de(t.minute) in jc], statistics.NormalDist().inv_cdf(0.95), len(jc))
    if dec["trades"] < 30 or dec["grappes"] < 10:
        verdict = "TROP_PEU"
    elif (dec["borne_basse_pb"] or -1.0) <= 0 or (dec["net_moyen_pb"] or -1.0) <= 0:
        verdict = "RIEN"
    elif conf["trades"] < 20 or conf["grappes"] < 5:
        verdict = "TROP_PEU_EN_CONFIRMATION"
    elif (conf["borne_basse_pb"] or -1.0) <= 0 or (conf["net_moyen_pb"] or -1.0) <= 0:
        verdict = "ECHOUE_EN_CONFIRMATION"
    else:
        verdict = "RETENUE_POUR_L_AVANT"
    return {"decouverte": dec, "confirmation": conf, "verdict": verdict, "niveau_decouverte": round(1 - RISQUE_FAMILLE /
            max(1, int(hypotheses_mesurees)), 8), "hypotheses_mesurees": int(hypotheses_mesurees)}


def juger_en_avant(trades: Sequence[Trade], *, gel_jour: str, jours_min: int = 14, trades_min: int = 30,
                   jours_max: int = 60) -> dict[str, Any]:
    """Le seul juge qui prouve : les trades des jours APRÈS le gel, jamais regardés quand l'hypothèse a été retenue."""
    apres = [t for t in trades if jour_de(t.minute) > gel_jour]
    jours = len({jour_de(t.minute) for t in apres})
    r = _resume(apres, statistics.NormalDist().inv_cdf(0.95), jours)
    if r["trades"] < trades_min or jours < jours_min:
        verdict = "TROP_TOT"
    elif (r["borne_basse_pb"] or -1.0) > 0 and (r["net_moyen_pb"] or -1.0) > 0:
        verdict = "PROMETTEUSE_EN_AVANT"
    elif (r["net_moyen_pb"] or 0.0) <= 0:
        verdict = "REFUTEE_EN_AVANT"
    elif jours >= jours_max:
        verdict = "NON_PROUVEE_EN_AVANT"
    else:
        verdict = "EN_COURS"
    return {**r, "verdict": verdict, "gel_jour": gel_jour}


def dollars_par_jour(net_pb: float | None, *, trades_par_jour: float | None, duree_min: int, mise: float = 100.0) -> float | None:
    """Ordre de grandeur pour un compte de 100 $ : une position de ``mise`` à la fois, donc au plus 1 440 / (durée + 1)
    trades par jour quel que soit le nombre de signaux."""
    if net_pb is None or trades_par_jour is None:
        return None
    return round(float(net_pb) / 1e4 * mise * min(float(trades_par_jour), JOUR_MIN / (duree_min + 1)), 4)


# ====================================================================================== le choix de la suite
def voisins(h: Hypothese) -> list[Hypothese]:
    """Les hypothèses qui ne diffèrent de ``h`` que d'un réglage, au cran voisin."""
    def cran(valeurs: Sequence[Any], v: Any) -> list[Any]:
        k = list(valeurs).index(v)
        return [valeurs[j] for j in (k - 1, k + 1) if 0 <= j < len(valeurs)]

    d = h.en_dict()
    sortie = [{**d, "seuil": v} for v in cran(DECLENCHEURS[h.declencheur], h.seuil)]
    sortie += [{**d, "fenetre_min": v} for v in FENETRES if v != h.fenetre_min]
    sortie += [{**d, "duree_min": v} for v in cran(DUREES, h.duree_min)]
    sortie += [{**d, "sens": v} for v in SENS if v != h.sens]
    sortie += [{**d, "filtre": v} for v in FILTRES if v != h.filtre]
    sortie += [{**d, "univers": v} for v in UNIVERS if v != h.univers]
    sortie += [{**d, "declencheur": v, "seuil": DECLENCHEURS[v][1]} for v in DECLENCHEURS if v != h.declencheur]
    return [x for x in (Hypothese.depuis(v) for v in sortie) if x is not None]


def choisir(*, combien: int, deja: Iterable[str], propositions_ia: Iterable[Mapping[str, Any]],
            meilleures: Sequence[Hypothese], graine: int, univers_permis: Iterable[str] = UNIVERS,
            parts: Mapping[str, float] | None = None) -> list[dict[str, Any]]:
    """Le prochain lot : les propositions VALIDES et neuves de l'IA (la moitié au plus), les voisins des meilleures
    découvertes (un quart au plus), puis la suite systématique fixée d'avance. Jamais deux fois la même hypothèse ;
    jamais un univers sans assez de jours de données (``univers_permis``). ``parts`` (4/12/2026) : la part du lot de
    l'IA et des voisines, réglée sur ce que chacune a mérité ; le reste va à la suite systématique."""
    parts = {"ia": 0.5, "voisin": 0.25, **(parts or {})}
    quota_ia, quota_voisin = (max(1, round(combien * float(parts[s]))) for s in ("ia", "voisin"))
    permis = set(univers_permis)
    pris, sortie = {h.ident for h in toutes_les_hypotheses() if h.univers not in permis} | set(deja), []

    def prendre(h: Hypothese, source: str, pourquoi: str) -> None:
        pris.add(h.ident)
        sortie.append({"hypothese": h, "source": source, "pourquoi": pourquoi})

    for p in propositions_ia:
        h = Hypothese.depuis(p)
        if h is not None and h.ident not in pris and len(sortie) < min(quota_ia, combien):
            prendre(h, "ia", str(p.get("pourquoi") or "")[:300])
    hasard = random.Random(graine)
    quota = len(sortie) + quota_voisin
    for m in meilleures:
        proches = sorted(voisins(m), key=lambda x: x.ident)
        hasard.shuffle(proches)
        for h in proches:
            if len(sortie) >= min(quota, combien):
                break
            if h.ident not in pris:
                prendre(h, "voisin", f"voisin de {m.ident}")
    suite = toutes_les_hypotheses()
    random.Random(GRAINE_DE_LA_SUITE).shuffle(suite)
    for h in suite:
        if len(sortie) >= combien:
            break
        if h.ident not in pris:
            prendre(h, "suite", "ordre systématique fixé d'avance")
    return sortie


def ce_que_le_banc_a_appris(mesures: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Pour chaque réglage, le net médian par trade en DÉCOUVERTE des hypothèses qui l'ont (les seules données que le
    choix de la suite a le droit de voir). Un réglage vu moins de 5 fois n'est pas dit."""
    groupes: dict[tuple[str, str], list[float]] = {}
    for m in mesures:
        h, net = m.get("hypothese") or {}, ((m.get("bilan") or {}).get("decouverte") or {}).get("net_moyen_pb")
        if net is None:
            continue
        for cle in ("univers", "declencheur", "fenetre_min", "sens", "duree_min", "filtre"):
            groupes.setdefault((cle, str(h.get(cle))), []).append(float(net))
    return sorted(({"reglage": cle, "valeur": valeur, "hypotheses": len(v), "net_median_pb": round(statistics.median(v), 2)}
                   for (cle, valeur), v in groupes.items() if len(v) >= 5), key=lambda x: (x["reglage"], -x["net_median_pb"]))
