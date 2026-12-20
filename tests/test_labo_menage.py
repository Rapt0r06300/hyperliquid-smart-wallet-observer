"""Ménage du labo (14/12/2026) : le périmé est compressé sans perte, ce qui ne peut plus servir est retiré."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import labo_menage as LM  # noqa: E402

from hl_observer.datasets.flux_compresse import ouvrir_lecture  # noqa: E402

JOUR = 86400.0
MAINTENANT = 2_000_000_000.0


def _ecrire(p: Path, octets: bytes, *, age_jours: float) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(octets)
    t = MAINTENANT - age_jours * JOUR
    os.utime(p, (t, t))
    return p


def _lignes(n: int, graine: str = "x") -> bytes:
    return b"".join(json.dumps({"i": i, "coin": "BTC", "px": 100000 + i * 0.5, "g": graine}).encode() + b"\n"
                    for i in range(n))


def _seance(root: Path, nom: str, *, age_jours: float) -> Path:
    ws = root / "runtime" / "reports" / "copy_vault_quant_lab" / nom / "workspace"
    _ecrire(ws / "SAFE_INPUT_MANIFEST.json", b'{"inputs": []}', age_jours=age_jours)
    return _ecrire(ws / "runtime" / "data" / "vault_fills_live.jsonl", _lignes(4000, nom), age_jours=age_jours)


def _relire(p: Path) -> bytes:
    with ouvrir_lecture(p, "rb") as h:
        return h.read()


def _passer(root: Path, **kw):
    kw.setdefault("maintenant", MAINTENANT)
    kw.setdefault("seuil_octets", 1)
    kw.setdefault("niveau", 3)
    kw.setdefault("fils", 0)
    kw.setdefault("empreinte_cache", None)
    kw.setdefault("shas_vivants", None)
    return LM.passer(root, **kw)


def test_une_seance_perimee_est_compressee_relue_identique_puis_l_original_retire(tmp_path: Path) -> None:
    f = _seance(tmp_path, "20261108T163714627747Z", age_jours=30)
    avant = f.read_bytes()
    bilan = _passer(tmp_path, faire=True)
    zst = f.with_name(f.name + ".zst")
    assert not f.exists() and zst.exists()
    assert _relire(zst) == avant
    assert zst.stat().st_size < len(avant)
    assert bilan["compresses"] == 1 and bilan["octets_avant"] == len(avant)
    registre = (tmp_path / LM.REGISTRE).read_text(encoding="utf-8").splitlines()
    ligne = json.loads(registre[-1])
    assert ligne["action"] == "COMPRESSE" and ligne["fichier"].endswith("vault_fills_live.jsonl")
    assert ligne["sha256_contenu"] and ligne["lignes"] == 4000
    # le manifeste de la séance reste lisible en clair
    assert (f.parents[2] / "SAFE_INPUT_MANIFEST.json").exists()


def test_une_seance_recente_n_est_pas_touchee(tmp_path: Path) -> None:
    f = _seance(tmp_path, "20261213T103553000000Z", age_jours=1)
    bilan = _passer(tmp_path, faire=True)
    assert f.exists() and not f.with_name(f.name + ".zst").exists()
    assert bilan["compresses"] == 0


def test_une_seance_avec_un_seul_fichier_recent_n_est_pas_touchee(tmp_path: Path) -> None:
    f = _seance(tmp_path, "20261127T174348641138Z", age_jours=30)
    _ecrire(f.parents[3] / "resultat.json", b"{}", age_jours=0.5)
    _passer(tmp_path, faire=True)
    assert f.exists()


def test_le_plan_ne_touche_a_rien(tmp_path: Path) -> None:
    f = _seance(tmp_path, "20261108T163714627747Z", age_jours=30)
    bilan = _passer(tmp_path, faire=False)
    assert f.exists() and not f.with_name(f.name + ".zst").exists()
    assert not (tmp_path / LM.REGISTRE).exists()
    assert [p["fichier"] for p in bilan["plan"]] == [str(f)]


def test_les_tranches_perimees_du_labo_sont_compressees(tmp_path: Path) -> None:
    f = _ecrire(tmp_path / "runtime" / "labo_tranches_20261121" / "workspace" / "runtime" / "data" / "l2.jsonl",
                _lignes(3000), age_jours=20)
    _passer(tmp_path, faire=True)
    assert not f.exists() and _relire(f.with_name(f.name + ".zst")) == _lignes(3000)


def test_les_sauvegardes_de_fusion_sont_compressees_et_les_rubans_vivants_jamais(tmp_path: Path) -> None:
    data = tmp_path / "runtime" / "data"
    bak = _ecrire(data / "vault_fills_poll.jsonl.avant-fusion.bak", _lignes(2000, "a"), age_jours=18)
    tmp = _ecrire(data / "explorer_tx_tape.jsonl.fusion.tmp", _lignes(2000, "b"), age_jours=18)
    pol = _ecrire(data / "vault_fills_poll.jsonl.polluted.bak", _lignes(2000, "c"), age_jours=37)
    vivant = _ecrire(data / "vault_fills_poll.jsonl", _lignes(2000, "d"), age_jours=18)
    recent = _ecrire(data / "copy_vault_l2_tape.jsonl.avant-fusion.bak", _lignes(100, "e"), age_jours=1)
    _passer(tmp_path, faire=True)
    for f in (bak, tmp, pol):
        assert not f.exists() and f.with_name(f.name + ".zst").exists()
    assert vivant.exists() and not vivant.with_name(vivant.name + ".zst").exists()
    assert recent.exists()


def test_reprise_quand_le_zst_identique_existe_deja(tmp_path: Path) -> None:
    f = _seance(tmp_path, "20261108T163714627747Z", age_jours=30)
    LM.flux.convertir_en_zstd(f, f.with_name(f.name + ".zst"), niveau=3)
    bilan = _passer(tmp_path, faire=True)
    assert not f.exists() and bilan["compresses"] == 1


def test_un_zst_different_deja_la_bloque_le_retrait(tmp_path: Path) -> None:
    f = _seance(tmp_path, "20261108T163714627747Z", age_jours=30)
    autre = tmp_path / "autre.jsonl"
    autre.write_bytes(_lignes(10, "autre"))
    LM.flux.convertir_en_zstd(autre, f.with_name(f.name + ".zst"), niveau=3)
    bilan = _passer(tmp_path, faire=True)
    assert f.exists(), "l'original ne doit JAMAIS partir si la version compressee ne le relit pas a l'identique"
    assert bilan["compresses"] == 0 and bilan["refus"]


def test_le_budget_borne_un_passage(tmp_path: Path) -> None:
    a = _seance(tmp_path, "20261108T163714627747Z", age_jours=30)
    b = _seance(tmp_path, "20261109T191038332714Z", age_jours=30)
    bilan = _passer(tmp_path, faire=True, budget_octets=1)
    assert bilan["compresses"] == 1 and (a.exists() != b.exists())


def _cache(dossier: Path, nom: str, meta: dict | None, *, age_jours: float = 20) -> Path:
    pkl = _ecrire(dossier / f"{nom}.pkl", b"pickle" * 100, age_jours=age_jours)
    if meta is not None:
        _ecrire(dossier / f"{nom}.json", json.dumps(meta).encode(), age_jours=age_jours)
    return pkl


SHA_VIVANT = "a" * 64
SHA_MORT = "b" * 64
EMPREINTE = "f" * 64


def test_cache_mort_retire(tmp_path: Path) -> None:
    """Le cache mort est retiré, le vivant gardé (nom court : chemins Windows < 260)."""
    d = tmp_path / LM.CACHE_COPIABILITE
    bon = {"schema": LM.SCHEMA_CACHE, "fingerprint": EMPREINTE, "sha256": "x", "rows": 1, "rejects": {}}
    vivant = _cache(d, f"fills-v1-{EMPREINTE[:16]}-{SHA_VIVANT}", bon)
    vivant_lag = _cache(d, f"fills-v1-{EMPREINTE[:16]}-lag500-{SHA_VIVANT}", bon)
    source_partie = _cache(d, f"fills-v1-{EMPREINTE[:16]}-{SHA_MORT}", bon)
    vieille_version = _cache(d, f"fills-v1-{'e' * 16}-{SHA_VIVANT}", dict(bon, fingerprint="e" * 64))
    ancien_format = _cache(d, f"fills-v1-{SHA_VIVANT}", {"rows": 3, "rejects": {}})
    sans_meta = _cache(d, f"fills-v1-{EMPREINTE[:16]}-{'c' * 64}", None)
    autre = _ecrire(d / "demi_spreads" / "x.npz", b"z" * 50, age_jours=40)
    bilan = _passer(tmp_path, faire=True, empreinte_cache=EMPREINTE, shas_vivants={SHA_VIVANT})
    assert vivant.exists() and vivant.with_suffix(".json").exists()
    assert vivant_lag.exists()
    for mort in (source_partie, vieille_version, ancien_format, sans_meta):
        assert not mort.exists() and not mort.with_suffix(".json").exists(), mort.name
    assert autre.exists()
    assert bilan["caches_retires"] == 4


def test_sans_empreinte_ni_index_lisibles_aucun_cache_n_est_retire(tmp_path: Path) -> None:
    d = tmp_path / LM.CACHE_COPIABILITE
    ancien = _cache(d, f"fills-v1-{SHA_VIVANT}", {"rows": 3, "rejects": {}})
    bilan = _passer(tmp_path, faire=True, empreinte_cache=None, shas_vivants=None)
    assert ancien.exists() and bilan["caches_retires"] == 0


def test_un_cache_recent_n_est_jamais_retire(tmp_path: Path) -> None:
    d = tmp_path / LM.CACHE_COPIABILITE
    neuf = _cache(d, f"fills-v1-{SHA_VIVANT}", {"rows": 3, "rejects": {}}, age_jours=0.01)
    _passer(tmp_path, faire=True, empreinte_cache=EMPREINTE, shas_vivants={SHA_VIVANT})
    assert neuf.exists()


def test_l_empreinte_du_cache_est_celle_du_calcul_reel() -> None:
    import etude_copiabilite as EC
    attendu = EC._fills_parser_fingerprint(EC.PARSER_VERSION, EC.np.__version__, EC.pd.__version__,
                                           tuple(sys.version_info[:2]))
    assert LM.empreinte_cache_actuelle() == attendu
    assert LM.SCHEMA_CACHE == EC.PARSER_CACHE_SCHEMA
    assert Path(LM.CACHE_COPIABILITE) == EC.CACHE_DIR


def test_un_fichier_en_lecture_seule_est_retire_quand_meme(tmp_path: Path) -> None:
    f = _seance(tmp_path, "20261108T163714627747Z", age_jours=30)
    os.chmod(f, 0o444)
    _passer(tmp_path, faire=True)
    assert not f.exists()


def test_le_menage_du_labo_passe_au_plus_une_fois_par_20_heures(tmp_path: Path) -> None:
    """Le pilote le demande à chaque tour ; l'outil garde sa règle : au plus un passage par 20 heures."""
    a = _seance(tmp_path, "20261108T163714627747Z", age_jours=30)
    options = dict(seuil_octets=1, niveau=3, fils=0, empreinte_cache=None, shas_vivants=None)
    texte = LM.faire_le_menage_si_du(tmp_path, maintenant=MAINTENANT, **options)
    assert texte and "relus identiques" in texte and not a.exists()
    b = _seance(tmp_path, "20261109T191038332714Z", age_jours=30)
    assert LM.faire_le_menage_si_du(tmp_path, maintenant=MAINTENANT + 3600, **options) is None
    assert b.exists(), "pas deux passages dans la même journée"
    assert LM.faire_le_menage_si_du(tmp_path, maintenant=MAINTENANT + 21 * 3600, **options)
    assert not b.exists()


