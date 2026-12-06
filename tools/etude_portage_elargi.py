r"""ETUDE : portage couvert ELARGI sur Hyperliquid (1/12/2026). PAPER, lecture seule, SOURCE EXTERNE.

Idee (neuve le 1/12) : le portage couvert du compte PAPER tient deux cryptos fixes (HYPE, ZEC). Or Hyperliquid cote au
comptant bien plus de jetons qui suivent un contrat (cryptos UBTC/UETH/USOL..., actions tokenisees EQNVDA/EQMU..., or),
et le funding paye par les acheteurs dure (mesure du 1/12 : 6 a 25 % par an sur la bourse ``xyz``, 13 a 29 % sur ``io``).
Regle testee : chaque jour a 00 h UTC, parmi les paires (comptant achete + contrat vendu) eligibles, tenir les
``places`` paires au funding moyen recent le plus eleve ; sortir quand il ne paie plus.

Donnees : CryptoHFTData (EXTERNE, jamais SAFE), une ligne par (symbole, heure) : dernier prix de l'heure, dernier
funding (contrats). Cache par jour (reprise), priorite basse, garde memoire.

PREUVE HORS ECHANTILLON (1/12 au soir) : la regle choisie, son univers et ses couts sont ECRITS UNE FOIS
(``PORTAGE_ELARGI_GEL.json``) ; les jours pas encore extraits forment une fenetre JAMAIS REGARDEE qui ne sert qu'a la juger
(depart a plat, entree et sortie payees, couts mesures puis doubles) ; le premier jugement est consigne une seule fois.

DEUX TESTS, du plus rigoureux au plus exploratoire :
  1. PRINCIPAL (aucun reglage essaye) : la REGLE GELEE DU LABO (``portage_couvert_suivi.py`` : 3 meilleurs fundings sur
     30 jours s'ils sont positifs, parts egales, revue hebdomadaire) appliquee a l'univers du labo (5 cryptos) puis a
     l'univers elargi ; couts d'un passage = frais + demi-ecart MESURE dans les carnets du 1/12 pour chaque paire ;
     verdict sur l'ecart apparie par semaine (t >= 3, encore positif a couts doubles et sur le dernier tiers).
  2. SECONDAIRE : la grille ci-dessous (9 reglages, choisis sur la premiere moitie), memes couts mesures.

REGLES DE LA GRILLE SECONDAIRE (fixees AVANT de regarder la validation et le test) :
  * une paire est ELIGIBLE le jour J si, sur les ``L`` jours precedents, ses deux jambes ont au moins 20 heures par
    jour et si le rapport de prix comptant/contrat est reste stable (ecart-type < 30 bps) : rien du futur ;
  * signal = funding moyen des ``L`` jours precedents (annualise) ; entree si signal > ``seuil`` ; une paire tenue est
    gardee tant que son signal reste > ``seuil`` / 2 et qu'elle reste eligible ; ``places`` paires au plus ;
  * resultat d'une paire tenue, par heure et par unite de notionnel : funding recu (contrat vendu) + rendement du
    comptant - rendement du contrat ; a l'entree et a la sortie : couts des DEUX jambes ;
  * couts par passage et par jambe (frais + demi-ecart) : comptant 15 bps, contrat 8 bps, contrat HIP-3 15 bps (frais
    doubles) ; on rapporte aussi x1,5 et x2 ;
  * capital : chaque place immobilise 2 unites (1 de comptant + 1 de marge, sans levier : pas de liquidation avant un
    doublement du prix) ; rendement = resultat / capital total (``places`` x 2 unites) ; une place vide rapporte 0 ;
  * decoupage CHRONOLOGIQUE 50 % apprentissage (choix de L et du seuil) / 25 % validation / 25 % TEST touche une fois ;
  * reference : tenir en permanence les deux paires du compte PAPER actuel (HYPE, ZEC), memes couts.
Limites declarees : pas de carnet du comptant (ecart suppose, a verifier avec les carnets) ; la liste des paires
candidates vient de journees de recensement (une paire morte entre deux recensements peut manquer).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))
from hl_observer.strategies.active_scope import strategy_can_materialize  # noqa: E402
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import cryptohftdata_compacteur as M  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "portage_elargi"
LONGUEURS = (3, 7, 14)
SEUILS_PCT_AN = (8.0, 12.0, 20.0)
PLACES = 4                                   # 100 USDC : 4 paires de 10 + 10, 20 de reserve (ordres >= 10 $)
COUT_COMPTANT, COUT_CONTRAT, COUT_HIP3 = 0.0015, 0.0008, 0.0015
AN = 24 * 365
#: reference = les DEUX paires exactes du compte PAPER V2 (HYPE @107 et ZEC @272, comptant cote en USDC). 1/12 au soir :
#: l'ancienne selection par nom de contrat (« HYPE », « ZEC ») ramassait aussi HYPE cote en USDT0 et en USDE et KHYPE
#: (un autre jeton) : 5 paires rapportees au capital de 4 places, donc une reference gonflee de 25 %.
REFERENCE_PAIRES = ("@107|HYPE", "@272|ZEC")


def paires_de_reference(disponibles) -> tuple[str, ...]:
    """Les paires du compte PAPER presentes dans ``disponibles``, dans l'ordre declare ; jamais une paire voisine."""
    return tuple(n for n in REFERENCE_PAIRES if n in disponibles)


def _memoire_ok(minimum_go: float = 4.0) -> None:
    try:
        import psutil
        while psutil.virtual_memory().available / 1e9 < minimum_go:
            time.sleep(15)
    except ImportError:
        pass


