"""Suite du registre des lois mesurées (5-6/12/2026) : `lois_mesurees.py` a atteint son plafond de lignes.

Les lois d'ici rejoignent `lois_mesurees.LOIS`, dans cet ordre, après les autres (même type `Loi`).
"""
from __future__ import annotations

from typing import Any


def lois_suite(Loi: Any, VERDICT_REFUTE: str) -> tuple[Any, ...]:  # noqa: N803 - noms du registre
    return (
        Loi(cle="actions_hors_seance_recollement",
            titre="Parier que le contrat d'une action « xyz: » se recolle (ou continue) à l'ouverture de Wall Street après "
                  "avoir bougé pendant la fermeture (nuit, week-end)",
            verdict=VERDICT_REFUTE,
            chiffre="pré-enregistré le 4/12/2026 à 21:56:35, mesuré UNE fois le 5/12/2026 à 18:38 ; 80 marchés « xyz: » "
                    "(actions et fonds), 1/04 → 4/12/2026, découverte jusqu'au 14/08, confirmation dès le 17/08 ; décision 30 min "
                    "avant l'ouverture, tenue 1, 2 ou 7 h, mouvement ≥ 0 ou ≥ 100 pb, sens contrer ou suivre, nuit ou week-end. "
                    "**0 case retenue sur 24** : en confirmation, de −73,4 à +56,8 pb par trade ; toutes les bornes basses de "
                    "découverte sont négatives (−30,6 à −156,8 pb) ; quelques centimes par jour au mieux, dans un sens ou "
                    "dans l'autre.",
            date="2026-12-05",
            condition_de_reouverture="une cotation de la référence pendant la fermeture (marché avant ouverture) ou un "
                                     "rabais de frais ; nouveau pré-enregistrement, jours jamais regardés",
            mots_cles=("hors séance", "actions xyz", "week-end", "nuit", "ouverture de Wall Street", "recollement"),
            ou_verifier="tools/actions_hors_seance.py (runtime/reports/copy_vault_quant_lab/actions_hors_seance/"
                        "ACTIONS_HORS_SEANCE_RESULTAT.json)"),

        Loi(cle="portage_prevision_du_funding_et_entree_qui_paie",
            titre="Améliorer le portage couvert en prévoyant mieux le funding (moyenne exponentielle, moyenne rétrécie vers "
                  "le marché) et en n'entrant que si la prévision paie le passage",
            verdict=VERDICT_REFUTE,
            chiffre="pré-enregistré le 6/12/2026 avant toute lecture, mesuré UNE fois le 6/12 à 00:07 ; mêmes paires, coûts "
                    "mesurés et filtres que la règle gelée ; 3 prévisions × 2 règles d'entrée ; découverte avant le "
                    "20/10/2026, confirmation ensuite. Référence (moyenne 14 j, seuil 12 %/an) : **+2,49 %/an en découverte "
                    "(borne basse +1,39), +5,8 %/an en confirmation (t 2,46)**. Réglage choisi d'avance par la meilleure "
                    "borne basse (moyenne exponentielle + entrée qui paie ses coûts, borne +1,56) : **+4,51 %/an en "
                    "confirmation, MOINS que la référence → non retenu**. Le portage reste positif ; prévoir plus finement ne "
                    "l'améliore pas. (Un autre réglage fait +6,35 %/an en confirmation mais n'était pas le choix déclaré : "
                    "le retenir serait choisir après coup.)",
            date="2026-12-06",
            condition_de_reouverture="une prévision du funding nourrie d'une information NOUVELLE (carnet, positions "
                                     "ouvertes, funding prévu par la bourse), nouveau pré-enregistrement, jours jamais vus",
            mots_cles=("portage optimal", "prévision du funding", "moyenne exponentielle", "rétrécissement", "seuil de coûts"),
            ou_verifier="tools/portage_optimal.py (runtime/reports/copy_vault_quant_lab/facteurs_marche/portage_optimal/"
                        "PORTAGE_OPTIMAL_RESULTAT.json)"),
    )
