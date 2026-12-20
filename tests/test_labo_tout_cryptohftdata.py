"""Tests de regression : telechargement a la demande, puis certification EXTERNE par le labo (Florent, 16/12/2026 :
« le labo doit certifier aussi » ; retirée par Codex à 07:34, remise à 13:3x : « comme tu veux »)."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import cryptohftdata_au_besoin as B  # noqa: E402
import telecharger_cryptohftdata_max as X  # noqa: E402

from tests.test_telecharger_cryptohftdata_max import _Acces, _Site  # noqa: E402

GO = 1 << 30
T = dt.datetime(2026, 12, 16, 3, 0, tzinfo=dt.UTC).timestamp()     # le 15/12 est publié en entier depuis 02:00 UTC
FUT, SPOT = "hyperliquid_futures", "hyperliquid_spot"
CLE_FACTICE = "cle-factice-JAMAIS-LUE-PAR-LE-PILOTE"


# --------------------------------------------------------------------------- le téléchargeur complet

def _site(publie, monkeypatch):
    """``publie`` : (symbole, type) -> (premier jour, dernier jour) publiés."""
    def existe(cle):
        _, jour, _, reste = cle.split("/")
        return any(reste == f"{s}_{t}.parquet" and p <= jour <= d for (s, t), (p, d) in publie.items())

    site = _Site(existe)
    monkeypatch.setattr(X.C, "Acces", lambda _chemin: _Acces())
    monkeypatch.setattr(X.ClientCHD, "_nouvelle_session", staticmethod(site.session))
    return site


def _catalogue(root, cat):
    brut = root / X.BRUT
    brut.mkdir(parents=True, exist_ok=True)
    (brut / "CATALOGUE_SYMBOLES.json").write_text(json.dumps({"lu_a": X.time.time(), "marches": cat}), encoding="utf-8")
    return brut


def _main(root, fin, *options, debut="2026-11-27"):
    cle = root / "cle.txt"
    cle.write_text("cle-de-test", encoding="utf-8")
    return X.main(["--root", str(root), "--fichier-cle", str(cle), "--debut", debut, "--fin", fin, "--reserve-go", "0",
                   "--parallele", "8", "--sans-compression", *options])


def _symboles(zip_):
    with zipfile.ZipFile(zip_) as z:
        return sorted({f["symbole"] for f in json.loads(z.read("MANIFESTE.json"))["fichiers"]})


def test_une_periode_encore_cotee_est_prolongee_jusqu_aux_jours_neufs(tmp_path, monkeypatch, capsys):
    site = _site({("BTC", "mark_price"): ("2026-11-27", "2026-12-31"), ("FINI", "mark_price"): ("2026-11-27", "2026-11-28")},
                 monkeypatch)
    brut = _catalogue(tmp_path, {FUT: {"mark_price": ["BTC", "FINI"]}})
    assert _main(tmp_path, "2026-11-29") == 0
    vus = len(site.vus_api)
    assert _main(tmp_path, "2026-12-01") == 0, capsys.readouterr().out[-2000:]
    fenetres = json.loads((brut / "FENETRES.json").read_text(encoding="utf-8"))
    assert fenetres == {f"{FUT}|BTC": ["2026-11-27", "2026-12-01"], f"{FUT}|FINI": ["2026-11-27", "2026-11-28"]}
    assert _symboles(brut / FUT / "mark_price" / "2026-12-01.zip") == ["BTC"]
    assert _symboles(brut / FUT / "mark_price" / "2026-11-30.zip") == ["BTC"]
    # un symbole qui ne cotait déjà plus n'est jamais re-sondé
    assert not any("FINI" in c for c in site.vus_api[vus:])


def test_une_periode_trouvee_avant_le_correctif_est_prolongee_aussi(tmp_path, monkeypatch):
    """FENETRES.json du 1/12 : pas de date de vérification ; leur dernier jour le plus récent (29/11) est le jour où elles
    ont été trouvées. Un symbole sans aucune donnée à l'époque (nouvelle cotation) est re-sondé ; un symbole fini non."""
    site = _site({("BTC", "mark_price"): ("2026-11-27", "2026-12-31"), ("NEUF", "mark_price"): ("2026-11-30", "2026-12-31")},
                 monkeypatch)
    brut = _catalogue(tmp_path, {FUT: {"mark_price": ["BTC", "NEUF", "VIEUX"]}})
    (brut / "FENETRES.json").write_text(json.dumps({f"{FUT}|BTC": ["2026-11-27", "2026-11-29"], f"{FUT}|NEUF": None,
                                                    f"{FUT}|VIEUX": ["2026-11-27", "2026-11-20"]}), encoding="utf-8")
    assert _main(tmp_path, "2026-12-01", debut="2026-11-30") == 0
    fenetres = json.loads((brut / "FENETRES.json").read_text(encoding="utf-8"))
    assert fenetres[f"{FUT}|BTC"] == ["2026-11-27", "2026-12-01"]
    assert fenetres[f"{FUT}|NEUF"] == ["2026-11-30", "2026-12-01"]
    assert fenetres[f"{FUT}|VIEUX"] == ["2026-11-27", "2026-11-20"]
    assert not any("VIEUX" in c for c in site.vus_api)
    assert _symboles(brut / FUT / "mark_price" / "2026-12-01.zip") == ["BTC", "NEUF"]


