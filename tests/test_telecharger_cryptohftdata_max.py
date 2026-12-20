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


def test_la_ligne_vivante_ne_deborde_jamais_de_la_fenetre(monkeypatch):
    import io
    import os
    import shutil as sh
    monkeypatch.setattr(sh, "get_terminal_size", lambda *_a, **_k: os.terminal_size((80, 25)))
    sortie = io.StringIO()
    horloge = iter(range(0, 10_000, 10))
    suivi = X.Progression("ETAPE 3/3", 10_000_000, "fichiers", horloge=lambda: next(horloge), sortie=sortie,
                          en_direct=True)
    for _ in range(5):
        suivi.avancer(123_456, octets=10**9, detail="hyperliquid_futures orderbook 2026-11-29 un detail tres long")
    morceaux = sortie.getvalue().split("\r")[1:]
    assert morceaux and all(len(m) == 79 for m in morceaux)          # 80 colonnes - 1 : jamais de retour a la ligne
    assert "reste ~" in morceaux[-1] and "%" in morceaux[-1]


def test_une_relance_reprend_la_liste_de_moins_de_24_h(tmp_path):
    p = tmp_path / "CATALOGUE_SYMBOLES.json"
    p.write_text(json.dumps({"lu_a": 1000.0, "marches": {"hyperliquid_futures": {"trades": ["BTC"]}}}), encoding="utf-8")
    assert X.catalogue_recent(p, maintenant=1000.0 + 3600)[0] == {"hyperliquid_futures": {"trades": ["BTC"]}}
    assert X.catalogue_recent(p, maintenant=1000.0 + 25 * 3600) is None          # trop vieille : on relit
    p.write_text("pas du json", encoding="utf-8")
    assert X.catalogue_recent(p) is None
    assert X.catalogue_recent(tmp_path / "absent.json") is None



# --------------------------------------------------------------------------- 1/12 : reseau reecrit (redirection, regulateur)

import threading  # noqa: E402
import urllib.parse  # noqa: E402

import pytest  # noqa: E402
from collecter_binance_funding import Refus  # noqa: E402


class _Rep:
    def __init__(self, code, headers=None, content=b""):
        self.status_code, self.headers, self.content = code, dict(headers or {}), content

    def close(self):
        pass


class _Acces:
    """Faux acces : donne les jetons dans l'ordre ; un jeton efface (401) est redemande."""
    def __init__(self, jetons=("t",)):
        self._suite, self._jeton, self.demandes = list(jetons), None, 0

    def entetes(self):
        if self._jeton is None:
            self.demandes += 1
            self._jeton = self._suite.pop(0) if self._suite else "t"
        return {"User-Agent": "x", "Authorization": "Bearer " + self._jeton}


class _Site:
    """Faux site : l'API (jeton « t » obligatoire) redirige vers le stockage ; le stockage REFUSE tout en-tete
    Authorization (HTTP 400), exactement comme Cloudflare R2. ``pannes`` / ``pannes_stockage`` : codes a renvoyer
    d'abord pour une cle donnee."""
    def __init__(self, existe, *, pannes=None, pannes_stockage=None):
        self.existe = existe
        self.pannes, self.pannes_stockage = dict(pannes or {}), dict(pannes_stockage or {})
        self.vus_api, self.vus_stockage, self.jetons_au_stockage = [], [], 0
        self._verrou = threading.Lock()

    def session(self):
        site = self

        class S:
            def get(self, url, params=None, headers=None, allow_redirects=True, timeout=None):
                return site.repondre(url, params or {}, headers or {})
        return S()

    def repondre(self, url, params, headers):
        with self._verrou:
            if url == X.C.BASE:
                cle = params["file"]
                self.vus_api.append(cle)
                if headers.get("Authorization") != "Bearer t":
                    return _Rep(401)
                if self.pannes.get(cle):
                    return _Rep(self.pannes[cle].pop(0), {"Retry-After": "0"})
                if not self.existe(cle):
                    return _Rep(404)
                return _Rep(302, {"Location": "https://r2.exemple/" + urllib.parse.quote(cle, safe="")})
            self.vus_stockage.append(url)
            if any(k.lower() == "authorization" for k in headers):
                self.jetons_au_stockage += 1
                return _Rep(400, content=b"<Error>double authentification</Error>")
            cle = urllib.parse.unquote(url.split("https://r2.exemple/", 1)[1])
            if self.pannes_stockage.get(cle):
                return _Rep(self.pannes_stockage[cle].pop(0))
            octets = b"PAR1" + cle.encode()
            if headers.get("Range") == "bytes=0-0":
                return _Rep(206, {"Content-Range": f"bytes 0-0/{len(octets)}"}, octets[:1])
            return _Rep(200, content=octets)


