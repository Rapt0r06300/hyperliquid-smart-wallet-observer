"""15/12/2026 : le LABO remplit lui-même GitHub (« c'est le laboratoire qui doit s'occuper de faire ça », Florent).

Le pilote demande l'envoi au plus toutes les 6 heures, détaché et en priorité basse ; jamais deux envois à la fois ; jamais
pendant une poussée GitHub. L'envoi lui-même est `donnees_vers_releases` (jamais d'écrasement, empreintes vérifiées)."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import labo_envoi_github as envoi
import pytest

PYTHON = {"nom": "python.exe"}


def _proc(script: str) -> dict:
    return dict(PYTHON, arguments=["python.exe", "-I", f"tools/{script}", "--faire"], commande=f"python.exe tools/{script}")


class Popen:
    def __init__(self):
        self.appels = []

    def __call__(self, args, **options):
        self.appels.append((args, options))


def _demander(tmp_path, popen, t, processus=(), poussee=False):
    return envoi.envoyer_si_du(tmp_path, popen=popen, maintenant=t, processus=lambda: list(processus),
                               poussee=lambda: poussee)


def test_le_labo_lance_l_envoi_au_plus_toutes_les_6_h(tmp_path):
    popen, t = Popen(), 1_797_350_000.0
    assert _demander(tmp_path, popen, t) is True
    args, options = popen.appels[0]
    assert args[0] == sys.executable and any(str(x).endswith("labo_envoi_github.py") for x in args)
    assert options["stdin"] is not None and options["cwd"] == str(tmp_path)
    assert _demander(tmp_path, popen, t + 5 * 3600) is False
    assert _demander(tmp_path, popen, t + 6 * 3600 + 1) is True
    assert len(popen.appels) == 2


def test_rien_ne_part_si_un_envoi_tourne_deja_meme_lance_a_la_main(tmp_path):
    popen = Popen()
    for script in ("donnees_vers_releases.py", "labo_envoi_github.py"):
        assert _demander(tmp_path, popen, 1_797_350_000.0, processus=[_proc(script)]) is False
    assert popen.appels == []
    # un terminal qui ne fait que CITER le nom (une recherche) n'est pas un envoi
    cite = {"nom": "bash.exe", "arguments": ["grep", "donnees_vers_releases.py"], "commande": "grep donnees_vers_releases.py"}
    assert _demander(tmp_path, popen, 1_797_350_000.0, processus=[cite]) is True


@pytest.mark.parametrize("script", [
    "coffre_a_jour_automatique.py",
    "rattrapage_complet.py",
    "telecharger_cryptohftdata_max.py",
    "certifier_externe_cryptohftdata.py",
])
def test_un_envoi_attend_la_certification_le_rattrapage_ou_le_telechargement(tmp_path, script):
    popen = Popen()
    assert _demander(tmp_path, popen, 1_797_350_000.0, processus=[_proc(script)]) is False
    assert popen.appels == [] and not (tmp_path / envoi.LANCEMENT).exists()


def test_un_envoi_attend_la_phase_labo_qui_lit_explicitement_les_telechargements(tmp_path):
    popen = Popen()
    lecteur = dict(PYTHON, arguments=["python.exe", "tools/labo_deux_phases.py", "--phase", "1", "--plan",
                                     "plan.json", "--telechargements"])
    assert _demander(tmp_path, popen, 1_797_350_000.0, processus=[lecteur]) is False
    assert popen.appels == [] and not (tmp_path / envoi.LANCEMENT).exists()


def test_retrait_reportee_si_le_labo_commence_a_lire_pendant_l_envoi(tmp_path, monkeypatch):
    (tmp_path / envoi.RETRAIT_AUTORISE).parent.mkdir(parents=True)
    (tmp_path / envoi.RETRAIT_AUTORISE).write_text(json.dumps({"coffre": True, "ticks": False}), encoding="utf-8")
    appels = []
    monkeypatch.setattr(envoi, "_envoyer", lambda argv: appels.append(list(argv)) or 0)
    lecteur = dict(PYTHON, arguments=["python.exe", "tools/labo_deux_phases.py", "--phase", "1", "--telechargements"])
    monkeypatch.setattr(envoi, "_processus_de_la_machine", lambda: [lecteur])

    assert envoi.main(["--racine", str(tmp_path)]) == 0
    assert not any("--retirer" in args for args in appels)
    assert any("--verifier-echantillon" in args for args in appels)
    assert (tmp_path / envoi.RETRAIT_AUTORISE).is_file()


def test_rien_ne_part_pendant_une_poussee_github(tmp_path):
    popen = Popen()
    assert _demander(tmp_path, popen, 1_797_350_000.0, poussee=True) is False
    assert popen.appels == [] and not (tmp_path / envoi.LANCEMENT).exists()


def test_un_lancement_rate_ne_bloque_pas_6_h(tmp_path):
    def casse(*_a, **_k):
        raise OSError("pas de python")

    with pytest.raises(OSError):
        _demander(tmp_path, casse, 1_797_350_000.0)
    assert not (tmp_path / envoi.LANCEMENT).exists()


def test_l_envoi_prend_un_verrou_et_le_rend(tmp_path, monkeypatch):
    vus = []

    def faux_main(argv):
        vus.append(list(argv))
        assert json.loads((tmp_path / envoi.VERROU).read_text(encoding="utf-8"))["pid"] == os.getpid()
        return 0

    monkeypatch.setattr(envoi, "_envoyer", faux_main)
    assert envoi.main(["--racine", str(tmp_path)]) == 0
    # 16/12/2026, Florent : « tous les téléchargements iront là-bas » : les tiers partent aussi (dépôt privé)
    assert [a[a.index("--seulement") + 1] for a in vus] == ["coffre", "tiers", "ticks", "dossiers"]
    assert all("--faire" in a for a in vus)
    assert not (tmp_path / envoi.VERROU).exists()


def test_un_second_envoi_est_refuse_tant_que_le_premier_vit(tmp_path, monkeypatch):
    (tmp_path / envoi.VERROU).parent.mkdir(parents=True)
    (tmp_path / envoi.VERROU).write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}), encoding="utf-8")
    monkeypatch.setattr(envoi, "_envoyer", lambda argv: (_ for _ in ()).throw(AssertionError("ne doit pas partir")))
    assert envoi.main(["--racine", str(tmp_path)]) == envoi.CODE_DEJA_EN_COURS
    assert (tmp_path / envoi.VERROU).exists()


def test_l_echec_du_coffre_n_empeche_pas_les_ticks_et_se_voit_au_code(tmp_path, monkeypatch):
    vus = []
    monkeypatch.setattr(envoi, "_envoyer", lambda argv: vus.append(argv[argv.index("--seulement") + 1]) or
                        (1 if vus[-1] == "coffre" else 0))
    assert envoi.main(["--racine", str(tmp_path)]) == 1
    assert vus == ["coffre", "tiers", "ticks", "dossiers"]


def test_le_pilote_demande_l_envoi_pendant_un_long_calcul(tmp_path):
    import labo_autonome as pilote

    t = [1_797_350_000.0]
    appels: list[str] = []
    dits: list[str] = []
    conducteur = pilote.Pilote(tmp_path, lancer=lambda *_a, **_k: {"code": 0}, observer=lambda _e: {},
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=dits.append,
                               heure=lambda: "12:00", candidats=lambda _r: [], horloge=lambda: t[0],
                               envoi_github=lambda _r: appels.append("envoi") is None)
    conducteur.battement_memoire(77)
    conducteur.battement_memoire(77)
    assert appels == ["envoi"]
    assert any("GitHub" in d for d in dits)
    journal = (tmp_path / pilote.DOSSIER / "JOURNAL.ndjson").read_text(encoding="utf-8")
    assert "ENVOI_GITHUB_LANCE" in journal


def test_le_pilote_reel_branche_l_envoi():
    texte = (Path(__file__).resolve().parents[1] / "tools" / "labo_autonome.py").read_text(encoding="utf-8")
    assert "envoi_github=None if a.etat else lancer_l_envoi_github" in texte


def test_le_pilote_refuse_de_publier_depuis_une_racine_non_canonique(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    import labo_autonome as pilote

    canonique = tmp_path / "depot-canonique"
    monkeypatch.setattr(pilote, "RACINE", canonique)
    appels = []
    monkeypatch.setitem(sys.modules, "labo_envoi_github",
                        SimpleNamespace(envoyer_si_du=lambda root: appels.append(root) or True))

    assert pilote.lancer_l_envoi_github(tmp_path / "copie-de-test") is False
    assert appels == []
    assert "racine canonique" in capsys.readouterr().out


def test_le_pilote_autorise_l_envoi_depuis_le_depot_canonique(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import labo_autonome as pilote

    canonique = tmp_path / "depot-canonique"
    monkeypatch.setattr(pilote, "RACINE", canonique)
    appels = []
    monkeypatch.setitem(sys.modules, "labo_envoi_github",
                        SimpleNamespace(envoyer_si_du=lambda root: appels.append(Path(root).resolve()) or True))

    assert pilote.lancer_l_envoi_github(canonique) is True
    assert appels == [canonique.resolve()]


# ---------------------------------------------------------------- le Certificateur remplit GitHub (Florent, 15/12/2026)
def test_un_passage_reussi_du_certificateur_lance_l_envoi_sans_attendre_6_h(tmp_path, monkeypatch):
    monkeypatch.setattr(envoi, "RACINE", tmp_path)
    popen = Popen()
    (tmp_path / envoi.LANCEMENT).parent.mkdir(parents=True)
    (tmp_path / envoi.LANCEMENT).write_text(json.dumps({"ts": time.time()}), encoding="utf-8")   # envoi il y a 0 s
    phrase = envoi.envoyer_apres_le_certificateur(tmp_path, popen=popen, processus=lambda: [], poussee=lambda: False)
    assert len(popen.appels) == 1 and "GitHub" in phrase


def test_le_certificateur_differe_l_envoi_si_le_labo_lit_encore_les_telechargements(tmp_path, monkeypatch):
    monkeypatch.setattr(envoi, "RACINE", tmp_path)
    popen = Popen()
    lecteur = dict(PYTHON, arguments=["python.exe", "tools/labo_deux_phases.py", "--phase", "1", "--telechargements"])
    phrase = envoi.envoyer_apres_le_certificateur(tmp_path, popen=popen, processus=lambda: [lecteur],
                                                   poussee=lambda: False)
    assert popen.appels == [] and "reporté" in phrase
    assert not (tmp_path / envoi.LANCEMENT).exists()


def test_le_certificateur_d_un_dossier_de_test_n_envoie_rien(tmp_path, monkeypatch):
    monkeypatch.setattr(envoi, "RACINE", tmp_path / "le_vrai_depot")
    popen = Popen()
    assert envoi.envoyer_apres_le_certificateur(tmp_path, popen=popen, processus=lambda: [], poussee=lambda: False) == ""
    assert popen.appels == []


def test_le_certificateur_n_envoie_ni_pendant_une_poussee_ni_en_double(tmp_path, monkeypatch):
    monkeypatch.setattr(envoi, "RACINE", tmp_path)
    popen = Popen()
    phrase = envoi.envoyer_apres_le_certificateur(tmp_path, popen=popen, processus=lambda: [], poussee=lambda: True)
    assert popen.appels == [] and "poussée" in phrase
    phrase = envoi.envoyer_apres_le_certificateur(tmp_path, popen=popen, processus=lambda: [_proc("labo_envoi_github.py")],
                                                  poussee=lambda: False)
    assert popen.appels == [] and "déjà" in phrase


def test_le_vrai_certificateur_lance_l_envoi_apres_un_passage_reussi():
    texte = (Path(__file__).resolve().parents[1] / "tools" / "sceller_coffre_local.py").read_text(encoding="utf-8")
    fin = texte.index("code_final = _finaliser_certification(root, anomalies, recensement_final")
    suite = texte[fin:fin + 900]
    assert "if code_final == 0:" in suite and "envoyer_apres_le_certificateur(root" in suite


# ---------------------------------------------------------------- le retrait du disque (but final de Florent, 15/12/2026)
def _journal_des_appels(monkeypatch, codes=None):
    """Chaque appel à donnees_vers_releases : (action, source). ``codes`` : (action, source) -> code rendu."""
    vus = []

    def faux(argv):
        action = ("verifier" if "--verifier-echantillon" in argv else "retirer" if "--retirer" in argv else "envoyer")
        cle = (action, argv[argv.index("--seulement") + 1])
        vus.append(cle)
        if action == "retirer":
            assert "--faire" in argv
        return (codes or {}).get(cle, 0)

    monkeypatch.setattr(envoi, "_envoyer", faux)
    return vus


def _autoriser(tmp_path, **sources):
    (tmp_path / envoi.RETRAIT_AUTORISE).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / envoi.RETRAIT_AUTORISE).write_text(json.dumps({**sources, "pourquoi": "test"}), encoding="utf-8")


def test_sans_autorisation_ecrite_rien_ne_quitte_le_disque(tmp_path, monkeypatch, capsys):
    vus = _journal_des_appels(monkeypatch)
    assert envoi.main(["--racine", str(tmp_path)]) == 0
    assert vus == [("envoyer", "coffre"), ("envoyer", "tiers"), ("envoyer", "ticks"), ("envoyer", "dossiers")]
    assert "verrouillé" in capsys.readouterr().out


def test_autorise_pour_le_coffre_le_retrait_suit_un_echantillon_sans_ecart(tmp_path, monkeypatch):
    _autoriser(tmp_path, coffre=True)
    monkeypatch.setattr(envoi, "_processus_de_la_machine", lambda: [])
    vus = _journal_des_appels(monkeypatch)
    assert envoi.main(["--racine", str(tmp_path)]) == 0
    # 16/12/2026 17:26 : les tiers AVANT les ticks. PÉRIMÉ le 20/12/2026 05:00 : « TOUT part d'abord, le retrait vient
    # après » (19/12 23:40). Florent, 20/12 : « On doit libérer le disque c'est pour ça que je te demande d'envoyer… ».
    # Chaque famille retirable quitte le disque AVANT l'envoi de la suivante. 20/12/2026 06:25 (Florent : « d'abord envoi
    # tout sur github ») : le coffre, lui, est vérifié et retiré à la FIN (échantillon de 824 pièces, ≈ 55 min).
    assert vus == [("envoyer", "coffre"), ("envoyer", "tiers"), ("envoyer", "ticks"), ("envoyer", "dossiers"),
                   ("verifier", "coffre"), ("retirer", "coffre")]


def test_chaque_famille_retirable_quitte_le_disque_avant_l_envoi_de_la_suivante(tmp_path, monkeypatch):
    """PÉRIMÉ le 20/12/2026 05:00 : « toutes les familles partent avant le moindre retrait » (19/12 : l'envoi de 15:01
    retirait encore les tiers à 23:36 et nos ticks n'étaient plus partis depuis le 18/12 13:26).

    20/12/2026 04:52 : 93 Go libres, ≈ 10 Go perdus par heure ; Florent : « On doit libérer le disque c'est pour ça que je
    te demande d'envoyer toutes nos datas ». Avec la famille « dossiers » (~500 Go, envoi seul) en dernier, le retrait
    des tiers (219 Go, autorisé) attendait des heures. Désormais chaque famille est envoyée, puis retirée si elle est
    autorisée (mêmes gardes), avant l'envoi de la suivante."""
    _autoriser(tmp_path, coffre=True, tiers=True, ticks=True)
    monkeypatch.setattr(envoi, "_processus_de_la_machine", lambda: [])
    vus = _journal_des_appels(monkeypatch)
    assert envoi.main(["--racine", str(tmp_path)]) == 0
    # 20/12/2026 06:25 : la vérification du coffre (≈ 55 min, petit gain de place) passe après tous les envois.
    assert vus == [("envoyer", "coffre"),
                   ("envoyer", "tiers"), ("verifier", "tiers"), ("retirer", "tiers"),
                   ("envoyer", "ticks"), ("verifier", "ticks"), ("retirer", "ticks"),
                   ("envoyer", "dossiers"),
                   ("verifier", "coffre"), ("retirer", "coffre")]



def test_les_dossiers_partent_mais_ne_quittent_jamais_le_disque_meme_avec_une_autorisation(tmp_path, monkeypatch):
    """20/12/2026 : la famille « dossiers » (Hydromancer, rapports, recherche, catalogue, corpus…) est ENVOYÉE au dépôt
    privé, jamais retirée par le labo : leurs lecteurs n'ont pas été audités, et une autorisation écrite par erreur ne
    suffit pas."""
    _autoriser(tmp_path, coffre=True, tiers=True, ticks=True, dossiers=True)
    monkeypatch.setattr(envoi, "_processus_de_la_machine", lambda: [])
    vus = _journal_des_appels(monkeypatch)
    assert envoi.main(["--racine", str(tmp_path)]) == 0
    assert ("envoyer", "dossiers") in vus
    assert ("verifier", "dossiers") not in vus and ("retirer", "dossiers") not in vus

def test_un_echantillon_avec_ecart_ou_un_envoi_rate_ne_retire_rien(tmp_path, monkeypatch):
    _autoriser(tmp_path, coffre=True, ticks=True)
    vus = _journal_des_appels(monkeypatch, {("verifier", "coffre"): 1, ("envoyer", "ticks"): 1})
    assert envoi.main(["--racine", str(tmp_path)]) == 1
    assert ("retirer", "coffre") not in vus and ("retirer", "ticks") not in vus and ("verifier", "ticks") not in vus


def test_une_autorisation_illisible_ou_pas_vraie_ne_retire_rien(tmp_path, monkeypatch):
    (tmp_path / envoi.RETRAIT_AUTORISE).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / envoi.RETRAIT_AUTORISE).write_text("{coffre: oui", encoding="utf-8")
    vus = _journal_des_appels(monkeypatch)
    envoi.main(["--racine", str(tmp_path)])
    _autoriser(tmp_path, coffre="oui", ticks=1)
    envoi.main(["--racine", str(tmp_path)])
    assert {a for a, _ in vus} == {"envoyer"}


