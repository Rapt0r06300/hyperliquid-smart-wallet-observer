"""Recensement de toutes les données du projet (23/11/2026) : un verdict par fichier, aucun oubli, et le certificateur
scelle ce qui manquait.

Verrouille :
- chaque zone de l'inventaire réel a sa règle ; un dossier sans règle qui contient des données sort en INCONNU ;
- les verdicts de scellement (SCELLE, EN_COURS, A_SCELLER) se lisent dans l'état du certificateur ;
- une session archivée APRÈS la règle de l'archiveur est scellée par construction ; AVANT et sans trace : A_PROUVER ;
- une archive compressée par blocs est reconnue scellée par son index, sans décompression ;
- les magasins ne sont pas parcourus fichier par fichier (vitesse) mais sont déclarés ;
- le recensement n'utilise PAS la découverte du certificateur (sinon 100 % par construction) ;
- ``--recensement`` fait sceller une donnée oubliée et la couverture remonte à 100 %.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.datasets import archive_gzip_blocs as A  # noqa: E402
from hl_observer.datasets import recensement_donnees as R  # noqa: E402

NOW = 1_795_000_000_000


def _ecrire(chemin: Path, n: int = 3) -> bytes:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    brut = "".join(json.dumps({"coin": "ETH", "ts_ms": NOW - 1000 + i, "mark": 2000.0}) + "\n" for i in range(n)).encode()
    chemin.write_bytes(brut)
    return brut


def _etat(root: Path, entrees: dict) -> None:
    p = root / R.ETAT_COFFRE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(entrees), encoding="utf-8")


def test_les_zones_de_l_inventaire_reel_ont_chacune_leur_regle():
    attendu = {
        "runtime/data/market_ticks/hl/x": "MAGASIN", "runtime/recovery/full/a": "MAGASIN", "datasets/safe/x": "MAGASIN",
        "runtime/archive/session_20261120_100000/bbo_tape.jsonl": "COLLECTE", "runtime/data/bbo_tape.jsonl": "COLLECTE",
        "runtime/history/funding_1h.jsonl": "COLLECTE", "runtime/history/ironflow/funding/x.parquet": "EXTERNE",
        "runtime/reports/copy_vault_quant_lab/x.jsonl": "DERIVE", "runtime/labo_tranches_20261121/w/x.jsonl": "DERIVE",
        "runtime/research_lab/data/goal2_cache/fills.parquet": "DERIVE", "runtime/research_lab/data/micro_bbo.jsonl": "COLLECTE",
        "runtime/research_lab/archives/micro_bbo_1795000000000.jsonl.gz": "COLLECTE",
        "runtime/coffre_certifie/quarantine/b/x.jsonl": "QUARANTAINE", "runtime/coffre_certifie/CERTIF_JOURNAL.jsonl": "JOURNAL",
        "tools/python/Lib/x.csv": "ENVIRONNEMENT",
    }
    for rel, genre in attendu.items():
        assert R.zone_de(rel) is not None and R.zone_de(rel).genre == genre, rel
    assert R.zone_de("dossier_imprevu/x.jsonl") is None


def test_chaque_fichier_de_donnees_recoit_un_verdict_exact(tmp_path):
    root = tmp_path
    scelle = _ecrire(root / "runtime/data/asset_ctx_tape.jsonl")
    _ecrire(root / "runtime/data/bbo_tape.jsonl", 5)
    _ecrire(root / "runtime/data/liquidations_confirmees.jsonl")                        # aucune trace
    (root / "runtime/data/vide.jsonl").write_bytes(b"")
    _ecrire(root / "runtime/data/poll_cadence_plan.ndjson")
    _ecrire(root / "runtime/archive/session_20261120_100000/asset_ctx_tape.jsonl", 4)   # après la règle
    _ecrire(root / "runtime/archive/session_20261109_100000/asset_ctx_tape.jsonl", 6)   # avant la règle (contenu propre)
    _ecrire(root / "runtime/reports/x/sortie.jsonl")
    _ecrire(root / "runtime/history/ironflow/funding/data/2026-10.parquet")
    _ecrire(root / "runtime/history/ironflow/funding/data/2026-11.parquet")             # hors manifeste
    (root / "runtime/history/ironflow/MANIFESTE.json").write_text(json.dumps(
        {"fichiers": {"funding/data/2026-10.parquet": {"statut": "EXTERNAL_VALIDATED"}}}), encoding="utf-8")
    _ecrire(root / "runtime/data/market_ticks/hl/btc.jsonl.gz")                         # magasin : non parcouru
    _ecrire(root / "un_dossier_sans_regle/export.jsonl")
    _etat(root, {
        "runtime\\data\\asset_ctx_tape.jsonl": {"taille": len(scelle), "prefixe_octets": len(scelle),
                                                "prefixe_sha256": hashlib.sha256(scelle).hexdigest()},
        "runtime\\data\\bbo_tape.jsonl": {"taille": 10, "prefixe_octets": 10, "prefixe_sha256": "x"},
    })
    r = R.recenser(root)
    verdict = {x["fichier"]: v for v, liste in r["listes"].items() for x in liste}
    assert verdict["runtime/data/liquidations_confirmees.jsonl"] == "A_SCELLER"
    assert verdict["runtime/archive/session_20261109_100000/asset_ctx_tape.jsonl"] == "A_PROUVER"
    assert verdict["runtime/history/ironflow/funding/data/2026-11.parquet"] == "EXTERNE_NON_MANIFESTE"
    assert verdict["un_dossier_sans_regle/export.jsonl"] == "INCONNU"
    t = r["totaux"]
    assert t["SCELLE_SELON_ETAT"]["fichiers"] == 1
    assert t["SCELLE_SELON_ARCHIVEUR"]["fichiers"] == 1  # garantie historique, octets non relus
    assert t["EN_COURS"]["fichiers"] == 1 and t["VIDE"]["fichiers"] == 1 and t["EXTERNE_VALIDE"]["fichiers"] == 1
    assert t["PAR_CONCEPTION"]["fichiers"] == 2               # le plan du collecteur + la sortie du labo
    assert "runtime/data/market_ticks" in r["non_parcourus"]
    assert r["fichiers_de_donnees"] == 11 and not r["cent_pour_cent"]             # le magasin n'est pas compté


def test_une_archive_compressee_est_reconnue_scellee_par_son_index(tmp_path):
    session = tmp_path / "runtime/archive/session_20261109_100000/asset_ctx_tape.jsonl"    # avant la règle
    brut = _ecrire(session, 50)
    _etat(tmp_path, {"runtime\\data\\asset_ctx_tape.jsonl": {
        "taille": 1, "prefixes_precedents": [[len(brut), hashlib.sha256(brut).hexdigest()]]}})
    A.remplacer_par_archive(session)
    r = R.recenser(tmp_path)
    assert r["totaux"] == {"SCELLE_SELON_INDEX": {
        "fichiers": 1, "octets": (session.with_name(session.name + ".gz")).stat().st_size}}
    assert r["preuves_non_relues"] == 1 and not r["cent_pour_cent"]
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["SCELLE"]["fichiers"] == 1
    archive = session.with_name(session.name + ".gz")
    compresse = archive.read_bytes()
    archive.write_bytes(b"x" + compresse[1:])
    assert R.recenser(tmp_path)["totaux"]["SCELLE_SELON_INDEX"]["fichiers"] == 1
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["A_PROUVER"]["fichiers"] == 1


def test_une_rotation_d_un_ruban_deja_scelle_se_prouve_et_ne_se_scelle_jamais_a_l_aveugle(tmp_path):
    """23/11/2026 : deux rotations BBO du 13/11, sans trace exacte dans l'état mais issues d'un ruban scellé au fil
    de l'eau, ont été prises pour des oubliées. Les sceller en entier redéposerait ce que le coffre a déjà."""
    rotation = tmp_path / "runtime/data/bbo_shards_archive/bbo_tape_1794923250698696700.jsonl.gz"
    rotation.parent.mkdir(parents=True)
    with gzip.open(rotation, "wb") as g:
        g.write(_ecrire(tmp_path / "tmp.jsonl", 5))
    (tmp_path / "tmp.jsonl").unlink()
    _etat(tmp_path, {"runtime\\data\\bbo_tape.jsonl": {"taille": 10, "prefixe_octets": 10, "prefixe_sha256": "x"}})
    r = R.recenser(tmp_path)
    assert r["totaux"] == {"A_PROUVER": {"fichiers": 1, "octets": rotation.stat().st_size}}
    assert r["a_sceller"] == []                                      # jamais « à sceller » à l'aveugle…
    assert [x["fichier"] for x in r["a_prouver_gz"]] == [             # …mais le certificateur la PROUVE (identités
        "runtime/data/bbo_shards_archive/bbo_tape_1794923250698696700.jsonl.gz"]   # préchargées sur sa période)


