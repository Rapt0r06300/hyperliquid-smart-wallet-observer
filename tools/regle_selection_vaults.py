r"""Regle de selection des vaults (29/11/2026). PAPER, lecture seule ; famille CopyVault (depot dans un vault).

Hypothese EXTERNE (etude Botsfolio de novembre 2026 sur les 9 470 vaults d'Hyperliquid) : un vault qui a au moins un
an d'historique, dont la pire chute est restee sous 30 % et qui a gagne sur ses six derniers mois, gagne ensuite plus
souvent que les autres. On la rejoue ici sur les courbes valeur / PnL du coffre (``vault_portfolio``, vaults fermes
compris), en marche avant : a chaque debut de mois, la regle ne lit que les mois ecoules, puis on regarde le mois suivant.

Rendement d'un mois = methode de Dietz du module de persistance (un depot n'est jamais un gain). Part du leader : 10 %
des gains. Un mois suivant inconnu (courbe arretee) est compte a part : il n'est ni suppose nul ni ignore en silence.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import etude_copiabilite as E  # noqa: E402

from hl_observer.backtesting import copy_vault_persistence as P  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "copiabilite" / "REGLE_SELECTION_VAULTS.json"
PART_LEADER = 0.10
GEL = SORTIE.with_name("SELECTION_VAULTS_GELEE.json")
SUIVI = SORTIE.with_name("SUIVI_SELECTION_VAULTS.json")
HLP = "0xdfc24b077bc1425ad1dea75bcb6f8158e10df303"


def passe_la_regle(passe: np.ndarray) -> bool:
    """``passe`` : rendements mensuels connus AVANT la decision (NaN = mois inconnu), du plus ancien au plus recent."""
    if passe.size < 12 or np.isfinite(passe[-13:]).sum() < 12:
        return False                                        # moins d'un an d'historique lisible
    connus = passe[np.isfinite(passe)]
    cumul = np.cumprod(1.0 + connus)
    if (1.0 - cumul / np.maximum.accumulate(cumul)).max() >= 0.30:
        return False                                        # pire chute d'au moins 30 %
    six = passe[-6:]
    return bool(np.isfinite(six).sum() >= 5 and np.prod(1.0 + six[np.isfinite(six)]) > 1.0)


def net_de_part(r: np.ndarray) -> np.ndarray:
    return r - PART_LEADER * np.maximum(r, 0.0)


def mesurer(root: Path, *, ecrire: bool, geler: bool = False) -> dict:
    shards, _ = E.select_shards(root, {"vault_portfolio": ""})
    lignes = list(E.load_snapshots(shards["vault_portfolio"]))
    curves = E.fusionner_points(lignes)
    config = dataclasses.replace(P.PersistenceConfig(), stale_fraction=0.5)      # courbes ~ 1 point / 9 jours
    vaults, matrice, periodes = P.return_matrix(curves, period_days=30, config=config)
    n_v, n_p = matrice.shape
    lignes_mois = []
    for k in range(12, n_p):
        suivant = matrice[:, k]
        ages = np.isfinite(matrice[:, max(0, k - 13):k]).sum(axis=1) >= 12
        elus = np.array([passe_la_regle(matrice[i, :k]) for i in range(n_v)])
        def moyenne(masque):
            x = suivant[masque & np.isfinite(suivant)]
            return float(net_de_part(x).mean()) if x.size else float("nan"), int(x.size)
        m_regle, n_regle = moyenne(elus)
        m_an, n_an = moyenne(ages)
        m_tous, n_tous = moyenne(np.ones(n_v, dtype=bool))
        lignes_mois.append({"periode": int(periodes[k]), "regle": m_regle, "n_regle": n_regle,
                            "inconnus_regle": int((elus & ~np.isfinite(suivant)).sum()),
                            "un_an": m_an, "n_un_an": n_an, "tous": m_tous, "n_tous": n_tous})
    def resume(cle, compte):
        x = np.array([m[cle] for m in lignes_mois if np.isfinite(m[cle])])
        return {"mois": int(x.size), "net_mensuel_moyen_pct": round(float(x.mean() * 100), 2) if x.size else None,
                "mois_gagnants": round(float((x > 0).mean()), 2) if x.size else None,
                "vaults_par_mois": round(float(np.mean([m[compte] for m in lignes_mois])), 1)}
    ecarts = np.array([m["regle"] - m["un_an"] for m in lignes_mois if np.isfinite(m["regle"]) and np.isfinite(m["un_an"])])
    rng = np.random.default_rng(20261129)
    boot = np.array([rng.choice(ecarts, ecarts.size).mean() for _ in range(4000)]) if ecarts.size >= 6 else np.array([])
    serie = np.array([m["regle"] for m in lignes_mois if np.isfinite(m["regle"])])
    boot_regle = np.array([rng.choice(serie, serie.size).mean() for _ in range(4000)]) if serie.size >= 6 else np.array([])
    gagnants = int((serie > 0).sum())
    from math import comb
    p_signe = float(sum(comb(serie.size, k) for k in range(gagnants, serie.size + 1)) / 2 ** serie.size) if serie.size else None
    # sensibilite : chaque mois suivant INCONNU d'un vault retenu est compte comme une perte de 50 %
    pessimiste = []
    for m in lignes_mois:
        n_total = m["n_regle"] + m["inconnus_regle"]
        if n_total:
            connu = m["regle"] * m["n_regle"] if np.isfinite(m["regle"]) else 0.0
            pessimiste.append((connu - 0.5 * m["inconnus_regle"]) / n_total)
    pessimiste = np.array(pessimiste)
    solidite = {"moyenne_pct": round(float(serie.mean() * 100), 2), "mediane_pct": round(float(np.median(serie) * 100), 2),
                "ecart_type_pct": round(float(serie.std(ddof=1) * 100), 2),
                "ic95_pct": [round(float(np.quantile(boot_regle, 0.025) * 100), 2), round(float(np.quantile(boot_regle, 0.975) * 100), 2)],
                "p_moyenne_positive": round(float((boot_regle <= 0).mean()), 4), "mois_gagnants": f"{gagnants}/{serie.size}",
                "p_test_des_signes": round(p_signe, 4), "pire_mois_pct": round(float(serie.min() * 100), 2),
                "meilleur_mois_pct": round(float(serie.max() * 100), 2),
                "si_inconnus_a_moins_50_pct": {"moyenne_pct": round(float(pessimiste.mean() * 100), 2),
                                               "mois_gagnants": round(float((pessimiste > 0).mean()), 2)}}
    sortie = {"vaults_avec_courbe": len(vaults), "mois_de_calendrier": int(n_p),
              "solidite_de_la_regle": solidite,
              "regle": resume("regle", "n_regle"), "tous_les_vaults_d_un_an": resume("un_an", "n_un_an"),
              "tous_les_vaults": resume("tous", "n_tous"),
              "mois_suivants_inconnus_pour_la_regle": int(sum(m["inconnus_regle"] for m in lignes_mois)),
              "ecart_regle_moins_un_an_pct": {"moyenne": round(float(ecarts.mean() * 100), 2) if ecarts.size else None,
                                              "ic95": [round(float(np.quantile(boot, 0.025) * 100), 2),
                                                       round(float(np.quantile(boot, 0.975) * 100), 2)] if boot.size else None,
                                              "p_un_cote": round(float((boot <= 0).mean()), 3) if boot.size else None},
              "part_du_leader": PART_LEADER, "source": "courbes vault_portfolio du coffre (relues apres coup : exploratoire)",
              "calcule_a": time.time(), "paper_read_only": True, "real_execution": False}
    # selection GELEE aujourd'hui pour le suivi PAPER : les vaults qui passent la regle sur tous les mois connus
    fermes = {str(x.get("vault") or "").lower() for x in lignes if x.get("is_closed") is True}
    aujourd_hui = []
    for i, vault in enumerate(vaults):
        if passe_la_regle(matrice[i]) and vault.lower() not in fermes:
            connus = matrice[i][np.isfinite(matrice[i])]
            cumul = np.cumprod(1.0 + connus)
            aujourd_hui.append({"vault": vault, "mois_connus": int(connus.size),
                                "six_derniers_mois_pct": round(float((np.prod(1.0 + matrice[i][-6:][np.isfinite(matrice[i][-6:])]) - 1) * 100), 1),
                                "pire_chute_pct": round(float((1.0 - cumul / np.maximum.accumulate(cumul)).max() * 100), 1)})
    sortie["passent_la_regle_aujourd_hui"] = len(aujourd_hui)
    # composition : la regle retient-elle autre chose que HLP ? (mesure le 29/11 : HLP retenu 29 mois sur 31)
    i_hlp = vaults.index(HLP) if HLP in vaults else None
    sans_hlp, hlp_seul, mois_avec_hlp, tailles = [], [], 0, []
    for k in range(12, n_p):
        elus = np.array([passe_la_regle(matrice[i, :k]) for i in range(n_v)])
        tailles.append(int(elus.sum()))
        if i_hlp is not None:
            mois_avec_hlp += int(elus[i_hlp])
            if np.isfinite(matrice[i_hlp, k]):
                hlp_seul.append(float(matrice[i_hlp, k]))
            elus[i_hlp] = False
        x = matrice[elus & np.isfinite(matrice[:, k]), k]
        if x.size:
            sans_hlp.append(float(net_de_part(x).mean()))
    sans_hlp, hlp_seul = np.array(sans_hlp), np.array(hlp_seul)
    def _t(x):
        return round(float(x.mean() / (x.std(ddof=1) / x.size ** 0.5)), 2) if x.size > 2 and x.std(ddof=1) > 0 else None
    sortie["composition"] = {
        "vaults_retenus_par_mois_mediane": int(np.median(tailles)), "hlp_retenu_mois": f"{mois_avec_hlp}/{n_p - 12}",
        "regle_sans_hlp": {"mois": int(sans_hlp.size), "net_mensuel_moyen_pct": round(float(sans_hlp.mean() * 100), 2) if sans_hlp.size else None,
                           "mois_gagnants": round(float((sans_hlp > 0).mean()), 2) if sans_hlp.size else None, "t": _t(sans_hlp)},
        "hlp_seul_sans_part_leader": {"mois": int(hlp_seul.size), "net_mensuel_moyen_pct": round(float(hlp_seul.mean() * 100), 2) if hlp_seul.size else None,
                                      "mois_gagnants": round(float((hlp_seul > 0).mean()), 2) if hlp_seul.size else None, "t": _t(hlp_seul)}}
    if geler:
        cible_gel = root / GEL
        if cible_gel.exists():
            sortie["gel"] = "DEJA_GELE : liste inchangee"
        else:
            T = time.time()
            cible_gel.parent.mkdir(parents=True, exist_ok=True)
            cible_gel.write_text(json.dumps({"gele_a": T, "gele_a_ms": int(T * 1000), "derniere_periode_connue": int(periodes[-1]),
                                             "regle": "un an d'historique, pire chute < 30 %, six derniers mois positifs",
                                             "vaults": aujourd_hui, "part_du_leader": PART_LEADER,
                                             "note": "liste figee pour le suivi PAPER ; jamais reecrite",
                                             "paper_read_only": True, "real_execution": False}, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
            sortie["gel"] = f"GELE : {len(aujourd_hui)} vaults"
    if ecrire:
        cible = root / SORTIE
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def rendement_depuis(curve, depuis_ms: int) -> dict | None:
    """Rendement de Dietz d'un vault entre son dernier point CONNU au gel et son dernier point : un depot n'est pas un
    gain. None si aucun point n'est posterieur au gel (rien a mesurer encore)."""
    pts = sorted((int(ts), v, g) for ts, v, g in curve if v is not None and g is not None)
    avant = [x for x in pts if x[0] <= depuis_ms]
    apres = [x for x in pts if x[0] > depuis_ms]
    if not avant or not apres:
        return None
    (t0, v0, g0), (t1, v1, g1) = avant[-1], apres[-1]
    gain = g1 - g0
    capital = v0 + 0.5 * (v1 - v0 - gain)
    if v0 <= 0 or capital <= 0:
        return None
    return {"ret": float(gain / capital), "du_ms": t0, "au_ms": t1, "jours": round((t1 - t0) / 86_400_000, 1)}


