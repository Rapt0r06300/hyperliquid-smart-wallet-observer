"""Actions d'Hyperliquid pendant que Wall Street est fermée : le mouvement de la fermeture se recolle-t-il ? (4/12/2026)

Florent, le 4/12/2026, sur l'idée 7 (« les actions sur Hyperliquid quand Wall Street est fermée ») : « Oui ». Les
contrats « xyz: » se traitent jour et nuit ; leur référence ne cote que pendant la séance de New York. La mesure : le
mouvement pendant la fermeture (nuit ou week-end), lu 30 min avant l'ouverture, annonce-t-il le mouvement qui suit ?
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import actions_hors_seance as A  # noqa: E402

H = 3_600_000


def _utc(jour: str, heure: int, minute: int = 0) -> int:
    import datetime as dt

    a, m, j = (int(x) for x in jour.split("-"))
    return int(dt.datetime(a, m, j, heure, minute, tzinfo=dt.timezone.utc).timestamp() * 1000)


def test_les_seances_de_new_york_suivent_l_heure_d_ete_les_feries_et_les_demi_journees() -> None:
    s = {j: (o, f) for j, o, f in A.seances("2026-07-01", "2026-12-04")}
    assert s["2026-07-06"] == (_utc("2026-07-06", 13, 30), _utc("2026-07-06", 20)), "heure d'été : 13 h 30 – 20 h UTC"
    assert s["2026-12-01"] == (_utc("2026-12-01", 14, 30), _utc("2026-12-01", 21)), "heure d'hiver : 14 h 30 – 21 h UTC"
    assert "2026-11-26" not in s and "2026-07-03" not in s and "2026-11-28" not in s, "férié, férié, samedi"
    assert s["2026-11-27"][1] == _utc("2026-11-27", 18), "lendemain de Thanksgiving : clôture à 13 h (New York)"


def test_une_fermeture_de_plus_d_un_jour_compte_comme_un_week_end() -> None:
    f = {time_jour: t for time_jour, _c, _o, t in A.fermetures(A.seances("2026-11-18", "2026-12-02"))}
    assert f["2026-11-18"] == "nuit" and f["2026-11-20"] == "week-end"
    assert f["2026-11-25"] == "week-end", "mercredi soir -> vendredi : Thanksgiving au milieu"


def _bougie(t: int, o: float, c: float, v: float = 10.0, recu: int | None = None) -> dict:
    return {"open_ts_ms": t, "o": o, "c": c, "v": v, "recv_ms": recu if recu is not None else t + 2 * H}


def test_contrer_un_mouvement_de_fermeture_rapporte_le_retour_moins_tous_les_couts() -> None:
    cloture, ouverture = _utc("2026-12-01", 21), _utc("2026-12-02", 14, 30)
    decision = ouverture - 30 * 60_000                                  # 14 h UTC
    b = A.Bougies.depuis([_bougie(cloture - H, 99, 100), _bougie(decision - H, 101, 102), _bougie(decision, 102, 101.5),
                          _bougie(decision + H, 101.5, 101)])
    couts = {"frais_aller_retour_pb": 1.8, "demi_ecart_avant_pb": 3.0, "demi_ecart_seance_pb": 1.0}
    funding = {decision + H: 0.0001}                                     # payé à 15 h, pendant une tenue de 2 h
    t = A.trades_d_une_fermeture(b, funding, cloture=cloture, ouverture=ouverture, couts=couts)
    assert abs(t["mouvement_pb"] - 200.0) < 1e-9
    brut = -(101.0 / 102.0 - 1.0) * 1e4                                 # on vend à 102, on rachète à 101
    attendu_2h = brut - 1.8 - 3.0 - 1.0 + 1.0                            # une vente REÇOIT le funding positif (+1 pb)
    assert abs(t["net_pb"][("contrer", 2)] - attendu_2h) < 1e-9
    assert abs(t["net_pb"][("suivre", 2)] - (-brut - 1.8 - 3.0 - 1.0 - 1.0)) < 1e-9
    assert ("contrer", 7) not in t["net_pb"], "pas de bougie à la sortie : pas de trade (jamais deviné)"


def test_une_heure_sans_transaction_ou_une_bougie_inachevee_ne_donne_pas_de_prix() -> None:
    cloture, ouverture = _utc("2026-12-01", 21), _utc("2026-12-02", 14, 30)
    decision = ouverture - 30 * 60_000
    sans = A.Bougies.depuis([_bougie(cloture - H, 99, 100), _bougie(decision - H, 101, 102, v=0.0), _bougie(decision, 102, 101)])
    assert A.trades_d_une_fermeture(sans, {}, cloture=cloture, ouverture=ouverture, couts={}) is None
    inachevee = A.Bougies.depuis([_bougie(cloture - H, 99, 100), _bougie(decision - H, 101, 102, recu=decision - H + 60_000),
                                  _bougie(decision, 102, 101)])
    assert A.trades_d_une_fermeture(inachevee, {}, cloture=cloture, ouverture=ouverture, couts={}) is None
    corrigee = A.Bougies.depuis([_bougie(decision - H, 101, 102, recu=decision - H + 60_000), _bougie(decision - H, 101, 103)])
    assert corrigee.cloture(decision - H) == 103, "la version reçue après la fin de l'heure l'emporte"


def test_la_borne_basse_se_calcule_par_fermeture_pas_par_trade() -> None:
    lignes = [("f1", 10.0), ("f1", 10.0), ("f1", 10.0), ("f2", -2.0), ("f3", 4.0)]
    r = A.borne(lignes, niveau=0.95)
    assert r["fermetures"] == 3 and r["trades"] == 5 and abs(r["moyenne_par_fermeture_pb"] - 4.0) < 1e-9
