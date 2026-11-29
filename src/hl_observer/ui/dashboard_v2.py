"""Dashboard v2 — terminal de trading hacker, complet et lisible.

Router FastAPI SÉPARÉ monté à /v2. Ne touche jamais le gros routes.py. Read-only:
/api/simulation/status (ledger canonique) + /v2/equity_history (courbe réelle
persistante). « On voit tout » : PnL héros, courbe, flux d'activité live, scanner,
coûts nets, refus (no-trade), positions, câblage. Aucune donnée inventée : chaque
panneau lit un champ réel du status, sinon état vide honnête.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from hl_observer.ops.echec_silencieux import noter as _noter_echec

CANONICAL_STATUS_FIELDS = (
    "net_pnl_usdt", "equity_usdt", "winrate_pct", "open_positions", "open_exposure_usdt",
    "closed_trades", "realized_pnl_usdt", "unrealized_pnl_usdt", "positions",
    "paper_ledger", "fusion_runtime", "scanner", "engine_running", "server_running",
    "read_only", "equity",
)


def separate_dashboard_data_lanes(rows: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """Separate PAPER, SYNTHETIC and LIVE rows and never promise a return."""
    lanes: dict[str, list[dict[str, object]]] = {"PAPER": [], "SYNTHETIC": [], "LIVE": []}
    for raw in rows:
        if not isinstance(raw, Mapping):
            return {"status": "UNMEASURABLE", "reason": "INVALID_ROW", "paper_only": True, "real_execution": False}
        origin = str(raw.get("data_origin") or raw.get("origin") or "").strip().upper()
        if origin not in lanes:
            return {"status": "UNMEASURABLE", "reason": "MISSING_OR_UNKNOWN_DATA_ORIGIN", "paper_only": True, "real_execution": False}
        row = dict(raw)
        for key, value in row.items():
            if isinstance(value, float) and not math.isfinite(value):
                return {"status": "UNMEASURABLE", "reason": "NONFINITE_METRIC", "paper_only": True, "real_execution": False}
        lanes[origin].append(row)
    return {
        "status": "PROVEN",
        "lanes": lanes,
        "economics_certified": False,
        "return_promise": None,
        "paper_only": True,
        "real_execution": False,
    }

_PAGE = r"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>HYPERSMART // OBSERVER</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;700&display=swap" rel="stylesheet">
<style>
:root{
 --bg:#0d161b;--surface:rgba(255,255,255,.045);--surface2:rgba(255,255,255,.07);
 --green:#2ce69b;--green2:#39d99a;--red:#ff5c6a;--amber:#ffce5b;--cyan:#4fd8ff;
 --txt:#eef6f1;--mut:#93a89d;--mut2:#5c6f66;
 --line:rgba(255,255,255,.10);--line2:rgba(44,230,155,.30);
 --sans:'Space Grotesk',system-ui,sans-serif;--mono:'JetBrains Mono',ui-monospace,monospace;
}
*{box-sizing:border-box}html,body{margin:0}
body{background:
 radial-gradient(1250px 680px at 80% -20%,rgba(44,230,155,.11),transparent 60%),
 radial-gradient(900px 600px at 3% 118%,rgba(79,216,255,.06),transparent 58%),
 linear-gradient(180deg,#101c22,var(--bg) 40%);
 color:var(--txt);font-family:var(--sans);min-height:100vh;padding:clamp(14px,2vw,30px) clamp(12px,1.9vw,28px) 46px;-webkit-font-smoothing:antialiased;overflow-x:hidden}
/* grille de fond + scanlines */
body::before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;
 background-image:linear-gradient(rgba(44,230,155,.04) 1px,transparent 1px),linear-gradient(90deg,rgba(44,230,155,.04) 1px,transparent 1px);
 background-size:44px 44px;mask:radial-gradient(1200px 700px at 50% 8%,#000,transparent 78%)}
body::after{content:"";position:fixed;inset:0;pointer-events:none;z-index:1;opacity:.28;
 background:repeating-linear-gradient(0deg,rgba(0,0,0,0) 0,rgba(0,0,0,0) 2px,rgba(0,0,0,.10) 3px);mix-blend-mode:multiply;animation:scan 8s linear infinite}
.num{font-family:var(--mono);font-variant-numeric:tabular-nums}
.wrap{width:min(93vw,1360px);margin:auto;position:relative;z-index:2}
@keyframes blink{0%,46%{opacity:1}50%,96%{opacity:.12}}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.28}}
@keyframes ring{0%{r:3.2;opacity:.7}100%{r:16;opacity:0}}
@keyframes fade{from{opacity:0;transform:translateX(-4px)}to{opacity:1;transform:none}}
@keyframes scan{to{transform:translateY(44px)}}
@keyframes sweep{0%{left:-30%}100%{left:130%}}
@keyframes flick{0%,100%{opacity:.5}50%{opacity:1}}
/* top bar */
.top{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:18px;padding:6px 2px 13px;border-bottom:1px solid var(--line);position:sticky;top:0;z-index:6;background:linear-gradient(180deg,var(--bg) 62%,transparent);backdrop-filter:blur(6px)}
.logo{font-family:var(--sans);font-weight:700;font-size:16px;letter-spacing:4px;color:var(--txt)}
.logo b{color:var(--green)}.logo .s{color:var(--mut2)}
.logo .c{color:var(--green);animation:blink 1.15s steps(1) infinite}
.logo .sub{display:block;font-family:var(--mono);font-size:9.5px;letter-spacing:2.5px;color:var(--mut);margin-top:4px;font-weight:400}
.leds{font-family:var(--mono);font-size:11px;color:var(--mut);display:flex;gap:16px;align-items:center}
.led{display:inline-flex;align-items:center;gap:6px}
.led .d{width:7px;height:7px;border-radius:50%;background:var(--green);box-shadow:0 0 9px var(--green);animation:pulse 2.4s infinite}
.led.off .d{background:var(--red);box-shadow:0 0 9px var(--red)}
.led.warn .d{background:var(--amber);box-shadow:0 0 9px var(--amber)}
.clk{color:var(--mut2)}
/* hero */
.hero{position:relative;margin-bottom:14px}
.hero-head{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:4px}
.pnl-big{font-family:var(--mono);font-weight:700;font-size:clamp(40px,6vw,72px);line-height:.98;letter-spacing:-1.5px;transition:color .5s}
.pnl-pos{color:var(--green);text-shadow:0 0 26px rgba(44,230,155,.4)}
.pnl-neg{color:var(--red);text-shadow:0 0 26px rgba(255,92,106,.34)}
.pnl-sub{font-family:var(--mono);font-size:12.5px;color:var(--mut);margin-top:8px;letter-spacing:.3px}
.hero-hl{text-align:right;font-family:var(--mono);font-size:10.5px;color:var(--mut2);letter-spacing:1px;line-height:1.7}
.hero-hl b{color:var(--green2)}
.chart{position:relative;height:clamp(150px,20vh,196px);margin-top:6px;border:1px solid var(--line);border-radius:12px;background:linear-gradient(180deg,rgba(44,230,155,.02),transparent);overflow:hidden}
.chart svg{width:100%;height:100%;display:block}
.axis{position:absolute;left:12px;right:12px;bottom:6px;display:flex;justify-content:space-between;font-family:var(--mono);font-size:9.5px;color:var(--mut2)}
/* strip KPI */
.strip{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:12px 0}
.st{border:1px solid var(--line);border-radius:11px;padding:11px 14px 12px;background:linear-gradient(180deg,rgba(44,230,155,.05),transparent 55%),var(--surface);position:relative;overflow:hidden;border-top:1px solid var(--line2)}
.st::after{content:"";position:absolute;top:0;left:-30%;width:26%;height:100%;background:linear-gradient(90deg,transparent,rgba(44,230,155,.06),transparent);animation:sweep 7s linear infinite}
.st .k{font-family:var(--mono);font-size:9.5px;letter-spacing:1.5px;color:var(--mut);text-transform:uppercase}
.st .v{font-family:var(--mono);font-size:22px;font-weight:700;margin-top:6px;color:var(--txt)}
/* grilles */
.g2{display:grid;grid-template-columns:1.15fr .85fr;gap:11px;margin-bottom:10px}
.g3{display:grid;grid-template-columns:repeat(3,1fr);gap:11px;margin-bottom:10px}
.card{border:1px solid var(--line);border-radius:13px;padding:13px 16px;background:linear-gradient(180deg,rgba(255,255,255,.022),transparent 60%),var(--surface);position:relative}
.card h3{margin:0 0 12px;font-family:var(--mono);font-size:10.5px;font-weight:600;letter-spacing:2px;color:var(--green2);text-transform:uppercase;display:flex;justify-content:space-between;align-items:center}
.card h3 .hint{color:var(--mut2);letter-spacing:0;font-weight:400}
/* flux d'activité */
.feed{height:clamp(198px,25vh,244px);overflow:hidden;font-family:var(--mono);font-size:11px;line-height:1.75;display:flex;flex-direction:column-reverse}
.feed .ev{flex:0 0 auto;animation:fade .25s ease;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.feed .t{color:var(--mut2)}
.feed .tag{display:inline-block;min-width:64px;color:var(--mut)}
.ev-open .tag{color:var(--green)}.ev-close .tag{color:var(--cyan)}.ev-no .tag{color:var(--amber)}
.ev-scan .tag{color:var(--mut)}.ev-warn .tag{color:var(--red)}.ev-sys .tag{color:var(--mut2)}
.cur{color:var(--green);animation:blink 1.1s steps(1) infinite}
/* tables */
table{width:100%;border-collapse:collapse;font-family:var(--mono);font-size:11.5px}
th{text-align:left;font-weight:500;color:var(--mut);font-size:9.5px;letter-spacing:1px;text-transform:uppercase;padding:0 0 8px;border-bottom:1px solid var(--line)}
td{padding:7px 0;border-bottom:1px solid rgba(255,255,255,.03);color:var(--txt)}
tr:last-child td{border-bottom:0}
.tag2{font-family:var(--mono);font-size:9px;font-weight:700;padding:2px 6px;border-radius:5px;letter-spacing:.5px}
.tg-s{color:var(--amber);background:rgba(255,206,91,.1)}.tg-g{color:var(--green);background:rgba(44,230,155,.1)}
/* kv + barres */
.kv{display:flex;justify-content:space-between;font-family:var(--mono);font-size:11px;padding:6px 0;border-bottom:1px solid rgba(255,255,255,.03);color:var(--mut)}
.kv:last-child{border-bottom:0}.kv b{color:var(--txt);font-weight:500}
.bar{height:6px;border-radius:4px;background:rgba(255,255,255,.05);overflow:hidden;margin-top:4px}
.bar>i{display:block;height:100%;border-radius:4px}
.scanline{position:absolute;top:14px;right:16px;font-family:var(--mono);font-size:9px;letter-spacing:1px;color:var(--green);animation:flick 1.4s infinite}
/* wiring */
.rail{display:flex;gap:8px;flex-wrap:wrap;align-items:center;font-family:var(--mono);font-size:10.5px;color:var(--mut);border:1px solid var(--line);border-radius:11px;padding:11px 14px;background:var(--surface)}
.rail .n{display:inline-flex;align-items:center;gap:6px;padding:2px 9px;border-radius:20px;background:rgba(255,255,255,.03)}
.rail .n .d{width:6px;height:6px;border-radius:50%}
.foot{text-align:center;font-family:var(--mono);font-size:9.5px;color:var(--mut2);margin-top:16px;letter-spacing:1px}
@media(min-width:1700px){.wrap{width:min(88vw,1440px)}}
@media(max-width:1150px){.g2{grid-template-columns:1fr}}
@media(max-width:1000px){.strip{grid-template-columns:repeat(3,1fr)}.g3{grid-template-columns:1fr 1fr}}
@media(max-width:760px){.strip{grid-template-columns:repeat(2,1fr)}.g3{grid-template-columns:1fr}.top{flex-wrap:wrap}.leds{flex-wrap:wrap;gap:10px 14px}.hero-head{flex-direction:column;gap:10px}.hero-hl{text-align:left}}
@media(max-width:470px){.strip{grid-template-columns:1fr 1fr}.leds{font-size:10px;gap:8px 12px}.card{padding:12px 13px}}

/* ═══════════ FINITION HACKER PRO (surcouche, mêmes classes) ═══════════ */
#matrix{position:fixed;inset:0;z-index:0;opacity:.045;pointer-events:none}
@keyframes reveal{from{opacity:0;transform:translateY(15px)}to{opacity:1;transform:none}}
.wrap>*{animation:reveal .6s cubic-bezier(.2,.7,.2,1) both}
.wrap>*:nth-child(2){animation-delay:.05s}.wrap>*:nth-child(3){animation-delay:.1s}
.wrap>*:nth-child(4){animation-delay:.15s}.wrap>*:nth-child(5){animation-delay:.2s}
.wrap>*:nth-child(6){animation-delay:.25s}.wrap>*:nth-child(7){animation-delay:.3s}
.wrap>*:nth-child(n+8){animation-delay:.35s}
/* cartes: coins de terminal + hover lumineux + léger lift */
.card{transition:border-color .35s ease,box-shadow .35s ease,transform .25s cubic-bezier(.2,.7,.2,1)}
.card::before,.card::after{content:"";position:absolute;width:13px;height:13px;pointer-events:none;opacity:.4;transition:opacity .35s,width .35s,height .35s}
.card::before{top:-1px;left:-1px;border-top:1.5px solid var(--green);border-left:1.5px solid var(--green);border-top-left-radius:12px}
.card::after{bottom:-1px;right:-1px;border-bottom:1.5px solid var(--green);border-right:1.5px solid var(--green);border-bottom-right-radius:12px}
.card:hover{border-color:var(--line2);box-shadow:0 0 0 1px rgba(44,230,155,.16),0 16px 44px -20px rgba(44,230,155,.4);transform:translateY(-3px)}
.card:hover::before,.card:hover::after{opacity:1;width:19px;height:19px}
/* KPI: hover + valeur verte lumineuse */
.st{transition:border-color .3s,box-shadow .3s,transform .25s cubic-bezier(.2,.7,.2,1)}
.st:hover{border-color:var(--line2);box-shadow:0 12px 34px -18px rgba(44,230,155,.45);transform:translateY(-3px)}
.st .v{color:var(--green2);text-shadow:0 0 18px rgba(44,230,155,.28)}
/* lignes de table: hover vert avec barre latérale */
tbody tr{transition:background .2s,box-shadow .2s}
tbody tr:hover{background:rgba(44,230,155,.06);box-shadow:inset 2px 0 0 var(--green)}
/* flash quand une valeur change (feeling live) */
@keyframes flashv{0%{color:var(--green);text-shadow:0 0 18px var(--green)}100%{}}
.flash{animation:flashv .75s ease}
/* le graphe respire */
@keyframes breathe{0%,100%{box-shadow:inset 0 0 0 1px var(--line)}50%{box-shadow:inset 0 0 36px -12px rgba(44,230,155,.3),inset 0 0 0 1px rgba(44,230,155,.24)}}
.chart{animation:breathe 4.5s ease-in-out infinite}
/* accent scan sous le logo */
.logo{position:relative}
.logo::after{content:"";position:absolute;left:0;bottom:-7px;height:1px;width:100%;background:linear-gradient(90deg,var(--green),transparent);opacity:.45}
/* LED plus nettes, hero plus riche */
.led .d{box-shadow:0 0 11px var(--green),0 0 4px var(--green)}
.pnl-pos{text-shadow:0 0 32px rgba(44,230,155,.48),0 0 9px rgba(44,230,155,.32)}
/* titres verts un peu plus vifs + scrollbars discrètes */
.card h3{color:var(--green)}
::-webkit-scrollbar{width:6px;height:6px}::-webkit-scrollbar-thumb{background:rgba(44,230,155,.22);border-radius:3px}
::-webkit-scrollbar-track{background:transparent}

/* ═══ CRÉATIF v2 ═══ */
#spot{position:fixed;inset:0;z-index:1;pointer-events:none;background:radial-gradient(380px circle at var(--mx,50%) var(--my,-300px),rgba(44,230,155,.075),transparent 66%)}
.hero{position:relative;z-index:1}
.hero::before{content:"";position:absolute;top:-70px;left:-80px;width:260px;height:260px;border-radius:50%;background:conic-gradient(from 0deg,transparent,rgba(44,230,155,.17),transparent 44%);filter:blur(30px);animation:spin 11s linear infinite;z-index:-1;pointer-events:none}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes glitch{0%,90%,100%{transform:none;text-shadow:none}91%{transform:translate(1px,-1px);text-shadow:-1px 0 var(--cyan),1px 0 var(--red)}93%{transform:translate(-1px,1px)}95%{transform:none}}
.logo b{animation:glitch 7s infinite}
.ticker{overflow:hidden;border:1px solid var(--line);border-radius:9px;background:var(--surface);margin-bottom:14px;padding:7px 0;position:relative;white-space:nowrap}
.ticker::before,.ticker::after{content:"";position:absolute;top:0;width:64px;height:100%;z-index:2;pointer-events:none}
.ticker::before{left:0;background:linear-gradient(90deg,var(--bg),transparent)}
.ticker::after{right:0;background:linear-gradient(270deg,var(--bg),transparent)}
.ticker-in{display:inline-block;animation:marq 30s linear infinite;font-family:var(--mono);font-size:11px;color:var(--mut);letter-spacing:.4px;will-change:transform}
.ticker-in b{color:var(--green)}.ticker-in .s{color:var(--mut2);margin:0 13px}
.ticker:hover .ticker-in{animation-play-state:paused}
@keyframes marq{from{transform:translateX(0)}to{transform:translateX(-50%)}}
#mg-live{filter:drop-shadow(0 0 11px #2ce69b) drop-shadow(0 0 3px #eafff5)}

/* ═══════════ CSS PREMIUM — très haute qualité ═══════════ */
:root{--shadow:0 2px 6px rgba(0,0,0,.30),0 24px 48px -26px rgba(0,0,0,.72);--hl:inset 0 1px 0 rgba(255,255,255,.07)}
/* Cartes: BORDURE EN DÉGRADÉ (padding-box/border-box) + highlight interne + ombre douce */
.card{border:1px solid transparent;border-radius:14px;
 background:
  linear-gradient(180deg,rgba(255,255,255,.034),rgba(255,255,255,.006) 55%),var(--surface) padding-box,
  linear-gradient(135deg,rgba(44,230,155,.32),rgba(255,255,255,.06) 38%,rgba(44,230,155,.05)) border-box;
 box-shadow:var(--hl),var(--shadow)}
.card:hover{box-shadow:var(--hl),0 0 0 1px rgba(44,230,155,.18),0 28px 56px -26px rgba(44,230,155,.34);transform:translateY(-3px)}
.card::before,.card::after{opacity:.22}
.card:hover::before,.card:hover::after{opacity:.9}
/* KPI: même finition premium + accent vert net en haut */
.st{border:1px solid transparent;border-radius:12px;
 background:
  linear-gradient(180deg,rgba(44,230,155,.07),rgba(255,255,255,.006) 60%),var(--surface) padding-box,
  linear-gradient(180deg,rgba(44,230,155,.45),rgba(255,255,255,.05)) border-box;
 box-shadow:var(--hl),var(--shadow)}
.st .v{font-size:23px;letter-spacing:-.4px}
/* Graphe: fond riche + bordure dégradée */
.chart{border:1px solid transparent;
 background:
  linear-gradient(180deg,rgba(44,230,155,.05),rgba(0,0,0,0) 72%),var(--surface) padding-box,
  linear-gradient(180deg,rgba(44,230,155,.24),rgba(255,255,255,.05)) border-box;
 box-shadow:var(--hl)}
/* Ticker: finition verre */
.ticker{border:1px solid transparent;
 background:linear-gradient(180deg,rgba(255,255,255,.03),transparent),var(--surface) padding-box,
  linear-gradient(90deg,rgba(44,230,155,.28),rgba(255,255,255,.04)) border-box;box-shadow:var(--hl)}
/* Dividers dégradés + typo numérique tabulaire partout */
.kv{border-bottom:1px solid transparent;border-image:linear-gradient(90deg,rgba(255,255,255,.06),transparent) 1}
.num,.pnl-big,.st .v,td,.feed,.ticker-in{font-variant-numeric:tabular-nums}
.pnl-big{letter-spacing:-2px}
.card h3{letter-spacing:2.4px}
th{letter-spacing:1.2px}
/* tags + puces plus nets */
.tag2{box-shadow:inset 0 0 0 1px rgba(255,255,255,.06)}
/* scrollbar premium */
::-webkit-scrollbar-thumb{background:linear-gradient(180deg,rgba(44,230,155,.38),rgba(44,230,155,.16));border-radius:4px}
</style></head>
<body><canvas id="matrix"></canvas><div id="spot"></div><div class="wrap">
 <div class="top">
   <div class="logo"><b>HYPER</b>SMART<span class="s">//</span>OBSERVER<span class="c">_</span>
     <span class="sub" id="boot">BOOT · HYPERLIQUID READ-ONLY · PAPER SIMULATION</span></div>
   <div class="leds">
     <span class="led" id="l-safe"><span class="d"></span>SAFE·<span id="ro">read_only</span></span>
     <span class="led" id="l-eng"><span class="d"></span>ENGINE</span>
     <span class="led" id="l-ws"><span class="d"></span>WS</span>
     <span class="led" id="l-fund"><span class="d"></span>FUNDING</span>
     <span class="clk" id="clk">--:--:--</span>
   </div>
 </div>

 <div class="ticker"><div class="ticker-in" id="tick"></div></div>
 <div class="hero">
   <div class="hero-head">
     <div>
       <div class="pnl-big pnl-pos" id="pnl">+0.00</div>
       <div class="pnl-sub">PnL net <span id="pnl-unit">USDC</span> <span style="color:var(--mut2)">depuis le début</span> · equity <span id="eq" class="num">…</span> · <span id="chg" class="num">+0.00%</span> · <span id="mode">live</span><span id="carry-sub" style="color:var(--cyan)"></span></div>
       <div id="pannes" style="display:none;margin-top:6px;color:#f88;font-size:12px"></div>
     </div>
     <div class="hero-hl">EQUITY // <span id="mg-span">…</span><br><b id="mg-hi"></b><br><span id="mg-lo"></span></div>
   </div>
   <div class="chart" style="position:relative">
   <svg viewBox="0 0 1000 210" preserveAspectRatio="none">
     <defs>
       <linearGradient id="mgfill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2ce69b" stop-opacity="0.22"/><stop offset="1" stop-color="#2ce69b" stop-opacity="0"/></linearGradient>
       <filter id="glow" x="-15%" y="-40%" width="130%" height="180%"><feGaussianBlur stdDeviation="2.4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
     </defs>
     <g id="mg-grid" opacity="0.42"></g>
     <line id="mg-base" x1="0" x2="1000" stroke="#2ce69b" stroke-width="1" stroke-dasharray="2 7" opacity="0.3"/>
     <path id="mg-area" fill="url(#mgfill)" d=""/>
     <path id="mg-line" fill="none" stroke="#2ce69b" stroke-width="2.1" stroke-linejoin="round" stroke-linecap="round" filter="url(#glow)" d=""/>
     <g id="mg-evts"></g>
     <circle id="mg-ring" r="3.2" fill="none" stroke="#2ce69b" stroke-width="1.4" style="animation:ring 2s ease-out infinite"/>
     <circle id="mg-live" r="3.3" fill="#2ce69b" style="filter:drop-shadow(0 0 7px #2ce69b)"/>
   </svg>
   <div id="mg-vide" style="display:none;position:absolute;inset:0;align-items:center;justify-content:center;font-family:var(--mono);font-size:12px;color:var(--mut2);text-align:center;line-height:1.8"></div>
   <div class="axis"><span id="mg-t0"></span><span id="mg-baselbl" style="color:var(--mut2)">╌ base = equity départ</span><span id="mg-t1"></span></div>
   </div>
 </div>

 <div class="strip">
   <div class="st"><div class="k">Winrate</div><div class="v" id="wr">…</div></div>
   <div class="st"><div class="k">Positions <span class="hint" id="pos-bd"></span></div><div class="v" id="pos">…</div></div>
   <div class="st"><div class="k">Trades clos</div><div class="v" id="trd">…</div></div>
   <div class="st"><div class="k">Marge engagée (Copy-Vault)</div><div class="v" id="expo">…</div></div>
   <div class="st"><div class="k">Profit factor</div><div class="v" id="pf">…</div></div>
 </div>

 <div class="card" style="margin-bottom:12px"><h3>MAIN_PAPER <span class="hint">— livre principal — Copy-Vault uniquement · le grand chiffre en haut = MAIN_PAPER · la voie EXPERIMENTAL_PAPER ci-dessous est SÉPARÉE (ledger/budget isolés, jamais mélangée) —</span></h3>
   <table><thead><tr><th style="width:34%">stratégie</th><th style="width:16%">positions</th><th style="width:26%">réalisé paper</th><th style="width:24%;text-align:right">état</th></tr></thead><tbody id="strattb"></tbody></table></div>

 <div class="card" style="margin-bottom:12px"><h3>Copy-Vault exploratoire <span class="hint">— simulation PAPER séparée · non certifiée · OOS/forward non prouvés · <span id="xp-sum">…</span></span></h3>
   <table><thead><tr><th style="width:18%">coin</th><th style="width:12%">sens</th><th style="width:18%">notionnel paper</th><th style="width:18%">prix d'entrée</th><th style="width:20%">variation paper indicative</th><th style="width:14%;text-align:right">âge min</th></tr></thead><tbody id="xptb"></tbody></table>
   <div class="hint" id="xp-refus" style="margin-top:8px"></div></div>

 <div class="card" style="margin-bottom:12px"><h3>JOURNAL PAPER CANONIQUE <span class="hint">PaperIntent → PaperOrder → PaperFill → position → ledger</span></h3>
   <table><thead><tr><th style="width:20%">événement</th><th style="width:16%">coin</th><th style="width:44%">identifiant</th><th style="width:20%;text-align:right">PnL</th></tr></thead><tbody id="ledger-tb"></tbody></table></div>

 <div class="card" style="margin-bottom:12px"><h3>TOP OPPORTUNITÉS <span class="hint" id="oppsum">— Copy-Vault uniquement · edge net après coûts —</span></h3>
   <table><thead><tr><th style="width:7%">#</th><th style="width:23%">coin</th><th style="width:28%">stratégie</th><th style="width:20%">edge net</th><th style="width:22%;text-align:right">power</th></tr></thead><tbody id="opptb"></tbody></table></div>

 <div class="g2">
   <div class="card"><h3>FLUX D'ACTIVITÉ <span class="hint" id="feedhint">live · dérivé du ledger</span></h3>
     <div class="feed" id="feed"></div></div>
   <div class="card"><h3>POSITIONS <span class="hint" id="poslbl"></span></h3>
     <table><thead><tr><th style="width:26%">coin</th><th style="width:26%">mode</th><th style="width:22%">marge</th><th style="width:26%;text-align:right">pnl</th></tr></thead><tbody id="postb"></tbody></table></div>
 </div>

 <div class="card" style="margin-bottom:12px;display:none"><h3>ARCHIVE CARRY · DISABLED_BY_SCOPE <span class="hint">historique conservé · exclu du PnL Copy-Vault</span></h3>
   <div class="g3" style="margin:0 0 8px">
     <div class="kv"><span>positions ouvertes</span><b id="carry-pos">…</b></div>
     <div class="kv"><span>PnL réalisé cumulé</span><b id="carry-real">…</b></div>
     <div class="kv" title="funding REGLE : sommets d'heure reellement franchis (Hyperliquid paie a l'heure)"><span>funding encaissé (réglé)</span><b id="carry-regle">…</b></div>
     <div class="kv" title="fraction d'heure en cours, PAS encore reglee — une estimation, jamais un encaissement"><span>funding estimé (en cours)</span><b id="carry-estime">…</b></div>
     <!-- v3 (20/07) : le latent de base est AFFICHE, etiquete reversible — jamais dans le net -->
     <div class="kv"><span>latent de base (réversible)</span><b id="carry-latent">…</b></div>
   </div>
   <table><thead><tr><th style="width:20%">coin</th><th style="width:20%">notional</th><th style="width:18%">levier</th><th style="width:22%">funding accru</th><th style="width:20%;text-align:right">âge</th></tr></thead><tbody id="carrytb"></tbody></table>
   <!-- 21/07 : OU VA LE CAPITAL. On finançait le plus les coins les MOINS rentables
        (correlation marge/rendement = -0,596). Cette ligne rend l'allocation lisible. -->
   <div class="hint" id="carry-alloc" style="margin-top:8px"></div>
   <div class="hint" id="carryviab" style="margin-top:8px"></div>
 </div>

 <div class="g3">
   <div class="card"><div class="scanline" id="scanpulse">▮ SCAN</div><h3>SCANNER</h3>
     <div class="kv"><span>leaders retenus</span><b id="sc-sel">…</b></div>
     <div class="kv"><span>leaders frais</span><b id="sc-fresh">…</b></div>
     <div class="kv"><span>par poll</span><b id="sc-poll">…</b></div>
     <div class="kv"><span>trades publics</span><b id="sc-trades">…</b></div>
     <div class="kv"><span>deltas d'entrée frais</span><b id="sc-deltas">…</b></div>
   </div>
   <!-- 🔴 20/07 (revue Chrome) : ce panneau montrait « funding +0.0000 » PENDANT que le carry
        accroissait $0.027 juste au-dessus — panneau COPY-only sous une étiquette globale (même
        famille que le bug des tuiles du 19/07). Étiquette corrigée + ligne carry ajoutée. -->
   <div class="card"><h3>COÛTS NETS <span class="hint">copy · session</span></h3>
     <div class="kv"><span>frais copy</span><b id="c-fees" style="color:var(--red)">…</b></div>
     <div class="bar"><i id="c-fees-b" style="background:var(--red);width:0"></i></div>
     <div class="kv" style="margin-top:8px"><span>funding copy</span><b id="c-fund">…</b></div>
     <div class="bar"><i id="c-fund-b" style="background:var(--cyan);width:0"></i></div>
     <div class="kv" style="margin-top:8px"><span>realized / unreal. copy</span><b id="ru">…</b></div>
     <div class="kv" style="margin-top:8px"><span>funding carry (accru)</span><b id="c-fund-carry" style="color:var(--cyan)">…</b></div>
   </div>
   <div class="card"><h3>REFUS · NO-TRADE <span class="hint">discipline</span></h3>
     <div id="refus" style="font-family:var(--mono);font-size:11px;line-height:1.9;color:var(--mut)">…</div>
   </div>
 </div>

 <div class="card" style="margin-bottom:12px"><h3>ÉTAT MOTEUR</h3>
   <div class="g3" style="margin:0">
     <div class="kv"><span>moteur</span><b id="engine">…</b></div>
     <!-- 20/07 : « funding · paires » se confondait avec le funding du CARRY (qui tourne).
          C'est le funding-ARB perp↔perp (loi X-04 : 0/120, ferme) — etiquete comme tel. -->
     <div class="kv"><span>funding-arb · paires</span><b id="m_funding">…</b></div>
     <div class="kv"><span>modes</span><b id="modes">…</b></div>
     <div class="kv"><span>réconciliation</span><b id="recon">…</b></div>
     <div class="kv"><span>marks marché</span><b id="fresh">…</b></div>
     <div class="kv"><span>equity départ</span><b id="startbal">…</b></div>
   </div>
 </div>

 <div class="rail" id="wiring"></div>
 <div class="foot" id="footnote">HYPERSMART OBSERVER · 0 ORDRE RÉEL · 0 CLÉ · 0 SIGNATURE · PAPER-ONLY</div>
</div>
<script>
function n(x,d){x=Number(x);return isNaN(x)?'—':x.toFixed(d==null?2:d)}
function col(v){return v>=0?'var(--green)':'var(--red)'}
function hhmm(ms){var d=new Date(ms);return ('0'+d.getHours()).slice(-2)+':'+('0'+d.getMinutes()).slice(-2)}
// 🔴 21/07 — L'AXE CACHAIT TROIS JOURS. Une serie de 73 h s'affichait « 17:12 -> 18:36 » :
// on lisait une chute de 84 minutes la ou il y avait 3 jours de churn. Au-dela de 24 h,
// la DATE devient obligatoire — une echelle de temps qui perd son unite est un mensonge.
function horoAxe(ms,spanMs){var d=new Date(ms);
  var t=('0'+d.getHours()).slice(-2)+':'+('0'+d.getMinutes()).slice(-2);
  return spanMs>=86400000 ? (('0'+d.getDate()).slice(-2)+'/'+('0'+(d.getMonth()+1)).slice(-2)+' '+t) : t;}
function hms(){var d=new Date();return ('0'+d.getHours()).slice(-2)+':'+('0'+d.getMinutes()).slice(-2)+':'+('0'+d.getSeconds()).slice(-2)}
var FEED=[],PREV=null,BOOTED=false;
function push(cls,tag,msg){FEED.push({t:hms(),cls:cls,tag:tag,msg:msg});if(FEED.length>60)FEED.shift();renderFeed();}
function renderFeed(){var f=document.getElementById('feed');f.innerHTML=FEED.slice().reverse().map(function(e){
  return '<div class="ev '+e.cls+'"><span class="t">'+e.t+'</span> <span class="tag">'+e.tag+'</span> '+e.msg+'</div>';}).join('')
  +'<div class="ev"><span class="t">'+hms()+'</span> <span class="cur">▮</span></div>';}
// 20/07 : le curseur du flux affichait l'heure du DERNIER evenement (fige 5 min a l'ecran
// sous l'etiquette « LIVE »). Redessine chaque seconde : l'horloge du curseur dit l'heure vraie.
setInterval(renderFeed,1000);
function smoothPath(pts){if(!pts.length)return '';
  var d='M'+pts[0][0].toFixed(1)+' '+pts[0][1].toFixed(1);
  for(var i=1;i<pts.length;i++)d+=' L'+pts[i][0].toFixed(1)+' '+pts[i][1].toFixed(1);
  return d;}
// ══ LE METAGRAPHE, REFAIT ENTIEREMENT (21/07, Flo : « il est completement eclate ») ══
// CE QUI CLOCHAIT, MESURE : l'historique servi contenait 600 points valant TOUS 1 000,00 $
// avec pnl = 0,0 — la pile copy est eteinte depuis le 11/07 — et le net carry etait greffe
// sur le DERNIER point seulement. A l'ecran : 599 points immobiles puis une FALAISE verticale.
// Trois defauts s'ajoutaient : (a) `rng=(hi-lo)||1` inventait une echelle Y quand l'amplitude
// etait nulle ; (b) le point vivant venait d'une AUTRE formule que la serie (realise SESSION
// vs realise TOTAL) — il ne pouvait donc que sauter ; (c) rien ne distinguait ce qui est
// MESURE de ce qui est affiche. La serie vient du LEDGER et du dernier point de statut
// calcule cote serveur avec les vrais marks. Le navigateur ne projette aucun PnL entre deux
// mesures : une absence de nouvelle mesure reste une ligne plate honnete.
function mgBornes(eqs){
  // pas de `||1` : une amplitude nulle est un CAS, pas un accident a masquer.
  var lo=Math.min.apply(null,eqs),hi=Math.max.apply(null,eqs);
  if(!isFinite(lo)||!isFinite(hi))return{lo:0,hi:1,rng:1,plat:true,vlo:0,vhi:0};
  if(hi-lo<1e-9){var d=Math.max(Math.abs(lo)*0.005,0.01);
    return{lo:lo-d,hi:hi+d,rng:2*d,plat:true,vlo:lo,vhi:hi};}
  var m=(hi-lo)*0.16;return{lo:lo-m,hi:hi+m,rng:(hi-lo)*1.32,plat:false,vlo:lo,vhi:hi};}
function mgDire(msg){
  // un graphe sans donnee le DIT. Il ne dessine pas une ligne pour avoir l'air occupe.
  var v=document.getElementById('mg-vide');if(v){v.style.display='flex';v.innerHTML=msg;}
  ['mg-line','mg-area'].forEach(function(id){var e=document.getElementById(id);if(e)e.setAttribute('d','');});
  ['mg-live','mg-ring'].forEach(function(id){var e=document.getElementById(id);if(e)e.setAttribute('r','0');});
  var g=document.getElementById('mg-evts');if(g)g.innerHTML='';}
function drawMeta(pts){
  var W=1000,H=210,PAD=14,v=document.getElementById('mg-vide');
  if(!pts||pts.length<2){mgDire(pts&&pts.length===1
      ? 'un seul point mesuré — une courbe en demande deux<br><span style="opacity:.6">le premier trade fermé fera apparaître la ligne</span>'
      : 'pas encore d\'historique d\'equity<br><span style="opacity:.6">la courbe naît du ledger, au premier trade fermé</span>');return;}
  if(v)v.style.display='none';
  var eqs=pts.map(function(p){return p.equity}),base=pts[0].equity;
  var B=mgBornes(eqs.concat([base]));
  var t0=pts[0].t,t1=pts[pts.length-1].t,ts=(t1-t0)||1;
  function X(t){return PAD+(W-2*PAD)*(t-t0)/ts}
  function Y(e){return PAD+(H-2*PAD)*(1-(e-B.lo)/B.rng)}
  var xy=pts.map(function(p){return [X(p.t),Y(p.equity)]}),last=pts[pts.length-1];
  var c=last.equity>=base?'#2ce69b':'#ff5c6a';
  // Tous les points sont autoritaires : historique ledger ou point status calcule serveur.
  // Aucune extrapolation client, meme en pointilles.
  var nr=pts.length;
  var solide=smoothPath(xy);
  var L=document.getElementById('mg-line');L.setAttribute('d',solide);L.setAttribute('stroke',c);
  var ev=document.getElementById('mg-evts');if(ev)ev.innerHTML='';
  document.getElementById('mg-area').setAttribute('d',solide+' L'+xy[nr-1][0].toFixed(1)+' '+(H-PAD)+' L'+xy[0][0].toFixed(1)+' '+(H-PAD)+' Z');
  var by=Y(base),bl=document.getElementById('mg-base');bl.setAttribute('y1',by);bl.setAttribute('y2',by);bl.setAttribute('stroke',c);
  // grille : 3 reperes horizontaux. Sans eux, on ne sait pas si la pente vaut 1 c ou 100 $.
  var g=document.getElementById('mg-grid'),gh='';
  for(var i=1;i<=3;i++){var gy=Y(B.lo+B.rng*i/4);
    gh+='<line x1="0" x2="1000" y1="'+gy.toFixed(1)+'" y2="'+gy.toFixed(1)+'" stroke="#31405a" stroke-width="0.6" stroke-dasharray="1 6"/>';}
  if(g)g.innerHTML=gh;
  var lx=xy[xy.length-1][0],ly=xy[xy.length-1][1];
  ['mg-live','mg-ring'].forEach(function(id){var e=document.getElementById(id);
    e.setAttribute('cx',lx);e.setAttribute('cy',ly);e.setAttribute('r',id==='mg-live'?'3.3':'3.2');
    e.setAttribute(id==='mg-live'?'fill':'stroke',c);});
  document.getElementById('mg-hi').textContent='↑ '+n(B.vhi,6);
  document.getElementById('mg-lo').textContent='↓ '+n(B.vlo,6);
  document.getElementById('mg-t0').textContent=horoAxe(t0,ts);
  document.getElementById('mg-t1').textContent=horoAxe(t1,ts)+' · '+nr+' mesures'+(B.plat?' · À PLAT':'');
  // l'amplitude en % : sans elle, une perte de 0,6 % etiree sur toute la hauteur du panneau
  // se lit comme un krach. L'echelle Y auto est utile, mais elle doit dire ce qu'elle zoome.
  var amp=base>0?((B.vhi-B.vlo)/base*100):0;
  var hl=document.getElementById('mg-hi');
  if(hl)hl.title='amplitude de la serie : '+n(B.vhi-B.vlo,4)+' $ soit '+n(amp,3)+' % du capital — '
    +'l\'echelle Y est ADAPTATIVE, elle remplit le panneau quelle que soit la taille du mouvement';
  var sp=(t1-t0)/3600000;
  document.getElementById('mg-span').textContent=(sp>=24?((sp/24).toFixed(1)+'j'):sp>=1?(sp.toFixed(1)+'h'):(Math.round((t1-t0)/60000)+'min'))+' ⤢';}
// La serie est EVENEMENTIELLE (un point par trade ferme), pas un tick regulier : la fenetre
// par defaut est donc TOUT. Zoomer sur 1 h d'une serie etalee sur 3 jours ne montrerait rien.
window._metaWin=0;
function ptsFenetre(){
  var pts=(window._metaPts||[]).slice(),w=window._metaWin||0;
  if(w>0&&pts.length){var cut=Date.now()-w,f=pts.filter(function(p){return p.t>=cut});
    if(f.length>=2)pts=f;}
  window._mgReels=pts.length;
  return pts;}
function drawMetaLive(){var p=ptsFenetre();drawMeta(p);}
function upsertStatusGraphPoint(d){
  var g=d&&d.latest_graph_point;if(!g)return;
  var t=Number(g.timestamp_ms),eq=Number(g.current_equity_usdt),pnl=Number(g.current_pnl_usdc);
  if(!isFinite(t)||!isFinite(eq)||eq<=0)return;
  var pts=(window._metaPts||[]).slice(),point={t:t,equity:eq,pnl:isFinite(pnl)?pnl:(eq-100),status:true};
  if(pts.length&&Number(pts[pts.length-1].t)===t)pts[pts.length-1]=point;else pts.push(point);
  pts.sort(function(a,b){return a.t-b.t;});
  if(pts.length>600)pts=pts.slice(pts.length-600);
  window._metaPts=pts;
}
function loadMeta(){fetch('/v2/equity_history?max=600').then(function(r){return r.json()}).then(function(d){
  var pts=(d.points||[]).map(function(p){return {t:Number(p.t),equity:Number(p.equity),pnl:Number(p.pnl)}})
    .filter(function(p){return isFinite(p.t)&&isFinite(p.equity)&&p.equity>0});
  window._metaPts=pts;window._metaMeta=d;upsertStatusGraphPoint(window._statusPayload);
  // la BASE du % reste l'equity de DEPART de la serie complete — jamais le debut de la
  // fenetre zoomee (sinon le % mentirait des qu'on zoome).
  var merged=window._metaPts||[];if(merged.length)window._base=merged[0].equity;
  var bl=document.getElementById('mg-baselbl');
  if(bl&&d.sources)bl.title='la courbe contient : '+d.sources.join(' + ')
    +(d.copy_motif?(' — '+d.copy_motif):'');
  if(!merged.length&&d.indisponible){mgDire('courbe indisponible<br><span style="opacity:.6">'+d.indisponible+'</span>');return;}
  drawMetaLive();}).catch(function(e){signalerPanne('equity',e);});}
document.addEventListener('DOMContentLoaded',function(){
  var s=document.getElementById('mg-span');
  if(s){s.style.cursor='pointer';s.title='cliquer : tout -> 24 h -> 1 h';
    s.onclick=function(){var w=window._metaWin;
      window._metaWin=(w===0)?86400000:(w===86400000?3600000:0);
      var bl=document.getElementById('mg-baselbl');
      if(bl)bl.textContent=(window._metaWin===0)?'╌ base = equity départ':'╌ base = début de fenêtre';
      drawMetaLive();};}});
function modeOf(p){var m=(p.position_mode||'').toUpperCase();
  return (m.indexOf('FUNDING')>=0||m.indexOf('ARBITRAGE')>=0||m.indexOf('TRIANGULAR')>=0||m.indexOf('DELTA')>=0||m.indexOf('EXTERNAL_GITHUB')>=0)?'GRINDER':'SNIPER';}
function led(id,st){var e=document.getElementById(id);e.className='led'+(st==='ok'?'':st==='warn'?' warn':' off');}
function tick(){
  fetch('/api/simulation/status').then(function(r){return r.json()}).then(function(d){
    window._statusPayload=d;upsertStatusGraphPoint(d);drawMetaLive();
    if(!BOOTED){BOOTED=true;document.getElementById('boot').textContent='SESSION ATTACHÉE · '+(d.read_only?'READ-ONLY':'?')+' · PAPER SIMULATION';push('ev-sys','SYS','session attachée · lecture seule · ledger canonique');}
    document.getElementById('ro').textContent=d.read_only?'read_only':'??';led('l-safe',d.read_only?'ok':'off');
    var pnl=Number(d.net_pnl_usdt||0),eq=Number(d.equity_usdt||0);
    var P=document.getElementById('pnl');P.textContent=(pnl>=0?'+':'')+n(pnl);P.className='pnl-big '+(pnl>=0?'pnl-pos':'pnl-neg');
    document.getElementById('eq').textContent=n(eq);
    var base=window._base||(eq-pnl)||1000;var chg=base>0?(pnl/base*100):0;
    var C=document.getElementById('chg');C.textContent=(chg>=0?'+':'')+n(chg,2)+'%';C.style.color=col(chg);
    // 🔴 19/07 — « 0 % » AVEC ZÉRO TRADE FERMÉ EST UN MENSONGE : ça se lit « on perd tout »,
    // alors que la vérité est « on n'a rien mesuré ». Un tableau de bord honnête dit « — ».
    window._copyCloses=(d.closed_trades||0);
    document.getElementById('wr').textContent=(d.closed_trades||0)>0?(n(d.winrate_pct,0)+'%'):'—';
    window._copyPos=(d.open_positions||0);window._copyReal=Number(d.realized_pnl_usdt||0);
    window._copyNet=Number(d.net_pnl_usdt||0);window._copyEq=Number(d.equity_usdt||0);if(window.syncTop)syncTop();
    window._copyExpo=Number(d.open_exposure_usdt||0);
    var rp=Number(d.realized_pnl_usdt||0),ps=(d.positions||[]);
    // 🔴 « PROFIT FACTOR ≥1 » avec ZÉRO trade fermé, c'est un chiffre RASSURANT SORTI DE RIEN.
    // `rp>=0` est vrai quand rp vaut 0 -> on affichait « ≥1 » (donc « rentable ») sans avoir
    // clôturé un seul trade. Un profit factor n'existe pas tant qu'il n'y a pas de trades.
    var pf=d.paper_ledger&&d.paper_ledger.profit_factor;
    var closTot=(d.closed_trades||0)+(window._carryCloses||0);
    // 🔴 19/07 (screenshot de Flo) : cette ligne affichait « ≥1 » avec 35 trades clos a −5,44$,
    // parce que `rp` (PnL de SESSION, 0 apres redemarrage) et `closTot` (ledger CUMULE, 35)
    // venaient de DEUX perimetres differents -> `rp>=0` etait vrai -> « rentable » sorti de rien.
    // Regle : si le PF mesure n'est pas disponible, on affiche un tiret. JAMAIS un chiffre
    // rassurant fabrique d'un signe. (Controle d'audit : c_ui_sans_chiffre_rassurant.)
    document.getElementById('pf').textContent=(pf!=null?n(pf,2):'—');
    if(window.syncTop)syncTop();
    // marks
    var eqo=d.equity||{},av=Number(eqo.market_marks_available||0),mi=Number(eqo.market_marks_missing||0),fr=document.getElementById('fresh');
    // 🔴 20/07 : « ✓ 0 » = coche VERTE sur zéro donnée — un chiffre rassurant sorti de rien
    // (même règle que le PF « ≥1 »). Zéro partout -> tiret neutre, jamais une coche.
    if(av===0&&mi===0){fr.textContent='— 0';fr.style.color='var(--mut2)';}
    else if(mi>0&&av===0){fr.textContent='⚠ '+mi+' manquants';fr.style.color='var(--red)';}else if(mi>0){fr.textContent=av+'/'+(av+mi);fr.style.color='var(--amber)';}else{fr.textContent='✓ '+av;fr.style.color='var(--green)';}
    document.getElementById('startbal').textContent=n(eqo.starting_balance_usdc||base);
    // modes
    var sniper=0,grinder=0;ps.forEach(function(p){if(modeOf(p)==='SNIPER')sniper++;else grinder++;});
    document.getElementById('modes').innerHTML='<span style="color:var(--amber)">'+sniper+' sniper</span> · <span style="color:var(--green)">'+grinder+' grinder</span>';
    var fus=d.fusion_runtime||{};
    document.getElementById('m_funding').textContent='DISABLED_BY_SCOPE';led('l-fund','warn');
    document.getElementById('engine').innerHTML=d.engine_running?'<span style="color:var(--green)">● actif</span>':'<span style="color:var(--red)">○ arrêté</span>';
    led('l-eng',d.engine_running?'ok':'off');
    var pl=d.paper_ledger||{},rec=pl.reconciliation||{},gap=Math.abs(Number(rec.expected_equity_usdc||0)-Number(rec.actual_equity_usdc||0));
    document.getElementById('recon').innerHTML='<span style="color:'+(gap<0.01?'var(--green)':'var(--red)')+'">écart '+n(gap,6)+'</span>';
    document.getElementById('ru').innerHTML='<span style="color:'+col(rp)+'">'+n(rp)+'</span> / <span style="color:'+col(Number(d.unrealized_pnl_usdt||0))+'">'+n(d.unrealized_pnl_usdt)+'</span>';
    // scanner
    var sc=d.scanner||{};
    document.getElementById('sc-sel').textContent=(sc.leaders_selected!=null?sc.leaders_selected:'—');
    document.getElementById('sc-fresh').textContent=(sc.fresh_leaders_selected!=null?sc.fresh_leaders_selected:'—');
    document.getElementById('sc-poll').textContent=(sc.leaders_per_poll!=null?sc.leaders_per_poll:'—');
    document.getElementById('sc-trades').textContent=(sc.fresh_public_trade_events!=null?sc.fresh_public_trade_events:(sc.public_trade_events!=null?sc.public_trade_events:'—'));
    document.getElementById('sc-deltas').textContent=(sc.fresh_entry_deltas!=null?sc.fresh_entry_deltas:'—');
    document.getElementById('l-ws').className='led'+(sc.engine_running||d.engine_running?'':' off');
    // TOP OPPORTUNITÉS — le tableau principal ne montre que la famille économique canonique.
    var ob=(fus.opportunity_board)||{},allEntries=(ob.entries)||[],otb=document.getElementById('opptb');
    var obe=allEntries.filter(function(e){var family=String(e.strategy||'').trim().toUpperCase();
      return family==='COPY'||family==='COPY_VAULT';});otb.innerHTML='';
    var SC={COPY:'var(--amber)',COPY_VAULT:'var(--amber)'};
    obe.slice(0,8).forEach(function(e,i){var tr=document.createElement('tr');
      tr.innerHTML='<td style="color:var(--mut2)">'+(i+1)+'</td><td>'+e.coin+' <span style="color:var(--mut2)">'+(e.side||'')+'</span></td><td><span style="color:'+(SC[String(e.strategy||'').toUpperCase()]||'var(--amber)')+'">Copy-Vault</span></td><td class="num">'+n(e.net_edge_bps,1)+' bps</td><td style="text-align:right;color:var(--green)">'+n(e.power_score,1)+'</td>';otb.appendChild(tr);});
    if(!obe.length)otb.innerHTML='<tr><td colspan="5" style="color:var(--mut2);border:0;padding-top:10px">— aucune opportunité Copy-Vault admissible pour ce tick —</td></tr>';
    var bestEdge=obe.reduce(function(best,e){var x=Number(e.net_edge_bps);return isFinite(x)?Math.max(best,x):best;},-Infinity);
    document.getElementById('oppsum').textContent=obe.length
      ?('Copy-Vault · '+obe.length+' opportunité(s) · meilleur edge '+n(bestEdge,1)+' bps')
      :'Copy-Vault uniquement · aucune opportunité mesurée';
    // coûts (somme positions + closed si dispo)
    var fees=0,fund=0;ps.forEach(function(p){fees+=Number(p.fee_cost_usdc||0);fund+=Number(p.funding_cost_usdc||0);});
    if(pl.total_fees_usdc!=null)fees=Number(pl.total_fees_usdc);if(pl.total_funding_usdc!=null)fund=Number(pl.total_funding_usdc);
    document.getElementById('c-fees').textContent='-'+n(Math.abs(fees),4);
    document.getElementById('c-fund').textContent=(fund>=0?'+':'')+n(fund,4);document.getElementById('c-fund').style.color=col(fund);
    var mx=Math.max(Math.abs(fees),Math.abs(fund),0.0001);
    document.getElementById('c-fees-b').style.width=(Math.abs(fees)/mx*100)+'%';
    document.getElementById('c-fund-b').style.width=(Math.abs(fund)/mx*100)+'%';
    // refus / no-trade
    var nt=d.no_trade_reasons||pl.no_trade_reasons||(fus.no_trade_reasons)||null,R=document.getElementById('refus');
    if(nt&&typeof nt==='object'&&Object.keys(nt).length){R.innerHTML=Object.keys(nt).slice(0,6).map(function(k){
      return '<div><span style="color:var(--amber)">✕</span> '+k.toLowerCase()+' <span style="color:var(--mut2)">×'+nt[k]+'</span></div>';}).join('');}
    else{R.innerHTML='<span style="color:var(--mut2)">— aucun refus enregistré ce tick —</span>';}
    // positions table — 🔴 UNIFIEE (20/07, constat de Flo : « 3 positions ouvertes mais je ne
    // les vois pas dans l'ecran des positions »). Ce panneau ne montrait QUE les positions
    // copy ; les carry vivaient ailleurs. Une page, une verite : TOUTES les positions paper
    // ici, etiquetees par strategie. Les lignes carry viennent de loadCarry (window._carryRows).
    var tb=document.getElementById('postb');tb.innerHTML='';
    var cRows=window._carryRows||[];
    document.getElementById('poslbl').textContent=(ps.length+cRows.length)+' ouvertes';
    ps.slice(0,16).forEach(function(p){var g=modeOf(p),pp=Number(p.unrealized_pnl_usdc||p.pnl_usdc||0),notl=Number(p.notional_usdt||p.copied_notional_usdt||0),tr=document.createElement('tr');
      tr.innerHTML='<td>'+(p.coin||'?')+'</td><td><span class="tag2 '+(g==='SNIPER'?'tg-s':'tg-g')+'">'+g+'</span></td><td>'+n(notl/10)+'</td><td style="text-align:right;color:'+col(pp)+'">'+(pp>=0?'+':'')+n(pp)+'</td>';tb.appendChild(tr);});
    cRows.slice(0,16).forEach(function(p){var tr=document.createElement('tr');
      tr.innerHTML='<td>'+p.coin+'</td><td><span class="tag2 tg-g">CARRY</span></td><td>'+n(p.marge)+'</td><td data-carrylive="'+p.coin+'" style="text-align:right;color:'+col(p.accru)+'" title="funding accru — coule en continu (taux mesure)">+'+n(p.accru,6)+'</td>';tb.appendChild(tr);});
    if(!ps.length&&!cRows.length)tb.innerHTML='<tr><td colspan="4" style="color:var(--mut2);border:0;padding-top:10px">— aucune position ouverte —</td></tr>';
    var ltb=document.getElementById('ledger-tb');if(ltb){ltb.innerHTML='';
      (d.ledger_recent_events||[]).slice().reverse().slice(0,12).forEach(function(e){var tr=document.createElement('tr');
        [e.event_type||e.type||e.action||'?',e.coin||'?',e.position_id||e.fill_id||e.order_id||'?',e.realized_pnl_usdc!=null?e.realized_pnl_usdc:(e.pnl_usdc!=null?e.pnl_usdc:'—')].forEach(function(v,i){var td=document.createElement('td');td.textContent=String(v);if(i===3)td.style.textAlign='right';tr.appendChild(td);});ltb.appendChild(tr);});
      if(!ltb.children.length)ltb.innerHTML='<tr><td colspan="4" style="color:var(--mut2);border:0;padding-top:10px">— aucun événement ledger —</td></tr>';}
    if(window.majAccruLive)majAccruLive();   // anti-saut : jamais une valeur brute a l'ecran
    // wiring
    var pe=(fus.paper_engine)||{},summ=fus.external_profile_execution_summary||{};
    function nd(ok,l,v){return '<span class="n"><span class="d" style="background:'+(ok?'var(--green)':'var(--red)')+';box-shadow:0 0 7px '+(ok?'var(--green)':'var(--red)')+'"></span>'+l+' <span style="color:var(--mut2)">'+v+'</span></span>';}
    document.getElementById('wiring').innerHTML='<span style="color:var(--mut2);letter-spacing:1px">WIRING</span>'+nd(d.engine_running,'ws',(sc.engine_running?'live':'off'))+nd((fus.status||'').indexOf('OK')>=0,'fusion',(summ.profiles_executed!=null?summ.profiles_executed:'—'))+nd(true,'paper_engine',(pe.accepted_count!=null?pe.accepted_count:'—'))+nd(gap<0.01,'ledger copy',(pl.open_positions_count!=null?pl.open_positions_count+'pos':'—'));
    // dérive les événements du flux depuis les deltas réels
    deriveEvents(d,ps,sniper+grinder);
    document.getElementById('clk').textContent=hms();
  }).catch(function(){document.getElementById('engine').innerHTML='<span style="color:var(--red)">✕ injoignable</span>';led('l-eng','off');});
}
function deriveEvents(d,ps,npos){
  var cur={op:Number(d.open_positions||0),ct:Number(d.closed_trades||0),pnl:Number(d.net_pnl_usdt||0),
    sel:(d.scanner||{}).leaders_selected,coins:ps.map(function(p){return p.coin}).join(',')};
  if(PREV){
    if(cur.op>PREV.op){var nw=ps.filter(function(p){return PREV.coins.indexOf(p.coin)<0});nw.slice(0,3).forEach(function(p){
      push('ev-open','OPEN',(p.coin||'?')+' '+modeOf(p)+' · marge '+n(Number(p.notional_usdt||p.copied_notional_usdt||0)/10));});}
    if(cur.ct>PREV.ct){push('ev-close','CLOSE',(cur.ct-PREV.ct)+' trade(s) clos · PnL net '+(cur.pnl>=0?'+':'')+n(cur.pnl));}
    if((cur.pnl>=0)!==(PREV.pnl>=0)){push('ev-warn','PNL',(cur.pnl>=0?'repasse POSITIF ':'bascule NÉGATIF ')+n(cur.pnl));}
    if(cur.sel!=null&&cur.sel!==PREV.sel){push('ev-scan','SCAN',cur.sel+' leaders retenus · '+npos+' pos copy actives');}
  }
  PREV=cur;
}
renderFeed();tick();setInterval(tick,700);loadMeta();setInterval(loadMeta,2500);
setInterval(function(){var s=document.getElementById('scanpulse');s.style.opacity=s.style.opacity==='0.3'?'1':'0.3';},900);

// ── Matrix rain (subtil, atmosphérique) ──
(function(){var c=document.getElementById('matrix');if(!c)return;var x=c.getContext('2d');
function R(){c.width=window.innerWidth;c.height=window.innerHeight;}R();window.addEventListener('resize',R);
var G='01≡⌐¬△▽◇+×·HYPRSMT${}[]<>/#'.split(''),fs=15,cols=Math.ceil(c.width/fs),y=[];
for(var i=0;i<cols;i++)y[i]=Math.floor(Math.random()*-50);
setInterval(function(){x.fillStyle='rgba(13,22,27,.11)';x.fillRect(0,0,c.width,c.height);x.font=fs+'px JetBrains Mono, monospace';
for(var i=0;i<cols;i++){var g=G[Math.floor(Math.random()*G.length)],yy=y[i]*fs;
x.fillStyle=Math.random()>.945?'rgba(150,255,210,.9)':'rgba(44,230,155,.5)';x.fillText(g,i*fs,yy);
if(yy>c.height&&Math.random()>.975)y[i]=0;y[i]++;}},68);})();
// ── Flash-on-change sur les valeurs clés (effet live) ──
function _flash(el){if(!el)return;el.classList.remove('flash');void el.offsetWidth;el.classList.add('flash');}
try{document.querySelectorAll('#pnl,#eq,.st .v').forEach(function(el){
  new MutationObserver(function(){_flash(el);}).observe(el,{childList:true,characterData:true,subtree:true});});}catch(e){}

// ── Projecteur qui suit la souris ──
(function(){var sp=document.getElementById('spot');if(!sp)return;window.addEventListener('mousemove',function(e){sp.style.setProperty('--mx',e.clientX+'px');sp.style.setProperty('--my',e.clientY+'px');},{passive:true});})();
// ── Machine à écrire au démarrage ──
(function(){var el=document.getElementById('boot');if(!el)return;var full=el.textContent||'';el.textContent='';var i=0;var t=setInterval(function(){el.textContent=full.slice(0,i++);if(i>full.length)clearInterval(t);},26);})();
// ── Ticker défilant alimenté par les KPIs + opportunités ──
function buildTicker(){var t=document.getElementById('tick');if(!t)return;
 function g(id){var e=document.getElementById(id);return e?e.textContent.trim():'';}
 var seg='<b>HYPERSMART</b><span class="s">//</span>PnL '+g('pnl')+'<span class="s">·</span>equity '+g('eq')+'<span class="s">·</span>WR '+g('wr')+'<span class="s">·</span>pos '+g('pos')+'<span class="s">·</span>marge '+g('expo')+'<span class="s">·</span>';
 var rows=document.querySelectorAll('#opptb tr');if(rows.length){seg+='TOP<span class="s">»</span>';rows.forEach(function(r){var td=r.querySelectorAll('td');if(td.length>=5){seg+='<b>'+(td[1].textContent||'').trim().split(' ')[0]+'</b> '+(td[3].textContent||'').trim()+'<span class="s">·</span>';}});}
 seg+='READ-ONLY PAPER<span class="s">·</span>0 ORDRE REEL<span class="s">·</span>';
 t.innerHTML=seg+seg;}
setInterval(buildTicker,3000);setTimeout(buildTicker,400);
// ── 🔴 PANNES VISIBLES (19/07). Chaque fetch finissait par un catch VIDE : une erreur serveur
// etait AVALEE, le panneau restait fige sur « … » pour toujours, et de l'exterieur ca ressemblait
// a « l'UI bugue ». Un dashboard qui ne sait pas dire qu'il est casse est pire qu'un dashboard
// casse. Desormais toute panne s'affiche, avec l'heure et le motif.
var _pannes={};
function signalerPanne(nom,e){
  _pannes[nom]={t:new Date().toLocaleTimeString(),msg:(e&&e.message)?e.message:String(e)};
  rendrePannes();
}
function signalerOK(nom){ if(_pannes[nom]){delete _pannes[nom];rendrePannes();} }
function rendrePannes(){
  var z=document.getElementById('pannes'); if(!z)return;
  var k=Object.keys(_pannes);
  if(!k.length){z.style.display='none';z.textContent='';return;}
  z.style.display='block';
  z.textContent='⚠️ panneau(x) en panne : '+k.map(function(n){
    return n+' ('+_pannes[n].t+' — '+_pannes[n].msg+')';}).join('  ·  ');
}

// ── UNE SEULE VERITE en haut : POSITIONS = copy + carry (avec le detail), sans melanger l'equity.
// Les deux loaders (statut copy / carry) stockent leur compte et appellent syncTop -> pas de clignotement.
function syncTop(){
  var d=window._statusPayload;if(!d)return;
  var pos=Number(d.open_positions||0),closed=Number(d.closed_trades||0);
  var net=Number(d.net_pnl_usdt||0),eq=Number(d.equity_usdt||0),expo=Number(d.open_exposure_usdt||0);
  var el=document.getElementById('pos');if(el){el.textContent=pos;el.title='MAIN_PAPER canonique';}
  var T=document.getElementById('trd');if(T){T.textContent=closed;T.title='clôtures du ledger MAIN_PAPER';}
  var X=document.getElementById('expo');if(X){X.textContent=n(expo);X.title='exposition MAIN_PAPER canonique';}
  var bd=document.getElementById('pos-bd');if(bd)bd.textContent='MAIN';
  var P=document.getElementById('pnl');if(P){P.textContent=(net>=0?'+':'')+n(net,6);P.className='pnl-big '+(net>=0?'pnl-pos':'pnl-neg');P.title='source unique : /api/simulation/status';}
  var E=document.getElementById('eq');if(E)E.textContent=n(eq,6);
  var base=eq-net;if(!isFinite(base)||base<=0)base=1000;
  var chg=net/base*100,C=document.getElementById('chg');if(C){C.textContent=(chg>=0?'+':'')+n(chg,2)+'%';C.style.color=col(chg);}
  var st=document.getElementById('strattb');if(st){var ex=(d.lanes||{}).EXPERIMENTAL||{};
    st.innerHTML='<tr><td>MAIN_PAPER canonique</td><td>'+pos+'</td><td style="color:'+col(net)+'">'+(net>=0?'+':'')+n(net,2)+'$</td><td style="text-align:right;color:var(--mut)">status + ledger</td></tr>'
      +'<tr><td>EXPERIMENTAL_PAPER isolé</td><td>'+(Number(ex.positions||0))+'</td><td style="color:var(--mut)">séparé</td><td style="text-align:right;color:var(--mut)">'+(ex.available?'worker supervisé':'désactivé / indisponible')+'</td></tr>';
  }
}
// ── Panneau CARRY (poll independant du ledger carry dedie) ──
function loadCarry(){fetch('/v2/carry').then(function(r){return r.json()}).then(function(d){
  var tb=document.getElementById('carrytb');if(!tb)return;
  if(d.status==='DISABLED_BY_SCOPE'){window._legacyCarryDisabled=true;window._carryPos=null;window._carryReal=null;window._carryRealSess=null;window._carryNet=null;window._carryRateUsdH=0;window._carryRows=[];
    tb.innerHTML='<tr><td colspan="5" style="color:var(--mut)">Carry désactivé par le scope ; données historiques conservées hors PnL Copy-Vault.</td></tr>';
    signalerOK('carry');return;}
  document.getElementById('carry-pos').textContent=(d.positions_ouvertes||0);
  // ── PnL PAR SESSION (demande de Flo, 20/07) : le GRAND chiffre repart a ZERO a chaque
  // redemarrage (realized_net_pnl_usdc_session, calcule du ledger etiquete par session_id).
  // L'HISTORIQUE complet n'est jamais supprime : il reste dans realized_net_pnl_usdc, dans
  // le ledger ligne par ligne, et dans le rapport quotidien. Repli honnete : si le champ
  // session n'existe pas encore (vieux moteur), on affiche le total comme avant.
  var realSess=(d.realized_net_pnl_usdc_session!=null)?Number(d.realized_net_pnl_usdc_session):Number(d.realized_net_pnl_usdc||0);
  var realTout=Number(d.realized_net_pnl_usdc||0);
  // 🔴 23/07 — CARRY DELTA-NEUTRE RETIRÉ (décision Flo). Le GRAND chiffre affiche le LIVRE LIVE = réalisé
  // HORS carry (l'arbitrage du même ledger reste) ; le carry retiré reste au ledger (audit) et s'affiche
  // « archivé », à part. Repli : si le champ live manque (vieux moteur), on retombe sur l'ancien total.
  var realLive=(d.realized_net_pnl_usdc_live!=null)?Number(d.realized_net_pnl_usdc_live):realTout;
  window._carryPos=(d.positions_ouvertes||0);window._carryReal=realLive;window._carryRealSess=realSess;
  window._carryRealFull=realTout;                 // COMPLET (audit) — carry retiré inclus, pour l'affichage « archivé »
  window._carryRetireArchive=realTout-realLive;   // = total des stratégies RETIRÉES (complet − live), HORS du live
  window._carryArchive=(d.realise_par_strategie&&d.realise_par_strategie.carry)||0;    // carry SEUL (archive)
  window._arbArchive=(d.realise_par_strategie&&d.realise_par_strategie.arbitrage)||0;  // arbitrage SEUL (archive)
  // v3 (20/07) : NET = realise + funding COURU (encaisse, stable). Le latent de base est
  // SEPARE — calcule ici pour l'affichage dedie, jamais additionne au net.
  window._carryLatent=(d.positions||[]).reduce(function(s,p){return s+(Number(p.base_mtm_usd)||0);},0);
  // ══ 🔴 21/07 — LE GRAND CHIFFRE ÉTAIT UNE CHIMÈRE, ET IL ÉTAIT VERT ══
  // Il valait `realise SESSION + funding TOUTE LA VIE`. Mesure de ce jour : session = 0,00
  // (0 close depuis le redemarrage) + funding all-time = +0,36 -> l'ecran affichait **+0,36 en
  // VERT** pendant que le ledger disait **-5,64** et que la courbe descendait EN ROUGE juste
  // en dessous. Deux nombres pour un seul PnL, cote a cote, qui se contredisent.
  // Le pire : ce n'etait meme pas « le PnL de la session ». Numerateur (session) et
  // denominateur (all-time) venaient de deux fenetres differentes -> le nombre ne mesurait RIEN.
  // Le PnL par session reste affiche (demande de Flo, 20/07) mais A COTE et ETIQUETE ; le GRAND
  // chiffre dit desormais la meme verite que la courbe, comme CLAUDE.md l'exige
  // (« dashboard, audit, logs, exports convergent sur le meme ledger »).
  var fundingRegle=Number((d.net_funding_settled!=null)?d.net_funding_settled:d.funding_accru_usdt||0);
  window._carryNet=realLive+fundingRegle;          // LIVRE LIVE (hors carry retiré) == dernier point de la courbe
  window._carryNetSess=realSess+fundingRegle;      // fenetre session, montree A COTE
  window._carryEstime=Number(d.funding_accrual_estimate||0);
  // 🔴 20/07 : « TRADES CLOS 6 » melangeait TROIS perimetres sur la rangee SESSION (copy =
  // session moteur, carry = fenetre 24 h du churn). closes_session (ledger etiquete) aligne
  // la tuile sur la session, comme le grand PnL ; repli honnete : compteur 24 h si vieux moteur.
  window._carryCloses=(d.closes_session!=null)?Number(d.closes_session):Number((d.churn&&d.churn.closes)||0);
  window._carryMarge=(d.positions||[]).reduce(function(s,p){return s+Number(p.marge_usdt||0);},0);
  if(window.syncTop)syncTop();
  var real=realSess,er=document.getElementById('carry-real');
  er.textContent=n(real);er.style.color=col(real);
  er.title='Session courante (repart a zero au redemarrage). Historique complet : '
    +n(Number(d.realized_net_pnl_usdc||0))+'$ — jamais supprime (ledger + rapport quotidien).';
  // 6 decimales ICI AUSSI (20/07 : le poll ecrivait 4, le ticker 6 -> l'accru CLIGNOTAIT
  // $0.0287 <-> $0.028677 a chaque resnap. Un seul format, partout.)
  // P0 : on n'affiche plus « accru » comme s'il etait encaisse — deux cases, deux verites.
  var er_=document.getElementById('carry-regle');
  window._carryRegle=Number((d.net_funding_settled!=null)?d.net_funding_settled:d.funding_accru_usdt||0);
  if(er_){er_.textContent='$'+n(window._carryRegle,6);
          er_.title='sommets d\'heure reellement franchis — le seul funding qui compte comme encaisse';}
  var ee_=document.getElementById('carry-estime');
  if(ee_){ee_.textContent=(d.funding_accrual_estimate!=null)?('$'+n(d.funding_accrual_estimate,6)):'—';
          ee_.style.color='var(--mut)';}
  var cfc=document.getElementById('c-fund-carry');if(cfc)cfc.textContent='$'+n(d.funding_accru_usdt,6);
  var ps=d.positions||[];
  // MARGE CIBLE (21/07) : la marge que l'ALLOCATION PAR RENDEMENT NET accorde a ce coin.
  // On mesurait une correlation -0,596 entre marge engagee et rendement net : le capital
  // allait aux MOINS rentables (BTC 25$, STABLE 126$). Une position sous-financee est
  // marquee en jaune avec le montant qui manque -- le RENFORT le comblera (une fois par
  // jour, sans jamais fermer, donc sans payer de sortie). Cible absente -> rien d'affiche.
  tb.innerHTML=ps.map(function(p){
    var cible=(p.marge_cible_usdt!=null)?Number(p.marge_cible_usdt):null,m=Number(p.marge_usdt||0),
        sous=(cible!=null&&m>0&&cible>m*1.4),
        badge=sous?(' <span title="marge cible de l\'allocation par rendement net — le renfort comblera l\'ecart, sans fermer" style="color:var(--warn,#e0b341);font-size:11px">→$'+n(cible,0)+'</span>'):'',
        rf=(Number(p.renforts||0)>0)?(' <span title="renforts appliques" style="color:var(--cyan);font-size:11px">+'+p.renforts+'</span>'):'';
    return '<tr><td><b>'+p.coin+'</b>'+rf+'</td><td>$'+n(p.notional_usdt,0)+badge+'</td><td>'+n(p.levier,1)+'x</td><td data-carrylive="'+p.coin+'" style="color:var(--cyan)">$'+n(p.funding_accrued_usdt,6)+'</td><td style="text-align:right">'+n(p.age_h,1)+'h</td></tr>';}).join('')||'<tr><td colspan="5" style="color:var(--mut2)">— aucune position carry ouverte —</td></tr>';
  // ALLOCATION, en une ligne lisible : ou va le capital et ce que ca rapporte de plus.
  var ea=document.getElementById('carry-alloc');
  if(ea){var al=d.allocation||{};
    ea.textContent=(al.gain_vs_part_egale_pct!=null)
      ?('capital ∝ rendement net : '+al.coins_finances+' coin(s), '+n(al.capital_alloue_usd,0)
        +'$ places, '+n(al.rendement_pondere_bps_j,3)+' bps/j (+'+n(al.gain_vs_part_egale_pct,1)
        +'% vs part egale) · meilleur : '+al.meilleur)
      :'allocation par rendement net : pas encore publiee (redemarrage requis)';}
  // UNIFICATION + FRAICHEUR (20/07) : les positions carry partent AUSSI dans le panneau
  // POSITIONS unifie, et leur taux d'accrual (usd/h) alimente le ticker 1 s qui fait vivre
  // le PnL entre les releves moteur -- interpolation honnete, resnappee au reel a chaque poll.
  // ── ANCRE SUR CHANGEMENT (20/07, « les chiffres stagnent ») : le poll 2 s resnappait
  // base+horloge MEME quand le moteur n'avait pas rafraichi l'accrual -> l'interpolation
  // repartait de zero toutes les 2 s (~5e-7 $, invisible en 6 decimales) : cellules FIGEES
  // entre deux passes moteur. Regle : on ne resnappe que quand la MESURE change ; entre
  // deux changements, le taux mesure coule depuis la derniere vraie mesure. Toujours une
  // interpolation du reel, resnappee a chaque rafraichissement REEL du moteur.
  var prevRows={};(window._carryRows||[]).forEach(function(r){prevRows[r.coin]=r;});
  window._carryRows=ps.map(function(p){var a=Number(p.funding_accrued_usdt||0),q=prevRows[p.coin];
    return {coin:p.coin,marge:Number(p.marge_usdt||0),accru:a,rate:Number(p.taux_accrual_usd_h||0),
            // MtM de BASE (20/07 soir) : la composante qui respire dans les DEUX sens.
            mtm:(p.base_mtm_usd!=null)?Number(p.base_mtm_usd):null,
            t0:(q&&q.accru===a&&q.t0)?q.t0:Date.now()};});
  window._carryRateUsdH=ps.reduce(function(s,p){return s+Number(p.taux_accrual_usd_h||0);},0);
  var apiAccru=Number(d.funding_accru_usdt||0);
  if(window._carryAccruBase!==apiAccru||!window._carryPollTs){
    window._carryAccruBase=apiAccru;window._carryPollTs=Date.now();}
  var v=d.viables||[];
  // ── #24-27 : LE CHURN DOIT ÊTRE VISIBLE. Le 19/07, le bot a fait 32 ouvertures et 31
  // fermetures du MÊME coin en 22,3 h ; le dashboard n'affichait qu'un PnL « qui ne bouge pas ».
  // Il a fallu lire le journal à la main pour le voir. Ces trois lignes rendent le symptôme
  // LISIBLE : combien d'A/R, pour quel motif, et ce que la position rapporte par jour.
  var ch=d.churn||{}, motifs=ch.motifs||{}, mk2=Object.keys(motifs);
  var alerte = ch.churn_detecte ? ' ⚠️ CHURN' : '';
  var ligneChurn = (ch.opens!==undefined)
    ? ('cycles 24 h : '+(ch.opens||0)+' ouvertures / '+(ch.closes||0)+' fermetures'+alerte
       +(mk2.length ? '  ·  dernier motif : '+mk2.map(function(k){return k+'×'+motifs[k];}).join(', ') : ''))
    : '';
  var revenu = (d.revenu_jour_usd!==undefined && d.revenu_jour_usd!==null)
    ? ('revenu attendu : $'+n(d.revenu_jour_usd,4)+'/jour  ·  amorti dans '+n(d.heures_amorti,0)+' h') : '';
  document.getElementById('carryviab').innerHTML=
    (v.length?('viables mesurés : '+v.map(function(x){return x.coin+' ('+n(x.funding_bps_h,3)+'b/h)';}).join('  ·  ')):'aucun coin viable ce tick')
    +(ligneChurn?('<br><span style="color:'+(ch.churn_detecte?'var(--red,#f88)':'var(--mut)')+'">'+ligneChurn+'</span>'):'')
    +(revenu?('<br><span style="color:var(--mut)">'+revenu+'</span>'):'');
  if(window.majAccruLive)majAccruLive();     // anti-saut : le poll vient de reecrire du brut
  signalerOK('carry');
}).catch(function(e){signalerPanne('carry',e);});}
setInterval(loadCarry,2000);setTimeout(loadCarry,600);
// ── Panneau ARBITRAGE (21/07) : poll 10 s (les venues bougent aux 5 min) ──
function loadArb(){fetch('/v2/arbitrage').then(function(r){return r.json()}).then(function(d){
  window._arbPos=(d.positions_ouvertes==null?null:Number(d.positions_ouvertes));
  window._arbReal=(d.realise_session_usd==null?null:Number(d.realise_session_usd));
  window._arbEtat=(d.status==='DISABLED_BY_SCOPE'?(d.etat||d.status):(d.actif?(d.etat||'—'):'inactif')); 
  if(window.syncTop)syncTop();
  signalerOK('arbitrage');
}).catch(function(e){signalerPanne('arbitrage',e);});}
setInterval(loadArb,10000);setTimeout(loadArb,900);
// ── VOIE EXPERIMENTAL_PAPER (23/07) : vraies positions SIMULEES, ISOLEES du livre live. ──
function loadExperimental(){fetch('/v2/experimental').then(function(r){if(!r.ok)throw new Error('HTTP '+r.status);return r.json()}).then(function(d){
  var tb=document.getElementById('xptb'); if(!tb)return;
  var pos=Array.isArray(d.positions)?d.positions:[];
  var sm=document.getElementById('xp-sum');
  if(sm){var realized=d.realise_total_usd;
    sm.textContent=(d.actif?'cycle récent':'cycle non récent')+' · '+pos.length+' position(s) Copy-Vault · réalisé paper '+(realized!=null&&Number.isFinite(Number(realized))?((Number(realized)>=0?'+':'')+n(Number(realized),2)+'$'):'non mesuré')+' · preuve économique : non';}
  tb.textContent='';
  if(!pos.length){var empty=document.createElement('tr'),cell=document.createElement('td');cell.colSpan=6;cell.textContent=d.status==='UNMEASURABLE'?'— statut paper illisible ou provenance manquante —':'— aucune position Copy-Vault paper ouverte —';empty.appendChild(cell);tb.appendChild(empty);}
  else{pos.forEach(function(p){var tr=document.createElement('tr');
    var notional=p.notional_usd==null?'—':(Number.isFinite(Number(p.notional_usd))?n(Number(p.notional_usd),2)+'$':'—');
    var entry=p.prix_entree==null?'—':(Number.isFinite(Number(p.prix_entree))?n(Number(p.prix_entree),6):'—');
    var mtm=p.mtm_usd==null?'non mesuré':(Number.isFinite(Number(p.mtm_usd))?((Number(p.mtm_usd)>=0?'+':'')+n(Number(p.mtm_usd),4)+'$ · non réalisé'):'non mesuré');
    var age=p.age_min==null?'—':(Number.isFinite(Number(p.age_min))?n(Number(p.age_min),1):'—');
    [p.coin||'—',Number(p.sens)===1?'long':Number(p.sens)===-1?'short':'—',notional,entry,mtm,age].forEach(function(value,index){var td=document.createElement('td');td.textContent=String(value);if(index===5)td.style.textAlign='right';tr.appendChild(td);});
    tb.appendChild(tr);});}
  var rf=document.getElementById('xp-refus');
  if(rf){var rm=d.refus_par_motif||{};var rp=[];for(var m in rm){rp.push(m+'×'+rm[m]);}
    rf.textContent=rp.length?('refus dernier tick : '+rp.join(' · ')):'scope Copy-Vault uniquement; autres familles désactivées';}
  signalerOK('experimental');
}).catch(function(e){signalerPanne('experimental',e);});}
setInterval(loadExperimental,5000);setTimeout(loadExperimental,800);
// ── FRAICHEUR MAXIMALE (20/07, demande de Flo : « le PnL ne bouge pas en temps reel »).
// Le funding s'accumule CONTINUMENT dans la realite ; le moteur ne le releve que par passes.
// Ce ticker 1 s fait couler le temps entre deux releves : accru_affiche = dernier releve REEL
// + taux_reel x secondes_ecoulees. Rien d'invente — c'est une interpolation du taux MESURE,
// resnappee au chiffre du moteur a chaque poll (2 s). Le PnL vit, et il dit vrai.
// 20/07 soir (« le pnl saute enormement ») : le poll 2 s reecrivait le tableau avec les
// valeurs BRUTES du moteur, puis le ticker 1 s remettait la valeur vivante -> bascule
// visible bas/haut chaque seconde. Le corps du ticker devient une fonction, appelee AUSSI
// juste apres chaque reconstruction du tableau : plus jamais une valeur brute a l'ecran.
function majAccruLive(){
  if(window._legacyCarryDisabled){window._carryNet=null;window._carryNetSess=null;return;}
  var rate=Number(window._carryRateUsdH||0),t0=window._carryPollTs;
  if(!t0)return;
  var extraH=(Date.now()-t0)/3.6e6, extra=rate*extraH;
  var base=Number(window._carryAccruBase||0), live=base+extra;
  // P0 (21/07) : ce qui COULE en continu est par definition l'ESTIME (fraction d'heure non
  // encore reglee). Le REGLE, lui, saute d'un cran a chaque sommet d'heure — il ne s'anime pas.
  var el=document.getElementById('carry-estime');
  if(el){el.textContent='$'+n(Math.max(0,live-Number(window._carryRegle||0)),6);
         el.title='+$'+n(rate,6)+'/h couru, PAS encore regle — Hyperliquid paie au sommet de chaque heure';}
  var c2=document.getElementById('c-fund-carry');if(c2)c2.textContent='$'+n(live,6);
  // v3 (20/07, 3 allers-retours avec Flo) : la cellule montre le GAGNE (funding, coule et ne
  // recule jamais) ; le LATENT de base (reversible, MtM MID) vit dans l'infobulle et dans le
  // panneau « latent de base » — jamais melange au gagne, jamais cache non plus.
  var rows=window._carryRows||[],mtmTot=0;
  rows.forEach(function(p){var eH=(Date.now()-(p.t0||t0))/3.6e6;
    p.accruLive=Number(p.accru||0)+Number(p.rate||0)*eH;
    var m=(p.mtm!=null)?Number(p.mtm):0; mtmTot+=m;
    var v=p.accruLive;
    document.querySelectorAll('[data-carrylive="'+p.coin+'"]').forEach(function(c){
      c.textContent=(c.textContent.charAt(0)==='$'?'$':(v>=0?'+':''))+n(v,6);
      c.style.color=col(v);
      c.title='funding '+n(p.accruLive,6)+'$ (encaisse : mesure + taux depuis la derniere mesure)'
        +(p.mtm!=null?(' · latent base '+(m>=0?'+':'')+n(m,6)+'$ (MtM MID, reversible, se realise a la FERMETURE)')
                      :' · base non mesuree ce tick')
        +' — hors couts (rapport §8)';});});
  var lt=document.getElementById('carry-latent');
  if(lt){lt.textContent=(mtmTot>=0?'+':'')+n(mtmTot,6)+'$';lt.style.color=col(mtmTot);
    lt.title='MtM de base au MID, toutes positions — REVERSIBLE : ne se realise qu\'a la fermeture (A5). Volontairement HORS du net.';}
  window._carryLatent=mtmTot;
  window._carryNet=Number(window._carryReal||0)+live;
}
// ── FRAICHEUR MAXIMALE PHYSIQUE (20/07 soir, Flo : « chaque milliseconde ! ») ──
// L'ecran affiche 60-144 images/s (7-16 ms) : plus vite qu'une image est INVISIBLE par
// construction. requestAnimationFrame cale la mise a jour sur CHAQUE image de l'ecran —
// c'est le maximum que la physique de l'affichage permet. L'interpolation reste la meme
// honnetete : taux MESURE x temps ecoule, resnappee a chaque vraie mesure du moteur.
setInterval(majAccruLive,250);
</script></body></html>"""