def extraire_jour(root: Path, marche: str, jour: str, symboles: list[str]) -> pd.DataFrame:
    colonnes = ["symbol", "event_time", "mark_price"] + (["funding_rate"] if marche.endswith("futures") else [])
    t = M.charger(root, marche, "mark_price", debut=jour, fin=jour, symboles=symboles, colonnes=colonnes)
    if t is None or t.num_rows == 0:
        return pd.DataFrame(columns=["symbol", "heure", "prix", "funding", "n"])
    d = t.to_pandas()
    d["heure"] = M.en_millisecondes(d["event_time"].to_numpy()) // 3_600_000
    d["prix"] = pd.to_numeric(d["mark_price"], errors="coerce")
    d["funding"] = pd.to_numeric(d["funding_rate"], errors="coerce") if "funding_rate" in d else np.nan
    d = d.sort_values(["symbol", "event_time"])
    g = d.groupby(["symbol", "heure"], sort=True)
    return pd.DataFrame({"prix": g["prix"].last(), "funding": g["funding"].last(), "n": g.size()}).reset_index()


#: jours absents du cache lors du dernier appel en mode « cache seulement », par nom de cache (dit dans le resultat)
JOURS_MANQUANTS: dict[str, list[str]] = {}


def extraire(root: Path, marche: str, symboles: list[str], nom: str, *, cache_seulement: bool = False) -> pd.DataFrame:
    """Une ligne par (symbole, heure) pour ``symboles`` ; cache par jour sous ``horaire_<nom>/`` (reprise).

    ``cache_seulement`` (1/12, apres un arret pour memoire) : n'extrait RIEN, relit seulement les jours deja en cache
    (quelques Mo) et note les jours manquants dans ``JOURS_MANQUANTS`` : le resultat est alors PARTIEL et le dit."""
    cache = root / SORTIE / f"horaire_{nom}"
    cache.mkdir(parents=True, exist_ok=True)
    if not cache_seulement:
        (cache / "SYMBOLES.json").write_text(json.dumps(sorted(symboles)), encoding="utf-8")
    jours = M.jours_disponibles(root, marche, "mark_price")
    JOURS_MANQUANTS[nom] = []
    blocs = []
    for i, jour in enumerate(jours, start=1):
        f = cache / f"{jour}.parquet"
        if not f.is_file():
            if cache_seulement:
                JOURS_MANQUANTS[nom].append(jour)
                continue
            _memoire_ok()
            d = extraire_jour(root, marche, jour, symboles)
            tmp = f.with_suffix(".tmp")
            d.to_parquet(tmp, index=False)
            tmp.replace(f)
            print(f"   {nom} {i}/{len(jours)} {jour} : {len(d)} lignes", flush=True)
        d = pd.read_parquet(f)
        if len(d):
            blocs.append(d)
    return pd.concat(blocs, ignore_index=True) if blocs else pd.DataFrame(columns=["symbol", "heure", "prix", "funding", "n"])


def panneau(h: pd.DataFrame, colonne: str) -> pd.DataFrame:
    """Heures x symboles (dernier ``colonne`` de l'heure)."""
    return h.pivot_table(index="heure", columns="symbol", values=colonne, aggfunc="last").sort_index()


def journal_paire(prix_c: pd.Series, prix_p: pd.Series, funding_p: pd.Series) -> pd.DataFrame:
    """Par jour UTC pour UNE paire : heures communes, funding recu (somme), rendement de la couverture (comptant moins
    contrat, sur les heures communes consecutives), rapport de prix moyen et son ecart-type."""
    d = pd.DataFrame({"c": prix_c, "p": prix_p, "f": funding_p}).dropna(subset=["c", "p"])
    d = d[(d["c"] > 0) & (d["p"] > 0)]
    if d.empty:
        return pd.DataFrame()
    d["f"] = d["f"].fillna(0.0)
    d["rapport"] = d["c"] / d["p"]
    d["jour"] = d.index // 24
    g = d.groupby("jour")
    j = g.agg(heures=("c", "size"), funding=("f", "sum"), rapport=("rapport", "mean"), rapport_sd=("rapport", "std"))
    # 1/12/2026 : la 1re version sommait les ecarts de rendement HORAIRES. Un prix fictif d'une heure (jeton pas encore
    # ouvert : SPYX a 1,00 puis 428,50 puis 30 avant de coter 776) y devenait un « gain » de 45 000 %. Le resultat de la
    # couverture est la variation du LOG du rapport comptant/contrat entre deux fins de journee (mediane des 3 dernieres
    # heures) : exacte pour une position tenue, et un prix aberrant en cours de journee ne compte plus.
    j["rapport_fin"] = g["rapport"].apply(lambda s: float(s.iloc[-3:].median()))
    j["couverture"] = np.log(j["rapport_fin"]).diff().fillna(0.0)
    return j


