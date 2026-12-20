"""ÉTAPE 3ter DU CERTIFICATEUR : déposer dans le coffre les données DÉRIVÉES dont le labo a besoin (4/12/2026).

DEMANDE DE FLORENT, le 4/12/2026 : « Toutes les données du dépôt doivent passer par le certificateur afin d'être
déposées correctement dans le coffre fort » ; « Le certificateur est l'outil maître des données qui vont dans le coffre
il doit s'occuper de toutes les données. C'est pour cela que j'ai voulu intégrer au certificateur le fichier rattrapage
cmd et alinasync. Car tout ça sont des données tout doit être parfait. »

AVANT : les outils du labo écrivaient eux-mêmes, HORS du coffre (``runtime/research_lab/``), les barres à la minute
tirées du coffre (magasin de barres), l'historique externe en barres, le funding horaire et le cache du banc.
MAINTENANT : seule cette étape du Certificateur les dépose, SOUS SON VERROU, dans ``runtime/coffre_certifie/derives/``,
et écrit ``DERIVES_INDEX.json`` (ce qu'il y a, d'où ça vient, qui le lit) ; le catalogue du labo (étape 4) inscrit le
tiroir DERIVES. Le labo ne fait plus que LIRE. Tout est dérivé et reconstructible depuis le coffre ; rien n'est effacé :
les anciens dossiers sont ADOPTÉS (déplacés tels quels, sur le même disque), jamais écrasés.

    python tools/coffre_derives.py --root . [--budget-s 2700]
Codes : 0 fait ou budget atteint (la suite au passage suivant) ; 2 un autre écrivain tient le coffre.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

COFFRE = Path("runtime") / "coffre_certifie"
DERIVES = COFFRE / "derives"
INDEX = DERIVES / "DERIVES_INDEX.json"
VERROU = Path("runtime") / "data" / "coffre_certificateur.lock"
#: 5/12/2026 (« une passe complète [...] sans rien oublier ») : appelé par le Certificateur avec --jusqu-au-bout, chaque
#: producteur va jusqu'à sa fin ; ce plafond d'une semaine n'est qu'un garde-fou contre une panne.
JUSQU_AU_BOUT_S = 7 * 24 * 3600.0
ANCIEN_LABO = Path("runtime") / "research_lab"
#: Les anciens emplacements, DANS CET ORDRE (les sous-dossiers externes d'abord, puis le reste du magasin).
ANCIENS: tuple[tuple[Path, Path], ...] = (
    (ANCIEN_LABO / "magasin_barres" / "flux_externe_cryptohftdata", DERIVES / "externe_cryptohftdata" / "barres_jour"),
    (ANCIEN_LABO / "magasin_barres" / "flux_externe_cryptohftdata_par_marche", DERIVES / "externe_cryptohftdata" / "barres_par_marche"),
    (ANCIEN_LABO / "magasin_barres" / "funding_horaire.npz", DERIVES / "funding" / "funding_horaire.npz"),
    (ANCIEN_LABO / "magasin_barres", DERIVES / "magasin_barres"),
    (ANCIEN_LABO / "banc_hypotheses" / "CACHE_MINUTES.npz", DERIVES / "banc_hypotheses" / "CACHE_MINUTES.npz"),
    (ANCIEN_LABO / "banc_hypotheses" / "CACHE_MANIFESTE.json", DERIVES / "banc_hypotheses" / "CACHE_MANIFESTE.json"),
)
TIROIRS = {
    "magasin_barres": {"origine": "ALINA (dérivé du coffre LOCAL)",
                       "source": "familles bbo, trades_marche, asset_ctx, venue_dispersion, micro_bbo, book_l2, snapshot, "
                                 "leader_orders, vault_ledger",
                       "lecteur": "tools/magasin_barres.py : charger_flux, charger_carnet, charger_etats, charger_secondes, "
                                  "charger_evenements"},
    "externe_cryptohftdata": {"origine": "EXTERNE (dérivé de CryptoHFTData, jamais SAFE, jamais un historique reçu)",
                              "source": "tiroir EXTERNE : cryptohftdata/hyperliquid_futures/trades",
                              "lecteur": "tools/banc_externe.py : series_externes, jours_externes"},
    "funding": {"origine": "ALINA (dérivé du coffre LOCAL)", "source": "famille funding_history",
                "lecteur": "tools/magasin_externe.py : funding_horaire"},
    "banc_hypotheses": {"origine": "ALINA (dérivé du coffre LOCAL)",
                        "source": "magasin_barres : cotations Hyperliquid, flux d'ordres, funding prévu et prime",
                        "lecteur": "tools/banc_des_hypotheses.py : charger_le_cache"},
}
MAX_PAR_FAMILLE = 80
MEMOIRE_MIN_GO = 3.0


def _ecrire_json(chemin: Path, contenu: Any) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_name(chemin.name + ".tmp")
    tmp.write_text(json.dumps(contenu, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(chemin)


def adopter_les_anciens(racine: Path, *, dire: Callable[[str], None] = print) -> dict[str, list[str]]:
    """Déplace (même disque, sans copie ni effacement) chaque ancien emplacement vers le coffre s'il n'y est pas déjà ;
    un ancien emplacement dont le coffre a déjà l'équivalent est LAISSÉ tel quel et signalé (jamais écrasé)."""
    bilan: dict[str, list[str]] = {"adoptes": [], "laisses": []}
    for ancien, nouveau in ANCIENS:
        source, cible = racine / ancien, racine / nouveau
        if not source.exists():
            continue
        if cible.exists():
            bilan["laisses"].append(f"{ancien.as_posix()} (le coffre a déjà {nouveau.as_posix()})")
            continue
        cible.parent.mkdir(parents=True, exist_ok=True)
        try:
            source.replace(cible)
        except OSError as erreur:                    # un fichier ouvert ailleurs : on réessaiera au passage suivant
            bilan["laisses"].append(f"{ancien.as_posix()} ({type(erreur).__name__})")
            continue
        bilan["adoptes"].append(f"{ancien.as_posix()} -> {nouveau.as_posix()}")
        if source.parent == racine / ANCIEN_LABO:
            (racine / ANCIEN_LABO / f"{source.name}_DEPLACE_DANS_LE_COFFRE.txt").write_text(
                f"{time.strftime('%d/%m/%Y %H:%M')} : déplacé dans le coffre par le Certificateur ({nouveau.as_posix()}).\n"
                "Toutes les données passent par le Certificateur (demande de Florent du 4/12/2026).\n", encoding="utf-8")
    for ligne in bilan["adoptes"]:
        dire(f"   adopté dans le coffre : {ligne}")
    for ligne in bilan["laisses"]:
        dire(f"   [ATTENTION] laissé en place : {ligne}")
    return bilan


