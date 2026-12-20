"""Photo du catalogue SQD prise au début de chaque corpus (17/12/2026).

`sqd_fills` ajoute chaque nouveau compte suivi à TOUS les jours passés (un « complément » par jour). Un corpus se
prépare en plusieurs jours : comparé au catalogue vivant, il était périmé à chaque complément (le 16/12 : 27 comptes,
le 17/12 : 7 comptes, les deux fois les 28 jours) et la phase 2 le refusait (CORPUS_INCOMPLET) : le labo ne pouvait
jamais conclure. Chaque corpus lit donc la PHOTO du catalogue prise à son début ; un complément arrivé ensuite va au
corpus suivant. Un fichier de la photo modifié (taille, empreinte) reste refusé.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import os
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL
from hl_observer.backtesting import lecteur_telechargements as LT

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("outil_ldp_photo_sqd", RACINE / "tools" / "labo_deux_phases.py")
outil = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(outil)

NS = 1_000_000
T0 = 1_795_608_000_000  # 25/11/2026 12:00 UTC
JOUR = "2026-11-25"
LEADER = "0x" + "1" * 40
AVANT = "2026-12-14T05:00:00+00:00"
APRES = "2030-01-01T00:00:00+00:00"            # bien après toute date de fichier du test


def _catalogue(racine: Path) -> Path:
    return racine / LT.MANIFESTE_SQD


def _inscrire(racine: Path, nom: str, preuve: dict) -> None:
    chemin = _catalogue(racine)
    d = json.loads(chemin.read_bytes()) if chemin.is_file() else {"fichiers": {}}
    d["fichiers"][f"comptes_du_labo/{nom}"] = preuve
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(d), encoding="utf-8")


def _ecrire_sqd(racine: Path, nom: str, index: list[int], *, px: str = "100", recupere: str = AVANT,
                complement: bool = False) -> Path:
    d = racine / LT.SQD
    d.mkdir(parents=True, exist_ok=True)
    dec = pa.decimal128(38, 18)
    n = len(index)
    t = pa.table({
        "block_number": pa.array([1] * n, pa.int64()), "fillIndex": pa.array(index, pa.int64()),
        "user": [LEADER] * n, "coin": ["BTC"] * n,
        "px": pa.array([Decimal(px)] * n, dec), "sz": pa.array([Decimal("1")] * n, dec), "side": ["B"] * n,
        "time": pa.array([dt.datetime.fromtimestamp((T0 + 1_000) / 1000, dt.UTC)] * n, pa.timestamp("ms", tz="UTC")),
        "startPosition": pa.array([Decimal("0")] * n, dec), "dir": ["Open Long"] * n,
        "closedPnl": pa.array([Decimal("0")] * n, dec), "hash": ["0x" + "a" * 64] * n,
        "oid": pa.array([1] * n, pa.uint64()), "crossed": [True] * n, "fee": pa.array([Decimal("0")] * n, dec),
        "tid": pa.array([5 + i for i in index], pa.uint64()), "feeToken": ["USDC"] * n,
        "twapId": pa.array([None] * n, pa.uint64()),
    })
    fichier = d / nom
    pq.write_table(t, fichier)
    _inscrire(racine, nom, {"statut": "EXTERNAL_VALIDATED", "jour": JOUR, "octets": fichier.stat().st_size,
                            "sha256": hashlib.sha256(fichier.read_bytes()).hexdigest(), "recupere_utc": recupere,
                            "complement": complement})
    return fichier


def _preuve(sha: str, recupere: str | None, complement: bool | None) -> dict:
    p = {"statut": "EXTERNAL_VALIDATED", "jour": JOUR, "octets": 1, "sha256": sha}
    if recupere is not None:
        p["recupere_utc"] = recupere
    if complement is not None:
        p["complement"] = complement
    return p


# ------------------------------------------------------------------ la règle de la photo

def test_sans_date_la_photo_garde_tout_le_catalogue_dans_une_copie():
    cat = {f"comptes_du_labo/{JOUR}.parquet": _preuve("a" * 64, AVANT, False),
           f"comptes_du_labo/{JOUR}+123456789abc.parquet": _preuve("b" * 64, APRES, True)}
    photo = LT.photo_du_catalogue_sqd(cat)
    assert photo == cat
    photo[f"comptes_du_labo/{JOUR}.parquet"]["sha256"] = "z"
    assert cat[f"comptes_du_labo/{JOUR}.parquet"]["sha256"] == "a" * 64


def test_datee_la_photo_garde_les_principaux_et_les_complements_arrives_avant():
    limite = dt.datetime(2026, 12, 15, 19, 0, 27, tzinfo=dt.timezone.utc)
    cat = {
        f"comptes_du_labo/{JOUR}.parquet": _preuve("a" * 64, APRES, False),            # principal re-inscrit tard : gardé
        f"comptes_du_labo/{JOUR}+aaaaaaaaaaaa.parquet": _preuve("b" * 64, "2026-12-15T19:00:27+00:00", True),
        f"comptes_du_labo/{JOUR}+bbbbbbbbbbbb.parquet": _preuve("c" * 64, "2026-12-15T19:00:28+00:00", True),
        f"comptes_du_labo/{JOUR}+cccccccccccc.parquet": _preuve("d" * 64, None, True),     # sans date : pas sûr
        f"comptes_du_labo/{JOUR}+dddddddddddd.parquet": _preuve("e" * 64, APRES, None),    # le nom suffit
        "comptes_du_labo/2026-11-26.parquet": _preuve("f" * 64, APRES, True),              # le drapeau suffit
        f"comptes_du_labo/{JOUR}+eeeeeeeeeeee.parquet": _preuve("g" * 64, "pas une date", True),
    }
    photo = LT.photo_du_catalogue_sqd(cat, complements_jusqu_a=limite)
    assert sorted(photo) == [f"comptes_du_labo/{JOUR}+aaaaaaaaaaaa.parquet", f"comptes_du_labo/{JOUR}.parquet"]


@pytest.mark.parametrize("date", [None, "pas une date", "2026-12-15T10:00:00"])      # absente, illisible, sans fuseau
def test_un_complement_sans_date_sure_est_laisse_au_corpus_suivant_quel_que_soit_son_rang(date):
    limite = dt.datetime(2026, 12, 15, 19, 0, 27, tzinfo=dt.timezone.utc)
    garde = f"comptes_du_labo/{JOUR}+aaaaaaaaaaaa.parquet"
    douteux = f"comptes_du_labo/{JOUR}+bbbbbbbbbbbb.parquet"
    for ordre in ([garde, douteux], [douteux, garde]):                   # juste après un complément gardé, ou en tête
        cat = {garde: _preuve("a" * 64, "2026-12-15T10:00:00+00:00", True)} if ordre[0] == garde else {}
        cat[douteux] = _preuve("b" * 64, date, True)
        cat.setdefault(garde, _preuve("a" * 64, "2026-12-15T10:00:00+00:00", True))
        assert list(cat) == ordre
        assert list(LT.photo_du_catalogue_sqd(cat, complements_jusqu_a=limite)) == [garde]


# ------------------------------------------------------------------ le lecteur lit la photo

def test_le_lecteur_fige_ne_voit_pas_un_complement_arrive_apres_la_photo(tmp_path):
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0])
    photo = LT.photo_du_catalogue_sqd(LT.lire_catalogue_sqd(tmp_path))
    _ecrire_sqd(tmp_path, f"{JOUR}+123456789abc.parquet", [8], px="101", recupere=APRES, complement=True)

    vivant = LT.LecteurTelechargements(tmp_path, vaults={LEADER})
    assert sorted(f["fillIndex"] for f in vivant._fills_du_jour(JOUR, T0, T0 + 2_000)) == [0, 8]

    fige = LT.LecteurTelechargements(tmp_path, vaults={LEADER})
    assert fige.catalogue_sqd_fige is None
    fige.catalogue_sqd_fige = photo
    assert sorted(f["fillIndex"] for f in fige._fills_du_jour(JOUR, T0, T0 + 2_000)) == [0]
    assert sorted(k for k in fige.prendre_les_empreintes() if k.startswith("sqd/")) == [f"sqd/{JOUR}.parquet"]


def test_le_lecteur_fige_refuse_un_fichier_modifie_depuis_la_photo(tmp_path):
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0])
    photo = LT.photo_du_catalogue_sqd(LT.lire_catalogue_sqd(tmp_path))
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0, 1], px="102")            # remplacé ET réinscrit au vivant
    fige = LT.LecteurTelechargements(tmp_path, vaults={LEADER})
    fige.catalogue_sqd_fige = photo
    with pytest.raises(ValueError, match="SQD différente du manifeste"):
        fige._fills_du_jour(JOUR, T0, T0 + 2_000)


def test_le_lecteur_fige_n_ira_pas_chercher_le_catalogue_vivant(tmp_path, monkeypatch):
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0])
    photo = LT.photo_du_catalogue_sqd(LT.lire_catalogue_sqd(tmp_path))
    _catalogue(tmp_path).unlink()                                         # le vivant a disparu : la photo suffit
    monkeypatch.setattr(LT.CEL, "ramener", lambda *a, **k: pytest.fail("rien à ramener : la photo suffit"))
    fige = LT.LecteurTelechargements(tmp_path, vaults={LEADER})
    fige.catalogue_sqd_fige = photo
    assert [f["fillIndex"] for f in fige._fills_du_jour(JOUR, T0, T0 + 2_000)] == [0]


# ------------------------------------------------------------------ la photo du corpus (labo_deux_phases)

def test_un_corpus_neuf_photographie_tout_le_catalogue_puis_ne_bouge_plus(tmp_path):
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0])
    _ecrire_sqd(tmp_path, f"{JOUR}+aaaaaaaaaaaa.parquet", [8], recupere=APRES, complement=True)
    sortie = tmp_path / "corpus" / "phase1"
    photo = outil.photo_sqd_du_corpus(tmp_path, sortie)
    assert photo == LT.lire_catalogue_sqd(tmp_path)
    ecrite = json.loads((sortie.parent / LT.PHOTO_SQD).read_text(encoding="utf-8"))
    assert ecrite["fichiers"] == photo and ecrite["complements_jusqu_a"] is None

    _ecrire_sqd(tmp_path, f"{JOUR}+bbbbbbbbbbbb.parquet", [9], recupere=APRES, complement=True)
    assert outil.photo_sqd_du_corpus(tmp_path, sortie) == photo                  # relue telle quelle
    assert outil._catalogue_sqd_du_corpus(tmp_path, sortie) == photo


@pytest.mark.parametrize("avec_plan", [True, False])
def test_un_corpus_deja_commence_sans_photo_la_date_de_son_debut(tmp_path, avec_plan):
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0], recupere=APRES)              # principal : toujours gardé
    _ecrire_sqd(tmp_path, f"{JOUR}+aaaaaaaaaaaa.parquet", [8], recupere="2026-12-15T10:00:00+00:00", complement=True)
    _ecrire_sqd(tmp_path, f"{JOUR}+bbbbbbbbbbbb.parquet", [9], recupere="2026-12-15T21:00:00+00:00", complement=True)
    corpus = tmp_path / "corpus"
    tranche = corpus / "phase1" / "t001_x"
    tranche.mkdir(parents=True)
    (tranche / outil.MANIFESTE).write_text("{}", encoding="utf-8")
    debut = dt.datetime(2026, 12, 15, 19, 0, 27, tzinfo=dt.timezone.utc).timestamp()
    if avec_plan:
        (corpus / "plan_tranches.json").write_text("{}", encoding="utf-8")
        os.utime(corpus / "plan_tranches.json", (debut, debut))
        os.utime(tranche / outil.MANIFESTE, (debut + 600, debut + 600))       # 1re tranche finie 10 min après
    else:
        os.utime(tranche / outil.MANIFESTE, (debut, debut))
    photo = outil.photo_sqd_du_corpus(tmp_path, corpus / "phase1")
    assert sorted(photo) == [f"comptes_du_labo/{JOUR}+aaaaaaaaaaaa.parquet", f"comptes_du_labo/{JOUR}.parquet"]
    ecrite = json.loads((corpus / LT.PHOTO_SQD).read_text(encoding="utf-8"))
    assert ecrite["complements_jusqu_a"] == "2026-12-15T19:00:27+00:00"


def test_le_debut_d_un_corpus_est_sa_premiere_trace(tmp_path):
    """Une tranche finie AVANT la date du plan (plan réécrit) : le début est la plus ancienne des deux."""
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0])
    _ecrire_sqd(tmp_path, f"{JOUR}+aaaaaaaaaaaa.parquet", [8], recupere="2026-12-15T19:30:00+00:00", complement=True)
    corpus = tmp_path / "corpus"
    tranche = corpus / "phase1" / "t001_x"
    tranche.mkdir(parents=True)
    (tranche / outil.MANIFESTE).write_text("{}", encoding="utf-8")
    (corpus / "plan_tranches.json").write_text("{}", encoding="utf-8")
    debut = dt.datetime(2026, 12, 15, 19, 0, 0, tzinfo=dt.timezone.utc).timestamp()
    os.utime(tranche / outil.MANIFESTE, (debut, debut))
    os.utime(corpus / "plan_tranches.json", (debut + 7200, debut + 7200))
    assert sorted(outil.photo_sqd_du_corpus(tmp_path, corpus / "phase1")) == [f"comptes_du_labo/{JOUR}.parquet"]


def test_la_photo_sert_meme_si_le_catalogue_vivant_a_disparu(tmp_path):
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0])
    sortie = tmp_path / "corpus" / "phase1"
    photo = outil.photo_sqd_du_corpus(tmp_path, sortie)
    _catalogue(tmp_path).unlink()
    assert outil.photo_sqd_du_corpus(tmp_path, sortie) == photo
    assert outil._catalogue_sqd_du_corpus(tmp_path, sortie) == photo


def test_sans_catalogue_ni_photo_rien_n_est_ecrit(tmp_path):
    sortie = tmp_path / "corpus" / "phase1"
    assert outil.photo_sqd_du_corpus(tmp_path, sortie) is None
    assert outil._catalogue_sqd_du_corpus(tmp_path, sortie) is None
    assert not (sortie.parent / LT.PHOTO_SQD).exists()


def test_sans_photo_la_phase_2_garde_le_catalogue_vivant(tmp_path):
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0])
    assert outil._catalogue_sqd_du_corpus(tmp_path, tmp_path / "corpus" / "phase1") == LT.lire_catalogue_sqd(tmp_path)
    assert not (tmp_path / "corpus" / LT.PHOTO_SQD).exists()                   # la phase 2 n'écrit jamais de photo


@pytest.mark.parametrize("texte", ["{pas du json", "[1, 2]", '{"fichiers": []}', "{}"])
def test_une_photo_illisible_arrete_au_lieu_de_deviner(tmp_path, texte):
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0])
    sortie = tmp_path / "corpus" / "phase1"
    sortie.parent.mkdir(parents=True)
    (sortie.parent / LT.PHOTO_SQD).write_text(texte, encoding="utf-8")
    with pytest.raises(ValueError):
        outil.photo_sqd_du_corpus(tmp_path, sortie)
    with pytest.raises(ValueError):
        outil._catalogue_sqd_du_corpus(tmp_path, sortie)


def test_la_tranche_faite_avant_un_complement_reste_valide_contre_la_photo(tmp_path):
    _inscrire(tmp_path, f"{JOUR}.parquet", _preuve("a" * 64, AVANT, False))
    corpus = tmp_path / "corpus"
    tranche = corpus / "phase1" / "t001_x"
    tranche.mkdir(parents=True)
    (tranche / outil.MANIFESTE).write_text("{}", encoding="utf-8")
    (tranche / outil.PROVENANCE_TELECHARGEMENTS).write_text(
        json.dumps({"empreintes": {f"sqd/{JOUR}.parquet": "a" * 64}}), encoding="utf-8")
    _inscrire(tmp_path, f"{JOUR}+123456789abc.parquet", _preuve("b" * 64, APRES, True))
    bornes = (T0, T0 + 1)
    with pytest.raises(outil.TranchePreparéeInvalide, match="catalogue SQD modifié"):
        outil._verifier_actualite_sqd(tranche, bornes, LT.lire_catalogue_sqd(tmp_path))   # le vivant la périme
    outil._verifier_actualite_sqd(tranche, bornes, outil.photo_sqd_du_corpus(tmp_path, corpus / "phase1"))


# ------------------------------------------------------------------ sur le chemin réel de la phase 1

def _ligne(tid, t, sp):
    f = {"user": LEADER, "coin": "BTC", "px": Decimal("100"), "sz": Decimal("1"), "side": "B", "time": t,
         "startPosition": Decimal(sp), "dir": "Open Long", "closedPnl": Decimal("0"), "hash": f"0x{tid:064x}",
         "oid": tid, "crossed": True, "fee": Decimal("0"), "tid": tid, "feeToken": "USDC", "twapId": None}
    ligne, motif = TL.ligne_de_fill(f, {tid: ("BTC", t, (t + 400) * NS)})
    assert motif is None
    return ligne


def _carnets_btc(debut, n, pas=12_400):
    rendus = []
    for k in range(n):
        evt = debut + k * pas
        rendus.append([{"received_time": (evt + 900) * NS, "event_time": evt, "symbol": "BTC", "side": c,
                        "price": p, "quantity": "5"} for c, p in (("bid", "100"), ("ask", "101"))])
    carnets, _ = TL.carnets_depuis_instantanes([x for lot in rendus for x in lot], coin="BTC")
    return carnets


def test_la_phase_1_reprend_sa_tranche_malgre_un_complement_arrive_apres(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(outil, "_memoire_libre_go", lambda: 32.0)
    monkeypatch.setattr(outil, "_poids_du_calcul_go", lambda: None)

    def interdit(*_a, **_k):
        raise AssertionError("le coffre ne doit pas être lu pour un jour téléchargé")

    monkeypatch.setattr(outil, "positions_du_coffre", interdit)
    monkeypatch.setattr(outil, "positions_depuis_les_fills", interdit)
    carnets = _carnets_btc(T0, 600)
    _inscrire(tmp_path, f"{JOUR}.parquet", _preuve("ab" * 32, AVANT, False))

    class Lecteur:
        def __init__(self):
            self.audit = {"fichiers": {"telecharges": 2, "pas_encore_publies": 0}, "fills": {}}
            self.appels = 0
            self.catalogue_sqd_fige = None

        def instantane_audit(self):
            return dict(self.audit)

        def audit_depuis(self, instantane):
            return {**self.audit, "jours_sans_fills": []}

        def prendre_les_empreintes(self):
            self.appels += 1
            return {f"sqd/{JOUR}.parquet": "ab" * 32, "cryptohftdata/trades/fixture": "cd" * 32,
                    "cryptohftdata/orderbook/fixture": "ef" * 32} if self.appels == 2 else {}

        def lignes_fills(self, a, b):
            return iter([_ligne(1, T0 + 600_000, "1"), _ligne(2, T0 + 600_500, "2")])

        def lignes_carnets(self, coins, a, b, *, instants_par_coin=None):
            return iter([c for c in carnets if a - 60_000 <= c["exchange_ts_ms"] <= b])

    sortie = tmp_path / "corpus" / "phase1"
    tranches = [(T0, T0 + 3_600_000 - 1)]
    premier = Lecteur()
    bilan = outil.phase_1(tmp_path, tranches, sortie, lecteur_telechargements=premier)
    assert bilan["tranches_preparees"] == 1
    assert premier.catalogue_sqd_fige == LT.lire_catalogue_sqd(tmp_path)        # le lecteur lit la photo du corpus
    (dossier,) = list(sortie.iterdir())
    avant = (dossier / outil.MANIFESTE).stat().st_mtime_ns

    _inscrire(tmp_path, f"{JOUR}+123456789abc.parquet", _preuve("cd" * 32, APRES, True))   # le lendemain
    second = Lecteur()
    bilan = outil.phase_1(tmp_path, tranches, sortie, lecteur_telechargements=second)
    assert bilan["tranches_deja_faites"] == 1 and bilan["tranches_preparees"] == 0
    assert (dossier / outil.MANIFESTE).stat().st_mtime_ns == avant
    assert not (sortie.parent / "tranches_regle_anterieure").exists()
    assert f"comptes_du_labo/{JOUR}+123456789abc.parquet" not in second.catalogue_sqd_fige

    # La PHASE 2 lit la même photo : elle accepte le corpus et passe à la suite (ici, un témoin l'arrête là).
    plan = sortie.parent / "plan_tranches.json"
    plan.write_text(json.dumps({"tranches": [[T0, T0 + 3_600_000 - 1]]}), encoding="utf-8")

    class Suite(Exception):
        pass

    def suite(*_a, **_k):
        raise Suite

    monkeypatch.setattr(outil, "ecart_avec_le_manifeste", suite)
    commande = [str(tmp_path), "--phase", "2", "--plan", str(plan), "--sortie", str(sortie)]
    with pytest.raises(Suite):
        outil.main(commande)
    # Sans la photo (corpus d'avant le 17/12), elle compare au vivant et refuse, comme avant : c'est ce que la photo évite.
    (sortie.parent / LT.PHOTO_SQD).rename(sortie.parent / "photo.mise_de_cote")
    assert outil.main(commande) == 2
    assert "CORPUS_INCOMPLET" in capsys.readouterr().out
    assert not (sortie.parent / LT.PHOTO_SQD).exists()                         # la phase 2 n'en prend jamais


def test_deux_fenetres_la_premiere_photo_gagne(tmp_path, monkeypatch):
    """`--rangs` : deux préparations du même corpus ; celle qui écrit la photo la seconde garde celle de la première."""
    _ecrire_sqd(tmp_path, f"{JOUR}.parquet", [0])
    sortie = tmp_path / "corpus" / "phase1"
    sortie.parent.mkdir(parents=True)
    premiere = {"fichiers": {"comptes_du_labo/premiere.parquet": {"statut": "EXTERNAL_VALIDATED"}}}
    vrai = outil._catalogue_sqd_optionnel

    def l_autre_fenetre_ecrit_pendant_ce_temps(workspace):
        (sortie.parent / LT.PHOTO_SQD).write_text(json.dumps(premiere), encoding="utf-8")
        return vrai(workspace)

    monkeypatch.setattr(outil, "_catalogue_sqd_optionnel", l_autre_fenetre_ecrit_pendant_ce_temps)
    assert outil.photo_sqd_du_corpus(tmp_path, sortie) == premiere["fichiers"]
    assert json.loads((sortie.parent / LT.PHOTO_SQD).read_text(encoding="utf-8")) == premiere
    assert sorted(p.name for p in sortie.parent.iterdir()) == [LT.PHOTO_SQD]        # rien de provisoire ne traîne
