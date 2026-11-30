"""Archive publique Binance : zips lus en mémoire, remontée arrêtée au premier mois absent, refus = arrêt, reprise."""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import collecter_binance_archive as A  # noqa: E402
import collecter_binance_funding as B  # noqa: E402


def _zip(texte: str) -> bytes:
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        z.writestr("donnees.csv", texte)
    return tampon.getvalue()


def test_les_lignes_chiffrees_sont_gardees_l_en_tete_et_le_reste_ecartes():
    f = A.reglements(A.lignes_du_zip(_zip("calc_time,funding_interval_hours,last_funding_rate\n1722470400000,8,0.0001\ncasse\n1722499200000,8,-0.0002\n")))
    assert f == [{"t": 1722470400000, "taux": 0.0001, "prix": None}, {"t": 1722499200000, "taux": -0.0002, "prix": None}]
    p = A.clotures(A.lignes_du_zip(_zip("open_time,open,high,low,close,volume\n1722470400000,10,12,9,11.5,1000\n")))
    assert p == [{"t": 1722470400000 + 86_400_000, "prix": 11.5}]                    # la clôture vaut pour la FIN du jour
    assert A.mois_a_lire((2025, 1), (2024, 11)) == ["2025-01", "2024-12", "2024-11"]


def test_la_remontee_s_arrete_au_premier_mois_absent_et_la_reprise_ne_relit_rien(tmp_path):
    demandes = []

    def lire(url):
        demandes.append(url)
        if "ABSENTUSDT" in url or ("BTCUSDT" in url and "2024-10" in url):
            return None                                               # contrat inconnu ; BTC « coté » depuis 2024-11 seulement
        return _zip("1730419200000,8,0.0001\n") if "fundingRate" in url else _zip("1730419200000,1,2,0.5,1.5,9\n")

    b = A.collecter(tmp_path, ["BTC", "ABSENT", "xyz:NVDA"], (2024, 12), lire=lire, dormir=lambda s: None)
    assert (b["contrats_lus"], b["absents"], b["fichiers"]) == (1, 1, 4)             # deux mois lus pour BTC, deux fichiers par mois
    m = json.loads((tmp_path / B.DOSSIER / "MANIFESTE.json").read_text(encoding="utf-8"))
    assert m["contrats"]["BTCUSDT"]["mois"] == ["2024-11", "2024-12"] and m["absents"] == ["ABSENTUSDT"]
    assert (tmp_path / B.DOSSIER / "prix" / "BTCUSDT.jsonl").read_text(encoding="utf-8").count("\n") == 1      # même jour relu deux fois : une ligne
    n = len(demandes)
    assert A.collecter(tmp_path, ["BTC", "ABSENT"], (2024, 12), lire=lire, dormir=lambda s: None)["deja_faits"] == 2 and len(demandes) == n


def test_un_refus_de_la_source_arrete_tout(tmp_path):
    def lire(url):
        raise B.Refus("HTTP 403")

    b = A.collecter(tmp_path, ["BTC", "ETH"], (2024, 12), lire=lire, dormir=lambda s: None)
    assert "arret" in b and b["contrats_lus"] == 0
