"""Консольная программа для просмотра и обработки заказов магазина."""

import argparse
import sqlite3
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from data_exchange import export_orders_json, import_orders_json, import_sources
from benchmark import run_benchmark

# Пути к файлам проекта и статусы, разрешённые для заказа.
ROOT = Path(__file__).resolve().parent
DB = ROOT / "store.sqlite3"
STATUSES = ("new", "paid", "processing", "shipped", "delivered", "cancelled")
ALLOWED_STATUS_CHANGES = {
    "new": {"paid", "cancelled"},
    "paid": {"processing", "cancelled"},
    "processing": {"shipped", "cancelled"},
    "shipped": {"delivered"},
    "delivered": set(),
    "cancelled": set(),
}


def connect(path=DB):
    # Включаем проверку внешних ключей для каждого подключения.
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def initialize_if_missing(path=DB):
    # Создаём базу только при первом запуске и загружаем учебные данные.
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = connect(path)
    try:
        with connection:
            connection.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
            connection.executescript((ROOT / "mart.sql").read_text(encoding="utf-8"))
            loaded = import_sources(connection, ROOT / "data", ROOT / "results" / "import_errors.txt")
            connection.executescript((ROOT / "seed.sql").read_text(encoding="utf-8"))
    finally:
        connection.close()
    print(f"Создана демонстрационная база: {path}")
    print(f"Загружено из CSV/JSON: {loaded['loaded_customers']} покупателей, {loaded['loaded_products']} товаров; ошибок: {loaded['errors']}.")


def money(value):
    return f"{value // 100}.{value % 100:02d} руб."


def parse_money(value):
    # Переводим рубли в целые копейки без ошибок округления.
    try:
        amount = Decimal(value)
        cents = amount * 100
        if amount < 0 or cents != cents.to_integral_value():
            raise ValueError
        return int(cents)
    except (InvalidOperation, ValueError):
        raise argparse.ArgumentTypeError("Введите неотрицательную сумму, например 199.90")


def print_table(headers, rows):
    print(" | ".join(headers))
    print("-" * min(110, max(40, sum(len(header) for header in headers) + 3 * len(headers))))
    for row in rows:
        print(" | ".join("—" if value is None else str(value) for value in row))


# Команды просмотра каталога, покупателей и заказов.
def command_products(args):
    with connect(args.db) as db:
        rows = db.execute(
            "SELECT product_id, sku, name, price_cents, stock_qty "
            "FROM products WHERE active=1 ORDER BY name"
        ).fetchall()
    print_table(
        ["ID", "Артикул", "Товар", "Цена", "Остаток"],
        [(r["product_id"], r["sku"], r["name"], money(r["price_cents"]), r["stock_qty"]) for r in rows],
    )


def command_customers(args):
    with connect(args.db) as db:
        rows = db.execute(
            "SELECT customer_id, full_name, email, region FROM customers ORDER BY full_name"
        ).fetchall()
    print_table(
        ["ID", "Покупатель", "Email", "Регион"],
        [(r["customer_id"], r["full_name"], r["email"], r["region"]) for r in rows],
    )


def command_orders(args):
    sql = (
        "SELECT o.order_no,c.full_name,o.ordered_at,o.status,o.total_cents "
        "FROM orders o JOIN customers c ON c.customer_id=o.customer_id"
    )
    values = []
    if args.status:
        sql += " WHERE o.status=?"
        values.append(args.status)
    sql += " ORDER BY o.ordered_at DESC,o.order_id DESC LIMIT ?"
    values.append(args.limit)
    with connect(args.db) as db:
        rows = db.execute(sql, values).fetchall()
    print_table(
        ["Заказ", "Покупатель", "Дата", "Статус", "Сумма"],
        [(r["order_no"], r["full_name"], r["ordered_at"], r["status"], money(r["total_cents"])) for r in rows],
    )


