"""Lecteur commun des rubans compressés du coffre : gzip, zstd ou en clair (4/12/2026, n° 270).

DEMANDE DE FLORENT, le 4/12/2026 : « pour le ztd ou un truc comme ça pour la compression je suis ok », puis
« met le dans le certificateur ».
Avant de convertir un seul fichier du coffre, TOUS ses lecteurs doivent savoir lire zstd : ce module est la porte
commune. ``ouvrir_lecture`` a EXACTEMENT la signature et le comportement de ``gzip.open`` en lecture (mêmes fins de
ligne, même encodage par défaut) : remplacer l'un par l'autre ne change aucun octet lu. Le format se reconnaît à ses
premiers octets, jamais au seul nom. La conversion vers zstd ne retire jamais l'original : elle écrit à côté, relit et
compare le contenu (SHA-256) avant de rendre la main.
"""
from __future__ import annotations

import gzip
import hashlib
import io
from pathlib import Path

import pytest

from hl_observer.datasets import flux_compresse as F

LIGNES = [b'{"coin": "BTC", "px": 100000.5}\n', b'{"coin": "ETH", "px": 3500.25}\r\n', "{\"note\": \"é\"}\n".encode(),
          b'{"brut": "\xff"}\n']
CONTENU = b"".join(LIGNES)


def _ecrire(tmp_path: Path, nom: str, format_: str, contenu: bytes = CONTENU) -> Path:
    chemin = tmp_path / nom
    if format_ == "gzip":
        chemin.write_bytes(gzip.compress(contenu))
    elif format_ == "zstd":
        source = tmp_path / f".{nom}.fixture"
        source.write_bytes(contenu)
        F.convertir_en_zstd(source, chemin)
        source.unlink()
    else:
        chemin.write_bytes(contenu)
    return chemin


@pytest.mark.parametrize("format_", ["gzip", "zstd", "clair"])
def test_le_format_se_reconnait_aux_premiers_octets(tmp_path: Path, format_: str) -> None:
    assert F.format_de(_ecrire(tmp_path, "ruban.jsonl.gz", format_)) == format_, "le nom ne décide pas"


def test_un_fichier_vide_est_en_clair(tmp_path: Path) -> None:
    vide = tmp_path / "vide.jsonl"
    vide.write_bytes(b"")
    assert F.format_de(vide) == "clair"


@pytest.mark.parametrize("format_", ["gzip", "zstd", "clair"])
@pytest.mark.parametrize("reglages", [
    {"mode": "rt", "encoding": "utf-8", "errors": "ignore"},
    {"mode": "rt", "encoding": "utf-8", "errors": "replace"},
    {"mode": "rt", "encoding": "latin-1"},
    {"mode": "rt", "encoding": "utf-8", "errors": "ignore", "newline": ""},
])
def test_en_texte_on_lit_exactement_ce_que_gzip_open_lit(tmp_path: Path, format_: str, reglages: dict) -> None:
    reference_gz = _ecrire(tmp_path, "reference.jsonl.gz", "gzip")
    with gzip.open(reference_gz, **reglages) as flux:
        attendu = list(flux)
    with F.ouvrir_lecture(_ecrire(tmp_path, f"ruban.{format_}", format_), **reglages) as flux:
        assert list(flux) == attendu


@pytest.mark.parametrize("format_", ["gzip", "zstd", "clair"])
@pytest.mark.parametrize("mode", ["rb", "r"])
def test_en_octets_on_lit_exactement_le_contenu(tmp_path: Path, format_: str, mode: str) -> None:
    with F.ouvrir_lecture(_ecrire(tmp_path, f"ruban.{format_}", format_), mode) as flux:
        assert flux.read() == CONTENU


def test_par_defaut_comme_gzip_open_on_lit_des_octets(tmp_path: Path) -> None:
    with F.ouvrir_lecture(_ecrire(tmp_path, "ruban.zst", "zstd")) as flux:
        assert flux.read() == CONTENU