def ecrire_l_index(racine: Path, *, statut: str = "INCONNU",
                   incomplets: Sequence[dict[str, str]] = ()) -> dict[str, Any]:
    """``DERIVES_INDEX.json`` : pour chaque tiroir dérivé, d'où il vient, combien de fichiers et d'octets, qui le lit."""
    tiroirs: dict[str, Any] = {}
    base = racine / DERIVES
    for dossier in sorted(p for p in base.iterdir() if p.is_dir()) if base.is_dir() else []:
        tous = [f for f in dossier.rglob("*") if f.is_file() and ".tmp" not in f.name]
        recus = [f for f in tous if f.name.endswith(".receipt.json")]
        fichiers = [f for f in tous if f not in recus]
        tiroirs[dossier.name] = {**TIROIRS.get(dossier.name, {"origine": "INCONNUE", "source": "?", "lecteur": "?"}),
                                 "fichiers": len(fichiers), "octets": sum(f.stat().st_size for f in fichiers),
                                 "recus": len(recus), "octets_recus": sum(f.stat().st_size for f in recus)}
    contenu = {"schema": "hypersmart.coffre_derives.v1", "genere_ms": int(time.time() * 1000),
               "statut": statut, "incomplets": list(incomplets),
               "regle": "Données dérivées et reconstructibles depuis le coffre, déposées par le Certificateur seul "
                        "(étape 3ter) ; le labo les lit, il n'y écrit jamais. Origine EXTERNE jamais mélangée à ALINA.",
               "tiroirs": tiroirs}
    _ecrire_json(racine / INDEX, contenu)
    return contenu


