"""15/12/2026 : tâches A et B de Grok Bot. Le lecteur des téléchargements rend EXACTEMENT ce que rendait l'ancien code.

- A, `_fills_du_jour` : seules les 18 colonnes lues ensuite sont converties. `time` devient l'entier de ms et les
  décimaux leur texte Arrow.
- B, `_receptions` : chaque lot de fichiers de trades est réduit en pyarrow aux tid des fills AVANT `to_pylist`.
  La règle de choix (la réception la plus tôt, la première vue à égalité) est inchangée.

Preuve écrite par Grok Bot (12 tests, relancés sur le PC : 12 passed, Python 3.14.2, pyarrow 25), ici contre le VRAI
lecteur du dépôt. Seul le réseau est remplacé par les mêmes tables en mémoire. La référence est `fills_ancien_verbatim.Ancien`.
Comparaison par pickle : les TYPES comptent aussi. Taille : variable LIGNES (40 000 par défaut)."""
from __future__ import annotations

import os
import pickle
from decimal import Decimal

import pytest

from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL
from hl_observer.backtesting import lecteur_telechargements as LT
from tests import fills_synthetiques as S
from tests.fills_ancien_verbatim import Ancien

DECIMAUX = {"px", "sz", "startPosition", "closedPnl", "fee"}
N = int(os.environ.get("LIGNES", "40000"))
FENETRES = [(S.DEBUT_JOUR_MS, S.DEBUT_JOUR_MS + 86_400_000 - 1),                     # le jour entier
            (S.DEBUT_JOUR_MS + 3 * S.HEURE_MS, S.DEBUT_JOUR_MS + 6 * S.HEURE_MS),       # une tranche de 3 h, bornes pile
            (S.DEBUT_JOUR_MS + 7 * S.HEURE_MS + 1, S.DEBUT_JOUR_MS + 7 * S.HEURE_MS)]   # fenêtre vide


class Nouveau(LT.LecteurTelechargements):
    """Le VRAI lecteur ; seuls le réseau et l'affichage sont remplacés, exactement comme dans `Ancien`."""

    def __init__(self, racine, vaults, tables=None):
        super().__init__(racine, vaults=vaults, lire_chd=None, pause_s=0)
        self.tables = tables or {}
        self.audit["fichiers_demandes"] = []

    def precharger(self, demandes, *, etape):
        list(demandes)

    def _dire(self, *a, **k):
        pass

    def fichier(self, type_, heure, symbole):
        self.audit["fichiers_demandes"].append((type_, heure, symbole))
        return self.tables.get((heure, symbole))


def _meme_audit(a, n):
    return {k: n.audit[k] for k in a.audit} == a.audit


@pytest.fixture(scope="module")
def racine(tmp_path_factory):
    r = tmp_path_factory.mktemp("labo")
    S.ecrire_jour(r, N)
    return r


@pytest.fixture(scope="module")
def tables(racine):
    a = Ancien(racine, S.VAULTS)
    return S.tables_de_trades(a._fills_du_jour(S.JOUR, S.DEBUT_JOUR_MS, S.DEBUT_JOUR_MS + 86_400_000 - 1))


def _empreinte(x) -> bytes:
    return pickle.dumps(x, protocol=5)        # compare aussi les TYPES (int/bool, Decimal/float, None…)


@pytest.mark.parametrize("fenetre", FENETRES)
def test_A_fills_du_jour(racine, tables, fenetre):
    a, n = Ancien(racine, S.VAULTS, tables), Nouveau(racine, S.VAULTS, tables)
    fa, fn = a._fills_du_jour(S.JOUR, *fenetre), n._fills_du_jour(S.JOUR, *fenetre)
    assert len(fa) == len(fn)
    assert a._empreintes == n._empreintes and _meme_audit(a, n)
    trades = a._receptions(fa)
    for x, y in zip(fa, fn, strict=True):
        # Chaque clé gardée porte exactement la même valeur ; seules les clés jamais lues ont disparu.
        assert set(x) - set(y) == {"block_time", "builderFee", "cloid", "builder"} and set(y) <= set(x)
        for k in y:                           # mêmes valeurs ; seuls changent time (entier) et décimaux (texte)
            if k == "time":
                assert TL._ms(x[k]) == y[k] and (x[k] is None) == (y[k] is None)
            elif k in DECIMAUX:
                assert (x[k] is None) == (y[k] is None)
                if x[k] is not None:
                    assert _empreinte(x[k]) == _empreinte(Decimal(y[k]))       # même valeur ET même exposant
            else:
                assert _empreinte(x[k]) == _empreinte(y[k])
        assert _empreinte(TL.ligne_de_fill(x, trades)) == _empreinte(TL.ligne_de_fill(y, trades))