@pytest.mark.parametrize("mode", ["w", "wb", "wt", "a", "ab", "x", "r+"])
def test_jamais_d_ecriture_par_la_porte_de_lecture(tmp_path: Path, mode: str) -> None:
    chemin = _ecrire(tmp_path, "ruban.zst", "zstd")
    with pytest.raises(ValueError):
        F.ouvrir_lecture(chemin, mode)
    assert chemin.read_bytes()[:4] == F.MAGIE_ZSTD, "le fichier n'est pas touché"


def test_la_liste_des_rubans_compresses_prend_gzip_et_zstd_et_rien_d_autre(tmp_path: Path) -> None:
    for nom in ("b.jsonl.zst", "a.jsonl.gz", "c.jsonl", "d.jsonl.gz.idx.json", "e.jsonl.zst.partiel", "f.jsonl.gz.part"):
        (tmp_path / nom).write_bytes(b"")
    (tmp_path / "sous").mkdir()
    (tmp_path / "sous" / "g.jsonl.zst").write_bytes(b"")
    assert [p.name for p in F.lister_rubans(tmp_path)] == ["a.jsonl.gz", "b.jsonl.zst"]
    assert [p.name for p in F.lister_rubans(tmp_path, recursif=True)] == ["a.jsonl.gz", "b.jsonl.zst", "g.jsonl.zst"]
    assert F.est_un_ruban_compresse("x.jsonl.zst") and F.est_un_ruban_compresse("x.jsonl.gz")
    assert not F.est_un_ruban_compresse("x.jsonl") and not F.est_un_ruban_compresse("x.jsonl.zst.partiel")
    assert F.nom_sans_compression("x__bbo.jsonl.zst") == F.nom_sans_compression("x__bbo.jsonl.gz") == "x__bbo.jsonl"


def test_la_conversion_vers_zstd_relit_et_compare_sans_toucher_l_original(tmp_path: Path) -> None:
    source = _ecrire(tmp_path, "ruban.jsonl.gz", "gzip")
    avant = source.read_bytes()
    destination = tmp_path / "ruban.jsonl.zst"
    bilan = F.convertir_en_zstd(source, destination)
    assert source.read_bytes() == avant, "l'original reste tel quel"
    assert F.format_de(destination) == "zstd"
    with F.ouvrir_lecture(destination, "rb") as flux:
        assert flux.read() == CONTENU
    assert bilan["sha256_contenu"] == hashlib.sha256(CONTENU).hexdigest()
    assert bilan["lignes"] == 4 and bilan["octets_source"] == len(avant) and bilan["octets_contenu"] == len(CONTENU)
    assert bilan["octets_zstd"] == destination.stat().st_size
    assert bilan["sha256_fichier_zstd"] == hashlib.sha256(destination.read_bytes()).hexdigest()
    assert bilan["sha256_fichier_source"] == hashlib.sha256(avant).hexdigest()
    assert not list(tmp_path.glob("*.partiel")), "aucun reste d'ecriture"


def test_la_conversion_ne_remplace_jamais_un_fichier_existant(tmp_path: Path) -> None:
    source = _ecrire(tmp_path, "ruban.jsonl.gz", "gzip")
    destination = tmp_path / "ruban.jsonl.zst"
    destination.write_bytes(b"deja la")
    with pytest.raises(FileExistsError):
        F.convertir_en_zstd(source, destination)
    assert destination.read_bytes() == b"deja la"


def test_une_relecture_differente_annule_la_conversion(tmp_path: Path, monkeypatch) -> None:
    source = _ecrire(tmp_path, "ruban.jsonl.gz", "gzip")
    destination = tmp_path / "ruban.jsonl.zst"
    vrai = F._empreinte_du_contenu

    def fausse(chemin: Path):
        sha, lignes, octets = vrai(chemin)
        return ("0" * 64, lignes, octets) if Path(chemin).suffix == ".partiel" else (sha, lignes, octets)

    monkeypatch.setattr(F, "_empreinte_du_contenu", fausse)
    with pytest.raises(F.ConversionNonIdentique):
        F.convertir_en_zstd(source, destination)
    assert not destination.exists() and not list(tmp_path.glob("*.partiel")), "rien n'est laisse derriere"


