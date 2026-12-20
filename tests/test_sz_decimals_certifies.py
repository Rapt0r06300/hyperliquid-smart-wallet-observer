"""10/12/2026 — szDecimals CERTIFIÉS (src/hl_observer/datasets/sz_decimals_certifies.py).

La réplication lente Copy-Vault refuse tout ordre sans précision de taille certifiée (fail-closed). Ces précisions
existent au coffre : nos collecteurs ont enregistré telle quelle la réponse de la lecture publique ``meta``
d'Hyperliquid (canal ``instrument_metadata`` du magasin de ticks), et le Certificateur a vérifié ces lots EN PLACE
(``ticks_verifies.sqlite3`` : statut OK, SHA-256 du fichier). Ce que ces tests verrouillent : seul un lot certifié ET
intact est lu ; la réponse BRUTE fait foi et le résumé doit concorder ; la provenance doit être la lecture publique
``meta`` en lecture seule ; deux relevés contradictoires écartent le marché ; rien n'est deviné."""
from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hl_observer.datasets import sz_decimals_certifies as S  # noqa: E402

PROVENANCE = {"access": "read_only", "authenticated": False, "network": "mainnet", "request_type": "meta",
              "transport": "https", "url": "https://api.hyperliquid.xyz/info"}


def _ligne(coin: str, sz: int, *, resume: int | None = None, provenance: dict | None = None, nom: str | None = None) -> dict:
    brut = {"name": nom or coin, "szDecimals": sz, "maxLeverage": 40}
    return {"channel": "instrument_metadata", "instrument": coin, "event_kind": "SNAPSHOT",
            "received_ts_ms": 1_795_576_731_174, "provenance": provenance or PROVENANCE,
            "parsed_summary": {"name": nom or coin, "sz_decimals": sz if resume is None else resume},
            "raw_payload": json.dumps(brut, separators=(",", ":"))}


def _magasin(racine: Path, lots: list[tuple[str, list[dict], str, int]]) -> list[Path]:
    """``lots`` : (coin, lignes, statut, present). Écrit les lots gzip et la base du Certificateur."""
    base = racine / S.ETAT
    base.parent.mkdir(parents=True, exist_ok=True)
    cnx = sqlite3.connect(base)
    cnx.execute("CREATE TABLE shards (chemin TEXT PRIMARY KEY, source TEXT, canal TEXT, sha256 TEXT, statut TEXT, "
                "present INTEGER NOT NULL DEFAULT 1)")
    chemins = []
    for k, (coin, lignes, statut, present) in enumerate(lots):
        rel = Path(S.DOSSIER) / coin / "shards" / f"ticks.{k}.jsonl.gz"
        chemin = racine / rel
        chemin.parent.mkdir(parents=True, exist_ok=True)
        octets = gzip.compress("".join(json.dumps(x) + "\n" for x in lignes).encode("utf-8"))
        chemin.write_bytes(octets)
        cnx.execute("INSERT INTO shards VALUES (?,?,?,?,?,?)", (rel.as_posix(), "hyperliquid_public_rest",
                    "instrument_metadata", hashlib.sha256(octets).hexdigest(), statut, present))
        chemins.append(chemin)
    cnx.commit()
    cnx.close()
    return chemins


def test_les_lots_certifies_donnent_la_precision_de_chaque_marche(tmp_path: Path):
    _magasin(tmp_path, [("BTC", [_ligne("BTC", 5)], "OK", 1), ("ETH", [_ligne("ETH", 4)], "OK", 1),
                        ("BTC", [_ligne("BTC", 5)], "OK", 1)])
    table, rapport = S.lire(tmp_path)
    assert table == {"BTC": 5, "ETH": 4}
    assert rapport["lots_lus"] == 3 and rapport["releves"] == 3 and rapport["lots_refuses"] == {}


def test_un_lot_non_certifie_ou_disparu_n_est_jamais_lu(tmp_path: Path):
    _magasin(tmp_path, [("BTC", [_ligne("BTC", 5)], "SHA_DIFFERENT", 1), ("ETH", [_ligne("ETH", 4)], "OK", 0)])
    table, rapport = S.lire(tmp_path)
    assert table == {} and rapport["lots_lus"] == 0


