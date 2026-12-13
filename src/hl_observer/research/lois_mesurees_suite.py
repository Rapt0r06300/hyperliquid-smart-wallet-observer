"""Suite du registre des lois mesurées (5-6/12/2026) : `lois_mesurees.py` a atteint son plafond de lignes.

Les lois d'ici rejoignent `lois_mesurees.LOIS`, dans cet ordre, après les autres (même type `Loi`).
"""
from __future__ import annotations

from typing import Any


def lois_suite(Loi: Any, VERDICT_REFUTE: str, VERDICT_LIMITE: str = "LIMITE") -> tuple[Any, ...]:  # noqa: N803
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

        # 9/12/2026 — chantier n° 352 (« stratégies mathématiques là où le coût ne mange pas tout ») : horizon QUOTIDIEN
        Loi(cle="elan_et_tendance_quotidiens_frais_reduits",
            titre="Suivre l'élan (20 ou 60 jours, comparé entre marchés) ou la tendance (20 jours, marché par marché) des "
                  "contrats xyz: à frais réduits, à l'horizon quotidien",
            verdict=VERDICT_REFUTE,
            chiffre="pré-enregistré le 9/12/2026 à 18:03:03 avant tout regard (empreinte 9241fe56…), un seul regard ; 125 "
                    "contrats xyz:, bougies 1 j closes du coffre, 13/10/2025 → 7/12/2026 ; décision à la clôture, tenu le "
                    "lendemain, inverse de la volatilité, funding heure par heure et 2,7 pb l'aller-retour comptés. Net par "
                    "jour : élan 20 j **+3,7 pb en découverte (borne 99 % −9,5) puis −0,1 en confirmation** ; élan 60 j +0,6 "
                    "puis **−8,6** ; tendance 20 j +2,5 puis **−1,6**. 0 cellule sur 3",
            date="2026-12-09",
            condition_de_reouverture="au moins 250 jours NEUFS (après le 7/12/2026) et un nouveau pré-enregistrement ; "
                                     "ou un historique plus long des sous-jacents passé par le Certificateur",
            mots_cles=("élan quotidien", "momentum quotidien", "tendance quotidienne", "élan sur 20 jours",
                       "élan sur 60 jours", "suivre la tendance des contrats d'actions"),
            ou_verifier="tools/strategies_lentes_frais_reduits.py (runtime/reports/copy_vault_quant_lab/"
                        "strategies_lentes_frais_reduits/STRATEGIES_LENTES_RESULTAT.json)"),

        Loi(cle="retour_a_la_moyenne_quotidien_frais_reduits",
            titre="Retour à la moyenne QUOTIDIEN sur les contrats xyz: à frais réduits (acheter les perdants de la veille, "
                  "vendre les gagnants, neutre en dollars)",
            verdict=VERDICT_LIMITE,
            chiffre="même épreuve pré-enregistrée (9/12/2026, 18:03:03, un seul regard). Retour à 1 jour : **+6,3 pb par "
                    "jour net en découverte (16/12/2025 → 30/06/2026, 197 j, ~25 marchés ; borne 99 % −6,2) puis +12,7 pb "
                    "en confirmation (1/07 → 7/12/2026, 160 j, ~66 marchés ; borne 95 % −0,4 ; +10,7 à coût doublé)**. "
                    "Brut 8 à 15 pb, rotation 2 pb, funding ~0. Positif DEUX fois mais NON RETENU : l'écart-type quotidien "
                    "(97 à 134 pb) noie l'effet. Retour à 5 jours : +1,1 puis +6,4 pb, bornes −11 et −8. Pas une "
                    "stratégie : à 100 USD, ~22 positions par côté sont sous le minimum de 10 USD par ordre",
            date="2026-12-09",
            condition_de_reouverture="un suivi en avant de la règle gelée telle quelle (retour à 1 jour, décision à la "
                                     "clôture) sur des jours NEUFS : il en faut de l'ordre de 400 pour qu'un effet de 12 pb "
                                     "par jour sorte du bruit ; jamais un nouveau réglage choisi sur ces 357 jours",
            mots_cles=("retour à la moyenne quotidien", "retour à la moyenne à 1 jour", "perdants de la veille",
                       "gagnants de la veille", "reversal quotidien", "short-term reversal"),
            ou_verifier="tools/strategies_lentes_frais_reduits.py (runtime/reports/copy_vault_quant_lab/"
                        "strategies_lentes_frais_reduits/STRATEGIES_LENTES_RESULTAT.json)"),

        # 9/12/2026 — banc des hypothèses rallumé par Florent ; ce que ses 1 186 premières mesures disent, en un chiffre
        Loi(cle="banc_minute_le_cout_decide",
            titre="Réagir à la minute à un signal de marché (mouvement, déséquilibre des agresseurs, pic de volume, grosse "
                  "transaction, prime, funding) en prenant le prix d'en face, tenue de 15 min à 3 jours",
            verdict=VERDICT_REFUTE,
            chiffre="banc des hypothèses, 1 186 mesures (4-9/12/2026, choix écrit avant chaque mesure, découverte puis "
                    "confirmation sur d'autres jours) : **0 gelée**. Médiane du net en confirmation **−16 pb par trade sur "
                    "les cryptos, −5,6 sur les frais réduits : à peu près le coût** (frais + écart) — le signal brut est "
                    "nul. **La découverte ne prédit pas la confirmation : corrélation −0,02 (603 cryptos) et −0,07 (572 "
                    "frais réduits)** ; les « voisines des meilleures » font +133 pb en découverte puis −20 en "
                    "confirmation. Le choix de l'IA ne bat pas la suite systématique (−18,0 contre −16,3 pb sur les "
                    "cryptos, −4,3 contre −5,9 sur les frais réduits). Seule piste qui revient : contrer sur 4 h les "
                    "frais réduits (+5 à +11 pb en confirmation, mais négatif en découverte)",
            date="2026-12-09",
            condition_de_reouverture="les tenues d'1 à 3 jours sur les frais réduits (ouvertes au banc le 9/12/2026, funding "
                                     "réel compté) ou une exécution passive qui ne paie pas l'écart ; la preuve ne vient que "
                                     "des jours APRÈS un gel",
            mots_cles=("réagir à la minute", "prix d'en face", "banc des hypothèses", "grammaire du banc",
                       "pic de volume", "déséquilibre des agresseurs", "grosse transaction", "la découverte ne prédit pas"),
            ou_verifier="tools/banc_des_hypotheses.py --etat (runtime/research_lab/banc_hypotheses/REGISTRE.jsonl)"),

        # 11/12/2026 — la piste la mieux documentée dehors (Lau, SSRN 6993978, juin 2026), jugée par le banc
        Loi(cle="funding_entre_places_hl_binance",
            titre="Vendre le contrat Hyperliquid et acheter le même sur Binance, sur TOUTES les pièces communes aux deux "
                  "places à parts égales (ou les plus gros écarts chaque semaine), pour encaisser l'écart de funding",
            verdict=VERDICT_REFUTE,
            chiffre="trois mesures concordantes. (1) 30/11/2026, deux ans d'archive officielle Binance : « les 5 plus gros "
                    "écarts chaque semaine » +10,2 pb/semaine mais t 2,81 < 3 et 2026 −6,1 pb/semaine → close ; « tous les "
                    "coins communs » −15,2 pb/semaine. (2) Piste libre n° 1234, déclarée le 11/12/2026 AVANT mesure, "
                    "mesurée UNE fois sur nos relevés (famille venue_dispersion, 2 114 jours-pièces, 163 pièces, 10/11 → "
                    "7/12/2026, prix compté, 22 pb l'aller-retour sur 30 jours) : **découverte −0,5 pb par pièce et par "
                    "jour, confirmation −1,7 : RIEN** ; écart moyen −0,35 pb/jour, médiane 0. (3) L'article (Lau) : +14,7 "
                    "%/an en 2024, +4,6 % en 2025. NE COUVRE PAS la variante FIXE sur 10 grandes cryptos (30/11 : critère "
                    "historique atteint, +6,7 pb/semaine, t 5,4, mais 2026 +2,1, t 0,87 ; suivi en avant à 0 heure, "
                    "périmètre). Piège : le collecteur divisait toujours le taux Binance par 8, or 1 731 jours-pièces sur "
                    "2 114 sont à 4 h (collecteur réparé le 11/12 ; les 10 grandes sont à 8 h, non touchées)",
            date="2026-12-11",
            condition_de_reouverture="des jours jamais regardés (collecteurs rallumés) où l'écart moyen redevient positif "
                                     "sur l'ensemble des pièces ; nouveau pré-enregistrement",
            mots_cles=("funding entre places", "écart de funding entre places", "Hyperliquid contre Binance",
                       "cross-venue funding", "dispersion de funding", "vendre Hyperliquid acheter Binance"),
            ou_verifier="tools/piste_funding_entre_places.py + tools/piste_libre.py (runtime/research_lab/banc_hypotheses/"
                        "pistes_libres/funding_entre_places.trades.jsonl) ; RESULTAT_PORTAGE_ENTRE_PLACES_LONG "
                        "(PORTAGE_ENTRE_PLACES_LONG.json)"),

        # 12/12/2026 — demande de Florent (« beaucoup plus de tests qui nous rapprocheront du PnL positif ») : la porte
        # que cinq lois laissaient ouverte, « un coût d'aller-retour passif MESURÉ », mesurée avec la file OBSERVÉE
        Loi(cle="cout_aller_retour_pose_file_observee",
            titre="Remplacer le preneur par un ordre POSÉ (file d'attente lue dans le carnet, avance par les seules "
                  "transactions) pour faire tomber le coût d'un aller-retour sous 2 ou 5 pb",
            verdict=VERDICT_REFUTE,
            chiffre="pré-enregistré le 12/12/2026 à 19:07:32 avant toute mesure, mesuré UNE fois ; carnets à 5 niveaux et "
                    "transactions du coffre, 20/11 → 8/12/2026, 179 cryptos et 111 marchés à frais réduits ; décisions à "
                    "heures fixes dans les deux sens, 350 USD, tenue 30 min, latence 300 ms, fin de file à la taille "
                    "affichée, avance par les seules transactions (jamais par une annulation), reste au preneur ; coût "
                    "contre le milieu des décisions, frais compris. **Cryptos : posé 12,1 à 16,0 pb en découverte selon "
                    "l'attente (preneur 16,3) ; confirmation, attente de 300 s retenue d'avance, 14,7 pb (borne haute "
                    "34,6 ; preneur 16,9). Frais réduits : posé 5,5 à 6,8 pb en découverte (preneur 4,6) ; confirmation, "
                    "10 s, 5,0 pb (borne haute 6,6 ; preneur 4,4). 0 case sur 10 sous 5 pb, ni sous 2 pb**, même sur "
                    "les marchés les plus serrés (écart ≤ 1 pb : cryptos 10,8 posé contre 10,4 au preneur ; frais "
                    "réduits 3,5 contre 2,7). L'ordre posé est servi quand le prix vient contre lui ; quand il ne l'est "
                    "pas, le prix est parti et la reprise au preneur coûte cher : ce que l'écart fait gagner, la "
                    "sélection le reprend. Piste libre n° 2005 (tenue de marché, attente 60 s) : −13,1 pb par trade en "
                    "découverte, −14,0 en confirmation. Limites : file prudente (les annulations devant ne font pas "
                    "avancer) ; la moitié des simulations écartées faute d'un carnet de moins de 10 s ; confirmation sur "
                    "4 jours (transactions absentes du 2 au 4/12)",
            date="2026-12-12",
            condition_de_reouverture="un ordre SEUL à son prix (améliorer l'écart d'un cran : file vide, observée) ou la "
                                     "vraie place dans la file (données ordre par ordre), mesuré sur des jours jamais "
                                     "regardés (après le 11/12) ; ou un rabais de frais pour l'ordre posé",
            mots_cles=("coût passif mesuré", "aller-retour posé", "file d'attente observée", "ordre posé à la place du "
                       "preneur", "exécution passive mesurée", "sélection adverse de l'ordre posé"),
            ou_verifier="tools/cout_passif_file_observee.py + src/hl_observer/research/file_passive.py (runtime/reports/"
                        "copy_vault_quant_lab/cout_passif_file_observee/RESULTAT.json)"),

        # 13/12/2026 — demande de Florent (« Trouve de meilleures stratégies financières ») : la seule case positive des
        # marchés à frais réduits (liquidite_passive_contre_un_mouvement, +5,5 pb en BORNE HAUTE) rejouée ordre par ordre
        Loi(cle="contre_mouvement_pose_file_observee",
            titre="Après un mouvement rapide, poser un ordre CONTRE le mouvement (file d'attente observée) pour capter "
                  "le retour sur les marchés à frais réduits",
            verdict=VERDICT_REFUTE,
            chiffre="pré-enregistré le 12/12/2026 à 23:54 avant toute mesure, déclaré au banc (piste libre n° 2006), "
                    "mesuré UNE fois ; 121 marchés au multiplicateur de frais ≤ 0,25, carnets à 5 niveaux et transactions "
                    "du coffre, 20/11 → 8/12/2026 ; décision à la minute pleine après un mouvement ≥ 20 pb en 5 min "
                    "(écart ≤ 3 pb, ≥ 1 000 USD échangés la minute d'avant), 350 USD posés contre le mouvement, reste "
                    "au preneur après 60 s, sortie posée 30 min après, aucun chevauchement par marché. **Découverte "
                    "−5,8 pb par trade (5 429 trades, médiane −2,4, part posée 0,55 ; la même décision au preneur −1,6) ; "
                    "confirmation −7,7 pb (1 139 trades, médiane −4,8 ; preneur −3,9)** ; 47,7 % de trades gagnants ; "
                    "verdict du banc TROP_PEU. Le retour existe (+1,7 pb de milieu dans le sens du trade en 30 min) "
                    "mais il est plus petit que l'écart et les frais, et l'ordre posé est servi surtout quand le prix "
                    "continue contre lui. Limites : ordre posé une fois (pas recoté chaque seconde) ; annulations devant "
                    "lui jamais comptées ; 4 943 décisions sur 11 511 écartées faute d'un carnet de moins de 10 s",
            date="2026-12-13",
            condition_de_reouverture="un ordre recoté chaque seconde au meilleur prix, ou la vraie place dans la file "
                                     "(données ordre par ordre), montrant un net positif sur des jours jamais regardés "
                                     "(après le 8/12) ; ou un rabais de frais pour l'ordre posé",
            mots_cles=("contrer un mouvement en posant", "ordre posé contre le mouvement", "contre-mouvement posé",
                       "retour après un mouvement rapide", "capter le retour en étant celui d'en face"),
            ou_verifier="tools/contre_mouvement_pose.py + tools/piste_libre.py (runtime/reports/copy_vault_quant_lab/"
                        "contre_mouvement_pose/RESULTAT.json, CONTRE_MOUVEMENT_POSE_TRADES.jsonl)"),
    )