def test_les_tiers_ne_quittent_pas_le_disque_sans_autorisation_ecrite_pour_eux(tmp_path, monkeypatch):
    """16/12/2026 : envoyés au dépôt privé, les téléchargements restent sur le disque tant que tous leurs lecteurs
    n'ont pas été audités (``"tiers": true`` écrit à la main, comme pour le coffre)."""
    _autoriser(tmp_path, coffre=True, ticks=True)
    monkeypatch.setattr(envoi, "_processus_de_la_machine", lambda: [])
    vus = _journal_des_appels(monkeypatch)
    assert envoi.main(["--racine", str(tmp_path)]) == 0
    assert ("envoyer", "tiers") in vus and ("verifier", "tiers") not in vus and ("retirer", "tiers") not in vus


# --------------------------------------------------------------------------- 17/12/2026 : l'envoi vu par son verrou

def _verrou(root, pid, ts):
    chemin = root / envoi.VERROU
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps({"pid": pid, "ts": ts}), encoding="utf-8")
    return chemin


def _pid_mort():
    import subprocess

    fini = subprocess.Popen([sys.executable, "-c", "pass"])
    fini.wait()
    return fini.pid


def test_un_envoi_lance_sans_le_nom_du_script_est_vu_par_son_verrou(tmp_path):
    """17/12/2026 15:04 : l'envoi de dot (script Python encodé, sans « donnees_vers_releases.py » dans sa ligne de
    commande) tenait le verrou. Le labo ne le voyait pas, et son témoin a bloqué 6 h pour un envoi refusé aussitôt."""
    _verrou(tmp_path, os.getpid(), time.time())
    popen = Popen()
    assert envoi.envoi_en_cours([], tmp_path) is True
    assert _demander(tmp_path, popen, time.time()) is False
    assert popen.appels == [] and not (tmp_path / envoi.LANCEMENT).exists()
    assert envoi.envoi_en_cours([]) is False            # sans racine : les seuls processus, comme avant


