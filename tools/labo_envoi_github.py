r"""ENVOI VERS GITHUB PAR LE LABO (15/12/2026) : le labo met lui-même en ligne ses DONNÉES BRUTES (coffre, ticks).

    tools\python\python.exe tools\labo_envoi_github.py            (un envoi complet : coffre puis ticks)

Florent, 15/12/2026 : « Il faut que GitHub soit rempli de toutes les informations nécessaires au laboratoire. Et c'est le
laboratoire qui doit s'occuper de faire ça. » ; « Les mesures et les gains doivent rester sur le pc pour amélioration du
labo » : seules les données brutes partent (``donnees_vers_releases.DONNEES_BRUTES``), en COPIE ; rien n'est retiré du
disque ici, et une mesure, un essai, un gain ou un bilan du labo n'est jamais envoyé.

Le pilote demande l'envoi (``envoyer_si_du``) au plus toutes les ``AGE_MIN_H`` heures, détaché, en priorité basse et sans
fenêtre ; jamais pendant une poussée GitHub ; jamais si un envoi tourne déjà (lancé par le labo ou à la main). L'envoi
lui-même est ``donnees_vers_releases`` : jamais d'écrasement, chaque pièce vérifiée par son empreinte sur GitHub.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

VERROU = Path("runtime") / "donnees_en_ligne" / "ENVOI_EN_COURS.json"
LANCEMENT = Path("runtime") / "labo_autonome" / "ENVOI_GITHUB_LANCE.json"
JOURNAL = Path("runtime") / "logs" / "labo-envoi-github.log"
AGE_MIN_H = 6.0
#: un envoi complet du coffre a pris ~7 h le 15/12 : au-delà de 24 h, le verrou d'un PID vivant mais étranger est périmé
VERROU_PERIME_S = 24 * 3600.0
PAUSE_S = 12.0
CODE_DEJA_EN_COURS = 4
#: les scripts dont un Python en cours veut dire « un envoi tourne déjà »
ENVOIS = ("donnees_vers_releases.py", "labo_envoi_github.py")


def _python_execute(p: Mapping[str, Any], script: str) -> bool:
    """Un vrai Python qui EXÉCUTE ce script (pas un terminal qui ne fait que citer son nom)."""
    if not str(p.get("nom") or "").lower().startswith("python"):
        return False
    arguments = p.get("arguments") or str(p.get("commande") or "").split()
    return any(str(a).replace("\\", "/").rsplit("/", 1)[-1].strip('"') == script for a in arguments)


def verrou_tenu(root: Path) -> bool:
    """17/12/2026 15:04 : un envoi lancé autrement que par son script (dot : un Python encodé, sans
    « donnees_vers_releases.py » dans sa ligne de commande) ne se voit qu'à son verrou. Vrai exactement quand
    ``verrou_pid.prendre`` refuserait de le prendre (même règle, même délai), sans jamais l'écrire."""
    from hl_observer.ops import verrou_pid

    try:
        brut = json.loads((Path(root) / VERROU).read_text(encoding="utf-8"))
        pid, depuis = int(brut.get("pid") or 0), float(brut.get("ts") or 0.0)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    if not pid or not verrou_pid.pid_vivant(pid):
        return False
    age = time.time() - depuis if depuis > 0.0 else None
    return age is None or age < VERROU_PERIME_S or verrou_pid.meme_processus(pid, depuis) is True


def envoi_en_cours(processus: Iterable[Mapping[str, Any]], root: Path | None = None) -> bool:
    """Un Python exécute l'un des ``ENVOIS`` ; avec ``root``, ou un processus vivant tient le verrou d'envoi."""
    return (any(_python_execute(p, script) for p in processus for script in ENVOIS)
            or (root is not None and verrou_tenu(root)))


def lecture_ou_certification_en_cours(processus: Iterable[Mapping[str, Any]]) -> bool:
    """Évite de copier ou retirer des données pendant leur lecture, leur téléchargement ou leur certification."""
    import psutil
    from coffre_a_jour_automatique import certificateur_en_cours, gardien_en_cours
    from cryptohftdata_au_besoin import telechargement_en_cours

    # L'appelant (pilote, certificateur ou ce lanceur) peut apparaître dans l'inventaire. Ignorer
    # uniquement le processus courant et ses ancêtres évite les faux blocages ; les autres tâches
    # simultanées restent visibles.
    ignores = {os.getpid()}
    with contextlib.suppress(Exception):
        ignores.update(p.pid for p in psutil.Process().parents())
    vus = [p for p in processus if p.get("pid") not in ignores]
    commandes = [(str(p.get("nom") or ""), str(p.get("commande") or " ".join(p.get("arguments") or [])))
                 for p in vus]
    return (certificateur_en_cours(commandes) or gardien_en_cours(commandes)
            or telechargement_en_cours(commandes))


