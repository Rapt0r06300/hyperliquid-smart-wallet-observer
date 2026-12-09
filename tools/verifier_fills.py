#!/usr/bin/env python3
"""VÉRIFIER LES FILLS DE CHAQUE VAULT SUIVI CONTRE LA SOURCE, À LA MILLISECONDE (5/12/2026).

Florent, le 5/12/2026 : « Déjà il ne vérifie pas les données du coffre », « reproduire les données à la seconde »,
« aucun trou dans aucune donnée ». Puis : « Fais ce qui est encore possible ».

LE TROU QUE PERSONNE NE VOYAIT. Un leader qui ne trade pas ne laisse aucune ligne : le silence des fills ne dit rien.
Un fill perdu pendant une coupure de la collecte, non plus. Le rattrapage continu des fills (`backfill_vault_fills.py`)
ne couvre que 15 vaults « retenus » ; les 58 vaults suivis en direct n'étaient vérifiés par personne.

CE QUE FAIT CE MODULE, vault par vault :
1. les identifiants de trade (tid) DÉJÀ au coffre sur la fenêtre à vérifier (fragments scellés seulement) ;
2. TOUS les fills de la fenêtre selon la source (`userFillsByTime`, pagination au curseur du collecteur, débit cédé
   aux collecteurs en direct) — les mêmes fonctions que le rattrapage continu, donc le même format de ligne ;
3. n'écrit QUE les fills absents du coffre (`rattrapage_fills_manquants.jsonl`, scellé à l'étape 2/5 dans la
   famille `fills_backfill`, jamais présentés comme observés en direct) ;
4. avance le curseur du vault : le passage suivant ne revérifie que la suite. Une réponse incomplète (quota, panne,
   page pleine d'un même instant) est DITE et le curseur n'avance pas au-delà de ce qui a été vu.
Limite de la source, dite et non cachée : l'API ne rend que les 10 000 derniers fills d'une adresse.

PAPER / LECTURE SEULE : endpoint public `userFillsByTime`. Aucune clé, aucun ordre, aucune signature.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

SORTIE = Path("runtime") / "data" / "rattrapage_fills_manquants.jsonl"
SORTIE_LEDGER = Path("runtime") / "data" / "rattrapage_ledger_manquants.jsonl"
ETAT = Path("runtime") / "data" / "rattrapage_fills_etat.json"
SUIVIS = Path("runtime") / "data" / "vaults_suivis.json"
SOURCE = "REST_RATTRAPAGE"
HORIZON_J = 7
MARGE_MS = 15 * 60_000
MAX_PAGES = 12
FAMILLES_FILLS = ("fills_forward", "fills_backfill")


def vaults_suivis(root: Path) -> list[str]:
    with contextlib.suppress(FileNotFoundError, ValueError, AttributeError):
        brut = json.loads((root / SUIVIS).read_text(encoding="utf-8"))
        vaults = brut.get("vaults") if isinstance(brut, dict) else brut
        return sorted({str(v).lower() for v in vaults or [] if str(v).startswith("0x")})
    return []


def _fragments(root: Path) -> list[dict[str, Any]]:
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    return [s for s in index.get("shards", []) if s.get("famille") in FAMILLES_FILLS]


def fin_scellee_ms(root: Path) -> int:
    """Le dernier instant de fills déjà SCELLÉ : au-delà, les fills sont encore dans les rubans de la collecte."""
    return max((int(s.get("ts_max_ms") or 0) for s in _fragments(root) if s.get("famille") == "fills_forward"),
               default=0)


def index_tids(root: Path, vaults: set[str], debut_ms: int, fin_ms: int) -> dict[str, Any]:
    """{vault: tableau trié des tid au coffre dans [debut, fin]} — tableaux compacts, jamais un set Python géant."""
    import numpy as np
    import sceller_coffre_local as S

    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    par_vault: dict[str, list[int]] = {v: [] for v in vaults}
    for s in _fragments(root):
        if int(s.get("ts_max_ms") or 0) < debut_ms or int(s.get("ts_min_ms") or 0) > fin_ms:
            continue
        with ouvrir_lecture(root / s["shard"]) as flux:
            for brut in flux:
                try:
                    r = S._charger_json(brut)
                except (ValueError, UnicodeError):
                    continue
                v = str(r.get("vault") or "").lower()
                ts, tid = r.get("ts_ms"), r.get("tid")
                if v in par_vault and isinstance(ts, int) and debut_ms <= ts <= fin_ms and isinstance(tid, int):
                    par_vault[v].append(tid)
    return {v: np.unique(np.asarray(t, dtype=np.int64)) for v, t in par_vault.items()}


def charger_etat(root: Path) -> dict[str, Any]:
    with contextlib.suppress(FileNotFoundError, ValueError):
        return json.loads((root / ETAT).read_text(encoding="utf-8"))
    return {"vaults": {}}


def sauver_etat(root: Path, etat: dict[str, Any]) -> None:
    from hl_observer.ops import remplacement_patient

    chemin = root / ETAT
    chemin.parent.mkdir(parents=True, exist_ok=True)
    provisoire = chemin.with_name(chemin.name + f".{os.getpid()}.tmp")
    provisoire.write_text(json.dumps(etat, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    remplacement_patient.remplacer(provisoire, chemin)


def verifier_un_vault(root: Path, vault: str, debut_ms: int, fin_ms: int, *, tids: Any, poster: Callable,
                      limiteur: Any, now_ms: int, max_pages: int = MAX_PAGES) -> dict[str, Any]:
    import backfill_vault_fills as BVF
    import numpy as np

    from hl_observer.collection import vault_fills_backfill as VB

    bruts, info = BVF._paginer_en_avant(poster, vault, debut_ms, fin_ms, limiteur=limiteur, max_pages=max_pages)
    lignes = [x for x in VB.parser_fills(bruts, vault=vault) if debut_ms <= int(x.get("ts_ms") or -1) <= fin_ms]
    connus = tids if tids is not None else np.asarray([], dtype=np.int64)
    manquants = [x for x in lignes if isinstance(x.get("tid"), int) and not np.isin(x["tid"], connus)]
    vus = {}
    for x in manquants:                               # un même fill rendu deux fois (bord de page) : écrit une fois
        vus.setdefault((x["tid"], x.get("ts_ms")), x)
    manquants = list(vus.values())
    if manquants:
        (root / SORTIE).parent.mkdir(parents=True, exist_ok=True)
        with (root / SORTIE).open("a", encoding="utf-8") as sortie:
            for x in manquants:
                sortie.write(json.dumps({**x, "source": SOURCE, "groupe": "RATTRAPAGE", "rattrapage_trou": True,
                                         "causal_forward_eligible": False, "backfill_recv_ms": now_ms},
                                        ensure_ascii=False) + "\n")
    etat = info["etat"]
    if etat == "COMPLET":
        jusqu_a = fin_ms
    elif etat == "QUOTA_EPUISE":
        jusqu_a = int(info["curseur"])                # vu jusqu'au curseur : la suite au passage suivant
    else:
        jusqu_a = debut_ms                            # panne ou page pleine d'un même instant : rien d'acquis
    return {"etat": etat, "source": len(lignes), "deja_au_coffre": len(lignes) - len(manquants),
            "manquants_ajoutes": len(manquants), "verifie_jusqu_a_ms": jusqu_a, "pages": info["pages"]}


def executer(root: Path, *, budget_s: float, now_ms: int | None = None, poster: Callable | None = None,
             limiteur: Any = None, journal: Callable[[str], Any] = print,
             maintenant: Callable[[], float] = time.time, arret: Any = None) -> dict[str, Any]:
    """Chaque vault suivi, du plus en retard au plus à jour, dans le budget ; l'état est sauvé après chaque vault.

    ``arret`` (7/12/2026) : la vérification tourne pendant les réparations locales ; un arrêt demandé laisse finir le
    vault en cours (lignes écrites, curseur sauvé), puis s'arrête avant le suivant."""
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF

    now_ms = int(now_ms if now_ms is not None else maintenant() * 1000)
    poster = poster or BVF._post_userfills
    limiteur = limiteur if limiteur is not None else CF.Limiteur(1.0)
    vaults = vaults_suivis(root)
    if not vaults:
        journal("  [fills] aucun vault suivi : rien à vérifier")
        return {}
    fin = min(now_ms - MARGE_MS, fin_scellee_ms(root))
    plancher = now_ms - HORIZON_J * 86_400_000
    etat = charger_etat(root)
    curseurs = etat.setdefault("vaults", {})
    debuts = {v: max(plancher, int(curseurs.get(v, {}).get("verifie_jusqu_a_ms", plancher))) for v in vaults}
    a_faire = sorted((v for v in vaults if debuts[v] < fin), key=lambda v: debuts[v])
    if not a_faire:
        journal("  [fills] tous les vaults suivis sont vérifiés jusqu'au dernier fill scellé")
        return {}
    journal(f"  [fills] {len(a_faire)} vault(s) à vérifier contre la source ; index des tid au coffre…")
    tids = index_tids(root, set(a_faire), min(debuts[v] for v in a_faire), fin)
    debut_passe, bilan = maintenant(), {}
    for v in a_faire:
        if maintenant() - debut_passe >= budget_s:
            journal("  [fills] budget atteint : la suite au passage suivant")
            break
        if arret is not None and arret.is_set():
            journal("  [fills] arrêt demandé : la suite au passage suivant")
            break
        r = verifier_un_vault(root, v, debuts[v], fin, tids=tids.get(v), poster=poster, limiteur=limiteur,
                              now_ms=now_ms)
        curseurs[v] = {"verifie_jusqu_a_ms": max(debuts[v], r["verifie_jusqu_a_ms"]), "dernier": r, "ms": now_ms}
        bilan[v] = r
        sauver_etat(root, etat)
        journal(f"  [fills] {v[:10]}… {r['etat']:<18} source {r['source']:>6}, déjà au coffre "
                f"{r['deja_au_coffre']:>6}, AJOUTÉS {r['manquants_ajoutes']:>5}")
    return bilan