def _trouver_incomplets(resultat: Any, chemin: str = "") -> list[dict[str, str]]:
    """Détecte les échecs et reports imbriqués sans confondre compteur de progrès et couverture complète."""
    trouves: list[dict[str, str]] = []
    if isinstance(resultat, dict):
        arret = resultat.get("arret")
        if arret:
            trouves.append({"etape": chemin or "producteur", "raison": str(arret)})
        statut = resultat.get("statut")
        if statut is not None and str(statut).upper() not in {"TERMINE", "OK", "COMPLET"}:
            trouves.append({"etape": chemin or "producteur", "raison": f"statut producteur {statut}"})
        if "shards" in resultat:
            try:
                visites = int(resultat.get("nouveaux", 0)) + int(resultat.get("deja_faits", 0))
                attendus = int(resultat["shards"])
            except (TypeError, ValueError):
                trouves.append({"etape": chemin or "producteur", "raison": "compteurs de shards invalides"})
            else:
                if visites < attendus:
                    trouves.append({"etape": chemin or "producteur",
                                    "raison": f"sorties certifiées {visites}/{attendus}"})
        for cle, valeur in resultat.items():
            if isinstance(valeur, (dict, list, tuple)):
                trouves.extend(_trouver_incomplets(valeur, f"{chemin}.{cle}" if chemin else str(cle)))
            elif isinstance(valeur, str) and any(m in valeur.casefold() for m in ("échec", "echec", "erreur", "budget atteint", "au passage suivant")):
                trouves.append({"etape": f"{chemin}.{cle}" if chemin else str(cle), "raison": valeur})
    elif isinstance(resultat, (list, tuple)):
        for indice, valeur in enumerate(resultat):
            trouves.extend(_trouver_incomplets(valeur, f"{chemin}[{indice}]"))
    elif isinstance(resultat, str) and any(m in resultat.casefold() for m in ("échec", "echec", "erreur", "budget atteint", "au passage suivant")):
        trouves.append({"etape": chemin or "producteur", "raison": resultat})
    return trouves