def test_une_session_recente_compressee_reste_scellee_par_l_archiveur(tmp_path):
    """23/11/2026 : la règle des rotations (« à prouver ») avait fait perdre leur garantie à 255 archives de session
    compressées. Une session postérieure à la règle de l'archiveur reste scellée, compressée ou non."""
    session = tmp_path / "runtime/archive/session_20261120_100000/bbo_tape.jsonl"
    _ecrire(session, 50)
    A.remplacer_par_archive(session)
    _etat(tmp_path, {"runtime\\data\\bbo_tape.jsonl": {"taille": 10, "prefixe_octets": 10, "prefixe_sha256": "x"}})
    r = R.recenser(tmp_path)
    assert list(r["totaux"]) == ["SCELLE_SELON_ARCHIVEUR"]
    assert r["preuves_non_relues"] == 1 and not r["cent_pour_cent"]


def test_un_ruban_clair_de_meme_taille_ne_devient_pas_une_preuve_physique(tmp_path):
    chemin = tmp_path / "runtime/data/asset_ctx_tape.jsonl"
    original = _ecrire(chemin)
    rel = chemin.relative_to(tmp_path).as_posix()
    _etat(tmp_path, {rel: {"taille": len(original), "sha256": hashlib.sha256(original).hexdigest(),
                           "prefixe_octets": len(original),
                           "prefixe_sha256": hashlib.sha256(original).hexdigest()}})

    rapide = R.recenser(tmp_path)
    assert rapide["totaux"]["SCELLE_SELON_ETAT"]["fichiers"] == 1
    assert rapide["preuves_non_relues"] == 1 and not rapide["cent_pour_cent"]
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["SCELLE"]["fichiers"] == 1

    chemin.write_bytes(original.replace(b"ETH", b"BTC"))  # même taille, empreinte différente
    assert R.recenser(tmp_path)["totaux"]["SCELLE_SELON_ETAT"]["fichiers"] == 1
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["A_PROUVER"]["fichiers"] == 1


