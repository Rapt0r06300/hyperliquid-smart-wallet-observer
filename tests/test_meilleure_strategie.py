"""« Meilleure strategie : X dollars », en direct pendant que le moteur cherche.

DEMANDE DE FLORENT (2/12/2026) : « j'aimerais voir pendant les tests un truc genre meilleur strategie : x dollars ».
Le moteur n'affichait que « Essai 149355 · sequence 124 · 20 parametres » : rien sur ce que l'essai a rapporte.

Ce qui est verifie ici : le montant est celui que le moteur a enregistre (dollars par jour actif, capital PAPER de
100 USD) ; une strategie qui ne trade presque pas n'est pas « la meilleure » (ne rien faire rapporte 0 et gagnerait
toujours contre des strategies qui perdent) ; la phrase ne survend rien (une perte est dite, un gain est dit « pas
encore une preuve ») ; le suivi lit les nouvelles lignes sans tout relire et ne se repete pas.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import meilleure_strategie as outil  # noqa: E402


def _essai(numero: int, usd: float | None, *, trades: int = 40, jours: int = 5, borne: float | None = None,
           duree_ms: int = 900_000, mise: float = 50.0) -> dict:
    return {"trial_number": numero, "daily_mean_usd_per_active_day": usd, "daily_lcb_usd_per_active_day": borne,
            "closed_trade_count": trades, "active_day_count": jours, "status": "REJECTED_BY_TRAIN_GATES",
            "parameters": {"horizon_ms": duree_ms, "core_notional_usd": mise}}


def test_la_meilleure_est_celle_qui_gagne_le_plus_par_jour_parmi_celles_qui_tradent() -> None:
    resume = outil.meilleure([_essai(1, -2.0), _essai(2, -0.3, trades=42), _essai(3, +5.0, trades=3), _essai(4, None),
                              _essai(5, -0.3, trades=60)])
    assert resume["essais"] == 5 and resume["comptes"] == 3 and resume["positifs"] == 0
    assert resume["jours_actifs_max"] == 5, "le plus grand nombre de jours actifs parmi les essais comptes"
    assert outil.meilleure([_essai(1, -1.0, jours=4), _essai(2, -2.0, jours=7), _essai(3, 9.0, trades=1, jours=9)])["jours_actifs_max"] == 7
    assert outil.meilleure([])["jours_actifs_max"] is None
    # « Prometteur » : meme l'estimation prudente du moteur est en gain. Un gain moyen seul ne suffit pas.
    solides = outil.meilleure([_essai(1, +0.005, borne=-0.95), _essai(2, +0.40, borne=+0.10), _essai(3, +9.0, borne=+5.0, trades=3),
                               _essai(4, -1.0, borne=None)])
    assert solides["positifs"] == 2 and solides["prometteurs"] == 1
    assert resume["meilleur"] == {"numero": 2, "usd_par_jour": -0.3, "estimation_prudente": None, "trades": 42,
                                  "jours": 5, "duree_ms": 900_000, "mise_usd": 50.0,
                                  "pnl_par_jour_usd": None}, "a egalite : le premier trouve"


def test_ne_rien_faire_n_est_pas_une_strategie() -> None:
    """Un essai sans trade rapporte 0 : il « battrait » toutes les strategies qui perdent."""
    resume = outil.meilleure([_essai(1, 0.0, trades=0), _essai(2, 0.0, trades=9), _essai(3, -1.5)])
    assert resume["meilleur"]["numero"] == 3 and resume["comptes"] == 1
    assert outil.meilleure([_essai(1, 0.0, trades=0)])["meilleur"] is None


def test_la_phrase_dit_le_montant_en_dollars_et_ne_survend_rien() -> None:
    perd = outil.phrase(outil.meilleure([_essai(149_331, -0.3, trades=42), _essai(149_332, -2.0)]))
    assert perd.startswith("Meilleure stratégie : -0,30 $ par jour")
    assert "essai n° 149331" in perd and "42 trades en 5 jours" in perd and "tenus 15 min" in perd and "mise 50 $" in perd
    assert "s'abstenir" in perd and "2 essais" in perd

    gagne = outil.phrase(outil.meilleure([_essai(7, +0.42, borne=-0.12, duree_ms=30_000), _essai(8, -1.0), _essai(9, +0.1)]))
    assert gagne.startswith("Meilleure stratégie : +0,42 $ par jour") and "tenus 30 s" in gagne
    assert "Estimation prudente : -0,12 $" in gagne and "pas encore une preuve" in gagne and "2 en gain" in gagne

    assert outil.phrase(outil.meilleure([_essai(1, +5.0, trades=2)])) == (
        "Meilleure stratégie : aucune pour l'instant (1 essai, aucun n'a un résultat mesurable avec au moins 10 trades).")
    assert outil.phrase(outil.meilleure([])) == "Meilleure stratégie : aucun essai enregistré pour l'instant."


def test_le_titre_tient_en_une_ligne_courte() -> None:
    assert outil.titre(outil.meilleure([_essai(1, -0.3), _essai(2, -2.0)])) == "TRAIN : -0,30 $/jour actif · 2 essais"
    assert outil.titre(outil.meilleure([])) == "Meilleure : aucun essai"


def test_le_suivi_lit_les_nouvelles_lignes_sans_relire_et_attend_une_ligne_complete(tmp_path: Path) -> None:
    journal = tmp_path / "TRIALS.jsonl"
    suivi = outil.Suivi(journal)
    assert suivi.lire() is False and suivi.resume()["essais"] == 0, "pas encore de fichier : rien, sans erreur"
    with journal.open("ab") as flux:
        flux.write((json.dumps(_essai(1, -2.0)) + "\n" + json.dumps(_essai(2, -0.5)) + "\n").encode("utf-8"))
        moitie = json.dumps(_essai(3, +1.0)).encode("utf-8")
        flux.write(moitie[:20])                                          # un essai en cours d'ecriture
    assert suivi.lire() is True and suivi.resume()["essais"] == 2 and suivi.resume()["meilleur"]["numero"] == 2
    assert suivi.lire() is False, "rien de nouveau de complet"
    with journal.open("ab") as flux:
        flux.write(moitie[20:] + b"\n" + b"{illisible}\n")
    assert suivi.lire() is True
    assert suivi.resume()["essais"] == 3 and suivi.resume()["meilleur"] is None
    annonce = suivi.annonce()
    assert annonce and "classement suspendu" in annonce and "illisible" in annonce
    assert outil.titre(suivi.resume()) == "TRAIN : classement suspendu"


def test_l_annonce_ne_se_repete_pas_quand_rien_ne_change(tmp_path: Path) -> None:
    journal = tmp_path / "TRIALS.jsonl"
    journal.write_text(json.dumps(_essai(1, -2.0)) + "\n", encoding="utf-8")
    suivi = outil.Suivi(journal)
    suivi.lire()
    premiere = suivi.annonce()
    assert premiere is not None and premiere.startswith("Meilleure stratégie : -2,00 $ par jour")
    assert suivi.annonce() is None, "meme meilleure, meme nombre d'essais : on ne redit pas"
    with journal.open("a", encoding="utf-8") as flux:
        flux.write(json.dumps(_essai(2, -5.0)) + "\n")
    suivi.lire()
    assert suivi.annonce() is None, "un essai de plus qui ne bat pas le meilleur : pas de nouvelle ligne"
    with journal.open("a", encoding="utf-8") as flux:
        flux.write(json.dumps(_essai(3, -0.1)) + "\n")
    suivi.lire()
    assert "-0,10 $ par jour" in (suivi.annonce() or ""), "un nouveau meilleur : on le dit"
    assert suivi.annonce(force=True) is not None, "en fin de lot, on redit ou on en est"


def test_la_fenetre_du_labo_dit_la_meilleure_strategie_au_fil_des_essais(tmp_path: Path, monkeypatch, capsys) -> None:
    """La ligne s'affiche DANS la fenetre du labo, apres les essais, sans toucher au moteur : l'outil relit le journal
    des essais quand le moteur annonce l'essai suivant."""
    import labo_deux_phases

    from hl_observer.backtesting import copy_vault_local_lab

    journal = tmp_path / "TRIALS.jsonl"

    def faux_moteur(_workspace, *, progress, **_options):
        progress("Funding : 53 537 reglements gardes")
        for numero, usd in ((1, -2.0), (2, -0.4), (3, -1.0)):
            progress(f"Essai {numero} · sequence {numero} · 20 parametres")          # annonce AVANT de mesurer
            with journal.open("a", encoding="utf-8") as flux:
                flux.write(json.dumps(_essai(numero, usd)) + "\n")
        return {"status": "BOUNDED_TRAIN_SEARCH_BATCH_COMPLETE"}

    monkeypatch.setattr(copy_vault_local_lab, "run_local_campaign", faux_moteur)
    resultat = labo_deux_phases.phase_2(tmp_path, tmp_path, max_trials=3, journal_des_essais=journal)
    sortie = capsys.readouterr().out
    assert resultat["status"] == "BOUNDED_TRAIN_SEARCH_BATCH_COMPLETE"
    lignes = [ligne.strip() for ligne in sortie.splitlines() if ">>>" in ligne]
    assert lignes[0].startswith(">>> Meilleure stratégie : -2,00 $ par jour"), "dite quand l'essai 2 est annonce"
    assert lignes[1].startswith(">>> Meilleure stratégie : -0,40 $ par jour"), "un nouveau meilleur"
    assert lignes[-1].startswith(">>> Meilleure stratégie : -0,40 $ par jour") and "3 essais" in lignes[-1], "le bilan du lot"
    assert len(lignes) == 3, "pas une ligne par essai : seulement quand le meilleur change, puis le bilan"
    assert "Funding : 53 537" in sortie, "les messages du moteur restent affiches"


