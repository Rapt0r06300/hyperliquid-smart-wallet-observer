"""Fills des comptes du labo depuis SQD Portal (13/12/2026) : public, sans clé, en temps réel, filtrable par compte.

Recoupé le 13/12 sur le 17/11/2026 de 00:00 à 01:00 : 59 952 fills de nos 3 comptes les plus actifs, les MÊMES chez
Hydromancer (compte + trade_id), 0 écart de prix, taille, frais, PnL, position de départ, ordre, hash ni heure.
Ici : faux portail (httpx.MockTransport) ; aucun accès réseau."""
from __future__ import annotations

import gzip
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

import httpx
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import sqd_fills as SQ  # noqa: E402
import telecharger_donnees as TD  # noqa: E402

JOUR = "2026-12-01"
T0 = 1796083200 * 1000                       # 01/12/2026 00:00 UTC en ms
#: un bloc par minute dans ce faux portail : bloc n = minute n depuis T0 - 60 min
def _bloc_de(ts_ms: int) -> int:
    return (ts_ms - T0) // 60_000 + 60


def _fill(user: str, tid: int, minute: int, **k) -> dict:
    px = k.get("px", 47450.5)
    px = f"__DEC__{px}" if isinstance(px, Decimal) else px
    return {"user": user, "coin": k.get("coin", "BTC"), "px": px, "sz": 0.00141, "side": "B",
            "time": T0 + minute * 60_000, "startPosition": 577.3, "dir": "Open Long", "closedPnl": -0.057891,
            "hash": "0xabc", "oid": 607579264798, "crossed": False, "fee": -0.000171, "builderFee": None, "tid": tid,
            "cloid": None, "feeToken": "USDC", "builder": None, "twapId": None, "fillIndex": 0}


def _portail(fills: list[dict], *, tete_ms: int, vus: list | None = None, refus: list | None = None,
             par_reponse: int = 2) -> httpx.Client:
    """Faux portail : /head, /timestamps/{s}/block, /stream (filtre user, plage de blocs, 2 blocs par réponse)."""
    refus = refus if refus is not None else []

    def repondre(req: httpx.Request) -> httpx.Response:
        if refus:
            return httpx.Response(refus.pop(0), headers={"Retry-After": "1"}, json={"error": {"code": "overloaded"}})
        chemin = req.url.path
        if chemin.endswith("/head"):
            return httpx.Response(200, json={"number": _bloc_de(tete_ms)})
        if "/timestamps/" in chemin:
            s = int(chemin.split("/timestamps/")[1].split("/")[0])
            return httpx.Response(200, json={"block_number": _bloc_de(s * 1000)})
        corps = req.content
        if req.headers.get("content-encoding") == "gzip":
            corps = gzip.decompress(corps)
        q = json.loads(corps)
        if vus is not None:
            vus.append(q)
        users = set(q["fills"][0]["user"])
        blocs: dict[int, list] = {}
        for f in fills:
            b = _bloc_de(f["time"])
            if f["user"] in users and q["fromBlock"] <= b <= q["toBlock"]:
                blocs.setdefault(b, []).append({k: v for k, v in f.items() if q["fields"]["fill"].get(k)})
        # le vrai portail écrit les nombres en clair (47450.123456789012345) : le faux aussi, sans passer par un float
        textes = [json.dumps({"header": {"number": b, "timestamp": f[0]["time"]}, "fills": f})
                  for b, f in sorted(blocs.items())][:par_reponse]
        lignes = [re.sub(r'"__DEC__([-0-9.]+)"', lambda m: m.group(1), x) for x in textes]
        return httpx.Response(200, text="\n".join(lignes))

    return httpx.Client(transport=httpx.MockTransport(repondre))


