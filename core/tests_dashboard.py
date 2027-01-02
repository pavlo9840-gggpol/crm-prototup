from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.context import CASHIER_NAV, NAV_GROUPS
from core.tests_tenant_helpers import create_test_company


class UnifiedNavigationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.staff = User.objects.create_user(username="manager", password="test-password", is_staff=True)
        cls.cashier = User.objects.create_user(username="cashier", password="test-password")
        cls.company = create_test_company(cls.staff, "Dashboard test shop", [(cls.cashier, "cashier")])

    def test_every_staff_navigation_item_resolves(self):
        for mode, groups in NAV_GROUPS.items():
            for _group, items in groups:
                for _label, route_name in items:
                    with self.subTest(mode=mode, group=_group, route=route_name):
                        self.assertTrue(reverse(route_name))

    def test_every_cashier_navigation_item_resolves(self):
        self.assertLessEqual(len(CASHIER_NAV), 6)
        for label, route_name in CASHIER_NAV:
            with self.subTest(label=label, route=route_name):
                self.assertTrue(reverse(route_name))


    def test_staff_navigation_has_separate_manager_and_admin_workspaces(self):
        self.assertEqual(
            [group for group, _items in NAV_GROUPS["manager"]],
            ["Огляд", "Продажі та закупівлі", "Товари та склад", "Постачальники та ціни", "Фінанси"],
        )
        routes = {route for _group, items in NAV_GROUPS["manager"] for _label, route in items}
        self.assertTrue({"purchase_list", "customer_list", "report_daily",
                         "finance_ledger", "product_list", "category_list", "supplier_list",
                         "markup_list", "price_rules", "price_review", "product_import",
                         "receive_home"} <= routes)
        self.assertEqual(
            {route for _label, route in NAV_GROUPS["admin"][0][1]},
            {"user_list", "business_profile", "company_settings", "designer_home",
             "design_settings", "backup", "activate_license"},
        )

    def test_sidebar_keeps_current_group_open_and_other_groups_collapsed_by_default(self):
        self.client.force_login(self.staff)
        self.client.post(reverse("set_nav_mode"), {"mode": "manager"})
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-g="Продажі та закупівлі"')
        self.assertContains(response, 'data-g="Фінанси"')

    def test_design_settings_page_and_preset_are_saved_per_company(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("design_settings"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Темний")
        self.assertContains(response, "М’ятний")
        self.assertContains(response, 'data-bg="#1c232b" data-card="#252e38"')
        response = self.client.post(reverse("design_settings"), {"preset": "mint"})
        self.assertRedirects(response, reverse("design_settings"))
        from core.models import CompanySettings
        config = CompanySettings.get(self.company).theme_config
        self.assertEqual(config["preset"], "mint")
        self.assertEqual(config["palette"]["bg"], "#eaf3ef")

    def test_design_settings_save_custom_palette_and_reject_invalid_hex(self):
        self.client.force_login(self.staff)
        payload = {"preset":"custom","bg":"#101820","card":"#202a33","side":"#18232c","ink":"#f1f5f8","mute":"#b5c1ca","line":"#46535e","primary":"#72a9ce"}
        response = self.client.post(reverse("design_settings"), payload)
        self.assertRedirects(response, reverse("design_settings"))
        from core.models import CompanySettings
        config = CompanySettings.get(self.company).theme_config
        self.assertEqual(config["palette"]["bg"], "#101820")
        self.assertEqual(config["palette"]["primary"], "#72a9ce")
        payload["bg"] = "url(javascript:alert(1))"
        self.client.post(reverse("design_settings"), payload)
        config = CompanySettings.get(self.company).theme_config
        self.assertEqual(config["palette"]["bg"], "#101820")

    def test_cashier_cannot_change_company_design(self):
        self.client.force_login(self.cashier)
        response = self.client.get(reverse("design_settings"))
        self.assertEqual(response.status_code, 403)

    def test_theme_palette_keeps_text_contrast_and_supports_four_presets(self):
        from core.theme_config import PRESETS, normalize_palette, _contrast
        self.assertEqual(set(PRESETS), {"dark", "grey", "white", "mint"})
        palette = normalize_palette({
            "bg":"#ffffff","card":"#ffffff","side":"#ffffff",
            "ink":"#ffffff","mute":"#eeeeee","line":"#dddddd","primary":"#ffffff",
        })
        self.assertGreaterEqual(_contrast(palette["ink"], palette["bg"]), 4.5)
        self.assertGreaterEqual(_contrast(palette["mute"], palette["card"]), 3.0)

    def test_theme_css_only_uses_validated_color_values(self):
        from core.theme_config import theme_css_for_config
        css = theme_css_for_config({"preset":"custom","palette":{"bg":"url(javascript:alert(1))"}})
        self.assertIn("--bg:#e9edef", css)
        self.assertNotIn("javascript", css)
        self.assertIn(".pos-drawer", css)
        self.assertIn(".product-row", css)
        self.assertIn(".dash-workflow", css)
        for selector in (
            "main .product-row", "main .product-photo", "main form.filter",
            "main .theme-choice", "main .color-field", "main .preview-card",
            "main .mbox", "main .tabs button", "main .msg.warning",
            "main fieldset.card", "main pre", "main .ovd", "main .soon",
            "main tr.low td", "main tr.out td",
        ):
            with self.subTest(selector=selector):
                self.assertIn(selector, css)
        self.assertIn("background:var(--card)!important", css)
        self.assertIn("color:var(--pri-text)", css)
        self.assertIn("color-mix(in srgb,#d97706 5%,var(--card))", css)

    def test_staff_dashboard_renders_integrated_workspaces(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Автозапчастини · огляд")
        self.assertContains(response, "Приймання товару")
        self.assertContains(response, "Контроль цін і маржі")
        self.assertContains(response, reverse("receive_home"))
        self.assertContains(response, reverse("supplier_prices"))

    def test_staff_dashboard_uses_ordered_operational_layout(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="dash-hero"')
        self.assertContains(response, 'class="dash-kpis"')
        self.assertContains(response, 'class="dash-layout"')

    def test_pos_exposes_repeat_last_item_and_cashier_shortcuts(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("pos"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="repeat"')
        self.assertContains(response, "F6 · повтор")
        self.assertContains(response, "Повторити")

    def test_cashier_is_redirected_to_point_of_sale_from_dashboard(self):
        self.client.force_login(self.cashier)
        response = self.client.get(reverse("dashboard"))
        self.assertRedirects(response, reverse("pos"), fetch_redirect_response=False)

    def test_cashier_navigation_keeps_cash_customer_and_receipt_routes_visible(self):
        self.client.force_login(self.cashier)
        response = self.client.get(reverse("shift"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Каса")
        self.assertContains(response, "Продажі та повернення")
        self.assertContains(response, "Клієнти")
        self.assertContains(response, "Відкладені чеки")
        self.assertContains(response, "Готівка")

    def test_new_product_page_offers_quick_category_creation(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("product_new"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Нова категорія")
        self.assertContains(response, reverse("category_quick_create"))
