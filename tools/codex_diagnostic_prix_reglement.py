"""Examine les observations externes autour d'un règlement, sans les certifier."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
SOURCE = "https://www.cryptohftdata.com/docs/wire-format-hyperliquid-futures"
COLONNES = ("symbol", "event_time", "received_time", "index_price", "funding_rate")
FENETRE_MS = 60_000  # Fenêtre descriptive, jamais une tolérance de preuve.


def _decimal(valeur: Any, *, positif: bool) -> str | None:
    if not isinstance(valeur, (str, int, float, Decimal)) or isinstance(valeur, bool):
        return None
    try:
        nombre = Decimal(str(valeur))
    except InvalidOperation:
        return None
    if not nombre.is_finite() or (positif and nombre <= 0):
        return None
    return str(nombre)


def resumer(lignes: Iterable[Mapping[str, Any]], coin: str, instant_ms: int) -> dict:
    """Sépare le dernier prix reçu à temps du premier événement postérieur."""
    if not isinstance(coin, str) or not coin or type(instant_ms) is not int or instant_ms <= 0:
        raise ValueError("marché ou instant invalide")
    avant = apres = None
    vus: dict[tuple[int, int], tuple[str, str | None]] = {}
    invalides = 0
    for ligne in lignes:
        if ligne.get("symbol") != coin:
            continue
        event, recu = ligne.get("event_time"), ligne.get("received_time")
        if type(event) is not int or type(recu) is not int or event <= 0 or recu < event * 1_000_000:
            invalides += 1
            continue
        if abs(event - instant_ms) > FENETRE_MS:
            continue
        oracle = _decimal(ligne.get("index_price"), positif=True)
        taux = _decimal(ligne.get("funding_rate"), positif=False)
        if oracle is None:
            invalides += 1
            continue
        cle, valeur = (event, recu), (oracle, taux)
        if cle in vus:
            if vus[cle] != valeur:
                raise ValueError("observations contradictoires pour la même identité")
            continue
        vus[cle] = valeur
        if len(vus) > 100_000:
            raise ValueError("budget d’observations dépassé")
        observation = {"event_ms": event, "recu_ns": recu, "oracle_index": oracle,
                       "taux_indicatif": taux, "ecart_ms": event - instant_ms}
        if event <= instant_ms and recu <= instant_ms * 1_000_000:
            if avant is None or (event, recu) > (avant["event_ms"], avant["recu_ns"]):
                avant = observation
        elif event > instant_ms and (apres is None or (event, recu) < (apres["event_ms"], apres["recu_ns"])):
            apres = observation
    return {"dernier_recu_a_temps": avant, "premier_evenement_apres": apres,
            "observations_invalides": invalides, "observations_distinctes_dans_fenetre": len(vus),
            "prix_exact_de_reglement_prouve": False, "preuve_economique": False}


def empreinte(chemin: Path) -> str:
    with chemin.open("rb") as flux:
        return hashlib.file_digest(flux, "sha256").hexdigest()


def examiner(racine: Path, coin: str, instant_ms: int, sha_attendu: str) -> dict:
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    if type(instant_ms) is not int or instant_ms <= 0:
        raise ValueError("instant invalide")
    jour = datetime.fromtimestamp(instant_ms / 1000, timezone.utc).date().isoformat()
    base = (racine / "runtime/coffre_certifie/externe/cryptohftdata/hyperliquid_futures/mark_price").resolve()
    chemin = (base / f"{jour}.parquet").resolve()
    if not chemin.is_relative_to(base) or not chemin.is_file() or chemin.stat().st_size > 64 * 1024**2:
        raise ValueError("fichier absent ou hors budget")
    if len(sha_attendu) != 64 or empreinte(chemin) != sha_attendu:
        raise ValueError("empreinte physique différente")
    fichier = pq.ParquetFile(chemin)
    if fichier.metadata.num_rows > 5_000_000 or not set(COLONNES).issubset(fichier.schema_arrow.names):
        raise ValueError("schéma invalide ou budget de lignes dépassé")

    def lignes():
        for lot in fichier.iter_batches(batch_size=65_536, columns=list(COLONNES), use_threads=False):
            table = lot.filter(pc.equal(lot.column("symbol"), coin))
            yield from table.to_pylist()

    resultat = resumer(lignes(), coin, instant_ms)
    if empreinte(chemin) != sha_attendu:
        raise ValueError("fichier modifié pendant la lecture")
    return {**resultat, "coin": coin, "instant_ms": instant_ms, "fenetre_ms": FENETRE_MS,
            "source_locale": chemin.relative_to(racine.resolve()).as_posix(), "sha256_physique": sha_attendu,
            "documentation_champ": SOURCE, "provenance": "EXTERNAL_HISTORICAL_LOCAL",
            "limites": ["La cadence ne prouve pas le prix exact utilisé au règlement.",
                        "Le taux courant n’est pas un paiement réglé et la quantité du copieur reste à joindre.",
                        "Aucune admission SAFE ni valorisation économique."]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coin", required=True)
    parser.add_argument("--instant-ms", type=int, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    rapport = examiner(RACINE, args.coin, args.instant_ms, args.sha256)
    rapport["outil_sha256"] = empreinte(Path(__file__))
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"coin": args.coin, "preuve_economique": False,
                      "dernier_recu_a_temps": rapport["dernier_recu_a_temps"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
