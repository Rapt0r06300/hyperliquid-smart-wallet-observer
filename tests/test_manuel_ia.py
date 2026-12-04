"""Le manuel de l'IA du labo (5/12/2026). Florent : « C'est toi le cerveau de qwen3:14b lui il agit c'est tout, apprend
lui tout ». Claude écrit ce qu'il sait (mission, juge, coûts, lois, méthode de choix, exemples) dans un fichier lisible
par Florent ; ce manuel est donné EN TÊTE de chaque question posée à l'IA : banc des hypothèses et cerveau du moteur."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import banc_des_hypotheses as O  # noqa: E402
import labo_cerveau_textes as textes  # noqa: E402
import labo_ia_locale as ia  # noqa: E402
import manuel_ia as M  # noqa: E402

from hl_observer.research import banc_hypotheses as B  # noqa: E402


def test_le_manuel_existe_et_enseigne_ce_qui_compte() -> None:
    texte = (RACINE / M.MANUEL).read_text(encoding="utf-8")
    for section in ("Ta mission", "Comment le labo te juge", "Les coûts", "Ce que le labo sait déjà", "Comment choisir",
                    "Comment écrire ton « pourquoi »", "Exemples", "Relecture"):
        assert section in texte, f"section absente : {section}"
    assert "BORNE BASSE" in texte and "PAPER" in texte and "Claude" in texte
    assert len(texte) < 9000, "il doit tenir dans le contexte du modèle avec le reste de la consigne"


def test_sans_fichier_un_manuel_minimal_reste_donne(tmp_path: Path) -> None:
    texte = M.manuel(tmp_path)
    assert "PAPER" in texte and "BORNE BASSE" in texte


def test_le_banc_donne_le_manuel_en_tete_de_ses_deux_consignes() -> None:
    premiere = M.manuel().splitlines()[0]
    assert O.consigne_pour_l_ia([], 4)[0]["content"].startswith(premiere)
    candidats = O.candidats_pour_l_ia([], deja=set(), univers_permis={"crypto"}, n=3, graine=1)
    relecture = O.consigne_de_relecture([], [(1, candidats[0])])
    assert relecture[0]["content"].startswith(premiere)


def test_le_cerveau_du_moteur_recoit_le_meme_manuel() -> None:
    premiere = M.manuel().splitlines()[0]
    domaines = {"horizon_ms": [1000, 5000]}
    assert textes.consigne_pour_l_ia({}, ("horizon_ms",), domaines, [], combien=2)[0]["content"].startswith(premiere)
    assert textes.consigne_de_bilan_pour_l_ia([], [], None)[0]["content"].startswith(premiere)


def test_le_contexte_suit_le_modele_et_la_consigne_complete_y_tient() -> None:
    assert ia.contexte_pour(ia.MODELE_FORT) == 16384 and ia.contexte_pour(ia.MODELE) == 12288
    hs = B.toutes_les_hypotheses()
    mesures = [{"ident": h.ident, "source": "suite", "hypothese": h.en_dict(), "bilan": {
        "decouverte": {"net_moyen_pb": -5.0 + k % 7, "borne_basse_pb": -9.0 + k % 5, "trades": 50 + k},
        "confirmation": {}}} for k, h in enumerate(hs[:2000])]
    candidats = O.candidats_pour_l_ia(mesures, deja={m["ident"] for m in mesures}, univers_permis=set(B.UNIVERS),
                                      n=O.CANDIDATS, graine=1)
    taille = sum(len(m["content"]) for m in O.consigne_pour_l_ia(mesures, 8, candidats=candidats))
    assert taille < 27_000, f"{taille} caractères : trop pour 16 384 jetons avec la réflexion du modèle"
