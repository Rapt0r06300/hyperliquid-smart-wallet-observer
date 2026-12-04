"""LES LOIS MESURÉES — ce que NOS chiffres ont déjà tranché (21/07).

POURQUOI CE FICHIER EXISTE
--------------------------
Depuis le 11 juillet, une dizaine d'idées ont été tuées non par une opinion mais par une
MESURE : le copy-trading global (−7,97 bps sur 24 133 signaux hors échantillon), le
market-making dans le spread (0 gagnant sur 29, à 100 % de fill), le lead-lag BTC→alts
(0/66), le funding perp↔perp (0/120)…

**Ces verdicts ne vivaient nulle part dans le dépôt.** Ils existaient dans la mémoire d'une
session de travail. Conséquence concrète : une autre session, un autre outil, ou moi-même
après un redémarrage, pouvait rouvrir une piste déjà réfutée — au mieux perdre des jours,
au pire *l'implémenter* et remettre dans le bot une stratégie qu'on avait prouvée perdante.

Ce module est le registre. Il suit exactement le motif déjà en place pour les garde-fous
enterrés (`risk/tombstones.py`) : une décision écrite, datée, avec le nombre qui l'a tuée et
l'endroit où le vérifier. Pas de prose vague — un chiffre ou rien.

CE QU'UNE LOI N'EST PAS
-----------------------
Ce n'est **pas** un interdit de penser. Une loi dit : « sur les données qu'on avait, à cette
date, ce mécanisme n'a pas payé, voici le chiffre ». Elle se rouvre — mais alors il faut une
DONNÉE nouvelle, pas un argument neuf. `condition_de_reouverture` dit laquelle.

C'est la différence entre un projet qui apprend et un projet qui tourne en rond.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from hl_observer.research.empirical_memory import EmpiricalEvidence

VERDICT_REFUTE = "REFUTE"          # mesuré perdant / sans edge
VERDICT_CONFIRME = "CONFIRME"      # mesure positive historique; le scope runtime est séparé
VERDICT_LIMITE = "LIMITE"          # marche, mais moins que ses coûts / trop mince pour agir
VERDICTS = (VERDICT_REFUTE, VERDICT_CONFIRME, VERDICT_LIMITE)


@dataclass(frozen=True, slots=True)
class Loi:
    cle: str                        # identifiant court, stable
    titre: str
    verdict: str                    # REFUTE | CONFIRME | LIMITE
    chiffre: str                    # LE nombre qui tranche — jamais une impression
    date: str                       # AAAA-MM-JJ de la mesure
    condition_de_reouverture: str   # quelle DONNÉE nouvelle justifierait d'y revenir
    mots_cles: tuple[str, ...] = field(default_factory=tuple)
    ou_verifier: str = ""
    # P0-120: structured, immutable evidence pointers. Historical laws intentionally
    # remain empty until their evidence has been revalidated; empty means UNVERIFIABLE,
    # never silently trusted.
    evidence: tuple[EmpiricalEvidence, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.verdict not in VERDICTS:
            raise ValueError("verdict inconnu: %r (attendu %s)" % (self.verdict, list(VERDICTS)))


LOIS: tuple[Loi, ...] = (
    Loi(cle="cross_venue_leadlag_taker_no_edge",
        titre="Lead-lag cross-venue Binance→HL en TAKER scalp : aucun edge (le choc ne précède pas HL)",
        verdict=VERDICT_REFUTE,
        chiffre="sur données RÉELLES live (bbo_tape : BIN bookTicker + aggTrades + HL BBO, horloge locale "
                "recu_ns) : gross markout ~0,2 bps/épisode (AGG_IMBALANCE/TAKER_BURST) à ~1,5 (PRICE_SHOCK) "
                "vs coût A/R HL ~10-14 bps (spread plein ask-entrée/bid-sortie + 9 bps taker) → net ~−10 à "
                "−11 bps/épisode sur les 3 familles ET les 5 horizons (250 ms-5 s) ; placebo directionnel ≈ net "
                "⇒ aucune directionnalité (coût pur). Ratio signal:coût ≈ 1:50.",
        date="2026-07-25",
        condition_de_reouverture="entrée MAKER (post-only, éviter le spread) — MAIS MM HL mesuré 0/29 la rend "
                "improbable ; OU un choc bien plus rare/extrême dont le markout dépasse le coût A/R HL.",
        mots_cles=("cross-venue", "lead-lag", "binance", "taker", "scalp", "rapid_alpha", "shock"),
        ou_verifier="tools/rapid_alpha_run.py · src/hl_observer/experimental/cross_venue_events.py"),
    Loi(cle="arb_dislocation_cout_all_in",
        titre="Le coût all-in d'un aller-retour d'arbitrage vaut 16 bps, pas 8",
        # LIMITE, pas CONFIRME : c'est un FAIT de coût vrai, mais « confirmé » est réservé aux
        # STRATEGIES rentables (le carry est la seule). Ce coût NOURRIT la loi arbitrage_cross_
        # venue (LIMITE, gatée-positive) — il ne se décerne pas un verdict de rentabilité.
        verdict=VERDICT_LIMITE,
        chiffre="le forfait `COUT_AR_BPS = 8` ne comptait que 2 exécutions sur 4 et oubliait "
                "les frais de la 2ᵉ venue. Coût all-in réel : **16,0 bps** (13 de frais + 2 de "
                "spread + 1 d'adverse selection). C'est un FAIT de coût — le moteur price "
                "désormais juste. Ce que ce coût implique pour la RENTABILITÉ est une autre "
                "question, tranchée trade par trade par les portes (cf. `arbitrage_cross_venue`)",
        date="2026-07-22",
        condition_de_reouverture="aucune — arithmétique de frais (doc HL tier 0). Si HL change "
                                 "ses frais, on re-mesure",
        mots_cles=("arbitrage", "dislocation", "cross-venue", "cout", "frais", "16 bps"),
        ou_verifier="funding/arb_cout_all_in.py"),

    Loi(cle="arb_ecart_fige",
        titre="Un gros écart entre venues est une grosse opportunité",
        verdict=VERDICT_REFUTE,
        chiffre="MKR affichait 71,44 bps sur **208 observations avec un écart-type de 0,0000** "
                "(min = max). Le seau 40+ bps convergeait à **0 %** sur 176 observations, "
                "quand le seau 10-20 bps convergeait à 86 %. Le plus gros écart de l'univers "
                "était le seul à franchir le seuil — et le seul à ne jamais bouger",
        date="2026-07-21",
        condition_de_reouverture="aucune pour un écart figé : sigma nul = prix périmé, contrat "
                                 "différent ou mauvais appariement. Un écart CAPTURABLE fluctue",
        mots_cles=("arbitrage", "ecart fige", "prix mort", "adverse selection", "mapping"),
        ou_verifier="funding/arb_cout_all_in.ecart_vivant + arb_dislocation_paper.tick"),

    Loi(cle="carry_plancher_domine",
        titre="Un carry au plancher protocolaire vaut la peine d'être ouvert",
        verdict=VERDICT_REFUTE,
        chiffre="12/12 positions ouvertes et 580/580 lectures de scan au plancher "
                "(0,125 bps/h) → **APR net 2,65 %** contre **15-30 %** pour le vault HLP. "
                "Il faut **0,2660 bps/h, soit 2,13 × le plancher**, juste pour égaler la "
                "borne basse. 1 343,61 $ de marge dormaient sous l'alternative",
        date="2026-07-21",
        condition_de_reouverture="un funding durablement au-dessus de 0,266 bps/h — le journal "
                                 "de scans le dira. Positif ne suffit pas : il faut battre "
                                 "l'alternative disponible",
        # ⚠️ PAS de mot-clé « carry » nu : cette loi porte sur le PLANCHER, pas sur le carry en
        # général. L'y mettre déclenchait un avertissement décourageant sur toute idée
        # d'améliorer le carry — alors que l'améliorer est précisément ce qu'il faut faire
        # pour sortir du plancher. Une loi n'est pas un interdit de penser.
        mots_cles=("plancher", "hlp", "cout d'opportunite", "benchmark", "domine",
                   "carry au plancher"),
        ou_verifier="funding/carry_benchmark_gate.py (branché sur porte_risque_ouverture)"),

    Loi(cle="copy_global",
        titre="Suivre les wallets « smart money » en moyenne",
        verdict=VERDICT_REFUTE,
        chiffre="−7,97 bps sur 24 133 signaux hors échantillon, MÊME à coût zéro",
        date="2026-07-11",
        condition_de_reouverture="un sous-ensemble de leaders au markout forward POSITIF, "
                                 "prouvé sur ≥ 30 fills chacun (c'est ce que fait la whitelist)",
        mots_cles=("copy", "copytrading", "smart money", "leader", "suivre", "wallet"),
        ou_verifier="tools/ecrire_copy_whitelist.py + copy_wallet/leader_markout.py"),

    Loi(cle="copy_leader_contrarien",
        titre="La CAUSE du précédent : le leader moyen est contrarien",
        verdict=VERDICT_REFUTE,
        chiffre="le prix court CONTRE le leader de −7,75 bps AVANT même son fill",
        date="2026-07-14",
        condition_de_reouverture="mesurer un leader dont le markout AVANT fill est positif — "
                                 "sinon la vitesse ne sert à rien, le problème est le CONTENU",
        mots_cles=("contrarien", "markout", "avant fill", "latence copy", "mempool"),
        ou_verifier="docs/audit/ — Q1→Q3 edge mesuré"),

    Loi(cle="latence",
        titre="Être plus rapide améliorerait le copy",
        verdict=VERDICT_REFUTE,
        chiffre="sur les 24 133 signaux, la courbe edge/horizon est PLATE : raccourcir "
                "l'horizon ne fait pas remonter l'edge au-dessus de 0",
        date="2026-07-11",
        condition_de_reouverture="une courbe edge/horizon en PENTE sur des données neuves",
        mots_cles=("latence", "vitesse", "rapide", "horizon", "mempool", "colocation"),
        ou_verifier="mémoire projet : courbe edge/horizon"),

    Loi(cle="copy_suivi_rapide_taker",
        titre="Suivre vite les fills agressifs (taker) des leaders",
        verdict=VERDICT_REFUTE,
        chiffre="4 858 773 fills observés (218 adresses = 192 opérateurs, 24,9 h de mids, coffre "
                "LOCAL, exploratoire) : un fill taker d'ouverture est suivi de **+5,9 bps en 15 s**, "
                "mais **6,3 bps sont déjà pris avant notre observation** (retard médian 98 s). "
                "Depuis l'observation, la dérive reste sous **3,1 bps (borne haute IC 95 %)** à tout "
                "horizon ≤ 300 s, contre **9,0 bps de frais taker aller-retour** — spread supposé nul. "
                "Contre-épreuve directe : sur **33 745 ouvertures vues par WebSocket en moins de 2 s** "
                "(26 opérateurs), la dérive après observation plafonne à **+0,2 bps (borne haute IC 95 %)** : "
                "même une observation quasi instantanée ne laisse rien au copieur",
        date="2026-11-11",
        condition_de_reouverture="une dérive APRÈS observation dont la borne basse d'IC dépasse "
                                 "frais + spread sur un corpus SAFE ; réduire la latence seule ne "
                                 "suffit pas (5,9 bps < 9,0 bps même observé à l'instant du fill)",
        mots_cles=("copy", "taker", "suivi rapide", "markout", "latence", "observation", "fills"),
        ou_verifier="backtesting/copy_vault_copiability.py + tools/etude_copiabilite.py "
                    "(registre runtime/reports/copy_vault_quant_lab/copiabilite/EXPERIENCES.ndjson)"),

    Loi(cle="copy_miroir_episodes",
        titre="Copier en miroir chaque épisode d'un leader (entrée à l'ouverture, sortie à la clôture)",
        verdict=VERDICT_REFUTE,
        chiffre="205 601 épisodes reconstruits : **47,2 % étaient déjà clos quand leur ouverture "
                "est devenue observable** (rien à copier). Sur les 29 620 copiables et mesurables : "
                "brut +0,05 bps, coûts 12,3 bps, **net −12,2 bps**, 38,3 % gagnants ; net moyen par "
                "opérateur −8,0 bps, IC 95 % [−11,7 ; −3,8] sur 53 opérateurs. 61,8 % des fills "
                "collectés venaient d'opérateurs à haute fréquence, non copiables",
        date="2026-11-11",
        condition_de_reouverture="un univers d'opérateurs LENTS (rotation ≤ 3× l'exposition par jour) "
                                 "dont la réplication d'inventaire gagne en marche avant sur ≥ 20 jours "
                                 "indépendants (aujourd'hui : MORE_DATA, 1 jour exploitable)",
        mots_cles=("copy", "miroir", "episode", "leader", "hft", "inventaire", "replication"),
        ou_verifier="backtesting/copy_vault_copiability.py (mirror_copy_episodes, "
                    "slow_replication_persistence)"),

    Loi(cle="copy_signal_derive_5_a_60_min",
        titre="Suivre OU inverser un signal de leader, entré 60 s après, tenu de 5 à 60 minutes, au preneur",
        verdict=VERDICT_REFUTE,
        chiffre="92 317 signaux distincts (19 → 29/11/2026), 67 050 mesurables de la référence à "
                "l'entrée sur la même connexion. Mouvement du milieu de fourchette APRÈS l'entrée, "
                "dans le sens du leader : **+0,3 / +1,0 / +1,8 / −1,1 pb** à 5 / 15 / 30 / 60 min "
                "(6 jours de découverte), −0,4 / −0,6 / −0,7 / −4,0 pb (4 jours de confirmation) ; "
                "−0,7 pb pendant les 60 s du délai de copie. Coût d'un aller-retour : 9 pb de frais "
                "+ 3 à 5 pb d'écart. Net par grappe (coin, fenêtre de la durée), IC 99 % : suivre "
                "**−13,8 [−14,8 ; −12,7] pb** à 5 min et −19,7 [−27,2 ; −12,8] à 60 min ; inverser "
                "−15,2 [−16,2 ; −14,2] à 5 min, et −7,2 [−14,3 ; +0,4] à 60 min qui retombe à −13,4 "
                "en confirmation. **0 case retenue sur 104** (penchant du carnet × majeurs/autres × "
                "taille du signal × 4 durées × 2 sens). La moins mauvaise : majeurs, carnet dans le "
                "sens, 5 min, −6,1 [−10,1 ; −2,1] pb",
        date="2026-12-02",
        condition_de_reouverture="un coût d'aller-retour MESURÉ sous 2 pb (exécution passive observée, "
                                 "pas supposée), OU un signal dont le mouvement moyen après l'entrée "
                                 "dépasse 15 pb sur ≥ 1 000 grappes de jours neufs",
        mots_cles=("inverser le signal", "inverser un signal", "sens inverse", "contre-pied", "contrepied",
                   "suivre un signal", "suivre le signal", "dérive après", "derive apres"),
        ou_verifier="tools/derive_apres_signal.py (pré-enregistrement et résultat : "
                    "runtime/labo_deux_phases_20261201_230653/DERIVE_APRES_SIGNAL_*.json)"),

    Loi(cle="copy_talent_des_leaders_1_a_60_min",
        titre="Ne suivre que les leaders dont le net passé était positif (talent des leaders, 1 à 60 minutes)",
        verdict=VERDICT_LIMITE,
        chiffre="120 leaders, 92 317 signaux (19 → 29/11/2026), marche en avant jour par jour (leaders "
                "choisis sur les jours d'avant, ≥ 20 grappes). **Aucune persistance du rang** : corrélation "
                "entre le mouvement moyen d'un leader sur 6 jours et sur les 4 suivants de −0,26 à +0,40 "
                "selon la durée, tous les intervalles à 99 % contiennent 0 (13 à 34 leaders). Net après "
                "coûts des leaders choisis : **−11,7 [−18,6 ; −5,1] pb à 15 min** (801 grappes), −9,3 à "
                "30 min, −13,6 à 60 min, −5,1 [−9,3 ; −0,9] à 2 min ; à 5 min **+2,8 [−13,3 ; +17,8] pb "
                "sur 91 grappes** (1 à 4 leaders par jour). Les choisis font mieux que les autres de "
                "+8,2 [+3,6 ; +12,9] pb à 2 min et +16,3 [+1,6 ; +33,6] pb à 5 min : un avantage relatif, "
                "trop petit pour payer 12 à 14 pb d'aller-retour. Inverser les choisis : rien",
        date="2026-12-02",
        condition_de_reouverture="le test en avant gelé le 2/12/2026 (suivre, 5 minutes, jours à partir du "
                                 "29/11) : ≥ 100 grappes et borne basse à 99 % du net au-dessus de 0",
        mots_cles=("talent des leaders", "meilleurs leaders", "choisir les leaders", "sélection de leaders",
                   "selection de leaders", "persistance du talent", "leaders gagnants"),
        ou_verifier="tools/talent_des_leaders.py (pré-enregistrements et résultats : "
                    "runtime/labo_deux_phases_20261201_230653/TALENT_DES_LEADERS*.json)"),

    Loi(cle="copy_circonstances_du_signal",
        titre="Ne copier un signal que dans de bonnes circonstances (accord entre leaders, taille, marché liquide, "
              "flux en direct, prix déjà parti), 5 à 60 minutes, au preneur",
        verdict=VERDICT_REFUTE,
        chiffre="92 317 signaux (19 → 29/11/2026), une circonstance à la fois, seuils fixés d'avance : **0 case "
                "retenue sur 112** (14 classes × 4 durées × 2 sens). L'information existe mais ne paie pas "
                "l'aller-retour : ordres ≥ 10 000 USD, mouvement dans le sens du leader **+2,3 / +4,3 / +9,8 / "
                "+14,6 pb** à 5 / 15 / 30 / 60 min, net −6,3 [−9,5 ; −3,1] pb à 5 min et −2,5 [−13,2 ; +8,6] à "
                "30 min ; trois leaders d'accord dans la minute, +5,7 et +8,2 pb à 15 et 30 min, net −4,5 "
                "[−12,2 ; +3,0] et −9,1 ; marché serré (écart ≤ 1 pb), net −10,0 [−11,1 ; −8,9] à 5 min : il "
                "reste les 9 pb de frais. Le prix parti pendant le délai de copie revient ensuite de 3 à 9 pb, "
                "moins que le coût. Flux en direct : rien",
        date="2026-12-02",
        condition_de_reouverture="des frais d'aller-retour sous 5 pb (exécution passive MESURÉE), ou le test en "
                                 "avant des gros ordres tenus 8 heures (loi copy_gros_ordres_tenus_8_heures)",
        mots_cles=("leaders soient d'accord", "consensus de leaders", "accord entre leaders", "filtre d'abstention",
                   "marché liquide seulement", "prix déjà parti"),
        ou_verifier="tools/cases_fines_apres_signal.py (runtime/labo_deux_phases_20261201_230653/"
                    "CASES_FINES_*.json)"),

    Loi(cle="copy_gros_ordres_tenus_8_heures",
        titre="Suivre les ordres d'au moins 10 000 USD des leaders et tenir 8 heures",
        verdict=VERDICT_LIMITE,
        chiffre="mesure écrite d'avance sur les bougies de 5 minutes du coffre, 92 282 signaux, 48 tests : "
                "**aucune case retenue**. Gros ordres à 8 h : net **+18,7 [−36,6 ; +76,4] pb** (216 grappes, "
                "19-24/11) puis **+27,6 [−36,9 ; +100,4] pb** (181 grappes, 25-28/11) ; à 1, 2 et 4 h rien de "
                "stable (+5,3 / −4,7 / −4,1 puis −8,7 / −14,0 / +9,0). Diagnostic hors protocole : par rapport "
                "au BTC sur la même fenêtre, **+35,1 [−13 ; +81] puis +28,3 [−21 ; +86] pb** (2 511 signaux hors "
                "BTC, 1 150 achats et 1 361 ventes ; ETH, HYPE, ZEC, SOL). Positif deux fois mais intervalle "
                "énorme : une grappe de 8 h a un écart-type d'environ 260 pb, et ces deux périodes ont été vues "
                "après 290 tests. **Contrôle hors échantillon écrit d'avance sur 13-18/11** (jours jamais "
                "regardés pour cette piste, 1 186 gros ordres, 24 leaders) : net **+19,4 [−44,4 ; +79,4] pb** "
                "(98 grappes), +26,1 par rapport au BTC — même signe, non significatif. Les signaux ne sont "
                "collectés qu'APRÈS l'ajout d'un leader à la liste : pas de biais de sélection rétrospectif. "
                "**Études publiques lues le 2/12** : sur 14 mois de données Hyperliquid, le prix va de +2,3 pb dans "
                "le sens des meilleurs comptes une heure après leurs ordres ≥ 25 000 USD et de RIEN à 4 heures "
                "(QuantumFlow, 6/11/2026) ; à 1, 4 et 8 h les contrats perpétuels ne se prévoient pas hors "
                "échantillon (Zhang et al., 2026). +30 pb à 8 h serait dix fois ce qu'elles voient : le plus "
                "probable est du bruit. Si la piste était vraie, le compte de 100 USD gagnerait ~0,6 USD par jour "
                "(~230 USD par an) : un chiffre trop beau, raison de plus de douter. **Relecture du 2/12 (05:26)** : "
                "la moyenne par grappe vient ENTIÈREMENT des 82 coins les moins traités ; sur BTC, ETH, SOL et HYPE "
                "(84 % des gros ordres) le net vaut +4,2 [−30,7 ; +39,5] pb, par ordre +6,8 pb ; **le compte de "
                "100 USD simulé (5 emplacements, sans levier) perd 9 à 13 USD en 16 jours** ; aux mêmes instants "
                "une règle naïve de prix fait autant que les leaders (+30,4 contre +31,0 pb), et cette règle ne "
                "marche pas ailleurs (−4,4 [−27,5 ; +21,0] pb sur 17 jours neufs, 321 coins). Très probablement "
                "un effet de la façon de faire la moyenne",
        date="2026-12-02",
        condition_de_reouverture="le test en avant gelé le 2/12/2026 : jours à partir du 3/12, 120 leaders gelés, "
                                 "≥ 28 jours et ≥ 1 000 grappes, borne basse à 99 % du net (mouvement − 11 pb) "
                                 "au-dessus de 0 (ce premier regard ne voit un net de +21 pb que 4 fois sur 10 à "
                                 "28 jours) ; sinon le second et dernier regard écrit d'avance à 90 jours exactement "
                                 "(niveau 0,96, ≥ 2 000 grappes, risque total ≤ 2,5 %, puissance 98 %), vers le "
                                 "3/03/2027 ; ET un compte de 100 USD simulé positif sur les mêmes jours (une moyenne "
                                 "par grappe n'est pas le gain d'un compte) ; puis un rejeu sur de vrais carnets, ce "
                                 "qui demande d'étendre le moteur (durées jusqu'à 8 h, taille ≥ 10 000 USD)",
        mots_cles=("gros ordres", "ordres de 10 000", "huit heures", "8 heures", "inventaire lent"),
        ou_verifier="tools/derive_longue_apres_signal.py + tools/gros_ordres_tenus_8_heures.py "
                    "(runtime/labo_deux_phases_20261201_230653/DERIVE_LONGUE_*.json, GROS_ORDRES_8H_*.json)"),

    Loi(cle="replication_meilleur_leader_du_tableau",
        titre="Choisir le meilleur leader du tableau de réplication",
        verdict=VERDICT_REFUTE,
        chiffre="réplication 350 USD, prix observés, 105 comptes sur 5 jours : le meilleur leader "
                "du tableau affiche **+18,85 USD/jour**, mais le meilleur leader SOUS PLACEBO (le "
                "même portefeuille confronté au chemin de prix d'un autre jour, 6 décalages) fait "
                "en moyenne **+19,16** et jusqu'à **+34,63** (p95). Écart au p95 du hasard : "
                "**−15,78 USD/jour** pour une marge de bruit de 1,06. Net d'ensemble "
                "−0,19 USD/jour, IC 95 % [−1,31 ; +0,81]. Le sommet du tableau est du bruit de "
                "sélection",
        date="2026-11-17",
        condition_de_reouverture="un leader désigné EX ANTE (sur des jours antérieurs à ceux où "
                                 "on le mesure) dont le net dépasse le p95 du placebo plus la "
                                 "marge de bruit, sur ≥ 20 jours indépendants",
        mots_cles=("meilleur leader", "top leader", "leader du tableau",
                   "classement des leaders", "meilleurs leaders"),
        ou_verifier="tools/etude_copiabilite.py --replication-paper (alias historique --replication-350; "
                    "borne_du_hasard_replication) "
                    "+ backtesting/overfit_selection.py"),

    Loi(cle="famille_overshoot_comme_entree",
        titre="Utiliser la famille `overshoot` du coffre comme entrée de décision",
        verdict=VERDICT_REFUTE,
        chiffre="175 238 lignes : **100 %** portent `mid_fwd_15s…120s` et `reversion_bps`, des "
                "prix POSTÉRIEURS à l'événement — s'en servir comme caractéristique est un "
                "look-ahead par construction. De plus **67,3 %** des lignes viennent de 8 perps "
                "délistés aux prix figés (RNDR, FTM, FXS, HPOS, UNIBOT, OX, FRIEND, SHIA), que "
                "le collecteur prenait pour des événements à chaque cycle",
        date="2026-11-17",
        condition_de_reouverture="aucune pour un usage en entrée (look-ahead par construction) ; "
                                 "comme étiquette de résultat seulement, sur des lignes collectées "
                                 "après la correction du collecteur (`isDelisted` écarté) et non "
                                 "marquées `prix_fige`",
        mots_cles=("famille overshoot", "mid_fwd", "reversion_bps", "overshoots_liquidation"),
        ou_verifier="tools/collecter_overshoots.py + backtesting/copy_vault_roles_familles.py "
                    "(resultat_overshoot)"),

    Loi(cle="conditionnement_microstructure",
        titre="Conditionner les entrées Copy-Vault sur la microstructure (OFI, carnet fin)",
        verdict=VERDICT_LIMITE,
        chiffre="les flux `micro_l2` / `micro_trades` couvrent 24 coins ; sur 67 367 ouvertures "
                "copiables (fills WS non-snapshot, 15–17/11), seules **10 739 (15,9 %)** tombent "
                "sur ces coins. Un conditionnement de microstructure est structurellement aveugle "
                "aux 84 % restants, quelle que soit sa qualité",
        date="2026-11-17",
        condition_de_reouverture="une couverture `micro_l2` / `micro_trades` étendue aux coins "
                                 "qui portent la majorité des ouvertures copiables, ET une "
                                 "hypothèse préenregistrée avec ablation",
        mots_cles=("microstructure", " ofi ", "order flow imbalance", "desequilibre de carnet",
                   "déséquilibre de carnet", "micro_l2", "micro_trades"),
        ou_verifier="tools/matrice_coffre.py --roles (applicabilite_microstructure)"),

    Loi(cle="capacite_ordre_paper",
        titre="Supposer qu'un ordre paper de 350 USD passe sans impact",
        verdict=VERDICT_LIMITE,
        chiffre="13 291 471 trades de marché sur 180 coins (15–17/11) : pour le coin médian, une "
                "minute de marché n'échange que **1,51 fois** l'ordre de 350 USD, et 5 % des coins "
                "seulement dépassent 100 fois. Confronté au volume réellement répliqué "
                "(366 192 USD, 99 coins) : **2,8 %** du volume sur des coins où une minute médiane "
                "échange moins que l'ordre, 0,6 % de capacité inconnue, 96,7 % mesurée suffisante. "
                "Le coût simulé (frais taker + demi-écart) ne contient pas d'impact",
        date="2026-11-17",
        condition_de_reouverture="un modèle d'impact calibré sur les trades de marché, ou une "
                                 "stratégie dont la part étroite + inconnue dépasse 10 % du volume",
        mots_cles=("capacite du marche", "capacité du marché", "capacite de l'ordre",
                   "capacité de l'ordre", "impact de marche", "impact de marché"),
        ou_verifier="backtesting/copy_vault_roles_familles.py (capacite_par_coin, "
                    "exposition_a_la_capacite)"),

    Loi(cle="market_making_spread",
        titre="Faire le marché à l'intérieur du spread (T1/T1b)",
        verdict=VERDICT_REFUTE,
        chiffre="0 gagnant sur 29 coins, mesuré à 100 % de fill (borne HAUTE, impossible en vrai) ; "
                "le prix bouge 5 à 30× le spread",
        date="2026-07-13",
        condition_de_reouverture="un marché où le prix bouge MOINS que le spread — "
                                 "aucun de nos 29 coins n'était dans ce cas",
        mots_cles=("market making", "mm", "spread", "inside spread", "grid", "carnet"),
        ou_verifier="mémoire projet : T1b fermé, 0/29"),

    Loi(cle="spread_prix_du_risque",
        titre="Le spread est un revenu à capter",
        verdict=VERDICT_REFUTE,
        chiffre="corollaire du 0/29 de T1b : le spread n'est jamais un cadeau, c'est le PRIX "
                "du risque d'inventaire — le prix bouge 5 à 30× le spread encaissé",
        date="2026-07-13",
        condition_de_reouverture="un modèle qui montre l'inventaire couvert à coût nul",
        mots_cles=("spread", "revenu", "capter", "maker rebate"),
        ou_verifier="mémoire projet : T1b"),

    Loi(cle="funding_perp_perp",
        titre="Arbitrer le funding entre deux perps (X-04)",
        verdict=VERDICT_REFUTE,
        chiffre="0 opportunité nette sur 120 mesurées",
        date="2026-07-13",
        condition_de_reouverture="deux perps du MÊME actif (une couverture ne vaut que si "
                                 "c'est le même sous-jacent — loi `couverture_meme_actif`)",
        mots_cles=("perp perp", "funding spread", "x-04", "inter-perp"),
        ou_verifier="funding/funding_spread_perp_perp.py"),

    Loi(cle="couverture_meme_actif",
        titre="Couvrir un actif par un actif corrélé",
        verdict=VERDICT_REFUTE,
        chiffre="corollaire du 0/120 de X-04 : une couverture ne vaut QUE si c'est le même "
                "actif — sinon la base résiduelle dépasse l'edge visé",
        date="2026-07-13",
        condition_de_reouverture="jamais sur corrélation seule ; seulement sur identité d'actif",
        mots_cles=("couverture", "hedge", "correle", "proxy", "beta"),
        ou_verifier="X-04 / #242"),

    Loi(cle="lead_lag",
        titre="BTC mène, les alts suivent (tradeable)",
        verdict=VERDICT_REFUTE,
        chiffre="0 sur 66 paires ; BNB : corrélation instantanée +0,83 vs corrélation à 2 h −0,03. "
                "Les alts bougent AVEC BTC, ils ne le SUIVENT pas",
        date="2026-07-14",
        condition_de_reouverture="une corrélation DÉCALÉE significative, mesurée hors échantillon",
        mots_cles=("lead lag", "lead-lag", "btc mene", "alt suit", "cascade"),
        ou_verifier="mémoire projet : #549"),

    Loi(cle="rendement_negatif_domine",
        titre="Une stratégie à rendement négatif peut être sauvée par le sizing",
        verdict=VERDICT_REFUTE,
        chiffre="arithmétique : −1 bps × n'importe quelle taille reste sous les 0 bps du "
                "cash — le sizing multiplie, il ne change pas le signe",
        date="2026-07-13",
        condition_de_reouverture="aucune — c'est de l'arithmétique",
        mots_cles=("sizing", "levier", "kelly", "multiplier", "rendement negatif"),
        ou_verifier="mémoire projet : benchmark CASH"),

    Loi(cle="hlp_benchmark",
        titre="Le vault HLP comme référence à battre",
        verdict=VERDICT_REFUTE,
        chiffre="🔴 CORRIGÉ le 21/07 : notre mesure interne disait −0,01 % APR — elle portait "
                "sur une fenêtre trop courte. La donnée PUBLIQUE 2026 dit **15 à 30 % APR** "
                "sur la plupart des fenêtres trimestrielles (drawdowns 5-12 %). Notre carry "
                "vaut ~12,9 %/an : **un dépôt passif dans HLP nous bat**. La stratégie est "
                "DOMINÉE par une alternative sans code, sans surveillance et sans risque "
                "d'exécution",
        date="2026-07-21",
        condition_de_reouverture="que le carry dépasse durablement 30 % APR net, OU que HLP "
                                 "s'effondre. Attention : HLP n'est PAS delta-neutre (il porte "
                                 "du risque directionnel et de liquidation) — la comparaison "
                                 "est brutale mais pas parfaitement égale à risque",
        mots_cles=("hlp", "vault", "benchmark", "depot passif", "rendement passif"),
        ou_verifier="defillama.com/protocol/hyperliquid-hlp (public) + carry_backtest"),

    Loi(cle="carry_delta_neutre",
        titre="Carry delta-neutre (long spot + short perp) sur Hyperliquid",
        verdict=VERDICT_CONFIRME,
        chiffre="le SEUL chiffre positif du projet : ~2 % APR mesuré sur HYPE (13/07) ; "
                "+0,35 $/j sur 11 positions au 21/07, coûts payés. **1-2/12/2026 (source externe au coffre, "
                "exploratoire)** : règle gelée (funding moyen des 14 jours > 12 %/an, 4 places, choisie parmi "
                "9 réglages) **confirmée sur 42 jours jamais regardés : +0,40 % du capital, +0,01 % à coûts "
                "doublés** ; sur les 282 jours d'avant : +2,53 %/an [+0,60 ; +4,52] à 99 %, +4,45 %/an "
                "[+1,62 ; +7,09] sur la moitié jamais utilisée pour choisir, pire baisse −0,22 %, Sharpe "
                "dégonflé 0,93 à 1,00 pour 9 essais, **probabilité de sur-ajustement 5,5 à 10,7 %**. En dollars : "
                "2,5 à 4,5 USD par an pour 100 USD. Suivi en avant papier jugé le 29/12/2026",
        date="2026-07-13",
        condition_de_reouverture="preuve historique conservée; carry est actuellement "
                                 "DISABLED_BY_SCOPE et ce registre ne l'active pas. Toute "
                                 "réévaluation exige une réactivation explicite du scope "
                                 "canonique et de nouvelles preuves causales. **Décision de Florent du "
                                 "2/12/2026 (11:44)** : le portage et le dépôt HLP sont candidats officiels "
                                 "du compte PAPER de 100 USD, promus seulement si leur suivi en avant passe "
                                 "(règle gelée : ≥ 28 jours à partir du 3/12, net > 0 aux coûts mesurés et "
                                 "doublés) ; le périmètre du MOTEUR reste Copy-Vault seul, aucun ancien "
                                 "pipeline de carry n'est réactivé "
                                 "(docs/audit/CANDIDATS_OFFICIELS_DU_COMPTE_PAPIER.md)",
        mots_cles=("carry", "delta neutre", "funding", "basis", "spot perp"),
        ou_verifier="funding/delta_neutral_carry.py + backtesting/carry_backtest.py"),

    Loi(cle="portage_purr_marge_de_securite",
        titre="Portage PURR (jeton acheté, contrat vendu) : sans levier ne suffit pas, il faut une marge double",
        verdict=VERDICT_LIMITE,
        chiffre="toute l'histoire (754 jours, 4/11/2024 → 2/12/2026), bougies officielles de 4 h, funding "
                "officiel, recalage à 30 %, coûts 30,5 pb par recalage. **Marge simple (capital 2× le "
                "notionnel) : 3 liquidations** (12 et 14/12/2024, 19/01/2025 ; +104,5 % en une bougie de "
                "4 h), net +2,9 %/an du capital, IC 95 % [−14,2 ; +15,8], pire baisse −20,1 %, Sharpe "
                "dégonflé 0,03. **Marge double (capital 3×) : 0 liquidation**, marge minimale 39,1 % "
                "(limite 16,7 %), net **+10,2 %/an du capital, IC 95 % [+6,9 ; +14,2]**, pire baisse "
                "−1,4 %, Sharpe 2,8, dégonflé 0,96 (37 paires regardées) à 0,83 (358 contrats) ; sur les "
                "12 derniers mois +6,5 %/an [+3,9 ; +9,2]. Référence HYPE, marge simple : 0 liquidation, "
                "+9,4 %/an [+6,9 ; +12,8] sur 723 jours, +4,8 %/an [+4,0 ; +5,6] sur 12 mois, pire baisse "
                "−0,4 %. Surapprentissage du réglage (9 réglages, 12 870 découpages) : 24,9 %. La simulation "
                "horaire du 1/12 (« 9-10 %/an, 0 liquidation ») ne couvrait que 14 mois calmes",
        date="2026-12-02",
        condition_de_reouverture="28 jours de suivi en avant avec la marge double (net rapporté à 3× le "
                                 "notionnel) au-dessus de zéro et de la référence HYPE ; ou des prix plus fins "
                                 "que 4 h sur les pointes de décembre 2024 et janvier 2025",
        mots_cles=("purr",),
        ou_verifier="runtime/reports/copy_vault_quant_lab/facteurs_marche/portage_elargi/"
                    "PURR_RISQUE_4H_2026-12-02.json et PURR_MARGE_DOUBLE_GEL_EXPLORATOIRE_2026-12-02.json "
                    "(code : provenance/purr_risque_4h.py)"),

    Loi(cle="arbitrage_cross_venue",
        titre="Arbitrer une dislocation de prix Hyperliquid ↔ Binance",
        verdict=VERDICT_LIMITE,
        # 🔴 22/07 (soir) — VERDICT CORRIGE, DEMANDE DE FLO (« ne ferme aucune porte »). Mon
        # erreur : j'avais mesure la POPULATION de signaux (−131 $, y compris ceux que le moteur
        # REFUSE) et conclu REFUTE. Mais le moteur ne trade pas la population : il trade le
        # SOUS-ENSEMBLE FILTRE. Mesure du ledger reel : **15 trades, 13 GAGNANTS, +0,54 $**. Les
        # 2 seuls perdants sont MKR (ecart fige), que la porte de vivacite bloque desormais.
        # Le sous-ensemble gate est POSITIF. La population moyenne est negative — les deux sont
        # vrais, et c'est justement le travail des portes de separer les deux. LIMITE, pas
        # REFUTE : reel et positif jusqu'ici, mais l'echantillon est petit. Porte OUVERTE.
        chiffre="**réalisé PAPER : +0,54 $ sur 15 trades, 13 gagnants / 2 perdants** (les 2 "
                "perdants = MKR figé, désormais bloqué par la porte de vivacité). La population "
                "moyenne des signaux est négative (coût all-in 16 bps > convergence ~3,4 bps), "
                "MAIS le moteur ne trade que le sous-ensemble filtré (vivacité + convergence "
                "capturée) et ce sous-ensemble est positif. Échantillon petit — à confirmer",
        date="2026-07-22",
        condition_de_reouverture="RESTE OUVERTE : accumuler plus de trades GATÉS (pas la "
                                 "population) et vérifier que le profit factor tient au-dessus "
                                 "de 1 sur ≥ 50 trades. Le sous-ensemble filtré est ce qui "
                                 "compte, jamais la population brute que le moteur refuse",
        mots_cles=("arbitrage", "dislocation", "cross venue", "binance", "ecart de prix",
                   "gate", "sous-ensemble"),
        ou_verifier="ledger arbitrage (13/15 gagnants) + backtesting/arb_backtest.py"),

    Loi(cle="zscore_au_plancher",
        titre="Le z-score du funding comme signal de taille",
        verdict=VERDICT_REFUTE,
        chiffre="corrélation −0,596 entre le facteur de taille et le rendement net : on "
                "finançait le PLUS les coins les MOINS rentables. Au plancher protocolaire, "
                "tous les coins sont au même taux par construction — le z-score y mesure du bruit",
        date="2026-07-21",
        condition_de_reouverture="un funding franchement AU-DESSUS du plancher (le garde du "
                                 "plancher réactive alors le z-score automatiquement)",
        mots_cles=("z-score", "zscore", "facteur taille", "sizing funding", "spike funding"),
        ou_verifier="funding/carry_optimizer.py:facteur_zscore + carry_allocation_nette.py"),

    Loi(cle="frais_des_marches_en_mode_growth",
        titre="Un aller-retour sur les contrats d'actions, d'indices et de matières premières en mode « growth » "
              "coûte 2,7 pb, pas 12",
        verdict=VERDICT_LIMITE,
        chiffre="barème officiel d'Hyperliquid (page « Fees », relue le 2/12/2026) : le mode « growth » des contrats "
                "déployés par des tiers retire 90 % des frais. Vérifié sur les fills des leaders (13 → 21/11/2026, "
                "rapport entre le taux payé sur le marché et le taux du MÊME leader sur les cryptos) : **121 marchés "
                "à exactement 0,20** (96 `xyz:`, 14 `io:`, 11 `para:`), soit **0,9 pb par jambe au preneur et 0,3 pb "
                "en passif pour un compte neuf** ; 5 marchés à exactement 2,00 (GOLD, MSTR, BMNR, STRC, PURRDAT : "
                "l'or et les produits adossés à des cryptos n'y ont pas droit). Écart acheteur-vendeur moyen payé : "
                "0,9 pb (132 000 trades simulés, entrée refusée au-delà de 3 pb). **Coût total mesuré : 2,7 pb**, "
                "contre 9,2 à 12 pb sur les cryptos. Le rejeu du labo applique 4,5 pb par jambe à tous les marchés "
                "et ne voit aucun signal sur ceux-ci (la famille `position` du coffre ne les couvre pas)",
        date="2026-12-02",
        condition_de_reouverture="aucune — fait de coût. À re-mesurer si un déployeur change de mode (30 jours de "
                                 "délai par marché) ; reste à porter au rejeu un barème PAR MARCHÉ et à collecter "
                                 "les positions de ces marchés",
        mots_cles=("mode growth", "frais réduits", "contrats d'actions", "hip-3", "frais par marché"),
        ou_verifier="tools/marches_frais_reduits.py (runtime/reports/copy_vault_quant_lab/marches_frais_reduits/TABLE_DES_FRAIS.json)"),

    Loi(cle="copy_marches_a_frais_reduits",
        titre="Copier (ou inverser) un signal de leader sur les marchés à frais réduits, 5 à 60 minutes, au preneur",
        verdict=VERDICT_REFUTE,
        chiffre="398 520 signaux (13 → 29/11/2026, 105 leaders, 121 marchés), 244 421 mesurés aux vraies cotations, "
                "protocole écrit avant de lire un prix : mouvement dans le sens du leader **+0,1 pb** à 5, 15, 30 et "
                "60 min (+0,2 à +0,9 pb après un ordre ≥ 10 000 USD), pour un coût de 2,7 pb ; net suivre "
                "**−2,7 [−2,9 ; −2,5] pb** à 5 min, inverser −2,9 [−3,1 ; −2,7] ; confirmation −2,8 / −3,4. "
                "**0 case retenue sur 24** (tous, gros ordres, trois leaders d'accord × 4 durées × 2 sens). Ce n'est "
                "pas le coût qui tue la copie : c'est l'absence de mouvement après le signal, ici comme sur les "
                "cryptos",
        date="2026-12-02",
        condition_de_reouverture="un mouvement moyen après l'entrée d'au moins 3 pb sur ≥ 1 000 grappes de jours "
                                 "neufs ; ou des fills de ces marchés reçus en direct (aujourd'hui : interrogation "
                                 "périodique, retard médian de 2 à 3 minutes)",
        mots_cles=("copier les leaders sur les marchés à frais réduits", "copier sur les contrats d'actions",
                   "copie sur xyz", "copier les leaders sur xyz"),
        ou_verifier="tools/marches_frais_reduits.py (runtime/reports/copy_vault_quant_lab/marches_frais_reduits/MARCHES_FRAIS_REDUITS_RESULTAT.json)"),

    Loi(cle="retour_apres_mouvement_rapide",
        titre="Traiter contre un mouvement rapide (≥ 10 pb en cinq minutes) et attendre que le prix revienne, au "
              "preneur",
        verdict=VERDICT_LIMITE,
        chiffre="marchés à frais réduits, 13 → 29/11/2026, vraies cotations, écrit d'avance : 569 994 déclencheurs "
                "sur le prix seul et 165 846 aux instants des signaux de leaders. **Le prix revient** : brut du "
                "retour de +1,0 à +6,6 pb selon la durée (15, 30, 60 min) et le seuil (10, 20 pb), positif dans 22 "
                "lignes de période sur 24 ; traiter DANS le sens du mouvement est toujours pire (−3,1 à −8,6 pb). "
                "Mais le coût au preneur vaut 2,9 à 4 pb : net de −5 à +2 pb, **0 case retenue sur 24** ; meilleure "
                "ligne (instants des leaders, ≥ 20 pb, 60 min) : +2,1 [−1,2 ; +5,3] pb puis −3,7 en confirmation. "
                "Même régularité que sur 24 cryptos le 29/11/2026 (retour de 4 à 6 pb pour 11 pb de coût). Relue par "
                "séance (24 tests de plus) : rien hors séance américaine ; en séance, aux instants des leaders, "
                "≥ 20 pb à 30 min : **+11,0 [+4,3 ; +17,6] pb en découverte puis −8,0 [−12,1 ; −4,2] en "
                "confirmation** — le signe s'inverse d'une période à l'autre",
        date="2026-12-02",
        condition_de_reouverture="un coût d'aller-retour sous 1,5 pb sur ces marchés, ou un retour brut d'au moins "
                                 "6 pb stable sur deux périodes de jours neufs",
        mots_cles=("contre un mouvement rapide", "retour après un mouvement", "que le prix revienne",
                   "fader un mouvement"),
        ou_verifier="tools/retour_apres_mouvement.py (runtime/reports/copy_vault_quant_lab/marches_frais_reduits/RETOUR_APRES_MOUVEMENT_RESULTAT.json) ; "
                    "tools/poussee_des_leaders.py"),

    Loi(cle="liquidite_passive_contre_un_mouvement",
        titre="Poser un ordre passif contre un mouvement rapide pour capter le retour (marchés à frais réduits)",
        verdict=VERDICT_REFUTE,
        chiffre="le dollar passif MOYEN qui s'oppose à un mouvement ≥ 20 pb gagne **+2,3 [+0,6 ; +4,0] puis "
                "+5,5 [+3,7 ; +7,4] pb** en 30 minutes, sortie au marché et frais compris (58 marchés, 13 → "
                "29/11/2026) : seule case positive des 69 tests de la soirée, et c'est une BORNE HAUTE. **En fin "
                "de file** (un ordre au meilleur prix à la fin de la minute du mouvement, servi seulement si les "
                "agresseurs traitent en moyenne au-delà de son prix, et servi à son prix ; 252 757 ordres posés, "
                "33,7 % servis) : **−5,0 [−7,2 ; −2,9] puis −4,3 [−6,6 ; −1,9] pb**, 0 case sur 12. Quand le niveau "
                "est traversé, le prix continue de 8 à 14 pb dans la minute avant de revenir. Sans condition, le "
                "dollar passif vaut +0,4 à +0,6 pb au milieu de fourchette : ses frais",
        date="2026-12-02",
        condition_de_reouverture="un simulateur de cotation continue (transactions et cotations une à une) montrant "
                                 "un net positif pour un ordre recoté chaque seconde, PUIS un test en avant ; une "
                                 "moyenne du dollar passif ne suffit jamais",
        mots_cles=("ordre passif contre un mouvement", "fournir la liquidité sur les marchés à frais réduits",
                   "celui d'en face", "capter le retour"),
        ou_verifier="tools/liquidite_frais_reduits.py + tools/fin_de_file_frais_reduits.py "
                    "(runtime/reports/copy_vault_quant_lab/marches_frais_reduits/LIQUIDITE_FRAIS_REDUITS_RESULTAT.json, FIN_DE_FILE_RESULTAT.json)"),

    Loi(cle="note_d_un_essai_par_trade",
        titre="Classer les essais du moteur par leur gain en dollars par jour, pour choisir les essais suivants",
        verdict=VERDICT_REFUTE,
        chiffre="370 essais notés (campagnes des corpus du 19 au 29/11 et du 19/11 au 01/12/2026) : le lien de rang "
                "entre l'estimation prudente du gain par jour et les dollars traités par jour vaut **−0,53** dans "
                "chacune. Le meilleur quart traite 1 068 et 1 272 USD par jour, les autres 1 698 et 2 185, pour "
                "presque la même perte par trade (−13,6 et −13,9 pb contre −15,6 et −15,4). Apprendre sur les "
                "dollars du jour, c'est apprendre à moins jouer. Même piège, mesuré le même soir, avec la « mise "
                "ajustée à la volatilité » (mise réelle de 0,5 à 1,5 fois la mise réglée) : −12,5 pb par trade sans, "
                "−17,5 pb avec la cible la plus haute — la perte grossit avec la mise, le trade ne vaut ni plus ni "
                "moins",
        date="2026-12-02",
        condition_de_reouverture="un essai dont le résultat PAR TRADE est positif : ce jour-là seulement les "
                                 "dollars par jour redeviennent le bon objectif. D'ici là un essai se note par "
                                 "trade (points de base de la mise, au moins 30 trades), à taille de mise égale",
        mots_cles=("classer les essais par dollars", "apprendre sur les dollars par jour",
                   "optimiser le gain par jour des essais", "optimiser l'estimation prudente"),
        ou_verifier="src/hl_observer/backtesting/copy_vault_labo_apprenant.py:pb_par_trade + tools/labo_cerveau.py"),

    Loi(cle="reglages_du_moteur_et_resultat_par_trade",
        titre="Trouver, en réglant les vingt paramètres du moteur Copy-Vault, un réglage où chaque trade rapporte "
              "plus qu'il ne coûte",
        verdict=VERDICT_LIMITE,
        chiffre="370 essais notés sur deux corpus (19 → 29/11 et 19/11 → 01/12/2026) : chaque trade perd **−15,0 pb "
                "de la mise** en médiane (quartiles −17,3 et −12,8 ; meilleur essai d'au moins 100 trades : −6,2 pb ; "
                "un seul essai positif, +0,1 pb sur 50 trades). C'est le coût d'un aller-retour (12 pb de frais, "
                "plus l'écart) : le brut est nul. Sur les 192 essais du second corpus, valeurs voisines regroupées "
                "et écart comparé à 200 mélanges au hasard des mêmes notes, **un seul réglage sur 17 a un effet "
                "net** : la durée — tenir 30 minutes à 1 heure perd PLUS (−21,4 pb, 25 essais notés) que tenir 15 "
                "minutes ou moins (−14,6 à −15,1 pb). Exploratoire, sur les jours d'apprentissage ; ni le stop, ni "
                "la prise de gain, ni la taille minimale de l'ordre du leader ne changent ce que vaut un trade",
        date="2026-12-02",
        condition_de_reouverture="un essai d'au moins 100 trades au résultat par trade positif, retrouvé sur un "
                                 "corpus de jours neufs. Le cerveau du labo cherche dans cette direction lot après "
                                 "lot et l'écrit dans docs/labo/CARNET_DU_LABO.md ; à défaut, il faut un signal "
                                 "dont le brut dépasse 12 pb, ou des marchés dont l'aller-retour coûte moins",
        mots_cles=("optimiser les vingt réglages", "régler les paramètres du moteur", "réglages du moteur copy-vault",
                   "résultat par trade des essais"),
        ou_verifier="tools/labo_cerveau.py (docs/labo/CARNET_DU_LABO.md, docs/labo/MEMOIRE_DU_LABO.json)"),

    Loi(cle="funding_en_coupe_contrats_d_actions",
        titre="Vendre les contrats d'actions au funding le plus élevé et acheter ceux au funding le plus bas, à "
              "montants égaux (bourse « xyz »)",
        verdict=VERDICT_LIMITE,
        chiffre="protocole écrit avant tout rendement (3/12/2026, 00:43), 234 jours (9/04 → 29/11/2026), 48 à 125 "
                "contrats, douze cases (signal de 1, 3 ou 7 jours × tiers ou cinquième × tenue de 1 ou 7 jours), "
                "frais de 2,5 pb par côté : **0 case retenue sur 12**. Découverte (136 premiers jours) : le funding "
                "rapporte bien +2,9 à +6,6 pb par jour, le prix en reprend 0,6 à 7,8 ; net de −3,8 à +4,5 pb par "
                "jour, intervalles à cheval sur zéro. Confirmation (92 derniers jours) : +9,7 à +20,3 pb par jour, "
                "mais ce gain vient du PRIX (+18 pb pour +3,6 de funding) : le portefeuille vend surtout des titres "
                "à effet de levier sur les semi-conducteurs, qui ont chuté en octobre-novembre. **Défaut de données "
                "trouvé** : le panneau ne corrige pas les fractionnements d'actions (SNDK le 20/11 : 755 → 92, "
                "indice compris ; KIOXIA le 28/9) ; ajustements neutralisés, hors protocole : découverte −0,2 pb "
                "par jour, confirmation +11,9 en moyenne (médiane de −1,4 à +9,2 selon la case)",
        date="2026-12-03",
        condition_de_reouverture="un suivi en avant d'au moins 90 jours neufs, fractionnements corrigés, dont la "
                                 "borne basse du net par jour est au-dessus de zéro pour la MOYENNE des douze cases "
                                 "(aucune case choisie après coup) ; et un net qui vienne du funding, pas d'un "
                                 "pari de secteur",
        mots_cles=("contrats d'actions au funding le plus", "funding en coupe", "portage transversal du funding",
                   "vendre le funding élevé"),
        ou_verifier="tools/funding_transversal.py (runtime/reports/copy_vault_quant_lab/facteurs_marche/funding_transversal/FUNDING_TRANSVERSAL_RESULTAT.json)"),

    Loi(cle="copy_salves_preneuses_sans_delai_frais_reduits",
        titre="Suivre (ou contrer) SANS DÉLAI la salve agressive d'un leader sur les marchés à frais réduits "
              "(actions, indices, matières premières en mode « growth »)",
        verdict=VERDICT_REFUTE,
        chiffre="protocole écrit avant tout regard (3/12/2026, 15:51), un seul regard : 106 757 salves dont le "
                "premier fill est preneur (signaux gelés le 2/12), 55 702 mesurées sur les cotations du coffre à "
                "l'heure de la bourse ; entrée 2 s après le premier fill — BORNE HAUTE, nous les voyons 153 s après "
                "en médiane. **0 case retenue sur 12** : net de −2,1 à −3,2 pb par trade en suivant, −2,8 à −4,5 en "
                "contrant, à 1, 5 et 15 minutes, découverte (13-21/11) comme confirmation (22-29/11). Le prix bouge "
                "de **+2,2 pb dans le sens du leader dès son propre ordre**, puis plus du tout jusqu'à 5 minutes "
                "(+2,2 à 0 s, 15 s, 60 s, 153 s, 300 s) : l'ordre emporte son effet, rien ne le suit",
        date="2026-12-03",
        condition_de_reouverture="une mesure à l'instant même du fill (cotations à la seconde) montrant un "
                                 "mouvement APRÈS l'entrée dont la borne basse dépasse l'écart et les frais ; la "
                                 "vitesse ne suffit pas : à 2 s, il ne reste rien à prendre",
        mots_cles=("salves preneuses sans délai", "copier vite sur les marchés à frais réduits",
                   "collecte en direct des marchés hip-3 pour copier", "suivre sans délai"),
        ou_verifier="tools/salves_preneuses_sans_delai.py (runtime/reports/copy_vault_quant_lab/marches_frais_reduits/sans_delai/SANS_DELAI_RESULTAT.json)"),

    Loi(cle="livre_funding_inverse_multi_horizons",
        titre="Acheter les contrats au funding le plus élevé et vendre ceux au funding le plus bas (livre « inversé » "
              "à cinq horizons, de 24 heures à 14 jours, en 8 tranches)",
        verdict=VERDICT_REFUTE,
        chiffre="protocole v2 gelé le 14/11/2026 avant tout regard (empreinte f42302da…), jugé UNE fois le 3/12/2026 "
                "par son juge à configuration figée, décisions à partir du 15/11 : 382 marchés de funding, coût "
                "preneur mesuré 17,3 pb par jambe, les 5 horizons jugeables. Portefeuille complet sur 436 instants : "
                "**brut −36,2 %/an, repli 11,44 %, levier 1,72× → −0,60 $/jour sur 350 $** (cible 5 $ ; attendus "
                "écrits d'avance +3,78 / +4,56 / +5,19). Les +43 %/an mesurés sur 211 jours d'historique ne se sont "
                "pas reproduits. Réserve : l'univers est passé de 90 marchés au gel à 382",
        date="2026-12-03",
        condition_de_reouverture="un NOUVEAU protocole écrit avant tout regard (univers fixé à l'avance, coût, "
                                 "horizons), jugé sur une fenêtre jamais regardée d'au moins 30 jours ; ne jamais "
                                 "rejuger celui-ci en changeant l'univers ou les horizons",
        mots_cles=("livre de funding inversé", "long funding élevé short funding bas", "encombrement du positionnement",
                   "5 usd par jour", "carry transversal inverse"),
        ou_verifier="tools/juger_preenregistrement.py (docs/PREENREGISTREMENT_5USD_V2.md ; "
                    "runtime/reports/livre_funding_inverse_v2/JUGEMENT_20261203T171811.txt)"),

    Loi(cle="copy_combinaison_des_circonstances",
        titre="Laisser un modèle apprendre la COMBINAISON des circonstances d'un signal de leader (taille, élan, "
              "écart, carnet, accord entre leaders, source, sens, heure, coin) pour suivre ou inverser, au preneur",
        verdict=VERDICT_REFUTE,
        chiffre="pré-enregistré le 4/12/2026 à 15:49:35 (empreinte 63967cd7…) avant de construire les données, "
                "mesuré UNE fois : 67 050 signaux du 19/11 au 01/12/2026, régression pénalisée sur 12 indices connus à "
                "l'entrée et leurs 21 produits deux à deux, apprise jour après jour sur le seul passé, trade seulement "
                "si la prévision dépasse le coût estimé + 3 pb. **Net moyen par trade : 5 min −57,5 pb (179 trades) ; "
                "15 min −21,9 pb (1 329) ; 30 min −7,4 pb (9 342) ; 60 min −27,0 pb (6 898)**, bornes basses toutes "
                "négatives. Les prévisions les plus sûres sont les pires trades : le modèle prend du bruit pour un "
                "signal. Combiner les circonstances ne fait pas mieux que les tester une à une (0 case sur 112)",
        date="2026-12-04",
        condition_de_reouverture="un indice NOUVEAU, connu à l'entrée et absent de cette liste (pas une autre "
                                 "forme du même modèle sur les mêmes jours), ou un coût d'aller-retour passif "
                                 "MESURÉ sous 5 pb ; nouveau pré-enregistrement, jours jamais regardés",
        mots_cles=("combinaison des circonstances", "modèle sur les signaux", "méta-étiquetage", "apprentissage "
                   "automatique copy", "ridge interactions", "filtre multivarié des signaux"),
        ou_verifier="tools/combinaison_des_circonstances.py (runtime/labo_deux_phases_20261201_230653/"
                    "COMBINAISON_PREENREGISTREMENT.json et COMBINAISON_RESULTAT.json)"),

    Loi(cle="liquidite_passive_recotee_chaque_seconde",
        titre="Poser un ordre passif contre un mouvement rapide en le RÉAJUSTANT chaque seconde (simulation continue, "
              "transaction par transaction, marchés à frais réduits)",
        verdict=VERDICT_REFUTE,
        chiffre="pré-enregistré le 4/12/2026 à 17:01:32 avant toute lecture ; 60 marchés io:/xyz:, 13 → 29/11/2026. "
                "Ordre de 350 USD au meilleur prix du côté qui s'oppose au mouvement (≥ 10 ou ≥ 20 pb en 5 min, écart ≤ 3 pb), "
                "réajusté chaque seconde 60 s, en fin de file ; servi à son prix seulement si les agresseurs traitent "
                "STRICTEMENT au-delà pour ≥ 350 USD ; sortie au marché, frais 0,3 + 0,9 pb. **16 000 à 24 000 ordres servis "
                "par période : net −1,1 à −4,7 pb en découverte (bornes basses −2,9 à −5,3), −1,2 à −6,9 pb en "
                "confirmation ; 0 case sur 6.** Suivre le prix ne sauve pas l'ordre posé : il est servi quand le mouvement "
                "continue. (Une première lecture, qui sautait le JSON compact des jours récents, a été invalidée et gardée "
                "sous un nom explicite.)",
        date="2026-12-04",
        condition_de_reouverture="une file d'attente OBSERVÉE (position réelle dans le carnet, pas supposée) ou un "
                                 "rabais de frais pour l'ordre posé ; nouveau pré-enregistrement, jours jamais regardés",
        mots_cles=("ordre passif recoté", "cotation continue", "maker contre un mouvement", "retour à la moyenne passif", "file d'attente"),
        ou_verifier="tools/cotation_continue_contre_un_mouvement.py (runtime/reports/copy_vault_quant_lab/"
                    "marches_frais_reduits/cotation_continue/COTATION_CONTINUE_RESULTAT.json)"),
)

_PAR_CLE = {l.cle: l for l in LOIS}


def loi(cle: str) -> Loi | None:
    return _PAR_CLE.get(str(cle))


def par_verdict(verdict: str) -> tuple[Loi, ...]:
    return tuple(l for l in LOIS if l.verdict == verdict)


def chercher(texte: str) -> tuple[Loi, ...]:
    """Les lois qui concernent `texte` (idée, titre de piste, nom de module).

    Sert au moment le plus utile : quand une idée est PROPOSÉE. Retourne les lois par
    verdict le plus contraignant d'abord — on veut voir « déjà réfuté » avant « confirmé ».
    """
    t = " " + str(texte or "").lower() + " "
    touchees = [l for l in LOIS if any(m in t for m in l.mots_cles)]
    ordre = {VERDICT_REFUTE: 0, VERDICT_LIMITE: 1, VERDICT_CONFIRME: 2}
    return tuple(sorted(touchees, key=lambda l: (ordre[l.verdict], l.date)))


def avertissement(texte: str) -> str | None:
    """Une phrase à afficher quand une idée retombe sur une loi déjà mesurée. None sinon.
    Ce n'est PAS un interdit : c'est le chiffre à battre, et la donnée qui rouvrirait le dossier."""
    touchees = [l for l in chercher(texte) if l.verdict != VERDICT_CONFIRME]
    if not touchees:
        return None
    l = touchees[0]
    return ("déjà mesuré le %s — %s : %s. Pour rouvrir : %s (voir %s)"
            % (l.date, l.titre, l.chiffre, l.condition_de_reouverture, l.ou_verifier or "le dépôt"))


def markdown() -> str:
    """Le registre en Markdown — SOURCE UNIQUE. `docs/LOIS_MESUREES.md` est généré d'ici :
    une loi recopiée à la main finirait par diverger de celle qui est testée."""
    icones = {VERDICT_REFUTE: "🔴", VERDICT_LIMITE: "🟠", VERDICT_CONFIRME: "🟢"}
    l = ["# Les lois mesurées — ce que NOS chiffres ont déjà tranché", "",
         "> Généré depuis `src/hl_observer/research/lois_mesurees.py` (source unique).",
         "> Une loi n'est pas un interdit de penser : c'est un **chiffre à battre**, avec la",
         "> **donnée** qui justifierait de rouvrir le dossier. Un argument neuf ne suffit pas.",
         "> Les verdicts de mesure sont historiques; l'autorité `active_scope` décide de l'exécution.",
         "> Carry et les autres familles désactivées restent `DISABLED_BY_SCOPE` ici.", ""]
    for v, titre in ((VERDICT_REFUTE, "Réfuté par la mesure"),
                     (VERDICT_LIMITE, "Réel mais insuffisant en l'état"),
                     (VERDICT_CONFIRME, "Mesure positive historique — sans autorisation d'exécution")):
        lois = par_verdict(v)
        if not lois:
            continue
        l += ["## %s %s (%d)" % (icones[v], titre, len(lois)), ""]
        for x in lois:
            l += ["### %s — `%s`" % (x.titre, x.cle), "",
                  "- **le chiffre** : %s" % x.chiffre,
                  "- **mesuré le** : %s" % x.date,
                  "- **pour rouvrir** : %s" % x.condition_de_reouverture,
                  "- **où vérifier** : `%s`" % (x.ou_verifier or "—"), ""]
    l += ["---", "",
          "**Sécurité : 0 ordre réel · 0 argent réel · 0 clé privée · 0 signature · "
          "0 dépôt/retrait.**", ""]
    return "\n".join(l)


__all__ = ["Loi", "LOIS", "VERDICTS", "VERDICT_REFUTE", "VERDICT_CONFIRME", "VERDICT_LIMITE",
           "loi", "par_verdict", "chercher", "avertissement", "markdown"]
