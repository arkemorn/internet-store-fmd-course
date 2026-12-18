"""Небольшие проверки схемы и SQL на копии демонстрационной базы."""

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stdout
from io import StringIO

from app import initialize_if_missing
from benchmark import run_benchmark
from data_exchange import export_orders_json, import_orders_json, import_sources

ROOT = Path(__file__).resolve().parent


class DatabaseTests(unittest.TestCase):
    # Все проверки начинают с чистой базы и работают с отдельной копией.
    @classmethod
    def setUpClass(cls):
        cls.baseline = tempfile.TemporaryDirectory()
        cls.baseline_path = Path(cls.baseline.name) / "baseline.sqlite3"
        with redirect_stdout(StringIO()):
            initialize_if_missing(cls.baseline_path)

    @classmethod
    def tearDownClass(cls):
        cls.baseline.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "test.sqlite3"
        shutil.copy2(self.baseline_path, self.path)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_operational_tables_exist(self):
        names = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"customers", "products", "orders", "order_items", "shipments"} <= names)

    def test_duplicate_email_is_rejected(self):
        email = self.db.execute("SELECT email FROM customers WHERE email IS NOT NULL LIMIT 1").fetchone()[0]
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO customers(customer_id,source_customer_key,full_name,email,created_at) "
                "VALUES(9001,'TEST-DUP','Тест',?, '2026-01-01')", (email,)
            )

    def test_unknown_category_is_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO products(product_id,sku,name,category_id,price_cents) "
                "VALUES(9001,'TEST-FK','Тест',99999,100)"
            )

    def test_nonpositive_quantity_is_rejected(self):
        order_id = self.db.execute("SELECT order_id FROM orders LIMIT 1").fetchone()[0]
        product_id = self.db.execute("SELECT product_id FROM products LIMIT 1").fetchone()[0]
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO order_items(order_id,product_id,quantity,unit_price_cents) VALUES(?,?,0,100)",
                (order_id, product_id),
            )

    def test_left_join_keeps_orders_without_shipment(self):
        rows = self.db.execute(
            "SELECT o.order_id,s.shipment_id FROM orders o LEFT JOIN shipments s ON s.order_id=o.order_id "
            "WHERE s.shipment_id IS NULL"
        ).fetchall()
        self.assertTrue(rows)
        self.assertTrue(all(shipment_id is None for _, shipment_id in rows))

    def test_empty_date_filter_returns_no_rows(self):
        rows = self.db.execute(
            "SELECT order_id FROM orders WHERE ordered_at>=? AND ordered_at<?",
            ("1900-01-01", "1900-02-01"),
        ).fetchall()
        self.assertEqual(rows, [])

    def test_parameterized_amount_filter(self):
        rows = self.db.execute("SELECT total_cents FROM orders WHERE total_cents>=?", (10**12,)).fetchall()
        self.assertEqual(rows, [])

    def test_transaction_rolls_back_after_error(self):
        customer_id, old_region = self.db.execute(
            "SELECT customer_id,region FROM customers LIMIT 1"
        ).fetchone()
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db:
                self.db.execute("UPDATE customers SET region='TEMP' WHERE customer_id=?", (customer_id,))
                self.db.execute(
                    "INSERT INTO products(product_id,sku,name,category_id,price_cents) "
                    "VALUES(9002,'TEST-ROLLBACK','Тест',99999,100)"
                )
        new_region = self.db.execute(
            "SELECT region FROM customers WHERE customer_id=?", (customer_id,)
        ).fetchone()[0]
        self.assertEqual(new_region, old_region)

    def test_repeated_select_has_same_result(self):
        sql = "SELECT order_no,status,total_cents FROM orders ORDER BY order_id"
        first = self.db.execute(sql).fetchall()
        second = self.db.execute(sql).fetchall()
        self.assertEqual(first, second)

    # Проверки аналитики и обмена данными.
    def test_analytic_fact_count_matches_orders(self):
        order_count = self.db.execute("SELECT count(*) FROM orders").fetchone()[0]
        fact_count = self.db.execute("SELECT count(*) FROM fact_orders").fetchone()[0]
        self.assertEqual(fact_count, order_count)

    def test_csv_json_import_is_repeatable_and_logs_bad_rows(self):
        before = (
            self.db.execute("SELECT count(*) FROM customers").fetchone()[0],
            self.db.execute("SELECT count(*) FROM products").fetchone()[0],
        )
        error_file = Path(self.temp.name) / "import_errors.txt"
        first = import_sources(self.db, ROOT / "data", error_file)
        after_first = (
            self.db.execute("SELECT count(*) FROM customers").fetchone()[0],
            self.db.execute("SELECT count(*) FROM products").fetchone()[0],
        )
        second = import_sources(self.db, ROOT / "data", error_file)
        after_second = (
            self.db.execute("SELECT count(*) FROM customers").fetchone()[0],
            self.db.execute("SELECT count(*) FROM products").fetchone()[0],
        )
        self.assertEqual(before, after_first)
        self.assertEqual(after_first, after_second)
        self.assertEqual(first["errors"], 4)
        self.assertEqual(second["errors"], 4)
        self.assertEqual(len(error_file.read_text(encoding="utf-8").splitlines()), 4)

    def test_json_export_round_trip_preserves_records_types_and_missing_values(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            export_file = directory / "orders_export.json"
            export_orders_json(self.db, export_file)
            import json
            payload = json.loads(export_file.read_text(encoding="utf-8"))

            target = sqlite3.connect(":memory:")
            target.row_factory = sqlite3.Row
            target.execute("PRAGMA foreign_keys=ON")
            target.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
            target.executescript((ROOT / "mart.sql").read_text(encoding="utf-8"))
            import_sources(target, ROOT / "data", directory / "target_import_errors.txt")
            restored = import_orders_json(target, export_file)

            self.assertEqual(restored, 45)
            for table in ("orders", "order_items", "payments", "shipments", "order_status_history"):
                expected = self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                actual = target.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                self.assertEqual(actual, expected, table)
            self.assertIsInstance(payload["orders"][0]["total_cents"], int)
            self.assertTrue(any(order["shipment"] is None for order in payload["orders"]))
            self.assertEqual(target.execute("PRAGMA foreign_key_check").fetchall(), [])
            target.close()

    def test_fresh_database_is_built_from_schema_sources_and_sql_seed(self):
        path = Path(self.temp.name) / "fresh.sqlite3"
        with redirect_stdout(StringIO()):
            initialize_if_missing(path)
        fresh = sqlite3.connect(path)
        self.assertEqual(fresh.execute("SELECT count(*) FROM customers").fetchone()[0], 25)
        self.assertEqual(fresh.execute("SELECT count(*) FROM products").fetchone()[0], 16)
        self.assertEqual(fresh.execute("SELECT count(*) FROM orders").fetchone()[0], 45)
        self.assertEqual(fresh.execute("SELECT count(*) FROM fact_orders").fetchone()[0], 45)
        self.assertEqual(fresh.execute("PRAGMA foreign_key_check").fetchall(), [])
        fresh.close()

    # Проверяем индекс и подготовку учебных SQL-запросов.
    def test_index_experiment_keeps_same_rows_and_uses_index(self):
        result = run_benchmark(row_count=10_000, repeats=3)
        self.assertTrue(result["same_results"])
        self.assertEqual(result["result_rows"], 3)
        self.assertIn("idx_bench_customer_date", result["after_plan"])

    def test_all_twelve_sql_operations_prepare(self):
        text = (ROOT / "queries.sql").read_text(encoding="utf-8")
        queries = {}
        number = None
        lines = []
        for line in text.splitlines():
            if line.startswith("-- Q"):
                if number is not None:
                    queries[number] = "\n".join(lines).strip()
                number = int(line.split(":", 1)[0].split()[1][1:])
                lines = []
            elif number is not None and not line.startswith("--"):
                lines.append(line)
        queries[number] = "\n".join(lines).strip()
        self.assertEqual(sorted(queries), list(range(1, 13)))
        order_no, order_id, status = self.db.execute(
            "SELECT order_no,order_id,status FROM orders LIMIT 1"
        ).fetchone()
        shipment_id = self.db.execute("SELECT shipment_id FROM shipments LIMIT 1").fetchone()[0]
        parameters = {
            1: ("1900-01-01", "1901-01-01"),
            2: (0,),
            4: (order_no,),
            11: (status, None, order_id, status),
            12: ("2026-01-01", shipment_id),
        }
        for number, sql in queries.items():
            with self.subTest(query=number):
                self.db.execute("EXPLAIN " + sql, parameters.get(number, ())).fetchall()


if __name__ == "__main__":
    unittest.main()