def test_la_periode_d_un_symbole_ne_depend_pas_des_jours_demandes(tmp_path, monkeypatch):
    """Un symbole neuf trouvé pendant une demande BORNÉE garde toute sa période : sinon ses jours plus anciens ne
    seraient jamais pris par un lancement plus large."""
    _site({("BTC", "mark_price"): ("2026-11-20", "2026-12-31")}, monkeypatch)
    brut = _catalogue(tmp_path, {FUT: {"mark_price": ["BTC"]}})
    assert _main(tmp_path, "2026-12-01", debut="2026-11-30") == 0
    assert json.loads((brut / "FENETRES.json").read_text(encoding="utf-8")) == {f"{FUT}|BTC": ["2026-11-20", "2026-12-01"]}
    assert sorted(p.name for p in (brut / FUT / "mark_price").glob("*.zip")) == ["2026-11-30.zip", "2026-12-01.zip"]


def test_le_labo_ne_prend_que_les_types_et_marches_demandes(tmp_path, monkeypatch, capsys):
    _site({("BTC", t): ("2026-11-27", "2026-12-31") for t in ("mark_price", "trades")} |
          {("@1", "mark_price"): ("2026-11-27", "2026-12-31")}, monkeypatch)
    cat = {FUT: {"mark_price": ["BTC"], "trades": ["BTC"]}, SPOT: {"mark_price": ["@1"]}}
    brut = _catalogue(tmp_path, cat)
    monkeypatch.setattr(X, "catalogue", lambda *_a, **_k: cat)          # la liste publique relue « en ligne »
    assert _main(tmp_path, "2026-11-28", "--types", "mark_price", "--marches", FUT, "--relire-liste") == 0
    zips = sorted(str(p.relative_to(brut)).replace("\\", "/") for p in brut.rglob("*.zip"))
    assert zips == [f"{FUT}/mark_price/2026-11-27.zip", f"{FUT}/mark_price/2026-11-28.zip"]
    # la liste publique gardée reste entière : un filtre ne la tronque jamais
    assert json.loads((brut / "CATALOGUE_SYMBOLES.json").read_text(encoding="utf-8"))["marches"] == cat
    capsys.readouterr()
    assert X.main(["--root", str(tmp_path), "--plan", "--hors-ligne", "--types", "trades"]) == 0
    sortie = capsys.readouterr().out
    assert "trades" in sortie and "mark_price" not in sortie


# --------------------------------------------------------------------------- le besoin

COTES_DEPUIS_LE_1_11 = {f"{FUT}|BTC": ["2026-11-01", "2026-11-29"], f"{SPOT}|@1": ["2026-11-01", "2026-11-29"]}


def _archive(root, presents=(), cat=None, fenetres=COTES_DEPUIS_LE_1_11):
    """Périodes de cotation figées au 29/11 comme sur le PC : le besoin va quand même jusqu'au dernier jour publié."""
    brut = root / B.BRUT
    brut.mkdir(parents=True, exist_ok=True)
    cat = cat or {FUT: {"mark_price": ["BTC"], "open_interest": ["BTC"], "trades": ["BTC"], "orderbook": ["BTC"]},
                  SPOT: {"mark_price": ["@1"], "trades": ["@1"], "orderbook": ["@1"]}}
    (brut / "CATALOGUE_SYMBOLES.json").write_text(json.dumps({"lu_a": 0, "marches": cat}), encoding="utf-8")
    if fenetres is not None:
        (brut / "FENETRES.json").write_text(json.dumps(fenetres), encoding="utf-8")
    for marche, type_, jours, forme in presents:
        for jour in jours:
            p = (root / B.BRUT / marche / type_ / f"{jour}.zip" if forme == "brut"
                 else root / B.CERTIFIE / marche / type_ / f"{jour}.parquet")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x")


def _jours(debut, fin):
    d, f = dt.date.fromisoformat(debut), dt.date.fromisoformat(fin)
    return [(d + dt.timedelta(days=k)).isoformat() for k in range((f - d).days + 1)]


def _tout_present(root):
    _archive(root, [(FUT, "mark_price", _jours("2026-11-01", "2026-12-15"), "compacte"),
                    (FUT, "open_interest", _jours("2026-11-01", "2026-12-15"), "brut"),
                    (FUT, "trades", _jours("2026-11-01", "2026-12-15"), "compacte"),
                    (SPOT, "mark_price", _jours("2026-11-01", "2026-12-15"), "brut"),
                    (SPOT, "trades", _jours("2026-11-01", "2026-12-15"), "compacte")])


