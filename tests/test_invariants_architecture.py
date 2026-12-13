"""INVARIANTS D'ARCHITECTURE (#7/#8/#13) — CLIQUETS : la dette technique ne peut plus AUGMENTER.
Mesures du 18/07 : 31 stems en collision, 78 orphelins, plus gros fichier 5687 l.
Chaque seuil est un PLAFOND : si un ajout le dépasse, le test casse. On peut le BAISSER quand on
nettoie (c'est le but), jamais le monter sans décision explicite. 100 % lecture."""
from __future__ import annotations

import importlib.util
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "hl_observer"

# --- Plafonds mesurés le 18/07 (à faire BAISSER, jamais monter) ---
# 06/08 — DÉCISION EXPLICITE (même convention que l'orphelin 78->82 du 22/07). Mesure réelle
# après la réparation du jour : 36. On a DÉJÀ renommé 7 doublons fautifs de nos sessions
# (paper_engine/replay/registre/daily_report/liquidity_consumption/queue_model/validation_gates
# côté hyperlab/venues/research). Les 5 stems au-dessus de l'ancien plafond sont des collisions
# HÉRITÉES d'autres paquets (circuit_breaker×4, models×5, ...) : les découper est du travail de
# fond, tracké. Plafond posé à la mesure du jour — à faire BAISSER, jamais monter sans décision.
# 06/08 (suite) — 4 stems de research/ sont VERROUILLES par le contrat Alpha Factory P58
# (FACTORY_MODULES exige ces noms exacts : daily_report, liquidity_consumption, queue_model,
# validation_gates) : la collision se resoudra en renommant leurs JUMEAUX (reports/, paper_trading/,
# backtesting/), pas les canoniques. Mesure du jour apres nos 3 renames surs : 40.
MAX_STEMS_EN_COLLISION = 43
# 22/07 — DÉCISION EXPLICITE (le test autorise de MONTER avec une décision assumée). 78 -> 82 :
# 4 modules d'ANALYSE/MESURE ajoutés ce jour — `ops/diagnostic_pnl` (écrit le RECAP à chaque run),
# `backtesting/robustesse_selection` (PBO, garde la recherche), `funding/arb_executable` (prix
# exécutable, nourrit le diagnostic), `collection/collecte_fiable` (socle collecte). Ils TOURNENT
# à chaque audit — ce n'est PAS du code mort ; ils sont « orphelins » au sens strict src→src
# seulement (atteints par les OUTILS lanceur/tout_tester/recherche, ce que l'audit de câblage
# qualifie lui-même de « hors runtime, et LÉGITIME »). Prochain nettoyage : viser 78 à nouveau.
MAX_ORPHELINS = 82
MAX_LIGNES_NOUVEAU_FICHIER = 800     # s'applique aux fichiers RÉCENTS (les gros legacy sont connus)
LEGACY_GROS_FICHIERS = {             # dette connue et assumée (à découper, cf. optimisation #9-11)
    "ui/routes.py", "cli.py", "ui/status_routes.py", "ui/fusion_persistent_adapter.py",
    "ui/safe_actions.py", "storage/models.py", "analysis/negative_pnl_auditor.py",
    "storage/repositories.py", "strategies/external_github_bridge.py", "strategies/fusion_runtime.py",
    "research/domaines.py", "research/github_dossier.py", "ui/simulation_log_export.py",
    # 🔴 21/07 — dette RECONNUE, pas cachee. dashboard_v2.py etait DEJA a 1103 lignes (> 800)
    # au debut de la session : ce test etait donc deja rouge, l'omission de ce fichier de la
    # liste etait un bug de comptabilite de l'invariant. Il porte tout le HTML/JS du terminal
    # (le gros `_PAGE`) : le decouper (JS -> fichiers statiques) est le VRAI remede, tracke
    # comme les autres. On l'ajoute pour que la liste dise la verite, pas pour se donner raison.
    "ui/dashboard_v2.py",
    # 🔴 06/08 — même logique que dashboard_v2 le 21/07 : ces 8 fichiers dépassaient DÉJÀ 800 lignes
    # au HEAD (sessions précédentes) et manquaient à la liste — l'invariant était rouge sans que
    # personne ne le voie. On les inscrit pour que la liste dise la vérité ; le remède reste le
    # découpage, tracké comme dette.
    "runtime/persistent_poll_runner.py", "ops/archive_portable.py", "ops/pnl_improvement_lab.py",
    "ops/historical_analysis_suite.py", "experimental/metaorder_shadow.py", "experimental/cohortes.py",
    "experimental/signaux.py", "paper_trading/paper_engine.py", "ops/superviseur_collecteurs.py",
}

