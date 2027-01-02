"""Business logic. All stock changes go through add_movement()."""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from django.db import transaction, models, IntegrityError
from django.utils import timezone
from . import cash as cashlib
from .models import (Shift, CashOperation, Customer, Product, Sale, SaleItem, SaleReturn,
                     SaleReturnItem, StockMovement, Purchase, PurchaseItem, StockBatch, BatchAllocation, StockSerialUnit, PriceHistory, MarkupTier,
                     CompanySettings, StaffMembership, norm_sku)

D0 = Decimal("0")


class StockError(Exception):
    pass


def warranty_expiration(sold_on: date, months: int):
    if not months:
        return None
    month_index = sold_on.year * 12 + sold_on.month - 1 + months
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    return date(year, month, min(sold_on.day, monthrange(year, month)[1]))


def _lock_products(product_ids, company=None):
    """Lock multiple stock rows in primary-key order to avoid cross-operation deadlocks."""
    ids = sorted(set(product_ids))
    if not ids:
        return {}
    qs = Product.objects.select_for_update().filter(pk__in=ids)
    if company is not None:
        qs = qs.filter(company=company)
    return {p.pk: p for p in qs.order_by("pk")}


def _reserved_stock(product, exclude_sale_id=None):
    qs = SaleItem.objects.filter(
        product=product,
        sale__company_id=product.company_id,
        sale__status=Sale.HELD,
        source=SaleItem.STOCK,
    )
    if exclude_sale_id is not None:
        qs = qs.exclude(sale_id=exclude_sale_id)
    return qs.aggregate(total=models.Sum("quantity"))["total"] or D0


@transaction.atomic
def add_movement(product, change, mtype, doc="", user=None, note=""):
    """The ONLY place that changes Product.current_stock."""
    p = Product.objects.select_for_update().get(pk=product.pk, company_id=product.company_id)
    change = Decimal(change)
    if p.current_stock + change < D0:
        raise StockError(f"{p.name}: рух не може зменшити залишок нижче нуля.")
    p.current_stock += change
    p.save(update_fields=["current_stock"])
    return StockMovement.objects.create(company=p.company, product=p, movement_type=mtype, quantity_change=change,
                                        balance_after=p.current_stock, doc_ref=doc, note=note, user=user)


def _num(obj, prefix):
    obj.number = f"{prefix}-{obj.pk:06d}"
    obj.save(update_fields=["number"])


def _customer_delta(customer, amount, count, company=None):
    if customer:
        c = Customer.objects.select_for_update().get(pk=customer.pk, **({"company": company} if company is not None else {}))
        c.total_spent += amount
        c.purchases_count = max(0, c.purchases_count + count)
        c.save(update_fields=["total_spent", "purchases_count"])


