"""Juge une hypothese PRE-ENREGISTREE sur les essais TRAIN d'une campagne du labo (1/12/2026). PAPER, lecture seule.

POURQUOI. Les 12 610 essais du labo sur le corpus du 13 au 18/11 montrent une seule region a mediane positive : duree
de detention de 15 a 30 minutes ET carnet penchant dans le sens du trade. Cette region a ete lue APRES COUP : elle ne
vaut rien tant qu'elle n'est pas rejouee sur des jours qu'elle n'a jamais vus. L'hypothese et son critere ont ete ecrits
dans la feuille de route le 1/12/2026 a 22 h 48, AVANT tout resultat du rejeu de replication. Cet outil applique ce
critere, tel quel, aux essais que le moteur enregistre (``TRIALS.jsonl``), et ajoute son jugement au journal du rejeu.

CE QU'IL NE FAIT PAS. Il ne lance aucun essai, ne touche a aucune periode gardee intacte, et ne gele rien : une region
repliquee sur TRAIN n'est pas une preuve, seulement le droit de geler un candidat exploratoire puis d'ouvrir l'OOS.
Trop peu d'essais n'est ni une replication ni une refutation : c'est MORE_DATA.

    python tools/replication_region_essais.py --espace runtime/labo_deux_phases_<date>
    python tools/replication_region_essais.py --campagne <dossier de campagne> --espace <dossier ou ecrire>
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
SCHEMA = "hypersmart.replication_region.v1"
JOURNAL = "REPLICATION_REGION.jsonl"

#: L'hypothese et son critere, ecrits AVANT le resultat. Verrouilles par ``tests/test_replication_region_essais.py``.
HYPOTHESE: dict[str, Any] = {
    "nom": "COPY_VAULT_DUREE_LONGUE_ET_CARNET_FAVORABLE",
    "pre_enregistree_le": "2026-12-01T22:48+01:00",
    "source": "docs/audit/AVANCEMENT_OBJECTIF.md",
    "mesure": "daily_mean_usd_per_active_day (USD par jour actif TRAIN, capital PAPER 100)",
    # Region R : les trois conditions a la fois.
    "durees_ms": (900_000, 1_800_000, 3_600_000),
    "desequilibre_min": 0.2,
    "stop_min_bps": 90.0,
    # Temoins : T1 = memes durees, carnet CONTRE le trade ; T2 = durees courtes, quelles que soient les autres.
    "durees_courtes_max_ms": 300_000,
    # Un essai compte s'il a ferme au moins ce nombre de trades.
    "trades_min": 10,
    # Criteres de replication.
    "essais_min": 30,
    "jours_actifs_min": 6,
}


#: AMENDEMENT DU 2/12/2026, ecrit AVANT le premier essai choisi. Depuis ce jour le labo choisit une partie de ses essais
#: d'apres les resultats passes (``tools/labo_cerveau.py`` : apprenant statistique, IA locale). L'hypothese se juge sur
#: des essais tires SANS regarder les resultats : un essai choisi parce qu'il ressemble aux bons ferait monter la mediane
#: de sa region. Le cerveau tient, dans le dossier du rejeu, le registre de ses choix ; ce juge en ecarte les essais.
AMENDEMENT = "2026-12-02 : les essais choisis d'apres les resultats passes (apprenant, IA) sont exclus du jugement"
REGISTRE_DES_CHOIX = "CERVEAU_CHOIX.jsonl"
#: Les sources qui ne regardent pas les resultats : un tirage au hasard, et la region R prise dans l'ordre de la suite.
#: Toute autre source, meme inconnue, est tenue pour un choix : dans le doute, l'essai est exclu.
SOURCES_SANS_REGARD = frozenset({"hasard", "hypothese"})


def _nombre(valeur: Any) -> float | None:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return None
    return float(valeur)


def indices_choisis(espace: Path) -> set[int]:
    """Les points de la suite choisis D'APRES LES RESULTATS dans ce rejeu. Registre absent : aucun (tous les essais
    viennent de la suite du moteur). Registre illisible : ``ValueError`` -- on ne juge pas sans savoir lesquels."""
    fichier = Path(espace) / REGISTRE_DES_CHOIX
    if not fichier.exists():
        return set()
    choisis: set[int] = set()
    for ligne in fichier.read_text(encoding="utf-8").splitlines():
        if not ligne.strip():
            continue
        try:
            for choix in json.loads(ligne)["choix"]:
                if str(choix.get("source")) not in SOURCES_SANS_REGARD:
                    choisis.add(int(choix["indice"]))
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f"registre des choix illisible : {type(exc).__name__}") from exc
    return choisis


def region(parametres: Mapping[str, Any]) -> str | None:
    """``"R"``, ``"T1"``, ``"T2"`` ou ``None`` : a quel groupe pre-enregistre appartient ce jeu de parametres."""
    duree = _nombre(parametres.get("horizon_ms"))
    if duree is None:
        return None
    if duree <= HYPOTHESE["durees_courtes_max_ms"]:
        return "T2"
    if duree not in HYPOTHESE["durees_ms"]:
        return None
    desequilibre = _nombre(parametres.get("signed_depth_imbalance_minimum"))
    stop = _nombre(parametres.get("stop_loss_bps"))
    if desequilibre is None:
        return None
    if desequilibre < 0:
        return "T1"
    if desequilibre >= HYPOTHESE["desequilibre_min"] and stop is not None and stop >= HYPOTHESE["stop_min_bps"]:
        return "R"
    return None


def mesurer(essais: Iterable[Mapping[str, Any]], *, exclus: Iterable[int] = ()) -> dict[str, Any]:
    """Par groupe : nombre d'essais retenus, mediane, part d'essais positifs, mediane des jours actifs. ``exclus`` :
    les points de la suite choisis d'apres les resultats (``indices_choisis``) ; ils ne jugent pas l'hypothese."""
    moyennes: dict[str, list[float]] = {"R": [], "T1": [], "T2": []}
    jours: dict[str, list[int]] = {"R": [], "T1": [], "T2": []}
    choisis = frozenset(exclus)
    lus = retenus = ecartes = 0
    for essai in essais:
        lus += 1
        if choisis and essai.get("sequence_index") in choisis:
            ecartes += 1
            continue
        moyenne = _nombre(essai.get("daily_mean_usd_per_active_day"))
        trades = _nombre(essai.get("closed_trade_count")) or 0
        if moyenne is None or trades < HYPOTHESE["trades_min"]:
            continue
        retenus += 1
        parametres = essai.get("parameters")
        groupe = region(parametres) if isinstance(parametres, Mapping) else None
        if groupe is None:
            continue
        moyennes[groupe].append(moyenne)
        jours[groupe].append(int(_nombre(essai.get("active_day_count")) or 0))
    sortie: dict[str, Any] = {"essais_lus": lus, "essais_retenus": retenus, "essais_exclus": ecartes}
    for groupe, valeurs in moyennes.items():
        sortie[groupe] = {
            "essais": len(valeurs),
            "mediane": statistics.median(valeurs) if valeurs else None,
            "part_positive": (sum(1 for v in valeurs if v > 0) / len(valeurs)) if valeurs else None,
            "jours_actifs_medians": statistics.median(jours[groupe]) if valeurs else None,
        }
    return sortie


def profil_par_duree(essais: Iterable[Mapping[str, Any]], *, exclus: Iterable[int] = ()) -> list[dict[str, Any]]:
    """DESCRIPTIF : par duree de detention, mediane et part d'essais positifs parmi les essais retenus. Ne juge rien.
    Memes essais que le jugement : ceux de ``exclus`` (choisis d'apres les resultats) n'y sont pas."""
    par: dict[int, list[tuple[float, int]]] = {}
    choisis = frozenset(exclus)
    for essai in essais:
        if choisis and essai.get("sequence_index") in choisis:
            continue
        moyenne = _nombre(essai.get("daily_mean_usd_per_active_day"))
        trades = _nombre(essai.get("closed_trade_count")) or 0
        parametres = essai.get("parameters")
        duree = _nombre(parametres.get("horizon_ms")) if isinstance(parametres, Mapping) else None
        if moyenne is None or duree is None or trades < HYPOTHESE["trades_min"]:
            continue
        par.setdefault(int(duree), []).append((moyenne, int(trades)))
    return [{"duree_s": duree // 1000, "essais": len(v), "mediane": statistics.median(m for m, _ in v),
             "part_positive": sum(1 for m, _ in v if m > 0) / len(v),
             "trades_medians": statistics.median(n for _, n in v)} for duree, v in sorted(par.items())]


def juger(mesure: Mapping[str, Any]) -> dict[str, Any]:
    """Applique le critere pre-enregistre. Un critere non mesurable vaut ``None``, jamais vrai."""
    r, t1, t2 = mesure["R"], mesure["T1"], mesure["T2"]
    mediane = r["mediane"]
    temoins = None
    if mediane is not None and t1["mediane"] is not None and t2["mediane"] is not None:
        temoins = mediane > t1["mediane"] and mediane > t2["mediane"]
    criteres: dict[str, bool | None] = {
        "assez_d_essais": r["essais"] >= HYPOTHESE["essais_min"],
        "mediane_positive": (mediane > 0) if mediane is not None else None,
        "majorite_positive": (r["part_positive"] >= 0.5) if r["part_positive"] is not None else None,
        "bat_les_temoins": temoins,
        "assez_de_jours_actifs": (r["jours_actifs_medians"] >= HYPOTHESE["jours_actifs_min"])
        if r["jours_actifs_medians"] is not None else None,
    }
    manques = [nom for nom, tenu in criteres.items() if tenu is False]
    if not criteres["assez_d_essais"]:
        verdict = "TROP_PEU_D_ESSAIS"          # MORE_DATA : ni replication, ni refutation
    elif manques:
        verdict = "NON_REPLIQUEE"
    elif temoins is None:
        verdict = "TEMOINS_ABSENTS"            # MORE_DATA : la comparaison n'est pas mesurable
    else:
        verdict = "REPLIQUEE"
    return {"verdict": verdict, "criteres": criteres, "criteres_manques": manques}


def lire_essais(chemin: Path) -> Iterator[dict[str, Any]]:
    """Les essais d'un ``TRIALS.jsonl``, un par un : le journal de la campagne du 19/11 pesait 99 Mo."""
    with chemin.open("r", encoding="utf-8") as flux:
        for ligne in flux:
            ligne = ligne.strip()
            if not ligne:
                continue
            try:
                essai = json.loads(ligne)
            except ValueError:
                continue
            if isinstance(essai, dict):
                yield essai


def campagne_de(espace: Path, racine: Path = RACINE) -> Path:
    """Le dossier de campagne du moteur pour ce rejeu, d'apres l'empreinte de selection de SON manifeste."""
    manifeste = json.loads((espace / "SAFE_INPUT_MANIFEST.json").read_text(encoding="utf-8"))
    return racine / "runtime" / "codex_research" / "copy_vault_continuous_lab" / str(manifeste["selection_digest"])


def _resume(mesure: Mapping[str, Any], verdict: Mapping[str, Any]) -> str:
    def ligne(nom: str, titre: str) -> str:
        g = mesure[nom]
        if not g["essais"]:
            return f"   {titre:<46} aucun essai"
        return (f"   {titre:<46} {g['essais']:>5} essais | mediane {g['mediane']:+.3f} USD/jour actif | "
                f"positifs {g['part_positive']:.0%} | jours actifs (mediane) {g['jours_actifs_medians']}")

    lignes = [f"  Essais lus : {mesure['essais_lus']} | retenus (>= {HYPOTHESE['trades_min']} trades) : {mesure['essais_retenus']}",
              ligne("R", "R  duree longue, carnet favorable, stop large"),
              ligne("T1", "T1 memes durees, carnet contre le trade"),
              ligne("T2", "T2 durees courtes (<= 5 min)"),
              f"  VERDICT : {verdict['verdict']}"]
    if verdict["criteres_manques"]:
        lignes.append(f"  Criteres manques : {', '.join(verdict['criteres_manques'])}")
    if verdict["verdict"] == "REPLIQUEE":
        lignes.append("  Ce n'est PAS une preuve : seulement le droit de geler un candidat exploratoire, puis d'ouvrir l'OOS.")
    return "\n".join(lignes)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--espace", type=Path, required=True, help="dossier du rejeu : le jugement y est ajoute")
    ap.add_argument("--campagne", type=Path, default=None,
                    help="dossier de campagne du moteur (defaut : celui de l'empreinte du manifeste du rejeu)")
    ap.add_argument("--root", type=Path, default=RACINE)
    a = ap.parse_args(argv)
    try:
        campagne = a.campagne if a.campagne is not None else campagne_de(a.espace, a.root)
    except (OSError, ValueError, KeyError) as exc:
        print(f"[MORE_DATA] Manifeste du rejeu illisible ({type(exc).__name__}) : la phase 2 n'a pas encore tourne.")
        return 3
    essais = campagne / "TRIALS.jsonl"
    if not essais.exists():
        print(f"[MORE_DATA] Aucun essai enregistre : {essais}")
        return 3
    try:
        exclus = indices_choisis(a.espace)
    except (OSError, ValueError) as exc:
        print(f"[MORE_DATA] Registre des essais choisis illisible ({type(exc).__name__}) : je ne juge pas sans savoir "
              "quels essais ont ete choisis d'apres les resultats.")
        return 3
    mesure = mesurer(lire_essais(essais), exclus=exclus)
    verdict = juger(mesure)
    profil = profil_par_duree(lire_essais(essais), exclus=exclus)
    a.espace.mkdir(parents=True, exist_ok=True)
    with (a.espace / JOURNAL).open("a", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps({
            "schema": SCHEMA, "juge_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "campagne": str(campagne),
            "hypothese": HYPOTHESE, "amendement": AMENDEMENT, "mesure": mesure, "verdict": verdict,
            "profil_par_duree": profil, "paper_read_only": True, "real_execution": False,
        }, ensure_ascii=False, sort_keys=True) + "\n")
    print(f"=== {HYPOTHESE['nom']} (pre-enregistree le {HYPOTHESE['pre_enregistree_le']}) ===")
    if mesure["essais_exclus"]:
        print(f"  {mesure['essais_exclus']} essais choisis d'apres les resultats passes (apprenant, IA) : exclus du jugement.")
    print(_resume(mesure, verdict))
    if profil:
        print("  Profil par duree de detention (descriptif, tous les essais retenus) :")
        for ligne in profil:
            print(f"     {ligne['duree_s']:>5} s : {ligne['essais']:>5} essais | mediane {ligne['mediane']:+.3f} USD/jour actif | "
                  f"positifs {ligne['part_positive']:.0%} | trades (mediane) {ligne['trades_medians']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