def test_les_chemins_sont_ceux_du_compacteur():
    import cryptohftdata_compacteur as K

    assert B.BRUT == K.BRUT and B.CERTIFIE == K.CERTIFIE


def test_un_jour_n_est_demande_qu_une_fois_publie_en_entier():
    assert B.dernier_jour_publie(dt.datetime(2026, 12, 16, 1, 59, tzinfo=dt.UTC).timestamp()) == dt.date(2026, 12, 14)
    assert B.dernier_jour_publie(dt.datetime(2026, 12, 16, 2, 0, tzinfo=dt.UTC).timestamp()) == dt.date(2026, 12, 15)


def test_le_besoin_automatique_prend_tout_ce_qui_manque_sauf_le_carnet(tmp_path):
    """16/12 03:30, Florent : « Il ne faut aucun trou ». Avant : types légers des 30 derniers jours seulement, et le
    15/11 manquant n'était jamais demandé. Désormais toute série gardée, depuis la première cotation de ses symboles."""
    _archive(tmp_path, [(FUT, "mark_price", _jours("2026-11-01", "2026-12-15"), "compacte"),
                        (FUT, "open_interest", _jours("2026-11-01", "2026-12-10"), "brut"),
                        (FUT, "trades", _jours("2026-11-01", "2026-12-15"), "compacte"),
                        (SPOT, "mark_price", _jours("2026-11-16", "2026-12-13"), "brut")])
    (travail,) = B.besoins(tmp_path, maintenant=T)
    assert travail["id"] == "automatique"
    assert travail["debut"] == "2026-11-01" and travail["fin"] == "2026-12-15"
    assert travail["types"] == ["trades", "mark_price", "open_interest"] and travail["marches"] == [FUT, SPOT]
    # jamais d'office le carnet (2,3 Go par jour compacté) : le pont le lit heure par heure à la demande
    assert "orderbook" not in travail["types"]


def _toute_l_archive(root, *, trous=(), cat=None, fenetres=None):
    """Futures cotés depuis le 1er jour publié (29/09/2025) ; comptant depuis le 31/12/2025, comme sur le PC."""
    fenetres = fenetres or {f"{FUT}|BTC": ["2025-09-29", "2026-11-29"], f"{SPOT}|@1": ["2025-12-31", "2026-11-29"]}
    debuts = {FUT: "2025-09-29", SPOT: "2025-12-31"}
    series = [(FUT, "mark_price"), (FUT, "open_interest"), (FUT, "trades"), (SPOT, "mark_price"), (SPOT, "trades")]
    _archive(root, [(m, t, [j for j in _jours(debuts[m], "2026-12-15") if (m, t, j) not in trous], "compacte")
                    for m, t in series], cat=cat, fenetres=fenetres)


def test_aucun_trou_sur_toute_l_archive_pas_seulement_30_jours(tmp_path):
    _toute_l_archive(tmp_path, trous={(FUT, "trades", "2025-10-15")})
    (travail,) = B.besoins(tmp_path, maintenant=T)
    assert (travail["id"], travail["marches"], travail["types"]) == ("automatique", [FUT], ["trades"])
    assert (travail["debut"], travail["fin"]) == ("2025-10-15", "2026-12-15")
    assert "1 jour(s)" in travail["pourquoi"]


def test_une_serie_ne_commence_qu_a_la_premiere_cotation_de_ses_symboles(tmp_path):
    # le comptant n'est coté que depuis le 31/12/2025 : ses 93 jours d'avant ne sont pas des trous
    _toute_l_archive(tmp_path)
    assert B.besoins(tmp_path, maintenant=T) == []
    # les trades d'un marché ne commencent qu'à la première cotation des symboles QUI ONT des trades
    cat = {FUT: {"mark_price": ["BTC"], "open_interest": ["BTC"], "trades": ["NEUF"]}, SPOT: {"mark_price": ["@1"]}}
    fenetres = {f"{FUT}|BTC": ["2025-09-29", "2026-11-29"], f"{FUT}|NEUF": ["2026-02-01", "2026-11-29"],
                f"{SPOT}|@1": ["2025-12-31", "2026-11-29"]}
    _toute_l_archive(tmp_path / "b", cat=cat, fenetres=fenetres,
                     trous={(FUT, "trades", j) for j in _jours("2025-09-29", "2026-01-31")})
    assert B.besoins(tmp_path / "b", maintenant=T) == []


def test_sans_periodes_de_cotation_tout_depuis_le_premier_jour_publie(tmp_path):
    _archive(tmp_path, [(m, t, _jours("2025-11-01", "2026-12-15"), "compacte")
                        for m, t in [(FUT, "mark_price"), (FUT, "open_interest"), (FUT, "trades"),
                                     (SPOT, "mark_price"), (SPOT, "trades")]], fenetres=None)
    (travail,) = B.besoins(tmp_path, maintenant=T)
    assert travail["debut"] == B.DEBUT_ARCHIVE.isoformat() == "2025-09-29"


