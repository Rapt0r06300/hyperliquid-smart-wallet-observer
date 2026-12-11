"""8/12/2026 — Florent : « toujours améliorer les stratégies et trouver un meilleur pnl » ; règle « aucune donnée
inventée ». Le corpus de la recherche mettait des tailles INVENTÉES à chaque épisode (3000 au meilleur prix, file 200,
flux 600) ; depuis le 6/12 le moteur d'exécution refuse une profondeur « complétée par hypothèse » : toute entrée
preneuse était donc NON MESURABLE et la recherche ne trouvait plus rien. Nos lignes BBO portent les VRAIES tailles
(`bid_sz`, `ask_sz`) : le corpus les garde ; absentes, rien n'est inventé (l'épisode reste non mesurable)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import catalogue_archives_recherche as CAT  # noqa: E402
import corpus_recherche as COR  # noqa: E402
import moteur_execution_prod as MEP  # noqa: E402


def _ecrire(root: Path, lignes: list[dict]) -> list[dict]:
    d = root / "runtime" / "data"
    d.mkdir(parents=True, exist_ok=True)
    (d / "bbo_tape.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    cat = CAT.cataloguer_complet(root, root / "rd", dossiers=("runtime/data",))
    return COR.construire(cat["sources"], root=root)["episodes"]


def _tick(i: int, **tailles) -> dict:
    return {"venue": "HL", "coin": "BTC", "ts_wall_ms": 1_000_000 + i * 1000, "bid": 64000.0 + i, "ask": 64001.0 + i,
            **tailles}


def test_les_episodes_portent_les_vraies_tailles_du_carnet(tmp_path: Path) -> None:
    eps = _ecrire(tmp_path, [_tick(i, bid_sz=2.5, ask_sz=1.25) for i in range(40)])
    assert eps
    e = eps[0]
    assert (e["bid_sz"], e["ask_sz"]) == (2.5, 1.25)
    assert e["asks"] == [[e["ask"], 1.25]] and e["bids"] == [[e["bid"], 2.5]], "le meilleur niveau OBSERVÉ"
    assert e["queue_devant_sz"] is None and e["vol_traversant_sz"] is None, "file et flux inconnus : jamais inventés"
    e["latence_ms"] = 0.0  # Fixture de calcul instantané explicite, pas une latence de marché observée.
    sortie = MEP.evaluer_episode(e, sens=1, horizon_ms=1000, modele_exec="taker", notional_usd=100.0)
    assert sortie["status"] != "UNMEASURABLE" or sortie["reason"] != "ENTRY_DEPTH_MISSING"


def test_sans_taille_observee_rien_n_est_invente(tmp_path: Path) -> None:
    eps = _ecrire(tmp_path, [_tick(i) for i in range(40)])
    assert eps
    e = eps[0]
    assert e["bid_sz"] is None and e["ask_sz"] is None and "asks" not in e and "bids" not in e
    e["latence_ms"] = 0.0  # Isole le contrôle de profondeur de l'hypothèse temporelle.
    sortie = MEP.evaluer_episode(e, sens=1, horizon_ms=1000, modele_exec="taker", notional_usd=100.0)
    assert (sortie["status"], sortie["reason"]) == ("UNMEASURABLE", "ENTRY_DEPTH_MISSING")
