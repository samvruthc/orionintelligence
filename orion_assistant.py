"""
ORION AI Stock Research Assistant — grounded in live Yahoo Finance data.
Optional OpenAI enhancement when OPENAI_API_KEY is set.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import httpx
import yfinance as yf

# Tickers: 1–5 letters, optional -B / -A share class
_TICKER_PATTERN = re.compile(r"\b[A-Z]{1,5}(?:-[A-Z])?\b")

_STOP_WORDS = frozenset({
    "A", "AN", "THE", "AND", "OR", "FOR", "TO", "OF", "IN", "ON", "AT", "IS", "IT",
    "AI", "US", "UK", "EU", "VS", "EPS", "PE", "CEO", "CFO", "IPO", "ETF", "SEC",
    "BUY", "SELL", "HOLD", "WHY", "HOW", "WHAT", "WHEN", "WHERE", "WHO", "ARE",
    "WAS", "BE", "DO", "IF", "AS", "BY", "UP", "DOWN", "RISK", "NEWS", "STOCK",
    "STOCKS", "MARKET", "PRICE", "TELL", "ABOUT", "COMPARE", "WITH", "FROM",
    "THIS", "THAT", "THESE", "THOSE", "CAN", "WILL", "SHOULD", "WOULD", "COULD",
    "NOT", "BUT", "ALL", "ANY", "MORE", "MOST", "SOME", "THAN", "THEN", "THEM",
    "INTO", "OVER", "ALSO", "JUST", "ONLY", "VERY", "NOW", "NEW", "OLD", "HIGH",
    "LOW", "DAY", "YTD", "QOQ", "YOY", "GDP", "FED", "RATE", "RATES",
})

_INDUSTRY_ALIASES = {
    "semiconductor": "Semiconductors",
    "semiconductors": "Semiconductors",
    "chip": "Semiconductors",
    "chips": "Semiconductors",
    "tech": "Technology",
    "technology": "Technology",
    "software": "Software",
    "healthcare": "Healthcare",
    "health": "Healthcare",
    "pharma": "Healthcare",
    "energy": "Energy",
    "oil": "Energy",
    "bank": "Financials",
    "banks": "Financials",
    "financial": "Financials",
    "financials": "Financials",
    "consumer": "Consumer",
    "retail": "Consumer",
    "internet": "Internet",
    "auto": "Automotive",
    "automotive": "Automotive",
    "ev": "Automotive",
    "utility": "Utilities",
    "utilities": "Utilities",
    "industrial": "Industrial",
    "reit": "Real Estate",
    "real estate": "Real Estate",
    "communication": "Communication",
    "telecom": "Communication",
}

# Common names → tickers (improves “is Synopsys a good buy?”)
_COMPANY_ALIASES = {
    "synopsys": "SNPS",
    "nvidia": "NVDA",
    "apple": "AAPL",
    "microsoft": "MSFT",
    "amazon": "AMZN",
    "google": "GOOGL",
    "alphabet": "GOOGL",
    "meta": "META",
    "facebook": "META",
    "tesla": "TSLA",
    "amd": "AMD",
    "intel": "INTC",
    "netflix": "NFLX",
    "salesforce": "CRM",
    "palantir": "PLTR",
    "coinbase": "COIN",
    "uber": "UBER",
    "broadcom": "AVGO",
    "jpmorgan": "JPM",
    "berkshire": "BRK-B",
}

_VERDICT_PATTERNS = (
    r"good\s+buy",
    r"bad\s+buy",
    r"should\s+i\s+buy",
    r"should\s+i\s+sell",
    r"should\s+i\s+hold",
    r"worth\s+buying",
    r"worth\s+it",
    r"buy\s+now",
    r"good\s+investment",
    r"invest\s+in",
    r"\ba\s+buy\b",
    r"\ba\s+sell\b",
    r"your\s+(take|view|opinion|call)",
    r"what\s+do\s+you\s+think",
    r"would\s+you\s+buy",
    r"recommend",
    r"too\s+late\s+to",
    r"still\s+buy",
    r"good\s+entry",
)


def _fmt_cap(cap: Optional[float]) -> str:
    if not cap or cap <= 0:
        return "N/A"
    if cap >= 1e12:
        return f"${cap / 1e12:.2f}T"
    if cap >= 1e9:
        return f"${cap / 1e9:.1f}B"
    if cap >= 1e6:
        return f"${cap / 1e6:.1f}M"
    return f"${cap:,.0f}"


def extract_tickers(
    query: str,
    explicit: Optional[str] = None,
    universe: Optional[List[Dict]] = None,
    top100: Optional[List[Dict]] = None,
) -> List[str]:
    if explicit:
        t = explicit.upper().strip()
        if t:
            return [t]

    found: List[str] = []
    q_upper = query.upper()
    pool = (universe or []) + (top100 or [])
    name_to_ticker = {}
    for item in pool:
        tick = item.get("ticker", "").upper()
        if tick:
            name_to_ticker[tick] = tick
            nm = (item.get("name") or "").upper()
            if nm:
                name_to_ticker[nm] = tick
                for word in nm.split():
                    if len(word) > 3:
                        name_to_ticker[word] = tick

    for m in _TICKER_PATTERN.finditer(q_upper):
        sym = m.group()
        if sym in _STOP_WORDS:
            continue
        if sym not in found:
            found.append(sym)

    q_lower = query.lower()
    for alias, tick in _COMPANY_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", q_lower) and tick not in found:
            found.append(tick)
    for name, tick in name_to_ticker.items():
        if len(name) > 4 and name.lower() in query.lower():
            if tick not in found:
                found.append(tick)

    return found[:4]


def detect_industry(query: str) -> Optional[str]:
    q = query.lower()
    for alias, industry in _INDUSTRY_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", q):
            return industry
    return None


def is_verdict_question(query: str) -> bool:
    q = query.lower()
    return any(re.search(p, q) for p in _VERDICT_PATTERNS)


def classify_intent(query: str, tickers: List[str]) -> str:
    q = query.lower()
    if any(w in q for w in ("compare", "versus", " vs ", " vs.", "better than")):
        return "compare"
    if tickers and is_verdict_question(query):
        return "verdict"
    if tickers:
        if re.search(r"\bnews\b", q) and not re.search(
            r"\b(valuation|risk|research|summar|analy|outlook)\b", q
        ):
            return "news"
        if re.search(r"\b(risk|downside|volatility)\b", q) and not re.search(
            r"\b(valuation|summar|research|overview)\b", q
        ):
            return "risk"
        if re.search(r"\b(valuation|p/e| pe |expensive|cheap|fair value)\b", q) and not re.search(
            r"\b(risk|news)\b", q
        ):
            return "valuation"
        return "research"
    if any(w in q for w in ("industry", "sector", "trend", "peers", "landscape")):
        return "industry"
    if detect_industry(query):
        return "industry"
    if any(w in q for w in ("market", "today", "movers", "trending", "hot")):
        return "market"
    if any(w in q for w in ("risk", "downside", "volatility")):
        return "risk"
    if any(w in q for w in ("valuation", "news")):
        return "valuation" if "valuation" in q or "p/e" in q else "news"
    return "general"


def _enrich_fundamentals_sync(ticker: str, base: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    try:
        info = yf.Ticker(ticker).info or {}
        out.setdefault("peRatio", info.get("trailingPE"))
        out.setdefault("forwardPE", info.get("forwardPE"))
        out.setdefault("marketCap", info.get("marketCap"))
        out.setdefault("name", info.get("longName") or info.get("shortName") or out.get("name"))
        out["sector"] = info.get("sector") or info.get("industry") or out.get("sector")
        out["industry"] = info.get("industry") or out.get("sector")
        out["beta"] = info.get("beta")
        out["profitMargin"] = info.get("profitMargins")
        out["revenueGrowth"] = info.get("revenueGrowth")
        out["debtToEquity"] = info.get("debtToEquity")
        out["returnOnEquity"] = info.get("returnOnEquity")
        out["targetMeanPrice"] = info.get("targetMeanPrice")
        out["recommendationKey"] = info.get("recommendationKey")
    except Exception as e:
        print(f"ASSISTANT FUNDAMENTALS {ticker}: {e}")
    return out


def build_valuation_metrics(q: Dict[str, Any]) -> Dict[str, Any]:
    price = q.get("price")
    pe = q.get("peRatio")
    fpe = q.get("forwardPE")
    cap = q.get("marketCap")
    hi = q.get("fiftyTwoWeekHigh")
    lo = q.get("fiftyTwoWeekLow")
    target = q.get("targetMeanPrice")

    range_pct = None
    if price and hi and lo and hi != lo:
        range_pct = round((price - lo) / (hi - lo) * 100, 1)

    upside = None
    if price and target:
        upside = round((target - price) / price * 100, 1)

    pe_label = "N/A"
    if pe is not None:
        if pe < 15:
            pe_label = "Undervalued vs growth norms"
        elif pe < 28:
            pe_label = "Fair to market"
        elif pe < 45:
            pe_label = "Premium valuation"
        else:
            pe_label = "Stretched multiple"

    return {
        "price": price,
        "marketCap": cap,
        "marketCapFmt": _fmt_cap(cap),
        "trailingPE": pe,
        "forwardPE": fpe,
        "peAssessment": pe_label,
        "range52w": {"low": lo, "high": hi, "positionPct": range_pct},
        "analystTarget": target,
        "upsideToTargetPct": upside,
        "dividendYield": q.get("dividendYield"),
        "profitMargin": q.get("profitMargin"),
        "revenueGrowth": q.get("revenueGrowth"),
    }


def build_risk_analysis(q: Dict[str, Any], signals: Dict[str, Any]) -> Dict[str, Any]:
    score = signals.get("score", 50)
    price = q.get("price") or 0
    hi = q.get("fiftyTwoWeekHigh") or 0
    lo = q.get("fiftyTwoWeekLow") or 0
    pe = q.get("peRatio")
    beta = q.get("beta")
    chg = q.get("changePct") or 0

    risks: List[Dict[str, str]] = []
    level = "MODERATE"

    if hi and lo and price and hi != lo:
        rp = (price - lo) / (hi - lo) * 100
        if rp > 85:
            risks.append({
                "factor": "Drawdown / mean-reversion",
                "detail": f"Trading {rp:.0f}th percentile of 52-week range — limited cushion to highs.",
                "severity": "high",
            })
            level = "ELEVATED"
        elif rp < 20:
            risks.append({
                "factor": "Value trap",
                "detail": "Near 52-week lows — trend may still be weak despite apparent discount.",
                "severity": "medium",
            })

    if pe and pe > 40:
        risks.append({
            "factor": "Earnings multiple risk",
            "detail": f"Trailing P/E {pe:.1f}x — sensitive to guidance cuts.",
            "severity": "high",
        })
        level = "ELEVATED"
    elif pe and pe < 0:
        risks.append({
            "factor": "Profitability",
            "detail": "Negative earnings — valuation anchored on future expectations.",
            "severity": "high",
        })

    if beta and beta > 1.3:
        risks.append({
            "factor": "Market beta",
            "detail": f"Beta {beta:.2f} — amplifies index volatility.",
            "severity": "medium",
        })

    if abs(chg) > 3:
        risks.append({
            "factor": "Session volatility",
            "detail": f"Large daily move ({chg:+.2f}%) — event or sentiment driven.",
            "severity": "medium",
        })

    if q.get("debtToEquity") and q["debtToEquity"] > 150:
        risks.append({
            "factor": "Leverage",
            "detail": f"Debt/equity {q['debtToEquity']:.0f}% — refinancing and rate exposure.",
            "severity": "medium",
        })

    if not risks:
        risks.append({
            "factor": "Macro / sector",
            "detail": f"Standard {q.get('sector', 'market')} headwinds — rates, regulation, demand cycles.",
            "severity": "low",
        })

    risk_score = max(10, min(90, 100 - score + (10 if level == "ELEVATED" else 0)))

    return {
        "level": level,
        "riskScore": risk_score,
        "factors": risks[:6],
        "summary": (
            f"Overall risk is {level.lower()} with a risk index of {risk_score}/100 "
            f"(higher = more risk). Key watchpoints: "
            + "; ".join(r["factor"] for r in risks[:3])
            + "."
        ),
    }


async def build_industry_trends(
    industry: str,
    top100: List[Dict],
    fetch_quotes_fn,
    limit: int = 8,
) -> Dict[str, Any]:
    peers = [s for s in top100 if (s.get("industry") or "").lower() == industry.lower()]
    if not peers:
        return {"industry": industry, "peerCount": 0, "leaders": [], "laggards": [], "avgChangePct": None}

    tickers = [p["ticker"] for p in peers[:40]]
    quotes = await fetch_quotes_fn(tickers)

    rows = []
    for p in peers:
        t = p["ticker"]
        q = quotes.get(t, {})
        if q.get("price") is None:
            continue
        rows.append({
            "ticker": t,
            "name": q.get("name") or p.get("name"),
            "price": q.get("price"),
            "changePct": q.get("changePct") or 0,
            "peRatio": q.get("peRatio"),
            "score": None,
        })

    if not rows:
        return {"industry": industry, "peerCount": 0, "leaders": [], "laggards": [], "avgChangePct": None}

    avg_chg = sum(r["changePct"] for r in rows) / len(rows)
    sorted_rows = sorted(rows, key=lambda x: x["changePct"], reverse=True)

    return {
        "industry": industry,
        "peerCount": len(rows),
        "avgChangePct": round(avg_chg, 2),
        "leaders": sorted_rows[:limit],
        "laggards": sorted_rows[-limit:][::-1],
        "summary": (
            f"{industry}: {len(rows)} names tracked, average session move {avg_chg:+.2f}%. "
            f"Leader: {sorted_rows[0]['ticker']} ({sorted_rows[0]['changePct']:+.2f}%). "
            f"Laggard: {sorted_rows[-1]['ticker']} ({sorted_rows[-1]['changePct']:+.2f}%)."
        ),
    }


def _score_news_sentiment(news: List[Dict]) -> Tuple[float, List[str]]:
    """Return sentiment -1..+1 and human-readable themes from headlines."""
    pos = (
        "beat", "surge", "upgrade", "raises", "record", "partnership", "win", "strong",
        "growth", "profit", "buyback", "dividend", "approval", "breakthrough",
    )
    neg = (
        "miss", "cut", "downgrade", "probe", "lawsuit", "weak", "delay", "warn",
        "fall", "drop", "layoff", "recall", "fraud", "investigation", "loss",
    )
    score = 0.0
    themes: List[str] = []
    for n in news[:10]:
        t = (n.get("title") or "").lower()
        p_hit = [w for w in pos if w in t]
        n_hit = [w for w in neg if w in t]
        if p_hit:
            score += 0.15 * len(p_hit)
            themes.append(f"Positive tone: “{n.get('title', '')[:70]}”")
        if n_hit:
            score -= 0.2 * len(n_hit)
            themes.append(f"Cautionary headline: “{n.get('title', '')[:70]}”")
    score = max(-1.0, min(1.0, score))
    return score, themes[:4]


def _peer_context(q: Dict[str, Any], peer_block: Optional[Dict]) -> Dict[str, Any]:
    if not peer_block or not peer_block.get("leaders"):
        return {"hasPeers": False, "summary": "", "peVsMedian": None, "momentumRank": None}

    ticker = q.get("ticker", "")
    my_pe = q.get("peRatio")
    my_chg = q.get("changePct") or 0
    rows = (peer_block.get("leaders") or []) + (peer_block.get("laggards") or [])
    seen = set()
    peers = []
    for r in rows:
        t = r.get("ticker")
        if t and t not in seen:
            seen.add(t)
            peers.append(r)

    pes = [p["peRatio"] for p in peers if p.get("peRatio")]
    chgs = sorted(
        [(p["ticker"], p.get("changePct") or 0) for p in peers if p.get("ticker")],
        key=lambda x: x[1],
        reverse=True,
    )

    pe_vs = None
    if my_pe and pes:
        med = sorted(pes)[len(pes) // 2]
        pe_vs = "cheaper" if my_pe < med * 0.9 else "richer" if my_pe > med * 1.15 else "in-line"
        pe_vs = f"{pe_vs} than {peer_block.get('industry')} peers (your P/E {my_pe:.1f}x vs ~{med:.1f}x median)"

    mom_rank = None
    if chgs:
        rank = next((i + 1 for i, (t, _) in enumerate(chgs) if t == ticker), None)
        if rank:
            mom_rank = f"Today's momentum ranks **{rank}/{len(chgs)}** in {peer_block.get('industry')} — {my_chg:+.2f}% vs group avg {peer_block.get('avgChangePct', 0):+.2f}%"

    leaders = peer_block.get("leaders") or []
    summary = ""
    if pe_vs or mom_rank:
        summary = " · ".join(x for x in [pe_vs, mom_rank] if x)

    return {
        "hasPeers": True,
        "summary": summary,
        "peVsMedian": pe_vs,
        "momentumRank": mom_rank,
        "industry": peer_block.get("industry"),
        "topPeer": leaders[0]["ticker"] if leaders else None,
    }


def build_investment_verdict(
    query: str,
    ticker: str,
    q: Dict[str, Any],
    signals: Dict[str, Any],
    val: Dict[str, Any],
    risk: Dict[str, Any],
    news: List[Dict],
    peer_block: Optional[Dict],
    analysis: Dict[str, Any],
) -> Dict[str, Any]:
    """
    ORION brain: synthesize a direct BUY / HOLD / AVOID view from live facts.
    Every bullet is tied to a measurable input — not generic filler.
    """
    name = q.get("name") or ticker
    price = q.get("price")
    chg = q.get("changePct") or 0
    pe = val.get("trailingPE") or q.get("peRatio")
    fpe = val.get("forwardPE") or q.get("forwardPE")
    range_pct = (val.get("range52w") or {}).get("positionPct")
    upside = val.get("upsideToTargetPct")
    rev_g = q.get("revenueGrowth")
    roe = q.get("returnOnEquity")
    margin = q.get("profitMargin")
    street_key = (q.get("recommendationKey") or "").lower()
    signal_score = signals.get("score", 50)

    news_sent, news_themes = _score_news_sentiment(news)
    peers = _peer_context(q, peer_block)

    composite = float(signal_score)
    reasons_for: List[str] = []
    reasons_against: List[str] = []

    # --- Quant adjustments ---
    if range_pct is not None:
        if range_pct > 82:
            composite -= 7
            reasons_against.append(
                f"Price is {range_pct:.0f}% through its 52-week range — you're paying near the ceiling; upside is compressed unless earnings re-accelerate."
            )
        elif range_pct < 25:
            composite += 4
            reasons_for.append(
                f"Stock sits at only {range_pct:.0f}% of its 52-week range — if fundamentals are intact, you have more margin of safety than chasing highs."
            )
        elif 40 <= range_pct <= 65:
            reasons_for.append(
                f"Mid-range ({range_pct:.0f}% of 52W) — not obvious overpaying or catching a falling knife."
            )

    if pe is not None:
        if pe < 18 and (rev_g is None or (rev_g and rev_g > 0.05)):
            composite += 6
            reasons_for.append(f"Trailing P/E {pe:.1f}x is reasonable for the growth profile — valuation isn't the main objection.")
        elif pe > 42:
            composite -= 9
            reasons_against.append(
                f"P/E {pe:.1f}x prices in perfection — any guidance miss or multiple compression would hurt disproportionately."
            )
        elif 28 <= pe <= 42:
            reasons_against.append(
                f"P/E {pe:.1f}x is a premium multiple; you need sustained beats to justify it."
            )

    if fpe and pe and fpe < pe * 0.85:
        composite += 5
        reasons_for.append(f"Forward P/E ({fpe:.1f}x) below trailing ({pe:.1f}x) — the market expects earnings to inflect higher.")

    if upside is not None:
        if upside > 12:
            composite += 6
            reasons_for.append(f"Consensus target implies ~{upside:+.1f}% upside from ${price:.2f} — Street isn't openly negative.")
        elif upside < -8:
            composite -= 8
            reasons_against.append(f"Trading ~{abs(upside):.0f}% above mean Street target — expectations may be ahead of the tape.")

    if rev_g is not None:
        if rev_g > 0.12:
            composite += 5
            reasons_for.append(f"Revenue growth ~{rev_g * 100:.0f}% YoY — demand backdrop still working.")
        elif rev_g < 0:
            composite -= 6
            reasons_against.append("Negative revenue growth — the story is fighting macro or share loss.")

    if roe is not None and roe > 0.18:
        composite += 3
        reasons_for.append(f"ROE ~{roe * 100:.0f}% — capital efficiency supports a quality premium.")

    if margin is not None and margin > 0.2:
        reasons_for.append(f"Profit margin ~{margin * 100:.0f}% — pricing power / software-like economics if sustainable.")

    if chg > 2.5:
        composite += 3
        reasons_for.append(f"Momentum today (+{chg:.2f}%) — buyers in control short-term.")
    elif chg < -2.5:
        composite -= 4
        reasons_against.append(f"Session weakness ({chg:.2f}%) — wait for stabilization unless you're scaling in deliberately.")

    if news_sent > 0.25:
        composite += 4
        reasons_for.append("Recent headlines skew positive — sentiment tailwind.")
    elif news_sent < -0.25:
        composite -= 5
        reasons_against.append("News flow is cautious — let headlines clear before sizing up.")

    if peers.get("summary"):
        if "cheaper" in (peers.get("peVsMedian") or ""):
            composite += 3
            reasons_for.append(peers["peVsMedian"])
        elif "richer" in (peers.get("peVsMedian") or ""):
            composite -= 4
            reasons_against.append(peers["peVsMedian"])
        if peers.get("momentumRank") and "rank **1/" not in peers["momentumRank"]:
            reasons_against.append(peers["momentumRank"])

    for s in signals.get("signals", [])[:3]:
        if s.get("severity") == "warn":
            reasons_against.append(s.get("label", ""))
        else:
            reasons_for.append(s.get("label", ""))

    composite = max(12, min(92, composite))

    if composite >= 78:
        verdict = "STRONG_BUY"
    elif composite >= 66:
        verdict = "BUY"
    elif composite >= 50:
        verdict = "HOLD"
    else:
        verdict = "AVOID"

    conviction = max(1, min(10, round(composite / 10)))

    # --- Direct answer to “good buy?” style questions ---
    q_lower = query.lower()
    asks_buy = bool(re.search(r"(good\s+buy|should\s+i\s+buy|worth\s+buy|buy\s+now|invest\s+in|would\s+you\s+buy)", q_lower))
    asks_sell = bool(re.search(r"(should\s+i\s+sell|good\s+sell|dump|exit)", q_lower))

    if asks_sell:
        if verdict in ("AVOID", "HOLD"):
            direct = (
                f"**If you own {ticker}:** we'd lean toward **trimming or exiting** on rallies — "
                f"ORION composite {composite:.0f}/100 doesn't support aggressive ownership."
            )
        else:
            direct = (
                f"**Not an urgent sell** on our numbers — trend and score still justify holding a core line, "
                f"but take profits into strength given {range_pct or 'N/A'}% of the 52-week range."
            )
    elif asks_buy or is_verdict_question(query):
        if verdict == "STRONG_BUY":
            direct = (
                f"**Yes — {ticker} is a strong buy candidate right now** (conviction {conviction}/10). "
                f"At ${price:.2f}, the risk/reward stacks in your favor: "
                + (reasons_for[0] if reasons_for else "signals and fundamentals align.")
            )
        elif verdict == "BUY":
            direct = (
                f"**Leaning yes — {ticker} is buyable**, but not a blind max-conviction entry (conviction {conviction}/10). "
                f"We'd scale in rather than go all-in at ${price:.2f}."
            )
        elif verdict == "HOLD":
            direct = (
                f"**Not clearly a good buy today.** We'd **hold off** on new money into {ticker} at ${price:.2f} — "
                f"wait for a better entry or clearer catalyst. Existing holders: hold, don't add."
            )
        else:
            direct = (
                f"**No — we would not buy {ticker} here.** At ${price:.2f} the setup is unfavorable "
                f"(ORION composite {composite:.0f}/100). Patience beats forcing a position."
            )
    else:
        direct = (
            f"**Our call on {name} ({ticker}): {verdict.replace('_', ' ')}** "
            f"(conviction {conviction}/10, composite {composite:.0f}/100)."
        )

    change_mind = []
    lo_52 = (val.get("range52w") or {}).get("low")
    if range_pct and range_pct > 70 and lo_52:
        change_mind.append(
            f"A pullback toward the low-${lo_52:.0f} zone would improve entry quality."
        )
    if pe and pe > 30:
        change_mind.append("Two consecutive earnings beats with guide-up could re-rate the multiple.")
    if not change_mind:
        change_mind.append("Watch next earnings + sector breadth; we'd revisit if composite clears 65.")

    catalyst_watch = (analysis.get("memo") or {}).get("catalysts", [])[:2]
    if news_themes:
        catalyst_watch = catalyst_watch + news_themes[:2]

    bottom = (
        f"Bottom line: **{verdict.replace('_', ' ')}** on {ticker} — "
        + (
            "agree with adding exposure on dips."
            if verdict in ("BUY", "STRONG_BUY")
            else "don't initiate; reassess after the triggers above."
            if verdict == "HOLD"
            else "stay away until the tape improves."
        )
    )

    return {
        "verdict": verdict,
        "conviction": conviction,
        "compositeScore": round(composite, 1),
        "directAnswer": direct,
        "whyWeLike": reasons_for[:4] or ["No standout positives in live data — thesis is thin."],
        "whyWeCaution": reasons_against[:4] or ["No major red flags flagged, but edge is limited."],
        "peerTake": peers.get("summary") or f"Limited peer set for {q.get('industry') or q.get('sector') or 'this name'}.",
        "catalystWatch": catalyst_watch[:4],
        "changeMind": change_mind[:3],
        "bottomLine": bottom,
        "newsSentiment": round(news_sent, 2),
        "streetConsensus": street_key or None,
    }


def format_brain_reply(
    query: str,
    intent: str,
    contexts: List[Dict[str, Any]],
    industry_block: Optional[Dict],
    market_note: Optional[str],
) -> str:
    """Verdict-first narrative — answers the question, then supports with data."""
    parts: List[str] = []

    if intent == "market" and market_note:
        parts.append(market_note)

    if industry_block and industry_block.get("summary") and intent == "industry":
        parts.append(f"## Industry pulse · {industry_block.get('industry')}\n\n{industry_block['summary']}")

    for ctx in contexts:
        t = ctx["ticker"]
        q = ctx["quote"]
        name = q.get("name") or t
        v = ctx.get("verdict") or {}
        val = ctx["valuation"]
        price = q.get("price")
        chg = q.get("changePct") or 0

        parts.append(f"## {name} ({t})")

        if v:
            badge = v.get("verdict", "HOLD").replace("_", " ")
            parts.append(
                f"### ORION call: **{badge}** · Conviction **{v.get('conviction', '—')}/10** "
                f"· Score **{v.get('compositeScore', '—')}/100**"
            )
            parts.append(v.get("directAnswer", ""))
            parts.append("**Why we like it**")
            for b in v.get("whyWeLike", []):
                parts.append(f"- {b}")
            parts.append("**What gives us pause**")
            for b in v.get("whyWeCaution", []):
                parts.append(f"- {b}")
            if v.get("peerTake"):
                parts.append(f"**Vs peers:** {v['peerTake']}")
            if v.get("catalystWatch"):
                parts.append("**Watch next**")
                for c in v["catalystWatch"][:3]:
                    parts.append(f"- {c}")
            parts.append(f"**What would change our mind**")
            for c in v.get("changeMind", []):
                parts.append(f"- {c}")
            parts.append(f"*{v.get('bottomLine', '')}*")
        else:
            parts.append(ctx.get("summary", ""))

        if price is not None:
            parts.append(
                f"\n---\n*Live: ${price:.2f} ({chg:+.2f}% today) · "
                f"P/E {val.get('trailingPE') or '—'} · Cap {val.get('marketCapFmt', '—')} · "
                f"52W range position {val.get('range52w', {}).get('positionPct', '—')}%*"
            )

        news = ctx.get("news") or []
        if news and intent in ("news", "verdict", "research"):
            parts.append("**Headlines driving sentiment**")
            for n in news[:4]:
                parts.append(f"- {n.get('title', '')[:130]}")

    if not parts:
        return (
            "Ask me something decisive — e.g. *Is SNPS a good buy?*, "
            "*Should I sell NVDA?*, or *Compare AMD vs INTC*."
        )

    parts.append("\n*ORION research brain · live Yahoo data · not investment advice.*")
    return "\n\n".join(parts)


def _confidence_from_signals(signals: Dict[str, Any], has_price: bool) -> Dict[str, Any]:
    score = signals.get("score", 50) if has_price else 35
    sig_list = signals.get("signals", [])
    avg_conf = (
        sum(s.get("confidence", 0.7) for s in sig_list) / len(sig_list)
        if sig_list
        else 0.65
    )
    blended = round(score * 0.7 + avg_conf * 30, 1)
    blended = max(15, min(92, blended))

    if blended >= 75:
        label = "High"
    elif blended >= 58:
        label = "Moderate"
    else:
        label = "Low"

    return {
        "score": blended,
        "label": label,
        "signalCount": len(sig_list),
        "rationale": (
            f"Blended ORION confidence {blended}/100 ({label}) from "
            f"quant score {score:.0f} and {len(sig_list)} live signal(s)."
        ),
    }


def _synthesize_reply(
    query: str,
    intent: str,
    contexts: List[Dict[str, Any]],
    industry_block: Optional[Dict],
    market_note: Optional[str],
) -> str:
    parts: List[str] = []

    if intent == "market" and market_note:
        parts.append(market_note)

    if industry_block and industry_block.get("summary"):
        parts.append(f"**Industry · {industry_block.get('industry')}**\n{industry_block['summary']}")

    for ctx in contexts:
        t = ctx["ticker"]
        q = ctx["quote"]
        name = q.get("name") or t
        price = q.get("price")
        chg = q.get("changePct") or 0
        conf = ctx["confidence"]
        val = ctx["valuation"]
        risk = ctx["risk"]
        summary = ctx["summary"]

        parts.append(f"### {name} ({t})")
        if price is not None:
            parts.append(
                f"**Live quote:** ${price:.2f} ({chg:+.2f}% today) · "
                f"Confidence **{conf['score']}/100** ({conf['label']})"
            )
        parts.append(summary)

        if intent in ("valuation", "research", "compare", "general"):
            pe = val.get("trailingPE")
            pe_s = f"{pe:.1f}x" if pe else "N/A"
            parts.append(
                f"**Valuation:** P/E {pe_s} — {val.get('peAssessment')}. "
                f"Market cap {val.get('marketCapFmt')}. "
                f"52W position: {val.get('range52w', {}).get('positionPct', '—')}% of range."
            )
            if val.get("upsideToTargetPct") is not None:
                parts.append(
                    f"Street target ${val.get('analystTarget'):.2f} "
                    f"({val['upsideToTargetPct']:+.1f}% vs spot)."
                )

        if intent in ("risk", "research", "compare", "general"):
            parts.append(f"**Risk:** {risk.get('summary')}")

        news = ctx.get("news") or []
        if news and intent in ("news", "research", "general"):
            parts.append("**Recent headlines:**")
            for n in news[:4]:
                parts.append(f"- {n.get('title', '')[:120]}")

        sigs = ctx.get("signals", {}).get("signals", [])
        if sigs and intent == "research":
            parts.append("**Signals:** " + " · ".join(s["label"][:80] for s in sigs[:3]))

    if not parts:
        return (
            "I couldn't resolve a ticker or industry from your question. "
            "Try: *What's the risk on NVDA?*, *Compare AAPL vs MSFT*, or *Semiconductor industry trends today*."
        )

    parts.append(
        "\n*Data: live Yahoo Finance quotes & fundamentals. Not investment advice.*"
    )
    return "\n\n".join(parts)


async def _optional_llm_reply(
    query: str,
    payload: Dict[str, Any],
) -> Optional[str]:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        return None

    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    system = (
        "You are ORION, a senior equity research analyst with your own opinion. "
        "The user wants a DIRECT answer (e.g. is this a good buy?) — lead with BUY/HOLD/AVOID in bold. "
        "Use ONLY the JSON facts provided; never invent prices. "
        "Write like a human analyst: decisive opening, then 3-4 specific bullets why, "
        "2 bullets of risk, peer context, what would change your mind, one-sentence bottom line. "
        "No generic filler. Every claim must cite a number from the data."
    )
    user_content = (
        f"User question: {query}\n\n"
        f"Verified live data (JSON):\n{json.dumps(payload, default=str)[:12000]}"
    )

    try:
        async with httpx.AsyncClient(timeout=45) as client:
            r = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "temperature": 0.35,
                    "max_tokens": 900,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user_content},
                    ],
                },
            )
        if r.status_code != 200:
            print(f"OPENAI ERROR {r.status_code}: {r.text[:200]}")
            return None
        data = r.json()
        return data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        print(f"OPENAI REQUEST ERROR: {e}")
        return None


async def run_assistant_chat(
    message: str,
    *,
    ticker: Optional[str] = None,
    history: Optional[List[Dict[str, str]]] = None,
    universe: List[Dict],
    top100: List[Dict],
    fetch_quotes_fn,
    fetch_news_fn,
    compute_signals_fn,
    build_analysis_fn,
    fetch_top100_quotes_fn=None,
) -> Dict[str, Any]:
    message = (message or "").strip()
    if not message:
        return {"error": "empty message", "reply": "Please enter a research question."}

    tickers = extract_tickers(message, ticker, universe, top100)
    industry = detect_industry(message)
    intent = classify_intent(message, tickers)

    if not tickers and ticker:
        tickers = [ticker.upper()]

    contexts: List[Dict[str, Any]] = []
    industry_block = None
    market_note = None

    if intent == "market" and fetch_top100_quotes_fn:
        try:
            all_q = await fetch_top100_quotes_fn()
            picks = sorted(
                [v for v in all_q.values() if v.get("changePct") is not None],
                key=lambda x: x.get("changePct", 0),
                reverse=True,
            )[:5]
            losers = sorted(
                [v for v in all_q.values() if v.get("changePct") is not None],
                key=lambda x: x.get("changePct", 0),
            )[:3]
            market_note = (
                "**Top 100 movers today:** "
                + ", ".join(f"{p['ticker']} {p['changePct']:+.2f}%" for p in picks)
                + ". Laggards: "
                + ", ".join(f"{l['ticker']} {l['changePct']:+.2f}%" for l in losers)
                + "."
            )
        except Exception as e:
            print(f"MARKET SNAPSHOT ERROR: {e}")

    if industry and (intent == "industry" or intent == "research" or not tickers):
        industry_block = await build_industry_trends(industry, top100, fetch_quotes_fn)

    for t in tickers[:3]:
        quotes = await fetch_quotes_fn([t])
        q = quotes.get(t, {"ticker": t})
        q = await asyncio.to_thread(_enrich_fundamentals_sync, t, q)
        news = await fetch_news_fn(t)
        signals = compute_signals_fn(q)
        analysis = build_analysis_fn(q)
        val = build_valuation_metrics(q)
        risk = build_risk_analysis(q, signals)
        conf = _confidence_from_signals(signals, q.get("price") is not None)

        memo = analysis.get("memo", {})
        summary = memo.get("thesis") or (
            f"{q.get('name', t)} — ORION signal {signals.get('score', 50):.0f}/100, "
            f"recommendation {memo.get('recommendation', 'HOLD')}."
        )

        peer_industry = industry or q.get("industry") or q.get("sector")
        peer_block = None
        if peer_industry and top100:
            peer_block = await build_industry_trends(peer_industry, top100, fetch_quotes_fn, limit=5)

        verdict = build_investment_verdict(
            message, t, q, signals, val, risk, news, peer_block, analysis
        )
        conf["rationale"] = (
            f"Verdict {verdict['verdict']} — composite {verdict['compositeScore']}/100 "
            f"(conviction {verdict['conviction']}/10)."
        )

        contexts.append({
            "ticker": t,
            "quote": q,
            "news": news[:8],
            "signals": signals,
            "valuation": val,
            "risk": risk,
            "confidence": conf,
            "summary": summary,
            "recommendation": memo.get("recommendation"),
            "industryPeers": peer_block,
            "verdict": verdict,
        })

    if not contexts and industry_block:
        intent = "industry"

    structured = {
        "intent": intent,
        "tickers": [c["ticker"] for c in contexts],
        "industry": industry_block,
        "contexts": [
            {
                "ticker": c["ticker"],
                "valuation": c["valuation"],
                "risk": c["risk"],
                "confidence": c["confidence"],
                "recommendation": c.get("recommendation"),
                "verdict": c.get("verdict"),
                "news": c["news"][:5],
                "signals": c["signals"].get("signals", [])[:5],
                "industryPeers": c.get("industryPeers"),
            }
            for c in contexts
        ],
        "verdict": contexts[0].get("verdict") if len(contexts) == 1 else None,
        "confidence": (
            contexts[0]["confidence"] if len(contexts) == 1
            else {
                "score": round(
                    sum(c["confidence"]["score"] for c in contexts) / len(contexts), 1
                ),
                "label": contexts[0]["confidence"]["label"] if contexts else "N/A",
            }
        ) if contexts else None,
    }

    payload_for_llm = {
        "intent": intent,
        "industry": industry_block,
        "contexts": contexts,
        "market": market_note,
    }

    payload_for_llm["verdicts"] = [c.get("verdict") for c in contexts]
    llm_reply = await _optional_llm_reply(message, payload_for_llm)
    reply = llm_reply or format_brain_reply(message, intent, contexts, industry_block, market_note)

    primary = contexts[0] if contexts else None
    primary_verdict = primary.get("verdict") if primary else None
    return {
        "reply": reply,
        "structured": structured,
        "intent": intent,
        "tickers": structured["tickers"],
        "verdict": primary_verdict,
        "confidence": structured.get("confidence"),
        "valuation": primary["valuation"] if primary else None,
        "risk": primary["risk"] if primary else None,
        "industryTrends": industry_block or (primary.get("industryPeers") if primary else None),
        "news": primary["news"][:6] if primary else [],
        "summary": (primary_verdict or {}).get("directAnswer") or (primary["summary"] if primary else (industry_block or {}).get("summary")),
        "model": os.environ.get("OPENAI_MODEL", "gpt-4o-mini") if llm_reply else "orion-brain-v2",
        "dataAsOf": str(datetime.utcnow()),
        "historyEcho": (history or [])[-4:],
    }


async def build_single_ticker_verdict(
    ticker: str,
    query: str,
    *,
    top100: List[Dict],
    fetch_quotes_fn,
    fetch_news_fn,
    compute_signals_fn,
    build_analysis_fn,
) -> Dict[str, Any]:
    """Used by GET /api/orion/verdict/{ticker} — full brain output for one symbol."""
    t = ticker.upper()
    quotes = await fetch_quotes_fn([t])
    q = quotes.get(t, {"ticker": t})
    q = await asyncio.to_thread(_enrich_fundamentals_sync, t, q)
    news = await fetch_news_fn(t)
    signals = compute_signals_fn(q)
    analysis = build_analysis_fn(q)
    val = build_valuation_metrics(q)
    risk = build_risk_analysis(q, signals)
    conf = _confidence_from_signals(signals, q.get("price") is not None)
    peer_ind = q.get("industry") or q.get("sector")
    peer_block = None
    if peer_ind and top100:
        peer_block = await build_industry_trends(peer_ind, top100, fetch_quotes_fn, limit=8)
    verdict = build_investment_verdict(query or f"Is {t} a good buy?", t, q, signals, val, risk, news, peer_block, analysis)
    ctx = [{
        "ticker": t,
        "quote": q,
        "news": news[:8],
        "signals": signals,
        "valuation": val,
        "risk": risk,
        "confidence": conf,
        "verdict": verdict,
        "summary": (analysis.get("memo") or {}).get("thesis", ""),
    }]
    intent = "verdict" if is_verdict_question(query) else "research"
    reply = format_brain_reply(query, intent, ctx, peer_block, None)
    return {
        "reply": reply,
        "ticker": t,
        "verdict": verdict,
        "confidence": conf,
        "valuation": val,
        "risk": risk,
        "news": news[:6],
        "industryTrends": peer_block,
        "dataAsOf": str(datetime.utcnow()),
    }