def _client(site, acces=None, **kw):
    return X.ClientCHD(acces or _Acces(), regulateur=X.Regulateur(depart=4, maximum=8), session=site.session,
                       dormir=lambda _s: None, **kw)


def test_le_stockage_est_lu_sans_jeton_et_un_absent_reste_un_absent():
    site = _Site(lambda cle: "BTC" in cle)
    c = _client(site)
    cle = "m/2026-11-29/00/BTC_trades.parquet"
    assert c.lire(cle) == b"PAR1" + cle.encode()
    assert c.lire("m/2026-11-29/00/ETH_trades.parquet") is None
    assert c.taille(cle) == len(b"PAR1" + cle.encode())             # 1 octet lu, taille par Content-Range
    assert site.jetons_au_stockage == 0 and len(site.vus_stockage) == 2


def test_jeton_expire_renouvele_refus_du_stockage_reessaye_refus_de_l_api_definitif(tmp_path):
    acces = _Acces(("vieux", "t"))
    assert _client(_Site(lambda c: True), acces).lire("k") == b"PAR1k" and acces.demandes == 2
    site = _Site(lambda c: True, pannes_stockage={"k": [403, 503]})
    journal = tmp_path / "ERREURS.ndjson"
    assert _client(site, journal=journal).lire("k") == b"PAR1k"     # le stockage n'arrete jamais tout : nouveau lien
    lignes = [json.loads(x) for x in journal.read_text(encoding="utf-8").splitlines()]
    assert [x["code"] for x in lignes] == [403, 503] and all(x["fichier"] == "k" for x in lignes)
    with pytest.raises(Refus):
        _client(_Site(lambda c: True, pannes={"k": [403]})).lire("k")
    with pytest.raises(X.ErreurFichier):                             # panne qui dure : erreur de fichier, pas d'arret
        _client(_Site(lambda c: True, pannes={"k": [500] * 10})).lire("k")


def test_le_regulateur_monte_quand_ca_va_et_freine_a_la_saturation():
    t = [0.0]
    r = X.Regulateur(depart=4, maximum=6, minimum=1, horloge=lambda: t[0])
    for _ in range(4):
        r.entrer()
        r.sortir("ok")
    assert r.limite == 5                                             # +1 apres 4 reussites d'affilee
    r.entrer()
    r.sortir("429", attente_s=7)
    assert r.limite == 2 and r.etat()["pause_s"] == 7 and "429" in r.etat()["raison"]
    r.sortir("5xx")                                                  # meme instant : pas de second freinage
    assert r.limite == 2
    t[0] = 8.0
    r.entrer()
    r.sortir("delai")
    assert r.limite == 1                                             # 8 s plus tard : nouveau freinage
    t[0] = 20.0
    r.entrer()
    r.sortir("coupure")
    assert r.limite == 1                                             # jamais sous le minimum
    t[0] = 100.0
    r.noter_quota(0, 30.0)                                           # quota annonce epuise : pause jusqu'a la remise
    assert r.etat()["pause_s"] == 30.5 and "quota" in r.etat()["raison"]
    r2 = X.Regulateur(depart=4, maximum=50, minimum=1, horloge=lambda: t[0])
    for _ in range(40):
        r2.entrer()
        r2.sortir("ok", latence_s=1.0)
    haut = r2.limite
    for _ in range(40):
        t[0] += 3.0
        r2.entrer()
        r2.sortir("ok", latence_s=6.0)
    assert haut > 4 and r2.limite < haut                             # le site ralentit : on redescend


def test_le_regulateur_ne_laisse_jamais_passer_plus_que_sa_limite():
    r = X.Regulateur(depart=3, maximum=3)
    en_cours, pic, verrou = [0], [0], threading.Lock()

    def travail():
        for _ in range(20):
            r.entrer()
            with verrou:
                en_cours[0] += 1
                pic[0] = max(pic[0], en_cours[0])
            with verrou:
                en_cours[0] -= 1
            r.sortir("ok")

    fils = [threading.Thread(target=travail) for _ in range(10)]
    for f in fils:
        f.start()
    for f in fils:
        f.join(10)
    assert pic[0] <= 3 and r.en_vol == 0 and r.compteurs["ok"] == 200