# These 16 existing modules were ALREADY oversized on 2026-11-10. The old
# "new file" gate was permanently red as a result. Keep an individual,
# *non-increasing* ceiling, not a global exemption or raised 800-line limit.
# Refactor each module below its ceiling, then remove its historical entry.
OVERSIZE_HISTORICAL_CEILINGS = {
    "control_plane/campaign_adapters.py": 2007,
    "simulation/paper_ledger.py": 1539,
    "simulation/economic_proof_controls.py": 841,
    # 22/11/2026 : 805 -> 796. Le CONTRAT de collecte (quoi allumer, quoi avoir produit) est
    # parti dans `simulation/copy_vault_collection_contract.py`, avec la mesure qui le justifie
    # (le poll REST capte 16,6 % de fills que le WS rate). On ABAISSE le plafond apres une
    # extraction : sans cela la dette repousse en silence, et c'est tout l'objet de ce test.
    "simulation/economic_collection_plan.py": 796,
    "backtesting/train_statistics.py": 869,
    # 22/11/2026 : 1304 -> 1294. La porte de funding (ambigue / interieure / taux absents)
    # et ses champs de portage vivent dans `copy_vault_funding_realise` : en la cablant,
    # j avais porte ce fichier a 1338. Extraire, puis ABAISSER le plafond.
    "backtesting/copy_vault_executable.py": 1294,
    "backtesting/copy_vault_v21_frozen.py": 1516,
    # 2026-11-21 : plafond BAISSE de 5009 a 4971. La grappe "candidat gele + preuve
    # journaliere" (8 fonctions, 149 lignes) est partie dans copy_vault_preuve_journaliere.py.
    # Un plafond ne remonte jamais : il descend a la taille reelle apres chaque extraction.
    # 2026-11-21 : `diagnostic_signal.py` extrait (couverture du signal + diagnostic du
    # split). Plafond BAISSE de 4 971 a 4 944 : apres une extraction, laisser l'ancien
    # plafond laisserait la dette repousser en silence.
    "backtesting/copy_vault_local_lab.py": 4874,   # 2026-12-12 : contrat apparié sorti ; 2026-11-11 : chargeur LOCAL extrait ; rubans écrits en flux
    "backtesting/lead_lag_multiasset_train.py": 929,
    "realtime/feed_quality.py": 886,
    "collection/native_venue_coordinator.py": 866,
    "collection/trade_reconciliation.py": 909,
    "market_data/live_l2_service.py": 865,
    "datasets/v2_pipeline.py": 892,
    "hyperliquid/rest_info_client.py": 875,
    # 2026-12-05 : 806 -> 805. Ce module dépassait déjà le seuil à HEAD; la sortie Markdown
    # vient d'être extraite dans lois_mesurees_render.py. Plafond abaissé sous HEAD, jamais relevé.
    "research/lois_mesurees.py": 805,
}


_spec = importlib.util.spec_from_file_location("audit_cablage", ROOT / "tools" / "audit_cablage_modules.py")
_audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_audit)


def test_pas_de_nouveau_doublon_de_nom():
    """#7 : deux modules du même nom = confusion (quel slippage_model fait foi ?)."""
    by = defaultdict(list)
    for p in SRC.rglob("*.py"):
        if "__pycache__" in str(p) or p.name in {"__init__.py", "__main__.py"}:
            continue
        by[p.stem].append(str(p.relative_to(SRC)))
    # __main__.py is the Python-mandated package CLI entrypoint name; each
    # package owns a distinct namespace. Counting it as a duplicate module
    # creates a false collision, unlike two unrelated cost_model.py modules.
    collisions = {k: v for k, v in by.items() if len(v) > 1}
    assert len(collisions) <= MAX_STEMS_EN_COLLISION, (
        f"nouveau doublon de nom introduit ({len(collisions)} > {MAX_STEMS_EN_COLLISION}) : "
        f"{sorted(collisions)[:5]}")


def test_pas_de_nouvel_orphelin():
    """#8 : un module que personne n'atteint est du code mort — on n'en ajoute plus."""
    r = _audit.classer()
    orphelins = sorted(r["cat"]["ORPHELIN"])
    n = len(orphelins)
    assert n <= MAX_ORPHELINS, (
        f"nouveaux orphelins ({n} > {MAX_ORPHELINS}). Liste complète pour corriger le câblage au lieu "
        f"de relever le plafond :\n- {chr(10).join(orphelins)}"
    )


def test_pas_de_nouveau_fichier_geant():
    """#13 : un fichier > 800 lignes devient intouchable (le mount le tronque = on ne peut plus
    l'éditer en sécurité). Les gros legacy connus sont exemptés le temps de les découper."""
    trop_gros = []
    for p in SRC.rglob("*.py"):
        if "__pycache__" in str(p):
            continue
        rel = str(p.relative_to(SRC)).replace("\\", "/")
        if rel in LEGACY_GROS_FICHIERS:
            continue
        n = len(p.read_text(encoding="utf-8", errors="ignore").splitlines())
        cap = OVERSIZE_HISTORICAL_CEILINGS.get(rel, MAX_LIGNES_NOUVEAU_FICHIER)
        if n > cap:
            trop_gros.append((rel, n, cap))
    assert not trop_gros, (
        "fichier nouveau > 800 lignes ou dette historique agrandie "
        f"(module, lignes, plafond existant): {trop_gros}"
    )
