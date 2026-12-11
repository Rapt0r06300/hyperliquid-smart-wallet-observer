"""LOT 5 — COLLECTEUR WS MICROSTRUCTURE DENSE, ISOLÉ (Flo 25/07). Écrit UNIQUEMENT sous research_lab.

Flux WS HL : l2Book (top 20), trades (côté agresseur), bbo (avec bid_sz/ask_sz). Univers ADAPTATIF de 24
coins classés volume × OI × activité de liquidation, actualisable SANS redémarrage. Chaque ligne porte
timestamps exchange + wall + monotonic, niveaux/prix/tailles, séquence, gap détecté, checksum. Append-only +
shards archivés (jamais de suppression valide). 0 slot userFills du main, 0 clé, 0 ordre, 0 signature.

Les parseurs + l'univers sont PURS (testables sans réseau). La boucle WS tourne sur Windows (HL WS injoignable
depuis le sandbox). Nécessite le module `websockets`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))

from hl_observer.research_parallel import isolation as ISO  # noqa: E402

WS_URL = "wss://api.hyperliquid.xyz/ws"
TOP_L2 = 20
UNIVERS_K = 24


# ─────────────── univers adaptatif (PUR) ───────────────
def univers_adaptatif(ctxs: dict, *, k: int = UNIVERS_K, liq_counts: dict | None = None) -> list[str]:
    """Classe les coins par score = volume24h × OI × (1 + nb liquidations récentes). Rend le top-k.
    `ctxs` = {coin: {vol24h, oi, ...}}. Actualisable à chaud (rappeler la fonction, réabonner le delta)."""
    liq_counts = liq_counts or {}
    scores = {}
    for c, d in ctxs.items():
        vol = float(d.get("vol24h") or 0.0)
        oi = float(d.get("oi") or 0.0)
        if vol <= 0 or oi <= 0:
            continue
        scores[c] = vol * oi * (1.0 + liq_counts.get(c, 0))
    return [c for c, _s in sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:k]]


# ─────────────── parseurs WS (PURS) ───────────────
def parser_l2book(msg: dict) -> dict | None:
    """l2Book -> {coin, ts_ex, bids:[(px,sz,n)], asks:[(px,sz,n)]} (top 20). Le `n` (nb d'ordres au niveau)
    est CONSERVE (LOT12) : indispensable au modele de file maker (position devant = sz ET n). Additif :
    [px,sz] (v1) et [px,sz,n] (v2) coexistent, tout parseur lisant l'index 1 (sz) reste valide. None si illisible."""
    try:
        d = msg["data"]
        coin = str(d["coin"]).upper()
        niveaux = d["levels"]
        def _niv(x):
            return [float(x["px"]), float(x["sz"]), int(x.get("n") or 0)]
        bids = [_niv(x) for x in niveaux[0][:TOP_L2]]
        asks = [_niv(x) for x in niveaux[1][:TOP_L2]]
    except (KeyError, TypeError, IndexError, ValueError):
        return None
    return {"flux": "l2book", "coin": coin, "ts_ex": d.get("time"), "bids": bids, "asks": asks}


def parser_trades(msg: dict) -> list[dict]:
    """trades -> [{coin, px, sz, side (+1 achat agressif/−1 vente), ts_ex, tid}]."""
    out = []
    try:
        data = msg["data"]
    except (KeyError, TypeError):
        return out
    for t in data if isinstance(data, list) else []:
        try:
            side = 1 if str(t.get("side")) in ("B", "BUY", "b") else -1
            out.append({"flux": "trade", "coin": str(t["coin"]).upper(), "px": float(t["px"]),
                        "sz": float(t["sz"]), "side": side, "ts_ex": t.get("time"), "tid": t.get("tid")})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def parser_bbo(msg: dict) -> dict | None:
    """bbo -> {coin, ts_ex, bid, bid_sz, ask, ask_sz}. None si illisible (tailles OBLIGATOIRES ici)."""
    try:
        d = msg["data"]
        coin = str(d["coin"]).upper()
        bid, ask = d["bbo"][0], d["bbo"][1]
        return {"flux": "bbo", "coin": coin, "ts_ex": d.get("time"),
                "bid": float(bid["px"]), "bid_sz": float(bid["sz"]), "bid_n": int(bid.get("n") or 0),
                "ask": float(ask["px"]), "ask_sz": float(ask["sz"]), "ask_n": int(ask.get("n") or 0)}
    except (KeyError, TypeError, IndexError, ValueError):
        return None


# ─────────────── écriture dense (séquence, gap, checksum, wall+mono) ───────────────
def ecrire_micro(root: Path, flux: str, lignes: list[dict], *, seqs: dict | None = None) -> int:
    """Append research_lab/data/micro_<flux>.jsonl avec ordre local séparé par flux et coin.

    ``seq`` prouve uniquement l'ordre des écritures de ce flux dans ce processus; sans séquence
    native fournie par la source, il ne prouve aucune continuité des événements exchange.
    """
    if not lignes:
        return 0
    seqs = seqs if seqs is not None else {}
    base = ISO.lab_root(root) / "data"
    base.mkdir(parents=True, exist_ok=True)
    p = base / ("micro_%s.jsonl" % flux)
    now_ms = int(time.time() * 1000); mono = time.monotonic_ns()
    n = 0
    try:
        with p.open("a", encoding="utf-8") as f:
            for l in lignes:
                coin = l.get("coin", "?")
                cle_flux = f"_seq_{flux}_{coin}"
                seq = seqs.get(cle_flux, 0) + 1
                seqs[cle_flux] = seq
                gap = None
                if l.get("ts_ex") is not None:
                    cle_dernier_ts = f"_last_ts_{flux}_{coin}"
                    prev = seqs.get(cle_dernier_ts)
                    if prev is not None and l["ts_ex"] < prev:
                        gap = "TS_RECUL"                 # anomalie d'horloge, pas preuve de perte
                        seqs["_gaps"] = seqs.get("_gaps", 0) + 1
                    seqs[cle_dernier_ts] = l["ts_ex"]
                corps = {**l, "ts_wall_ms": now_ms, "ts_mono_ns": mono, "seq": seq, "gap": gap,
                         "seq_scope": flux, "source_seq": l.get("source_seq"),
                         "sequence_guarantee": "LOCAL_WRITE_ORDER_ONLY",
                         "schema_version": 2, "source": "hl_ws_public", "read_only": True, "real_execution": False}
                corps["checksum"] = hashlib.sha256(
                    json.dumps(corps, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
                f.write(json.dumps(corps, ensure_ascii=False) + "\n")
                n += 1
        ISO.archiver_si_gros(root, "micro_%s" % flux)
    except OSError:
        return n
    return n


#: Cadence du battement CANONIQUE. `preuve_de_vie.SEUIL_HEARTBEAT_MS` juge figé tout battement de
#: plus de 60 s : on bat trois fois plus souvent, pour qu'une passe un peu lente ne fasse jamais
#: passer un collecteur sain pour mort.
BATTEMENT_CANONIQUE_S = 20.0
#: Les reconnexions sont comptées SUR UNE FENÊTRE, pas depuis le début. `preuve_de_vie` déclare
#: « reconnexions excessives » au-delà de 20 : un cumul à vie dépasse 20 en quelques jours de
#: campagne, et l'indicateur SATURE — il dirait « excessif » pour toujours, donc plus rien du tout.
#: Un taux horaire, lui, distingue une campagne saine d'une vraie tempête de quota.
FENETRE_RECONNEXIONS_S = 3600.0


def reconnexions_recentes(horodatages, *, maintenant: float,
                          fenetre_s: float = FENETRE_RECONNEXIONS_S) -> int:
    """Combien de reconnexions dans la dernière `fenetre_s`. PUR, donc testable sans réseau."""
    limite = float(maintenant) - max(0.0, float(fenetre_s))
    total = 0
    for t in (horodatages or ()):
        try:
            if float(t) >= limite:
                total += 1
        except (TypeError, ValueError):
            continue                      # un horodatage illisible ne doit pas faire mentir le compte
    return total


def _heartbeat_micro(root: Path, coins, cpt: dict, seqs: dict | None = None,
                     hb_mod=None) -> None:  # pragma: no cover
    """Heartbeat ENRICHI (LOT12) : ACK reçus, couverture par coin/flux, messages/s, gaps, reconnexions,
    schema_version. Sert de preuve de santé du flux dense.

    15/11/2026 — LE BATTEMENT CANONIQUE NE BATTAIT QU'UNE FOIS, AU DÉMARRAGE.
    Ce collecteur écrivait fidèlement SON fichier (`micro_heartbeat.json`) dans la boucle, mais il
    n'appelait `heartbeat_collecteur.battre()` **qu'une seule fois, avant d'ouvrir le WebSocket**.
    Or c'est ce battement-là — `runtime/research_lab/heartbeats/lab-microstructure.json` — que lit
    `ops/preuve_de_vie`, la preuve de vie officielle du projet.

    Constat du 15/11 : battement canonique vieux de **31 heures** pendant que les trois rubans
    `micro_*.jsonl` s'écrivaient à la seconde. La preuve de vie déclarait donc « heartbeat figé »
    sur un collecteur parfaitement sain — et rien ne permettait de distinguer ce faux mort d'un
    vrai. **Deux fichiers de santé dont un seul est tenu à jour est pire qu'un seul** : le tableau
    de bord dit « vivant », la preuve de vie dit « figé », et on ne sait plus lequel croire.

    Les deux battements partent désormais du MÊME endroit : un seul chemin de code, rien à oublier.
    """
    seqs = seqs or {}
    elapsed = max(1.0, time.monotonic() - cpt.get("t0", time.monotonic()))
    couv = sorted({k for k in seqs if not str(k).startswith("_")})
    maintenant = time.time()
    recos = reconnexions_recentes(cpt.get("reco_ts"), maintenant=maintenant)
    try:
        (ISO.lab_root(root) / "micro_heartbeat.json").write_text(
            json.dumps({"ts_wall_ms": int(maintenant * 1000), "ts_mono_ns": time.monotonic_ns(),
                        "schema_version": 2, "coins": len(coins), "couverture_coins": len(couv),
                        "ack": cpt.get("ack", 0), "reconnexions": cpt.get("reco", 0),
                        "reconnexions_1h": recos, "ecrites": cpt.get("ecrites", 0),
                        "messages": cpt.get("msgs", 0), "messages_par_s": round(cpt.get("msgs", 0) / elapsed, 2),
                        "gaps": seqs.get("_gaps", 0)}, ensure_ascii=False),
            encoding="utf-8")
    except OSError as exc:
        # Un battement qui échoue EN SILENCE est précisément le défaut qu'on répare ici.
        print("[micro] heartbeat local non ecrit (%s)" % str(exc)[:60], flush=True)

    if hb_mod is None or (maintenant - float(cpt.get("hb_canon_ts") or 0.0)) < BATTEMENT_CANONIQUE_S:
        return
    # `n_ecrites` est un DELTA : `preuve_de_vie` exige que le cumul PROGRESSE (contrôle « flux ne
    # grossit pas »). Lui passer 0 ferait échouer ce contrôle malgré un battement tout frais.
    delta = max(0, int(cpt.get("ecrites", 0)) - int(cpt.get("ecrites_battues", 0)))
    try:
        hb_mod.battre(root, "lab-microstructure", n_ecrites=delta,
                      dernier_exchange_ts=cpt.get("ts_ex"),
                      souscription_ack=bool(cpt.get("ack", 0)),
                      protocol="hl_ws_public",
                      note="WS dense %d coins | %d msg/s | %d gaps" % (
                          len(coins), round(cpt.get("msgs", 0) / elapsed), seqs.get("_gaps", 0)),
                      metriques={"reconnects": recos})
    except Exception as exc:  # noqa: BLE001 — un battement raté ne doit JAMAIS tuer la collecte
        print("[micro] battement canonique rate (%s)" % str(exc)[:60], flush=True)
        return
    cpt["hb_canon_ts"] = maintenant
    cpt["ecrites_battues"] = int(cpt.get("ecrites", 0))


def _noter_ecritures(cpt: dict, lignes: list[dict], ecrites: int) -> None:
    """Compte ce qui a été écrit ET retient le dernier horodatage EXCHANGE vu.

    Les deux servent au battement canonique : `preuve_de_vie` refuse un battement sans écriture qui
    progresse (« flux ne grossit pas ») et sans horodatage d'exchange (« horodatages manquants »).
    Sans ce comptage, le battement serait frais et pourtant jugé malsain — on aurait déplacé le
    faux négatif au lieu de le corriger.
    """
    cpt["ecrites"] = int(cpt.get("ecrites", 0)) + int(ecrites)
    for ligne in reversed(lignes or ()):
        ts = ligne.get("ts_ex")
        if ts is not None:
            cpt["ts_ex"] = ts
            return


async def _une_connexion(root: Path, coins: list[str], seqs: dict, cpt: dict,
                         hb_mod=None):  # pragma: no cover
    import asyncio
    import websockets
    async with websockets.connect(WS_URL, ping_interval=30, ping_timeout=30, max_size=None,
                                  close_timeout=5) as ws:
        # THROTTLE des abonnements : HL ferme la connexion si on FLOOD 72 souscriptions d'un coup (mesuré :
        # "no close frame" + reconnexions en boucle). On espace les envois -> connexion stable.
        for c in coins:
            for typ in ("l2Book", "trades", "bbo"):
                await ws.send(json.dumps({"method": "subscribe", "subscription": {"type": typ, "coin": c}}))
                await asyncio.sleep(0.06)
        _heartbeat_micro(root, coins, cpt, seqs, hb_mod)
        async for brut in ws:
            try:
                msg = json.loads(brut)
            except ValueError:
                continue
            ch = msg.get("channel")
            if ch == "l2Book":
                r = parser_l2book(msg)
                if r:
                    _noter_ecritures(cpt, [r], ecrire_micro(root, "l2book", [r], seqs=seqs))
            elif ch == "trades":
                lignes = parser_trades(msg)
                _noter_ecritures(cpt, lignes, ecrire_micro(root, "trades", lignes, seqs=seqs))
            elif ch == "bbo":
                r = parser_bbo(msg)
                if r:
                    _noter_ecritures(cpt, [r], ecrire_micro(root, "bbo", [r], seqs=seqs))
            elif ch in ("subscriptionResponse", "post"):     # ACK d'abonnement HL
                cpt["ack"] = cpt.get("ack", 0) + 1
            cpt["msgs"] += 1
            # Le battement est désormais cadencé par le TEMPS, plus par le nombre de messages : un
            # marché calme (moins de 200 messages en 60 s) faisait expirer le battement sur un
            # collecteur parfaitement connecté. `_heartbeat_micro` décide seul s'il est l'heure.
            if cpt["msgs"] % 50 == 0:
                _heartbeat_micro(root, coins, cpt, seqs, hb_mod)


async def _boucle_ws(root: Path, coins: list[str], hb_mod=None):  # pragma: no cover (réseau, tourne sur Windows)
    """RECONNEXION robuste : si la connexion tombe (HL ferme, ping timeout), on RECONNECTE après un backoff
    borné — on ne meurt JAMAIS sur une déconnexion (exigence live de Flo). Chaque reconnexion est comptée."""
    import asyncio
    seqs: dict = {}
    cpt = {"reco": 0, "msgs": 0, "ack": 0, "ecrites": 0, "reco_ts": [], "t0": time.monotonic()}
    while True:
        try:
            await _une_connexion(root, coins, seqs, cpt, hb_mod)
        except Exception as e:  # noqa: BLE001 (déconnexion/erreur -> on reconnecte, on ne tombe pas)
            print("[micro] deconnexion (%s) -> reconnexion" % str(e)[:80], flush=True)
        cpt["reco"] += 1
        # On garde l'INSTANT de chaque reconnexion, borné : c'est ce qui permet d'en publier un taux
        # horaire plutôt qu'un cumul à vie qui sature l'indicateur.
        cpt["reco_ts"] = ([*cpt.get("reco_ts", []), time.time()])[-200:]
        _heartbeat_micro(root, coins, cpt, seqs, hb_mod)
        await asyncio.sleep(min(2.0 + cpt["reco"], 15.0))


#: WHITELIST de 24 coins STREAMABLES (établis, liquides). MESURE LOT 8 : l'univers adaptatif brut par
#: vol×OI×liq surface des memes ultra-illiquides (PUMP/KSHIB/KPEPE/MON/KBONK/CASHCAT…) que HL FERME
#: immédiatement (pas de l2Book/bbo) -> 0 message. On restreint donc l'adaptatif à cette whitelist : on
#: garde le classement par activité, mais JAMAIS un coin que HL ne streame pas.
UNIVERS_DEFAUT = ("BTC", "ETH", "SOL", "AVAX", "INJ", "LINK", "DASH", "NEO", "AAVE", "ONDO", "XRP", "DOGE",
                  "WLD", "ARB", "OP", "SUI", "TIA", "SEI", "APT", "LTC", "BNB", "ATOM", "NEAR", "ADA")


def _charger_univers(root: Path, *, k: int = UNIVERS_K) -> list[str]:
    """Univers ADAPTATIF **restreint à la whitelist streamable** : classe par vol×OI×liq (asset_ctx du labo)
    mais ne retient QUE des coins que HL streame vraiment (sinon HL ferme la connexion). Complète avec la
    whitelist si < k. Relu à chaque démarrage -> s'adapte sans redémarrage, sans jamais casser le flux."""
    from hl_observer.research_parallel.plugins import _commun as K
    blanche = list(UNIVERS_DEFAUT)
    recs = K.charger_lab_jsonl(root, "asset_ctx")
    if recs:
        wl = set(blanche)
        derniers = {r["coin"]: r for r in recs if r.get("coin") in wl}   # filtre streamable AVANT le classement
        u = univers_adaptatif(derniers, k=k)
        for c in blanche:                                                # complète avec la whitelist
            if len(u) >= k:
                break
            if c not in u:
                u.append(c)
        if len(u) >= 8:
            return u[:k]
    return blanche[:k]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Collecteur WS microstructure dense isolé (read-only).")
    ap.add_argument("--root", default=str(RACINE))
    ap.add_argument("--coins", default="")
    ap.add_argument("--une-passe", action="store_true",
                    help="mode borné : écrit un heartbeat + prépare l'univers, sans se connecter au WS (test/offline)")
    a = ap.parse_args(argv)
    root = Path(a.root)
    try:
        import heartbeat_collecteur as HB
    except Exception:  # noqa: BLE001
        HB = None
    coins = [c for c in a.coins.split(",") if c] or _charger_univers(root)
    if a.une_passe:                                          # borné : prouve le CLI + heartbeat, sans WS (offline-safe)
        if HB is not None:
            HB.battre(root, "lab-microstructure", note="une-passe: %d coins prets" % len(coins))
        print("[micro] une-passe: %d coins prets (%s)" % (len(coins), ",".join(coins[:5])), flush=True)
        return 0
    if HB is not None:
        HB.battre(root, "lab-microstructure", note="connexion WS %d coins" % len(coins))
    print("[micro] connexion HL WS, %d coins: %s" % (len(coins), ",".join(coins)), flush=True)
    if HB is None:
        # Sans le module de battement, la preuve de vie officielle restera muette sur ce collecteur.
        # On le DIT : un angle mort annoncé vaut mieux qu'un angle mort découvert 31 h plus tard.
        print("[micro] ATTENTION : heartbeat_collecteur introuvable -> aucun battement canonique, "
              "la preuve de vie jugera ce collecteur fige", flush=True)
    try:
        import asyncio
        asyncio.run(_boucle_ws(root, coins, HB))
    except KeyboardInterrupt:
        print("[micro] arret manuel", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