def test_le_suivi_repart_sur_le_fichier_remplace_ou_reecrit(tmp_path: Path) -> None:
    journal = tmp_path / "TRIALS.jsonl"
    suivi = outil.Suivi(journal)
    journal.write_text(json.dumps(_essai(1, 4.0)) + "\n", encoding="utf-8")
    assert suivi.lire() and suivi.resume()["meilleur"]["numero"] == 1
    journal.write_text(json.dumps(_essai(2, 1.0)) + "\n", encoding="utf-8")
    assert suivi.lire() and suivi.resume()["essais"] == 1
    assert suivi.resume()["meilleur"]["numero"] == 2
    nouveau = tmp_path / "nouveau.jsonl"
    nouveau.write_text("", encoding="utf-8")
    nouveau.replace(journal)
    assert suivi.lire() and suivi.resume()["meilleur"] is None


def test_le_suivi_ne_compte_pas_le_doublon_et_signale_la_contradiction(tmp_path: Path) -> None:
    journal = tmp_path / "TRIALS.jsonl"
    suivi = outil.Suivi(journal)
    ligne = json.dumps(_essai(1, 1.0)) + "\n"
    journal.write_text(ligne * 2, encoding="utf-8")
    assert suivi.lire() and suivi.resume()["essais"] == 1
    with journal.open("a", encoding="utf-8") as flux:
        flux.write(json.dumps(_essai(1, 9.0)) + "\n")
    assert suivi.lire() and suivi.resume()["meilleur"] is None
    assert "contradictoire" in (suivi.annonce() or "")


