from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from rattrapage_git_bootstrap import construire_index


def test_restaure_une_journee_et_conserve_la_famille(tmp_path):
    p = "runtime/coffre_certifie/local/shards/bbo.jsonl"
    row = {"tag":"coffre-local-bbo", "piece":"bbo__2026-12-03__p1.tar",
           "sha256":"0"*64, "octets":4}
    def restore(paths):
        assert paths == [p]
        f = tmp_path / p
        f.parent.mkdir(parents=True)
        f.write_bytes(b"test")
        return paths
    assert construire_index(tmp_path, {p:row}, "2026-12-03", {"bbo"}, restore,
                             lambda path: "0"*64)["shards"] == [{"shard":p,"famille":"bbo"}]


def test_refuse_un_jour_vide(tmp_path):
    with pytest.raises(ValueError, match="bbo"):
        construire_index(tmp_path, {}, "2026-12-03", {"bbo"}, lambda _: pytest.fail(), None)


def test_refuse_chemin_hors_coffre(tmp_path):
    row = {"tag":"coffre-local-bbo", "piece":"bbo__2026-12-03__p1.tar"}
    with pytest.raises(ValueError, match="chemin"):
        construire_index(tmp_path, {"runtime/coffre_certifie/local/shards/../secret":row},
                         "2026-12-03", {"bbo"}, lambda _: pytest.fail(), None)


def test_refuse_restauration_partielle(tmp_path):
    p = "runtime/coffre_certifie/local/shards/bbo.jsonl"
    row = {"tag":"coffre-local-bbo", "piece":"bbo__2026-12-03__p1.tar",
           "sha256":"0"*64, "octets":4}
    with pytest.raises(ValueError, match="incomplete"):
        construire_index(tmp_path, {p:row}, "2026-12-03", {"bbo"}, lambda _: [], None)
    assert not (tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").exists()
