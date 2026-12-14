"""`tools/avancement_rattrapage.py` : MÊMES chiffres, mais l'écran d'état ne doit plus figer (14/12/2026).

MESURE DU 14/12/2026 : `LANCER_COLLECTEURS_COPY_VAULT.cmd --status` mettait **261 s** à répondre, dont plus de 4 min
pour ce seul outil. Il relisait à CHAQUE appel tous les rubans du coffre (869 de bougies, 426 Mo compressés ; 141 de
funding, 62 Mo), et deux fois chacun (profondeur puis heures ; bougies 1 h puis 1 j). Florent : « Aucun écran ne doit
bug ».

Règle : un ruban scellé ne change plus. Son résumé (heure la plus ancienne par coin, heures présentes par pas) est
gardé, avec sa taille et sa date, dans `runtime/data/avancement_rattrapage_cache.json`. Un ruban est relu seulement
s'il est nouveau ou modifié, et une seule fois par famille. Les chiffres doivent rester EXACTEMENT ceux de l'ancien
code : ses deux fonctions sont recopiées ici comme référence.
"""
from __future__ import annotations

import contextlib
import gzip
import json
import sys
import time
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import avancement_rattrapage as AR  # noqa: E402
from hl_observer.datasets.flux_compresse import lister_rubans, ouvrir_ecriture_zstd, ouvrir_lecture  # noqa: E402

H = 3_600_000
T0 = 1_797_000_000_000


# --- RÉFÉRENCE : le code d'avant le 14/12/2026, recopié tel quel ------------------------------------------------
def _ancienne_profondeur(dossier: Path) -> dict[str, float]:
    maintenant_h = int(time.time()) // 3600
    plus_ancien: dict[str, int] = {}
    for f in lister_rubans(dossier) if dossier.is_dir() else ():
        with ouvrir_lecture(f, "rt", encoding="utf-8", errors="replace") as flux:
            for ligne in flux:
                if not ligne.strip().startswith("{"):
                    continue
                try:
                    o = json.loads(ligne)
                except ValueError:
                    continue
                coin, t = o.get("coin"), o.get("ts_ms")
                if not coin or t is None:
                    continue
                with contextlib.suppress(TypeError, ValueError):
                    h = int(t) // 3_600_000
                    if str(coin) not in plus_ancien or h < plus_ancien[str(coin)]:
                        plus_ancien[str(coin)] = h
    return {c: (maintenant_h - h) / 24.0 for c, h in plus_ancien.items()}


