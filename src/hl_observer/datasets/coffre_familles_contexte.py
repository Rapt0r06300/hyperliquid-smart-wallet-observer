"""Certification des flux de contexte : prix allMids, contexte d'actif (funding, OI),
liquidations, overshoots, carnets et dispersion cross-venue.
"""
from __future__ import annotations

from typing import Any

from hl_observer.datasets.coffre_socle import (
    _FUTUR_TOLERANCE_MS,
    PASS,
    QUARANTAINE,
    REPARE,
    _canonical_coin,
    _entier_positif,
    _nombre_fini,
)


def _ts_secondes_en_ms(value: Any, *, now_ms: int) -> tuple[int | None, str]:
    """Convertit un timestamp en secondes sans multiplier une valeur hors domaine."""
    secondes = _nombre_fini(value)
    if secondes is None or secondes <= 0:
        return None, "timestamp_absent"
    # La borne précède la multiplication : un float fini tel que 1e308 peut donner
    # +inf après *1000 et faire lever OverflowError lors de int(+inf).
    if secondes > (now_ms + _FUTUR_TOLERANCE_MS) / 1000:
        return None, "timestamp_futur"
    ts_ms = int(secondes * 1000)
    if ts_ms <= 0:
        return None, "timestamp_absent"
    return ts_ms, ""


def certifier_allmids(record: Any, *, source: str, now_ms: int,
                      ) -> tuple[dict[str, Any] | None, str, str]:
    """Certifie des mids de référence et date leur disponibilité à la réception réelle.

    Le ``ts_ms`` de sortie est l'instant de disponibilité, pas un timestamp de marché
    antérieur. Seul le collecteur local allMids documente historiquement ``ts_ms`` comme
    heure de capture/réception ; les autres sources doivent fournir une réception.
    Ces prix restent explicitement impropres à remplacer une preuve L2.
    """
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    ts_raw = _entier_positif(record.get("ts_ms"))
    observed = None
    for field in ("observed_at_ms", "event_ts_ms", "ts_ms"):
        if field in record:
            observed = _entier_positif(record.get(field))
            if observed is None:
                return None, QUARANTAINE, "timestamp_observation_invalide"
            break
    received = None
    for field in ("received_at_ms", "fetched_at_ms"):
        if field in record:
            received = _entier_positif(record.get(field))
            if received is None:
                return None, QUARANTAINE, "reception_invalide"
            break
    availability_basis = "received_at_ms"
    if received is None and str(source).strip().upper() == "HYPERLIQUID_ALLMIDS":
        # tools/collecter_allmids.py écrit ts_ms après le fetch, à l'instant de réception.
        received = ts_raw
        observed = None
        for field in ("observed_at_ms", "event_ts_ms"):
            if field in record:
                observed = _entier_positif(record.get(field))
                if observed is None:
                    return None, QUARANTAINE, "timestamp_observation_invalide"
                break
        availability_basis = "collector_capture_timestamp"
    if received is None:
        return None, QUARANTAINE, "reception_absente"
    if observed is not None and observed > received:
        return None, QUARANTAINE, "reception_avant_observation"
    if received > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    if observed is not None and observed > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    brut = record.get("mids")
    if not isinstance(brut, dict) or not brut:
        return None, QUARANTAINE, "mids_absent"
    mids: dict[str, float] = {}
    raw_keys: dict[str, str] = {}
    excluded: list[dict[str, str]] = []
    for c, v in brut.items():
        if not isinstance(c, str):
            excluded.append({"key": str(c), "reason": "market_key_invalid"})
            continue
        market = _canonical_coin(c)
        if not market or any(char.isspace() or ord(char) < 32 for char in market):
            excluded.append({"key": c, "reason": "market_key_invalid"})
            continue
        if market in raw_keys:
            return None, QUARANTAINE, "marche_normalise_en_collision"
        raw_keys[market] = c
        px = _nombre_fini(v)
        if px is None or px <= 0:
            excluded.append({"key": c, "reason": "mid_invalid"})
            continue
        mids[market] = px
    if not mids:
        return None, QUARANTAINE, "aucun_mid_valide"
    available_at = max(received, observed or received)
    out = {
        "ts_ms": available_at,
        "observed_at_ms": observed,
        "received_at_ms": received,
        "available_at_ms": available_at,
        "causal_forward_eligible": True,
        "availability_basis": availability_basis,
        "evidence_role": "REFERENCE_MID_ONLY",
        "l2_execution_evidence": False,
        "n": len(mids),
        "mids": mids,
        "source": str(record.get("source") or source),
    }
    if excluded:
        out["excluded_entries"] = excluded
    return out, (REPARE if excluded else PASS), "entrees_allmids_exclues" if excluded else ""


