"""Preuve de scellement par identité (23/11/2026) : 100 % de couverture sans un seul doublon.

Verrouille :
- un fichier « à prouver » dont toutes les lignes sont au coffre devient SCELLE sans rien verser ;
- un fichier dont certaines lignes manquent : seules les absentes entrent, UNE fois, puis le fichier est SCELLE ;
- une preuve ne vaut que pour le contenu prouvé : un fichier modifié redevient « à prouver ».
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import prouver_scellement as P  # noqa: E402
from hl_observer.datasets import recensement_donnees as R  # noqa: E402

NOW = 1_795_000_000_000


def _ligne(i: int) -> dict:
    return {"coin": "ETH", "ts_ms": NOW - 100_000 + i, "mark": 2000.0 + i}


def _session(root: Path, lignes: list[dict]) -> Path:
    p = root / "runtime/archive/session_20261109_100000/asset_ctx_tape.jsonl"       # avant la règle : à prouver
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    return p


def _coffre(root: Path, lignes: list[dict]) -> None:
    rel = "runtime/coffre_certifie/local/shards/asset_ctx/lot__asset_ctx_tape.jsonl.gz"
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as g:
        g.writelines(json.dumps({**x, "tier": "LOCAL"}) + "\n" for x in lignes)
    (root / P.INDEX).write_text(json.dumps({"shards": [{
        "famille": "asset_ctx", "shard": rel, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        "deposes": len(lignes), "ts_min_ms": NOW - 200_000, "ts_max_ms": NOW, "coins": ["ETH"]}]}), encoding="utf-8")
    etat = root / R.ETAT_COFFRE
    etat.write_text(json.dumps({"runtime\\data\\asset_ctx_tape.jsonl": {
        "taille": 1, "prefixe_octets": 1, "prefixe_sha256": "x"}}), encoding="utf-8")


def _deposes(root: Path) -> list[dict]:
    out = []
    for s in json.loads((root / P.INDEX).read_text(encoding="utf-8"))["shards"]:
        with gzip.open(root / s["shard"], "rt", encoding="utf-8") as g:
            out += [json.loads(x) for x in g]
    return out


def _certificateur(root: Path) -> None:
    """Ce que fait l'ÉTAPE de scellement du Certificateur pour les lignes absentes versées (5/12/2026, Florent : « tout
    doit passer par certificateur » : la preuve ne scelle plus elle-même)."""
    import subprocess

    noms = sorted(x.name for x in (root / P.HISTOIRE).glob("*.jsonl.gz"))
    if noms:
        cmd = [sys.executable, str(RACINE / "tools" / "sceller_coffre_local.py"), "--root", str(root)]
        for n in noms:
            cmd += ["--nom", n]
        assert subprocess.run(cmd, stdin=subprocess.DEVNULL, check=False).returncode == 0


def test_un_fichier_entierement_au_coffre_est_prouve_sans_rien_verser(tmp_path):
    lignes = [_ligne(i) for i in range(30)]
    _session(tmp_path, lignes)
    _coffre(tmp_path, lignes)
    assert R.recenser(tmp_path)["totaux"].get("A_PROUVER", {}).get("fichiers") == 1
    assert P.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert not list((tmp_path / P.HISTOIRE).glob("*.jsonl.gz"))
    r = R.recenser(tmp_path)
    assert "A_PROUVER" not in r["totaux"] and r["cent_pour_cent_parcours"]
    assert not r["cent_pour_cent"]  # le magasin coffre local exige une preuve distincte
    assert len(_deposes(tmp_path)) == 30


def test_seules_les_lignes_absentes_entrent_une_fois_puis_le_fichier_est_scelle(tmp_path):
    lignes = [_ligne(i) for i in range(30)]
    _session(tmp_path, lignes)
    _coffre(tmp_path, lignes[:20])                                          # 10 lignes jamais scellées
    assert P.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert len(_deposes(tmp_path)) == 20                                    # la preuve prépare, elle ne scelle pas
    _certificateur(tmp_path)
    deposes = _deposes(tmp_path)
    assert sorted(x["ts_ms"] for x in deposes) == sorted(x["ts_ms"] for x in lignes)   # 30, aucune en double
    assert sum(1 for x in deposes if x.get("prouve_absent_du_coffre")) == 10
    assert R.recenser(tmp_path)["cent_pour_cent_parcours"]
    assert P.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0          # rien de plus au 2e passage
    _certificateur(tmp_path)
    assert len(_deposes(tmp_path)) == 30


def test_la_preuve_ne_scelle_jamais_elle_meme(tmp_path, monkeypatch):
    """5/12/2026, Florent : « tout doit passer par certificateur »."""
    import subprocess

    lignes = [_ligne(i) for i in range(30)]
    _session(tmp_path, lignes)
    _coffre(tmp_path, lignes[:20])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("la preuve a lancé un scellement"))
    assert P.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert len(list((tmp_path / P.HISTOIRE).glob("*.jsonl.gz"))) == 1 and len(_deposes(tmp_path)) == 20


def test_une_preuve_ne_vaut_que_pour_le_contenu_prouve(tmp_path):
    lignes = [_ligne(i) for i in range(30)]
    session = _session(tmp_path, lignes)
    _coffre(tmp_path, lignes)
    assert P.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    with session.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_ligne(99)) + "\n")
    st = session.stat()
    os.utime(session, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))
    r = R.recenser(tmp_path)
    assert r["totaux"].get("A_PROUVER", {}).get("fichiers") == 1
    assert r["listes"]["A_PROUVER"][0]["detail"].startswith("preuve périmée")


def test_un_fichier_modifie_pendant_la_preuve_est_refuse(tmp_path, monkeypatch):
    lignes = [_ligne(i) for i in range(30)]
    session = _session(tmp_path, lignes)
    _coffre(tmp_path, lignes)
    coffre = P.Coffre(tmp_path)
    vrai_shards = coffre.shards

    def shards_apres_modification(famille, tmin, tmax):
        with session.open("a", encoding="utf-8") as f:
            f.write(json.dumps(_ligne(99)) + "\n")
        return vrai_shards(famille, tmin, tmax)

    monkeypatch.setattr(coffre, "shards", shards_apres_modification)
    with pytest.raises(OSError, match="SOURCE_CHANGED_DURING_PROOF"):
        P.prouver_un(
            tmp_path, session.relative_to(tmp_path).as_posix(),
            "asset_ctx", coffre, NOW, None,
        )


def test_une_preuve_interrompue_retire_son_ruban_temporaire(tmp_path, monkeypatch):
    lignes = [_ligne(i) for i in range(30)]
    session = _session(tmp_path, lignes)
    _coffre(tmp_path, lignes)
    vrai_shards = P.Coffre.shards

    def shards_apres_modification(self, famille, tmin, tmax):
        with session.open("a", encoding="utf-8") as f:
            f.write(json.dumps(_ligne(99)) + "\n")
        return vrai_shards(self, famille, tmin, tmax)

    monkeypatch.setattr(P.Coffre, "shards", shards_apres_modification)
    # 9/12/2026 : l'étape n'est plus arrêtée net par UN fichier (elle perdait tout le reste) : elle rend 1 et garde
    # l'erreur ; ce fichier-là n'est pas noté prouvé et son ruban temporaire est retiré, comme avant.
    assert P.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 1
    assert "SOURCE_CHANGED_DURING_PROOF" in (tmp_path / P.JOURNAL_ERREURS).read_text(encoding="utf-8")
    assert not list((tmp_path / P.HISTOIRE).glob("*.part"))
    assert not (tmp_path / P.PREUVES).exists()


def test_la_preuve_ne_reaudite_pas_les_magasins_et_prouve_la_meme_chose(tmp_path, monkeypatch):
    """6/12/2026 (« certification aussi » ultra rapide) : l'étape des preuves ne lit que la liste « À PROUVER » du
    recensement (le parcours des fichiers) ; l'audit des magasins (24 à 27 min mesurées) n'y servait à rien. Sans lui :
    la même preuve, les mêmes lignes au coffre."""
    lignes = [_ligne(i) for i in range(30)]
    _session(tmp_path, lignes)
    _coffre(tmp_path, lignes)
    vrai = R.recenser
    appels: list[dict] = []
    monkeypatch.setattr(R, "recenser", lambda root, **k: (appels.append(k), vrai(root, **k))[1])
    assert P.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert appels and all(k.get("audit_des_magasins") is False for k in appels)
    monkeypatch.setattr(R, "recenser", vrai)
    assert "A_PROUVER" not in R.recenser(tmp_path)["totaux"] and len(_deposes(tmp_path)) == 30


def _deux_sessions(tmp_path: Path) -> tuple[str, str]:
    lignes = [_ligne(i) for i in range(30)]
    a = _session(tmp_path, lignes)
    b = tmp_path / "runtime/archive/session_20261109_110000/asset_ctx_tape.jsonl"
    b.parent.mkdir(parents=True, exist_ok=True)
    b.write_text(a.read_text(encoding="utf-8"), encoding="utf-8")
    _coffre(tmp_path, lignes)
    return a.relative_to(tmp_path).as_posix(), b.relative_to(tmp_path).as_posix()


def test_un_fichier_en_echec_ne_fait_pas_perdre_les_autres_et_son_erreur_est_gardee(tmp_path, monkeypatch):
    """9/12/2026 : le 8/12, l'étape des preuves a planté après 45 min (code 1). Son erreur n'était écrite qu'à
    l'écran (perdue avec la fenêtre) et rien de ce qui était déjà prouvé n'a été gardé. Désormais : le fichier en
    échec reste « à prouver » (réessayé au passage suivant), les autres sont prouvés et notés, l'erreur est gardée
    dans un journal, et l'étape rend 1 pour que l'échec reste visible."""
    rel_a, rel_b = _deux_sessions(tmp_path)
    assert R.recenser(tmp_path)["totaux"]["A_PROUVER"]["fichiers"] == 2
    vrai = P.prouver_un

    def un_seul_plante(root, rel, *args):
        if rel == rel_a:
            raise MemoryError("plus de mémoire")
        return vrai(root, rel, *args)

    monkeypatch.setattr(P, "prouver_un", un_seul_plante)
    assert P.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 1
    preuves = json.loads((tmp_path / P.PREUVES).read_text(encoding="utf-8"))
    assert list(preuves) == [rel_b]
    journal = (tmp_path / P.JOURNAL_ERREURS).read_text(encoding="utf-8")
    assert rel_a in journal and "MemoryError" in journal and "plus de mémoire" in journal
    assert not list((tmp_path / P.HISTOIRE).glob("*.part"))
    assert R.recenser(tmp_path)["totaux"]["A_PROUVER"]["fichiers"] == 1


def test_un_plantage_hors_des_fichiers_laisse_son_erreur_dans_le_journal(tmp_path, monkeypatch):
    """9/12/2026 : même une erreur avant le premier fichier (recensement) doit laisser sa trace écrite."""
    _deux_sessions(tmp_path)

    def recensement_casse(root, **k):
        raise RuntimeError("recensement cassé")

    monkeypatch.setattr(R, "recenser", recensement_casse)
    with pytest.raises(RuntimeError, match="recensement cassé"):
        P.lancer(["--racine", str(tmp_path), "--now-ms", str(NOW)])
    journal = (tmp_path / P.JOURNAL_ERREURS).read_text(encoding="utf-8")
    assert "RuntimeError" in journal and "recensement cassé" in journal


def test_lecture_partielle_du_shard_ne_remplit_pas_le_cache_et_est_reessayable(tmp_path, monkeypatch):
    from contextlib import contextmanager

    lignes = [_ligne(i) for i in range(3)]
    _session(tmp_path, lignes)
    _coffre(tmp_path, lignes)
    coffre = P.Coffre(tmp_path)
    shard = coffre.index["shards"][0]
    original = P.ouvrir_lecture

    @contextmanager
    def lecture_interrompue(*_args, **_kwargs):
        def partial_lines():
            yield json.dumps(lignes[0]) + "\n"
            raise OSError("read interrupted")
        yield partial_lines()

    monkeypatch.setattr(P, "ouvrir_lecture", lecture_interrompue)
    with pytest.raises(OSError, match="read interrupted"):
        coffre.empreintes(shard, "asset_ctx")
    assert shard["shard"] not in coffre._cache

    monkeypatch.setattr(P, "ouvrir_lecture", original)
    assert len(coffre.empreintes(shard, "asset_ctx")) == len(lignes)
    assert shard["shard"] in coffre._cache
