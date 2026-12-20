"""16/12/2026, Florent : « il faudrait télécharger toutes les données et tout envoyer sur GitHub », puis « toutes les
données de mon ordinateur et tous les téléchargements iront là-bas » et « bien sûr brancher le labo à GitHub ».

Les données des tiers (CryptoHFTData, gionuibk, Binance…) ne peuvent pas aller dans le dépôt PUBLIC (licences) : elles
partent dans le dépôt PRIVÉ ``CEL.DEPOT_PRIVE``, avec leur propre index ``EN_LIGNE_TIERS.ndjson``, et le labo les ramène
de là (``gh`` authentifié) quand elles ne sont plus sur le disque."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

RACINE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("dvr_tiers", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_tiers"] = DV                     # une dataclass veut son module inscrit
spec.loader.exec_module(DV)
sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting import lecteur_telechargements as LT  # noqa: E402
from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402

SQD_JOUR = "runtime/history/telechargements/sqd_fills/comptes_du_labo/2026-12-12.parquet"
ENVOYES = {
    SQD_JOUR: b"S" * 40,
    "runtime/history/telechargements/sqd_fills/MANIFESTE.json": b"{}",
    "runtime/history/telechargements/chainticks/funding/date=2023-05-20/part-0000.parquet": b"C" * 30,
    "runtime/history/telechargements/gionuibk_carnets/extraits/market_data_part_0_17f6d724.parquet": b"G" * 20,
    "runtime/coffre_certifie/externe/cryptohftdata/hyperliquid_futures/orderbook/2026-12-10.parquet": b"O" * 50,
    "runtime/coffre_certifie/externe/cryptohftdata/hyperliquid_futures/orderbook/2026-12-10.manifeste.json.gz": b"m",
    "runtime/labo_a_la_demande/cryptohftdata/orderbook/2026-12-14/12/BTC.parquet": b"B" * 10,
}
JAMAIS_ENVOYES = {                                  # témoins, temporaires, verrous, tampons : pas des données
    "runtime/labo_a_la_demande/cryptohftdata/orderbook/2026-12-14/12/ETH.introuvable": b"",
    "runtime/labo_a_la_demande/cryptohftdata/orderbook/2026-12-14/12/SOL.parquet.tmp": b"t",
    "runtime/history/telechargements/EN_COURS.lock": b"1",
    "runtime/history/telechargements/_tampon_hydromancer/fills_perp/x.parquet": b"x",
    "runtime/history/telechargements/sqd_fills/comptes_du_labo/2026-12-13.parquet.partiel": b"p",
}


class FauxGitHub:
    def __init__(self, depot: str | None) -> None:
        if depot is not None:
            self.depot = depot
        self.releases: dict[str, dict[str, dict]] = {}
        self.stock: dict[tuple[str, str], bytes] = {}
        self.notes: dict[str, str] = {}

    def pieces(self, tag):
        return self.releases.get(tag)

    def creer_release(self, tag, titre, notes):
        self.releases.setdefault(tag, {})
        self.notes[tag] = notes

    def envoyer(self, tag, chemin):
        b = Path(chemin).read_bytes()
        self.releases[tag][Path(chemin).name] = {"taille": len(b), "digest": "sha256:" + hashlib.sha256(b).hexdigest()}
        self.stock[(tag, Path(chemin).name)] = b

    def telecharger_piece(self, tag, nom, chemin):
        Path(chemin).write_bytes(self.stock[(tag, nom)])


def _poser(root: Path, fichiers: dict[str, bytes]) -> None:
    for rel, contenu in fichiers.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(contenu)


def test_tous_les_telechargements_partent_par_source_et_par_mois_sans_temoins_ni_temporaires(tmp_path: Path) -> None:
    _poser(tmp_path, {**ENVOYES, **JAMAIS_ENVOYES})
    paquets = DV.paquets_des_tiers(tmp_path, limite_octets=10**9)
    assert {rel for p in paquets for rel in p.fichiers} == set(ENVOYES)
    assert {p.tag for p in paquets} == {
        "tiers-sqd_fills-2026-12", "tiers-sqd_fills-sans-date", "tiers-chainticks-2023-05",
        "tiers-gionuibk_carnets-sans-date", "tiers-externe-cryptohftdata-2026-12",
        "tiers-a-la-demande-cryptohftdata-2026-12"}
    assert all(CEL._nom_piece_sur(p.tag) and CEL._nom_piece_sur(p.nom) for p in paquets)
    assert all(CEL.index_de_tag(p.tag) == CEL.INDEX_TIERS for p in paquets)
    assert CEL.index_de_tag("ticks-locaux-okx") == CEL.INDEX_TICKS and CEL.index_de_tag("coffre-local-bbo") == CEL.INDEX


@pytest.mark.parametrize("depot", [CEL.DEPOT, None])
def test_les_donnees_tierces_ne_partent_jamais_vers_le_depot_public(tmp_path: Path, depot: str | None) -> None:
    _poser(tmp_path, ENVOYES)
    gh = FauxGitHub(depot)
    b = DV.mettre_en_ligne(gh, tmp_path, DV.paquets_des_tiers(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert b["arrete"] and "privé" in b["arrete"]
    assert gh.releases == {} and not (tmp_path / CEL.INDEX_TIERS).exists()


def test_nos_donnees_partent_au_depot_prive_sous_un_nom_marque(tmp_path: Path) -> None:
    """PÉRIMÉ le 18/12/2026 : « Leur index (EN_LIGNE.ndjson) est relu par le lien PUBLIC : une pièce au dépôt privé y
    serait introuvable » (nos données refusées au dépôt privé). Florent : « remplir le dépôt privé GitHub avec chaque
    seconde chaque tick chaque bougie chaque donnée », puis « Oui » : nos données partent au dépôt PRIVÉ, dans
    « <release>.prive », et le labo relit chaque pièce dans le dépôt que dit son nom
    (``tests/test_nos_donnees_au_depot_prive.py``)."""
    _poser(tmp_path, {"runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst": b"A"})
    gh = FauxGitHub(CEL.DEPOT_PRIVE)
    p = DV.Paquet("coffre-local-bbo", "bbo__2026-11-18__p1.tar", ["runtime/coffre_certifie/local/shards/bbo/a.jsonl.zst"], 1)
    b = DV.mettre_en_ligne(gh, tmp_path, [p], tmp_path / "tmp")
    assert not b["arrete"] and not b["problemes"] and list(gh.releases) == ["coffre-local-bbo.prive"]
    assert CEL.depot_du_tag("coffre-local-bbo.prive") == CEL.DEPOT_PRIVE


def test_envoi_au_depot_prive_puis_le_labo_ramene_un_fichier_retire_par_gh(tmp_path: Path, monkeypatch) -> None:
    _poser(tmp_path, ENVOYES)
    gh = FauxGitHub(CEL.DEPOT_PRIVE)
    paquets = DV.paquets_des_tiers(tmp_path, limite_octets=10**9)
    bilan = DV.envoyer_par_lots(gh, tmp_path, iter([("tiers", paquets)]), tmp_path / "tmp")
    assert not bilan["problemes"] and not bilan["arrete"] and bilan["envoyes"] == len(paquets)
    assert bilan.get("index_publie") is True and "EN_LIGNE_TIERS.ndjson" in gh.releases[DV.INDEX_TAG]
    assert (tmp_path / CEL.INDEX_TIERS).is_file() and not (tmp_path / CEL.INDEX).exists()
    assert all("NOS données" not in n and "tiers" in n for t, n in gh.notes.items() if t.startswith("tiers-"))
    (tmp_path / SQD_JOUR).unlink()
    appels: list[list[str]] = []

    def faux_gh(args, **_k):
        appels.append(list(args))
        tag, nom = args[args.index("download") + 1], args[args.index("--pattern") + 1]
        (Path(args[args.index("--dir") + 1]) / nom).write_bytes(gh.stock[(tag, nom)])
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(CEL.subprocess, "run", faux_gh)
    rendu = CEL.ramener(tmp_path, [SQD_JOUR], index=CEL.INDEX_TIERS, noter=False)
    assert rendu["rendus"] == [SQD_JOUR] and (tmp_path / SQD_JOUR).read_bytes() == ENVOYES[SQD_JOUR]
    assert appels and all(a[a.index("--repo") + 1] == CEL.DEPOT_PRIVE for a in appels)


def _jour_sqd(root: Path) -> bytes:
    """Un jour de fills SQD valide (manifeste EXTERNAL_VALIDATED, taille et empreinte) ; rend ses octets."""
    chemin = root / SQD_JOUR
    chemin.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({"time": pa.array([1797076800000], pa.int64())}), chemin)
    brut = chemin.read_bytes()
    (chemin.parent.parent / "MANIFESTE.json").write_text(json.dumps({"fichiers": {"comptes_du_labo/2026-12-12.parquet": {
        "statut": "EXTERNAL_VALIDATED", "octets": len(brut), "sha256": hashlib.sha256(brut).hexdigest()}}}),
        encoding="utf-8")
    return brut


def test_le_lecteur_du_labo_ramene_un_jour_de_fills_retire_au_lieu_de_le_croire_vide(tmp_path: Path, monkeypatch) -> None:
    brut = _jour_sqd(tmp_path)
    (tmp_path / SQD_JOUR).unlink()
    demandes = []

    def ramener(racine, chemins, *, index, **_k):
        demandes.append((list(chemins), index))
        (Path(racine) / SQD_JOUR).write_bytes(brut)
        return {"rendus": [SQD_JOUR], "refuses": [], "inconnus": []}

    monkeypatch.setattr(CEL, "ramener", ramener)
    lecteur = LT.LecteurTelechargements(tmp_path, vaults=[])
    assert lecteur._fills_du_jour("2026-12-12", 0, 2**62) == []
    assert demandes == [([SQD_JOUR], CEL.INDEX_TIERS)] and lecteur.audit["jours_sans_fills"] == []


def test_un_jour_de_fills_en_ligne_mais_pas_ramene_arrete_le_lecteur(tmp_path: Path, monkeypatch) -> None:
    """Fail-closed : un jour inscrit en ligne qui ne revient pas n'est JAMAIS lu comme un jour sans fills."""
    _jour_sqd(tmp_path)
    (tmp_path / SQD_JOUR).unlink()
    monkeypatch.setattr(CEL, "ramener", lambda *a, **k: {"rendus": [], "refuses": [{"piece": "p", "raison": "réseau"}],
                                                          "inconnus": []})
    with pytest.raises(RuntimeError, match="2026-12-12"):
        LT.LecteurTelechargements(tmp_path, vaults=[])._fills_du_jour("2026-12-12", 0, 2**62)