@pytest.mark.parametrize("cas", ["vivant", "mort", "illisible", "sans_pid", "sans_ts", "perime", "long_meme_processus"])
def test_le_verrou_compte_exactement_quand_verrou_pid_refuserait_de_le_prendre(tmp_path, monkeypatch, cas):
    from hl_observer.ops import verrou_pid

    perime = envoi.VERROU_PERIME_S
    if cas == "long_meme_processus":
        perime = 1.0
        monkeypatch.setattr(envoi, "VERROU_PERIME_S", perime)
    ecrit = {"vivant": (os.getpid(), time.time()), "mort": (_pid_mort(), time.time()), "sans_pid": (0, time.time()), "sans_ts": (os.getpid(), 0),
             "perime": (os.getpid(), time.time() - 25 * 3600), "long_meme_processus": (os.getpid(), time.time() - 2)}
    if cas == "illisible":
        (tmp_path / envoi.VERROU).parent.mkdir(parents=True)
        (tmp_path / envoi.VERROU).write_text("pas du json", encoding="utf-8")
    else:
        _verrou(tmp_path, *ecrit[cas])
    avant = (tmp_path / envoi.VERROU).read_bytes()
    vu = envoi.envoi_en_cours([], tmp_path)
    assert (tmp_path / envoi.VERROU).read_bytes() == avant      # regarder le verrou ne le prend jamais
    copie = tmp_path / "copie" / "ENVOI_EN_COURS.json"
    copie.parent.mkdir()
    copie.write_bytes((tmp_path / envoi.VERROU).read_bytes())
    pris, _ = verrou_pid.prendre(copie, perime_s=perime)
    assert vu is (not pris)
    assert vu is (cas in ("vivant", "sans_ts", "long_meme_processus"))