def test_rien_ne_manque_rien_ne_part(tmp_path):
    _tout_present(tmp_path)
    assert B.besoins(tmp_path, maintenant=T) == []
    popen = Popen()
    assert _lancer(tmp_path, popen) is False
    assert popen.appels == [] and not (tmp_path / B.LANCEMENT).exists()


# --------------------------------------------------------------------------- le lancement par le labo

class Popen:
    def __init__(self):
        self.appels = []

    def __call__(self, args, **options):
        self.appels.append((args, options))


def _cle(tmp_path):
    cle = tmp_path / "secrets" / "cryptohftdata_cle.txt"
    cle.parent.mkdir(exist_ok=True)
    cle.write_text(CLE_FACTICE, encoding="utf-8")
    return cle


def _lancer(root, popen, t=T, *, processus=(), memoire=16 * GO, poussee=False, libre_go=300.0, cle=None):
    return B.lancer_si_besoin(root, popen=popen, maintenant=t, processus=lambda: list(processus),
                              memoire_disponible_o=memoire, poussee=lambda: poussee,
                              espace_libre=lambda _r: libre_go * 1e9, cle=cle or _cle(root))


def _manque(root):
    _archive(root, [(FUT, "mark_price", _jours("2026-11-01", "2026-12-15"), "compacte"),
                    (FUT, "open_interest", _jours("2026-11-01", "2026-12-10"), "brut"),
                    (FUT, "trades", _jours("2026-11-01", "2026-12-15"), "compacte"),
                    (SPOT, "mark_price", _jours("2026-11-01", "2026-12-15"), "brut"),
                    (SPOT, "trades", _jours("2026-11-01", "2026-12-15"), "compacte")])


def test_le_telechargeur_attend_la_lecture_tranche_par_tranche_du_labo(tmp_path, monkeypatch):
    _manque(tmp_path)
    monkeypatch.setattr(B, "besoins", lambda *_a, **_k: pytest.fail("aucun inventaire pendant la lecture active"))
    popen = Popen()
    lecteur = ("python.exe", r'python.exe "C:\Projet invest\tools\labo_deux_phases.py" --phase 1 '
               r'--plan plan.json --telechargements')
    assert _lancer(tmp_path, popen, processus=[lecteur]) is False
    assert popen.appels == [] and not (tmp_path / B.LANCEMENT).exists()


def test_le_telechargeur_attend_un_envoi_github_en_cours(tmp_path):
    _manque(tmp_path)
    popen = Popen()
    envoi = ("python.exe", r'python.exe "C:\Projet invest\tools\labo_envoi_github.py" --racine .')
    assert _lancer(tmp_path, popen, processus=[envoi]) is False
    assert popen.appels == [] and not (tmp_path / B.LANCEMENT).exists()


