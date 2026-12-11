"""REGISTRE UNIQUE DES STRATÉGIES DU LABO (4/12/2026). PAPER, lecture seule.

DEMANDE DE FLORENT, le 4/12/2026 : « Et tout doit être noté, les stratégies utilisées, les résultats, tout doit être
lisible et exploitable ». Ce module réunit en UN document et UN tableur :
  * chaque hypothèse du banc (``runtime/research_lab/banc_hypotheses/REGISTRE.jsonl``) : ce qu'elle fait en clair, qui
    l'a choisie et pourquoi, découverte, confirmation, jugement en avant, ordre de grandeur en dollars pour 100 $ ;
  * le moteur Copy-Vault (``runtime/labo_autonome/ETAT.json``) ;
  * toutes les lois mesurées du registre (``hl_observer.research.lois_mesurees``).
Sorties : ``docs/labo/REGISTRE_DES_STRATEGIES.md`` (à lire) et ``docs/labo/REGISTRE_DES_STRATEGIES.csv`` (à ouvrir dans
Excel : « ; », virgule décimale, UTF-8 avec BOM). Réécrits à chaque passage du banc ; aucune donnée n'est inventée et
aucun résultat de découverte ou de confirmation n'est présenté comme un gain : seule la colonne « en avant » prouve.

    python tools/registre_des_strategies.py        (réécrit les deux fichiers)
"""
from __future__ import annotations

import csv
import io
import json
import statistics
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

from hl_observer.research import banc_hypotheses as B  # noqa: E402
from hl_observer.research import lois_mesurees as L  # noqa: E402

SORTIE_MD = Path("docs") / "labo" / "REGISTRE_DES_STRATEGIES.md"
SORTIE_CSV = Path("docs") / "labo" / "REGISTRE_DES_STRATEGIES.csv"
REGISTRE_DU_BANC = Path("runtime") / "research_lab" / "banc_hypotheses" / "REGISTRE.jsonl"
ETAT_DU_LABO = Path("runtime") / "labo_autonome" / "ETAT.json"

VERDICTS = {"RIEN": "rien (perd, ou ne se distingue pas du hasard)", "TROP_PEU": "trop peu de trades pour juger",
            "TROP_PEU_EN_CONFIRMATION": "trop peu de trades en confirmation",
            "ECHOUE_EN_CONFIRMATION": "passe la découverte, échoue en confirmation",
            "RETENUE_POUR_L_AVANT": "gelée : jugée sur les jours d'après"}
EN_AVANT = {"TROP_TOT": "trop tôt", "EN_COURS": "en cours", "PROMETTEUSE_EN_AVANT": "prometteuse en avant (papier, rien d'activé)",
            "REFUTEE_EN_AVANT": "réfutée en avant", "NON_PROUVEE_EN_AVANT": "non prouvée en avant"}
LOIS = {"REFUTE": "réfutée", "CONFIRME": "confirmée", "LIMITE": "insuffisante (il faut plus de données)"}
SOURCES = {"ia": "IA locale", "voisin": "voisine d'une meilleure", "suite": "suite systématique", "imposee": "à la main"}
COLONNES = ["famille", "numéro", "stratégie", "source", "pourquoi", "verdict", "détail", "découverte net pb/trade",
            "découverte trades", "découverte borne basse pb", "confirmation net pb/trade", "confirmation trades",
            "confirmation borne basse pb", "$/jour pour 100 $ (confirmation)", "en avant", "en avant net pb/trade",
            "en avant trades", "date", "où vérifier", "données"]
#: 4/12/2026 : le banc cherche aussi sur l'historique EXTERNE (CryptoHFTData) ; chaque mesure dit sur quelles données.
DONNEES = {"externe": "historique externe (CryptoHFTData)", "alina": "nos collectes"}


def _cle(x: Mapping[str, Any]) -> str:
    return str(x.get("ident")) + ("@externe" if x.get("donnees") == "externe" else "")


