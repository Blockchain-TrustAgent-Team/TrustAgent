import io
import unittest
from zipfile import ZipFile

from openpyxl import Workbook

from ai.org2_agents.sales import DataError, MAX_SAFE, analyze, clean, cleaned_csv, read_table
from shared.config import ROOT

HEADER = "record_id,date,region,product,quantity,amount\n"


def rows(*values):
    return read_table((HEADER + "\n".join(values)).encode(), "input.csv")


class SalesTests(unittest.TestCase):
    def test_both_repository_samples(self):
        results = []
        for extension in ("csv", "xlsx"):
            path = ROOT / "datasets" / "sales" / ("sales." + extension)
            before = path.read_bytes()
            cleaned, log = clean(read_table(before, path.name))
            self.assertEqual((log["input_rows"], log["valid_rows"], log["excluded_rows"]), (5, 4, 1))
            self.assertEqual(log["reason_counts"], {"EXACT_DUPLICATE": 1})
            result = analyze(read_table(cleaned_csv(cleaned), "cleaned.csv"))
            self.assertEqual(result["total_fen"], 45000)
            self.assertEqual(result["monthly"], [{"month": "2025-01", "amount_fen": 18000}, {"month": "2025-02", "amount_fen": 27000}])
            self.assertEqual(result["regions"], [{"region": "华东", "amount_fen": 31000}, {"region": "华南", "amount_fen": 14000}])
            self.assertEqual(result["top_products"], [{"product": "B", "quantity": 4}, {"product": "A", "quantity": 3}])
            self.assertEqual(path.read_bytes(), before)
            results.append(result)
        self.assertEqual(*results)

    def test_conflict_quarantines_all_including_duplicate_and_invalid(self):
        data = rows("1,2025-01-01,R,A,1,1.00", "1,2025-01-01,R,A,1,1.00", "1,broken,R,A,1,2.00", "2,2025-01-01,R,B,2,3.00")
        valid, log = clean(data)
        self.assertEqual([x["record_id"] for x in valid], ["2"])
        self.assertEqual(log["reason_counts"], {"ID_CONFLICT": 3})
        self.assertEqual([x["row_number"] for x in log["changes"]], [2, 3, 4])

    def test_invalid_values_quarantined(self):
        for value in ("2025-02-29,R,A,1,1.00", "2025-01-01,R,A,0,1.00", "2025-01-01,R,A,1.5,1.00",
                      "2025-01-01,R,A,1,NaN", "2025-01-01,R,A,1,-1", "2025-01-01,R,A,1,1.001",
                      "2025-01-01,R,=SUM(A1),1,1.00", "2025-01-01,,A,1,1.00", "2025-01-01,R,A,1,1.00,extra"):
            with self.subTest(value=value):
                valid, log = clean(rows("1," + value))
                self.assertEqual(valid, [])
                self.assertEqual(log["excluded_rows"], 1)

    def test_money_exact_and_ties_sorted(self):
        result = analyze(rows("1,2025-02-01,R,B,1,0.10", "2,2025-01-01,R,A,1,0.20"))
        self.assertEqual(result["total_fen"], 30)
        self.assertEqual([x["product"] for x in result["top_products"]], ["A", "B"])

    def test_analysis_rejects_dirty_input(self):
        with self.assertRaises(DataError):
            analyze(rows("1,2025-01-01,R,A,1,1.00", "1,2025-01-01,R,A,1,1.00"))

    def test_overflow_rejected(self):
        with self.assertRaises(DataError):
            analyze(rows(f"1,2025-01-01,R,A,{MAX_SAFE},1.00", "2,2025-01-01,R,A,1,1.00"))

    def test_headers_formats_and_empty(self):
        for content, name in ((b"", "a.csv"), (b"date,date", "a.csv"), (b"a,b", "a.csv"),
                              (b"invalid", "a.xlsx"), (b"input", "a.xls")):
            with self.subTest(name=name, content=content), self.assertRaises(DataError):
                read_table(content, name)
        self.assertEqual(analyze(rows())["total_fen"], 0)

    def test_excel_formula_is_not_executed_and_multiple_sheets_rejected(self):
        book = Workbook()
        book.active.append(HEADER.strip().split(","))
        book.active.append(["1", "2025-01-01", "R", "A", 1, "=1+1"])
        stream = io.BytesIO()
        book.save(stream)
        valid, log = clean(read_table(stream.getvalue(), "file.xlsx"))
        self.assertEqual(valid, [])
        self.assertEqual(log["excluded_rows"], 1)
        book.create_sheet("extra")
        stream = io.BytesIO()
        book.save(stream)
        book.close()
        with self.assertRaises(DataError):
            read_table(stream.getvalue(), "file.xlsx")

    def test_excel_external_links_rejected(self):
        stream = io.BytesIO()
        with ZipFile(stream, "w") as archive:
            archive.writestr("xl/externalLinks/link.xml", "<link/>")
        with self.assertRaises(DataError):
            read_table(stream.getvalue(), "file.xlsx")


if __name__ == "__main__":
    unittest.main()
