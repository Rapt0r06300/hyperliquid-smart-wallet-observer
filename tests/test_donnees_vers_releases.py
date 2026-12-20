"""Nos propres données (coffre LOCAL, ticks natifs) partent en paquets dans les releases GitHub : paquet reproductible
(mêmes fichiers -> mêmes octets), empreinte vérifiée par GitHub après l'envoi, index de ce qui est en ligne ; rien n'est
retiré du disque par cet outil."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import tarfile
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("dvr", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr"] = DV                     # une dataclass veut son module inscrit
spec.loader.exec_module(DV)


class FauxGitHub:
    def __init__(self, *, digest_faux=()):
        self.releases: dict[str, dict[str, dict]] = {}
        self.envois: list[tuple[str, str]] = []
        self.digest_faux = set(digest_faux)

    def pieces(self, tag):
        return self.releases.get(tag)

    def creer_release(self, tag, titre, notes):
        self.releases.setdefault(tag, {})

    def envoyer(self, tag, chemin: Path):
        b = chemin.read_bytes()
        d = "sha256:" + ("0" * 64 if chemin.name in self.digest_faux else hashlib.sha256(b).hexdigest())
        self.releases[tag][chemin.name] = {"taille": len(b), "digest": d}
        self.envois.append((tag, chemin.name))


def _coffre(root: Path) -> None:
    shards = []
    for fam, nom, ts, contenu in (("bbo", "a.jsonl.zst", 1795000000000, b"A" * 50), ("bbo", "b.jsonl.zst", 1795000100000, b"B" * 50),
                                  ("bbo", "c.jsonl.zst", 1795090000000, b"C" * 50), ("position", "p.jsonl.zst", 1795000000000, b"P")):
        rel = f"runtime/coffre_certifie/local/shards/{fam}/{nom}"
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(contenu)
        os.utime(root / rel, (1795000000, 1795000000))
        shards.append({"famille": fam, "shard": rel, "sha256": hashlib.sha256(contenu).hexdigest(), "octets": len(contenu),
                       "ts_min_ms": ts, "jours": []})
    (root / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")


def _ticks(root: Path) -> None:
    for venue, canal, coin, mini in (("okx_public_ws", "bbo", "BTC-USDT-SWAP", 1795000000000),
                                     ("okx_public_ws", "bbo", "ETH-USDT-SWAP", 1795000500000),
                                     ("okx_public_ws", "trades", "BTC-USDT-SWAP", 1795000000000)):
        d = root / "runtime/data/market_ticks" / venue / canal / coin / "shards"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"ticks.{mini}-{mini + 1000}.1.jsonl.gz"
        f.write_bytes(f"{venue}{canal}{coin}".encode())
        (d / (f.name + ".manifest.json")).write_text("{}", encoding="utf-8")
        for p in (f, d / (f.name + ".manifest.json")):
            os.utime(p, (1795000000, 1795000000))


def test_le_coffre_est_decoupe_par_famille_et_par_jour(tmp_path):
    _coffre(tmp_path)
    paquets = DV.paquets_du_coffre(tmp_path, limite_octets=10**9)
    cles = sorted((p.tag, p.nom) for p in paquets)
    assert cles == [("coffre-local-bbo", "bbo__2026-11-18__p1.tar"), ("coffre-local-bbo", "bbo__2026-11-19__p1.tar"),
                    ("coffre-local-position", "position__2026-11-18__p1.tar")]
    (bbo17,) = [p for p in paquets if p.nom == "bbo__2026-11-18__p1.tar"]
    assert bbo17.fichiers == ["runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst",
                              "runtime/coffre_certifie/local/shards/bbo/b.jsonl.zst"]


def test_un_jour_trop_gros_est_coupe_en_parties(tmp_path):
    _coffre(tmp_path)
    paquets = DV.paquets_du_coffre(tmp_path, limite_octets=60)
    assert sorted(p.nom for p in paquets if p.tag == "coffre-local-bbo") == [
        "bbo__2026-11-18__p1.tar", "bbo__2026-11-18__p2.tar", "bbo__2026-11-19__p1.tar"]


def test_les_ticks_sont_decoupes_par_place_canal_et_jour(tmp_path):
    _ticks(tmp_path)
    paquets = DV.paquets_des_ticks(tmp_path, limite_octets=10**9)
    assert sorted((p.tag, p.nom, len(p.fichiers)) for p in paquets) == [
        ("ticks-locaux-okx_public_ws", "bbo__2026-11-18__p1.tar", 4),
        ("ticks-locaux-okx_public_ws", "trades__2026-11-18__p1.tar", 2)]


def test_un_paquet_est_reproductible_et_rend_les_octets_d_origine(tmp_path):
    _coffre(tmp_path)
    (p,) = [x for x in DV.paquets_du_coffre(tmp_path, limite_octets=10**9) if x.nom.startswith("bbo__2026-11-18")]
    a, b = DV.emballer(tmp_path, p, tmp_path / "x1.tar"), DV.emballer(tmp_path, p, tmp_path / "x2.tar")
    assert a["sha256"] == b["sha256"] and (tmp_path / "x1.tar").read_bytes() == (tmp_path / "x2.tar").read_bytes()
    with tarfile.open(tmp_path / "x1.tar") as t:
        assert t.extractfile("runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst").read() == b"A" * 50
    assert a["fichiers"][0] == {"chemin": "runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst", "octets": 50,
                                "sha256": hashlib.sha256(b"A" * 50).hexdigest()}


def test_envoyer_met_en_ligne_verifie_et_indexe_sans_rien_retirer(tmp_path):
    _coffre(tmp_path)
    gh = FauxGitHub()
    bilan = DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert bilan["envoyes"] == 3 and bilan["problemes"] == []
    assert (tmp_path / "runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst").exists()     # rien retiré
    index = DV.lire_index(tmp_path)
    entree = index["runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"]
    assert entree["tag"] == "coffre-local-bbo" and entree["piece"] == "bbo__2026-11-18__p1.tar"
    assert entree["sha256"] == hashlib.sha256(b"A" * 50).hexdigest()
    assert not list((tmp_path / "tmp").iterdir())
    # second passage : rien n'est renvoyé
    bilan2 = DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert bilan2["envoyes"] == 0 and len(gh.envois) == 3


def test_un_paquet_que_github_ne_restitue_pas_identique_n_entre_pas_a_l_index(tmp_path):
    _coffre(tmp_path)
    gh = FauxGitHub(digest_faux={"position__2026-11-18__p1.tar"})
    bilan = DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert bilan["problemes"][0]["raison"] == "EMPREINTE_DIFFERENTE_SUR_GITHUB"
    assert "runtime/coffre_certifie/local/shards/position/p.jsonl.zst" not in DV.lire_index(tmp_path)


def test_un_nom_qui_ressemble_a_un_secret_n_est_jamais_emballe(tmp_path):
    _ticks(tmp_path)
    d = tmp_path / "runtime/data/market_ticks/okx_public_ws/bbo/BTC-USDT-SWAP/shards"
    (d / "api_key.txt").write_text("x", encoding="utf-8")
    paquets = DV.paquets_des_ticks(tmp_path, limite_octets=10**9)
    assert not any("api_key" in f for p in paquets for f in p.fichiers)


def test_un_refus_pour_rythme_arrete_tout(tmp_path):
    _coffre(tmp_path)
    gh = FauxGitHub()
    essais = []

    def envoyer(tag, chemin):
        essais.append(chemin.name)
        raise RuntimeError("HTTP 403: secondary rate limit")

    gh.envoyer = envoyer
    bilan = DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert len(essais) == 1 and "rate limit" in bilan["arrete"]


def test_une_release_de_plus_de_1000_pieces_est_refusee_avant_tout_envoi(tmp_path):
    paquets = [DV.Paquet("coffre-local-bbo", f"bbo__x__p{i}.tar", ["f"], 1) for i in range(1001)]
    gh = FauxGitHub()
    bilan = DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp")
    assert gh.envois == [] and "1000" in bilan["arrete"]


def _en_ligne(tmp_path):
    _coffre(tmp_path)
    gh = FauxGitHub()
    stock = {}
    vrai_envoyer = gh.envoyer

    def envoyer(tag, chemin):
        stock[(tag, chemin.name)] = chemin.read_bytes()
        vrai_envoyer(tag, chemin)

    gh.envoyer = envoyer
    gh.telecharger_piece = lambda tag, nom, chemin: chemin.write_bytes(stock[(tag, nom)])
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    return gh, stock


def test_un_fichier_absent_du_disque_est_repris_depuis_github_a_l_identique(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    a = tmp_path / "runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"
    a.unlink()
    rendus = DV.restaurer(gh, tmp_path, ["runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"], tmp_path / "tmp")
    assert rendus == ["runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"] and a.read_bytes() == b"A" * 50
    assert not (tmp_path / "runtime/coffre_certifie/local/shards/bbo/b.jsonl.zst").with_suffix(".partiel").exists()
    assert not list((tmp_path / "tmp").iterdir())


def test_un_fichier_deja_present_n_est_pas_retelecharge(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    gh.telecharger_piece = lambda *a: (_ for _ in ()).throw(AssertionError("ne doit pas télécharger"))
    assert DV.restaurer(gh, tmp_path, ["runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"], tmp_path / "tmp") == []


def test_une_piece_abimee_n_est_jamais_rendue(tmp_path):
    gh, stock = _en_ligne(tmp_path)
    a = tmp_path / "runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"
    a.unlink()
    gh.telecharger_piece = lambda tag, nom, chemin: chemin.write_bytes(stock[(tag, nom)][:-1] + b"x")
    import pytest
    with pytest.raises(DV.PieceRefusee):
        DV.restaurer(gh, tmp_path, ["runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"], tmp_path / "tmp")
    assert not a.exists()


def test_un_fichier_inconnu_de_l_index_est_signale(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    import pytest
    with pytest.raises(KeyError):
        DV.restaurer(gh, tmp_path, ["runtime/coffre_certifie/local/shards/bbo/inconnu.jsonl.zst"], tmp_path / "tmp")


def test_une_piece_plus_grosse_que_la_limite_de_github_part_en_morceaux_et_revient_entiere(tmp_path):
    _coffre(tmp_path)
    gh = FauxGitHub()
    stock = {}
    vrai_envoyer = gh.envoyer

    def envoyer(tag, chemin):
        stock[(tag, chemin.name)] = chemin.read_bytes()
        vrai_envoyer(tag, chemin)

    gh.envoyer = envoyer
    gh.telecharger_piece = lambda tag, nom, chemin: chemin.write_bytes(stock[(tag, nom)])
    paquets = DV.paquets_du_coffre(tmp_path, limite_octets=10**9)
    bilan = DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp", limite_morceau=4000)
    assert bilan["problemes"] == [] and bilan["envoyes"] == 3
    noms = sorted(n for t, n in gh.envois if n.startswith("bbo__2026-11-18__p1.tar"))
    assert noms == ["bbo__2026-11-18__p1.tar.001", "bbo__2026-11-18__p1.tar.002", "bbo__2026-11-18__p1.tar.003"]
    assert all(len(stock[("coffre-local-bbo", n)]) <= 4000 for n in noms)
    # un second passage ne renvoie rien
    assert DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp", limite_morceau=4000)["deja"] == 3
    a = tmp_path / "runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"
    a.unlink()
    assert DV.restaurer(gh, tmp_path, ["runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"], tmp_path / "tmp") == [
        "runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"]
    assert a.read_bytes() == b"A" * 50 and not list((tmp_path / "tmp").iterdir())


def test_les_debuts_d_envoi_sont_espaces_sans_attendre_en_plus_apres_un_long_envoi(tmp_path):
    _coffre(tmp_path)
    gh, pauses, horloge = FauxGitHub(), [], [0.0]
    vrai_envoyer = gh.envoyer

    def envoyer(tag, chemin):                     # la 1re pièce met 40 s à partir, les autres 5 s
        horloge[0] += 40 if not gh.envois else 5
        vrai_envoyer(tag, chemin)

    def dormir(s):
        pauses.append(s)
        horloge[0] += s

    gh.envoyer = envoyer
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp",
                       pause_s=30, dormir=dormir, horloge=lambda: horloge[0])
    assert pauses == [25] and len(gh.envois) == 3


def test_l_index_lui_meme_est_publie_et_verifie(tmp_path):
    _coffre(tmp_path)
    gh = FauxGitHub()
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert DV.publier_index(gh, tmp_path) is True
    assert gh.envois[-1] == (DV.INDEX_TAG, "EN_LIGNE.ndjson")
    gh2 = FauxGitHub(digest_faux={"EN_LIGNE.ndjson"})
    assert DV.publier_index(gh2, tmp_path) is False


A = "runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"
B = "runtime/coffre_certifie/local/shards/bbo/b.jsonl.zst"
P = "runtime/coffre_certifie/local/shards/position/p.jsonl.zst"


def test_l_echantillon_reprend_des_pieces_entieres_et_le_note(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    v = DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    assert v["verifiees"] == 3 and v["ecarts"] == [] and DV.derniere_verification(tmp_path)["ecarts"] == []
    assert not list((tmp_path / "tmp").iterdir())


def test_rien_ne_part_sans_echantillon_verifie(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False)
    assert bilan["retires"] == 0 and "échantillon" in bilan["arrete"] and (tmp_path / A).exists()


def test_ce_qui_est_en_ligne_a_l_identique_part_avec_sa_preuve_et_les_familles_gardees_restent(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    plan = DV.retirer(gh, tmp_path, faire=False, garder=lambda source, groupe, jour: groupe == "position")
    assert sorted(x["chemin"] for x in plan["plan"]) == [A, B, "runtime/coffre_certifie/local/shards/bbo/c.jsonl.zst"]
    assert (tmp_path / A).exists()
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: groupe == "position")
    assert bilan["retires"] == 3 and not (tmp_path / A).exists() and (tmp_path / P).exists()
    preuves = [json.loads(x) for x in (tmp_path / DV.RETIRES).read_text(encoding="utf-8").splitlines()]
    assert {x["chemin"] for x in preuves} == {A, B, "runtime/coffre_certifie/local/shards/bbo/c.jsonl.zst"}
    assert all(len(x["sha256"]) == 64 and x["tag"] == "coffre-local-bbo" for x in preuves)


def test_un_fichier_modifie_depuis_l_envoi_reste(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    (tmp_path / A).write_bytes(b"autre")
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False)
    assert (tmp_path / A).exists() and any(r["chemin"] == A for r in bilan["gardes"])


def test_une_piece_dont_github_ne_montre_plus_la_meme_empreinte_garde_ses_fichiers(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    gh.releases["coffre-local-bbo"]["bbo__2026-11-18__p1.tar"]["digest"] = "sha256:" + "1" * 64
    DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False)
    assert (tmp_path / A).exists() and (tmp_path / B).exists()
    assert not (tmp_path / "runtime/coffre_certifie/local/shards/bbo/c.jsonl.zst").exists()


def test_le_labo_ramene_une_famille_et_un_jour(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False)
    rendus = DV.ramener(gh, tmp_path, [("coffre", "bbo", "2026-11-18")], tmp_path / "tmp")
    assert sorted(rendus) == [A, B] and (tmp_path / A).read_bytes() == b"A" * 50
    assert not (tmp_path / "runtime/coffre_certifie/local/shards/bbo/c.jsonl.zst").exists()


def test_la_reprise_lit_la_piece_une_seule_fois_sans_chercher_fichier_par_fichier(tmp_path, monkeypatch):
    gh, _ = _en_ligne(tmp_path)
    (tmp_path / A).unlink()
    (tmp_path / B).unlink()
    monkeypatch.setattr(tarfile.TarFile, "getmember", lambda *a, **k: (_ for _ in ()).throw(AssertionError("O(n²)")))
    assert sorted(DV.restaurer(gh, tmp_path, [A, B], tmp_path / "tmp")) == [A, B]
    assert DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)["ecarts"] == []


def _ajouter_shard(root: Path, fam: str, nom: str, ts: int, contenu: bytes) -> str:
    rel = f"runtime/coffre_certifie/local/shards/{fam}/{nom}"
    (root / rel).write_bytes(contenu)
    chemin_index = root / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index = json.loads(chemin_index.read_text(encoding="utf-8"))
    index["shards"].append({"famille": fam, "shard": rel, "sha256": hashlib.sha256(contenu).hexdigest(),
                            "octets": len(contenu), "ts_min_ms": ts, "jours": []})
    chemin_index.write_text(json.dumps(index), encoding="utf-8")
    return rel


def test_un_shard_ajoute_a_un_jour_deja_en_ligne_part_seul_dans_une_nouvelle_piece(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    _ajouter_shard(tmp_path, "bbo", "d.jsonl.zst", 1795000200000, b"D" * 50)
    bilan = DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert bilan["envoyes"] == 1 and gh.envois[-1] == ("coffre-local-bbo", "bbo__2026-11-18__p2.tar")
    assert DV.lire_index(tmp_path)[A]["piece"] == "bbo__2026-11-18__p1.tar"      # l'ancienne pièce n'a pas bougé


def test_apres_un_retrait_un_nouveau_shard_n_ecrase_jamais_la_piece_deja_en_ligne(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False)
    _ajouter_shard(tmp_path, "bbo", "d.jsonl.zst", 1795000200000, b"D" * 50)
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert ("coffre-local-bbo", "bbo__2026-11-18__p1.tar") not in gh.envois[3:]
    rendus = DV.ramener(gh, tmp_path, [("coffre", "bbo", "2026-11-18")], tmp_path / "tmp")
    assert sorted(rendus) == [A, B] and (tmp_path / A).read_bytes() == b"A" * 50


def test_un_nom_deja_inscrit_pour_d_autres_fichiers_n_est_jamais_reecrit(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    intrus = DV.Paquet("coffre-local-bbo", "bbo__2026-11-18__p1.tar", ["runtime/coffre_certifie/local/shards/bbo/c.jsonl.zst"], 50)
    bilan = DV.mettre_en_ligne(gh, tmp_path, [intrus], tmp_path / "tmp")
    assert bilan["envoyes"] == 0 and bilan["problemes"][0]["raison"] == "NOM_DEJA_INSCRIT_POUR_D_AUTRES_FICHIERS"
    assert len(gh.envois) == 3


def test_des_ticks_deja_en_ligne_ne_repartent_pas(tmp_path):
    _ticks(tmp_path)
    gh = FauxGitHub()
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert DV.paquets_des_ticks(tmp_path, limite_octets=10**9) == []


def test_les_ticks_ont_leur_propre_index_et_le_coffre_reste_leger(tmp_path):
    _coffre(tmp_path)
    _ticks(tmp_path)
    gh = FauxGitHub()
    paquets = DV.paquets_du_coffre(tmp_path, limite_octets=10**9) + DV.paquets_des_ticks(tmp_path, limite_octets=10**9)
    DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp")
    coffre = (tmp_path / DV.INDEX).read_text(encoding="utf-8")
    ticks = (tmp_path / DV.INDEX_TICKS).read_text(encoding="utf-8")
    assert "market_ticks" not in coffre and "coffre_certifie" not in ticks
    assert DV.paquets_des_ticks(tmp_path, limite_octets=10**9) == [] and DV.paquets_du_coffre(tmp_path, limite_octets=10**9) == []
    assert all(rel.startswith("runtime/data/market_ticks/") for rel in DV.lire_index(tmp_path, DV.INDEX_TICKS))


def test_un_echantillon_des_ticks_n_autorise_pas_le_retrait_du_coffre(tmp_path):
    gh, stock = _en_ligne(tmp_path)
    _ticks(tmp_path)
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1, index=DV.INDEX_TICKS)
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False)
    assert bilan["retires"] == 0 and "échantillon" in bilan["arrete"] and (tmp_path / A).exists()


def test_un_fichier_ouvert_par_un_lecteur_reste_et_les_autres_partent(tmp_path, monkeypatch):
    """Sous Windows, un fichier qu'un lecteur du labo tient ouvert ne s'efface pas (PermissionError) : il reste, la
    preuve le dit, et le retrait continue avec les autres au lieu de s'arrêter au milieu."""
    gh, _ = _en_ligne(tmp_path)
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    vrai_unlink = Path.unlink

    def unlink(self, *a, **k):
        if self.as_posix().endswith(A):
            raise PermissionError(32, "Le processus ne peut pas accéder au fichier")
        return vrai_unlink(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", unlink)
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: groupe == "position")
    assert (tmp_path / A).exists() and not (tmp_path / B).exists()
    assert bilan["retires"] == 2 and any(g["chemin"] == A and "ouvert" in g["motif"] for g in bilan["gardes"])
    preuves = [json.loads(x) for x in (tmp_path / DV.RETIRES).read_text(encoding="utf-8").splitlines()]
    assert [x.get("retrait_echoue") is not None for x in preuves if x["chemin"] == A] == [False, True]


