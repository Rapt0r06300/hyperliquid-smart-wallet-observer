"""Rattrapage horaire cible, sans upload ni certification implicite."""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
H = 3_600_000


def targets(report):
    if report["etat"] != "COUVERTURE_TEMPORELLE_SEULEMENT":
        raise ValueError("Type de bilan inattendu.")
    start, end = report["intervalle_ms"]
    rows = report["cibles_a_verifier"]
    if (type(start) is not int or type(end) is not int
            or not H <= start <= end < start + 24 * H or len(rows) > 48):
        raise ValueError("Perimetre excessif ou invalide.")
    exact = {}
    for row in rows:
        c, h = row["coin"], row["heure_ms"]
        if (not isinstance(c, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}(?::[A-Za-z0-9][A-Za-z0-9_.-]{0,31})?", c)
                or ".." in c or type(h) is not int or h % H
                or not (start - 30_000)//H <= h//H <= end//H):
            raise ValueError("Couple marche-heure non autorise.")
        exact[(c, h//H)] = None
    return list(exact)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bilan",type=Path, default=ROOT/"runtime/diagnostics/open-add-carnets-20261128-00-dot.json")
    parser.add_argument("--telecharger",action="store_true")
    parser.add_argument("--reapparier",nargs=3,type=Path,metavar=("RUBAN","RECU","TRANCHE"))
    args = parser.parse_args()
    pairs = targets(json.loads(args.bilan.read_text(encoding="utf-8-sig")))
    sys.path[:0] = [str(ROOT/"src"),str(ROOT/"tools")]
    from hl_observer.backtesting.lecteur_telechargements import LecteurTelechargements
    lire = None
    if args.telecharger:
        from cryptohftdata_reseau import ClientCHD, Regulateur
        from cryptohftdata_rythme import au_rythme_commun
        public = ClientCHD(None, regulateur=Regulateur(depart=1, maximum=1, minimum=1))
        lire = au_rythme_commun(public.lire_une_fois, ROOT)
    reader = LecteurTelechargements(ROOT, vaults=[], lire_chd=lire, pause_s=0.0)
    catalogue = []
    horaires = {}
    for c, h in pairs:
        record = {"coin":c,"heure_ms":h*H,"lignes":0,"trou_comble":False}
        try:
            reader._derniere_empreinte_horaire = None
            t = reader.fichier("orderbook", h, c)
            if t is not None and t.num_rows > 0:
                if args.reapparier:
                    colonnes = ["received_time", "event_time", "symbol", "side", "price", "quantity"]
                    horaires.setdefault(c, []).append((reader._derniere_empreinte_horaire,t.select(colonnes)))
                record.update(etat="SOURCE_RELUE_A_REAPPARIER",lignes=t.num_rows)
            else:
                record.update(etat="SOURCE_SANS_LIGNES")
        except Exception as exc:
            record.update(etat="NON_VERIFIE", type_erreur=type(exc).__name__)
        catalogue.append(record)
    preuves = reader.prendre_les_empreintes()
    rapprochement = None
    if args.reapparier:
        sys.path.insert(0,str(ROOT))
        from tools.attach_books_open_add_dot import audit
        compl = {coin: reader._cache_carnets_horaires.reconstruire(data, coin=coin)[0]
                 for coin,data in horaires.items()}
        rapprochement = audit(*args.reapparier, complements=compl)
    print(json.dumps({"catalogue":catalogue,"cibles":len(pairs),"reappariement":rapprochement,
                      "empreintes_source_count":len(preuves),
                      "compteurs_lecteur":reader.audit["fichiers"],
                      "catalogue_complet_prouve":False, "publication":False}),flush=True)
    return 0 if all(r["lignes"] > 0 for r in catalogue) else 2


if __name__ == "__main__":
    raise SystemExit(main())
