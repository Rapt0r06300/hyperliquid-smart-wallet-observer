"""LE CERTIFICATEUR NE PREND PLUS TOUTE LA MÉMOIRE, ET UN ARRÊT EN PLEIN ENREGISTREMENT NE LAISSE RIEN DE TRAVERS.

Le 3/12/2026, après douze heures de passage, le certificateur occupait 25,4 Go : la machine était à 0,6 Go libres, le
labo en pause, les collecteurs menacés. Son journal donne le compte (214,9 millions de lignes gardées) :

* ≈ 22 Go : 310 millions d'empreintes de CONTENU (« cette ligne est déjà au coffre à l'octet ») dans un `set` Python ;
* 3,2 Go : les IDENTITÉS de toutes les lignes du passage, dans un seul ensemble jamais vidé.

Il a fallu l'arrêter de force, et l'arrêt est tombé au pire moment : entre l'écriture du manifeste du lot et celle de
l'index. Le dernier fichier scellé (148 046 lignes) était au coffre, dans son manifeste, mais ni dans l'index ni dans le
registre des sources. L'audit du même jour a montré que le passage du 2/12 avait fini pareil.

Ces tests pilotent le VRAI certificateur (`sceller_coffre_local.main`) sur une racine temporaire et vérifient :

1. les deux listes sont bornées, et le coffre reçoit EXACTEMENT les mêmes lignes qu'avec une mémoire sans limite ;
2. un passage coupé pendant son point de reprise est terminé par le passage suivant : ni doublon, ni fichier relu.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import sceller_coffre_local as S  # noqa: E402

NOW = 1_795_000_000_000
HEURE = 3_600_000


def _ligne(i: int, *, debut: int = NOW - 12 * HEURE, pas: int = 6 * 60_000) -> dict:
    """Une ligne de contexte d'actif, une toutes les six minutes : soixante lignes couvrent six heures."""
    return {"coin": "ETH", "ts_ms": debut + i * pas, "mark": 2000.0 + i}


def _archive(root: Path, numero: int, lignes: list[dict], *, autres_octets: bool = False) -> Path:
    chemin = root / "runtime" / "data" / f"asset_ctx_tape_{NOW}{numero:06d}.jsonl.gz"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    separateurs = (", ", ":  ") if autres_octets else (",", ":")
    with gzip.open(chemin, "wt", encoding="utf-8") as g:
        g.writelines(json.dumps(x, separators=separateurs) + "\n" for x in lignes)
    hier = NOW / 1000 - 86_400                      # une archive est un fichier ANCIEN : figée bien avant le passage
    os.utime(chemin, (hier, hier))
    return chemin


def _passer(root: Path, *noms: str) -> int:
    args = ["--root", str(root), "--now-ms", str(NOW)]
    for nom in noms:
        args += ["--nom", nom]
    return S.main(args)


def _index(root: Path) -> dict:
    return json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))


def _deposes(root: Path) -> int:
    return sum(s["deposes"] for s in _index(root)["shards"])


def _lignes_au_coffre(root: Path) -> list[tuple]:
    """(coin, instant, prix) de chaque ligne des shards INDEXÉS : de quoi voir un doublon, pas seulement un total."""
    vues = []
    for shard in _index(root)["shards"]:
        with gzip.open(root / shard["shard"], "rt", encoding="utf-8") as g:
            vues += [(x["coin"], x["ts_ms"], x["mark"]) for x in map(json.loads, g)]
    return vues


def _shards_sur_disque(root: Path) -> list[Path]:
    return sorted((root / "runtime" / "coffre_certifie" / "local" / "shards").rglob("*.jsonl.gz"))


def _etat(root: Path) -> dict:
    return json.loads((root / "runtime" / "coffre_certifie" / "SOURCES_TRAITEES.json").read_text(encoding="utf-8"))


def _journaux(root: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted((root / "runtime" / "logs" / "coffre_certifie").glob("*.log")))


def _manifestes(root: Path) -> list[Path]:
    return sorted((root / "runtime" / "coffre_certifie" / "local" / "manifests").glob("*.json"))


# ───────────────────────── 1. le budget ─────────────────────────

