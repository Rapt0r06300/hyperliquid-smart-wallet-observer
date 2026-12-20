"""Le labo en DEUX PHASES : chaque tranche prepare, une seule passe explore.

LE PROBLEME QUE CECI RESOUT. Le corpus causal exploitable fait six journees. Les charger d'un seul
coup demande environ 52 Go : impossible. Les decouper en tranches tient en memoire (~2,5 Go par
tranche), mais une tranche de quatre heures ne permet pas un decoupage TRAIN/OOS valide : le labo
rend `TEMPORAL_SPLIT_INVALID_AFTER_PURGE` et n'essaie **aucun** candidat. Decouper et explorer dans
le meme mouvement est donc une impasse, quelle que soit la taille des tranches.

LA SORTIE. On separe ce qui se decoupe de ce qui ne se decoupe pas :

  * **Phase 1, par tranche** : reconstruire les cycles du leader, en tirer les metaordres, et ne
    garder des carnets QUE ceux qui peuvent servir -- ceux qui tombent dans la fenetre causale d'un
    signal. C'est la toute l'economie : un carnet qui n'est pas a portee d'un signal ne sera jamais
    lu par l'alignement, donc il n'a aucune raison de traverser la phase 2. Chaque tranche ecrit
    son resultat sur disque avec un manifeste.
  * **Phase 2, une seule fois** : relire les tranches preparees, fusionner, et laisser le labo
    aligner, decouper TRAIN/OOS et explorer sur l'ENSEMBLE des six journees -- ou le decoupage a
    enfin un sens.

CE QUE CE MODULE NE FAIT PAS, ET C'EST VOULU. Il ne juge rien. Il ne choisit pas de champion, ne
calcule pas de PnL, n'ecarte aucun signal pour une raison economique. Il deplace des donnees et
compte ce qu'il deplace. Tout verdict reste au labo, sur l'ensemble, apres la phase 2 -- parce
qu'un verdict rendu par un morceau sur un morceau est precisement ce qu'on cherche a eviter.

L'HONNETETE DES COMPTES. La phase 1 enregistre, pour chaque tranche, combien de metaordres et de
carnets elle a vus et combien elle a gardes, avec le motif de chaque ecart. La phase 2 refuse de
travailler sur un dossier dont un manifeste manque ou dont une empreinte ne correspond pas : une
tranche absente ferait un corpus silencieusement plus petit, et un corpus plus petit sans le dire
est la meilleure façon de fabriquer un faux resultat.
"""

from __future__ import annotations

import bisect
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from hl_observer.backtesting.copy_vault_coffre_vers_labo import (
    REGLE_POSITION_AVANT,
    _fenetre_apres_signal,
    une_seule_connexion_par_coin,
)
from hl_observer.backtesting.copy_vault_labo_allegement import (
    ReleveDesConnexions,
)
from hl_observer.backtesting.copy_vault_labo_allegement import (
    alleger_carnet as _alleger_carnet,
)
from hl_observer.backtesting.copy_vault_labo_allegement import (
    alleger_metaordre as _alleger_metaordre,
)
from hl_observer.backtesting.copy_vault_labo_jours_manifestes import (
    jours_utc_complets_depuis_manifestes,
    jours_utc_dans_fenetres_manifestes,
)
from hl_observer.backtesting.copy_vault_labo_serialisation import (
    _ecrire_jsonl,
    _ecrire_jsonl_avec_empreinte,
    _empreinte,
    _flux_jsonl,
)
from hl_observer.backtesting.copy_vault_raccords_l2 import raccord_demande, raccorder_les_connexions
from hl_observer.backtesting.copy_vault_signal_alignment import MAX_BOOK_AGE_MS

#: Le nom du manifeste d'une tranche preparee.
MANIFESTE = "MANIFESTE.json"

#: Les deux rubans d'une tranche preparee.
FICHIER_METAORDRES = "metaordres.jsonl"
FICHIER_CARNETS = "carnets.jsonl"

#: Version du format. Une phase 2 qui lit une tranche d'une autre version REFUSE, plutot que de
#: deviner : deux formats melanges donneraient un corpus dont personne ne connait la composition.
FORMAT_VERSION = 1


