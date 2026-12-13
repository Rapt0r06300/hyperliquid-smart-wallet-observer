"""L'IA locale du labo (Ollama) : allumee seulement quand le labo en a besoin, jamais hors de la machine. PAPER.

POURQUOI. Florent, le 2/12/2026 : « on va mettre une IA ollama je pense pour l'auto amelioration », puis « Je veux que
ollama s'allume seulement quand on a besoin de lui donc labo et moteur ». Son PC porte d'abord les collecteurs, et sa
carte graphique sert aussi a autre chose : rien ne doit rester allume entre deux besoins.

CE QUE FAIT CE MODULE.
  * ``serveur_a_la_demande`` : l'interrupteur. Ollama eteint : le labo lance ``ollama serve`` (sans fenetre, ecoute sur
    la machine seulement), attend qu'il reponde, s'en sert, puis eteint CE qu'il a lance et rien d'autre. Deja allume
    par quelqu'un : il s'en sert et ne l'eteint pas. Absent ou muet : le labo continue sans IA.
  * ``demander`` : une question, une reponse en JSON au format impose. Le modele quitte la carte graphique des qu'il a
    repondu (``keep_alive: 0``). Toute panne rend ``None`` : jamais une exception qui arreterait la recherche.

CE QU'IL NE FAIT PAS. Il ne parle qu'a la machine elle-meme (127.0.0.1) : toute autre adresse est refusee avant tout
appel, et aucun proxy n'est utilise. Il n'envoie aucun ordre, ne lit aucune cle. Ce que l'IA repond n'est qu'une
PROPOSITION : c'est ``tools/labo_cerveau.py`` qui la verifie contre le domaine du moteur avant d'en faire un essai.

    python tools/labo_ia_locale.py --essai     (allume, pose une question, dit le temps mis, eteint)
"""
from __future__ import annotations

import argparse
import contextlib
import http.client
import json
import math
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

ADRESSE = "http://127.0.0.1:11434"
#: Mesure le 2/12/2026 sur cette machine : 5,2 Go sur disque, 5,6 Go de carte graphique, 90 a 145 fragments par seconde.
MODELE = "qwen3:8b"
EXECUTABLE = Path(os.environ.get("LOCALAPPDATA") or "") / "Programs" / "Ollama" / "ollama.exe"
_HOTES_LOCAUX = frozenset({"127.0.0.1", "localhost", "::1"})
#: La place qu'il faut pour allumer l'IA sans rien gener. Le modele occupe 5,6 Go de carte graphique ; si la carte n'a
#: pas cette place, Ollama le chargerait en memoire vive, celle des collecteurs. Vers minuit le 3/12/2026 la memoire
#: vive disponible est tombee a 2,0 Go : dans ce cas le labo compose son lot sans IA.
MEMOIRE_MIN_GO, CARTE_MIN_GO = 3.0, 6.5
#: 4/12/2026 — Florent : « L'IA doit être ultra intelligente », puis son choix : « qwen3:14b local ». Carte mesurée :
#: RTX 5080, 16 Go (14,7 Go libres). Le 14b pèse ≈ 9,3 Go, plus ≈ 2 Go de contexte (12 288 jetons) : il ne s'allume que
#: si la carte a 12 Go libres ET s'il est installé ; sinon le 8b, en secours. Aucun autre modèle sans son oui.
MODELE_FORT, CARTE_MIN_GO_FORT = "qwen3:14b", 12.0
#: 12/12/2026 — Florent : « Si c'est le cas, l'IA ne se mettra jamais en route. » Mesuré ce jour-là : la carte n'avait que
#: 2,4 Go libres toute la journée (6 refus sur 6 au banc ; 97 consultations le 4/12, 7 le 11/12). Carte pleine : l'IA
#: tourne sur le PROCESSEUR, sans toucher la carte, et seulement si la machine a la place : poids 5,2 Go + contexte de
#: 12 288 jetons ≈ 1,8 Go + calcul ≈ 0,4 Go = 7,4 Go de mémoire vive, plus la réserve des collecteurs (MEMOIRE_MIN_GO) ;
#: et 6 cœurs logiques libres, dont elle ne prend que 4 (priorité la plus basse, héritée du labo). Toujours le petit modèle.
MEMOIRE_MIN_GO_PROCESSEUR, COEURS_LIBRES_MIN, FILS_PROCESSEUR = 10.5, 6.0, 4


