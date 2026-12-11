"""L'IA locale du labo (Ollama) : allumee seulement quand le labo en a besoin, jamais hors de la machine (2/12/2026).

DEMANDES DE FLORENT, le 2/12/2026 : « on va mettre une IA ollama je pense pour l'auto amelioration », puis « Je veux
que ollama s'allume seulement quand on a besoin de lui donc labo et moteur ».

CE QUI EST VERIFIE ICI, sans reseau ni vrai processus (tout est injecte) :
  * l'adresse : la machine elle-meme et rien d'autre. Une adresse ailleurs est refusee AVANT tout appel ;
  * l'interrupteur : eteinte, le labo l'allume, attend qu'elle reponde, puis eteint CE qu'il a allume, meme apres une
    panne ; deja allumee par quelqu'un, il s'en sert et ne l'eteint pas ; absente ou muette, il s'en passe ;
  * la question : la reponse doit etre un objet JSON, le modele est decharge aussitot (``keep_alive: 0``), et toute
    panne (reseau, reponse illisible, delai) rend « rien » : le labo continue alors sans l'IA.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import urllib.error
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]


def _charger():
    spec = importlib.util.spec_from_file_location("labo_ia_locale", RACINE / "tools" / "labo_ia_locale.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ia = _charger()


# ------------------------------------------------------------------ l'adresse
@pytest.mark.parametrize("adresse", ["http://127.0.0.1:11434", "http://localhost:11434", "http://[::1]:11434"])
def test_la_machine_elle_meme_est_acceptee(adresse: str) -> None:
    assert ia.adresse_locale(adresse)


@pytest.mark.parametrize("adresse", [
    "https://api.exemple.com", "http://192.168.1.20:11434", "http://127.0.0.1.exemple.com:11434",
    "http://localhost.exemple.com", "https://127.0.0.1:11434", "file:///C:/x", "", "127.0.0.1:11434",
    "http://utilisateur@exemple.com@127.0.0.1:11434",
])
def test_toute_autre_adresse_est_refusee(adresse: str) -> None:
    assert not ia.adresse_locale(adresse)


# ------------------------------------------------------------------ l'interrupteur
class _Faux:
    """Un faux Ollama : il repond apres ``pret_apres`` verifications une fois lance (jamais si ``None``)."""

    def __init__(self, *, deja_allume: bool = False, pret_apres: int | None = 2) -> None:
        self.deja_allume, self.pret_apres = deja_allume, pret_apres
        self.lances: list[tuple[str, str]] = []
        self.arretes: list[object] = []
        self.verifications = 0

    def repond(self, _adresse: str) -> bool:
        if self.deja_allume:
            return True
        if not self.lances or self.pret_apres is None:
            return False
        self.verifications += 1
        return self.verifications > self.pret_apres

    def lancer(self, executable: Path, adresse: str) -> object:
        self.lances.append((str(executable), adresse))
        return "processus-du-labo"

    def arreter(self, processus: object) -> None:
        self.arretes.append(processus)

    def options(self, executable: Path) -> dict:
        return {"executable": executable, "repond": self.repond, "lancer": self.lancer, "arreter": self.arreter,
                "dormir": lambda _s: None, "attente_max_s": 5.0, "pas_s": 1.0}


@pytest.fixture
def executable(tmp_path: Path) -> Path:
    fichier = tmp_path / "ollama.exe"
    fichier.write_bytes(b"")
    return fichier


def test_eteinte_le_labo_l_allume_puis_eteint_ce_qu_il_a_allume(executable: Path) -> None:
    faux = _Faux()
    with ia.serveur_a_la_demande(**faux.options(executable)) as joignable:
        assert joignable is True
        assert faux.lances == [(str(executable), ia.ADRESSE)] and faux.arretes == []
    assert faux.arretes == ["processus-du-labo"]


def test_meme_apres_une_panne_ce_qu_il_a_allume_est_eteint(executable: Path) -> None:
    faux = _Faux()
    with pytest.raises(RuntimeError), ia.serveur_a_la_demande(**faux.options(executable)):
        raise RuntimeError("panne pendant l'usage")
    assert faux.arretes == ["processus-du-labo"]


def test_deja_allumee_par_quelqu_un_il_s_en_sert_sans_l_eteindre(executable: Path) -> None:
    faux = _Faux(deja_allume=True)
    with ia.serveur_a_la_demande(**faux.options(executable)) as joignable:
        assert joignable is True
    assert faux.lances == [] and faux.arretes == [], "ce n'est pas le labo qui l'a allumee : il n'y touche pas"


def test_muette_il_s_en_passe_et_eteint_quand_meme_ce_qu_il_a_lance(executable: Path) -> None:
    faux = _Faux(pret_apres=None)
    with ia.serveur_a_la_demande(**faux.options(executable)) as joignable:
        assert joignable is False
    assert len(faux.lances) == 1 and faux.arretes == ["processus-du-labo"]


def test_absente_de_la_machine_il_s_en_passe_sans_rien_lancer(tmp_path: Path) -> None:
    faux = _Faux()
    with ia.serveur_a_la_demande(**faux.options(tmp_path / "pas_installe.exe")) as joignable:
        assert joignable is False
    assert faux.lances == [] and faux.arretes == []


def test_une_adresse_hors_de_la_machine_n_allume_rien(executable: Path) -> None:
    faux = _Faux(deja_allume=True)
    with ia.serveur_a_la_demande(adresse="http://192.168.1.20:11434", **faux.options(executable)) as joignable:
        assert joignable is False
    assert faux.lances == []


# ------------------------------------------------------------------ la question
class _Reponse:
    def __init__(self, corps: bytes) -> None:
        self.corps = corps

    def read(self) -> bytes:
        return self.corps

    def __enter__(self) -> _Reponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


def _ouvrir_qui_rend(contenu: str, vus: list) -> object:
    def ouvrir(requete, timeout):
        vus.append((requete.full_url, json.loads(requete.data.decode("utf-8")), timeout))
        return _Reponse(json.dumps({"model": ia.MODELE, "done": True, "done_reason": "stop",
                                    "prompt_eval_count": 40, "eval_count": 10,
                                    "message": {"role": "assistant", "content": contenu}}).encode("utf-8"))
    return ouvrir


SCHEMA = {"type": "object", "properties": {"duree": {"type": "integer"}}, "required": ["duree"]}


def test_la_question_part_vers_la_machine_avec_un_format_impose_et_le_modele_est_decharge_aussitot() -> None:
    vus: list = []
    reponse = ia.demander([{"role": "user", "content": "?"}], SCHEMA, ouvrir=_ouvrir_qui_rend('{"duree": 3600}', vus),
                          graine=7, delai_s=90.0)
    assert reponse == {"duree": 3600}
    url, corps, delai = vus[0]
    assert url == ia.ADRESSE + "/api/chat" and delai == 90.0
    assert corps["model"] == ia.MODELE and corps["format"] == SCHEMA
    assert corps["stream"] is False and corps["think"] is False
    assert corps["keep_alive"] == 0, "le modele quitte la carte graphique des qu'il a repondu"
    assert corps["options"]["seed"] == 7


def test_la_reflexion_du_modele_s_allume_sur_demande() -> None:
    """MESURE DU 2/12/2026 (18 questions a reponse connue) : 14 bonnes reponses sans reflexion, 17 avec."""
    vus: list = []
    ia.demander([{"role": "user", "content": "?"}], SCHEMA, ouvrir=_ouvrir_qui_rend('{"duree": 1}', vus), reflexion=True)
    assert vus[0][1]["think"] is True


@pytest.mark.parametrize("contenu", ["pas du JSON", "[1, 2]", '"texte"', ""])
def test_une_reponse_qui_n_est_pas_un_objet_json_ne_rend_rien(contenu: str) -> None:
    assert ia.demander([{"role": "user", "content": "?"}], SCHEMA, ouvrir=_ouvrir_qui_rend(contenu, [])) is None


@pytest.mark.parametrize("panne", [urllib.error.URLError("eteinte"), TimeoutError("trop long"), ConnectionResetError("coupee"),
                                   ValueError("corps illisible")])
def test_toute_panne_ne_rend_rien_au_lieu_d_arreter_le_labo(panne: Exception) -> None:
    def ouvrir(_requete, timeout):
        raise panne
    assert ia.demander([{"role": "user", "content": "?"}], SCHEMA, ouvrir=ouvrir) is None


def test_une_adresse_hors_de_la_machine_n_est_jamais_appelee() -> None:
    appels: list = []
    assert ia.demander([{"role": "user", "content": "?"}], SCHEMA, adresse="https://api.exemple.com",
                       ouvrir=_ouvrir_qui_rend('{"duree": 1}', appels)) is None
    assert appels == []


# ------------------------------------------------------------------ la place (3/12/2026)
def test_l_ia_n_est_allumee_que_si_la_machine_a_de_la_place() -> None:
    """Le modele tient dans la carte graphique (5,6 Go mesures le 2/12/2026). Si la carte est deja occupee, Ollama le
    chargerait en memoire vive, celle dont les collecteurs ont besoin ; si la memoire vive manque (2,0 Go disponibles
    vers minuit le 3/12), on n'y ajoute rien. Quand la mesure est impossible : pas d'IA."""
    assert ia.place_suffisante(memoire_libre=lambda: 6.0, carte_libre=lambda: 12.0) == (True, "")
    assez, raison = ia.place_suffisante(memoire_libre=lambda: 2.0, carte_libre=lambda: 12.0)
    assert assez is False and "mémoire vive" in raison and "2,0" in raison
    assez, raison = ia.place_suffisante(memoire_libre=lambda: 6.0, carte_libre=lambda: 4.0)
    assert assez is False and "carte graphique" in raison and "4,0" in raison
    assez, raison = ia.place_suffisante(memoire_libre=lambda: 6.0, carte_libre=lambda: None)
    assert assez is False and "carte graphique" in raison
    assert ia.place_suffisante(memoire_libre=lambda: ia.MEMOIRE_MIN_GO, carte_libre=lambda: ia.CARTE_MIN_GO) == (True, "")


def _ouvrir_avec_compteurs(contenu: str, **compteurs) -> object:
    def ouvrir(_requete, timeout):
        return _Reponse(json.dumps({"model": ia.MODELE, "done": True,
                                    "message": {"role": "assistant", "content": contenu}, **compteurs}).encode("utf-8"))
    return ouvrir


def test_une_consigne_tronquee_ou_une_reponse_coupee_ne_sont_jamais_prises_pour_bonnes() -> None:
    """4/12/2026 : Ollama tronque EN SILENCE une consigne plus longue que son contexte, et coupe une réponse arrivée à la
    limite. Avant, rien ne le voyait. Le rapport dit ce qui s'est passé, et ces réponses-là sont refusées."""
    rapport: dict = {}
    assert ia.demander([{"role": "user", "content": "?"}], SCHEMA, contexte=8192, rapport=rapport,
                       ouvrir=_ouvrir_avec_compteurs('{"duree": 1}', prompt_eval_count=8190, eval_count=2,
                                                     done_reason="stop")) is None
    assert rapport["consigne_tronquee"] is True and rapport["jetons_consigne"] == 8190
    rapport = {}
    assert ia.demander([{"role": "user", "content": "?"}], SCHEMA, rapport=rapport,
                       ouvrir=_ouvrir_avec_compteurs('{"duree": 1}', prompt_eval_count=900, eval_count=7000,
                                                     done_reason="length")) is None
    assert rapport["reponse_coupee"] is True
    rapport = {}
    assert ia.demander([{"role": "user", "content": "?"}], SCHEMA, rapport=rapport,
                       ouvrir=_ouvrir_avec_compteurs('{"duree": 1}', prompt_eval_count=900, eval_count=40,
                                                     done_reason="stop")) == {"duree": 1}
    assert isinstance(rapport.pop("duree_s"), float), "9/12/2026 : chaque appel dit combien de temps il a pris"
    assert rapport == {"jetons_consigne": 900, "jetons_reponse": 40, "fin": "stop", "consigne_tronquee": False,
                       "reponse_coupee": False, "modele_demande": ia.MODELE,
                       "modele_recu": ia.MODELE, "contrat_valide": True}


