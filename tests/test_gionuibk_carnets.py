"""Carnets L2 officiels du 28/07 au 28/09/2025 (copie Hugging Face gionuibk du S3 hyperliquid-archive) : la seule
source gratuite de ces jours (accord de Florent le 13/12/2026 : « il faut tout avoir, il faut les compresser en
amont »). Un faux Hugging Face en mémoire : aucun réseau."""
from __future__ import annotations

import hashlib
import io
import json
import random
import sys
from pathlib import Path

import lz4.frame
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from compression import zstd

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import gionuibk_carnets as G  # noqa: E402
import telecharger_donnees as TD  # noqa: E402


def _json(cle: str) -> bytes:
    """Un objet l2Book comme au S3 : une photo par ligne ; un bourrage aléatoire rend le blob incompressible, pour
    distinguer à coup sûr « lire les clés » de « télécharger les blobs »."""
    jour, heure, _, coin = G.decouper_cle(cle)
    lignes = [json.dumps({"time": f"{jour}T{heure:02d}:00:0{i}.1", "ver_num": 1, "raw": {"channel": "l2Book", "data": {
        "coin": coin, "time": 1_700_000_000_000 + i, "levels": [[{"px": "1.0", "sz": "2.0", "n": 1}], []]}}},
        separators=(",", ":")) for i in range(3)]
    return ("\n".join(lignes) + "\n").encode() + random.Random(cle).randbytes(300_000).hex().encode()


def _source(cles: list[str], *, abimee: str | None = None) -> bytes:
    blobs = [b"pas du lz4" if c == abimee else lz4.frame.compress(_json(c)) for c in cles]
    buf = io.BytesIO()
    pq.write_table(pa.table({"key": cles, "blob": pa.array(blobs, pa.binary())}), buf, compression="snappy")
    return buf.getvalue()


class FauxHF:
    def __init__(self, fichiers: dict[str, bytes], *, faux_sha: set[str] = frozenset()):
        self.fichiers, self.faux_sha = fichiers, set(faux_sha)
        self.lus: dict[str, int] = {}
        self.telecharges: list[str] = []

    def lister(self) -> list[dict]:
        return [{"path": p, "size": len(b), "lfs": {"oid": hashlib.sha256(b).hexdigest()}}
                for p, b in sorted(self.fichiers.items())]

    def ouvrir(self, chemin: str, taille: int):
        octets = self.fichiers[chemin]

        def lire(debut: int, fin: int) -> bytes:
            self.lus[chemin] = self.lus.get(chemin, 0) + fin - debut + 1
            return octets[debut:fin + 1]
        return lire

    def telecharger(self, chemin: str, cible: Path) -> tuple[str, int]:
        self.telecharges.append(chemin)
        octets = self.fichiers[chemin]
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_bytes(octets)
        sha = hashlib.sha256(octets).hexdigest()
        return ("0" * 64 if chemin in self.faux_sha else sha), len(octets)


def _k(jour: str, heure: int, coin: str) -> str:
    return f"market_data/{jour.replace('-', '')}/{heure}/l2Book/{coin}.lz4"


A = [_k("2025-07-20", 3, "BTC"), _k("2025-07-21", 4, "ETH")]                        # tout avant la fenêtre
B = [_k("2025-07-27", 23, "BTC"), _k("2025-07-28", 0, "BTC"), _k("2025-08-10", 5, "HYPE"), _k("2025-10-01", 1, "SOL")]
C = [_k("2025-08-10", 6, "HYPE"), _k("2025-09-28", 23, "ETH")]


def _executer(root: Path, hf: FauxHF, **kw):
    return G.executer(root, lister=hf.lister, ouvrir=hf.ouvrir, telecharger=hf.telecharger,
                      disque_libre=kw.pop("disque_libre", lambda: 500.0), **kw)


def test_cle_decoupee_et_fenetre():
    assert G.decouper_cle("market_data/20250814/11/l2Book/ME.lz4") == ("2025-08-14", 11, "l2Book", "ME")
    assert G.decouper_cle("market_data/20250814/11/l2Book/xyz:NVDA.lz4") == ("2025-08-14", 11, "l2Book", "xyz:NVDA")
    assert G.decouper_cle("autre/chose.lz4") is None
    assert [c for c in B if G.dans_fenetre(c, "2025-07-28", "2025-09-28")] == B[1:3]


def test_index_lit_seulement_pieds_et_cles_jamais_les_blobs(tmp_path):
    hf = FauxHF({"data/market_data/a.parquet": _source(A), "data/market_data/b.parquet": _source(B),
                 "data/market_data/c.parquet": _source(C)})
    index = G.indexer(tmp_path, lister=hf.lister, ouvrir=hf.ouvrir, debut="2025-07-28", fin="2025-09-28")
    assert index["fichiers"]["data/market_data/a.parquet"]["cles"] == []          # hors fenêtre d'après le pied seul
    assert index["fichiers"]["data/market_data/b.parquet"]["cles"] == B[1:3]
    assert index["fichiers"]["data/market_data/c.parquet"]["cles"] == C
    for chemin, octets in hf.fichiers.items():
        assert hf.lus[chemin] < len(octets) * 0.2, chemin                          # aucun blob téléchargé
    assert hf.telecharges == []
    # relancé : rien n'est relu (index gardé avec l'empreinte de chaque fichier)
    hf.lus.clear()
    G.indexer(tmp_path, lister=hf.lister, ouvrir=hf.ouvrir, debut="2025-07-28", fin="2025-09-28")
    assert hf.lus == {}