def bases_courantes_mid(root, *, max_age_s: float = 900.0) -> dict:
    """{COIN: base_mid_bps} depuis carry_bases_courantes.json (TOUS les coins scannés, marquage
    MID). Fichier absent/périmé -> {} : un marquage périmé n'est pas un marquage.

    20/07 soir : le yoyo −0,22 → +0,31 → −0,18 venait d'un marquage au VWAP-500$ (instrument
    d'ENTRÉE, qui saute avec la profondeur) limité à la shortlist (les positions sorties de la
    shortlist clignotaient 0↔gros montant). MID + tous-les-coins = marquage stable et complet."""
    import json as _json
    import time as _time
    from pathlib import Path as _P
    try:
        d = _json.loads((_P(root) / "runtime" / "data" / "carry_bases_courantes.json")
                        .read_text(encoding="utf-8-sig"))
        if (_time.time() * 1000 - float(d.get("ts_ms") or 0)) > max_age_s * 1000:
            return {}
        return {str(k).upper(): float(v.get("base_mid_bps"))
                for k, v in (d.get("bases") or {}).items()
                if isinstance(v, dict) and v.get("base_mid_bps") is not None}
    except (OSError, ValueError, TypeError):
        return {}


def base_mtm_usd(base_entree_bps, base_courante_bps, notional_usdt) -> float | None:
    """Mark-to-market de la BASE depuis l'entrée (long spot + short perp) — la composante du
    PnL qui BOUGE DANS LES DEUX SENS (20/07 soir, constat de Flo : « le PnL monte comme un
    minuteur, c'est pas réaliste »). Le funding est un compteur d'intérêts (lineaire PAR
    NATURE) ; la respiration réaliste d'un livre carry, c'est la base : le premium perp−spot
    qui se resserre (on gagne) ou s'écarte (on perd), marqué au réel à chaque passe feeder.

    Convention A5 : entré short perp au premium `base_entree` ; si la base COURANTE est plus
    petite, la convergence nous a payés -> (entree − courante) × notional. Aucune promesse :
    ce montant se réalise seulement à la fermeture (et le ledger y ajoutera les coûts)."""
    try:
        be, bc, nt = float(base_entree_bps), float(base_courante_bps), float(notional_usdt)
    except (TypeError, ValueError):
        return None
    return round((be - bc) * nt / 1e4, 6)


