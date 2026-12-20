"""Verifie hors ligne un couple recu/carnet deja telecharge, sans admission au labo."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow.parquet as pq

from hl_observer.backtesting.lecteur_telechargements import LecteurTelechargements


def _exiger(condition, message: str) -> None:
    if not condition:
        raise ValueError(message)


def verifier(recu: Path, carnet: Path, *, jour: str, heure: str, marche: str,
             sha_recu: str | None = None) -> dict:
    """Limite la lecture a la cle attendue, sans repli et sans ecriture persistante."""
    _exiger(re.fullmatch(r"[0-9]{2}", heure) and int(heure) < 24, "Heure UTC invalide")
    _exiger(re.fullmatch(r"[A-Za-z0-9@._-]+", marche) and marche not in {".", ".."},
             "Nom de marche invalide")
    debut = (date.fromisoformat(jour) - date(1970, 1, 1)).days * 86400 + int(heure) * 3600
    cle = f"hyperliquid_futures/{jour}/{heure}/{marche}_orderbook.parquet"
    recu_brut = recu.read_bytes()
    if sha_recu is not None:
        _exiger(hashlib.sha256(recu_brut).hexdigest() == sha_recu, "Empreinte du recu incorrecte")
    r = json.loads(recu_brut)
    cible = r.get("cible", {})
    _exiger((cible.get("jour"), cible.get("heure"), cible.get("marche")) == (jour, heure, marche)
             and r.get("cle_source") == cle, "Recu hors de la cible demandee")
    _exiger(r.get("schema") == "alina.reparation.historique.v1"
             and r.get("etat") == "COMPLEMENT_HISTORIQUE_VERIFIE"
             and r.get("source") == "CryptoHFTData / hyperliquid_futures / orderbook"
             and r.get("horloge") == "event_time_source"
             and r.get("reception_alina_restituee") is False
             and r.get("continuite_prouvee") is False, "Provenance du recu non conforme")
    intervalles = cible.get("intervalles")
    _exiger(isinstance(intervalles, list) and bool(intervalles), "Aucun trou cible")
    secondes_cibles = set()
    for intervalle in intervalles:
        _exiger(isinstance(intervalle, list) and len(intervalle) == 2
                 and all(type(v) is int for v in intervalle), "Intervalle invalide")
        a, b = intervalle
        _exiger(debut <= a < b <= debut + 3600, "Intervalle hors de l'heure cible")
        s = set(range(a, b))
        _exiger(not secondes_cibles.intersection(s), "Intervalles superposes")
        secondes_cibles.update(s)
    _exiger(len(secondes_cibles) == cible.get("secondes_non_observees"), "Taille du trou incoherente")
    raw = carnet.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    _exiger(bool(raw) and len(raw) == r.get("octets") and digest == r.get("sha256"),
             "Empreinte ou taille du carnet incorrecte")
    _exiger(pq.ParquetFile(io.BytesIO(raw)).metadata.num_rows == r.get("lignes"),
             "Nombre de lignes du carnet incoherent")
    requetes = []

    def lire(key):
        requetes.append(key)
        _exiger(key == cle and len(requetes) == 1, "Lecture hors cible ou repetee")
        return raw

    def interdit(*args, **kwargs):
        raise ValueError("Repli interdit pendant la verification")

    with TemporaryDirectory(prefix="alina-complement-froid-") as racine:
        lecteur = LecteurTelechargements(racine, vaults=[], lire_chd=lire, restaurer_sqd=interdit,
                                         pause_s=0, paralleles=1)
        carnets = list(lecteur.lignes_carnets([marche], min(secondes_cibles)*1000, max(secondes_cibles)*1000))
        _exiger(requetes == [cle] and list(lecteur.prendre_les_empreintes().values()) == [digest],
                 "Le lecteur n'a pas relu exactement le carnet attendu")
    secondes_lues = set()
    dans_trous = 0
    for ligne in carnets:
        _exiger(ligne.get("coin") == marche and ligne.get("source") == "CRYPTOHFTDATA_L2_WS"
                 and ligne.get("data_origin") == "REAL_OBSERVED_EXTERNAL"
                 and ligne.get("paper_read_only") is True
                 and ligne.get("real_execution") is False, "Provenance du lecteur non conforme")
        sec = ligne["exchange_ts_ms"] // 1000
        if sec in secondes_cibles:
            secondes_lues.add(sec)
            dans_trous += 1
    reste = len(secondes_cibles) - len(secondes_lues)
    _exiger(bool(secondes_lues) and len(secondes_lues) == r.get("secondes_externes_nouvelles")
             and reste == r.get("secondes_restantes_non_observees"),
             "Secondes reconstruites differentes du recu ou aucune seconde")
    return {"cible": cible, "cle_source": cle, "sha256": digest, "horloge": "event_time_source",
            "reception_alina_restituee": False, "continuite_prouvee": False,
            "secondes_reconstruites": len(secondes_lues), "secondes_restantes_non_observees": reste,
            "carnets_dans_trous": dans_trous, "carnets_sur_heure_chargee": len(carnets)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recu", type=Path)
    parser.add_argument("carnet", type=Path)
    parser.add_argument("--jour", required=True)
    parser.add_argument("--heure", required=True)
    parser.add_argument("--marche", required=True)
    parser.add_argument("--sha-recu", help="Empreinte du recu obtenue independamment")
    args = parser.parse_args()
    try:
        resultat = verifier(args.recu, args.carnet, jour=args.jour, heure=args.heure,
                            marche=args.marche, sha_recu=args.sha_recu)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(2, f"VERIFICATION REFUSEE : {exc}\n")
    print(json.dumps(resultat, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
