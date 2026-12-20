from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from suivi_labo_clair_dot import estimation_tranches


def test_eta_suffisamment_de_tranches_mesurees():
    r=[(0,144,264),(60,145,264),(120,146,264)]
    assert estimation_tranches(r, 125) == (120-60, 7135, "mesure")


def test_eta_refuse_attente_et_changement_de_plan():
    r=[(0,144,264),(60,145,264),(120,146,264)]
    assert estimation_tranches(r, 400)[1] is None
    assert estimation_tranches(r+[(121,1,77)], 125)[1] is None
    assert estimation_tranches(r, 125, attente=True)[1] is None


def test_eta_non_final_avec_derniere_tranche_encore_en_cours():
    r=[(0,262,264),(60,263,264),(120,264,264)]
    assert estimation_tranches(r, 125)[1] == 55


def test_eta_refuse_un_debit_instable():
    r=[(0,144,264),(1,145,264),(120,146,264)]
    assert estimation_tranches(r, 125)[1] is None

def test_lecture_bornee_ne_perd_pas_la_derniere_phase(tmp_path):
    from suivi_labo_clair_dot import instantane_journal
    p=tmp_path/"labo.log"
    p.write_bytes(b"X"*300000+b"\nPHASE 1\n[146/264] carnet\nraison : attente fichier\n")
    d=instantane_journal(p)
    assert d["phase"].startswith("1")
    assert d["tranche"] == (146,264)
    assert d["cles"]["raison"] == "attente fichier"


def test_suffixe_incomplet_ne_remplace_pas_tranche_validee(tmp_path):
    from suivi_labo_clair_dot import instantane_journal
    p=tmp_path/"labo.log"
    p.write_bytes(b"PHASE 1\n[145/264] carnet\n[146/264] incomplet")
    assert instantane_journal(p)["tranche"] == (145,264)