def test_le_budget_des_identites_cede_la_memoire_quand_la_machine_en_manque():
    """« Adapte-toi toujours à ma RAM » : le certificateur ne prend que ce qui dépasse la mémoire à laisser libre aux
    collecteurs et au labo, jamais plus que son plafond, et il REND ce qu'il tient quand la machine se resserre."""
    go, mo = 1024 ** 3, 1024 ** 2
    assert 1536 * mo == S.MEMOIRE_IDENTITES_MAX and 128 * mo == S.MEMOIRE_IDENTITES_MIN
    assert 6 * go == S.MEMOIRE_A_LAISSER_LIBRE, "au-dessus des 5,2 Go où le garde du labo le laisse reprendre"
    assert S.budget_des_identites(20 * go, 0) == 1536 * mo, "machine à l'aise : son plafond, pas plus"
    assert S.budget_des_identites(7 * go, 0) == 1 * go, "seulement ce qui dépasse les 6 Go à laisser libres"
    assert S.budget_des_identites(6 * go + 100 * mo, 900 * mo) == 1000 * mo, "ce qu'il tient déjà, plus la marge"
    assert S.budget_des_identites(5 * go, 1 * go) == 128 * mo, "il manque 1 Go aux autres : il rend, jusqu'au plancher"
    assert S.budget_des_identites(3 * go, 1536 * mo) == 128 * mo
    assert S.budget_des_identites(0, 0) == 128 * mo


def test_le_budget_des_identites_suit_la_memoire_de_la_machine_pendant_le_passage(tmp_path: Path, monkeypatch):
    """À l'ouverture et au premier fichier la machine est à l'aise ; ensuite sa mémoire libre tombe à zéro (le labo
    charge un corpus, par exemple). Le budget descend au plancher au fichier suivant, sans attendre la fin du passage."""
    noms = [_archive(tmp_path, k + 1, [_ligne(i) for i in range(20 * k, 20 * k + 20)]).name for k in range(3)]
    lectures = []

    def memoire_libre() -> int:
        lectures.append(1)
        return 64 * 1024 ** 3 if len(lectures) <= 2 else 0

    monkeypatch.setattr(S, "memoire_disponible_octets", memoire_libre)
    assert _passer(tmp_path, *noms) == 0 and _deposes(tmp_path) == 60
    assert len(lectures) == 4, "une lecture à l'ouverture du passage, puis une par fichier"
    assert re.search(r"\(memoire\) identites du passage : 60 en .*\(budget 128 Mo\)", _journaux(tmp_path))


def test_la_liste_des_contenus_repart_de_zero_au_dela_de_son_plafond_et_oublie_les_shards_charges():
    from hl_observer.datasets.empreintes_compactes import EnsembleDEntiers

    contenus, charges = EnsembleDEntiers(range(10)), {"shard_a", "shard_b"}
    assert S._borner_les_contenus(contenus, charges, plafond=10) == 0, "au plafond exactement : on garde"
    assert len(contenus) == 10 and charges == {"shard_a", "shard_b"}
    contenus.add(10)
    assert S._borner_les_contenus(contenus, charges, plafond=10) == 11, "au-delà : tout est rendu, et dit"
    assert len(contenus) == 0 and charges == set(), "les shards devront être relus : sinon leurs lignes seraient oubliées"


def test_la_fenetre_du_certificateur_dit_sa_memoire_de_temps_en_temps(tmp_path: Path, monkeypatch):
    """Florent regarde la fenêtre du certificateur : elle dit régulièrement ce que ses deux listes occupent, en mémoire
    et sur disque, pour qu'il n'ait plus à se demander si le passage est en train de remplir la machine."""
    noms = [_archive(tmp_path, k + 1, [_ligne(i) for i in range(20 * k, 20 * k + 20)]).name for k in range(5)]
    monkeypatch.setattr(S, "MEMOIRE_DITE_TOUS_LES", 2)
    assert _passer(tmp_path, *noms) == 0
    points = re.findall(r"\(memoire\) fichier (\d+)/5 : identites ([\d.]+) Mo en memoire \(budget (\d+) Mo\), ([\d.]+) Mo sur "
                        r"disque ; contenus du coffre ([\d.]+) Mo", _journaux(tmp_path))
    assert [p[0] for p in points] == ["2", "4"], points
    assert all(float(p[1]) <= float(p[2]) for p in points)


# ───────────────────────── 2. mêmes lignes au coffre, mémoire bornée ─────────────────────────

def _scenario_des_rotations(root: Path) -> list[str]:
    """Un ruban scellé au fil de l'eau, puis quatre rotations dont le préfixe n'est plus reconnu : chacune reprend TOUT
    ce qui précède (écrit avec d'autres octets) et ajoute cinq lignes neuves."""
    vivant = root / "runtime" / "data" / "asset_ctx_tape.jsonl"
    anciennes = [_ligne(i) for i in range(40)]
    vivant.parent.mkdir(parents=True)
    vivant.write_text("".join(json.dumps(x) + "\n" for x in anciennes), encoding="utf-8")
    assert _passer(root, "asset_ctx_tape.jsonl") == 0 and _deposes(root) == 40
    noms = []
    for k in range(4):
        toutes = anciennes + [_ligne(40 + i) for i in range(5 * (k + 1))]
        noms.append(_archive(root, k + 1, toutes, autres_octets=True).name)
    return noms


