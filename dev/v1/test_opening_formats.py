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

from haxpower_v1.opening_inventory import demo, formats as f, grouping

REVISION = "a" * 32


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
            f.write_count(stream, "task", "BLIND", [{"note": "=1+1", "old_reference": sentinel, "sku_code": "P000001-001"}], revision=REVISION)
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
        schema = {"Instructions": [("version", "mode", "task", "revision"), (f.COUNT, "OPEN", "task", REVISION)],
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

    def test_archived_v1_requires_explicit_mode_and_v2_classifies_values(self):
        previous = {"Instructions": [("version", "mode", "task"), (f.COUNT_V1, "OPEN", "task")],
                    "Count": [f.count_headers("OPEN", archived_v1=True), ["row", "P000001-001", "old-code"]]}
        old = ("file", "old.xlsx", workbook(previous))
        with self.assertRaisesRegex(f.Error, "OPENING_TEMPLATE_VERSION"):
            f.read_count(old, "task", "OPEN")
        revision, rows = f.read_count(old, "task", "OPEN", archived_v1=True)
        self.assertIsNone(revision)
        self.assertEqual(f.count_product_fields(rows), ["legacy_sku_code"])
        row = dict(sku_code="P000001-001", attributes="{}", legacy_spec_code="old-spec")
        entries = [f.count_headers("BLIND"), [row.get(key) for key in f.count_headers("BLIND")]]
        new = workbook({"Instructions": [("version", "mode", "task", "revision"),
                                         (f.COUNT, "BLIND", "task", REVISION)], "Count": entries})
        base, rows = f.read_count(("file", "new.xlsx", new), "task", "BLIND")
        self.assertEqual(base, REVISION)
        self.assertEqual(f.count_product_fields(rows), ["attributes", "legacy_spec_code"])


class NativeGroupingTest(TestCase):
    def setUp(self):
        self.positions = {"A": ["W", "folder", "leaf A"], "B": ["W", "folder", "leaf B"]}
        self.items = {"P": {"item": "item P"}, "Q": {"item": "item Q"}}

    @staticmethod
    def bucket(sku, leaf, total, *quantities):
        return dict(sku=sku, location=leaf, warehouse="W", total=total,
                    lines=[dict(row_key=str(index), actual=quantity)
                           for index, quantity in enumerate(quantities)])

    def test_keep_batch_buckets_and_original_count_lines_together(self):
        buckets = {
            "real": self.bucket("P", "A", "110001", "60000", "50001"),
            "no_batch": self.bucket("P", "A", "3", "3"),
            "zero": self.bucket("P", "A", "0", "0"),
            "another_leaf": self.bucket("P", "B", "1", "1"),
            "another_item": self.bucket("Q", "A", "1", "1"),
        }
        with patch.object(grouping, "MAX_LINES", 3):
            first = grouping.native_groups(buckets, self.positions, self.items)
            second = grouping.native_groups(dict(reversed(list(buckets.items()))), self.positions, self.items)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 2)
        units = [unit for group in first.values() for unit in group["units"]]
        self.assertEqual(len(units), 3)
        shared = next(unit for unit in units if (unit["item"], unit["leaf"]) == ("item P", "leaf A"))
        self.assertEqual(shared["buckets"], ["no_batch", "real"])
        self.assertEqual(shared["lines"], [["no_batch", "0"], ["real", "0"], ["real", "1"]])

    def test_indivisible_native_pair_over_capacity_blocks(self):
        buckets = {key: self.bucket("P", "A", "1", "1") for key in ("one", "two")}
        with patch.object(grouping, "MAX_LINES", 1), self.assertRaisesRegex(f.Error, grouping.CAPACITY):
            grouping.native_groups(buckets, self.positions, self.items)

    def test_legacy_groups_must_also_have_disjoint_native_pairs(self):
        data = dict(
            positions=self.positions, configuration={"items": self.items},
            buckets={key: self.bucket("P", "A", "1", "1") for key in ("one", "two")},
            groups={key: {"buckets": [key], "lines": [[key, "0"]]} for key in ("one", "two")},
        )
        with self.assertRaisesRegex(f.Error, "OPENING_EXECUTION_NATIVE_PAIR_SPLIT"):
            grouping.check_legacy(data)
        with patch.object(grouping, "MAX_LINES", 0), self.assertRaisesRegex(f.Error, grouping.CAPACITY):
            grouping.check_legacy(data)
