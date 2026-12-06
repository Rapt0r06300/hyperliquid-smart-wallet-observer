"""Certification plus rapide, résultat IDENTIQUE (5/12/2026).

Florent : « Il faut que le certificateur soit beaucoup plus rapide », « Ne baisse jamais la qualité des données »,
« 1 et 2 » (plusieurs cœurs ; magasins audités en même temps), « Je veux juste que tu améliores ton code pour une
certification plus rapide sans rien casser ni dégrader ». Chaque test compare l'ANCIEN chemin (un seul cœur) et le
NOUVEAU (plusieurs cœurs) sur les mêmes données : lignes gardées, doublons, quarantaine, comptes, identités — égaux.
"""
from __future__ import annotations

import gzip
import json
import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import collecter_market_lane as L  # noqa: E402
import scellement_parallele as SP  # noqa: E402
import sceller_coffre_local as S  # noqa: E402

from hl_observer.datasets import recensement_donnees as RD  # noqa: E402
from hl_observer.datasets.empreintes_compactes import EnsembleDEntiers  # noqa: E402
from hl_observer.datasets.identites_bornees import IdentitesBornees  # noqa: E402
from hl_observer.ops import budget_cpu_certificateur as BC  # noqa: E402
from hl_observer.ops import echec_silencieux as E  # noqa: E402

T0 = 1_795_000_000_000


@pytest.fixture(autouse=True)
def budget_cpu_simule(monkeypatch) -> list:
    """Le VRAI budget CPU (6 cœurs sur 8, 60 %) se pose sur tout le processus et ne se retire pas : jamais sur celui
    de pytest. Ici il est simulé ; il est vérifié pour de vrai dans des processus à part (sonde, vrai script)."""
    appels: list = []
    monkeypatch.setattr(BC, "borner_ce_processus", lambda: appels.append(1) or {"simule": True})
    return appels


def _cotation(k: int, *, croisee: bool = False) -> str:
    row = L.parser_bbo({"coin": "BTC" if k % 2 else "ETH", "time": T0 + 1000 * k,
                        "bbo": [{"px": str(100.0 + k), "sz": "1"}, {"px": str(100.5 + k), "sz": "2"}]},
                       recv_ms=T0 + 1000 * k + 40)
    if croisee:                                             # vendeur sous l'acheteur : le contrôle doit l'écarter
        row["bid_px"], row["ask_px"] = row["ask_px"] + 1.0, row["bid_px"]
    return json.dumps(row, separators=(",", ":"))


def _source(dossier: Path) -> tuple[Path, str]:
    lignes = [_cotation(k) for k in range(40)]
    lignes[7] = lignes[3]                                   # doublon d'identité dans le fichier
    lignes[11] = '{"coin": "BTC", pas du json'              # JSON invalide → quarantaine
    lignes[13] = _cotation(13, croisee=True)                # cotation croisée → quarantaine
    lignes[17] = ""                                         # ligne vide : ignorée, pas comptée
    deja_au_coffre = _cotation(21)
    source = dossier / "runtime" / "data" / "bbo_tape.jsonl"
    source.parent.mkdir(parents=True)
    source.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    return source, deja_au_coffre


def _sceller(racine: Path, *, pool) -> tuple[dict, str, str, IdentitesBornees]:
    source, deja = _source(racine)
    seconde = source.with_name("bbo_tape_suite.jsonl")      # recouvre la première : doublons ENTRE fichiers
    seconde.write_text("\n".join([_cotation(k) for k in range(30, 55)]) + "\n", encoding="utf-8")
    coffre = racine / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    vus = IdentitesBornees(racine / "travail")
    contenus = EnsembleDEntiers()
    norm, _decision, _raison = S.certifier_record(json.loads(deja), famille="bbo", source="HYPERLIQUID_BBO_WS", now_ms=T0 + 10**7)
    contenus.add(S.empreinte_contenu(S._ecrire_json({**norm, "tier": "LOCAL", "reconciliation_status": "LOCAL_UNRECONCILED"}).encode()))

    class Journal:
        def write(self, _t):
            return 0

        def flush(self):
            return None

    entree = S.sceller_fichier(source, coffre, "LOT", source_tag="HYPERLIQUID_BBO_WS", famille="bbo", now_ms=T0 + 10**7,
                               deja_vus=vus, log=Journal(), contenus_coffre=contenus, pool=pool)
    suite = S.sceller_fichier(seconde, coffre, "LOT", source_tag="HYPERLIQUID_BBO_WS", famille="bbo", now_ms=T0 + 10**7,
                              deja_vus=vus, log=Journal(), contenus_coffre=contenus, pool=pool)
    texte = gzip.decompress((racine / entree["shard"]).read_bytes()).decode("utf-8")
    texte += "|" + gzip.decompress((racine / suite["shard"]).read_bytes()).decode("utf-8")
    entree["suite"] = {k: suite[k] for k in ("deposes", "coins", "jours", "ts_min_ms", "ts_max_ms", "stats")}
    quar = next((racine / "runtime" / "coffre_certifie" / "quarantine").rglob("*.jsonl")).read_text(encoding="utf-8")
    return entree, texte, quar, vus


