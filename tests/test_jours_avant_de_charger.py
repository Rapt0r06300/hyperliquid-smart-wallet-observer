"""Un juge 8 h regarde ses JOURS avant de charger signaux et bougies (Grok Bot, tâche F ; appliquée par Claude le 15/12/2026).

Florent, 15/12/2026 : « Y'a rien qui va sur le labo ». ``derive_longue_apres_signal --mesurer --variante en_avant`` a
calculé 291 s et pris 5,8 Go pour répondre [TROP TOT] (10 jours après le gel, 28 demandés). Le plafond des jours
possibles, lu dans les MANIFESTES des tranches, répond la même chose sans rien charger ; sinon le calcul d'avant
décide. Le banc complet ancien/nouveau de Grok (28 tests, processus séparés) est passé sur le PC le 15/12/2026 22:14.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", Path(__file__).resolve().parent):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import derive_longue_apres_signal as longue  # noqa: E402
import gros_ordres_tenus_8_heures as gros  # noqa: E402
import jours_avant_de_charger as avant  # noqa: E402
import juges_synthetiques as S  # noqa: E402

AVANT = longue.PROTOCOLE_EN_AVANT
GEL = AVANT["jours_de_test"]["a_partir_du"]
MIN_EN_AVANT = AVANT["jours_de_test_min"]


def _monde(tmp: Path, jours: list[str], *, trous: frozenset[str] = frozenset()) -> dict[str, Path]:
    racine, espace = tmp / "racine", tmp / "juges8"
    premiers = S.jours_depuis("2026-12-01", 2)
    S.ecrire_corpus(espace / "phase1", S.signaux_reguliers(premiers + jours, 6))
    S.ecrire_coffre(racine, premiers[0], S.jours_depuis((jours or premiers)[-1], 2)[1], trous=set(trous))
    S.ecrire_preenregistrements(espace, longue, gros)
    return {"racine": racine, "espace": espace, "corpus": espace / "phase1"}


def _plafond(corpus: Path) -> dict:
    return avant.plafond_des_jours(corpus, a_partir_du=GEL, au_plus=AVANT["jours_de_test"]["au_plus"],
                                   entree_apres_signal_ms=longue.ENTREE_APRES_SIGNAL_MS)


def test_trop_tot_est_dit_sans_lire_une_seule_bougie(tmp_path, capsys):
    """Le coffre de bougies a disparu : l'ancien chemin plantait en le lisant ; le juge répond quand même TROP TOT."""
    monde = _monde(tmp_path, S.jours_depuis(GEL, 6))
    shutil.rmtree(monde["racine"] / "runtime")
    code = longue.main(["--mesurer", "--variante", "en_avant", "--espace", str(monde["espace"]),
                        "--root", str(monde["racine"])])
    sortie = capsys.readouterr().out.splitlines()
    assert code == 3
    assert sortie[-1].startswith("[TROP TOT] au plus 6 jour(s)") and "rien n'est charge" in sortie[-1]
    assert not (monde["espace"] / longue.RESULTAT_EN_AVANT).exists()


def test_le_second_regard_dit_trop_tot_sans_lire_une_seule_bougie(tmp_path, capsys):
    monde = _monde(tmp_path, S.jours_depuis(GEL, 30))
    shutil.rmtree(monde["racine"] / "runtime")
    code = gros.main(["--mesurer", "--variante", "second_regard", "--espace", str(monde["espace"]),
                      "--root", str(monde["racine"])])
    assert code == 3 and "plafond lu dans les manifestes" in capsys.readouterr().out.splitlines()[-1]


def test_le_plafond_contient_tous_les_jours_vraiment_mesures(tmp_path):
    jours = S.jours_depuis(GEL, 31)
    monde = _monde(tmp_path, jours, trous=frozenset({jours[3], jours[17]}))
    lignes = longue._lignes_a_8_heures(monde["racine"], monde["corpus"], lambda _m: None)
    reels = set(longue.jours_de_test_en_avant(lignes))
    plafond = _plafond(monde["corpus"])
    assert reels and reels <= set(plafond["jours_possibles"]) and len(reels) < plafond["plafond"]


def test_au_minimum_pile_rien_n_est_conclu_d_avance(tmp_path):
    monde = _monde(tmp_path, S.jours_depuis(GEL, MIN_EN_AVANT))
    assert _plafond(monde["corpus"])["plafond"] == MIN_EN_AVANT
    assert avant.trop_tot_certain(monde["corpus"], minimum=MIN_EN_AVANT, a_partir_du=GEL,
                                  au_plus=AVANT["jours_de_test"]["au_plus"],
                                  entree_apres_signal_ms=longue.ENTREE_APRES_SIGNAL_MS) is None


def test_un_corpus_absent_ou_vide_ne_conclut_rien(tmp_path):
    assert _plafond(tmp_path / "absent") is None
    (tmp_path / "vide").mkdir()
    assert _plafond(tmp_path / "vide") is None


def test_les_jours_touches_comptent_minuit():
    jour = 86_400_000
    assert avant.jours_couverts(jour - 1, jour) == ["1970-01-01", "1970-01-02"]
    assert avant.jours_couverts(jour, jour - 1) == []