def test_extraction_garde_exactement_la_fenetre_relue_identique_et_retire_la_source(tmp_path):
    hf = FauxHF({"data/market_data/a.parquet": _source(A), "data/market_data/b.parquet": _source(B),
                 "data/market_data/c.parquet": _source(C)})
    r = _executer(tmp_path, hf, debut="2025-07-28", fin="2025-09-28")
    assert sorted(hf.telecharges) == ["data/market_data/b.parquet", "data/market_data/c.parquet"]   # jamais « a »
    assert r["objets_extraits"] == 4 and r["fichiers_extraits"] == 2 and r["refuses"] == 0
    man = TD.manifeste(tmp_path, G.SOURCE)["fichiers"]
    assert sorted(man) == ["extraits/b.parquet", "extraits/c.parquet"]
    m = man["extraits/b.parquet"]
    assert m["statut"] == TD.VALIDE and m["jours"] == {"2025-07-28": 1, "2025-08-10": 1}
    assert m["source_sha256"] == hashlib.sha256(hf.fichiers["data/market_data/b.parquet"]).hexdigest()
    assert m["niveau_zstd"] == G.NIVEAU and "Florent" in m["licence"]
    t = pq.read_table(tmp_path / TD.DOSSIER / G.SOURCE / "extraits/b.parquet")
    assert t.column("cle").to_pylist() == B[1:3]                                   # hors fenêtre : jamais gardé
    for cle, blob, sha in zip(t.column("cle").to_pylist(), t.column("json_zstd").to_pylist(),
                              t.column("sha256_json").to_pylist()):
        assert zstd.decompress(blob) == _json(cle) and hashlib.sha256(_json(cle)).hexdigest() == sha
    assert not list((tmp_path / TD.DOSSIER / G.SOURCE).rglob("*.source"))         # sources retirées après relecture
    assert G.jours_complets(tmp_path) == {"2025-07-28", "2025-08-10", "2025-09-28"}


def test_empreinte_lz4_d_origine_gardee_pour_prouver_l_objet_s3(tmp_path):
    hf = FauxHF({"data/market_data/c.parquet": _source(C)})
    _executer(tmp_path, hf, debut="2025-07-28", fin="2025-09-28")
    origine = pq.read_table(io.BytesIO(hf.fichiers["data/market_data/c.parquet"]))
    attendu = {k: hashlib.sha256(b).hexdigest() for k, b in zip(origine.column("key").to_pylist(),
                                                                 origine.column("blob").to_pylist())}
    t = pq.read_table(tmp_path / TD.DOSSIER / G.SOURCE / "extraits/c.parquet")
    assert dict(zip(t.column("cle").to_pylist(), t.column("sha256_lz4").to_pylist())) == attendu


def test_empreinte_publiee_fausse_rien_garde(tmp_path):
    hf = FauxHF({"data/market_data/c.parquet": _source(C)}, faux_sha={"data/market_data/c.parquet"})
    r = _executer(tmp_path, hf, debut="2025-07-28", fin="2025-09-28")
    assert r["refuses"] == 1 and r["objets_extraits"] == 0
    assert TD.manifeste(tmp_path, G.SOURCE)["fichiers"] == {}
    assert not list((tmp_path / TD.DOSSIER / G.SOURCE).rglob("*.parquet"))
    assert G.jours_complets(tmp_path) == set()


def test_objet_illisible_a_la_source_nomme_et_son_jour_reste_incomplet(tmp_path):
    hf = FauxHF({"data/market_data/c.parquet": _source(C, abimee=C[1])})
    r = _executer(tmp_path, hf, debut="2025-07-28", fin="2025-09-28")
    m = TD.manifeste(tmp_path, G.SOURCE)["fichiers"]["extraits/c.parquet"]
    assert r["objets_extraits"] == 1 and m["illisibles"] == [C[1]]
    assert G.jours_complets(tmp_path) == {"2025-08-10"}                            # le 28/09 n'est PAS complet


def test_jour_complet_seulement_quand_tous_ses_fichiers_sont_extraits_et_relance_sans_rien_redemander(tmp_path):
    hf = FauxHF({"data/market_data/b.parquet": _source(B), "data/market_data/c.parquet": _source(C)})
    r = _executer(tmp_path, hf, debut="2025-07-28", fin="2025-09-28", max_fichiers=1)
    assert r["fichiers_extraits"] == 1
    assert "2025-08-10" not in G.jours_complets(tmp_path)                          # un de ses deux objets manque
    _executer(tmp_path, hf, debut="2025-07-28", fin="2025-09-28")
    assert "2025-08-10" in G.jours_complets(tmp_path)
    n = len(hf.telecharges)
    r3 = _executer(tmp_path, hf, debut="2025-07-28", fin="2025-09-28")
    assert len(hf.telecharges) == n and r3["deja_faits"] == 2


def test_disque_trop_plein_arret_propre_avant_tout_telechargement(tmp_path):
    hf = FauxHF({"data/market_data/c.parquet": _source(C)})
    r = _executer(tmp_path, hf, debut="2025-07-28", fin="2025-09-28", disque_libre=lambda: 10.0)
    assert r["arret"].startswith("DISQUE") and hf.telecharges == []
    assert not list((tmp_path / TD.DOSSIER / G.SOURCE).rglob("*.parquet"))


@pytest.mark.parametrize("niveau", [G.NIVEAU])
def test_recompression_plus_petite_que_le_lz4_d_origine(tmp_path, niveau):
    hf = FauxHF({"data/market_data/c.parquet": _source(C)})
    _executer(tmp_path, hf, debut="2025-07-28", fin="2025-09-28")
    m = TD.manifeste(tmp_path, G.SOURCE)["fichiers"]["extraits/c.parquet"]
    assert m["octets_json"] > m["octets_lz4"] > 0 and m["niveau_zstd"] == niveau