def markup_price(cost, pct):
    """Ціна продажу = закупівельна + націнка %, до копійок."""
    return (Decimal(cost) * (Decimal(100) + Decimal(pct)) / Decimal(100)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def tier_for(customer, company=None):
    """Націнка клієнта; якщо не задана — типова; якщо немає й такої — 0 %."""
    company = company or (customer.company if customer is not None else None)
    if customer and customer.markup_tier_id:
        tier = customer.markup_tier
        if company is None or tier.company_id == company.pk:
            return tier
    qs = MarkupTier.objects.filter(is_default=True)
    if company is not None:
        qs = qs.filter(company=company)
    return qs.first()


def tier_pct(customer, company=None):
    t = tier_for(customer, company=company)
    return t.percent if t else D0


def ensure_product(si):
    """Для позиції з прайсу створює (або знаходить) технічну картку товару із залишком 0.
    Картка потрібна, щоб продаж, історія й повернення працювали як зі звичайним товаром;
    у каталозі каси вона з'являється лише коли товар справді оприбутковано."""
    if si.product_id:
        if si.product.company_id != si.company_id:
            raise StockError("Картка товару позиції постачальника належить іншому магазину")
        return si.product
    p = (Product.objects.filter(company=si.company, sku_norm=si.sku_norm, brand__iexact=si.brand).first()
         or Product.objects.filter(company=si.company, sku_norm=si.sku_norm, brand="").first())
    if not p:
        p = Product.objects.create(company=si.company, name=si.name or si.sku, sku=si.sku, brand=si.brand, cost_price=si.cost,
                                   price=markup_price(si.cost, tier_pct(None, company=si.company)), from_supplier=True)
    si.product = p
    si.save(update_fields=["product"])
    return p


def merge_lines(lines):
    """Рядок = (товар, к-сть, ціна[, extra]); extra = {"si": SupplierItem} для товару постачальника.
    Рядок зі складу і рядок від постачальника з тим самим товаром лишаються окремими."""
    merged = {}
    for ln in lines:
        p, q, pr = ln[:3]
        x = ln[3] if len(ln) > 3 else None
        key = (p.pk, x["si"].pk if x and x.get("si") else None,
               (x or {}).get("serial_number", "") if p.tracking_mode == "serial" else "")
        if p.tracking_mode == "serial" and not (x or {}).get("serial_number"):
            key = (*key[:2], f"unassigned-{len(merged)}")
        if key in merged:
            merged[key][1] += q
        else:
            merged[key] = [p, q, pr, x]
    return list(merged.values())


def _make_item(sale, p, q, pr, x, done):
    if x and x.get("si"):
        si = x["si"]
        return SaleItem.objects.create(
            company=sale.company, sale=sale, product=p, quantity=q, original_price=x["list"], price=pr, cost_price=si.cost,
            source=SaleItem.SUPPLIER, supplier=si.supplier, supplier_item=si,
            fulfil_status=SaleItem.ORDERED if done else "",
            markup_pct=((pr / si.cost - 1) * 100).quantize(Decimal("0.01")) if si.cost else None)
    return SaleItem.objects.create(company=sale.company, sale=sale, product=p, quantity=q, original_price=p.price,
                                   price=pr, cost_price=p.cost_price, earned_at=timezone.now() if done else None)


def _consume_batches(product, quantity, sale_item, user=None):
    """Consume earliest-expiring available lots first, then receipt order; preserve legacy stock."""
    product = Product.objects.get(pk=product.pk, company_id=product.company_id)
    if product.tracking_mode not in {"batch", "expiry"}:
        return
    from django.db.models import Sum
    from django.db.models.functions import Coalesce
    tracked = StockBatch.objects.select_for_update().filter(company=product.company, product=product).aggregate(
        total=Coalesce(Sum("remaining_quantity"), D0))["total"]
    # Existing stock predating batch accounting remains sellable and is represented
    # explicitly as an unknown-date legacy lot rather than disappearing.
    legacy = product.current_stock - tracked
    if legacy > D0:
        StockBatch.objects.create(company=product.company, product=product, batch_number="LEGACY",
                                  received_quantity=legacy, remaining_quantity=legacy,
                                  cost_price=product.cost_price)
    batches = StockBatch.objects.select_for_update().filter(
        company=product.company, product=product, remaining_quantity__gt=0
    )
    if product.tracking_mode == "expiry":
        batches = batches.filter(models.Q(expiry_date__isnull=True) | models.Q(expiry_date__gte=timezone.localdate()))
    batches = batches.order_by(models.F("expiry_date").asc(nulls_last=True), "received_at", "pk")
    remaining = quantity
    allocated_cost = D0
    for batch in batches:
        take = min(batch.remaining_quantity, remaining)
        if take <= D0:
            continue
        batch.remaining_quantity -= take
        batch.save(update_fields=["remaining_quantity"])
        BatchAllocation.objects.create(company=product.company, sale_item=sale_item, batch=batch, quantity=take)
        allocated_cost += take * batch.cost_price
        remaining -= take
        if remaining <= D0:
            break
    if remaining > D0:
        raise StockError(f"{product.name}: недостатньо доступного залишку в партіях. Не вистачає {remaining.normalize():f}. Перевірте прострочені партії або інвентаризацію.")
    sale_item.cost_price = (allocated_cost / quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sale_item.save(update_fields=["cost_price"])


def _restore_batch_allocations(sale_item, quantity):
    remaining = quantity
    allocations = sale_item.batch_allocations.select_for_update().select_related("batch").order_by("pk")
    for allocation in allocations:
        available = allocation.quantity - allocation.returned_quantity
        restore = min(available, remaining)
        if restore <= D0:
            continue
        batch = StockBatch.objects.select_for_update().get(pk=allocation.batch_id)
        batch.remaining_quantity += restore
        batch.save(update_fields=["remaining_quantity"])
        allocation.returned_quantity += restore
        allocation.save(update_fields=["returned_quantity"])
        remaining -= restore
        if remaining <= D0:
            break


def _can_manage(user, company):
    return StaffMembership.objects.filter(company=company, user=user, is_active=True,
                                            role__in=("owner", "admin", "manager")).exists()


@transaction.atomic
def save_held(user, lines, payment, customer, shift, held=None, car=None, company=None):
    company = company or (shift.company if shift else (lines[0][0].company if lines else None))
    if company is None or any(p.company_id != company.pk for p, *_ in lines):
        raise StockError("Товари належать іншому магазину або магазин не вибрано")
    if customer and customer.company_id != company.pk:
        raise StockError("Клієнт належить іншому магазину")
    if car and (car.company_id != company.pk or not customer or car.customer_id != customer.pk):
        raise StockError("Автомобіль не належить вибраному клієнту цього магазину")
    if shift and shift.company_id != company.pk:
        raise StockError("Касова зміна належить іншому магазину")
    if shift and shift.cashier_id != user.pk and not _can_manage(user, company):
        raise StockError("Немає доступу до цієї касової зміни")
    if held:
        held = Sale.objects.select_for_update().filter(
            pk=held.pk, company=company, status=Sale.HELD
        ).first()
        if held is None:
            raise StockError("Цю чернетку вже проведено або видалено. Створіть новий чек.")
        if held.cashier_id != user.pk and not _can_manage(user, company):
            raise StockError("Немає доступу до цієї чернетки")
    if any(x and x.get("si") and (x["si"].company_id != company.pk or x["si"].supplier.company_id != company.pk) for *_a, x in lines):
        raise StockError("Позиція постачальника належить іншому магазину")

    stock_need = {}
    for product, quantity, _price, extra in lines:
        if quantity <= D0:
            raise StockError(f"{product.name}: кількість має бути більшою за нуль.")
        if not (extra and extra.get("si")):
            stock_need[product.pk] = stock_need.get(product.pk, D0) + quantity
    locked_products = _lock_products(stock_need, company=company)
    if set(locked_products) != set(stock_need):
        raise StockError("Один із товарів не належить цьому магазину")
    for product_id, quantity in stock_need.items():
        product = locked_products[product_id]
        reserved_elsewhere = _reserved_stock(product, exclude_sale_id=held.pk if held else None)
        available = product.current_stock - reserved_elsewhere
        if available < quantity:
            raise StockError(
                f"Товару {product.name} недостатньо для резерву: доступно "
                f"{available.normalize():f}, потрібно {quantity.normalize():f}."
            )

    sale = held or Sale(company=company, cashier=user, status=Sale.HELD)
    sale.shift, sale.customer, sale.payment_method = shift, customer, payment
    sale.car = car if customer else None
    sale.total = sum((q * pr for _, q, pr, _x in lines), D0)
    sale.save()
    if not sale.number:
        _num(sale, "CH")
    sale.items.all().delete()
    for p, q, pr, x in lines:
        _make_item(sale, p, q, pr, x, done=False)
    return sale


@transaction.atomic
def finalize_sale(user, lines, payment, customer, shift, held=None, pay=None, car=None, company=None):
    lines = merge_lines(lines)
    company = company or (shift.company if shift else (lines[0][0].company if lines else None))
    if company is None or any(p.company_id != company.pk for p, *_ in lines):
        raise StockError("Товари належать іншому магазину або магазин не вибрано")
    if customer and customer.company_id != company.pk:
        raise StockError("Клієнт належить іншому магазину")
    if payment == "credit" and customer is None:
        raise StockError("Для продажу в борг спочатку оберіть або створіть клієнта.")
    if payment not in {"cash", "card", "mixed", "credit"}:
        raise StockError("Невідомий спосіб оплати.")
    if shift and shift.company_id != company.pk:
        raise StockError("Касова зміна належить іншому магазину")
    if shift and shift.cashier_id != user.pk and not _can_manage(user, company):
        raise StockError("Немає доступу до цієї касової зміни")
    if any(x and x.get("si") and (x["si"].company_id != company.pk or x["si"].supplier.company_id != company.pk) for *_a, x in lines):
        raise StockError("Позиція постачальника належить іншому магазину")
    if not lines:
        raise StockError("Чек порожній")
    if held is not None:
        held = Sale.objects.select_for_update().filter(pk=held.pk, company=company).first()
        if held is None or held.status != Sale.HELD:
            raise StockError("Цю чернетку вже проведено або видалено. Створіть новий чек.")
        if held.cashier_id != user.pk and not _can_manage(user, company):
            raise StockError("Немає доступу до цієї чернетки")
    if shift is not None:
        if shift.cashier_id != user.pk and not _can_manage(user, company):
            raise StockError("Немає доступу до цієї касової зміни")
        shift = Shift.objects.select_for_update().filter(pk=shift.pk, company=company, closed_at__isnull=True).first()
        if shift is None:
            raise StockError("Зміну вже закрито. Відкрийте нову зміну.")
    need = {}
    for p, q, _pr, x in lines:
        if not (x and x.get("si")):
            if p.tracking_mode == "serial":
                serial_value = str((x or {}).get("serial_number", "")).strip()
                normalized = "".join(ch for ch in serial_value if ch.isalnum()).upper()
                if q != D0 + 1 or not normalized:
                    raise StockError(f"{p.name}: для продажу потрібно вказати один серійний номер / IMEI на одну одиницю.")
                if not StockSerialUnit.objects.filter(company=company, product=p,
                        normalized_serial=normalized, status=StockSerialUnit.IN_STOCK).exists():
                    raise StockError(f"{p.name}: серійний номер / IMEI не знайдено на складі або його вже продано.")
            elif (x or {}).get("serial_number"):
                raise StockError(f"{p.name}: серійний номер передано для товару без серійного обліку.")
            need[p.pk] = need.get(p.pk, D0) + q
    # A cart can contain several stock products. Acquire every row lock in
    # the same order used by purchases and adjustments, regardless of cart order.
    locked_products = _lock_products(need, company=company)
    if set(locked_products) != set(need):
        raise StockError("Один із товарів не належить цьому магазину")
    for pk, q in need.items():
        fresh = locked_products[pk]
        reserved_elsewhere = _reserved_stock(fresh, exclude_sale_id=held.pk if held else None)
        available = fresh.current_stock - reserved_elsewhere
        if available < q:
            raise StockError(
                f"Товару {fresh.name} недостатньо: доступно {available.normalize():f}, "
                f"потрібно {q.normalize():f}."
            )
    sale = held or Sale(company=company, cashier=user)
    sale.status = Sale.DONE
    sale.shift, sale.customer, sale.payment_method = shift, customer, payment
    sale.car = car if customer else None
    sale.total = sum((q * pr for _, q, pr, _x in lines), D0)
    pay = pay or {}
    if payment == "credit":
        sale.card_amount = D0
        sale.cash_amount = D0
        sale.cash_received = D0
        sale.change_given = D0
        sale.change_detail = {}
    else:
        sale.card_amount = pay.get("card", D0 if payment != "card" else sale.total)
        sale.cash_amount = sale.total - sale.card_amount
        sale.cash_received = pay.get("received", D0)
        sale.change_given = pay.get("change", D0)
        sale.change_detail = pay.get("detail", {})
    sale.save()
    if not sale.number:
        _num(sale, "CH")
    if shift and pay.get("drawer") is not None:
        Shift.objects.filter(pk=shift.pk).update(drawer=cashlib.store(pay["drawer"]))
    sale.items.all().delete()
    for p, q, pr, x in lines:
        sale_item = _make_item(sale, p, q, pr, x, done=True)
        if not (x and x.get("si")):
            add_movement(p, -q, "sale", sale.number, user)
            _consume_batches(p, q, sale_item, user)
            if p.tracking_mode == "serial":
                serial_value = (x or {}).get("serial_number", "")
                normalized = "".join(ch for ch in serial_value if ch.isalnum()).upper()
                unit = StockSerialUnit.objects.select_for_update().filter(
                    company=company, product=p, normalized_serial=normalized, status=StockSerialUnit.IN_STOCK
                ).first()
                if not unit:
                    raise StockError(f"{p.name}: серійний номер/IMEI не знайдено на складі або його вже продано.")
                unit.status = StockSerialUnit.SOLD
                unit.sale_item = sale_item
                unit.sold_at = timezone.now()
                unit.warranty_expires_on = warranty_expiration(
                    timezone.localtime(sale.created_at).date(), p.warranty_months,
                )
                unit.save(update_fields=["status", "sale_item", "sold_at", "warranty_expires_on"])
    _customer_delta(customer, sale.total, 1, company=company)
    return sale


@transaction.atomic
def create_return(user, sale, qty_map, mode="auto", mtype="customer_return",
                  refund_method="pending", refund_cash_amount=None, shift=None, company=None):
    """Create a stock return and optionally settle its refund.

    Internal transit returns stay pending by default: they reverse the sale
    value but do not pretend that money was physically paid out.
    """
    company = company or sale.company
    if company is None or sale.company_id != company.pk:
        raise StockError("Продаж належить іншому магазину")
    if mode not in {"auto", "stock", "nostock"}:
        raise StockError("Невідомий режим повернення")
    if refund_method not in {"pending", "cash", "card", "mixed"}:
        raise StockError("Невідомий спосіб повернення коштів")

    sale = Sale.objects.select_for_update().filter(pk=sale.pk, company=company, status=Sale.DONE).first()
    if sale is None:
        raise StockError("Повернення можливе лише для проведеного продажу")

    # Lock the shift before touching product rows. Checkout uses the same
    # shift -> product lock order, which prevents a return/checkout deadlock.
    locked_shift = None
    if refund_method in {"cash", "mixed"}:
        if shift is None:
            raise StockError("Для повернення готівки спочатку відкрийте касову зміну")
        if shift.cashier_id != user.pk and not _can_manage(user, company):
            raise StockError("Немає доступу до цієї касової зміни")
        locked_shift = Shift.objects.select_for_update().filter(
            pk=shift.pk, company=company, closed_at__isnull=True
        ).first()
        if locked_shift is None:
            raise StockError("Касова зміна вже закрита. Відкрийте нову зміну")

    total = D0
    ret = SaleReturn.objects.create(company=company, sale=sale, user=user)
    ret.number = f"PV-{ret.pk:06d}"
    ret.save(update_fields=["number"])

    for item in sale.items.select_for_update().filter(company=company).order_by("pk"):
        if item.product.company_id != company.pk:
            raise StockError("У чеку виявлено товар іншого магазину")
        q = qty_map.get(item.pk, D0)
        if q <= 0:
            continue
        if q > item.returnable:
            raise StockError(f"{item.product.name}: можна повернути не більше {item.returnable.normalize():f}")
        item.returned_qty += q
        item.save(update_fields=["returned_qty"])
        SaleReturnItem.objects.create(company=company, sale_return=ret, sale_item=item, quantity=q, price=item.price)
        total += q * item.price
        pending = item.is_pending
        if mode == "stock" or (mode == "auto" and not pending):
            add_movement(item.product, q, mtype, ret.number, user)
            _restore_batch_allocations(item, q)
            serial_unit = item.serial_units.select_for_update().first()
            if serial_unit:
                if q != 1:
                    raise StockError(f"{item.product.name}: серійний товар повертається лише по одній одиниці.")
                serial_unit.status = StockSerialUnit.IN_STOCK
                serial_unit.sale_item = None
                serial_unit.sold_at = None
                serial_unit.warranty_expires_on = None
                serial_unit.save(update_fields=["status", "sale_item", "sold_at", "warranty_expires_on"])
        if pending and item.returned_qty >= item.quantity:
            item.fulfil_status = SaleItem.CANCELLED
            item.save(update_fields=["fulfil_status"])

    if total <= 0:
        raise StockError("Не вибрано жодного товару для повернення")

    cash_amount = D0
    card_amount = D0
    if refund_method == "cash":
        cash_amount = total
    elif refund_method == "card":
        card_amount = total
    elif refund_method == "mixed":
        try:
            cash_amount = Decimal(str(refund_cash_amount)).quantize(Decimal("0.01"))
        except Exception:
            raise StockError("Вкажіть коректну суму повернення готівкою")
        card_amount = total - cash_amount
        if cash_amount <= 0 or card_amount <= 0:
            raise StockError("Для змішаного повернення обидві суми мають бути більшими за нуль")

    if cash_amount > 0:
        if locked_shift is None:
            raise StockError("Для повернення готівки потрібна відкрита касова зміна")
        drawer = cashlib.clean(locked_shift.drawer)
        payout = cashlib.make_change(cashlib.to_kop(cash_amount), drawer)
        if payout is None:
            raise StockError("У касі недостатньо купюр/монет для точної суми повернення. Оберіть повернення на картку або змініть суму")
        locked_shift.drawer = cashlib.store(cashlib.add(drawer, payout, -1))
        locked_shift.save(update_fields=["drawer"])
        CashOperation.objects.create(
            company=company, shift=locked_shift, user=user, kind="out", amount=-cash_amount,
            detail={str(denom): -count for denom, count in payout.items()},
            note=f"Повернення {ret.number}",
        )

    ret.total = total
    ret.refund_method = refund_method
    ret.cash_amount = cash_amount
    ret.card_amount = card_amount
    ret.shift = locked_shift
    ret.save(update_fields=["total", "refund_method", "cash_amount", "card_amount", "shift"])
    _customer_delta(sale.customer, -total, 0, company=company)
    return ret



@transaction.atomic
def settle_return(user, sale_return, refund_method, refund_cash_amount=None, shift=None, company=None):
    """Settle a previously recorded return that is still awaiting payment."""
    if refund_method not in {"cash", "card", "mixed"}:
        raise StockError("Оберіть спосіб виплати: готівка, картка або змішано")
    company = company or sale_return.company
    if company is None or sale_return.company_id != company.pk:
        raise StockError("Повернення належить іншому магазину")
    ret = SaleReturn.objects.select_for_update().filter(pk=sale_return.pk, company=company, sale__company=company).first()
    if ret is None:
        raise StockError("Повернення не знайдено")
    if ret.refund_method != "pending":
        raise StockError("Це повернення вже має зафіксований спосіб виплати")

    cash_amount = D0
    card_amount = D0
    if refund_method == "cash":
        cash_amount = ret.total
    elif refund_method == "card":
        card_amount = ret.total
    else:
        try:
            cash_amount = Decimal(str(refund_cash_amount)).quantize(Decimal("0.01"))
        except Exception:
            raise StockError("Вкажіть коректну суму повернення готівкою")
        card_amount = ret.total - cash_amount
        if cash_amount <= 0 or card_amount <= 0:
            raise StockError("Для змішаної виплати обидві суми мають бути більшими за нуль")

    locked_shift = None
    if cash_amount > 0:
        if shift is None:
            raise StockError("Для повернення готівки спочатку відкрийте касову зміну")
        if shift.cashier_id != user.pk and not _can_manage(user, company):
            raise StockError("Немає доступу до цієї касової зміни")
        locked_shift = Shift.objects.select_for_update().filter(
            pk=shift.pk, company=company, closed_at__isnull=True
        ).first()
        if locked_shift is None:
            raise StockError("Касова зміна вже закрита. Відкрийте нову зміну")
        drawer = cashlib.clean(locked_shift.drawer)
        payout = cashlib.make_change(cashlib.to_kop(cash_amount), drawer)
        if payout is None:
            raise StockError("У касі недостатньо купюр/монет для точної суми повернення")
        locked_shift.drawer = cashlib.store(cashlib.add(drawer, payout, -1))
        locked_shift.save(update_fields=["drawer"])
        CashOperation.objects.create(
            company=company, shift=locked_shift, user=user, kind="out", amount=-cash_amount,
            detail={str(denom): -count for denom, count in payout.items()},
            note=f"Виплата повернення {ret.number}",
        )

    ret.refund_method = refund_method
    ret.cash_amount = cash_amount
    ret.card_amount = card_amount
    ret.shift = locked_shift
    ret.save(update_fields=["refund_method", "cash_amount", "card_amount", "shift"])
    return ret


@transaction.atomic
def create_purchase(user, supplier, lines, update_cost=True, company=None):
    company = company or supplier.company
    if company is None or supplier.company_id != company.pk or any(p.company_id != company.pk for p, *_ in lines):
        raise StockError("Постачальник або товар належить іншому магазину")
    if not lines:
        raise StockError("Додайте хоча б один товар")
    # Validate every line before creating the document or touching stock.
    # Forms normally enforce this, but the service is also a business-rule boundary.
    normalized_lines = []
    for line in lines:
        p, q, cost = line[:3]
        batch_number = line[3] if len(line) > 3 else ""
        expiry_date = line[4] if len(line) > 4 else None
        serial_numbers = line[5] if len(line) > 5 else []
        if q is None or q <= D0:
            raise StockError(f"{p.name}: кількість має бути більшою за нуль")
        if cost is None or cost < D0:
            raise StockError(f"{p.name}: закупівельна ціна не може бути від'ємною")
        if p.tracking_mode == "serial":
            serial_numbers = [str(value).strip() for value in (serial_numbers or []) if str(value).strip()]
            if q != q.to_integral_value() or int(q) != len(serial_numbers):
                raise StockError(f"{p.name}: для серійного обліку кількість має дорівнювати числу введених серійних номерів.")
            normalized = ["".join(ch for ch in value if ch.isalnum()).upper() for value in serial_numbers]
            if any(not value or len(value) > 100 for value in normalized) or any(len(value) > 100 for value in serial_numbers) or len(set(normalized)) != len(normalized):
                raise StockError(f"{p.name}: серійні номери порожні або повторюються в накладній.")
            if StockSerialUnit.objects.filter(company=company, normalized_serial__in=normalized).exists():
                raise StockError(f"{p.name}: один із серійних номерів уже зареєстрований у цьому магазині.")
        elif serial_numbers:
            raise StockError(f"{p.name}: серійні номери можна вводити лише для товару з відповідним режимом обліку.")
        if p.tracking_mode == "expiry" and not expiry_date:
            raise StockError(f"{p.name}: для товару з обліком терміну придатності вкажіть дату придатності.")
        if p.tracking_mode not in {"batch", "expiry"} and (batch_number or expiry_date):
            raise StockError(f"{p.name}: товар не налаштований на облік партій.")
        normalized_lines.append((p, q, cost, batch_number or "", expiry_date, serial_numbers))
    all_serials = [
        "".join(ch for ch in value if ch.isalnum()).upper()
        for *_fields, serials in normalized_lines for value in serials
    ]
    if len(all_serials) != len(set(all_serials)):
        raise StockError("У накладній є повторювані серійні номери.")

    # Lock all affected stock rows before changing any of them. Sorting makes
    # two purchases with the same products acquire locks in a consistent order.
    locked = _lock_products((p.pk for p, _q, _cost, _batch, _expiry, _serials in normalized_lines), company=company)
    if len(locked) != len({p.pk for p, _q, _cost, _batch, _expiry, _serials in normalized_lines}):
        raise StockError("Один із товарів не належить цьому магазину")
    pur = Purchase.objects.create(company=company, supplier=supplier, user=user)
    _num(pur, "NK")
    total = D0
    for product, q, cost, batch_number, expiry_date, serial_numbers in normalized_lines:
        # Use the locked, fresh product row for both stock and cost updates. The
        # caller may have supplied a stale Product instance, and one purchase can
        # contain the same product more than once.
        movement = add_movement(product, q, "purchase", pur.number, user)
        p = movement.product
        purchase_item = PurchaseItem.objects.create(company=company, purchase=pur, product=p, quantity=q, cost_price=cost)
        if p.tracking_mode in {"batch", "expiry"}:
            StockBatch.objects.create(company=company, product=p, purchase_item=purchase_item,
                batch_number=batch_number, expiry_date=expiry_date, received_quantity=q,
                remaining_quantity=q, cost_price=cost)
        elif p.tracking_mode == "serial":
            try:
                with transaction.atomic():
                    for value in serial_numbers:
                        StockSerialUnit.objects.create(company=company, product=p, purchase_item=purchase_item, serial_number=value)
            except IntegrityError:
                raise StockError(f"{p.name}: серійний номер уже зареєстрований в іншому надходженні.")
        total += q * cost
        if update_cost and p.cost_price != cost:
            PriceHistory.objects.create(company=company, product=p, field="cost_price", old_value=p.cost_price,
                                        new_value=cost, changed_by=user)
            p.cost_price = cost
            p.save(update_fields=["cost_price"])
        if p.auto_price:                                  # автоціна має рахуватись від актуальної закупівельної
            from . import pricing
            pricing.reprice_product(p, user)
    pur.total = total
    pur.save(update_fields=["total"])
    return pur


@transaction.atomic
def apply_adjustment(user, adj_form, company=None):
    adj = adj_form.save(commit=False)
    company = company or getattr(adj.product, "company", None)
    if company is None or adj.product.company_id != company.pk:
        raise StockError("Товар належить іншому магазину")
    if adj.product.tracking_mode == "serial":
        raise StockError("Для серійного товару коригування виконується лише через операцію з конкретним серійним номером. Загальне коригування залишку заблоковано.")
    adj.company = company
    adj.user = user
    sign = 1 if adj.kind == "surplus" else -1
    p = Product.objects.select_for_update().get(pk=adj.product.pk, company=company)
    if sign < 0:
        available = p.current_stock - _reserved_stock(p)
        if available < adj.quantity:
            raise StockError(
                f"Недостатньо залишку для коригування ({available.normalize():f}); "
                f"товар у відкладених чеках зарезервовано."
            )
    adj.save()
    add_movement(p, sign * adj.quantity, adj.kind, f"ADJ-{adj.pk:06d}", user,
                 note=(adj.get_reason_display() + " " + adj.note).strip())
    return adj


@transaction.atomic
def approve_inventory_count(user, inventory_count, company):
    """Затверджує підраховані рядки і проводить різниці через єдиний журнал руху."""
    from .models import InventoryCount, InventoryCountBatchItem, InventoryCountItem

    count = InventoryCount.objects.select_for_update().get(pk=inventory_count.pk, company=company)
    if count.status != InventoryCount.DRAFT:
        raise StockError("Цю інвентаризацію вже затверджено або вона недоступна для змін.")
    items = list(InventoryCountItem.objects.select_for_update().filter(
        inventory_count=count, company=company, counted_quantity__isnull=False
    ).order_by("product_id"))
    batch_items = list(InventoryCountBatchItem.objects.select_for_update().filter(
        inventory_count=count, company=company, counted_quantity__isnull=False
    ).order_by("product_id", "batch_id", "pk"))
    if not items and not batch_items:
        raise StockError("Спочатку внесіть фактичну кількість хоча б для одного товару.")

    product_ids = {item.product_id for item in items}
    product_ids.update(item.product_id for item in batch_items)
    products = {
        product.pk: product
        for product in Product.objects.select_for_update().filter(
            pk__in=product_ids, company=company
        ).order_by("pk")
    }
    if len(products) != len(product_ids):
        raise StockError("Один із товарів інвентаризації недоступний для цього магазину.")

    batch_ids = {item.batch_id for item in batch_items if item.batch_id}
    batches = {
        batch.pk: batch
        for batch in StockBatch.objects.select_for_update().filter(
            pk__in=batch_ids, company=company
        ).order_by("pk")
    }
    if len(batches) != len(batch_ids):
        raise StockError("Одна з партій інвентаризації недоступна для цього магазину.")

    deltas = {}
    movement_entries = []
    for item in items:
        product = products[item.product_id]
        if product.tracking_mode != "none" or product.product_kind == "service":
            raise StockError(f"Товар «{product.name}» використовує спеціальний облік. Його не можна коригувати загальною інвентаризацією.")
        if item.counted_quantity < 0:
            raise StockError(f"Фактична кількість товару «{product.name}» не може бути від'ємною.")
        later_movements = StockMovement.objects.filter(
            company=company, product=product, created_at__gt=count.created_at
        ).aggregate(total=models.Sum("quantity_change"))["total"] or D0
        book_quantity = item.expected_quantity + later_movements
        item.book_quantity_at_approval = book_quantity
        delta = item.counted_quantity - book_quantity
        deltas[product.pk] = deltas.get(product.pk, D0) + delta
        if delta:
            movement_entries.append((
                product.pk, delta,
                f"Інвентаризація {count.number}: облік {book_quantity} → факт {item.counted_quantity}",
            ))

    new_batch_keys = set()
    for item in batch_items:
        product = products[item.product_id]
        if product.tracking_mode not in {"batch", "expiry"} or product.product_kind == "service":
            raise StockError(f"Товар «{product.name}» більше не використовує партійний облік.")
        if item.counted_quantity < 0 or item.counted_quantity > Decimal("999999999.999"):
            raise StockError(f"Фактична кількість партії товару «{product.name}» має бути від 0 до 999999999.999.")
        if item.batch_id:
            batch = batches[item.batch_id]
            if batch.product_id != product.pk:
                raise StockError(f"Партія «{batch.batch_number or batch.pk}» належить іншому товару.")
            book_quantity = batch.remaining_quantity
        else:
            if not item.batch_number.strip():
                raise StockError(f"Для нової партії товару «{product.name}» вкажіть номер партії.")
            if product.tracking_mode == "expiry" and not item.expiry_date:
                raise StockError(f"Для нової партії товару «{product.name}» вкажіть термін придатності.")
            batch_key = (product.pk, item.batch_number.strip(), item.expiry_date)
            if batch_key in new_batch_keys:
                raise StockError(f"Партію «{item.batch_number}» товару «{product.name}» додано двічі.")
            new_batch_keys.add(batch_key)
            if StockBatch.objects.select_for_update().filter(
                company=company, product=product, batch_number=item.batch_number,
                expiry_date=item.expiry_date,
            ).exists():
                raise StockError(
                    f"Партія «{item.batch_number}» товару «{product.name}» уже зареєстрована. "
                    "Оновіть інвентаризацію та перерахуйте її наявний рядок."
                )
            book_quantity = D0
        item.book_quantity_at_approval = book_quantity
        delta = item.counted_quantity - book_quantity
        deltas[product.pk] = deltas.get(product.pk, D0) + delta
        if delta:
            movement_entries.append((
                product.pk, delta,
                f"Інвентаризація {count.number}, партія {item.batch_number or item.batch_id}: "
                f"облік {book_quantity} → факт {item.counted_quantity}",
            ))

    for product_id, delta in deltas.items():
        product = products[product_id]
        resulting_stock = product.current_stock + delta
        reserved = _reserved_stock(product)
        if resulting_stock < reserved:
            raise StockError(
                f"Для товару «{product.name}» зарезервовано {reserved.normalize():f}. "
                "Скасуйте або завершіть відкладені чеки перед затвердженням меншого залишку."
            )

    for item in batch_items:
        if item.batch_id:
            batch = batches[item.batch_id]
            batch.remaining_quantity = item.counted_quantity
            batch.save(update_fields=["remaining_quantity"])
        elif item.counted_quantity > 0:
            batch = StockBatch.objects.create(
                company=company, product=products[item.product_id],
                batch_number=item.batch_number, expiry_date=item.expiry_date,
                received_quantity=item.counted_quantity,
                remaining_quantity=item.counted_quantity, cost_price=item.cost_price,
            )
            item.batch = batch

    for product_id, delta in deltas.items():
        if delta:
            product = products[product_id]
            if product.current_stock + delta < 0:
                raise StockError(f"Інвентаризація не може зменшити залишок товару «{product.name}» нижче нуля.")

    for product_id, delta, note in sorted(movement_entries, key=lambda entry: (entry[0], entry[1] < 0)):
        product = products[product_id]
        movement_type = "surplus" if delta > 0 else "shortage"
        add_movement(product, delta, movement_type, count.number, user, note=note)

    InventoryCountItem.objects.bulk_update(items, ["book_quantity_at_approval"])
    InventoryCountBatchItem.objects.bulk_update(
        batch_items, ["batch", "book_quantity_at_approval"]
    )
    count.status = InventoryCount.APPROVED
    count.approved_by = user
    count.approved_at = timezone.now()
    count.save(update_fields=["status", "approved_by", "approved_at"])
    return count


# ====================================================== замовлення в дорозі (товар постачальника)
def _own(user, item):
    return item.sale.cashier_id == user.id or _can_manage(user, item.sale.company)


def _check(user, item, allowed, receiving=False):
    if item.source != SaleItem.SUPPLIER or item.sale.status != Sale.DONE:
        raise StockError("Це не позиція під замовлення")
    if not receiving and not _own(user, item):
        raise StockError("Це позиція іншого менеджера")
    if item.fulfil_status not in allowed:
        raise StockError("Дія недоступна для поточного статусу")


@transaction.atomic
def mark_arrived(user, item, days=None, ref="", receiving=False):
    """Товар прийшов від постачальника: запускаємо відлік на забір (за замовчуванням 14 днів)."""
    item = SaleItem.objects.select_for_update().select_related("sale").get(pk=item.pk, company=item.sale.company)
    _check(user, item, (SaleItem.ORDERED, SaleItem.ARRIVED), receiving)
    days = int(days) if days not in (None, "") else CompanySettings.get(item.sale.company).pickup_days
    if days < 1 or days > 365:
        raise StockError("Кількість днів відліку: від 1 до 365")
    item.fulfil_status = SaleItem.ARRIVED
    item.arrived_at = item.arrived_at or timezone.now()
    item.pickup_deadline = timezone.localdate() + timedelta(days=days)
    fields = ["fulfil_status", "arrived_at", "pickup_deadline"]
    if ref:
        item.receipt_ref = ref[:60]
        fields.append("receipt_ref")
    item.save(update_fields=fields)
    return item


@transaction.atomic
def mark_issued(user, item):
    """Клієнт забрав товар — транзитом, без складу."""
    item = SaleItem.objects.select_for_update().select_related("sale").get(pk=item.pk, company=item.company_id)
    _check(user, item, (SaleItem.ORDERED, SaleItem.ARRIVED))
    item.fulfil_status = SaleItem.ISSUED
    item.arrived_at = item.arrived_at or timezone.now()
    item.earned_at = timezone.now()                       # клієнт забрав: маржа зароблена
    item.save(update_fields=["fulfil_status", "arrived_at", "earned_at"])
    return item


def _unclaimed(user, item, mode):
    # Keep lock order consistent with create_return(): sale first, then its items.
    # Locking the item first here could deadlock against a simultaneous return.
    Sale.objects.select_for_update().get(pk=item.sale_id, company=item.company_id)
    item = SaleItem.objects.select_for_update().select_related("sale").get(pk=item.pk, company=item.company_id)
    _check(user, item, (SaleItem.ARRIVED,))
    before = Product.objects.select_for_update().get(pk=item.product_id, company=item.company_id).current_stock
    qty = item.quantity - item.returned_qty
    if qty > 0:
        create_return(user, item.sale, {item.pk: qty}, mode=mode, mtype="transit_stock")
    return item, before


@transaction.atomic
def stock_unclaimed(user, item):
    """Клієнт не забрав: товар оприбутковується на склад, а позиція в чеку скасовується (повернення)."""
    item, before = _unclaimed(user, item, "stock")
    if before <= 0:        # на складі цього товару не було, тож собівартість береться з цієї партії
        Product.objects.filter(pk=item.product_id).update(cost_price=item.cost_price)
    SaleItem.objects.filter(pk=item.pk).update(fulfil_status=SaleItem.STOCKED)
    return item


@transaction.atomic
def return_to_supplier(user, item):
    """Клієнт не забрав: товар повертається постачальнику, склад не змінюється."""
    item, _ = _unclaimed(user, item, "nostock")
    SaleItem.objects.filter(pk=item.pk).update(fulfil_status=SaleItem.SUP_RETURN)
    return item