def test_les_contenus_du_coffre_restent_bornes_sans_laisser_entrer_un_doublon(tmp_path: Path, monkeypatch):
    """La liste des contenus repart de zéro avant CHAQUE rotation (plafond de 3 empreintes) : celles de la période du
    fichier sont rechargées depuis le coffre, donc aucune ligne déjà scellée ne rentre."""
    noms = _scenario_des_rotations(tmp_path)
    monkeypatch.setattr(S, "CONTENUS_MAX", 3)
    assert _passer(tmp_path, *noms) == 0
    lignes = _lignes_au_coffre(tmp_path)
    assert len(lignes) == len(set(lignes)) == 60, "40 anciennes + 4 × 5 neuves, chacune une seule fois"
    liberations = re.findall(r"\(memoire\) ([\d,]+) empreinte\(s\) de contenu rendue\(s\)", _journaux(tmp_path))
    assert len(liberations) == 3, f"une remise à zéro avant chaque rotation sauf la première : {liberations}"


def test_sans_plafond_atteint_les_memes_lignes_entrent(tmp_path: Path, monkeypatch):
    from hl_observer.datasets.empreintes_compactes import EnsembleDEntiers

    noms = _scenario_des_rotations(tmp_path)
    vrai, listes = S._precharger_identites_fenetre, []

    def espion(coffre, source, famille, contenus, faits, **kwargs):
        listes.append(contenus)
        return vrai(coffre, source, famille, contenus, faits, **kwargs)

    monkeypatch.setattr(S, "_precharger_identites_fenetre", espion)
    assert _passer(tmp_path, *noms) == 0
    assert len(listes) == 4 and all(type(liste) is EnsembleDEntiers for liste in listes), (
        "les contenus du coffre vont dans la liste à 8 octets par empreinte, pas dans un `set` (70 à 106 octets)")
    assert len(listes[-1]) == 40 + 5 + 5 + 5, "la même liste sert tout le passage : chaque shard n'est lu qu'une fois"
    lignes = _lignes_au_coffre(tmp_path)
    assert len(lignes) == len(set(lignes)) == 60
    assert "(memoire)" in _journaux(tmp_path) and "de contenu rendue(s)" not in _journaux(tmp_path)


def _trois_archives_qui_se_recoupent(root: Path) -> list[str]:
    """Trois archives lues dans le MÊME passage, sur douze jours, qui partagent la moitié de leurs lignes (écrites avec
    d'autres octets) : seule l'identité permet de ne pas les déposer deux fois."""
    def ligne(i: int) -> dict:                       # dix lignes par jour : 120 lignes couvrent douze jours
        return _ligne(i, debut=NOW - 13 * 24 * HEURE, pas=144 * 60_000)

    return [_archive(root, 1, [ligne(i) for i in range(60)]).name,
            _archive(root, 2, [ligne(i) for i in range(30, 90)], autres_octets=True).name,
            _archive(root, 3, [ligne(i) for i in range(120)]).name]


def test_les_identites_du_passage_tiennent_dans_un_octet_de_budget_et_le_coffre_recoit_les_memes_lignes(tmp_path: Path, monkeypatch):
    """Budget d'un octet : une seule tranche (un jour de cette famille) en mémoire, tout le reste dans les fichiers de
    travail. Le coffre reçoit exactement les 120 lignes distinctes, et les fichiers de travail ont disparu à la fin."""
    noms = _trois_archives_qui_se_recoupent(tmp_path)
    monkeypatch.setattr(S, "MEMOIRE_IDENTITES_MAX", 1)
    monkeypatch.setattr(S, "MEMOIRE_IDENTITES_MIN", 1)
    assert _passer(tmp_path, *noms) == 0
    lignes = _lignes_au_coffre(tmp_path)
    assert len(lignes) == len(set(lignes)) == 120
    assert [s["deposes"] for s in _index(tmp_path)["shards"]] == [60, 30, 30]
    (bilan,) = re.findall(r"\(memoire\) identites du passage : ([\d,]+) en ([\d,]+) tranche\(s\).*?([\d,]+) rangement\(s\) sur "
                          r"disque, ([\d,]+) relecture\(s\)", _journaux(tmp_path))
    assert bilan[0] == "120" and int(bilan[1]) >= 12 and int(bilan[2]) >= 6 and int(bilan[3]) >= 6, bilan
    assert not (tmp_path / "runtime" / "tmp_certificateur").exists(), "aucun fichier de travail ne survit au passage"


