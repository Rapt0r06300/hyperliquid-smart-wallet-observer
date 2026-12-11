"""Bilan de fin de passage du Certificateur (5/12/2026).

Florent : « le certificateur ne dois pas tourner en boucle ! Il doit faire une passe entière avec tous les autres cmd
et s'arrêter proprement quand tout est mis dans le coffre fort ». Le lanceur s'arrêtait déjà après une passe, mais
sans dire ce qui était au coffre, compressé ou encore à faire : la fenêtre se fermait sur un verdict d'une ligne.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import bilan_certificateur as B  # noqa: E402


def _coffre(root: Path) -> None:
    coffre = root / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    shards = [{"shard": "a.jsonl.gz", "famille": "bbo", "octets": 3_000_000_000},
              {"shard": "b.jsonl.gz", "famille": "trades_marche", "octets": 1_000_000_000},
              {"shard": "c.jsonl.zst", "famille": "bbo", "octets": 500_000_000, "compression": {"format": "zstd"}}]
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")
    (coffre / "ZSTD_DERNIER_PASSAGE.json").write_text(json.dumps(
        {"statut": "TERMINE", "convertis": 1, "octets_avant": 600_000_000, "octets_apres": 500_000_000,
         "ecartes": {"trop_recent": 2}, "restants": 0, "duree_s": 42.0}), encoding="utf-8")


def test_le_bilan_dit_ce_qui_est_au_coffre_compresse_et_a_faire(tmp_path: Path) -> None:
    _coffre(tmp_path)
    lignes: list[str] = []
    resume = B.bilan(tmp_path, codes={
        "rattrapage": "0", "preuves": "0", "scellement": "0", "zstd": "0",
        "derives": "0", "catalogue": "0",
    }, dire=lignes.append)
    texte = "\n".join(lignes)
    assert resume["fragments"] == 3 and resume["zstd"] == 1 and resume["gzip"] == 2
    assert "3 fragments" in texte and "1 en zstd" in texte and "2 encore en gzip" in texte
    assert "0,10 Go gagnés" in texte and "trop_recent 2" in texte
    assert "PASSAGE TERMINÉ" in texte and "Tu peux fermer" in texte


def test_un_passage_incomplet_le_dit_et_ne_pretend_pas_avoir_fini(tmp_path: Path) -> None:
    _coffre(tmp_path)
    lignes: list[str] = []
    resume = B.bilan(tmp_path, codes={"scellement": "4", "zstd": "saute"}, dire=lignes.append)
    texte = "\n".join(lignes)
    assert resume["complet"] is False
    assert "INCOMPLET" in texte and "scellement : code 4" in texte and "zstd : saute" in texte
    assert "PASSAGE TERMINÉ" not in texte


def test_un_coffre_absent_ne_fait_pas_planter_le_bilan(tmp_path: Path) -> None:
    lignes: list[str] = []
    resume = B.bilan(tmp_path, codes={}, dire=lignes.append)
    assert resume["fragments"] == 0 and any("index du coffre absent" in x for x in lignes)
    assert resume["complet"] is False and resume["index_valide"] is False


def test_aucun_code_et_index_invalide_ne_peuvent_conclure_un_passage(tmp_path: Path) -> None:
    _coffre(tmp_path)
    lignes: list[str] = []
    resume = B.bilan(tmp_path, codes={}, dire=lignes.append)
    assert resume["complet"] is False
    assert set(resume["etapes_absentes"]) == set(B.OBLIGATOIRES)
    index = tmp_path / B.INDEX
    index.write_text(json.dumps({"shards": [{"famille": "bbo"}]}), encoding="utf-8")
    resume = B.bilan(tmp_path, codes={key: "0" for key in B.OBLIGATOIRES}, dire=lignes.append)
    assert resume["index_valide"] is False and resume["complet"] is False


def test_echec_des_preuves_bloque_le_verdict_meme_si_le_scellement_est_ok(tmp_path: Path) -> None:
    _coffre(tmp_path)
    codes = {key: "0" for key in B.OBLIGATOIRES}
    codes["preuves"] = "9"
    resume = B.bilan(tmp_path, codes=codes, dire=lambda _line: None)
    assert resume["complet"] is False
    assert resume["etapes_en_echec"] == ["preuves"]


def test_etape_optionnelle_desactivee_est_affichee_sans_etre_confondue_avec_un_echec(tmp_path: Path) -> None:
    _coffre(tmp_path)
    codes = {key: "0" for key in B.OBLIGATOIRES}
    codes["externes"] = "non_applicable"
    lignes: list[str] = []
    resume = B.bilan(tmp_path, codes=codes, dire=lignes.append)
    assert resume["complet"] is True
    assert any("externes : non_applicable" in line for line in lignes)


def test_le_certificateur_affiche_le_bilan_puis_attend_avant_de_se_fermer() -> None:
    texte = (RACINE / "Certificateur Coffre Fort.cmd").read_text(encoding="utf-8", errors="replace")
    appel = texte.find("tools\\bilan_certificateur.py")
    assert appel != -1 and appel < texte.find('EXIT completion "certification-finished"')
    fin = texte[appel:texte.find('EXIT completion "certification-finished"')]
    assert "CV_NO_PAUSE" in fin and "pause" in fin, "la fenêtre attend qu'on lise le bilan (sauf appel automatique)"


def test_le_bilan_donne_la_duree_reelle_de_chaque_etape_du_passage(tmp_path) -> None:
    """5/12/2026 (audit de vitesse) : chaque étape mesurée, lue dans le journal du lanceur, pour ce passage seulement."""
    import bilan_certificateur as B

    journal = tmp_path / B.JOURNAL_LANCEUR
    journal.parent.mkdir(parents=True)
    lignes = [
        ('05/12/2026 10:00:00,10', 'START', 'preflight', 'certification-request'),
        ('05/12/2026 10:05:00,00', 'RESULT', 'rattrapage', 'rattrapage_complet.py'),   # passage précédent
        ('05/12/2026 17:41:01,25', 'START', 'preflight', 'certification-request'),
        ('05/12/2026 17:41:06,35', 'RESULT', 'morcellement', 'garde_morcellement.py'),
        ('05/12/2026 21:11:06,35', 'RESULT', 'rattrapage', 'rattrapage_complet.py'),
        ('06/12/2026 00:31:06,35', 'RESULT', 'certification', 'sceller_coffre_local.py'),
    ]
    journal.write_text("".join(f'timestamp_local="{t}" event="{e}" phase="{p}" operation="{o}" exit_code="0"\n'
                               for t, e, p, o in lignes), encoding="utf-8")
    durees = B.durees_des_etapes(tmp_path)
    assert durees == [("morcellement", 5.1), ("rattrapage", 12600.0), ("certification", 12000.0)]
    dits: list[str] = []
    B.bilan(tmp_path, codes={"scellement": "0"}, dire=dits.append)
    texte = "\n".join(dits)
    assert "rattrapage 3 h 30" in texte and "certification 3 h 20" in texte
