"""Les étapes du rattrapage qui attendent le RÉSEAU tournent pendant les réparations LOCALES (7/12/2026).

Florent : « Le rattrapage doit être ultra rapide sans casser les données, certification aussi ». Mesuré dans la passe
du 6/12 : réparations locales 52 min (processeur et disque), PUIS carnets 2 h (CryptoHFTData, 60 fichiers/min sans
compte), PUIS fills et mouvements de fonds (Hyperliquid, 100 unités/min pour laisser le débit aux collecteurs en direct)
— des heures d'attente réseau mises bout à bout. Trois ressources différentes : elles tournent ensemble. Le débit
réseau pris à chaque source ne change pas (même cadence, même limiteur partagé), seul l'attente cesse de s'additionner.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for candidate in (ROOT / "src", ROOT / "tools"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import rattrapage_complet as RC  # noqa: E402
import rattrapage_trous as RT  # noqa: E402

NOMS = ["3 à 6. Prix, funding, contextes de marché, trades",
        "7. Carnets des heures coupées (CryptoHFTData, sans clé)",
        "8a. Fills des leaders (vérifiés à la source)",
        "8b. Mouvements de fonds des leaders (vérifiés à la source)",
        "8c. Positions des vaults rattrapées depuis les fills (double preuve)"]


def _preparer(tmp_path: Path, monkeypatch, *, trous, carnets, fills, ledger, positions=None) -> None:
    import carnets_externes as CE
    import carte_des_trous as CT
    import rattraper_positions as RPOS
    import verifier_fills as VF

    if positions is not None:
        monkeypatch.setattr(RPOS, "executer", positions)

    (tmp_path / "runtime" / "coffre_certifie").mkdir(parents=True)
    (tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text("{}", encoding="utf-8")
    carte = {"familles": {}, "familles_incompletes": []}
    monkeypatch.setattr(CT, "construire", lambda *_a, **_k: carte)
    monkeypatch.setattr(CT, "afficher", lambda *_a, **_k: None)
    monkeypatch.setattr(CT, "ecrire", lambda *_a, **_k: tmp_path / "carte.json")
    monkeypatch.setattr(CE, "heures_a_chercher", lambda *_a, **_k: [])
    monkeypatch.setattr(CE, "symboles_du_site", lambda *_a, **_k: [])
    monkeypatch.setattr(VF, "vaults_suivis", lambda *_a, **_k: [])
    monkeypatch.setattr(RT, "plan", lambda _carte: [{"cle": "asset_ctx|BTC", "famille": "asset_ctx"}])
    monkeypatch.setattr(RT, "inventaire", lambda *_a, **_k: {"familles": {}})
    monkeypatch.setattr(RT, "afficher_inventaire", lambda *_a, **_k: None)
    monkeypatch.setattr(RT, "ecrire_inventaire", lambda *_a, **_k: tmp_path / "inventaire.json")
    monkeypatch.setattr(RT, "afficher_registre", lambda *_a, **_k: None)
    monkeypatch.setattr(RC, "prendre_le_verrou", lambda _root: (True, ""))
    monkeypatch.setattr(RC, "rendre_le_verrou", lambda _root: None)
    monkeypatch.setattr(RT, "executer", trous)
    monkeypatch.setattr(CE, "executer", carnets)
    monkeypatch.setattr(VF, "executer", fills)
    monkeypatch.setattr(VF, "executer_ledger", ledger)


def _etape(journal: dict, nom: str, duree_s: float, rendu):
    def fonction(*_a, **k):
        journal[nom] = {"debut": time.monotonic(), "kwargs": k}
        time.sleep(duree_s)
        journal[nom]["fin"] = time.monotonic()
        return rendu
    return fonction


def test_les_etapes_reseau_tournent_pendant_les_reparations_locales(tmp_path: Path, monkeypatch) -> None:
    j: dict = {}
    _preparer(tmp_path, monkeypatch,
              trous=_etape(j, "trous", 0.5, {"asset_ctx": {"COMBLE": 1}}),
              carnets=_etape(j, "carnets", 0.4, {"COMBLE": 2}),
              fills=_etape(j, "fills", 0.3, {}),
              ledger=_etape(j, "ledger", 0.15, {}),
              positions=_etape(j, "positions", 0.0, {"rattrapees": 0, "rejetees": 0, "lignes": 0}))
    t0 = time.monotonic()
    resultat = RC.phase_trous(tmp_path, budget_s=10 * 3600)
    duree = time.monotonic() - t0

    assert resultat["etat"] == "FAIT"
    assert list(resultat["bilan"]) == NOMS, "même bilan, mêmes noms, même ordre qu'avant"
    assert resultat["bilan"][NOMS[0]] == {"asset_ctx": {"COMBLE": 1}} and resultat["bilan"][NOMS[1]] == {"COMBLE": 2}
    assert j["carnets"]["debut"] < j["trous"]["fin"], "les carnets n'attendent plus la fin des réparations locales"
    assert j["fills"]["debut"] < j["trous"]["fin"], "les fills non plus"
    assert j["ledger"]["debut"] >= j["fills"]["fin"], "fills puis mouvements : même source (Hyperliquid), l'un après l'autre"
    assert j["positions"]["debut"] >= j["ledger"]["fin"], "8/12 : les positions se rattrapent depuis les fills vérifiés"
    assert duree < 0.85, f"{duree:.2f} s : en file, ce serait 1,35 s"
    assert j["carnets"]["kwargs"]["budget_s"] == RC.CARNETS_PAR_PASSE_S, "la part fixe des carnets (2 h) est gardée"
    lim_fills, lim_ledger = j["fills"]["kwargs"]["limiteur"], j["ledger"]["kwargs"]["limiteur"]
    assert lim_fills is lim_ledger and isinstance(lim_fills, RC._LimiteurPartage), \
        "un seul limiteur Hyperliquid, protégé contre deux réservations simultanées"


def test_une_panne_reseau_est_dite_sans_abandonner_les_reparations_locales(tmp_path: Path, monkeypatch) -> None:
    j: dict = {}

    def fills_en_panne(*_a, **_k):
        raise RuntimeError("panne réseau")

    _preparer(tmp_path, monkeypatch, trous=_etape(j, "trous", 0.2, {}), carnets=_etape(j, "carnets", 0.05, {}),
              fills=fills_en_panne, ledger=_etape(j, "ledger", 0.0, {}), positions=_etape(j, "positions", 0.0, {}))
    resultat = RC.phase_trous(tmp_path, budget_s=3600)
    assert resultat == {"etat": "ECHEC", "erreur": "RuntimeError"}, "dite, comptée, comme avant"
    assert "fin" in j["trous"] and "fin" in j["carnets"], "le travail des autres étapes va au bout, rien de perdu"
    assert "ledger" not in j and "positions" not in j, "après une panne des fills, la suite de la voie ne part pas"


def test_une_panne_locale_arrete_les_etapes_reseau_a_leur_prochain_controle(tmp_path: Path, monkeypatch) -> None:
    j: dict = {}

    def trous_en_panne(*_a, **_k):
        time.sleep(0.05)
        raise RuntimeError("panne locale")

    def reseau(nom):
        def fonction(*_a, arret=None, **_k):
            j[nom] = {"arret_recu": arret is not None}
            limite = time.monotonic() + 5.0
            while time.monotonic() < limite and not (arret is not None and arret.is_set()):
                time.sleep(0.01)
            j[nom]["arrete"] = arret is not None and arret.is_set()
            return {}
        return fonction

    _preparer(tmp_path, monkeypatch, trous=trous_en_panne, carnets=reseau("carnets"), fills=reseau("fills"),
              ledger=reseau("ledger"))
    t0 = time.monotonic()
    resultat = RC.phase_trous(tmp_path, budget_s=3600)
    assert resultat == {"etat": "ECHEC", "erreur": "RuntimeError"}
    assert time.monotonic() - t0 < 2.0, "les étapes réseau s'arrêtent à leur prochain contrôle, pas à la fin du budget"
    assert j["carnets"]["arrete"] and j["fills"]["arrete"], "arrêt PROPRE (chaque étape finit son fichier en cours)"
    assert "ledger" not in j, "après un arrêt, l'étape suivante de la même source ne démarre pas"


def test_le_limiteur_partage_ne_reserve_jamais_deux_fois_le_meme_creneau() -> None:
    class LimiteurLent:                         # lit, laisse la main à un autre fil, puis écrit : la course réelle
        intervalle_s = 0.05

        def __init__(self) -> None:
            self._dernier = 0.0

        def attente(self, maintenant=None):
            t = 100.0 if maintenant is None else float(maintenant)
            dernier = self._dernier
            time.sleep(0.002)
            reste = self.intervalle_s - (t - dernier)
            if reste <= 0:
                self._dernier = t
                return 0.0
            self._dernier = t + reste
            return round(reste, 4)

    partage = RC._LimiteurPartage(LimiteurLent())
    assert partage.intervalle_s == 0.05, "la cadence reste lisible (la pagination des fills s'en sert)"
    rendus: list[float] = []
    fils = [threading.Thread(target=lambda: rendus.append(partage.attente())) for _ in range(8)]
    for f in fils:
        f.start()
    for f in fils:
        f.join()
    assert sorted(rendus) == [round(0.05 * i, 4) for i in range(8)], "un créneau par requête, jamais deux d'un coup"