def _processus_de_la_machine() -> list[dict[str, Any]]:
    from labo_autonome_machine import _processus

    return _processus()


def _poussee_en_cours() -> bool:
    from labo_autonome_machine import _processus, classer_les_processus

    return bool(classer_les_processus(_processus(), les_miens=set())["poussee_en_cours"])


def envoyer_si_du(root: Path, *, popen: Any = None, maintenant: float | None = None,
                  processus: Callable[[], Iterable[Mapping[str, Any]]] | None = None,
                  poussee: Callable[[], bool] | None = None) -> bool:
    """Lance l'envoi (détaché, priorité basse, sans fenêtre) s'il est dû. Vrai s'il vient de partir. Le témoin est écrit
    APRÈS un lancement réussi : un lancement raté ne bloque pas 6 heures."""
    root = Path(root)
    t = time.time() if maintenant is None else maintenant
    try:
        dernier = float(json.loads((root / LANCEMENT).read_text(encoding="utf-8"))["ts"])
    except (OSError, ValueError, KeyError, TypeError):
        dernier = None
    if dernier is not None and t - dernier < AGE_MIN_H * 3600:
        return False
    if (poussee or _poussee_en_cours)():
        return False
    vus = list((processus or _processus_de_la_machine)())
    if envoi_en_cours(vus, root) or lecture_ou_certification_en_cours(vus):
        return False
    _lancer(root, popen, t)
    return True