def _md(x: Any) -> str:
    if not isinstance(x, (int, float)):
        return "—"
    texte = f"{float(x):+.2f}".rstrip("0").rstrip(".")
    return texte.replace(".", ",").replace("-", "−")


def _tab(x: Any) -> str:
    if not isinstance(x, (int, float)):
        return ""
    return f"{float(x):.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _lire_jsonl(chemin: Path) -> list[dict[str, Any]]:
    if not chemin.is_file():
        return []
    sortie = []
    for brut in chemin.read_text(encoding="utf-8").splitlines():
        try:
            sortie.append(json.loads(brut))
        except ValueError:
            continue
    return sortie


def _cellule(texte: Any) -> str:
    return str(texte).replace("|", "/").replace("\n", " ")


def lire(racine: Path) -> dict[str, Any]:
    lignes = _lire_jsonl(racine / REGISTRE_DU_BANC)
    mesures = {_cle(x): x for x in lignes if x.get("type") == "MESURE"}
    gels = {str(x["ident"]): x for x in lignes if x.get("type") == "GEL"}
    avant: dict[str, dict[str, Any]] = {}
    for x in lignes:
        if x.get("type") == "EN_AVANT":
            avant[str(x["ident"])] = x
    try:
        etat = json.loads((racine / ETAT_DU_LABO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        etat = {}
    # 10/12/2026 : PISTES LIBRES (tools/piste_libre.py) : idées hors grammaire, déclarées d'avance, un seul regard.
    libres = [m for m in lignes if m.get("type") == "LIBRE_MESURE"]
    gels_libres = {str(m.get("ident")) for m in lignes if m.get("type") == "LIBRE_GEL"}
    return {"mesures": mesures, "gels": gels, "avant": avant, "exploration": (etat or {}).get("exploration"),
            "libres": libres, "gels_libres": gels_libres}


def _lignes_du_tableur(donnees: Mapping[str, Any]) -> list[list[str]]:
    lignes: list[list[str]] = []
    for _cle_mesure, m in sorted(donnees["mesures"].items(), key=lambda kv: int(kv[1].get("n") or 0)):
        ident = str(m.get("ident"))
        b, j = m.get("bilan") or {}, ((donnees["avant"].get(ident) or {}).get("jugement") or {})
        d, c = b.get("decouverte") or {}, b.get("confirmation") or {}
        lignes.append(["banc des hypothèses", str(m.get("n") or ""), str(m.get("en_clair") or ident),
                       SOURCES.get(str(m.get("source")), str(m.get("source"))), str(m.get("pourquoi") or ""),
                       VERDICTS.get(str(b.get("verdict")), str(b.get("verdict"))), ident,
                       _tab(d.get("net_moyen_pb")), str(d.get("trades") or 0), _tab(d.get("borne_basse_pb")),
                       _tab(c.get("net_moyen_pb")), str(c.get("trades") or 0), _tab(c.get("borne_basse_pb")),
                       _tab((m.get("dollars_par_jour_100") or {}).get("confirmation")),
                       EN_AVANT.get(str(j.get("verdict")), "") if j else ("gelée, pas encore jugée" if ident in donnees["gels"] else ""),
                       _tab(j.get("net_moyen_pb")), str(j.get("trades") or "") if j else "", str(m.get("a") or "")[:10],
                       str(REGISTRE_DU_BANC).replace("\\", "/"), DONNEES.get(str(m.get("donnees") or "alina"), "nos collectes")])
    for m in donnees.get("libres") or []:
        b = m.get("bilan") or {}
        d, c = b.get("decouverte") or {}, b.get("confirmation") or {}
        lignes.append(["piste libre", str(m.get("n") or ""), str(m.get("en_clair") or m.get("ident")),
                       "inscrite après coup (verdict d'origine)" if m.get("apres_coup") else "déclarée d'avance",
                       str(m.get("preenregistrement") or ""), VERDICTS.get(str(b.get("verdict")), str(b.get("verdict"))),
                       str(m.get("ident")), _tab(d.get("net_moyen_pb")), str(d.get("trades") or ""), _tab(d.get("borne_basse_pb")),
                       _tab(c.get("net_moyen_pb")), str(c.get("trades") or ""), _tab(c.get("borne_basse_pb")),
                       _tab((m.get("dollars_par_jour_100") or {}).get("confirmation")),
                       "gelée, pas encore jugée" if str(m.get("ident")) in donnees.get("gels_libres", set()) else "",
                       "", "", str(m.get("a") or "")[:10], str(REGISTRE_DU_BANC).replace("\\", "/"), "coffre"])
    expl = donnees.get("exploration")
    if isinstance(expl, Mapping) and expl.get("essais"):
        meilleur = expl.get("meilleur") or {}
        lignes.append(["moteur Copy-Vault", "", f"Copier ou contrer les ordres des leaders (corpus du {expl.get('du')} au {expl.get('au')})",
                       "moteur + cerveau du labo", "", str(expl.get("raison") or ("recherche ouverte" if expl.get("ouverte") else "")),
                       f"{expl.get('essais')} essais, {expl.get('positifs') or 0} en gain en moyenne ; meilleur n° {meilleur.get('numero')} "
                       f"mesuré sur les jours d'apprentissage : pas une preuve", "", "", "", "", "", "",
                       _tab(meilleur.get("usd_par_jour")), "", "", "", "", "docs/labo/CARNET_DU_LABO.md", "nos collectes"])
    for loi in L.LOIS:
        lignes.append(["loi mesurée", loi.cle, loi.titre, "", "", LOIS.get(loi.verdict, loi.verdict.lower()), loi.chiffre,
                       "", "", "", "", "", "", "", "", "", "", loi.date, loi.ou_verifier, ""])
    return lignes


def _document(donnees: Mapping[str, Any]) -> str:
    mesures: Sequence[Mapping[str, Any]] = sorted(donnees["mesures"].values(), key=lambda m: int(m.get("n") or 0))
    gels, avant = donnees["gels"], donnees["avant"]
    texte = ["# Registre des stratégies du labo (PAPER)", "",
             f"Réécrit par le labo le {time.strftime('%d/%m/%Y à %H:%M')}. Rien n'est activé : c'est de la recherche sur données "
             "réelles. Une stratégie n'est **prouvée** que par les jours qui suivent son gel (colonne « en avant ») ; la "
             "découverte et la confirmation servent à choisir, ce n'est **pas une preuve** de gain.", "",
             "Le même contenu, une ligne par stratégie, s'ouvre dans Excel : `docs/labo/REGISTRE_DES_STRATEGIES.csv`.", "",
             "## En résumé", ""]
    def net(m: Mapping[str, Any], periode: str) -> float | None:
        valeur = ((m.get("bilan") or {}).get(periode) or {}).get("net_moyen_pb")
        return float(valeur) if isinstance(valeur, (int, float)) else None

    # La plus SOLIDE = le meilleur « plus mauvais des deux périodes » (une seule période positive ne suffit pas).
    deux = [m for m in mesures if net(m, "decouverte") is not None and net(m, "confirmation") is not None]
    meilleure = max(deux, key=lambda m: min(net(m, "decouverte") or 0.0, net(m, "confirmation") or 0.0), default=None)
    prometteuses = sum(1 for x in avant.values() if (x.get("jugement") or {}).get("verdict") == "PROMETTEUSE_EN_AVANT")
    texte.append(f"- Banc des hypothèses : {len(mesures)} mesurées sur {len(B.toutes_les_hypotheses())}, {len(gels)} gelée(s), "
                 f"{prometteuses} prometteuse(s) en avant.")
    if meilleure is not None:
        d, c = meilleure["bilan"]["decouverte"], meilleure["bilan"]["confirmation"]
        texte.append(f"- La plus solide sur les deux périodes (pas une preuve) : « {meilleure.get('en_clair')} » — découverte "
                     f"{_md(d['net_moyen_pb'])} pb par trade ({d['trades']} trades), confirmation {_md(c['net_moyen_pb'])} pb par trade "
                     f"({c['trades']} trades), soit {_md((meilleure.get('dollars_par_jour_100') or {}).get('confirmation'))} $ par jour "
                     "pour 100 $ engagés une position à la fois.")
    expl = donnees.get("exploration")
    if isinstance(expl, Mapping) and expl.get("essais"):
        m = expl.get("meilleur") or {}
        texte.append(f"- Moteur Copy-Vault (copier les leaders) : {expl.get('essais')} essais sur le corpus du {expl.get('du')} au "
                     f"{expl.get('au')}, {expl.get('positifs') or 0} en gain en moyenne ; meilleur {_md(m.get('usd_par_jour'))} $ par "
                     f"jour sur les jours d'apprentissage (estimation prudente {_md(m.get('estimation_prudente'))} $) : pas une preuve.")
    texte.append(f"- Lois mesurées (pistes tranchées une fois pour toutes, protocole écrit d'avance) : {len(L.LOIS)}.")
    texte += ["", "## 1. Hypothèses gelées (jugées sur les jours d'après leur gel)", ""]
    if gels:
        texte += ["| n° | Stratégie | Confirmation (pb/trade) | En avant | En avant (pb/trade, trades) |", "|---|---|---|---|---|"]
        for ident in gels:
            m = donnees["mesures"].get(ident) or donnees["mesures"].get(ident + "@externe") or {}
            j = (avant.get(ident) or {}).get("jugement") or {}
            c = ((m.get("bilan") or {}).get("confirmation") or {})
            texte.append(f"| {m.get('n', '')} | {_cellule(m.get('en_clair') or ident)} | {_md(c.get('net_moyen_pb'))} | "
                         f"{EN_AVANT.get(str(j.get('verdict')), 'pas encore jugée')} | {_md(j.get('net_moyen_pb'))} ({j.get('trades', 0)}) |")
    else:
        texte.append("Aucune pour l'instant.")
    texte += ["", "## 2. Toutes les hypothèses mesurées par le banc", ""]
    if not mesures:
        texte.append("Aucune hypothèse mesurée pour l'instant : le banc commence au prochain passage du labo.")
    else:
        texte += ["| n° | Stratégie | Choisie par | Découverte (pb/trade, trades) | Confirmation (pb/trade, trades) | Verdict | "
                  "$/jour pour 100 $ |", "|---|---|---|---|---|---|---|"]
        for m in mesures:
            b = m.get("bilan") or {}
            d, c = b.get("decouverte") or {}, b.get("confirmation") or {}
            texte.append(f"| {m.get('n', '')} | {_cellule(m.get('en_clair'))} | {SOURCES.get(str(m.get('source')), m.get('source'))}"
                         f"{' — historique externe' if m.get('donnees') == 'externe' else ''} | "
                         f"{_md(d.get('net_moyen_pb'))} ({d.get('trades', 0)}) | {_md(c.get('net_moyen_pb'))} ({c.get('trades', 0)}) | "
                         f"{VERDICTS.get(str(b.get('verdict')), b.get('verdict'))} | "
                         f"{_md((m.get('dollars_par_jour_100') or {}).get('confirmation'))} |")
        appris = B.ce_que_le_banc_a_appris(mesures)
        if appris:
            texte += ["", "## 3. Ce que le banc a appris (net médian par trade en découverte, réglage par réglage)", ""]
            texte += [f"- {a['reglage']} = {a['valeur']} : {_md(a['net_median_pb'])} pb ({a['hypotheses']} hypothèses)" for a in appris]
        texte += ["", "## 4. Qui choisit le mieux (mêmes marchés : chaque méthode ne voit que la découverte, la confirmation la juge)", "",
                  "| Univers | Choisie par | Hypothèses | Découverte (net médian) | Confirmation (net médian) | Positives sur les deux |",
                  "|---|---|---|---|---|---|"]
        groupes: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
        for m in mesures:
            groupes.setdefault((str((m.get("hypothese") or {}).get("univers")), str(m.get("source"))), []).append(m)
        for (univers, source), g in sorted(groupes.items()):
            dec = [net(m, "decouverte") for m in g if net(m, "decouverte") is not None]
            conf = [net(m, "confirmation") for m in g if net(m, "confirmation") is not None]
            deux = sum(1 for m in g if (net(m, "decouverte") or -1.0) > 0 and (net(m, "confirmation") or -1.0) > 0)
            texte.append(f"| {univers} | {SOURCES.get(source, source)} | {len(g)} | {_md(statistics.median(dec)) if dec else '—'} | "
                         f"{_md(statistics.median(conf)) if conf else '—'} | {deux} ({deux / len(g):.0%}) |")
    libres = sorted(donnees.get("libres") or [], key=lambda m: int(m.get("n") or 0))
    texte += ["", "## Pistes libres (idées hors grammaire : déclarées d'avance, un seul regard, règles du banc)", ""]
    if libres:
        texte += ["| n° | Piste | Verdict | Découverte pb/trade (trades) | Confirmation pb/trade (trades) | Comment |",
                  "|---:|---|---|---:|---:|---|"]
        for m in libres:
            b = m.get("bilan") or {}
            d, c = b.get("decouverte") or {}, b.get("confirmation") or {}
            comment = ("inscrite après coup : " + _cellule(m.get("preenregistrement") or "")) if m.get("apres_coup") else "déclarée d'avance"
            if str(m.get("ident")) in donnees.get("gels_libres", set()):
                comment += " ; GELÉE (pas une preuve : seuls les jours d'après comptent)"
            texte.append(f"| {m.get('n')} | {_cellule(m.get('en_clair') or m.get('ident'))} | "
                         f"{VERDICTS.get(str(b.get('verdict')), str(b.get('verdict')))} | "
                         f"{_md(d.get('net_moyen_pb'))} ({d.get('trades', '—')}) | {_md(c.get('net_moyen_pb'))} ({c.get('trades', '—')}) | "
                         f"{comment} |")
    else:
        texte.append("Aucune pour l'instant. Outil : `tools/piste_libre.py` (declarer, puis mesurer une seule fois).")
    texte += ["", f"## 5. Les {len(L.LOIS)} lois mesurées", ""]
    texte += [f"- **{loi.titre}** — {LOIS.get(loi.verdict, loi.verdict.lower())} ({loi.date}) : {_cellule(loi.chiffre)} "
              f"_Vérifier : {loi.ou_verifier or '—'}_" for loi in L.LOIS]
    texte += ["", "## Où tout se trouve", "",
              f"- Journal complet du banc (une ligne par choix, mesure, gel, jugement) : `{str(REGISTRE_DU_BANC).replace(chr(92), '/')}`",
              "- Carnet du moteur Copy-Vault : `docs/labo/CARNET_DU_LABO.md`",
              "- Tableau historique de toutes les pistes : `docs/audit/TABLEAU_DES_PISTES_2026-11-29.md`",
              "- Où en est le labo, en direct : `runtime/labo_autonome/OU_EN_EST_LE_LABO.txt`", ""]
    return "\n".join(texte)


def ecrire(racine: Path) -> tuple[Path, Path]:
    donnees = lire(racine)
    md, tab = racine / SORTIE_MD, racine / SORTIE_CSV
    md.parent.mkdir(parents=True, exist_ok=True)
    tampon = io.StringIO()
    ecrivain = csv.writer(tampon, delimiter=";", lineterminator="\r\n")
    ecrivain.writerow(COLONNES)
    ecrivain.writerows(_lignes_du_tableur(donnees))
    for chemin, contenu, encodage in ((md, _document(donnees), "utf-8"), (tab, tampon.getvalue(), "utf-8-sig")):
        tmp = chemin.with_name(chemin.name + ".tmp")
        tmp.write_text(contenu, encoding=encodage, newline="")
        tmp.replace(chemin)
    return md, tab


if __name__ == "__main__":
    for chemin in ecrire(RACINE):
        print(f"écrit : {chemin}")
