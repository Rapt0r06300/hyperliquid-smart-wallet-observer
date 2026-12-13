"""12/12/2026 — l'IA locale sur le PROCESSEUR quand la carte graphique n'a pas la place.

POURQUOI. Florent, 12/12/2026 vers 13:40 : « Si c'est le cas, l'IA ne se mettra jamais en route. » Mesuré le 12/12 : la
carte graphique (16 Go) n'avait que 2,4 Go libres toute la journée, il en faut 6,5 ; le registre du banc compte
6 refus sur 6 ce jour-là (97 consultations le 4/12, 7 le 11/12, quand la carte avait la place). Florent : « Fais tout le
nécessaire. »

LA RÈGLE (jamais au détriment des collecteurs, « adapte-toi à ma RAM ») :
  * carte libre (≥ 6,5 Go) : rien ne change, l'IA tourne sur la carte ;
  * carte pleine : l'IA tourne sur le processeur SEULEMENT si la mémoire vive disponible atteint 10,5 Go (le modèle
    7,4 Go + la réserve de 3 Go des collecteurs) ET si 6 cœurs logiques sont libres ; elle n'en prend que 4, ne touche
    pas la carte (CUDA masqué, ``num_gpu: 0``), et c'est toujours le petit modèle (qwen3:8b) ;
  * pendant qu'elle tourne sur le processeur, un garde éteint le serveur qu'elle a lancé si la mémoire vive disponible
    passe sous la réserve des collecteurs : le lot se compose alors sans elle.
Tout est injecté : aucun vrai processus, aucune vraie mesure, aucun réseau.
"""
from __future__ import annotations

import contextlib
import importlib.util
import json
import math
import sys
import threading
import time
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "tools") not in sys.path:
    sys.path.insert(0, str(RACINE / "tools"))