def executer_profond(root: Path, *, debut_ms: int, fin_ms: int, now_ms: int | None = None,
                     poster: Callable | None = None, limiteur: Any = None, journal: Callable[[str], Any] = print,
                     arret: Any = None, max_pages: int = MAX_PAGES) -> dict[str, Any]:
    """8/12/2026 — Florent : « Il ne faut pas de trou ! ». La vérification ordinaire ne regarde que les ``HORIZON_J``
    derniers jours : les trous anciens (20-22/11) restaient hors de portée. Ici, une PÉRIODE ANCIENNE choisie est
    vérifiée contre la source pour chaque vault suivi (l'API garde les 10 000 fills les plus récents de chaque compte) ;
    les fills absents du coffre vont dans la même sortie que le Certificateur scelle (marqués rattrapés, jamais « en
    direct ») ; ce qui est fait est noté par vault et par période (reprise si la page est pleine), rien n'est
    redemandé ensuite. Le curseur de la vérification ordinaire n'est pas touché."""
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF

    now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    poster = poster or BVF._post_userfills
    limiteur = limiteur if limiteur is not None else CF.Limiteur(1.0)
    vaults = vaults_suivis(root)
    debut = int(debut_ms)
    fin = min(int(fin_ms), now_ms - MARGE_MS, fin_scellee_ms(root))
    if not vaults or debut >= fin:
        journal("  [fills profond] rien à vérifier (aucun vault suivi ou période vide)")
        return {}
    etat = charger_etat(root)
    cle = f"{debut}-{fin}"
    faits = etat.setdefault("profond", {})

    def depart(v: str) -> int | None:
        precedent = faits.get(v, {}).get(cle)
        if not precedent:
            return debut
        if precedent.get("etat") == "COMPLET":
            return None
        if precedent.get("etat") == "QUOTA_EPUISE":
            return max(debut, int(precedent.get("verifie_jusqu_a_ms") or debut))
        return debut

    a_faire = [(v, d) for v in vaults if (d := depart(v)) is not None and d < fin]
    if not a_faire:
        journal(f"  [fills profond] période déjà vérifiée pour les {len(vaults)} vault(s)")
        return {}
    journal(f"  [fills profond] {len(a_faire)} vault(s) à vérifier contre la source ; index des tid au coffre…")
    tids = index_tids(root, {v for v, _d in a_faire}, min(d for _v, d in a_faire), fin)
    bilan: dict[str, Any] = {}
    for v, d in a_faire:
        if arret is not None and arret.is_set():
            journal("  [fills profond] arrêt demandé : la suite au passage suivant")
            break
        r = verifier_un_vault(root, v, d, fin, tids=tids.get(v), poster=poster, limiteur=limiteur, now_ms=now_ms,
                              max_pages=max_pages)
        faits.setdefault(v, {})[cle] = {"etat": r["etat"], "verifie_jusqu_a_ms": max(d, r["verifie_jusqu_a_ms"]),
                                        "source": r["source"], "manquants_ajoutes": r["manquants_ajoutes"],
                                        "pages": r["pages"], "ms": now_ms}
        bilan[v] = r
        sauver_etat(root, etat)
        journal(f"  [fills profond] {v[:10]}… {r['etat']:<18} source {r['source']:>6}, déjà au coffre "
                f"{r['deja_au_coffre']:>6}, AJOUTÉS {r['manquants_ajoutes']:>5}")
    return bilan


