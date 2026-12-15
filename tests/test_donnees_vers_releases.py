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
    assert bilan2["envoyes"] == 0 and bilan2["deja"] == 3 and len(gh.envois) == 3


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
