from .models import CompanySettings
from .theme_config import theme_css_for_config
from .business_profiles import navigation_items_for_profile

# Шість робочих розділів замість розростання меню: пов'язані процеси згруповані разом.
STAFF_NAV = [
    ("Огляд", [("Головна", "dashboard")]),
    ("Продажі та замовлення", [
        ("Каса", "pos"), ("Продажі та повернення", "sale_list"),
        ("Відкладені чеки", "held_list"), ("Продажі менеджерів", "manager_sales"),
        ("Клієнти", "customer_list"), ("Замовлення в дорозі", "orders"),
        ("Приймання накладної", "receive_home"), ("Відправлення", "shipment_list"),
        ("Закупівлі", "purchase_list"), ("Зміна касира", "shift"),
        ("Готівка в касі", "drawer"),
    ]),
    ("Товари та склад", [
        ("Товари", "product_list"), ("Залишки", "inventory"),
        ("Інвентаризація", "inventory_count_list"), ("Рух товарів", "inventory_movements"),
        ("Списання / коригування", "adjustment_list"), ("Партії та терміни", "stock_batches"),
        ("Серійні номери / IMEI", "stock_serials"), ("Гарантійні звернення", "warranty_claims"),
        ("Категорії", "category_list"),
        ("Імпорт / експорт", "product_import"),
    ]),
    ("Постачальники та ціни", [
        ("Постачальники", "supplier_list"), ("Прайси постачальників", "supplier_prices"),
        ("Підбір за авто", "car_parts"), ("Каталог запчастин", "catalogue_home"),
        ("Аналоги та OE-номери", "crossrefs"), ("Імпорт OE-номерів", "parts_import"),
        ("Курси валют", "rates"), ("Націнки клієнтів", "markup_list"),
        ("Правила цін", "price_rules"), ("Перегляд цін", "price_review"),
    ]),
    ("Фінанси та звіти", [
        ("Доходи та витрати", "finance_ledger"), ("Взаєморозрахунки", "settlements_home"),
        ("Банківські рахунки", "bank_ledger"), ("Зарплата менеджерів", "payroll"),
        ("Плани оплати", "pay_plans"), ("Денний звіт", "report_daily"),
        ("Місячний звіт", "report_monthly"), ("Рейтинг товарів", "report_top"),
        ("Прибуток і маржа", "report_profit"), ("Залишки", "report_stock"),
        ("Друк залишків", "print_stock_report"), ("Друк руху товарів", "print_movement_report"),
    ]),
    ("Налаштування", [
        ("Дизайнер бланків", "designer_home"), ("Профіль магазину", "business_profile"),
        ("Фірма та рахунки", "company_settings"), ("Користувачі", "user_list"),
        ("Ліцензія", "activate_license"), ("Резервні копії", "backup"), ("Дизайн", "design_settings"),
    ]),
]
CASHIER_NAV = [
    ("Каса", "pos"), ("Відкладені", "held_list"), ("Замовлення", "orders"),
    ("Зміна", "shift"),
]
CASHIER_MORE_NAV = [
    ("Приймання", "receive_home"), ("Підбір за авто", "car_parts"),
    ("Мої продажі", "manager_sales"), ("Чеки", "sale_list"), ("Готівка", "drawer"),
]
MECHANIC_NAV = []

# Внутрішні сторінки підсвічують батьківський пункт меню.
ALIASES = {
    "service_appointment_new": "service_home", "service_order_new": "service_home", "service_order_detail": "service_home", "service_order_status": "service_home",
    "product_new": "product_list", "product_edit": "product_list",
    "category_new": "category_list", "category_edit": "category_list",
    "supplier_new": "supplier_list", "supplier_edit": "supplier_list",
    "purchase_new": "purchase_list", "purchase_detail": "purchase_list",
    "sale_detail": "sale_list", "sale_return": "sale_list",
    "inventory_adjust": "adjustment_list", "inventory_count_new": "inventory_count_list", "inventory_count_detail": "inventory_count_list",
    "customer_new": "customer_list", "customer_edit": "customer_list",
    "customer_interaction_add": "customer_list",
    "warranty_claim_create": "warranty_claims", "warranty_claim_edit": "warranty_claims",
    "part_card": "product_list", "markup_new": "markup_list", "markup_edit": "markup_list",
    "price_map": "supplier_prices", "pay_plan_new": "pay_plans", "pay_plan_edit": "pay_plans",
    "price_rule_new": "price_rules", "price_rule_edit": "price_rules",
    "receive_preview": "receive_home", "receive_apply": "receive_home",
    "supplier_api": "supplier_list", "customer_detail": "customer_list",
    "designer_select": "designer_home", "designer_edit": "designer_home",
    "designer_save": "designer_home", "designer_save_as": "designer_home",
    "designer_new": "designer_home", "designer_copy": "designer_home",
    "designer_delete": "designer_home", "designer_default": "designer_home",
    "designer_export": "designer_home", "designer_import": "designer_home",
    "designer_preview": "designer_home", "user_new": "user_list", "user_edit": "user_list",
    "print_docs": "designer_home",
}