@pytest.mark.parametrize("lot, lot_octets", [(6, 10**9), (10**9, 700)], ids=["lots_en_lignes", "lots_en_octets"])
def test_plusieurs_coeurs_donnent_exactement_le_meme_scellement(tmp_path: Path, monkeypatch, lot, lot_octets) -> None:
    monkeypatch.setattr(SP, "LOT", lot)                     # plusieurs lots, dans le désordre des processus
    monkeypatch.setattr(SP, "LOT_OCTETS", lot_octets)       # coupés au nombre de lignes, ou au poids (carnets L2)
    avant, texte_avant, quar_avant, vus_avant = _sceller(tmp_path / "un_coeur", pool=None)
    with SP.ouvrir(2) as pool:
        apres, texte_apres, quar_apres, vus_apres = _sceller(tmp_path / "plusieurs", pool=pool)
    assert texte_apres == texte_avant, "mêmes lignes gardées, mêmes octets, même ordre"
    assert quar_apres == quar_avant, "même quarantaine"
    for cle in ("deposes", "coins", "jours", "ts_min_ms", "ts_max_ms", "stats", "source", "shard", "suite"):
        assert apres[cle] == avant[cle], cle
    st = avant["stats"]
    assert st["quarantaine"] == 2 and st["doublons"] == 2 and avant["deposes"] == 35, "le jeu d'essai couvre bien tout"
    assert avant["suite"]["stats"]["doublons"] == 10 and avant["suite"]["deposes"] == 15, "10 doublons ENTRE fichiers"
    assert len(vus_apres) == len(vus_avant) == 50
    vus_avant.fermer()
    vus_apres.fermer()


def test_un_processus_qui_tombe_voit_son_lot_refait_a_l_identique() -> None:
    lignes = [_cotation(k) for k in range(9)]

    class PoolEnPanne:
        _max_workers = 2

        def submit(self, *_a, **_k):
            class Futur:
                def result(self):
                    raise RuntimeError("processus tombé")
            return Futur()

    attendu = SP.preparer(("bbo", "HYPERLIQUID_BBO_WS", T0 + 10**7, False, "bbo_tape.jsonl", lignes))
    refaits_avant, echecs_avant = SP.lots_refaits_ici(), E.instantane()
    obtenu = list(SP.evenements(PoolEnPanne(), iter(lignes), famille="bbo", source_tag="HYPERLIQUID_BBO_WS",
                                now_ms=T0 + 10**7, rattrapage=False, nom_source="bbo_tape.jsonl", lot=4))
    assert obtenu == attendu
    assert SP.lots_refaits_ici() - refaits_avant == 3, "9 lignes en lots de 4 : 3 lots refaits, et COMPTÉS"
    assert dict(E.ecart(echecs_avant)[0]) == {"tools/scellement_parallele.py:lot_refait_par_le_processus_principal": 3}


def test_le_nombre_de_processus_suit_la_memoire_et_peut_etre_coupe(monkeypatch) -> None:
    monkeypatch.delenv(SP.SANS_PARALLELE, raising=False)
    monkeypatch.delenv(SP.TRAVAILLEURS_IMPOSES, raising=False)
    go = 1024 ** 3
    assert SP.travailleurs_conseilles(16 * go, coeurs=16) == 6, "6 cœurs sur 8 autorisés par Florent"
    assert SP.travailleurs_conseilles(16 * go, coeurs=8) == 3, "moitié moins de processeurs, moitié moins de processus"
    assert SP.MEMOIRE_GARDEE_POUR_LA_COLLECTE == S.MEMOIRE_A_LAISSER_LIBRE, "la même marge que le reste du Certificateur"
    assert SP.travailleurs_conseilles(int(6.5 * go), coeurs=16) == 2, "6 Go laissés aux collecteurs, 200 Mo par processus"
    assert SP.travailleurs_conseilles(int(6.3 * go), coeurs=16) == 0, "pas la place : le scellement d'avant"
    assert SP.travailleurs_conseilles(16 * go, coeurs=4) == 0, "un seul processus ne vaut pas le parallèle"
    monkeypatch.setenv(SP.TRAVAILLEURS_IMPOSES, "3")
    assert SP.travailleurs_conseilles(1 * go, coeurs=2) == 3, "nombre imposé (essais d'équivalence)"
    monkeypatch.setenv(SP.SANS_PARALLELE, "1")
    assert SP.travailleurs_conseilles(16 * go, coeurs=16) == 0, "coupé : passe avant tout"