def net_carry_courant(root: "Path | str | None" = None) -> float:
    """Le net carry (réalisé + funding accru), ou 0.0 si illisible. Jamais une invention.

    AU NIVEAU MODULE, et pas dans une closure : un endpoint qui lit une racine codée en dur est
    INTESTABLE — l'état live fuite dans les tests (c'est exactement ce qu'un test a attrapé le
    19/07 : la courbe de test se retrouvait décalée du vrai PnL carry). Ici, `root` est
    injectable, et les tests peuvent remplacer cette fonction.
    """
    try:
        from pathlib import Path as _P

        from hl_observer.funding.carry_positions_store import charger_gestionnaire, etat_carry
        racine = _P(root) if root is not None else _P(__file__).resolve().parents[3]
        e = etat_carry(racine)
        # PnL par SESSION (20/07) : la courbe d'equity repart de la base a chaque redemarrage.
        # L'historique n'est pas supprime — il est dans le ledger et le rapport quotidien.
        if e.get("realized_net_pnl_usdc_session") is not None:
            e = {**e, "realized_net_pnl_usdc": e["realized_net_pnl_usdc_session"]}
        g = charger_gestionnaire(racine)
        accru = sum(float(p.get("funding_accrued_usdt") or 0.0) for p in g.ouvertes.values())
        # ── DECISION D'AFFICHAGE (20/07, 3 allers-retours avec Flo) ──────────────────────
        # v1 : funding seul -> « minuteur, pas realiste » (le latent de base etait CACHE).
        # v2 : + MtM de base dans le chiffre principal -> « bouge trop bizarrement » (les mids
        #      des carnets minces secouent le GAGNE avec du REVERSIBLE).
        # v3 (celle-ci, le standard des desks) : le NET « courbe + grand chiffre » = REALISE +
        # FUNDING COURU (de l'encaisse, stable) ; le LATENT DE BASE est calcule et AFFICHE A
        # COTE, etiquete comme reversible (net_latent_base_usd) — ni cache, ni melange.
        return float(e.get("realized_net_pnl_usdc") or 0.0) + accru
    except Exception:  # noqa: BLE001 — un carry illisible ne casse jamais la courbe
        return 0.0


