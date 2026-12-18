"""Импорт локальных CSV/JSON-источников и JSON-обмен заказами."""

import csv
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


def _date_ok(value):
    datetime.fromisoformat(value.replace("Z", "+00:00"))


def import_sources(db, data_dir, error_path):
    """Загружает CSV покупателей и JSON-каталог с построчной изоляцией ошибок."""
    data_dir = Path(data_dir)
    errors = []
    counts = {"customers": 0, "products": 0}

    # Отдельная точка сохранения позволяет пропустить ошибочную запись.
    def run_row(source, line_no, key, operation):
        savepoint = "source_row"
        db.execute(f"SAVEPOINT {savepoint}")
        try:
            operation()
            db.execute(f"RELEASE {savepoint}")
            counts[source] += 1
        except Exception as error:
            db.execute(f"ROLLBACK TO {savepoint}")
            db.execute(f"RELEASE {savepoint}")
            errors.append(f"{source}; запись {line_no}; ключ={key or '—'}; {error}")

    # Покупатели поступают из CSV. По коду покупателя обновляем существующую запись.
    with (data_dir / "customers.csv").open(encoding="utf-8-sig", newline="") as stream:
        for line_no, row in enumerate(csv.DictReader(stream), start=2):
            key = (row.get("customer_code") or "").strip()

            def insert_customer(row=row, key=key):
                customer_id = int(row["customer_id"])
                name = (row.get("full_name") or "").strip()
                created = (row.get("created") or "").strip()
                if customer_id < 1 or not key or not name or not created:
                    raise ValueError("обязательное поле пусто или ID не положительный")
                _date_ok(created)
                email = (row.get("email") or "").strip() or None
                region = (row.get("area") or "").strip() or None
                db.execute(
                    "INSERT INTO customers(customer_id,source_customer_key,full_name,email,region,created_at) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(source_customer_key) DO UPDATE SET "
                    "full_name=excluded.full_name,email=excluded.email,region=excluded.region,created_at=excluded.created_at",
                    (customer_id, key, name, email, region, created),
                )

            run_row("customers", line_no, key, insert_customer)

    # Каталог поступает из JSON. Категорию ищем по названию или добавляем.
    try:
        products = json.loads((data_dir / "products.json").read_text(encoding="utf-8"))
        if not isinstance(products, list):
            raise ValueError("ожидался JSON-массив товаров")
    except (OSError, json.JSONDecodeError, ValueError) as error:
        errors.append(f"products.json; файл; —; {error}")
        products = []

    for line_no, row in enumerate(products, start=1):
        key = str(row.get("item_no", "")).strip()

        def insert_product(row=row, key=key):
            product_id = int(row["product_id"])
            name = str(row.get("title", "")).strip()
            category = str(row.get("group", "")).strip()
            price = Decimal(str(row["price_rub"])) * 100
            stock = int(row["available"])
            active = int(bool(row["enabled"]))
            if product_id < 1 or not key or not name or not category:
                raise ValueError("не заполнен ID, артикул, название или категория")
            if price < 0 or price != price.to_integral_value() or stock < 0:
                raise ValueError("цена должна быть >= 0 с точностью до копеек, остаток — >= 0")
            db.execute("INSERT INTO categories(name) VALUES(?) ON CONFLICT(name) DO NOTHING", (category,))
            category_id = db.execute(
                "SELECT category_id FROM categories WHERE name=?", (category,)
            ).fetchone()[0]
            db.execute(
                "INSERT INTO products(product_id,sku,name,category_id,price_cents,stock_qty,active) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(sku) DO UPDATE SET "
                "name=excluded.name,category_id=excluded.category_id,price_cents=excluded.price_cents,"
                "stock_qty=excluded.stock_qty,active=excluded.active",
                (product_id, key, name, category_id, int(price), stock, active),
            )

        run_row("products", line_no, key, insert_product)

    # Записываем причины пропуска строк в журнал.
    error_path = Path(error_path)
    error_path.parent.mkdir(parents=True, exist_ok=True)
    error_path.write_text("\n".join(errors) + ("\n" if errors else ""), encoding="utf-8")
    return {"loaded_customers": counts["customers"], "loaded_products": counts["products"], "errors": len(errors)}