def test_le_menage_du_labo_dit_quand_il_n_y_a_rien(tmp_path: Path) -> None:
    texte = LM.faire_le_menage_si_du(tmp_path, maintenant=MAINTENANT, empreinte_cache=None, shas_vivants=None)
    assert texte and "rien de périmé" in texte


def test_le_menage_du_jour_range_aussi_les_telechargements_a_la_demande(tmp_path: Path) -> None:
    """14/12 : « que ça soit resupprimé aussi quand on n'en a plus besoin » : le passage du jour range aussi hors du
    disque les téléchargements re-téléchargeables que personne ne demande (``donnees_a_la_demande``)."""
    import telecharger_donnees as TD

    TD.verser(tmp_path, "chainticks", "funding", "2025-10-10.parquet", b"x" * 100,
              {"url": "https://huggingface.co/x", "jour": "2025-10-10"})
    f = tmp_path / TD.DOSSIER / "chainticks" / "funding" / "2025-10-10.parquet"
    texte = LM.faire_le_menage_si_du(tmp_path, maintenant=MAINTENANT, empreinte_cache=None, shas_vivants=None)
    assert not f.exists() and "hors du disque" in texte


# 14/12/2026 : « que ça soit resupprimé aussi quand on n'en a plus besoin ». Le cache des téléchargements à la demande
# (carnets et trades CryptoHFTData lus par le pont du labo) part quand son JOUR sort de la fenêtre du moteur (21 jours) et
# de sa marge : chaque nouveau corpus relit ces jours-là, et le site n'en donne que 60 fichiers par minute. La date du
# fichier ne compte pas : une lecture ne la change pas, un fichier lu chaque jour serait parti au bout de deux jours.
def _jour(ms: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(ms, dt.timezone.utc).strftime("%Y-%m-%d")


def test_le_cache_des_telechargements_a_la_demande_part_quand_son_jour_sort_de_la_fenetre(tmp_path: Path) -> None:
    base = tmp_path / LM.CACHE_A_LA_DEMANDE / "cryptohftdata"
    vieux_jour = _jour(MAINTENANT - (LM.GARDE_A_LA_DEMANDE_JOURS + 1) * JOUR)
    jour_garde = _jour(MAINTENANT - (LM.GARDE_A_LA_DEMANDE_JOURS - 1) * JOUR)
    vieux = _ecrire(base / "orderbook" / vieux_jour / "12" / "BTC.parquet", b"x" * 100, age_jours=0.1)
    marque = _ecrire(base / "trades" / vieux_jour / "03" / "kPEPE.introuvable", b"absent", age_jours=0.1)
    garde = _ecrire(base / "orderbook" / jour_garde / "12" / "ETH.parquet", b"y" * 100, age_jours=40)
    inconnu = _ecrire(base / "autre" / "sans_jour.bin", b"z" * 10, age_jours=40)
    en_cours = _ecrire(base / "orderbook" / vieux_jour / "12" / "BTC.123-456.tmp", b"en cours", age_jours=0.1)
    # Mesure AI (16/12/2026) : un cache ne part que s'il est en ligne (dépôt privé, même empreinte) ou admis au coffre.
    import hashlib
    index = tmp_path / "runtime" / "donnees_en_ligne" / "EN_LIGNE_TIERS.ndjson"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({"tag": "tiers-t", "piece": "p", "sha256_piece": "0" * 64, "taille_piece": 1,
                                 "fichiers": [{"chemin": vieux.relative_to(tmp_path).as_posix(),
                                               "sha256": hashlib.sha256(b"x" * 100).hexdigest(), "octets": 100}]})
                     + "\n", encoding="utf-8")
    plan = _passer(tmp_path, faire=False)
    assert vieux.exists() and {p["action"] for p in plan["plan"]} == {"RETIRER_TELECHARGEMENT_A_LA_DEMANDE"}
    bilan = _passer(tmp_path, faire=True)
    assert not vieux.exists() and not marque.exists()
    assert garde.exists(), "un jour encore dans la fenêtre reste, même écrit il y a longtemps"
    assert inconnu.exists(), "sans jour lisible dans son chemin, rien n'est retiré"
    assert en_cours.exists(), "le ménage ne touche jamais une écriture en cours"
    assert bilan["telechargements_retires"] == 2 and bilan["octets_telechargements"] == 106
    registre = [json.loads(x) for x in (tmp_path / LM.REGISTRE).read_text(encoding="utf-8").splitlines()]
    assert {r["action"] for r in registre} == {"RETIRE_TELECHARGEMENT_A_LA_DEMANDE"} and len(registre) == 2
    assert "à la demande" in LM.phrase(bilan)