class GitHubQuiRefuseLesDoublons(FauxGitHub):
    """Comme le vrai GitHub : un nom déjà pris dans une release est refusé (« asset under the same name already exists »)."""

    def envoyer(self, tag, chemin: Path):
        if chemin.name in self.releases.get(tag, {}):
            raise RuntimeError(f"HTTP 422: asset under the same name already exists: [{chemin.name}]")
        super().envoyer(tag, chemin)
        self.releases[tag][chemin.name]["id"] = len(self.envois)          # GitHub numérote chaque asset

    def renommer_piece(self, identifiant, nom):
        for pieces in self.releases.values():
            for ancien, asset in list(pieces.items()):
                if asset.get("id") == identifiant:
                    if nom in pieces:
                        raise RuntimeError(f"HTTP 422: asset under the same name already exists: [{nom}]")
                    pieces[nom] = pieces.pop(ancien)
                    return
        raise RuntimeError("asset introuvable")


def _deja_en_ligne_sans_index(root: Path, gh: FauxGitHub, digest: str | None = None) -> DV.Paquet:
    """15/12/2026 : un envoi coupé APRÈS que GitHub a reçu la pièce mais AVANT l'écriture de l'index (Python suspendu par
    la garde mémoire puis arrêté ; bbo__2026-11-09 à 16:10) laisse une pièce en ligne que l'index ne connaît pas."""
    (paquet,) = [p for p in DV.paquets_du_coffre(root, limite_octets=10**9) if p.nom.startswith("position__")]
    emballe = DV.emballer(root, paquet, root / "avant" / paquet.nom)
    gh.releases.setdefault(paquet.tag, {})[paquet.nom] = {"taille": emballe["taille"],
                                                          "digest": digest or "sha256:" + emballe["sha256"]}
    return paquet