def command_order(args):
    # Карточка заказа и его позиции загружаются отдельными запросами.
    with connect(args.db) as db:
        order = db.execute(
            "SELECT o.*,c.full_name FROM orders o JOIN customers c ON c.customer_id=o.customer_id "
            "WHERE o.order_no=?", (args.order_no,)
        ).fetchone()
        if order is None:
            print("Заказ не найден.")
            return
        print(f"Заказ {order['order_no']} | {order['status']} | {order['ordered_at']}")
        print(f"Покупатель: {order['full_name']} (ID {order['customer_id']})")
        print(f"Регион доставки: {order['shipping_region'] or 'не указан'}")
        print(f"Доставка: {money(order['shipping_cents'])}; всего: {money(order['total_cents'])}")
        items = db.execute(
            "SELECT p.sku,p.name,i.quantity,i.unit_price_cents,i.line_total_cents "
            "FROM order_items i JOIN products p ON p.product_id=i.product_id "
            "WHERE i.order_id=? ORDER BY i.item_id", (order["order_id"],)
        ).fetchall()
        print_table(
            ["Артикул", "Товар", "Кол-во", "Цена", "Сумма"],
            [(r["sku"], r["name"], r["quantity"], money(r["unit_price_cents"]), money(r["line_total_cents"])) for r in items],
        )


def command_search(args):
    pattern = f"%{args.text}%"
    with connect(args.db) as db:
        rows = db.execute(
            "SELECT o.order_no,c.full_name,o.ordered_at,o.status,o.total_cents "
            "FROM orders o JOIN customers c ON c.customer_id=o.customer_id "
            "WHERE o.order_no LIKE ? OR c.full_name LIKE ? "
            "ORDER BY o.ordered_at DESC LIMIT 50", (pattern, pattern)
        ).fetchall()
    print_table(
        ["Заказ", "Покупатель", "Дата", "Статус", "Сумма"],
        [(r["order_no"], r["full_name"], r["ordered_at"], r["status"], money(r["total_cents"])) for r in rows],
    )


def parse_items(value):
    """Преобразует строку product_id:quantity,product_id:quantity."""
    try:
        items = []
        for part in value.split(","):
            product_id, quantity = (int(piece) for piece in part.split(":"))
            if product_id < 1 or quantity < 1:
                raise ValueError
            items.append((product_id, quantity))
        if not items or len({product_id for product_id, _ in items}) != len(items):
            raise ValueError
        return items
    except ValueError:
        raise ValueError("Формат товаров: ID:количество, например 2:1,5:2")


def command_new_order(args):
    items = parse_items(args.items)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        # Заказ, позиции, остатки и история сохраняются одной транзакцией.
        with connect(args.db) as db:
            customer = db.execute(
                "SELECT customer_id FROM customers WHERE customer_id=?", (args.customer,)
            ).fetchone()
            if customer is None:
                print("Покупатель с таким ID не найден. Посмотрите список командой customers.")
                return

            # Проверяем товары и считаем итог до записи заказа.
            prepared = []
            total = args.shipping
            for product_id, quantity in items:
                product = db.execute(
                    "SELECT name,price_cents,stock_qty FROM products WHERE product_id=? AND active=1",
                    (product_id,),
                ).fetchone()
                if product is None:
                    print(f"Товар ID {product_id} не найден или выключен.")
                    return
                if product["stock_qty"] < quantity:
                    print(f"Недостаточно товара «{product['name']}»: остаток {product['stock_qty']}.")
                    return
                prepared.append((product_id, quantity, product["price_cents"]))
                total += quantity * product["price_cents"]

            next_id = db.execute("SELECT COALESCE(MAX(order_id),0)+1 FROM orders").fetchone()[0]
            order_no = f"ORD-{datetime.now():%Y}-{next_id:06d}"
            db.execute(
                "INSERT INTO orders(order_id,order_no,customer_id,ordered_at,status,shipping_region,shipping_cents,total_cents) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (next_id, order_no, args.customer, now, "new", args.region, args.shipping, total),
            )
            # Списываем остатки только при достаточном количестве.
            for product_id, quantity, price in prepared:
                db.execute(
                    "INSERT INTO order_items(order_id,product_id,quantity,unit_price_cents) VALUES(?,?,?,?)",
                    (next_id, product_id, quantity, price),
                )
                updated = db.execute(
                    "UPDATE products SET stock_qty=stock_qty-? WHERE product_id=? AND stock_qty>=?",
                    (quantity, product_id, quantity),
                )
                if updated.rowcount != 1:
                    raise ValueError("Остаток товара изменился; заказ отменён. Попробуйте ещё раз.")
            db.execute(
                "INSERT INTO order_status_history(order_id,old_status,new_status,changed_at,actor,reason) "
                "VALUES(?,?,?,?,?,?)",
                (next_id, None, "new", now, args.actor, "Заказ создан через консоль"),
            )
        print(f"Создан заказ {order_no}. Сумма: {money(total)}. Статус: new.")
    except (sqlite3.IntegrityError, ValueError) as error:
        print(f"Заказ не создан: {error}")