def test_apres_un_passage_le_certificateur_n_envoie_pas_pendant_un_envoi_vu_par_son_verrou(tmp_path, monkeypatch):
    monkeypatch.setattr(envoi, "RACINE", tmp_path)
    _verrou(tmp_path, os.getpid(), time.time())
    popen = Popen()
    phrase = envoi.envoyer_apres_le_certificateur(tmp_path, popen=popen, processus=lambda: [], poussee=lambda: False)
    assert popen.appels == [] and "déjà" in phrase and not (tmp_path / envoi.LANCEMENT).exists()


def test_lance_pour_de_vrai_l_envoi_cede_d_abord_le_disque(tmp_path, monkeypatch):
    """19/12/2026 : l'envoi fait partie du labo, il cède le disque comme lui. Mesure : pendant le retrait des copies
    déjà en ligne, l'envoi faisait 5 466 opérations disque/s en priorité normale et le calcul du labo, en très basse,
    lisait 40 Mo/s ; envoi en très basse : 1 930 opérations/s, calcul à 58 Mo/s."""
    vus: list = []
    monkeypatch.setattr(envoi, "ceder_le_disque", lambda: vus.append("disque cédé"))
    monkeypatch.setattr(envoi, "_envoyer", lambda argv: vus.append("envoi") or 1)
    monkeypatch.setattr(sys, "argv", ["labo_envoi_github.py", "--racine", str(tmp_path)])

    envoi.main()

    assert vus[0] == "disque cédé" and "envoi" in vus