def net_latent_base_usd(root: "Path | str | None" = None) -> float:
    """Le LATENT de base total (MtM MID, réversible, réalisé seulement à la fermeture).
    Affiché À CÔTÉ du net — jamais dedans (v3 ci-dessus). Illisible -> 0.0, jamais inventé."""
    try:
        from pathlib import Path as _P
        from hl_observer.funding.carry_positions_store import charger_gestionnaire
        racine = _P(root) if root is not None else _P(__file__).resolve().parents[3]
        bases = bases_courantes_mid(racine)
        total = 0.0
        for c, p in charger_gestionnaire(racine).ouvertes.items():
            bc = bases.get(str(c).upper())
            be = (p.get("base_mid_bps_entree") if p.get("base_mid_bps_entree") is not None
                  else p.get("base_bps_entree"))
            m = base_mtm_usd(be, bc, p.get("notional_usdt")) if bc is not None else None
            total += m or 0.0
        return round(total, 6)
    except Exception:  # noqa: BLE001
        return 0.0


def _resume_benchmark(positions: list) -> dict:
    """Combien du book vivant est DOMINÉ par l'alternative disponible (vault HLP).

    Un panneau secondaire ne fait jamais tomber le principal : toute erreur ici rend un état
    « indisponible » honnête, jamais une exception qui viderait la page carry.
    """
    try:
        from hl_observer.funding.carry_benchmark_gate import resume_portefeuille
        return resume_portefeuille(positions)
    except Exception as exc:  # noqa: BLE001
        return {"indisponible": str(exc), "positions": 0, "dominees": 0}


