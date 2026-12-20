"""Sources de decisions du moteur de decouverte (27/11/2026) : episodes de backfill ET fills observes en direct.

POURQUOI. Les episodes REST de backfill n'existent que pour 38 vaults ; les fills releves par les collecteurs (sondage
REST et WebSocket, famille ``fills_forward``) couvrent TOUS les leaders suivis (~190 vaults, 32,6 M de fills depuis le
9/11) depuis leur entree dans la liste -- les decisions qui ne sont pas flattees par le choix des leaders -- et portent
deux informations absentes des episodes : l'instant d'observation REEL et le drapeau ``crossed`` (fill agressif).

POURQUOI PAS ``assembler_fills`` + ``build_events`` de l'etude d'evenements. Ils chargent TOUS les fills dans un seul
tableau pandas a colonnes texte (pic mesure : 18 Go le 25/11, 11,2 Go ici le 27/11 avec une 1re version) et ne gardent
que trois segments (ouvertures agressives / passives, fermetures agressives) : pas les quatre actions de la grammaire.
Ce module reprend leurs REGLES (delai d'observation directe de 5 min importe tel quel, decision = fills rapproches de
moins de 5 min) sur des tableaux CODES en entiers, shard par shard :

  * ``compacter_cadre`` : un shard de fills -> colonnes compactes (39 octets par fill) + vocabulaires, calculees sur les
    CODES des categories (aucune chaine par ligne). Resultat a mettre en cache par SHA du shard (immuable) ;
  * ``remapper`` : colonnes compactes -> codes d'un GROUPE de vaults (le moteur traite les vaults par groupes pour
    borner la memoire). MESURE du 27/11 sur le reel (949 shards, 32,6 M de fills, 1,13 M de decisions, 297 vaults) :
    pic 1,59 Go et 288 s pour tout le passage, cache compact a creer compris, contre 6 a 11 Go auparavant ;
  * ``decisions_depuis_colonnes`` : dedoublonnage puis regroupement en decisions ; le texte n'est rendu qu'aux decisions.

Un meme trade vu par plusieurs sources (meme vault, ``tid``, instant, sens) compte UNE fois, dans sa version observee le
plus tot. Meme (vault, tid) mais instant ou sens different : gardes tous les deux et COMPTES (jamais jetes en silence).
Une decision agregant plusieurs fills devient disponible a la reception du dernier fill. Le statut direct exige que
chaque fill ait son timestamp de reception dans la fenetre de 5 minutes. Instantanes, liquidations, ADL et comptant
sont ecartes. Pur : aucun fichier.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from typing import Any

import numpy as np
import pandas as pd

from hl_observer.backtesting import copy_vault_decouverte as D
from hl_observer.backtesting.copy_vault_event_study import MAX_DELAI_OBSERVATION_DIRECTE_MS

VERSION_COMPACT = "dfills-v1"
COLONNES = ("v", "c", "signe", "action", "t", "usd", "tid", "obs", "crossed")
TYPES = {"v": np.int32, "c": np.int32, "signe": np.int8, "action": np.int8, "t": np.int64, "usd": np.float32,
         "tid": np.int64, "obs": np.int64, "crossed": np.int8}
CODE_ACTION = {a: i for i, a in enumerate(D.ACTIONS)}


class Codes:
    """Codes d'un groupe de vaults (fixes) et des coins rencontres (croissants), partages par toutes ses sources."""

    def __init__(self, vaults: Iterable[str]):
        self.vaults = sorted({str(v).lower() for v in vaults})
        self.index_vault = {v: i for i, v in enumerate(self.vaults)}
        self.coins: list[str] = []
        self.index_coin: dict[str, int] = {}

    def coin(self, nom: str) -> int:
        if nom not in self.index_coin:
            self.index_coin[nom] = len(self.coins)
            self.coins.append(nom)
        return self.index_coin[nom]


def _vide() -> dict[str, np.ndarray]:
    sortie = {c: np.array([], dtype=t) for c, t in TYPES.items()}
    sortie["vaults"], sortie["coins"] = np.array([], dtype="U1"), np.array([], dtype="U1")
    return sortie