ICONS = {
    "Огляд": "🏠", "Продажі та замовлення": "🧾",
    "Товари та склад": "📦", "Постачальники та ціни": "🏷️",
    "Фінанси та звіти": "₴", "Налаштування": "⚙️",
}


def layout(request):
    u = getattr(request, "user", None)
    if not u or not u.is_authenticated:
        return {}
    m = request.resolver_match
    cur = m.url_name if m else ""
    cur = ALIASES.get(cur, cur)
    if cur == "print_docs" or (m and m.url_name == "print_docs"):
        cur = "designer_home"

    membership = getattr(request, "staff_membership", None)
    company_access = bool(getattr(request, "company_access", False))
    can_manage_company = bool(
        company_access and (
            u.is_superuser or (
                membership and membership.role in ("owner", "admin", "manager")
            )
        )
    )
    active_company = getattr(request, "company", None)
    tracking_modes = None
    if active_company and can_manage_company:
        from .models import Product
        tracking_modes = Product.objects.filter(
            company=active_company, is_active=True
        ).values_list("tracking_mode", flat=True)

    from .license_entitlements import NAV_FEATURES, feature_is_enabled
    active_license = getattr(request, "active_license", None)
    groups = []
    if can_manage_company:
        for title, items in STAFF_NAV:
            items = navigation_items_for_profile(
                items,
                active_company.business_type if active_company else None,
                tracking_modes=tracking_modes,
            )
            if active_license:
                items = [
                    (label, name) for label, name in items
                    if not NAV_FEATURES.get(name)
                    or feature_is_enabled(active_license, NAV_FEATURES[name])
                ]
            if title == "Налаштування" and not u.is_superuser:
                items = [(label, name) for label, name in items if name != "backup"]
            if not items:
                continue
            rows = [{"label": lbl, "name": name, "active": name == cur} for lbl, name in items]
            groups.append({
                "title": title, "icon": ICONS.get(title, "•"), "items": rows,
                "has_active": any(r["active"] for r in rows), "single": len(rows) == 1,
            })

    chip = []
    if can_manage_company:
        try:
            from . import currency
            late = currency.latest_rates()
            chip = [{"code": k, "rate": late[k].rate, "stale": currency.is_stale(late[k])}
                    for k in ("EUR", "USD") if k in late]
        except Exception:
            chip = []

    cashier_items = (
        MECHANIC_NAV if membership and membership.role == "mechanic"
        else CASHIER_NAV if active_company and company_access and not can_manage_company else []
    )
    cashier_more_items = (
        CASHIER_MORE_NAV
        if active_company and company_access and not can_manage_company
        and (not membership or membership.role != "mechanic")
        else []
    )
    cashier_items = navigation_items_for_profile(
        cashier_items,
        active_company.business_type if active_company else None,
        tracking_modes=tracking_modes,
    )
    cashier_more_items = navigation_items_for_profile(
        cashier_more_items,
        active_company.business_type if active_company else None,
        tracking_modes=tracking_modes,
    )
    if active_license:
        cashier_items = [
            (label, name) for label, name in cashier_items
            if not NAV_FEATURES.get(name)
            or feature_is_enabled(active_license, NAV_FEATURES[name])
        ]
        cashier_more_items = [
            (label, name) for label, name in cashier_more_items
            if not NAV_FEATURES.get(name)
            or feature_is_enabled(active_license, NAV_FEATURES[name])
        ]

    return {
        "nav_groups": groups,
        "cashier_nav": cashier_items,
        "cashier_more_nav": cashier_more_items,
        "can_manage_company": can_manage_company,
        "cur_url": cur,
        "company_name": CompanySettings.get(active_company).name if active_company else "",
        "theme_css": theme_css_for_config(CompanySettings.get(active_company).theme_config if active_company else {}),
        "rates_chip": chip,
        "installation_conflict": bool(getattr(request, "company_conflict", False)),
        "active_license_plan": active_license["plan"].upper() if active_license else "",
        "active_license_max_workstations": active_license["max_workstations"] if active_license else None,
    }
