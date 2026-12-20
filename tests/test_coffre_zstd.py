"""Étape zstd du Certificateur (4/12/2026, n° 270).

DEMANDE DE FLORENT, le 4/12/2026 : « pour le ztd ou un truc comme ça pour la compression je suis ok », puis
« met le dans le certificateur ».
L'étape convertit les fragments gzip du coffre en zstd, SANS PERTE, sous le verrou du Certificateur, sur le modèle du
dédoublonnage du 24/11 : l'entrée d'origine passe dans ``shards_remplaces`` avec son remplaçant, le gzip n'est retiré
qu'après relecture identique du contenu ET inscription dans l'index. Elle REFUSE tant qu'un lecteur du coffre ouvre
encore les fichiers en gzip ou les cherche par « .gz » : une conversion le ferait planter, ou pire, lui ferait manquer
des fichiers sans rien dire.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import time
from pathlib import Path

from hl_observer.datasets import coffre_zstd as Z
from hl_observer.datasets import flux_compresse as F

VIEUX = time.time() - 10 * 86_400


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _coffre(root: Path, contenus: dict[str, bytes], *, en_cours: tuple[str, ...] = (), recents: tuple[str, ...] = ()) -> Path:
    entrees = []
    for nom, contenu in contenus.items():
        rel = f"runtime/coffre_certifie/local/shards/bbo/{nom}"
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(gzip.compress(contenu, mtime=0))
        if nom not in recents:
            os.utime(p, (VIEUX, VIEUX))
        entrees.append({"batch_id": nom.split("__")[0], "famille": "bbo", "shard": rel, "sha256": _sha(p),
                        "octets": p.stat().st_size, "deposes": contenu.count(b"\n"), "tier": "LOCAL"})
    coffre = root / "runtime" / "coffre_certifie"
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"schema": "hypersmart.coffre_certifie.local_index.v1",
                                                       "tier": "LOCAL", "lots": [], "shards": entrees,
                                                       "shards_remplaces": []}, indent=2), encoding="utf-8")
    manifestes = coffre / "local" / "manifests"
    manifestes.mkdir(parents=True, exist_ok=True)
    for batch in en_cours:
        (manifestes / f"{batch}.json").write_text(json.dumps({"batch_id": batch, "en_cours": True, "fichiers": []}),
                                                  encoding="utf-8")
    return root


def _index(root: Path) -> dict:
    return json.loads((root / Z.INDEX).read_text(encoding="utf-8"))


def _code(root: Path, rel: str, texte: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(texte, encoding="utf-8")


LECTEUR_PAS_PRET = '''import gzip
from pathlib import Path
COFFRE = Path("runtime/coffre_certifie")
def lire(p):
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return list(f)
def trouver(d):
    return sorted(Path(d).glob("*.jsonl.gz"))
def est_gz(p):
    return p.suffix == ".gz"
def ecrire(p, lignes):
    with gzip.open(p, "wt", encoding="utf-8") as f:
        f.writelines(lignes)
ouvrir = gzip.open if True else open
RAPPORT = "rapport.json.gz"  # zstd-ok: nom d'un rapport ecrit par ce module, jamais un fragment du coffre
'''


# ---------------------------------------------------------------------------------------------- lecteurs du coffre
def test_le_controle_des_lecteurs_signale_chaque_lecture_gzip_et_chaque_motif_gz(tmp_path: Path) -> None:
    _code(tmp_path, "src/hl_observer/lecteur.py", LECTEUR_PAS_PRET)
    trouves = Z.lecteurs_pas_prets(tmp_path)
    assert {(t["fichier"], t["ligne"], t["motif"]) for t in trouves} == {
        ("src/hl_observer/lecteur.py", 5, "gzip_lecture"),
        ("src/hl_observer/lecteur.py", 8, "motif_gz"),
        ("src/hl_observer/lecteur.py", 10, "motif_gz"),
        ("src/hl_observer/lecteur.py", 14, "gzip_open_reference"),
    }, "l'ecriture gzip (ligne 12) et la ligne justifiee « zstd-ok: » ne sont pas des lecteurs"


def test_un_module_qui_importe_un_lecteur_du_coffre_est_controle_et_un_module_sans_lien_ne_l_est_pas(tmp_path: Path) -> None:
    _code(tmp_path, "src/hl_observer/porte.py", 'COFFRE = "runtime/coffre_certifie"\n')
    _code(tmp_path, "tools/client.py", "import gzip\nfrom hl_observer.porte import COFFRE\n"
                                        "def lire(p):\n    return gzip.open(p).read()\n")
    _code(tmp_path, "tools/sans_lien.py", "import gzip\ndef lire(p):\n    return gzip.open(p).read()\n")
    assert [(t["fichier"], t["motif"]) for t in Z.lecteurs_pas_prets(tmp_path)] == [("tools/client.py", "gzip_lecture")]


def test_un_lecteur_qui_passe_par_la_porte_commune_est_pret(tmp_path: Path) -> None:
    _code(tmp_path, "tools/pret.py", "from hl_observer.datasets.flux_compresse import ouvrir_lecture, lister_rubans\n"
                                      "COFFRE = 'runtime/coffre_certifie'\n"
                                      "def lire(d):\n    return [ouvrir_lecture(p, 'rt').read() for p in lister_rubans(d)]\n")
    assert Z.lecteurs_pas_prets(tmp_path) == []


def test_un_mode_gzip_qu_on_ne_peut_pas_lire_est_signale(tmp_path: Path) -> None:
    _code(tmp_path, "tools/x.py", "import gzip\nCOFFRE = 'runtime/coffre_certifie'\n"
                                   "def lire(p, mode):\n    return gzip.open(p, mode)\n")
    assert [t["motif"] for t in Z.lecteurs_pas_prets(tmp_path)] == ["gzip_mode_inconnu"]


# ---------------------------------------------------------------------------------------------- conversion
def test_la_conversion_refuse_tant_qu_un_lecteur_n_est_pas_pret_et_ne_touche_a_rien(tmp_path: Path) -> None:
    _coffre(tmp_path, {"20261110T000000Z_aa__bbo.jsonl.gz": b'{"a":1}\n'})
    _code(tmp_path, "src/hl_observer/lecteur.py", LECTEUR_PAS_PRET)
    avant = (tmp_path / Z.INDEX).read_bytes()
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert bilan["statut"] == "REFUS_LECTEURS" and bilan["lecteurs_pas_prets"] == 4 and bilan["convertis"] == 0
    assert (tmp_path / Z.INDEX).read_bytes() == avant
    assert not list(tmp_path.rglob("*.zst"))


def test_la_conversion_remplace_dans_l_index_garde_la_trace_et_retire_le_gzip_apres_relecture(tmp_path: Path) -> None:
    contenus = {"20261110T000000Z_aa__bbo.jsonl.gz": b'{"a":1}\n{"a":2}\n',
                "20261111T000000Z_bb__bbo.jsonl.gz": "{\"é\":3}\r\n".encode()}
    _coffre(tmp_path, contenus)
    anciens = {e["shard"]: dict(e) for e in _index(tmp_path)["shards"]}
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert bilan["statut"] == "TERMINE" and bilan["convertis"] == 2
    index = _index(tmp_path)
    for entree in index["shards"]:
        nouveau = tmp_path / entree["shard"]
        assert entree["shard"].endswith(".jsonl.zst") and F.format_de(nouveau) == "zstd"
        assert entree["sha256"] == _sha(nouveau) and entree["octets"] == nouveau.stat().st_size
        ancien = anciens[entree["compression"]["depuis"]]
        assert entree["compression"]["sha256_depuis"] == ancien["sha256"]
        with F.ouvrir_lecture(nouveau, "rb") as flux:
            assert flux.read() == contenus[Path(ancien["shard"]).name]
        assert entree["compression"]["sha256_contenu"] == hashlib.sha256(contenus[Path(ancien["shard"]).name]).hexdigest()
        assert entree["deposes"] == ancien["deposes"] and entree["batch_id"] == ancien["batch_id"]
        assert not (tmp_path / ancien["shard"]).exists(), "le gzip est retire apres inscription"
    remplaces = index["shards_remplaces"]
    assert sorted(r["shard"] for r in remplaces) == sorted(anciens)
    assert all(r["motif_code"] == "conversion_zstd" and r["remplace_par"].endswith(".jsonl.zst") for r in remplaces)
    journal = [json.loads(ligne) for ligne in (tmp_path / Z.JOURNAL).read_text(encoding="utf-8").splitlines()]
    assert len(journal) == 2 and all(j["sha256_contenu"] for j in journal)


def test_jamais_un_fragment_de_passage_inacheve_trop_recent_different_de_son_index_ou_de_doublons_connus(tmp_path: Path) -> None:
    noms = ["20261110T000000Z_aa__bbo.jsonl.gz", "20261111T000000Z_bb__bbo.jsonl.gz",
            "20261112T000000Z_cc__bbo.jsonl.gz", "20261113T000000Z_dd__bbo.jsonl.gz", "20261114T000000Z_ee__bbo.jsonl.gz"]
    _coffre(tmp_path, {n: b'{"x":1}\n' for n in noms}, en_cours=("20261110T000000Z_aa",),
            recents=("20261111T000000Z_bb__bbo.jsonl.gz",))
    abime = tmp_path / "runtime/coffre_certifie/local/shards/bbo" / noms[2]
    abime.write_bytes(gzip.compress(b'{"x":2}\n'))
    os.utime(abime, (VIEUX, VIEUX))
    (tmp_path / "runtime/coffre_certifie/DOUBLONS_CONNUS.json").write_text(
        json.dumps({"shards": [f"runtime/coffre_certifie/local/shards/bbo/{noms[3]}"]}), encoding="utf-8")
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert bilan["convertis"] == 1
    assert bilan["ecartes"] == {"passage_inacheve": 1, "trop_recent": 1, "different_de_l_index": 1, "doublons_connus": 1}
    restes = sorted(Path(e["shard"]).name for e in _index(tmp_path)["shards"] if e["shard"].endswith(".gz"))
    assert restes == sorted(noms[:4])


def test_le_verrou_du_certificateur_tenu_ailleurs_fait_tout_refuser(tmp_path: Path) -> None:
    _coffre(tmp_path, {"20261110T000000Z_aa__bbo.jsonl.gz": b'{"a":1}\n'})
    verrou = tmp_path / Z.VERROU
    verrou.parent.mkdir(parents=True, exist_ok=True)
    verrou.write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}), encoding="utf-8")
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert bilan["statut"] == "VERROU_PRIS" and bilan["convertis"] == 0
    assert not list(tmp_path.rglob("*.zst"))
    assert verrou.exists(), "le verrou d'un autre n'est jamais rendu a sa place"


def test_le_verrou_pris_par_l_etape_est_rendu_a_la_fin(tmp_path: Path) -> None:
    _coffre(tmp_path, {"20261110T000000Z_aa__bbo.jsonl.gz": b'{"a":1}\n'})
    Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert not (tmp_path / Z.VERROU).exists()


def test_le_budget_de_temps_arrete_proprement_entre_deux_fragments(tmp_path: Path) -> None:
    _coffre(tmp_path, {f"2026111{i}T000000Z_a{i}__bbo.jsonl.gz": b'{"a":1}\n' for i in range(3)})
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=0, niveau=3)
    assert bilan["statut"] == "BUDGET_ATTEINT" and bilan["convertis"] == 0 and bilan["restants"] == 3


def test_reprise_apres_un_arret_entre_la_conversion_et_l_index(tmp_path: Path) -> None:
    _coffre(tmp_path, {"20261110T000000Z_aa__bbo.jsonl.gz": b'{"a":1}\n'})
    gz = tmp_path / _index(tmp_path)["shards"][0]["shard"]
    F.convertir_en_zstd(gz, gz.with_name(F.nom_sans_compression(gz.name) + ".zst"), niveau=3)   # arret juste apres
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert bilan["convertis"] == 1 and bilan["repris"]["zstd_deja_ecrit_adopte"] == 1
    assert _index(tmp_path)["shards"][0]["shard"].endswith(".zst") and not gz.exists()


def test_un_zstd_deja_la_mais_different_n_est_ni_adopte_ni_efface(tmp_path: Path) -> None:
    _coffre(tmp_path, {"20261110T000000Z_aa__bbo.jsonl.gz": b'{"a":1}\n'})
    gz = tmp_path / _index(tmp_path)["shards"][0]["shard"]
    intrus = gz.with_name(F.nom_sans_compression(gz.name) + ".zst")
    source_intrus = tmp_path / "intrus.jsonl"
    source_intrus.write_bytes(b'{"a":999}\n')
    F.convertir_en_zstd(source_intrus, intrus, niveau=3)
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert bilan["convertis"] == 0 and bilan["ecartes"] == {"zstd_present_different": 1}
    assert gz.exists() and intrus.exists() and _index(tmp_path)["shards"][0]["shard"].endswith(".gz")


def test_reprise_apres_un_arret_entre_l_index_et_le_retrait_du_gzip(tmp_path: Path, monkeypatch) -> None:
    _coffre(tmp_path, {"20261110T000000Z_aa__bbo.jsonl.gz": b'{"a":1}\n'})
    gz = tmp_path / _index(tmp_path)["shards"][0]["shard"]
    monkeypatch.setattr(Z, "_retirer_l_original", lambda *a, **k: False)     # arret juste avant le retrait
    Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert gz.exists() and _index(tmp_path)["shards"][0]["shard"].endswith(".zst")
    monkeypatch.undo()
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert bilan["repris"]["gzip_retire_apres_inscription"] == 1 and not gz.exists()


def test_un_gzip_remplace_n_est_retire_que_si_son_remplacant_est_intact(tmp_path: Path, monkeypatch) -> None:
    _coffre(tmp_path, {"20261110T000000Z_aa__bbo.jsonl.gz": b'{"a":1}\n'})
    gz = tmp_path / _index(tmp_path)["shards"][0]["shard"]
    monkeypatch.setattr(Z, "_retirer_l_original", lambda *a, **k: False)
    Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    monkeypatch.undo()
    zst = tmp_path / _index(tmp_path)["shards"][0]["shard"]
    zst.write_bytes(b"abime")
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert gz.exists(), "le remplacant abime : le gzip d'origine reste, seule copie intacte"
    assert bilan["repris"]["remplacant_abime_gzip_garde"] == 1


# ---------------------------------------------------------------------------------------------- lanceur
def test_le_certificateur_lance_l_etape_zstd_apres_le_scellement_et_avant_le_catalogue() -> None:
    texte = (Path(__file__).resolve().parents[1] / "Certificateur Coffre Fort.cmd").read_text(encoding="utf-8", errors="replace")
    assert "tools\\coffre_zstd.py" in texte
    assert texte.index("sceller_coffre_local.py") < texte.index("tools\\coffre_zstd.py") < texte.index("catalogue_labo.py")


def test_l_index_reecrit_garde_toutes_ses_autres_cles_et_son_format(tmp_path: Path) -> None:
    _coffre(tmp_path, {"20261110T000000Z_aa__bbo.jsonl.gz": b'{"a":1}\n'})
    index = _index(tmp_path)
    index["lots"] = [{"batch_id": "x", "note": "é"}]
    index["historique_dedoublonnage"] = [{"lot": "y"}]
    (tmp_path / Z.INDEX).write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    apres = _index(tmp_path)
    assert apres["lots"] == index["lots"] and apres["historique_dedoublonnage"] == index["historique_dedoublonnage"]
    assert apres["schema"] == index["schema"] and apres["tier"] == "LOCAL"
    assert (tmp_path / Z.INDEX).read_text(encoding="utf-8").startswith('{\n  "schema"'), "même format que le scellement"
    assert not list((tmp_path / "runtime/coffre_certifie").glob("*.partial"))


def test_une_conversion_qui_echoue_ecarte_ce_fragment_seul_et_l_etape_continue(tmp_path: Path, monkeypatch) -> None:
    noms = ["20261110T000000Z_aa__bbo.jsonl.gz", "20261111T000000Z_bb__bbo.jsonl.gz"]
    _coffre(tmp_path, {n: b'{"a":1}\n' for n in noms})
    vrai = F.convertir_en_zstd

    def capricieux(source, destination, **reglages):
        if Path(source).name == noms[0]:
            raise F.ConversionNonIdentique("simulé : le fichier a changé pendant la conversion")
        return vrai(source, destination, **reglages)

    monkeypatch.setattr(Z.F, "convertir_en_zstd", capricieux)
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=60, niveau=3)
    assert bilan["statut"] == "TERMINE" and bilan["convertis"] == 1 and bilan["ecartes"] == {"conversion_echouee": 1}
    assert (tmp_path / "runtime/coffre_certifie/local/shards/bbo" / noms[0]).exists()
    assert not (tmp_path / Z.VERROU).exists()


def test_un_gzip_qui_a_change_depuis_l_index_n_est_jamais_retire(tmp_path: Path) -> None:
    chemin = tmp_path / "x.jsonl.gz"
    chemin.write_bytes(gzip.compress(b'{"a":1}\n'))
    sha = _sha(chemin)
    chemin.write_bytes(gzip.compress(b'{"a":2}\n'))
    assert Z._retirer_l_original(chemin, sha) is False and chemin.exists()
    chemin.write_bytes(gzip.compress(b'{"a":1}\n', mtime=0))
    assert Z._retirer_l_original(chemin, _sha(chemin)) is True and not chemin.exists()


def test_le_vrai_depot_n_a_aucun_lecteur_pas_pret():
    # 13/12/2026 : la conversion du coffre était bloquée depuis le 9/12 (REFUS_LECTEURS) sans qu'aucun test ne le dise ;
    # 100,6 Go de fragments restaient en gzip. Toute ligne nouvelle qui lit en gzip ou cherche « .gz » dans un module du
    # coffre doit passer par la porte commune, ou être justifiée « zstd-ok: » sur sa ligne.
    racine = Path(__file__).resolve().parents[1]
    assert [(t["fichier"], t["ligne"], t["motif"]) for t in Z.lecteurs_pas_prets(racine)] == []


def test_un_lecteur_qui_renomme_gzip_a_l_import_est_signale(tmp_path: Path) -> None:
    # 15/12/2026 : ``copy_vault_tier_local`` lisait le coffre par ``import gzip as _gzip`` puis ``_gzip.open`` ; le
    # contrôle ne reconnaissait que le nom « gzip ». Les 18 342 fragments zstd du coffre y étaient tous rejetés.
    _code(tmp_path, "src/hl_observer/alias.py", "COFFRE = 'runtime/coffre_certifie'\n"
                                                 "def lire(p):\n    import gzip as _gzip\n\n"
                                                 "    with _gzip.open(p, 'rt', encoding='utf-8') as f:\n        return list(f)\n"
                                                 "ouvrir = _gzip.GzipFile\n")
    assert [(t["ligne"], t["motif"]) for t in Z.lecteurs_pas_prets(tmp_path)] == [
        (5, "gzip_lecture"), (7, "gzip_open_reference")]
