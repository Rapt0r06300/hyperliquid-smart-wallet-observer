"""PISTE LIBRE (10/12/2026, Florent : « fais tout ») : toute idée qui ne s'écrit pas dans la grammaire du banc (marchés à
issue, carte des liquidations, …) passe quand même par le labo, avec SES règles et dans SON registre.

Règles testées ici :
- la déclaration est écrite AVANT toute mesure (``LIBRE_CHOIX``), avec l'empreinte du script qui mesurera ;
- un seul regard : une piste déjà mesurée est refusée ; un script modifié après la déclaration aussi ;
- le jugement est celui du banc (découverte 60 % corrigée pour TOUTES les mesures déjà faites, banc et pistes libres,
  puis confirmation 40 % sur d'autres jours ; gel seulement si les deux passent) ;
- les verdicts passés (avant l'existence de cette entrée) s'inscrivent tels quels, marqués « inscrits après coup »,
  sans être rejugés avec une autre règle ;
- les nouveaux types ne cassent ni le banc (il ne lit que ``MESURE``/``GEL``) ni le registre lisible.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import piste_libre as outil  # noqa: E402
import registre_des_strategies  # noqa: E402

from hl_observer.research import banc_hypotheses as B  # noqa: E402
from hl_observer.research import pistes_libres as P  # noqa: E402

JOUR0 = 20_430 * 1440          # minute UTC du 9/12/2025 à 00:00


def _jour(k: int) -> str:
    return B.jour_de(JOUR0 + k * 1440)


def _declaration(tmp_path: Path, **change) -> Path:
    script = tmp_path / "etude.py"
    script.write_text("print('etude')\n", encoding="utf-8")
    decl = {"ident": "libre:exemple", "en_clair": "Exemple : acheter après un signal, sortir 4 h après.",
            "protocole": "Événement X ; entrée minute suivante ; coût 11 pb.", "script": str(script),
            "premier_jour": _jour(0), "dernier_jour": _jour(19), "cout_aller_retour_pb": 11.0, **change}
    chemin = tmp_path / "declaration.json"
    chemin.write_text(json.dumps(decl), encoding="utf-8")
    return chemin


def _trades(tmp_path: Path, net_pb: float, *, par_jour: int = 3) -> Path:
    lignes = [{"coin": "BTC", "minute": JOUR0 + k * 1440 + 60 * i, "sens": 1, "net_pb": net_pb + (i - 1) * 0.5}
              for k in range(20) for i in range(par_jour)]
    chemin = tmp_path / "trades.jsonl"
    chemin.write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    return chemin


def _registre(racine: Path) -> list[dict]:
    chemin = racine / P.REGISTRE
    return [json.loads(x) for x in chemin.read_text(encoding="utf-8").splitlines()] if chemin.is_file() else []


# ------------------------------------------------------------------------------------------------- le cœur, pur
def test_une_declaration_incomplete_est_refusee() -> None:
    assert "cout_aller_retour_pb" in " ".join(P.erreurs_de_declaration({"ident": "libre:x"}))
    assert P.erreurs_de_declaration({"ident": "pas-libre", "en_clair": "a", "protocole": "b", "script": "c",
                                     "premier_jour": "2026-12-01", "dernier_jour": "2026-12-02",
                                     "cout_aller_retour_pb": 1}) == ["ident doit commencer par « libre: »"]


def test_les_jours_se_decoupent_comme_au_banc() -> None:
    jours = P.jours_du_protocole("2026-12-01", "2026-12-10")
    assert jours[0] == "2026-12-01" and jours[-1] == "2026-12-10" and len(jours) == 10
    decouverte, confirmation = P.decouper(jours)
    assert decouverte == jours[:6] and confirmation == jours[6:]


def test_une_ligne_de_trade_invalide_est_refusee() -> None:
    with pytest.raises(ValueError):
        P.trades_depuis([{"coin": "BTC", "minute": 1, "sens": 1, "net_pb": float("nan")}])
    with pytest.raises(ValueError):
        P.trades_depuis([{"coin": "BTC", "minute": 1, "sens": 0, "net_pb": 1.0}])


def test_la_correction_compte_le_banc_et_les_pistes_libres() -> None:
    lignes = [{"type": "MESURE", "ident": "a"}, {"type": "MESURE", "ident": "b"}, {"type": "MESURE", "ident": "b"},
              {"type": "LIBRE_MESURE"}, {"type": "CHOIX"}, {"type": "GEL"}]
    assert P.mesures_deja_faites(lignes) == 3


# ------------------------------------------------------------------------------------------------- l'outil
def test_declarer_puis_mesurer_une_seule_fois(tmp_path: Path) -> None:
    racine = tmp_path / "depot"
    assert outil.main(["declarer", str(_declaration(tmp_path)), "--racine", str(racine)]) == 0
    assert outil.main(["declarer", str(_declaration(tmp_path)), "--racine", str(racine)]) == 2, "déjà déclarée"
    choix = [x for x in _registre(racine) if x["type"] == "LIBRE_CHOIX"]
    assert len(choix) == 1 and len(choix[0]["sha256_script"]) == 64 and choix[0]["apres_coup"] is False

    assert outil.main(["mesurer", "libre:exemple", str(_trades(tmp_path, -20.0)), "--racine", str(racine)]) == 0
    mesure = [x for x in _registre(racine) if x["type"] == "LIBRE_MESURE"][0]
    assert mesure["n"] == 1 and mesure["bilan"]["verdict"] == "RIEN"
    assert mesure["bilan"]["decouverte"]["jours"] == 12 and mesure["bilan"]["confirmation"]["jours"] == 8
    assert outil.main(["mesurer", "libre:exemple", str(_trades(tmp_path, -20.0)), "--racine", str(racine)]) == 2, \
        "un seul regard"


def test_mesurer_sans_declaration_est_refuse(tmp_path: Path) -> None:
    assert outil.main(["mesurer", "libre:inconnue", str(_trades(tmp_path, 5.0)), "--racine", str(tmp_path)]) == 2
    assert _registre(tmp_path) == []


def test_mesurer_pendant_un_passage_du_banc_est_refuse(tmp_path: Path) -> None:
    """11/12/2026 : une piste mesurée PENDANT un passage du banc a pris le même numéro que lui (n° 1234 deux fois) :
    chacun a compté ses hypothèses sans l'autre. Tant qu'un passage vivant tient le verrou du banc, on ne mesure pas."""
    import os

    racine = tmp_path / "depot"
    assert outil.main(["declarer", str(_declaration(tmp_path)), "--racine", str(racine)]) == 0
    verrou = racine / "runtime" / "research_lab" / "banc_hypotheses" / "VERROU.json"
    verrou.write_text(json.dumps({"pid": os.getppid(), "depuis": "maintenant"}), encoding="utf-8")   # vivant, pas nous
    assert outil.main(["mesurer", "libre:exemple", str(_trades(tmp_path, -20.0)), "--racine", str(racine)]) == 2
    assert not [x for x in _registre(racine) if x["type"] == "LIBRE_MESURE"]
    verrou.write_text(json.dumps({"pid": 2 ** 22 + 12345, "depuis": "un passage mort"}), encoding="utf-8")
    assert outil.main(["mesurer", "libre:exemple", str(_trades(tmp_path, -20.0)), "--racine", str(racine)]) == 0, \
        "un verrou laissé par un passage mort ne bloque pas"


def test_un_script_modifie_apres_la_declaration_est_refuse(tmp_path: Path) -> None:
    racine = tmp_path / "depot"
    decl = _declaration(tmp_path)
    assert outil.main(["declarer", str(decl), "--racine", str(racine)]) == 0
    (tmp_path / "etude.py").write_text("print('autre chose')\n", encoding="utf-8")
    assert outil.main(["mesurer", "libre:exemple", str(_trades(tmp_path, 50.0)), "--racine", str(racine)]) == 2
    assert not [x for x in _registre(racine) if x["type"] == "LIBRE_MESURE"]


def test_un_gain_net_qui_passe_les_deux_phases_est_gele(tmp_path: Path) -> None:
    racine = tmp_path / "depot"
    assert outil.main(["declarer", str(_declaration(tmp_path)), "--racine", str(racine)]) == 0
    assert outil.main(["mesurer", "libre:exemple", str(_trades(tmp_path, 40.0)), "--racine", str(racine)]) == 0
    types = [x["type"] for x in _registre(racine)]
    assert types == ["LIBRE_CHOIX", "LIBRE_MESURE", "LIBRE_GEL"]
    gel = _registre(racine)[-1]
    assert gel["gel_jour"] == _jour(19) and gel["ident"] == "libre:exemple"


def test_un_verdict_passe_s_inscrit_tel_quel_marque_apres_coup(tmp_path: Path) -> None:
    racine = tmp_path / "depot"
    passe = {"ident": "libre:aimant_liquidations", "en_clair": "Aimant des liquidations", "protocole": "voir AVANCEMENT",
             "preenregistrement": "docs/audit/AVANCEMENT_OBJECTIF.md, 10/12/2026 18:24", "verdict": "NON",
             "chiffres": {"240 min": {"n": 35, "moyenne_pb": 11.1, "t": 0.9}}, "mesure_le": "2026-12-10T18:25:38+0100"}
    chemin = tmp_path / "passe.json"
    chemin.write_text(json.dumps(passe), encoding="utf-8")
    assert outil.main(["inscrire-verdict-passe", str(chemin), "--racine", str(racine)]) == 0
    lignes = _registre(racine)
    assert [x["type"] for x in lignes] == ["LIBRE_CHOIX", "LIBRE_MESURE"]
    assert all(x["apres_coup"] is True for x in lignes)
    assert lignes[1]["bilan"]["verdict"] == "NON" and lignes[1]["regle"] == "PRE_ENREGISTREMENT_D_ORIGINE"
    assert outil.main(["inscrire-verdict-passe", str(chemin), "--racine", str(racine)]) == 2, "une seule fois"


def test_le_registre_lisible_montre_les_pistes_libres(tmp_path: Path) -> None:
    racine = tmp_path / "depot"
    assert outil.main(["declarer", str(_declaration(tmp_path)), "--racine", str(racine)]) == 0
    assert outil.main(["mesurer", "libre:exemple", str(_trades(tmp_path, -20.0)), "--racine", str(racine)]) == 0
    md, _csv = registre_des_strategies.ecrire(racine)
    texte = md.read_text(encoding="utf-8")
    assert "Pistes libres" in texte and "Exemple : acheter après un signal" in texte


def test_le_banc_ignore_les_types_libres(tmp_path: Path) -> None:
    import banc_des_hypotheses as banc
    lignes = [{"type": "LIBRE_MESURE", "ident": "libre:x", "bilan": {"verdict": "RIEN"}},
              {"type": "LIBRE_GEL", "ident": "libre:x"}]
    assert banc.mesures_du_registre(lignes) == {}
    assert time is not None


def test_le_banc_compte_les_pistes_libres_dans_sa_correction() -> None:
    import banc_des_hypotheses as banc
    lignes = [{"type": "MESURE", "ident": "a"}, {"type": "MESURE", "ident": "b"}, {"type": "LIBRE_MESURE", "ident": "libre:x"}]
    mesures = list(banc.mesures_du_registre(lignes).values())
    assert banc.mesures_pour_la_correction(mesures, lignes) == 3
