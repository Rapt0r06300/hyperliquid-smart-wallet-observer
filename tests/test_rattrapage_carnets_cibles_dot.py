from pathlib import Path
from tools import rattrapage_carnets_cibles_dot as task
import pytest


def test_exact_pairs_are_deduplicated_not_crossed():
    r={"etat":"COUVERTURE_TEMPORELLE_SEULEMENT","intervalle_ms":[3600001,7200000],
       "cibles_a_verifier":[{"coin":"xyz:SPX","heure_ms":3600000},
                            {"coin":"ABC","heure_ms":7200000},
                            {"coin":"ABC","heure_ms":7200000}]}
    assert task.targets(r)==[("xyz:SPX",1),("ABC",2)]


@pytest.mark.parametrize("bad",["../BTC","A/B","ABC%20"])
def test_invalid_market_refused(bad):
    r={"etat":"COUVERTURE_TEMPORELLE_SEULEMENT","intervalle_ms":[3600001,7200000],
       "cibles_a_verifier":[{"coin":bad,"heure_ms":3600000}]}
    with pytest.raises(ValueError):
        task.targets(r)


def test_launcher_routes_only_explicit_mode():
    cmd=Path("RATTRAPAGE.cmd").read_bytes()
    assert b'if /I "%~1"=="--carnets-cibles" goto :carnets_cibles' in cmd
    assert b"goto :rattrapage_original" in cmd