def simuler(journaux: dict[str, pd.DataFrame], couts: dict[str, float], longueur: int, seuil_pct_an: float,
            places: int = PLACES, facteur_cout: float = 1.0, fixes: tuple[str, ...] | None = None) -> pd.DataFrame:
    """Rendement journalier du capital (``places`` x 2 unites) et nombre de paires tenues. Decision a 00 h du jour J
    avec les ``longueur`` jours PRECEDENTS seulement. ``fixes`` : tenir ces paires des qu'elles existent (reference)."""
    jours = sorted(set().union(*[set(j.index) for j in journaux.values()])) if journaux else []
    seuil = seuil_pct_an / 100 / 365                                   # funding par jour
    tenues: set[str] = set()
    lignes = []
    for jour in jours:
        signaux = {}
        for nom, j in journaux.items():
            passe = j[(j.index >= jour - longueur) & (j.index < jour)]
            if len(passe) < longueur or (passe["heures"] < 20).any() or jour not in j.index:
                continue
            if not (passe["rapport_sd"].fillna(1.0) < 0.003).all() or abs(passe["rapport"].mean() - 1) > 0.03:
                continue
            signaux[nom] = float(passe["funding"].mean())
        if fixes is not None:
            cible = {n for n in fixes if n in journaux and jour in journaux[n].index}
        else:
            cible = {n for n in tenues if signaux.get(n, -1.0) > seuil / 2}
            for n in sorted(signaux, key=signaux.get, reverse=True):
                if len(cible) >= places:
                    break
                if n not in cible and signaux[n] > seuil:
                    cible.add(n)
        resultat = 0.0
        for n in cible | tenues:
            c = couts[n] * facteur_cout
            if n in cible:
                r = journaux[n].loc[jour]
                resultat += float(r["funding"] + r["couverture"])
                if n not in tenues:
                    resultat -= c                                      # entree : les deux jambes
            else:
                resultat -= c                                          # sortie : les deux jambes
        tenues = cible
        lignes.append({"jour": jour, "rendement": resultat / (places * 2), "tenues": len(tenues),
                       "paires": "+".join(sorted(tenues))})
    return pd.DataFrame(lignes).set_index("jour") if lignes else pd.DataFrame(columns=["rendement", "tenues", "paires"])


def t_newey_west(x: pd.Series, lags: int = 5) -> float:
    x = x.dropna().to_numpy()
    n = len(x)
    if n < 10:
        return float("nan")
    e = x - x.mean()
    var = (e @ e) / n
    for k in range(1, min(lags, n - 1) + 1):
        var += 2 * (1 - k / (lags + 1)) * (e[k:] @ e[:-k]) / n
    return float(x.mean() / math.sqrt(var / n)) if var > 0 else float("nan")


def resumer(s: pd.DataFrame) -> dict:
    r = s["rendement"]
    if r.empty:
        return {"jours": 0}
    cumul = r.cumsum()
    return {"jours": int(len(r)), "annualise_pct": round(100 * 365 * float(r.mean()), 2),
            "t_newey_west": round(t_newey_west(r), 2), "jours_gagnants_pct": round(100 * float((r > 0).mean()), 1),
            "pire_jour_pct": round(100 * float(r.min()), 3),
            "pire_baisse_cumulee_pct": round(100 * float((cumul - cumul.cummax()).min()), 3),
            "paires_tenues_moyenne": round(float(s["tenues"].mean()), 2)}


