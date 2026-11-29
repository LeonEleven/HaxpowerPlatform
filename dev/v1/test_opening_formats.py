"""Site-independent opening workbook and decimal evidence tests."""

from decimal import Decimal, localcontext
from io import BytesIO
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from test_migration_formats import workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps/haxpower_v1"))

from haxpower_v1.opening_inventory import demo, formats as f


class OpeningFormatsTest(TestCase):
    def test_four_real_headers_and_typed_anomalies(self):
        tables = demo.sources(size=24, anomalies=True)
        files = [(key, key + ".xlsx", workbook({key: [f.LEGACY_HEADERS[key], *(
            [entry.get(header) for header in f.LEGACY_HEADERS[key]] for entry in entries
        )]})) for key, entries in tables.items()]
        evidence = f.legacy(files)
        self.assertEqual(set(evidence), set(f.LEGACY_HEADERS))
        rows = list(evidence[f.STOCK].values())
        originals = [f.value(row, "product_no") for row in rows]
        self.assertIn("x" * 300, originals)
        self.assertIn(" 001 ", originals)
        self.assertIn("００１", originals)
        self.assertTrue(any((f.value(row, "unit") or "").endswith("\u2028") for row in rows))
        with self.assertRaisesRegex(f.Error, "OPENING_WORKBOOK_SHEETS"):
            f.legacy(files[:-1])
        with self.assertRaisesRegex(f.Error, "OPENING_WORKBOOK_SHEETS"):
            f.legacy([files[0], *files[1:-1], files[0]])

    def test_blind_template_is_independent_projection(self):
        sentinel = "987654321-reference-private"
        stream = BytesIO()
        with patch.object(f.xlsx, "write", side_effect=lambda output, sheets: output.write(workbook(sheets))):
            f.write_count(stream, "task", "BLIND", [{"note": "=1+1", "old_reference": sentinel, "sku_code": "P000001-001"}])
        with ZipFile(stream) as book:
            self.assertTrue(all(sentinel.encode() not in book.read(member) for member in book.namelist()))
        row, = f.count(("file", "blind.xlsx", stream.getvalue()), "task", "BLIND").values()
        self.assertEqual(f.value(row, "note"), "=1+1")
        self.assertNotIn("old_reference", row["cells"])
        with self.assertRaises(f.Error):
            f.count(("file", "blind.xlsx", stream.getvalue()), "task", "OPEN")
        with self.assertRaisesRegex(f.Error, "OPENING_TEMPLATE_VERSION"):
            f.count(("file", "blind.xlsx", stream.getvalue()), "other", "BLIND")

    def test_exact_tokens_and_forbidden_formulas(self):
        schema = {"Instructions": [("version", "mode", "task"), (f.COUNT, "OPEN", "task")],
                  "Count": [f.count_headers("OPEN"), ["row", "P000001-001"]]}
        schema["Count"][1].extend([None] * (f.COUNT_HEADERS.index("actual") - 2))
        schema["Count"][1].append(("n", "<v>1.234567890123456789e-9</v>"))
        row, = f.count(("file", "open.xlsx", workbook(schema)), "task", "OPEN").values()
        self.assertEqual(f.decimal(row["cells"]["actual"]), Decimal("1.234567890123456789e-9"))
        with localcontext() as context:
            context.prec = 2
            self.assertEqual(f.total(["100000", "100000", "0.000000001"]), "200000.000000001")
            self.assertEqual(f.difference("200000.000000001", "200000"), "0.000000001")
        self.assertIsNone(f.decimal({"kind": "text", "value": "1e100000"}))
        schema["Count"][1][-1] = ("n", "<f>2+2</f><v>4</v>")
        with self.assertRaisesRegex(f.Error, "WORKBOOK_FORMULA"):
            f.count(("file", "open.xlsx", workbook(schema)), "task", "OPEN")