def certifier_asset_ctx(record: Any, *, source: str, now_ms: int,
                        ) -> tuple[dict[str, Any] | None, str, str]:
    """Contexte marché (OI/funding/mark/oracle/premium). Replayable si coin, ts causal,
    et au moins mark OU oracle > 0."""
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    out = dict(record)
    coin = _canonical_coin(record.get("coin"))
    if not coin:
        return None, QUARANTAINE, "coin_absent"
    out["coin"] = coin
    ts = _entier_positif(record.get("ts_ms"))
    if ts is None:
        return None, QUARANTAINE, "timestamp_absent"
    if ts > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    invalid_fields: dict[str, str] = {}
    field_quality: dict[str, str] = {"mark": "MISSING", "oracle": "MISSING"}
    for field in ("mark", "oracle"):
        if field not in record:
            continue
        value = _nombre_fini(record.get(field))
        if value is None or value <= 0:
            out[field] = None
            invalid_fields[field] = "must_be_finite_and_positive"
            field_quality[field] = "INVALID"
        else:
            out[field] = value
            field_quality[field] = "VALID"
    funding_quality: list[str] = []
    for field in ("funding", "fundingRate", "funding_rate"):
        if field not in record:
            continue
        value = _nombre_fini(record.get(field))
        if value is None:
            out[field] = None
            invalid_fields[field] = "must_be_finite"
            field_quality[field] = "INVALID"
            funding_quality.append("INVALID")
        else:
            out[field] = value
            field_quality[field] = "VALID"
            funding_quality.append("VALID")
    mark = _nombre_fini(out.get("mark"))
    oracle = _nombre_fini(out.get("oracle"))
    if (mark is None or mark <= 0) and (oracle is None or oracle <= 0):
        return None, QUARANTAINE, "ni_mark_ni_oracle"
    out["ts_ms"] = ts
    out["source"] = str(record.get("source") or source)
    out["field_quality"] = field_quality
    out["coverage"] = {
        "price": "AVAILABLE" if (mark is not None and mark > 0) or (oracle is not None and oracle > 0)
        else "UNAVAILABLE",
        "mark": field_quality["mark"],
        "oracle": field_quality["oracle"],
        "funding": ("INVALID" if "INVALID" in funding_quality else
                    "AVAILABLE" if "VALID" in funding_quality else "MISSING"),
    }
    if invalid_fields:
        return out, REPARE, "champs_economiques_invalides"
    return out, PASS, ""


def certifier_liquidation(record: Any, *, source: str, now_ms: int,
                          ) -> tuple[dict[str, Any] | None, str, str]:
    """Liquidation confirmée (événement réel). Replayable si coin, px>0, sz>0, ts causal."""
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    out = dict(record)
    coin = _canonical_coin(record.get("coin"))
    if not coin:
        return None, QUARANTAINE, "coin_absent"
    out["coin"] = coin
    px = _nombre_fini(record.get("px"))
    if px is None or px <= 0:
        return None, QUARANTAINE, "px_invalide"
    sz = _nombre_fini(record.get("sz"))
    if sz is None or sz <= 0:
        return None, QUARANTAINE, "sz_invalide"
    out["px"], out["sz"] = px, sz
    ts = _entier_positif(record.get("ts_ms")) or _entier_positif(record.get("observed_at_ms"))
    if ts is None:
        return None, QUARANTAINE, "timestamp_absent"
    if ts > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    out["ts_ms"] = ts
    out["source"] = str(record.get("source") or source)
    return out, PASS, ""


def certifier_overshoot(record: Any, *, source: str, now_ms: int,
                        ) -> tuple[dict[str, Any] | None, str, str]:
    """Overshoot de liquidation (mesure oracle↔mid + réversion). Replayable si coin,
    overshoot_bps fini, ts causal. ``ts0`` est en SECONDES -> normalisé en ms."""
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    out = dict(record)
    coin = _canonical_coin(record.get("coin"))
    if not coin:
        return None, QUARANTAINE, "coin_absent"
    out["coin"] = coin
    ov = _nombre_fini(record.get("overshoot_bps"))
    if ov is None:
        return None, QUARANTAINE, "overshoot_bps_absent"
    ts = _entier_positif(record.get("ts_ms"))
    if ts is None:
        ts, reason = _ts_secondes_en_ms(record.get("ts0"), now_ms=now_ms)
        if reason == "timestamp_futur":
            return None, QUARANTAINE, reason
    if ts is None:
        return None, QUARANTAINE, "timestamp_absent"
    if ts > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    out["ts_ms"] = ts
    out["overshoot_bps"] = ov
    out["source"] = str(record.get("source") or source)
    return out, PASS, ""


