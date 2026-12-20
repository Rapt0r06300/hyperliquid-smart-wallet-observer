"""Couverture du labo : les sources oubliées et les JOURS PLEINS (19/12/2026).

Florent, 19/12/2026 : « Il nous faut une couverture de données de 100 % sur toutes les familles », puis « Il faut nous
30 jours minimum de données pleines et de jours entiers avec leurs ticks et toutes les autres familles ».

Mesuré le 19/12 vers 22:00 : le rapport disait funding et bougies troués du 14 au 18/12, alors que leurs rubans
(``runtime/history/funding_1h.jsonl``, ``candles_5m.jsonl``) vont jusqu'au 19/12 ; il ignorait aussi les carnets et trades
que le pont du labo rapporte à la demande (``runtime/labo_a_la_demande/cryptohftdata``, sur le disque ou au dépôt privé).
Ici, ces sources comptent, mais un jour seulement quand ses 24 heures y sont. Et le rapport dit enfin la plus longue
suite de jours où les 8 familles sont TOUTES là, et ce qui manque sur les 30 derniers jours. Rien n'est lu des données
elles-mêmes hormis les horodatages des rubans, relus seulement pour ce qui a été ajouté depuis la dernière mesure.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import couverture_labo as CL  # noqa: E402

PONT = Path("runtime") / "labo_a_la_demande" / "cryptohftdata"


def _ecrire(p: Path, donnees) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(donnees), encoding="utf-8")


def _ms(jour: str, heure: int, minute: int = 0) -> int:
    d = dt.datetime.fromisoformat(jour).replace(hour=heure, minute=minute, tzinfo=dt.timezone.utc)
    return int(d.timestamp() * 1000)


def _heures_du_pont(root: Path, type_: str, jour: str, heures) -> None:
    for h in heures:
        f = root / PONT / type_ / jour / f"{h:02d}" / "BTC.parquet"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"PAR1")


def _index_en_ligne(root: Path, chemins: list[str]) -> None:
    ligne = {"tag": "tiers-a-la-demande-cryptohftdata-2026-12", "piece": "p1.tar", "sha256_piece": "0" * 64, "taille_piece": 4,
             "fichiers": [{"chemin": c, "sha256": "1" * 64, "octets": 4} for c in chemins]}
    p = root / "runtime" / "donnees_en_ligne" / "EN_LIGNE_TIERS.ndjson"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ligne) + "\n", encoding="utf-8")


def test_le_pont_compte_un_jour_seulement_quand_ses_24_heures_sont_la(tmp_path):
    _heures_du_pont(tmp_path, "orderbook", "2026-12-10", range(24))
    _heures_du_pont(tmp_path, "orderbook", "2026-12-11", range(23))                  # une heure manque
    _heures_du_pont(tmp_path, "orderbook", "2026-12-12", range(12))                  # le reste est en ligne
    _heures_du_pont(tmp_path, "trades", "2026-12-10", range(24))
    vide = tmp_path / PONT / "orderbook" / "2026-12-13"
    for h in range(24):                                                                # dossiers vides : rien
        (vide / f"{h:02d}").mkdir(parents=True)
    _index_en_ligne(tmp_path, [f"{PONT.as_posix()}/orderbook/2026-12-12/{h:02d}/ETH.parquet" for h in range(12, 24)]
                    + [f"{PONT.as_posix()}/orderbook/2026-12-14/{h:02d}/ETH.parquet" for h in range(24)])
    r = CL.mesurer(tmp_path, debut="2026-12-10", aujourdhui="2026-12-16")
    carnets = r["besoins"]["carnets_l2"]["sources"]["a_la_demande:cryptohftdata/orderbook"]
    assert (carnets["jours"], carnets["premier"], carnets["dernier"]) == (3, "2026-12-10", "2026-12-14")
    assert r["besoins"]["carnets_l2"]["trous"] == [["2026-12-11", "2026-12-11"], ["2026-12-13", "2026-12-13"],
                                                    ["2026-12-15", "2026-12-15"]]
    assert r["besoins"]["trades_marche"]["sources"]["a_la_demande:cryptohftdata/trades"]["jours"] == 1


def _ruban(root: Path, nom: str, cle: str, points: list[int], *, fin_de_ligne: bool = True, ajout: bool = False) -> None:
    p = root / "runtime" / "history" / nom
    p.parent.mkdir(parents=True, exist_ok=True)
    texte = "\n".join(json.dumps({"coin": "BTC", cle: t, "funding": "0.0001"}) for t in points)
    with open(p, "a" if ajout else "w", encoding="utf-8", newline="\n") as f:
        f.write(texte + ("\n" if fin_de_ligne else ""))


def test_le_ruban_du_funding_compte_un_jour_avec_ses_24_heures(tmp_path):
    _ruban(tmp_path, "funding_1h.jsonl", "ts_ms", [_ms("2026-12-14", h) for h in range(24)]
           + [_ms("2026-12-15", h) for h in range(20)])
    r = CL.mesurer(tmp_path, debut="2026-12-14", aujourdhui="2026-12-16")
    s = r["besoins"]["funding"]["sources"]["ruban:funding_1h"]
    assert (s["jours"], s["premier"], s["ou"]) == (1, "2026-12-14", "TRANSIT")


def test_le_ruban_des_bougies_compte_pour_les_bougies(tmp_path):
    _ruban(tmp_path, "candles_5m.jsonl", "t_ms", [_ms("2026-12-14", h, m) for h in range(24) for m in (0, 5)])
    r = CL.mesurer(tmp_path, debut="2026-12-14", aujourdhui="2026-12-15")
    assert r["besoins"]["bougies"]["sources"]["ruban:candles_5m"]["jours"] == 1
    assert r["besoins"]["bougies"]["pourcentage"] == 100.0


def test_le_ruban_est_relu_seulement_pour_ce_qui_a_ete_ajoute(tmp_path, monkeypatch):
    _ruban(tmp_path, "funding_1h.jsonl", "ts_ms", [_ms("2026-12-14", h) for h in range(24)])
    CL.mesurer(tmp_path, debut="2026-12-14", aujourdhui="2026-12-16")
    taille = (tmp_path / "runtime/history/funding_1h.jsonl").stat().st_size
    lus: list[int] = []
    vrai = CL._heures_lues

    def espion(morceau: bytes, cle: bytes, heures: dict) -> None:
        lus.append(len(morceau))
        vrai(morceau, cle, heures)
    monkeypatch.setattr(CL, "_heures_lues", espion)
    _ruban(tmp_path, "funding_1h.jsonl", "ts_ms", [_ms("2026-12-15", h) for h in range(24)], ajout=True)
    r = CL.mesurer(tmp_path, debut="2026-12-14", aujourdhui="2026-12-16")
    assert r["besoins"]["funding"]["sources"]["ruban:funding_1h"]["jours"] == 2
    ajoute = (tmp_path / "runtime/history/funding_1h.jsonl").stat().st_size - taille
    assert sum(lus) == ajoute                                          # pas un octet de l'ancien ruban relu


def test_une_ligne_pas_encore_finie_attend_et_un_ruban_remplace_est_relu_en_entier(tmp_path):
    _ruban(tmp_path, "funding_1h.jsonl", "ts_ms", [_ms("2026-12-14", h) for h in range(23)])
    _ruban(tmp_path, "funding_1h.jsonl", "ts_ms", [_ms("2026-12-14", 23)], fin_de_ligne=False, ajout=True)
    r = CL.mesurer(tmp_path, debut="2026-12-14", aujourdhui="2026-12-15")
    assert r["besoins"]["funding"]["sources"]["ruban:funding_1h"]["jours"] == 0      # la 24e heure s'écrit encore
    with open(tmp_path / "runtime/history/funding_1h.jsonl", "a", encoding="utf-8", newline="\n") as f:
        f.write("\n")
    r = CL.mesurer(tmp_path, debut="2026-12-14", aujourdhui="2026-12-15")
    assert r["besoins"]["funding"]["sources"]["ruban:funding_1h"]["jours"] == 1
    _ruban(tmp_path, "funding_1h.jsonl", "ts_ms", [_ms("2026-12-13", h) for h in range(24)])   # remplacé, plus court
    r = CL.mesurer(tmp_path, debut="2026-12-13", aujourdhui="2026-12-15")
    s = r["besoins"]["funding"]["sources"]["ruban:funding_1h"]
    assert (s["jours"], s["premier"], s["dernier"]) == (1, "2026-12-13", "2026-12-13")


FAMILLES_DU_COFFRE = {"fills_comptes": "fills_forward", "positions": "position", "carnets_l2": "book_l2",
                      "trades_marche": "trades_marche", "funding": "funding_history", "contexte_actif": "asset_ctx",
                      "bougies": "candle", "liquidations": "liquidation"}


def _jours(debut: str, n: int) -> list[str]:
    d = dt.date.fromisoformat(debut)
    return [(d + dt.timedelta(days=i)).isoformat() for i in range(n)]


def test_la_plus_longue_suite_de_jours_pleins_et_ce_qui_manque_sur_30_jours(tmp_path):
    tous = _jours("2026-11-01", 48)                                     # 01/11 -> 18/12
    trous = {"positions": {"2026-12-09", "2026-12-10"}, "liquidations": {"2026-12-15"}}
    shards = [{"famille": f, "shard": f"{f}/a.jsonl.gz", "jours": [j for j in tous if j not in trous.get(b, set())]}
              for b, f in FAMILLES_DU_COFFRE.items()]
    _ecrire(tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json", {"shards": shards})
    r = CL.mesurer(tmp_path, debut="2026-11-01", aujourdhui="2026-12-19")
    pleins = r["labo"]["toutes_familles"]
    assert pleins["familles"] == list(CL.BESOINS)
    assert pleins["jours_pleins"] == 48 - 3
    assert pleins["plus_longue_suite"] == {"debut": "2026-11-01", "fin": "2026-12-08", "jours": 38}
    assert pleins["derniere_suite"] == {"debut": "2026-12-16", "fin": "2026-12-18", "jours": 3}
    assert pleins["objectif_jours"] == 30 and pleins["objectif_atteint"] is True
    assert pleins["manque_sur_les_derniers_jours"] == {"positions": [["2026-12-09", "2026-12-10"]],
                                                       "liquidations": [["2026-12-15", "2026-12-15"]]}


def test_sans_30_jours_pleins_l_objectif_n_est_pas_atteint_et_c_est_affiche(tmp_path, capsys):
    tous = _jours("2026-12-01", 18)
    shards = [{"famille": f, "shard": f"{f}/a.jsonl.gz", "jours": tous} for f in FAMILLES_DU_COFFRE.values()]
    _ecrire(tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json", {"shards": shards})
    assert CL.main(["--racine", str(tmp_path), "--debut", "2026-11-19", "--aujourdhui", "2026-12-19"]) == 0
    sortie = capsys.readouterr().out
    assert "Jours pleins (les 8 familles) : 18/30" in sortie
    assert "objectif 30 jours : PAS ENCORE" in sortie
    assert "du 01/12/2026 au 18/12/2026 (18 jours)" in sortie
