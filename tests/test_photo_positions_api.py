"""Photo des positions des comptes du labo par l'API publique (lecture seule, 13/12/2026). La collecte en direct est
arrêtée : sans photo, plus aucune ancre pour reconstruire les positions depuis les fills après le 17/11/2026. Faux
réseau en mémoire."""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import photo_positions_api as PA  # noqa: E402
import telecharger_donnees as TD  # noqa: E402

DEBUT_MS = 1_797_190_000_000            # 13/12/2026 vers 20:46 UTC


def _etat(t: int, positions: list[tuple[str, str]], valeur: str = "1000.5") -> dict:
    return {"marginSummary": {"accountValue": valeur}, "time": t,
            "assetPositions": [{"type": "oneWay", "position": {"coin": c, "szi": s, "entryPx": "1.0"}}
                               for c, s in positions]}


class Horloge:
    def __init__(self):
        self.ms, self.pauses = DEBUT_MS, []

    def maintenant_ms(self) -> int:
        return self.ms

    def dormir(self, s: float) -> None:
        self.pauses.append(s)
        self.ms += int(s * 1000)


def _faux(reponses: dict, echecs: set[str] = frozenset()):
    appels: list[str] = []

    def demander(adresse: str) -> dict:
        appels.append(adresse)
        if adresse in echecs:
            raise OSError("coupure")
        return reponses[adresse]
    return demander, appels


def test_photo_garde_chaque_position_telle_quelle_avec_l_instant_de_chaque_compte(tmp_path):
    h = Horloge()
    rep = {"0xa": _etat(DEBUT_MS + 5, [("BTC", "-0.01"), ("HYPE", "1250.70")]), "0xb": _etat(DEBUT_MS + 130, []),
           "0xc": _etat(DEBUT_MS + 260, [("ETH", "3.0000")])}
    demander, appels = _faux(rep)
    r = PA.photo(tmp_path, {"0xc", "0xa", "0xb"}, demander=demander, maintenant_ms=h.maintenant_ms, dormir=h.dormir)
    assert r["comptes"] == 3 and r["positions"] == 3 and r["erreurs"] == []
    man = TD.manifeste(tmp_path, PA.SOURCE)["fichiers"]
    jour = "2026-12-13"
    rels = sorted(man)
    assert rels == [f"photos/{jour}/brut_{DEBUT_MS}.ndjson.gz", f"photos/{jour}/comptes_{DEBUT_MS}.parquet",
                    f"photos/{jour}/positions_{DEBUT_MS}.parquet"]
    assert all(m["statut"] == TD.VALIDE for m in man.values())
    t = pq.read_table(tmp_path / TD.DOSSIER / PA.SOURCE / rels[2]).to_pylist()
    # chaque taille telle que l'API l'écrit (chaîne exacte), l'instant donné PAR L'API pour CE compte
    assert t == [{"user": "0xa", "market": "BTC", "size": "-0.01", "time_ms": DEBUT_MS + 5},
                 {"user": "0xa", "market": "HYPE", "size": "1250.70", "time_ms": DEBUT_MS + 5},
                 {"user": "0xc", "market": "ETH", "size": "3.0000", "time_ms": DEBUT_MS + 260}]
    c = pq.read_table(tmp_path / TD.DOSSIER / PA.SOURCE / rels[1]).to_pylist()
    assert [(x["user"], x["positions"], x["time_ms"]) for x in c] == [("0xa", 2, DEBUT_MS + 5), ("0xb", 0, DEBUT_MS + 130),
                                                                      ("0xc", 1, DEBUT_MS + 260)]
    brut = [json.loads(x) for x in gzip.decompress((tmp_path / TD.DOSSIER / PA.SOURCE / rels[0]).read_bytes()).splitlines()]
    assert [b["reponse"] for b in brut] == [rep["0xa"], rep["0xb"], rep["0xc"]]       # réponse entière gardée
    m = man[rels[2]]
    assert m["debut_ms"] == DEBUT_MS and m["comptes"] == 3 and m["instant"] == "PAR_COMPTE"


def test_compte_en_echec_nomme_jamais_invente(tmp_path):
    h = Horloge()
    demander, appels = _faux({"0xa": _etat(DEBUT_MS, [("BTC", "1")])}, echecs={"0xb"})
    r = PA.photo(tmp_path, {"0xa", "0xb"}, demander=demander, maintenant_ms=h.maintenant_ms, dormir=h.dormir)
    assert r["comptes"] == 1 and r["erreurs"] == ["0xb"] and appels.count("0xb") == PA.ESSAIS
    c = pq.read_table(tmp_path / TD.DOSSIER / PA.SOURCE / f"photos/2026-12-13/comptes_{DEBUT_MS}.parquet")
    assert c.column("user").to_pylist() == ["0xa"]                                    # jamais une ligne inventée
    assert TD.manifeste(tmp_path, PA.SOURCE)["fichiers"][f"photos/2026-12-13/comptes_{DEBUT_MS}.parquet"]["erreurs"] == ["0xb"]


def test_reponse_illisible_refusee(tmp_path):
    h = Horloge()
    demander, _ = _faux({"0xa": {"assetPositions": []}, "0xb": _etat(DEBUT_MS, [])})    # 0xa sans instant
    r = PA.photo(tmp_path, {"0xa", "0xb"}, demander=demander, maintenant_ms=h.maintenant_ms, dormir=h.dormir)
    assert r["erreurs"] == ["0xa"] and r["comptes"] == 1


def test_rythme_tient_le_budget_de_poids_de_l_api(tmp_path):
    h = Horloge()
    adresses = {f"0x{i:03x}" for i in range(50)}
    demander, _ = _faux({a: _etat(DEBUT_MS, []) for a in adresses})
    PA.photo(tmp_path, adresses, demander=demander, maintenant_ms=h.maintenant_ms, dormir=h.dormir)
    duree_min = (h.ms - DEBUT_MS) / 60_000
    assert 50 * PA.POIDS / duree_min <= PA.BUDGET_POIDS_MIN               # jamais plus vite que le budget de l'API


def test_une_seule_photo_par_jour(tmp_path):
    h = Horloge()
    demander, appels = _faux({"0xa": _etat(DEBUT_MS, [])})
    PA.photo(tmp_path, {"0xa"}, demander=demander, maintenant_ms=h.maintenant_ms, dormir=h.dormir)
    n = len(appels)
    r = PA.photo(tmp_path, {"0xa"}, demander=demander, maintenant_ms=h.maintenant_ms, dormir=h.dormir)
    assert r["deja_fait"] and len(appels) == n


def test_reseau_coupe_arret_propre_sans_photo_partielle(tmp_path):
    # coupure durable : ~20 s d'essais par compte feraient durer la photo des dizaines d'heures ; on s'arrête après
    # ECHECS_DE_SUITE comptes en échec d'affilée, sans rien écrire, pour pouvoir reprendre la photo du jour
    h = Horloge()
    adresses = {f"0x{i:03x}" for i in range(200)}
    demander, appels = _faux({}, echecs=adresses)
    r = PA.photo(tmp_path, adresses, demander=demander, maintenant_ms=h.maintenant_ms, dormir=h.dormir)
    assert r["arret"] and len(appels) == PA.ECHECS_DE_SUITE * PA.ESSAIS
    assert not TD.manifeste(tmp_path, PA.SOURCE)["fichiers"]
    demander2, _ = _faux({a: _etat(DEBUT_MS, []) for a in adresses})
    assert PA.photo(tmp_path, adresses, demander=demander2, maintenant_ms=h.maintenant_ms, dormir=h.dormir)["comptes"] == 200