@pytest.mark.parametrize("fenetre", FENETRES)
def test_A_et_B_bout_a_bout(racine, tables, fenetre):
    a, n = Ancien(racine, S.VAULTS, tables), Nouveau(racine, S.VAULTS, tables)
    ra, rn = list(a.lignes_fills(*fenetre)), list(n.lignes_fills(*fenetre))
    assert _empreinte(ra) == _empreinte(rn)
    assert _meme_audit(a, n)                  # motifs, par coin, par vault, rendus, fichiers demandés (ordre compris)
    assert a._empreintes == n._empreintes
    if fenetre == FENETRES[0]:
        motifs = a.audit["fills"]
        # Le jeu synthétique doit bien exercer chaque branche de ligne_de_fill, sinon la preuve serait creuse.
        for m in ("CHAMP_INVALIDE", "SANS_RECEPTION_OBSERVEE", "RECEPTION_D_UN_AUTRE_TRADE",
                  "RECEPTION_AVANT_L_EVENEMENT"):
            assert motifs.get(m, 0) > 0, m
        assert a.audit["fills_rendus"] > 0


def test_B_receptions_seules(racine, tables):
    a, n = Ancien(racine, S.VAULTS, tables), Nouveau(racine, S.VAULTS, tables)
    fills = a._fills_du_jour(S.JOUR, S.DEBUT_JOUR_MS, S.DEBUT_JOUR_MS + 86_400_000 - 1)
    ta, tn = a._receptions(fills), n._receptions(fills)
    tids = {f["tid"] for f in fills if type(f.get("tid")) is int}
    # Le nouveau dict = l'ancien restreint aux tid que ligne_de_fill peut demander, valeur pour valeur.
    assert tn == {k: v for k, v in ta.items() if k in tids}
    assert _empreinte(sorted(tn.items())) == _empreinte(sorted((k, v) for k, v in ta.items() if k in tids))
    assert len(ta) > 3 * len(tn)              # le filtre retire bien quelque chose
    assert a.audit["fichiers_demandes"] == n.audit["fichiers_demandes"]


def test_B_egalites_et_ordre():
    """Règle : la plus petite réception gagne ; à égalité, la première vue (ordre des fichiers, puis des lignes)."""
    import pyarrow as pa
    h = S.DEBUT_JOUR_MS // S.HEURE_MS

    def tab(lignes, sym):
        tid, evt, recu = zip(*lignes, strict=True)
        return pa.table({"trade_id": pa.array(tid, pa.int64()), "event_time": pa.array(evt, pa.int64()),
                         "received_time": pa.array(recu, pa.int64()), "symbol": [sym] * len(tid)})
    t0 = S.DEBUT_JOUR_MS + S.HEURE_MS - 30_000            # dans la dernière minute : deux fichiers demandés
    tables = {(h, "BTC"): tab([(1, t0, 50), (2, t0, 70), (1, 999, 50), (3, t0, 5), (None, 0, 0)], "BTC"),
              (h + 1, "BTC"): tab([(2, 111, 70), (1, 222, 49), (3, 333, 5), (9, 1, 1)], "BTC")}
    fills = [{"coin": "BTC", "time": t0, "tid": k} for k in (1, 2, 3)] + [{"coin": "BTC", "time": t0, "tid": True}]
    a, n = Ancien(".", S.VAULTS, tables), Nouveau(".", S.VAULTS, tables)
    ta, tn = a._receptions(fills), n._receptions(fills)
    assert tn == {1: ("BTC", 222, 49), 2: ("BTC", t0, 70), 3: ("BTC", t0, 5)}
    assert {k: ta[k] for k in (1, 2, 3)} == tn and 9 in ta and 9 not in tn


@pytest.mark.parametrize("lot", [1, 2, 7, 256])
def test_B_bords_de_lot(racine, tables, lot, monkeypatch):
    """Le découpage en lots ne change rien, quelle que soit sa taille (y compris un fichier par lot)."""
    monkeypatch.setattr(LT, "LOT_DE_FICHIERS", lot)
    a, n = Ancien(racine, S.VAULTS, tables), Nouveau(racine, S.VAULTS, tables)
    fills = a._fills_du_jour(S.JOUR, S.DEBUT_JOUR_MS + 2 * S.HEURE_MS, S.DEBUT_JOUR_MS + 9 * S.HEURE_MS)
    tids = {f["tid"] for f in fills if type(f.get("tid")) is int}
    ta, tn = a._receptions(fills), n._receptions(fills)
    assert _empreinte(tn) == _empreinte({k: v for k, v in ta.items() if k in tids})
    test_B_egalites_et_ordre()