def carnets_utiles(
    metaordres: Sequence[Mapping[str, Any]],
    carnets: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    fenetre_ms: int = MAX_BOOK_AGE_MS,
    fenetre_apres_ms: int | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Ne garde que les carnets qui peuvent servir a un signal, et dit ce qu'il ecarte.

    L'alignement ne lit qu'un carnet AU PLUS TARD au signal et AU PLUS TOT ``fenetre_ms`` avant
    lui. Un carnet hors de cette fenetre ne sera jamais lu : le transporter en phase 2 coute de la
    memoire sans rien apporter.

    La fenetre est fermee des deux cotes et inclut ses bornes, exactement comme l'alignement :
    ``signal - fenetre_ms <= ts_ms <= signal``. Prendre une fenetre plus LARGE ici serait sans
    danger (on garderait des carnets inutiles) ; la prendre plus ETROITE retirerait des carnets que
    l'alignement aurait acceptes, et ferait disparaitre des signaux sans que personne le voie.
    C'est pourquoi la valeur par defaut vient de l'alignement lui-meme, jamais d'une copie.
    """
    par_coin: dict[str, list[int]] = {}
    for ordre in metaordres:
        coin = str(ordre["coin"])
        par_coin.setdefault(coin, []).append(int(ordre["signal_ts_ms"]))
    for instants in par_coin.values():
        instants.sort()

    gardes: dict[str, list[dict[str, Any]]] = {}
    vus_total = 0
    gardes_total = 0
    sans_signal: dict[str, int] = {}
    hors_fenetre = 0
    for coin, liste in carnets.items():
        vus_total += len(liste)
        instants = par_coin.get(str(coin))
        if not instants:
            # Aucun signal sur ce coin : aucun de ses carnets ne peut servir.
            sans_signal[str(coin)] = len(liste)
            continue
        retenus: list[dict[str, Any]] = []
        apres = _fenetre_apres_signal() if fenetre_apres_ms is None else int(fenetre_apres_ms)
        for carnet in liste:
            ts = int(carnet["ts_ms"])
            # Un carnet sert s'il existe un signal dans [ts - apres, ts + fenetre_ms] : avant lui
            # pour la reference, apres lui pour l'entree et la sortie.
            i = bisect.bisect_left(instants, ts - apres)
            if i < len(instants) and instants[i] - ts <= fenetre_ms:
                retenus.append(dict(carnet))
            else:
                hors_fenetre += 1
        if retenus:
            gardes[str(coin)] = retenus
            gardes_total += len(retenus)
    audit = {
        "carnets_vus": vus_total,
        "carnets_gardes": gardes_total,
        "ecartes_hors_fenetre": hors_fenetre,
        "ecartes_coin_sans_signal": sum(sans_signal.values()),
        "coins_sans_signal": dict(sorted(sans_signal.items())[:20]),
        "fenetre_ms": int(fenetre_ms),
        "coins_gardes": len(gardes),
    }
    # Equation de conservation : rien ne se perd sans motif.
    reste = vus_total - gardes_total - hors_fenetre - audit["ecartes_coin_sans_signal"]
    audit["non_explique"] = reste
    return gardes, audit


def heures_pas_encore_publiees(audit: Mapping[str, Any]) -> int:
    fichiers = audit.get("fichiers", {})
    nombre = fichiers.get("pas_encore_publies", 0) if isinstance(fichiers, Mapping) else None
    if type(nombre) is not int or nombre < 0:
        raise ValueError("compteur CryptoHFTData des fichiers en attente invalide")
    return nombre


def _verifier_provenance_directe(provenance: Any, tranche: list[int] | None, *, metaordres: int, carnets: int) -> None:
    if (not isinstance(provenance, dict) or provenance.get("schema") != "hypersmart.tranche_telechargee.v2"
            or provenance.get("tranche") != tranche or not isinstance(provenance.get("regles_du_pont"), dict)
            or not provenance["regles_du_pont"].get("version")
            or any(not isinstance(provenance.get(k), dict) for k in ("audit_lecteur", "audit_fills", "audit_carnets"))):
        raise ValueError("provenance des téléchargements invalide")
    audit_lecteur = provenance["audit_lecteur"]
    if en_attente := heures_pas_encore_publiees(audit_lecteur):
        raise ValueError(f"tranche à reprendre : {en_attente} fichier(s) CryptoHFTData pas encore publié(s)")
    jours_sans_fills = audit_lecteur.get("jours_sans_fills")
    if not isinstance(jours_sans_fills, list):
        raise ValueError("audit des jours SQD absent ou invalide")
    if any(not isinstance(jour, str) or not jour.strip() for jour in jours_sans_fills):
        raise ValueError("audit des jours SQD contient une valeur invalide")
    if jours_sans_fills:
        raise ValueError(
            "tranche incomplète : fichier(s) SQD absent(s) pour "
            + ", ".join(dict.fromkeys(jours_sans_fills))
        )
    empreintes = provenance.get("empreintes")
    if (not isinstance(empreintes, dict) or not any(k.startswith("sqd/") for k in empreintes if isinstance(k, str))
            or any(not isinstance(k, str) or not isinstance(v, str) or len(v) != 64
                   or any(c not in "0123456789abcdef" for c in v) for k, v in empreintes.items())):
        raise ValueError("empreintes des téléchargements absentes ou invalides")
    if metaordres and not any(k.startswith(("cryptohftdata/trades/", "cryptohftdata_compacte/trades/")) for k in empreintes):
        raise ValueError("empreinte des trades absente")
    if carnets and not any(k.startswith(("cryptohftdata/orderbook/", "cryptohftdata_compacte/orderbook/")) for k in empreintes):
        raise ValueError("empreinte des carnets absente")


def preparer_tranche(
    *,
    metaordres: Sequence[Mapping[str, Any]],
    carnets: Mapping[str, Sequence[Mapping[str, Any]]],
    sortie: Path,
    tranche: tuple[int, int] | None = None,
    identite: str | None = None,
    fenetre_ms: int = MAX_BOOK_AGE_MS,
    provenance_telechargements: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """PHASE 1 : ecrit une tranche preparee sur disque et rend son manifeste.

    Ne juge rien : transporte et compte. Le manifeste porte les empreintes des deux rubans, pour
    que la phase 2 puisse refuser un dossier modifie entre les deux passes.
    """
    sortie.mkdir(parents=True, exist_ok=True)
    utiles, audit = carnets_utiles(metaordres, carnets, fenetre_ms=fenetre_ms)

    chemin_meta = sortie / FICHIER_METAORDRES
    n_meta, sha_meta = _ecrire_jsonl_avec_empreinte(chemin_meta, (dict(o) for o in metaordres))

    chemin_carnets = sortie / FICHIER_CARNETS
    n_carnets, sha_carnets = _ecrire_jsonl_avec_empreinte(
        chemin_carnets,
        ({"coin": coin, "carnets": liste} for coin, liste in sorted(utiles.items())),
    )

    instants = [int(o["signal_ts_ms"]) for o in metaordres]
    manifeste = {
        "format_version": FORMAT_VERSION,
        "regle_position_avant": REGLE_POSITION_AVANT,
        "identite": identite or (f"{tranche[0]}-{tranche[1]}" if tranche else "sans-tranche"),
        "tranche_debut_ms": tranche[0] if tranche else None,
        "tranche_fin_ms": tranche[1] if tranche else None,
        "metaordres": n_meta,
        "lignes_carnets": n_carnets,
        "signal_ts_min_ms": min(instants) if instants else None,
        "signal_ts_max_ms": max(instants) if instants else None,
        "audit_carnets": audit,
        "sha256_metaordres": sha_meta,
        "sha256_carnets": sha_carnets,
    }
    if provenance_telechargements is not None:
        provenance = dict(provenance_telechargements)
        provenance.update({"schema": "hypersmart.tranche_telechargee.v2", "tranche": list(tranche) if tranche else None})
        _verifier_provenance_directe(provenance, provenance["tranche"], metaordres=n_meta, carnets=n_carnets)
        _, sha_provenance = _ecrire_jsonl_avec_empreinte(sortie / "PROVENANCE_TELECHARGEMENTS.json", [provenance])
        manifeste.update(source_du_corpus="TELECHARGEMENTS", sha256_provenance_telechargements=sha_provenance)
    else:
        manifeste["source_du_corpus"] = "COFFRE"
    # Le manifeste est publié en dernier : une interruption ne valide pas une provenance absente.
    _ecrire_jsonl(sortie / MANIFESTE, [manifeste])
    return manifeste






#: Le statut de provenance d'un corpus LOCAL certifie. IL NE SE DEGUISE PAS EN SAFE.
#:
#: Le labo exigeait `safe_catalog_status` parmi `SAFE_COMPLETE` / `SAFE_PARTIAL`, c'est-a-dire une
#: provenance venue de la chaine SAFE cloud. Le corpus local est reellement certifie -- le
#: certificateur a scelle 153 fichiers sur 153, code 0, le 18/11/2026 -- mais il n'est PAS SAFE : le
#: LOCAL a 31,7 jours d'avance, et la chaine cloud ne l'a pas encore repris.
#:
#: Ecrire `SAFE_PARTIAL` pour ouvrir la porte serait mentir sur l'origine des donnees, et un PnL
#: obtenu en falsifiant sa propre tracabilite vaut moins que pas de PnL : on y croirait. Ce statut
#: dit donc la verite, et il OUVRE LA MESURE en FERMANT LA CERTIFICATION -- exactement ce que
#: `FREEZE_EXPLORATORY != preuve` signifie.
PROVENANCE_LOCALE = "LOCAL_CERTIFIED"







def _manifeste_de_tranche(chemin: Path) -> dict[str, Any]:
    try:
        with chemin.open("rb") as flux:
            lignes = (ligne for ligne in flux if ligne.strip())
            m = json.loads(next(lignes, b""))
            if next(lignes, None) is not None:
                raise ValueError("plus d'un objet")
    except FileNotFoundError as exc:
        raise TranchePreparéeInvalide(f"{chemin.parent.name}: manifeste absent") from exc
    except (OSError, ValueError) as exc:
        raise TranchePreparéeInvalide(f"{chemin.parent.name}: manifeste invalide ({exc})") from exc
    version = m.get("format_version") if isinstance(m, dict) else None
    if type(version) is not int or version != FORMAT_VERSION:
        raise TranchePreparéeInvalide(f"{chemin.parent.name}: format {version!r} au lieu de {FORMAT_VERSION}")
    return m


def _ruban_avec_compte(chemin: Path, attendu: Any):
    if type(attendu) is not int or attendu < 0:
        raise TranchePreparéeInvalide(f"{chemin.parent.name}: compteur {chemin.name} invalide")
    compte = 0
    try:
        for compte, ligne in enumerate(_flux_jsonl(chemin), 1):
            if compte > attendu or not isinstance(ligne, dict):
                raise TranchePreparéeInvalide(
                    f"{chemin.parent.name}: {chemin.name} invalide ou excédentaire, objet {compte}")
            yield ligne
    except (OSError, ValueError) as exc:
        raise TranchePreparéeInvalide(f"{chemin.parent.name}: {chemin.name} illisible ({exc})") from exc
    if compte != attendu:
        raise TranchePreparéeInvalide(f"{chemin.parent.name}: {chemin.name}, {compte}/{attendu} objets")


def _actifs_du_corpus(racine: Path, corpus: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """L'inventaire des actifs d'un corpus prepare, MESURE sur le disque, et la liste de ses rubans vides."""
    # L'INVENTAIRE DES ACTIFS, declare sur ce qui existe VRAIMENT. La porte du labo exige, par
    # actif : un `dataset_id` unique, une `family` connue, une taille en octets, une empreinte
    # SHA-256, une `release_tag`, une `release_asset` et un `manifest_path`.
    #
    # `release_tag` et `release_asset` designent normalement une release GitHub de la chaine SAFE.
    # Un corpus local n'en a pas. Plutot que d'inventer un numero de release -- ce qui ferait
    # passer du LOCAL pour du SAFE -- l'etiquette DIT ce qu'elle est : `LOCAL-COFFRE-SCELLE`.
    # Tout le reste est mesure sur le fichier : taille reelle, empreinte reelle, chemin reel.
    actifs: list[dict[str, Any]] = []
    vides: list[str] = []
    for dossier in sorted(p for p in corpus.iterdir() if p.is_dir()):
        chemin_manifeste = dossier / MANIFESTE
        m = _manifeste_de_tranche(chemin_manifeste)
        for fichier, famille, cle in (
            (FICHIER_METAORDRES, "copy_vault_fills", "sha256_metaordres"),
            (FICHIER_CARNETS, "copy_vault_l2", "sha256_carnets"),
        ):
            chemin = dossier / fichier
            if not chemin.is_file():
                raise TranchePreparéeInvalide(f"{dossier.name}: {fichier} absent")
            if chemin.stat().st_size == 0:
                # UN FICHIER VIDE N'EST PAS UN ACTIF. Une tranche sans aucun signal produit un
                # ruban de zero octet -- c'est legitime, mais le declarer comme un actif de
                # donnees serait faux, et la porte du labo le refuse a juste titre (`bytes > 0`).
                # On le compte pour que son absence se VOIE dans le manifeste.
                vides.append(f"{dossier.name}/{fichier}")
                continue
            actifs.append({
                "dataset_id": f"{dossier.name}/{fichier}",
                "family": famille,
                "bytes": chemin.stat().st_size,
                "sha256": str(m.get(cle, "")),
                "release_tag": "LOCAL-COFFRE-SCELLE",
                "release_asset": f"{dossier.name}-{fichier}",
                "manifest_path": str(chemin_manifeste.relative_to(racine))
                if chemin_manifeste.is_relative_to(racine) else str(chemin_manifeste),
            })
    return actifs, vides


def ecart_avec_le_manifeste(
    manifeste: Mapping[str, Any], racine: str | Path, corpus: str | Path
) -> str | None:
    """`None` si `manifeste` decrit `corpus` tel qu'il est SUR LE DISQUE ; sinon le motif du refus.

    POURQUOI (1/12/2026). Le labo verifie chaque ruban contre le manifeste de SA tranche, mais ne compare jamais
    le corpus au `SAFE_INPUT_MANIFEST.json` qu'on lui donne. Mesure : le manifeste de la racine datait du 19/11 a
    01:08 (8 708 metaordres, 513 204 carnets) ; le corpus avait ete re-prepare ensuite (18 602 et 331 484). La
    phase 2 explorait un corpus sous l'empreinte d'un autre, et rangeait ses essais dans la campagne de l'ancien.
    L'inventaire est recalcule par la fonction du labo lui-meme : c'est la seule empreinte qu'il reconnait.
    """
    from hl_observer.backtesting.copy_vault_local_lab import (
        _source_asset_inventory_sha256,
        _source_selection_digest,
    )

    actifs, _vides = _actifs_du_corpus(Path(racine), Path(corpus))
    source, provenance_sha = provenance_telechargements_du_corpus(Path(corpus))
    declare = str(manifeste.get("source_asset_inventory_sha256") or "")
    reel = _source_asset_inventory_sha256(actifs)
    if (declare == reel and manifeste.get("source_du_corpus", "COFFRE") == source
            and manifeste.get("source_provenance_sha256") == provenance_sha
            and manifeste.get("selection_digest") == _source_selection_digest(
                str(manifeste.get("source_index_sha256") or ""), actifs, provenance_sha256=provenance_sha)):
        return None
    return (f"MANIFESTE_ETRANGER_AU_CORPUS: inventaire ou provenance incompatible, "
            f"inventaire declare {declare[:12] or 'absent'}, disque {reel[:12]} ({len(actifs)} actif(s))")


def manifeste_de_provenance_locale(
    racine: str | Path,
    *,
    corpus: Path,
    sortie: Path | None = None,
    jours_minimum: int | None = None,
    max_leaders: int | None = None,
    min_notionnel_leader: float | None = None,
) -> dict[str, Any]:
    """Ecrit un `SAFE_INPUT_MANIFEST.json` qui DIT LA VERITE sur un corpus local.

    Chaque champ est MESURE sur le corpus reellement prepare, jamais suppose :

      * `selection_digest` : l'empreinte des manifestes de toutes les tranches, dans l'ordre. Deux
        corpus differents ne peuvent pas la partager, et la meme preparation la redonne a
        l'identique -- c'est ce qui rend un resultat rejouable ;
      * `source_index_sha256` : l'empreinte de l'index du coffre consomme ;
      * `unique_fills` / `unique_books` : les comptes reels, relus sur disque ;
      * `safe_catalog_status` : `LOCAL_CERTIFIED`, jamais `SAFE_*`.

    Le manifeste porte aussi `exploratory_only: True` et `champion_eligible: False`. Ce ne sont pas
    des decorations : le labo les lit pour refuser d'ecrire un champion depuis cette provenance.
    """
    racine = Path(racine)
    corpus = Path(corpus)
    index = racine / "runtime/coffre_certifie/LOCAL_INDEX.json"

    empreintes: list[str] = []
    fills = livres = 0
    tranches = telechargees = 0
    identite_source: tuple[str, str | None] | None = None
    empreintes_sources: dict[str, str] = {}
    provenances: list[tuple[str, str]] = []
    for dossier in sorted(p for p in corpus.iterdir() if p.is_dir()):
        # 14/12/2026 : une tranche préparée depuis les TÉLÉCHARGEMENTS porte ce fichier (`tools/labo_deux_phases.py`).
        telechargees += (dossier / "PROVENANCE_TELECHARGEMENTS.json").is_file()
        chemin = dossier / MANIFESTE
        manifeste = _manifeste_de_tranche(chemin)
        if (dossier / "PROVENANCE_TELECHARGEMENTS.json").exists() or manifeste.get("source_du_corpus") == "TELECHARGEMENTS":
            verifier_tranche_preparee(dossier)
        source = _identite_source_tranche(dossier, manifeste, empreintes_sources=empreintes_sources)
        if identite_source is not None and source != identite_source:
            raise TranchePreparéeInvalide(f"{dossier.name}: sources ou règles de réception mélangées")
        identite_source = source
        if source[0] == "TELECHARGEMENTS":
            provenances.append((dossier.name, manifeste["sha256_provenance_telechargements"]))
        empreintes.append(str(manifeste.get("sha256_metaordres", "")))
        empreintes.append(str(manifeste.get("sha256_carnets", "")))
        fills += int(manifeste.get("metaordres") or 0)
        livres += int(manifeste.get("audit_carnets", {}).get("carnets_gardes") or 0)
        tranches += 1

    actifs, vides = _actifs_du_corpus(racine, corpus)

    # LES DEUX DIGESTS SONT CALCULES PAR LE LABO LUI-MEME, jamais recopies : il les recalcule a la
    # lecture et refuse s'ils ne concordent pas. Les emprunter a leur source unique est la seule
    # façon d'etre sur qu'ils lient bien l'inventaire a la selection.
    from hl_observer.backtesting.copy_vault_local_lab import (
        _source_asset_inventory_sha256,
        _source_selection_digest,
    )

    index_sha = _empreinte(index) if index.exists() else "0" * 64
    inventaire_sha = _source_asset_inventory_sha256(actifs)
    if sortie is not None:  # 2/12/2026 : un dossier de rejeu garde l'index de SON premier manifeste (une campagne)
        from hl_observer.backtesting.copy_vault_labo_identite import index_du_rejeu

        index_sha = index_du_rejeu(Path(sortie).parent, inventaire_sha, index_sha)
    provenance_sha = _sha_provenances_telechargements(provenances)
    digest = _source_selection_digest(index_sha, actifs, provenance_sha256=provenance_sha)
    manifeste = {
        "selection_digest": digest,
        "source_index_sha256": index_sha,
        **({"source_provenance_sha256": provenance_sha} if provenance_sha is not None else {}),
        "source_asset_inventory_sha256": inventaire_sha,
        "source_asset_inventory_complete": True,
        "source_asset_inventory_count": len(actifs),
        "verified_source_assets": actifs,
        "paper_read_only": True,
        "real_execution": False,
        "status": "MORE_DATA",
        "safe_catalog_status": PROVENANCE_LOCALE,
        "replay_inputs_available": True,
        "unique_fills": fills,
        "unique_books": livres,
        # LES DEUX CHAMPS QUI FERMENT LA CERTIFICATION. Le labo les lit.
        "exploratory_only": True,
        "champion_eligible": False,
        # UN SEUIL DE JOURNEES DECLARE est une limite assumee, pas un contournement : le labo
        # exige 6 journees distinctes, et seules 2 portent des signaux observes en direct
        # (17/11 : 470, 18/11 : 1 431 ; la collecte WS a demarre le 17/11 a 19:11). Un corpus qui
        # abaisse ce seuil le DIT ici, et reste `champion_eligible: False` -- donc mesurable,
        # jamais promouvable. Omettre ce champ laisse le defaut de 6 s'appliquer.
        **({"minimum_signal_utc_days": int(jours_minimum)} if jours_minimum else {}),
        # LA SELECTION DE LEADERS EST DECLAREE, donc lisible et refusable. Le corpus complet
        # (4 618 095 metaordres, 228 leaders, 15,4 Go) ne tient pas en memoire ; on garde les N
        # plus actifs, ce qui conserve des cycles ENTIERS sur les six journees entieres -- alors
        # qu'un echantillonnage fabriquerait des positions qui ne se ferment jamais.
        **({"max_leaders": int(max_leaders)} if max_leaders else {}),
        # Le seuil de notionnel du leader est DECLARE : il dit quelle part du corpus est exploree
        # et pourquoi, donc il est lisible et refusable.
        **({"min_notionnel_leader_usd": float(min_notionnel_leader)}
           if min_notionnel_leader else {}),
        "source_du_corpus": ("TELECHARGEMENTS" if telechargees == tranches and tranches
                             else "MIXTE" if telechargees else "COFFRE"),
        "provenance_note": (
            (f"Corpus LOCAL prepare en deux phases depuis le coffre local (index {index_sha[:12]}). "
             if not telechargees else
             f"Corpus LOCAL prepare en deux phases depuis les TÉLÉCHARGEMENTS ({telechargees}/{tranches} tranches : "
             f"fills SQD, réception et carnets CryptoHFTData ; index du coffre {index_sha[:12]}). ")
            + "PAS passe par la chaine SAFE cloud : tout resultat est EXPLORATOIRE et ne "
            "peut pas devenir champion."
        ),
        "tranches": tranches,
        # Les rubans VIDES, nommes : une tranche sans signal est un fait du corpus,
        # pas une anomalie a cacher. Les taire ferait croire a un corpus plus riche.
        "rubans_vides_ecartes": len(vides),
        "rubans_vides": vides[:20],
        "corpus": str(corpus),
    }
    cible = sortie or (racine / "SAFE_INPUT_MANIFEST.json")
    cible.write_text(
        json.dumps(manifeste, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifeste


def entrees_de_phase_2(
    chemin: str | Path,
    *,
    tranche: tuple[int, int] | None = None,
    dire: Any = None,
    causaux_seulement: bool = True,
    max_leaders: int | None = None,
    min_notionnel_leader: float | None = None,
    connexions_avant_lecture: bool = True,
    plan_seulement: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Ce que le labo appelle pour sa PHASE 2 : relire au lieu de reconstruire.

    Vit ici et non dans le labo, parce que `copy_vault_local_lab` est deja au plafond de lignes que
    son invariant d'architecture lui accorde : y ajouter du code ferait grossir une dette que ce
    garde-fou existe pour contenir. Le labo n'appelle donc qu'une fonction.

    `tranche` est refuse : il borne une RECONSTRUCTION, alors qu'un corpus prepare est deja borne.
    Les combiner laisserait croire a un filtrage qui n'aurait pas lieu -- on leve plutot que de
    laisser passer un corpus dont personne ne connaitrait le perimetre.
    """
    if tranche is not None:
        raise ValueError(
            "corpus_prepare et tranche s'excluent : le premier lit un corpus deja borne, la "
            "seconde borne une reconstruction. Les combiner laisserait croire a un filtrage "
            "qui n'aurait pas lieu."
        )
    parler = dire if callable(dire) else (lambda _message: None)
    parler("Phase 2 : relecture des tranches preparees (aucune reconstruction)")

    filtres: list[Any] = []
    if causaux_seulement:
        filtres.append(lambda o: o.get("causal_forward_eligible") is True)
    if min_notionnel_leader:
        # UN PLAFOND ECONOMIQUEMENT FONDE, pas un echantillonnage. Le corpus complet porte
        # 4 618 095 metaordres : hors d'echelle pour le labo, qui en traitait 8 176. Plutot que de
        # tirer au hasard -- ce qui briserait les cycles d'un leader et fabriquerait des positions
        # qui ne se ferment jamais -- on applique le critere que le protocole porte deja : un
        # notionnel minimum du leader. Avec 100 USD de capital, on copie des mouvements
        # significatifs, pas des micro-ajustements.
        #
        # Mesure du 18/11/2026 sur les 6 journees, par seuil de notionnel leader :
        #     >=     100 USD : 3 010 753 metaordres        >=  20 000 USD :  74 345
        #     >=   1 000 USD : 1 140 771                    >= 100 000 USD :   8 027
        # Chaque seuil conserve les SIX journees : la couverture temporelle n'est pas sacrifiee.
        seuil = float(min_notionnel_leader)

        def _assez_gros(ordre: Mapping[str, Any]) -> bool:
            valeur = ordre.get("leader_notional_usd")
            try:
                return valeur is not None and float(valeur) >= seuil
            except (TypeError, ValueError):
                return False

        filtres.append(_assez_gros)
    leaders_gardes: set[str] | None = None
    if filtres or max_leaders:
        # DEUX PASSAGES, parce qu'on ne peut pas choisir les leaders les plus actifs avant de les
        # avoir comptes, et qu'on ne veut pas tout charger pour les compter. Le premier passage ne
        # retient RIEN : il lit les metaordres un par un et ne garde que des compteurs.
        parler("Phase 2 : comptage des leaders (aucun metaordre retenu)")
        compte: dict[str, int] = {}

        coins_par_leader: dict[str, set[str]] = {}
        instants_vus: dict[str, list[int]] = {}

        def _compter(ordre: Mapping[str, Any]) -> bool:
            if all(f(ordre) for f in filtres):
                cle = str(ordre.get("vault") or "")
                compte[cle] = compte.get(cle, 0) + 1
                coin_ordre = str(ordre.get("coin") or "")
                coins_par_leader.setdefault(cle, set()).add(coin_ordre)
                instants_vus.setdefault(coin_ordre, []).append(int(ordre["signal_ts_ms"]))
            return False        # jamais retenu : la memoire reste plate

        charger_tranches_preparees(Path(chemin), garder=_compter, sans_carnets=True)
        leaders_gardes = (
            {v for v, _ in sorted(compte.items(), key=lambda kv: -kv[1])[:int(max_leaders)]}
            if max_leaders else set(compte)
        )
        total = sum(compte.values())
        retenu = sum(compte[v] for v in leaders_gardes)
        parler(
            f"Phase 2 : {len(leaders_gardes)} leader(s) les plus actifs sur {len(compte)} "
            f"-> {retenu} metaordres sur {total} ({100 * retenu / total:.1f}%)"
            if total else "Phase 2 : aucun metaordre a compter"
        )
        if max_leaders:
            filtres.append(lambda o: str(o.get("vault") or "") in leaders_gardes)
        coins_utiles = {c for v in leaders_gardes for c in coins_par_leader.get(v, ())}
        parler(f"Phase 2 : {len(coins_utiles)} coin(s) utile(s) -> les autres carnets sont ecartes")
    else:
        coins_utiles = None

    instants_utiles = None
    if coins_utiles is not None:
        instants_utiles = {c: sorted(instants_vus.get(c, ())) for c in coins_utiles}
        total_instants = sum(len(v) for v in instants_utiles.values())
        parler(f"Phase 2 : {total_instants} instant(s) de signal -> les carnets hors fenetre "
               f"causale ne sont pas charges")
    # LE CHOIX DES CONNEXIONS AVANT LA LECTURE (2/12/2026, `copy_vault_labo_allegement`) : un passage qui ne
    # retient rien releve les connexions, la MEME regle tourne dessus, et la lecture ne garde que ce qu'elle a
    # choisi (205 588 carnets sur 871 170 ne sont plus charges). Pas avec le raccord L2, qui renomme apres lecture.
    choix = None
    if connexions_avant_lecture and not raccord_demande():
        releve = ReleveDesConnexions()
        _, coins_lus, _ = charger_tranches_preparees(
            Path(chemin), coins_utiles=coins_utiles, instants_par_coin=instants_utiles,
            voir_carnet=releve.voir, sans_metaordres=True)
        choix = releve.choisir(list(coins_lus))
        parler(f"Phase 2 : connexions L2 choisies avant la lecture -> "
               f"{choix[1]['ecartes_connexion_minoritaire']} carnet(s) ne seront pas charges")
    connexions = choix[0] if choix else None
    if plan_seulement:      # LE PLAN, sans rien charger (2/12/2026, `copy_vault_labo_budget`) : dimensionner a la memoire
        if choix is None or leaders_gardes is None:
            raise RuntimeError("PLAN_SANS_LECTURE_IMPOSSIBLE : il faut le comptage des leaders et le choix des "
                               "connexions avant la lecture (pas de raccord L2)")
        return [], {}, {"plan": {"leaders": len(leaders_gardes), "metaordres": retenu,
                                 "carnets": choix[1]["carnets_gardes"]}}
    metaordres, carnets, audit = charger_tranches_preparees(
        Path(chemin), garder=(lambda o: all(f(o) for f in filtres)) if filtres else None,
        coins_utiles=coins_utiles, instants_par_coin=instants_utiles,
        voir_carnet=None if not connexions else (
            lambda coin, carnet: coin not in connexions or carnet.get("connection_id") in connexions[coin]))
    audit["leaders_retenus"] = len(leaders_gardes) if leaders_gardes is not None else None

    # UNE SEULE CONNEXION PAR COIN, et ICI, pas en phase 1 : chaque tranche ne voit que les
    # connexions de ses quatre heures, et deux tranches voisines peuvent retenir des connexions
    # differentes pour le meme coin. Choisir avant la fusion remelangerait donc exactement ce
    # qu'on cherche a demeler. Le choix se fait apres, sur le corpus reuni, une fois pour toutes.
    # RACCORD DES TROUS COURTS — optionnel, éteint par défaut (`HL_LABO_RACCORDER_L2=1`). Mesure du
    # 22/11/2026 : la règle ci-dessous écartait 83 % des carnets pour des raccords de 2,84 s médians.
    # Voir `copy_vault_raccords_l2` : même seuil que la fraîcheur du labo (30 s), tout est compté.
    if raccord_demande():
        carnets, audit["raccords_l2"] = raccorder_les_connexions(carnets)
        parler(
            f"Phase 2 : raccord L2 actif -> {audit['raccords_l2']['raccords_franchis']} raccord(s) "
            f"franchi(s), {audit['raccords_l2']['raccords_refuses']} refuse(s) "
            f"(seuil {audit['raccords_l2']['trou_max_ms']} ms)"
        )
    carnets, audit_connexion = une_seule_connexion_par_coin(carnets, copier=False)
    if choix is not None:
        # La regle repasse sur ce qui a ete lu : elle ne doit plus rien ecarter, et compter ce qui etait prevu.
        if (audit_connexion["ecartes_connexion_minoritaire"]
                or audit_connexion["carnets_gardes"] != choix[1]["carnets_gardes"]):
            raise RuntimeError(
                "CHOIX_DES_CONNEXIONS_AVANT_LECTURE_INCOHERENT : "
                f"{audit_connexion['carnets_gardes']} carnets lus pour {choix[1]['carnets_gardes']} prevus, "
                f"{audit_connexion['ecartes_connexion_minoritaire']} encore ecartes")
        audit["carnets"] += choix[1]["ecartes_connexion_minoritaire"]      # « carnets » = retenus par la fenetre
        audit_connexion = choix[1]
    audit["connexion_unique"] = audit_connexion
    ecartes = audit_connexion["ecartes_connexion_minoritaire"]
    if ecartes:
        parler(
            f"Phase 2 : une seule connexion L2 par coin -> "
            f"{audit_connexion['carnets_gardes']} carnet(s) gardes, {ecartes} ecarte(s) comme "
            f"connexion minoritaire ({audit_connexion['coins_a_connexion_unique']}/"
            f"{audit_connexion['coins']} coins n'en avaient qu'une)"
        )

    return metaordres, carnets, audit


class TranchePreparéeInvalide(RuntimeError):
    """Une tranche preparee manque, est incomplete, ou ne correspond plus a son empreinte."""


def _identite_source_tranche(
    dossier: Path, manifeste: Mapping[str, Any], *, empreintes_sources: dict[str, str] | None = None,
) -> tuple[str, str | None]:
    """Identité comparable après vérification de la tranche et de sa provenance."""
    source = manifeste.get("source_du_corpus", "COFFRE")
    if not isinstance(source, str) or source not in {"COFFRE", "TELECHARGEMENTS"}:
        raise TranchePreparéeInvalide(f"{dossier.name}: source inconnue {source!r}")
    if source != "TELECHARGEMENTS":
        return source, None
    try:
        brut = (dossier / "PROVENANCE_TELECHARGEMENTS.json").read_bytes()
        if hashlib.sha256(brut).hexdigest() != manifeste.get("sha256_provenance_telechargements"):
            raise ValueError("provenance des téléchargements modifiée")
        provenance = json.loads(brut)
        if empreintes_sources is not None:
            for nom, sha in provenance["empreintes"].items():
                if nom in empreintes_sources and empreintes_sources[nom] != sha:
                    raise ValueError(f"empreinte source contradictoire entre tranches : {nom}")
                empreintes_sources[nom] = sha
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as erreur:
        raise TranchePreparéeInvalide(f"{dossier.name}: {erreur}") from erreur
    return source, json.dumps(provenance["regles_du_pont"], sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha_provenances_telechargements(provenances: Sequence[tuple[str, str]]) -> str | None:
    if not provenances:
        return None
    contenu = json.dumps(sorted(provenances), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()


def provenance_telechargements_du_corpus(corpus: Path) -> tuple[str, str | None]:
    """Lie les sources et règles des tranches téléchargées, même si leurs rubans sont identiques."""
    identite = None
    empreintes: dict[str, str] = {}
    provenances: list[tuple[str, str]] = []
    for dossier in sorted(p for p in corpus.iterdir() if p.is_dir()):
        manifeste = _manifeste_de_tranche(dossier / MANIFESTE)
        source = _identite_source_tranche(dossier, manifeste, empreintes_sources=empreintes)
        if identite is not None and identite != source:
            raise TranchePreparéeInvalide(f"{dossier.name}: sources ou règles de réception mélangées")
        if source[0] == "COFFRE" and (dossier / "PROVENANCE_TELECHARGEMENTS.json").exists():
            raise TranchePreparéeInvalide(f"{dossier.name}: provenance des téléchargements non liée")
        identite = source
        if source[0] == "TELECHARGEMENTS":
            provenances.append((dossier.name, manifeste["sha256_provenance_telechargements"]))
    return (identite[0] if identite else "COFFRE", _sha_provenances_telechargements(provenances))


def verifier_tranche_preparee(
    dossier: Path, *, attendue: tuple[int, int] | None = None,
    identite: str | None = None, regle_position: str | None = None,
    source_attendue: str | None = None,
) -> dict[str, Any]:
    """Valide le manifeste et les deux rubans, meme lorsqu'un ruban est vide.

    `regle_position` (la REPRISE de la phase 1, 10/12/2026) : refuse une tranche construite avec une autre regle de
    position que celle demandee. La phase 2 ne la passe pas : elle relit les anciens corpus tels quels.
    """
    try:
        chemin_manifeste = dossier / MANIFESTE
        if not chemin_manifeste.is_file():
            raise ValueError("manifeste absent")
        manifeste = _manifeste_de_tranche(chemin_manifeste)
        version = manifeste.get("format_version")
        if type(version) is not int or version != FORMAT_VERSION:
            raise ValueError(f"format {version} au lieu de {FORMAT_VERSION}")
        if regle_position is not None and manifeste.get("regle_position_avant") != regle_position:
            raise ValueError(f"règle de position {manifeste.get('regle_position_avant') or 'antérieure au 10/12/2026'} "
                             f"au lieu de {regle_position}")
        if identite is not None and manifeste.get("identite") != identite:
            raise ValueError("identite etrangere au plan")
        if attendue is not None:
            debut = manifeste.get("tranche_debut_ms")
            fin = manifeste.get("tranche_fin_ms")
            if type(debut) is not int or type(fin) is not int or (debut, fin) != attendue:
                raise ValueError("bornes etrangeres au plan")
        source = manifeste.get("source_du_corpus", "COFFRE")
        if source not in {"COFFRE", "TELECHARGEMENTS"} or (source_attendue is not None and source != source_attendue):
            raise ValueError(f"source {source!r} incompatible avec {source_attendue!r}")
        chemin_provenance = dossier / "PROVENANCE_TELECHARGEMENTS.json"
        if source == "TELECHARGEMENTS":
            if not chemin_provenance.is_file() or _empreinte(chemin_provenance) != manifeste.get("sha256_provenance_telechargements"):
                raise ValueError("provenance des téléchargements absente ou modifiée")
            with chemin_provenance.open(encoding="utf-8") as flux:
                provenance = json.load(flux)
            _verifier_provenance_directe(provenance, [manifeste.get("tranche_debut_ms"), manifeste.get("tranche_fin_ms")],
                                       metaordres=manifeste.get("metaordres"), carnets=manifeste.get("lignes_carnets"))
        elif chemin_provenance.exists():
            raise ValueError("provenance des téléchargements non liée au manifeste")
        for nom, cle in ((FICHIER_METAORDRES, "sha256_metaordres"),
                         (FICHIER_CARNETS, "sha256_carnets")):
            chemin = dossier / nom
            if not chemin.is_file():
                raise ValueError(f"{nom} absent")
            if _empreinte(chemin) != manifeste.get(cle):
                raise ValueError(f"{nom} modifie depuis la phase 1")
    except (OSError, ValueError, TypeError) as erreur:
        raise TranchePreparéeInvalide(f"{dossier.name}: {erreur}") from erreur
    return manifeste


def charger_tranches_preparees(
    racine: Path,
    *,
    garder: Any = None,
    coins_utiles: set[str] | None = None,
    sans_carnets: bool = False,
    instants_par_coin: Mapping[str, Sequence[int]] | None = None,
    fenetre_ms: int = MAX_BOOK_AGE_MS,
    voir_carnet: Any = None,
    sans_metaordres: bool = False,
) -> tuple[
    list[dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, Any]
]:
    """PHASE 2 : relit toutes les tranches preparees et les fusionne.

    REFUSE plutot que de deviner. Un manifeste manquant, un format inconnu, une empreinte qui ne
    correspond plus : on leve. Charger neuf tranches sur dix donnerait un corpus plus petit que
    prevu, et un corpus plus petit sans le dire est la meilleure façon de fabriquer un faux
    resultat -- c'est exactement ce que la phase 2 existe pour empecher.

    Les metaordres sont dedupliques sur leur IDENTIFIANT (`metaorder_id`) : deux tranches voisines
    peuvent se recouvrir. Sans identifiant, seule une copie exacte est dédupliquée.
    Un même identifiant dont les contenus diffèrent rend la sélection non mesurable.

    `voir_carnet(coin, carnet)` est appele pour chaque carnet que la fenetre causale retient ; s'il
    rend faux, le carnet n'entre pas en memoire. `sans_metaordres` evite de relire leur ruban quand
    seul le passage sur les carnets compte (les empreintes des deux rubans restent verifiees).
    """
    dossiers = sorted(p for p in racine.iterdir() if p.is_dir()) if racine.exists() else []
    if not dossiers:
        raise TranchePreparéeInvalide(f"aucune tranche preparee sous {racine}")

    metaordres: list[dict[str, Any]] = []
    carnets: dict[str, list[dict[str, Any]]] = {}
    vus: dict[str, dict[str, Any]] = {}
    doublons = 0
    manifestes: list[dict[str, Any]] = []
    identite_source: tuple[str, str | None] | None = None
    empreintes_sources: dict[str, str] = {}

    for dossier in dossiers:
        manifeste = verifier_tranche_preparee(dossier)
        source = _identite_source_tranche(dossier, manifeste, empreintes_sources=empreintes_sources)
        if identite_source is not None and source != identite_source:
            raise TranchePreparéeInvalide(f"{dossier.name}: sources ou règles de réception mélangées")
        identite_source = source
        chemin_meta = dossier / FICHIER_METAORDRES
        chemin_carnets = dossier / FICHIER_CARNETS

        for ordre in (() if sans_metaordres else _ruban_avec_compte(chemin_meta, manifeste.get("metaordres"))):
            if type(ordre.get("signal_ts_ms")) is not int or ordre["signal_ts_ms"] < 0:
                raise TranchePreparéeInvalide(f"{dossier.name}: signal sans horodatage entier")
            if garder is not None and not garder(ordre):
                continue
            identifiant = ordre.get("metaorder_id")
            if isinstance(identifiant, str) and identifiant:
                cle_ordre = "id:" + identifiant
            else:
                contenu = json.dumps(ordre, sort_keys=True, separators=(",", ":")).encode("utf-8")
                cle_ordre = "historique:" + hashlib.sha256(contenu).hexdigest()
            if cle_ordre in vus:
                if vus[cle_ordre] != ordre:
                    raise TranchePreparéeInvalide(
                        f"METAORDRE_CONTRADICTOIRE: métaordre contradictoire {cle_ordre} ({dossier.name})")
                doublons += 1
                continue
            vus[cle_ordre] = ordre
            metaordres.append(_alleger_metaordre(ordre))

        for bloc in (() if sans_carnets else _ruban_avec_compte(chemin_carnets, manifeste.get("lignes_carnets"))):
            coin, donnees = bloc.get("coin"), bloc.get("carnets")
            if not isinstance(coin, str) or not coin or not isinstance(donnees, list):
                raise TranchePreparéeInvalide(f"{dossier.name}: bloc de carnets invalide")
            if any(not isinstance(c, dict) or c.get("coin", coin) != coin
                   or type(c.get("ts_ms")) is not int or c["ts_ms"] <= 0 for c in donnees):
                raise TranchePreparéeInvalide(f"{dossier.name}: marché ou horodatage de carnet incohérent")
            if coins_utiles is not None and coin not in coins_utiles:
                continue
            instants = None if instants_par_coin is None else instants_par_coin.get(coin)
            if instants_par_coin is not None and not instants:
                continue
            retenus = carnets.setdefault(coin, [])
            if instants is None:
                for carnet in donnees:
                    if voir_carnet is None or voir_carnet(coin, carnet):
                        retenus.append(_alleger_carnet(carnet))
                continue
            apres = _fenetre_apres_signal()
            for carnet in donnees:
                ts = carnet["ts_ms"]
                i = bisect.bisect_left(instants, ts - apres)
                if i < len(instants) and instants[i] - ts <= fenetre_ms and (
                        voir_carnet is None or voir_carnet(coin, carnet)):
                    retenus.append(_alleger_carnet(carnet))

        manifestes.append(manifeste)

    metaordres.sort(key=lambda o: (int(o.get("signal_ts_ms", 0)), str(o.get("coin", ""))))
    for liste in carnets.values():
        liste.sort(key=lambda c: int(c["ts_ms"]))

    instants = [int(o["signal_ts_ms"]) for o in metaordres]
    complete_utc_day_starts_ms, calendar_coverage_status = (
        jours_utc_complets_depuis_manifestes(manifestes)
    )
    audit = {
        "tranches_chargees": len(manifestes),
        "metaordres": len(metaordres),
        "metaordres_doublons_ecartes": doublons,
        "coins": len(carnets),
        "carnets": sum(len(v) for v in carnets.values()),
        "signal_ts_min_ms": min(instants) if instants else None,
        "signal_ts_max_ms": max(instants) if instants else None,
        "identites": [m.get("identite") for m in manifestes],
        "coverage_windows_ms": [
            [
                m.get("tranche_debut_ms")
                if type(m.get("tranche_debut_ms")) is int else None,
                m.get("tranche_fin_ms")
                if type(m.get("tranche_fin_ms")) is int else None,
            ]
            for m in manifestes
        ],
        "calendar_window_candidate_day_starts_ms": jours_utc_dans_fenetres_manifestes(manifestes)[0],
        "complete_utc_day_starts_ms": complete_utc_day_starts_ms,
        "calendar_coverage_status": calendar_coverage_status,
    }
    return metaordres, carnets, audit
