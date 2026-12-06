"""Étape zstd du Certificateur : jusqu'au bout, sur plusieurs cœurs, même résultat (5/12/2026).

Florent, 5/12 : « Je crois qu'il n'a rien compressé (attention pas de perte de données !!) », puis « Fais tout ».
Mesure : 217 fragments sur 18 867 en zstd (un essai du 4/12) ; l'étape 3bis n'avait JAMAIS tourné dans un passage
(45 min au plus, un seul cœur : ~6 h 30 au total, soit des passages et des passages). Désormais : tout le coffre en
un passage (``--jusqu-au-bout``), le travail propre à chaque fragment (lecture, compression, relecture) réparti sur
plusieurs fils, l'index et le retrait des gzip toujours dans un seul fil, dans l'ordre. Rien n'est retiré avant la
relecture identique et l'inscription dans l'index, comme avant.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

from hl_observer.datasets import coffre_zstd as Z  # noqa: E402
from hl_observer.datasets import flux_compresse as F  # noqa: E402

VIEUX = time.time() - 10 * 86_400


def _coffre(root: Path, n: int = 12) -> dict[str, bytes]:
    entrees, contenus = [], {}
    for i in range(n):
        nom = f"2026111{i % 10}T0000{i:02d}Z_a{i}__bbo.jsonl.gz"
        contenu = b"".join(b'{"i":%d,"px":"1.%d"}\n' % (i, j) for j in range(500 + 37 * i))
        contenus[nom] = contenu
        rel = f"runtime/coffre_certifie/local/shards/bbo/{nom}"
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(gzip.compress(contenu, mtime=0))
        os.utime(p, (VIEUX, VIEUX))
        entrees.append({"batch_id": nom.split("__")[0], "famille": "bbo", "shard": rel,
                        "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "octets": p.stat().st_size,
                        "deposes": contenu.count(b"\n"), "tier": "LOCAL"})
    coffre = root / "runtime" / "coffre_certifie"
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"schema": "hypersmart.coffre_certifie.local_index.v1",
                                                       "tier": "LOCAL", "lots": [], "shards": entrees,
                                                       "shards_remplaces": []}, indent=2), encoding="utf-8")
    (coffre / "local" / "manifests").mkdir(parents=True, exist_ok=True)
    return contenus


def _sans_horodatage(index: dict) -> dict:
    """L'index sans ce qui dépend de l'heure (identifiant du lot, instants)."""
    texte = json.dumps(index, sort_keys=True)
    for e in index["shards"]:
        c = e.get("compression") or {}
        for cle in ("lot", "converti_le_ms"):
            if cle in c:
                texte = texte.replace(json.dumps(c[cle]), '"X"')
    for r in index["shards_remplaces"]:
        for cle in ("retire_par_lot", "retire_de_l_index_ms"):
            if cle in r:
                texte = texte.replace(json.dumps(r[cle]), '"X"')
    return json.loads(texte)


def test_plusieurs_fils_donnent_le_meme_coffre_qu_un_seul(tmp_path: Path) -> None:
    resultats = {}
    for fils in (1, 4):
        racine = tmp_path / f"f{fils}"
        contenus = _coffre(racine)
        bilan = Z.convertir_le_coffre(racine, budget_s=None, niveau=3, travailleurs=fils)
        assert bilan["statut"] == "TERMINE" and bilan["convertis"] == len(contenus), bilan
        index = json.loads((racine / Z.INDEX).read_text(encoding="utf-8"))
        fichiers = {p.relative_to(racine).as_posix(): p.read_bytes() for p in racine.rglob("*.zst")}
        for e in index["shards"]:                                   # aucune perte : chaque contenu relu à l'identique
            with F.ouvrir_lecture(racine / e["shard"], "rb") as flux:
                assert flux.read() == contenus[Path(e["compression"]["depuis"]).name]
        assert not list(racine.rglob("*.jsonl.gz")), "chaque gzip retiré après relecture et inscription"
        resultats[fils] = (_sans_horodatage(index), fichiers)
    assert resultats[1] == resultats[4], "même index (aux instants près), mêmes octets zstd, même ordre"


def test_un_fragment_qui_echoue_en_parallele_est_ecarte_seul(tmp_path: Path, monkeypatch) -> None:
    contenus = _coffre(tmp_path, n=6)
    capricieux = sorted(contenus)[2]
    vrai = F.convertir_en_zstd

    def conversion(source, destination, **reglages):
        if Path(source).name == capricieux:
            raise F.ConversionNonIdentique("simulé : relecture différente")
        return vrai(source, destination, **reglages)

    monkeypatch.setattr(Z.F, "convertir_en_zstd", conversion)
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=None, niveau=3, travailleurs=3)
    assert bilan["convertis"] == 5 and bilan["ecartes"] == {"conversion_echouee": 1}
    assert (tmp_path / "runtime/coffre_certifie/local/shards/bbo" / capricieux).exists(), "son gzip reste intact"
    assert not (tmp_path / Z.VERROU).exists()


def test_le_budget_zero_ne_convertit_rien_meme_en_parallele(tmp_path: Path) -> None:
    _coffre(tmp_path, n=5)
    bilan = Z.convertir_le_coffre(tmp_path, budget_s=0, niveau=3, travailleurs=4)
    assert bilan["statut"] == "BUDGET_ATTEINT" and bilan["convertis"] == 0 and bilan["restants"] == 5


def test_la_ligne_de_commande_va_jusqu_au_bout_dans_le_budget_cpu(tmp_path: Path, monkeypatch) -> None:
    import coffre_zstd as CLI

    from hl_observer.ops import budget_cpu_certificateur as B

    _coffre(tmp_path, n=4)
    appels = []
    monkeypatch.setattr(B, "borner_ce_processus", lambda: appels.append(1) or {"coeurs": 6})
    assert CLI.main(["--root", str(tmp_path), "--jusqu-au-bout", "--travailleurs", "3", "--niveau", "3"]) == 0
    rapport = json.loads((tmp_path / CLI.RAPPORT).read_text(encoding="utf-8"))
    assert rapport["statut"] == "TERMINE" and rapport["convertis"] == 4 and appels == [1]


def test_sans_budget_cpu_la_conversion_reste_sur_un_seul_fil(tmp_path: Path, monkeypatch) -> None:
    import coffre_zstd as CLI

    from hl_observer.ops import budget_cpu_certificateur as B

    _coffre(tmp_path, n=3)

    def refuse():
        raise OSError("job refusé")

    vus = []
    vrai = Z.convertir_le_coffre
    monkeypatch.setattr(B, "borner_ce_processus", refuse)
    monkeypatch.setattr(CLI.Z, "convertir_le_coffre", lambda *a, **k: vus.append(k.get("travailleurs")) or vrai(*a, **k))
    assert CLI.main(["--root", str(tmp_path), "--jusqu-au-bout", "--travailleurs", "6", "--niveau", "3"]) == 0
    assert vus == [1], "jamais au-dessus de la limite CPU : sans budget posé, un seul fil"


def test_le_certificateur_lance_le_zstd_jusqu_au_bout_sur_6_coeurs() -> None:
    texte = (RACINE / "Certificateur Coffre Fort.cmd").read_text(encoding="utf-8", errors="replace")
    ligne = next(x for x in texte.splitlines() if "tools\\coffre_zstd.py" in x and x.lstrip().startswith('"%CV_PYTHON%"'))
    assert "--jusqu-au-bout" in ligne and "--travailleurs 6" in ligne and "--budget-s" not in ligne