def _recu_telechargement_labo(root: Path, cle: str, contenu: bytes) -> str:
    import hashlib

    from hl_observer.backtesting.copy_vault_labo_deux_phases import MANIFESTE

    dossier = root / "runtime" / "labo_deux_phases_test" / "phase1" / "t001_test"
    dossier.mkdir(parents=True)
    sha = hashlib.sha256(contenu).hexdigest()
    sidecar = dossier / "PROVENANCE_TELECHARGEMENTS.json"
    sidecar.write_text(json.dumps({"empreintes": {cle: sha}}), encoding="utf-8")
    (dossier / MANIFESTE).write_text(json.dumps({
        "source_du_corpus": "TELECHARGEMENTS",
        "sha256_provenance_telechargements": hashlib.sha256(sidecar.read_bytes()).hexdigest(),
    }), encoding="utf-8")
    return sha


def test_cache_labo_non_admis_est_garde_jusqua_au_certificateur(tmp_path: Path) -> None:
    import datetime as dt

    jour = (dt.datetime.fromtimestamp(MAINTENANT, dt.timezone.utc)
            - dt.timedelta(days=LM.GARDE_A_LA_DEMANDE_JOURS + 1)).strftime("%Y-%m-%d")
    cle = f"cryptohftdata/orderbook/{jour}/12/BTC"
    cache = _ecrire(tmp_path / LM.CACHE_A_LA_DEMANDE / "cryptohftdata" / "orderbook" / jour / "12" / "BTC.parquet",
                    b"lab download used", age_jours=0.1)
    _recu_telechargement_labo(tmp_path, cle, cache.read_bytes())

    bilan = _passer(tmp_path, faire=True)

    assert cache.exists()
    assert bilan["telechargements_proteges"] == 1 and bilan["telechargements_retires"] == 0
    assert any(p["action"] == "GARDER_JUSQU_AU_CERTIFICATEUR" for p in bilan["plan"])
    assert "Certificateur" in LM.phrase(bilan)