@pytest.mark.skipif(os.name != "nt", reason="priorité disque Windows")
def test_ceder_le_disque_met_l_envoi_en_priorite_disque_tres_basse():
    import subprocess

    import psutil

    enfant = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        psutil.Process(enfant.pid).ionice(psutil.IOPRIO_NORMAL)
        envoi.ceder_le_disque(enfant.pid)
        assert psutil.Process(enfant.pid).ionice() == psutil.IOPRIO_VERYLOW
    finally:
        enfant.kill()
        enfant.wait()


@pytest.mark.skipif(os.name != "nt", reason="priorité processeur Windows")
def test_ceder_le_disque_met_aussi_l_envoi_en_priorite_processeur_basse_comme_les_collecteurs():
    """20/12/2026 04:17 : les collecteurs tournent en priorité BASSE ; l'envoi, lancé en sous-normale, passait AVANT
    eux sur un processeur saturé. Il cède désormais aussi le processeur (ses « gh » enfants en héritent)."""
    import subprocess

    import psutil

    enfant = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        psutil.Process(enfant.pid).nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        envoi.ceder_le_disque(enfant.pid)
        assert psutil.Process(enfant.pid).nice() == psutil.IDLE_PRIORITY_CLASS
    finally:
        enfant.kill()
        enfant.wait()