def test_le_modele_fort_seulement_s_il_est_installe_et_que_la_carte_a_la_place() -> None:
    """4/12/2026 : Florent a choisi qwen3:14b (« L'IA doit être ultra intelligente ») ; qwen3:8b reste en secours."""
    assert ia.MODELE_FORT == "qwen3:14b" and ia.MODELE == "qwen3:8b"
    tous = {"qwen3:14b", "qwen3:8b"}
    assert ia.meilleur_modele(carte_libre=lambda: 14.7, installes=lambda: tous) == "qwen3:14b"
    assert ia.meilleur_modele(carte_libre=lambda: 9.0, installes=lambda: tous) == "qwen3:8b", "pas la place : le secours"
    assert ia.meilleur_modele(carte_libre=lambda: 14.7, installes=lambda: {"qwen3:8b"}) == "qwen3:8b", "pas installé"
    assert ia.meilleur_modele(carte_libre=lambda: None, installes=lambda: tous) == "qwen3:8b", "non mesurable : prudence"

def test_echec_du_lancement_ollama_est_un_mode_sans_ia(executable: Path) -> None:
    faux = _Faux()
    options = faux.options(executable)

    def echec_lancement(_executable: Path, _adresse: str) -> object:
        raise OSError("accès refusé au démarrage Ollama")

    options["lancer"] = echec_lancement
    with ia.serveur_a_la_demande(**options) as joignable:
        assert joignable is False
    assert faux.arretes == [], "aucun processus n'a été retourné, rien ne doit être arrêté par nom"


