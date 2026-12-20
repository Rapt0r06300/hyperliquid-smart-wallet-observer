"""LE CERVEAU DU LABO : il choisit les essais d'un lot d'apres les essais passes, note ses sources, ecrit son carnet.

POURQUOI. Florent, le 2/12/2026 : « il faut que le labo sauvegarde ce qu'il a fait a chaque fois dans des documents et
ameliorer la strategie », « il faut que les backtests & replays s'ameliorent a chaque passage », puis : « on va mettre
une IA ollama (...) en apprenant des essais passes, ce qui fonctionne et ce qui ne fonctionne pas. L'IA aussi doit
s'ameliorer ». Jusque-la le moteur tirait ses vingt reglages par une suite fixe : un lot ignorait tout des precedents.

CE QU'IL FAIT, a chaque lot (``preparer`` avant, ``conclure`` apres) :
  1. il relit les essais de la campagne et ceux des campagnes passees (qui conseillent sans jamais decider) ;
  2. il note chaque essai par ce que rapporte CHAQUE TRADE apres frais -- pas par les dollars du jour, qui montent
     quand on joue moins (mesure le 2/12/2026 : lien de rang -0,53 sur 370 essais) ;
  3. il compose le lot avec des points A VENIR de la suite du moteur, donc sans changer le moteur ni l'identite d'un
     essai : une part pour l'hypothese ecrite d'avance (sa region, prise dans l'ordre), le reste partage entre la
     statistique, l'IA locale et le hasard ;
  4. apres le lot, il rend chaque essai a sa source, compte qui a le mieux choisi, et la part de chacun au lot suivant
     en depend (un resultat ancien pese moins : une source qui s'ameliore remonte) ; l'IA relit ses propres
     propositions passees et leur resultat avant d'en faire de nouvelles ;
  5. il ecrit ce qu'il a fait et appris : ``docs/labo/CARNET_DU_LABO.md`` (en clair) et
     ``docs/labo/MEMOIRE_DU_LABO.json`` (chiffres), qui voyagent avec le depot.

CE QU'IL NE FAIT PAS. Il ne prouve rien : mieux chercher sur les jours d'apprentissage trouve plus vite le meilleur
reglage de CES jours. Chaque essai choisi compte dans le nombre d'essais du moteur comme les autres, et il est EXCLU du
jugement de l'hypothese pre-enregistree (``replication_region_essais`` lit le registre ecrit ici avant le lot).
Aucun ordre, aucune cle. L'IA ne parle qu'a la machine, et ce qu'elle rend n'est qu'une proposition verifiee.

    python tools/labo_cerveau.py preparer --espace <dossier du rejeu> --a-blanc     (montre le lot, n'ecrit rien)
    python tools/labo_cerveau.py conclure --espace <dossier du rejeu>
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import statistics
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

import labo_cerveau_textes as textes  # noqa: E402
import labo_rapport_experimental as rapport_experimental  # noqa: E402
import labo_ia_locale as ia  # noqa: E402
import replication_region_essais as juge  # noqa: E402

from hl_observer.alerts.durability import (  # noqa: E402
    AlertSpineError,
    SingleWriterFileLock,
    WriterBusy,
    jsonl_append_fsync,
)
from hl_observer.backtesting import copy_vault_labo_apprenant as apprenant  # noqa: E402
from hl_observer.backtesting import copy_vault_labo_substitut as substitut  # noqa: E402

SCHEMA = "hypersmart.labo_cerveau.v1"
LOT, REGISTRE, BILAN = "CERVEAU_LOT.json", juge.REGISTRE_DES_CHOIX, "CERVEAU_BILAN.json"
MEMOIRE = Path("docs") / "labo" / "MEMOIRE_DU_LABO.json"
CARNET = Path("docs") / "labo" / "CARNET_DU_LABO.md"
CACHE_DU_PASSE = Path("runtime") / "labo_autonome" / "cerveau"

#: Combien de points a venir de la suite le cerveau examine pour composer un lot.
TAILLE_DU_BASSIN = 6_000
#: 3/12/2026 (constat de Codex, mesuré le même jour : 20 propositions de l'IA sur 151 essayées telles quelles, les autres
#: rabattues sur le point le plus proche du bassin, 1 à 3 réglages changés). Une proposition de 6 réglages a ~195 000
#: combinaisons : le bassin de 6 000 points ne la contient presque jamais. On cherche donc la combinaison EXACTE plus
#: loin dans la suite du moteur, en un seul balayage (34 µs par point mesuré sur le vrai moteur : ~27 s pour 800 000
#: points ; environ 8 propositions de 6 réglages sur 10 y sont trouvées). L'essai garde son numéro de suite et ses
#: réglages d'origine : l'identité des essais et leur décompte ne changent pas.
PORTEE_DE_LA_RECHERCHE_EXACTE = 800_000
#: Part d'un lot reservee a l'hypothese ecrite d'avance, tant qu'il lui manque des essais tires sans regarder.
PART_DE_L_HYPOTHESE = 0.2
#: Aucune source ne tombe sous cette part du reste du lot : sans cela une source ecartee ne pourrait jamais remonter.
PLANCHER = 0.15
#: D'un lot au suivant, les resultats anciens d'une source pesent 0,7 fois : une source qui s'ameliore est vue.
OUBLI = 0.7
#: Le cerveau « progresse » tant que le meilleur resultat par trade a gagne au moins 0,5 pb dans les 3 derniers lots.
PATIENCE, PROGRES_MIN_PB = 3, 0.5
REGLAGES_POUR_L_IA = 6
#: L'IA est interrogee pour la part du lot qu'elle a meritee, plus cette marge (propositions refusees ou en double).
MARGE_DE_PROPOSITIONS = 4
#: La facon de questionner l'IA : ecrite par le banc d'essai (``tools/labo_ia_banc.py --mesurer --adopter``) quand une
#: facon se mesure meilleure que celle en service ; relue a chaque lot. Absente ou abimee : la facon par defaut.
REGLAGE = Path("docs") / "labo" / "REGLAGE_DE_L_IA.json"
REGLAGE_PAR_DEFAUT: dict[str, Any] = {"style": "actuel", "temperature": 0.7, "reflexion": True}
#: Un essai d'une AUTRE campagne (autre corpus) pese au plus un quart, et toute la campagne au plus cent essais.
POIDS_DU_PASSE_MAX, EQUIVALENT_DU_PASSE, ESSAIS_DU_PASSE_MAX = 0.25, 100.0, 5_000
SOURCES = ("statistique", "ia", "hasard", "gelee")
#: 6/12/2026 (Florent : « chaque trouvaille doit être gelée, réutilisée, améliorée, etc. et retrouver une nouvelle
#: stratégie et ainsi de suite »). Le moteur gèle déjà ses trouvailles (gel exploratoire, jamais remplacé) dans ce
#: registre ; le cerveau en reprend les VOISINS (un réglage au cran voisin, le parent noté) : source « gelee », dont la
#: part se MÉRITE comme les autres (plancher) — mesuré le 4/12 sur le banc, des voisines des meilleures ont fait pire que
#: le hasard. Un voisin qui bat son parent est gelé à son tour par le moteur (nouveau plus-haut) : la filiation se lit au
#: registre des choix. Le reste du lot continue de chercher du neuf (statistique, IA, hasard).
REGISTRE_DES_GELS = Path("runtime") / "codex_research" / "copy_vault_improvements" / "HISTORY.jsonl"


#: 6/12/2026 (Florent : « Même si on arrive à gagner des centimes à droite et à gauche je prends » — pour le labo).
#: Mesuré : le moteur ne gèle que les nouveaux plus-hauts ; l'essai n° 305276 (+0,101 $/jour, 33 trades) ne l'a pas été
#: parce qu'un autre faisait +0,119. Le cerveau gèle donc TOUT essai positif après frais (assez de trades pour être noté),
#: une seule fois, dans SON registre (celui du moteur, chaîné de reçus, n'est jamais touché). Pas une preuve.
GELS_DU_LABO = CACHE_DU_PASSE / "GELS_POSITIFS.jsonl"
STATUT_DU_GEL = "GEL EXPLORATOIRE : positif après frais sur les jours d'apprentissage — pas une preuve"


class LotNonMesurable(ValueError):
    """Le registre de choix ne permet pas de lancer de nouveaux essais attribuables."""


def _lignes_json(chemin: Path) -> list[dict[str, Any]]:
    try:
        texte = chemin.read_text(encoding="utf-8")
    except OSError:
        return []
    sortie = []
    for ligne in texte.splitlines():
        with contextlib.suppress(ValueError):
            x = json.loads(ligne)
            if isinstance(x, dict):
                sortie.append(x)
    return sortie


def reglages_geles(racine: Path) -> list[tuple[str, dict[str, Any]]]:
    """(identifiant, réglages) de chaque gel Copy-Vault — ceux du moteur et ceux du cerveau (tout positif) —, du plus
    récent au plus ancien ; une ligne illisible ou d'une autre famille est ignorée."""
    gels: list[tuple[float, int, str, dict[str, Any]]] = []
    for rang, x in enumerate(_lignes_json(Path(racine) / REGISTRE_DES_GELS)):
        gel = (x.get("candidate") or {}).get("freeze") or {}
        if isinstance(gel, Mapping) and gel.get("family") == "copy_vault" and isinstance(gel.get("parameters"), Mapping) \
                and gel.get("campaign_id"):
            gels.append((float(gel.get("frozen_at_ms") or 0), rang, str(gel["campaign_id"]), dict(gel["parameters"])))
    for rang, x in enumerate(_lignes_json(Path(racine) / GELS_DU_LABO)):
        if x.get("famille") == "copy_vault" and isinstance(x.get("parameters"), Mapping) and x.get("id"):
            gels.append((float(x.get("gel_ms") or 0), rang, str(x["id"]), dict(x["parameters"])))
    return [(ident, reglages) for _ms, _rang, ident, reglages in sorted(gels, key=lambda g: (g[0], g[1]), reverse=True)]