def test_une_piece_deja_en_ligne_a_l_identique_mais_absente_de_l_index_est_inscrite_sans_renvoi(tmp_path):
    _coffre(tmp_path)
    gh = GitHubQuiRefuseLesDoublons()
    paquet = _deja_en_ligne_sans_index(tmp_path, gh)
    bilan = DV.mettre_en_ligne(gh, tmp_path, [paquet], tmp_path / "tmp")
    assert bilan["problemes"] == [] and bilan["repris"] == 1 and bilan["envoyes"] == 0
    assert gh.envois == []                                              # rien de renvoyé
    entree = DV.lire_index(tmp_path)["runtime/coffre_certifie/local/shards/position/p.jsonl.zst"]
    assert entree["piece"] == paquet.nom and entree["sha256"] == hashlib.sha256(b"P").hexdigest()
    assert not list((tmp_path / "tmp").iterdir())
    # au passage suivant, la pièce est « déjà » en ligne
    assert DV.mettre_en_ligne(gh, tmp_path, [paquet], tmp_path / "tmp")["deja"] == 1


def test_un_nom_pris_sur_github_par_un_autre_contenu_n_est_jamais_ecrase_ni_inscrit(tmp_path):
    _coffre(tmp_path)
    gh = GitHubQuiRefuseLesDoublons()
    paquet = _deja_en_ligne_sans_index(tmp_path, gh, digest="sha256:" + "1" * 64)
    bilan = DV.mettre_en_ligne(gh, tmp_path, [paquet], tmp_path / "tmp")
    assert bilan["envoyes"] == 0 and bilan["repris"] == 0
    assert bilan["problemes"][0]["raison"] == "NOM_PRIS_SUR_GITHUB_PAR_UN_AUTRE_CONTENU"
    assert gh.envois == [] and gh.releases[paquet.tag][paquet.nom]["digest"] == "sha256:" + "1" * 64
    assert "runtime/coffre_certifie/local/shards/position/p.jsonl.zst" not in DV.lire_index(tmp_path)