def test_un_appel_en_panne_dit_sa_duree_et_sa_panne() -> None:
    """9/12/2026 : un passage du banc a attendu l'IA plus de 30 min sans qu'aucune trace ne dise quel appel traînait ni
    pourquoi. Chaque appel, même en panne (délai dépassé), dit sa durée et sa panne."""
    def ouvrir(_requete, timeout):
        raise TimeoutError("délai")

    rapport: dict = {}
    assert ia.demander([{"role": "user", "content": "?"}], SCHEMA, ouvrir=ouvrir, rapport=rapport) is None
    assert isinstance(rapport["duree_s"], float) and rapport["panne"] == "TimeoutError" and rapport["contrat_valide"] is False


def test_la_reponse_est_bornee_par_ce_qui_reste_du_contexte() -> None:
    """9/12/2026 : sans plafond de sortie, une réflexion qui tourne en rond ne s'arrête qu'au délai (900 s par appel,
    un passage du banc a attendu plus de 30 min) — et la réponse, coupée, est de toute façon refusée. Le plafond est ce
    qui reste du contexte une fois la consigne posée (estimée large : 1 jeton pour 4 caractères au plus)."""
    vus: list = []
    consigne = "x" * 4000
    ia.demander([{"role": "user", "content": consigne}], SCHEMA, ouvrir=_ouvrir_qui_rend('{"duree": 1}', vus), contexte=8192)
    plafond = vus[0][1]["options"]["num_predict"]
    assert 0 < plafond <= 8192 - 4000 // 4 and plafond >= 256