def certifier_venue(record: Any, *, source: str, now_ms: int,
                    ) -> tuple[dict[str, Any] | None, str, str]:
    """Carnet cross-venue (HL vs Binance, top-of-book). Replayable si coin, ts causal,
    et un top-of-book positif d'au moins une venue."""
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    out = dict(record)
    coin = _canonical_coin(record.get("coin"))
    if not coin:
        return None, QUARANTAINE, "coin_absent"
    out["coin"] = coin
    hl = (_nombre_fini(record.get("hl_bid")), _nombre_fini(record.get("hl_ask")))
    bn = (_nombre_fini(record.get("bin_bid")), _nombre_fini(record.get("bin_ask")))
    ok_hl = all(x is not None and x > 0 for x in hl)
    ok_bn = all(x is not None and x > 0 for x in bn)
    if not (ok_hl or ok_bn):
        return None, QUARANTAINE, "aucun_top_of_book_valide"
    ts = _entier_positif(record.get("snapshot_ts_ms")) or _entier_positif(record.get("hl_received_at_ms"))
    if ts is None:
        return None, QUARANTAINE, "timestamp_absent"
    if ts > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    out["snapshot_ts_ms"] = ts
    out["source"] = str(record.get("source") or source)
    return out, PASS, ""


def certifier_dispersion(record: Any, *, source: str, now_ms: int,
                         ) -> tuple[dict[str, Any] | None, str, str]:
    """Dispersion cross-venue (bps). Replayable si coin, dispersion_bps_h fini, ts causal.
    ``ts`` est en SECONDES -> normalisé en ms."""
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    out = dict(record)
    coin = _canonical_coin(record.get("coin"))
    if not coin:
        return None, QUARANTAINE, "coin_absent"
    out["coin"] = coin
    disp = _nombre_fini(record.get("dispersion_bps_h"))
    if disp is None:
        return None, QUARANTAINE, "dispersion_absente"
    out["dispersion_bps_h"] = disp
    ts = _entier_positif(record.get("ts_ms"))
    if ts is None:
        ts, reason = _ts_secondes_en_ms(record.get("ts"), now_ms=now_ms)
        if reason == "timestamp_futur":
            return None, QUARANTAINE, reason
    if ts is None:
        return None, QUARANTAINE, "timestamp_absent"
    if ts > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    out["ts_ms"] = ts
    out["source"] = str(record.get("source") or source)
    return out, PASS, ""


def certifier_twap(record: Any, *, source: str, now_ms: int,
                   ) -> tuple[dict[str, Any] | None, str, str]:
    """8/12/2026 — TWAP d'un compte suivi (historique ``twapHistory``) : un ÉVÉNEMENT de statut (activé, fini,
    interrompu…). Daté par l'heure de ce statut (``statut_s``, en secondes, reprise telle quelle en ``ts_ms``).
    Valide si compte, identifiant, coin, statut et heure du statut sont présents, et les tailles cohérentes."""
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    compte = str(record.get("user") or "").strip().lower()
    if not (compte.startswith("0x") and len(compte) == 42):
        return None, QUARANTAINE, "compte_absent"
    # 9/12/2026 : la source ne donne pas d'identifiant à certaines vraies TWAP (570 sur 31 760, dont 284 exécutées) ;
    # absent, il est accepté (l'identité reste unique) ; présent, il doit être un entier positif.
    if record.get("twap_id") is not None and _entier_positif(record.get("twap_id")) is None:
        return None, QUARANTAINE, "twap_id_invalide"
    coin = _canonical_coin(record.get("coin"))
    if not coin:
        return None, QUARANTAINE, "coin_absent"
    statut = record.get("statut")
    if not isinstance(statut, str) or not statut.strip():
        return None, QUARANTAINE, "statut_absent"
    statut_s = _entier_positif(record.get("statut_s"))
    if statut_s is None:
        return None, QUARANTAINE, "heure_du_statut_absente"
    ts = statut_s * 1000
    if ts > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    taille = _nombre_fini(record.get("taille"))
    if taille is None or taille <= 0:
        return None, QUARANTAINE, "taille_invalide"
    executee = _nombre_fini(record.get("taille_executee"))
    if executee is None or executee < 0:
        return None, QUARANTAINE, "taille_executee_invalide"
    out = dict(record)
    out["coin"] = coin
    out["ts_ms"] = ts
    out["source"] = str(record.get("source") or source)
    return out, PASS, ""


