r"""Tous les verdicts vivants, recalcules chaque jour, chacun avec sa date (« Labo » 34, 30/11/2026). Lecture seule.

Un verdict sans date ment par omission : on ne sait pas s'il a ete calcule hier ou il y a trois semaines. Ce tableau
relit chaque suivi et donne, pour chacun, son etat, sa date de calcul et l'age de ses DONNEES.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = Path("runtime") / "reports" / "copy_vault_quant_lab"
FM = BASE / "facteurs_marche"
SORTIE = BASE / "VERDICTS_DU_JOUR.json"

def _portage_prouve(d: dict) -> str:
    """Le jugement consigne une seule fois sur la fenetre jamais regardee (1/12/2026) : il reste au tableau pour toujours."""
    regle, reference = d.get("regle") or {}, d.get("reference") or {}
    return (f"{d.get('verdict')} ; regle {(regle.get('couts_mesures') or {}).get('net_total_pct'):+.2f} % ; "
            f"couts doubles {(regle.get('couts_doubles') or {}).get('net_total_pct'):+.2f} % ; "
            f"HYPE + ZEC {reference.get('net_total_pct'):+.2f} % du capital sur {d.get('jours')} j")


def _pistes_en_avant(d: dict) -> str:
    morceaux = [f"{nom} illisible" if "erreur" in p else f"{nom} {p.get('net_pct_du_capital'):+.2f} %"
                for nom, p in (d.get("pistes") or {}).items()]
    return f"{d.get('etat')} ; " + " ; ".join(morceaux)


#: (nom, fichier, extracteur du verdict)
SUIVIS = (
    ("compte PAPER V2", BASE / "COMPTE_PAPER_UNIQUE_V2.json",
     lambda d: f"{d.get('pnl_usdc')} USDC ; preuve {((d.get('survie') or {}).get('tests_sequentiels') or {}).get('total', {}).get('verdict')}"),
    ("portage couvert", FM / "SUIVI_PORTAGE_COUVERT.json", lambda d: f"{d.get('etat')} ; net {d.get('net_pct_du_capital')} % du capital"),
    ("portage entre places, fixe", FM / "SUIVI_PORTAGE_ENTRE_PLACES_FIXE.json",
     lambda d: f"{d.get('heures_suivies')} h suivies ; net {d.get('net_bps_du_notionnel')} bps"),
    ("volume 4 h (recherche)", FM / "SUIVI_ECHELLE_4H.json", lambda d: f"{d.get('jours_de_suivi')} j ; net {d.get('net_bps_par_jour')} bps/j"),
    ("vaults geles (HLP)", BASE / "copiabilite" / "SUIVI_SELECTION_VAULTS.json",
     lambda d: f"{d.get('vaults_mesures')}/{d.get('vaults_geles')} mesures ; net {d.get('net_moyen_pct')} %"),
    ("habilete des leaders", Path("runtime/reports/copy_vault_quant_lab/copiabilite/SUIVI_HABILETE.json"), lambda d: str(d.get("etat"))),
    ("comptes publics geles (copie)", BASE / "listes_publiques" / "SUIVI_COMPTES_PUBLICS.json",
     lambda d: f"{d.get('ouvertures')} ouvertures ; 4 h : {((d.get('horizons') or {}).get('4 h') or {}).get('suivre', {}).get('verdict')}"),
    ("moteur de decouverte (puissance)", BASE / "decouverte" / "PUISSANCE_DU_DERNIER_RAPPORT.json",
     lambda d: f"{d.get('prouvables_en_30_jours_a_80_pct')} cellule(s) prouvable(s) en 30 j sur {d.get('cellules_a_moyenne_positive')}"),
    # 1/12/2026 (« garder tous les bons resultats ») : le resultat PROUVE reste au tableau, les pistes y sont suivies
    ("portage juge hors echantillon", FM / "portage_elargi" / "PORTAGE_ELARGI_VERDICT_FENETRE.json", _portage_prouve),
    ("pistes de portage en avant", FM / "portage_elargi" / "SUIVI_PISTES_EN_AVANT.json", _pistes_en_avant),
    ("portage PURR en avant", FM / "portage_elargi" / "SUIVI_PISTES_EN_AVANT_2026-12-01-PURR.json", _pistes_en_avant),
)

# These reports belong to Carry, HLP deposit, or research-only portfolio tracks.
# Their source files remain archived, but the official Copy-Vault daily view must
# not read or present their measurements as active economic evidence.
SUIVIS_HORS_SCOPE = frozenset({
    "compte PAPER V2",
    "portage couvert",
    "portage entre places, fixe",
    "volume 4 h (recherche)",
    "portage juge hors echantillon",
    "pistes de portage en avant",
    "portage PURR en avant",
})


def _jour(ts) -> str | None:
    return dt.datetime.fromtimestamp(float(ts), dt.timezone.utc).strftime("%Y-%m-%d %H:%M") if isinstance(ts, (int, float)) else None


def tableau(root: Path, now: float | None = None, suivis=SUIVIS) -> list[dict]:
    t = time.time() if now is None else now
    lignes = []
    for nom, chemin, extraire in suivis:
        if nom in SUIVIS_HORS_SCOPE:
            lignes.append({"suivi": nom, "verdict": "DISABLED_BY_SCOPE", "calcule_le": None,
                           "donnees_jusqu_au": None, "famille": "non Copy-Vault"})
            continue
        p = root / chemin
        if not p.is_file():
            lignes.append({"suivi": nom, "verdict": "ABSENT", "calcule_le": None, "donnees_jusqu_au": None})
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            verdict = extraire(d)
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            lignes.append({"suivi": nom, "verdict": f"ILLISIBLE ({type(exc).__name__})", "calcule_le": None, "donnees_jusqu_au": None})
            continue
        # un jugement consigne une fois porte « consigne_a » ; « calcule_a » peut valoir 0, qui est une date valable
        calc = d.get("calcule_a") if d.get("calcule_a") is not None else d.get("consigne_a")
        lignes.append({"suivi": nom, "verdict": verdict, "calcule_le": _jour(calc),
                       "age_du_calcul_h": round((t - float(calc)) / 3600, 1) if isinstance(calc, (int, float)) else None,
                       "donnees_jusqu_au": (d.get("derniere_barre") or d.get("derniere_heure") or d.get("dernier_jour_de_bougie")
                                            or d.get("au"))})
    return lignes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    lignes = tableau(Path(a.root))
    if not a.sans_ecriture:
        (Path(a.root) / SORTIE).write_text(json.dumps({"calcule_a": time.time(), "verdicts": lignes}, ensure_ascii=False, indent=1), encoding="utf-8")
    for x in lignes:
        print(f"{x['suivi']:<34} {str(x['calcule_le']):<17} donnees {str(x['donnees_jusqu_au']):<11} {x['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