def test_avec_toute_la_memoire_voulue_les_memes_lignes_entrent_sans_fichier_de_travail(tmp_path: Path):
    noms = _trois_archives_qui_se_recoupent(tmp_path)
    assert _passer(tmp_path, *noms) == 0
    assert [s["deposes"] for s in _index(tmp_path)["shards"]] == [60, 30, 30]
    assert re.search(r"\(memoire\) identites du passage : 120 en .* 0 rangement\(s\) sur disque, 0 relecture\(s\)", _journaux(tmp_path))
    assert not (tmp_path / "runtime" / "tmp_certificateur").exists()


def test_un_passage_qui_plante_ne_laisse_pas_ses_fichiers_de_travail(tmp_path: Path, monkeypatch):
    noms = _trois_archives_qui_se_recoupent(tmp_path)
    monkeypatch.setattr(S, "MEMOIRE_IDENTITES_MAX", 1)
    monkeypatch.setattr(S, "MEMOIRE_IDENTITES_MIN", 1)
    vrai, appels = S.sceller_fichier, []

    def plante_au_deuxieme(*args, **kwargs):
        appels.append(1)
        if len(appels) == 2:
            assert list((tmp_path / "runtime" / "tmp_certificateur").rglob("*.ids")), "test aveugle : rien sur disque"
            raise RuntimeError("panne simulée")
        return vrai(*args, **kwargs)

    monkeypatch.setattr(S, "sceller_fichier", plante_au_deuxieme)
    with pytest.raises(RuntimeError, match="panne simulée"):
        _passer(tmp_path, *noms)
    assert not (tmp_path / "runtime" / "tmp_certificateur").exists()


def test_les_fichiers_de_travail_d_un_passage_tue_sont_retires_au_passage_suivant(tmp_path: Path):
    reste = tmp_path / "runtime" / "tmp_certificateur" / "identites_20261203T005536Z_aee5a009" / "t0000001.ids"
    reste.parent.mkdir(parents=True)
    reste.write_bytes(b"x" * 4096)
    (nom,) = [_archive(tmp_path, 1, [_ligne(i) for i in range(10)]).name]
    assert _passer(tmp_path, nom) == 0 and _deposes(tmp_path) == 10
    assert not (tmp_path / "runtime" / "tmp_certificateur").exists()
    assert re.search(r"\(memoire\) 1 fichier\(s\) de travail d'un passage interrompu retire\(s\)", _journaux(tmp_path))


# ───────────────────────── 3. un arrêt en plein point de reprise ─────────────────────────

def _couper_apres_le_manifeste(monkeypatch, *, au_fichier: int) -> None:
    """Le passage meurt juste après avoir écrit le manifeste du lot, avant l'index : ce qui est arrivé le 3/12."""
    vrai, appels = S._maj_local_index, []

    def coupe(coffre, manifeste):
        appels.append(1)
        if len(appels) == au_fichier:
            raise KeyboardInterrupt
        return vrai(coffre, manifeste)

    monkeypatch.setattr(S, "_maj_local_index", coupe)


def test_un_passage_coupe_entre_le_manifeste_et_l_index_est_termine_par_le_suivant(tmp_path: Path, monkeypatch):
    """Deux archives ; le passage est tué pendant le point de reprise de la seconde. Son shard est sur disque et dans le
    manifeste, mais ni dans l'index ni dans le registre des sources. Le passage suivant TERMINE ce point de reprise :
    le shard d'origine entre dans l'index, la source est notée scellée, rien n'est relu ni redéposé."""
    noms = [_archive(tmp_path, 1, [_ligne(i) for i in range(30)]).name,
            _archive(tmp_path, 2, [_ligne(i) for i in range(30, 60)]).name]
    with monkeypatch.context() as coupure:
        _couper_apres_le_manifeste(coupure, au_fichier=2)
        with pytest.raises(KeyboardInterrupt):
            _passer(tmp_path, *noms)
    (manifeste,) = _manifestes(tmp_path)
    lot = json.loads(manifeste.read_text(encoding="utf-8"))
    assert lot["en_cours"] is True and [e["deposes"] for e in lot["fichiers"]] == [30, 30]
    assert _deposes(tmp_path) == 30 and len(_shards_sur_disque(tmp_path)) == 2, "état de départ : un shard hors index"
    assert not any(noms[1] in cle for cle in _etat(tmp_path)), "et sa source absente du registre"

    assert _passer(tmp_path, *noms) == 0
    index = _index(tmp_path)
    assert [s["shard"] for s in index["shards"]] == [e["shard"] for e in lot["fichiers"]], "les shards D'ORIGINE, dans l'ordre"
    assert len(_shards_sur_disque(tmp_path)) == 2, "aucun fichier relu : pas de troisième shard"
    lignes = _lignes_au_coffre(tmp_path)
    assert len(lignes) == len(set(lignes)) == 60
    (cle,) = [c for c in _etat(tmp_path) if noms[1] in c]
    assert _etat(tmp_path)[cle]["batch"] == lot["batch_id"]
    assert [x["total"]["deposes"] for x in index["lots"] if x["batch_id"] == lot["batch_id"]] == [60], "le lot dit son vrai total"
    assert "point de reprise inacheve" in _journaux(tmp_path)
    assert _passer(tmp_path, *noms) == 0 and _deposes(tmp_path) == 60, "et le passage d'après n'a plus rien à faire"