# ----------------------------------------------------------------------------- mouvements de fonds (vault_ledger)

def _cle_ledger(r: dict[str, Any]) -> tuple[str, int, str]:
    return (str(r.get("hash") or ""), int(r.get("ts_ms") or 0), str(r.get("type") or ""))


def index_ledger(root: Path, vaults: set[str], debut_ms: int, fin_ms: int) -> dict[str, set]:
    """{vault: {(hash, instant, type)}} des mouvements DÉJÀ au coffre (famille peu volumineuse : un set suffit)."""
    import sceller_coffre_local as S

    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    connus: dict[str, set] = {v: set() for v in vaults}
    for s in index.get("shards", []):
        if s.get("famille") != "vault_ledger":
            continue
        if int(s.get("ts_max_ms") or 0) < debut_ms or int(s.get("ts_min_ms") or 0) > fin_ms:
            continue
        with ouvrir_lecture(root / s["shard"]) as flux:
            for brut in flux:
                try:
                    r = S._charger_json(brut)
                except (ValueError, UnicodeError):
                    continue
                v = str(r.get("vault") or "").lower()
                if v in connus:
                    connus[v].add(_cle_ledger(r))
    return connus


def verifier_ledger_un_vault(root: Path, vault: str, debut_ms: int, fin_ms: int, *, connus: set, poster: Callable,
                             limiteur: Any, now_ms: int) -> dict[str, Any]:
    """Fenêtres d'un jour (redécoupées si la réponse est pleine, comme le rattrapage continu) ; seuls les mouvements
    absents du coffre sont écrits ; le curseur s'arrête à la première fenêtre en échec."""
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF
    from hl_observer.collection import vault_fills_backfill as VB
    from hl_observer.collection import vault_ledger as VL

    a_faire = list(reversed(VB.plan_de_requetes(debut_ms, fin_ms, fenetre_ms=24 * VB.MS_PAR_HEURE)))
    lignes: list[dict[str, Any]] = []
    premier_echec: int | None = None
    while a_faire:
        a, b = a_faire.pop()
        CF.ceder_au_direct()
        CF.prendre_la_pause(limiteur)
        try:
            brut = poster(vault, a, b)
            if isinstance(brut, list) and len(brut) >= BVF.CAP_LEDGER and b - a > 60_000:
                milieu = (a + b) // 2                 # réponse pleine : peut-être tronquée, on redemande plus fin
                a_faire.extend([(milieu + 1, b), (a, milieu)])
                continue
            lignes.extend(x for x in VL.parser_ledger(brut, vault=vault) if debut_ms <= int(x.get("ts_ms") or -1) <= b)
        except (OSError, ValueError, TypeError, TimeoutError):
            premier_echec = a if premier_echec is None else min(premier_echec, a)
    vus: dict[tuple, dict[str, Any]] = {}
    for x in lignes:
        vus.setdefault(_cle_ledger(x), x)
    manquants = [x for k, x in vus.items() if k not in connus and (premier_echec is None or k[1] < premier_echec)]
    if manquants:
        (root / SORTIE_LEDGER).parent.mkdir(parents=True, exist_ok=True)
        with (root / SORTIE_LEDGER).open("a", encoding="utf-8") as sortie:
            for x in manquants:
                sortie.write(json.dumps({**x, "source": SOURCE, "rattrapage_trou": True,
                                         "causal_forward_eligible": False, "backfill_recv_ms": now_ms},
                                        ensure_ascii=False) + "\n")
    return {"etat": "COMPLET" if premier_echec is None else "ECHEC_PARTIEL", "source": len(vus),
            "deja_au_coffre": len(vus) - len(manquants) if premier_echec is None else None,
            "manquants_ajoutes": len(manquants),
            "verifie_jusqu_a_ms": fin_ms if premier_echec is None else max(debut_ms, premier_echec - 1)}