def _lancer(root: Path, popen: Any, t: float, familles: Iterable[str] | None = None) -> None:
    import subprocess

    (root / JOURNAL).parent.mkdir(parents=True, exist_ok=True)
    drapeaux = 0
    for nom in ("BELOW_NORMAL_PRIORITY_CLASS", "CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
        drapeaux |= int(getattr(subprocess, nom, 0))
    with (root / JOURNAL).open("ab") as sortie:
        (popen or subprocess.Popen)([sys.executable, "-X", "utf8", "-I", str(RACINE / "tools" / "labo_envoi_github.py"),
                                     "--racine", str(root),
                                     *(["--familles", ",".join(familles)] if familles else [])],
                                    stdout=sortie, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, creationflags=drapeaux, cwd=str(root))
    (root / LANCEMENT).parent.mkdir(parents=True, exist_ok=True)
    (root / LANCEMENT).write_text(json.dumps({"ts": t}), encoding="utf-8")


def envoyer_apres_le_certificateur(root: Path, *, popen: Any = None,
                                   processus: Callable[[], Iterable[Mapping[str, Any]]] | None = None,
                                   poussee: Callable[[], bool] | None = None,
                                   familles: Iterable[str] | None = None) -> str:
    """15/12/2026, Florent : « il faut le remplir de données via le certificateur ». Après un passage RÉUSSI, l'envoi part
    tout de suite (pas d'attente de 6 h : il y a du neuf), détaché, sans bloquer la fenêtre du Certificateur. Rend la
    phrase à écrire au journal du passage. Seulement pour le vrai dépôt : un passage sur un dossier de test n'envoie rien."""
    root = Path(root)
    if root.resolve() != Path(RACINE).resolve():
        return ""
    if (poussee or _poussee_en_cours)():
        return ("Envoi vers GitHub pas maintenant : une poussée GitHub est en cours. Le labo l'enverra à son prochain "
                "passage (au plus 6 h).")
    vus = list((processus or _processus_de_la_machine)())
    if envoi_en_cours(vus, root):
        return ("Un envoi vers GitHub tourne déjà : les fragments de ce passage partiront au suivant (au plus 6 h).")
    if lecture_ou_certification_en_cours(vus):
        return ("Un lecteur, un téléchargement ou un autre passage du Certificateur est actif : l'envoi est reporté "
                "pour préserver les données locales.")
    _lancer(root, popen, time.time(), familles)
    return ("Envoi vers GitHub lancé en arrière-plan : les fragments scellés partent en COPIE, chacun vérifié par son "
            "empreinte ; journal : runtime\\logs\\labo-envoi-github.log.")


RETRAIT_AUTORISE = Path("runtime") / "donnees_en_ligne" / "RETRAIT_AUTORISE.json"
#: 20/12/2026 : familles envoyées au dépôt privé mais JAMAIS retirées du disque par le labo, même autorisées par écrit
ENVOI_SEUL = ("dossiers",)
#: l'ordre de l'envoi ; ``--familles`` en choisit une partie, toujours dans cet ordre (20/12/2026)
FAMILLES = ("coffre", "tiers", "ticks", "dossiers")
#: familles dont la vérification et le retrait attendent la fin de TOUS les envois (20/12/2026 06:25)
RETRAIT_A_LA_FIN = ("coffre",)


def _familles(texte: str) -> tuple[str, ...]:
    voulues = {x.strip() for x in texte.split(",") if x.strip()}
    inconnues = voulues - set(FAMILLES)
    if inconnues or not voulues:
        raise argparse.ArgumentTypeError(f"familles connues : {', '.join(FAMILLES)} (reçu : {texte!r})")
    return tuple(f for f in FAMILLES if f in voulues)


def retrait_refuse(root: Path, source: str) -> str | None:
    """Pourquoi ``source`` (coffre, ticks) ne quitte PAS le disque après l'envoi ; None si le retrait est autorisé.

    But final de Florent (15/12/2026) : le Certificateur retire du disque ce qui est en ligne à l'identique. Le retrait
    reste verrouillé tant qu'une autorisation écrite ne dit pas ``"<source>": true`` : elle n'est écrite qu'après
    l'audit de TOUS les lecteurs de la source (un lecteur qui liste un dossier ne verrait pas un fichier parti)."""
    try:
        autorisation = json.loads((Path(root) / RETRAIT_AUTORISE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "verrouillé tant que l'audit des lecteurs n'a pas été fait (aucune autorisation écrite)"
    except (OSError, ValueError):
        return f"autorisation illisible ({RETRAIT_AUTORISE.as_posix()})"
    if not isinstance(autorisation, dict) or autorisation.get(source) is not True:
        return f"pas autorisé pour « {source} » ({RETRAIT_AUTORISE.as_posix()})"
    return None


def ceder_le_disque(pid: int | None = None) -> None:
    """19/12/2026 : l'envoi fait partie du labo, il cède le disque aux collecteurs comme lui (priorité disque très
    basse). Mesure : pendant le retrait des copies déjà en ligne, l'envoi en priorité normale faisait 5 466 opérations
    disque/s et le calcul du labo lisait 40 Mo/s ; envoi en très basse : 1 930 opérations/s, calcul à 58 Mo/s."""
    try:
        import psutil

        processus = psutil.Process(pid)
        with contextlib.suppress(psutil.Error, OSError, ValueError, AttributeError):
            processus.ionice(psutil.IOPRIO_VERYLOW)
        # 20/12/2026 04:17 : les collecteurs tournent en priorité processeur BASSE ; l'envoi (sous-normale) passait
        # avant eux sur un processeur saturé. Il cède aussi le processeur ; ses « gh » enfants en héritent.
        with contextlib.suppress(psutil.Error, OSError, ValueError, AttributeError):
            processus.nice(psutil.IDLE_PRIORITY_CLASS)
    except ImportError:
        return


def _retirer_si_autorise(root: Path, seulement: str, code_envoi: int) -> list[int]:
    """Après l'envoi de ``seulement`` : vérification d'un échantillon puis retrait de ce qui est en ligne à l'identique,
    seulement si c'est autorisé par écrit, si l'envoi a fini sans erreur et si rien ne lit, ne télécharge ni ne certifie.
    Rend les codes des étapes lancées (vide si rien n'est lancé)."""
    if seulement in ENVOI_SEUL:
        print(f"Retrait du disque ({seulement}) : jamais par le labo (envoi seulement, lecteurs pas audités).", flush=True)
        return []
    refus = retrait_refuse(root, seulement) if code_envoi == 0 else "l'envoi n'a pas fini sans erreur"
    if refus:
        print(f"Retrait du disque ({seulement}) : rien ne part, {refus}.", flush=True)
        return []
    print(f"=== {time.strftime('%H:%M:%S')} vérification : 1 % des pièces ({seulement}) retéléchargées et "
          "relues ===", flush=True)
    code = _envoyer(["--verifier-echantillon", "--seulement", seulement, "--racine", str(root)])
    if code != 0:
        print(f"Retrait du disque ({seulement}) : rien ne part, l'échantillon a un écart.", flush=True)
        return [code]
    print(f"=== {time.strftime('%H:%M:%S')} retrait du disque de ce qui est en ligne à l'identique "
          f"({seulement}) ; preuve écrite avant chaque retrait ===", flush=True)
    if lecture_ou_certification_en_cours(_processus_de_la_machine()):
        print(f"Retrait du disque ({seulement}) : reporté, un lecteur, un téléchargement ou une certification "
              "a commencé depuis l'envoi. Les fichiers restent intacts.", flush=True)
        return []
    return [_envoyer(["--retirer", "--faire", "--seulement", seulement, "--racine", str(root)])]


def _envoyer(argv: list[str]) -> int:
    import donnees_vers_releases

    return int(donnees_vers_releases.main(argv))


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--pause", type=float, default=PAUSE_S)
    p.add_argument("--familles", type=_familles, default=FAMILLES,
                   help="familles à traiter, séparées par des virgules (toujours dans l'ordre coffre, tiers, ticks, dossiers)")
    a = p.parse_args(argv)
    root = Path(a.racine)
    ceder_le_disque()
    from hl_observer.ops import verrou_pid

    obtenu, explication = verrou_pid.prendre(root / VERROU, perime_s=VERROU_PERIME_S, quoi="un envoi vers GitHub")
    if not obtenu:
        print(f"[{time.strftime('%H:%M:%S')}] Envoi vers GitHub NON lancé : {explication}.", flush=True)
        return CODE_DEJA_EN_COURS
    if explication:
        print(f"[{time.strftime('%H:%M:%S')}] {explication}", flush=True)
    codes = []
    try:
        # 16/12/2026, Florent : « toutes les données de mon ordinateur et tous les téléchargements iront là-bas » :
        # « tiers » = les téléchargements, vers le dépôt PRIVÉ (licences) ; leur retrait suit la même autorisation écrite.
        # 17:26 : tiers AVANT ticks (ticks déjà tous en ligne ; leur relecture complète retardait les tiers de ≈ 4 h).
        # 19/12/2026 23:40 (Florent : « Toutes nos données toutes les familles faut tout envoyer sur github privé »,
        # « Et rapidement ») : TOUTES les familles partent d'abord ; le retrait du disque vient ensuite. L'envoi de 15:01
        # retirait encore les tiers à 23:36 et nos ticks, derrière, n'étaient plus partis depuis le 18/12 13:26.
        # PÉRIMÉ le 20/12/2026 05:00 : « toutes les familles d'abord, le retrait ensuite ». 04:52 : 93 Go libres, ≈ 10 Go
        # perdus par heure ; Florent : « On doit libérer le disque c'est pour ça que je te demande d'envoyer toutes nos
        # datas ». Avec « dossiers » (~500 Go, envoi seul) en dernier, le retrait des tiers (219 Go, autorisé) attendait
        # des heures. Désormais chaque famille est envoyée, puis retirée si elle est autorisée (mêmes gardes), AVANT
        # l'envoi de la suivante.
        # 20/12/2026 06:25, Florent : « d'abord envoi tout sur github ». Le retrait du coffre (échantillon de 824 pièces
        # retéléchargées, ≈ 55 min, petit gain de place) passe APRÈS tous les envois ; tiers et ticks (gros gain) restent
        # retirés juste après leur envoi.
        apres: list[tuple[str, int]] = []
        for seulement in a.familles:
            print(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} envoi des données brutes : {seulement} ===", flush=True)
            code = _envoyer(["--faire", "--seulement", seulement, "--pause", str(a.pause), "--racine", str(root)])
            codes.append(code)
            if seulement in RETRAIT_A_LA_FIN:
                apres.append((seulement, code))
            else:
                codes.extend(_retirer_si_autorise(root, seulement, code))
        for seulement, code in apres:
            codes.extend(_retirer_si_autorise(root, seulement, code))
    finally:
        verrou_pid.rendre(root / VERROU)
    print(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} envoi fini : codes {codes} ===", flush=True)
    return max(codes) if codes else 0


if __name__ == "__main__":
    sys.exit(main())