def test_le_parallele_n_est_pris_qu_avec_l_ensemble_d_identites_attendu(tmp_path: Path) -> None:
    assert SP.utilisable(IdentitesBornees(tmp_path / "a"))
    assert not SP.utilisable(set())
    assert not SP.utilisable(IdentitesBornees(tmp_path / "b", tranche=lambda _i: ("x", 0)))


def test_l_empreinte_precalculee_repond_comme_l_identite(tmp_path: Path) -> None:
    from hl_observer.datasets.empreintes_compactes import empreinte
    from hl_observer.datasets.identites_bornees import tranche_d_une_identite

    a, b = IdentitesBornees(tmp_path / "a"), IdentitesBornees(tmp_path / "b")
    identites = [("bbo", ("BTC", T0 + k, 1.0, 2.0)) for k in range(50)] + [("trades_marche", "ETH", T0, 7, "h", 1.0, 2.0)]
    for x in identites:
        a.add(x)
        b.ajouter_precalcule(tranche_d_une_identite(x), empreinte(x))
    for x in identites + [("bbo", ("SOL", T0, 1.0, 2.0))]:
        assert (x in a) == (x in b) == b.contient_precalcule(tranche_d_une_identite(x), empreinte(x))
    assert len(a) == len(b) == 51


def test_les_echecs_comptes_ailleurs_sont_rapatries_a_l_identique() -> None:
    E.reinitialiser()
    E.noter("site.a", ValueError("x"))
    avant = E.instantane()
    E.noter("site.a", ValueError("x"))
    E.noter("site.b", KeyError("y"))
    delta = E.ecart(avant)
    assert delta == ([("site.a", 1), ("site.b", 1)], {"site.a": "ValueError", "site.b": "KeyError"})
    E.reinitialiser()
    E.fusionner(delta)
    E.fusionner(delta)
    assert E.resume()["total_echecs"] == 4 and [s["site"] for s in E.resume()["sites"]] == ["site.a", "site.b"]
    E.reinitialiser()


def _projet(racine: Path) -> None:
    """Un petit projet avec chacun des magasins audités, des fichiers de toutes sortes."""
    for z in RD.ZONES:
        if z.genre == "MAGASIN" and "*" not in z.motif:
            d = racine / z.motif
            d.mkdir(parents=True, exist_ok=True)
            for k in range(3):
                (d / f"f{k}.jsonl").write_text('{"a": 1}\n' * (k + 1), encoding="utf-8")
                (d / "sous" / str(k)).mkdir(parents=True, exist_ok=True)
                (d / "sous" / str(k) / "manifest.json").write_text("{}", encoding="utf-8")
    shards = racine / "runtime/recovery/full/usable/shards/x"
    shards.mkdir(parents=True, exist_ok=True)
    (shards / "a.jsonl.gz").write_bytes(gzip.compress(b'{"a":1}\n'))
    local = racine / "runtime/coffre_certifie/local/shards/bbo"
    local.mkdir(parents=True, exist_ok=True)
    (local / "L1__bbo_tape.jsonl.gz").write_bytes(gzip.compress(b'{"a":1}\n'))
    donnees = racine / "runtime" / "data"
    donnees.mkdir(parents=True, exist_ok=True)
    (donnees / "bbo_tape.jsonl").write_text('{"a": 1}\n', encoding="utf-8")


def _sans_horloge(rapport: dict) -> dict:
    return {k: v for k, v in rapport.items() if k not in ("genere_ms", "duree_s")}


