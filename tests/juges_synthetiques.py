"""Données SYNTHÉTIQUES des juges 8 h (aucune donnée réelle) : corpus de tranches préparées par le vrai code de la
phase 1 (``preparer_tranche``), coffre de bougies de 5 minutes, pré-enregistrements des deux juges.

Écrit par Grok Bot (tâche F, 15/12/2026, ``synthetique.py``) ; repris par Claude le 15/12/2026 avec une seule
adaptation : les signaux portent ``signal_source = LIVE_WS`` et ``signal_time_basis = LOCAL_RECEIPT``, sinon le filtre
local des signaux causaux (``derive_apres_signal._lire_les_signaux``) les écarte tous."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
from pathlib import Path

JOUR_MS, CINQ_MIN = 86_400_000, 300_000
COINS = ("ETH", "SOL")
LEADERS = ("0xleaderA", "0xleaderB")


def ms(jour: str, heure: int = 0, minute: int = 0, seconde: int = 0) -> int:
    d = dt.datetime.fromisoformat(jour).replace(tzinfo=dt.timezone.utc)
    return int((d + dt.timedelta(hours=heure, minutes=minute, seconds=seconde)).timestamp() * 1000)


def jours_depuis(premier: str, n: int) -> list[str]:
    d = dt.date.fromisoformat(premier)
    return [(d + dt.timedelta(days=k)).isoformat() for k in range(n)]


def ecrire_corpus(corpus: Path, signaux_par_jour: dict[str, list[int]], *, graine: int = 7,
                  non_causaux_par_jour: int = 1) -> int:
    """Une tranche preparee par jour (bornes du jour), via ``preparer_tranche`` : manifestes identiques a la phase 1."""
    from hl_observer.backtesting.copy_vault_labo_deux_phases import preparer_tranche

    hasard, n = random.Random(graine), 0
    for jour, instants in sorted(signaux_par_jour.items()):
        metaordres = []
        for k, instant in enumerate(instants + [instants[0] + 1000] * (non_causaux_par_jour if instants else 0)):
            causal = k < len(instants)
            metaordres.append({
                "metaorder_id": f"{jour}-{k}", "coin": COINS[k % 2], "signal_ts_ms": instant,
                "direction": hasard.choice((-1, 1)), "causal_forward_eligible": causal,
                "vault": LEADERS[k % 2], "signal_source": "LIVE_WS", "signal_time_basis": "LOCAL_RECEIPT",
                "leader_notional_usd_at_signal": hasard.choice((5_000.0, 25_000.0, 250_000.0))})
            n += 1
        debut = ms(jour)
        preparer_tranche(metaordres=metaordres, carnets={}, sortie=corpus / f"{debut}-{debut + JOUR_MS - 1}",
                         tranche=(debut, debut + JOUR_MS - 1))
    return n


def ecrire_coffre(racine: Path, premier: str, dernier: str, *, trous: set[str] = frozenset(), graine: int = 11,
                  autres_coins: int = 0) -> int:
    """Bougies de 5 minutes de ETH, SOL et BTC (+ ``autres_coins`` coins fictifs pour le banc) du ``premier`` au ``dernier`` jour inclus (sauf les jours ``trous``)."""
    hasard = random.Random(graine)
    shard = Path("runtime") / "coffre_certifie" / "candle" / "candles_5m_synthetique.jsonl"
    (racine / shard).parent.mkdir(parents=True, exist_ok=True)
    prix = {"ETH": 3000.0, "SOL": 200.0, "BTC": 90000.0}
    prix.update({f"FICTIF{i:04d}": 1.0 for i in range(autres_coins)})
    debut, fin, n = ms(premier), ms(dernier) + JOUR_MS - CINQ_MIN, 0
    with (racine / shard).open("w", encoding="utf-8") as flux:
        for instant in range(debut, fin + 1, CINQ_MIN):
            jour = dt.datetime.fromtimestamp(instant / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
            for coin in prix:
                prix[coin] *= 1 + hasard.gauss(0, 0.002)
                if jour in trous:
                    continue
                flux.write(json.dumps({"coin": coin, "interval": "5m", "t_ms": instant, "o": round(prix[coin], 6)}) + "\n")
                n += 1
    index = {"shards": [{"famille": "candle", "shard": shard.as_posix(), "ts_min_ms": debut, "ts_max_ms": fin}]}
    (racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(json.dumps(index), encoding="utf-8")
    return n


def ecrire_preenregistrements(espace: Path, longue, gros) -> None:
    espace.mkdir(parents=True, exist_ok=True)
    premier = {"protocole": longue.PROTOCOLE_EN_AVANT, "leaders_geles": sorted(LEADERS), "variante": "en_avant"}
    premier["empreinte_sha256"] = hashlib.sha256(json.dumps(premier, sort_keys=True).encode()).hexdigest()
    (espace / longue.PRE_EN_AVANT).write_text(json.dumps(premier), encoding="utf-8")
    second = {"protocole": gros.PROTOCOLE_SECOND_REGARD, "premier_regard_sha256": premier["empreinte_sha256"],
              "leaders_geles_sha256": hashlib.sha256(json.dumps(sorted(LEADERS)).encode("utf-8")).hexdigest()}
    second["empreinte_sha256"] = hashlib.sha256(json.dumps(second, sort_keys=True).encode()).hexdigest()
    (espace / gros.PRE_SECOND).write_text(json.dumps(second), encoding="utf-8")


def signaux_reguliers(jours: list[str], par_jour: int = 6, *, decalage_s: int = 0) -> dict[str, list[int]]:
    return {jour: [ms(jour, 1 + 3 * k, 7, decalage_s) for k in range(par_jour)] for jour in jours}