def producteurs_du_certificateur(budget_fin: float, maximum: int | None = MAX_PAR_FAMILLE,
                                 ) -> list[tuple[str, Callable[[Path, Callable[[str], None]], Any]]]:
    """Ce que l'étape produit, dans l'ordre, chacun incrémental et borné ; la mémoire et le budget passent d'abord.
    ``maximum`` : fichiers neufs par famille et par passage ; ``None`` pour la passe « jusqu'au bout » du Certificateur."""
    import magasin_barres as mb
    import magasin_externe as mx

    def nos_barres(racine: Path, dire: Callable[[str], None]) -> dict[str, Any]:
        bilans: dict[str, Any] = {}
        travaux = [("cotations (bbo)", lambda: mb.produire_carnet(racine, famille="bbo", memoire_min_go=MEMOIRE_MIN_GO, maximum=maximum)),
                   ("flux d'ordres", lambda: mb.produire_flux(racine, memoire_min_go=MEMOIRE_MIN_GO, maximum=maximum)),
                   ("funding prévu et prime", lambda: mb.produire_etats(racine, "asset_ctx", memoire_min_go=MEMOIRE_MIN_GO,
                                                                         maximum=maximum)),
                   ("écart avec Binance", lambda: mb.produire_etats(racine, "venue_dispersion", memoire_min_go=MEMOIRE_MIN_GO,
                                                                     maximum=maximum)),
                   ("cotations à la seconde", lambda: mb.produire_secondes(racine, memoire_min_go=MEMOIRE_MIN_GO, maximum=maximum))]
        travaux += [(f"événements {b}", (lambda b=b: mb.produire_evenements(racine, b, memoire_min_go=MEMOIRE_MIN_GO,
                                                                              maximum=maximum)))
                    for b in ("carnet_signal", "ordres_leaders", "positions_vaults", "mouvements_vaults")]
        for nom, faire in travaux:
            if time.monotonic() > budget_fin:
                bilans[nom] = "budget atteint : au passage suivant"
                continue
            bilan = faire()
            bilans[nom] = {k: v for k, v in bilan.items() if not isinstance(v, (list, dict))}
            dire(f"   {nom} : {bilan.get('nouveaux', 0)} fichier(s) neuf(s) rangé(s)" + (f" ; {bilan['arret']}" if bilan.get("arret") else ""))
        return bilans

    def historique_externe(racine: Path, dire: Callable[[str], None]) -> dict[str, Any]:
        bilan = mx.produire(racine, dire=dire)
        resume = {k: v for k, v in bilan.items() if not isinstance(v, (list, dict))}
        if not bilan.get("arret") and time.monotonic() < budget_fin:
            resume["regroupement"] = mx.regrouper_par_marche(racine, dire=dire)
        dire(f"   historique externe : {bilan['nouveaux']} jour(s) neuf(s), {bilan['deja_faits']} déjà rangé(s)")
        return resume

    def funding(racine: Path, dire: Callable[[str], None]) -> dict[str, Any]:
        n = len(mx.funding_horaire(racine))
        dire(f"   funding horaire réel : {n} marchés")
        return {"marches": n}

    def cache_du_banc(racine: Path, dire: Callable[[str], None]) -> dict[str, Any]:
        import banc_des_hypotheses as banc

        return {"cache": str(banc.construire_le_cache(racine, dire))}

    def meilleur_prix_des_places(racine: Path, dire: Callable[[str], None]) -> dict[str, Any]:
        # 17/12/2026 (Florent : « il faut que le labo télécharge les ticks ») : le meilleur prix de Binance, Bybit et
        # Bitget, reconstruit depuis leurs carnets CryptoHFTData compactés ; rangé dans le coffre EXTERNE (dépôt privé).
        import meilleur_prix_des_places as mp

        bilan = mp.produire(racine, dire=dire, budget_fin=budget_fin, maximum=maximum)
        dire(f"   meilleur prix des places : {bilan['nouveaux']} jour(s) neuf(s), {bilan['deja_faits']} déjà fait(s)")
        return {**{k: v for k, v in bilan.items() if k != "refus"}, "refus": bilan["refus"][:20]}

    return [("barres de nos fragments", nos_barres), ("historique externe en barres", historique_externe),
            ("funding horaire", funding), ("cache du banc des hypothèses", cache_du_banc),
            ("meilleur prix des places (carnets CryptoHFTData)", meilleur_prix_des_places)]