def test_reprise_reconcilie_toutes_les_entrees_du_groupe_non_consolide(tmp_path: Path, monkeypatch):
    noms = [_archive(tmp_path, i + 1, [_ligne(i * 15 + j) for j in range(15)]).name for i in range(4)]
    with monkeypatch.context() as coupure:
        _couper_apres_le_manifeste(coupure, au_fichier=2)
        with pytest.raises(KeyboardInterrupt):
            _passer(tmp_path, *noms)

    (manifeste,) = _manifestes(tmp_path)
    lot = json.loads(manifeste.read_text(encoding="utf-8"))
    assert lot["en_cours"] is True and len(lot["fichiers"]) == 4
    assert _deposes(tmp_path) == 15 and len(_shards_sur_disque(tmp_path)) == 4

    assert _passer(tmp_path, *noms) == 0
    assert [s["shard"] for s in _index(tmp_path)["shards"]] == [e["shard"] for e in lot["fichiers"]]
    assert len(_shards_sur_disque(tmp_path)) == 4
    lignes = _lignes_au_coffre(tmp_path)
    assert len(lignes) == len(set(lignes)) == 60
    assert all(any(nom in cle for cle in _etat(tmp_path)) for nom in noms)
    assert _journaux(tmp_path).count("point de reprise inacheve") == 3, "les trois entrées non consolidées sont reprises une fois"


def test_un_passage_coupe_entre_l_index_et_le_registre_ne_depose_pas_deux_fois_la_suite_d_un_ruban_vivant(tmp_path: Path, monkeypatch):
    """LE CAS QUI CRÉAIT DES DOUBLONS DANS L'INDEX. Un ruban vivant grandit de dix lignes ; le passage les scelle, écrit
    le manifeste et l'index, puis meurt avant le registre des sources. Avant : le passage suivant repartait de l'ancien
    préfixe et scellait les dix lignes une seconde fois, toutes deux indexées. Maintenant : il rejoue le registre depuis
    le manifeste et ne trouve plus rien à sceller."""
    vivant = tmp_path / "runtime" / "data" / "asset_ctx_tape.jsonl"
    vivant.parent.mkdir(parents=True)
    vivant.write_text("".join(json.dumps(_ligne(i)) + "\n" for i in range(40)), encoding="utf-8")
    assert _passer(tmp_path, vivant.name) == 0 and _deposes(tmp_path) == 40
    with vivant.open("a", encoding="utf-8") as f:
        f.writelines(json.dumps(_ligne(i)) + "\n" for i in range(40, 50))
    vrai = S._ecrire_json_atomique

    def coupe(path, data):
        if Path(path).name == "SOURCES_TRAITEES.json":
            raise KeyboardInterrupt
        return vrai(path, data)

    with monkeypatch.context() as coupure:
        coupure.setattr(S, "_ecrire_json_atomique", coupe)
        with pytest.raises(KeyboardInterrupt):
            _passer(tmp_path, vivant.name)
    assert _deposes(tmp_path) == 50, "état de départ : les dix lignes sont indexées, le registre ne le sait pas"

    assert _passer(tmp_path, vivant.name) == 0
    lignes = _lignes_au_coffre(tmp_path)
    assert len(lignes) == len(set(lignes)) == 50, "aucune des dix lignes n'est entrée deux fois"
    with vivant.open("a", encoding="utf-8") as f:
        f.writelines(json.dumps(_ligne(i)) + "\n" for i in range(50, 55))
    assert _passer(tmp_path, vivant.name) == 0
    lignes = _lignes_au_coffre(tmp_path)
    assert len(lignes) == len(set(lignes)) == 55, "et la suite du ruban reprend au bon endroit"


def _etat_apres_coupure(tmp_path: Path, monkeypatch) -> tuple[list[str], dict, Path]:
    noms = [_archive(tmp_path, 1, [_ligne(i) for i in range(30)]).name,
            _archive(tmp_path, 2, [_ligne(i) for i in range(30, 60)]).name]
    with monkeypatch.context() as coupure:
        _couper_apres_le_manifeste(coupure, au_fichier=2)
        with pytest.raises(KeyboardInterrupt):
            _passer(tmp_path, *noms)
    (manifeste,) = _manifestes(tmp_path)
    return noms, json.loads(manifeste.read_text(encoding="utf-8")), manifeste


