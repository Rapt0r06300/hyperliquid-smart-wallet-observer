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



# --------------------------------------------------------------------------- 30/11 : ne s'arreter que sur un vrai refus

def _refus(code):
    from collecter_binance_funding import Refus
    return Refus(f"HTTP {code}")


def test_un_vrai_refus_arrete_mais_une_erreur_passagere_est_reessayee():
    import pytest
    from collecter_binance_funding import Refus
    appels = []
    def bruit(cle):
        appels.append(cle)
        if len(appels) < 3:
            raise _refus(500)
        return b"PAR1"
    assert X.lecteur_robuste(bruit, dormir=lambda _s: None)("k") == b"PAR1" and len(appels) == 3
    with pytest.raises(Refus):
        X.lecteur_robuste(lambda c: (_ for _ in ()).throw(_refus(403)), dormir=lambda _s: None)("k")


def test_un_jeton_expire_est_renouvele_une_fois():
    class Acces:
        _jeton = "vieux"
    acces, vus = Acces(), []
    def lire(cle):
        vus.append(acces._jeton)
        if acces._jeton == "vieux":
            raise _refus(401)
        return b"PAR1"
    def lire_et_renouveler(cle):
        if acces._jeton is None:
            acces._jeton = "neuf"
        return lire(cle)
    assert X.lecteur_robuste(lire_et_renouveler, acces=acces, dormir=lambda _s: None)("k") == b"PAR1"
    assert vus == ["vieux", "neuf"]


def test_une_erreur_persistante_devient_une_erreur_de_fichier_et_la_sonde_continue():
    import pytest
    lire = X.lecteur_robuste(lambda c: (_ for _ in ()).throw(_refus(500)) if "/00/" in c else b"PAR1",
                             dormir=lambda _s: None)
    with pytest.raises(X.ErreurFichier):
        lire("m/2026-11-28/00/BTC_mark_price.parquet")
    assert X.jour_a_des_donnees(lire, "m", "mark_price", "BTC", D1) is True     # l'heure 00 illisible, la 06 repond



# --------------------------------------------------------------------------- 1/12 : un affichage qu'on comprend

def test_le_temps_restant_se_lit_comme_un_humain():
    assert X.duree_lisible(None) == "?" and X.duree_lisible(42) == "42 s" and X.duree_lisible(12 * 60) == "12 min"
    assert X.duree_lisible(3 * 3600 + 5 * 60) == "3 h 05" and X.duree_lisible(2 * 86400 + 4 * 3600) == "2 j 4 h"


def test_la_progression_donne_pourcentage_debit_reste_et_ecrit_son_etat(tmp_path):
    import io
    horloge = iter(range(0, 10_000, 10))
    sortie = io.StringIO()
    etat = tmp_path / "ETAT.json"
    suivi = X.Progression("ETAPE 3/3", 1000, "fichiers", etat=etat, horloge=lambda: next(horloge), sortie=sortie,
                          en_direct=False)
    for _ in range(4):
        suivi.avancer(100, octets=1_000_000, detail="trades 2026-11-29")
    suivi.terminer()
    texte = sortie.getvalue()
    assert "40.0 %" in texte and "400/1 000 fichiers" in texte and "reste ~" in texte and "trades 2026-11-29" in texte
    e = json.loads(etat.read_text(encoding="utf-8"))
    assert e["fait"] == 400 and e["total"] == 1000 and e["pourcentage"] == 40.0 and e["reste_s"] > 0


def test_le_plan_saute_les_jours_deja_ecrits_et_les_symboles_hors_cotation(tmp_path):
    cat = {"hyperliquid_futures": {"trades": ["BTC", "NEUF"], "mark_price": ["BTC", "NEUF"]}}
    fen = {"hyperliquid_futures|BTC": ["2026-11-01", "2026-11-29"], "hyperliquid_futures|NEUF": ["2026-11-29", "2026-11-29"]}
    (tmp_path / "hyperliquid_futures" / "mark_price").mkdir(parents=True)
    (tmp_path / "hyperliquid_futures" / "mark_price" / "2026-11-29.zip").write_bytes(b"x")
    plan = X.plan_des_jours(cat, fen, dt.date(2026, 11, 28), dt.date(2026, 11, 29), tmp_path)
    assert [(ty, j, s) for _, ty, j, s in plan] == [
        ("mark_price", "2026-11-28", ["BTC"]),                       # le 29 deja ecrit ; NEUF n'existait pas le 28
        ("trades", "2026-11-29", ["BTC", "NEUF"]), ("trades", "2026-11-28", ["BTC"])]