def test_une_periode_trouvee_avec_une_sonde_en_erreur_est_signalee():
    def lire(cle):
        if "/2026-11-29/00/" in cle:
            raise X.ErreurFichier(cle)
        return b"PAR1"
    assert X.situer(lire, "m", "mark_price", "BTC", D0, D1) == ((D0.isoformat(), D1.isoformat()), 1)
    assert X.situer(lambda c: b"PAR1", "m", "mark_price", "BTC", D0, D1)[1] == 0


def test_chaque_symbole_est_sonde_sur_le_premier_type_qui_le_publie():
    cat = {"hyperliquid_futures": {"mark_price": ["BTC"], "trades": ["BTC", "SEUL"], "orderbook": ["CARNET"]}}
    assert X.a_situer(cat, {"hyperliquid_futures|BTC": ["2026-01-01", "2026-01-02"]}) == [
        ("hyperliquid_futures", "orderbook", "CARNET"), ("hyperliquid_futures", "trades", "SEUL")]


def test_un_jour_incomplet_est_repare_sans_retelecharger_le_reste(tmp_path, monkeypatch):
    monkeypatch.setattr(X.time, "sleep", lambda _s: None)

    def en_panne(cle):
        if "/03/" in cle:
            raise TimeoutError("lent")
        return None if "/05/" in cle else b"PAR1" + cle.encode()

    l1 = X.ecrire_jour(tmp_path, "m", "trades", "2026-11-29", ["BTC"], en_panne, en_parallele=2)
    assert (l1["fichiers"], l1["absents"], l1["erreurs"]) == (22, 1, 1)
    journal = tmp_path / "JOURNAL.ndjson"
    journal.write_text(json.dumps(l1) + "\n", encoding="utf-8")
    assert X.jours_incomplets(journal) == {"m/trades/2026-11-29.zip"}
    plan = X.plan_des_jours({"m": {"trades": ["BTC"]}}, {"m|BTC": ["2026-11-28", "2026-11-29"]}, dt.date(2026, 11, 28),
                            dt.date(2026, 11, 29), tmp_path, X.jours_incomplets(journal))
    assert [j for _, _, j, _ in plan] == ["2026-11-29", "2026-11-28"]   # le jour incomplet revient dans le plan
    demandes = []

    def repare(cle):
        demandes.append(cle)
        return b"PAR1" + cle.encode()

    l2 = X.ecrire_jour(tmp_path, "m", "trades", "2026-11-29", ["BTC"], repare, en_parallele=2)
    assert demandes == ["m/2026-11-29/03/BTC_trades.parquet"]          # seule l'heure en erreur est redemandee
    assert (l2["fichiers"], l2["absents"], l2["erreurs"]) == (23, 1, 0)
    with zipfile.ZipFile(tmp_path / "m" / "trades" / "2026-11-29.zip") as z:
        m = json.loads(z.read("MANIFESTE.json"))
        assert m["repris_du_zip_precedent"] == 22
        for f in m["fichiers"]:
            assert hashlib.sha256(z.read(f["membre"])).hexdigest() == f["sha256"]
    journal.write_text(json.dumps(l1) + "\n" + json.dumps(l2) + "\n", encoding="utf-8")
    assert X.jours_incomplets(journal) == set()


