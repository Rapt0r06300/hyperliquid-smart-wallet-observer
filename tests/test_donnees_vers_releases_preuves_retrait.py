"""Une preuve de retrait doit couvrir l'index et les pièces réellement utilisés."""

import hashlib
import json

import donnees_vers_releases as DV

A = "runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"


def _en_ligne(root):
    stock = {}

    class GitHub:
        def pieces(self, tag):
            return {nom: {"digest": "sha256:" + hashlib.sha256(data).hexdigest()}
                    for (t, nom), data in stock.items() if t == tag} or None

        def creer_release(self, *args):
            pass

        def envoyer(self, tag, chemin):
            stock[(tag, chemin.name)] = chemin.read_bytes()

        def telecharger_piece(self, tag, nom, chemin):
            chemin.write_bytes(stock[(tag, nom)])

    shards = []
    for nom, jour, contenu in (("a", 1795000000000, b"A"), ("b", 1795000000000, b"B"),
                               ("c", 1795090000000, b"C")):
        rel = f"runtime/coffre_certifie/local/shards/bbo/{nom}.jsonl.zst"
        chemin = root / rel
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(contenu)
        shards.append({"famille": "bbo", "shard": rel, "sha256": hashlib.sha256(contenu).hexdigest(),
                       "octets": len(contenu), "ts_min_ms": jour, "jours": []})
    (root / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")
    gh = GitHub()
    bilan = DV.mettre_en_ligne(gh, root, DV.paquets_du_coffre(root, limite_octets=10**9), root / "tmp")
    assert not bilan["problemes"]
    return gh, stock


def test_un_echantillon_sans_rapport_n_autorise_aucun_retrait(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    chemin = tmp_path / DV.VERIFICATIONS
    preuve = json.loads(chemin.read_text(encoding="utf-8").splitlines()[-1])
    preuve["pieces"] = ["coffre-local-autre/inconnue.tar"] * 3
    chemin.write_text(json.dumps(preuve) + "\n", encoding="utf-8")
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda *_: False)
    assert bilan["arrete"] and bilan["retires"] == 0 and (tmp_path / A).exists()


def test_un_index_modifie_invalide_la_preuve_de_retrait(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    chemin = tmp_path / DV.INDEX
    lignes = [json.loads(x) for x in chemin.read_text(encoding="utf-8").splitlines()]
    lignes[0]["fichiers"][0]["sha256"] = "0" * 64
    chemin.write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda *_: False)
    assert bilan["arrete"] and bilan["retires"] == 0 and (tmp_path / A).exists()


def test_une_piece_non_echantillonnee_doit_contenir_chaque_fichier(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    chemin = tmp_path / DV.INDEX
    lignes = [json.loads(x) for x in chemin.read_text(encoding="utf-8").splitlines()]
    piece = next(x for x in lignes if x["piece"] == "bbo__2026-11-18__p1.tar")
    fantome = "runtime/coffre_certifie/local/shards/bbo/fantome.jsonl.zst"
    contenu = b"absent de la piece distante"
    (tmp_path / fantome).write_bytes(contenu)
    piece["fichiers"].append({"chemin": fantome, "sha256": hashlib.sha256(contenu).hexdigest(),
                             "octets": len(contenu)})
    chemin.write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    echantillon = DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=0.01, graine=0)
    assert not echantillon["ecarts"]
    preuve = DV.derniere_verification(tmp_path)
    assert "coffre-local-bbo/bbo__2026-11-18__p1.tar" not in preuve["pieces"]
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: jour != "2026-11-18")
    assert bilan["retires"] == 0 and (tmp_path / A).exists() and (tmp_path / fantome).exists()
    assert any("pièce" in x["motif"] for x in bilan["gardes"])


def test_une_piece_corrompue_au_telechargement_reste_sur_le_disque(tmp_path):
    gh, _ = _en_ligne(tmp_path)
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1)
    gh.telecharger_piece = lambda tag, nom, chemin: chemin.write_bytes(b"corrompu")
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda *_: False)
    assert bilan["retires"] == 0 and (tmp_path / A).exists()
    assert any("pièce non vérifiée" in x["motif"] for x in bilan["gardes"])
