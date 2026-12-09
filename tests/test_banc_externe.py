"""Le banc cherche sur l'HISTORIQUE EXTERNE (10 mois) et ne prouve qu'avec NOS jours d'après le gel (4/12/2026).

Florent : « J'ai l'impression qu'on utilise pas toutes les données que l'on a en notre possession ». Les transactions
externes n'ont pas de prix acheteur/vendeur : on part du dernier prix et on paie le DEMI-ÉCART MESURÉ sur nos propres
cotations du même marché (un marché que nous n'avons jamais coté n'est pas mesuré). Le funding est le funding horaire
réel du coffre. Une mesure externe est marquée comme telle et ne compte jamais pour une mesure sur nos collectes.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools", RACINE / "tests"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import banc_des_hypotheses as O  # noqa: E402
import banc_externe as E  # noqa: E402
import magasin_externe as X  # noqa: E402
from test_banc_des_hypotheses_outil import JOUR0, _carnet, _flux  # noqa: E402

from hl_observer.research import banc_hypotheses as B  # noqa: E402


def _nos_cotations(racine: Path, coins: tuple[str, ...] = ("AAA",), jours: int = 12) -> None:
    minutes = JOUR0 + 400 * 1440 + np.arange(jours * 1440)       # nos collectes : bien APRÈS l'historique externe
    lignes = [("HL", c, int(m), 99.99, 100.01, float(m)) for c in coins for m in minutes]
    _carnet(racine / O.MAGASIN / "carnet_bbo", "nous", lignes)
    _flux(racine / O.MAGASIN / "flux", "nous", [(c, int(m), 1000.0, 1000.0, 50.0) for c in coins for m in minutes])


def _externe(racine: Path, coin: str = "AAA", jours: int = 40) -> None:
    n = jours * 1440
    prix = np.full(n, 100.0)
    for k in range(1500, n - 200, 120):                           # chaque hausse de 60 pb continue de 200 pb
        prix[k:k + 10] = 100.6
        prix[k + 10:k + 60] = 102.6
    dossier = racine / X.PAR_MARCHE
    dossier.mkdir(parents=True, exist_ok=True)
    np.savez(dossier / f"{X.nom_de_fichier(coin)}.npz", coin=np.array([coin]), minute=JOUR0 + np.arange(n),
             cloture=prix.astype(np.float32), achat_usd=np.full(n, 1000, np.float32), vente_usd=np.full(n, 1000, np.float32),
             gros_usd=np.full(n, 50, np.float32))
    (dossier / "MANIFESTE.json").write_text("{}", encoding="utf-8")


def test_le_demi_ecart_vient_de_nos_cotations_et_un_marche_jamais_cote_est_ecarte(tmp_path: Path) -> None:
    _nos_cotations(tmp_path)
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    demi = E.demi_ecarts(O.charger_le_cache(tmp_path))
    assert abs(demi["AAA"] - 1.0) < 1e-6, "écart 2 pb : on paie 1 pb à l'entrée et 1 pb à la sortie"
    _externe(tmp_path, "AAA")
    _externe(tmp_path, "ZZZ")
    series = list(E.series_externes(tmp_path, demi, {}))
    assert [s.coin for s in series] == ["AAA"], "ZZZ n'a jamais été coté par nous : pas de coût mesuré, pas de mesure"
    assert abs(series[0].ask[100] - 100.0 * (1 + 1e-4)) < 1e-6 and abs(series[0].bid[100] - 100.0 * (1 - 1e-4)) < 1e-6


def test_le_funding_reel_d_une_heure_est_range_a_l_heure_pile(tmp_path: Path) -> None:
    _externe(tmp_path, "AAA", jours=3)
    heures = (JOUR0 // 60 + np.arange(72)) * 60
    serie = next(iter(E.series_externes(tmp_path, {"AAA": 1.0}, {"AAA": (heures, np.full(72, 1e-4), np.full(72, 5.0))})))
    assert serie.funding is not None and serie.funding[60] == 1e-4 and np.isnan(serie.funding[61])
    assert serie.prime is not None and serie.prime[60] == 5.0


def test_un_passage_externe_marque_ses_mesures_et_ne_compte_jamais_pour_nos_collectes(tmp_path: Path) -> None:
    _nos_cotations(tmp_path)
    _externe(tmp_path, "AAA")
    O.construire_le_cache(tmp_path, dire=lambda _t: None)
    h = B.Hypothese("crypto", "mouvement", 50.0, 5, "suivre", 15, "aucun")
    # 8/12/2026 : depuis le 7/12, l'entrée publique du banc général est FERMÉE par le périmètre (« CopyVault SEUL ») ;
    # sa logique, conservée, se vérifie par `_passage_historique`.
    assert O.passage(tmp_path, imposees=[h], ia=False, maj_magasin=False, donnees="externe",
                     dire=lambda _t: None) == 3, "périmètre fermé : aucune nouvelle mesure du banc général"
    assert O._passage_historique(tmp_path, imposees=[h], ia=False, maj_magasin=False, donnees="externe",
                                 dire=lambda _t: None) == 0
    mesures = [x for x in O.lire_le_registre(tmp_path) if x["type"] == "MESURE"]
    assert len(mesures) == 1 and mesures[0]["donnees"] == "externe" and mesures[0]["bilan"]["verdict"] == "RETENUE_POUR_L_AVANT"
    gel = next(x for x in O.lire_le_registre(tmp_path) if x["type"] == "GEL")
    assert gel["gel_jour"] < B.jour_de(JOUR0 + 400 * 1440), "gel au dernier jour externe : la preuve viendra de NOS jours"
    O._passage_historique(tmp_path, imposees=[h], ia=False, maj_magasin=False, donnees="externe", dire=lambda _t: None)
    assert sum(1 for x in O.lire_le_registre(tmp_path) if x["type"] == "MESURE") == 1, "jamais deux mesures externes"
    O._passage_historique(tmp_path, imposees=[h], ia=False, maj_magasin=False, donnees="alina", dire=lambda _t: None)
    toutes = [x for x in O.lire_le_registre(tmp_path) if x["type"] == "MESURE"]
    assert [x.get("donnees") for x in toutes] == ["externe", "alina"] and toutes[1]["bilan"]["hypotheses_mesurees"] == 2


def test_le_banc_choisit_l_historique_externe_quand_il_est_pret(tmp_path: Path) -> None:
    assert E.externe_pret(tmp_path) is False
    _externe(tmp_path, "AAA")
    assert E.externe_pret(tmp_path, minimum=1) is True