def contexte_pour(modele: str) -> int:
    """La taille de contexte (jetons) selon le modèle : la consigne (manuel compris) + la réflexion + la réponse doivent
    y tenir. 14b : 16 384 (≈ 2,6 Go de carte en plus) ; 8b : 12 288."""
    return 16384 if modele == MODELE_FORT else 12288


def installes(adresse: str = ADRESSE) -> set[str]:
    """Les modèles présents dans Ollama (``/api/tags``) ; vide si la liste ne se lit pas."""
    if not adresse_locale(adresse):
        return set()
    try:
        with _ouvreur_direct().open(adresse + "/api/tags", timeout=5) as reponse:
            return {str(m.get("name")) for m in json.loads(reponse.read().decode("utf-8")).get("models", [])}
    except (OSError, ValueError, http.client.HTTPException, AttributeError):
        return set()


def meilleur_modele(*, carte_libre: Callable[[], float | None] | None = None,
                    installes: Callable[[], set[str]] | None = None) -> str:
    """Le modèle fort s'il est installé et que la carte a la place ; sinon le modèle de secours (mesure impossible :
    prudence). À appeler serveur allumé (la liste des modèles se lit dans Ollama)."""
    carte = (carte_libre or _carte_libre_go)()
    presents = (installes or (lambda: globals()["installes"]()))()
    if _mesure_finie(carte) and carte >= CARTE_MIN_GO_FORT and MODELE_FORT in presents:
        return MODELE_FORT
    return MODELE


def adresse_locale(adresse: str) -> bool:
    """Vrai seulement pour la machine elle-meme, en HTTP simple et sans identifiant dans l'adresse."""
    try:
        morceaux = urllib.parse.urlsplit(str(adresse))
        hote, _port = morceaux.hostname, morceaux.port
    except ValueError:
        return False
    return morceaux.scheme == "http" and hote in _HOTES_LOCAUX and morceaux.username is None and morceaux.password is None


def _memoire_libre_go() -> float | None:
    try:
        import psutil

        return psutil.virtual_memory().available / 1e9
    except Exception:  # noqa: BLE001 - mesure impossible : l'appelant s'abstient
        return None