def etudier(journaux: dict[str, pd.DataFrame], couts: dict[str, float], reference: tuple[str, ...],
            temoins: dict[str, pd.DataFrame] | None = None) -> dict:
    jours = sorted(set().union(*[set(j.index) for j in journaux.values()]))
    c1, c2 = jours[len(jours) // 2], jours[3 * len(jours) // 4]
    coupe = {"apprentissage": lambda s: s[s.index < c1], "validation": lambda s: s[(s.index >= c1) & (s.index < c2)],
             "TEST": lambda s: s[s.index >= c2]}
    sortie = {"paires": len(journaux), "jours": len(jours), "coupures_jour_utc": [int(c1), int(c2)], "reglages": []}
    meilleur = None
    for longueur in LONGUEURS:
        for seuil in SEUILS_PCT_AN:
            app = coupe["apprentissage"](simuler(journaux, couts, longueur, seuil))
            ligne = {"L": longueur, "seuil_pct_an": seuil, **resumer(app)}
            sortie["reglages"].append(ligne)
            if meilleur is None or ligne["annualise_pct"] > meilleur[0]:
                meilleur = (ligne["annualise_pct"], longueur, seuil)
    _a, longueur, seuil = meilleur
    sortie["choisi_sur_apprentissage"] = {"L": longueur, "seuil_pct_an": seuil, "reglages_essayes": len(sortie["reglages"])}
    series = {}
    for facteur in (1.0, 1.5, 2.0):
        series[facteur] = simuler(journaux, couts, longueur, seuil, facteur_cout=facteur)
        sortie[f"regle_couts_x{facteur}"] = {nom: resumer(f(series[facteur])) for nom, f in coupe.items()}
    presentes = [n for n in reference if n in journaux]
    # la reference est rapportee au capital de SES paires (2 unites chacune), pas a celui des places de la regle
    ref = simuler(journaux, couts, 1, 0.0, places=max(len(presentes), 1), fixes=tuple(presentes))
    sortie["reference_compte_paper"] = {"paires": presentes, **{nom: resumer(f(ref)) for nom, f in coupe.items()}}
    # ecart apparie jour par jour, a capital engage egal : c'est lui qui dit si la regle fait MIEUX que la reference
    ecart = (series[1.0]["rendement"] - ref["rendement"]).dropna()
    sortie["regle_moins_reference"] = {
        nom: {"jours": int(len(f(ecart))),
              "ecart_annualise_pct": round(100 * 365 * float(f(ecart).mean()), 2) if len(f(ecart)) else None,
              "t_newey_west": round(t_newey_west(f(ecart)), 2)} for nom, f in coupe.items()}
    if temoins:
        sortie["temoins"] = {nom_t: {nom: resumer(f(s)) for nom, f in coupe.items()} for nom_t, s in temoins.items()}
    test, val = sortie["regle_couts_x1.0"]["TEST"], sortie["regle_couts_x1.0"]["validation"]
    positif = (test.get("t_newey_west", 0) >= 3 and val.get("annualise_pct", -1) > 0
               and sortie["regle_couts_x2.0"]["TEST"].get("annualise_pct", -1) > 0)
    e = sortie["regle_moins_reference"]["TEST"]
    # 1/12 au soir, durci AVANT de relire le resultat corrige : « mieux » = ecart apparie positif ET t >= 2 (un ecart
    # de 0,1 point par an n'est pas un avantage) ; une regle positive mais pas meilleure est dite telle quelle.
    mieux = (e.get("ecart_annualise_pct") or -1) > 0 and (e.get("t_newey_west") or 0) >= 2
    sortie["verdict"] = ("PROMETTEUR_A_CONFIRMER" if positif and mieux
                         else "POSITIF_HORS_ECHANTILLON_PAS_MIEUX_QUE_LA_REFERENCE" if positif else "PAS_D_AVANTAGE_PROUVE")
    return sortie


# --------------------------------------------------------------------------- TEST PRINCIPAL : la regle gelee du labo
#
# 1/12/2026 (apres lecture de ``portage_couvert_suivi.py`` et de PORTAGE_ROTATION.json) : le labo a DEJA une regle gelee
# pour le portage -- « les 3 coins dont le funding des 30 derniers jours est le plus haut, s'il est positif, parts
# egales », sur les 5 cryptos a paire au comptant liquide (>= 1 M USD par jour). Le test honnete n'essaie donc AUCUN
# reglage : MEME regle, revue chaque semaine, sur (A) l'univers du labo et (B) l'univers elargi. Seuls changent
# l'univers et les couts, mesures par paire (carnets reels du 1/12, ``ECARTS_MESURES_2026-12-01.json``).

ECARTS = SORTIE / "ECARTS_MESURES_2026-12-01.json"
K_GELE, FENETRE_GELEE, PAS_GELE = 3, 30, 7
FRAIS_COMPTANT, FRAIS_CONTRAT, FRAIS_HIP3 = 0.0007, 0.00045, 0.0009       # frais d'un passage (preneur) ; HIP-3 : doubles
DEMI_ECART_DEFAUT_COMPTANT, DEMI_ECART_DEFAUT_CONTRAT = 0.0030, 0.0010    # paire sans carnet le 1/12 : hypothese prudente
ECART_MAX_BPS, PROFONDEUR_MIN_USD = 50.0, 100.0                           # ordre de 10 $ : ecart <= 50 bps, 100 $ a 50 bps
COUT_LABO_PAR_PASSAGE = 0.00135                                           # regle du labo : 27 bps aller-retour
#: les 5 paires EXACTES du gel du labo (PORTAGE_COUVERT_GEL.json, 29/11) : coin -> paire au comptant la plus traitee
PAIRES_LABO = ("@107|HYPE", "@142|BTC", "@151|ETH", "@156|SOL", "@272|ZEC")
#: ADMISSION (1/12, declaree avant de relire le resultat) : le labo exige >= 1 M USD de volume par jour au comptant, que
#: cette source ne donne pas. Equivalent causal : sur les 30 jours PRECEDENTS, le rapport comptant/contrat est reste
#: a moins de 3 % de 1 tous les jours lisibles, et son ecart-type dans la journee sous 30 bps au moins 9 jours sur 10.
#: Un jeton pas encore ouvert, fige ou decroche n'est donc jamais choisi.
ECART_RAPPORT_MAX, SD_RAPPORT_MAX, PART_JOURS_CALMES = 0.03, 0.003, 0.9


def admissible(j: pd.DataFrame, jour: int, fenetre: int = 30) -> bool:
    """La paire a-t-elle REELLEMENT suivi son contrat sur les ``fenetre`` jours precedents ? (rien du futur)"""
    if jour not in j.index:
        return False
    passe = j[(j.index >= jour - fenetre) & (j.index < jour)]
    valides = passe[passe["heures"] >= 20]
    if len(valides) < 25:
        return False
    proche = ((valides["rapport"] - 1).abs() <= ECART_RAPPORT_MAX).all()
    calme = (valides["rapport_sd"].fillna(1.0) <= SD_RAPPORT_MAX).mean() >= PART_JOURS_CALMES
    return bool(proche and calme)


def sous_jacent(contrat: str) -> str:
    """``xyz:NVDA`` et ``io:NVDA`` -> ``NVDA`` ; ``BTC`` et ``hyna:BTC`` -> ``BTC`` (une seule position par sous-jacent)."""
    return contrat.split(":", 1)[-1].upper()


def cout_mesure(comptant: str, contrat: str, ecarts: dict) -> tuple[float, bool]:
    """(cout d'un passage des DEUX jambes, negociable pour 10 $ ?) d'apres les carnets mesures ; a defaut : hypothese
    prudente et negociabilite inconnue (paire disparue : gardee, pour ne pas ne retenir que les survivantes)."""
    mc = {k.lower(): v for k, v in (ecarts.get("comptant") or {}).items()}.get(comptant.lower(), {})
    mp = {k.lower(): v for k, v in (ecarts.get("contrats") or {}).items()}.get(contrat.lower(), {})
    demi_c = mc["ecart_bps"] / 2e4 if "ecart_bps" in mc else DEMI_ECART_DEFAUT_COMPTANT
    demi_p = mp["ecart_bps"] / 2e4 if "ecart_bps" in mp else DEMI_ECART_DEFAUT_CONTRAT
    negociable = ("ecart_bps" not in mc) or (mc["ecart_bps"] <= ECART_MAX_BPS and mc.get("profondeur_50bps_usd", 0) >= PROFONDEUR_MIN_USD)
    frais_p = FRAIS_HIP3 if ":" in contrat else FRAIS_CONTRAT
    return FRAIS_COMPTANT + demi_c + frais_p + demi_p, negociable


def funding_30j(j: pd.DataFrame, jour: int, fenetre: int = FENETRE_GELEE) -> float | None:
    """Comme le labo : somme du funding des ``fenetre`` derniers jours COMPLETS (>= 20 heures), ramenee a ``fenetre``
    jours ; None s'il y en a moins de 25 lisibles ou si la paire n'existe pas le jour de la decision."""
    if jour not in j.index:
        return None
    passe = j[(j.index >= jour - fenetre) & (j.index < jour)]
    valides = passe[passe["heures"] >= 20]
    if len(valides) < 25:
        return None
    return float(valides["funding"].sum() * fenetre / len(valides))


def regle_gelee(journaux: dict[str, pd.DataFrame], couts: dict[str, float], k: int = K_GELE, pas: int = PAS_GELE) -> pd.DataFrame:
    """Rendement journalier du capital (``k`` places de 2 unites : comptant + marge sans levier). Tous les ``pas`` jours :
    les ``k`` paires au funding sur 30 jours le plus haut, s'il est positif, UNE par sous-jacent ; parts egales ; couts
    des deux jambes a chaque entree et a chaque sortie. Rien du futur n'entre dans une decision."""
    jours = sorted(set().union(*[set(j.index) for j in journaux.values()])) if journaux else []
    tenues: list[str] = []
    lignes = []
    for jour in jours:
        resultat, changements = 0.0, 0
        if (jour - jours[0]) % pas == 0:
            f30 = {n: (funding_30j(j, jour) if admissible(j, jour) else None) for n, j in journaux.items()}
            choisies: list[str] = []
            for n in sorted((n for n, f in f30.items() if f is not None and f > 0), key=lambda n: f30[n], reverse=True):
                if len(choisies) >= k:
                    break
                if sous_jacent(n.split("|")[1]) not in {sous_jacent(c.split("|")[1]) for c in choisies}:
                    choisies.append(n)
            for n in set(tenues) ^ set(choisies):
                resultat -= couts[n]                                   # entree ou sortie : les deux jambes
                changements += 1
            tenues = choisies
        for n in tenues:
            if jour in journaux[n].index:
                r = journaux[n].loc[jour]
                resultat += float(r["funding"] + r["couverture"])
        lignes.append({"jour": jour, "rendement": resultat / (k * 2), "tenues": len(tenues), "changements": changements,
                       "paires": "+".join(sorted(tenues))})
    return pd.DataFrame(lignes).set_index("jour") if lignes else pd.DataFrame(columns=["rendement", "tenues", "changements", "paires"])


def resumer_gele(s: pd.DataFrame) -> dict:
    """Unite statistique : la SEMAINE (les decisions sont hebdomadaires)."""
    if s.empty:
        return {"jours": 0}
    hebdo = s["rendement"].groupby((s.index - s.index[0]) // 7).sum()
    t = float(hebdo.mean() / (hebdo.std(ddof=1) / math.sqrt(len(hebdo)))) if len(hebdo) > 2 and hebdo.std(ddof=1) > 0 else float("nan")
    cumul = s["rendement"].cumsum()
    temps = {}
    for p in s["paires"]:
        for n in (p.split("+") if p else []):
            temps[n] = temps.get(n, 0) + 1
    return {"jours": int(len(s)), "semaines": int(len(hebdo)),
            "annualise_pct_du_capital": round(100 * 365 * float(s["rendement"].mean()), 2),
            "t_hebdomadaire": round(t, 2), "semaines_gagnantes_pct": round(100 * float((hebdo > 0).mean()), 1),
            "pire_semaine_pct": round(100 * float(hebdo.min()), 3),
            "pire_baisse_cumulee_pct": round(100 * float((cumul - cumul.cummax()).min()), 3),
            "places_occupees_moyenne": round(float(s["tenues"].mean()), 2),
            "changements_par_an": round(365 * float(s["changements"].sum()) / max(len(s), 1), 1),
            "jours_par_paire": dict(sorted(temps.items(), key=lambda kv: -kv[1])[:12])}


def comparer(a: pd.DataFrame, b: pd.DataFrame) -> dict:
    """B moins A, semaine par semaine, sur les jours communs (test apparie)."""
    commun = a.index.intersection(b.index)
    if len(commun) < 21:
        return {"semaines": 0}
    d = (b.loc[commun, "rendement"] - a.loc[commun, "rendement"])
    hebdo = d.groupby((commun - commun[0]) // 7).sum()
    t = float(hebdo.mean() / (hebdo.std(ddof=1) / math.sqrt(len(hebdo)))) if hebdo.std(ddof=1) > 0 else float("nan")
    return {"semaines": int(len(hebdo)), "ecart_annualise_pct_du_capital": round(100 * 365 * float(d.mean()), 2),
            "t_apparie_hebdomadaire": round(t, 2), "semaines_ou_B_fait_mieux_pct": round(100 * float((hebdo > 0).mean()), 1)}


def journaux_canoniques(pc: pd.DataFrame, pp: pd.DataFrame, fp: pd.DataFrame, paires: list[dict], ecarts: dict,
                        jours_min: int = 30) -> tuple[dict, dict, dict]:
    """(journaux, couts, negociable) par paire canonique ``<paire Hyperliquid>|<contrat>``. Un meme marche au comptant
    porte deux noms dans la source selon l'epoque (``@107`` puis ``HYPE_USDC``) : ses series sont raccordees."""
    nom_hl = {k.lower(): (v.get("paire") or k) for k, v in (ecarts.get("comptant") or {}).items()}
    bas_c = {c.lower(): c for c in pc.columns}
    bas_p = {c.lower(): c for c in pp.columns}
    series: dict[str, pd.Series] = {}
    origine: dict[str, str] = {}
    for sym_bas, col in bas_c.items():
        hl = nom_hl.get(sym_bas, col)
        series[hl] = pc[col] if hl not in series else series[hl].combine_first(pc[col])
        origine.setdefault(hl, col)
    journaux, couts, negociable = {}, {}, {}
    for p in paires:
        hl = nom_hl.get(p["comptant"].lower(), bas_c.get(p["comptant"].lower()))
        q = bas_p.get(p["contrat"].lower())
        if hl is None or q is None or hl not in series:
            continue
        nom = f"{hl}|{q}"
        if nom in journaux:
            continue
        j = journal_paire(series[hl], pp[q], fp[q])
        if len(j) >= jours_min:                       # 30 pour l'etude historique ; 1 pour la fenetre jamais regardee
            journaux[nom] = j
            couts[nom], negociable[nom] = cout_mesure(p["comptant"], p["contrat"], ecarts)
    return journaux, couts, negociable


def etudier_regle_gelee(journaux: dict, couts: dict, negociable: dict) -> dict:
    labo = {n: j for n, j in journaux.items() if n in PAIRES_LABO}
    elargi = {n: j for n, j in journaux.items() if negociable.get(n, False)}
    a = regle_gelee(labo, {n: COUT_LABO_PAR_PASSAGE for n in labo})
    a_mesure = regle_gelee(labo, couts)
    b = regle_gelee(elargi, couts)
    b_double = regle_gelee(elargi, {n: 2 * c for n, c in couts.items()})
    actifs = lambda s: s[s["tenues"].cumsum() > 0] if len(s) else s          # noqa: E731 -- a partir de la 1re position
    a, a_mesure, b, b_double = actifs(a), actifs(a_mesure), actifs(b), actifs(b_double)
    debut = max(a.index[0], b.index[0]) if len(a) and len(b) else None
    coupe = (lambda s: s[s.index >= debut]) if debut is not None else (lambda s: s)   # noqa: E731 -- meme periode pour A et B
    commun = coupe(a).index.intersection(coupe(b).index)
    fin_commune = commun[2 * len(commun) // 3:]
    dernier_tiers = lambda s: s[s.index.isin(fin_commune)]                              # noqa: E731
    sortie = {
        "regle": "regle gelee du labo : 3 meilleurs fundings sur 30 jours s'ils sont positifs, une paire par sous-jacent, "
                 "parts egales, revue tous les 7 jours ; capital = 2 x notionnel ; AUCUN reglage essaye ; admission : la "
                 "paire a suivi son contrat les 30 jours precedents (rapport a moins de 3 % de 1, calme 9 jours sur 10)",
        "univers": {"A_labo": sorted(labo), "B_elargi_paires": len(elargi), "ecartees_non_negociables": sorted(
            n for n in journaux if not negociable.get(n, False))},
        "A_univers_du_labo_cout_27bps": resumer_gele(coupe(a)),
        "A_univers_du_labo_couts_mesures": resumer_gele(coupe(a_mesure)),
        "B_univers_elargi_couts_mesures": resumer_gele(coupe(b)),
        "B_univers_elargi_couts_doubles": resumer_gele(coupe(b_double)),
        "B_moins_A": comparer(coupe(a), coupe(b)),
        "B_moins_A_couts_doubles": comparer(coupe(a), coupe(b_double)),
        "B_moins_A_dernier_tiers": comparer(dernier_tiers(coupe(a)), dernier_tiers(coupe(b))),
        "couts_par_passage_bps": {n: round(1e4 * c, 1) for n, c in sorted(couts.items()) if negociable.get(n, False)},
    }
    d = sortie["B_moins_A"]
    sortie["verdict"] = ("ELARGIR_EST_PROMETTEUR_A_SUIVRE_EN_PAPER" if d.get("t_apparie_hebdomadaire", 0) >= 3
                         and sortie["B_moins_A_couts_doubles"].get("ecart_annualise_pct_du_capital", -1) > 0
                         and sortie["B_moins_A_dernier_tiers"].get("ecart_annualise_pct_du_capital", -1) > 0
                         else "ELARGIR_N_APPORTE_PAS_D_AVANTAGE_PROUVE")
    return sortie


# --------------------------------------------------------------------------- GEL et fenetre JAMAIS REGARDEE
#
# 1/12/2026 au soir. L'extraction s'est arretee (memoire de la machine) avant les 42 derniers jours de contrats. Plutot
# que de les meler au reste, ils deviennent la preuve hors echantillon : la regle choisie aujourd'hui, son univers et ses
# couts sont ECRITS UNE FOIS, et la fenetre pas encore extraite ne servira qu'a la juger -- depart a plat, entree et
# sortie payees, sans rien rechoisir. C'est la seule maniere honnete de dire « valide hors echantillon ».

GEL = SORTIE / "PORTAGE_ELARGI_GEL.json"
VERDICT_FENETRE = SORTIE / "PORTAGE_ELARGI_VERDICT_FENETRE.json"
JOURS_MIN_FENETRE = 28
CRITERE_GEL = ("confirme si, sur la fenetre jamais regardee (depart a plat le premier jour, sortie complete payee le "
               "dernier), le net total est > 0 aux couts mesures ET aux couts doubles ; au moins 28 jours ; la regle, son "
               "univers et ses couts ne sont ni rechoisis ni reajustes")


def _date(jour: int) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(int(jour) * 86400))


def _empreinte_du_code() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def consigner_premier_verdict(root: Path, evaluation: dict) -> dict | None:
    """Le PREMIER jugement de la fenetre est ecrit une fois : un calcul ulterieur (plus de jours, code modifie) ne le
    remplace jamais. Rien n'est ecrit tant que la fenetre attend ses donnees."""
    chemin = root / VERDICT_FENETRE
    if chemin.is_file():
        return json.loads(chemin.read_text(encoding="utf-8"))
    if evaluation.get("etat") != "JUGE":
        return None
    contenu = {**evaluation, "consigne_a": time.time(), "note": "premier jugement ; ecrit une seule fois"}
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(contenu, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(chemin)
    return contenu


def jour_utc(date: str) -> int:
    """« 2026-10-19 » -> numero du jour UTC (jours depuis 1970), l'unite des journaux."""
    return int(pd.Timestamp(date, tz="UTC").value // 86_400_000_000_000)


def univers_negociable(paires: list[dict], ecarts: dict) -> dict[str, float]:
    """Paire canonique -> cout d'un passage, pour TOUTES les paires candidates dont le carnet mesure permet un ordre de
    10 $. Ne depend PAS de l'historique disponible : un jeton recent y figure, son admission se fera au fil des jours."""
    nom_hl = {k.lower(): (v.get("paire") or k) for k, v in (ecarts.get("comptant") or {}).items()}
    sortie: dict[str, float] = {}
    for p in paires:
        nom = f"{nom_hl.get(p['comptant'].lower(), p['comptant'])}|{p['contrat']}"
        cout, negociable = cout_mesure(p["comptant"], p["contrat"], ecarts)
        if negociable and nom not in sortie:
            sortie[nom] = cout
    return sortie


def geler(root: Path, *, regle: dict, univers: dict[str, float], reference: tuple[str, ...], premier_jour: int,
          maintenant: float | None = None) -> dict:
    """Ecrit UNE fois la regle, son univers, ses couts et la fenetre jamais regardee. Un gel existant est rendu tel
    quel : une deuxieme demande, meme differente, ne change rien."""
    chemin = root / GEL
    if chemin.is_file():
        return json.loads(chemin.read_text(encoding="utf-8"))
    contenu = {"schema": "hypersmart.portage_elargi_gel.v1", "regle": dict(regle),
               "univers": dict(sorted(univers.items())), "reference": list(reference),
               "fenetre_intouchee": {"premier_jour": int(premier_jour), "du": _date(premier_jour),
                                     "jours_minimum": JOURS_MIN_FENETRE},
               "critere": CRITERE_GEL, "note": "ecrit une seule fois ; jamais modifie",
               "code_sha256": _empreinte_du_code(),
               "source": "CryptoHFTData (EXTERNE, jamais SAFE)", "paper_read_only": True, "real_execution": False}
    contenu["empreinte"] = hashlib.sha256(json.dumps(contenu, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    contenu["gele_a"] = time.time() if maintenant is None else maintenant
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(contenu, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(chemin)
    return contenu


def evaluer_gel(gel: dict, journaux: dict[str, pd.DataFrame]) -> dict:
    """La regle GELEE sur la fenetre jamais regardee : depart A PLAT au premier jour (l'entree est payee), sortie
    complete payee le dernier jour. Tant que la fenetre n'a pas ses donnees, rien n'est calcule ni regarde."""
    fen = gel["fenetre_intouchee"]
    debut, minimum = int(fen["premier_jour"]), int(fen.get("jours_minimum", JOURS_MIN_FENETRE))
    regle, couts = gel["regle"], {n: float(c) for n, c in gel["univers"].items()}
    longueur, places = int(regle["L"]), int(regle["places"])
    univers = {n: j[j.index >= debut - longueur] for n, j in journaux.items() if n in couts}
    jours = sorted({int(d) for j in univers.values() for d in j.index if d >= debut})
    meme_code = gel.get("code_sha256") == _empreinte_du_code()          # faux : le code a change depuis le gel, a dire
    if len(jours) < minimum:
        return {"etat": "EN_ATTENTE", "jours": len(jours), "jours_minimum": minimum, "code_identique_au_gel": meme_code,
                "note": "la fenetre n'a pas encore ses donnees : rien n'a ete regarde"}

    def bilan(s: pd.DataFrame, capital: float, cout_de_sortie: float) -> dict:
        rendement = s["rendement"].copy()
        rendement.iloc[-1] -= cout_de_sortie / capital                    # sortie complete payee le dernier jour
        return {"net_total_pct": round(100 * float(rendement.sum()), 4),
                "annualise_pct": round(100 * 365 * float(rendement.mean()), 2),
                "jours_gagnants_pct": round(100 * float((rendement > 0).mean()), 1),
                "paires_tenues_moyenne": round(float(s["tenues"].mean()), 2)}

    def regle_a(facteur: float) -> dict:
        s = simuler(univers, couts, longueur, float(regle["seuil_pct_an"]), places=places, facteur_cout=facteur)
        s = s[s.index >= debut]
        encore_tenues = [n for n in s["paires"].iloc[-1].split("+") if n]
        return bilan(s, places * 2, sum(couts[n] * facteur for n in encore_tenues))

    sortie = {"etat": "JUGE", "jours": len(jours), "du": _date(jours[0]), "au": _date(jours[-1]),
              "code_identique_au_gel": meme_code,
              "regle": {"couts_mesures": regle_a(1.0), "couts_doubles": regle_a(2.0)}}
    ref = {n: journaux[n][journaux[n].index >= debut] for n in gel["reference"] if n in journaux}
    ref = {n: j for n, j in ref.items() if len(j)}
    if ref:
        couts_ref = {n: couts.get(n, COUT_LABO_PAR_PASSAGE) for n in ref}
        s = simuler(ref, couts_ref, 1, 0.0, places=len(ref), fixes=tuple(ref))
        sortie["reference"] = bilan(s, len(ref) * 2, sum(couts_ref.values()))
        sortie["regle_moins_reference_total_pct"] = round(
            sortie["regle"]["couts_mesures"]["net_total_pct"] - sortie["reference"]["net_total_pct"], 4)
    confirme = (sortie["regle"]["couts_mesures"]["net_total_pct"] > 0
                and sortie["regle"]["couts_doubles"]["net_total_pct"] > 0)
    sortie["verdict"] = "CONFIRME_SUR_FENETRE_JAMAIS_REGARDEE" if confirme else "NON_CONFIRME"
    return sortie


def panneaux(root: Path, paires: list[dict], *, cache_seulement: bool = False) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(prix au comptant, prix des contrats, funding des contrats) : heures x symboles, depuis le cache horaire."""
    hc = extraire(root, "hyperliquid_spot", sorted({p["comptant"] for p in paires}), "comptant", cache_seulement=cache_seulement)
    hp = extraire(root, "hyperliquid_futures", sorted({p["contrat"] for p in paires}), "contrats", cache_seulement=cache_seulement)
    return panneau(hc, "prix"), panneau(hp, "prix"), panneau(hp, "funding")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--paires", required=True, help="JSON : liste de {comptant, contrat} (recensement)")
    ap.add_argument("--cache-seulement", action="store_true",
                    help="n'extrait rien : analyse les jours deja en cache (leger) ; le resultat est PARTIEL et le dit")
    ap.add_argument("--memoire-min-go", type=float, default=3.0, help="refuse de demarrer sous ce seuil de memoire libre")
    a = ap.parse_args(argv)
    if not strategy_can_materialize("carry"):
        print("DISABLED_BY_SCOPE: carry", file=sys.stderr)
        return 3
    try:
        import psutil as _ps
        libre = _ps.virtual_memory().available / 1e9
        if libre < a.memoire_min_go:
            print(f"REPORTE : {libre:.1f} Go libres < {a.memoire_min_go} Go ; les collecteurs passent d'abord.", flush=True)
            return 0
    except ImportError:
        pass
    root = Path(a.root)
    try:
        import psutil
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:  # noqa: BLE001
        pass
    paires = json.loads(Path(a.paires).read_text(encoding="utf-8"))
    print(f"Portage couvert elargi : {len(paires)} paires candidates (SOURCE EXTERNE, PAPER).", flush=True)
    pc, pp, fp = panneaux(root, paires, cache_seulement=a.cache_seulement)
    ecarts = json.loads((root / ECARTS).read_text(encoding="utf-8")) if (root / ECARTS).is_file() else {}
    journaux, couts, negociable = journaux_canoniques(pc, pp, fp, paires, ecarts)
    if not journaux:
        r = {"verdict": "PAS_DE_DONNEES"}
    else:
        r = etudier_regle_gelee(journaux, couts, negociable)                       # TEST PRINCIPAL : aucun reglage
        negociables = {n: j for n, j in journaux.items() if negociable.get(n, False)}
        reference = paires_de_reference(negociables)
        labo = {n: negociables[n] for n in PAIRES_LABO if n in negociables}
        temoins = ({"regle_gelee_du_labo_cout_27bps": regle_gelee(labo, {n: COUT_LABO_PAR_PASSAGE for n in labo})}
                   if labo else None)
        # secondaire : la grille declaree avant le test (9 reglages, choisis sur la 1re moitie), memes couts mesures
        r["secondaire_grille_declaree"] = {k: v for k, v in etudier(negociables, couts, reference, temoins).items()
                                           if k != "reglages"}
    manquants = {nom: jours for nom, jours in JOURS_MANQUANTS.items() if jours}
    if journaux and ((root / GEL).is_file() or manquants.get("contrats")):
        # la regle choisie AUJOURD'HUI est figee ; les jours pas encore extraits deviennent la fenetre jamais regardee
        choisi = r["secondaire_grille_declaree"]["choisi_sur_apprentissage"]
        gel = geler(root, regle={"L": choisi["L"], "seuil_pct_an": choisi["seuil_pct_an"], "places": PLACES},
                    univers=univers_negociable(paires, ecarts), reference=paires_de_reference(journaux),
                    premier_jour=jour_utc(manquants["contrats"][0]) if manquants.get("contrats") else 0)
        r["gel"] = {"fichier": GEL.as_posix(), "empreinte": gel["empreinte"], "regle": gel["regle"],
                    "paires": len(gel["univers"]), "fenetre": gel["fenetre_intouchee"], "critere": gel["critere"]}
        # tous les journaux, meme courts : un jeton ouvert pendant la fenetre y entre des que la regle gelee l'admet
        r["fenetre_jamais_regardee"] = evaluer_gel(gel, journaux_canoniques(pc, pp, fp, paires, ecarts, jours_min=1)[0])
        premier = consigner_premier_verdict(root, r["fenetre_jamais_regardee"])
        if premier is not None:
            r["fenetre_premier_jugement"] = premier
    r.update(source="CryptoHFTData (EXTERNE) ; carnets mesures le 1/12/2026", genere_ms=int(time.time() * 1000),
             paires_candidates=len(paires), paper_read_only=True, real_execution=False,
             couverture="PARTIELLE" if manquants else "COMPLETE",
             jours_absents_du_cache={nom: {"nombre": len(j), "du": j[0], "au": j[-1]} for nom, j in manquants.items()})
    (root / SORTIE).mkdir(parents=True, exist_ok=True)
    nom_sortie = "RESULTAT_PARTIEL.json" if manquants else "RESULTAT.json"      # un partiel n'ecrase jamais un complet
    (root / SORTIE / nom_sortie).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in r.items() if k not in ("secondaire_grille_declaree", "couts_par_passage_bps")},
                     ensure_ascii=False, indent=1)[:6000], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