def test_le_labo_lance_le_meme_travail_que_le_cmd_discret_et_au_plus_toutes_les_6_h(tmp_path, monkeypatch):
    _manque(tmp_path)
    cle = _cle(tmp_path)
    vraie_lecture = Path.read_text

    def lecture_gardee(self, *a, **k):
        assert self != cle, "le pilote ne lit JAMAIS la clé : seul le téléchargeur la lit"
        return vraie_lecture(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", lecture_gardee)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("lecture d'octets interdite ici"))
    popen = Popen()
    assert _lancer(tmp_path, popen, cle=cle) is True
    (args, options), = popen.appels
    assert args[:4] == [sys.executable, "-X", "utf8", "-I"]
    assert str(args[4]).replace("\\", "/").endswith("tools/cryptohftdata_au_besoin.py")
    assert args[5:] == ["--executer", "--root", str(tmp_path)]
    for drapeau in ("CREATE_NO_WINDOW", "BELOW_NORMAL_PRIORITY_CLASS", "CREATE_NEW_PROCESS_GROUP"):
        assert options["creationflags"] & getattr(subprocess, drapeau, 0) == getattr(subprocess, drapeau, 0)
    assert options["stdin"] == subprocess.DEVNULL and options["cwd"] == str(tmp_path)
    travail = json.loads(vraie_lecture(tmp_path / B.TRAVAIL, encoding="utf-8"))
    assert [(j["id"], j["debut"], j["fin"]) for j in travail["travaux"]] == [("automatique", "2026-12-11", "2026-12-15")]
    assert (tmp_path / B.LANCEMENT).exists()
    for f in (B.TRAVAIL, B.LANCEMENT):
        assert CLE_FACTICE not in vraie_lecture(tmp_path / f, encoding="utf-8")
    assert not any(CLE_FACTICE in str(a) for a in args)
    assert _lancer(tmp_path, popen, T + 5 * 3600, cle=cle) is False
    assert _lancer(tmp_path, popen, T + 6 * 3600 + 1, cle=cle) is True


@pytest.mark.parametrize("processus", [
    ("python.exe", r"python.exe -I -X utf8 -W ignore C:\x y\tools\telecharger_cryptohftdata_max.py --root C:\x --fichier-cle C:\u\c.txt"),
    ("python.exe", r"python.exe -X utf8 -I C:\x\tools\cryptohftdata_au_besoin.py --executer --root C:\x"),
    ("python.exe", r"python.exe -I -X utf8 -W ignore C:\x\tools\certifier_externe_cryptohftdata.py --root C:\x"),
    ("cmd.exe", r'cmd.exe /c ""C:\x y\TELECHARGER_TOUT_CRYPTOHFTDATA.cmd""'),
    ("cmd.exe", r'C:\Windows\system32\cmd.exe /d /s /c ""C:\x y\Certificateur Coffre Fort.cmd""'),
    ("python.exe", r"python.exe -X utf8 -I C:\x\tools\coffre_a_jour_automatique.py --root C:\x"),
])
def test_jamais_deux_telechargements_ni_pendant_un_passage_du_certificateur(tmp_path, processus):
    _manque(tmp_path)
    popen = Popen()
    assert _lancer(tmp_path, popen, processus=[processus]) is False
    assert popen.appels == [] and not (tmp_path / B.LANCEMENT).exists()


def test_un_plan_ou_une_recherche_n_est_pas_un_telechargement(tmp_path):
    _manque(tmp_path)
    vus = [("python.exe", r"python.exe C:\x\tools\telecharger_cryptohftdata_max.py --plan --hors-ligne"),
           ("python.exe", r"python.exe C:\x\tools\cryptohftdata_au_besoin.py --etat"),
           ("bash.exe", "grep telecharger_cryptohftdata_max.py certifier_externe_cryptohftdata.py")]
    assert _lancer(tmp_path, Popen(), processus=vus) is True


def test_memoire_poussee_place_et_cle_retiennent_le_lancement_sans_attendre_6_h(tmp_path):
    _manque(tmp_path)
    popen = Popen()
    assert _lancer(tmp_path, popen, memoire=B.SEUIL_MEMOIRE_O - 1) is False
    assert _lancer(tmp_path, popen, poussee=True) is False
    assert _lancer(tmp_path, popen, libre_go=B.RESERVE_GO - 1) is False
    assert json.loads((tmp_path / B.REFUS).read_text(encoding="utf-8"))["raison"] == "PLACE_INSUFFISANTE"
    assert _lancer(tmp_path, popen, cle=tmp_path / "absente.txt") is False
    assert json.loads((tmp_path / B.REFUS).read_text(encoding="utf-8"))["raison"] == "CLE_ABSENTE"
    assert popen.appels == [] and not (tmp_path / B.LANCEMENT).exists()
    assert _lancer(tmp_path, popen, T + 60) is True
    assert not (tmp_path / B.REFUS).exists()


def test_un_lancement_rate_ne_bloque_pas_6_h(tmp_path):
    _manque(tmp_path)

    def casse(*_a, **_k):
        raise OSError("pas de python")

    with pytest.raises(OSError):
        _lancer(tmp_path, casse)
    assert not (tmp_path / B.LANCEMENT).exists()


# --------------------------------------------------------------------------- le travail lui-même

class Run:
    """Faux lanceur : retient les commandes ; le téléchargement « écrit » les jours demandés."""

    def __init__(self, root, codes=(0, 0), ecrire=True):
        self.root, self.codes, self.ecrire, self.appels = root, list(codes), ecrire, []

    def __call__(self, args, **options):
        self.appels.append(([str(a) for a in args], options))
        nom = str(args[6]).replace("\\", "/").rsplit("/", 1)[-1]
        if nom == "telecharger_cryptohftdata_max.py" and self.ecrire:
            i = args.index
            for marche in args[i("--marches") + 1:i("--sans-compression")]:
                for type_ in args[i("--types") + 1:i("--marches")]:
                    for jour in _jours(args[i("--debut") + 1], args[i("--fin") + 1]):
                        p = self.root / B.BRUT / marche / type_ / f"{jour}.zip"
                        p.parent.mkdir(parents=True, exist_ok=True)
                        p.write_bytes(b"z")
        return subprocess.CompletedProcess(args, self.codes.pop(0) if self.codes else 0)


def _travail(root, travaux):
    (root / B.TRAVAIL).parent.mkdir(parents=True, exist_ok=True)
    (root / B.TRAVAIL).write_text(json.dumps({"ts": T, "travaux": travaux}), encoding="utf-8")


AUTO = {"id": "automatique", "marches": [FUT], "types": ["open_interest"], "debut": "2026-12-11", "fin": "2026-12-15",
        "pourquoi": "jours légers manquants"}


def test_le_travail_telecharge_puis_certifie_en_externe(tmp_path):
    _archive(tmp_path)
    _travail(tmp_path, [AUTO])
    run, cle = Run(tmp_path), tmp_path / "c.txt"
    assert B.executer(tmp_path, run=run, cle=cle, maintenant=T) == 0
    assert len(run.appels) == 2
    (tel, _out), (cert, _o2) = run.appels
    assert cert[6].replace("\\", "/").endswith("tools/certifier_externe_cryptohftdata.py")
    assert cert[cert.index("--root") + 1] == str(tmp_path)
    assert tel[:6] == [sys.executable, "-I", "-X", "utf8", "-W", "ignore"]
    assert tel[6].replace("\\", "/").endswith("tools/telecharger_cryptohftdata_max.py")
    assert tel[tel.index("--root") + 1] == str(tmp_path) and tel[tel.index("--fichier-cle") + 1] == str(cle)
    assert tel[tel.index("--debut") + 1] == "2026-12-11" and tel[tel.index("--fin") + 1] == "2026-12-15"
    assert "--sans-compression" in tel
    (ligne,) = [json.loads(x) for x in (tmp_path / B.RESULTATS).read_text(encoding="utf-8").splitlines()]
    assert ligne["rc_telechargement"] == 0
    assert ligne["rc_certification"] == 0 and "certification" not in ligne


def test_un_telechargement_incomplet_certifie_quand_meme_ce_qui_est_arrive(tmp_path):
    """Comme le .cmd : les jours reçus avant l'arrêt sont certifiés (EXTERNE, jamais SAFE), pas laissés bruts."""
    _archive(tmp_path)
    _travail(tmp_path, [AUTO, dict(AUTO, id="autre")])
    run = Run(tmp_path, codes=(3, 0))
    assert B.executer(tmp_path, run=run, cle=tmp_path / "c.txt", maintenant=T) == 3
    assert [a[0][6].replace("\\", "/").rsplit("/", 1)[-1] for a in run.appels] == [
        "telecharger_cryptohftdata_max.py", "certifier_externe_cryptohftdata.py"]


def test_une_demande_du_labo_est_servie_puis_rayee(tmp_path):
    _tout_present(tmp_path)
    B.demander(tmp_path, types=["trades"], marches=[FUT], debut="2026-01-10", fin="2026-01-12",
               pourquoi="étude de janvier", maintenant=T)
    (travail,) = B.besoins(tmp_path, maintenant=T)
    assert (travail["types"], travail["debut"], travail["fin"]) == (["trades"], "2026-01-10", "2026-01-12")
    _travail(tmp_path, [travail])
    assert B.executer(tmp_path, run=Run(tmp_path), cle=tmp_path / "c.txt", maintenant=T) == 0
    assert B.besoins(tmp_path, maintenant=T) == []                   # plus rien ne lui manque : rayée


def test_une_demande_que_le_site_ne_peut_pas_servir_est_rayee_apres_3_passages(tmp_path):
    _tout_present(tmp_path)
    B.demander(tmp_path, types=["trades"], marches=[FUT], debut="2026-01-10", fin="2026-01-10", pourquoi="x", maintenant=T)
    for _ in range(3):
        (travail,) = B.besoins(tmp_path, maintenant=T)
        _travail(tmp_path, [travail])
        assert B.executer(tmp_path, run=Run(tmp_path, ecrire=False), cle=tmp_path / "c.txt", maintenant=T) == 0
    assert B.besoins(tmp_path, maintenant=T) == []
    lignes = [json.loads(x) for x in (tmp_path / B.RESULTATS).read_text(encoding="utf-8").splitlines()]
    assert lignes[-1]["rayees"][0]["motif"] == "SERVIE_3_FOIS"


def test_une_demande_impossible_est_refusee(tmp_path):
    with pytest.raises(ValueError):
        B.demander(tmp_path, types=["inconnu"], debut="2026-01-10", fin="2026-01-12", pourquoi="x", maintenant=T)
    with pytest.raises(ValueError):
        B.demander(tmp_path, types=["trades"], debut="2026-01-12", fin="2026-01-10", pourquoi="x", maintenant=T)
    with pytest.raises(ValueError):
        B.demander(tmp_path, types=["trades"], debut="2025-09-01", fin="2025-10-01", pourquoi="x", maintenant=T)
    with pytest.raises(ValueError):                    # pas encore publié en entier
        B.demander(tmp_path, types=["trades"], debut="2026-12-14", fin="2026-12-16", pourquoi="x", maintenant=T)
    with pytest.raises(ValueError):
        B.demander(tmp_path, types=["trades"], marches=["binance"], debut="2026-01-10", fin="2026-01-12", pourquoi="x",
                   maintenant=T)
    assert not (tmp_path / B.BESOINS).exists()


# --------------------------------------------------------------------------- le pilote

def _pilote(tmp_path, appels, dits, t, **options):
    import labo_autonome as pilote

    return pilote, pilote.Pilote(tmp_path, lancer=lambda *_a, **_k: {"code": 0}, lire_les_essais=lambda _e: None,
                                 lire_le_jugement=lambda _e: None, dire=dits.append, heure=lambda: "12:00",
                                 candidats=lambda _r: [], horloge=lambda: t[0],
                                 tout_cryptohftdata=lambda _r: appels.append("chd") is None, **options)


def test_le_pilote_le_demande_pendant_un_long_calcul(tmp_path):
    t, appels, dits = [T], [], []
    pilote, conducteur = _pilote(tmp_path, appels, dits, t, observer=lambda _e: {})
    conducteur.battement_memoire(77)
    conducteur.battement_memoire(77)
    assert appels == ["chd"]
    assert any("CryptoHFTData" in d for d in dits)
    assert "TOUT_CRYPTOHFTDATA_LANCE" in (tmp_path / pilote.DOSSIER / "JOURNAL.ndjson").read_text(encoding="utf-8")


def test_le_pilote_le_demande_aussi_entre_deux_etapes(tmp_path):
    t, appels, dits = [T], [], []
    _p, conducteur = _pilote(tmp_path, appels, dits, t, observer=lambda _e: {"poussee_en_cours": True})
    assert conducteur.un_tour()["action"] == "ATTENDRE"
    assert appels == ["chd"]


def test_le_pilote_reel_branche_le_tout_cryptohftdata():
    texte = (Path(__file__).resolve().parents[1] / "tools" / "labo_autonome.py").read_text(encoding="utf-8")
    assert "tout_cryptohftdata=None if a.etat else lancer_le_tout_cryptohftdata" in texte


def test_une_panne_ici_n_arrete_jamais_la_recherche(monkeypatch, capsys):
    import labo_autonome as pilote

    def casse(_racine):
        raise RuntimeError("psutil absent")

    monkeypatch.setattr(B, "lancer_si_besoin", casse)
    monkeypatch.setitem(sys.modules, "cryptohftdata_au_besoin", B)
    assert pilote.lancer_le_tout_cryptohftdata(Path(".")) is False
    assert "CryptoHFTData" in capsys.readouterr().out


# --------------------------------------------------------------------------- 16/12 : les ticks de nos autres places

PLACES_SUIVIES = {"binance_futures": ["BTCUSDT", "ETHUSDT"], "bybit": ["BTCUSDT"], "bitget_futures": ["SOLUSDT"]}


def _places(root, marches=PLACES_SUIVIES):
    p = root / B.SYMBOLES_PLACES
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"pourquoi": "test", "marches": marches}), encoding="utf-8")


