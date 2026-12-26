import csv
import os
import tempfile
import unittest

from daily_crypto_report import _etf_status_from_evidence, _first_etf_session_on_or_before, _parse_utc_day, _rolling_etf_total, build_closed_swing_zones, render_chuoi_ngay_readme, render_markdown, validate_chuoi_ngay_rows, validate_gia_lich_su_rows


class ChuoiNgayCsvValidationTests(unittest.TestCase):
    def test_repeated_rows_are_rejected(self):
        row = {"ngay_nen": "2026-12-24", "btc_low": 90.0, "btc_close": 100.0, "btc_high": 110.0}
        errors = validate_chuoi_ngay_rows([row, dict(row)])
        self.assertTrue(any(error["reason"] == "duplicate" for error in errors))

    def test_missing_sources_remain_valid_empty_cells(self):
        row = {"ngay_nen": "2026-11-10", "nguon_ohlc": "binance_api"}
        self.assertEqual(validate_chuoi_ngay_rows([row]), [])

    def test_signed_flow_values_are_allowed(self):
        row = {
            "ngay_nen": "2026-12-24", "btc_low": 90.0, "btc_close": 100.0, "btc_high": 110.0,
            "etf_ngay": -2.0, "etf_5d": -3.0, "etf_10d": -4.0, "etf_20d": -5.0,
            "stablecoin_7d_pct": -1.0, "funding_7d_pct_8h": -0.01,
        }
        self.assertEqual(validate_chuoi_ngay_rows([row]), [])

    def test_etf_holiday_keeps_all_etf_fields_empty(self):
        etf = {"sessions": [
            {"date": "2026-12-24", "total_musd": 281.7, "is_partial": False},
            {"date": "2026-12-23", "total_musd": 19.8, "is_partial": False},
        ]}
        session, sessions = _first_etf_session_on_or_before(etf, "2026-12-26")
        self.assertEqual(session["date"], "2026-12-24")
        self.assertNotEqual(session["date"], "2026-12-26")
        self.assertIsNone(_rolling_etf_total(sessions, 5))

    def test_etf_values_preserve_musd_and_funding_stays_per_8h(self):
        sessions = [{"date": "2026-12-24", "total_musd": 1_000.0} for _ in range(5)]
        self.assertEqual(_rolling_etf_total(sessions, 5), 5_000.0)
        row = {"ngay_nen": "2026-12-24", "funding_7d_pct_8h": 0.00647124}
        self.assertEqual(validate_chuoi_ngay_rows([row]), [])
        self.assertNotEqual(row["funding_7d_pct_8h"], 0.00647124 * 3 * 365)

    def test_etf_status_is_derived_from_source_and_later_evidence(self):
        source_etf = {"status": "available"}
        complete = {"date": "2026-11-12", "total_musd": -47.7, "funds_musd": {"IBIT": 0.0}, "total_matches_fund_sum": True}
        revised = {"date": "2026-11-12", "total_musd": -284.1, "funds_musd": {"IBIT": -203.8}}
        incomplete = {"date": "2026-12-14", "total_musd": -289.0, "funds_musd": {"ARKB": 0.0}, "missing_fund_cells": ["ARKB"], "total_matches_fund_sum": True}
        self.assertEqual(_etf_status_from_evidence(source_etf, complete, [revised]), "so_duoc_sua_sau")
        self.assertEqual(_etf_status_from_evidence(source_etf, incomplete, [{"date": "2026-12-14", "total_musd": -293.2, "funds_musd": {"ARKB": -4.2}, "missing_fund_cells": []}]), "thieu_quy_cap_nhat_sau")
        self.assertEqual(_etf_status_from_evidence(source_etf, complete, []), "du_quy")
        self.assertEqual(_etf_status_from_evidence({"status": "unavailable"}, None, []), "khong_ro")

    def test_etf_format_only_change_remains_complete(self):
        source_etf = {"status": "available"}
        source = {"date": "2026-11-04", "total_musd": 74.6, "funds_musd": {"ARKB": -19.9, "IBIT": 0.0}, "total_matches_fund_sum": True}
        later = {"date": "2026-11-04", "total_musd": 74.6, "funds_musd": {"TBIT": -19.9, "IBIT": 0.0}}
        self.assertEqual(_etf_status_from_evidence(source_etf, source, [later]), "du_quy")

    def test_readme_documents_etf_incomplete_days_and_git_blob_names(self):
        readme = render_chuoi_ngay_readme()
        self.assertIn("2026-11-12", readme)
        self.assertIn("2026-12-14", readme)
        self.assertIn("2026-11-03", readme)
        self.assertIn("2026-12-13", readme)
        self.assertIn("report_git_blob_sha1", readme)
        self.assertIn("không tạo report/evidence bù", readme)

    def test_oi_btc_is_validated_as_a_nonnegative_btc_quantity(self):
        valid = {"ngay_nen": "2026-12-24", "oi_btc": 114393.835}
        invalid = {"ngay_nen": "2026-12-25", "oi_btc": -5626495092.63}
        self.assertEqual(validate_chuoi_ngay_rows([valid]), [])
        self.assertTrue(any(error["column"] == "oi_btc" for error in validate_chuoi_ngay_rows([invalid])))

    def test_ohlc_order_is_enforced(self):
        row = {"ngay_nen": "2026-12-24", "btc_low": 101.0, "btc_close": 100.0, "btc_high": 110.0}
        self.assertTrue(any(error["reason"] == "ohlc_order" for error in validate_chuoi_ngay_rows([row])))

    def test_macro_observation_day_uses_evidence_date_not_candle_day(self):
        self.assertEqual(_parse_utc_day("2026-12-24T19:59:54+00:00"), "2026-12-24")
        self.assertEqual(_parse_utc_day("2026-12-23"), "2026-12-23")
        self.assertIsNone(_parse_utc_day(None))

    def test_price_history_rejects_duplicate_or_invalid_ohlc(self):
        row = {"ngay_nen": "2026-01-01", "symbol": "BTCUSDT", "open": 100.0, "high": 110.0, "low": 90.0, "close": 105.0, "volume": 1.0}
        self.assertEqual(validate_gia_lich_su_rows([row]), [])
        self.assertTrue(any(error["reason"] == "duplicate" for error in validate_gia_lich_su_rows([row, dict(row)])))
        self.assertTrue(any(error["reason"] == "ohlc_order" for error in validate_gia_lich_su_rows([{**row, "close": 120.0}])))

    def test_closed_swing_zones_confirm_after_seven_later_candles(self):
        rows = []
        for index in range(22):
            rows.append({"ngay_nen": f"2026-01-{index + 1:02d}", "symbol": "BTCUSDT", "open": 100, "high": 110 if index == 7 else 105, "low": 90 if index == 7 else 95, "close": 100, "volume": 1})
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False) as handle:
            writer = csv.DictWriter(handle, fieldnames=["ngay_nen", "symbol", "open", "high", "low", "close", "volume"])
            writer.writeheader()
            writer.writerows(rows)
            path = handle.name
        try:
            zones = build_closed_swing_zones(path, ("BTCUSDT",))
        finally:
            os.unlink(path)
        self.assertEqual(zones["status"], "available")
        self.assertEqual(zones["symbols"]["BTCUSDT"]["ho_tro"][0]["ngay_hinh_thanh"], "2026-01-08")
        self.assertEqual(zones["symbols"]["BTCUSDT"]["khang_cu"][0]["ngay_hinh_thanh"], "2026-01-08")

    def test_support_resistance_section_is_rendered_as_measurement_only(self):
        zones = {"status": "available", "symbols": {"BTCUSDT": {"status": "available", "gia_dong_cua": 100.0, "ngay_nen_dong": "2026-01-01", "ho_tro": [{"gia_thap": 95.0, "gia_cao": 95.0, "ngay_hinh_thanh": "2025-12-01", "khoang_cach_voi_close_pct": -5.0}], "khang_cu": [{"gia_thap": 105.0, "gia_cao": 105.0, "ngay_hinh_thanh": "2025-12-02", "khoang_cach_voi_close_pct": 5.0}]}, "ETHUSDT": {"status": "unavailable", "reason": "missing"}}}
        markdown = render_markdown({"summary": {}, "markets": {}, "ho_tro_khang_cu": zones})
        self.assertIn("Hỗ trợ / Kháng cự", markdown)
        self.assertIn("hình thành 2025-12-01", markdown)
        section = markdown.split("### Hỗ trợ / Kháng cự", 1)[1].split("- **Cross-check kỹ thuật:**", 1)[0]
        self.assertNotIn("mua/bán", section)


if __name__ == "__main__":
    unittest.main()