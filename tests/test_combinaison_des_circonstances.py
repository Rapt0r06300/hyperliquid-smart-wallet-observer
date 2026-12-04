"""Combinaison des circonstances d'un signal Copy-Vault, apprise en marche avant (4/12/2026). PAPER, lecture seule.

DEMANDE DE FLORENT, le 4/12/2026 : « Il reste des choses à améliorer sur l'IA pour trouver de meilleures stratégies
financières ». Angle mort trouvé dans le registre des lois : les circonstances d'un signal (accord entre leaders, taille,
élan, écart, carnet) n'ont été testées qu'UNE À LA FOIS (0 case sur 112). Ici un modèle apprend leur COMBINAISON, jour
après jour sur le seul passé, et ne traite que si sa prévision dépasse le coût estimé plus une marge.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

import combinaison_des_circonstances as M  # noqa: E402


def _lignes(n_jours: int, par_jour: int, *, signal: bool, graine: int = 1) -> list[dict]:
    rng = random.Random(graine)
    lignes = []
    for jour in range(n_jours):
        for k in range(par_jour):
            elan = rng.uniform(-10, 10)
            consensus = rng.choice([1, 1, 1, 2, 3])
            taille = 10 ** rng.uniform(2, 5)
            # le gain n'existe QUE quand l'élan est positif ET plusieurs leaders sont d'accord (combinaison)
            effet = 40.0 if (signal and elan > 3 and consensus >= 2) else 0.0
            mouvement = effet + rng.gauss(0, 15)
            lignes.append({"jour": f"2026-11-{10 + jour:02d}", "entree_ms": (jour * 86_400 + k * 60) * 1000, "coin": rng.choice("ABCD"),
                           "sens": rng.choice([-1, 1]), "notionnel_usd": taille, "source": rng.choice(["direct", "rattrape"]),
                           "delai_pb": elan, "demi_ecart_entree_pb": rng.uniform(0.5, 3.0), "penche": rng.uniform(-1, 1),
                           "consensus": consensus, "mouvements_pb": {"300": mouvement}, "ecarts_pb": {"300": 2.0}})
    return lignes


def test_le_modele_trouve_une_combinaison_que_chaque_indice_seul_ne_montre_pas() -> None:
    bilan = M.marche_en_avant(_lignes(10, 400, signal=True), horizon="300", jours_d_apprentissage=4, marge_pb=3.0)
    assert bilan["trades"] >= 100
    assert bilan["net_moyen_pb"] > 10.0, bilan
    assert bilan["borne_basse_pb"] > 0.0


def test_sur_du_bruit_pur_le_modele_ne_gagne_rien() -> None:
    bilan = M.marche_en_avant(_lignes(10, 400, signal=False, graine=7), horizon="300", jours_d_apprentissage=4, marge_pb=3.0)
    assert bilan["trades"] == 0 or bilan["borne_basse_pb"] is None or bilan["borne_basse_pb"] <= 0.0, bilan


def test_le_modele_n_apprend_jamais_sur_le_jour_qu_il_juge() -> None:
    lignes = _lignes(6, 200, signal=True)
    vus: list[tuple[set, str]] = []
    M.marche_en_avant(lignes, horizon="300", jours_d_apprentissage=3, marge_pb=3.0,
                      espion=lambda jours_appris, jour_juge: vus.append((set(jours_appris), jour_juge)))
    assert vus and all(jour_juge not in appris and all(j < jour_juge for j in appris) for appris, jour_juge in vus)


def test_les_indices_sont_connus_au_moment_d_entrer() -> None:
    ligne = _lignes(1, 1, signal=True)[0]
    noms = M.noms_des_indices()
    assert "mouvements_pb" not in noms and "net_suivi_pb" not in noms
    assert len(M.indices(ligne)) == len(noms)