def test_les_ticks_des_places_manquent_depuis_l_arret_de_nos_collecteurs(tmp_path):
    """16/12, Florent : « Il faut trouver un moyen aussi de récupérer les ticks ». Nos collecteurs des autres places se
    sont arrêtés le 13/12 : chaque jour depuis, de chaque type léger, est dû ; le carnet reste à la demande."""
    _tout_present(tmp_path)
    _places(tmp_path)
    _archive(tmp_path, [("bybit", t, _jours("2026-12-13", "2026-12-15"), "compacte") for t in B.TYPES_PLACES]
             + [("bitget_futures", "trades", ["2026-12-13", "2026-12-15"], "brut")])
    travaux = {w["id"]: w for w in B.besoins(tmp_path, maintenant=T) if w["id"].startswith("ticks-")}
    assert set(travaux) == {"ticks-binance_futures", "ticks-bitget_futures"}        # Bybit : rien ne manque
    binance, bitget = travaux["ticks-binance_futures"], travaux["ticks-bitget_futures"]
    assert binance["marches"] == ["binance_futures"] and binance["symboles"] == ["BTCUSDT", "ETHUSDT"]
    assert (binance["debut"], binance["fin"]) == ("2026-12-13", "2026-12-15")
    assert sorted(binance["types"]) == sorted(B.TYPES_PLACES) and "orderbook" not in B.TYPES_PLACES
    assert bitget["symboles"] == ["SOLUSDT"] and "trades" in bitget["types"]        # le 14/12 manque
    assert "ticks" in binance["pourquoi"]