def executer_ledger(root: Path, *, budget_s: float, now_ms: int | None = None, poster: Callable | None = None,
                    limiteur: Any = None, journal: Callable[[str], Any] = print,
                    maintenant: Callable[[], float] = time.time, arret: Any = None) -> dict[str, Any]:
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF

    now_ms = int(now_ms if now_ms is not None else maintenant() * 1000)
    poster = poster or BVF._post_ledger
    limiteur = limiteur if limiteur is not None else CF.Limiteur(1.0)
    vaults = vaults_suivis(root)
    fin = now_ms - MARGE_MS
    plancher = now_ms - HORIZON_J * 86_400_000
    etat = charger_etat(root)
    curseurs = etat.setdefault("ledger", {})
    debuts = {v: max(plancher, int(curseurs.get(v, {}).get("verifie_jusqu_a_ms", plancher))) for v in vaults}
    a_faire = sorted((v for v in vaults if debuts[v] < fin), key=lambda v: debuts[v])
    if not a_faire:
        return {}
    connus = index_ledger(root, set(a_faire), min(debuts[v] for v in a_faire), fin)
    debut_passe, bilan = maintenant(), {}
    for v in a_faire:
        if maintenant() - debut_passe >= budget_s:
            journal("  [ledger] budget atteint : la suite au passage suivant")
            break
        if arret is not None and arret.is_set():
            journal("  [ledger] arrêt demandé : la suite au passage suivant")
            break
        r = verifier_ledger_un_vault(root, v, debuts[v], fin, connus=connus.get(v, set()), poster=poster,
                                     limiteur=limiteur, now_ms=now_ms)
        curseurs[v] = {"verifie_jusqu_a_ms": max(debuts[v], r["verifie_jusqu_a_ms"]), "dernier": r, "ms": now_ms}
        bilan[v] = r
        sauver_etat(root, etat)
    ajoutes = sum(int(r["manquants_ajoutes"]) for r in bilan.values())
    journal(f"  [ledger] {len(bilan)} vault(s) vérifié(s), {ajoutes} mouvement(s) de fonds absent(s) ajouté(s)")
    return bilan



