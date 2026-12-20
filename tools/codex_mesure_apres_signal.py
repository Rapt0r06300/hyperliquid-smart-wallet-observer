"""Mesure exploratoire de markout sur des tranches figées, sans preuve de PnL."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import derive_apres_signal as mesure  # noqa: E402
from codex_identite_etude import identite_etude  # noqa: E402

from hl_observer.backtesting.copy_vault_coffre_vers_labo import copiable_par_la_politique  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402


def ajouter(compte: dict, horizon: int, ligne: dict) -> None:
    """Sommes descriptives de mouvements et spreads, sans supposer de fills."""
    bloc = compte.setdefault(horizon, {"n": 0, "mouvement_pb": 0.0, "ecart_pb": 0.0})
    bloc["n"] += 1
    bloc["mouvement_pb"] += ligne["mouvement_pb"]
    bloc["ecart_pb"] += ligne["ecart_pb"]


def moyennes(compte: dict) -> None:
    for bloc in compte.values():
        bloc["mouvement_moyen_pb"] = bloc.pop("mouvement_pb") / bloc["n"]
        bloc["ecart_moyen_pb"] = bloc.pop("ecart_pb") / bloc["n"]


def etudier(dossier: Path) -> dict:
    manifeste = verifier_tranche_preparee(dossier)
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [x for ligne in flux if ligne.strip() and (x := json.loads(ligne))
                  and x.get("causal_forward_eligible") is True and is_local_forward_source(x.get("signal_source"))
                  and x.get("signal_time_basis") == "LOCAL_RECEIPT" and copiable_par_la_politique(x)]
    par_coin = defaultdict(list)
    for ordre in ordres:
        if (type(ordre.get("signal_ts_ms")) is not int or ordre["signal_ts_ms"] <= 0
                or type(ordre.get("direction")) is not int or ordre["direction"] not in (-1, 1)):
            raise ValueError("signal invalide")
        par_coin[ordre["coin"]].append(ordre)
    comptes: Counter = Counter()
    sommes: dict = {}
    par_case: dict[str, dict] = {}
    coins_vus = set()
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            if bloc["coin"] in coins_vus:
                raise ValueError("marché de carnet dupliqué")
            coins_vus.add(bloc["coin"])
            carnets = mesure.CarnetsCompacts()
            for carnet in bloc["carnets"]:
                if carnet.get("coin") != bloc["coin"]:
                    raise ValueError("marché de carnet incohérent")
                carnets.ajouter(carnet)
            carnets.trier()
            for ordre in par_coin.get(bloc["coin"], ()):
                resultat = mesure.mesurer_un_signal(carnets, ordre["signal_ts_ms"], ordre["direction"],
                    horizons_ms=[s * 1000 for s in mesure.PROTOCOLE["horizons_s"]])
                if "refus" in resultat:
                    comptes[resultat["refus"]] += 1
                    continue
                comptes["ENTREES_MESUREES"] += 1
                taille = mesure.taille_au_signal(ordre)
                case = "/".join(mesure.case_de(resultat["penche"], ordre["coin"], taille))
                for horizon, sortie in resultat["horizons"].items():
                    if sortie is None:
                        comptes[f"SORTIE_NON_MESURABLE_{horizon}"] += 1
                    else:
                        ajouter(sommes, horizon, sortie)
                        ajouter(par_case.setdefault(case, {}), horizon, sortie)
    comptes["MARCHE_SANS_CARNET"] += sum(len(v) for c, v in par_coin.items() if c not in coins_vus)
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("tranche modifiée pendant la mesure")
    moyennes(sommes)
    for compte in par_case.values():
        moyennes(compte)
    return {"tranche": dossier.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "ordres": len(ordres),
            "comptes": dict(comptes), "horizons": sommes, "par_case": par_case}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut = a.reference.read_bytes()
    reference = json.loads(brut)
    fichiers = (Path(__file__), Path(mesure.__file__),
                RACINE / "src/hl_observer/backtesting/copy_vault_labo_deux_phases.py",
                RACINE / "src/hl_observer/backtesting/copy_vault_coffre_vers_labo.py",
                RACINE / "src/hl_observer/normalization/l2_book.py",
                RACINE / "src/hl_observer/collection/forward_poll_fills.py")

    def empreintes():
        return {str(f.relative_to(RACINE)): hashlib.sha256(f.read_bytes()).hexdigest() for f in fichiers}

    outils = ("tools/codex_mesure_apres_signal.py", "tools/derive_apres_signal.py")
    identite = identite_etude(RACINE, outils)
    sources = empreintes()
    resultats, vus = [], set()
    for tranche in reference["tranches"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in vus:
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        resultat = etudier(a.dossier / nom)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        resultats.append(resultat)
    if (not resultats or brut != a.reference.read_bytes() or sources != empreintes()
            or identite != identite_etude(RACINE, outils)):
        raise ValueError("référence ou sources absentes ou modifiées")
    rapport = {"portee": "MARKOUT_EXPLORATOIRE_NON_PNL", "preuve_economique": False,
               "limites": ["Les lignes peuvent se recouvrir dans le temps.",
                           "Les moyennes portent sur les sorties observables seulement.",
                           "Les cases sont exploratoires et ne prouvent aucun avantage net."],
               "protocole": mesure.PROTOCOLE, "reference_sha256": hashlib.sha256(brut).hexdigest(),
               "sources_sha256": sources, "identite_etude": identite,
               "tranches": resultats}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Mesure exploratoire écrite : {a.sortie}", flush=True)


if __name__ == "__main__":
    main()