def command_set_status(args):
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        with connect(args.db) as db:
            order = db.execute(
                "SELECT order_id,status FROM orders WHERE order_no=?", (args.order_no,)
            ).fetchone()
            if order is None:
                print("Заказ не найден.")
                return
            old_status = order["status"]
            # Проверяем переход перед обновлением статуса и записью истории.
            if args.status not in ALLOWED_STATUS_CHANGES[old_status]:
                allowed = ", ".join(sorted(ALLOWED_STATUS_CHANGES[old_status])) or "нет (статус завершён)"
                print(f"Нельзя изменить {old_status} на {args.status}. Допустимые статусы: {allowed}.")
                return
            canceled_at = now if args.status == "cancelled" else None
            db.execute(
                "UPDATE orders SET status=?,canceled_at=? WHERE order_id=?",
                (args.status, canceled_at, order["order_id"]),
            )
            db.execute(
                "INSERT INTO order_status_history(order_id,old_status,new_status,changed_at,actor,reason) "
                "VALUES(?,?,?,?,?,?)",
                (order["order_id"], old_status, args.status, now, args.actor, args.reason),
            )
        print(f"Статус заказа {args.order_no}: {old_status} -> {args.status}.")
    except sqlite3.IntegrityError as error:
        print(f"Изменение не сохранено: {error}")


def command_summary(args):
    # Считаем продажи только по статусам, принятым в модели.
    with connect(args.db) as db:
        row = db.execute(
            "SELECT COUNT(*) AS order_count, "
            "SUM(CASE WHEN status='cancelled' THEN 1 ELSE 0 END) AS cancelled, "
            "SUM(CASE WHEN status IN ('paid','processing','shipped','delivered') THEN total_cents ELSE 0 END) AS sales "
            "FROM orders"
        ).fetchone()
        products = db.execute("SELECT COUNT(*) FROM products WHERE active=1").fetchone()[0]
    print(f"Заказов: {row['order_count']}; отменено: {row['cancelled'] or 0}; продаж: {money(row['sales'] or 0)}")
    print(f"Активных товаров в каталоге: {products}")


def command_init(args):
    print(f"База готова: {args.db}")


def command_import_data(args):
    # Импорт выполняется в data_exchange.py.
    with connect(args.db) as db:
        result = import_sources(db, ROOT / "data", ROOT / "results" / "import_errors.txt")
    print(
        f"Импорт завершён: {result['loaded_customers']} записей покупателей, "
        f"{result['loaded_products']} товаров; ошибочных записей: {result['errors']}."
    )
    if result["errors"]:
        print("Подробности сохранены в results/import_errors.txt.")


def command_export_json(args):
    # Выгружаем заказы вместе со связанными записями.
    with connect(args.db) as db:
        count = export_orders_json(db, args.output, args.limit)
    print(f"Выгружено заказов: {count}. Файл: {args.output}")


def command_import_json(args):
    with connect(args.db) as db:
        count = import_orders_json(db, args.input)
    print(f"Загружено из JSON заказов: {count}.")