def test_les_magasins_audites_en_meme_temps_donnent_le_meme_rapport(tmp_path: Path, budget_cpu_simule) -> None:
    _projet(tmp_path)
    E.reinitialiser()
    un_par_un = RD.recenser(tmp_path, travailleurs=0)
    echecs_un = E.resume(limite=500)
    E.reinitialiser()
    assert not budget_cpu_simule
    ensemble = RD.recenser(tmp_path, travailleurs=3)
    assert budget_cpu_simule, "le budget CPU est posé avant les audits en parallèle"
    echecs_ensemble = E.resume(limite=500)
    E.reinitialiser()
    assert un_par_un["magasins_non_verifies"], "le petit projet a bien des magasins à auditer"
    assert json.dumps(_sans_horloge(ensemble), sort_keys=False, default=str) == \
        json.dumps(_sans_horloge(un_par_un), sort_keys=False, default=str), "même rapport, même ordre"
    assert echecs_ensemble == echecs_un, "mêmes échecs avalés, comptés pareil"


def test_un_audit_dont_le_processus_tombe_est_refait_sur_place_et_compte(tmp_path: Path, monkeypatch) -> None:
    import concurrent.futures as CF

    class PoolEnPanne:
        def __init__(self, *_a, **_k) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a) -> bool:
            return False

        def submit(self, *_a, **_k):
            futur = CF.Future()
            futur.set_exception(RuntimeError("processus tombé"))
            return futur

    _projet(tmp_path)
    E.reinitialiser()
    un_par_un = RD.recenser(tmp_path, travailleurs=0)
    avant = E.instantane()
    E.reinitialiser()
    monkeypatch.setattr(CF, "ProcessPoolExecutor", PoolEnPanne)
    tout_en_panne = RD.recenser(tmp_path, travailleurs=3)
    compte = E.instantane()[0]
    E.reinitialiser()
    assert json.dumps(_sans_horloge(tout_en_panne), sort_keys=False, default=str) ==         json.dumps(_sans_horloge(un_par_un), sort_keys=False, default=str), "tout refait sur place : même rapport"
    refaits = compte.pop("datasets/recensement_parallele.py:audit_refait_sur_place", 0)
    assert refaits == len(un_par_un["magasins_non_verifies"]) + 1, "chaque magasin + le catalogue SAFE, COMPTÉS"
    assert compte == avant[0], "les autres échecs avalés : comptés pareil"


@pytest.mark.skipif(os.name != "nt", reason="lanceurs Windows : rien de spécial ici, mais le « spawn » y est le défaut")
def test_le_demarrage_spawn_est_explicite() -> None:
    with SP.ouvrir(2) as pool:
        assert pool._mp_context.get_start_method() == "spawn"


def _petit_projet(racine: Path) -> None:
    data = racine / "runtime" / "data"
    data.mkdir(parents=True)
    bbo = [_cotation(k) for k in range(60)]
    bbo[5], bbo[9], bbo[12] = bbo[2], "pas du json", _cotation(12, croisee=True)
    (data / "bbo_tape.jsonl").write_text("\n".join(bbo) + "\n", encoding="utf-8")
    comptant = [json.dumps({**json.loads(_cotation(k)), "coin": "@107"}) for k in range(25)]
    comptant[7] = comptant[3]
    (data / "copy_vault_comptant_bbo_lane.jsonl").write_text("\n".join(comptant) + "\n", encoding="utf-8")
    trades = [json.dumps(L.parser_trade({"coin": "@107", "px": str(40 + k / 100), "sz": "1", "time": T0 + 1000 * k,
                                          "side": "B" if k % 2 else "A", "tid": k, "hash": f"0x{k}"}, recv_ms=T0 + 1000 * k + 30))
              for k in range(30)]
    trades[4] = trades[1]
    (data / "copy_vault_comptant_trades_lane.jsonl").write_text("\n".join(trades) + "\n", encoding="utf-8")