def _reprendre(root: Path) -> tuple[int, dict]:
    coffre = root / "runtime" / "coffre_certifie"
    etat = _etat(root)
    return S._reprendre_les_points_inacheves(root, coffre, etat, None), etat


def _passage_suivant_sans_reprise(root: Path, monkeypatch, *noms: str) -> None:
    """Un passage PLUS RÉCENT d'avant le correctif : il ne reprend rien et relit ce que le registre ne connaît pas."""
    with monkeypatch.context() as ancien:
        ancien.setattr(S, "_reprendre_les_points_inacheves", lambda *_args: 0)
        ancien.setattr(S, "_horodate", lambda: "20991231T235959Z")
        assert _passer(root, *noms) == 0


def test_un_shard_dont_les_lignes_sont_deja_a_l_index_n_y_entre_pas_une_seconde_fois(tmp_path: Path, monkeypatch):
    """LE CAS RÉEL DU 2/12 (mesuré le 3/12 sur le coffre) : le shard resté hors index (44 971 lignes de micro_l2) avait
    été RESCELLÉ par le passage suivant ; toutes ses lignes, à l'octet près, étaient déjà dans un shard actif. Il ne
    rentre pas une seconde fois : il est classé « déjà présent » (`shards_remplaces`), le fichier restant sur disque.
    (Règle du doublon du projet depuis le 24/11 : même identité ET mêmes octets ; reprise par Codex le 3/12 à 15:43.)"""
    noms, lot, _manifeste = _etat_apres_coupure(tmp_path, monkeypatch)
    _passage_suivant_sans_reprise(tmp_path, monkeypatch, *noms)
    assert _deposes(tmp_path) == 60 and len(_shards_sur_disque(tmp_path)) == 3, "le passage suivant a rescellé le fichier 2"
    etat_avant = _etat(tmp_path)
    nouveau = [s["shard"] for s in _index(tmp_path)["shards"] if s["batch_id"] != lot["batch_id"]]
    repris, etat = _reprendre(tmp_path)
    assert repris == 1 and etat == etat_avant, "la reprise est faite ; le registre (lot plus récent) ne bouge pas"
    lignes = _lignes_au_coffre(tmp_path)
    assert len(lignes) == len(set(lignes)) == 60
    orphelin = lot["fichiers"][-1]["shard"]
    assert not any(s["shard"] == orphelin for s in _index(tmp_path)["shards"])
    (remplace,) = [s for s in _index(tmp_path)["shards_remplaces"] if s["shard"] == orphelin]
    assert remplace["remplace_par"] in nouveau, "il est classé « déjà présent » dans le shard qui a rescellé ses lignes"


def test_la_mesure_du_contenu_ne_compte_que_les_lignes_des_autres_shards(tmp_path: Path, monkeypatch):
    """Un shard déjà indexé ne se compte pas lui-même : la question est « ses lignes sont-elles AILLEURS ? »."""
    _noms, lot, _manifeste = _etat_apres_coupure(tmp_path, monkeypatch)
    premier = lot["fichiers"][0]
    assert any(s["shard"] == premier["shard"] for s in _index(tmp_path)["shards"]), "test aveugle : il doit être indexé"
    assert S._lignes_deja_a_l_index(tmp_path, _index(tmp_path), premier) == (0, 30, None)
    assert S._lignes_deja_a_l_index(tmp_path, _index(tmp_path), lot["fichiers"][-1]) == (0, 30, None)


def test_un_shard_dont_les_lignes_ne_sont_nulle_part_a_l_index_y_entre_meme_si_un_lot_plus_recent_est_note(tmp_path: Path, monkeypatch):
    """Le souci inverse (ajouté par Codex le 3/12, tests/test_scellement_rattrapage.py) : le registre note un lot plus
    récent pour la source, mais aucune de ses lignes n'est à l'index. Le shard intact y entre ; le registre ne bouge pas."""
    noms, lot, _manifeste = _etat_apres_coupure(tmp_path, monkeypatch)
    chemin_etat = tmp_path / "runtime" / "coffre_certifie" / "SOURCES_TRAITEES.json"
    etat = _etat(tmp_path)
    etat[lot["fichiers"][-1]["cle_source"]] = {"sha256": "relu", "batch": "20991231T235959Z_ffffffff", "certif_version": 1}
    chemin_etat.write_text(json.dumps(etat), encoding="utf-8")
    repris, etat_apres = _reprendre(tmp_path)
    assert repris == 1 and _deposes(tmp_path) == 60 and etat_apres == etat
    lignes = _lignes_au_coffre(tmp_path)
    assert len(lignes) == len(set(lignes)) == 60


