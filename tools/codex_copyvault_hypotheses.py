"""Prépare des propositions Copy-Vault à examiner avant enregistrement, sans lancer de stratégie."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.research.hypothesis_ledger import load_records, novelty_score, validate_record  # noqa: E402

# Chaque ligne décrit un mécanisme distinct, ses observations et son test de réfutation.
# Les seuils éventuels sont appris sur TRAIN puis gelés avant les périodes inédites.
PROPOSITIONS = (
    ("persistance", "Une persistance récente du markout net du leader peut distinguer le talent durable.",
     ["leader_fills", "received_at", "l2"], "Estimer sur les seules sorties connues avant le signal.",
     "Comparer aux leaders sans filtre sur les mêmes jours futurs."),
    ("deterioration", "Une dégradation récente du markout net peut annoncer la fin du signal du leader.",
     ["leader_fills", "received_at", "l2"], "Comparer fenêtres récente et ancienne closes avant la décision.",
     "Rejeter si suspendre la copie ne réduit pas les pertes nettes face au témoin."),
    ("retard", "Un signal dont le prix a déjà évolué pendant la réception peut être moins copiable.",
     ["leader_fills", "received_at", "bbo"], "Mesurer le déplacement entre événement et réception observée.",
     "Comparer le filtre à la copie immédiate admissible après réception, à coûts identiques."),
    ("profondeur", "Une profondeur insuffisante au prix disponible peut absorber l'avantage du leader.",
     ["leader_fills", "received_at", "l2"], "Estimer le coût à taille PAPER sur le carnet disponible à décision.",
     "Rejeter si le filtre ne dépasse pas le témoin après coûts sur jours inédits."),
    ("pression", "Le flux de carnet récent peut distinguer confirmation et épuisement d'une ouverture copiée.",
     ["leader_fills", "l2_events", "received_at"], "Calculer le déséquilibre des événements de carnet avant décision.",
     "Comparer à la même politique sans pression et à des signaux décalés placebo."),
    ("file", "Un déséquilibre de file peut expliquer une réaction différente après une ouverture du leader.",
     ["leader_fills", "bbo_sizes", "received_at"], "Mesurer les tailles au meilleur bid et ask avant décision.",
     "Rejeter si le gain net incrémental disparaît hors échantillon."),
    ("convergence", "Des ouvertures concordantes de leaders peu corrélés peuvent mieux informer la copie.",
     ["leader_fills", "leader_identity", "received_at", "l2"], "Compter les leaders distincts reçus dans une fenêtre passée.",
     "Comparer à un seul leader et à un consensus corrigé des corrélations."),
    ("redondance", "Des leaders historiquement synchronisés peuvent surestimer le consensus apparent.",
     ["leader_fills", "leader_identity", "received_at"], "Estimer les corrélations sur TRAIN et geler les groupes.",
     "Comparer le vote par groupe au vote brut à exposition identique."),
    ("renforcement", "Un renforcement progressif peut contenir plus d'information qu'une ouverture isolée.",
     ["leader_fills", "positions", "received_at", "l2"], "Agréger uniquement les fills déjà reçus avant le seuil.",
     "Comparer aux ouvertures isolées en tenant compte des coûts et du nombre de signaux."),
    ("reduction", "Une réduction observée du leader peut fournir une meilleure règle de sortie.",
     ["leader_fills", "positions", "received_at", "l2"], "Déclencher la sortie PAPER après réception de la réduction.",
     "Comparer à une sortie temporelle gelée avec carnet de sortie disponible."),
    ("reaction", "Une réaction déjà forte du marché peut épuiser le signal d'ouverture.",
     ["leader_fills", "bbo", "received_at"], "Mesurer le mouvement causal jusqu'à la réception du signal.",
     "Comparer au filtre absent sur jours inédits avec latence identique."),
    ("spread", "Un spread élevé à réception peut annuler le gain brut de certaines copies.",
     ["leader_fills", "bbo", "received_at", "fees"], "Mesurer le spread et les frais observables à décision.",
     "Comparer le PnL net du filtre au témoin et à l'abstention."),
    ("volatilite", "La volatilité passée peut modifier la durée utile d'un signal de leader.",
     ["leader_fills", "bbo", "received_at"], "Estimer la volatilité sur une fenêtre strictement passée.",
     "Comparer les durées gelées par régime à une durée fixe après coûts."),
    ("taille_relative", "Une décision importante relativement aux habitudes du leader peut être plus informative.",
     ["leader_fills", "leader_identity", "received_at", "l2"], "Comparer le montant reçu à la distribution passée du leader.",
     "Comparer au signal sans taille relative avec les mêmes limites de capital."),
    ("actif", "Un leader peut être copiable sur certains actifs seulement.",
     ["leader_fills", "leader_identity", "l2", "received_at"], "Estimer par couple leader-actif sur TRAIN avec support minimal.",
     "Comparer au score global du leader sur des jours et actifs tenus à l'écart."),
    ("financement", "Le coût de financement observé peut rendre une copie longue non rentable.",
     ["leader_fills", "funding_settlements", "l2", "received_at"], "Utiliser le taux connu à décision et comptabiliser les règlements.",
     "Comparer les décisions de copie avec et sans coût de financement, puis juger le net complet."),
    ("capacite", "Des signaux simultanés peuvent se disputer le capital disponible de 100 USD.",
     ["leader_fills", "received_at", "l2", "portfolio_ledger"], "Classer les signaux concurrents avec score appris sur TRAIN.",
     "Comparer au premier signal admissible, à capital, frais et exposition identiques."),
    ("fraicheur", "Une série de petits fills récents peut différer d'un seul fill de même montant.",
     ["leader_fills", "received_at", "l2"], "Comparer le nombre de fills déjà reçus à montant total identique.",
     "Rejeter si le gain net ne se répète pas après contrôle de la durée d'agrégation."),
)


# Les caractéristiques utilisent uniquement les observations disponibles avant le signal.
PROPOSITIONS_DOCUMENTEES = (
    ("reconstitution", "La vitesse de reconstitution de la profondeur après un choc passé peut distinguer les copies encore exécutables.",
     ["leader_fills", "l2_events", "received_at"],
     "Mesurer la reconstitution sur des chocs entièrement observés avant la décision. S'abstenir si le carnet est discontinu.",
     "Comparer au filtre de profondeur statique sur les mêmes jours futurs, coûts et latences identiques.",
     "https://arxiv.org/abs/1708.02715"),
    ("epuisement_cote", "Une déplétion persistante du côté consommé peut modifier le coût d'entrée d'une copie.",
     ["leader_fills", "l2_events", "received_at"],
     "Mesurer la baisse et le retour de profondeur par côté sur une fenêtre passée, avec continuité vérifiée.",
     "Comparer à la profondeur instantanée à taille et frais identiques sur jours inédits.",
     "https://arxiv.org/abs/1011.6402"),
    ("selection_adverse", "Un coût de sélection adverse récent et observable peut aider à écarter des copies après des mouvements rapides.",
     ["leader_fills", "bbo", "received_at", "fees"],
     "Estimer les markouts uniquement sur les épisodes dont la fenêtre est close avant le signal courant.",
     "Comparer au filtre sans markout sur périodes futures appariées, après coûts et délais observés.",
     "https://business.columbia.edu/sites/default/files-efs/pubfiles/25461/queue-value-2016.pdf"),
    ("impact_transitoire", "Une réaction de prix déjà partiellement résorbée avant réception peut signaler un impact transitoire.",
     ["leader_fills", "bbo", "received_at"],
     "Mesurer le trajet passé du prix jusqu'à la réception, sans utiliser le retour futur dans le signal.",
     "Comparer à un filtre utilisant seulement le déplacement final sur les mêmes jours après coûts.",
     "https://arxiv.org/abs/2004.08290"),
    ("trajectoire", "Deux mouvements de même amplitude peuvent avoir des coûts différents selon le chemin de liquidité observé.",
     ["leader_fills", "l2_events", "bbo", "received_at"],
     "Mesurer la variation du spread et de la profondeur dans la fenêtre passée, en exigeant des observations continues.",
     "Comparer à la volatilité et au spread instantanés avec ablation des mesures de trajet sur jours inédits.",
     "https://arxiv.org/abs/1708.02715"),
    ("delai_sensibilite", "Une copie sensible au délai de réception peut perdre son avantage avant une entrée réalisable.",
     ["leader_fills", "l2", "received_at", "fees"],
     "Mesurer les délais réellement observés et comparer sur TRAIN des politiques de délai fixées avant OOS.",
     "Comparer sur jours futurs à la copie admissible la plus rapide et à l'abstention, coûts complets.",
     "https://arxiv.org/abs/1610.00261"),
    ("flux_correle", "Une variation après un fill peut provenir du flux déjà corrélé plutôt que du leader copié.",
     ["leader_fills", "l2_events", "received_at"],
     "Sur TRAIN, estimer la part expliquée par le flux signé passé et les décisions déjà reçues. "
     "Geler le modèle avant de calculer le résidu sur les épisodes suivants.",
     "Comparer le filtre sur résidu au markout brut et à la copie simple, sur les mêmes jours futurs. "
     "Refuser si le flux requis ou la continuité manque.",
     "https://doi.org/10.1142/S2382626615500070"),
    ("profondeur_hors_meilleur", "La profondeur au-delà du meilleur prix peut se rétablir plus lentement que le spread.",
     ["leader_fills", "l2_events", "received_at", "fees"],
     "Sur les chocs terminés avant décision, mesurer séparément la reprise du meilleur prix et celle "
     "de la profondeur nécessaire à l'ordre de 100 USD au maximum. Refuser les carnets incomplets.",
     "Comparer au filtre utilisant seulement le spread, avec même taille et mêmes coûts, sur jours inédits.",
     "https://www.sciencedirect.com/science/article/abs/pii/S0165188915001797"),
)


def construire(historique):
    candidats = []
    propositions = [(*p, ("https://arxiv.org/abs/1011.6402", "https://arxiv.org/abs/1512.03492",
                           "https://www.andrew.cmu.edu/user/nicolasc/publications/Kawai-CHI24.pdf"))
                    for p in PROPOSITIONS]
    propositions.extend((*p[:5], (p[5],)) for p in PROPOSITIONS_DOCUMENTEES)
    for nom, mecanisme, surfaces, operateur, test, sources in propositions:
        record = validate_record({
            "hypothesis_id": f"CV-CODEX-20261215-{nom}", "record_id": f"R-CV-CODEX-20261215-{nom}",
            "family": "copy_vault", "stage": "DISCOVERY",
            "change_class": "NEW_MECHANISM", "mechanism": mecanisme, "data_surfaces": surfaces,
            "temporal_operator": operateur, "conditioning": ["leader event", "PAPER 100 USD x1"],
            "prediction_target": "PnL net du portefeuille Copy-Vault après tous coûts sur jours inédits",
            "execution_translation": "Replay PAPER causal sur L2, limites de capital et coûts complets",
            "rationale": mecanisme, "falsification_test": test,
            "source_refs": list(sources),
            "verdict": "PROPOSED_NOT_TESTED", "economic_progress": {"headroom_proven": False},
            "notes": "Sources conceptuelles uniquement. Données physiques et éligibilité à vérifier.",
        })
        score = novelty_score(record, [*historique, *candidats])
        candidats.append({**record, "nouveaute_structurelle": score})
    return candidats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=Path("runtime/codex_research/HYPOTHESIS_LEDGER.jsonl"))
    args = parser.parse_args()
    historique = load_records(args.ledger, family="copy_vault")
    payload = {"status": "PROPOSALS_ONLY", "ledger_records": len(historique),
               "proposals": construire(historique)}
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