def _carte_libre_go() -> float | None:
    """La memoire libre de la carte graphique (``nvidia-smi``), en Go ; ``None`` si elle ne se mesure pas."""
    try:
        sortie = subprocess.run(["nvidia-smi", "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, timeout=20,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        totale, utilisee = (float(x) for x in sortie.strip().splitlines()[0].split(","))
        if not _mesure_finie(totale) or not _mesure_finie(utilisee) or utilisee > totale:
            return None
        return (totale - utilisee) / 1024.0
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def _mesure_finie(valeur: object) -> bool:
    try:
        return type(valeur) in (int, float) and valeur >= 0 and math.isfinite(valeur)
    except OverflowError:
        return False


def place_suffisante(*, memoire_libre: Callable[[], float | None] | None = None,
                     carte_libre: Callable[[], float | None] | None = None) -> tuple[bool, str]:
    """Y a-t-il la place d'allumer l'IA sans rien gener ? ``(oui, "")`` ou ``(non, la raison en clair)``. Une mesure
    impossible vaut un non : le labo se passe alors de l'IA pour ce lot."""
    def fr(valeur: float) -> str:
        return f"{valeur:.1f}".replace(".", ",")

    memoire = (memoire_libre or _memoire_libre_go)()
    if not _mesure_finie(memoire):
        return False, "mémoire vive : place non mesurable"
    if memoire < MEMOIRE_MIN_GO:
        return False, f"mémoire vive disponible {fr(memoire)} Go, il en faut {fr(MEMOIRE_MIN_GO)}"
    carte = (carte_libre or _carte_libre_go)()
    if not _mesure_finie(carte):
        return False, "carte graphique : place non mesurable"
    if carte < CARTE_MIN_GO:
        return False, f"carte graphique : {fr(carte)} Go libres, il en faut {fr(CARTE_MIN_GO)}"
    return True, ""


def _coeurs_libres() -> float | None:
    """Les cœurs logiques libres, mesurés sur 2 s ; ``None`` si la charge ne se mesure pas."""
    try:
        import psutil

        charge, coeurs = psutil.cpu_percent(interval=2.0), psutil.cpu_count() or 0
        return max(0.0, (100.0 - float(charge)) / 100.0 * coeurs) if coeurs else None
    except Exception:  # noqa: BLE001 - mesure impossible : l'appelant s'abstient
        return None


def ou_tourner(*, memoire_libre: Callable[[], float | None] | None = None,
               carte_libre: Callable[[], float | None] | None = None,
               coeurs_libres: Callable[[], float | None] | None = None) -> tuple[str | None, str]:
    """Où allumer l'IA sans rien gêner (12/12/2026) : ``("carte", "")`` ; ``("processeur", raison)`` quand la carte n'a
    pas la place mais que la mémoire vive et le processeur l'ont ; ``(None, la raison en clair)`` sinon. La réserve des
    collecteurs passe avant tout ; une mesure impossible vaut un non."""
    def fr(valeur: float) -> str:
        return f"{valeur:.1f}".replace(".", ",")

    memoire_libre = memoire_libre or _memoire_libre_go
    assez, raison = place_suffisante(memoire_libre=memoire_libre, carte_libre=carte_libre)
    if assez:
        return "carte", ""
    memoire = memoire_libre()
    if not _mesure_finie(memoire) or memoire < MEMOIRE_MIN_GO:
        return None, raison
    if memoire < MEMOIRE_MIN_GO_PROCESSEUR:
        return None, (f"{raison} ; processeur : mémoire vive disponible {fr(memoire)} Go, "
                      f"il en faut {fr(MEMOIRE_MIN_GO_PROCESSEUR)}")
    coeurs = (coeurs_libres or _coeurs_libres)()
    if not _mesure_finie(coeurs):
        return None, f"{raison} ; processeur : charge non mesurable"
    if coeurs < COEURS_LIBRES_MIN:
        return None, f"{raison} ; processeur : {fr(coeurs)} cœurs libres, il en faut {COEURS_LIBRES_MIN:g}"
    return "processeur", f"{raison} : elle tourne sur le processeur ({FILS_PROCESSEUR} fils, plus lente)"


def modele_pour(lieu: str | None) -> str:
    """Le modèle selon l'endroit : sur le processeur, toujours le petit (le fort y serait trop gros et trop lent)."""
    return MODELE if lieu == "processeur" else meilleur_modele()


def _ouvreur_direct() -> urllib.request.OpenerDirector:
    """Un ouvreur SANS proxy : une question posee a la machine ne doit jamais passer par un intermediaire."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _repond(adresse: str, *, delai_s: float = 2.0) -> bool:
    try:
        with _ouvreur_direct().open(adresse + "/api/version", timeout=delai_s) as reponse:
            return reponse.status == 200
    except (OSError, ValueError, http.client.HTTPException):
        return False


def _lancer(executable: Path, adresse: str, *, sans_carte: bool = False) -> subprocess.Popen[bytes]:
    """``ollama serve`` sans fenetre, a l'ecoute de la machine seulement, un seul modele et une seule question a la fois."""
    morceaux = urllib.parse.urlsplit(adresse)
    hote = f"[{morceaux.hostname}]" if ":" in str(morceaux.hostname) else str(morceaux.hostname)
    environnement = {**os.environ, "OLLAMA_HOST": f"{hote}:{morceaux.port or 11434}", "OLLAMA_KEEP_ALIVE": "0",
                     "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_NUM_PARALLEL": "1"}
    if sans_carte:          # 12/12/2026 : sur le processeur, la carte graphique reste invisible (aucune mémoire prise)
        environnement["CUDA_VISIBLE_DEVICES"] = "-1"
    drapeaux = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return subprocess.Popen([str(executable), "serve"], env=environnement, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=drapeaux)


def _lancer_sans_carte(executable: Path, adresse: str) -> subprocess.Popen[bytes]:
    return _lancer(executable, adresse, sans_carte=True)


def _garder_la_memoire(processus: Any, arreter: Callable[[Any], None], memoire_libre: Callable[[], float | None],
                       fin: threading.Event, pas_s: float, arrete: list[bool]) -> None:
    """Le garde du processeur (12/12/2026) : si la mémoire vive disponible passe sous la réserve des collecteurs (ou ne
    se mesure plus), il éteint le serveur que le labo a lancé ; la question en cours échoue, le lot se fait sans l'IA."""
    while not fin.wait(pas_s):
        memoire = memoire_libre()
        if _mesure_finie(memoire) and memoire >= MEMOIRE_MIN_GO:
            continue
        arrete.append(True)
        arreter(processus)
        return


def _arreter(processus: Any) -> None:
    """Eteint le serveur lance par le labo et ses enfants (le modele charge). Jamais un processus par son NOM : un
    Ollama ouvert par Florent, ou tout autre programme de la machine, n'est pas touche."""
    try:
        import psutil

        parent = psutil.Process(processus.pid)
        arbre = [*parent.children(recursive=True), parent]
        for membre in arbre:
            with contextlib.suppress(psutil.Error):
                membre.terminate()
        _partis, restants = psutil.wait_procs(arbre, timeout=10)
        for membre in restants:
            with contextlib.suppress(psutil.Error):
                membre.kill()
    except Exception:  # noqa: BLE001 - psutil absent ou processus deja parti : on retombe sur l'arret simple ci-dessous
        with contextlib.suppress(OSError):
            processus.terminate()
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        processus.wait(timeout=10)


@contextlib.contextmanager
def serveur_a_la_demande(*, adresse: str = ADRESSE, executable: Path | None = None,
                         repond: Callable[[str], bool] | None = None,
                         lancer: Callable[[Path, str], Any] | None = None,
                         arreter: Callable[[Any], None] | None = None,
                         dormir: Callable[[float], None] = time.sleep,
                         attente_max_s: float = 60.0, pas_s: float = 0.5, sur_processeur: bool = False,
                         memoire_libre: Callable[[], float | None] | None = None,
                         pas_garde_s: float = 1.0) -> Iterator[bool]:
    """L'interrupteur : rend ``True`` si l'IA est joignable. Eteint en sortant SEULEMENT ce qu'il a lui-meme allume.
    ``sur_processeur`` (12/12/2026) : le serveur lancé ne voit pas la carte, et un garde l'éteint si la mémoire vive des
    collecteurs est menacée."""
    repond, arreter = repond or _repond, arreter or _arreter
    lancer = lancer or (_lancer_sans_carte if sur_processeur else _lancer)
    executable = EXECUTABLE if executable is None else Path(executable)
    if not adresse_locale(adresse):
        yield False
        return
    if repond(adresse):                  # deja allumee par quelqu'un : le labo s'en sert et ne l'eteindra pas
        yield True
        return
    if not executable.is_file():
        yield False
        return
    try:
        processus = lancer(executable, adresse)
    except (OSError, subprocess.SubprocessError):
        # Un échec de démarrage d'Ollama est une absence d'IA, pas un échec du labo.
        yield False
        return
    fin_du_garde, arrete_par_le_garde = threading.Event(), []
    garde = None
    if sur_processeur:
        garde = threading.Thread(target=_garder_la_memoire, name="garde-memoire-ia", daemon=True,
                                 args=(processus, arreter, memoire_libre or _memoire_libre_go, fin_du_garde, pas_garde_s,
                                       arrete_par_le_garde))
        garde.start()
    try:
        pret, attendu = False, 0.0
        while attendu < attente_max_s:
            if repond(adresse):
                pret = True
                break
            dormir(pas_s)
            attendu += pas_s
        yield pret
    finally:
        fin_du_garde.set()
        if garde is not None:
            garde.join(timeout=60.0)
        if not arrete_par_le_garde:
            arreter(processus)


def _modele_normalise(modele: str) -> str:
    return modele if ":" in modele.rsplit("/", 1)[-1] else modele + ":latest"


def _objet_sans_doublons(paires: list[tuple[str, Any]]) -> dict[str, Any]:
    objet: dict[str, Any] = {}
    for cle, valeur in paires:
        if cle in objet:
            raise ValueError(f"CLE_DUPLIQUEE:{cle}")
        objet[cle] = valeur
    return objet


def _scalaire_fini(valeur: str) -> float:
    nombre = float(valeur)
    if not math.isfinite(nombre):
        raise ValueError("JSON_NON_FINI")
    return nombre


def _lire_json_strict(contenu: str) -> Any:
    return json.loads(contenu, object_pairs_hook=_objet_sans_doublons,
                      parse_float=_scalaire_fini, parse_constant=_scalaire_fini)


def demander(messages: Sequence[Mapping[str, str]], schema: Mapping[str, Any], *, modele: str = MODELE,
             adresse: str = ADRESSE, ouvrir: Callable[..., Any] | None = None, delai_s: float = 300.0,
             temperature: float = 0.4, graine: int | None = None, contexte: int = 8192,
             garder_s: int = 0, reflexion: bool = False, rapport: dict[str, Any] | None = None,
             sur_processeur: bool = False) -> dict[str, Any] | None:
    """Une question, une reponse : l'objet JSON rendu par le modele au format ``schema``, ou ``None`` a la moindre
    panne (adresse hors de la machine, reseau, delai, reponse qui n'est pas un objet JSON). ``reflexion`` : le modele
    raisonne avant de repondre (mesure le 2/12/2026 : 17 bonnes reponses sur 18 au lieu de 14, pour 7 s au lieu de 1).

    4/12/2026 (Florent : « tu dois mieux la configurer ») : Ollama TRONQUE EN SILENCE une consigne plus longue que son
    contexte (le debut, donc la grammaire, disparait) et COUPE une reponse arrivee a sa limite. ``rapport`` recoit les
    jetons de la consigne et de la reponse et la raison de fin ; une consigne tronquee ou une reponse coupee est refusee
    (``None``) : un choix fait sans la moitie de la consigne n'est pas un choix."""
    if rapport is not None:
        rapport["contrat_valide"] = False
    if not adresse_locale(adresse):
        return None
    if not _mesure_finie(temperature) or type(contexte) is not int or contexte < 128:
        return None
    # 9/12/2026 : sortie plafonnée à ce qui reste du contexte (consigne estimée large, 1 jeton pour 4 caractères au
    # plus) : une réflexion qui tourne en rond s'arrête là au lieu d'attendre le délai ; coupée, elle est refusée.
    caracteres = sum(len(str(m.get("content", ""))) for m in messages)
    options: dict[str, Any] = {"temperature": float(temperature), "num_ctx": contexte,
                               "num_predict": max(256, contexte - caracteres // 4)}
    if graine is not None:
        options["seed"] = int(graine)
    if sur_processeur:      # 12/12/2026 : aucune couche sur la carte graphique, et FILS_PROCESSEUR fils au plus
        options.update(num_gpu=0, num_thread=FILS_PROCESSEUR)
    corps = {"model": modele, "messages": [dict(m) for m in messages], "stream": False, "think": bool(reflexion),
             "format": dict(schema), "keep_alive": int(garder_s), "options": options}
    requete = urllib.request.Request(adresse + "/api/chat", data=json.dumps(corps).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    debut = time.monotonic()      # 9/12/2026 : chaque appel dit sa durée, pannes comprises
    try:
        with (ouvrir or _ouvreur_direct().open)(requete, timeout=delai_s) as reponse:
            brut = _lire_json_strict(reponse.read().decode("utf-8"))
        if not isinstance(brut, dict):
            raise ValueError("REPONSE_OLLAMA_INVALIDE")
        consigne, produits = brut.get("prompt_eval_count"), brut.get("eval_count")
        recu, fin = brut.get("model"), brut.get("done_reason")
        compteurs_valides = type(consigne) is int and consigne > 0 and type(produits) is int and produits > 0
        modele_ok = isinstance(recu, str) and _modele_normalise(recu) == _modele_normalise(modele)
        tronquee = compteurs_valides and consigne >= contexte - 64
        coupee = fin == "length" or (compteurs_valides and consigne + produits >= contexte)
        contrat_valide = (
            brut.get("done") is True and not brut.get("error") and fin == "stop"
            and modele_ok and compteurs_valides and not tronquee and not coupee
        )
        if rapport is not None:
            rapport.update(duree_s=round(time.monotonic() - debut, 1), jetons_consigne=consigne, jetons_reponse=produits, fin=fin,
                           consigne_tronquee=tronquee, reponse_coupee=coupee, modele_demande=modele,
                           modele_recu=recu if isinstance(recu, str) else None, contrat_valide=False)
        if not contrat_valide:
            return None
        message = brut.get("message")
        if not isinstance(message, dict) or message.get("role") != "assistant" or message.get("tool_calls"):
            return None
        objet = _lire_json_strict(message.get("content"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, http.client.HTTPException) as panne:
        if rapport is not None:
            rapport.setdefault("duree_s", round(time.monotonic() - debut, 1))
            rapport["panne"] = type(panne).__name__
        return None
    if isinstance(objet, dict):
        if rapport is not None:
            rapport["contrat_valide"] = True
        return objet
    return None


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="L'IA locale du labo : allumee a la demande, sur la machine seulement.")
    ap.add_argument("--essai", action="store_true", help="allume, pose une question, dit le temps mis, eteint")
    a = ap.parse_args(argv)
    if not a.essai:
        ap.print_help()
        return 0
    debut = time.time()
    etait_allumee = _repond(ADRESSE)
    print(f"Ollama était {'déjà allumé (je ne l éteindrai pas)' if etait_allumee else 'éteint : je l allume'}.", flush=True)
    with serveur_a_la_demande() as joignable:
        if not joignable:
            print("IA injoignable (Ollama absent ou muet) : le labo continuerait sans elle.")
            return 3
        print(f"Allumé et prêt en {time.time() - debut:.1f} s. Je pose une question...", flush=True)
        question = time.time()
        reponse = demander(
            [{"role": "user", "content": "Gain par jour selon la durée de détention : 30 s -> -3,1 $ ; 300 s -> -1,9 $ ; "
                                         "3600 s -> -0,4 $. Quelle durée perd le moins ?"}],
            {"type": "object", "properties": {"duree_s": {"type": "integer", "enum": [30, 300, 3600]}}, "required": ["duree_s"]},
            graine=1)
        print(f"Réponse en {time.time() - question:.1f} s : {reponse}", flush=True)
    time.sleep(1.0)
    print(f"Après usage, Ollama est {'toujours allumé (il l était avant moi)' if _repond(ADRESSE) else 'éteint'}.")
    return 0 if reponse else 3


if __name__ == "__main__":
    raise SystemExit(main())