def test_les_carnets_des_places_sont_dus_chaque_jour_apres_les_ticks_legers(tmp_path):
    """17/12, Florent : « il faut que le labo télécharge les ticks ». Le meilleur prix (bbo) des places n'est publié nulle
    part : il se reconstruit depuis leurs carnets (tools/meilleur_prix_des_places.py). Chaque jour de carnet manquant
    depuis le 13/12 est donc dû, pour nos symboles seulement, dans un travail à part APRÈS tous les ticks légers."""
    _tout_present(tmp_path)
    _places(tmp_path)
    _archive(tmp_path, [("bybit", "orderbook", _jours("2026-12-13", "2026-12-15"), "compacte"),
                        ("bitget_futures", "orderbook", ["2026-12-13", "2026-12-15"], "compacte")])
    travaux = B.besoins(tmp_path, maintenant=T)
    ids = [w["id"] for w in travaux]
    carnets = {w["id"]: w for w in travaux if w["id"].startswith("carnets-")}
    assert set(carnets) == {"carnets-binance_futures", "carnets-bitget_futures"}    # Bybit : rien ne manque
    assert max(ids.index(i) for i in ids if i.startswith("ticks-")) < min(ids.index(i) for i in carnets)
    binance, bitget = carnets["carnets-binance_futures"], carnets["carnets-bitget_futures"]
    assert binance["types"] == ["orderbook"] and binance["marches"] == ["binance_futures"]
    assert binance["symboles"] == ["BTCUSDT", "ETHUSDT"] and (binance["debut"], binance["fin"]) == ("2026-12-13", "2026-12-15")
    assert (bitget["debut"], bitget["symboles"]) == ("2026-12-14", ["SOLUSDT"])        # seul le 14/12 manque
    assert "meilleur prix" in binance["pourquoi"]