def test_les_ticks_listes_place_par_place_donnent_exactement_la_liste_complete(tmp_path):
    """15/12/2026 : la liste de TOUS les fichiers de ticks tenait 3,3 Go dans l'envoi lancé par le labo (garde mémoire en
    pause). Une place à la fois (une release par place) : mêmes paquets, même ordre, mémoire bornée par la plus grosse place."""
    _ticks(tmp_path)
    d = tmp_path / "runtime/data/market_ticks/gate_public_ws/trades/BTC_USDT/shards"
    d.mkdir(parents=True)
    (d / "ticks.1795000000000-1795000001000.1.jsonl.gz").write_bytes(b"gate")
    assert DV.places_des_ticks(tmp_path) == ["gate_public_ws", "okx_public_ws"]
    par_place = [p for place in DV.places_des_ticks(tmp_path) for p in DV.paquets_des_ticks(tmp_path, limite_octets=10**9,
                                                                                            places=[place])]
    assert sorted(par_place, key=lambda p: (p.tag, p.nom)) == DV.paquets_des_ticks(tmp_path, limite_octets=10**9)
    assert {p.tag for p in DV.paquets_des_ticks(tmp_path, places=["gate_public_ws"])} == {"ticks-locaux-gate_public_ws"}
    assert DV.places_des_ticks(tmp_path / "ailleurs") == []


