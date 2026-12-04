"""Registre unique des stratégies (4/12/2026). Demande de Florent : « tout doit être noté, les stratégies utilisées, les
résultats, tout doit être lisible et exploitable ». Un document en clair + un tableur (Excel français : « ; » et
virgule décimale), réécrits à chaque passage du banc, qui ne présentent jamais un résultat d'apprentissage comme un gain."""
from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import registre_des_strategies as R  # noqa: E402

from hl_observer.research import banc_hypotheses as B  # noqa: E402
from hl_observer.research import lois_mesurees as L  # noqa: E402


def _mesure(n: int, h: B.Hypothese, net_dec: float, net_conf: float, verdict: str, source: str = "ia") -> dict:
    bloc = lambda net, t: {"trades": t, "grappes": 20, "jours": 10, "net_moyen_pb": net, "borne_basse_pb": net - 3,  # noqa: E731
                           "trades_par_jour": t / 10}
    return {"type": "MESURE", "a": "2026-12-04T18:00:00+0100", "n": n, "ident": h.ident, "hypothese": h.en_dict(),
            "en_clair": h.en_clair(), "source": source, "pourquoi": "parce que", "bilan": {
                "decouverte": bloc(net_dec, 300), "confirmation": bloc(net_conf, 200), "verdict": verdict},
            "dollars_par_jour_100": {"decouverte": 0.12, "confirmation": -0.05}}


def _banc(racine: Path) -> tuple[B.Hypothese, B.Hypothese]:
    toutes = B.toutes_les_hypotheses()
    a, b = toutes[3], toutes[400]
    lignes = [_mesure(1, a, -12.5, -11.0, "RIEN", "suite"), _mesure(2, b, 6.25, 3.5, "RETENUE_POUR_L_AVANT"),
              {"type": "GEL", "ident": b.ident, "hypothese": b.en_dict(), "gel_jour": "2026-12-02"},
              {"type": "EN_AVANT", "a": "2026-12-20T10:00:00+0100", "ident": b.ident,
               "jugement": {"verdict": "EN_COURS", "trades": 12, "net_moyen_pb": 1.5, "borne_basse_pb": -4.0}}]
    chemin = racine / "runtime" / "research_lab" / "banc_hypotheses" / "REGISTRE.jsonl"
    chemin.parent.mkdir(parents=True)
    chemin.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lignes) + "\n", encoding="utf-8")
    etat = racine / "runtime" / "labo_autonome" / "ETAT.json"
    etat.parent.mkdir(parents=True)
    etat.write_text(json.dumps({"exploration": {"lots": 6, "essais": 384, "comptes": 362, "positifs": 2, "du": "19/11", "au": "04/12",
                                                "meilleur": {"numero": 150474, "usd_par_jour": 0.1186, "estimation_prudente": -3.55,
                                                             "trades": 42, "jours": 8, "duree_ms": 300000, "mise_usd": 70.0}}}),
                    encoding="utf-8")
    return a, b


def test_le_document_dit_tout_en_clair_sans_survendre(tmp_path: Path) -> None:
    a, b = _banc(tmp_path)
    md, _csv = R.ecrire(tmp_path)
    texte = md.read_text(encoding="utf-8")
    assert b.en_clair() in texte and a.en_clair() in texte
    assert "RETENUE_POUR_L_AVANT" not in texte, "les verdicts sont traduits en clair"
    assert "gelée : jugée sur les jours d'après" in texte and "en cours" in texte
    assert "pas une preuve" in texte
    assert "+6,25" in texte and "−12,5" in texte, "virgule décimale, signe moins typographique"
    assert "384 essais" in texte, "le moteur Copy-Vault y est aussi"
    assert all(loi.titre[:40] in texte for loi in L.LOIS), "chaque loi mesurée est listée"


def test_le_tableur_a_une_ligne_par_strategie_et_s_ouvre_dans_excel_francais(tmp_path: Path) -> None:
    _banc(tmp_path)
    _md, chemin = R.ecrire(tmp_path)
    brut = chemin.read_bytes()
    assert brut.startswith(b"\xef\xbb\xbf"), "BOM : Excel reconnaît l'UTF-8 et les accents"
    lignes = list(csv.reader(io.StringIO(brut.decode("utf-8-sig")), delimiter=";"))
    entete, corps = lignes[0], lignes[1:]
    assert entete[:3] == ["famille", "numéro", "stratégie"]
    assert len(corps) == 2 + len(L.LOIS) + 1, "2 hypothèses du banc + les lois + le moteur Copy-Vault"
    banc = [r for r in corps if r[0] == "banc des hypothèses"]
    assert {r[entete.index("découverte net pb/trade")] for r in banc} == {"-12,5", "6,25"}


def test_sans_aucune_donnee_le_registre_s_ecrit_quand_meme(tmp_path: Path) -> None:
    md, chemin = R.ecrire(tmp_path)
    assert "Aucune hypothèse mesurée" in md.read_text(encoding="utf-8")
    assert len(chemin.read_text(encoding="utf-8-sig").splitlines()) == 1 + len(L.LOIS)


def test_une_meme_strategie_mesuree_sur_nos_collectes_et_sur_l_historique_externe_a_deux_lignes(tmp_path: Path) -> None:
    """4/12/2026 : le banc cherche aussi sur l'historique externe ; les deux mesures restent distinctes et nommées."""
    a, _b = _banc(tmp_path)
    externe = {**_mesure(3, a, 1.5, -2.0, "RIEN"), "donnees": "externe"}
    chemin = tmp_path / "runtime" / "research_lab" / "banc_hypotheses" / "REGISTRE.jsonl"
    with open(chemin, "a", encoding="utf-8") as h:
        h.write(json.dumps(externe, ensure_ascii=False) + "\n")
    md, tab = R.ecrire(tmp_path)
    lignes = list(csv.reader(io.StringIO(tab.read_text(encoding="utf-8-sig")), delimiter=";"))
    entete, banc = lignes[0], [r for r in lignes[1:] if r[0] == "banc des hypothèses"]
    assert len(banc) == 3 and sorted(r[entete.index("données")] for r in banc) == ["historique externe (CryptoHFTData)",
                                                                                 "nos collectes", "nos collectes"]
    assert "historique externe" in md.read_text(encoding="utf-8")