def certifier_spot_ctx(record: Any, *, source: str, now_ms: int,
                       ) -> tuple[dict[str, Any] | None, str, str]:
    """8/12/2026 — contexte du COMPTANT (``spotMetaAndAssetCtxs``) : une paire, un instant, et au moins un prix
    (mark ou mid) > 0."""
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    paire = str(record.get("paire") or "").strip()
    if not paire:
        return None, QUARANTAINE, "paire_absente"
    ts = _entier_positif(record.get("ts_ms"))
    if ts is None:
        return None, QUARANTAINE, "timestamp_absent"
    if ts > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    mark = _nombre_fini(record.get("mark"))
    mid = _nombre_fini(record.get("mid"))
    if (mark is None or mark <= 0) and (mid is None or mid <= 0):
        return None, QUARANTAINE, "ni_mark_ni_mid"
    out = dict(record)
    out["ts_ms"] = ts
    out["source"] = str(record.get("source") or source)
    return out, PASS, ""


def certifier_grappe_liquidation(record: Any, *, source: str, now_ms: int,
                                 ) -> tuple[dict[str, Any] | None, str, str]:
    """9/12/2026 — une grappe de la carte des liquidations : à l'instant ``ts_ms``, les prix de liquidation
    (``liquidationPx``) des comptes SUIVIS regroupés par niveau de prix (``market/liquidation_recorder.py``). Donnée
    DÉRIVÉE d'observations réelles, borgne par construction (seuls les comptes suivis), jamais une estimation.
    Valide si l'instant, le coin, le sens (BUY/SELL), un prix > 0, un notionnel >= 0, au moins un compte et une
    distance finie sont présents."""
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    ts = _entier_positif(record.get("ts_ms"))
    if ts is None:
        return None, QUARANTAINE, "ts_absent"
    if ts > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    coin = _canonical_coin(record.get("coin"))
    if not coin:
        return None, QUARANTAINE, "coin_absent"
    if record.get("sens") not in ("BUY", "SELL"):
        return None, QUARANTAINE, "sens_invalide"
    prix = _nombre_fini(record.get("prix"))
    if prix is None or prix <= 0:
        return None, QUARANTAINE, "prix_invalide"
    notionnel = _nombre_fini(record.get("notionnel_usd"))
    if notionnel is None or notionnel < 0:
        return None, QUARANTAINE, "notionnel_invalide"
    if _entier_positif(record.get("n_wallets")) is None:
        return None, QUARANTAINE, "n_wallets_invalide"
    if _nombre_fini(record.get("distance_bps")) is None:
        return None, QUARANTAINE, "distance_invalide"
    out = dict(record)
    out["coin"] = coin
    out["ts_ms"] = ts
    out["source"] = str(record.get("source") or source)
    return out, PASS, ""


def certifier_issue_hip4(record: Any, *, source: str, now_ms: int) -> tuple[dict[str, Any] | None, str, str]:
    """10/12/2026 — l'issue d'un marché HIP-4 réglé, réponse brute de `settledOutcome` (collecte unique autorisée par
    Florent, `tools/collecter_issues_hip4.py`). Datée par sa RÉCEPTION (`recu_ms`, reprise en `ts_ms`) ; rattrapée
    après coup, jamais une observation en direct (`causal_observation` = False). Valide si la réponse est 200, que
    sa description porte le même numéro de marché et que l'issue (`settleFraction`) est un nombre de 0 à 1 — une
    issue PERDANTE (0) est une vraie issue."""
    if not isinstance(record, dict):
        return None, QUARANTAINE, "non_objet"
    ts = _entier_positif(record.get("recu_ms"))
    if ts is None:
        return None, QUARANTAINE, "ts_absent"
    if ts > now_ms + _FUTUR_TOLERANCE_MS:
        return None, QUARANTAINE, "timestamp_futur"
    if record.get("http") != 200:
        return None, QUARANTAINE, "reponse_non_200"
    reponse = record.get("reponse")
    spec = reponse.get("spec") if isinstance(reponse, dict) else None
    if not isinstance(spec, dict):
        return None, QUARANTAINE, "reponse_sans_description"
    numero = record.get("outcome")
    if type(numero) is not int or numero < 0 or spec.get("outcome") != numero:      # le marché n° 0 existe
        return None, QUARANTAINE, "numero_de_marche_incoherent"
    fraction = _nombre_fini(reponse.get("settleFraction"))
    if fraction is None or not 0.0 <= fraction <= 1.0:
        return None, QUARANTAINE, "issue_invalide"
    out = dict(record)
    out["ts_ms"] = ts
    out["source"] = str(record.get("source") or source)
    out["causal_observation"] = False
    return out, PASS, ""
