"""Compression SANS PERTE de la sortie du rattrapage (6/12/2026).

Florent : « Fais la compression », « Sans perdre de données ». Mesuré : `runtime/history/externe_cryptohftdata_asset_ctx
.jsonl` = 21 Go en clair, jamais compressé (seul `runtime/archive` l'est) ; les réparations restantes feraient 230 à
480 Go pour 249 Go libres. Règle : la sortie du rattrapage ne quitte `runtime/history` que SCELLÉE JUSQU'AU DERNIER
OCTET (même SHA-256 que l'état du coffre, préfixe scellé = taille, dernière ligne complète), figée, revérifiée juste
avant ; elle est DÉPLACÉE (jamais supprimée) dans `runtime/archive/session_…`, que la compression éprouvée (relecture
intégrale vérifiée) traite ensuite. De bout en bout avec le VRAI scelleur : chaque ligne au coffre exactement une fois.
"""
from __future__ import annotations

import gzip
import json
import os
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "tools", RACINE / "src"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import archiver_tapes as A  # noqa: E402
import rattrapage_trous as R  # noqa: E402

VIEUX = time.time() - 3600
JOUR_MS = 1_795_000_000_000 - 1_795_000_000_000 % 86_400_000


def _contextes(debut_ms: int, n: int) -> list[dict]:
    """Des lignes EXACTEMENT au format du rattrapage (le code d'avant les construit)."""
    marques = [{"symbol": "ETH", "event_time": debut_ms + 1000 * k, "mark_price": str(3000 + k),
                "index_price": "3001", "funding_rate": "0.00001"} for k in range(n)]

    def charger(root, marche, jeu, *, debut, fin, symboles, colonnes):
        return marques if jeu == "mark_price" else []

    return R.contextes_externes(Path("."), "ETH", debut_ms, debut_ms + 1000 * n, charger=charger)


def _au_coffre(root: Path) -> list[dict]:
    index = root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
    if not index.exists():
        return []
    sortie = []
    for s in json.loads(index.read_text(encoding="utf-8"))["shards"]:
        if s.get("famille") == "asset_ctx":
            sortie += [json.loads(x) for x in gzip.decompress((root / s["shard"]).read_bytes()).splitlines() if x]
    return sortie


def _sceller(root: Path, *options: str) -> None:
    import sceller_coffre_local as S

    assert S.main(["--root", str(root), *options, "--now-ms", str(JOUR_MS + 30 * 86_400_000)]) == 0


