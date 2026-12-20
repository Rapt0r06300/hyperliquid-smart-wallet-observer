"""TRANCHES BORNÉES du coffre : lire ce dont une étude a besoin, pas les 154 millions de lignes.

POURQUOI (chantier 10 de l'audit du 15/11). Le chemin principal du labo appelle
``_charger_tier_local(..., garder_signaux=False)`` : les 16 familles de contexte — dont
``funding_history`` et ``candle`` — sont **comptées puis jetées**. Le run du 12/11 comptait ainsi
13 354 078 lignes de signaux LOCAL qu'il n'utilisait pas.

Ce ``False`` n'est PAS une erreur : garder 154 millions de lignes en mémoire ferait sauter la
machine, et la règle de l'opérateur est « on ralentit ou on rétrécit, on ne crashe JAMAIS ». Le
vrai défaut est qu'il n'existait **aucun moyen intermédiaire** : tout ou rien.

Ce module est ce moyen. L'index du coffre porte déjà, pour chaque shard, ses ``coins``, ses bornes
``ts_min_ms``/``ts_max_ms`` et son ``sha256`` : on peut donc choisir les **seuls** shards qui
croisent une fenêtre et une liste de coins, puis n'en lire que les lignes utiles.

CE QU'IL GARANTIT, ET CE QU'IL REFUSE :

* **jointure as-of STRICTEMENT antérieure** : la valeur de contexte doit avoir été connue AVANT
  l'instant de la décision. Une égalité exacte à la milliseconde est refusée — dans la même
  milliseconde l'ordre n'est pas observable, et le supposer fabriquerait la causalité qu'on mesure.
  (Même règle que ``copy_vault_reference_binding``, pour que la chaîne soit cohérente.)
* **SHA-256 obligatoire** : un shard dont l'empreinte ne correspond pas est refusé entier. Jamais
  de données à moitié vérifiées.
* **borne de mémoire explicite** : au-delà de ``max_lignes`` on s'arrête et on le DIT
  (``tronque=True``). Une troncature silencieuse ferait mesurer sur un échantillon inconnu.
* **un shard sans bornes de temps n'est pas jeté en silence** : il est listé à part
  (``sans_bornes``), parce qu'on ne peut pas prouver qu'il est hors fenêtre. C'est le cas des 171
  shards ``position`` et 192 ``trades_marche`` scellés avant le correctif d'horloge du 16/11 :
  l'appelant décide de payer leur lecture ou de déclarer le trou — mais il le sait.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import tempfile
from array import array
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from hl_observer.datasets.flux_compresse import ouvrir_lecture

SCHEMA = "hypersmart.coffre_tranches.v1"

#: Horloge qui DATE une ligne, par famille — **exactement la table du scelleur**
#: (``tools/sceller_coffre_local.py::_ts_primaire``). Les bornes ``ts_min_ms``/``ts_max_ms`` de
#: chaque shard de l'index ont été écrites avec CETTE horloge : trancher avec une autre ferait
#: sortir de la fenêtre des lignes que l'index croit ailleurs dans le temps.
#:
#: 16/11/2026 — DÉFAUT MESURÉ, ET SILENCIEUX. La table ne couvrait que 9 familles sur 23 et
#: ``horloge_de`` repliait sur ``ts_ms``. Or trois familles n'ont PAS ce champ : ``bbo``
#: (30 392 168 lignes, horloge ``recv_wall_ts_ms``), ``book_l2`` (6 956 689 lignes,
#: ``exchange_ts_ms``) et ``venue_book`` (``snapshot_ts_ms``). Dans ``charger()``, un instant
#: absent vaut ``continue`` : le trancheur ignorait donc CHAQUE ligne de carnet et de cotation et
#: renvoyait ``n=0`` **sans aucun motif**. Les deux familles les plus lourdes du replay étaient
#: invisibles à l'outil même censé les rendre exploitables.
#:
#: Depuis : la table couvre les 23 familles du coffre, les lignes sans horloge sont COMPTÉES
#: (``lignes_sans_horloge``) au lieu d'être jetées en silence, et un test refuse qu'une famille
#: indexée n'ait pas d'horloge déclarée ici.
HORLOGE_PAR_FAMILLE: dict[str, str] = {
    # fills et épisodes de vault : horloge d'événement Hyperliquid
    "fills_forward": "ts_ms",
    "fills_backfill": "ts_ms",
    "snapshot": "ts_ms",
    "vault_ledger": "ts_ms",
    "vault_portfolio": "ts_ms",
    "leader_orders": "ts_ms",
    # carnets et cotations : horloges propres, SANS ts_ms (le défaut du 16/11)
    "book_l2": "exchange_ts_ms",
    "bbo": "recv_wall_ts_ms",
    "venue_book": "snapshot_ts_ms",
    # marché et contexte
    "trades_marche": "exchange_ts_ms",
    "candle": "open_ts_ms",
    "funding_history": "ts_ms",
    "asset_ctx": "ts_ms",
    "allmids": "ts_ms",
    "position": "received_at_ms",
    "liquidation": "ts_ms",
    "overshoot": "ts_ms",
    "venue_dispersion": "ts_ms",
    "explorer_tx": "ts_ms",
    # microstructure : le scelleur les date par ts_ms, le trancheur DOIT en faire autant pour
    # rester cohérent avec les bornes de l'index (la chaîne causale, elle, utilise l'horloge de
    # réception en passant explicitement ``horloge_serie`` à ``jointure_as_of``).
    "micro_bbo": "ts_ms",
    "micro_l2": "ts_ms",
    "micro_trades": "ts_ms",
}

#: Replis AUTORISÉS, dans l'ordre, quand l'horloge primaire manque sur une ligne. Le scelleur
#: écrit ``exchange_ts_ms or received_at_ms`` pour ``trades_marche`` : le trancheur accepte le même
#: repli, et lui seul. Ailleurs, une horloge absente reste une ligne non datée, comptée comme telle.
HORLOGES_DE_REPLI: dict[str, tuple[str, ...]] = {
    "trades_marche": ("received_at_ms",),
}

#: Plafond par défaut : ~200 Mo de lignes JSON décodées. Au-delà, une étude doit resserrer sa
#: fenêtre ou ses coins plutôt que d'avaler le corpus.
MAX_LIGNES_DEFAUT = 2_000_000


def _entier(valeur: Any) -> int | None:
    if type(valeur) is not int or isinstance(valeur, bool):
        return None
    return valeur


def horloge_de(famille: str) -> str:
    """Le champ qui date une ligne de cette famille (même choix que le scelleur)."""
    return HORLOGE_PAR_FAMILLE.get(str(famille), "ts_ms")


def instant_de(ligne: Mapping[str, Any], famille: str) -> int | None:
    """L'instant d'une ligne : horloge primaire, puis les replis DÉCLARÉS de cette famille.

    Rend ``None`` quand la ligne n'est datée par aucune horloge autorisée — l'appelant doit alors
    la compter, jamais la confondre avec une ligne hors fenêtre.
    """
    instant = _entier(ligne.get(horloge_de(famille)))
    if instant is not None:
        return instant
    for repli in HORLOGES_DE_REPLI.get(str(famille), ()):
        instant = _entier(ligne.get(repli))
        if instant is not None:
            return instant
    return None


# Pour ces familles l'horloge de l'index date le marché, pas l'arrivée au labo.
_HORLOGES_RECEPTION = {
    "trades_marche": ("received_at_ms",),
    "book_l2": ("received_at_ms", "recv_wall_ts_ms"),
    "micro_bbo": ("received_at_ms", "recv_wall_ts_ms"),
    "micro_l2": ("received_at_ms", "recv_wall_ts_ms"),
    "micro_trades": ("received_at_ms", "recv_wall_ts_ms"),
    "venue_book": ("received_at_ms",),
    "allmids": ("received_at_ms", "hl_received_at_ms"),
    "candle": ("received_at_ms",),
}


def _instant_disponible(ligne: Mapping[str, Any], famille: str) -> int | None:
    evenement = instant_de(ligne, famille)
    if evenement is None or evenement < 0:
        return None
    champs = _HORLOGES_RECEPTION.get(famille)
    if champs is None:
        return evenement
    observations = [_entier(ligne.get(champ)) for champ in champs]
    reception = max((i for i in observations if i is not None), default=-1)
    if reception < evenement:
        return None
    if famille == "candle":
        cloture = _entier(ligne.get("close_ts_ms"))
        if cloture is None or not evenement <= cloture <= reception:
            return None
    return reception


def selectionner(shards: Iterable[Mapping[str, Any]], *, famille: str,
                 coins: Sequence[str] | None = None,
                 debut_ms: int | None = None, fin_ms: int | None = None) -> dict[str, Any]:
    """Les shards qui CROISENT cette fenêtre et ces coins — et ceux dont on ne peut rien dire.

    Pur : ne touche aucun fichier. ``shards`` vient de ``LOCAL_INDEX.json``.
    """
    voulus = {str(c) for c in coins} if coins else None
    retenus: list[dict[str, Any]] = []
    sans_bornes: list[dict[str, Any]] = []
    ecartes_temps = ecartes_coin = 0
    for s in shards or ():
        if not isinstance(s, Mapping) or str(s.get("famille") or "") != str(famille):
            continue
        ses_coins = s.get("coins")
        if (voulus is not None and isinstance(ses_coins, list) and ses_coins
                and not (voulus & {str(c) for c in ses_coins})):
            ecartes_coin += 1
            continue
        tmin, tmax = _entier(s.get("ts_min_ms")), _entier(s.get("ts_max_ms"))
        if tmin is None or tmax is None or tmin < 0 or tmin > tmax:
            # On ne peut PAS prouver qu'il est hors fenetre : il sort a part, jamais en silence.
            sans_bornes.append(dict(s))
            continue
        if fin_ms is not None and tmin > int(fin_ms):
            ecartes_temps += 1
            continue
        if debut_ms is not None and tmax < int(debut_ms):
            ecartes_temps += 1
            continue
        retenus.append(dict(s))
    retenus.sort(key=lambda s: (_entier(s.get("ts_min_ms")) or 0, str(s.get("shard"))))
    return {
        "schema": SCHEMA, "famille": str(famille),
        "retenus": retenus, "sans_bornes": sans_bornes,
        "octets_retenus": sum(int(s.get("octets") or 0) for s in retenus),
        "octets_sans_bornes": sum(int(s.get("octets") or 0) for s in sans_bornes),
        "ecartes_temps": ecartes_temps, "ecartes_coin": ecartes_coin,
    }


#: Empreintes déjà calculées dans CE processus, clé ``(chemin, mtime_ns, taille)``. Une fouille
#: parcourt le corpus en dizaines de galeries et un shard dense est traversé par plusieurs d'entre
#: elles : sans ce cache, les 9,55 Go du coffre seraient re-hashés à chaque passage. La clé inclut
#: la date et la taille du fichier : si le shard change d'un octet, la clé change et l'empreinte est
#: recalculée. On ne fait donc PAS confiance à une vérification passée sur un fichier modifié.
_CACHE_SHA: dict[tuple[str, int, int], str] = {}

#: Au-delà, le cache est vidé : une fouille très longue ne doit pas fuir en mémoire.
MAX_CACHE_SHA = 20_000

#: 12/12/2026 — RELEVÉ DES LIGNES D'UN MORCEAU DÉJÀ LU EN ENTIER. Mesure sur une tranche de 3 h de la
#: phase 1 : 9,7 millions de lignes décodées en JSON (70 s sur 146) pour en garder 550 000, parce qu'un
#: morceau ``fills_forward`` de rattrapage couvre 63 heures (484 Mo compressés) et que chacune des ~21
#: tranches de ces 63 heures le décodait en entier. Après une lecture COMPLÈTE d'un morceau ENTIÈREMENT
#: valide (chaque ligne : objet JSON, marché nommé, horloge de la famille), on retient pour chaque ligne
#: non vide son instant et son marché. Une lecture suivante du même fichier -- même signature disque
#: (périphérique, inode, taille, date à la nanoseconde), même famille -- ne décode plus que les lignes
#: qu'elle garde : pour un morceau entièrement valide, le sort d'une ligne ne dépend QUE de ces deux
#: valeurs. Lignes rendues, ordre, compteurs et refus restent ceux de la lecture sans relevé
#: (tests/test_coffre_tranches_releve.py) ; le SHA-256 reste vérifié comme avant. Un morceau qui porte
#: une seule ligne douteuse n'est jamais relevé : il se relit toujours en entier, avec ses refus.
_RELEVES: OrderedDict[tuple[str, int, int, int, int, str], _Releve] = OrderedDict()

#: Budget des relevés (8 octets d'instant + 4 octets de marché par ligne) : ~22 millions de lignes. Le plus
#: ancien est oublié d'abord ; un morceau oublié se relit simplement en entier.
MAX_OCTETS_RELEVES = 256 * 1024 * 1024


class _Releve:
    __slots__ = ("instants", "marches", "noms", "octets")

    def __init__(self, instants: array, marches: array, noms: list[str]) -> None:
        self.instants = instants
        self.marches = marches
        self.noms = noms
        self.octets = len(instants) * instants.itemsize + len(marches) * marches.itemsize


def _garder_releve(cle: tuple[str, int, int, int, int, str], releve: _Releve) -> None:
    if releve.octets > MAX_OCTETS_RELEVES:
        return
    _RELEVES.pop(cle, None)
    _RELEVES[cle] = releve
    total = sum(r.octets for r in _RELEVES.values())
    while total > MAX_OCTETS_RELEVES and _RELEVES:
        _ancienne, oubliee = _RELEVES.popitem(last=False)
        total -= oubliee.octets


class TrancheInvalide(RuntimeError):
    """Au moins une entrée sélectionnée ne permet pas de terminer une lecture complète."""


def _signature_fichier(chemin: Path) -> tuple[int, int, int, int]:
    st = chemin.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _refus(compteurs: dict[str, Any], shard: str, motif: str, **details: Any) -> None:
    compteurs["shards_refuses"].append({"shard": shard, "motif": motif, **details})


def _sha256(chemin: Path) -> str:
    try:
        st = chemin.stat()
        cle: tuple[str, int, int] | None = (str(chemin), st.st_mtime_ns, st.st_size)
    except OSError:
        cle = None
    if cle is not None:
        vu = _CACHE_SHA.get(cle)
        if vu is not None:
            return vu
    h = hashlib.sha256()
    with chemin.open("rb") as fh:
        for bloc in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            h.update(bloc)
    empreinte = h.hexdigest()
    if cle is not None:
        if len(_CACHE_SHA) >= MAX_CACHE_SHA:
            _CACHE_SHA.clear()
        _CACHE_SHA[cle] = empreinte
    return empreinte


def _lire_par_le_releve(fh: Any, releve: _Releve, stage: Any, voulus: set[str] | None,
                        debut_ms: int | None, fin_ms: int | None) -> tuple[int, int, bool]:
    """Relit un morceau ENTIÈREMENT valide en ne décodant que les lignes gardées.

    Mêmes tests, dans le même ordre, que la lecture complète de ``flux`` : marché voulu, puis fenêtre. Rend
    ``(hors_coin, hors_fenetre, coherent)`` ; ``coherent`` est faux si le fichier n'a pas le nombre de lignes
    relevé (impossible à signature égale : l'appelant refuse alors le morceau au lieu de deviner).
    """
    instants = releve.instants
    marches = releve.marches
    total = len(instants)
    garde_marche = None if voulus is None else bytes(1 if nom in voulus else 0 for nom in releve.noms)
    debut = None if debut_ms is None else int(debut_ms)
    fin = None if fin_ms is None else int(fin_ms)
    hors_coin = hors_fenetre = 0
    rang = 0
    for brut in fh:
        if not brut.strip():
            continue
        if rang >= total:
            return hors_coin, hors_fenetre, False
        if garde_marche is not None and not garde_marche[marches[rang]]:
            hors_coin += 1
            rang += 1
            continue
        instant = instants[rang]
        rang += 1
        if (debut is not None and instant < debut) or (fin is not None and instant > fin):
            hors_fenetre += 1
            continue
        ligne = json.loads(brut)
        stage.write(json.dumps(ligne, ensure_ascii=False, separators=(",", ":")) + "\n")
    return hors_coin, hors_fenetre, rang == total


def flux(root: str | Path, shards: Iterable[Mapping[str, Any]], *, famille: str,
         coins: Sequence[str] | None = None,
         debut_ms: int | None = None, fin_ms: int | None = None,
         verifier_sha: bool = True,
         compteurs: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
    """Les lignes de cette tranche, UNE PAR UNE, sans jamais les accumuler.

    C'est la primitive qui permet d'exploiter un corpus plus grand que la RAM : l'appelant agrège
    au vol (compter, sommer, ajuster) et la mémoire reste plate quel que soit le nombre de shards.
    ``charger()`` n'est que ce flux matérialisé sous un plafond.

    Bornes INCLUSIVES ``[debut_ms, fin_ms]``. ``compteurs``, si fourni, reçoit le coût payé :
    ``shards_lus``, ``shards_refuses`` (avec motif), ``lignes_sans_horloge``, ``lignes_hors_coin``,
    ``lignes_hors_fenetre``. Un shard dont le SHA-256 diverge est refusé ENTIER, jamais à moitié lu.
    Si un shard sélectionné échoue, le flux lève ``TrancheInvalide`` après avoir fini l'inventaire :
    tout agrégat construit par un appelant doit alors être jeté. Les consommateurs économiques doivent
    privilégier ``charger``/``contexte_as_of`` ou propager cette exception sans publier de résultat.
    """
    racine = Path(root).resolve()
    voulus = {str(c) for c in coins} if coins else None
    c = compteurs if compteurs is not None else {}
    c.setdefault("shards_lus", 0)
    c.setdefault("shards_ouverts", 0)
    c.setdefault("lignes_invalides", 0)
    c.setdefault("shards_refuses", [])
    c.setdefault("lignes_sans_horloge", 0)
    c.setdefault("lignes_hors_coin", 0)
    c.setdefault("lignes_hors_fenetre", 0)
    echec_tranche = False
    shards = list(shards or ())
    # 15/12/2026 : le coffre vit sur GitHub. Un fragment absent du disque mais inscrit à l'index en ligne revient,
    # identique à son empreinte, avant la lecture ; sinon il reste absent et la tranche est refusée comme avant.
    absents = [str(e.get("shard") or "") for e in shards
               if e.get("shard") and not (racine / str(e.get("shard"))).is_file()]
    if absents:
        from hl_observer.datasets import coffre_en_ligne
        retour = coffre_en_ligne.ramener(racine, absents)
        c["ramenes_de_github"] = int(c.get("ramenes_de_github") or 0) + len(retour["rendus"])
        if retour["refuses"]:
            c.setdefault("pieces_github_refusees", []).extend(retour["refuses"])
    for entree in shards:
        rel = str(entree.get("shard") or "")
        chemin = (racine / rel).resolve()
        try:
            chemin.relative_to(racine)
        except ValueError:
            _refus(c, rel, "HORS_COFFRE")
            echec_tranche = True
            continue
        if not chemin.is_file():
            _refus(c, rel, "ABSENT_DU_DISQUE")
            echec_tranche = True
            continue
        attendu = entree.get("sha256")
        if verifier_sha:
            if not isinstance(attendu, str) or len(attendu) != 64:
                _refus(c, rel, "SHA_ABSENT")
                echec_tranche = True
                continue
            try:
                signature_avant_sha = _signature_fichier(chemin)
                sha_actuel = _sha256(chemin)
                signature_apres_sha = _signature_fichier(chemin)
            except OSError:
                _refus(c, rel, "SHA_LECTURE_IMPOSSIBLE")
                echec_tranche = True
                continue
            if signature_avant_sha != signature_apres_sha:
                _refus(c, rel, "FICHIER_MODIFIE_PENDANT_LECTURE")
                echec_tranche = True
                continue
            if sha_actuel != attendu:
                _refus(c, rel, "SHA_DIVERGENT")
                echec_tranche = True
                continue
        c["shards_ouverts"] += 1
        ouvrir = ouvrir_lecture   # gzip, zstd ou clair, reconnus à leurs premiers octets (même lecture que gzip.open / open)
        rejets: dict[str, dict[str, int]] = {}
        try:
            signature_avant_lecture = _signature_fichier(chemin)
            cle_releve = (str(chemin), *signature_avant_lecture, str(famille))
            releve = _RELEVES.get(cle_releve)
            if releve is not None:
                _RELEVES.move_to_end(cle_releve)
            # Relevé en cours de construction (lecture complète sans relevé) : abandonné dès qu'une ligne
            # n'est pas entièrement valide ou que le budget serait dépassé.
            instants_vus: array | None = array("q") if releve is None else None
            marches_vus: array | None = array("I") if releve is None else None
            numeros_marche: dict[str, int] = {}
            plafond_lignes = MAX_OCTETS_RELEVES // 12
            # Un shard n'est publiable qu'après sa lecture complète. Le spool reste en RAM jusqu'à
            # 8 MiB puis déborde sur le disque temporaire; aucune ligne préfixe ne s'échappe.
            with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+t", encoding="utf-8") as stage:
                with ouvrir(chemin, "rt", encoding="utf-8") as fh:
                    if releve is not None:
                        hors_coin, hors_fenetre, coherent = _lire_par_le_releve(
                            fh, releve, stage, voulus, debut_ms, fin_ms)
                        c["lignes_hors_coin"] += hors_coin
                        c["lignes_hors_fenetre"] += hors_fenetre
                        if not coherent:
                            # Impossible pour un fichier de même signature : on refuse plutôt que deviner.
                            _RELEVES.pop(cle_releve, None)
                            rejets["RELEVE_INCOHERENT"] = {"n": 1, "premiere_ligne": 0, "derniere_ligne": 0}
                    for numero, brut in enumerate(fh if releve is None else (), start=1):
                        if not brut.strip():
                            continue
                        try:
                            ligne = json.loads(brut)
                        except ValueError:
                            c["lignes_invalides"] += 1
                            rejet = rejets.setdefault("JSON_INVALIDE", {"n": 0, "premiere_ligne": numero, "derniere_ligne": numero})
                            rejet["n"] += 1
                            rejet["derniere_ligne"] = numero
                            continue
                        if not isinstance(ligne, dict):
                            c["lignes_invalides"] += 1
                            rejet = rejets.setdefault("LIGNE_NON_OBJET", {"n": 0, "premiere_ligne": numero, "derniere_ligne": numero})
                            rejet["n"] += 1
                            rejet["derniere_ligne"] = numero
                            continue
                        coin = ligne.get("coin")
                        if not isinstance(coin, str) or not coin:
                            rejet = rejets.setdefault("COIN_NON_ATTRIBUABLE", {"n": 0, "premiere_ligne": numero, "derniere_ligne": numero})
                            rejet["n"] += 1
                            rejet["derniere_ligne"] = numero
                            continue
                        instant = instant_de(ligne, famille)
                        if instants_vus is not None and marches_vus is not None:
                            if instant is None or len(instants_vus) >= plafond_lignes:
                                instants_vus = marches_vus = None
                            else:
                                numero_marche = numeros_marche.get(coin)
                                if numero_marche is None:
                                    numero_marche = numeros_marche[coin] = len(numeros_marche)
                                instants_vus.append(instant)
                                marches_vus.append(numero_marche)
                        if voulus is not None and coin not in voulus:
                            c["lignes_hors_coin"] += 1
                            continue
                        if instant is None:
                            c["lignes_sans_horloge"] += 1
                            rejet = rejets.setdefault("HORLOGE_NON_ATTRIBUABLE", {"n": 0, "premiere_ligne": numero, "derniere_ligne": numero})
                            rejet["n"] += 1
                            rejet["derniere_ligne"] = numero
                            continue
                        if debut_ms is not None and instant < int(debut_ms):
                            c["lignes_hors_fenetre"] += 1
                            continue
                        if fin_ms is not None and instant > int(fin_ms):
                            c["lignes_hors_fenetre"] += 1
                            continue
                        stage.write(json.dumps(ligne, ensure_ascii=False, separators=(",", ":")) + "\n")
                if signature_avant_lecture != _signature_fichier(chemin):
                    rejets["FICHIER_MODIFIE_PENDANT_LECTURE"] = {"n": 1, "premiere_ligne": 0, "derniere_ligne": 0}
                if rejets:
                    for motif, details in rejets.items():
                        c.setdefault("lignes_rejetees", []).append({"shard": rel, "motif": motif, **details})
                        _refus(c, rel, motif, **details)
                    echec_tranche = True
                    continue
                if instants_vus is not None and marches_vus is not None:
                    # Lecture complète, aucune ligne douteuse, fichier inchangé : le relevé est sûr.
                    _garder_releve(cle_releve, _Releve(instants_vus, marches_vus, list(numeros_marche)))
                stage.seek(0)
                c["shards_lus"] += 1
                for brute in stage:
                    yield json.loads(brute)
        except UnicodeError:
            _refus(c, rel, "ENCODAGE_INVALIDE")
            echec_tranche = True
            continue
        except (OSError, EOFError, gzip.BadGzipFile, ValueError):
            _refus(c, rel, "LECTURE_INTERROMPUE")
            echec_tranche = True
            continue
    if echec_tranche:
        raise TrancheInvalide("un ou plusieurs shards sélectionnés sont incomplets ou invalides")


def charger(root: str | Path, shards: Iterable[Mapping[str, Any]], *, famille: str,
            coins: Sequence[str] | None = None,
            debut_ms: int | None = None, fin_ms: int | None = None,
            max_lignes: int = MAX_LIGNES_DEFAUT,
            verifier_sha: bool = True) -> dict[str, Any]:
    """Lit la tranche. SHA vérifié, chemin borné au coffre, mémoire plafonnée et DITE."""
    champ = horloge_de(famille)
    compteurs: dict[str, Any] = {}
    lignes: list[dict[str, Any]] = []
    tronque = False
    if type(max_lignes) is not int or max_lignes < 1:
        raise ValueError("max_lignes doit être un entier strictement positif")
    plafond = max_lignes
    lecture_incomplete = False
    lignes_partielles_rejetees = 0
    try:
        for ligne in flux(root, shards, famille=famille, coins=coins, debut_ms=debut_ms,
                          fin_ms=fin_ms, verifier_sha=verifier_sha, compteurs=compteurs):
            if len(lignes) == plafond:
                tronque = True
                break
            lignes.append(ligne)
    except TrancheInvalide:
        lignes_partielles_rejetees = len(lignes)
        lignes.clear()
        lecture_incomplete = True
    if tronque:
        lignes_partielles_rejetees = len(lignes)
    if tronque or lecture_incomplete:
        # Un échantillon tronqué sert au diagnostic du plafond, jamais de source à un replay.
        lignes.clear()
    lignes.sort(key=lambda r: instant_de(r, famille) or 0)
    complete = not tronque and not lecture_incomplete and not compteurs["shards_refuses"]
    return {
        "schema": SCHEMA, "famille": str(famille), "horloge": champ,
        "lignes": lignes, "n": len(lignes), "shards_lus": compteurs["shards_lus"],
        "shards_refuses": compteurs["shards_refuses"], "tronque": tronque,
        "shards_ouverts": compteurs["shards_ouverts"],
        "lignes_invalides": compteurs["lignes_invalides"],
        "lecture_complete": complete,
        "max_lignes": max_lignes, "complete": complete,
        "raison": "TRONQUE" if tronque else "LECTURE_INCOMPLETE" if not complete else "OK",
        "lignes_partielles_rejetees": lignes_partielles_rejetees,
        "lignes_rejetees": compteurs.get("lignes_rejetees", []),
        # 16/11 : une ligne non datable est COMPTEE. Avant, les 37 M lignes de carnets et de
        # cotations disparaissaient ici sans laisser de trace.
        "lignes_sans_horloge": compteurs["lignes_sans_horloge"],
    }


def jointure_as_of(evenements: Sequence[Mapping[str, Any]], serie: Sequence[Mapping[str, Any]],
                   *, horloge_evenement: str,
                   horloge_serie: str | Callable[[Mapping[str, Any]], int | None],
                   par_coin: bool = True, age_max_ms: int | None = None,
                   compteurs: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Pour chaque événement, la DERNIÈRE valeur de contexte connue **strictement avant** lui.

    Aucune valeur postérieure ne peut entrer : c'est toute la différence entre une mesure et une
    fuite temporelle. Un événement sans valeur antérieure reçoit ``None`` — jamais une valeur
    « proche », jamais un zéro.
    """
    import bisect

    if age_max_ms is not None and (type(age_max_ms) is not int or age_max_ms < 0):
        raise ValueError("age_max_ms doit être un entier positif ou nul")
    audit = compteurs if compteurs is not None else {}
    for compteur in ("sans_horloge_disponible", "sans_coin", "instants_ambigus", "contexte_trop_ancien"):
        audit.setdefault(compteur, 0)
    par_cle: dict[str, dict[int, Mapping[str, Any] | None]] = {}
    for ligne in serie or ():
        instant = _entier(horloge_serie(ligne) if callable(horloge_serie) else ligne.get(horloge_serie))
        if instant is None or instant < 0:
            audit["sans_horloge_disponible"] += 1
            continue
        cle = str(ligne.get("coin") or "").strip() if par_coin else ""
        if par_coin and not cle:
            audit["sans_coin"] += 1
            continue
        dates = par_cle.setdefault(cle, {})
        if instant not in dates:
            dates[instant] = ligne
        elif dates[instant] is not None and dates[instant] != ligne:
            dates[instant] = None  # ne pas inventer l'ordre à timestamp égal
            audit["instants_ambigus"] += 1
    index = {k: sorted(v) for k, v in par_cle.items()}

    sortie: list[dict[str, Any]] = []
    for ev in evenements or ():
        instant = _entier(ev.get(horloge_evenement))
        cle = str(ev.get("coin") or "").strip() if par_coin else ""
        contexte = None
        age = None
        if instant is not None and cle in index:
            i = bisect.bisect_left(index[cle], instant) - 1   # STRICTEMENT avant
            if i >= 0:
                vu = index[cle][i]
                valeur = par_cle[cle][vu]
                anciennete = instant - vu
                if valeur is not None:
                    if age_max_ms is not None and anciennete > age_max_ms:
                        audit["contexte_trop_ancien"] += 1
                    else:
                        contexte, age = valeur, anciennete
        sortie.append({"evenement": ev, "contexte": contexte, "age_ms": age})
    return sortie


def contexte_as_of(root: str | Path, index_shards: Iterable[Mapping[str, Any]],
                   evenements: Sequence[Mapping[str, Any]], *, famille: str,
                   horloge_evenement: str = "signal_ms",
                   marge_avant_ms: int = 7 * 86_400_000,
                   max_lignes: int = MAX_LIGNES_DEFAUT,
                   age_max_ms: int | None = None) -> dict[str, Any]:
    """Le point d'entrée en UN appel : sélectionne, charge la tranche, joint en as-of.

    C'est la fonction que les études doivent utiliser au lieu de charger un corpus entier. La
    fenêtre est déduite des événements eux-mêmes, élargie de ``marge_avant_ms`` vers le PASSÉ
    seulement — jamais vers le futur, pour qu'aucune valeur postérieure ne puisse entrer.

    Rend aussi le coût payé (shards lus, octets, troncature, refus) : une étude doit pouvoir dire
    sur quoi elle a mesuré, et ce qu'elle n'a pas pu lire.
    """
    if age_max_ms is not None and (type(age_max_ms) is not int or age_max_ms < 0):
        raise ValueError("age_max_ms doit être un entier positif ou None")
    instants = [_entier(e.get(horloge_evenement)) for e in evenements or ()]
    instants = [t for t in instants if t is not None]
    if not instants:
        return {"schema": SCHEMA, "famille": str(famille), "resultats": [],
                "couverture": {"evenements": 0, "avec_contexte": 0},
                "tranche": {"n": 0, "shards_lus": 0, "tronque": False, "complete": True,
                            "shards_refuses": []},
                "selection": {"retenus": 0, "sans_bornes": 0},
                "raison": "AUCUN_EVENEMENT_HORODATE"}
    coins = sorted({str(e.get("coin")) for e in evenements if e.get("coin")}) or None
    marge = max(0, int(marge_avant_ms))
    debut = min(instants) - marge
    fin = max(instants)
    sel = selectionner(index_shards, famille=famille, coins=coins, debut_ms=debut, fin_ms=fin)
    tranche = charger(root, sel["retenus"], famille=famille, coins=coins,
                      debut_ms=debut, fin_ms=fin, max_lignes=max_lignes)
    complet = tranche["complete"] and not sel["sans_bornes"]
    if not complet:
        raison = "SHARDS_SANS_BORNES" if sel["sans_bornes"] and tranche["complete"] else "TRANCHE_INCOMPLETE"
        if tranche["tronque"]:
            raison = "TRANCHE_TRONQUEE"
        return {
            "schema": SCHEMA, "famille": str(famille), "resultats": [],
            "couverture": {"evenements": len(evenements), "avec_contexte": 0,
                           "sans_contexte": len(evenements), "eligible": 0, "trop_ancien": 0},
            "tranche": {k: tranche[k] for k in ("n", "shards_lus", "shards_refuses", "tronque", "complete",
                                                 "raison", "lignes_rejetees")},
            "selection": {"retenus": len(sel["retenus"]), "sans_bornes": len(sel["sans_bornes"]),
                          "octets_retenus": sel["octets_retenus"], "octets_sans_bornes": sel["octets_sans_bornes"]},
            "fenetre_ms": [debut, fin], "raison": raison,
        }
    audit_jointure: dict[str, int] = {}
    resultats = jointure_as_of(evenements, tranche["lignes"],
                               horloge_evenement=horloge_evenement,
                               horloge_serie=lambda ligne: _instant_disponible(ligne, famille),
                               age_max_ms=marge, compteurs=audit_jointure)
    for r in resultats:
        age = r["age_ms"]
        r["contexte_eligible"] = bool(r["contexte"] is not None and age_max_ms is not None and age is not None and age <= age_max_ms)
    avec = sum(1 for r in resultats if r["contexte"] is not None)
    eligible = sum(1 for r in resultats if r["contexte_eligible"])
    trop_ancien = sum(1 for r in resultats if r["contexte"] is not None and age_max_ms is not None
                      and r["age_ms"] is not None and r["age_ms"] > age_max_ms)
    raison = ("FRAICHEUR_NON_CONFIGUREE" if age_max_ms is None and avec else
              "CONTEXTE_TROP_ANCIEN" if trop_ancien else "CONTEXTE_ABSENT" if not avec else "OK")
    return {
        "schema": SCHEMA, "famille": str(famille), "resultats": resultats,
        "couverture": {"evenements": len(resultats), "avec_contexte": avec,
                       "sans_contexte": len(resultats) - avec, "eligible": eligible, "trop_ancien": trop_ancien},
        "tranche": {k: tranche[k] for k in ("n", "shards_lus", "shards_ouverts", "lignes_invalides",
                                                "lignes_sans_horloge", "tronque", "complete", "lecture_complete",
                                                "shards_refuses", "lignes_rejetees")},
        "selection": {"retenus": len(sel["retenus"]), "sans_bornes": len(sel["sans_bornes"]),
                      "octets_retenus": sel["octets_retenus"],
                      "octets_sans_bornes": sel["octets_sans_bornes"]},
        "fenetre_ms": [debut, fin],
        "audit_jointure": audit_jointure,
        "raison": raison,
    }


__all__ = [
    "SCHEMA", "HORLOGE_PAR_FAMILLE", "HORLOGES_DE_REPLI", "MAX_LIGNES_DEFAUT",
    "horloge_de", "instant_de", "selectionner", "flux", "charger",
    "jointure_as_of", "contexte_as_of",
]