def test_un_jour_jamais_envoye_reste_un_jour_sans_fills_comme_avant(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(CEL, "ramener", lambda *a, **k: {"rendus": [], "refuses": [], "inconnus": [SQD_JOUR]})
    lecteur = LT.LecteurTelechargements(tmp_path, vaults=[])
    assert lecteur._fills_du_jour("2026-12-12", 0, 2**62) == []
    assert lecteur.audit["jours_sans_fills"] == ["2026-12-12"]


def test_le_lecteur_ramene_un_carnet_compacte_et_son_manifeste(tmp_path: Path, monkeypatch) -> None:
    demandes = []
    monkeypatch.setattr(CEL, "ramener", lambda racine, chemins, *, index, **_k: demandes.append((sorted(chemins), index))
                        or {"rendus": [], "refuses": [], "inconnus": list(chemins)})
    lecteur = LT.LecteurTelechargements(tmp_path, vaults=[])
    heure = 1797076800000 // LT.HEURE_MS
    assert lecteur._depuis_le_compacte("orderbook", heure, "BTC") is None
    base = (LT.COMPACTE / "orderbook").as_posix()
    assert demandes == [([f"{base}/2026-12-12.manifeste.json.gz", f"{base}/2026-12-12.parquet"], CEL.INDEX_TIERS)]


def test_l_envoi_des_tiers_vise_le_depot_prive(tmp_path: Path, monkeypatch) -> None:
    import collectes_cloud_vers_releases as CC

    vus = []

    class Gh(FauxGitHub):
        def __init__(self, depot: str = CC.DEPOT) -> None:
            super().__init__(depot)
            vus.append(depot)

    monkeypatch.setattr(CC, "GitHubParGh", Gh)
    monkeypatch.setattr(DV, "paquets_des_tiers", lambda root, **_k: [])
    assert DV.main(["--seulement", "tiers", "--racine", str(tmp_path), "--tmp", str(tmp_path / "tmp")]) == 0
    assert vus == [CEL.DEPOT_PRIVE]


# 16/12/2026 18:40 — les fichiers de SUIVI d'une source (MANIFESTE.json, INDEX, JOURS, journaux d'erreurs) partent en
# COPIE (sauvegarde) mais ne quittent JAMAIS le disque. Mesuré : 23 fichiers (60,6 Mo), dont l'INDEX.ndjson du coffre
# externe, et 7 étaient déjà en ligne. Un retrait des tiers les aurait effacés : chaque lecteur aurait cru ses données
# disparues.
SUIVIS = ("runtime/history/telechargements/sqd_fills/MANIFESTE.json",
          "runtime/coffre_certifie/externe/cryptohftdata/INDEX.ndjson",
          "runtime/coffre_certifie/externe/cryptohftdata_heures/MANIFESTE.jsonl",
          "runtime/history/telechargements/cryptohftdata_sans_cle/ERREURS_RESEAU.ndjson")


def test_un_retrait_des_tiers_ne_retire_jamais_un_fichier_de_suivi(tmp_path: Path) -> None:
    _poser(tmp_path, {**ENVOYES, **{s: b'{"suivi": 1}\n' for s in SUIVIS}})
    gh = FauxGitHub(CEL.DEPOT_PRIVE)
    paquets = DV.paquets_des_tiers(tmp_path, limite_octets=10**9)
    assert set(SUIVIS) <= {rel for p in paquets for rel in p.fichiers}, "ils partent en copie (sauvegarde)"
    bilan = DV.envoyer_par_lots(gh, tmp_path, iter([("tiers", paquets)]), tmp_path / "tmp")
    assert not bilan["problemes"] and not bilan["arrete"]
    v = DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1, index=DV.INDEX_TIERS)
    assert v["ecarts"] == []
    retrait = DV.retirer(gh, tmp_path, faire=True, garder=lambda *_: False, index=DV.INDEX_TIERS)
    assert retrait["arrete"] is None and retrait["retires"] > 0
    assert not (tmp_path / SQD_JOUR).exists(), "les données, elles, quittent le disque"
    for s in SUIVIS:
        assert (tmp_path / s).is_file(), s
        assert any(g["chemin"] == s and "suivi" in g["motif"] for g in retrait["gardes"]), s


def test_hors_des_tiers_la_fiche_d_un_morceau_de_ticks_reste_une_donnee() -> None:
    """La règle ne vaut QUE pour les dossiers des tiers : la fiche .manifest.json d'un morceau de ticks part et se
    retire avec lui."""
    assert not DV.suivi_des_tiers("runtime/data/market_ticks/okx/bbo/BTC/shards/t.1-2.3.jsonl.gz.manifest.json")
    assert DV.suivi_des_tiers("runtime/history/telechargements/oxarchive/JOURS.json")
    assert not DV.suivi_des_tiers("runtime/coffre_certifie/externe/cryptohftdata/x/2026-12-10.manifeste.json.gz")
