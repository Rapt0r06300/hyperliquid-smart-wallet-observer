"""Florent, 10/12/2026 : « aucune donnée ne doit etre mit de coté, c'est juste un pont c'est tout tout doit passer du
coffre pour le labo ». ``tools/verifier_pont_du_labo.py`` le prouve sur le vrai coffre : chaque ligne d'un lot se
retrouve dans son pont, à son rang, octet pour octet, et rien de plus. Ces tests vérifient que la preuve sait aussi
DÉTECTER : une ligne retirée, ajoutée ou modifiée dans un pont (table re-signée, donc invisible au contrôle) est vue.
"""
from __future__ import annotations

#: 10/12/2026 — PONT DU LABO ABANDONNÉ (Florent : « laisse tomber l'idée du pont, revient à la normale »). Plus branché
#: sur ``coffre_tranches.flux`` ni produit par le Certificateur ; le labo relit les lots du coffre comme avant.
#: Le branchement retiré est gardé dans ``docs/audit/PONT_DU_LABO_ABANDONNE_20261210.patch``.
import pytest  # noqa: E402

pytestmark = pytest.mark.skip(reason="pont du labo abandonné le 10/12/2026 (décision de Florent)")

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools", RACINE / "tests"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import test_pont_du_labo as Aide  # noqa: E402
import verifier_pont_du_labo as V  # noqa: E402

from hl_observer.backtesting import pont_du_labo as P  # noqa: E402


def _coffre(tmp_path: Path) -> list[dict]:
    entrees = [Aide._shard(tmp_path, f"v{i}", graine=40 + i, famille=("bbo", "book_l2", "fills_forward")[i % 3])
               for i in range(3)]
    (tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps({"shards": entrees}), encoding="utf-8")
    assert P.construire_les_manquants(tmp_path, dire=lambda _t: None, travailleurs=1)["construits"] == 3
    return entrees


def test_un_pont_fidele_est_prouve_complet(tmp_path):
    _coffre(tmp_path)
    r = V.verifier(tmp_path, echantillon=10)
    assert r["tables"] == 3 and r["rangees"] == r["dans_les_trames"] > 9000
    assert r["lignes"] == r["vides"] + r["invalides"] + r["rangees"]
    assert (r["vides"], r["invalides"]) == (2 * 3, 4 * 3), "les pièges des lots d'essai : 2 blanches, 4 illisibles par lot"
    assert r["lots_compares"] == 3 and r["lots_differents"] == [] and r["complet"] is True


def _trafiquer(tmp_path: Path, entree: dict, changer) -> None:
    """Réécrit la première trame du pont avec ``changer(rangs, lignes)``, puis re-signe la table (contrôle valide)."""
    pont, table = P.chemins(tmp_path, entree["famille"], entree["sha256"])
    contenu = json.loads(table.read_text(encoding="ascii"))
    cadre = contenu["cadres"][0]
    donnees = pont.read_bytes()
    brut = P._decompresser(donnees[cadre[P._DEBUT]: cadre[P._DEBUT] + cadre[P._LONGUEUR]])
    n = cadre[P._N]
    rangs, lignes = list(P._rangs_depuis_octets(brut[: 8 * n])), brut[8 * n:].split(b"\n")
    rangs, lignes = changer(rangs, lignes)
    nouveau_brut = P._rangs_en_octets(rangs) + b"\n".join(lignes)
    nouvelle = P._compresser(nouveau_brut)
    import hashlib

    with pont.open("ab") as fh:
        debut = fh.tell()
        fh.write(nouvelle)
    cadre[P._DEBUT], cadre[P._LONGUEUR], cadre[P._N] = debut, len(nouvelle), len(rangs)
    cadre[P._SHA], cadre[P._BRUT] = hashlib.sha256(nouvelle).hexdigest(), len(nouveau_brut)
    Aide._table_resignee(table, lambda c: c.update(cadres=contenu["cadres"]))


