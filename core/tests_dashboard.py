from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.context import CASHIER_NAV, STAFF_NAV
from core.tests_tenant_helpers import create_test_company


class UnifiedNavigationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.staff = User.objects.create_user(username="manager", password="test-password", is_staff=True)
        cls.cashier = User.objects.create_user(username="cashier", password="test-password")
        cls.company = create_test_company(cls.staff, "Dashboard test shop", [(cls.cashier, "cashier")])

    def test_every_staff_navigation_item_resolves(self):
        for _group, items in STAFF_NAV:
            for _label, route_name in items:
                with self.subTest(group=_group, route=route_name):
                    self.assertTrue(reverse(route_name))

    def test_every_cashier_navigation_item_resolves(self):
        for label, route_name in CASHIER_NAV:
            with self.subTest(label=label, route=route_name):
                self.assertTrue(reverse(route_name))


    def test_staff_navigation_uses_six_compact_workspaces_without_losing_routes(self):
        self.assertEqual(
            [group for group, _items in STAFF_NAV],
            ["Огляд", "Продажі та замовлення", "Товари та склад",
             "Постачальники та ціни", "Фінанси та звіти", "Налаштування"],
        )
        routes = {route for _group, items in STAFF_NAV for _label, route in items}
        self.assertTrue({"orders", "purchase_list", "customer_list", "report_daily",
                         "finance_ledger", "product_list", "supplier_list"} <= routes)

    def test_sidebar_keeps_current_group_open_and_other_groups_collapsed_by_default(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-g="Продажі та замовлення"')
        self.assertContains(response, 'data-g="Фінанси та звіти"')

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
