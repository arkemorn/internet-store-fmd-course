"""Сравнивает один SQL-запрос до и после индекса без внешних пакетов."""

import sqlite3
import statistics
import time
from datetime import date, timedelta
from pathlib import Path


# Один и тот же запрос используется до и после создания индекса.
QUERY = (
    "SELECT order_id,ordered_at,total_cents FROM bench_orders "
    "WHERE customer_id=? AND ordered_at>=? AND ordered_at<? "
    "ORDER BY ordered_at,order_id"
)
PARAMETERS = (42, "2026-01-10", "2026-01-13")


def run_benchmark(row_count=50_000, repeats=7, output_path=None):
    if row_count < 1 or repeats < 1:
        raise ValueError("Число строк и повторов должно быть положительным")
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE bench_orders(order_id INTEGER PRIMARY KEY,customer_id INTEGER NOT NULL,ordered_at TEXT NOT NULL,total_cents INTEGER NOT NULL)")
    # Генерируем отдельные данные для эксперимента в памяти.
    start = date(2026, 1, 1)
    records = []
    for order_id in range(1, row_count + 1):
        customer_id = (order_id - 1) % 500
        customer_order = (order_id - 1) // 500
        ordered_at = (start + timedelta(days=customer_order % 31)).isoformat()
        records.append((order_id, customer_id, ordered_at, (order_id * 173) % 250_000))
    db.executemany("INSERT INTO bench_orders VALUES(?,?,?,?)", records)

    # Сначала прогрев, затем замеры и медиана времени.
    def measure():
        warmup = db.execute(QUERY, PARAMETERS).fetchall()
        timings = []
        result = warmup
        for _ in range(repeats):
            before = time.perf_counter_ns()
            result = db.execute(QUERY, PARAMETERS).fetchall()
            timings.append((time.perf_counter_ns() - before) / 1_000_000)
        plan = "; ".join(str(row[3]) for row in db.execute("EXPLAIN QUERY PLAN " + QUERY, PARAMETERS))
        return result, statistics.median(timings), plan

    # Сравниваем планы и результаты до и после индекса.
    before_rows, before_ms, before_plan = measure()
    db.execute("CREATE INDEX idx_bench_customer_date ON bench_orders(customer_id,ordered_at)")
    after_rows, after_ms, after_plan = measure()
    if before_rows != after_rows:
        raise AssertionError("Результат до и после индекса различается")
    text = (
        f"rows={row_count}; repeats={repeats}; result_rows={len(before_rows)}\n"
        f"Без индекса: median_ms={before_ms:.4f}; plan={before_plan}\n"
        f"С индексом: median_ms={after_ms:.4f}; plan={after_plan}\n"
        "Результаты запроса до и после индекса совпадают.\n"
    )
    if output_path is not None:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(text, encoding="utf-8")
    db.close()
    return {
        "rows": row_count,
        "repeats": repeats,
        "result_rows": len(before_rows),
        "before_ms": before_ms,
        "before_plan": before_plan,
        "after_ms": after_ms,
        "after_plan": after_plan,
        "same_results": True,
        "text": text,
    }