def command_benchmark(args):
    # Замеры выполняются отдельно в benchmark.py.
    result = run_benchmark(args.rows, 7, ROOT / "results" / "index_benchmark.txt")
    print(result["text"], end="")


def build_parser():
    # Здесь перечислены команды и их параметры для консоли.
    parser = argparse.ArgumentParser(
        description="Консольное управление заказами интернет-магазина",
        epilog="Пример создания: python app.py new-order --customer 3 --items 2:1,5:2 --region Москва --shipping 199.90",
    )
    parser.add_argument("--db", type=Path, default=DB, help="путь к файлу SQLite")
    commands = parser.add_subparsers(dest="command", required=True)

    p = commands.add_parser("init", help="создать учебную базу, если её ещё нет")
    p.set_defaults(func=command_init)
    p = commands.add_parser("products", help="показать активный каталог и остатки")
    p.set_defaults(func=command_products)
    p = commands.add_parser("customers", help="показать покупателей и их ID")
    p.set_defaults(func=command_customers)
    p = commands.add_parser("orders", help="список последних заказов")
    p.add_argument("--status", choices=STATUSES, help="фильтр по статусу")
    p.add_argument("--limit", type=int, default=20, help="сколько заказов показать (по умолчанию 20)")
    p.set_defaults(func=command_orders)
    p = commands.add_parser("order", help="подробности заказа и его позиции")
    p.add_argument("order_no")
    p.set_defaults(func=command_order)
    p = commands.add_parser("search", help="поиск по номеру заказа или имени покупателя")
    p.add_argument("text")
    p.set_defaults(func=command_search)
    p = commands.add_parser("new-order", help="создать заказ и списать товары со склада")
    p.add_argument("--customer", type=int, required=True, help="ID покупателя из команды customers")
    p.add_argument("--items", required=True, help="список ID:количество через запятую, например 2:1,5:2")
    p.add_argument("--region", default=None, help="регион доставки")
    p.add_argument("--shipping", type=parse_money, default=0, help="стоимость доставки в рублях")
    p.add_argument("--actor", default="оператор", help="кто оформляет заказ")
    p.set_defaults(func=command_new_order)
    p = commands.add_parser("set-status", help="изменить статус с проверкой допустимого перехода")
    p.add_argument("order_no")
    p.add_argument("status", choices=STATUSES)
    p.add_argument("--actor", default="оператор")
    p.add_argument("--reason", default="Изменение через консоль")
    p.set_defaults(func=command_set_status)
    p = commands.add_parser("summary", help="показать сводку по заказам и продажам")
    p.set_defaults(func=command_summary)
    p = commands.add_parser("import-data", help="загрузить покупателей из CSV и каталог из JSON")
    p.set_defaults(func=command_import_data)
    p = commands.add_parser("export-json", help="выгрузить заказы и связанные данные в JSON")
    p.add_argument("--output", type=Path, default=ROOT / "results" / "orders_export.json")
    p.add_argument("--limit", type=int, help="необязательное ограничение числа заказов")
    p.set_defaults(func=command_export_json)
    p = commands.add_parser("import-json", help="загрузить заказы из ранее созданного JSON")
    p.add_argument("input", type=Path)
    p.set_defaults(func=command_import_json)
    p = commands.add_parser("benchmark", help="сравнить SQL-план и время запроса с индексом и без")
    p.add_argument("--rows", type=int, default=50_000, help="число синтетических строк, по умолчанию 50000")
    p.set_defaults(func=command_benchmark)
    return parser


def main(argv=None):
    # Разбираем аргументы и запускаем выбранную команду.
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "orders" and args.limit < 1:
        parser.error("--limit должен быть положительным числом")
    if args.command == "export-json" and args.limit is not None and args.limit < 1:
        parser.error("--limit должен быть положительным числом")
    if args.command == "benchmark" and args.rows < 1:
        parser.error("--rows должен быть положительным числом")
    initialize_if_missing(args.db)
    try:
        args.func(args)
    except sqlite3.Error as error:
        print(f"Ошибка базы данных: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
