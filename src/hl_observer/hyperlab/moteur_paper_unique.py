"""Moteur PAPER local : Copy-Vault seul, capital x1 borné par le contrat canonique.

Ce moteur historique ne modélise pas les clôtures. Il réserve donc intégralement le notionnel et
les coûts estimés de chaque fill; aucune exposition n'est libérée par compensation de sens.
"""
from __future__ import annotations

import math
from collections.abc import Mapping

from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD, PAPER_EQUITY_USD
from hl_observer.strategies.active_scope import require_active_strategy


class PaperIntent:
    def __init__(self, famille: str, venue: str, symbole: str, side: str, notionnel_usd: float,
                 prix_ref: float, ts: float) -> None:
        self.famille = require_active_strategy(famille)
        if side not in ("buy", "sell"):
            raise ValueError(f"side invalide: {side}")
        notionnel = float(notionnel_usd)
        prix = float(prix_ref)
        horodatage = float(ts)
        if not math.isfinite(notionnel) or not 0 < notionnel <= MAX_GROSS_EXPOSURE_USD:
            raise ValueError(f"notionnel PAPER doit être > 0 et <= {MAX_GROSS_EXPOSURE_USD:.2f} USD")
        if not math.isfinite(prix) or prix <= 0:
            raise ValueError("prix de référence doit être fini et positif")
        if not math.isfinite(horodatage):
            raise ValueError("timestamp doit être fini")
        self.venue = venue
        self.symbole = symbole
        self.side = side
        self.notionnel_usd = notionnel
        self.prix_ref = prix
        self.ts = horodatage


class MoteurPaper:
    def __init__(self, capital_usd: float = PAPER_EQUITY_USD) -> None:
        capital = float(capital_usd)
        if not math.isfinite(capital) or capital != PAPER_EQUITY_USD:
            raise ValueError(f"capital PAPER contractuel: {PAPER_EQUITY_USD:.2f} USD exactement")
        self.capital_usd = capital
        self.enveloppe_usd = min(capital, MAX_GROSS_EXPOSURE_USD)
        self.fills = []
        self.ledger = []
        self.frais_cumules = 0.0
        self.slippage_cumule = 0.0
        self._expo_brute_usd = 0.0
        self._expo_par_cle = {}  # (venue,symbole) -> notionnel signe
        self._prix_moyen_par_cle = {}

    def exposition_brute(self) -> float:
        return self._expo_brute_usd

    def capital_disponible(self) -> float:
        """Capital non engagé après réserves brutes, frais et slippage d'entrée estimés."""
        return max(0.0, self.capital_usd - self.exposition_brute()
                   - self.frais_cumules - self.slippage_cumule)

    def soumettre(self, intent: PaperIntent, *, cout_bps: float = 5.0, slippage_bps: float = 2.0) -> dict:
        """Réserve le notionnel et les coûts avant fill; les clôtures ne sont pas modélisées ici."""
        cout_bps = float(cout_bps)
        slippage_bps = float(slippage_bps)
        if (not math.isfinite(cout_bps) or not math.isfinite(slippage_bps)
                or cout_bps < 0 or slippage_bps < 0 or slippage_bps >= 10_000):
            raise ValueError("frais/slippage doivent être finis, non négatifs et exécutables")
        cle = (intent.venue, intent.symbole)
        signe = 1.0 if intent.side == "buy" else -1.0
        exposition_existante = self._expo_par_cle.get(cle, 0.0)
        if exposition_existante and math.copysign(1.0, exposition_existante) != signe:
            rej = {"accepte": False, "raison": "CLOTURE_NON_MODELISEE",
                   "expo_brute": self.exposition_brute(), "demande": intent.notionnel_usd}
            self.ledger.append({"type": "REFUS", **rej, "famille": intent.famille})
            return rej
        frais = intent.notionnel_usd * cout_bps / 1e4
        slippage = intent.notionnel_usd * slippage_bps / 1e4
        reserve = intent.notionnel_usd + frais + slippage
        if reserve > self.capital_disponible() + 1e-9:
            rej = {"accepte": False, "raison": "CAPITAL_PAPER_INSUFFISANT",
                   "expo_brute": self.exposition_brute(), "demande": intent.notionnel_usd,
                   "reserve_couts": frais + slippage, "capital_disponible": self.capital_disponible()}
            self.ledger.append({"type": "REFUS", **rej, "famille": intent.famille})
            return rej
        prix_exec = intent.prix_ref * (1.0 + signe * slippage_bps / 1e4)
        if not math.isfinite(prix_exec) or prix_exec <= 0:
            raise ValueError("prix d'exécution PAPER invalide")
        self.frais_cumules += frais
        self.slippage_cumule += slippage
        self._expo_brute_usd += intent.notionnel_usd
        ancien = self._expo_par_cle.get(cle, 0.0)
        ancien_prix = self._prix_moyen_par_cle.get(cle, prix_exec)
        nouveau = ancien + signe * intent.notionnel_usd
        self._prix_moyen_par_cle[cle] = (
            (abs(ancien) * ancien_prix + intent.notionnel_usd * prix_exec) / abs(nouveau)
            if abs(nouveau) > 1e-9 else prix_exec
        )
        self._expo_par_cle[cle] = nouveau
        fill = {"famille": intent.famille, "venue": intent.venue, "symbole": intent.symbole,
                "side": intent.side, "notionnel": intent.notionnel_usd, "prix_exec": prix_exec,
                "frais": frais, "slippage_estime": slippage, "ts": intent.ts}
        self.fills.append(fill)
        self.ledger.append({"type": "FILL", **fill})
        return {"accepte": True, "fill": fill}

    def equity(self, marks: dict | None = None) -> dict:
        """Marque d'abord toutes les positions; marque absente/invalide => equity inconnue.

        Chaque mark est un rendement signé décimal depuis le prix moyen d'exécution (p.ex. 0.01 = +1 %).
        """
        if marks is None or not isinstance(marks, Mapping):
            marks = {}
        non_realise = 0.0
        inconnues = []
        for (venue, sym), notion in self._expo_par_cle.items():
            if abs(notion) <= 1e-9:
                continue
            m = marks.get((venue, sym))
            if m is None:
                inconnues.append(f"{venue}:{sym}:mark_absent")
                continue
            try:
                rendement = float(m)
            except (TypeError, ValueError):
                inconnues.append(f"{venue}:{sym}:mark_invalide")
                continue
            if not math.isfinite(rendement):
                inconnues.append(f"{venue}:{sym}:mark_invalide")
                continue
            non_realise += notion * rendement
        base = {"capital": self.capital_usd, "frais": self.frais_cumules,
                "slippage_estime": self.slippage_cumule, "couts": self.frais_cumules + self.slippage_cumule,
                "expo_brute": self.exposition_brute()}
        if inconnues:
            return {**base, "status": "UNMEASURABLE", "equity": None, "non_realise": None,
                    "raisons": inconnues}
        eq = self.capital_usd - self.frais_cumules - self.slippage_cumule + non_realise
        return {**base, "status": "MEASURED_FROM_MARKS", "equity": eq,
                "non_realise": non_realise, "raisons": []}
