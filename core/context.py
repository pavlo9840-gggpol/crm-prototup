from .models import CompanySettings
from .theme_config import theme_css_for_config
from .business_profiles import navigation_items_for_profile

CASHIER_NAV = [
    ("Каса", "pos"), ("Продажі та повернення", "sale_list"),
    ("Клієнти", "customer_list"), ("Відкладені чеки", "held_list"),
    ("Зміна", "shift"), ("Готівка", "drawer"),
]
NAV_GROUPS = {
    "manager": [
        ("Огляд", [("Головна", "dashboard")]),
        ("Продажі та закупівлі", [
            ("Продажі та повернення", "sale_list"), ("Продажі менеджерів", "manager_sales"),
            ("Клієнти", "customer_list"), ("Замовлення клієнтів", "orders"),
            ("Приймання накладної", "receive_home"), ("Відправлення", "shipment_list"),
            ("Закупівлі", "purchase_list"), ("Замовлення постачальникам", "purchase_order_list"),
        ]),
        ("Товари та склад", [
            ("Товари", "product_list"), ("Категорії", "category_list"),
            ("Залишки", "inventory"),
            ("Інвентаризація", "inventory_count_list"), ("Рух товарів", "inventory_movements"),
            ("Списання / коригування", "adjustment_list"), ("Імпорт / експорт товарів", "product_import"),
            ("Партії та терміни", "stock_batches"), ("Серійні номери / IMEI", "stock_serials"),
            ("Гарантійні звернення", "warranty_claims"),
        ]),
        ("Постачальники та ціни", [
            ("Постачальники", "supplier_list"), ("Прайси постачальників", "supplier_prices"),
            ("Курси валют", "rates"), ("Націнки клієнтів", "markup_list"),
            ("Правила цін", "price_rules"), ("Контроль цін і маржі", "price_review"),
            ("Підбір за авто", "car_parts"), ("Каталог запчастин", "catalogue_home"),
            ("Аналоги та OE-номери", "crossrefs"), ("Імпорт OE-номерів", "parts_import"),
        ]),
        ("Фінанси", [
            ("Доходи та витрати", "finance_ledger"), ("Взаєморозрахунки", "settlements_home"),
            ("Банківські рахунки", "bank_ledger"), ("Денний звіт", "report_daily"),
            ("Місячний звіт", "report_monthly"), ("Рейтинг товарів", "report_top"),
            ("Прибуток і маржа", "report_profit"), ("Звіт залишків", "report_stock"),
            ("Друк залишків", "print_stock_report"), ("Друк руху товарів", "print_movement_report"),
            ("Зарплата менеджерів", "payroll"), ("Плани оплати", "pay_plans"),
        ]),
    ],
    "admin": [
        ("Адміністрування", [
            ("Користувачі", "user_list"), ("Профіль магазину", "business_profile"),
            ("Реквізити та рахунки", "company_settings"), ("Шаблони документів", "designer_home"),
            ("Дизайн інтерфейсу", "design_settings"), ("Резервні копії", "backup"),
            ("Ліцензія", "activate_license"),
        ]),
    ],
}
NAV_MODE_LABELS = {
    "cashier": "Касир",
    "manager": "Керівник",
    "admin": "Адміністратор",
}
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
    "Огляд": "🏠", "Продажі та закупівлі": "🧾",
    "Товари та склад": "📦", "Постачальники та ціни": "🏷️",
    "Фінанси": "₴", "Адміністрування": "⚙️",
}


def available_nav_modes(user, membership, company_access):
    if not company_access:
        return []
    role = membership.role if membership and membership.is_active else ""
    if user.is_superuser or role in ("owner", "admin"):
        return ["cashier", "manager", "admin"]
    if role == "manager":
        return ["cashier", "manager"]
    if role == "cashier":
        return ["cashier"]
    return []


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
    modes = available_nav_modes(u, membership, company_access)
    default_mode = (
        "admin" if modes and modes[-1] == "admin"
        else "manager" if "manager" in modes
        else "cashier" if "cashier" in modes
        else ""
    )
    nav_mode = request.session.get("kramo_nav_mode", default_mode)
    if nav_mode not in modes:
        nav_mode = default_mode

    tracking_modes = None
    if active_company and can_manage_company:
        from .models import Product
        tracking_modes = Product.objects.filter(
            company=active_company, is_active=True
        ).values_list("tracking_mode", flat=True)

    from .license_entitlements import NAV_FEATURES, feature_is_enabled
    active_license = getattr(request, "active_license", None)
    groups = []
    if can_manage_company and nav_mode in NAV_GROUPS:
        for title, items in NAV_GROUPS[nav_mode]:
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
            if not items:
                continue
            rows = [{"label": lbl, "name": name, "active": name == cur} for lbl, name in items]
            groups.append({
                "title": title, "icon": ICONS.get(title, "•"), "items": rows,
                "has_active": any(r["active"] for r in rows), "single": len(rows) == 1,
            })

    chip = []
    if can_manage_company and nav_mode == "manager":
        try:
            from . import currency
            late = currency.latest_rates()
            chip = [{"code": k, "rate": late[k].rate, "stale": currency.is_stale(late[k])}
                    for k in ("EUR", "USD") if k in late]
        except Exception:
            chip = []

    cashier_items = CASHIER_NAV if (
        nav_mode == "cashier" and active_company and company_access
        and (not membership or membership.role != "mechanic")
    ) else MECHANIC_NAV if membership and membership.role == "mechanic" else []
    cashier_items = navigation_items_for_profile(
        cashier_items,
        active_company.business_type if active_company else None,
        tracking_modes=tracking_modes,
    )
    if active_license:
        cashier_items = [
            (label, name) for label, name in cashier_items
            if not NAV_FEATURES.get(name)
            or feature_is_enabled(active_license, NAV_FEATURES[name])
        ]

    return {
        "nav_groups": groups,
        "cashier_nav": cashier_items,
        "nav_modes": [
            {"id": mode, "label": NAV_MODE_LABELS[mode], "active": mode == nav_mode}
            for mode in modes
        ],
        "nav_mode": nav_mode,
        "nav_mode_label": NAV_MODE_LABELS.get(nav_mode, ""),
        "show_sidebar": can_manage_company and nav_mode in NAV_GROUPS,
        "can_manage_company": can_manage_company,
        "cur_url": cur,
        "company_name": CompanySettings.get(active_company).name if active_company else "",
        "theme_css": theme_css_for_config(CompanySettings.get(active_company).theme_config if active_company else {}),
        "rates_chip": chip,
        "installation_conflict": bool(getattr(request, "company_conflict", False)),
        "active_license_plan": active_license["plan"].upper() if active_license else "",
        "active_license_max_workstations": active_license["max_workstations"] if active_license else None,
    }