def test_un_ruban_en_cours_ne_compte_pas_comme_couverture_terminee(tmp_path):
    chemin = tmp_path / "runtime/data/asset_ctx_tape.jsonl"
    brut = _ecrire(chemin)
    _etat(tmp_path, {chemin.relative_to(tmp_path).as_posix(): {
        "taille": len(brut) - 1, "prefixe_octets": len(brut) - 1,
        "prefixe_sha256": hashlib.sha256(brut[:-1]).hexdigest()}})
    rapport = R.recenser(tmp_path)
    assert rapport["totaux"]["EN_COURS"]["fichiers"] == 1
    assert rapport["couverture_pct"] == 0.0
    assert not rapport["cent_pour_cent_parcours"]


def test_le_recensement_n_utilise_pas_la_decouverte_du_certificateur(tmp_path, monkeypatch):
    import sceller_coffre_local as S

    def interdit(*a, **k):
        raise AssertionError("le recensement a appelé la découverte du certificateur")

    monkeypatch.setattr(S, "collecter_fichiers", interdit)
    _ecrire(tmp_path / "runtime/data/asset_ctx_tape.jsonl")
    assert R.recenser(tmp_path)["fichiers_de_donnees"] == 1


def test_un_projet_vide_ne_peut_pas_etre_certifie_100(tmp_path):
    rapport = R.recenser(tmp_path)

    assert rapport["fichiers_de_donnees"] == 0
    assert rapport["couverture_pct"] == 0.0
    assert rapport["complet"] is True
    assert rapport["cent_pour_cent"] is False


