"""Étape « 3ter » du Certificateur : les données DÉRIVÉES dont le labo a besoin sont déposées dans le coffre (4/12/2026).

Florent, le 4/12/2026 : « Toutes les données du dépôt doivent passer par le certificateur afin d'être déposées
correctement dans le coffre fort » et « Le certificateur est l'outil maître des données qui vont dans le coffre il doit
s'occuper de toutes les données ». Les barres à la minute (nos fragments et l'historique externe), le funding horaire et
le cache du banc des hypothèses étaient écrits HORS du coffre par les outils du labo : désormais seul le Certificateur
les dépose, sous son verrou, dans ``runtime/coffre_certifie/derives/`` ; le labo ne fait que les lire.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import catalogue_labo  # noqa: E402
import coffre_derives as D  # noqa: E402


def test_les_anciens_dossiers_sont_adoptes_dans_le_coffre_sans_rien_ecraser(tmp_path: Path) -> None:
    ancien = tmp_path / "runtime" / "research_lab" / "magasin_barres" / "flux"
    ancien.mkdir(parents=True)
    (ancien / "a.npz").write_bytes(b"barres")
    cache = tmp_path / "runtime" / "research_lab" / "banc_hypotheses"
    cache.mkdir(parents=True)
    (cache / "CACHE_MINUTES.npz").write_bytes(b"cache")
    (cache / "REGISTRE.jsonl").write_text("{}\n", encoding="utf-8")
    bilan = D.adopter_les_anciens(tmp_path, dire=lambda _t: None)
    assert (tmp_path / D.DERIVES / "magasin_barres" / "flux" / "a.npz").read_bytes() == b"barres"
    assert (tmp_path / D.DERIVES / "banc_hypotheses" / "CACHE_MINUTES.npz").read_bytes() == b"cache"
    assert (cache / "REGISTRE.jsonl").is_file(), "le registre du banc est un RÉSULTAT, pas une donnée : il reste où il est"
    assert "déplacé dans le coffre" in (tmp_path / "runtime" / "research_lab" / "magasin_barres_DEPLACE_DANS_LE_COFFRE.txt"
                                        ).read_text(encoding="utf-8")
    assert len(bilan["adoptes"]) == 2
    # un ancien dossier réapparu alors que le coffre a déjà le sien : rien n'est écrasé, c'est dit
    ancien.mkdir(parents=True)
    (ancien / "b.npz").write_bytes(b"autre")
    bilan = D.adopter_les_anciens(tmp_path, dire=lambda _t: None)
    assert bilan["laisses"] and (ancien / "b.npz").is_file() and not (tmp_path / D.DERIVES / "magasin_barres" / "flux" / "b.npz").exists()


def test_l_etape_travaille_sous_le_verrou_du_certificateur_et_ecrit_son_index(tmp_path: Path) -> None:
    faits = []

    def produire(racine: Path, dire) -> dict:
        (racine / D.DERIVES / "magasin_barres" / "flux").mkdir(parents=True, exist_ok=True)
        (racine / D.DERIVES / "magasin_barres" / "flux" / "x.npz").write_bytes(b"12345")
        (racine / D.DERIVES / "magasin_barres" / "flux" / "x.npz.receipt.json").write_text("{}\n", encoding="utf-8")
        faits.append("produit")
        return {"nouveaux": 1}

    verrou = tmp_path / D.VERROU
    verrou.parent.mkdir(parents=True)
    verrou.write_text(json.dumps({"pid": os.getppid(), "ts": 1e12}), encoding="utf-8")
    assert D.deposer(tmp_path, producteurs=[("barres de nos fragments", produire)], dire=lambda _t: None)["statut"] == "VERROU_PRIS"
    assert not faits, "un autre écrivain tient le coffre : rien n'est fait"
    verrou.unlink()
    bilan = D.deposer(tmp_path, producteurs=[("barres de nos fragments", produire)], dire=lambda _t: None)
    assert bilan["statut"] == "TERMINE" and faits == ["produit"] and not verrou.exists(), "verrou rendu"
    index = json.loads((tmp_path / D.INDEX).read_text(encoding="utf-8"))
    entree = index["tiroirs"]["magasin_barres"]
    assert entree["fichiers"] == 1 and entree["octets"] == 5 and entree["origine"] == "ALINA (dérivé du coffre LOCAL)"
    assert entree["recus"] == 1 and entree["octets_recus"] == 4, "les reçus sont inventoriés à part des tableaux dérivés"


def test_le_catalogue_du_labo_inscrit_le_tiroir_des_derives(tmp_path: Path) -> None:
    (tmp_path / D.DERIVES / "magasin_barres" / "flux").mkdir(parents=True)
    (tmp_path / D.DERIVES / "magasin_barres" / "flux" / "x.npz").write_bytes(b"1")
    D.ecrire_l_index(tmp_path)
    catalogue = catalogue_labo.construire(tmp_path)
    derives = [e for e in catalogue["familles"] if e["tiroir"] == "DERIVES"]
    assert derives and derives[0]["famille"] == "derives/magasin_barres" and "Certificateur" in derives[0]["ou"]
    coffre = tmp_path / "runtime" / "coffre_certifie"
    (coffre / "COFFRE_INDEX.json").write_text(json.dumps({"tiers": {"LOCAL": {}}}), encoding="utf-8")
    assert catalogue_labo.inscrire_tiroir_derives(tmp_path) is True
    tiers = json.loads((coffre / "COFFRE_INDEX.json").read_text(encoding="utf-8"))["tiers"]
    assert "LOCAL" in tiers and tiers["DERIVES"]["index"].endswith("DERIVES_INDEX.json")


@pytest.mark.parametrize("mode", ["exception", "budget", "partiel"])
def test_un_producteur_en_echec_ou_partiel_bloque_l_admission_du_labo(tmp_path: Path, mode: str) -> None:
    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    (coffre / "COFFRE_INDEX.json").write_text(json.dumps({"tiers": {"LOCAL": {}}}), encoding="utf-8")

    def produire(_racine: Path, _dire):
        if mode == "exception":
            raise OSError("source indisponible")
        if mode == "budget":
            return {"shards": 1, "nouveaux": 0, "deja_faits": 0, "arret": "mémoire insuffisante"}
        return {"shards": 2, "nouveaux": 1, "deja_faits": 0}

    bilan = D.deposer(tmp_path, producteurs=[("dérivés tests", produire)], dire=lambda _t: None)
    assert bilan["statut"] == "INCOMPLET"
    index = json.loads((tmp_path / D.INDEX).read_text(encoding="utf-8"))
    assert index["statut"] == "INCOMPLET" and index["incomplets"]
    catalogue = catalogue_labo.construire(tmp_path)
    assert catalogue["admission_labo_derives"] == "BLOQUEE"
    assert catalogue_labo.main(["--root", str(tmp_path)]) == 2
    index_coffre = json.loads((coffre / "COFFRE_INDEX.json").read_text(encoding="utf-8"))
    assert index_coffre["tiers"]["DERIVES"]["admission_labo"] == "BLOQUEE"


# 12/12/2026 — le Certificateur appelle l'étape avec --jusqu-au-bout : « chaque producteur va jusqu'à sa fin » (5/12).
# Le plafond de 80 fichiers neufs par famille et par passage (4/12) la coupait quand même : le magasin des cotations du
# labo n'avait transformé que 910 des ~6 800 fragments bbo (8 jours sur ~45), il en arrive 300 à 500 par jour : il ne
# rattrapait jamais, et le banc ne pouvait juger ses 113 gelées que sur 6 à 8 jours troués.
def test_la_passe_jusqu_au_bout_ne_plafonne_aucun_producteur(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recus: list[object] = []

    def producteurs(_fin: float, maximum: int | None = D.MAX_PAR_FAMILLE):
        recus.append(maximum)
        return []

    monkeypatch.setattr(D, "producteurs_du_certificateur", producteurs)
    D.deposer(tmp_path, jusqu_au_bout=True, dire=lambda _t: None)
    D.deposer(tmp_path, dire=lambda _t: None)
    assert recus == [None, D.MAX_PAR_FAMILLE]


def test_l_option_jusqu_au_bout_arrive_jusqu_a_l_etape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    appels: list[dict[str, object]] = []

    def deposer(racine: Path, **options: object) -> dict[str, object]:
        appels.append(options)
        return {"statut": "TERMINE"}

    monkeypatch.setattr(D, "deposer", deposer)
    assert D.main(["--root", str(tmp_path), "--jusqu-au-bout"]) == 0
    assert D.main(["--root", str(tmp_path)]) == 0
    assert [a.get("jusqu_au_bout") for a in appels] == [True, False]


def test_nos_barres_transmettent_le_plafond_a_chaque_famille(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    import magasin_barres as mb

    vus: list[object] = []

    def faux(*_a: object, maximum: int | None = None, **_k: object) -> dict[str, int]:
        vus.append(maximum)
        return {"nouveaux": 0}

    for nom in ("produire_carnet", "produire_flux", "produire_etats", "produire_secondes", "produire_evenements"):
        monkeypatch.setattr(mb, nom, faux)
    for maximum in (None, 7):
        vus.clear()
        nos_barres = dict(D.producteurs_du_certificateur(time.monotonic() + 600, maximum=maximum))["barres de nos fragments"]
        nos_barres(tmp_path, lambda _t: None)
        assert vus and set(vus) == {maximum}
