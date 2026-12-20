"""« Meilleure strategie : X dollars », en direct pendant que le moteur du labo cherche. PAPER, lecture seule.

POURQUOI. Florent, le 2/12/2026 : « j'aimerais voir pendant les tests un truc genre meilleur strategie : x dollars ».
Le moteur n'affichait que « Essai 149355 · sequence 124 · 20 parametres » : rien sur ce que l'essai a rapporte.

CE QUI EST AFFICHE. Le montant que le moteur a lui-meme enregistre pour chaque essai : les dollars par jour actif sur
les jours d'apprentissage, avec le capital PAPER de 100 USD (``daily_mean_usd_per_active_day`` de ``TRIALS.jsonl``).
Une strategie de moins de 10 trades ne compte pas : ne rien faire rapporte 0 et « gagnerait » toujours contre des
strategies qui perdent.

CE QUE CA NE DIT PAS. C'est le meilleur resultat sur les jours d'APPRENTISSAGE, choisi parmi tous les essais : le
meilleur de cent essais sans effet parait toujours bon. Une perte est dite comme une perte ; un gain est dit « pas
encore une preuve ». Rien n'est gele ni promu ici.

CROISSANCE COMPOSEE (20/12/2026, Florent : « une genre de technique de croissance exponentielle avec le pnl, petit a
petit vers le max »). Les dollars quotidiens du meilleur essai sont aussi rejoues gains reinvestis, mise montee par
paliers vers le max (``hl_observer.research.croissance_composee``), a cote de la mise fixe. Memes jours
d'apprentissage, meme reserve : ce n'est pas une preuve.

    python tools/meilleure_strategie.py                      (suit la campagne la plus recente)
    python tools/meilleure_strategie.py --espace runtime/labo_adapte_20261202_b --une-fois
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from hl_observer.research import croissance_composee

RACINE = Path(__file__).resolve().parents[1]
CAMPAGNES = Path("runtime") / "codex_research" / "copy_vault_continuous_lab"
#: En dessous, ce n'est pas une strategie mais presque « ne rien faire ». Meme seuil que le juge des durees longues.
TRADES_MIN = 10
#: Le capital PAPER du moteur : ses dollars quotidiens sont mesures pour 100 USD.
CAPITAL_PAPIER_USD = 100.0


def _nombre(valeur: Any) -> float | None:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return None
    try:
        nombre = float(valeur)
    except OverflowError:
        return None
    return nombre if math.isfinite(nombre) else None


def _serie(valeur: Any) -> list[float] | None:
    """Les dollars de chaque jour actif, si la liste est entierement mesurable ; sinon rien."""
    if not isinstance(valeur, list) or not valeur:
        return None
    nombres = [_nombre(x) for x in valeur]
    return None if any(x is None for x in nombres) else nombres


def _fiche(essai: Mapping[str, Any]) -> dict[str, Any]:
    parametres = essai.get("parameters") if isinstance(essai.get("parameters"), Mapping) else {}
    return {"numero": essai.get("trial_number"), "usd_par_jour": _nombre(essai.get("daily_mean_usd_per_active_day")),
            "estimation_prudente": _nombre(essai.get("daily_lcb_usd_per_active_day")),
            "trades": essai.get("closed_trade_count"), "jours": essai.get("active_day_count"),
            "duree_ms": parametres.get("horizon_ms"), "mise_usd": _nombre(parametres.get("core_notional_usd")),
            "pnl_par_jour_usd": _serie(essai.get("daily_net_pnl_usd"))}


class _Etat:
    """Le compte au fil de l'eau : on ne garde que le meilleur essai et trois nombres."""

    def __init__(self) -> None:
        self.essais = self.comptes = self.positifs = self.prometteurs = 0
        self.meilleur: dict[str, Any] | None = None
        self.jours_max: int | None = None      # le plus grand nombre de jours actifs parmi les essais comptes

    def voir(self, essai: Mapping[str, Any]) -> None:
        self.essais += 1
        usd, trades = _nombre(essai.get("daily_mean_usd_per_active_day")), essai.get("closed_trade_count")
        jours = essai.get("active_day_count")
        if usd is None or type(trades) is not int or trades < TRADES_MIN or type(jours) is not int or jours < 1:
            return
        self.comptes += 1
        self.positifs += usd > 0.0
        prudente = _nombre(essai.get("daily_lcb_usd_per_active_day"))
        self.prometteurs += prudente is not None and prudente > 0.0      # meme l'estimation prudente est en gain
        if self.jours_max is None or jours > self.jours_max:
            self.jours_max = jours
        if self.meilleur is None or usd > self.meilleur["usd_par_jour"]:      # a egalite : le premier trouve reste
            self.meilleur = _fiche(essai)

    def resume(self) -> dict[str, Any]:
        return {"essais": self.essais, "comptes": self.comptes, "positifs": self.positifs, "meilleur": self.meilleur,
                "jours_actifs_max": self.jours_max, "prometteurs": self.prometteurs}


