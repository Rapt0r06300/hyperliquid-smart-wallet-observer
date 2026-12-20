"""20/12/2026 — NOS TICKS NE QUITTENT LE DISQUE QUE S'ILS SONT AU DÉPÔT PRIVÉ.

Florent, 20/12 : « On doit libérer le disque c'est pour ça que je te demande d'envoyer toutes nos datas … sur github
privé », puis, à la question du retrait des ticks : « Je te laisse tout choisir ne me pose pas de questions ».

Les ticks envoyés avant le 18/12 sont au dépôt PUBLIC (``ticks-locaux-<place>``) ; la copie public → privé les recopie
sous le même nom dans ``<release>.prive`` (reçus ``COPIE_PUBLIC_PRIVE.ndjson``), mais l'index pointe encore le public.
Retirer un tick dont la seule copie est publique ferait du dépôt public sa seule copie. Avec ``prive_seulement`` (le
retrait des ticks) :
- une pièce déjà au privé part comme avant ;
- une pièce au public ne part que si un reçu de copie la place au privé, à la même empreinte pour chaque morceau, que
  GitHub y montre cette empreinte, et la relecture entière se fait DEPUIS le privé ;
- sinon le fichier reste sur le PC, et c'est dit."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_nos_donnees_au_depot_prive as T  # noqa: E402

DV, CEL = T.DV, T.CEL


def _deux_ticks(tmp_path):
    """A part au public (ancien envoi), B au privé ; échantillon complet sans écart."""
    public = T.FauxDepot(None)
    T._poser(tmp_path, T.A, b"A" * 40)
    DV.mettre_en_ligne(public, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    public.depot = CEL.DEPOT
    T._poser(tmp_path, T.B, b"B" * 30)
    prive = T.FauxDepot(CEL.DEPOT_PRIVE)
    gh = T._routeur(public, prive)
    assert DV.mettre_en_ligne(gh, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9),
                              tmp_path / "tmp")["envoyes"] == 1
    v = DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1, index=DV.INDEX_TICKS)
    assert v["verifiees"] == 2 and v["ecarts"] == []
    (tag, nom), = [k for k in public.stock]
    return public, prive, gh, tag, nom


def _copier_au_prive(tmp_path, public, prive, tag, nom, *, digest=None, poser=True):
    dst = f"{tag}.prive"
    b = public.stock[(tag, nom)]
    vrai = public.releases[tag][nom]["digest"]
    if poser:
        prive.releases.setdefault(dst, {})[nom] = {"taille": len(b), "digest": vrai, "id": 99}
        prive.stock[(dst, nom)] = b
    recus = tmp_path / DV.COPIES_AU_PRIVE
    recus.parent.mkdir(parents=True, exist_ok=True)
    with open(recus, "a", encoding="utf-8") as f:
        f.write(json.dumps({"mode": "meme", "src": tag, "nom": nom, "dst": dst, "digest": digest or vrai,
                            "taille": len(b), "copie_le": "2026-12-20T05:00:00+01:00"}) + "\n")
    return dst


def _retirer(gh, tmp_path, **kw):
    return DV.retirer(gh, tmp_path, faire=True, garder=lambda *_a: False, index=DV.INDEX_TICKS,
                      dossier_tmp=tmp_path / "tmp", **kw)


def test_un_tick_seulement_au_public_reste_sur_le_pc_et_celui_du_prive_part(tmp_path) -> None:
    _public, _prive, gh, _tag, _nom = _deux_ticks(tmp_path)
    r = _retirer(gh, tmp_path, prive_seulement=True)
    assert r["arrete"] is None and r["retires"] == 1
    assert (tmp_path / T.A).exists() and not (tmp_path / T.B).exists()
    assert any(g["chemin"] == T.A and "privé" in g["motif"] for g in r["gardes"])


def test_un_tick_copie_au_prive_part_et_sa_relecture_se_fait_depuis_le_prive(tmp_path) -> None:
    public, prive, gh, tag, nom = _deux_ticks(tmp_path)
    dst = _copier_au_prive(tmp_path, public, prive, tag, nom)
    public.stock.clear()                                    # plus rien de lisible au public : la relecture vient du privé
    r = _retirer(gh, tmp_path, prive_seulement=True)
    assert r["arrete"] is None and r["retires"] == 2
    assert not (tmp_path / T.A).exists() and not (tmp_path / T.B).exists()
    preuves = [json.loads(x) for x in (tmp_path / DV.RETIRES).read_text(encoding="utf-8").splitlines()]
    assert [p.get("lu_au") for p in preuves if p["chemin"] == T.A] == [dst]


@pytest.mark.parametrize("cas", ["empreinte_du_recu_differente", "absente_au_prive"])
def test_un_recu_douteux_ne_suffit_pas(tmp_path, cas) -> None:
    public, prive, gh, tag, nom = _deux_ticks(tmp_path)
    if cas == "empreinte_du_recu_differente":
        _copier_au_prive(tmp_path, public, prive, tag, nom, digest="sha256:" + "0" * 64)
    else:
        _copier_au_prive(tmp_path, public, prive, tag, nom, poser=False)
    r = _retirer(gh, tmp_path, prive_seulement=True)
    assert (tmp_path / T.A).exists() and r["retires"] == 1


def test_sans_prive_seulement_le_retrait_ne_change_pas(tmp_path) -> None:
    _public, _prive, gh, _tag, _nom = _deux_ticks(tmp_path)
    r = _retirer(gh, tmp_path)
    assert r["retires"] == 2 and not (tmp_path / T.A).exists()


@pytest.mark.parametrize("seulement, attendu", [("ticks", True), ("coffre", False), ("tiers", False)])
def test_le_main_ne_demande_le_prive_que_pour_les_ticks(tmp_path, monkeypatch, seulement, attendu) -> None:
    vus = []
    monkeypatch.setattr(DV, "retirer", lambda gh, root, **kw: vus.append(kw.get("prive_seulement", False))
                        or {"arrete": "test", "plan": [], "gardes": [], "retires": 0, "octets": 0})
    monkeypatch.setattr(DV, "client_github", lambda *a, **k: object())
    DV.main(["--retirer", "--seulement", seulement, "--racine", str(tmp_path)])
    assert vus == [attendu]


def test_la_copie_et_le_retrait_lisent_les_memes_recus() -> None:
    sys.path.insert(0, str(T.REPO / "tools"))
    import copier_public_vers_prive as C

    assert C.RECUS == DV.COPIES_AU_PRIVE