def deposer(racine: Path, *, producteurs: Sequence[tuple[str, Callable[[Path, Callable[[str], None]], Any]]] | None = None,
            budget_s: float = 2700.0, jusqu_au_bout: bool = False,
            dire: Callable[[str], None] = print) -> dict[str, Any]:
    """L'étape entière, sous le verrou du Certificateur : adopter les anciens emplacements, produire, écrire l'index.
    Un producteur en échec n'arrête pas les autres ; il est dit et repris au passage suivant.
    12/12/2026 : ``jusqu_au_bout`` (la passe complète du Certificateur) ne plafonne plus les fichiers neufs par famille :
    80 par passage laissaient le magasin des cotations du labo à 910 fragments bbo sur ~6 800 (8 jours sur ~45), pour
    300 à 500 neufs par jour. La garde de mémoire reste : sous ``MEMOIRE_MIN_GO``, la suite est reprise au passage suivant."""
    from hl_observer.ops import verrou_pid

    obtenu, explication = verrou_pid.prendre(racine / VERROU, quoi="le certificateur (étape des données dérivées)")
    if not obtenu:
        dire(f"[VERROU] {explication}")
        return {"statut": "VERROU_PRIS", "explication": explication}
    debut = time.monotonic()
    incomplets: list[dict[str, str]] = []
    bilan: dict[str, Any] = {"statut": "EN_COURS", "etapes": {}, "incomplets": incomplets}
    try:
        ecrire_l_index(racine, statut="EN_COURS", incomplets=[{"etape": "certificateur", "raison": "passe en cours"}])
        bilan["adoption"] = adopter_les_anciens(racine, dire=dire)
        if bilan["adoption"].get("laisses"):
            incomplets.append({"etape": "adoption", "raison": "anciens dérivés non adoptés : conflit de destination"})
        for nom, faire in (producteurs if producteurs is not None else producteurs_du_certificateur(
                debut + budget_s, maximum=None if jusqu_au_bout else MAX_PAR_FAMILLE)):
            if time.monotonic() - debut > budget_s:
                bilan["statut"] = "BUDGET_ATTEINT"
                bilan["etapes"][nom] = "au passage suivant"
                incomplets.append({"etape": nom, "raison": "budget atteint avant exécution"})
                continue
            dire(f"-- {nom}")
            try:
                bilan["etapes"][nom] = faire(racine, dire)
            except Exception as erreur:  # noqa: BLE001 - un producteur en échec n'empêche pas les autres
                bilan["etapes"][nom] = f"ÉCHEC {type(erreur).__name__}: {erreur}"
                incomplets.append({"etape": nom, "raison": bilan["etapes"][nom]})
                dire(f"   [AVERTISSEMENT] {nom} : {type(erreur).__name__} — repris au passage suivant")
        for nom, resultat in bilan["etapes"].items():
            incomplets.extend(_trouver_incomplets(resultat, nom))
        uniques = {(item["etape"], item["raison"]): item for item in incomplets}
        incomplets = list(uniques.values())
        bilan["statut"] = "INCOMPLET" if incomplets else "TERMINE"
        bilan["incomplets"] = incomplets
        index = ecrire_l_index(racine, statut=bilan["statut"], incomplets=incomplets)
        bilan["index"] = {nom: {"fichiers": t["fichiers"], "octets": t["octets"]}
                          for nom, t in index["tiroirs"].items()}
        bilan["duree_s"] = round(time.monotonic() - debut, 1)
    finally:
        verrou_pid.rendre(racine / VERROU)
    with contextlib.suppress(OSError):
        _ecrire_json(racine / DERIVES / "DERNIER_PASSAGE.json", {**bilan, "a": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    return bilan


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Étape 3ter du Certificateur : données dérivées du labo déposées dans le coffre.")
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--budget-s", type=float, default=2700.0)
    p.add_argument("--jusqu-au-bout", action="store_true", help="passe complète du Certificateur : aucune coupure à 45 min")
    args = p.parse_args(argv)
    with contextlib.suppress(Exception):
        import psutil

        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if hasattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS") else 10)
    budget_s = JUSQU_AU_BOUT_S if args.jusqu_au_bout else args.budget_s
    bilan = deposer(Path(args.root), budget_s=budget_s, jusqu_au_bout=args.jusqu_au_bout, dire=lambda t: print(t, flush=True))
    print(f"Données dérivées : {bilan['statut']}" + (f" en {bilan.get('duree_s')} s" if bilan.get("duree_s") else ""), flush=True)
    return 0 if bilan["statut"] == "TERMINE" else 2


if __name__ == "__main__":
    sys.exit(main())
