"""Telechargement maximal CryptoHFTData : dichotomie des fenetres, ZIP octet pour octet, manifeste, reprise."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import telecharger_cryptohftdata_max as X  # noqa: E402

D0, D1 = dt.date(2025, 9, 29), dt.date(2026, 11, 29)


def _serveur(premier, dernier, absents=()):
    def lire(cle):
        marche, jour, heure, reste = cle.split("/")
        d = dt.date.fromisoformat(jour)
        if not (premier <= d <= dernier) or (jour, int(heure)) in absents:
            return None
        return b"PAR1" + cle.encode()
    return lire


def test_la_fenetre_de_cotation_est_trouvee_par_dichotomie():
    lire = _serveur(dt.date(2026, 3, 14), dt.date(2026, 10, 2))
    assert X.fenetre_de_cotation(lire, "m", "mark_price", "AAA", D0, D1) == ("2026-03-14", "2026-10-02")
    lire = _serveur(D0, D1)                                     # cote tout le temps
    assert X.fenetre_de_cotation(lire, "m", "mark_price", "AAA", D0, D1) == (D0.isoformat(), D1.isoformat())
    assert X.fenetre_de_cotation(lambda c: None, "m", "mark_price", "AAA", D0, D1) is None


def test_un_jour_est_ecrit_octet_pour_octet_avec_son_manifeste(tmp_path):
    lire = _serveur(D0, D1, absents={("2026-11-29", 5)})
    ligne = X.ecrire_jour(tmp_path, "hyperliquid_futures", "trades", "2026-11-29", ["BTC", "xyz:TSLA"], lire, en_parallele=4)
    assert ligne["fichiers"] == 46 and ligne["absents"] == 2 and ligne["erreurs"] == 0
    with zipfile.ZipFile(tmp_path / "hyperliquid_futures" / "trades" / "2026-11-29.zip") as z:
        m = json.loads(z.read("MANIFESTE.json"))
        for f in m["fichiers"]:
            octets = z.read(f["membre"])
            assert hashlib.sha256(octets).hexdigest() == f["sha256"] and octets == lire(f["cle"])
        assert any(f["symbole"] == "xyz:TSLA" and "__" in f["membre"] for f in m["fichiers"])   # « : » interdit dans un nom
        assert m["origine"].startswith("SOURCE EXTERNE")
    assert not list(tmp_path.rglob("*.tmp.zip"))                 # ecriture atomique : aucun temporaire laisse


def test_une_erreur_reseau_est_consignee_pas_prise_pour_un_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(X.time, "sleep", lambda _s: None)
    def lire(cle):
        if "/03/" in cle:
            raise TimeoutError("lent")
        return b"PAR1"
    ligne = X.ecrire_jour(tmp_path, "m", "orderbook", "2026-11-29", ["BTC"], lire, en_parallele=2)
    assert ligne["erreurs"] == 1 and ligne["absents"] == 0 and ligne["fichiers"] == 23


def test_l_ordre_des_types_va_du_plus_utile_au_plus_lourd():
    assert X.ordre_des_types("hyperliquid_futures", ["orderbook", "trades", "open_interest", "mark_price"]) == [
        "mark_price", "open_interest", "trades", "orderbook"]
    assert X.ordre_des_types("hyperliquid_spot", ["orderbook", "nouveau", "trades"]) == ["trades", "orderbook", "nouveau"]