def meilleure(essais: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Le meilleur essai (dollars par jour actif) parmi ceux qui ont fait au moins ``TRADES_MIN`` trades."""
    etat = _Etat()
    for essai in essais:
        etat.voir(essai)
    return etat.resume()


def _dollars(montant: float) -> str:
    return f"{montant:+.2f}".replace(".", ",") + " $"


def _duree(duree_ms: Any) -> str:
    secondes = (_nombre(duree_ms) or 0.0) / 1000.0
    return f"{secondes:.0f} s" if secondes < 60 else f"{secondes / 60:.0f} min"


def _essais(nombre: int) -> str:
    return f"{nombre} essai" + ("s" if nombre > 1 else "")


def _usd(montant: float) -> str:
    return f"{montant:.2f}".replace(".", ",") + " $"


def _composee(meilleur: Mapping[str, Any]) -> str:
    """Les memes jours, gains reinvestis et mise montee par paliers vers le max, a cote de la mise fixe."""
    serie = meilleur.get("pnl_par_jour_usd")
    if not serie:
        return ""
    try:
        p = croissance_composee.simuler(serie, capital_reference_usd=CAPITAL_PAPIER_USD,
                                        capital_depart_usd=CAPITAL_PAPIER_USD)
    except ValueError:
        return ""
    return (f" Gains réinvestis, mise montée par paliers : {_usd(CAPITAL_PAPIER_USD)} → {_usd(p.capital_final_usd)} "
            f"en {p.jours} jours actifs (mise fixe : {_usd(p.capital_mise_fixe_usd)}).")


def phrase(resume: Mapping[str, Any]) -> str:
    """La ligne a montrer. Une perte est dite comme une perte ; un gain est dit « pas encore une preuve »."""
    texte = _phrase(resume)
    meilleur = resume.get("meilleur")
    return texte + _composee(meilleur) if isinstance(meilleur, Mapping) and not resume.get("journal_erreur") else texte


def _phrase(resume: Mapping[str, Any]) -> str:
    if erreur := resume.get("journal_erreur"):
        return f"Meilleure stratégie : classement suspendu ({erreur})."
    if not resume["essais"]:
        return "Meilleure stratégie : aucun essai enregistré pour l'instant."
    m = resume["meilleur"]
    if m is None:
        return (f"Meilleure stratégie : aucune pour l'instant ({_essais(resume['essais'])}, aucun n'a "
                f"un résultat mesurable avec au moins {TRADES_MIN} trades).")
    detail = (f"essai n° {m['numero']} : {m['trades']} trades en {m['jours']} jours, tenus {_duree(m['duree_ms'])}"
              + (f", mise {m['mise_usd']:.0f} $" if m["mise_usd"] is not None else ""))
    debut = f"Meilleure stratégie : {_dollars(m['usd_par_jour'])} par jour actif TRAIN ({detail})."
    if m["usd_par_jour"] < 0.0:
        return f"{debut} Toutes les stratégies mesurées perdent : s'abstenir fait mieux. {_essais(resume['essais'])}."
    if m["usd_par_jour"] == 0.0:
        return f"{debut} Aucun gain mesuré : faire mieux que l'abstention n'est pas démontré."
    prudente = (f" Estimation prudente : {_dollars(m['estimation_prudente'])}."
                if m["estimation_prudente"] is not None else "")
    return (f"{debut}{prudente} Mesuré sur les jours d'apprentissage : pas encore une preuve. "
            f"{_essais(resume['essais'])}, {resume['positifs']} en gain.")


def titre(resume: Mapping[str, Any]) -> str:
    if resume.get("journal_erreur"):
        return "TRAIN : classement suspendu"
    if not resume["essais"]:
        return "Meilleure : aucun essai"
    if resume["meilleur"] is None:
        return f"Meilleure : aucune · {_essais(resume['essais'])}"
    return f"TRAIN : {_dollars(resume['meilleur']['usd_par_jour'])}/jour actif · {_essais(resume['essais'])}"


class Suivi:
    """Suit un ``TRIALS.jsonl`` qui grandit : ne relit jamais ce qu'il a lu, attend qu'une ligne soit complete."""

    def __init__(self, chemin: Path) -> None:
        self.chemin = Path(chemin)
        self._identite: tuple[int, int] | None = None
        self._lecture_erreur: str | None = None
        self._horodatage: tuple[int, int] | None = None
        self._reinitialiser()

    def _reinitialiser(self) -> None:
        self._position, self._reste, self._ancre, self._prefixe = 0, b"", b"", b""
        self._etat, self._dit = _Etat(), None
        self._erreur: str | None = None
        self._ids: dict[int, bytes] = {}

    def lire(self) -> bool:
        """Suit le fichier courant et annonce un changement d'état, pas une ligne partielle."""
        ancienne_erreur = self._lecture_erreur
        try:
            with self.chemin.open("rb") as flux:
                stat = os.fstat(flux.fileno())
                identite = (stat.st_dev, stat.st_ino)
                reinitialiser = identite != self._identite or stat.st_size < self._position
                if stat.st_size == self._position and self._horodatage is not None:
                    reinitialiser |= self._horodatage != (stat.st_mtime_ns, stat.st_ctime_ns)
                # Windows can report identical timestamps for two rapid rewrites.
                # Reading a small fixed prefix also catches a same-size replacement
                # when the changed trial is before the trailing anchor.
                if not reinitialiser and self._position:
                    flux.seek(0)
                    reinitialiser = flux.read(len(self._prefixe)) != self._prefixe
                if not reinitialiser and self._ancre:
                    flux.seek(self._position - len(self._ancre))
                    reinitialiser = flux.read(len(self._ancre)) != self._ancre
                if reinitialiser:
                    self._reinitialiser()
                    self._identite = identite
                flux.seek(0)
                self._prefixe = flux.read(min(256, stat.st_size))
                flux.seek(self._position)
                ajout = flux.read()
                self._position = flux.tell()
                self._ancre = (self._ancre + ajout)[-128:]
                fin = os.fstat(flux.fileno())
                self._horodatage = (fin.st_mtime_ns, fin.st_ctime_ns) if fin.st_size == self._position else None
        except FileNotFoundError:
            if self._identite is not None:
                self._lecture_erreur = "journal temporairement absent"
            return self._lecture_erreur != ancienne_erreur
        except OSError:
            self._lecture_erreur = "journal temporairement inaccessible"
            return self._lecture_erreur != ancienne_erreur

        self._lecture_erreur = None
        *completes, self._reste = (self._reste + ajout).split(b"\n")
        vus = 0
        erreur_avant = self._erreur
        for ligne in completes:
            if not ligne.strip():
                continue
            try:
                essai = json.loads(ligne)
            except ValueError:
                self._erreur = self._erreur or "ligne complète illisible"
                continue
            numero = essai.get("trial_number") if isinstance(essai, Mapping) else None
            if type(numero) is not int or numero <= 0:
                self._erreur = self._erreur or "identifiant d'essai invalide"
                continue
            empreinte = hashlib.sha256(json.dumps(essai, sort_keys=True).encode("utf-8")).digest()
            if numero in self._ids:
                if self._ids[numero] != empreinte:
                    self._erreur = self._erreur or f"essai {numero} contradictoire"
                continue
            self._ids[numero] = empreinte
            self._etat.voir(essai)
            vus += 1
        return bool(vus or reinitialiser or self._erreur != erreur_avant or ancienne_erreur)

    def resume(self) -> dict[str, Any]:
        resume = self._etat.resume()
        if erreur := self._lecture_erreur or self._erreur:
            resume.update(journal_erreur=erreur, meilleur=None)
        return resume

    def annonce(self, *, force: bool = False) -> str | None:
        """La phrase, seulement quand le meilleur a change (ou ``force``) : pas une ligne par essai."""
        resume = self.resume()
        cle = (resume.get("journal_erreur"), (resume["meilleur"] or {}).get("numero"),
               resume["meilleur"] is None and resume["essais"] > 0)
        if not force and cle == self._dit:
            return None
        self._dit = cle
        return phrase(resume)


def campagne_la_plus_recente(racine: Path = RACINE) -> Path | None:
    journaux = [p for p in (racine / CAMPAGNES).glob("*/TRIALS.jsonl") if p.is_file()]
    return max(journaux, key=lambda p: p.stat().st_mtime) if journaux else None


def _titrer(texte: str) -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleTitleW(texte)
        except Exception:  # noqa: BLE001 - un titre de fenetre ne fait jamais echouer l'affichage
            pass


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Meilleure strategie trouvee par le moteur, en dollars. PAPER, lecture seule.")
    ap.add_argument("--espace", type=Path, default=None, help="dossier du rejeu (sinon : la campagne la plus recente)")
    ap.add_argument("--journal", type=Path, default=None, help="un TRIALS.jsonl precis")
    ap.add_argument("--une-fois", action="store_true", help="dit ou on en est et s'arrete")
    ap.add_argument("--periode-s", type=float, default=10.0)
    a = ap.parse_args(argv)
    if a.journal is not None:
        journal = a.journal
    elif a.espace is not None:
        import replication_region_essais as juge

        journal = juge.campagne_de(a.espace.resolve()) / "TRIALS.jsonl"
    else:
        journal = campagne_la_plus_recente()
    if journal is None:
        print("Aucune campagne du moteur sur cette machine : rien a montrer.")
        return 3
    suivi = Suivi(journal)
    print(f"=== MEILLEURE STRATÉGIE DU MOTEUR - PAPER / LECTURE SEULE ===\n    {journal}", flush=True)
    suivi.lire()
    print(f"{time.strftime('%H:%M:%S')}  {suivi.annonce(force=True)}", flush=True)
    _titrer(titre(suivi.resume()))
    if a.une_fois:
        return 0
    print("    (cette fenêtre suit le moteur : une ligne à chaque nouvelle meilleure stratégie ; la fermer n'arrête rien)", flush=True)
    while True:
        time.sleep(max(1.0, a.periode_s))
        if suivi.lire():
            _titrer(titre(suivi.resume()))
            texte = suivi.annonce()
            if texte:
                print(f"{time.strftime('%H:%M:%S')}  {texte}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
