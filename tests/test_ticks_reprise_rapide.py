"""16/12/2026 17:36 — collecteurs relancés après trois jours d'arrêt : 1 509 772 ticks bruts du BBO jetés en 16 min.

Chaque partition relisait son fichier en cours (resté plein à l'arrêt) LIGNE À LIGNE, dans le fil d'écriture, pour en
recompter les lignes et les bornes. Chaque lecture de 8 Kio rend le verrou de Python ; le fil principal, occupé à
recevoir les ticks, le garde jusqu'à 5 ms. Mesuré : 0,6 Mo/s, contre 77 Mo/s sans charge. 3,3 Go ont été relus en
16 min, et la file brute (805 Mo, soit environ 50 s de flux) débordait.

(1) relire par blocs : même compte, mêmes bornes que la lecture ligne à ligne ;
(2) le manifeste (écrit toutes les 30 s) garde la taille et l'empreinte de tête du fichier en cours : une relance ne
    relit que ce qui a été écrit après lui ; au moindre doute (tête différente, fichier plus court, coupure hors fin
    de ligne, manifeste illisible), tout est relu ;
(3) une ligne coupée à l'arrêt n'est jamais collée à la suivante : une fin de ligne est posée avant d'écrire.
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import verifier_store_ticks as V  # noqa: E402

from hl_observer.collection import tick_dataset as TD  # noqa: E402
from hl_observer.collection.tick_dataset import TickDatasetWriter, TickEnvelope  # noqa: E402


def _reference(chemin: Path) -> tuple[int, int | None, int | None]:
    """La reprise d'AVANT (8/12/2026), copiée telle quelle : l'oracle."""
    n, premier, dernier = 0, None, None
    with chemin.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except (TypeError, ValueError):
                continue
            received = record.get("received_ts_ms") if isinstance(record, dict) else None
            if type(received) is not int:
                continue
            n += 1
            premier = received if premier is None else min(premier, received)
            dernier = received if dernier is None else max(dernier, received)
    return n, premier, dernier


def _etat(w: TickDatasetWriter) -> tuple[int, int | None, int | None]:
    return w._current_records, w._first_received_ts_ms, w._last_received_ts_ms


def _ligne(recu, **autre) -> str:
    return json.dumps({"received_ts_ms": recu, **autre}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _env(recu: int) -> TickEnvelope:
    return TickEnvelope(source_id="hyperliquid_mainnet_readonly", channel="bbo", instrument="BTC", event_kind="BBO",
                        raw_payload={"recu": recu}, received_ts_ms=recu)


def _ligne_ecrivain(recu: int) -> str:
    """Une ligne au format exact de l'écrivain, comme s'il l'avait écrite après son dernier manifeste."""
    return json.dumps(_env(recu).as_record(written_ts_ms=recu + 1), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


class _Espion:
    """Compte les lectures du fichier en cours : nombre d'appels et octets rendus."""

    def __init__(self, fichier, journal: list) -> None:
        self._f, self._journal = fichier, journal

    def read(self, *a):
        donnees = self._f.read(*a)
        self._journal.append(("read", len(donnees)))
        return donnees

    def readline(self, *a):
        self._journal.append(("ligne", 0))
        return self._f.readline(*a)

    def __iter__(self):
        self._journal.append(("ligne", 0))
        return iter(self._f)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return self._f.__exit__(*a)

    def __getattr__(self, nom):
        return getattr(self._f, nom)


def _espionner(monkeypatch) -> list:
    journal: list = []
    vrai_open = Path.open

    def ouvrir(self, *a, **k):
        f = vrai_open(self, *a, **k)
        return _Espion(f, journal) if self.name == "ticks.current.jsonl" else f

    monkeypatch.setattr(Path, "open", ouvrir)
    return journal


PIEGES = (
    _ligne(5_000) + "\n"
    + "\n"                                          # ligne vide
    + "pas du json\n"
    + "[1, 2]\n"                                    # pas un objet
    + _ligne(True) + "\n"                           # booléen : refusé
    + _ligne(1.5) + "\n"                            # flottant : refusé
    + json.dumps({"autre": 1}) + "\n"               # sans réception
    + _ligne(3_000, texte="é\u2028x") + "\r\n"      # fin Windows + séparateur Unicode brut
    + _ligne(9_000) + "\r" + _ligne(1_000) + "\n"   # retour chariot seul : deux lignes
    + _ligne(7_000, long="x" * 5_000) + "\n"
    + _ligne(2_000)                                 # dernière ligne sans fin de ligne
)


# ------------------------------------------------------------------ (1) relire par blocs
@pytest.mark.parametrize("bloc", [1, 7, 64, 16 * 1024 * 1024])
def test_la_reprise_par_blocs_compte_exactement_comme_la_lecture_ligne_a_ligne(tmp_path, monkeypatch, bloc):
    monkeypatch.setattr(TD, "BLOC_DE_REPRISE", bloc)
    courant = tmp_path / "ticks.current.jsonl"
    courant.write_bytes(PIEGES.encode("utf-8"))
    assert _etat(TickDatasetWriter(tmp_path, stream_name="ticks")) == _reference(courant) == (6, 1_000, 9_000)


def test_la_reprise_lit_par_gros_blocs_et_jamais_ligne_a_ligne(tmp_path, monkeypatch):
    courant = tmp_path / "ticks.current.jsonl"
    courant.write_text("".join(_ligne(i) + "\n" for i in range(1, 20_001)), encoding="utf-8")
    journal = _espionner(monkeypatch)
    w = TickDatasetWriter(tmp_path, stream_name="ticks")
    assert _etat(w) == (20_000, 1, 20_000)
    assert ("ligne", 0) not in journal
    assert len(journal) <= 3, journal


def test_une_ligne_qui_n_est_pas_de_l_utf8_est_sautee_sans_faire_tomber_l_ecrivain(tmp_path):
    courant = tmp_path / "ticks.current.jsonl"
    courant.write_bytes((_ligne(1_000) + "\n").encode() + b'{"received_ts_ms":2000,"x":"\xff"}\n'
                        + (_ligne(3_000) + "\n").encode())
    assert _etat(TickDatasetWriter(tmp_path, stream_name="ticks")) == (2, 1_000, 3_000)


# ------------------------------------------------------- (2) ne relire que la fin
def _ecrivain_puis_coupe(dossier: Path, n: int, base: int = 1_000) -> Path:
    """Un écrivain écrit n ticks (manifeste après chaque lot), puis il est coupé sans fermer son morceau."""
    ancien = TickDatasetWriter(dossier, stream_name="ticks")
    for debut in range(0, n, 500):
        ancien.append_batch([_env(base + i) for i in range(debut, min(n, debut + 500))])
    return dossier / "ticks.current.jsonl"


def test_le_manifeste_garde_la_taille_et_la_tete_du_fichier_en_cours(tmp_path):
    courant = _ecrivain_puis_coupe(tmp_path, 3)
    meta = json.loads((tmp_path / "ticks.manifest.json").read_text(encoding="utf-8"))
    contenu = courant.read_bytes()
    assert meta["current_bytes"] == len(contenu)
    import hashlib
    assert meta["current_head_sha256"] == hashlib.sha256(contenu[:4096]).hexdigest()
    w = TickDatasetWriter(tmp_path, stream_name="ticks")
    w.rotate()
    meta = json.loads((tmp_path / "ticks.manifest.json").read_text(encoding="utf-8"))
    assert meta["current_bytes"] == 0
    assert meta["current_head_sha256"] == hashlib.sha256(b"").hexdigest()


def test_une_relance_ne_relit_que_ce_qui_suit_le_dernier_manifeste(tmp_path, monkeypatch):
    courant = _ecrivain_puis_coupe(tmp_path, 5_000)
    prefixe = courant.stat().st_size
    with courant.open("a", encoding="utf-8", newline="\n") as f:       # écrit APRÈS le dernier manifeste
        f.write(_ligne(500) + "\n" + "abîmé\n" + _ligne(99_000) + "\n")
    journal = _espionner(monkeypatch)
    w = TickDatasetWriter(tmp_path, stream_name="ticks")
    lectures = list(journal)                            # avant que l'oracle ne relise le fichier à son tour
    assert _etat(w) == _reference(courant) == (5_002, 500, 99_000)
    assert ("ligne", 0) not in lectures
    lus = sum(n for genre, n in lectures if genre == "read")
    assert lus < 4096 + 1_000, (lus, prefixe)


@pytest.mark.parametrize("abime", ["autre_fichier", "meme_forme_autre_contenu", "plus_court", "decale",
                                   "manifeste_illisible"])
def test_au_moindre_doute_sur_le_manifeste_tout_est_relu(tmp_path, abime):
    courant = _ecrivain_puis_coupe(tmp_path, 1_000)
    contenu = courant.read_bytes()
    if abime == "autre_fichier":        # tourné puis regrossi, manifeste resté en arrière
        courant.write_text("".join(_ligne(50_000 + i) + "\n" for i in range(2_000)), encoding="utf-8")
    elif abime == "meme_forme_autre_contenu":   # mêmes fins de ligne aux mêmes places : seule la tête le trahit
        _ecrivain_puis_coupe(tmp_path / "autre", 1_000, base=5_000)
        courant.write_bytes((tmp_path / "autre" / "ticks.current.jsonl").read_bytes() + contenu[-300:])
        octets = json.loads((tmp_path / "ticks.manifest.json").read_text(encoding="utf-8"))["current_bytes"]
        assert courant.read_bytes()[octets - 1:octets] == b"\n", "le cas doit passer la garde de fin de ligne"
    elif abime == "plus_court":         # écritures non forcées perdues
        courant.write_bytes(contenu[: len(contenu) // 3])
    elif abime == "decale":             # même tête, mais la coupure du manifeste ne tombe plus sur une fin de ligne
        coupe = contenu.index(b"\n", 6_000)
        courant.write_bytes(contenu[:coupe - 3] + b"x" + contenu[coupe - 3:])
    else:
        (tmp_path / "ticks.manifest.json").write_text("{tronqué", encoding="utf-8")
    assert _etat(TickDatasetWriter(tmp_path, stream_name="ticks")) == _reference(courant)


def test_apres_une_reprise_par_la_fin_le_morceau_scelle_est_verifie_conforme(tmp_path):
    courant = _ecrivain_puis_coupe(tmp_path, 2_000)
    with courant.open("a", encoding="utf-8", newline="\n") as f:
        f.write(_ligne_ecrivain(700) + "\n")
    w = TickDatasetWriter(tmp_path, stream_name="ticks")
    w.append(_env(5_000))
    morceau = w.rotate()
    meta = json.loads(morceau.with_name(morceau.name + ".manifest.json").read_text(encoding="utf-8"))
    lignes = gzip.decompress(morceau.read_bytes()).decode("utf-8").splitlines()
    assert meta["event_count"] == len(lignes) == 2_002
    assert (meta["first_received_ts_ms"], meta["last_received_ts_ms"]) == (700, 5_000)
    assert V.verifier_shard(morceau)[0] == V.OK


# ------------------------------------------- (3) une ligne coupée n'est jamais collée
@pytest.mark.parametrize("coupee", [_ligne(2_000), '{"received_ts_ms":20'])
def test_une_ligne_coupee_a_l_arret_n_est_jamais_collee_a_la_suivante(tmp_path, coupee):
    courant = tmp_path / "ticks.current.jsonl"
    courant.write_text(_ligne(1_000) + "\n" + coupee, encoding="utf-8")
    w = TickDatasetWriter(tmp_path, stream_name="ticks")
    w.append(_env(3_000))
    assert _etat(w) == _reference(courant)
    assert courant.read_bytes().endswith(b"\n")