def test_une_erreur_de_parcours_invalide_la_couverture(tmp_path, monkeypatch):
    _ecrire(tmp_path / "runtime/data/asset_ctx_tape.jsonl")
    scandir_reel = R.os.scandir
    inaccessible = tmp_path / "runtime/data"

    def scandir_avec_erreur(path):
        if Path(path) == inaccessible:
            raise PermissionError("accès de test refusé")
        return scandir_reel(path)

    monkeypatch.setattr(R.os, "scandir", scandir_avec_erreur)
    rapport = R.recenser(tmp_path)

    assert rapport["complet"] is False
    assert rapport["cent_pour_cent"] is False
    assert rapport["couverture_pct"] is None
    assert rapport["erreurs_parcours"]["count"] == 1
    assert rapport["erreurs_parcours"]["samples"][0]["path"] == "runtime/data"


def test_le_certificateur_scelle_la_donnee_oubliee_et_la_couverture_atteint_100(tmp_path):
    import sceller_coffre_local as S

    oublie = tmp_path / "runtime/data/bbo_shards/asset_ctx_tape_1795000000000.jsonl.gz"   # sous-dossier : oublié
    oublie.parent.mkdir(parents=True)
    with gzip.open(oublie, "wb") as g:
        g.write(_ecrire(tmp_path / "tmp_source.jsonl", 20))
    (tmp_path / "tmp_source.jsonl").unlink()
    assert R.recenser(tmp_path)["totaux"]["A_SCELLER"]["fichiers"] == 1
    assert S.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0                  # passage habituel : l'oublie
    assert R.recenser(tmp_path)["totaux"]["A_SCELLER"]["fichiers"] == 1
    assert S.main(["--root", str(tmp_path), "--now-ms", str(NOW), "--recensement"]) == 0
    rapport = json.loads((tmp_path / R.RAPPORT).read_text(encoding="utf-8"))
    assert rapport["cent_pour_cent_parcours"] and rapport["couverture_pct"] == 100.0
    assert not rapport["cent_pour_cent"]  # le coffre local reste hors de ce parcours
    assert "runtime/coffre_certifie/local" in rapport["magasins_non_verifies"]
    assert rapport["avant_ce_passage"]["totaux"]["A_SCELLER"]["fichiers"] == 1
    index = json.loads((tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert sum(s["deposes"] for s in index["shards"]) == 20


def test_magasin_hors_parcours_ne_devient_pas_certifie_par_la_presence_d_un_index(tmp_path):
    _ecrire(tmp_path / "runtime/reports/derive.jsonl")
    _ecrire(tmp_path / "runtime/data/market_ticks/hl/shard_oublie.jsonl.gz")
    preuve = tmp_path / R.PREUVES_INDICATIVES_MAGASINS["runtime/data/market_ticks"]
    preuve.parent.mkdir(parents=True, exist_ok=True)
    preuve.write_text("{}", encoding="utf-8")  # un index présent ne prouve pas ce shard

    rapport = R.recenser(tmp_path)

    assert rapport["fichiers_de_donnees"] == 1
    assert rapport["couverture_pct"] == 100.0
    assert rapport["cent_pour_cent_parcours"] is True
    assert rapport["cent_pour_cent"] is False
    assert rapport["couverture_globale_pct"] is None
    magasin = rapport["magasins_non_verifies"]["runtime/data/market_ticks"]
    assert magasin["statut"] == "EXHAUSTIVITE_NON_PROUVEE"
    assert magasin["preuve_presente"] is True
    assert magasin["preuve_indicative"] == "runtime/coffre_certifie/MARKET_TICKS_INDEX.json"


def test_archives_microstructure_sont_a_prouver_et_transmises_au_certificateur(tmp_path):
    archive = tmp_path / "runtime/research_lab/archives/micro_bbo_1795000000000.jsonl.gz"
    _ecrire(archive)
    _etat(tmp_path, {"runtime\\research_lab\\data\\micro_bbo.jsonl": {
        "taille": 10, "prefixe_octets": 10, "prefixe_sha256": "ancien"}})

    rapport = R.recenser(tmp_path)

    assert "runtime/research_lab/archives" not in rapport["non_parcourus"]
    assert rapport["totaux"]["A_PROUVER"]["fichiers"] == 1
    assert [item["fichier"] for item in rapport["a_prouver_gz"]] == [archive.relative_to(tmp_path).as_posix()]
    assert rapport["cent_pour_cent"] is False


def test_une_archive_de_meme_taille_n_est_scellee_qu_apres_comparaison_sha(tmp_path):
    archive = tmp_path / "runtime/research_lab/archives/micro_bbo_1795000000000.jsonl.gz"
    brut = _ecrire(tmp_path / "source.jsonl")
    archive.parent.mkdir(parents=True)
    with gzip.open(archive, "wb") as flux:
        flux.write(brut)
    (tmp_path / "source.jsonl").unlink()
    taille = archive.stat().st_size
    rel = archive.relative_to(tmp_path).as_posix()
    _etat(tmp_path, {rel.replace("/", "\\"): {"taille": taille,
                                                "sha256": hashlib.sha256(brut).hexdigest()}})

    assert R.recenser(tmp_path)["totaux"]["SCELLE_SELON_ETAT"]["fichiers"] == 1
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["SCELLE"]["fichiers"] == 1
    compresse = archive.read_bytes()
    archive.write_bytes(b"x" + compresse[1:])  # même longueur, contenu gzip corrompu
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["A_PROUVER"]["fichiers"] == 1


def test_recus_des_magasins_restent_distincts_de_la_preuve_d_exhaustivite(tmp_path):
    catalogue = tmp_path / "catalog/DATA_INDEX.json"
    catalogue.parent.mkdir(parents=True)
    catalogue.write_text("{}", encoding="utf-8")
    _ecrire(tmp_path / "datasets/safe/shard.jsonl")
    _ecrire(tmp_path / "runtime/recovery/full/shard.jsonl")
    _ecrire(tmp_path / "runtime/data/market_ticks/hl/shard.jsonl.gz")
    index = tmp_path / "runtime/coffre_certifie/COFFRE_INDEX.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({"tiers": {
        "SAFE_CLOUD": {
            "catalog_sha256": hashlib.sha256(catalogue.read_bytes()).hexdigest(),
            "catalogue_statut": "PARTITIONS_VERIFIEES",
            "alinasync": {"restauration": {"statut": "ANCIEN_CATALOGUE"}}},
        "MARKET_TICKS_STORE": {"anomalies": 0, "complet": False},
    }}), encoding="utf-8")
    magasins = R.recenser(tmp_path)["magasins_non_verifies"]
    assert magasins["catalog"]["recu_statut"] == "RACINE_CATALOGUE_LIEE_SELON_RECU"
    assert magasins["datasets"]["statut"] == "EXHAUSTIVITE_NON_PROUVEE"
    assert magasins["runtime/recovery"]["recu_statut"] == "ANCIEN_CATALOGUE"
    assert magasins["runtime/data/market_ticks"]["recu_statut"] == "VERIFICATION_PARTIELLE"
    catalogue.write_text('{"nouveau": true}', encoding="utf-8")
    assert R.recenser(tmp_path)["magasins_non_verifies"]["catalog"]["recu_statut"] == "CATALOGUE_NON_PROUVE_COURANT"