def _pourquoi_rien_nouvre(root=None) -> dict:
    """Expose the canonical family and refuse retired-family diagnostics without reading them."""
    return {
        "copy_vault": {
            "status": "MORE_DATA",
            "reason": "Utiliser les preuves du replay Copy-Vault canonique; cette route legacy ne les calcule pas.",
        },
        "carry": {"status": "DISABLED_BY_SCOPE", "legacy_data_preserved": True},
        "arbitrage": {"status": "DISABLED_BY_SCOPE", "legacy_data_preserved": True},
        "read_only": True,
        "real_execution": False,
    }


def create_dashboard_v2_router() -> APIRouter:
    router = APIRouter()

    @router.get("/v2/pourquoi")
    def pourquoi() -> JSONResponse:
        """« Pas de trade » n'est jamais un silence : c'est une mesure. Lecture seule."""
        from pathlib import Path as _P
        return JSONResponse(_pourquoi_rien_nouvre())

    @router.get("/v2", response_class=HTMLResponse)
    def dashboard_v2() -> HTMLResponse:
        return HTMLResponse(_PAGE)

    def _avec_carry(points: list) -> list:
        """⚠️ SUPERSEDED le 21/07 — NE PLUS BRANCHER SUR LA COURBE.

        Cette fonction a produit le métagraphe « éclaté » : greffer le net carry sur le dernier
        point d'une série copy à plat donne 599 points immobiles + une falaise. La courbe passe
        désormais par `hl_observer.ui.courbe_equity`, qui reconstruit depuis le ledger. Conservée
        (le projet ne supprime pas brutalement) et gardée pour les panneaux qui veulent le net
        courant sur un point unique — jamais pour tracer une série.
        """
        # DÉFENSE EN PROFONDEUR : `net_carry_courant` capture déjà ses erreurs, mais si un jour
        # elle en laisse passer une, la COURBE ne doit pas disparaître pour autant. Un panneau
        # secondaire ne fait jamais tomber le principal.
        try:
            net = net_carry_courant()
        except Exception:  # noqa: BLE001
            return points
        if not points or not net:
            return points
        sortie = list(points)
        dernier = dict(sortie[-1]) if isinstance(sortie[-1], dict) else None
        if dernier is None:
            return points
        try:
            dernier["equity"] = round(float(dernier.get("equity") or 0.0) + net, 6)
            dernier["pnl"] = round(float(dernier.get("pnl") or 0.0) + net, 6)
            dernier["carry_net_usdc"] = round(net, 6)
        except (TypeError, ValueError):
            return points
        sortie[-1] = dernier
        return sortie

    @router.get("/v2/arbitrage")
    def arbitrage() -> JSONResponse:
        """État du module ARBITRAGE de dislocation (21/07). Dit TOUJOURS pourquoi il n'ouvre
        pas : le plus gros écart mesuré face au seuil — « pas de trade » n'est jamais un
        silence, c'est une mesure. Lecture seule."""
        from hl_observer.strategies.active_scope import strategy_can_materialize
        if not strategy_can_materialize("cross_venue_dislocation"):
            return JSONResponse({
                "status": "DISABLED_BY_SCOPE", "family": "cross_venue_dislocation",
                "actif": False, "positions_ouvertes": None, "positions": None,
                "realise_session_usd": None, "coins_mesures": None,
                "meilleur_ecart_bps": None, "seuil_ouverture_bps": None,
                "etat": "Désactivé par le scope Copy-Vault; données historiques conservées.",
                "legacy_data_preserved": True, "read_only": True, "real_execution": False,
            })
        import json as _json
        import os as _os
        from pathlib import Path as _P
        try:
            from hl_observer.funding import arb_dislocation_paper as _arb
            root = _P(__file__).resolve().parents[3]
            mes = _arb.dernieres_mesures(root)
            meilleur = max((abs(float(m.get("ecart_prix_bps") or 0.0)) for m in mes.values()),
                           default=0.0)
            coin_max = max(mes.items(), key=lambda kv: abs(float(kv[1].get("ecart_prix_bps") or 0)),
                           default=(None, {}))[0] if mes else None
            try:
                store = _json.loads((root / _arb.STORE_RELPATH).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                store = {"ouvertes": {}}
            ouvertes = list((store.get("ouvertes") or {}).values())
            realise = 0.0
            try:
                from hl_observer.funding.carry_positions_store import etat_carry as _ec
                sid = _ec(root).get("session_id")
                for l in (root / _arb.LEDGER_RELPATH).read_text(encoding="utf-8").splitlines():
                    r = _json.loads(l)
                    if (r.get("strategie") == "arbitrage" and r.get("kind") == "CLOSE"
                            and (not sid or r.get("session_id") == sid)):
                        realise += float(r.get("realized_net_pnl_usdc") or 0.0)
            except (OSError, ValueError, TypeError):
                _noter_echec("hl_observer/ui/dashboard_v2.py:arb_realise_session")
            return JSONResponse({
                "actif": bool(_os.environ.get("HYPERSMART_ARB_DISLOCATION_PAPER", "0") == "1"),
                "positions_ouvertes": len(ouvertes), "positions": ouvertes,
                "realise_session_usd": round(realise, 6),
                "coins_mesures": len(mes), "meilleur_ecart_bps": round(meilleur, 2),
                "coin_meilleur": coin_max, "seuil_ouverture_bps": _arb.SEUIL_OUVERTURE_BPS,
                "etat": ("EN ATTENTE : plus gros écart %.1f bps < seuil %.0f"
                         % (meilleur, _arb.SEUIL_OUVERTURE_BPS)) if not ouvertes
                        else "%d position(s) ouverte(s)" % len(ouvertes),
                "read_only": True, "real_execution": False})
        except Exception as exc:  # noqa: BLE001 — un panneau ne casse jamais la page
            return JSONResponse({"actif": False, "etat": "indisponible : %s" % exc,
                                 "positions_ouvertes": 0, "realise_session_usd": 0.0})

    @router.get("/v2/experimental")
    def experimental_state() -> JSONResponse:
        """Expose uniquement la lane Copy-Vault PAPER, séparée et non certifiée."""
        try:
            import json as _json
            import time as _time
            from pathlib import Path as _P
            rd = _P(__file__).resolve().parents[3] / "runtime" / "data"
            try:
                statut = _json.loads((rd / "experimental_paper_v2_status.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return JSONResponse({
                    "status": "MORE_DATA", "reason": "EXPERIMENTAL_PAPER_STATUS_NOT_AVAILABLE",
                    "strategy_scope": "COPY_VAULT_ONLY", "positions": [], "positions_ouvertes": None,
                    "realise_total_usd": None, "mtm_total_usd": None, "par_moteur": {},
                    "read_only": True, "real_execution": False,
                })
            if not isinstance(statut, dict):
                raise ValueError("experimental status is not an object")
            resume = statut.get("resume") if isinstance(statut.get("resume"), dict) else {}
            raw_positions = statut.get("positions") if isinstance(statut.get("positions"), list) else []
            positions = [
                row for row in raw_positions
                if isinstance(row, dict)
                and row.get("moteur") == "copy_vault"
                and row.get("type_pnl") == "directional"
            ]
            per_motor = resume.get("par_moteur") if isinstance(resume.get("par_moteur"), dict) else {}
            copy_metrics = per_motor.get("copy_vault")
            if not isinstance(copy_metrics, dict):
                copy_metrics = None
            realized = (copy_metrics.get("realise_session_usd", copy_metrics.get("realise_usd"))
                        if copy_metrics is not None else None)
            mark_values = [row.get("mtm_usd") for row in positions]
            mtm = (round(sum(float(value) for value in mark_values), 6)
                   if mark_values and all(isinstance(value, (int, float)) and math.isfinite(value)
                                          for value in mark_values)
                   else None)
            frais = bool(statut and (_time.time() - float(statut.get("ts") or 0)) < 180.0)
            first_signal = statut.get("premier_signal")
            if not (isinstance(first_signal, dict)
                    and first_signal.get("moteur") == "copy_vault"
                    and first_signal.get("type_pnl") == "directional"):
                first_signal = None
            return JSONResponse({
                "status": "COPY_VAULT_PAPER_EXPLORATORY" if frais else "MORE_DATA",
                "strategy_scope": "COPY_VAULT_ONLY", "economic_authority": False,
                "actif": frais, "positions": positions,
                "positions_ouvertes": len(positions),
                "legacy_positions_excluded": max(0, len(raw_positions) - len(positions)),
                "realise_total_usd": realized,
                "mtm_total_usd": mtm,
                "par_moteur": {"copy_vault": {**copy_metrics, "positions": len(positions)}}
                if copy_metrics is not None else {},
                "refus_par_motif": statut.get("refus_par_motif_ce_tick", {}),   # PAR TICK, pas cumulé
                "metriques_cross_venue": {"status": "DISABLED_BY_SCOPE"},
                "premier_signal": first_signal, "read_only": True, "real_execution": False})
        except Exception as exc:  # noqa: BLE001 — un panneau ne casse jamais la page
            return JSONResponse({"status": "UNMEASURABLE", "error": str(exc), "positions": [],
                                 "positions_ouvertes": None, "par_moteur": {},
                                 "realise_total_usd": None, "mtm_total_usd": None,
                                 "strategy_scope": "COPY_VAULT_ONLY", "read_only": True,
                                 "real_execution": False})

    @router.get("/v2/equity_history")
    def equity_history(request: Request, max: int = 600) -> JSONResponse:
        """Serve only persisted points carrying explicit Copy-Vault provenance.

        Legacy unscoped equity and Carry/Arbitrage ledgers remain on disk but are not
        attributed to the canonical Copy-Vault paper book.
        """
        import os as _os
        from pathlib import Path as _P
        from hl_observer.runtime.equity_history_store import read_equity_points

        state = getattr(request.app.state, "ui_state", None)
        root = (_P(getattr(request.app.state, "project_root", None))
                if getattr(request.app.state, "project_root", None) is not None
                else _P(getattr(state, "project_root", None) or _P(__file__).resolve().parents[3]))
        external_data_dir = _os.environ.get("HYPERSMART_UI_STATE_DIR", "").strip()
        runtime_data_dir = _P(external_data_dir) if external_data_dir else root / "runtime" / "data"
        try:
            raw_points = read_equity_points(max=int(max or 600), runtime_data_dir=runtime_data_dir)
        except (TypeError, ValueError, OSError) as exc:
            return JSONResponse({
                "status": "UNMEASURABLE", "reason": "EQUITY_HISTORY_READ_FAILED",
                "detail": str(exc), "points": [], "count": 0,
                "data_scope": "COPY_VAULT_ONLY", "legacy_sources_included": False,
                "read_only": True, "real_execution": False,
            })
        points = [row for row in raw_points
                  if isinstance(row, dict) and row.get("strategy_family") == "copy_vault"]
        has_unscoped = any(
            not isinstance(row, dict) or row.get("strategy_family") != "copy_vault"
            for row in raw_points
        )
        status = "MEASURED_PAPER" if points else ("UNMEASURABLE" if has_unscoped else "MORE_DATA")
        return JSONResponse({
            "status": status,
            "reason": ("UNSCOPED_EQUITY_HISTORY" if has_unscoped and not points else None),
            "points": points,
            "count": len(points),
            "data_scope": "COPY_VAULT_ONLY",
            "legacy_sources_included": False,
            "economics_certified": False,
            "read_only": True,
            "real_execution": False,
        })

    @router.get("/v2/carry")
    def carry_state() -> JSONResponse:
        """Etat du carry delta-neutre, lu depuis son ledger DEDIE (jamais melange au PnL canonique).
        100% lecture seule. Reutilise les fonctions testees du store carry."""
        from hl_observer.strategies.active_scope import strategy_can_materialize
        if not strategy_can_materialize("carry"):
            return JSONResponse({
                "status": "DISABLED_BY_SCOPE", "family": "carry", "actif": False,
                "positions_ouvertes": None, "positions": None,
                "realized_net_pnl_usdc": None, "realized_net_pnl_usdc_live": None,
                "realise_par_strategie": None, "funding_accru_usdt": None,
                "legacy_data_preserved": True,
                "etat": "Carry désactivé par le scope Copy-Vault; historique conservé.",
                "read_only": True, "paper_only": True, "real_execution": False,
            })
        try:
            import json as _json
            import time as _time
            from pathlib import Path as _Path
            from hl_observer.funding.carry_positions_store import etat_carry, charger_gestionnaire
            root = _Path(__file__).resolve().parents[3]
            etat = etat_carry(root)
            g = charger_gestionnaire(root)
            now = _time.time() * 1000.0
            # BASE COURANTE par coin — marquage MID, TOUS les coins scannes (20/07 soir : fin
            # du yoyo VWAP + fin du clignotement hors-shortlist). Fichier absent/perime -> pas
            # de MtM du tout (un marquage perime n'est pas un marquage), jamais un repli bruite.
            bases_courantes = bases_courantes_mid(root)
            # ALLOCATION (21/07) : la marge CIBLE par coin, publiee par le carry. On mesurait
            # une correlation -0,596 entre la marge engagee et le rendement net -- le capital
            # allait aux MOINS rentables. L'ecart marge/cible est ce que le RENFORT comble,
            # sans jamais fermer. Fichier absent -> pas de cible (jamais un chiffre invente).
            allocation, marges_cibles = {}, {}
            try:
                allocation = _json.loads(
                    (root / "runtime" / "data" / "carry_allocation.json")
                    .read_text(encoding="utf-8-sig"))
                marges_cibles = allocation.get("marges_usd") or {}
            except (OSError, ValueError):
                allocation, marges_cibles = {}, {}
            positions = []
            accru = 0.0
            for coin, p in g.ouvertes.items():
                accru += float(p.get("funding_accrued_usdt") or 0.0)
                _bc = bases_courantes.get(str(coin).upper())
                _be = (p.get("base_mid_bps_entree")
                       if p.get("base_mid_bps_entree") is not None
                       else p.get("base_bps_entree"))   # positions d'avant : entree VWAP (note)
                _mtm = base_mtm_usd(_be, _bc,
                                    p.get("notional_usdt")) if _bc is not None else None
                positions.append({
                    "base_mtm_usd": _mtm,
                    "base_bps_courant": _bc,
                    "coin": coin,
                    "notional_usdt": float(p.get("notional_usdt") or 0.0),
                    "marge_usdt": float(p.get("marge_usdt") or 0.0),
                    "levier": float(p.get("levier") or 0.0),
                    "funding_accrued_usdt": float(p.get("funding_accrued_usdt") or 0.0),
                    "age_h": round((now - float(p.get("entry_ts_ms") or now)) / 3.6e6, 2),
                    # FRAICHEUR (20/07) : le taux d'accrual usd/h -> le navigateur anime le
                    # PnL en continu ENTRE les releves moteur (interpolation honnete, resnappee
                    # au reel a chaque poll -- rien d'invente, juste le temps qui coule).
                    "taux_accrual_usd_h": round(
                        float(p.get("notional_usdt") or 0.0)
                        * float(p.get("funding_bps_h_entree") or 0.0) / 1e4, 8),
                    "marge_cible_usdt": (round(float(marges_cibles[str(coin).upper()]), 2)
                                         if str(coin).upper() in marges_cibles else None),
                    "renforts": int(p.get("renforts") or 0),
                })
            viables = []
            try:
                sl = _json.loads((root / "runtime" / "data" / "carry_spot_shortlist.json")
                                 .read_text(encoding="utf-8-sig"))
                for x in (sl if isinstance(sl, list) else []):
                    if isinstance(x, dict):
                        viables.append({"coin": x.get("coin"), "funding_bps_h": x.get("funding_bps_h"),
                                        "base_bps": x.get("base_bps"),
                                        "liquidite_spot_usd": x.get("liquidite_spot_usd")})
            except (OSError, ValueError):
                _noter_echec("hl_observer/ui/dashboard_v2.py:695")
            # #24-27 — LE CHURN, RENDU LISIBLE. Il a fallu lire le ledger à la main pour voir
            # 32 ouvertures / 31 fermetures sur 22,3 h. Plus jamais : le symptôme s'affiche.
            churn = {}
            try:
                from hl_observer.funding.carry_positions_store import diagnostic_churn
                d = diagnostic_churn(root, now_ms=int(now), fenetre_h=24.0)
                agg = {"opens": 0, "closes": 0, "motifs": {}}
                for _c, e in (d.get("par_coin") or {}).items():
                    agg["opens"] += int(e.get("opens") or 0)
                    agg["closes"] += int(e.get("closes") or 0)
                    for k, v in (e.get("motifs") or {}).items():
                        agg["motifs"][k] = agg["motifs"].get(k, 0) + int(v)
                agg["churn_detecte"] = bool(d.get("churn_detecte"))
                churn = agg
            except Exception:  # noqa: BLE001 — un diagnostic qui échoue ne casse pas le panneau
                churn = {}
            # Le revenu par JOUR et l'heure d'amortissement : les deux chiffres qui manquaient
            # pour comprendre qu'un PnL à 2 centimes/jour n'est pas « figé », il est minuscule.
            revenu_jour = None
            heures_amorti = None
            try:
                from hl_observer.funding.carry_anti_churn import heures_pour_amortir
                from hl_observer.funding.carry_marge_dynamique import revenu_journalier_usd
                f_courant = None
                for x in viables:
                    if isinstance(x.get("funding_bps_h"), (int, float)):
                        f_courant = float(x["funding_bps_h"])
                        break
                if f_courant is not None and positions:
                    notionnel = sum(float(p["notional_usdt"]) for p in positions)
                    revenu_jour = round(revenu_journalier_usd(
                        notional_usd=notionnel, funding_bps_h=f_courant), 6)
                    cout = float(next(iter(g.ouvertes.values())).get("cout_entree_bps") or 0.0)
                    h = heures_pour_amortir(cout_entree_bps=cout, funding_bps_h=f_courant)
                    heures_amorti = None if h == float("inf") else round(h, 1)
            except Exception:  # noqa: BLE001
                _noter_echec("hl_observer/ui/dashboard_v2.py:732")
            return JSONResponse({
                "allocation": allocation,
                "churn": churn, "revenu_jour_usd": revenu_jour, "heures_amorti": heures_amorti,
                "positions_ouvertes": etat["positions_ouvertes"],
                "realized_net_pnl_usdc": etat["realized_net_pnl_usdc"],
                # 🔴 UNIFICATION (20/07, constat de Flo dans Chrome) : ce dict FILTRAIT les
                # cles -- le champ SESSION calcule par etat_carry mourait ICI, et le grand
                # chiffre affichait l'historique (-6.03) au lieu de la session (~0). La lecon
                # provenance/perimetre, version endpoint : un filtre de cles est une porte,
                # il doit laisser passer TOUT ce que l'ecran promet.
                "realized_net_pnl_usdc_session": etat.get("realized_net_pnl_usdc_session"),
                # 🔴 23/07 — LIVRE LIVE (carry delta-neutre RETIRÉ, décision Flo). Le GRAND chiffre
                # affiche le réalisé HORS stratégies retirées (arbitrage inclus, carry exclu) ;
                # l'historique carry reste dans realized_net_pnl_usdc (audit/ledger, jamais supprimé).
                "realized_net_pnl_usdc_live": etat.get("realized_net_pnl_usdc_live"),
                # archive PAR moteur (carry vs arbitrage) : chaque ligne retirée affiche SON historique.
                "realise_par_strategie": etat.get("realise_par_strategie", {}),
                # 🔴 P0 (21/07) — REGLE vs ESTIME. `funding_accru_usdt` est un PRORATA
                # LINEAIRE ; Hyperliquid regle au SOMMET DE CHAQUE HEURE. On expose les deux
                # separement : seul le REGLE a le droit d'entrer dans un chiffre « stable ».
                "net_funding_settled": etat.get("net_funding_settled"),
                "funding_accrual_estimate": etat.get("funding_accrual_estimate"),
                "stable_net_pnl": etat.get("stable_net_pnl"),
                "stable_net_pnl_session": etat.get("stable_net_pnl_session"),
                "closes_session": etat.get("closes_session"),
                "session_id": etat.get("session_id"),
                "funding_accru_usdt": round(accru, 6),
                "opens": etat["opens"], "closes": etat["closes"],
                # 21/07 — LE COÛT D'OPPORTUNITÉ DU BOOK DÉJÀ OUVERT. La porte ne protège que
                # les ouvertures FUTURES ; sans ce résumé on croirait le problème réglé alors
                # qu'il dort encore dans les positions vivantes. Mesure du jour : 12/12 au
                # plancher = 2,65 % APR net contre 15-30 % pour HLP.
                "benchmark": _resume_benchmark(positions),
                "positions": positions, "viables": viables,
                "read_only": True, "paper_only": True, "real_execution": False,
            })
        except Exception as exc:  # noqa: BLE001 -- un panneau qui echoue ne casse pas le dashboard
            return JSONResponse({"error": str(exc), "positions": [], "viables": [],
                                 "positions_ouvertes": 0, "realized_net_pnl_usdc": 0.0,
                                 "funding_accru_usdt": 0.0})

    return router


__all__ = ["create_dashboard_v2_router", "CANONICAL_STATUS_FIELDS"]