def executer_ledger_profond(root: Path, *, debut_ms: int, fin_ms: int, now_ms: int | None = None,
                            poster: Callable | None = None, limiteur: Any = None,
                            journal: Callable[[str], Any] = print, arret: Any = None) -> dict[str, Any]:
    """8/12/2026 — le même trou que les fills : les mouvements de fonds plus vieux que ``HORIZON_J`` jours n'étaient
    jamais revérifiés. Ici, une PÉRIODE ANCIENNE choisie est vérifiée contre la source pour chaque vault suivi ;
    seuls les mouvements absents du coffre vont dans la sortie que le Certificateur scelle ; ce qui est fait est noté
    par vault et par période (reprise au premier échec), rien n'est redemandé ensuite. Le curseur ordinaire du
    ledger n'est pas touché. ⚠ À ne pas lancer en même temps qu'une autre vérification : l'état est un seul fichier."""
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF

    now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    poster = poster or BVF._post_ledger
    limiteur = limiteur if limiteur is not None else CF.Limiteur(1.0)
    vaults = vaults_suivis(root)
    debut = int(debut_ms)
    fin = min(int(fin_ms), now_ms - MARGE_MS)
    if not vaults or debut >= fin:
        journal("  [ledger profond] rien à vérifier (aucun vault suivi ou période vide)")
        return {}
    etat = charger_etat(root)
    cle = f"{debut}-{fin}"
    faits = etat.setdefault("ledger_profond", {})

    def depart(v: str) -> int | None:
        precedent = faits.get(v, {}).get(cle)
        if not precedent:
            return debut
        if precedent.get("etat") == "COMPLET":
            return None
        return max(debut, int(precedent.get("verifie_jusqu_a_ms") or debut))

    a_faire = [(v, d) for v in vaults if (d := depart(v)) is not None and d < fin]
    if not a_faire:
        journal(f"  [ledger profond] période déjà vérifiée pour les {len(vaults)} vault(s)")
        return {}
    journal(f"  [ledger profond] {len(a_faire)} vault(s) à vérifier contre la source ; index du coffre…")
    connus = index_ledger(root, {v for v, _d in a_faire}, min(d for _v, d in a_faire), fin)
    bilan: dict[str, Any] = {}
    for v, d in a_faire:
        if arret is not None and arret.is_set():
            journal("  [ledger profond] arrêt demandé : la suite au passage suivant")
            break
        r = verifier_ledger_un_vault(root, v, d, fin, connus=connus.get(v, set()), poster=poster, limiteur=limiteur,
                                     now_ms=now_ms)
        faits.setdefault(v, {})[cle] = {"etat": r["etat"], "verifie_jusqu_a_ms": max(d, r["verifie_jusqu_a_ms"]),
                                        "source": r["source"], "manquants_ajoutes": r["manquants_ajoutes"],
                                        "ms": now_ms}
        bilan[v] = r
        sauver_etat(root, etat)
        journal(f"  [ledger profond] {v[:10]}… {r['etat']:<14} source {r['source']:>5}, AJOUTÉS "
                f"{r['manquants_ajoutes']:>4}")
    return bilan

__all__ = ["executer", "executer_ledger", "executer_ledger_profond", "executer_profond", "index_ledger", "index_tids", "vaults_suivis", "verifier_ledger_un_vault",
           "verifier_un_vault"]