def test_sans_la_liste_de_nos_symboles_aucune_place_n_est_demandee(tmp_path):
    _tout_present(tmp_path)
    assert B.besoins(tmp_path, maintenant=T) == []
    _places(tmp_path, {"bybit": []})
    assert B.besoins(tmp_path, maintenant=T) == []


def test_le_travail_d_une_place_passe_ses_symboles_au_telechargeur(tmp_path):
    _archive(tmp_path)
    _travail(tmp_path, [{"id": "ticks-bybit", "marches": ["bybit"], "types": ["trades"], "debut": "2026-12-13",
                         "fin": "2026-12-15", "symboles": ["BTCUSDT", "ETHUSDT"], "pourquoi": "ticks"}])
    run = Run(tmp_path)
    assert B.executer(tmp_path, run=run, cle=tmp_path / "c.txt", maintenant=T) == 0
    tel = run.appels[0][0]
    assert tel[tel.index("--marches") + 1:tel.index("--marches") + 2] == ["bybit"]
    assert tel[tel.index("--symboles") + 1:] [:2] == ["BTCUSDT", "ETHUSDT"]
    assert run.appels[1][0][6].replace("\\", "/").endswith("tools/certifier_externe_cryptohftdata.py")


def test_une_place_peut_demander_ses_carnets_pour_nos_symboles(tmp_path):
    _tout_present(tmp_path)
    _places(tmp_path)
    d = B.demander(tmp_path, types=["orderbook"], marches=["bybit"], debut="2026-12-13", fin="2026-12-14",
                   pourquoi="meilleur prix reconstruit", maintenant=T)
    assert d["symboles"] == ["BTCUSDT"]
    (travail,) = [w for w in B.besoins(tmp_path, maintenant=T) if w["id"] == d["id"]]
    assert travail["symboles"] == ["BTCUSDT"] and travail["types"] == ["orderbook"]
    with pytest.raises(ValueError):                         # une place à la fois, jamais mêlée à Hyperliquid
        B.demander(tmp_path, types=["trades"], marches=["bybit", FUT], debut="2026-12-13", fin="2026-12-14",
                   pourquoi="x", maintenant=T)
    _places(tmp_path, {"bybit": []})
    with pytest.raises(ValueError):                         # sans nos symboles : jamais toute la place
        B.demander(tmp_path, types=["trades"], marches=["bybit"], debut="2026-12-13", fin="2026-12-14",
                   pourquoi="x", maintenant=T)


def test_une_demande_de_place_servie_est_rayee(tmp_path):
    _tout_present(tmp_path)
    _places(tmp_path)
    d = B.demander(tmp_path, types=["orderbook"], marches=["bybit"], debut="2026-12-13", fin="2026-12-14",
                   pourquoi="x", maintenant=T)
    _archive(tmp_path, [("bybit", "orderbook", ["2026-12-13", "2026-12-14"], "brut")])
    _travail(tmp_path, [w for w in B.besoins(tmp_path, maintenant=T) if w["id"] == d["id"]])
    assert B.executer(tmp_path, run=Run(tmp_path), cle=tmp_path / "c.txt", maintenant=T) == 0
    assert B._lire_besoins(tmp_path) == []


def test_le_telechargeur_attend_un_envoi_vu_seulement_par_son_verrou(tmp_path):
    """17/12/2026 15:04 : un envoi lancé par un script encodé (dot) n'est visible que par son verrou."""
    import os
    import time

    _manque(tmp_path)
    verrou = tmp_path / "runtime" / "donnees_en_ligne" / "ENVOI_EN_COURS.json"
    verrou.parent.mkdir(parents=True)
    verrou.write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}), encoding="utf-8")
    popen = Popen()
    assert _lancer(tmp_path, popen) is False
    assert popen.appels == [] and not (tmp_path / B.LANCEMENT).exists()
    verrou.unlink()
    assert _lancer(tmp_path, popen) is True
