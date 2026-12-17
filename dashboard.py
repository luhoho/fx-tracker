"""
Генератор HTML-дашборду для FX-tracker.

- "Стан ринку (база — Monobank)": сигнали USD/UAH і EUR/UAH + картки USD→EUR та EUR→USD.
- "Історія курсів": графіки USD/EUR з перемикачем "мої / усі" і спільним перемикачем періоду.

Запуск: python dashboard.py
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

from analyzer import analyze, percentile_rank
from storage import history as storage_history

DB_PATH = Path(__file__).parent / "fx.db"
OUT_PATH = Path(__file__).parent / "dashboard" / "index.html"

MY_BANKS = ["monobank", "raiffeisen", "sense", "otp"]
NEW_BANKS = ["pumb", "privatbank"]
ALL_BANKS = MY_BANKS + NEW_BANKS
PAIRS = ["USD/UAH", "EUR/UAH"]
HISTORY_DAYS = 366


def _conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def fetch_history(days=HISTORY_DAYS):
    since = int(time.time()) - days * 86400
    conn = _conn()
    rows = conn.execute(
        "SELECT ts, source, pair, buy FROM rates "
        "WHERE ts >= ? AND pair IN ('USD/UAH','EUR/UAH') ORDER BY ts;",
        (since,),
    ).fetchall()
    conn.close()
    tmp = {"USD/UAH": {}, "EUR/UAH": {}}
    for r in rows:
        if r["buy"] is None:
            continue
        date = datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d")
        tmp[r["pair"]].setdefault(r["source"], {})[date] = r["buy"]
    out = {"USD/UAH": {}, "EUR/UAH": {}}
    for pair in PAIRS:
        for src, by_date in tmp[pair].items():
            out[pair][src] = [{"ts": d, "buy": by_date[d]} for d in sorted(by_date)]
    return out


def _last_row(conn, source, pair):
    return conn.execute(
        "SELECT buy, sell FROM rates WHERE source=? AND pair=? "
        "ORDER BY ts DESC LIMIT 1;", (source, pair),
    ).fetchone()


def _timing(values, current, good_when_low):
    """Де поточна ціна у 30-денному діапазоні і чи вигідний момент."""
    if current is None or len(values) < 5:
        return {"verdict": "insufficient_data", "pct": None, "lo": None, "hi": None, "current": current}
    pct = percentile_rank(values, current)
    low, high = pct <= 25, pct >= 75
    if good_when_low:
        verdict = "good" if low else "bad" if high else "neutral"
    else:
        verdict = "good" if high else "bad" if low else "neutral"
    return {"verdict": verdict, "pct": pct, "lo": min(values), "hi": max(values), "current": current}


def cross_data():
    """
    USD->EUR і EUR->USD в Monobank: напряму (пара EUR/USD) або через гривню.
      напряму:      ask = sell, bid = buy
      через гривню: USD->UAH->EUR: ask = EUR/UAH sell / USD/UAH buy
                    EUR->UAH->USD: bid = EUR/UAH buy  / USD/UAH sell
    Ціна 1 EUR у доларах. Для USD->EUR менше = краще, для EUR->USD більше = краще.
    """
    conn = _conn()
    x = _last_row(conn, "monobank", "EUR/USD")
    usd = _last_row(conn, "monobank", "USD/UAH")
    eur = _last_row(conn, "monobank", "EUR/UAH")
    conn.close()

    out = {"available": False}
    if not (x and x["buy"] and x["sell"]):
        return out
    direct_bid, direct_ask = x["buy"], x["sell"]
    via_bid = via_ask = None
    if usd and eur and usd["buy"] and usd["sell"] and eur["buy"] and eur["sell"]:
        via_bid = eur["buy"] / usd["sell"]
        via_ask = eur["sell"] / usd["buy"]

    rows = storage_history("monobank", "EUR/USD", 30)
    asks = [r["sell"] for r in rows if r["sell"] is not None]
    bids = [r["buy"] for r in rows if r["buy"] is not None]

    def per1000_usd(ask):   # скільки EUR за $1000
        return round(1000 / ask, 2)

    def per1000_eur(bid):   # скільки USD за EUR1000
        return round(1000 * bid, 2)

    out.update({
        "available": True,
        "usd_to_eur": {
            "direct": per1000_usd(direct_ask),
            "via_uah": per1000_usd(via_ask) if via_ask else None,
            "price": round(direct_ask, 5),
            "timing": _timing(asks, direct_ask, good_when_low=True),
        },
        "eur_to_usd": {
            "direct": per1000_eur(direct_bid),
            "via_uah": per1000_eur(via_bid) if via_bid else None,
            "price": round(direct_bid, 5),
            "timing": _timing(bids, direct_bid, good_when_low=False),
        },
    })
    return out


def signals_data():
    out = []
    for pair in PAIRS:
        s = analyze("monobank", pair)
        out.append({
            "pair": pair, "current_buy": s.current_buy, "current_sell": s.current_sell,
            "pct_rank_buy_30d": s.pct_rank_buy_30d, "pct_rank_sell_30d": s.pct_rank_sell_30d,
            "action": s.action, "note": s.note,
        })
    return out


def build_data():
    return {
        "generated_at_local": (datetime.now(timezone.utc) + timedelta(hours=3)).strftime("%d %b %Y, %H:%M"),
        "my_banks": MY_BANKS, "new_banks": NEW_BANKS,
        "signals": signals_data(), "cross": cross_data(),
        "history": fetch_history(),
    }


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="uk">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>FX-tracker</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
  :root{ --bg:#fafafa;--card:#fff;--border:#e5e7eb;--text:#0f172a;--muted:#64748b;
    --faint:#94a3b8;--accent:#2563eb;--positive:#16a34a;--positive-bg:#f0fdf4;
    --warning:#ea580c;--warning-bg:#fff7ed;--neutral-bg:#f8fafc;--usd-bg:#fbfdff;--eur-bg:#fffdfa; }
  *{ box-sizing:border-box; }
  html,body{ margin:0;padding:0;background:var(--bg);color:var(--text); }
  body{ font-family:-apple-system,BlinkMacSystemFont,"Inter","Segoe UI",Roboto,sans-serif;
    font-size:14px;line-height:1.45;-webkit-font-smoothing:antialiased; }
  .container{ max-width:1000px;margin:0 auto;padding:28px 18px 50px; }
  header{ margin-bottom:22px; }
  h1{ font-size:21px;font-weight:600;margin:0;letter-spacing:-0.01em; }
  .ts{ color:var(--muted);font-size:13px;margin-top:3px; }
  section{ margin-bottom:22px; }
  section>h2{ font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.08em;
    color:var(--muted);margin:0 0 10px 0; }
  .card{ background:var(--card);border:1px solid var(--border);border-radius:10px;padding:16px; }

  .grid-2{ display:grid;grid-template-columns:1fr 1fr;gap:12px; }
  @media (max-width:760px){ .grid-2{ grid-template-columns:1fr; } }
  .signal-pair{ font-size:12px;font-weight:600;color:var(--muted);letter-spacing:0.05em; }
  .signal-rate{ font-size:22px;font-weight:600;font-variant-numeric:tabular-nums;
    letter-spacing:-0.02em;margin-top:2px; }
  .signal-status{ display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;
    font-weight:600;text-transform:uppercase;letter-spacing:0.03em;margin:6px 0 10px; }
  .status-buy_fx,.status-sell_fx{ background:var(--positive-bg);color:var(--positive); }
  .status-hold{ background:var(--warning-bg);color:var(--warning); }
  .status-insufficient_data,.status-neutral{ background:var(--neutral-bg);color:var(--muted); }
  .status-good{ background:var(--positive-bg);color:var(--positive); }
  .status-bad{ background:var(--warning-bg);color:var(--warning); }
  .signal-rate .per{ font-size:12px;font-weight:400;color:var(--faint);letter-spacing:0; }
  .signal-note p{ margin:0 0 4px 0; }
  .best{ color:var(--positive);font-weight:600; }
  .signal-note{ font-size:12px;color:var(--muted);margin-bottom:12px; }
  .range-bar-labels{ display:flex;justify-content:space-between;font-size:10px;color:var(--faint);margin-bottom:4px; }
  .range-bar-track{ position:relative;height:4px;background:var(--border);border-radius:2px; }
  .range-bar-dot{ position:absolute;top:-3px;width:10px;height:10px;border-radius:50%;
    background:var(--accent);transform:translateX(-50%); }
  .range-bar-caption{ font-size:11px;color:var(--faint);margin-top:5px; }

  .period-tabs{ display:flex;gap:6px;margin-bottom:12px;flex-wrap:wrap; }
  .period-tab{ padding:5px 12px;border:1px solid var(--border);background:var(--card);
    border-radius:999px;font-size:12px;color:var(--muted);cursor:pointer; }
  .period-tab.active{ background:var(--text);color:#fff;border-color:var(--text); }
  .chart-card{ padding:14px 16px; }
  .chart-head{ display:flex;justify-content:space-between;align-items:center;margin-bottom:8px; }
  .chart-title{ font-size:13px;font-weight:600; }
  .scope-toggle{ display:flex;gap:4px; }
  .scope-btn{ padding:3px 10px;border:1px solid var(--border);background:var(--card);
    border-radius:6px;font-size:11px;color:var(--muted);cursor:pointer; }
  .scope-btn.active{ background:var(--neutral-bg);color:var(--text);border-color:var(--faint);font-weight:600; }
  .chart-container{ height:230px; }

  footer{ text-align:center;color:var(--faint);font-size:11px;margin-top:32px;line-height:1.6; }
  @media (max-width:600px){
    .container{ padding:16px 12px 36px; }
    .signal-rate{ font-size:19px; }
  }
</style>
</head>
<body>
<div class="container">

<header>
  <h1>FX-tracker</h1>
  <div class="ts" id="ts"></div>
</header>

<section>
  <h2>Стан ринку (база — Monobank)</h2>
  <div class="grid-2" id="signals"></div>
  <div class="grid-2" id="cross" style="margin-top:12px;"></div>
</section>

<section>
  <h2>Історія курсів</h2>
  <div class="period-tabs" id="period-tabs">
    <div class="period-tab" data-days="30">30 днів</div>
    <div class="period-tab" data-days="90">3 місяці</div>
    <div class="period-tab" data-days="180">6 місяців</div>
    <div class="period-tab" data-days="366">1 рік</div>
  </div>
  <div class="grid-2">
    <div class="card chart-card">
      <div class="chart-head">
        <div class="chart-title">USD/UAH <span style="font-weight:400;color:var(--faint);font-size:11px;">buy</span></div>
        <div class="scope-toggle" data-chart="usd">
          <div class="scope-btn active" data-scope="my">Мої</div>
          <div class="scope-btn" data-scope="all">Усі</div>
        </div>
      </div>
      <div class="chart-container"><canvas id="chart-usd"></canvas></div>
    </div>
    <div class="card chart-card">
      <div class="chart-head">
        <div class="chart-title">EUR/UAH <span style="font-weight:400;color:var(--faint);font-size:11px;">buy</span></div>
        <div class="scope-toggle" data-chart="eur">
          <div class="scope-btn active" data-scope="my">Мої</div>
          <div class="scope-btn" data-scope="all">Усі</div>
        </div>
      </div>
      <div class="chart-container"><canvas id="chart-eur"></canvas></div>
    </div>
  </div>
</section>

<footer>Оновлюється 3 рази на день автоматично · Усі курси — онлайн-обмін (не готівка) · Дані: Monobank API, minfin.com.ua/online, privatbank API</footer>

</div>

<script>
const DATA = __DATA_JSON__;
const COLORS = { monobank:"#94a3b8",raiffeisen:"#ea580c",sense:"#2563eb",
  pumb:"#16a34a",otp:"#9333ea",privatbank:"#e11d48" };
const BANK_LABEL = { monobank:"Mono",raiffeisen:"Райф",sense:"Sense",pumb:"ПУМБ",otp:"ОТП",privatbank:"Приват" };
const MY = DATA.my_banks, NEW = DATA.new_banks, ALL = MY.concat(NEW);
function fmt(n,d=4){ return n==null?"—":n.toFixed(d); }
function fmtPct(n){ return n==null?"—":n.toFixed(0)+"%"; }
document.getElementById("ts").textContent = "Оновлено: " + DATA.generated_at_local;

{
  const root=document.getElementById("signals");
  const STATUS={ sell_fx:"Можна продавати",buy_fx:"Можна купувати",hold:"Чекати",insufficient_data:"Мало даних" };
  for (const s of DATA.signals){
    const card=document.createElement("div"); card.className="card";
    const pct=s.action==="buy_fx"?s.pct_rank_sell_30d:s.pct_rank_buy_30d;
    const rate=s.action==="buy_fx"?s.current_sell:s.current_buy;
    const insuff=s.action==="insufficient_data";
    card.innerHTML=`<div class="signal-pair">${s.pair}</div>
      <div class="signal-rate">${fmt(rate)}</div>
      <div class="signal-status status-${s.action}">${STATUS[s.action]}</div>
      <div class="signal-note">${s.note}</div>
      ${insuff?"":`<div class="range-bar-labels"><span>мін за 30 днів</span><span>макс за 30 днів</span></div>
      <div class="range-bar-track"><div class="range-bar-dot" style="left:${pct||0}%;"></div></div>
      <div class="range-bar-caption">Поточний курс у ${fmtPct(pct)}-перцентилі місячного діапазону</div>`}`;
    root.appendChild(card);
  }
}

{
  const root=document.getElementById("cross");
  const X=DATA.cross;
  const VERDICT={ good:"Вигідний момент",neutral:"Середній курс",bad:"Невигідно, краще зачекати",insufficient_data:"Мало даних" };
  function card(dir){
    const isBuy=dir==="usd_to_eur";
    const d=X[dir];
    const title=isBuy?"USD → EUR":"EUR → USD";
    const hint=isBuy?"маєш $, потрібні €":"маєш €, потрібні $";
    const sym=isBuy?"€":"$", per=isBuy?"за $1000":"за €1000";
    const best=(d.via_uah!=null&&d.via_uah>d.direct)?"via":"direct";
    const bestVal=best==="via"?d.via_uah:d.direct;
    const diff=d.via_uah==null?null:Math.abs(d.direct-d.via_uah);
    const t=d.timing;
    let methods=`<p>Напряму в Mono (EUR/USD): <span class="${best==="direct"?"best":""}">${sym}${fmt(d.direct,2)}</span></p>`;
    if(d.via_uah!=null) methods+=`<p>Через гривню в Mono: <span class="${best==="via"?"best":""}">${sym}${fmt(d.via_uah,2)}</span></p>`;
    if(diff!=null&&diff>=0.005) methods+=`<p>${best==="direct"?"Напряму":"Через гривню"} вигідніше на ${sym}${fmt(diff,2)}.</p>`;
    else if(diff!=null) methods+=`<p>Напряму і через гривню виходить практично однаково.</p>`;
    let bar="";
    if(t.verdict!=="insufficient_data"){
      bar=`<div class="range-bar-labels"><span>мін ${fmt(t.lo)}</span><span>макс ${fmt(t.hi)}</span></div>
        <div class="range-bar-track"><div class="range-bar-dot" style="left:${t.pct}%;"></div></div>
        <div class="range-bar-caption">1 € = $${fmt(t.current)} · ${fmtPct(t.pct)}-перцентиль за 30 днів
        (${isBuy?"нижче — дешевше купувати €":"вище — вигідніше продавати €"})</div>`;
    }
    const el=document.createElement("div"); el.className="card";
    el.innerHTML=`<div class="signal-pair">${title} <span style="font-weight:400;color:var(--faint);letter-spacing:0;">· ${hint}</span></div>
      <div class="signal-rate">${sym}${fmt(bestVal,2)} <span class="per">${per}</span></div>
      <div class="signal-status status-${t.verdict}">${VERDICT[t.verdict]}</div>
      <div class="signal-note">${methods}</div>${bar}`;
    return el;
  }
  if(X&&X.available){ root.appendChild(card("usd_to_eur")); root.appendChild(card("eur_to_usd")); }
}

let currentDays=30;
const chartScope={ usd:"my",eur:"my" };
const charts={};
function buildDatasets(pair,scope,days){
  const sources=DATA.history[pair];
  const banks=scope==="my"?MY:ALL;
  const cutoff=new Date(Date.now()-days*86400000);
  const allDates=new Set();
  for (const src of banks){ if(!sources[src])continue;
    for (const p of sources[src]) if(new Date(p.ts)>=cutoff) allDates.add(p.ts); }
  const dates=[...allDates].sort();
  const datasets=[];
  for (const src of banks){
    if(!sources[src])continue;
    const byDate={}; for(const p of sources[src]) byDate[p.ts]=p.buy;
    const isNew=NEW.includes(src);
    datasets.push({ label:BANK_LABEL[src], data:dates.map(d=>byDate[d]??null),
      borderColor:COLORS[src], backgroundColor:COLORS[src], tension:0.25,
      pointRadius:isNew?2.5:0, pointHoverRadius:4, borderWidth:isNew?1.4:1.8,
      borderDash:isNew?[4,3]:[], spanGaps:true });
  }
  return { labels:dates, datasets };
}
function renderChart(key,pair){
  const r=buildDatasets(pair,chartScope[key],currentDays);
  const labels=r.labels, datasets=r.datasets;
  const tickEvery=Math.max(1,Math.floor(labels.length/6));
  if(charts[key])charts[key].destroy();
  charts[key]=new Chart(document.getElementById("chart-"+key),{
    type:"line", data:{ labels:labels,datasets:datasets },
    options:{ responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      scales:{ x:{ ticks:{font:{size:10},color:"#94a3b8",maxRotation:0,autoSkip:false,
        callback:function(v,i){return i%tickEvery===0?this.getLabelForValue(v).slice(5):"";}},grid:{display:false} },
        y:{ ticks:{font:{size:10},color:"#94a3b8"},grid:{color:"#f1f5f9"},border:{display:false} } },
      plugins:{ legend:{position:"bottom",labels:{font:{size:11},color:"#64748b",boxWidth:10,boxHeight:10,padding:10}},
        tooltip:{backgroundColor:"#0f172a",padding:10,cornerRadius:6,titleFont:{size:11},bodyFont:{size:12},
          callbacks:{label:function(c){return BANK_LABEL_FROM(c.dataset.label)+"  "+fmt(c.parsed.y);}}} } },
  });
}
function BANK_LABEL_FROM(x){ return x; }
function renderAll(){ renderChart("usd","USD/UAH"); renderChart("eur","EUR/UAH"); }
document.querySelectorAll("#period-tabs .period-tab").forEach(function(tab){
  tab.addEventListener("click",function(){
    document.querySelectorAll("#period-tabs .period-tab").forEach(function(t){t.classList.remove("active");});
    tab.classList.add("active"); currentDays=parseInt(tab.dataset.days); renderAll();
  });
});
document.querySelectorAll(".scope-toggle").forEach(function(tog){
  const key=tog.dataset.chart;
  tog.querySelectorAll(".scope-btn").forEach(function(btn){
    btn.addEventListener("click",function(){
      tog.querySelectorAll(".scope-btn").forEach(function(b){b.classList.remove("active");});
      btn.classList.add("active"); chartScope[key]=btn.dataset.scope;
      renderChart(key,key==="usd"?"USD/UAH":"EUR/UAH");
    });
  });
});
document.querySelector('#period-tabs .period-tab[data-days="30"]').classList.add("active");
renderAll();
</script>
</body>
</html>
"""


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    data = build_data()
    html = HTML_TEMPLATE.replace("__DATA_JSON__", json.dumps(data, ensure_ascii=False))
    OUT_PATH.write_text(html, encoding="utf-8")
    print(f"Згенеровано: {OUT_PATH}")
    print(f"Розмір: {OUT_PATH.stat().st_size:,} байт")


if __name__ == "__main__":
    main()