def _anciennes_heures(dossier: Path, cle: str, *, interval: str | None = None) -> set[int]:
    out: set[int] = set()
    for f in lister_rubans(dossier) if dossier.is_dir() else ():
        with ouvrir_lecture(f, "rt", encoding="utf-8", errors="replace") as flux:
            for ligne in flux:
                if not ligne.strip().startswith("{"):
                    continue
                try:
                    o = json.loads(ligne)
                except ValueError:
                    continue
                if interval is not None and o.get("interval") != interval:
                    continue
                t = o.get(cle) or o.get("ts_ms") or o.get("open_ts_ms")
                if t:
                    with contextlib.suppress(TypeError, ValueError):
                        out.add(int(t) // 3_600_000)
    return out


# --- coffre de test : gzip ET zstd, lignes saines et pièges ------------------------------------------------------
FUNDING_A = [
    {"coin": "BTC", "ts_ms": T0}, {"coin": "BTC", "ts_ms": T0 - 30 * H}, {"coin": "ETH", "ts_ms": str(T0 - 5 * H)},
    {"coin": "ETH", "ts_ms": "pas un nombre"}, {"coin": "", "ts_ms": T0 - 900 * H}, {"ts_ms": T0 - 800 * H},
    {"coin": "SOL", "ts_ms": 0}, {"coin": "SOL", "ts_ms": None, "open_ts_ms": T0 - 2 * H},
    {"coin": "DOGE", "ts_ms": float(T0 - 7 * H)}, {"coin": "a", "ts_ms": T0 + 3 * H, "coin": "DUP"},
]
FUNDING_B_BRUT = [
    "pas du json\n", "  {casse\n", '{"coin": "NAN", "ts_ms": NaN}\n',
    '{"coin": "AVAX", "ts_ms": %d, "v": NaN}\n' % (T0 - 40 * H),
    '{"coin": "GRAND", "ts_ms": %d, "big": 123456789012345678901234567890}\n' % (T0 - 41 * H),
    '   {"coin": "BLANC", "ts_ms": %d}   \n' % (T0 - 42 * H),
]
BOUGIES = [
    {"coin": "BTC", "interval": "1h", "open_ts_ms": T0 - 10 * H}, {"coin": "BTC", "interval": "1h", "open_ts_ms": T0 - 9 * H},
    {"coin": "BTC", "interval": "1h", "open_ts_ms": T0 - 7 * H}, {"coin": "BTC", "interval": "1d", "open_ts_ms": T0 - 48 * H},
    {"coin": "BTC", "interval": "5m", "open_ts_ms": T0 - 300 * H}, {"coin": "BTC", "interval": 1, "open_ts_ms": T0 - 301 * H},
    {"coin": "BTC", "open_ts_ms": T0 - 302 * H}, {"coin": "BTC", "interval": "1h", "ts_ms": T0 - 303 * H},
    {"coin": "BTC", "interval": "1h", "open_ts_ms": 0, "ts_ms": T0 - 304 * H}, {"coin": "BTC", "interval": "*", "open_ts_ms": T0 - 305 * H},
]


def _gz(chemin: Path, texte: str) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(chemin, "wt", encoding="utf-8") as f:
        f.write(texte)


def _zst(chemin: Path, texte: str) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with ouvrir_ecriture_zstd(chemin, niveau=3) as f:
        f.write(texte.encode("utf-8"))


def _lignes(objets: list[dict]) -> str:
    return "".join(json.dumps(o) + "\n" for o in objets)


@pytest.fixture
def coffre(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(time, "time", lambda: T0 / 1000 + 12_345.0)
    shards = tmp_path / AR.SHARDS
    _gz(shards / "funding_history" / "a.jsonl.gz", _lignes(FUNDING_A))
    _zst(shards / "funding_history" / "b.jsonl.zst", "".join(FUNDING_B_BRUT))
    _gz(shards / "candle" / "c.jsonl.gz", _lignes(BOUGIES[:5]))
    _zst(shards / "candle" / "d.jsonl.zst", _lignes(BOUGIES[5:]))
    return tmp_path


def _compter_lectures(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    lus: list[str] = []
    vrai = AR.ouvrir_lecture

    def espion(f, *a, **k):
        lus.append(Path(f).name)
        return vrai(f, *a, **k)

    monkeypatch.setattr(AR, "ouvrir_lecture", espion)
    return lus


def _tout(root: Path, cache) -> tuple:
    f = root / AR.SHARDS / "funding_history"
    c = root / AR.SHARDS / "candle"
    return (AR.profondeur_depuis_coffre(f, cache=cache), AR.heures_scellees(f, "ts_ms", cache=cache),
            AR.heures_scellees(c, "open_ts_ms", interval="1h", cache=cache),
            AR.heures_scellees(c, "open_ts_ms", interval="1d", cache=cache),
            AR.heures_scellees(c, "open_ts_ms", interval="*", cache=cache),
            AR.heures_scellees(c, "open_ts_ms", cache=cache))


def _reference(root: Path) -> tuple:
    f = root / AR.SHARDS / "funding_history"
    c = root / AR.SHARDS / "candle"
    return (_ancienne_profondeur(f), _anciennes_heures(f, "ts_ms"), _anciennes_heures(c, "open_ts_ms", interval="1h"),
            _anciennes_heures(c, "open_ts_ms", interval="1d"), _anciennes_heures(c, "open_ts_ms", interval="*"),
            _anciennes_heures(c, "open_ts_ms"))


def test_memes_chiffres_que_l_ancien_code_avec_et_sans_cache(coffre: Path) -> None:
    attendu = _reference(coffre)
    assert attendu[0] and attendu[1] and attendu[2] and attendu[3]       # le coffre de test n'est pas vide
    assert _tout(coffre, None) == attendu                               # sans cache : chiffres identiques
    fichier = coffre / "runtime" / "data" / "avancement_rattrapage_cache.json"
    cache = AR.CacheRubans(fichier)
    assert _tout(coffre, cache) == attendu
    cache.enregistrer()
    assert _tout(coffre, AR.CacheRubans(fichier)) == attendu              # relu depuis le disque : identiques


def test_chaque_ruban_est_lu_une_seule_fois_puis_plus_jamais(coffre: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lus = _compter_lectures(monkeypatch)
    fichier = coffre / "runtime" / "data" / "avancement_rattrapage_cache.json"
    cache = AR.CacheRubans(fichier)
    premier = _tout(coffre, cache)
    assert sorted(lus) == ["a.jsonl.gz", "b.jsonl.zst", "c.jsonl.gz", "d.jsonl.zst"]   # une lecture par ruban
    cache.enregistrer()
    lus.clear()
    assert _tout(coffre, AR.CacheRubans(fichier)) == premier
    assert lus == []                                                    # rubans inchangés : rien n'est relu


def test_un_ruban_modifie_ou_nouveau_est_relu(coffre: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fichier = coffre / "runtime" / "data" / "avancement_rattrapage_cache.json"
    cache = AR.CacheRubans(fichier)
    _tout(coffre, cache)
    cache.enregistrer()
    shards = coffre / AR.SHARDS
    _gz(shards / "funding_history" / "a.jsonl.gz", _lignes(FUNDING_A + [{"coin": "NEUF", "ts_ms": T0 - 100 * H}]))
    _gz(shards / "candle" / "e.jsonl.gz", _lignes([{"interval": "1d", "open_ts_ms": T0 - 500 * H}]))
    lus = _compter_lectures(monkeypatch)
    obtenu = _tout(coffre, AR.CacheRubans(fichier))
    assert sorted(set(lus)) == ["a.jsonl.gz", "e.jsonl.gz"]
    assert obtenu == _reference(coffre)
    assert "NEUF" in obtenu[0]


def test_un_ruban_retire_sort_du_cache(coffre: Path) -> None:
    fichier = coffre / "runtime" / "data" / "avancement_rattrapage_cache.json"
    cache = AR.CacheRubans(fichier)
    _tout(coffre, cache)
    cache.enregistrer()
    taille_avant = fichier.stat().st_size
    (coffre / AR.SHARDS / "candle" / "c.jsonl.gz").unlink()
    cache = AR.CacheRubans(fichier)
    assert _tout(coffre, cache) == _reference(coffre)
    cache.enregistrer()
    assert "c.jsonl.gz" not in fichier.read_text(encoding="utf-8")
    assert fichier.stat().st_size < taille_avant


def test_cache_illisible_ignore_sans_erreur(coffre: Path) -> None:
    fichier = coffre / "runtime" / "data" / "avancement_rattrapage_cache.json"
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text("{pas du json", encoding="utf-8")
    assert _tout(coffre, AR.CacheRubans(fichier)) == _reference(coffre)


def test_main_ne_lit_chaque_ruban_qu_une_fois_et_garde_le_cache(coffre: Path, monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    import backfill_candles_vaults as B
    monkeypatch.setattr(B, "coins_suivis", lambda root: ["BTC", "ETH", "AVAX"])
    monkeypatch.setattr(B, "charger_univers", lambda root: {})
    monkeypatch.setattr(B, "filtrer_abonnables", lambda coins, univers: (coins, []))
    lus = _compter_lectures(monkeypatch)
    assert AR.main(["--root", str(coffre)]) == 0
    sortie = capsys.readouterr().out
    assert sorted(lus) == ["a.jsonl.gz", "b.jsonl.zst", "c.jsonl.gz", "d.jsonl.zst"]
    assert "3/3 coins ont du funding" in sortie and "INTERSECTION" in sortie
    assert (coffre / "runtime" / "data" / "avancement_rattrapage_cache.json").is_file()
    lus.clear()
    assert AR.main(["--root", str(coffre)]) == 0
    assert lus == [] and capsys.readouterr().out == sortie               # 2e appel : rien relu, même écran