def test_cache_labo_admis_en_externe_peut_etre_retire_hors_fenetre(tmp_path: Path) -> None:
    import datetime as dt

    import coffre_externe_telechargements as ADM
    import telecharger_donnees as TD

    jour = (dt.datetime.fromtimestamp(MAINTENANT, dt.timezone.utc)
            - dt.timedelta(days=LM.GARDE_A_LA_DEMANDE_JOURS + 1)).strftime("%Y-%m-%d")
    cle = f"cryptohftdata/orderbook/{jour}/12/BTC"
    contenu = b"lab download already admitted externally"
    cache = _ecrire(tmp_path / LM.CACHE_A_LA_DEMANDE / "cryptohftdata" / "orderbook" / jour / "12" / "BTC.parquet",
                    contenu, age_jours=0.1)
    sha = _recu_telechargement_labo(tmp_path, cle, contenu)
    rel = f"orderbook/{jour}/12/BTC__{sha[:16]}.parquet"
    transit = {"source": ADM.SOURCE_LABO, "fichiers": {rel: {"statut": TD.VALIDE, "sha256": sha}}}
    transit_path = TD.chemin_manifeste(tmp_path, ADM.SOURCE_LABO)
    transit_path.parent.mkdir(parents=True, exist_ok=True)
    transit_path.write_text(json.dumps(transit), encoding="utf-8")
    cible = tmp_path / ADM.COFFRE_EXTERNE / ADM.SOURCE_LABO / rel
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_bytes(contenu)
    st = cible.stat()
    admission = {"fichiers": {rel: {"sha256": sha, "octets": st.st_size, "mtime_ns": st.st_mtime_ns}}}
    admission_path = tmp_path / ADM.COFFRE_EXTERNE / ADM.SOURCE_LABO / "ADMISSION.json"
    admission_path.write_text(json.dumps(admission), encoding="utf-8")

    bilan = _passer(tmp_path, faire=True)

    assert not cache.exists()
    assert bilan["telechargements_retires"] == 1 and bilan["telechargements_proteges"] == 0
    assert TD.sha256_fichier(cible) == sha