def test_un_fichier_modifie_depuis_la_certification_est_refuse(tmp_path: Path):
    (chemin,) = _magasin(tmp_path, [("BTC", [_ligne("BTC", 5)], "OK", 1)])
    chemin.write_bytes(gzip.compress((json.dumps(_ligne("BTC", 2)) + "\n").encode("utf-8")))
    table, rapport = S.lire(tmp_path)
    assert table == {} and rapport["lots_refuses"] == {"EMPREINTE_DIFFERENTE": 1}


def test_des_releves_contradictoires_ecartent_le_marche(tmp_path: Path):
    _magasin(tmp_path, [("BTC", [_ligne("BTC", 5)], "OK", 1), ("BTC", [_ligne("BTC", 4)], "OK", 1),
                        ("ETH", [_ligne("ETH", 4)], "OK", 1)])
    table, rapport = S.lire(tmp_path)
    assert table == {"ETH": 4}
    assert rapport["marches_contradictoires"] == {"BTC": [4, 5]}


def test_la_reponse_brute_fait_foi_et_le_resume_doit_concorder(tmp_path: Path):
    _magasin(tmp_path, [("BTC", [_ligne("BTC", 5, resume=4)], "OK", 1),
                        ("ETH", [_ligne("ETH", 4, nom="SOL")], "OK", 1)])
    table, rapport = S.lire(tmp_path)
    assert table == {}
    assert rapport["releves_refuses"] == {"RESUME_DIFFERENT_DE_LA_REPONSE": 1, "NOM_DIFFERENT_DU_MARCHE": 1}


def test_seule_la_lecture_publique_meta_en_lecture_seule_compte(tmp_path: Path):
    autre = dict(PROVENANCE, request_type="spotMeta")
    signee = dict(PROVENANCE, authenticated=True)
    _magasin(tmp_path, [("BTC", [_ligne("BTC", 5, provenance=autre)], "OK", 1),
                        ("ETH", [_ligne("ETH", 4, provenance=signee)], "OK", 1)])
    table, rapport = S.lire(tmp_path)
    assert table == {} and rapport["releves_refuses"] == {"PROVENANCE_NON_CONFORME": 2}


def test_sans_base_du_certificateur_rien_n_est_devine(tmp_path: Path):
    table, rapport = S.lire(tmp_path)
    assert table == {} and rapport["base_absente"] is True


# --- Borne PROUVÉE par les positions certifiées (marchés sans réponse « meta » enregistrée) ---------------------------
# Une position est une somme d'ordres, chacun multiple du pas 10^-szDecimals : ses décimales ne DÉPASSENT jamais
# szDecimals. Un ordre arrondi à ce nombre de décimales est donc toujours accepté par la plateforme (borne faisable).


def test_decimales_d_une_taille_lue():
    assert S.decimales(48.1) == 1 and S.decimales(0.00001) == 5 and S.decimales(-72371.56) == 2
    assert S.decimales(100.0) == 0 and S.decimales(0.0) == 0


def test_un_artefact_de_calcul_ou_une_valeur_non_finie_n_est_pas_une_taille():
    assert S.decimales(0.1 + 0.2) is None          # 0.30000000000000004 : 17 décimales, jamais un pas de taille
    assert S.decimales(float("nan")) is None and S.decimales(float("inf")) is None


def test_borne_des_portefeuilles_par_marche():
    portefeuilles = {"0xa": [(1, 10.0, {"BTC": 0.01402, "ETH": 1.5}), (2, 10.0, {"BTC": 0.1, "ETH": -2.25})],
                     "0xb": [(1, 5.0, {"xyz:NVDA": 3.0, "ETH": 0.1 + 0.2})]}
    bornes, rapport = S.bornes_des_portefeuilles(portefeuilles)
    assert bornes == {"BTC": 5, "ETH": 2, "xyz:NVDA": 0}
    assert rapport["tailles_lues"] == 5 and rapport["artefacts"] == {"ETH": 1}


def test_table_exacte_d_abord_puis_borne_prouvee():
    table, controle = S.table_de_precision({"BTC": 5, "SOL": 2}, {"BTC": 5, "SOL": 2, "PENDLE": 0})
    assert table == {"BTC": 5, "SOL": 2, "PENDLE": 0}
    assert controle["sources"] == {"EXACTE_META_CERTIFIEE": 2, "BORNE_PROUVEE_POSITIONS": 1}
    assert controle["controle_sur_marches_communs"] == {"egales": 2, "en_dessous": [], "au_dessus": []}
    assert controle["bornes_retenues"] is True