# ------------------------------------------------------------------- 20/12/2026 : reprendre à une famille donnée
def test_l_envoi_peut_ne_traiter_que_certaines_familles_dans_l_ordre_habituel(tmp_path, monkeypatch):
    """20/12/2026 05:55 : remplacer un envoi en cours (code d'avant) par un envoi du code du jour sans refaire coffre et
    tiers (échantillon de 824 pièces, ≈ 30 min) : il reprend aux familles demandées, toujours dans l'ordre habituel."""
    vus = _journal_des_appels(monkeypatch)
    assert envoi.main(["--racine", str(tmp_path), "--familles", "dossiers,ticks"]) == 0
    assert vus == [("envoyer", "ticks"), ("envoyer", "dossiers")]


def test_une_famille_inconnue_n_envoie_rien(tmp_path, monkeypatch):
    vus = _journal_des_appels(monkeypatch)
    with pytest.raises(SystemExit):
        envoi.main(["--racine", str(tmp_path), "--familles", "ticks,inconnue"])
    assert vus == [] and not (tmp_path / envoi.VERROU).exists()


def test_le_lancement_transmet_les_familles(tmp_path, monkeypatch):
    monkeypatch.setattr(envoi, "RACINE", tmp_path)
    popen = Popen()
    envoi.envoyer_apres_le_certificateur(tmp_path, popen=popen, processus=lambda: [], poussee=lambda: False,
                                         familles=("ticks", "dossiers"))
    args, _options = popen.appels[0]
    assert args[args.index("--familles") + 1] == "ticks,dossiers"
    popen = Popen()
    (tmp_path / envoi.LANCEMENT).unlink()
    envoi.envoyer_apres_le_certificateur(tmp_path, popen=popen, processus=lambda: [], poussee=lambda: False)
    assert "--familles" not in popen.appels[0][0]