def export_orders_json(db, output_path, limit=None):
    """Сохраняет заказы с позициями, оплатами, доставкой и историей в JSON."""
    sql = "SELECT * FROM orders ORDER BY order_id"
    parameters = ()
    if limit is not None:
        sql += " LIMIT ?"
        parameters = (limit,)
    # Собираем позиции, платежи, отправление и историю каждого заказа.
    orders = []
    for order_row in db.execute(sql, parameters):
        order = dict(order_row)
        order_id = order["order_id"]
        order["items"] = [dict(r) for r in db.execute(
            "SELECT item_id,order_id,product_id,quantity,unit_price_cents,discount_cents,line_total_cents "
            "FROM order_items WHERE order_id=? ORDER BY item_id", (order_id,)
        )]
        order["payments"] = [dict(r) for r in db.execute(
            "SELECT payment_id,order_id,provider,external_payment_id,amount_cents,status,paid_at "
            "FROM payments WHERE order_id=? ORDER BY payment_id", (order_id,)
        )]
        shipment = db.execute(
            "SELECT shipment_id,order_id,carrier,tracking_no,status,shipped_at,delivered_at "
            "FROM shipments WHERE order_id=?", (order_id,)
        ).fetchone()
        order["shipment"] = dict(shipment) if shipment else None
        order["status_history"] = [dict(r) for r in db.execute(
            "SELECT event_id,order_id,old_status,new_status,changed_at,actor,reason "
            "FROM order_status_history WHERE order_id=? ORDER BY event_id", (order_id,)
        )]
        orders.append(order)
    payload = {
        "format_version": 1,
        "currency": "RUB",
        "money_unit": "kopecks",
        "orders": orders,
    }
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return len(orders)


def import_orders_json(db, input_path):
    """Читает ранее выгруженный JSON; справочники покупателей и товаров должны быть загружены."""
    payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
    if payload.get("format_version") != 1 or payload.get("money_unit") != "kopecks":
        raise ValueError("неподдерживаемая версия формата или единица денег")
    order_sql = (
        "INSERT INTO orders(order_id,order_no,customer_id,ordered_at,status,shipping_region,shipping_cents,total_cents,canceled_at) "
        "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(order_id) DO UPDATE SET "
        "order_no=excluded.order_no,customer_id=excluded.customer_id,ordered_at=excluded.ordered_at,"
        "status=excluded.status,shipping_region=excluded.shipping_region,shipping_cents=excluded.shipping_cents,"
        "total_cents=excluded.total_cents,canceled_at=excluded.canceled_at"
    )
    # Восстанавливаем связанные записи в одной транзакции.
    with db:
        for order in payload["orders"]:
            db.execute(order_sql, tuple(order[key] for key in (
                "order_id", "order_no", "customer_id", "ordered_at", "status", "shipping_region",
                "shipping_cents", "total_cents", "canceled_at",
            )))
            for item in order["items"]:
                db.execute(
                    "INSERT INTO order_items(item_id,order_id,product_id,quantity,unit_price_cents,discount_cents) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET "
                    "order_id=excluded.order_id,product_id=excluded.product_id,quantity=excluded.quantity,"
                    "unit_price_cents=excluded.unit_price_cents,discount_cents=excluded.discount_cents",
                    tuple(item[key] for key in ("item_id", "order_id", "product_id", "quantity", "unit_price_cents", "discount_cents")),
                )
            for payment in order["payments"]:
                db.execute(
                    "INSERT INTO payments(payment_id,order_id,provider,external_payment_id,amount_cents,status,paid_at) "
                    "VALUES(?,?,?,?,?,?,?) ON CONFLICT(payment_id) DO UPDATE SET "
                    "order_id=excluded.order_id,provider=excluded.provider,external_payment_id=excluded.external_payment_id,"
                    "amount_cents=excluded.amount_cents,status=excluded.status,paid_at=excluded.paid_at",
                    tuple(payment[key] for key in ("payment_id", "order_id", "provider", "external_payment_id", "amount_cents", "status", "paid_at")),
                )
            shipment = order["shipment"]
            if shipment:
                db.execute(
                    "INSERT INTO shipments(shipment_id,order_id,carrier,tracking_no,status,shipped_at,delivered_at) "
                    "VALUES(?,?,?,?,?,?,?) ON CONFLICT(shipment_id) DO UPDATE SET "
                    "order_id=excluded.order_id,carrier=excluded.carrier,tracking_no=excluded.tracking_no,"
                    "status=excluded.status,shipped_at=excluded.shipped_at,delivered_at=excluded.delivered_at",
                    tuple(shipment[key] for key in ("shipment_id", "order_id", "carrier", "tracking_no", "status", "shipped_at", "delivered_at")),
                )
            for event in order["status_history"]:
                db.execute(
                    "INSERT INTO order_status_history(event_id,order_id,old_status,new_status,changed_at,actor,reason) "
                    "VALUES(?,?,?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET "
                    "order_id=excluded.order_id,old_status=excluded.old_status,new_status=excluded.new_status,"
                    "changed_at=excluded.changed_at,actor=excluded.actor,reason=excluded.reason",
                    tuple(event[key] for key in ("event_id", "order_id", "old_status", "new_status", "changed_at", "actor", "reason")),
                )
    return len(payload["orders"])