def _coffre(racine: Path) -> tuple[dict, dict]:
    index = json.loads((racine / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text(encoding="utf-8"))
    contenu = {}
    for s in index["shards"]:
        base = Path(s["shard"]).name.split("__", 1)[-1]
        contenu[(s.get("famille"), base)] = (gzip.decompress((racine / s["shard"]).read_bytes()).decode("utf-8"),
                                             s.get("deposes"), s.get("coins"), s.get("jours"), s.get("ts_min_ms"),
                                             s.get("ts_max_ms"))
    quar = {p.name.split("__", 1)[-1]: p.read_text(encoding="utf-8")
            for p in (racine / "runtime/coffre_certifie/quarantine").rglob("*.jsonl")}
    return contenu, quar


def test_un_passage_complet_du_certificateur_donne_le_meme_coffre(tmp_path: Path, monkeypatch, budget_cpu_simule) -> None:
    resultats = {}
    for nom, parallele in (("un_coeur", False), ("plusieurs", True)):
        racine = tmp_path / nom
        _petit_projet(racine)
        if parallele:
            monkeypatch.delenv(SP.SANS_PARALLELE, raising=False)
            monkeypatch.setenv(SP.TRAVAILLEURS_IMPOSES, "2")
        else:
            monkeypatch.setenv(SP.SANS_PARALLELE, "1")
        assert S.main(["--root", str(racine), "--now-ms", str(T0 + 10**7)]) == 0
        resultats[nom] = _coffre(racine)
    contenu, quar = resultats["un_coeur"]
    assert budget_cpu_simule, "le budget CPU (6 cœurs, 60 %) est posé AVANT d'ouvrir les processus de travail"
    assert len(contenu) == 3 and quar, "trois familles scellées, une quarantaine"
    assert resultats["plusieurs"] == resultats["un_coeur"], "même coffre : fragments, comptes, quarantaine"


def test_le_vrai_script_lance_comme_par_le_lanceur_donne_le_meme_coffre(tmp_path: Path) -> None:
    """Le .cmd lance `tools/sceller_coffre_local.py` comme SCRIPT : sous Windows (« spawn »), chaque processus de
    travail recharge alors ce script. Les deux modes, lancés pour de vrai dans un processus à part, rendent le même coffre."""
    import subprocess

    resultats = {}
    for nom, reglage in (("un_coeur", {SP.SANS_PARALLELE: "1"}), ("plusieurs", {SP.TRAVAILLEURS_IMPOSES: "2"})):
        racine = tmp_path / nom
        _petit_projet(racine)
        env = {k: v for k, v in os.environ.items() if k not in (SP.SANS_PARALLELE, SP.TRAVAILLEURS_IMPOSES)}
        env.update(reglage, PYTHONPATH=str(RACINE / "src"), PYTHONIOENCODING="utf-8")
        # le script en `__main__` (comme `python tools\sceller_coffre_local.py` du .cmd), avec les modules de CE dépôt
        # devant : le Python embarqué ajoute de lui-même le `src` du projet installé (fichier ._pth)
        amorce = ("import runpy, sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]; script = sys.argv[3]; "
                  "sys.argv = [script] + sys.argv[4:]; runpy.run_path(script, run_name='__main__')")
        r = subprocess.run([sys.executable, "-X", "utf8", "-c", amorce, str(RACINE / "src"), str(RACINE / "tools"),
                            str(RACINE / "tools" / "sceller_coffre_local.py"),
                            "--root", str(racine), "--now-ms", str(T0 + 10**7)],
                           env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        assert r.returncode == 0, (r.stdout[-2000:], r.stderr[-2000:])
        if nom == "plusieurs":
            assert "Scellement sur 2 coeurs de travail" in r.stdout, "le parallèle a bien été pris"
        resultats[nom] = _coffre(racine)
    assert resultats["plusieurs"] == resultats["un_coeur"]


def test_le_plan_du_budget_cpu_prend_6_coeurs_du_haut_a_100_pour_cent() -> None:
    """5/12/2026, Florent (« Accélère tout », puis « 6 cœurs à 100 % ») : 6 cœurs du haut, pleine puissance ; les cœurs 0
    et 1 restent libres pour l'opérateur et les collecteurs. Avant : 60 % (45 % de la machine)."""
    assert BC.PUISSANCE_AUTORISEE == 1.0 and BC.COEURS_AUTORISES == 6
    ryzen = [0x3 << (2 * k) for k in range(8)]                     # 8 cœurs, 2 processeurs logiques chacun
    assert BC.plan(ryzen, total_logiques=16) == (0xFFF0, 7500), "processeurs 4 à 15 ; 100 % de 12/16 = 75 % de la machine"
    assert BC.plan(ryzen, total_logiques=16, puissance=0.60) == (0xFFF0, 4500), "l'ancien réglage reste calculable"
    assert BC.plan([1, 2, 4, 8], total_logiques=4) == (0xF, 10000), "machine plus petite : tous ses cœurs, à 100 %"
    with pytest.raises(ValueError):
        BC.plan([], total_logiques=16)


SONDE = '''
import ctypes, json, subprocess, sys
if sys.argv[-1] == "--enfant":
    k = ctypes.WinDLL("kernel32"); k.GetCurrentProcess.restype = ctypes.c_void_p
    b = ctypes.c_int(); k.IsProcessInJob(ctypes.c_void_p(k.GetCurrentProcess()), None, ctypes.byref(b))
    a, s = ctypes.c_size_t(), ctypes.c_size_t()
    k.GetProcessAffinityMask(ctypes.c_void_p(k.GetCurrentProcess()), ctypes.byref(a), ctypes.byref(s))
    print(json.dumps({"dans_job": bool(b.value), "affinite": a.value})); sys.exit(0)
sys.path[:0] = [sys.argv[1]]
from hl_observer.ops import budget_cpu_certificateur as B
etat = B.borner_ce_processus()
class T(ctypes.Structure): _fields_ = [("ControlFlags", ctypes.c_ulong), ("CpuRate", ctypes.c_ulong)]
k = ctypes.WinDLL("kernel32"); t = T()
k.QueryInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
k.QueryInformationJobObject(ctypes.c_void_p(etat["job"]), 15, ctypes.byref(t), ctypes.sizeof(t), None)
e = subprocess.run([sys.executable, __file__, "--enfant"], capture_output=True, text=True, timeout=60)
print(json.dumps({"etat": etat, "plafond": t.CpuRate, "drapeaux": t.ControlFlags, "enfant": json.loads(e.stdout or "{}"),
                  "idempotent": B.borner_ce_processus() == etat}))
'''


@pytest.mark.skipif(os.name != "nt", reason="budget posé par Windows (job object)")
def test_le_vrai_budget_cpu_est_pose_par_windows_et_herite_par_les_enfants(tmp_path: Path) -> None:
    import subprocess

    sonde = tmp_path / "sonde.py"
    sonde.write_text(SONDE, encoding="utf-8")
    r = subprocess.run([sys.executable, "-X", "utf8", str(sonde), str(RACINE / "src")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    vu = json.loads(r.stdout.strip().splitlines()[-1])
    masque, taux = BC.plan(BC.masques_des_coeurs_physiques(), total_logiques=os.cpu_count() or 1)
    assert vu["etat"]["masque"] == masque and vu["plafond"] == taux, "affinité et plafond tels que calculés"
    assert vu["drapeaux"] == 0x5, "plafond DUR (activé + dur)"
    assert vu["enfant"] == {"dans_job": True, "affinite": masque}, "un processus de travail hérite du budget"
    assert vu["idempotent"]


def test_budget_cpu_refuse_un_seul_coeur_et_meme_coffre(tmp_path: Path, monkeypatch, capsys) -> None:
    def refuse():
        raise OSError("refusé")

    monkeypatch.setattr(BC, "borner_ce_processus", refuse)
    resultats = {}
    for nom, reglage in (("reference", {SP.SANS_PARALLELE: "1"}), ("refus", {SP.TRAVAILLEURS_IMPOSES: "2"})):
        monkeypatch.delenv(SP.SANS_PARALLELE, raising=False)
        monkeypatch.delenv(SP.TRAVAILLEURS_IMPOSES, raising=False)
        for k, v in reglage.items():
            monkeypatch.setenv(k, v)
        racine = tmp_path / nom
        _petit_projet(racine)
        assert S.main(["--root", str(racine), "--now-ms", str(T0 + 10**7)]) == 0
        resultats[nom] = _coffre(racine)
    assert "Scellement sur un seul coeur (OSError)" in capsys.readouterr().out, "le refus est dit, pas tu"
    assert resultats["refus"] == resultats["reference"]


def test_budget_cpu_refuse_les_magasins_un_par_un_et_meme_rapport(tmp_path: Path, monkeypatch) -> None:
    def refuse():
        raise OSError("refusé")

    _projet(tmp_path)
    E.reinitialiser()
    un_par_un = RD.recenser(tmp_path, travailleurs=0)
    avant = E.instantane()
    E.reinitialiser()
    monkeypatch.setattr(BC, "borner_ce_processus", refuse)
    refus = RD.recenser(tmp_path, travailleurs=3)
    compte = E.instantane()[0]
    E.reinitialiser()
    assert json.dumps(_sans_horloge(refus), default=str) == json.dumps(_sans_horloge(un_par_un), default=str)
    assert compte.pop("datasets/recensement_parallele.py:budget_cpu_refuse") == 1, "le refus est compté"
    assert compte == avant[0]