def test_la_garde_du_cache_couvre_la_fenetre_du_moteur() -> None:
    import labo_autonome as pilote
    assert LM.GARDE_A_LA_DEMANDE_JOURS >= pilote.FENETRE_DU_MOTEUR_JOURS + 2


def _ramene(root: Path, rel: str, contenu: bytes, *, il_y_a_s: float, maintenant: float) -> None:
    """15/12/2026 : un fragment du coffre revenu de GitHub (inscrit en ligne et noté dans RAMENES)."""
    import datetime as dt
    import hashlib

    from hl_observer.datasets import coffre_en_ligne as CEL

    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(contenu)
    sha = hashlib.sha256(contenu).hexdigest()
    with open(root / CEL.INDEX, "a", encoding="utf-8") as f:
        f.write(json.dumps({"tag": "coffre-local-x", "piece": "p.tar", "sha256_piece": "0" * 64, "taille_piece": 1,
                            "fichiers": [{"chemin": rel, "octets": len(contenu), "sha256": sha}]}) + "\n")
    with open(root / CEL.RAMENES, "a", encoding="utf-8") as f:
        f.write(json.dumps({"chemin": rel, "tag": "coffre-local-x", "piece": "p.tar", "sha256": sha,
                            "ramene_le": dt.datetime.fromtimestamp(maintenant - il_y_a_s).astimezone().isoformat()}) + "\n")


