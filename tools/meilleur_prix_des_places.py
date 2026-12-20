"""MEILLEUR PRIX (bbo) DES PLACES, DÉRIVÉ DES CARNETS CryptoHFTData DU COFFRE EXTERNE (17/12/2026).

Florent, 16-17/12/2026 : « Il faut trouver un moyen aussi de récupérer les ticks », « il faut que le labo télécharge les
ticks », « pas de données à la fin sauf sur github ». Nos collecteurs de Binance, Bybit et Bitget se sont arrêtés le
13/12 ; leur meilleur prix n'est publié nulle part tel quel, mais il se reconstruit message par message depuis le carnet
que CryptoHFTData archive (règles et preuve sur BTCUSDT du 12/12 : ``tools/meilleur_prix_carnet.py``, tâche AG).

Ce producteur est une étape du Certificateur (``coffre_derives``, règle du 4/12 : toute donnée dérivée passe par lui) :
  * source : chaque JOUR de carnets compacté d'une place, ``runtime/coffre_certifie/externe/cryptohftdata/<place>/
    orderbook/<jour>.parquet``, vérifié contre son manifeste (palier EXTERNE, taille, SHA-256) avant toute lecture ;
  * UNE lecture du jour (les symboles y sont entremêlés) : un reconstructeur par symbole, les heures d'un symbole
    doivent se suivre (sinon le jour est refusé, rien n'est écrit) ; le carnet continue d'une heure à l'autre ;
  * sortie : ``runtime/coffre_certifie/externe/derives/meilleur_prix/<place>/<jour>.parquet`` (un état par message
    appliqué, prix et tailles en TEXTE exact) et sa fiche ``<jour>.json`` (empreintes de la source et de la sortie,
    bilan par symbole : trous, messages en attente, états croisés). Écrite EN DERNIER : sa présence = jour fait.
  * licence : c'est une donnée dérivée d'un tiers, rangée dans le coffre EXTERNE, donc envoyée au dépôt PRIVÉ
    seulement (jamais au public) ; comme toute donnée, elle peut quitter le PC une fois en ligne, sa fiche reste.

Rien n'est inventé : pas d'état entre deux messages, pas d'état avant la première photo ni après un trou (jusqu'à la
photo suivante). PAPER / lecture seule : aucun réseau ici (un jour retiré du PC est ramené du dépôt privé).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import meilleur_prix_carnet as M  # noqa: E402

SOURCE = Path("runtime") / "coffre_certifie" / "externe" / "cryptohftdata"
SORTIE = Path("runtime") / "coffre_certifie" / "externe" / "derives" / "meilleur_prix"
VERSION = "meilleur_prix_des_places.2026-12-17"
ORIGINE = "EXTERNE (dérivé des carnets CryptoHFTData : jamais SAFE, jamais republié, dépôt privé seulement)"
COLONNES_LUES = ("symbol", "heure_fichier", *M.COLONNES)
LOT_LECTURE = 65_536
LOT_ECRITURE = 200_000


def _schema() -> Any:
    import pyarrow as pa

    return pa.schema([("symbol", pa.string()), ("numero", pa.int64()), ("event_time", pa.int64()),
                      ("transaction_time", pa.int64()), ("achat", pa.string()), ("taille_achat", pa.string()),
                      ("vente", pa.string()), ("taille_vente", pa.string()), ("croise", pa.bool_())])


def _manifeste(chemin: Path) -> dict[str, Any]:
    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    with ouvrir_lecture(chemin.with_name(f"{chemin.stem}.manifeste.json.gz"), "rt", encoding="utf-8") as h:
        preuve = json.load(h)
    if (preuve.get("palier") != "EXTERNE" or preuve.get("jamais_safe") is not True
            or type(preuve.get("octets_parquet")) is not int or not isinstance(preuve.get("parquet_sha256"), str)):
        raise ValueError(f"manifeste du compacté invalide : {chemin.name}")
    return preuve


def _fiche(racine: Path, place: str, jour: str) -> Path:
    return racine / SORTIE / place / f"{jour}.json"


def deja_fait(racine: Path, place: str, jour: str, sha256: str) -> bool:
    """Un jour est fait uniquement si son résultat est intact ici ou identifié au dépôt privé."""
    try:
        fiche = json.loads(_fiche(racine, place, jour).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(fiche, dict) or fiche.get("source_sha256") != sha256 or fiche.get("version") != VERSION:
        return False
    attendu = fiche.get("sortie_sha256")
    if not isinstance(attendu, str) or len(attendu) != 64 or any(c not in "0123456789abcdef" for c in attendu):
        return False
    sortie = racine / SORTIE / place / f"{jour}.parquet"
    try:
        with sortie.open("rb") as flux:
            return hashlib.file_digest(flux, "sha256").hexdigest() == attendu
    except FileNotFoundError:
        import presence_en_ligne as PEL

        return PEL.en_ligne(racine, sortie, sha256=attendu)
    except OSError:
        return False


def _ecrire_json(chemin: Path, contenu: Any) -> None:
    tmp = chemin.with_name(chemin.name + ".tmp")
    tmp.write_bytes((json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    os.replace(tmp, chemin)


def deriver_un_jour(racine: Path, place: str, chemin: Path) -> dict[str, Any]:
    """Un jour de carnets d'une place -> son meilleur prix. Lève ValueError (rien d'écrit) si la source ne suit pas
    son manifeste ou si les heures d'un symbole reculent."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    racine, chemin = Path(racine), Path(chemin)
    preuve = _manifeste(chemin)
    with chemin.open("rb") as flux:
        if os.fstat(flux.fileno()).st_size != preuve["octets_parquet"]:
            raise ValueError(f"{place} {chemin.name} : taille différente du manifeste")
        source_sha = hashlib.file_digest(flux, "sha256").hexdigest()
    if source_sha != preuve["parquet_sha256"]:
        raise ValueError(f"{place} {chemin.name} : empreinte différente du manifeste")
    jour = chemin.stem
    dossier = racine / SORTIE / place
    dossier.mkdir(parents=True, exist_ok=True)
    sortie, tmp = dossier / f"{jour}.parquet", dossier / f"{jour}.parquet.tmp"
    schema = _schema()
    reconstructeurs: dict[str, M.Reconstructeur] = {}
    heures: dict[str, int] = {}
    tampon: dict[str, list[Any]] = {nom: [] for nom in schema.names}
    etats = 0

    def garder(symbole: str, liste: list[M.Etat]) -> None:
        for e in liste:
            garder_un(symbole, e)

    def garder_un(symbole: str, e: M.Etat) -> None:
        for nom, valeur in (("symbol", symbole), ("numero", e.numero), ("event_time", e.event_time),
                            ("transaction_time", e.transaction_time), ("achat", str(e.achat)),
                            ("taille_achat", str(e.taille_achat)), ("vente", str(e.vente)),
                            ("taille_vente", str(e.taille_vente)), ("croise", e.croise)):
            tampon[nom].append(valeur)

    def vider(ecrivain: Any) -> int:
        n = len(tampon["symbol"])
        if n:
            ecrivain.write_table(pa.table({nom: pa.array(tampon[nom], type=schema.field(nom).type)
                                           for nom in schema.names}, schema=schema))
            for valeurs in tampon.values():
                valeurs.clear()
        return n

    try:
        with pq.ParquetWriter(tmp, schema) as ecrivain:
            symbole_courant = heure_courante = r = None
            for lot in pq.ParquetFile(chemin).iter_batches(batch_size=LOT_LECTURE, columns=list(COLONNES_LUES)):
                # par colonnes (17/12/2026) : un dictionnaire par ligne coûtait les deux tiers du temps
                for symbole, heure, *valeurs in zip(*(lot.column(c).to_pylist() for c in COLONNES_LUES), strict=True):
                    if symbole != symbole_courant or heure != heure_courante:
                        if heure < heures.get(symbole, heure):
                            raise ValueError(f"{place} {jour} {symbole} : l'heure {heure} arrive après l'heure "
                                             f"{heures[symbole]} (ordre du fichier) : jour refusé")
                        heures[symbole] = heure
                        r = reconstructeurs.get(symbole)
                        if r is None:
                            r = reconstructeurs[symbole] = M.Reconstructeur(place)
                        symbole_courant, heure_courante = symbole, heure
                    if (e := r.valeurs(*valeurs)) is not None:
                        garder_un(symbole, e)
                if len(tampon["symbol"]) >= LOT_ECRITURE:
                    etats += vider(ecrivain)
            for symbole in sorted(reconstructeurs):
                garder(symbole, reconstructeurs[symbole].finir())
            etats += vider(ecrivain)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    with tmp.open("rb") as flux:
        sortie_sha = hashlib.file_digest(flux, "sha256").hexdigest()
    os.replace(tmp, sortie)
    par_symbole = {}
    for symbole, r in sorted(reconstructeurs.items()):
        b = r.bilan
        par_symbole[symbole] = {"messages": b.messages, "photos": b.photos, "appliques": b.appliques,
                                "etats": b.etats, "trous": b.trous, "en_attente": b.en_attente, "anciens": b.anciens,
                                "croises": b.croises, "un_cote_vide": b.un_cote_vide,
                                "premiers_trous": b.details_trous[:5]}
    fiche = {"version": VERSION, "place": place, "jour": jour, "origine": ORIGINE, "paper_read_only": True,
             "real_execution": False, "source": chemin.relative_to(racine).as_posix(), "source_sha256": source_sha,
             "source_octets": preuve["octets_parquet"], "sortie": sortie.relative_to(racine).as_posix(),
             "sortie_sha256": sortie_sha, "etats": etats, "symboles": len(par_symbole), "par_symbole": par_symbole,
             "regles": "un état par message appliqué (deux côtés) ; chaîne suivie par place ; trou = carnet jeté "
                       "jusqu'à la photo suivante ; jamais d'état inventé ; prix et tailles en texte exact",
             "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    _ecrire_json(_fiche(racine, place, jour), fiche)
    return fiche


def _jours(racine: Path, place: str) -> list[str]:
    """Les jours de carnets de la place : sur le disque, et ceux déjà partis au dépôt privé (index des tiers)."""
    import presence_en_ligne as PEL

    dossier = racine / SOURCE / place / "orderbook"
    jours = {p.stem for p in dossier.glob("????-??-??.parquet")} if dossier.is_dir() else set()
    jours |= {n for n in PEL.noms_en_ligne(racine, dossier, ".parquet") if len(n) == len("AAAA-MM-JJ")}
    return sorted(jours)


def produire(racine: Path, *, dire: Callable[[str], None] = print, budget_fin: float | None = None,
             maximum: int | None = None) -> dict[str, Any]:
    """Dérive chaque jour pas encore fait (le plus ancien d'abord), place après place. Incrémental et borné."""
    import presence_en_ligne as PEL

    racine = Path(racine)
    bilan: dict[str, Any] = {"nouveaux": 0, "deja_faits": 0, "refus": [], "arret": None}
    for place in M.PLACES:
        for jour in _jours(racine, place):
            chemin = racine / SOURCE / place / "orderbook" / f"{jour}.parquet"
            try:
                manifeste = chemin.with_name(f"{jour}.manifeste.json.gz")
                if not PEL.present_ou_ramene(racine, manifeste):
                    raise ValueError(f"{place} {jour} : manifeste du compacté introuvable (ni disque, ni dépôt privé)")
                if deja_fait(racine, place, jour, _manifeste(chemin)["parquet_sha256"]):
                    bilan["deja_faits"] += 1
                    continue
                if (budget_fin is not None and time.monotonic() > budget_fin) or (
                        maximum is not None and bilan["nouveaux"] >= maximum):
                    bilan["arret"] = bilan["arret"] or "budget atteint : la suite au passage suivant"
                    continue
                if not PEL.present_ou_ramene(racine, chemin):
                    raise ValueError(f"{place} {jour} : carnets compactés introuvables (ni disque, ni dépôt privé)")
                fiche = deriver_un_jour(racine, place, chemin)
            except ValueError as erreur:
                bilan["refus"].append({"place": place, "jour": jour, "raison": str(erreur)})
                bilan["arret"] = f"{len(bilan['refus'])} jour(s) refusé(s) : {bilan['refus'][0]['raison']}"
                dire(f"   [REFUS] {erreur}")
                continue
            bilan["nouveaux"] += 1
            dire(f"   meilleur prix {place} {jour} : {fiche['etats']} états sur {fiche['symboles']} symboles")
    return bilan


__all__ = ["ORIGINE", "SORTIE", "SOURCE", "VERSION", "deja_fait", "deriver_un_jour", "produire"]
