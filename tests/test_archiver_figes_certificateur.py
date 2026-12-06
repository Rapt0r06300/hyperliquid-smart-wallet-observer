"""Mise de côté des rubans FIGÉS déjà scellés, par le Certificateur, collecteurs en marche (5/12/2026).

Florent : « Tout doit passer par certification coffre fort.cmd implémente tout et fait tout ». Mesure du jour : les rubans
bruts de runtime/data font 76,4 Go dont 71,0 Go déjà scellés au coffre ; deux sont bloqués à la limite de NTFS
(trades depuis le 1/12). Règle d'archiver_tapes inchangée (contenu EXACT déjà scellé, même SHA-256) ; en plus, pendant
la collecte : seulement les rubans non modifiés depuis 10 min, revérifiés juste avant le déplacement, et un ruban tenu
ouvert reste en place en disant par qui. Le scelleur (--compresser) compresse ensuite ces archives sans perte.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "tools", RACINE / "src"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import archiver_tapes as A  # noqa: E402

VIEUX = time.time() - 3600


def _ruban(root: Path, nom: str, contenu: bytes, *, scelle: bool = True, vieux: bool = True) -> Path:
    p = root / "runtime" / "data" / nom
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(contenu)
    if vieux:
        os.utime(p, (VIEUX, VIEUX))
    if scelle:
        etat_p = root / A.ETAT_COFFRE
        etat_p.parent.mkdir(parents=True, exist_ok=True)
        etat = json.loads(etat_p.read_text(encoding="utf-8")) if etat_p.exists() else {}
        etat[str(Path("runtime") / "data" / nom)] = {"sha256": A._sha256(p), "taille": len(contenu), "batch": "lot"}
        etat_p.write_text(json.dumps(etat), encoding="utf-8")
    return p


def test_seuls_les_rubans_figes_et_scelles_quittent_data(tmp_path: Path) -> None:
    fige = _ruban(tmp_path, "copy_vault_trades_lane.jsonl", b'{"tid":1}\n' * 100)
    vivant = _ruban(tmp_path, "copy_vault_l2_lane.jsonl", b'{"l2":1}\n' * 100, vieux=False)
    jamais = _ruban(tmp_path, "vault_fills_poll.jsonl", b'{"f":1}\n' * 100, scelle=False)
    vide = _ruban(tmp_path, "copy_vault_bbo_lane.jsonl", b"")
    rap = A.archiver(tmp_path, figes_seulement=True, age_min_s=600)
    assert rap["deplaces"] == 1
    assert not fige.exists() and (Path(rap["dest"]) / fige.name).read_bytes() == b'{"tid":1}\n' * 100
    assert vivant.exists() and jamais.exists() and vide.exists(), "vivant, jamais scellé et vide restent en place"
    raisons = {r["fichier"]: r["raison"] for r in rap["retenus"]}
    assert raisons[vivant.name] == "ecrit_recemment" and raisons[jamais.name] == "jamais_certifie"


def test_un_ruban_modifie_pendant_la_verification_reste_en_place(tmp_path: Path, monkeypatch) -> None:
    p = _ruban(tmp_path, "copy_vault_candle_lane.jsonl", b'{"c":1}\n' * 50)
    vrai = A._sha256

    def sha_puis_ecriture(chemin: Path) -> str:
        resultat = vrai(chemin)
        if chemin == p:
            with open(p, "ab") as f:                      # un collecteur écrit juste après la vérification
                f.write(b'{"c":2}\n')
        return resultat

    monkeypatch.setattr(A, "_sha256", sha_puis_ecriture)
    rap = A.archiver(tmp_path, figes_seulement=True, age_min_s=600)
    assert rap["deplaces"] == 0 and p.exists() and p.read_bytes().endswith(b'{"c":2}\n')
    assert {r["fichier"]: r["raison"] for r in rap["retenus"]}[p.name] == "modifie_pendant_la_verification"


@pytest.mark.skipif(os.name != "nt", reason="verrou de partage Windows")
def test_un_ruban_tenu_ouvert_reste_en_place_et_on_dit_par_qui(tmp_path: Path) -> None:
    p = _ruban(tmp_path, "copy_vault_trades_lane.jsonl", b'{"tid":1}\n' * 10)
    with open(p, "rb"):                                   # comme l'affichage suspendu qui tient le vrai ruban
        rap = A.archiver(tmp_path, figes_seulement=True, age_min_s=600)
    assert rap["deplaces"] == 0 and p.exists()
    tenu = {r["fichier"]: r for r in rap["retenus"]}[p.name]
    assert tenu["raison"] == "tenu_ouvert" and str(os.getpid()) in tenu.get("par", ""), tenu


def test_le_mode_de_session_d_origine_ne_change_pas(tmp_path: Path) -> None:
    """LANCER_COLLECTEURS (collecteurs arrêtés) archive comme avant, même un ruban écrit il y a une seconde."""
    p = _ruban(tmp_path, "vault_fills_live.jsonl", b'{"a":1}\n', vieux=False)
    rap = A.archiver(tmp_path)
    assert rap["deplaces"] == 1 and not p.exists()


def test_le_certificateur_met_de_cote_les_rubans_figes_apres_le_scellement_puis_les_compresse() -> None:
    """5/12/2026 : APRÈS le scellement (un ruban figé dont le contenu vient d'être scellé est prêt), puis compressé sans
    perte dans le même passage (Florent : « déposer les données une fois prêtes, à la fin d'une session »)."""
    texte = (RACINE / "Certificateur Coffre Fort.cmd").read_text(encoding="utf-8", errors="replace")
    actives = [x.strip() for x in texte.splitlines() if x.lstrip().startswith('"%CV_PYTHON%"')]
    archive = next(i for i, x in enumerate(actives) if "tools\\archiver_tapes.py" in x)
    scellement = next(i for i, x in enumerate(actives) if "tools\\sceller_coffre_local.py" in x)
    assert "--figes-seulement" in actives[archive] and "--compresser" in actives[archive]
    assert archive > scellement and "--compresser" in actives[scellement]