def test_un_shard_dont_une_partie_seulement_est_a_l_index_y_entre_en_entier_et_le_chevauchement_est_trace(tmp_path: Path, monkeypatch):
    """Choix de Codex (3/12, 15:43) : plutôt que de rendre les lignes nouvelles invisibles au labo, le shard entre en
    entier et l'index dit combien de ses contenus étaient déjà actifs (le dédoublonneur pourra les retirer)."""
    noms, lot, _manifeste = _etat_apres_coupure(tmp_path, monkeypatch)
    moitie = _archive(tmp_path, 7, [_ligne(i) for i in range(30, 45)], autres_octets=True).name
    _passage_suivant_sans_reprise(tmp_path, monkeypatch, moitie)
    assert _deposes(tmp_path) == 45
    coffre = tmp_path / "runtime" / "coffre_certifie"
    journal = tmp_path / "reprise.log"
    with journal.open("w", encoding="utf-8") as log:
        repris = S._reprendre_les_points_inacheves(tmp_path, coffre, _etat(tmp_path), log)
    assert repris == 1 and _deposes(tmp_path) == 75
    (actif,) = [s for s in _index(tmp_path)["shards"] if s["shard"] == lot["fichiers"][-1]["shard"]]
    assert actif["reprise_manifeste"]["deja_presents_a_l_index"] == 15 and actif["reprise_manifeste"]["contenus_uniques"] == 30
    assert actif["reprise_manifeste"]["remplacement_integral"] is False
    assert any(noms[1] in cle for cle in _etat(tmp_path)), "la source est inscrite : elle ne sera pas relue"
    assert "chevauchement exact 15/30" in journal.read_text(encoding="utf-8")


def test_une_source_non_inscrite_dont_les_lignes_sont_deja_a_l_index_est_inscrite_sans_rien_redeposer(tmp_path: Path, monkeypatch):
    """Ses lignes sont déjà au coffre par un autre fichier (la même archive copiée sous un autre nom) : on ne remet pas le
    shard dans l'index, mais on inscrit la source au registre — sinon le passage suivant la relirait pour rien."""
    noms, lot, _manifeste = _etat_apres_coupure(tmp_path, monkeypatch)
    jumelle = _archive(tmp_path, 8, [_ligne(i) for i in range(30, 60)], autres_octets=True).name
    _passage_suivant_sans_reprise(tmp_path, monkeypatch, jumelle)
    assert _deposes(tmp_path) == 60
    repris, etat = _reprendre(tmp_path)
    assert repris == 1 and _deposes(tmp_path) == 60
    (cle,) = [c for c in etat if noms[1] in c]
    assert etat[cle]["batch"] == lot["batch_id"]
    assert _passer(tmp_path, *noms) == 0
    lignes = _lignes_au_coffre(tmp_path)
    assert len(lignes) == len(set(lignes)) == 60 and len(_shards_sur_disque(tmp_path)) == 3, "rien n'est relu ni redéposé"


@pytest.mark.parametrize("degat", ["absent", "modifie", "remplace"])
def test_un_shard_absent_modifie_ou_retire_par_le_dedoublonnage_n_entre_pas_dans_l_index(tmp_path: Path, monkeypatch, degat: str):
    noms, lot, _manifeste = _etat_apres_coupure(tmp_path, monkeypatch)
    derniere = lot["fichiers"][-1]
    shard = tmp_path / derniere["shard"]
    if degat == "absent":
        shard.rename(shard.with_name(shard.name + ".ailleurs"))
    elif degat == "modifie":
        shard.write_bytes(shard.read_bytes() + b"\x00")
    else:
        chemin_index = tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
        index = _index(tmp_path)
        index["shards_remplaces"] = [{"shard": derniere["shard"], "remplace_par": None, "retire_par_lot": "x"}]
        chemin_index.write_text(json.dumps(index), encoding="utf-8")
    repris, etat = _reprendre(tmp_path)
    assert _deposes(tmp_path) == 30, "rien de plus n'entre dans l'index"
    if degat == "remplace":
        assert repris == 1 and any(noms[1] in cle for cle in etat), (
            "déjà classé par le dédoublonnage : ses lignes sont représentées, la source est inscrite")
    else:
        assert repris == 0 and not any(noms[1] in cle for cle in etat), "la source reste à relire : rien sans preuve"


def _oublier_le_journal(manifeste: Path) -> dict:
    """Remet le manifeste dans sa forme d'AVANT le 3/12/2026 : sans la copie de l'entrée du registre."""
    lot = json.loads(manifeste.read_text(encoding="utf-8"))
    for entree in lot["fichiers"]:
        entree.pop("etat_source")
        entree.pop("cle_source")
    manifeste.write_text(json.dumps(lot), encoding="utf-8")
    return lot