def test_l_envoi_par_lots_additionne_les_bilans_et_publie_l_index_meme_si_tout_etait_deja_recu(tmp_path):
    _coffre(tmp_path)
    gh = GitHubQuiRefuseLesDoublons()
    repris = _deja_en_ligne_sans_index(tmp_path, gh)
    autres = [p for p in DV.paquets_du_coffre(tmp_path, limite_octets=10**9) if p.nom != repris.nom]
    lots = iter([("reprise", [repris]), ("coffre", autres)])
    vus = []
    bilan = DV.envoyer_par_lots(gh, tmp_path, lots, tmp_path / "tmp", dire=vus.append)
    assert bilan["paquets"] == 3 and bilan["envoyes"] == 2 and bilan["repris"] == 1 and bilan["problemes"] == []
    assert bilan["index_publie"] is True
    assert [n for t, n in gh.envois if t == DV.INDEX_TAG]                     # l'index est bien parti
    assert any(s.startswith("reprise : 1 paquets") for s in vus)


def test_l_envoi_par_lots_s_arrete_au_premier_refus_de_rythme(tmp_path):
    _coffre(tmp_path)

    class Refus(FauxGitHub):
        def envoyer(self, tag, chemin):
            raise RuntimeError("HTTP 403: You have exceeded a secondary rate limit")

    paquets = DV.paquets_du_coffre(tmp_path, limite_octets=10**9)
    bilan = DV.envoyer_par_lots(Refus(), tmp_path, iter([("a", paquets[:1]), ("b", paquets[1:])]), tmp_path / "tmp")
    assert bilan["arrete"] and bilan["paquets"] == 1                            # le lot « b » n'est même pas listé


