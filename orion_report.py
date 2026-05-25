"""ORION multi-stock and industry report builders + PDF export."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from typing import Any, Callable, Dict, List, Optional

from fpdf import FPDF


def build_stocks_report(
    tickers: List[str],
    quotes: Dict[str, Dict],
    build_analysis: Callable[[Dict], Dict],
) -> Dict[str, Any]:
    sections: List[Dict[str, Any]] = []
    for t in tickers:
        q = quotes.get(t, {"ticker": t})
        if q.get("price") is None:
            continue
        analysis = build_analysis(q)
        memo = analysis.get("memo") or {}
        sections.append(
            {
                "ticker": t,
                "name": analysis.get("name") or q.get("name") or t,
                "score": analysis.get("score"),
                "price": q.get("price"),
                "changePct": q.get("changePct"),
                "peRatio": q.get("peRatio"),
                "marketCap": q.get("marketCap"),
                "fiftyTwoWeekHigh": q.get("fiftyTwoWeekHigh"),
                "fiftyTwoWeekLow": q.get("fiftyTwoWeekLow"),
                "rangePct": q.get("rangePct"),
                "memo": memo,
            }
        )

    recos = [s["memo"].get("recommendation") for s in sections if s.get("memo")]
    scores = [s["score"] for s in sections if s.get("score") is not None]
    return {
        "reportType": "stocks",
        "title": f"ORION Equity Report - {', '.join(tickers[:8])}"
        + ("..." if len(tickers) > 8 else ""),
        "subtitle": f"{len(sections)} companies analyzed",
        "generatedAt": str(datetime.utcnow()),
        "tickers": tickers,
        "sections": sections,
        "summary": {
            "count": len(sections),
            "avgScore": round(sum(scores) / len(scores), 1) if scores else None,
            "recommendations": {r: recos.count(r) for r in set(recos)},
        },
    }


def build_industry_report(
    industry: str,
    picks: List[Dict],
    quotes: Dict[str, Dict],
    build_analysis: Callable[[Dict], Dict],
) -> Dict[str, Any]:
    sections: List[Dict[str, Any]] = []
    for pick in picks:
        t = pick.get("ticker", "").upper()
        if not t:
            continue
        q = quotes.get(t, pick)
        if q.get("price") is None:
            q = {**pick, **q}
        if q.get("price") is None:
            continue
        analysis = build_analysis(q)
        memo = analysis.get("memo") or {}
        sections.append(
            {
                "ticker": t,
                "name": pick.get("name") or analysis.get("name") or t,
                "industry": pick.get("industry") or industry,
                "score": pick.get("score") or analysis.get("score"),
                "price": q.get("price"),
                "changePct": q.get("changePct"),
                "peRatio": q.get("peRatio"),
                "marketCap": q.get("marketCap"),
                "fiftyTwoWeekHigh": q.get("fiftyTwoWeekHigh"),
                "fiftyTwoWeekLow": q.get("fiftyTwoWeekLow"),
                "rangePct": q.get("rangePct"),
                "rationale": pick.get("rationale"),
                "memo": memo,
            }
        )

    recos = [s["memo"].get("recommendation") for s in sections if s.get("memo")]
    scores = [s["score"] for s in sections if s.get("score") is not None]
    return {
        "reportType": "industry",
        "title": f"ORION Industry Report - {industry}",
        "subtitle": f"Top {len(sections)} names ranked by ORION signal",
        "industry": industry,
        "generatedAt": str(datetime.utcnow()),
        "sections": sections,
        "summary": {
            "count": len(sections),
            "avgScore": round(sum(scores) / len(scores), 1) if scores else None,
            "recommendations": {r: recos.count(r) for r in set(recos)},
        },
    }


def _safe_text(text: str, max_len: int = 500) -> str:
    if not text:
        return ""
    s = str(text).replace("\u2014", "-").replace("\u2013", "-")
    s = "".join(c if ord(c) < 256 else " " for c in s)
    return s[:max_len]


def _fmt_compact(n: Optional[float]) -> str:
    if n is None:
        return "-"
    n = float(n)
    if n >= 1e12:
        return f"${n / 1e12:.2f}T"
    if n >= 1e9:
        return f"${n / 1e9:.2f}B"
    if n >= 1e6:
        return f"${n / 1e6:.2f}M"
    if n >= 1e3:
        return f"${n / 1e3:.2f}K"
    return f"${n:,.0f}"


class OrionReportPDF(FPDF):
    def header(self):
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(14, 116, 144)
        self.cell(0, 6, "ORION / Autonomous Financial Intelligence", ln=True)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(100, 116, 139)
        self.cell(0, 4, datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"), ln=True)
        self.ln(1)

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "I", 7)
        self.set_text_color(120, 120, 120)
        self.cell(0, 6, f"Page {self.page_no()} / {{nb}}  |  Not investment advice", align="C")

    def section_heading(self, label: str):
        self.ln(2)
        self.set_font("Helvetica", "B", 8)
        self.set_text_color(100, 116, 139)
        self.cell(0, 5, _safe_text(label.upper(), 80), ln=True)

    def body_text(self, text: str, size: int = 9):
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "", size)
        self.set_text_color(40, 40, 40)
        self.multi_cell(self.epw, 4.5, _safe_text(text, 900))

    def bullet_block(self, label: str, items: List[str], r: int, g: int, b: int):
        if not items:
            return
        self.section_heading(label)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(71, 85, 105)
        for item in items[:5]:
            self.set_x(self.l_margin)
            self.multi_cell(self.epw, 4, f"  - {_safe_text(item, 320)}")
        self.ln(1)


def report_to_pdf(report: Dict[str, Any]) -> bytes:
    pdf = OrionReportPDF()
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()
    epw = pdf.epw

    # Cover
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 15)
    pdf.set_text_color(15, 23, 42)
    pdf.multi_cell(epw, 8, _safe_text(report.get("title", "ORION Report"), 120))
    pdf.ln(1)

    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(100, 116, 139)
    sub = report.get("subtitle") or ""
    if sub:
        pdf.multi_cell(epw, 5, _safe_text(sub, 200))

    summary = report.get("summary") or {}
    meta_parts = [f"Generated {_safe_text(str(report.get('generatedAt', ''))[:19], 30)} UTC"]
    if summary.get("avgScore") is not None:
        meta_parts.append(f"Avg ORION score {summary['avgScore']}/100")
    rec_map = summary.get("recommendations") or {}
    if rec_map:
        meta_parts.append(
            "Recommendations: " + ", ".join(f"{k}: {v}" for k, v in rec_map.items())
        )
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "", 8)
    pdf.multi_cell(epw, 4, _safe_text(" | ".join(meta_parts), 240))
    pdf.ln(3)

    exec_sum = report.get("executiveSummary") or summary.get("executiveSummary") or ""
    if exec_sum:
        pdf.section_heading("Executive summary")
        pdf.body_text(exec_sum, 10)
        pdf.ln(4)

    sections = report.get("sections") or []
    for i, sec in enumerate(sections, 1):
        if i > 1:
            pdf.add_page()

        memo = sec.get("memo") or {}
        reco = memo.get("recommendation") or "HOLD"
        if reco == "BUY":
            pdf.set_text_color(22, 163, 74)
        elif reco in ("SELL", "AVOID"):
            pdf.set_text_color(220, 38, 38)
        else:
            pdf.set_text_color(202, 138, 4)

        pdf.set_font("Helvetica", "B", 13)
        name = sec.get("name") or sec.get("ticker")
        industry = sec.get("industry") or ""
        subline = f"  {name}" + (f"  |  {industry}" if industry else "")
        pdf.cell(0, 8, _safe_text(f"{i}. {sec.get('ticker')}{subline}", 90), ln=True)

        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(40, 6, _safe_text(reco, 20), ln=True)
        pdf.ln(1)

        # Metrics row
        pdf.set_font("Helvetica", "", 8)
        pdf.set_text_color(60, 60, 60)
        metrics = []
        if sec.get("price") is not None:
            metrics.append(f"Price ${sec['price']:,.2f}")
        if sec.get("changePct") is not None:
            metrics.append(f"Day {sec['changePct']:+.2f}%")
        if sec.get("peRatio") is not None:
            metrics.append(f"P/E {sec['peRatio']:.1f}x")
        if sec.get("marketCap") is not None:
            metrics.append(f"Mkt cap {_fmt_compact(sec['marketCap'])}")
        if sec.get("fiftyTwoWeekLow") is not None and sec.get("fiftyTwoWeekHigh") is not None:
            metrics.append(
                f"52W ${sec['fiftyTwoWeekLow']:,.2f}-${sec['fiftyTwoWeekHigh']:,.2f}"
            )
        if sec.get("rangePct") is not None:
            metrics.append(f"Range pos {sec['rangePct']:.0f}%")
        if sec.get("score") is not None:
            metrics.append(f"ORION {sec['score']:.0f}/100")
        if memo.get("conviction") is not None:
            metrics.append(f"Conviction {memo['conviction']}/10")
        if metrics:
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(epw, 4, _safe_text(" | ".join(metrics), 240))
        pdf.ln(2)

        pdf.section_heading("Investment thesis")
        pdf.body_text(memo.get("thesis", ""))

        if memo.get("keyInsight"):
            pdf.section_heading("Key insight")
            pdf.set_text_color(14, 116, 144)
            pdf.body_text(memo["keyInsight"])

        if memo.get("action"):
            pdf.section_heading("Recommended action")
            pdf.set_text_color(146, 64, 14)
            pdf.body_text(memo["action"])

        pdf.bullet_block("What could work", memo.get("bull_case") or [], 22, 163, 74)
        pdf.bullet_block("What worries us", memo.get("bear_case") or [], 220, 38, 38)
        pdf.bullet_block("Catalysts to watch", memo.get("catalysts") or [], 14, 116, 144)
        pdf.bullet_block("Risks", memo.get("risks") or [], 202, 138, 4)

        news = sec.get("news") or []
        if news:
            pdf.section_heading("Recent headlines")
            pdf.set_font("Helvetica", "", 8)
            pdf.set_text_color(100, 116, 139)
            for n in news[:4]:
                title = _safe_text((n.get("title") or "")[:140], 140)
                source = n.get("source") or ""
                line = f"  - {title}" + (f" ({source})" if source else "")
                pdf.set_x(pdf.l_margin)
                pdf.multi_cell(epw, 4, line)
        pdf.ln(2)

    pdf.add_page()
    pdf.set_font("Helvetica", "I", 7)
    pdf.set_text_color(120, 120, 120)
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(
        epw,
        4,
        "Disclaimer: This report is generated from live public market data and ORION quantitative signals. "
        "It is for informational purposes only and is not investment advice. Past performance does not "
        "guarantee future results. Verify all figures before making investment decisions.",
    )

    out = BytesIO()
    pdf.output(out)
    return out.getvalue()