def geler_les_positifs(racine: Path, campagne: str, essais: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Gèle (une seule fois) chaque essai POSITIF après frais avec assez de trades pour être noté, qu'aucun gel ne porte
    encore ; rend les gels ajoutés."""
    geles = reglages_geles(racine)
    connus = {ident for ident, _r in geles}
    nouveaux = []
    for e in essais:
        moyenne, reglages, indice = e.get("daily_mean_usd_per_active_day"), e.get("parameters"), e.get("sequence_index")
        if not isinstance(moyenne, (int, float)) or moyenne <= 0 or not isinstance(reglages, Mapping) \
                or not isinstance(indice, int) or int(e.get("closed_trade_count") or 0) < apprenant.TRADES_MIN:
            continue
        ident = f"labo-{str(campagne)[:12]}-{indice:012d}"
        if ident in connus or any(all(g.get(n) == v for n, v in reglages.items()) for _i, g in geles):
            continue                                  # déjà gelé (par le moteur ou par le cerveau)
        nouveaux.append({"id": ident, "famille": "copy_vault", "campagne": str(campagne)[:16], "sequence_index": indice,
                         "parameters": dict(reglages), "usd_par_jour": round(float(moyenne), 6),
                         "estimation_prudente_usd_par_jour": e.get("daily_lcb_usd_per_active_day"),
                         "trades": int(e.get("closed_trade_count") or 0), "jours_actifs": e.get("active_day_count"),
                         "gel_ms": int(time.time() * 1000), "statut": STATUT_DU_GEL})
        connus.add(ident)
    if nouveaux:
        chemin = Path(racine) / GELS_DU_LABO
        chemin.parent.mkdir(parents=True, exist_ok=True)
        with chemin.open("a", encoding="utf-8", newline="\n") as flux:   # jamais réécrit : on ajoute devant rien
            flux.write("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in nouveaux))
    return nouveaux


def filiation_des_gels(geles: Sequence[tuple[str, Mapping[str, Any]]], choix_joues: Sequence[Mapping[str, Any]],
                       lot: int) -> list[dict[str, Any]]:
    """Les gels nés d'un VOISIN de gel joué dans ce lot : reconnus par leurs réglages EXACTS (ceux du voisin), avec le
    parent et le réglage changé ; l'ancien gel n'est jamais remplacé."""
    parents = {ident: reglages for ident, reglages in geles}
    sortie = []
    for c in choix_joues:
        proposition, parent = c.get("proposition"), c.get("parent")
        if c.get("source") != "gelee" or not isinstance(proposition, Mapping) or parent not in parents:
            continue
        for ident, reglages in geles:
            if ident != parent and all(nom in reglages and reglages[nom] == v for nom, v in proposition.items()):
                change = next((nom for nom, v in proposition.items() if parents[parent].get(nom) != v), None)
                sortie.append({"gel": ident, "parent": parent, "reglage": change,
                               "de": parents[parent].get(change), "a": proposition.get(change), "lot": int(lot)})
    return sortie


def voisins_des_gels(geles: Sequence[tuple[str, Mapping[str, Any]]],
                     domaines: Mapping[str, Sequence[Any]]) -> list[dict[str, Any]]:
    """Pour chaque gel (dans l'ordre donné), les réglages qui ne changent QU'UN réglage du domaine, au cran voisin."""
    sortie: list[dict[str, Any]] = []
    for ident, reglages in geles:
        base = {nom: reglages[nom] for nom in domaines if nom in reglages and reglages[nom] in list(domaines[nom])}
        if set(base) != set(domaines):
            continue                                  # un gel d'un autre domaine de réglages : rien de voisin ici
        for nom, valeurs in domaines.items():
            k = list(valeurs).index(base[nom])
            for j in (k - 1, k + 1):
                if 0 <= j < len(valeurs):
                    sortie.append({"proposition": {**base, nom: valeurs[j]}, "parent": ident, "reglage": nom})
    return sortie
#: Les reglages qui ne changent que la TAILLE reelle de la mise (LU DANS LE MOTEUR le 2/12/2026 : la mise ajustee a la
#: volatilite vaut de 0,5 a 1,5 fois la mise reglee). MESURE sur 192 essais : -12,5 pb sans, -17,5 pb avec la cible la
#: plus haute -- la perte grossit avec la mise, le trade ne vaut ni plus ni moins. Les essais sont donc compares A
#: ECHELLE EGALE, et ces reglages ne sont ni une lecon ni un reglage soumis a l'IA.
REGLAGES_D_ECHELLE = ("vol_target_move_frac",)
_GARDES = ("sequence_index", "trial_number", "parameters", "daily_mean_usd_per_active_day",
           "daily_lcb_usd_per_active_day", "closed_trade_count", "active_day_count", "data_complete",
           "status", "train_reasons", "gross_train_usd_per_active_day")


# ====================================================================================== lire et ecrire
def _lire_json(chemin: Path) -> Any:
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _lire_etat_dict(chemin: Path, *, nom: str) -> dict[str, Any]:
    """Lit un état de contrôle : seul un fichier absent signifie « première exécution »."""
    try:
        texte = Path(chemin).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise LotNonMesurable(f"{nom} inaccessible") from exc
    try:
        etat = json.loads(texte)
    except json.JSONDecodeError as exc:
        raise LotNonMesurable(f"{nom} illisible") from exc
    if not isinstance(etat, dict):
        raise LotNonMesurable(f"{nom} invalide")
    return etat


def _lots_conclus(espace: Path) -> set[int]:
    bilan = _lire_etat_dict(Path(espace) / BILAN, nom="bilan du cerveau")
    valeurs = bilan.get("lots_conclus", [])
    if not isinstance(valeurs, list) or any(type(valeur) is not int or valeur <= 0 for valeur in valeurs):
        raise LotNonMesurable("liste des lots conclus invalide")
    return set(valeurs)


def _ecrire_json(chemin: Path, objet: Any) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    donnees = (json.dumps(objet, ensure_ascii=False, indent=1, allow_nan=False) + "\n").encode("utf-8")
    fd, nom_temporaire = tempfile.mkstemp(prefix=f"{chemin.name}.", suffix=".tmp", dir=chemin.parent)
    provisoire = Path(nom_temporaire)
    try:
        with os.fdopen(fd, "wb") as flux:
            flux.write(donnees)
            flux.flush()
            os.fsync(flux.fileno())
        provisoire.replace(chemin)
    finally:
        with contextlib.suppress(OSError):
            provisoire.unlink(missing_ok=True)


def alleger(essai: Mapping[str, Any]) -> dict[str, Any]:
    """Ce que le cerveau garde d'un essai du moteur (une ligne pese 9 ko), plus sa note par trade."""
    leger = {cle: essai.get(cle) for cle in _GARDES}
    leger["note"] = apprenant.pb_par_trade(essai)
    return leger


def lire_la_campagne(journal: Path) -> list[dict[str, Any]]:
    """Les essais d'une campagne, alleges et notes. Journal absent : aucun essai."""
    if not Path(journal).is_file():
        return []
    return [alleger(essai) for essai in juge.lire_essais(Path(journal)) if isinstance(essai.get("parameters"), Mapping)]


def lire_le_registre(espace: Path) -> list[dict[str, Any]]:
    """Les lots deja composes dans ce rejeu. Une ligne illisible leve ``ValueError`` : on ne compose pas a l'aveugle."""
    fichier = Path(espace) / REGISTRE
    if not fichier.exists():
        return []
    lots = []
    for ligne in fichier.read_text(encoding="utf-8").splitlines():
        if ligne.strip():
            lot = json.loads(ligne)
            if not isinstance(lot, dict) or not isinstance(lot.get("choix"), list):
                raise ValueError("registre des choix illisible")
            lots.append(lot)
    return lots


def poids_du_passe(essais_notes: int) -> float:
    """Le poids d'un essai d'une campagne passee : elle conseille, le corpus du jour decide."""
    return 0.0 if essais_notes <= 0 else min(POIDS_DU_PASSE_MAX, EQUIVALENT_DU_PASSE / essais_notes)


def _sha256_fichier(chemin: Path) -> str:
    """Empreinte du contenu physique, sans charger le journal en mémoire."""
    h = hashlib.sha256()
    with chemin.open("rb") as flux:
        for bloc in iter(lambda: flux.read(1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()


def _empreinte_extrait(cle: Mapping[str, Any], essais: Sequence[Mapping[str, Any]]) -> str:
    donnees = json.dumps({"cle": cle, "essais": essais}, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(donnees).hexdigest()


def _passe_en_cache(racine: Path, journal: Path, noms: frozenset[str]) -> list[dict[str, Any]]:
    """Réutilise un extrait uniquement si le journal, le lecteur et l'extrait sont inchangés."""
    identite = hashlib.sha256(journal.parent.name.encode("utf-8")).hexdigest()
    cache = Path(racine) / CACHE_DU_PASSE / f"{identite}.json"
    cle = {
        "schema": 2,
        "journal": journal.parent.name,
        "sha256": _sha256_fichier(journal),
        "lecteur_sha256": _sha256_fichier(Path(__file__)),
        "notes_sha256": _sha256_fichier(Path(apprenant.__file__)),
        "noms": sorted(noms),
    }
    connu = _lire_json(cache)
    if isinstance(connu, dict) and connu.get("cle") == cle and isinstance(connu.get("essais"), list):
        try:
            if connu.get("extrait_sha256") == _empreinte_extrait(cle, connu["essais"]):
                return connu["essais"]
        except (TypeError, ValueError):
            pass
    essais: list[dict[str, Any]] = []
    etat = journal.stat()
    with journal.open("r", encoding="utf-8") as flux:
        premiere = flux.readline()
        try:
            reglages = json.loads(premiere).get("parameters") or {}
        except (ValueError, AttributeError):
            reglages = {}
        if noms <= set(reglages):
            pas = max(1, math.ceil(etat.st_size / max(1, len(premiere.encode("utf-8"))) / ESSAIS_DU_PASSE_MAX))
            flux.seek(0)
            for numero, ligne in enumerate(flux):
                if numero % pas:
                    continue
                try:
                    essai = json.loads(ligne)
                    essais.append({"parameters": {nom: essai["parameters"][nom] for nom in noms},
                                   "note": apprenant.pb_par_trade(essai)})
                except (ValueError, KeyError, TypeError):
                    continue
    if _sha256_fichier(journal) != cle["sha256"]:
        raise ValueError("journal de campagne modifié pendant la lecture du cache")
    _ecrire_json(cache, {"cle": cle, "campagne": journal.parent.name, "essais": essais,
                         "extrait_sha256": _empreinte_extrait(cle, essais)})
    return essais


def campagnes_du_passe(racine: Path, courante: Path, domaines: Mapping[str, Sequence[Any]]) -> list[tuple[list[dict[str, Any]], float]]:
    """Les autres campagnes du moteur, chacune avec le poids de ses essais."""
    sorties = []
    if not courante.parent.is_dir():
        return sorties
    for dossier in sorted(p for p in courante.parent.iterdir() if p.is_dir() and p.name != courante.name):
        journal = dossier / "TRIALS.jsonl"
        if not journal.is_file():
            continue
        essais = _passe_en_cache(racine, journal, frozenset(domaines))
        notes = sum(1 for essai in essais if essai.get("note") is not None)
        if notes:
            sorties.append((essais, poids_du_passe(notes)))
    return sorties


def moteur_du_labo() -> tuple[dict[str, tuple[Any, ...]], Callable[[int], dict[str, Any] | None]]:
    """Le domaine du moteur (valeurs rangees par ordre croissant) et sa suite de tirage."""
    from hl_observer.backtesting import copy_vault_local_lab as moteur

    domaines = {}
    for nom, domaine in moteur._PARAMETER_DOMAINS:
        try:
            domaines[nom] = tuple(sorted(domaine))
        except TypeError:
            domaines[nom] = tuple(domaine)
    return domaines, moteur._candidate_parameters


def reglage_de_l_ia(racine: Path) -> dict[str, Any]:
    """La facon de questionner le modele en service : celle que le banc a mesuree la meilleure, sinon le defaut."""
    lu = _lire_json(Path(racine) / REGLAGE)
    if (isinstance(lu, dict) and lu.get("style") in textes.STYLES and isinstance(lu.get("reflexion"), bool)
            and isinstance(lu.get("temperature"), (int, float)) and not isinstance(lu.get("temperature"), bool)
            and 0.0 <= float(lu["temperature"]) <= 1.5):
        return {"style": lu["style"], "temperature": float(lu["temperature"]), "reflexion": lu["reflexion"]}
    return dict(REGLAGE_PAR_DEFAUT)


def reglages_inertes(domaines: Mapping[str, Sequence[Any]]) -> set[str]:
    """Les reglages qui ne changent aucun trade : ceux qui n'ont qu'une valeur, et la « mise de test » tant que le
    plafond de gain journalier n'en a qu'une (LU DANS LE MOTEUR le 2/12/2026 : ``copy_vault_v21_frozen`` n'engage la
    mise de test qu'une fois ce plafond atteint). Les noter ferait apprendre du bruit, ou l'ombre d'un autre reglage."""
    inertes = {nom for nom, domaine in domaines.items() if len(domaine) <= 1}
    if "probe_notional_usd" in domaines and len(domaines.get("daily_profit_lock_usd") or ()) == 1:
        inertes.add("probe_notional_usd")
    return inertes


def strates(domaines: Mapping[str, Sequence[Any]]) -> tuple[str, ...]:
    """Les reglages d'echelle presents dans ce domaine : les essais se comparent a l'interieur de chacun de leurs niveaux."""
    return tuple(nom for nom in REGLAGES_D_ECHELLE if nom in domaines)


def domaines_utiles(domaines: Mapping[str, Sequence[Any]]) -> dict[str, Sequence[Any]]:
    inertes = reglages_inertes(domaines)
    return {nom: domaine for nom, domaine in domaines.items() if nom not in inertes}


def noms_pour_l_ia(lecons: Mapping[str, Mapping[str, Any]], domaines: Mapping[str, Sequence[Any]], *,
                   combien: int = REGLAGES_POUR_L_IA) -> list[str]:
    """Les reglages soumis a l'IA : ceux dont l'effet est net d'abord, puis les autres par force ; jamais un reglage
    inerte, jamais un reglage qui ne change que la taille de la mise."""
    inertes = reglages_inertes(domaines) | set(REGLAGES_D_ECHELLE)
    return [nom for nom in apprenant.reglages_par_force(lecons) if nom not in inertes][:combien]


# ====================================================================================== composer un lot (pur)
def bassin(tirage: Callable[[int], Mapping[str, Any] | None], premier: int, combien: int) -> list[tuple[int, Mapping[str, Any]]]:
    """Les ``combien`` prochains points VALIDES de la suite, a partir de ``premier``."""
    points: list[tuple[int, Mapping[str, Any]]] = []
    indice, fin = max(1, int(premier)), max(1, int(premier)) + 60 * combien + 1_000
    while len(points) < combien and indice < fin:
        reglages = tirage(indice)
        if reglages is not None:
            points.append((indice, reglages))
        indice += 1
    return points


def propositions_valides(reponse: Any, noms: Sequence[str], domaines: Mapping[str, Sequence[Any]]) -> tuple[list[dict[str, Any]], int]:
    """Les propositions de l'IA qui tiennent dans le domaine du moteur, et le nombre de celles refusees. Une valeur
    inconnue ou un reglage manquant : la proposition est refusee, jamais corrigee."""
    if not isinstance(reponse, Mapping) or not isinstance(reponse.get("propositions"), list):
        return [], 0
    valides: list[dict[str, Any]] = []
    vues: set[str] = set()
    refusees = 0
    for proposition in reponse["propositions"]:
        if (not isinstance(proposition, Mapping)
                or set(proposition) - {*noms, "raison"}
                or ("raison" in proposition and not isinstance(proposition["raison"], str))
                or any(nom not in proposition or isinstance(proposition[nom], bool)
                       or proposition[nom] not in domaines[nom] for nom in noms)):
            refusees += 1
            continue
        propre = {nom: domaines[nom][list(domaines[nom]).index(proposition[nom])] for nom in noms}
        cle = apprenant.cle_des_reglages(propre)
        if cle not in vues:
            vues.add(cle)
            valides.append(propre)
    return valides, refusees


def filtrer_selon_les_lecons(propositions: Sequence[Mapping[str, Any]], lecons: Mapping[str, Mapping[str, Any]], *,
                             seuil_muet: float = 0.5, essayes_min: int = 5) -> tuple[list[Mapping[str, Any]], int]:
    """Le labo verifie les idees de l'IA contre ce qu'il a DEJA mesure : une proposition qui prend la valeur du pire
    groupe d'un reglage a effet NET, ou une valeur qui ne produit presque aucun trade, est ecartee (un essai coute une
    minute de moteur). Un reglage sans effet net reste libre : son « pire » groupe n'est que du bruit. Rend les
    propositions gardees et le nombre de celles ecartees."""
    interdites: dict[str, set[Any]] = {}
    for nom, lecon in lecons.items():
        groupes = lecon.get("groupes") or []
        valeurs: set[Any] = set()
        if lecon.get("net") and groupes:
            valeurs |= set(groupes[lecon["pire"]]["valeurs"])
        for groupe in groupes:
            if (groupe.get("sans_resultat") or 0.0) >= seuil_muet and int(groupe.get("essayes") or 0) >= essayes_min:
                valeurs |= set(groupe["valeurs"])
        if valeurs:
            interdites[nom] = valeurs
    gardees = [p for p in propositions if not any(p.get(nom) in valeurs for nom, valeurs in interdites.items())]
    return (gardees if len(gardees) != len(propositions) else list(propositions)), len(propositions) - len(gardees)


def quota_de_l_hypothese(essais: Sequence[Mapping[str, Any]], exclus_du_jugement: set[int], taille: int) -> int:
    """Combien d'essais du lot vont a l'hypothese ecrite d'avance : ce qu'il lui manque d'essais tires sans regarder
    les resultats, au plus ``PART_DE_L_HYPOTHESE`` du lot."""
    manque = max(0, int(juge.HYPOTHESE["essais_min"]) - int(juge.mesurer(essais, exclus=exclus_du_jugement)["R"]["essais"]))
    return min(manque, math.ceil(PART_DE_L_HYPOTHESE * int(taille)))


def points_exacts(tirage: Callable[[int], Mapping[str, Any] | None], depart: int, propositions: Sequence[Mapping[str, Any]], *,
                  portee: int, interdits: set) -> dict[int, list[int]]:
    """Pour chaque proposition (par son rang), les numéros de la suite dont les réglages portent EXACTEMENT ses valeurs,
    dans l'ordre de la suite, en un seul balayage de ``portee`` points à partir de ``depart``. Un point dont les réglages
    complets sont dans ``interdits`` (déjà essayés) n'est jamais rendu ; chaque copie d'une même proposition reçoit ses
    propres points. Le balayage s'arrête dès que chaque proposition a au moins un point."""
    voulus: dict[tuple, dict[tuple, list[int]]] = {}
    for rang, proposition in enumerate(propositions):
        noms = tuple(sorted(proposition))
        voulus.setdefault(noms, {}).setdefault(tuple(proposition[nom] for nom in noms), []).append(rang)
    trouves: dict[int, list[int]] = {rang: [] for rang in range(len(propositions))}
    besoin = len(propositions)
    servis = 0
    for indice in range(max(1, int(depart)), max(1, int(depart)) + max(0, int(portee))):
        if servis >= besoin:
            break
        reglages = tirage(indice)
        if reglages is None:
            continue
        for noms, par_valeurs in voulus.items():
            rangs = par_valeurs.get(tuple(reglages.get(nom) for nom in noms))
            if not rangs or apprenant.cle_des_reglages(reglages) in interdits:
                continue
            rang = min(rangs, key=lambda r: (len(trouves[r]), r))     # les copies se partagent les points, a tour de role
            if not trouves[rang]:
                servis += 1
            trouves[rang].append(indice)
    return trouves


def _facteurs_de_comparaison(propositions: Sequence[Mapping[str, Any]]) -> list[str]:
    """Les quatre premiers points doivent former un vrai plan 2 x 2."""
    quatre = list(propositions[:4])
    if len(quatre) != 4 or any(set(p) != set(quatre[0]) for p in quatre):
        return []
    facteurs = [k for k in sorted(quatre[0]) if any(p[k] != quatre[0][k] for p in quatre)]
    if len(facteurs) != 2:
        return []
    a, b = facteurs
    couples = {(p[a], p[b]) for p in quatre}
    return facteurs if len(couples) == 4 and len({x for x, _ in couples}) == len({y for _, y in couples}) == 2 else []


def _bras_apparies(points, propositions, facteurs, pris):
    """Un groupe entier dans le bassin deja disponible, sans agrandir la recherche."""
    noms = tuple(sorted(propositions[0]))
    rangs = {tuple(p[k] for k in noms): i for i, p in enumerate(propositions)}
    groupes = {}
    for indice, reglages in points:
        if indice in pris or any(k not in reglages for k in noms):
            continue
        rang = rangs.get(tuple(reglages[k] for k in noms))
        if rang is None:
            continue
        controles = apprenant.cle_des_reglages({k: v for k, v in reglages.items() if k not in facteurs})
        groupe = groupes.setdefault(controles, {})
        groupe.setdefault(rang, (indice, dict(reglages)))
        if len(groupe) == 4:
            return [groupe[i] for i in range(4)]
    return []


def _bilan_comparaison(comparaison, joues):
    """Aucune lecon experimentale sans les quatre bras exacts et notes."""
    if comparaison.get("etat") != "PLANIFIEE":
        return dict(comparaison)
    recus = {c["indice"]: e for c, e in joues if c.get("source") == "ia"}
    indices, reglages = comparaison.get("indices", []), comparaison.get("reglages", [])
    complet = len(indices) == len(reglages) == 4 and len(set(indices)) == 4 and all(
        i in recus and isinstance(recus[i].get("parameters"), Mapping)
        and apprenant.cle_des_reglages(recus[i]["parameters"]) == apprenant.cle_des_reglages(attendus)
        and type(recus[i].get("note")) in (float, int) and abs(recus[i]["note"]) < math.inf
        for i, attendus in zip(indices, reglages, strict=True)
    )
    return {**comparaison, "etat": "MESUREE_TRAIN" if complet else "NON_MESURABLE",
            "notes_pb": [recus[i]["note"] for i in indices] if complet else []}


def composer_le_lot(*, essais: Sequence[Mapping[str, Any]], passe: Sequence[tuple[Sequence[Mapping[str, Any]], float]],
                    domaines: Mapping[str, Sequence[Any]], tirage: Callable[[int], Mapping[str, Any] | None], taille: int,
                    resultats_des_sources: Mapping[str, Mapping[str, Any]], exclus_du_jugement: set[int],
                    propositions_ia: Sequence[Mapping[str, Any]] | None, graine: int,
                    voisins_geles: Sequence[Mapping[str, Any]] | None = None,
                    comparaison_requise: bool = False, diversifier: bool = False) -> dict[str, Any]:
    """Les ``taille`` points de la suite a essayer, chacun avec sa source. Rien n'est ecrit ici."""
    premier = max((int(e["sequence_index"]) for e in essais if isinstance(e.get("sequence_index"), int)), default=0) + 1
    deja = {apprenant.cle_des_reglages(e["parameters"]) for e in essais if isinstance(e.get("parameters"), Mapping)}
    essayes = set(deja)                               # les reglages deja essayes (sans les points du bassin)
    points: list[tuple[int, Mapping[str, Any]]] = []
    for indice, reglages in bassin(tirage, premier, TAILLE_DU_BASSIN):
        cle = apprenant.cle_des_reglages(reglages)
        if cle not in deja:                           # jamais un reglage deja essaye, jamais deux fois le meme
            deja.add(cle)
            points.append((indice, reglages))
    # 1. L'hypothese ecrite d'avance : sa region, dans l'ORDRE de la suite (aucun resultat n'est regarde).
    quota = 0 if comparaison_requise else quota_de_l_hypothese(essais, exclus_du_jugement, taille)
    de_la_region = [indice for indice, reglages in points if juge.region(reglages) == "R"][:quota]
    choix: list[dict[str, Any]] = [{"indice": indice, "source": "hypothese", "note": None} for indice in de_la_region]
    pris = set(de_la_region)
    reste = max(0, int(taille) - len(pris))
    # 2. Le reste se partage selon les resultats mesures de chaque source.
    propositions = [dict(p) for p in (propositions_ia or [])]
    voisins = [dict(v) for v in (voisins_geles or [])]
    sources = ["statistique", "hasard", *(["ia"] if propositions else []), *(["gelee"] if voisins else [])]
    parts = ({"ia": reste, "statistique": 0, "hasard": 0} if comparaison_requise else
             apprenant.repartir(reste, resultats_des_sources, plancher=PLANCHER, sources=sources))
    # 6/12/2026 : les voisins des gels, à des points de la suite qui les portent EXACTEMENT (sinon ce ne serait plus un
    # voisin), jamais un réglage déjà essayé ; ce qui ne trouve pas sa place revient à la statistique et au hasard.
    retenues_gelees = 0
    if voisins and parts.get("gelee"):
        exacts_g = points_exacts(tirage, premier, [v["proposition"] for v in voisins],
                                 portee=PORTEE_DE_LA_RECHERCHE_EXACTE, interdits=essayes)
        for rang, voisin in enumerate(voisins):
            if retenues_gelees >= parts["gelee"]:
                break
            indice = next((i for i in exacts_g.get(rang, []) if i not in pris), None)
            if indice is None:
                continue
            pris.add(indice)
            retenues_gelees += 1
            choix.append({"indice": indice, "source": "gelee", "note": None, "proposition": voisin["proposition"],
                          "parent": voisin["parent"], "reglage": voisin["reglage"], "correspondance": "exacte", "ecarts": 0})
    retenues = exactes = 0
    comparaison = {}
    facteurs = _facteurs_de_comparaison(propositions)
    if facteurs:
        bras = _bras_apparies(points, propositions[:4], facteurs, pris) if parts.get("ia", 0) >= 4 else []
        comparaison = {"etat": "PLANIFIEE" if bras else "NON_PLANIFIEE", "facteurs": facteurs,
                       "indices": [i for i, _ in bras], "reglages": [r for _, r in bras]}
        for proposition, (indice, _reglages) in zip(propositions[:4], bras, strict=False):
            pris.add(indice)
            choix.append({"indice": indice, "source": "ia", "note": None, "proposition": proposition,
                          "correspondance": "exacte", "ecarts": 0})
        retenues = exactes = len(bras)
    if comparaison_requise and comparaison.get("etat") != "PLANIFIEE":
        raise LotNonMesurable("pivot TRAIN : comparaison complete introuvable; aucun essai de remplacement")
    a_essayer = (propositions[4:] if facteurs else propositions)[:max(0, parts.get("ia", 0) - retenues)]
    exacts = points_exacts(tirage, premier, a_essayer, portee=PORTEE_DE_LA_RECHERCHE_EXACTE, interdits=essayes) if a_essayer else {}
    reglages_du_bassin = dict(points)
    for rang, proposition in enumerate(a_essayer):
        indice = next((i for i in exacts.get(rang, []) if i not in pris), None)
        if indice is None:                            # introuvable telle quelle : le point du bassin le plus proche
            libres = [(i, reglages) for i, reglages in points if i not in pris]
            indice = apprenant.indice_le_plus_proche(proposition, libres, {nom: domaines[nom] for nom in proposition})
            if indice is None:
                continue
        reglages = reglages_du_bassin.get(indice) or tirage(indice) or {}
        ecarts = sum(1 for nom, valeur in proposition.items() if reglages.get(nom) != valeur)
        pris.add(indice)
        retenues += 1
        exactes += ecarts == 0
        choix.append({"indice": indice, "source": "ia", "note": None, "proposition": proposition,
                      "correspondance": "exacte" if ecarts == 0 else "voisine", "ecarts": ecarts})
    utiles = domaines_utiles(domaines)
    a_partager = max(0, reste - retenues - retenues_gelees)
    appris_et_hasard = parts["statistique"] + parts["hasard"]
    part_du_hasard = (parts["hasard"] / appris_et_hasard) if appris_et_hasard else 0.0
    libres = [(indice, reglages) for indice, reglages in points if indice not in pris]
    # 4/12/2026 (n° 328) : le SUBSTITUT (processus gaussien, appris à MISE ÉGALE) classe les essais à venir un peu mieux
    # que les penchants additifs (banc chronologique, 704 essais, jugé à mise égale : rang +0,24 contre +0,13, 7 blocs
    # sur 8 ; meilleur quart 29 % contre 28 %). Gain modeste mais constant ; appris sur le brut, il ferait moins bien.
    # Les penchants restent le repli tant qu'il y a moins de NOTES_MIN essais notés.
    modele = substitut.Substitut(utiles)
    entrainement = substitut.essais_a_mise_egale(essais, strates(domaines))
    if modele.ajuster(entrainement):
        notes = sorted(float(e["note"]) for e in entrainement
                       if isinstance(e.get("note"), (int, float)) and math.isfinite(e["note"]))
        seuil = notes[(len(notes) - 1) * 3 // 4] if diversifier and notes else None
        choix += substitut.choisir_avec_le_substitut(libres, modele, combien=a_partager, part_du_hasard=part_du_hasard,
                                                     graine=graine, **({"seuil_ei_pb": seuil} if seuil is not None else {}))
        methode = {"methode": "processus_gaussien", "cible": "note_a_mise_egale", **modele.reglage}
        if seuil is not None:
            methode.update(acquisition="amelioration_attendue_et_information", seuil_train_pb=seuil)
    else:
        profil = apprenant.profil_des_reglages([(essais, 1.0), *passe], utiles, strates=strates(domaines))
        choix += apprenant.choisir_les_indices(libres, profil, utiles, combien=a_partager, part_du_hasard=part_du_hasard,
                                               graine=graine)
        methode = {"methode": "penchants_additifs", "raison": f"moins de {substitut.NOTES_MIN} essais notés"}
    choix.sort(key=lambda c: c["indice"])
    return {"premier_indice_du_bassin": premier, "premier_indice": choix[0]["indice"] if choix else None, "choix": choix,
            "parts": parts, "quota_hypothese": len(de_la_region), "statistique": methode,
            "ia": {"proposees": len(propositions), "retenues": retenues, "exactes": exactes,
                   **({"comparaison": comparaison} if comparaison else {})},
            "gelee": {"proposees": len(voisins), "retenues": retenues_gelees,
                      "parents": sorted({c["parent"] for c in choix if c["source"] == "gelee"})}}


def progresse(bilan: Mapping[str, Any] | None) -> bool:
    """Le cerveau trouve-t-il encore mieux ? Vrai tant que le dernier progres date de moins de ``PATIENCE`` lots."""
    return int((bilan or {}).get("lots_sans_progres") or 0) < PATIENCE


# ====================================================================================== l'IA locale
def proposer_avec_ollama(*, lecons: Mapping[str, Any], noms: Sequence[str], domaines: Mapping[str, Sequence[Any]],
                         historique: Sequence[Mapping[str, Any]], combien: int, graine: int,
                         meilleurs: Sequence[Mapping[str, Any]] = (), notes: Sequence[str] = (),
                         reglage: Mapping[str, Any] | None = None,
                         rapport_train: Mapping[str, Any] | None = None,
                         dire: Callable[[str], None] = print) -> dict[str, Any]:
    """Allume l'IA locale, lui demande ``combien`` propositions, l'eteint. Tout echec rend un etat, jamais une erreur."""
    debut = time.time()
    vide = {"propositions": [], "refusees": 0, "idee": "", "modele": None, "lieu": None}
    lieu, raison = ia.ou_tourner()
    if lieu is None:                                  # jamais au detriment des collecteurs : le lot se compose sans elle
        dire(f"   IA locale : pas allumée ({raison}) ; ce lot se compose sans elle.")
        return {**vide, "etat": "PAS_DE_PLACE", "raison": raison, "duree_s": 0.0}
    # 12/12/2026 : carte graphique pleine -> sur le processeur, si la mémoire vive et les cœurs ont la place.
    sur_le_processeur = {"sur_processeur": True} if lieu == "processeur" else {}
    vide["lieu"] = lieu
    dire("   IA locale : je l'allume" + (" sur le processeur (carte graphique pleine ; plus lente)" if sur_le_processeur else "")
         + " (elle s'éteindra dès sa réponse)...")
    with ia.serveur_a_la_demande(**sur_le_processeur) as joignable:
        if not joignable:
            return {**vide, "etat": "ABSENTE", "duree_s": round(time.time() - debut, 1)}
        facon = {**REGLAGE_PAR_DEFAUT, **dict(reglage or {})}
        modele = ia.modele_pour(lieu)                 # 4/12/2026 : qwen3:14b si la carte a la place (choix de Florent)
        vide["modele"] = modele
        notes = [*notes, rapport_experimental.instructions(rapport_train)] if rapport_train else notes
        consigne = textes.consigne_pour_l_ia(lecons, noms, domaines, historique, combien=combien, meilleurs=meilleurs,
                                             notes=notes, style=facon["style"])
        schema = textes.schema_des_propositions(noms, domaines, combien=combien, style=facon["style"])
        if rapport_train:
            schema = rapport_experimental.contraindre(schema, rapport_train)
        reponse = ia.demander(consigne, schema,
                              reflexion=bool(facon["reflexion"]), temperature=float(facon["temperature"]), graine=graine, delai_s=600.0,
                              modele=modele, contexte=ia.contexte_pour(modele), **sur_le_processeur)
    if reponse is None:
        return {**vide, "etat": "MUETTE", "duree_s": round(time.time() - debut, 1)}
    if rapport_train and not rapport_experimental.reponse_valide(reponse, rapport_train):
        dire("   IA locale : proposition refusée, le rapport TRAIN n'est pas exploité de manière vérifiable.")
        return {**vide, "etat": "RAPPORT_NON_EXPLOITE", "duree_s": round(time.time() - debut, 1)}
    valides, refusees = propositions_valides(reponse, noms, domaines)
    lecture = ({k: reponse[k] for k in ("rapport_id", "fait_id", "hypothese", "falsification")} if rapport_train else None)
    return {"etat": "OK", "propositions": valides, "refusees": refusees, "idee": str(reponse.get("idee") or "")[:300],
            "modele": vide["modele"], "lieu": lieu, "duree_s": round(time.time() - debut, 1), "lecture_rapport": lecture}


def lecon_de_l_ia(*, verdicts: Sequence[Mapping[str, Any]], meilleurs: Sequence[Mapping[str, Any]],
                  mesures: Mapping[str, Mapping[str, Any]] | None = None,
                  dire: Callable[[str], None] = print) -> dict[str, Any] | None:
    """« L'IA aussi doit s'ameliorer » : apres un lot, elle relit le verdict de ses propositions et s'ecrit UNE lecon
    courte, qu'elle relira avant les suivantes. Ce sont ses mots, non verifies ; ils ne servent qu'a elle. ``None`` si la
    machine n'a pas la place, si l'IA est absente, ou si elle ne rend rien."""
    lieu, raison = ia.ou_tourner()
    if lieu is None:
        dire(f"   IA locale : pas de note pour ce lot ({raison}).")
        return None
    sur_le_processeur = {"sur_processeur": True} if lieu == "processeur" else {}     # 12/12/2026 : carte pleine
    with ia.serveur_a_la_demande(**sur_le_processeur) as joignable:
        if not joignable:
            return None
        modele = ia.modele_pour(lieu)                 # 5/12/2026 : qwen3:14b si la carte a la place (choix de Florent)
        reponse = ia.demander(textes.consigne_de_bilan_pour_l_ia(verdicts, meilleurs, mesures), textes.SCHEMA_DE_LA_LECON,
                              reflexion=True, temperature=0.3, delai_s=600.0, modele=modele, contexte=ia.contexte_pour(modele),
                              **sur_le_processeur)
    lecon = str((reponse or {}).get("lecon") or "").strip()
    affirmations = (reponse or {}).get("affirmations")
    return {"lecon": lecon[:300], "affirmations": affirmations if isinstance(affirmations, list) else []} if lecon else None


def _meme_valeur(a: Any, b: Any) -> bool:
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return str(a) == str(b)


def verifier_la_lecon(reponse: Mapping[str, Any], mesures: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """4/12/2026 (n° 329) : le labo VÉRIFIE la leçon de l'IA avant de la garder. Vu le 3/12 : elle s'était noté « les
    horizons plus longs sont meilleurs », le labo mesurait l'inverse, et elle relisait cette erreur avant chaque lot.

    Sur un réglage à effet NET : une valeur dans le meilleur groupe, ou dans la moitié haute entre le meilleur et le pire,
    est confirmée ; dans la moitié basse, contraire. Sans effet net, ou valeur inconnue : invérifiable. Gardée seulement
    sans contradiction et avec au moins une confirmation."""
    confirmees: list[dict[str, Any]] = []
    contraires: list[dict[str, Any]] = []
    inverifiables: list[dict[str, Any]] = []
    for affirmation in reponse.get("affirmations") or []:
        if not isinstance(affirmation, Mapping):
            continue
        nom, valeur = str(affirmation.get("reglage") or ""), affirmation.get("valeur")
        m = mesures.get(nom)
        rang = next((i for i, g in enumerate((m or {}).get("groupes") or []) if any(_meme_valeur(valeur, v) for v in g.get("valeurs") or [])), None)
        if not m or not m.get("net") or rang is None or m["groupes"][rang].get("mediane") is None:
            inverifiables.append({"reglage": nom, "valeur": valeur})
            continue
        sienne, bonne, pire = (m["groupes"][i]["mediane"] for i in (rang, m["meilleur"], m["pire"]))
        ligne = {"reglage": nom, "valeur": valeur, "mediane": sienne, "meilleure": bonne}
        (confirmees if rang == m["meilleur"] or sienne >= (bonne + pire) / 2.0 else contraires).append(ligne)
    return {"gardee": not contraires and bool(confirmees), "confirmees": confirmees, "contraires": contraires,
            "inverifiables": inverifiables}


# ====================================================================================== avant le lot
def _lecons(essais: Sequence[Mapping[str, Any]], domaines: Mapping[str, Sequence[Any]]) -> tuple[dict[str, Any], list[str]]:
    """Les lecons du corpus (par groupes de valeurs) et, parmi elles, les reglages dont l'ecart depasse le bruit."""
    lecons = apprenant.ce_qui_marche(essais, domaines_utiles(domaines), strates=strates(domaines))
    return lecons, apprenant.reglages_qui_comptent(lecons)


def meilleurs_essais(essais: Sequence[Mapping[str, Any]], noms: Sequence[str], domaines: Mapping[str, Sequence[Any]], *,
                     combien: int = 5) -> list[dict[str, Any]]:
    """Les ``combien`` essais qui ont le moins perdu par trade, a taille de mise egale, reduits aux reglages ``noms``
    (du meilleur au moins bon ; deux essais aux memes reglages sur ``noms`` n'en font qu'un)."""
    egales = apprenant.notes_a_echelle_egale(essais, strates(domaines))
    classes = sorted((couple for couple in zip(egales, essais, strict=True) if couple[0] is not None), key=lambda couple: -couple[0])
    gardes: list[dict[str, Any]] = []
    for _note, essai in classes:
        reglages = essai.get("parameters") or {}
        if any(nom not in reglages for nom in noms):
            continue
        reduit = {nom: reglages[nom] for nom in noms}
        if reduit not in gardes:
            gardes.append(reduit)
        if len(gardes) >= combien:
            break
    return gardes


def preparer(racine: Path, espace: Path, *, taille: int, domaines: Mapping[str, Sequence[Any]] | None = None,
             tirage: Callable[[int], Mapping[str, Any] | None] | None = None,
             proposer: Callable[..., dict[str, Any]] | None = None, dire: Callable[[str], None] = print,
             ecrire: bool = True, sans_ia: bool = False, pivot_train: bool = False) -> dict[str, Any] | None:
    options = dict(taille=taille, domaines=domaines, tirage=tirage, proposer=proposer,
                   dire=dire, ecrire=ecrire, sans_ia=sans_ia, pivot_train=pivot_train)
    if not ecrire:
        return _preparer_sous_verrou(racine, espace, **options)
    try:
        with SingleWriterFileLock(Path(espace) / "CERVEAU_PREPARATION.lock"):
            return _preparer_sous_verrou(racine, espace, **options)
    except WriterBusy as exc:
        raise LotNonMesurable("préparation ou conclusion de lot déjà en cours") from exc


def _choix_du_registre(choix: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{cle: c[cle] for cle in ("indice", "source", "proposition", "parent") if cle in c}
            for c in choix]


def _plan_concorde(plan: Any, dernier: Mapping[str, Any], campagne: str) -> bool:
    if (not isinstance(plan, dict) or plan.get("lot") != dernier.get("lot")
            or plan.get("campagne") != campagne[:16]):
        return False
    choix = plan.get("choix")
    if not isinstance(choix, list) or not choix or not all(isinstance(c, Mapping) for c in choix):
        return False
    try:
        if _signature_lot(_choix_du_registre(choix)) != _signature_lot(dernier["choix"]):
            return False
        preuve = dernier.get("signature_plan")
        if preuve is None:
            return True  # pour un ancien lot : seule la projection des choix est prouvable
        return _signature_lot(plan) == preuve
    except (TypeError, ValueError, KeyError):
        return False


def _retour_train(memoire: Mapping[str, Any], campagne: str) -> tuple[str | None, bool]:
    """Retour du dernier lot conclu du corpus, sans utiliser de mesure hors TRAIN."""
    campagnes = memoire.get("campagnes")
    fiche = campagnes.get(campagne[:16]) if isinstance(campagnes, Mapping) else None
    lots = fiche.get("lots") if isinstance(fiche, Mapping) else None
    dernier = lots[-1] if isinstance(lots, list) and lots else None
    if not isinstance(dernier, Mapping):
        return None, False
    numero, stagnation = dernier.get("lot"), dernier.get("lots_sans_progres")
    if type(numero) is not int or numero < 1 or type(stagnation) is not int or stagnation < 0:
        return None, False
    pivot = stagnation >= PATIENCE
    mesures = []
    for cle, libelle in (("meilleur_pb_du_lot", "meilleur du lot"), ("meilleur_pb", "meilleur du corpus")):
        v = dernier.get(cle)
        if type(v) in (float, int) and abs(v) < math.inf:
            mesures.append(f"{libelle} {v:+.1f} pb nets")
    sources = dernier.get("par_source")
    if isinstance(sources, Mapping):
        for source in ("ia", "statistique", "hasard"):
            bilan = sources.get(source)
            if isinstance(bilan, Mapping):
                n, k = bilan.get("essais"), bilan.get("dans_le_meilleur_quart")
                if type(n) is int and type(k) is int and 0 <= k <= n and n > 0:
                    mesures.append(f"{source} : {k}/{n} dans le meilleur quart")
    comparaison = dernier.get("comparaison_ia")
    if isinstance(comparaison, Mapping):
        etat = comparaison.get("etat")
        if etat == "MESUREE_TRAIN":
            mesures.append("les quatre bras exacts ont ete notes en TRAIN seulement; aucun effet confirme hors echantillon")
        elif etat in ("NON_MESURABLE", "NON_PLANIFIEE"):
            mesures.append("comparaison non exploitable: ne deduis aucun effet, propose une comparaison realisable")
    detail = "; ".join(mesures)
    consigne = (
        "Propose une hypothese distincte et falsifiable, pas un voisin du meilleur par defaut. "
        if pivot else "Formule une hypothese a partir de ce dernier resultat. "
    )
    return (f"Diagnostic TRAIN du labo, lot {numero} : {stagnation} lot(s) sans nouveau meilleur du corpus. "
            + (detail + ". " if detail else "") + consigne
            + "Decris dans idee le temoin, le facteur et le resultat qui permettrait de l'invalider. "
              "Si le budget et les valeurs permises le permettent, compare aussi une interaction a deux facteurs "
              "dans tes quatre premieres propositions (temoin, A, B, A+B), sinon isole un seul facteur. "
              "Ne presente jamais TRAIN comme une validation.",
            pivot)


def _fichier_rapport(espace: Path, lot: int) -> Path:
    return espace / "rapports_experimentaux" / f"lot_{lot:06d}.json"


def _rapport_precedent(espace, campagne, registre, conclus, essais, *, ecrire):
    if not conclus:
        return None
    numero = max(conclus)
    bilan = _lire_etat_dict(espace / BILAN, nom="bilan du cerveau")
    if bilan.get("lot") != numero or bilan.get("campagne") != campagne[:16]:
        return None
    precedent = next((x for x in registre if x.get("lot") == numero), {})
    joues = _essais_plannifies(precedent.get("choix") or [], essais)
    if joues is None:
        return None
    ia_precedente = bilan.get("ia") or {}
    rapport = rapport_experimental.produire(campagne, numero, joues, ia_precedente.get("comparaison"),
                                             (ia_precedente.get("lecture_rapport") or {}).get("hypothese"))
    chemin = _fichier_rapport(espace, numero)
    lu = _lire_json(chemin)
    if rapport_experimental.verifie(lu, campagne, numero) and lu == rapport:
        return lu
    # Ancien lot ou rapport abîmé : les reçus exacts du moteur restent la référence.
    if ecrire:
        _ecrire_json(chemin, rapport)
    return rapport


def _preparer_sous_verrou(racine: Path, espace: Path, *, taille: int, domaines: Mapping[str, Sequence[Any]] | None = None,
             tirage: Callable[[int], Mapping[str, Any] | None] | None = None,
             proposer: Callable[..., dict[str, Any]] | None = None, dire: Callable[[str], None] = print,
             ecrire: bool = True, sans_ia: bool = False, pivot_train: bool = False) -> dict[str, Any] | None:
    """Compose le lot suivant et l'inscrit au registre AVANT qu'il ne soit joue. Un lot interrompu est repris tel quel."""
    racine, espace = Path(racine), Path(espace)
    if domaines is None or tirage is None:
        domaines, tirage = moteur_du_labo()
    campagne = juge.campagne_de(espace, racine)
    essais = lire_la_campagne(campagne / "TRIALS.jsonl")
    try:
        registre = lire_le_registre(espace)
    except (OSError, ValueError) as exc:
        raise LotNonMesurable("registre des choix illisible") from exc
    conclus = _lots_conclus(espace)
    if registre and registre[-1].get("lot") not in conclus:
        dernier = registre[-1]
        plan = _lire_json(espace / LOT)
        if not _plan_concorde(plan, dernier, campagne.name):
            raise LotNonMesurable("plan du lot ouvert absent ou différent du registre")
        if _essais_plannifies(dernier["choix"], essais) is not None and ecrire:
            conclure(racine, espace, domaines=domaines, dire=dire)
            conclus = _lots_conclus(espace)
        if dernier.get("lot") not in conclus:
            dire(f"   Cerveau : je reprends le lot n° {plan['lot']} là où il s'était arrêté.")
            indices = [c["indice"] for c in dernier["choix"]]
            joues = {e["sequence_index"] for e in essais if type(e.get("sequence_index")) is int}
            manques = sorted(i for i in indices if i not in joues)
            if not manques and ecrire:
                raise LotNonMesurable("tous les indices sont presents, mais le lot ne se conclut pas")
            depasses = [i for i in manques if i < max(joues, default=0)]
            if depasses:
                raise LotNonMesurable(f"indices manquants derriere le curseur : {depasses[:8]}")
            if pivot_train and (plan.get("ia") or {}).get("comparaison", {}).get("etat") != "PLANIFIEE":
                raise LotNonMesurable("pivot TRAIN : lot precedent sans comparaison, a reprendre separément")
            return {**plan, "repris": True, "indices_restants": manques}
    lot = int(registre[-1].get("lot") or 0) + 1 if registre else 1
    # 11/12/2026 : lecture STRICTE (comme a la conclusion) : une memoire illisible se refuse, jamais lue comme vide
    # puis ecrasee au lot suivant (test_preparer_refuse_une_memoire_illisible_sans_l_ecraser).
    memoire = _memoire_pour_conclusion(racine / MEMOIRE)
    passe = campagnes_du_passe(racine, campagne, domaines)
    lecons, ordre = _lecons(essais, domaines)
    notes = sum(1 for e in essais if e.get("note") is not None)
    dire(f"   Cerveau : {len(essais)} essais relus sur ce corpus ({notes} avec assez de trades pour être notés), "
         f"{len(passe)} campagne(s) passée(s) en conseil. Réglages à effet net : "
         + (", ".join(textes.LIBELLES.get(nom, nom) for nom in ordre) or "aucun pour l'instant") + ".")
    noms = noms_pour_l_ia(lecons, domaines)
    # On demande a l'IA la part du lot qu'elle a meritee (vu le 3/12 : part de 19 essais, 16 propositions demandees).
    exclus = juge.indices_choisis(espace)
    part_prevue = apprenant.repartir(max(0, int(taille) - quota_de_l_hypothese(essais, exclus, int(taille))), memoire.get("sources") or {},
                                     plancher=PLANCHER, sources=["statistique", "hasard", "ia"])["ia"]
    combien = max(4, part_prevue + MARGE_DE_PROPOSITIONS) if pivot_train else part_prevue + MARGE_DE_PROPOSITIONS
    reglage_utilise = None
    retour_train, pivot_conseille = None, False
    if sans_ia or not noms:
        reponse = {"etat": "NON_DEMANDEE" if sans_ia else "PAS_ENCORE_DE_LECONS", "propositions": [], "refusees": 0, "idee": "", "duree_s": 0.0}
    else:
        historique = [p for p in ((memoire.get("ia") or {}).get("propositions") or [])][-20:]
        rapport_train = _rapport_precedent(espace, campagne.name, registre, conclus, essais, ecrire=ecrire)
        reglage_utilise = reglage_de_l_ia(racine)
        retour_train, pivot_conseille = _retour_train(memoire, campagne.name)
        contexte_ia = {
            "lecons": lecons,
            "noms": noms,
            "domaines": domaines,
            "historique": historique,
            "combien": combien,
            "graine": lot,
            "meilleurs": meilleurs_essais(essais, noms, domaines),
            "reglage": dict(reglage_utilise),
            **({"rapport_train": rapport_train} if rapport_train else {}),
            "notes": ([retour_train] if retour_train else [])
                     + [str(note.get("lecon")) for note in ((memoire.get("ia") or {}).get("lecons") or [])
                      if note.get("lecon")][-3:]
                     + [f"REJETÉE par le labo ({note.get('raison')}) : {note.get('lecon')}"
                        for note in ((memoire.get("ia") or {}).get("lecons_rejetees") or [])[-2:]],
        }
        try:
            if conclus and rapport_train is None:
                reponse = {"etat": "RAPPORT_NON_DISPONIBLE", "propositions": [], "refusees": 0,
                           "idee": "", "duree_s": 0.0, "modele": None}
                dire("   IA locale : dernier lot sans rapport TRAIN exploitable ; repli déterministe.")
            else:
                reponse = (proposer or proposer_avec_ollama)(**contexte_ia)
        except Exception as exc:  # noqa: BLE001 - les pannes du modèle n'annulent pas les sources déterministes
            reponse = {"etat": "ERREUR", "erreur": type(exc).__name__, "propositions": [], "refusees": 0,
                       "idee": "", "duree_s": 0.0, "modele": None}
            dire(f"   IA locale : erreur {type(exc).__name__} ; lot poursuivi sans propositions IA.")
    valides, refus_supplementaires = propositions_valides(reponse, noms, domaines)
    refus = int(reponse.get("refusees") or 0) + refus_supplementaires
    quartet = valides[:4] if _facteurs_de_comparaison(valides) else []
    valides, contraires = filtrer_selon_les_lecons(valides, lecons)       # le labo verifie les idees de l'IA
    quartet_filtre = bool(quartet and any(p not in valides for p in quartet))
    if quartet_filtre:
        valides = [p for p in valides if p not in quartet]
    if pivot_train and (quartet_filtre or not quartet):
        raise LotNonMesurable("pivot TRAIN : aucune comparaison complete proposee et validee")
    if retour_train is None and not pivot_train:
        _retour_informatif, pivot_conseille = _retour_train(memoire, campagne.name)
    plan = composer_le_lot(essais=essais, passe=passe, domaines=domaines, tirage=tirage,
                           diversifier=pivot_conseille and not pivot_train,
                           taille=4 if pivot_train else int(taille), comparaison_requise=pivot_train,
                           resultats_des_sources=memoire.get("sources") or {}, exclus_du_jugement=exclus,
                           propositions_ia=valides, graine=lot,
                           voisins_geles=[] if pivot_train else voisins_des_gels(reglages_geles(racine), domaines))
    appel_effectue = reponse.get("etat") not in {"NON_DEMANDEE", "PAS_ENCORE_DE_LECONS", "PAS_DE_PLACE", "ABSENTE", "RAPPORT_NON_DISPONIBLE"}
    plan.update(schema=SCHEMA, lot=lot, repris=False, taille=4 if pivot_train else int(taille), campagne=campagne.name[:16],
                ecrit_le=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                ia={**plan["ia"], "etat": reponse.get("etat"), "erreur": reponse.get("erreur"),
                    "idee": reponse.get("idee") or "", "refusees": refus,
                    **({"lecture_rapport": reponse["lecture_rapport"]} if reponse.get("lecture_rapport") else {}),
                    "contraires": contraires, "reglage": reglage_utilise if appel_effectue else None,
                    "duree_s": reponse.get("duree_s"), "modele": reponse.get("modele") if appel_effectue else None, "reglages": list(noms)})
    if quartet_filtre:
        plan["ia"]["comparaison"] = {"etat": "NON_PLANIFIEE", "raison": "un bras refuse par les controles",
                                      "facteurs": _facteurs_de_comparaison(quartet)}
    if retour_train:
        plan["ia"]["retour_train"] = retour_train
        if pivot_conseille:
            plan["ia"]["pivot_train"] = retour_train
        dire(f"   Cerveau : {retour_train}")
    compte = {source: sum(1 for c in plan["choix"] if c["source"] == source) for source in ("hypothese", *SOURCES)}
    dire(f"   Cerveau : lot n° {lot} = {len(plan['choix'])} essais (" + ", ".join(
        f"{textes.NOMS_DES_SOURCES[s]} {n}" for s, n in compte.items() if n) + f"). IA : {reponse.get('etat')}"
        + (f", {len(valides)} propositions gardées, {refus} refusées (hors domaine), {contraires} écartées "
           f"(contraires à ce que le labo a mesuré), {reponse.get('duree_s')} s" if reponse.get("etat") == "OK" else "") + ".")
    if not plan["choix"]:
        return None
    if ecrire:
        try:
            ligne = {"schema": SCHEMA, "lot": lot, "ecrit_le": plan["ecrit_le"],
                     "premier_indice": plan["premier_indice"], "parts": plan["parts"],
                     "signature_plan": _signature_lot(plan), "choix": _choix_du_registre(plan["choix"])}
            _ecrire_json(espace / LOT, plan)
            jsonl_append_fsync(espace / REGISTRE, ligne)  # dernier, après le plan atomique
        except (AlertSpineError, OSError, TypeError, ValueError) as exc:
            raise LotNonMesurable("impossible d'enregistrer le plan et son reçu") from exc
    return plan


# ====================================================================================== apres le lot
def _dates_du_corpus(espace: Path) -> str | None:
    """« du 19/11 au 01/12 », lu dans le plan des tranches du corpus (dates UTC) ; ``None`` s'il n'est pas la."""
    couverture = (_lire_json(Path(espace) / "plan_tranches.json") or {}).get("couverture") or {}
    try:
        debut, fin = (time.strftime("%d/%m", time.gmtime(float(couverture[cle]) / 1000.0)) for cle in ("premier_ms", "dernier_ms"))
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        return None
    return f"du {debut} au {fin}"


def _resume(essais: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    notes = [float(e["note"]) for e in essais if e.get("note") is not None]
    return {"essais": len(essais), "notes": len(notes), "mediane_pb": statistics.median(notes) if notes else None,
            "meilleur_pb": max(notes) if notes else None}


def _verdict(note: float | None, notes_du_lot: Sequence[float]) -> str:
    if note is None:
        return "sans résultat (trop peu de trades)"
    rang = sum(1 for autre in notes_du_lot if autre > note)
    if rang < max(1, len(notes_du_lot) // 4):
        return "bonne"
    return "mauvaise" if rang >= len(notes_du_lot) // 2 else "moyenne"


def _essais_plannifies(choix, essais):
    indices = [ligne.get("indice") for ligne in choix]
    if not indices or any(type(i) is not int or i <= 0 for i in indices) or len(set(indices)) != len(indices):
        return None
    attendus = set(indices)
    par_indice = {}
    signatures = {}
    for essai in essais:
        indice = essai.get("sequence_index")
        if type(indice) is not int or indice not in attendus:
            continue
        if indice in par_indice:
            try:
                signature = json.dumps(essai, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            except (TypeError, ValueError):
                return None
            if signature != signatures[indice]:
                return None
            continue
        par_indice[indice] = essai
        try:
            signatures[indice] = json.dumps(essai, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError):
            return None
    if par_indice.keys() != attendus:
        return None
    return [(ligne, par_indice[ligne["indice"]]) for ligne in choix]


def _signature_lot(choix) -> str:
    payload = json.dumps(choix, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _memoire_pour_conclusion(fichier: Path) -> dict[str, Any]:
    try:
        contenu = fichier.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    etat = json.loads(contenu)
    if not isinstance(etat, dict):
        raise ValueError("MEMOIRE_CERVEAU_INVALIDE")
    return etat


def _projeter_conclusion(racine: Path, espace: Path, cle: str, projection: dict[str, Any]) -> dict[str, Any]:
    carnet = racine / CARNET
    try:
        ancien = carnet.read_text(encoding="utf-8")
    except FileNotFoundError:
        ancien = textes.ENTETE
    marqueur = f"<!-- conclusion-labo:{cle} -->"
    if marqueur not in ancien:
        tete, marque, passages = ancien.partition(textes.MARQUE)
        if not marque:
            tete, passages = textes.ENTETE.partition(textes.MARQUE)[0], "\n" + ancien
        carnet.parent.mkdir(parents=True, exist_ok=True)
        provisoire = carnet.with_name(carnet.name + ".tmp")
        provisoire.write_text(tete + textes.MARQUE + "\n\n" + marqueur + "\n" + projection["passage"]
                              + "\n" + passages.lstrip("\n"), encoding="utf-8", newline="\n")
        provisoire.replace(carnet)
    bilan = projection["bilan"]
    _ecrire_json(espace / BILAN, bilan)
    return bilan


def conclure(racine: Path, espace: Path, *, domaines: Mapping[str, Sequence[Any]] | None = None,
             heure: Callable[[], str] | None = None, dire: Callable[[str], None] = print,
             reflechir: Callable[..., str | None] | None = None) -> dict[str, Any] | None:
    racine = Path(racine)
    verrou = (racine / MEMOIRE).with_suffix(".lock")
    verrou.parent.mkdir(parents=True, exist_ok=True)
    with SingleWriterFileLock(verrou):
        return _conclure_sous_verrou(racine, espace, domaines=domaines, heure=heure, dire=dire, reflechir=reflechir)


def _conclure_sous_verrou(racine: Path, espace: Path, *, domaines: Mapping[str, Sequence[Any]] | None = None,
                          heure: Callable[[], str] | None = None, dire: Callable[[str], None] = print,
                          reflechir: Callable[..., str | None] | None = None) -> dict[str, Any] | None:
    """Apres un lot : rend chaque essai a sa source, met a jour la memoire, ajoute un passage au carnet. Une seule fois
    par lot. Rend le bilan du lot, ou ``None`` s'il n'y a rien a conclure (lot non joue jusqu'au bout, deja conclu)."""
    racine, espace = Path(racine), Path(espace)
    if domaines is None:
        domaines, _tirage = moteur_du_labo()
    registre = lire_le_registre(espace)
    etat = _lire_etat_dict(espace / BILAN, nom="bilan du cerveau")
    conclus = sorted(_lots_conclus(espace))
    a_conclure = [lot for lot in registre if int(lot.get("lot") or 0) not in conclus]
    if not a_conclure:
        return None
    campagne = juge.campagne_de(espace, racine)
    essais = lire_la_campagne(campagne / "TRIALS.jsonl")
    lot = a_conclure[0]
    numero = int(lot["lot"])
    cle_lot = hashlib.sha256(f"{campagne.name}:{numero}".encode()).hexdigest()
    signature = _signature_lot(lot["choix"])
    memoire = _memoire_pour_conclusion(racine / MEMOIRE)
    recus = memoire.setdefault("conclusions_v2", {})
    deja = recus.get(cle_lot)
    if deja is not None:
        if deja["signature"] != signature:
            raise ValueError("PLAN_MODIFIE_APRES_CONCLUSION")
        projection = deja.get("projection")
        if projection is None:
            dire("   Cerveau : lot déjà appliqué, bilan absent au point de reprise.")
            return None
        bilan_repris = _projeter_conclusion(racine, espace, cle_lot, projection)
        del deja["projection"]
        _ecrire_json(racine / MEMOIRE, memoire)
        return bilan_repris
    joues = _essais_plannifies(lot["choix"], essais)
    if joues is None:
        dire("   Cerveau : résultats absents, doublons ou plan incohérent ; lot non conclu.")
        return None
    premier = min(int(c["indice"]) for c in lot["choix"])
    avant = _resume([e for e in essais if isinstance(e.get("sequence_index"), int) and e["sequence_index"] < premier])
    du_lot = _resume([e for _c, e in joues])
    # Qui a le mieux choisi se juge A TAILLE DE MISE EGALE (l'echelle de chaque niveau est mesuree sur toute la campagne).
    egales = dict(zip((e["sequence_index"] for e in essais), apprenant.notes_a_echelle_egale(essais, strates(domaines)), strict=True))
    plan = _lire_json(espace / LOT) or {}
    numero = int(lot["lot"])
    if lot.get("signature_plan") is not None and not _plan_concorde(plan, lot, campagne.name):
        raise LotNonMesurable("plan du lot a conclure absent ou different du registre")
    preuve_ia = dict(plan.get("ia") or {}) if plan.get("lot") == numero else {}
    comparaison = preuve_ia.get("comparaison")
    if isinstance(comparaison, dict):
        preuve_ia["comparaison"] = _bilan_comparaison(comparaison, joues)
    # Le moteur peut jouer un voisin. Le score reste dans TRAIN, mais ne mesure pas l'idee de l'IA.
    ia_mesurees = {
        choix["indice"] for choix, essai in joues
        if choix["source"] == "ia"
        and isinstance((proposition := choix.get("proposition")), Mapping) and proposition
        and isinstance((parametres := essai.get("parameters")), Mapping)
        and all(k in parametres and type(parametres[k]) is not bool and type(v) is not bool
                and parametres[k] == v for k, v in proposition.items())
    }
    non_mesurables = set(comparaison.get("indices", [])) if (
        isinstance(comparaison, dict) and preuve_ia["comparaison"]["etat"] == "NON_MESURABLE"
    ) else set()
    ia_mesurees.difference_update(non_mesurables)
    par_source = apprenant.bilan_des_sources([
        {"source": ("ia_comparaison_incomplete" if c["indice"] in non_mesurables else
                    "ia_non_exacte" if c["source"] == "ia" and c["indice"] not in ia_mesurees else c["source"]),
         "note": egales.get(c["indice"])} for c, _e in joues
    ])
    meilleur = _resume(essais)["meilleur_pb"]
    en_progres = (meilleur is not None and (avant["meilleur_pb"] is None or meilleur - avant["meilleur_pb"] >= PROGRES_MIN_PB))
    sans_progres = 0 if en_progres else int(etat.get("lots_sans_progres") or 0) + 1
    bilan = {"schema": SCHEMA, "lot": numero, "campagne": campagne.name[:16],
             "corpus": _dates_du_corpus(espace) or f"d'empreinte {campagne.name[:16]}",
             "heure": (heure or (lambda: time.strftime("%d/%m/%Y à %H:%M")))(),
             "conclu_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "essais_du_lot": len(joues), "par_source": par_source,
             "mediane_pb_du_lot": du_lot["mediane_pb"], "meilleur_pb_du_lot": du_lot["meilleur_pb"], "meilleur_pb": meilleur,
             "avant": avant, "lots_sans_progres": sans_progres, "progresse": sans_progres < PATIENCE,
             "ia": preuve_ia,
             "gels_positifs": [{"id": g["id"], "usd_par_jour": g["usd_par_jour"], "trades": g["trades"]}
                               for g in geler_les_positifs(racine, campagne.name, essais)],
             "filiation": filiation_des_gels(reglages_geles(racine), [c for c, _e in joues], numero)}
    # --- la memoire (chiffres), qui voyage avec le depot
    memoire.update(schema="hypersmart.labo_cerveau.memoire.v1", ecrit_le=bilan["conclu_le"],
                   a_lire="Ce que le labo a appris de ses essais. Ecrit par tools/labo_cerveau.py apres chaque lot. PAPER, aucun ordre reel. "
                          "Un progres ici est mesure sur les jours d'apprentissage : ce n'est pas une preuve de gain.")
    sources = memoire.setdefault("sources", {})
    for source in SOURCES:
        ancien, neuf = sources.get(source) or {}, par_source.get(source) or {}
        sources[source] = {"succes": round(OUBLI * float(ancien.get("succes") or 0.0) + int(neuf.get("dans_le_meilleur_quart") or 0), 4),
                           "essais": round(OUBLI * float(ancien.get("essais") or 0.0) + int(neuf.get("essais") or 0), 4)}
    fiche = memoire.setdefault("campagnes", {}).setdefault(campagne.name[:16], {"espace": str(espace), "lots": []})
    entree_lot = {cle: bilan[cle] for cle in ("lot", "conclu_le", "essais_du_lot", "par_source", "mediane_pb_du_lot",
                                             "meilleur_pb_du_lot", "meilleur_pb", "lots_sans_progres")}
    if isinstance(comparaison, dict):
        entree_lot["comparaison_ia"] = preuve_ia["comparaison"]
    fiche["lots"].append(entree_lot)
    fiche.update(essais=len(essais), meilleur_pb=meilleur, corpus=bilan["corpus"])
    lecons, ordre = _lecons(essais, domaines)
    memoire["lecons"] = lecons
    connus = {f["gel"] for f in memoire.get("filiation") or []}
    memoire["filiation"] = [*(memoire.get("filiation") or []), *(f for f in bilan["filiation"] if f["gel"] not in connus)]
    for g in bilan["gels_positifs"]:
        dire(f"   >>> GELÉ (positif, même minime) : {g['id']}, {g['usd_par_jour']:+.3f} $/jour sur {g['trades']} trades — "
             "jours d'apprentissage, pas une preuve.")
    for f in bilan["filiation"]:
        dire(f"   >>> Nouveau GEL {f['gel']} : voisin du gel {f['parent']} ({f['reglage']} {f['de']} → {f['a']}). "
             "Gel exploratoire : seuls les jours d'après prouvent.")
    notes_du_lot =[float(egales[c["indice"]]) for c, _e in joues if egales.get(c["indice"]) is not None]
    passees = (memoire.setdefault("ia", {}).setdefault("propositions", []))
    for choix, essai in joues:
        if choix["indice"] in ia_mesurees:
            passees.append({"lot": numero, "campagne": campagne.name, "conclusion_id": cle_lot,
                            "proposition": choix.get("proposition"), "note_pb": essai.get("note"),
                            "verdict": _verdict(egales.get(choix["indice"]), notes_du_lot)})
    memoire["ia"]["propositions"] = passees[-60:]
    memoire["ia"]["modele"] = (bilan["ia"] or {}).get("modele") or ia.MODELE
    # L'IA s'ecrit une lecon pour ses prochaines propositions (seulement si elle a eu des essais joues dans ce lot).
    ses_essais = [passee for passee in passees if passee.get("conclusion_id") == cle_lot]
    if ses_essais:
        noms_ia = list((bilan["ia"] or {}).get("reglages") or (ses_essais[0].get("proposition") or {}))
        try:
            lecon = (reflechir or lecon_de_l_ia)(verdicts=ses_essais, meilleurs=meilleurs_essais(essais, noms_ia, domaines),
                                                 mesures=lecons, dire=dire)
        except Exception as erreur:  # noqa: BLE001 - une note de l'IA n'est jamais une raison de perdre le bilan du lot
            lecon = None
            dire(f"   IA locale : sa note n'a pas pu être écrite ({type(erreur).__name__}).")
        if isinstance(lecon, Mapping):                # 4/12/2026 (n° 329) : leçon VÉRIFIÉE contre les mesures
            verdict = verifier_la_lecon(lecon, lecons)
            texte = str(lecon.get("lecon") or "").strip()[:300]
            if verdict["gardee"] and texte:
                bilan["ia_lecon"] = texte
                memoire["ia"]["lecons"] = [*(memoire["ia"].get("lecons") or []), {
                    "lot": numero, "lecon": texte, "verifiee": True,
                    "confirmees": [a["reglage"] for a in verdict["confirmees"]]}][-5:]
            elif texte:
                raison = ("contraire à la mesure : " + " ; ".join(
                    f"{a['reglage']}={a['valeur']} perd plus (médiane {a['mediane']:.1f} pb, meilleur groupe {a['meilleure']:.1f} pb)"
                    for a in verdict["contraires"])) if verdict["contraires"] else "aucune affirmation vérifiable par les mesures"
                bilan["ia_lecon_rejetee"] = {"lecon": texte, "raison": raison}
                memoire["ia"]["lecons_rejetees"] = [*(memoire["ia"].get("lecons_rejetees") or []),
                                                    {"lot": numero, "lecon": texte, "raison": raison}][-5:]
                dire(f"   IA locale : sa leçon est REJETÉE par le labo ({raison}).")
        elif lecon:
            bilan["ia_lecon"] = lecon
            memoire["ia"]["lecons"] = [*(memoire["ia"].get("lecons") or []), {"lot": numero, "lecon": lecon}][-5:]
    recus[cle_lot] = {
        "signature": signature,
        "projection": {
            "passage": textes.entree_du_carnet(bilan, lecons, ordre),
            "bilan": {**bilan, "lots_conclus": [*conclus, numero], "conclusion_id": cle_lot},
        },
    }
    # Le rapport reste avec les reçus locaux et seulement un lot conclu peut le transmettre.
    rapport = rapport_experimental.produire(campagne.name, numero, joues, preuve_ia.get("comparaison"),
                                             (preuve_ia.get("lecture_rapport") or {}).get("hypothese"))
    _ecrire_json(_fichier_rapport(espace, numero), rapport)
    # Un seul fichier atomique engage à la fois les chiffres et le reçu de reprise.
    _ecrire_json(racine / MEMOIRE, memoire)
    _projeter_conclusion(racine, espace, cle_lot, recus[cle_lot]["projection"])
    del recus[cle_lot]["projection"]
    _ecrire_json(racine / MEMOIRE, memoire)
    dire(f"   Cerveau : lot n° {numero} conclu. Un trade rapporte {textes.pb(du_lot['mediane_pb'])} après frais (médiane du lot), "
         f"meilleur réglage {textes.pb(meilleur)}. Carnet : {CARNET}")
    return bilan


# ====================================================================================== la commande
def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Le cerveau du labo : il compose un lot d'apres les essais passes, puis ecrit ce qu'il a appris.")
    ap.add_argument("action", choices=("preparer", "conclure"))
    ap.add_argument("--espace", type=Path, required=True, help="le dossier du rejeu (celui du manifeste)")
    ap.add_argument("--root", type=Path, default=RACINE)
    ap.add_argument("--taille", type=int, default=64)
    ap.add_argument("--sans-ia", action="store_true", help="composer sans allumer l'IA locale")
    ap.add_argument("--a-blanc", action="store_true", help="montrer le lot sans rien ecrire")
    a = ap.parse_args(argv)
    if a.action == "conclure":
        bilan = conclure(a.root, a.espace)
        print("Rien à conclure." if bilan is None else json.dumps({cle: bilan[cle] for cle in ("lot", "essais_du_lot", "mediane_pb_du_lot",
                                                                                               "meilleur_pb", "lots_sans_progres")}, ensure_ascii=False))
        return 0 if bilan is not None else 3
    plan = preparer(a.root, a.espace, taille=a.taille, ecrire=not a.a_blanc, sans_ia=a.sans_ia)
    if plan is None:
        print("Aucun lot composé.")
        return 3
    if a.a_blanc:
        print(json.dumps({"lot": plan["lot"], "parts": plan["parts"], "quota_hypothese": plan["quota_hypothese"], "ia": plan["ia"],
                          "premier_indice": plan["premier_indice"], "dernier_indice": plan["choix"][-1]["indice"]}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