def test_un_lot_fait_seulement_de_pieces_deja_recues_republie_quand_meme_l_index(tmp_path):
    _coffre(tmp_path)
    gh = GitHubQuiRefuseLesDoublons()
    repris = _deja_en_ligne_sans_index(tmp_path, gh)
    bilan = DV.envoyer_par_lots(gh, tmp_path, iter([("reprise", [repris])]), tmp_path / "tmp")
    assert bilan["repris"] == 1 and bilan["envoyes"] == 0 and bilan["index_publie"] is True
    assert (DV.INDEX_TAG, "EN_LIGNE.ndjson") in gh.envois


def test_le_retrait_des_ticks_laisse_les_fichiers_vivants_du_collecteur(tmp_path):
    """Question 1 de Grok (tâche M, 16/12/2026). ``paquets_des_ticks`` envoie TOUT le dossier d'un flux, y compris
    ``<flux>.current.jsonl`` (encore écrit), ``<flux>.manifest.json`` (réécrit depuis le disque) et un ``.tmp`` de
    rotation. Collecteur arrêté, ils sont en ligne à l'identique : les retirer ferait repartir le collecteur d'un
    fichier vide et réécrire un manifeste sans ces morceaux. Seuls partent les morceaux finis et leur fiche.

    18/12/2026 : le ``.tmp`` de rotation ne part même plus en copie (renommé entre la liste et l'emballage, il faisait
    tomber le paquet entier : ``test_donnees_vers_releases_tmp_des_collecteurs.py``). Il reste sur le disque, absent de
    l'index en ligne, donc le retrait ne le voit jamais."""
    d = tmp_path / "runtime/data/market_ticks/okx_public_ws/bbo/BTC-USDT-SWAP"
    (d / "shards").mkdir(parents=True)
    morceau = d / "shards" / "ticks.1795000000000-1795000001000.1.jsonl.gz"
    vivants = [d / "ticks.current.jsonl", d / "ticks.manifest.json",
               d / "shards" / "ticks.1795000002000-1795000003000.2.jsonl.gz.tmp"]
    for p, contenu in [(morceau, b"M" * 40), (d / "shards" / (morceau.name + ".manifest.json"), b"{}")] + \
                      [(v, b"V" * 30) for v in vivants]:
        p.write_bytes(contenu)
        os.utime(p, (1795000000, 1795000000))
    gh = FauxGitHub()
    stock = {}
    vrai_envoyer = gh.envoyer

    def envoyer(tag, chemin):
        stock[(tag, chemin.name)] = chemin.read_bytes()
        vrai_envoyer(tag, chemin)

    gh.envoyer = envoyer
    gh.telecharger_piece = lambda tag, nom, chemin: chemin.write_bytes(stock[(tag, nom)])
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1, index=DV.INDEX_TICKS)
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False, index=DV.INDEX_TICKS)
    assert not morceau.exists() and not (d / "shards" / (morceau.name + ".manifest.json")).exists()
    assert all(v.exists() for v in vivants) and bilan["retires"] == 2
    gardes = {g["chemin"]: g["motif"] for g in bilan["gardes"]}
    assert all("collecteur" in gardes[v.relative_to(tmp_path).as_posix()] for v in vivants[:2])
    tmp_rotation = vivants[2].relative_to(tmp_path).as_posix()
    assert tmp_rotation not in gardes and tmp_rotation not in DV.lire_index(tmp_path, DV.INDEX_TICKS)


