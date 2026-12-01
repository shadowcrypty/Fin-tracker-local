"""Mirrors the database to data/portfolio.xlsx after every change, and builds exports.

The transaction log is always written; holdings sheets need prices and are skipped if the provider fails.
A Google Sheets mirror can be added later as another sink with the same build_workbook() data.
"""
import threading
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

import db
import engine

XLSX_PATH = db.DATA_DIR / "portfolio.xlsx"
_lock = threading.Lock()

HEADER_FILL = PatternFill("solid", fgColor="1F2937")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def _sheet(wb, title, headers, rows):
    ws = wb.create_sheet(title[:31])
    ws.append(headers)
    for c in ws[1]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
    for r in rows:
        ws.append(r)
    for i, h in enumerate(headers, 1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows if r[i - 1] is not None] or [8])
        ws.column_dimensions[get_column_letter(i)].width = min(width + 2, 40)
    ws.freeze_panes = "A2"
    return ws


def build_workbook(portfolio_id: int | None = None) -> Workbook:
    wb = Workbook()
    wb.remove(wb.active)
    with db.connect() as conn:
        q = "SELECT * FROM portfolios" + (" WHERE id = ?" if portfolio_id else "") + " ORDER BY id"
        portfolios = conn.execute(q, (portfolio_id,) if portfolio_id else ()).fetchall()

        tx_rows = []
        for p in portfolios:
            for t in engine.load_transactions(conn, p["id"]):
                tx_rows.append([t["id"], p["name"], t["trade_date"], t["type"], t["symbol"], t["market"],
                                t["currency"], t["quantity"], t["price"], t["fee"],
                                round(t["quantity"] * t["price"], 2), t["note"], t["created_at"]])
        _sheet(wb, "İşlemler", ["ID", "Portföy", "Tarih", "Tip", "Sembol", "Piyasa", "Döviz", "Adet",
                                "Fiyat", "Komisyon", "Tutar", "Not", "Kayıt Zamanı"], tx_rows)

        for p in portfolios:
            try:
                h = engine.holdings(conn, p["id"])
            except Exception:
                continue  # no prices right now; the transaction log above is still saved
            rows = [[r["symbol"], r["price"], r["change"], r["change_pct"], r["weight"], r["shares"],
                     r["avg_cost"], r["todays_gain"], r["est_annual_income"], r["total_change"],
                     r["total_change_pct"], r["value"]] for r in h["rows"]]
            t = h["total"]
            rows.append(["TOPLAM", None, None, t["todays_pct"], 100 if rows else None, None, None,
                         t["todays_gain"], t["est_annual_income"], t["total_change"], t["total_change_pct"], t["value"]])
            if t["budget"] is not None:
                blank = [None] * 10
                rows += [["Serbest Bütçe", *blank, t["cash"]], ["Toplam (nakit dahil)", *blank, t["equity"]],
                         ["Bütçe", *blank, t["budget"]]]
            rows = [[round(v, 4) if isinstance(v, float) else v for v in r] for r in rows]
            ws = _sheet(wb, f"Pozisyon - {p['name']}",
                        ["Sembol", "Fiyat", "Değişim", "Değişim %", "Ağırlık %", "Adet", "Ort. Maliyet",
                         "Bugünkü K/Z", "Tahmini Yıllık Temettü", "Toplam K/Z", "Toplam K/Z %", "Değer"], rows)
            for c in ws["A"][1:]:
                if c.value in ("TOPLAM", "Serbest Bütçe", "Toplam (nakit dahil)", "Bütçe"):
                    c.font = Font(bold=True)
    return wb


def sync() -> None:
    """Rewrite data/portfolio.xlsx. Called in a background thread after each change."""
    with _lock:
        wb = build_workbook()
        tmp = XLSX_PATH.with_suffix(".tmp.xlsx")
        wb.save(tmp)
        try:
            tmp.replace(XLSX_PATH)
        except PermissionError:
            # File is open in Excel (Windows locks it); keep the copy next to it.
            tmp.replace(XLSX_PATH.with_name("portfolio.latest.xlsx"))


def sync_async() -> None:
    threading.Thread(target=_safe_sync, daemon=True).start()


def _safe_sync():
    try:
        sync()
    except Exception as e:  # never break the API because of the mirror
        print(f"[excel_sync] {e}")