def action_du_fill(direction: str, start_pos: float, sz: float) -> str | None:
    """Ouvrir / renforcer / alleger / solder, depuis le sens declare et la position AVANT le fill. Un retournement
    (« Long > Short ») ouvre le sens nouveau. Liquidation, ADL, comptant : None (pas une decision du leader)."""
    d = str(direction or "")
    if d.startswith("Open"):
        return "OPEN" if not (isinstance(start_pos, (int, float)) and abs(float(start_pos)) > 1e-12) else "ADD"
    if d.startswith("Close"):
        try:
            reste = abs(float(start_pos)) - abs(float(sz))
        except (TypeError, ValueError):
            return None
        return "CLOSE" if reste <= 1e-9 * max(1.0, abs(float(sz))) else "REDUCE"
    if ">" in d:
        return "OPEN"
    return None


def _codes_et_vocabulaire(colonne: pd.Series, *, minuscules: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Codes entiers et vocabulaire d'une colonne (categorie ou texte), sans creer une chaine par ligne."""
    cat = colonne if isinstance(colonne.dtype, pd.CategoricalDtype) else colonne.astype("category")
    noms = [str(x).lower() if minuscules else str(x) for x in cat.cat.categories]
    return cat.cat.codes.to_numpy(dtype=np.int32), np.array(noms, dtype=str) if noms else np.array([], dtype="U1")


def compacter_cadre(cadre: pd.DataFrame) -> dict[str, np.ndarray]:
    """Fills d'un shard (colonnes de ``copy_vault_copiability_entrees.FILL_COLUMNS``) -> colonnes compactes.

    Tous les vaults du shard sont gardes (le filtre « vault suivi » se fait au remappage : le cache ne depend pas de la
    liste). Ecartes ici : instantanes, sens non decisionnels, lignes sans numero de trade ou sans montant."""
    if not len(cadre):
        return _vide()
    v, vaults = _codes_et_vocabulaire(cadre["vault"], minuscules=True)
    c, coins = _codes_et_vocabulaire(cadre["coin"])
    d, sens = _codes_et_vocabulaire(cadre["dir"])
    ouvre_cat = np.array([s.startswith("Open") for s in sens], dtype=bool)
    ferme_cat = np.array([s.startswith("Close") for s in sens], dtype=bool)
    retourne_cat = np.array([(">" in s) and not s.startswith(("Open", "Close")) for s in sens], dtype=bool)
    connu = d >= 0
    dd = np.where(connu, d, 0)
    ouvre = connu & ouvre_cat[dd] if sens.size else np.zeros(len(cadre), dtype=bool)
    ferme = connu & ferme_cat[dd] if sens.size else np.zeros(len(cadre), dtype=bool)
    retourne = connu & retourne_cat[dd] if sens.size else np.zeros(len(cadre), dtype=bool)
    start = pd.to_numeric(cadre["start_pos"], errors="coerce").to_numpy(dtype=float)
    sz = pd.to_numeric(cadre["sz"], errors="coerce").to_numpy(dtype=float)
    px = pd.to_numeric(cadre["px"], errors="coerce").to_numpy(dtype=float)
    vide = np.abs(np.nan_to_num(start)) <= 1e-12
    with np.errstate(invalid="ignore"):
        solde = (np.abs(start) - np.abs(sz)) <= 1e-9 * np.maximum(1.0, np.abs(sz))
    action = np.full(len(cadre), -1, dtype=np.int8)
    action[ouvre & vide] = CODE_ACTION["OPEN"]
    action[ouvre & ~vide] = CODE_ACTION["ADD"]
    action[ferme & solde] = CODE_ACTION["CLOSE"]
    action[ferme & ~solde & np.isfinite(start)] = CODE_ACTION["REDUCE"]
    action[retourne] = CODE_ACTION["OPEN"]
    signe = pd.to_numeric(cadre["signe"], errors="coerce").fillna(0).to_numpy(dtype=np.int64)
    usd = np.abs(px * sz)
    tid = pd.to_numeric(cadre["tid"], errors="coerce").fillna(-1).to_numpy(dtype=np.int64)
    obs = pd.to_numeric(cadre["obs"], errors="coerce").fillna(-1).to_numpy(dtype=np.int64)
    croise = pd.to_numeric(cadre["crossed"], errors="coerce").to_numpy(dtype=float)
    garde = (action >= 0) & (np.abs(signe) == 1) & np.isfinite(usd) & (usd > 0) & (tid >= 0) & (v >= 0) & (c >= 0)
    if "snap" in cadre.columns:
        garde &= ~cadre["snap"].fillna(False).astype(bool).to_numpy()
    return {
        "v": v[garde], "c": c[garde], "signe": signe[garde].astype(np.int8), "action": action[garde],
        "t": cadre["time"].to_numpy(dtype=np.int64)[garde], "usd": usd[garde].astype(np.float32), "tid": tid[garde],
        "obs": obs[garde], "crossed": np.where(np.isnan(croise), -1, (croise > 0.5).astype(np.int8))[garde].astype(np.int8),
        "vaults": vaults, "coins": coins,
    }


def compacter_episodes(episodes: Iterable[Mapping[str, Any]]) -> dict[str, np.ndarray]:
    """Episodes REST de backfill -> meme format compact (instant d'observation inconnu : -1 ; agressif inconnu : -1)."""
    codes_v: dict[str, int] = {}
    codes_c: dict[str, int] = {}
    lignes = []
    for r in episodes:
        if not isinstance(r, Mapping):
            continue
        action, ts, vault, coin = r.get("action"), r.get("ts_ms"), r.get("vault"), r.get("coin")
        signe = D._signe_fill_exact(r.get("fill_sign", r.get("signe")))
        if action not in CODE_ACTION or type(ts) is not int or ts <= 0 or signe is None or not vault or not coin:
            continue
        usd = D._notional_episode_usd(r.get("taille_usd"))
        if usd is None:
            continue
        tid = r.get("tid")
        if type(tid) is not int:                      # sans numero de trade : identifiant stable tire de l'identite du fill
            cle = r.get("fill_id") or r.get("stable_event_id") or r.get("hash")
            if not cle:
                continue
            tid = int(hashlib.sha256(str(cle).encode()).hexdigest()[:15], 16)
        lignes.append((codes_v.setdefault(str(vault).lower(), len(codes_v)), codes_c.setdefault(str(coin), len(codes_c)),
                       int(signe), CODE_ACTION[action], ts, usd, tid, -1, -1))
    if not lignes:
        return _vide()
    df = pd.DataFrame(lignes, columns=list(COLONNES))
    sortie = {c: df[c].to_numpy(dtype=t) for c, t in TYPES.items()}
    sortie["vaults"], sortie["coins"] = np.array(list(codes_v), dtype=str), np.array(list(codes_c), dtype=str)
    return sortie


def remapper(partie: Mapping[str, np.ndarray], codes: Codes, *, depuis_ms: int | None = None) -> dict[str, np.ndarray] | None:
    """Colonnes compactes d'un shard -> codes du GROUPE ``codes`` ; None si aucun fill du groupe apres ``depuis_ms``."""
    if not len(partie["t"]):
        return None
    table_v = np.array([codes.index_vault.get(str(nom), -1) for nom in partie["vaults"]], dtype=np.int32)
    if not (table_v >= 0).any():
        return None
    u = table_v[partie["v"]]
    garde = u >= 0
    if depuis_ms is not None:
        garde &= partie["t"] >= int(depuis_ms)
    if not garde.any():
        return None
    table_c = np.array([codes.coin(str(nom)) for nom in partie["coins"]], dtype=np.int32)
    return {"unit": u[garde], "coin": table_c[partie["c"][garde]], "signe": partie["signe"][garde],
            "action": partie["action"][garde], "t": partie["t"][garde], "usd": partie["usd"][garde],
            "tid": partie["tid"][garde], "obs": partie["obs"][garde], "crossed": partie["crossed"][garde]}


COLONNES_GROUPE = ("unit", "coin", "signe", "action", "t", "usd", "tid", "obs", "crossed")


# =========================================================================== cloture observee (30/11/2026)
# Le juge n'admet une decision en preuve directe que si sa CLOTURE a ete observee (``aggregation_closed_at_ms``) :
# rien ne l'ecrivait, la population de preuve etait vide. La seule preuve honnete qu'aucun fill n'a rejoint le groupe
# dans les ``gap_ms`` suivant son dernier fill est un releve REST COMPLET du leader (``userFillsByTime``, pagination
# complete) dont la fenetre couvre [dernier fill, dernier fill + gap_ms] : ce releve rend TOUS les fills de cette
# periode. La cloture est connue a la fin de la fenetre (l'instant du releve), jamais avant. Le collecteur ecrit la
# fenetre sur chaque fill depuis le 29/11 (``poll_window_start_ms`` / ``poll_window_end_ms``) ; les releves sans fill
# ne laissent aucune trace : la cloture prouvee peut donc etre plus TARDIVE que la vraie, jamais plus precoce.

def _entier(valeur: Any) -> int | None:
    if isinstance(valeur, bool) or valeur is None:
        return None
    try:
        return int(str(valeur).strip())
    except ValueError:
        return None


def fenetres_depuis_lignes(lignes: Iterable[Mapping[str, Any]]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Fenetres de releve COMPLETES par vault : (debuts, fins) triees par fin croissante, doublons fusionnes."""
    par_vault: dict[str, set[tuple[int, int]]] = {}
    for r in lignes:
        if not isinstance(r, Mapping) or str(r.get("poll_pagination_complete")).strip().lower() != "true":
            continue
        debut, fin = _entier(r.get("poll_window_start_ms")), _entier(r.get("poll_window_end_ms"))
        vault = str(r.get("vault") or "").strip().lower()
        if not vault or debut is None or fin is None or debut <= 0 or fin <= debut:
            continue
        par_vault.setdefault(vault, set()).add((debut, fin))
    return {v: _trier(s) for v, s in par_vault.items()}


def _trier(paires: Iterable[tuple[int, int]]) -> tuple[np.ndarray, np.ndarray]:
    ordre = sorted(set(paires), key=lambda x: (x[1], x[0]))
    return (np.array([d for d, _ in ordre], dtype=np.int64), np.array([f for _, f in ordre], dtype=np.int64))


def fusionner_fenetres(morceaux: Iterable[Mapping[str, tuple[np.ndarray, np.ndarray]]]
                       ) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Reunit les fenetres de plusieurs shards (un meme releve peut apparaitre dans deux shards)."""
    par_vault: dict[str, set[tuple[int, int]]] = {}
    for m in morceaux:
        for v, (debut, fin) in m.items():
            par_vault.setdefault(str(v).lower(), set()).update(zip(debut.tolist(), fin.tolist(), strict=True))
    return {v: _trier(s) for v, s in par_vault.items()}


def clotures_observees(unite: np.ndarray, t_last: np.ndarray,
                       fenetres_par_unite: Mapping[int, tuple[np.ndarray, np.ndarray]], gap_ms: int,
                       *, essais: int = 16) -> np.ndarray:
    """Instant de cloture OBSERVEE de chaque decision (-1 si aucune preuve) : la plus petite fin de fenetre >= dernier
    fill + gap_ms parmi les fenetres qui commencent au plus tard au dernier fill. Au-dela de ``essais`` fenetres
    candidates, on renonce (prudent : pas de cloture, jamais une cloture inventee)."""
    sortie = np.full(np.asarray(unite).size, -1, dtype=np.int64)
    for code, (debut, fin) in fenetres_par_unite.items():
        m = np.flatnonzero(unite == code)
        if not m.size or not fin.size:
            continue
        dernier = t_last[m].astype(np.int64)
        j = np.searchsorted(fin, dernier + int(gap_ms), "left")
        res = np.full(m.size, -1, dtype=np.int64)
        reste = np.ones(m.size, dtype=bool)
        for k in range(essais):
            jj = j + k
            dans = reste & (jj < fin.size)
            if not dans.any():
                break
            jc = np.minimum(jj, fin.size - 1)
            couvre = dans & (debut[jc] <= dernier)
            res[couvre] = fin[jc][couvre]
            reste &= ~couvre
        sortie[m] = res
    return sortie


def decisions_depuis_colonnes(colonnes: dict[str, np.ndarray], codes: Codes, *, entree_suivi_ms: Mapping[str, int],
                              config: D.DecouverteConfig | None = None,
                              fenetres: Mapping[str, tuple[np.ndarray, np.ndarray]] | None = None,
                              ) -> tuple[pd.DataFrame, dict[str, int]]:
    """Colonnes d'un groupe -> decisions (le dictionnaire est CONSOMME colonne par colonne pour borner la memoire).
    ``fenetres`` (vault -> debuts, fins des releves REST complets) : produit la cloture observee de chaque decision."""
    config = config or D.DecouverteConfig()
    rejets: dict[str, int] = {}
    sortie = [*D.COLONNES_DECISIONS, "vault", "premier_fill_usd", "obs", "crossed", "observe_en_direct", "aggregation_closed_at_ms"]
    if not colonnes or not len(colonnes.get("t", ())):
        return pd.DataFrame(columns=sortie), rejets
    u, tid = colonnes.pop("unit").astype(np.int64), colonnes.pop("tid")
    t, signe = colonnes.pop("t"), colonnes.pop("signe").astype(np.int64)
    obs = colonnes.pop("obs")
    obs_tri = np.where(obs > 0, obs, np.iinfo(np.int64).max)
    ordre = np.lexsort((obs_tri, signe, t, tid, u))
    del obs_tri
    us, ts_, ids, sg = u[ordre], t[ordre], tid[ordre], signe[ordre]
    meme_trade = np.zeros(ordre.size, dtype=bool)
    meme_trade[1:] = (us[1:] == us[:-1]) & (ids[1:] == ids[:-1])
    doublon = meme_trade.copy()
    doublon[1:] &= (ts_[1:] == ts_[:-1]) & (sg[1:] == sg[:-1])
    rejets["doublon"] = int(doublon.sum())
    rejets["meme_tid_autre_instant_ou_sens_gardes"] = int((meme_trade & ~doublon).sum())
    del us, ts_, ids, sg, meme_trade, tid
    garde = ordre[~doublon]
    del ordre, doublon
    u, t, signe, obs = u[garde], t[garde], signe[garde], obs[garde]
    coin = colonnes.pop("coin")[garde].astype(np.int64)
    action = colonnes.pop("action")[garde].astype(np.int64)
    usd = colonnes.pop("usd")[garde].astype(float)
    crossed = colonnes.pop("crossed")[garde]
    del garde
    ordre = np.lexsort((t, action, signe, coin, u))
    u, coin, signe, action, t, usd, obs, crossed = (x[ordre] for x in (u, coin, signe, action, t, usd, obs, crossed))
    del ordre
    nouveau = np.ones(t.size, dtype=bool)
    nouveau[1:] = ((u[1:] != u[:-1]) | (coin[1:] != coin[:-1]) | (signe[1:] != signe[:-1]) | (action[1:] != action[:-1])
                   | (t[1:] - t[:-1] > config.gap_ms))
    ident = np.cumsum(nouveau) - 1
    p = np.flatnonzero(nouveau)
    n_fills = np.bincount(ident)
    t_last = np.maximum.reduceat(t, p)
    obs_valide = (obs > 0) & (obs >= t)
    obs_count = np.bincount(ident, weights=obs_valide.astype(np.int64))
    obs_max = np.maximum.reduceat(np.where(obs_valide, obs, 0), p)
    obs_complet = obs_count == n_fills
    obs_direct = obs_valide & ((obs - t) <= MAX_DELAI_OBSERVATION_DIRECTE_MS)
    direct_group = np.bincount(ident, weights=obs_direct.astype(np.int64)) == n_fills
    obs_groupe = np.where(obs_complet, obs_max, -1).astype(np.int64)
    # Premier fill reçu sans ambiguïté. Plusieurs fills à la même réception ne sont pas ordonnés.
    obs_min = np.minimum.reduceat(np.where(obs_valide, obs, np.iinfo(np.int64).max), p)
    premier_recu = obs_valide & (obs == obs_min[ident])
    n_premiers = np.bincount(ident, weights=premier_recu.astype(np.int64))
    montant_premier = np.bincount(ident, weights=np.where(premier_recu, usd, 0.0))
    montant_premier[~obs_complet | (n_premiers != 1)] = np.nan
    del obs_min, premier_recu, n_premiers
    # La valeur finale d'un groupe n'est pas connue au dernier fill : une autre occurrence peut encore
    # rejoindre le même groupe pendant gap_ms. Cette échéance reste une estimation exploratoire;
    # seule une clôture effectivement observée peut autoriser la validation directe.
    delai = max(0, int(config.retard_observation_ms))
    t_available = np.maximum(obs_max, t_last + config.gap_ms + delai).astype(np.int64)
    cloture = np.full(t_last.size, -1, dtype=np.int64)
    if fenetres:
        par_code = {codes.index_vault[str(v).lower()]: f for v, f in fenetres.items()
                    if str(v).lower() in codes.index_vault}
        cloture = clotures_observees(u[p], t_last, par_code, config.gap_ms)
    # cloture observee : la decision est disponible a la cloture (ou a la reception du dernier fill si elle est
    # posterieure), plus a l'estimation « dernier fill + gap + retard suppose »
    t_available = np.where(cloture > 0, np.maximum(obs_max, cloture), t_available).astype(np.int64)
    rejets["cloture_observee"] = int((cloture > 0).sum())
    vaults, noms_coins = np.array(codes.vaults, dtype=object), np.array(codes.coins, dtype=object)
    croise = crossed[p].astype(float)
    croise[croise < 0] = np.nan
    dec = pd.DataFrame({
        "unit": vaults[u[p]], "vault": vaults[u[p]], "coin": noms_coins[coin[p]], "signe": signe[p].astype(int),
        "action": np.array(D.ACTIONS, dtype=object)[action[p]], "t0": t[p], "t_last": t_last,
        "t_available": t_available, "notional": np.bincount(ident, weights=usd), "n_fills": n_fills,
        "premier_fill_usd": montant_premier,
        "obs": obs_groupe, "crossed": croise, "observe_en_direct": direct_group,
        "aggregation_closed_at_ms": cloture,
    })
    petites = dec["notional"] < config.min_decision_usd
    rejets["decision_sous_le_seuil"] = int(petites.sum())
    dec = dec.loc[~petites].copy()
    dec["entree_suivi"] = dec["unit"].map(lambda v: int(entree_suivi_ms.get(v, -1))).astype(np.int64)
    return dec.sort_values(["t0", "unit", "coin"], kind="stable", ignore_index=True), rejets


def decisions_depuis_parties(parties: Iterable[Mapping[str, np.ndarray]], vaults: Iterable[str], *,
                             entree_suivi_ms: Mapping[str, int], depuis_ms: int | None = None,
                             config: D.DecouverteConfig | None = None,
                             fenetres: Mapping[str, tuple[np.ndarray, np.ndarray]] | None = None,
                             ) -> tuple[pd.DataFrame, dict[str, int]]:
    """Raccourci pour UN groupe : remappe chaque partie compacte, reunit, puis rend les decisions."""
    codes = Codes(vaults)
    listes: dict[str, list[np.ndarray]] = {c: [] for c in COLONNES_GROUPE}
    for partie in parties:
        r = remapper(partie, codes, depuis_ms=depuis_ms)
        if r is not None:
            for c in COLONNES_GROUPE:
                listes[c].append(r[c])
    if not listes["t"]:
        return decisions_depuis_colonnes({}, codes, entree_suivi_ms=entree_suivi_ms, config=config, fenetres=fenetres)
    reunies = {}
    for c in COLONNES_GROUPE:
        reunies[c] = np.concatenate(listes.pop(c))
    return decisions_depuis_colonnes(reunies, codes, entree_suivi_ms=entree_suivi_ms, config=config, fenetres=fenetres)


__all__ = ["COLONNES", "COLONNES_GROUPE", "Codes", "MAX_DELAI_OBSERVATION_DIRECTE_MS", "VERSION_COMPACT", "action_du_fill",
           "clotures_observees", "compacter_cadre", "compacter_episodes", "decisions_depuis_colonnes",
           "decisions_depuis_parties", "fenetres_depuis_lignes", "fusionner_fenetres", "remapper"]