def _charger(nom: str):
    spec = importlib.util.spec_from_file_location(nom, RACINE / "tools" / f"{nom}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


cerveau = _charger("labo_cerveau")
ia = cerveau.ia


def _ou(memoire, carte, coeurs=10.0):
    return ia.ou_tourner(memoire_libre=lambda: memoire, carte_libre=lambda: carte, coeurs_libres=lambda: coeurs)


# ------------------------------------------------------------------ où tourner
def test_carte_libre_l_ia_reste_sur_la_carte() -> None:
    assert _ou(12.0, 8.0) == ("carte", "")
    assert _ou(ia.MEMOIRE_MIN_GO, ia.CARTE_MIN_GO, 0.0) == ("carte", "")      # les cœurs ne comptent pas sur la carte


def test_carte_pleine_l_ia_passe_sur_le_processeur_si_la_memoire_et_les_coeurs_le_permettent() -> None:
    lieu, raison = _ou(12.0, 2.4, 8.0)
    assert lieu == "processeur"
    assert "2,4 Go libres" in raison and "processeur" in raison


def test_carte_pleine_et_memoire_courte_pas_d_ia_et_la_raison_dit_les_deux() -> None:
    lieu, raison = _ou(5.9, 2.4)
    assert lieu is None
    assert "2,4 Go libres, il en faut 6,5" in raison
    assert "5,9 Go" in raison and "10,5" in raison


def test_carte_pleine_et_processeur_occupe_pas_d_ia() -> None:
    lieu, raison = _ou(12.0, 2.4, 1.9)
    assert lieu is None and "1,9 cœurs libres" in raison and "il en faut 6" in raison


def test_memoire_sous_la_reserve_des_collecteurs_ni_carte_ni_processeur() -> None:
    assert _ou(2.0, 12.0)[0] is None
    assert _ou(2.0, 2.0, 16.0)[0] is None


@pytest.mark.parametrize("mauvaise", [None, math.nan, math.inf, -1.0, True, "12"])
def test_une_mesure_impossible_vaut_un_non(mauvaise) -> None:
    assert _ou(mauvaise, 2.0, 16.0)[0] is None
    assert _ou(12.0, 2.0, mauvaise)[0] is None


def test_sans_carte_mesurable_le_processeur_suffit() -> None:
    assert _ou(12.0, None, 8.0)[0] == "processeur"


def test_sur_le_processeur_c_est_toujours_le_petit_modele(monkeypatch) -> None:
    monkeypatch.setattr(ia, "meilleur_modele", lambda: ia.MODELE_FORT)
    assert ia.modele_pour("processeur") == ia.MODELE
    assert ia.modele_pour("carte") == ia.MODELE_FORT


# ------------------------------------------------------------------ la question part sans la carte
class _Reponse:
    def __init__(self, corps: dict) -> None:
        self._octets = json.dumps(corps).encode("utf-8")

    def read(self) -> bytes:
        return self._octets

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        return None


def _ouvrir_qui_note(vus: list):
    def ouvrir(requete, timeout):
        vus.append(json.loads(requete.data.decode("utf-8")))
        return _Reponse({"model": "qwen3:8b", "done": True, "done_reason": "stop", "prompt_eval_count": 20,
                         "eval_count": 5, "message": {"role": "assistant", "content": "{\"x\": 1}"}})
    return ouvrir


def test_sur_le_processeur_la_question_interdit_la_carte_et_borne_les_fils() -> None:
    vus: list = []
    schema = {"type": "object"}
    assert ia.demander([{"role": "user", "content": "q"}], schema, ouvrir=_ouvrir_qui_note(vus), sur_processeur=True) == {"x": 1}
    assert vus[0]["options"]["num_gpu"] == 0 and vus[0]["options"]["num_thread"] == ia.FILS_PROCESSEUR
    assert ia.demander([{"role": "user", "content": "q"}], schema, ouvrir=_ouvrir_qui_note(vus)) == {"x": 1}
    assert "num_gpu" not in vus[1]["options"] and "num_thread" not in vus[1]["options"]


def test_le_serveur_lance_pour_le_processeur_ne_voit_pas_la_carte(monkeypatch) -> None:
    vus: dict = {}

    class _Popen:
        def __init__(self, commande, **options):
            vus.update(options["env"])

    monkeypatch.setattr(ia.subprocess, "Popen", _Popen)
    ia._lancer_sans_carte(Path("ollama.exe"), ia.ADRESSE)
    assert vus["CUDA_VISIBLE_DEVICES"] == "-1" and vus["OLLAMA_HOST"] == "127.0.0.1:11434"


# ------------------------------------------------------------------ le garde de la mémoire
def test_le_garde_eteint_le_serveur_si_la_memoire_des_collecteurs_est_menacee(tmp_path: Path) -> None:
    executable = tmp_path / "ollama.exe"
    executable.write_bytes(b"")
    arrets: list = []
    eteint = threading.Event()
    memoire = iter([12.0, 11.0, 2.5] + [2.5] * 1000)

    def arreter(processus) -> None:
        arrets.append(processus)
        eteint.set()

    etats = iter([False] + [True] * 1000)            # éteinte à l'arrivée : le labo la lance lui-même
    with ia.serveur_a_la_demande(executable=executable, repond=lambda _a: next(etats), lancer=lambda _e, _a: "serveur",
                                 arreter=arreter, sur_processeur=True, memoire_libre=lambda: next(memoire),
                                 pas_garde_s=0.01, dormir=lambda _s: None) as pret:
        assert pret is True
        assert eteint.wait(5.0), "le garde n'a pas éteint le serveur"
    assert arrets[0] == "serveur"


def test_sans_menace_le_garde_ne_fait_rien_et_s_arrete_avec_le_serveur(tmp_path: Path) -> None:
    executable = tmp_path / "ollama.exe"
    executable.write_bytes(b"")
    arrets: list = []
    avant = threading.active_count()
    etats = iter([False] + [True] * 1000)
    with ia.serveur_a_la_demande(executable=executable, repond=lambda _a: next(etats), lancer=lambda _e, _a: "serveur",
                                 arreter=arrets.append, sur_processeur=True, memoire_libre=lambda: 12.0,
                                 pas_garde_s=0.01, dormir=lambda _s: None) as pret:
        assert pret is True
        time.sleep(0.1)
        assert arrets == []
    assert arrets == ["serveur"]                     # l'arrêt normal, une fois
    time.sleep(0.1)
    assert threading.active_count() <= avant          # aucun garde orphelin


# ------------------------------------------------------------------ le cerveau et le banc s'en servent
def _serveur_qui_note(vus: dict):
    @contextlib.contextmanager
    def serveur(**options):
        vus["serveur"] = options
        yield True
    return serveur


def test_le_cerveau_compose_avec_l_ia_sur_le_processeur(monkeypatch) -> None:
    vus: dict = {}

    def demander(messages, schema, **options):
        vus["demande"] = options
        return {"idee": "x", "propositions": []}

    monkeypatch.setattr(ia, "ou_tourner", lambda: ("processeur", "carte graphique : 2,4 Go libres, il en faut 6,5 : processeur"))
    monkeypatch.setattr(ia, "serveur_a_la_demande", _serveur_qui_note(vus))
    monkeypatch.setattr(ia, "meilleur_modele", lambda: ia.MODELE_FORT)
    monkeypatch.setattr(ia, "demander", demander)
    dits: list = []
    reponse = cerveau.proposer_avec_ollama(lecons={}, noms=("horizon_ms",), domaines={"horizon_ms": (30_000, 300_000)},
                                           historique=[], combien=2, graine=1, dire=dits.append)
    assert reponse["etat"] == "OK" and reponse["lieu"] == "processeur" and reponse["modele"] == ia.MODELE
    assert vus["serveur"] == {"sur_processeur": True} and vus["demande"]["sur_processeur"] is True
    assert vus["demande"]["modele"] == ia.MODELE
    assert any("processeur" in d for d in dits)


def test_le_cerveau_sans_place_ni_carte_ni_processeur_compose_sans_elle(monkeypatch) -> None:
    def interdit(**_options):
        raise AssertionError("pas de place : pas d'IA")

    monkeypatch.setattr(ia, "ou_tourner", lambda: (None, "carte graphique : 2,4 Go libres, il en faut 6,5 ; processeur : "
                                                         "mémoire vive disponible 5,9 Go, il en faut 10,5"))
    monkeypatch.setattr(ia, "serveur_a_la_demande", interdit)
    reponse = cerveau.proposer_avec_ollama(lecons={}, noms=("horizon_ms",), domaines={"horizon_ms": (30_000,)},
                                           historique=[], combien=2, graine=1, dire=lambda _t: None)
    assert reponse["etat"] == "PAS_DE_PLACE" and "5,9 Go" in reponse["raison"]
    assert cerveau.lecon_de_l_ia(verdicts=[{"proposition": {}, "verdict": "mauvaise"}], meilleurs=[], dire=lambda _t: None) is None


def test_la_lecon_de_l_ia_peut_s_ecrire_sur_le_processeur(monkeypatch) -> None:
    vus: dict = {}

    def demander(messages, schema, **options):
        vus["demande"] = options
        return {"lecon": "court", "affirmations": []}

    monkeypatch.setattr(ia, "ou_tourner", lambda: ("processeur", "processeur"))
    monkeypatch.setattr(ia, "serveur_a_la_demande", _serveur_qui_note(vus))
    monkeypatch.setattr(ia, "demander", demander)
    lecon = cerveau.lecon_de_l_ia(verdicts=[{"proposition": {}, "verdict": "mauvaise"}], meilleurs=[], dire=lambda _t: None)
    assert lecon is not None and lecon["lecon"] == "court"
    assert vus["serveur"] == {"sur_processeur": True} and vus["demande"]["sur_processeur"] is True


def test_le_banc_consulte_l_ia_sur_le_processeur(monkeypatch) -> None:
    import banc_des_hypotheses as O
    import labo_ia_locale as ia_du_banc

    vus: dict = {"demandes": []}

    def demander(messages, schema, **options):
        vus["demandes"].append(options)
        return None

    monkeypatch.setattr(ia_du_banc, "ou_tourner", lambda: ("processeur", "processeur"))
    monkeypatch.setattr(ia_du_banc, "serveur_a_la_demande", _serveur_qui_note(vus))
    monkeypatch.setattr(ia_du_banc, "meilleur_modele", lambda: ia_du_banc.MODELE_FORT)
    monkeypatch.setattr(ia_du_banc, "demander", demander)
    candidats = O.candidats_pour_l_ia([], deja=set(), univers_permis={"crypto"}, n=6, graine=1)
    _propositions, note = O.propositions_de_l_ia([], 2, candidats=candidats)
    assert vus["serveur"] == {"sur_processeur": True}
    assert vus["demandes"] and all(d.get("sur_processeur") is True and d.get("modele") == ia_du_banc.MODELE
                                   for d in vus["demandes"])
    assert "processeur" in note


def test_le_banc_sans_place_dit_les_deux_raisons(monkeypatch) -> None:
    import banc_des_hypotheses as O
    import labo_ia_locale as ia_du_banc

    monkeypatch.setattr(ia_du_banc, "ou_tourner", lambda: (None, "carte graphique : 2,4 Go libres ; processeur : 5,9 Go"))
    monkeypatch.setattr(ia_du_banc, "serveur_a_la_demande", lambda **_o: (_ for _ in ()).throw(AssertionError("pas d'IA")))
    candidats = O.candidats_pour_l_ia([], deja=set(), univers_permis={"crypto"}, n=6, graine=1)
    _propositions, note = O.propositions_de_l_ia([], 2, candidats=candidats)
    assert note == "IA non consultée : carte graphique : 2,4 Go libres ; processeur : 5,9 Go"