def test_le_telechargement_complet_de_bout_en_bout_sans_jamais_envoyer_le_jeton_au_stockage(tmp_path, monkeypatch, capsys):
    publie = {("BTC", "mark_price"): "2026-11-27", ("BTC", "trades"): "2026-11-27", ("NEUF", "mark_price"): "2026-11-29",
              ("NEUF", "trades"): "2026-11-29", ("SEUL", "trades"): "2026-11-27"}

    def existe(cle):
        _, jour, _, reste = cle.split("/")
        return any(reste == f"{s}_{t}.parquet" and jour >= premier for (s, t), premier in publie.items())

    site = _Site(existe)
    monkeypatch.setattr(X.C, "Acces", lambda _chemin: _Acces())
    monkeypatch.setattr(X.ClientCHD, "_nouvelle_session", staticmethod(site.session))
    brut = tmp_path / X.BRUT
    brut.mkdir(parents=True)
    cat = {"hyperliquid_futures": {"mark_price": ["BTC", "NEUF"], "trades": ["BTC", "NEUF", "SEUL"]}}
    (brut / "CATALOGUE_SYMBOLES.json").write_text(json.dumps({"lu_a": X.time.time(), "marches": cat}), encoding="utf-8")
    cle = tmp_path / "cle.txt"
    cle.write_text("cle-de-test", encoding="utf-8")
    code = X.main(["--root", str(tmp_path), "--fichier-cle", str(cle), "--debut", "2026-11-27", "--fin", "2026-11-29",
                   "--reserve-go", "0", "--parallele", "8", "--sans-compression"])
    sortie = capsys.readouterr().out
    assert code == 0 and "TERMINE" in sortie and "ETAPE 3/3" in sortie, sortie[-2000:]
    assert site.jetons_au_stockage == 0
    assert json.loads((brut / "FENETRES.json").read_text(encoding="utf-8")) == {
        "hyperliquid_futures|BTC": ["2026-11-27", "2026-11-29"], "hyperliquid_futures|NEUF": ["2026-11-29", "2026-11-29"],
        "hyperliquid_futures|SEUL": ["2026-11-27", "2026-11-29"]}
    with zipfile.ZipFile(brut / "hyperliquid_futures" / "trades" / "2026-11-28.zip") as z:
        m = json.loads(z.read("MANIFESTE.json"))
        assert sorted({f["symbole"] for f in m["fichiers"]}) == ["BTC", "SEUL"] and len(m["fichiers"]) == 48
    lignes = [json.loads(x) for x in (brut / "JOURNAL.ndjson").read_text(encoding="utf-8").splitlines()]
    assert len(lignes) == 6 and all(x["erreurs"] == 0 for x in lignes)
    assert json.loads((brut / "ETAT_TELECHARGEMENT.json").read_text(encoding="utf-8"))["fait"] == 24 * 11      # 4 symboles-jours de prix + 7 de transactions
    # relance : tout est deja fait, rien n'est redemande
    avant = len(site.vus_api)
    assert X.main(["--root", str(tmp_path), "--fichier-cle", str(cle), "--debut", "2026-11-27", "--fin", "2026-11-29",
                   "--reserve-go", "0", "--parallele", "8", "--sans-compression"]) == 0
    assert len(site.vus_api) == avant


def test_l_ordre_final_prend_tous_les_petits_types_des_deux_marches_avant_les_carnets():
    plan = [("hyperliquid_futures", t, j, ["BTC"]) for t in ("mark_price", "open_interest", "trades", "orderbook")
            for j in ("2026-11-29", "2026-11-28")]
    plan += [("hyperliquid_spot", t, j, ["HYPE"]) for t in ("mark_price", "trades", "orderbook") for j in ("2026-11-29", "2026-11-28")]
    moyennes = {("hyperliquid_futures", "mark_price"): 5e3, ("hyperliquid_spot", "mark_price"): 4e4,
                ("hyperliquid_futures", "open_interest"): 4e3, ("hyperliquid_futures", "trades"): 9e3,
                ("hyperliquid_spot", "trades"): 1e3, ("hyperliquid_futures", "orderbook"): 2e5,
                ("hyperliquid_spot", "orderbook"): 8e3}
    ordre = X.ordonner_plan(plan, moyennes)
    groupes = list(dict.fromkeys((m[-4:], t) for m, t, _j, _a in ordre))
    assert groupes == [("ures", "mark_price"), ("spot", "mark_price"), ("ures", "open_interest"), ("spot", "trades"),
                       ("ures", "trades"), ("spot", "orderbook"), ("ures", "orderbook")]
    assert [j for m, t, j, _ in ordre if t == "orderbook" and m.endswith("spot")] == ["2026-11-29", "2026-11-28"]


def test_seuls_les_temporaires_d_un_processus_mort_sont_retires(tmp_path):
    import os
    (tmp_path / "m" / "trades").mkdir(parents=True)
    mort = tmp_path / "m" / "trades" / "2026-11-29.999999.tmp.zip"
    vivant = tmp_path / "m" / "trades" / f"2026-11-28.{os.getpid()}.tmp.zip"
    vrai = tmp_path / "m" / "trades" / "2026-11-27.zip"
    for f in (mort, vivant, vrai):
        f.write_bytes(b"x")
    assert X.nettoyer_temporaires(tmp_path) == 1
    assert not mort.exists() and vivant.exists() and vrai.exists()


def test_un_seul_telechargement_a_la_fois_et_les_tests_ne_comptent_pas(monkeypatch):
    import os
    import types

    class P:
        def __init__(self, pid, name, cmdline):
            self.info = {"pid": pid, "name": name, "cmdline": cmdline}

    procs = [P(os.getpid(), "python.exe", ["python", "tools/telecharger_cryptohftdata_max.py"]),     # moi
             P(11, "python.exe", ["python", "-m", "pytest", "tests/test_telecharger_cryptohftdata_max.py"]),
             P(12, "cmd.exe", ["cmd", "/c", r"tools\telecharger_cryptohftdata_max.py"])]
    faux = types.SimpleNamespace(process_iter=lambda _champs: iter(procs), Error=Exception)
    monkeypatch.setitem(sys.modules, "psutil", faux)
    assert X.autre_telechargement_en_cours() is None
    procs.append(P(13, "python.exe", [r"C:\p\python.exe", "-I", r"C:\Projet\tools\telecharger_cryptohftdata_max.py", "--root", "."]))
    assert X.autre_telechargement_en_cours() == 13