def test_ce_qui_est_revenu_de_github_repart_quand_le_labo_n_en_a_plus_besoin(tmp_path: Path) -> None:
    from hl_observer.datasets import coffre_en_ligne as CEL

    (tmp_path / CEL.INDEX).parent.mkdir(parents=True)
    t = 1_797_000_000.0
    vieux = "runtime/coffre_certifie/local/shards/bbo/vieux.jsonl.zst"
    frais = "runtime/coffre_certifie/local/shards/bbo/frais.jsonl.zst"
    change = "runtime/coffre_certifie/local/shards/bbo/change.jsonl.zst"
    garde = "runtime/coffre_certifie/local/shards/fills_forward/garde.jsonl.zst"
    _ramene(tmp_path, vieux, b"V", il_y_a_s=2 * 86400, maintenant=t)
    _ramene(tmp_path, frais, b"F", il_y_a_s=3600, maintenant=t)
    _ramene(tmp_path, change, b"C", il_y_a_s=2 * 86400, maintenant=t)
    _ramene(tmp_path, garde, b"G", il_y_a_s=2 * 86400, maintenant=t)
    (tmp_path / change).write_bytes(b"modifie")
    plan = LM.passer(tmp_path, faire=False, maintenant=t)
    assert [p["fichier"] for p in plan["plan"] if p["action"] == "RENDRE_A_GITHUB"] == [str(tmp_path / vieux)]
    bilan = LM.passer(tmp_path, faire=True, maintenant=t)
    assert bilan["rendus_a_github"] == 1 and not (tmp_path / vieux).exists()
    assert (tmp_path / frais).exists() and (tmp_path / change).exists() and (tmp_path / garde).exists()
    registre = (tmp_path / LM.REGISTRE).read_text(encoding="utf-8")
    assert "RENDU_A_GITHUB" in registre and "vieux.jsonl.zst" in registre
