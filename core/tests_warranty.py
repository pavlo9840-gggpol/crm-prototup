from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core import services
from core.forms import ProductForm
from core.models import Product, StockSerialUnit, Supplier, WarrantyClaim
from core.tests_tenant_helpers import create_test_company


D = Decimal


class WarrantyWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(username="warranty-owner", password="test-password")
        cls.other_owner = User.objects.create_user(username="warranty-other-owner", password="test-password")
        cls.company = create_test_company(cls.owner, "Electronics warranty shop")
        cls.company.business_type = "electronics"
        cls.company.save(update_fields=["business_type"])
        cls.other_company = create_test_company(cls.other_owner, "Other warranty shop")
        cls.other_company.business_type = "electronics"
        cls.other_company.save(update_fields=["business_type"])
        cls.supplier = Supplier.objects.create(company=cls.company, name="Device supplier")
        cls.product = Product.objects.create(
            company=cls.company, name="Phone", sku="PHONE-1", price=D("1000"),
            cost_price=D("700"), tracking_mode="serial", warranty_months=12,
        )

    def receive_and_sell(self, product=None, serial="IMEI-123456789012345", company=None, user=None):
        product = product or self.product
        company = company or self.company
        user = user or self.owner
        supplier = Supplier.objects.filter(company=company).first()
        if not supplier:
            supplier = Supplier.objects.create(company=company, name="Other device supplier")
        services.create_purchase(
            user, supplier, [(product, D("1"), D("700"), "", None, [serial])], company=company,
        )
        sale = services.finalize_sale(
            user, [(product, D("1"), product.price, {"serial_number": serial})],
            "cash", None, None, company=company,
        )
        return sale, StockSerialUnit.objects.get(company=company, normalized_serial=serial.replace("-", ""))

    def test_warranty_expiry_uses_calendar_months_and_clamps_month_end(self):
        self.assertEqual(services.warranty_expiration(date(2024, 1, 31), 1), date(2024, 2, 29))
        self.assertIsNone(services.warranty_expiration(date(2024, 1, 1), 0))

    def test_product_warranty_term_has_a_safe_form_limit(self):
        form = ProductForm({"warranty_months": "121"}, company=self.company)

        self.assertFalse(form.is_valid())
        self.assertIn("warranty_months", form.errors)

    def test_sale_snapshots_product_warranty_and_return_clears_active_term(self):
        sale, unit = self.receive_and_sell()
        sold_on = timezone.localtime(sale.created_at).date()
        self.assertEqual(unit.warranty_expires_on, services.warranty_expiration(sold_on, 12))
        self.client.force_login(self.owner)
        serial_response = self.client.get(reverse("stock_serials") + "?status=sold")
        self.assertContains(serial_response, "Гарантія до")
        self.assertContains(serial_response, "Нове")

        self.product.warranty_months = 24
        self.product.save(update_fields=["warranty_months"])
        unit.refresh_from_db()
        self.assertEqual(unit.warranty_expires_on, services.warranty_expiration(sold_on, 12))

        services.create_return(self.owner, sale, {sale.items.get().pk: D("1")}, company=self.company)
        unit.refresh_from_db()
        self.assertEqual(unit.status, StockSerialUnit.IN_STOCK)
        self.assertIsNone(unit.warranty_expires_on)

    def test_claim_lifecycle_is_saved_and_closed_with_a_resolution(self):
        sale, unit = self.receive_and_sell()
        expiry = unit.warranty_expires_on
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("warranty_claim_create", args=[unit.pk]),
            {"reported_issue": "Телефон не заряджається"},
        )
        self.assertRedirects(response, reverse("warranty_claims"))
        claim = WarrantyClaim.objects.get(serial_unit=unit)
        self.assertEqual(claim.created_by, self.owner)
        self.assertEqual(claim.status, WarrantyClaim.OPEN)
        self.assertIsNone(claim.closed_at)
        services.create_return(self.owner, sale, {sale.items.get().pk: D("1")}, company=self.company)
        claim.refresh_from_db()
        self.assertEqual(claim.warranty_expires_on, expiry)
        claim_list = self.client.get(reverse("warranty_claims"))
        self.assertContains(claim_list, "Телефон не заряджається")
        self.assertContains(claim_list, sale.number)
        self.assertContains(claim_list, expiry.strftime("%d.%m.%Y"))
        self.assertEqual(self.client.get(reverse("warranty_claim_edit", args=[claim.pk])).status_code, 200)

        response = self.client.post(
            reverse("warranty_claim_edit", args=[claim.pk]),
            {"status": WarrantyClaim.RESOLVED, "resolution": "Замінено роз'єм заряджання"},
        )
        self.assertRedirects(response, reverse("warranty_claims"))
        claim.refresh_from_db()
        self.assertEqual(claim.status, WarrantyClaim.RESOLVED)
        self.assertEqual(claim.updated_by, self.owner)
        self.assertIsNotNone(claim.closed_at)

    def test_claim_cannot_be_created_for_unsold_or_foreign_serial(self):
        in_stock = StockSerialUnit.objects.create(
            company=self.company, product=self.product, serial_number="IN-STOCK-123",
        )
        _sale, foreign_unit = self.receive_and_sell(
            product=Product.objects.create(
                company=self.other_company, name="Foreign phone", sku="FOREIGN-PHONE",
                price=D("500"), tracking_mode="serial", warranty_months=12,
            ),
            serial="FOREIGN-IMEI-123456",
            company=self.other_company,
            user=self.other_owner,
        )
        self.client.force_login(self.owner)

        in_stock_response = self.client.post(
            reverse("warranty_claim_create", args=[in_stock.pk]),
            {"reported_issue": "Не має бути прийнято"},
        )
        foreign_response = self.client.post(
            reverse("warranty_claim_create", args=[foreign_unit.pk]),
            {"reported_issue": "Не має бути прийнято"},
        )

        self.assertEqual(in_stock_response.status_code, 404)
        self.assertEqual(foreign_response.status_code, 404)
        self.assertFalse(WarrantyClaim.objects.exists())

    def test_warranty_routes_are_blocked_for_non_electronics_profile(self):
        self.other_company.business_type = "general_retail"
        self.other_company.save(update_fields=["business_type"])
        self.client.force_login(self.other_owner)

        response = self.client.get(reverse("warranty_claims"))

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Електроніка та техніка", status_code=403)
