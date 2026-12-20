"""Les plans de TOUS les seuils de taille en un seul passage sur le corpus (19/12/2026).

POURQUOI. ``copy_vault_labo_budget.choisir_la_taille`` demande le plan de plusieurs seuils de notionnel minimum (recherche
par moities). Chaque plan, ``entrees_de_phase_2(plan_seulement=True)``, relisait tout le corpus deux fois (metaordres,
puis carnets), et chaque relecture reverifiait l'empreinte de chaque tranche. Mesure du 19/12/2026 : 503 Gio lus en six
heures pour un corpus de ~78 Go, 43 minutes de calcul, aucun essai commence. Le disque, pas le calcul.

COMMENT, SANS RIEN CHANGER AU RESULTAT. Les deux passages de ``entrees_de_phase_2`` sont faits une fois pour tous les
seuils :
  1. les metaordres : chaque seuil garde ses compteurs, comme le ``_compter`` d'origine (memes filtres, memes cles, meme
     ordre d'insertion, doublons entre tranches comptes de la meme facon) ;
  2. les carnets : la lecture garde les coins utiles a AU MOINS un seuil, puis chaque carnet est presente, pour chaque
     seuil, au meme test de fenetre causale que ``charger_tranches_preparees`` ; s'il le passe, il va au relevé des
     connexions de CE seuil. Chaque relevé voit donc exactement la meme suite de carnets, dans le meme ordre, que dans
     l'ancien passage : son rang de lecture (qui departage deux connexions) est le meme.
Le plan rendu par seuil est {"leaders", "metaordres", "carnets"}, identique a l'ancien (tests/test_labo_plans_un_passage.py,
contre l'ancien chemin garde tel quel, seuil par seuil, avec et sans plafond de leaders).
"""
from __future__ import annotations

import bisect
from array import array
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from hl_observer.backtesting.copy_vault_fenetres_causales import _fenetre_apres_signal
from hl_observer.backtesting.copy_vault_labo_allegement import ReleveDesConnexions
from hl_observer.backtesting.copy_vault_labo_deux_phases import charger_tranches_preparees
from hl_observer.backtesting.copy_vault_raccords_l2 import raccord_demande
from hl_observer.backtesting.copy_vault_signal_alignment import MAX_BOOK_AGE_MS


def _passe_le_seuil(ordre: Mapping[str, Any], seuil: float | None) -> bool:
    """Le filtre ``_assez_gros`` de ``entrees_de_phase_2`` ; un seuil nul ou absent ne filtre rien (``if min_notionnel``)."""
    if not seuil:
        return True
    valeur = ordre.get("leader_notional_usd")
    try:
        return valeur is not None and float(valeur) >= float(seuil)
    except (TypeError, ValueError):
        return False


def plans_de_tous_les_seuils(
    corpus: str | Path,
    echelle: Sequence[float | None],
    *,
    max_leaders: int | None = None,
    dire: Any = None,
) -> dict[float | None, dict[str, int]]:
    """{seuil: plan} pour chaque seuil d'``echelle``, en deux lectures du corpus au total."""
    parler = dire if callable(dire) else (lambda _message: None)
    if raccord_demande():
        raise RuntimeError("PLAN_SANS_LECTURE_IMPOSSIBLE : il faut le comptage des leaders et le choix des "
                           "connexions avant la lecture (pas de raccord L2)")
    seuils = list(dict.fromkeys(echelle))
    if not seuils:
        return {}
    parler(f"Taille : un seul passage pour {len(seuils)} seuil(s) ({', '.join(str(s) for s in seuils)})")

    # 1. LES METAORDRES, une fois : les compteurs de chaque seuil.
    comptes: list[dict[str, int]] = [{} for _ in seuils]
    coins_par_leader: list[dict[str, set[str]]] = [{} for _ in seuils]
    instants_vus: list[dict[str, array]] = [{} for _ in seuils]

    def compter(ordre: Mapping[str, Any]) -> bool:
        if ordre.get("causal_forward_eligible") is not True:
            return False
        cle = str(ordre.get("vault") or "")
        coin = str(ordre.get("coin") or "")
        instant = int(ordre["signal_ts_ms"])
        for k, seuil in enumerate(seuils):
            if _passe_le_seuil(ordre, seuil):
                comptes[k][cle] = comptes[k].get(cle, 0) + 1
                coins_par_leader[k].setdefault(cle, set()).add(coin)
                liste = instants_vus[k].get(coin)
                if liste is None:
                    liste = instants_vus[k][coin] = array("q")
                liste.append(instant)
        return False        # jamais retenu : la memoire reste plate

    charger_tranches_preparees(Path(corpus), garder=compter, sans_carnets=True)

    leaders: list[set[str]] = []
    retenus: list[int] = []
    instants_utiles: list[dict[str, array]] = []
    for k in range(len(seuils)):
        compte = comptes[k]
        gardes = ({v for v, _ in sorted(compte.items(), key=lambda kv: -kv[1])[:int(max_leaders)]}
                  if max_leaders else set(compte))
        leaders.append(gardes)
        retenus.append(sum(compte[v] for v in gardes))
        coins_utiles = {c for v in gardes for c in coins_par_leader[k].get(v, ())}
        instants_utiles.append({c: array("q", sorted(instants_vus[k].get(c, ()))) for c in coins_utiles})
    for deja_lu in (comptes, coins_par_leader, instants_vus):
        deja_lu.clear()        # la memoire de la passe 1 est rendue avant la lecture des carnets

    # 2. LES CARNETS, une fois : chaque seuil revoit chaque carnet comme son propre passage l'aurait vu.
    releves = [ReleveDesConnexions() for _ in seuils]
    apres, fenetre = _fenetre_apres_signal(), MAX_BOOK_AGE_MS
    par_coin: dict[str, list[tuple[array, ReleveDesConnexions]]] = {}
    for k, instants_du_seuil in enumerate(instants_utiles):
        for coin, instants in instants_du_seuil.items():
            # Jamais vide : un coin utile vient d'un ordre compte, donc porte au moins un instant.
            par_coin.setdefault(coin, []).append((instants, releves[k]))

    def voir(coin: str, carnet: Mapping[str, Any]) -> bool:
        ts = carnet["ts_ms"]
        for instants, releve in par_coin.get(coin, ()):
            i = bisect.bisect_left(instants, ts - apres)
            if i < len(instants) and instants[i] - ts <= fenetre:
                releve.voir(coin, carnet)
        return False        # rien n'entre en memoire

    _, coins_lus, _ = charger_tranches_preparees(
        Path(corpus), coins_utiles=set(par_coin), voir_carnet=voir, sans_metaordres=True)

    plans: dict[float | None, dict[str, int]] = {}
    for k, seuil in enumerate(seuils):
        coins_du_seuil = [c for c in coins_lus if len(instants_utiles[k].get(c, ()))]
        _, audit = releves[k].choisir(coins_du_seuil)
        plans[seuil] = {"leaders": len(leaders[k]), "metaordres": retenus[k], "carnets": audit["carnets_gardes"]}
        parler(f"Taille : seuil {seuil} -> {plans[seuil]['carnets']} carnet(s), {retenus[k]} metaordre(s), "
               f"{len(leaders[k])} leader(s)")
    return plans
