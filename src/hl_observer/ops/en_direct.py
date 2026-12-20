"""EN DIRECT (15/12/2026) : ce que le labo calcule en ce moment, pour le voir sans attendre la fin d'une étape.

Florent : « on ne voit pas ce qui se passe en temps réel ». Le calcul (phase 1 du labo) écrit ici où il en est : tranche,
fichiers téléchargés sur le total, débit, durée d'une tranche, fin estimée. La fenêtre du pilote le relit et l'affiche.
Un état de plus de ``PERIME_S`` secondes n'est plus affiché (calcul arrêté). Écriture atomique ; rien n'est jamais bloqué
par cet affichage. Lecture seule de tout le reste, aucun ordre.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

FICHIER = Path("runtime") / "labo_autonome" / "EN_DIRECT.json"
PERIME_S = 600.0
INTERVALLE_PRESENCE_S = 2.0
PRESENCE_PERIMEE_S = 10.0
#: la durée d'une tranche est la moyenne des dernières, pour que la fin estimée suive un changement de vitesse
DERNIERES = 5


def ecrire(racine: str | Path, etat: dict[str, Any]) -> None:
    chemin = Path(racine) / FICHIER
    try:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        tmp = chemin.with_name(f"{chemin.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(etat, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, chemin)
    except OSError:
        pass                                    # l'affichage ne doit jamais arrêter un calcul


def lire(racine: str | Path) -> dict[str, Any] | None:
    try:
        etat = json.loads((Path(racine) / FICHIER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return etat if isinstance(etat, dict) else None


def _heure(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))


def moment_de_fin(t: float, *, maintenant: float) -> str:
    """« vers 19:31 » si c'est aujourd'hui, sinon « le 19/12 vers 19:31 » (16/12/2026 : sans le jour, on lisait
    une heure d'aujourd'hui pour une fin trois jours plus tard)."""
    if time.localtime(t)[:3] == time.localtime(maintenant)[:3]:
        return f"vers {_heure(t)}"
    return f"le {time.strftime('%d/%m', time.localtime(t))} vers {_heure(t)}"


def _duree(s: float) -> str:
    if s < 90:
        return f"{s:.0f} s"
    if s < 5_400:
        return f"{s / 60:.0f} min"
    return f"{s / 3_600:.1f} h".replace(".", ",")


def ligne(etat: dict[str, Any] | None, *, maintenant: float) -> str | None:
    """Une ligne en clair pour la fenêtre du pilote, ou None (rien d'actuel)."""
    if not etat:
        return None
    if etat.get("erreur_activite"):
        return f"Échec de l’activité · {etat['erreur_activite']}"
    presence = etat.get("presence") if etat.get("activite") else etat.get("maj")
    if etat.get("activite") and maintenant - float(presence or 0.0) > PRESENCE_PERIMEE_S:
        return f"Suivi périmé · dernière présence {_duree(max(0.0, maintenant - float(presence or 0.0)))} auparavant"
    if maintenant - float(presence or 0.0) > PERIME_S:
        return None
    morceaux = [f"{etat.get('quoi') or 'Calcul'} : tranche {etat.get('tranche')}/{etat.get('tranches')}"]
    if etat.get("activite"):
        morceaux.append(str(etat["activite"]))
        age = max(0.0, maintenant - float(etat.get("maj") or maintenant))
        if age >= 10:
            morceaux.append(f"présence du processus, dernier progrès il y a {_duree(age)}")
        traitement = etat.get("traitement") or {}
        if traitement.get("total"):
            fait, total = int(traitement.get("fait") or 0), int(traitement["total"])
            morceaux.append(f"{fait}/{total} {traitement.get('unite')} ({100 * fait // max(1, total)} %)")
            duree = float(traitement.get("duree_s") or 0)
            if 2 <= fait < total and duree > 0:
                # Estimation descriptive à débit constant depuis le dernier progrès observé.
                reste = (total - fait) * duree / fait - max(0.0, maintenant - float(etat.get("maj") or maintenant))
                morceaux.append(f"étape ~{_duree(reste)} restantes" if reste > 0 else "ETA étape à recalculer")
    f = etat.get("fichiers") or {}
    if f.get("total"):
        pourcent = 100 * int(f.get("fait") or 0) // max(1, int(f["total"]))
        morceaux.append(f"{f.get('etape')} {f.get('fait')}/{f.get('total')} fichiers ({pourcent} %)")
        if f.get("debit_s") and int(f.get("fait") or 0) < int(f["total"]):
            morceaux.append(f"{f['debit_s']:.0f} fichiers/s".replace(".", ","))
    if etat.get("duree_tranche_s"):
        morceaux.append(f"~{_duree(float(etat['duree_tranche_s']))} par tranche")
    if etat.get("fin_estimee"):
        if (float(etat["fin_estimee"]) <= maintenant or
                (etat.get("debut_tranche") and etat.get("duree_tranche_s") and
                 maintenant - float(etat["debut_tranche"]) >= float(etat["duree_tranche_s"])) or
                (etat.get("activite") and maintenant - float(etat.get("maj") or maintenant) >= 60)):
            morceaux.append("ETA à recalculer")
        else:
            morceaux.append(f"fin estimée {moment_de_fin(float(etat['fin_estimee']), maintenant=maintenant)}")
    return " · ".join(morceaux)


class Suivi:
    """Tenu par le calcul : ``tranche()`` au début de chaque tranche, ``fichiers()`` pendant les téléchargements."""

    def __init__(self, racine: str | Path, *, quoi: str, total: int, horloge: Callable[[], float] = time.time) -> None:
        self.racine, self.horloge = Path(racine), horloge
        self.durees: list[float] = []
        self._debut: float | None = None
        self._verrou = threading.RLock()
        self.etat: dict[str, Any] = {"quoi": quoi, "tranches": int(total), "pid": os.getpid()}

    def _ecrire(self) -> None:
        self.etat["maj"] = self.horloge()
        ecrire(self.racine, self.etat)

    def appeler(self, activite: str, fonction: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Exécute une opération synchrone avec suivi de présence."""
        with self.surveiller(activite):
            return fonction(*args, **kwargs)

    @contextmanager
    def surveiller(self, activite: str):
        """Publie la présence pendant une opération longue, sans inventer de progrès."""
        arret = threading.Event()
        with self._verrou:
            if self.etat.get("activite"):
                raise RuntimeError("surveillance déjà active")
            self.etat.pop("erreur_activite", None)
            self.etat.pop("traitement", None)
            self.etat.update(activite=activite, presence=self.horloge())
            self._ecrire()

        def presence() -> None:
            while not arret.wait(INTERVALLE_PRESENCE_S):
                with self._verrou:
                    self.etat["presence"] = self.horloge()
                    ecrire(self.racine, self.etat)

        fil = threading.Thread(target=presence, name="suivi-labo", daemon=True)
        fil.start()
        try:
            yield
        except BaseException as exc:
            with self._verrou:
                self.etat["erreur_activite"] = type(exc).__name__
            raise
        finally:
            arret.set()
            fil.join()
            with self._verrou:
                self.etat.pop("activite", None)
                self.etat.pop("presence", None)
                if self.etat.get("erreur_activite"):
                    ecrire(self.racine, self.etat)
                else:
                    self._ecrire()

    def tranche(self, rang: int, nom: str) -> None:
        with self._verrou:
            self._tranche(rang, nom)

    def _tranche(self, rang: int, nom: str) -> None:
        maintenant = self.horloge()
        if self._debut is not None:
            self.durees.append(maintenant - self._debut)
        self._debut = maintenant
        recentes = self.durees[-DERNIERES:]
        duree = sum(recentes) / len(recentes) if recentes else None
        restantes = int(self.etat["tranches"]) - int(rang) + 1
        self.etat.update({"tranche": int(rang), "nom": nom, "debut_tranche": maintenant, "fichiers": {}, "traitement": {},
                          "duree_tranche_s": round(duree) if duree else None,
                          "fin_estimee": maintenant + duree * restantes if duree else None})
        self._ecrire()

    def fichiers(self, avancement: dict[str, Any]) -> None:
        with self._verrou:
            cle = "traitement" if avancement.get("unite") else "fichiers"
            self.etat[cle] = dict(avancement)
            self._ecrire()

    def fin(self, texte: str) -> None:
        with self._verrou:
            self.etat.update({"fichiers": {}, "fini": texte, "fin_estimee": None})
            self._ecrire()


__all__ = ["FICHIER", "PERIME_S", "Suivi", "ecrire", "ligne", "lire"]