def test_une_borne_au_dessus_de_l_exacte_rejette_toutes_les_bornes():
    # au-dessus = la méthode n'est pas sûre (pas de taille changé, valeur reconstruite...) : on ne garde que l'exact
    table, controle = S.table_de_precision({"BTC": 5}, {"BTC": 6, "PENDLE": 0})
    assert table == {"BTC": 5}
    assert controle["bornes_retenues"] is False and controle["controle_sur_marches_communs"]["au_dessus"] == [["BTC", 6, 5]]


def test_une_borne_en_dessous_reste_faisable_et_est_dite():
    table, controle = S.table_de_precision({"BTC": 5}, {"BTC": 4, "PENDLE": 0})
    assert table == {"BTC": 5, "PENDLE": 0}
    assert controle["controle_sur_marches_communs"]["en_dessous"] == [["BTC", 4, 5]] and controle["bornes_retenues"]


def test_sans_marche_commun_pour_controler_les_bornes_ne_sont_pas_retenues():
    table, controle = S.table_de_precision({}, {"PENDLE": 0})
    assert table == {} and controle["bornes_retenues"] is False


def test_une_reponse_future_ne_contamine_pas_la_precision_passee(tmp_path: Path):
    ancienne, future = _ligne("BTC", 5), _ligne("BTC", 4)
    ancienne["received_ts_ms"], future["received_ts_ms"] = 100, 201
    _magasin(tmp_path, [("BTC", [ancienne, future], "OK", 1)])
    table, rapport = S.lire(tmp_path, disponible_avant_ms=200)
    assert table == {"BTC": 5}
    assert rapport["releves_refuses"] == {"RECEPTION_POSTERIEURE_AU_CUTOFF": 1}
    assert S.lire(tmp_path)[0] == {}
    assert S.lire(tmp_path, disponible_avant_ms=201)[0] == {}


def test_reception_et_provenance_non_prouvees_exclues_du_cutoff(tmp_path: Path):
    sans_reception, mauvaise_source = _ligne("BTC", 5), _ligne("ETH", 4)
    sans_reception.pop("received_ts_ms")
    mauvaise_source["received_ts_ms"] = 100
    mauvaise_source["provenance"] = dict(PROVENANCE, network="testnet")
    _magasin(tmp_path, [("BTC", [sans_reception], "OK", 1), ("ETH", [mauvaise_source], "OK", 1)])
    table, rapport = S.lire(tmp_path, disponible_avant_ms=100)
    assert table == {}
    assert rapport["releves_refuses"] == {"RECEPTION_NON_PROUVEE": 1, "PROVENANCE_CAUSALE_NON_CONFORME": 1}


def test_cutoff_invalide_refuse(tmp_path: Path):
    import pytest

    for valeur in (True, 0, -1, 1.5):
        with pytest.raises(ValueError, match="cutoff"):
            S.lire(tmp_path, disponible_avant_ms=valeur)


def test_historique_respecte_reception_et_contradictions(tmp_path: Path):
    a, b, c = _ligne("BTC", 5), _ligne("BTC", 5), _ligne("BTC", 4)
    a["received_ts_ms"], b["received_ts_ms"], c["received_ts_ms"] = 100, 150, 200
    _magasin(tmp_path, [("BTC", [c, a, b, a], "OK", 1)])
    historique, _ = S.lire_historique(tmp_path)
    assert historique == {"BTC": ((100, 5), (150, 5), (200, 4))}
    assert S.precision_a(historique, "BTC", 99) is None
    assert S.precision_a(historique, "BTC", 100) == 5
    assert S.precision_a(historique, "BTC", 199) == 5
    assert S.precision_a(historique, "BTC", 200) is None
    assert S.precision_a(historique, "ETH", 200) is None
    assert S.precision_a(historique, "BTC", True) is None


def test_resume_malforme_est_refuse_sans_interrompre_la_lecture(tmp_path: Path):
    mauvais = _ligne("BTC", 5)
    mauvais["parsed_summary"] = [5]
    _magasin(tmp_path, [("BTC", [mauvais], "OK", 1), ("ETH", [_ligne("ETH", 4)], "OK", 1)])
    table, rapport = S.lire_historique(tmp_path)
    assert table == {"ETH": ((1_795_576_731_174, 4),)}
    assert rapport["releves_refuses"] == {"RESUME_DIFFERENT_DE_LA_REPONSE": 1}