def test_une_ligne_retiree_ajoutee_ou_modifiee_est_vue(tmp_path):
    entrees = _coffre(tmp_path)
    _trafiquer(tmp_path, entrees[0], lambda r, li: (r[1:], li[1:]))                                     # retirée
    _trafiquer(tmp_path, entrees[1], lambda r, li: (r + [10 ** 9], li + [b'{"coin":"BTC"}']))           # ajoutée
    _trafiquer(tmp_path, entrees[2], lambda r, li: (r, [li[0].replace(b"1", b"2", 1)] + li[1:]))         # modifiée
    r = V.verifier(tmp_path, echantillon=10)
    assert sorted(d["sha256"] for d in r["lots_differents"]) == sorted(e["sha256"] for e in entrees)
    assert r["complet"] is False


def test_la_preuve_lit_le_coffre_comme_le_labo_meme_en_fins_de_ligne_windows(tmp_path):
    """Lots du coffre en « \r\n » (35 % du vrai coffre le 10/12) : prouvés complets eux aussi."""
    lignes = Aide._lignes_bbo(2000, 5)
    entree = Aide._ecrire(tmp_path, "w", b"\r\n".join(lignes) + b"\r\n", famille="bbo")
    (tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps({"shards": [entree]}), encoding="utf-8")
    assert P.construire_les_manquants(tmp_path, dire=lambda _t: None, travailleurs=1)["construits"] == 1
    r = V.verifier(tmp_path, echantillon=8)
    assert r["complet"] is True and r["lignes_comparees"] == 2000


def _un_lot(tmp_path: Path, brut: bytes) -> dict:
    entree = Aide._ecrire(tmp_path, "un", brut, famille="bbo")
    (tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps({"shards": [entree]}), encoding="utf-8")
    return entree


def test_un_crlf_coupe_entre_deux_blocs_garde_les_rangs_exacts(tmp_path, monkeypatch):
    """Octet pour octet ET rang pour rang : un « \r\n » à cheval sur deux blocs ne doit pas créer de ligne en plus."""
    monkeypatch.setattr(P, "_BLOC", 7)
    _un_lot(tmp_path, b"\r\n".join(Aide._lignes_bbo(400, 8)) + b"\r\n")
    assert P.construire_les_manquants(tmp_path, dire=lambda _t: None, travailleurs=1)["construits"] == 1
    assert V.verifier(tmp_path, echantillon=8)["complet"] is True


def test_un_retour_chariot_final_ne_reste_pas_dans_la_derniere_ligne(tmp_path):
    _un_lot(tmp_path, b"\r\n".join(Aide._lignes_bbo(300, 9)) + b"\r")
    assert P.construire_les_manquants(tmp_path, dire=lambda _t: None, travailleurs=1)["construits"] == 1
    assert V.verifier(tmp_path, echantillon=8)["complet"] is True


def test_la_preuve_ne_depend_pas_de_la_decoupe_du_pont(tmp_path, monkeypatch):
    """Si la découpe du pont perdait une ligne sur cent, la preuve (qui lit le coffre comme le labo) le verrait."""
    vraie = P._lignes_en_octets

    def fautive(chemin):
        for k, ligne in enumerate(vraie(chemin)):
            if k % 100 != 37:
                yield ligne

    monkeypatch.setattr(P, "_lignes_en_octets", fautive)
    _un_lot(tmp_path, b"\n".join(Aide._lignes_bbo(500, 10)) + b"\n")
    assert P.construire_les_manquants(tmp_path, dire=lambda _t: None, travailleurs=1)["construits"] == 1
    r = V.verifier(tmp_path, echantillon=8)
    assert r["complet"] is False and len(r["lots_differents"]) == 1


def test_des_lignes_interverties_dans_le_pont_sont_vues(tmp_path):
    entree = _un_lot(tmp_path, b"\n".join(Aide._lignes_bbo(500, 12)) + b"\n")
    assert P.construire_les_manquants(tmp_path, dire=lambda _t: None, travailleurs=1)["construits"] == 1
    _trafiquer(tmp_path, entree, lambda r, li: (r[::-1], li))          # mêmes lignes, rangs échangés
    r = V.verifier(tmp_path, echantillon=8)
    assert r["complet"] is False and len(r["lots_differents"]) == 1