# --------------------------------------------------------------------------- 16/12 : les ticks de nos autres places

PLACE_JOURS = ("2026-12-13", "2026-12-14")


def _site_place(monkeypatch, publies):
    """``publies`` : {(marche, symbole, type)} publiés chaque heure des jours ``PLACE_JOURS``."""
    def existe(cle):
        marche, jour, _h, reste = cle.split("/")
        return jour in PLACE_JOURS and any(reste == f"{s}_{t}.parquet" and m == marche for m, s, t in publies)

    site = _Site(existe)
    monkeypatch.setattr(X.C, "Acces", lambda _chemin: _Acces())
    monkeypatch.setattr(X.ClientCHD, "_nouvelle_session", staticmethod(site.session))
    return site


def _main_place(root, *options):
    cle = root / "cle.txt"
    cle.write_text("cle-de-test", encoding="utf-8")
    return X.main(["--root", str(root), "--fichier-cle", str(cle), "--debut", PLACE_JOURS[0], "--fin", PLACE_JOURS[-1],
                   "--reserve-go", "0", "--parallele", "8", "--sans-compression", *options])


def test_la_liste_publique_ne_lit_que_hyperliquid():
    """Le .cmd (sans --marches) ne doit jamais se mettre à prendre les ~3 800 symboles de Binance, Bybit et Bitget."""
    lus = []

    def lire(url):
        lus.append(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["exchange"][0])
        return {"symbols": ["X"]}

    cat = X.catalogue(lire)
    assert set(cat) == {"hyperliquid_futures", "hyperliquid_spot"}
    assert set(lus) == {"hyperliquid_futures", "hyperliquid_spot"}


def test_une_place_exige_ses_symboles_et_ne_se_melange_pas_a_hyperliquid(tmp_path, monkeypatch):
    site = _site_place(monkeypatch, {("bybit", "BTCUSDT", "trades")})
    assert _main_place(tmp_path, "--marches", "bybit", "--types", "trades") == 2           # jamais toute une place
    assert _main_place(tmp_path, "--marches", "bybit", "--symboles", "BTCUSDT") == 2        # types obligatoires
    assert _main_place(tmp_path, "--marches", "bybit", "hyperliquid_futures", "--types", "trades",
                       "--symboles", "BTCUSDT") == 2
    assert _main_place(tmp_path, "--marches", "bybit", "--types", "trades", "--symboles", "../x") == 2
    assert site.vus_api == []


def test_les_ticks_d_une_place_pour_les_seuls_symboles_demandes(tmp_path, monkeypatch):
    def interdit(*_a, **_k):
        raise AssertionError("la liste publique d'Hyperliquid n'a rien à faire ici")

    monkeypatch.setattr(X, "catalogue", interdit)
    publies = {("bybit", s, t) for s in ("BTCUSDT", "ETHUSDT", "SOLUSDT") for t in ("trades", "mark_price")}
    site = _site_place(monkeypatch, publies | {("binance_futures", "BTCUSDT", "trades")})
    assert _main_place(tmp_path, "--marches", "bybit", "--types", "trades", "mark_price",
                       "--symboles", "BTCUSDT", "ETHUSDT") == 0
    brut = tmp_path / X.BRUT
    for jour in PLACE_JOURS:
        for type_ in ("trades", "mark_price"):
            with zipfile.ZipFile(brut / "bybit" / type_ / f"{jour}.zip") as z:
                m = json.loads(z.read("MANIFESTE.json"))
            assert sorted({f["symbole"] for f in m["fichiers"]}) == ["BTCUSDT", "ETHUSDT"] and len(m["fichiers"]) == 48
    assert not any("SOLUSDT" in c or c.startswith("binance_futures/") for c in site.vus_api)
    assert not (brut / "CATALOGUE_SYMBOLES.json").exists()        # le catalogue d'Hyperliquid n'est pas touché
    assert set(json.loads((brut / "FENETRES.json").read_text(encoding="utf-8"))) == {"bybit|BTCUSDT", "bybit|ETHUSDT"}