def test_un_zstd_abime_se_dit_a_la_lecture(tmp_path: Path) -> None:
    abime = _ecrire(tmp_path, "abime.jsonl.zst", "zstd")
    abime.write_bytes(abime.read_bytes()[:-6])
    with pytest.raises(Exception), F.ouvrir_lecture(abime, "rb") as flux:  # noqa: B017 - la bibliotheque leve son erreur
        flux.read()


def test_le_lecteur_zstd_lit_toutes_les_trames_concatenees(tmp_path: Path) -> None:
    premiere = _ecrire(tmp_path, "premiere.zst", "zstd").read_bytes()
    seconde = _ecrire(tmp_path, "seconde.zst", "zstd", b"fin de shard\n").read_bytes()
    concatene = tmp_path / "concatene.zst"
    concatene.write_bytes(premiere + seconde)
    with F.ouvrir_lecture(concatene, "rb") as flux:
        assert flux.read() == CONTENU + b"fin de shard\n"


def test_le_lecteur_zstd_ne_ferme_pas_un_fichier_fourni_par_l_appelant(tmp_path: Path) -> None:
    chemin = _ecrire(tmp_path, "fichier.zst", "zstd")
    source = io.BytesIO(chemin.read_bytes())
    with F.ouvrir_lecture(source, "rb") as flux:
        assert flux.read() == CONTENU
    assert not source.closed


def test_la_conversion_sur_plusieurs_coeurs_rend_le_meme_contenu(tmp_path: Path) -> None:
    gros = b"".join(b'{"i": %d, "coin": "BTC"}\n' % i for i in range(200_000))
    source = _ecrire(tmp_path, "gros.jsonl.gz", "gzip", gros)
    bilan = F.convertir_en_zstd(source, tmp_path / "gros.jsonl.zst", niveau=3, fils=2)
    with F.ouvrir_lecture(tmp_path / "gros.jsonl.zst", "rb") as flux:
        assert flux.read() == gros
    assert bilan["lignes"] == 200_000


def test_les_parametres_sont_dans_l_ordre_exact_de_gzip_open() -> None:
    import inspect

    assert list(inspect.signature(F.ouvrir_lecture).parameters) == list(inspect.signature(gzip.open).parameters)


@pytest.mark.parametrize("format_", ["gzip", "zstd", "clair"])
def test_un_fichier_deja_ouvert_se_lit_comme_avec_gzip_open(tmp_path: Path, format_: str) -> None:
    import io

    chemin = _ecrire(tmp_path, f"ruban.{format_}", format_)
    with chemin.open("rb") as brut, F.ouvrir_lecture(brut, "rt", encoding="utf-8", errors="ignore") as flux:
        lu = list(flux)
    with gzip.open(io.BytesIO(gzip.compress(CONTENU)), "rt", encoding="utf-8", errors="ignore") as flux:
        assert lu == list(flux)
    with F.ouvrir_lecture(io.BytesIO(chemin.read_bytes()), "rb") as flux:
        assert flux.read() == CONTENU


def test_la_cle_d_origine_d_un_shard_survit_a_la_conversion_zstd() -> None:
    """4/12/2026 : tout ce qui range des fichiers DÉRIVÉS par shard doit utiliser cette clé, pas ``sha256`` (qui est
    l'empreinte du fichier et change quand le Certificateur le convertit en zstd)."""
    from hl_observer.datasets.flux_compresse import cle_d_origine

    assert cle_d_origine({"sha256": "b" * 64}) == "b" * 64
    assert cle_d_origine({"sha256": "c" * 64, "compression": {"format": "zstd", "sha256_depuis": "b" * 64}}) == "b" * 64
    assert cle_d_origine({"sha256": "c" * 64, "compression": {"format": "zstd"}}) == "c" * 64