def test_un_jour_entier_par_paquets_de_comptes_decimales_exactes_et_inscrit(tmp_path, monkeypatch):
    monkeypatch.setattr(SQ, "PAQUET", 2)                               # 3 comptes -> 2 requêtes par jour
    fills = [_fill("0xaaa", 1, 10, px=Decimal("47450.123456789012345")), _fill("0xbbb", 2, 20), _fill("0xccc", 3, 30),
             _fill("0xaaa", 4, 40), _fill("0xzzz", 5, 50),            # compte non suivi : jamais demandé
             _fill("0xaaa", 6, -5), _fill("0xaaa", 7, 24 * 60 + 5)]  # veille et lendemain (blocs de marge) : écartés
    vus: list = []
    with _portail(fills, tete_ms=T0 + 3 * 86_400_000, vus=vus) as c:
        r = SQ.executer(tmp_path, c, adresses={"0xaaa", "0xbbb", "0xccc"}, depuis=JOUR, aujourdhui="2026-12-02")
    assert r["jours_traites"] == 1 and r["lignes"] == 4
    assert {len(q["fills"][0]["user"]) for q in vus} == {1, 2}        # paquets de 2 adresses au plus
    rel = f"comptes_du_labo/{JOUR}.parquet"
    man = TD.manifeste(tmp_path, SQ.SOURCE)["fichiers"][rel]
    assert man["statut"] == TD.VALIDE and man["lignes"] == 4 and man["jour"] == JOUR and man["comptes_actifs"] == 3
    t = pq.read_table(tmp_path / TD.DOSSIER / SQ.SOURCE / rel)
    assert sorted(t.column("tid").to_pylist()) == [1, 2, 3, 4]
    px = {row["tid"]: row["px"] for row in t.select(["tid", "px"]).to_pylist()}
    assert px[1] == Decimal("47450.123456789012345")                 # aucune décimale perdue (pas de float)
    assert t.schema.field("px").type.id == t.schema.field("fee").type.id   # décimal exact, même type partout
    assert man["sha256"] == TD.sha256_fichier(tmp_path / TD.DOSSIER / SQ.SOURCE / rel)
    meta = pq.ParquetFile(tmp_path / TD.DOSSIER / SQ.SOURCE / rel).metadata   # 13/12 : compressé en amont
    assert {meta.row_group(0).column(i).compression for i in range(meta.num_columns)} == {"ZSTD"}
    with _portail(fills, tete_ms=T0 + 3 * 86_400_000) as c:          # relancé : rien à refaire
        r2 = SQ.executer(tmp_path, c, adresses={"0xaaa", "0xbbb", "0xccc"}, depuis=JOUR, aujourdhui="2026-12-02")
    assert r2["jours_traites"] == 0 and r2["deja_faits"] == 1


def test_un_jour_pas_encore_entier_chez_le_portail_n_est_pas_pris(tmp_path):
    with _portail([_fill("0xaaa", 1, 10)], tete_ms=T0 + 12 * 3_600_000) as c:     # tête du portail à midi
        r = SQ.executer(tmp_path, c, adresses={"0xaaa"}, depuis=JOUR, aujourdhui="2026-12-03")
    assert r["jours_traites"] == 0 and r["pas_encore_entiers"] == 2
    assert TD.manifeste(tmp_path, SQ.SOURCE)["fichiers"] == {}


def test_un_fill_en_double_fait_rejeter_le_jour(tmp_path):
    fills = [_fill("0xaaa", 1, 10), _fill("0xaaa", 1, 10)]           # même bloc, même fillIndex : vrai doublon
    with _portail(fills, tete_ms=T0 + 3 * 86_400_000) as c:
        r = SQ.executer(tmp_path, c, adresses={"0xaaa"}, depuis=JOUR, aujourdhui="2026-12-02")
    assert r["jours_traites"] == 0 and r["rejetes"] == 1
    m = TD.manifeste(tmp_path, SQ.SOURCE)["fichiers"][f"comptes_du_labo/{JOUR}.parquet"]
    assert m["statut"] == TD.REJETE and any("double" in x for x in m["motifs"])


def test_portail_sature_on_attend_le_delai_demande_puis_on_reprend(tmp_path, monkeypatch):
    attentes: list[float] = []
    monkeypatch.setattr(SQ.time, "sleep", attentes.append)
    with _portail([_fill("0xaaa", 1, 10)], tete_ms=T0 + 3 * 86_400_000, refus=[529, 429]) as c:
        r = SQ.executer(tmp_path, c, adresses={"0xaaa"}, depuis=JOUR, aujourdhui="2026-12-02")
    assert r["jours_traites"] == 1 and attentes == [1, 1]


