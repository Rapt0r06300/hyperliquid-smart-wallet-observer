"""0xArchive (16/12/2026, compte gratuit de Florent) : liquidations Hyperliquid des jours qu'aucune source n'a.

Faux serveur (httpx.MockTransport), fausse clé : aucun réseau, la vraie clé n'est jamais lue ici.
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import sys
from pathlib import Path

import httpx
import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import oxarchive_liquidations as OX  # noqa: E402
import telecharger_donnees as TD  # noqa: E402

FAUSSE_CLE = "0xa_" + "f" * 64
AUJOURDHUI = dt.date(2026, 12, 16)


def _symbole(nom, *, debut="2025-12-22T00:00:00Z", fin=None, liquidations=True):
    types = ["trades", "liquidations"] if liquidations else ["trades"]
    return {"symbol": nom, "exchange": "hyperliquid", "data_types": types, "coverage_from": "2025-01-01T00:00:00Z",
            "coverage_by_type": {"liquidations": debut} if liquidations else {}, "coverage_to": fin,
            "is_active": fin is None}


def _ligne(sym, instant, tid):
    return {"coin": sym, "symbol": sym, "timestamp": instant, "liquidated_user": "0x" + "1" * 40,
            "liquidator_user": "0x" + "2" * 40, "price": "100", "size": "1", "side": "B", "mark_price": "100",
            "closed_pnl": "-1", "direction": "Close Short", "trade_id": tid, "tx_hash": "0x" + "3" * 64}


class FauxServeur:
    """Répond comme 0xArchive : pages de ``limit`` lignes, curseur opaque, en-têtes de crédits."""

    def __init__(self, lignes, symboles, *, restants=49_000, refus=None):
        self.lignes, self.symboles, self.restants, self.refus = lignes, symboles, restants, refus
        self.appels: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.appels.append(req)
        if req.url.path == "/v1/symbols":
            return httpx.Response(200, json={"success": True, "symbols": self.symboles, "meta": {"request_id": "s"}})
        if self.refus:
            statut, corps, entetes = self.refus.pop(0) if isinstance(self.refus, list) else self.refus
            if statut:
                if isinstance(self.refus, list) and not self.refus:
                    self.refus = None
                return httpx.Response(statut, json=corps, headers=entetes)
        sym = req.url.path.rsplit("/", 1)[-1]
        debut, fin = int(req.url.params["start"]), int(req.url.params["end"])
        toutes = [x for x in self.lignes.get(sym, [])
                  if debut <= OX.instant_ms(x["timestamp"]) <= fin]
        limite = int(req.url.params["limit"])
        depart = int(req.url.params.get("cursor") or 0)
        page = toutes[depart:depart + limite]
        suite = depart + limite < len(toutes)
        self.restants -= max(1, -(-len(page) // 1000))
        meta = {"count": len(page), "request_id": f"r{len(self.appels)}", "has_more": suite, "symbol": sym,
                "venue": "hyperliquid", **({"next_cursor": str(depart + limite)} if suite else {})}
        return httpx.Response(200, json={"success": True, "data": page, "meta": meta},
                              headers={"x-credits-remaining": str(self.restants), "x-credits-limit": "50000"})


def _client(serveur):
    return httpx.Client(transport=httpx.MockTransport(serveur))


@pytest.fixture
def cle(tmp_path):
    f = tmp_path / "secrets" / "0xarchive_cle.txt"
    f.parent.mkdir()
    f.write_text(FAUSSE_CLE + "\n", encoding="utf-8")
    return f


def _executer(root, serveur, cle, **kw):
    with _client(serveur) as c:
        return OX.executer(root, c, aujourdhui=AUJOURDHUI, cle_chemin=cle, dormir=lambda s: None, **kw)


def _fichier(root, jour, sym):
    return root / TD.DOSSIER / OX.SOURCE / OX.JEU / jour / f"{sym}.json.gz"


# --------------------------------------------------------------------------- la clé

def test_sans_fichier_de_cle_rien_ne_part(tmp_path):
    serveur = FauxServeur({}, [_symbole("BTC")])
    bilan = _executer(tmp_path, serveur, tmp_path / "absente.txt")
    assert bilan["etat"] == "SANS_CLE" and serveur.appels == []


def test_un_fichier_de_cle_vide_est_refuse_sans_rien_envoyer(tmp_path):
    vide = tmp_path / "vide.txt"
    vide.write_text("  \n", encoding="utf-8")
    serveur = FauxServeur({}, [_symbole("BTC")])
    bilan = _executer(tmp_path, serveur, vide)
    assert bilan["etat"] == "CLE_VIDE" and serveur.appels == []


def test_la_cle_part_dans_l_en_tete_et_n_est_ecrite_nulle_part(tmp_path, cle):
    serveur = FauxServeur({"BTC": [_ligne("BTC", "2026-11-20T01:00:00.000Z", 1)]}, [_symbole("BTC")])
    bilan = _executer(tmp_path, serveur, cle, jours=["2026-11-20"])
    donnees = [r for r in serveur.appels if r.url.path.startswith("/v1/hyperliquid/")]
    assert donnees and all(r.headers["X-API-Key"] == FAUSSE_CLE for r in donnees)
    assert all("X-API-Key" not in r.headers for r in serveur.appels if r.url.path == "/v1/symbols")
    assert FAUSSE_CLE not in json.dumps(bilan, ensure_ascii=False)
    for f in tmp_path.rglob("*"):
        if f.is_file() and f != cle:
            brut = f.read_bytes()
            brut = gzip.decompress(brut) if f.suffix == ".gz" else brut
            assert FAUSSE_CLE.encode() not in brut, f


# --------------------------------------------------------------------------- les jours et les symboles

def test_la_fenetre_gratuite_va_de_j_moins_29_a_hier_et_jamais_avant_le_22_12_2025():
    jours = OX.fenetre_gratuite(AUJOURDHUI)
    assert jours[0] == "2026-11-17" and jours[-1] == "2026-12-15" and len(jours) == 29
    assert OX.fenetre_gratuite(dt.date(2026, 1, 5))[0] == "2025-12-22"


def test_les_jours_sans_aucune_source_passent_d_abord_puis_les_plus_vieux():
    fenetre = ["2026-11-18", "2026-11-19", "2026-11-20", "2026-12-09", "2026-12-14"]
    ordre = OX.ordonner(fenetre, sans_source={"2026-11-20", "2026-12-09", "2026-12-14"}, complets={"2026-11-19"})
    assert ordre == ["2026-11-20", "2026-12-09", "2026-12-14", "2026-11-18"]


def test_les_symboles_d_un_jour_suivent_leur_couverture_de_liquidations():
    s = [_symbole("BTC"), _symbole("NEUF", debut="2026-12-01T00:00:00Z"), _symbole("RETIRE", fin="2026-11-25T08:00:00Z"),
         _symbole("SANS", liquidations=False)]
    assert OX.symboles_du_jour(s, "2026-11-20") == ["BTC", "RETIRE"]
    assert OX.symboles_du_jour(s, "2026-12-09") == ["BTC", "NEUF"]


# --------------------------------------------------------------------------- le téléchargement

def test_un_jour_est_suivi_page_par_page_et_garde_les_reponses_brutes(tmp_path, cle, monkeypatch):
    monkeypatch.setattr(OX, "LIMITE", 2)
    lignes = [_ligne("BTC", f"2026-11-20T0{h}:00:00.000Z", h) for h in range(5)]
    lignes.append(_ligne("BTC", "2026-11-21T00:00:00.000Z", 99))           # lendemain : pas demandé
    serveur = FauxServeur({"BTC": lignes}, [_symbole("BTC")])
    bilan = _executer(tmp_path, serveur, cle, jours=["2026-11-20"])
    contenu = json.loads(gzip.decompress(_fichier(tmp_path, "2026-11-20", "BTC").read_bytes()))
    pages = [json.loads(p) for p in contenu["pages"]]
    assert [len(p["data"]) for p in pages] == [2, 2, 1]
    assert [x["trade_id"] for p in pages for x in p["data"]] == [0, 1, 2, 3, 4]
    m = TD.manifeste(tmp_path, OX.SOURCE)["fichiers"]["liquidations/2026-11-20/BTC.json.gz"]
    assert m["statut"] == TD.VALIDE and m["jour"] == "2026-11-20" and m["lignes"] == 5 and len(m["request_ids"]) == 3
    assert bilan["lignes"] == 5
    fin_ms = int(dt.datetime(2026, 11, 21, tzinfo=dt.timezone.utc).timestamp() * 1000) - 1
    assert {int(r.url.params["end"]) for r in serveur.appels if "liquidations" in r.url.path} == {fin_ms}


def test_une_ligne_hors_du_jour_ou_d_un_autre_symbole_fait_rejeter_le_fichier(tmp_path, cle):
    class Menteur(FauxServeur):
        def __call__(self, req):
            r = super().__call__(req)
            if "liquidations" in req.url.path:
                j = r.json()
                j["data"].append(_ligne("ETH", "2026-11-22T00:00:00.000Z", 7))
                return httpx.Response(200, json=j, headers=r.headers)
            return r

    serveur = Menteur({"BTC": [_ligne("BTC", "2026-11-20T01:00:00.000Z", 1)]}, [_symbole("BTC")])
    _executer(tmp_path, serveur, cle, jours=["2026-11-20"])
    m = TD.manifeste(tmp_path, OX.SOURCE)["fichiers"]["liquidations/2026-11-20/BTC.json.gz"]
    assert m["statut"] == TD.REJETE and any("ETH" in x for x in m["motifs"]) and any("hors du jour" in x for x in m["motifs"])
    assert not OX.jours_complets(tmp_path)


def test_un_jour_n_est_complet_que_si_tous_ses_symboles_sont_valides(tmp_path, cle):
    serveur = FauxServeur({"BTC": [_ligne("BTC", "2026-11-20T01:00:00.000Z", 1)]}, [_symbole("BTC"), _symbole("ETH")])
    _executer(tmp_path, serveur, cle, jours=["2026-11-20"])
    jours = json.loads((tmp_path / TD.DOSSIER / OX.SOURCE / "JOURS.json").read_text(encoding="utf-8"))["jours"]
    assert jours["2026-11-20"]["attendus"] == 2 and jours["2026-11-20"]["complet"] is True     # ETH : 0 liquidation, vérifié
    assert OX.jours_complets(tmp_path) == {"2026-11-20"}


def test_un_symbole_deja_valide_n_est_pas_redemande(tmp_path, cle):
    serveur = FauxServeur({"BTC": [_ligne("BTC", "2026-11-20T01:00:00.000Z", 1)]}, [_symbole("BTC")])
    _executer(tmp_path, serveur, cle, jours=["2026-11-20"])
    avant = len(serveur.appels)
    bilan = _executer(tmp_path, serveur, cle, jours=["2026-11-20"])
    assert [r.url.path for r in serveur.appels[avant:]] == ["/v1/symbols"] and bilan["deja_la"] == 1


# --------------------------------------------------------------------------- crédits et refus

def test_sous_la_reserve_de_credits_plus_rien_ne_part(tmp_path, cle):
    serveur = FauxServeur({}, [_symbole(s) for s in ("AAA", "BBB", "CCC")], restants=OX.RESERVE_CREDITS + 1)
    bilan = _executer(tmp_path, serveur, cle, jours=["2026-11-20"])
    assert bilan["etat"] == "RESERVE_DE_CREDITS" and len([r for r in serveur.appels if "liquidations" in r.url.path]) == 1


def test_trop_vite_on_attend_le_delai_demande_puis_on_reprend(tmp_path, cle):
    attentes = []
    serveur = FauxServeur({"BTC": [_ligne("BTC", "2026-11-20T01:00:00.000Z", 1)]}, [_symbole("BTC")],
                          refus=[(429, {"error_code": "rate_limited", "retry_after": 3}, {})])
    with _client(serveur) as c:
        bilan = OX.executer(tmp_path, c, aujourdhui=AUJOURDHUI, cle_chemin=cle, dormir=attentes.append,
                            jours=["2026-11-20"])
    assert 3 in attentes and bilan["valides"] == 1


@pytest.mark.parametrize("statut,corps,etat", [
    (429, {"error_code": "insufficient_credits"}, "CREDITS_EPUISES"),
    (401, {"error_code": "unauthorized"}, "CLE_REFUSEE"),
])
def test_credits_epuises_ou_cle_refusee_arretent_tout(tmp_path, cle, statut, corps, etat):
    serveur = FauxServeur({}, [_symbole("AAA"), _symbole("BBB")], refus=(statut, corps, {}))
    bilan = _executer(tmp_path, serveur, cle, jours=["2026-11-20"])
    assert bilan["etat"] == etat and len([r for r in serveur.appels if "liquidations" in r.url.path]) == 1
    assert FAUSSE_CLE not in json.dumps(bilan, ensure_ascii=False)


def test_un_seul_symbole_rejete_laisse_le_jour_incomplet_et_le_nomme(tmp_path, cle):
    class MentSurEth(FauxServeur):
        def __call__(self, req):
            r = super().__call__(req)
            if req.url.path.endswith("/ETH"):
                j = r.json()
                j["data"].append(_ligne("SOL", "2026-11-20T02:00:00.000Z", 8))
                return httpx.Response(200, json=j, headers=r.headers)
            return r

    serveur = MentSurEth({"BTC": [_ligne("BTC", "2026-11-20T01:00:00.000Z", 1)]}, [_symbole("BTC"), _symbole("ETH")])
    bilan = _executer(tmp_path, serveur, cle, jours=["2026-11-20"])
    e = bilan["jours"]["2026-11-20"]
    assert e == {"attendus": 2, "valides": 1, "complet": False, "manquants": ["ETH"]} and bilan["rejetes"] == 1
    assert OX.jours_complets(tmp_path) == set()


def test_hier_n_est_pris_que_six_heures_apres_sa_fin_pour_ne_pas_figer_un_jour_encore_en_cours_d_ingestion():
    """16/12 : 0xArchive ne dit pas jusqu'où un symbole actif est ingéré (pas de coverage_to). Pris à 00:10 UTC, hier
    pourrait manquer ses dernières minutes et serait pourtant noté complet. Le jour de référence recule donc de 6 h."""
    utc = dt.timezone.utc
    assert OX.jour_de_reference(dt.datetime(2026, 12, 16, 3, 0, tzinfo=utc)) == dt.date(2026, 12, 15)
    assert OX.fenetre_gratuite(OX.jour_de_reference(dt.datetime(2026, 12, 16, 3, 0, tzinfo=utc)))[-1] == "2026-12-14"
    assert OX.jour_de_reference(dt.datetime(2026, 12, 16, 6, 0, tzinfo=utc)) == dt.date(2026, 12, 16)
    assert OX.fenetre_gratuite(OX.jour_de_reference(dt.datetime(2026, 12, 16, 7, 0, tzinfo=utc)))[-1] == "2026-12-15"


def test_sans_date_donnee_la_fenetre_part_du_jour_de_reference_avec_sa_marge(tmp_path, cle, monkeypatch):
    vus = []
    monkeypatch.setattr(OX, "jour_de_reference", lambda maintenant: vus.append(maintenant) or dt.date(2025, 12, 22))
    serveur = FauxServeur({}, [_symbole("AAA")])
    with _client(serveur) as c:
        bilan = OX.executer(tmp_path, c, cle_chemin=cle, dormir=lambda s: None, dire=lambda s: None)
    assert len(vus) == 1 and vus[0].tzinfo is not None
    assert bilan["etat"] == "RIEN_A_FAIRE" and serveur.appels == []