class GitHubQuiGardeLesOctets(GitHubQuiRefuseLesDoublons):
    def __init__(self, **k):
        super().__init__(**k)
        self.octets: dict[str, bytes] = {}

    def envoyer(self, tag, chemin: Path):
        super().envoyer(tag, chemin)
        self.octets[chemin.name] = chemin.read_bytes()


def test_un_index_trop_gros_pour_github_est_publie_compresse_et_relu_identique(tmp_path, monkeypatch):
    """16/12/2026 10:52 : l'envoi s'est arrêté sur « HTTP 422 ... size must be less than 2147483648 » : l'index des ticks
    (742 pièces de plus de 20 000 fichiers, chacun avec chemin et sha256) pèse 2,3 Go. Au-delà d'un seuil, la copie EN
    LIGNE est compressée (zstd) et relue identique avant l'envoi ; l'index du PC ne change pas."""
    from compression import zstd

    _coffre(tmp_path)
    gh = GitHubQuiGardeLesOctets()
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    index = tmp_path / DV.INDEX
    avant = index.read_bytes()
    monkeypatch.setattr(DV, "INDEX_EN_LIGNE_MAX_OCTETS", len(avant) - 1)
    assert DV.publier_index(gh, tmp_path) is True
    pieces = gh.releases[DV.INDEX_TAG]
    assert "EN_LIGNE.ndjson.zst" in pieces and "EN_LIGNE.ndjson" not in pieces
    assert zstd.decompress(gh.octets["EN_LIGNE.ndjson.zst"]) == avant and index.read_bytes() == avant
    envois = len(gh.envois)
    assert DV.publier_index(gh, tmp_path) is True and len(gh.envois) == envois, "même index : rien de renvoyé"
    # l'index grandit : la nouvelle copie compressée prend le nom, l'ancienne reste en archive (rien n'est supprimé)
    with index.open("a", encoding="utf-8", newline="\n") as flux:
        flux.write('{"tag": "x", "piece": "y"}\n')
    assert DV.publier_index(gh, tmp_path) is True
    pieces = gh.releases[DV.INDEX_TAG]
    assert any(n.startswith("EN_LIGNE.ndjson.zst.archive-") for n in pieces)
    (envoye,) = [n for n in gh.octets if n.startswith("EN_LIGNE.ndjson.zst.pending-")]
    assert zstd.decompress(gh.octets[envoye]) == index.read_bytes()
    assert pieces["EN_LIGNE.ndjson.zst"]["digest"] == "sha256:" + hashlib.sha256(gh.octets[envoye]).hexdigest()


def test_un_index_encore_trop_gros_une_fois_compresse_n_est_pas_envoye(tmp_path, monkeypatch):
    """Plutôt qu'un refus de GitHub qui arrête tout l'envoi : « pas publié », dit au bilan."""
    _coffre(tmp_path)
    gh = GitHubQuiGardeLesOctets()
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_du_coffre(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    monkeypatch.setattr(DV, "INDEX_EN_LIGNE_MAX_OCTETS", 1)
    monkeypatch.setattr(DV, "GITHUB_PIECE_MAX_OCTETS", 1)
    envois = len(gh.envois)
    assert DV.publier_index(gh, tmp_path) is False and len(gh.envois) == envois
