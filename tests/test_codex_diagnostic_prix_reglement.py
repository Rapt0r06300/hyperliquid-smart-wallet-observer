import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import codex_diagnostic_prix_reglement as diagnostic  # noqa: E402


def ligne(event, recu, prix="0.2355", taux="0.0000125", coin="UMA"):
    return {"symbol": coin, "event_time": event, "received_time": recu,
            "index_price": prix, "funding_rate": taux}


def test_separe_evenement_et_reception_sans_inventer_le_reglement():
    resultat = diagnostic.resumer([
        ligne(99, 99_000_001), ligne(100, 100_000_001), ligne(101, 101_000_000),
        ligne(98, 102_000_000), ligne(100, 100_000_000, coin="BTC"),
    ], "UMA", 100)
    assert resultat["dernier_recu_a_temps"]["event_ms"] == 99
    assert resultat["premier_evenement_apres"]["event_ms"] == 101
    assert resultat["prix_exact_de_reglement_prouve"] is False
    assert resultat["preuve_economique"] is False


@pytest.mark.parametrize("prix", [None, "NaN", "Infinity", "-1", True, "invalide"])
def test_prix_invalide_reste_inconnu(prix):
    resultat = diagnostic.resumer([ligne(100, 100_000_000, prix)], "UMA", 100)
    assert resultat["dernier_recu_a_temps"] is None
    assert resultat["observations_invalides"] == 1


def test_doublon_contradictoire_refuse():
    with pytest.raises(ValueError, match="contradictoires"):
        diagnostic.resumer([ligne(99, 99_000_000), ligne(99, 99_000_000, "0.3")], "UMA", 100)


def test_reception_avant_evenement_et_taux_inconnu():
    resultat = diagnostic.resumer([ligne(99, 98_000_000), ligne(98, 98_000_000, taux=None)], "UMA", 100)
    assert resultat["observations_invalides"] == 1
    assert resultat["dernier_recu_a_temps"]["taux_indicatif"] is None


def test_parquet_et_empreinte_physique(tmp_path):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    chemin = tmp_path / "runtime/coffre_certifie/externe/cryptohftdata/hyperliquid_futures/mark_price/1970-01-01.parquet"
    chemin.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([ligne(99, 99_000_000)]), chemin)
    with pytest.raises(ValueError, match="empreinte"):
        diagnostic.examiner(tmp_path, "UMA", 100, "0" * 64)
    resultat = diagnostic.examiner(tmp_path, "UMA", 100, diagnostic.empreinte(chemin))
    assert resultat["dernier_recu_a_temps"]["oracle_index"] == "0.2355"
    assert resultat["preuve_economique"] is False