def test_le_classement_distingue_zero_et_ignore_les_metriques_invalides() -> None:
    resume = outil.meilleure([_essai(1, float("nan")), _essai(2, float("inf")),
                              _essai(3, 5.0, jours=0), _essai(4, 0.0, borne=float("inf"))])
    assert resume["comptes"] == 1 and resume["meilleur"]["numero"] == 4
    texte = outil.phrase(resume)
    assert "jour actif TRAIN" in texte and "Aucun gain mesuré" in texte
    assert "perdent" not in texte


def test_la_phrase_montre_aussi_la_croissance_composee_par_paliers() -> None:
    """20/12/2026, Florent : « une genre de technique de croissance exponentielle avec le pnl, petit à petit vers le
    max ». Les dollars de la meilleure stratégie sont aussi rejoués gains réinvestis, mise montée par paliers."""
    from hl_observer.research import croissance_composee as cc

    serie = [2.0, 1.0, 3.0, 2.0, 1.5] * 4
    essai = {**_essai(1, +1.9, jours=20), "daily_net_pnl_usd": serie}
    resume = outil.meilleure([essai])
    assert resume["meilleur"]["pnl_par_jour_usd"] == serie
    attendu = cc.simuler(serie, capital_reference_usd=100.0, capital_depart_usd=100.0)
    texte = outil.phrase(resume)
    assert "Gains réinvestis, mise montée par paliers" in texte
    assert f"{attendu.capital_final_usd:.2f}".replace(".", ",") + " $" in texte
    assert f"{attendu.capital_mise_fixe_usd:.2f}".replace(".", ",") + " $" in texte and "20 jours actifs" in texte


def test_une_serie_quotidienne_invalide_n_affiche_pas_de_croissance_composee() -> None:
    for serie in ([1.0, float("nan")], "1,2", [True], None, []):
        resume = outil.meilleure([{**_essai(1, +1.0), "daily_net_pnl_usd": serie}])
        assert resume["meilleur"]["pnl_par_jour_usd"] is None
        assert "Gains réinvestis" not in outil.phrase(resume)