def suivre(root: Path, *, ecrire: bool) -> dict:
    """Suivi PAPER de la liste gelee : ce qu'aurait rapporte un depot egal dans chaque vault depuis le gel."""
    gel = json.loads((root / GEL).read_text(encoding="utf-8"))
    shards, _ = E.select_shards(root, {"vault_portfolio": ""})
    curves = E.fusionner_points(list(E.load_snapshots(shards["vault_portfolio"])))
    lignes = []
    for x in gel["vaults"]:
        m = rendement_depuis(curves.get(x["vault"], ()), int(gel["gele_a_ms"]))
        lignes.append({"vault": x["vault"], **(m or {"ret": None})})
    connus = np.array([net_de_part(np.array([x["ret"]]))[0] if x["vault"] != HLP else x["ret"] for x in lignes if x["ret"] is not None])
    sortie = {"gele_a": gel["gele_a"], "vaults_geles": len(lignes), "vaults_mesures": int(connus.size),
              "net_moyen_pct": round(float(connus.mean() * 100), 3) if connus.size else None,
              "vaults_gagnants": round(float((connus > 0).mean()), 2) if connus.size else None,
              "jours_de_suivi": max((x.get("jours") or 0.0) for x in lignes) if lignes else 0.0,
              "detail": lignes, "calcule_a": time.time(), "paper_read_only": True, "real_execution": False}
    if ecrire:
        (root / SUIVI).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    ap.add_argument("--geler", action="store_true", help="fige UNE fois la liste des vaults retenus aujourd'hui")
    ap.add_argument("--suivi", action="store_true", help="suivi PAPER de la liste gelee, sans rien recalculer d'autre")
    a = ap.parse_args(argv)
    if a.suivi:
        s = suivre(Path(a.root), ecrire=not a.sans_ecriture)
        print(json.dumps({k: v for k, v in s.items() if k != "detail"}, ensure_ascii=False))
        return 0
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture, geler=a.geler)
    print(json.dumps(s, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