def test_rapport_garde_l_ancien_recu_et_nettoie_son_temporaire_si_le_remplacement_echoue(tmp_path, monkeypatch):
    chemin = tmp_path / R.RAPPORT
    chemin.parent.mkdir(parents=True)
    chemin.write_text('{"ancien": true}', encoding="utf-8")
    monkeypatch.setattr(R.time, "sleep", lambda _: None)
    tentatives = []

    def acces_refuse(source, destination):
        tentatives.append(Path(source))
        assert Path(destination) == chemin
        raise PermissionError("rapport ouvert par un autre processus")

    monkeypatch.setattr(R.os, "replace", acces_refuse)
    import pytest
    with pytest.raises(PermissionError):
        R.ecrire_rapport(tmp_path, {"nouveau": True})
    assert len(tentatives) == 8 and len(set(tentatives)) == 1
    assert chemin.read_text(encoding="utf-8") == '{"ancien": true}'
    assert not list(chemin.parent.glob(chemin.name + ".*.tmp"))


def test_rapport_nettoie_son_temporaire_si_la_synchronisation_disque_echoue(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(R.os, "fsync", lambda _: (_ for _ in ()).throw(OSError("disque indisponible")))
    with pytest.raises(OSError, match="disque indisponible"):
        R.ecrire_rapport(tmp_path, {"nouveau": True})
    parent = (tmp_path / R.RAPPORT).parent
    assert not list(parent.glob("COUVERTURE_PROJET.json.*.tmp"))
    assert not (tmp_path / R.RAPPORT).exists()

def test_les_caches_du_labo_sont_des_derives_jamais_a_sceller():
    """26/11/2026 : 4 294 caches du labo (demi-écarts, mids, funding, fills par SHA de shard) sortaient en INCONNU
    (couverture 87,4 %). Ce sont des dérivés recalculables depuis le coffre : jamais à sceller, jamais inconnus."""
    for rel in ("runtime/research_lab/data/copiabilite_cache/panneau_mids.npz",
                "runtime/research_lab/data/copiabilite_cache/mids/mids-par-shard-v1-" + "a" * 64 + ".npz",
                "runtime/research_lab/data/copiabilite_cache/funding/funding-v1-" + "b" * 64 + ".npz",
                "runtime/research_lab/data/copiabilite_cache/demi_spreads/demi-spreads-v1-s5-" + "c" * 64 + ".npz"):
        assert R.zone_de(rel).genre == "DERIVE", rel
    assert R.zone_de("runtime/research_lab/data/micro_bbo.jsonl").genre == "COLLECTE"      # le ruban reste a sceller

def test_les_rubans_cross_venue_sont_hors_perimetre_et_jamais_inconnus():
    """26/11/2026 : paires Hyperliquid + Binance de collecter_bbo.py, en INCONNU. Famille Cross-Venue (hors CopyVault),
    source externe à validation séparée : écartés PAR CONCEPTION, avec leur motif, jamais scellés au coffre."""
    from hl_observer.datasets.coffre_registre_fichiers import motif_non_certifie
    for nom in ("bbo_synchro.jsonl", "cross_venue_atomic_bbo.jsonl", "cross_venue_atomic_bbo.jsonl.gz"):
        assert motif_non_certifie(nom)[0] == "HORS_PERIMETRE", nom
    assert motif_non_certifie("bbo_tape.jsonl") is None                 # la BBO Hyperliquid reste certifiee