def test_liste_elargie_seuls_les_nouveaux_comptes_sont_demandes_en_complement(tmp_path):
    fills = [_fill("0xaaa", 1, 10), _fill("0xbbb", 2, 20)]
    with _portail(fills, tete_ms=T0 + 3 * 86_400_000) as c:
        SQ.executer(tmp_path, c, adresses={"0xaaa"}, depuis=JOUR, aujourdhui="2026-12-02")
    vus: list = []
    with _portail(fills, tete_ms=T0 + 3 * 86_400_000, vus=vus) as c:
        r = SQ.executer(tmp_path, c, adresses={"0xaaa", "0xbbb"}, depuis=JOUR, aujourdhui="2026-12-02")
    assert r["complements"] == 1 and r["lignes"] == 1
    assert all(q["fills"][0]["user"] == ["0xbbb"] for q in vus)       # 0xaaa n'est pas redemandé
    man = TD.manifeste(tmp_path, SQ.SOURCE)["fichiers"]
    assert len(man) == 2 and all(m["statut"] == TD.VALIDE and m["jour"] == JOUR for m in man.values())
    with _portail(fills, tete_ms=T0 + 3 * 86_400_000) as c:
        r3 = SQ.executer(tmp_path, c, adresses={"0xaaa", "0xbbb"}, depuis=JOUR, aujourdhui="2026-12-02")
    assert r3["deja_faits"] == 1 and r3["complements"] == 0


def test_requete_envoyee_en_clair_et_erreur_du_portail_arret_propre_sans_fichier_partiel(tmp_path):
    # 13/12 : le portail a refusé par intermittence un corps gzip (« Request body didn't contain valid UTF-8 »)
    vus: list[httpx.Request] = []

    def repondre(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/head"):
            return httpx.Response(200, json={"number": 10**9})
        if "/timestamps/" in req.url.path:
            return httpx.Response(200, json={"block_number": 1000})
        vus.append(req)
        return httpx.Response(400, json={"error": {"code": "malformed_request", "message": "Query is too large"}})

    with httpx.Client(transport=httpx.MockTransport(repondre)) as c:
        r = SQ.executer(tmp_path, c, adresses={"0xaaa"}, depuis=JOUR, aujourdhui="2026-12-02")
    assert vus and all("content-encoding" not in q.headers for q in vus)      # corps JSON en clair
    assert json.loads(vus[0].content)["fills"] == [{"user": ["0xaaa"]}]
    assert r["jours_traites"] == 0 and "Query is too large" in r["arret"] and JOUR in r["arret"]
    assert TD.manifeste(tmp_path, SQ.SOURCE)["fichiers"] == {}
    assert not list((tmp_path / TD.DOSSIER / SQ.SOURCE).rglob("*.part"))


def _poussiere(coin: str, index: int) -> dict:
    # conversion automatique de « poussière » spot (13/12, mesuré le 12/12 à 00:00:00.013) : trade_id 0 pour toutes
    return {**_fill("0xaaa", 0, 10, coin=coin), "dir": "Spot Dust Conversion", "fillIndex": index}


def test_conversions_de_poussiere_au_trade_id_zero_ne_sont_pas_des_doublons(tmp_path):
    with _portail([_poussiere("@4", 9), _poussiere("@219", 33)], tete_ms=T0 + 3 * 86_400_000) as c:
        r = SQ.executer(tmp_path, c, adresses={"0xaaa"}, depuis=JOUR, aujourdhui="2026-12-02")
    assert r["jours_traites"] == 1 and r["rejetes"] == 0


def test_jour_rejete_par_l_ancienne_regle_des_doublons_revalide_sans_retelecharger(tmp_path, monkeypatch):
    with _portail([_poussiere("@4", 9), _poussiere("@219", 33)], tete_ms=T0 + 3 * 86_400_000) as c:
        SQ.executer(tmp_path, c, adresses={"0xaaa"}, depuis=JOUR, aujourdhui="2026-12-02")
    rel = f"comptes_du_labo/{JOUR}.parquet"
    man = TD.manifeste(tmp_path, SQ.SOURCE)
    man["fichiers"][rel].update(statut=TD.REJETE, motifs=["2 fills en double (compte + trade_id)"])
    TD._ecrire_manifeste(tmp_path, SQ.SOURCE, man)
    vus: list = []
    with _portail([], tete_ms=T0 + 3 * 86_400_000, vus=vus) as c:
        r = SQ.executer(tmp_path, c, adresses={"0xaaa"}, depuis=JOUR, aujourdhui="2026-12-02")
    assert r["revalides"] == 1 and r["deja_faits"] == 1 and vus == []      # rien de redemandé au portail
    m = TD.manifeste(tmp_path, SQ.SOURCE)["fichiers"][rel]
    assert m["statut"] == TD.VALIDE and m["motifs"] == [] and "revalide" in m