def test_un_manifeste_d_avant_la_correction_se_termine_quand_c_est_une_archive_lue_en_entier(tmp_path: Path, monkeypatch):
    """Le manifeste du passage arrêté le 3/12 ne porte pas la copie du registre. Pour une archive `.gz` lue en entier et
    inchangée depuis, tout se recalcule comme le certificateur l'aurait écrit une seconde plus tard."""
    noms, _lot, manifeste = _etat_apres_coupure(tmp_path, monkeypatch)
    lot = _oublier_le_journal(manifeste)
    repris, etat = _reprendre(tmp_path)
    assert repris == 1 and _deposes(tmp_path) == 60
    (cle,) = [c for c in etat if noms[1] in c]
    assert etat[cle]["batch"] == lot["batch_id"] and etat == _etat(tmp_path), "le registre est écrit sur disque"
    assert _passer(tmp_path, *noms) == 0 and len(_shards_sur_disque(tmp_path)) == 2, "rien n'est relu"
    assert set(etat[cle]) == set(_etat(tmp_path)[[c for c in etat if noms[0] in c][0]]), "même forme que l'entrée voisine"


def test_un_manifeste_d_avant_la_correction_n_est_pas_termine_si_l_archive_a_change_depuis(tmp_path: Path, monkeypatch):
    noms, _lot, manifeste = _etat_apres_coupure(tmp_path, monkeypatch)
    lot = _oublier_le_journal(manifeste)
    lot["fichiers"][-1]["source_cutoff_ms"] = 1_000          # l'archive porte une date de modification PLUS RÉCENTE
    manifeste.write_text(json.dumps(lot), encoding="utf-8")
    repris, etat = _reprendre(tmp_path)
    assert repris == 0 and _deposes(tmp_path) == 30 and not any(noms[1] in cle for cle in etat)


def test_un_manifeste_d_avant_la_correction_n_est_pas_termine_pour_une_archive_scellee_en_partie(tmp_path: Path, monkeypatch):
    """Une archive dont seule la suite a été scellée (début déjà reconnu) : sans la copie du registre, on ne sait pas
    jusqu'où allait le préfixe d'avant. On ne déclare rien."""
    noms, _lot, manifeste = _etat_apres_coupure(tmp_path, monkeypatch)
    lot = _oublier_le_journal(manifeste)
    lot["fichiers"][-1]["source_octets"] = [4096, None]
    manifeste.write_text(json.dumps(lot), encoding="utf-8")
    repris, etat = _reprendre(tmp_path)
    assert repris == 0 and _deposes(tmp_path) == 30 and not any(noms[1] in cle for cle in etat)


def test_un_lot_termine_n_est_jamais_rejoue(tmp_path: Path):
    """Seul un passage INTERROMPU a un point de reprise à finir. L'index et le registre d'un lot terminé peuvent avoir
    été changés exprès depuis (dédoublonnage, annulation) : on n'y revient pas."""
    (nom,) = [_archive(tmp_path, 1, [_ligne(i) for i in range(30)]).name]
    assert _passer(tmp_path, nom) == 0 and _deposes(tmp_path) == 30
    (manifeste,) = _manifestes(tmp_path)
    assert "en_cours" not in json.loads(manifeste.read_text(encoding="utf-8")), "test aveugle : le lot doit être terminé"
    coffre = tmp_path / "runtime" / "coffre_certifie"
    index = _index(tmp_path)
    index["shards"] = []                                     # retiré de l'index, et sa source du registre, à la main
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps(index), encoding="utf-8")
    assert S._reprendre_les_points_inacheves(tmp_path, coffre, {}, None) == 0
    assert _deposes(tmp_path) == 0


def test_un_manifeste_d_avant_la_correction_n_est_pas_termine_pour_un_ruban_vivant(tmp_path: Path, monkeypatch):
    """Sans la copie du registre, le préfixe scellé d'un ruban vivant ne se retrouve pas avec certitude : on ne déclare
    rien, le ruban sera relu comme avant."""
    vivant = tmp_path / "runtime" / "data" / "asset_ctx_tape.jsonl"
    vivant.parent.mkdir(parents=True)
    vivant.write_text("".join(json.dumps(_ligne(i)) + "\n" for i in range(40)), encoding="utf-8")
    with monkeypatch.context() as coupure:
        _couper_apres_le_manifeste(coupure, au_fichier=1)
        with pytest.raises(KeyboardInterrupt):
            _passer(tmp_path, vivant.name)
    (manifeste,) = _manifestes(tmp_path)
    _oublier_le_journal(manifeste)
    coffre = tmp_path / "runtime" / "coffre_certifie"
    assert S._reprendre_les_points_inacheves(tmp_path, coffre, {}, None) == 0
    assert not (coffre / "LOCAL_INDEX.json").exists()