def test_la_sortie_du_rattrapage_scellee_est_compressee_sans_perte_ni_doublon(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("COFFRE_SANS_PARALLELE", "1")
    sortie = tmp_path / R.SORTIE_CONTEXTES
    premieres = _contextes(JOUR_MS + 3_600_000, 800)              # > 256 Ko : la taille minimale compressée
    R._ajouter(sortie, premieres)
    octets_avant = sortie.read_bytes()
    _sceller(tmp_path, "--tout")
    assert len(_au_coffre(tmp_path)) == 800

    os.utime(sortie, (VIEUX, VIEUX))
    rap = A.archiver(tmp_path, figes_seulement=True, age_min_s=600)
    archive = Path(rap["dest"]) / sortie.name
    assert not sortie.exists() and archive.read_bytes() == octets_avant, "déplacée telle quelle, jamais supprimée"
    assert A.compresser_les_archives(tmp_path, age_min_s=0) == 0
    gz = archive.with_name(archive.name + ".gz")
    assert not archive.exists() and gzip.decompress(gz.read_bytes()) == octets_avant, "compressée SANS PERTE"

    _sceller(tmp_path, "--tout")
    _sceller(tmp_path, "--archives", "--nom", gz.name)                 # même forcée, l'archive n'entre pas deux fois
    assert len(_au_coffre(tmp_path)) == 800, "rien en double"

    nouvelles = _contextes(JOUR_MS + 7_200_000, 300)
    R._ajouter(sortie, [premieres[7], *nouvelles])                     # une tâche refaite : une ligne déjà au coffre
    _sceller(tmp_path, "--tout")
    coffre = _au_coffre(tmp_path)
    attendu = sorted(json.dumps(x, sort_keys=True) for x in [*premieres, *nouvelles])
    assert sorted(json.dumps({k: v for k, v in x.items() if k in premieres[0]}, sort_keys=True)
                  for x in coffre) == attendu, "chaque ligne au coffre EXACTEMENT une fois, aucune perdue"


def _sortie(root: Path, nom: str, contenu: bytes, *, etat: dict | None, vieux: bool = True) -> Path:
    p = root / "runtime" / "history" / nom
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(contenu)
    if vieux:
        os.utime(p, (VIEUX, VIEUX))
    if etat is not None:
        etat_p = root / A.ETAT_COFFRE
        etat_p.parent.mkdir(parents=True, exist_ok=True)
        tout = json.loads(etat_p.read_text(encoding="utf-8")) if etat_p.exists() else {}
        tout[str(Path("runtime") / "history" / nom)] = etat
        etat_p.write_text(json.dumps(tout), encoding="utf-8")
    return p


def test_seule_une_sortie_du_rattrapage_scellee_jusqu_au_dernier_octet_quitte_history(tmp_path: Path) -> None:
    ligne = b'{"coin":"ETH","ts_ms":1}\n'

    def scelle(contenu: bytes, octets: int | None = None) -> dict:
        import hashlib

        return {"sha256": hashlib.sha256(contenu).hexdigest(), "taille": len(contenu),
                "prefixe_octets": len(contenu) if octets is None else octets, "prefixe_sha256": "x"}

    bonne = _sortie(tmp_path, "externe_cryptohftdata_trades.jsonl", ligne * 40, etat=scelle(ligne * 40))
    jamais = _sortie(tmp_path, "externe_cryptohftdata_asset_ctx.jsonl", ligne * 40, etat=None)
    rap = A.archiver(tmp_path, figes_seulement=True, age_min_s=600)
    assert not bonne.exists() and (Path(rap["dest"]) / bonne.name).read_bytes() == ligne * 40
    assert jamais.exists(), "jamais scellée : reste en place"

    for nom, contenu, etat, raison in (
        ("externe_cryptohftdata_asset_ctx.jsonl", ligne * 40, scelle(ligne * 40, len(ligne) * 39),
         "pas_scelle_jusqu_au_bout"),
        ("externe_cryptohftdata_asset_ctx.jsonl", ligne * 40 + b'{"coin"', scelle(ligne * 40 + b'{"coin"'),
         "derniere_ligne_incomplete"),
        ("externe_cryptohftdata_asset_ctx.jsonl", ligne * 41, scelle(ligne * 40), "modifie_depuis_la_certification"),
        ("funding_1h.jsonl", ligne * 40, scelle(ligne * 40), None),           # pas une sortie du rattrapage
    ):
        racine = tmp_path / raison if raison else tmp_path / "autre"
        p = _sortie(racine, nom, contenu, etat=etat)
        rap = A.archiver(racine, figes_seulement=True, age_min_s=600)
        assert p.exists() and p.read_bytes() == contenu, f"{nom} ({raison}) devait rester en place"
        if raison:
            assert {r["fichier"]: r["raison"] for r in rap["retenus"]}[nom] == raison

    recent = _sortie(tmp_path / "recent", "externe_cryptohftdata_trades.jsonl", ligne * 40, etat=scelle(ligne * 40),
                     vieux=False)
    A.archiver(tmp_path / "recent", figes_seulement=True, age_min_s=600)
    assert recent.exists(), "écrite il y a moins de 10 minutes : reste en place"
    hors_certificateur = _sortie(tmp_path / "manuel", "externe_cryptohftdata_trades.jsonl", ligne * 40,
                                 etat=scelle(ligne * 40))
    A.archiver(tmp_path / "manuel")                                         # mode d'origine (collecteurs arrêtés)
    assert hors_certificateur.exists(), "le mode d'origine ne touche pas à runtime/history"
