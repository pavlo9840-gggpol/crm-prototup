from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from unittest.mock import patch
from django.urls import reverse

from core.models import (Category, Company, Customer, StaffMembership, Product, StockAdjustment, StockMovement,
                         FinanceEntry, BankAccount, BankTransaction, SettlementPayment, Shipment, Supplier, PurchaseOrder, PurchaseOrderItem, Purchase, Sale, SupplierClaim, InventoryCount, InventoryCountItem, PurchaseItem, SupplierReturn, StockBatch, StockSerialUnit)


class StaffAccessControlTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.staff = User.objects.create_user(
            username="inventory-manager", password="test-password", is_staff=True
        )
        cls.company = Company.objects.create(name="Inventory test shop", slug="inventory-test-shop", owner=cls.staff)
        StaffMembership.objects.create(company=cls.company, user=cls.staff, role="owner")
        cls.cashier = User.objects.create_user(
            username="inventory-cashier", password="test-password", is_staff=False
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="Oil filter",
            brand="FILTERCO",
            sku="OF-ACCESS-01",
            current_stock=Decimal("5.000"),
            price=Decimal("20.00"),
            cost_price=Decimal("12.00"),
        )

    def test_cashier_cannot_open_staff_product_and_reference_data_forms(self):
        self.client.force_login(self.cashier)
        for route in (
            "product_list",
            "product_new",
            "category_list",
            "category_new",
            "supplier_list",
            "supplier_new",
        ):
            with self.subTest(route=route):
                response = self.client.get(reverse(route))
                self.assertEqual(response.status_code, 403)

    def test_staff_can_open_product_and_reference_data_forms(self):
        self.client.force_login(self.staff)
        for route in (
            "product_list",
            "product_new",
            "category_list",
            "category_new",
            "supplier_list",
            "supplier_new",
        ):
            with self.subTest(route=route):
                response = self.client.get(reverse(route))
                self.assertEqual(response.status_code, 200)

    def test_manager_can_create_category_from_product_form_without_leaving_it(self):
        self.client.force_login(self.staff)
        parent = Category.objects.create(company=self.company, name="Автохімія")
        response = self.client.post(
            reverse("category_quick_create"),
            {"name": "Оливи", "parent": parent.pk},
        )
        self.assertEqual(response.status_code, 200)
        category = Category.objects.get(company=self.company, name="Оливи")
        self.assertEqual(category.parent, parent)
        self.assertEqual(response.json(), {"id": category.pk, "label": "Автохімія → Оливи"})

    def test_quick_category_creation_rejects_foreign_parent_and_cashier(self):
        foreign_company = Company.objects.create(
            name="Other category shop", slug="other-category-shop", owner=self.cashier
        )
        foreign_parent = Category.objects.create(company=foreign_company, name="Foreign")
        self.client.force_login(self.staff)
        response = self.client.post(
            reverse("category_quick_create"),
            {"name": "Not allowed", "parent": foreign_parent.pk},
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Category.objects.filter(company=self.company, name="Not allowed").exists())

        self.client.force_login(self.cashier)
        response = self.client.post(
            reverse("category_quick_create"),
            {"name": "Unauthorized", "parent": ""},
        )
        self.assertEqual(response.status_code, 403)

    def test_cashier_cannot_change_inventory_even_with_direct_post(self):
        self.client.force_login(self.cashier)
        response = self.client.post(
            reverse("inventory_adjust"),
            {
                "product": self.product.pk,
                "kind": "surplus",
                "quantity": "3.000",
                "reason": "other",
                "note": "direct URL permission test",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.product.refresh_from_db()
        self.assertEqual(self.product.current_stock, Decimal("5.000"))
        self.assertEqual(StockAdjustment.objects.count(), 0)
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 0)

    def test_cashier_cannot_import_supplier_prices_or_edit_cross_references(self):
        self.client.force_login(self.cashier)
        protected_gets = ("supplier_prices", "crossrefs", "markup_list")
        for route in protected_gets:
            with self.subTest(route=route):
                self.assertEqual(self.client.get(reverse(route)).status_code, 403)

        # Direct POSTs must be denied before parsing files or applying price changes.
        for route in ("price_map", "price_apply"):
            with self.subTest(route=route):
                self.assertEqual(self.client.post(reverse(route), {"supplier": "1"}).status_code, 403)

        self.assertEqual(
            self.client.post(reverse("crossrefs"), {"act": "add", "a": "A-1", "b": "B-1"}).status_code,
            403,
        )

    def test_local_owner_can_manage_staff_and_backups(self):
        User = get_user_model()
        root = User.objects.create_superuser(
            username="system-root",
            email="root@example.invalid",
            password="test-password",
        )
        # A global superuser is not allowed to guess a store when several
        # legacy stores exist; grant this recovery admin explicit store scope.
        StaffMembership.objects.create(company=self.company, user=root, role="admin")

        self.client.force_login(self.cashier)
        for route in ("user_list", "user_new", "backup"):
            with self.subTest(user=self.cashier.username, route=route):
                self.assertEqual(self.client.get(reverse(route)).status_code, 403)

        self.client.force_login(self.staff)
        for route in ("user_list", "user_new"):
            with self.subTest(user=self.staff.username, route=route):
                self.assertEqual(self.client.get(reverse(route)).status_code, 200)
        self.assertEqual(self.client.get(reverse("backup")).status_code, 200)

        self.client.force_login(root)
        for route in ("user_list", "user_new", "backup"):
            with self.subTest(user=root.username, route=route):
                self.assertEqual(self.client.get(reverse(route)).status_code, 200)

    def test_navigation_modes_are_available_only_to_authorized_staff_roles(self):
        StaffMembership.objects.create(company=self.company, user=self.cashier, role="cashier")

        self.client.force_login(self.staff)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.context["nav_mode"], "admin")
        self.assertEqual(
            [mode["id"] for mode in response.context["nav_modes"]],
            ["cashier", "manager", "admin"],
        )
        self.assertTrue(response.context["show_sidebar"])
        self.assertContains(response, "Резервні копії")

        response = self.client.post(reverse("set_nav_mode"), {"mode": "manager"})
        self.assertEqual(response.status_code, 302)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.context["nav_mode"], "manager")
        self.assertIn(
            "inventory_count_list",
            [item["name"] for group in response.context["nav_groups"] for item in group["items"]],
        )
        self.assertNotIn(
            "backup",
            [item["name"] for group in response.context["nav_groups"] for item in group["items"]],
        )

        self.client.force_login(self.cashier)
        response = self.client.get(reverse("sale_list"))
        self.assertEqual(response.context["nav_mode"], "cashier")
        self.assertEqual([mode["id"] for mode in response.context["nav_modes"]], ["cashier"])
        self.assertFalse(response.context["show_sidebar"])
        self.assertIn("pos", [name for _label, name in response.context["cashier_nav"]])
        customer = Customer.objects.create(
            company=self.company, name="Read-only customer", phone="+380000000000",
            total_spent=Decimal("125.00"),
        )
        response = self.client.get(reverse("customer_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, customer.name)
        self.assertContains(response, customer.phone)
        self.assertNotContains(response, "125.00")
        self.assertNotContains(response, "Відкрити рахунок")
        self.assertEqual(self.client.get(reverse("customer_detail", args=[customer.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("customer_edit", args=[customer.pk])).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("set_nav_mode"), {"mode": "admin"}).status_code,
            403,
        )

    def test_cashier_cannot_create_users_or_trigger_backup_by_direct_post(self):
        User = get_user_model()
        before = User.objects.count()
        self.client.force_login(self.cashier)

        user_response = self.client.post(
            reverse("user_new"),
            {
                "username": "unauthorized-new-user",
                "first_name": "No",
                "role": "admin",
                "is_active": "on",
                "password": "test-password",
            },
        )
        backup_response = self.client.post(reverse("backup"), {"action": "save"})

        self.assertEqual(user_response.status_code, 403)
        self.assertEqual(backup_response.status_code, 403)
        self.assertEqual(User.objects.count(), before)

    def test_cashier_cannot_access_finance_pricing_payroll_or_stock_reports(self):
        self.client.force_login(self.cashier)
        protected_routes = (
            "purchase_list",
            "purchase_new",
            "price_rules",
            "price_rule_new",
            "price_review",
            "rates",
            "payroll",
            "pay_plans",
            "pay_plan_new",
            "inventory",
            "inventory_movements",
            "report_daily",
            "report_monthly",
            "report_top",
            "report_profit",
            "report_stock",
            "settings_home",
            "company_settings",
            "adjustment_list",
            "designer_home",
            "product_export",
            "product_import",
            "print_stock_report",
            "print_movement_report",
            "finance_ledger",
            "cashflow_report",
            "bank_ledger",
            "bank_export_csv",
            "settlements_home",
            "supplier_balances_report",
        )
        for route in protected_routes:
            with self.subTest(route=route):
                response = self.client.get(reverse(route))
                self.assertEqual(response.status_code, 403)

        # Mutation endpoints must reject direct requests too, without creating rules.
        from core.models import PriceRule
        before = PriceRule.objects.count()
        response = self.client.post(
            reverse("price_rule_new"),
            {"name": "Unauthorized rule", "brand": "FILTERCO", "percent": "99"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(PriceRule.objects.count(), before)

    def test_cashier_cannot_mutate_finance_bank_or_settlement_ledgers_by_direct_post(self):
        self.client.force_login(self.cashier)
        before = {
            "finance": FinanceEntry.objects.count(),
            "accounts": BankAccount.objects.count(),
            "bank": BankTransaction.objects.count(),
            "settlements": SettlementPayment.objects.count(),
        }

        attempts = (
            ("finance ledger", reverse("finance_ledger"), {
                "entry_type": "expense", "category": "rent", "amount": "999.00",
                "payment_method": "cash", "description": "unauthorized",
            }),
            ("bank account", reverse("bank_ledger"), {
                "form_kind": "account", "bank_name": "Test", "iban": "UA000000000000000000000000000",
                "holder": "Test", "currency": "UAH", "opening_balance": "0",
            }),
            ("bank import", reverse("bank_import"), {"account": "1"}),
            ("bank void", reverse("bank_transaction_void", args=[1]), {"reason": "unauthorized"}),
            ("settlement payment", reverse("settlement_payment_new", args=["purchase", 1]), {
                "amount": "999.00", "payment_method": "bank",
            }),
        )
        for label, url, data in attempts:
            with self.subTest(operation=label):
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 403)

        self.assertEqual(FinanceEntry.objects.count(), before["finance"])
        self.assertEqual(BankAccount.objects.count(), before["accounts"])
        self.assertEqual(BankTransaction.objects.count(), before["bank"])
        self.assertEqual(SettlementPayment.objects.count(), before["settlements"])

    def test_manager_cannot_read_or_void_another_company_financial_records(self):
        other_company = Company.objects.create(
            name="Other isolated shop", slug="other-isolated-shop", owner=self.staff
        )
        other_account = BankAccount.objects.create(
            company=other_company, bank_name="Other bank", iban="UA111111111111111111111111111",
            holder="Other shop", currency="UAH",
        )
        other_bank_entry = BankTransaction.objects.create(
            company=other_company, account=other_account, transaction_date="2026-12-03",
            direction=BankTransaction.EXPENSE, category="rent", amount=Decimal("125.00"),
            counterparty="Other shop", created_by=self.staff,
        )
        other_finance_entry = FinanceEntry.objects.create(
            company=other_company, entry_type=FinanceEntry.EXPENSE, category="rent",
            amount=Decimal("250.00"), payment_method="bank", description="Other shop expense",
            created_by=self.staff,
        )

        self.client.force_login(self.staff)
        bank_page = self.client.get(reverse("bank_ledger"))
        finance_page = self.client.get(reverse("finance_ledger"))
        self.assertEqual(bank_page.status_code, 200)
        self.assertEqual(finance_page.status_code, 200)
        self.assertNotContains(bank_page, "Other shop")
        self.assertNotContains(finance_page, "Other shop expense")

        bank_void = self.client.post(
            reverse("bank_transaction_void", args=[other_bank_entry.pk]),
            {"reason": "unauthorized cross-company attempt"},
        )
        finance_void = self.client.post(
            reverse("finance_entry_void", args=[other_finance_entry.pk]),
            {"reason": "unauthorized cross-company attempt"},
        )
        self.assertEqual(bank_void.status_code, 302)
        self.assertEqual(finance_void.status_code, 302)

        other_bank_entry.refresh_from_db()
        other_finance_entry.refresh_from_db()
        self.assertFalse(other_bank_entry.is_void)
        self.assertFalse(other_finance_entry.is_void)
        self.assertIsNone(other_bank_entry.voided_by)
        self.assertIsNone(other_finance_entry.voided_by)



    def test_manager_cannot_view_or_mutate_another_company_shipment_by_direct_id(self):
        other_company = Company.objects.create(
            name="Other shipping shop", slug="other-shipping-shop", owner=self.staff
        )
        foreign_shipment = Shipment.objects.create(
            company=other_company,
            recipient_name="Foreign recipient",
            recipient_phone="+380000000000",
            recipient_city="Other city",
            created_by=self.staff,
        )
        self.client.force_login(self.staff)

        listing = self.client.get(reverse("shipment_list"))
        self.assertEqual(listing.status_code, 200)
        self.assertNotContains(listing, "Foreign recipient")

        with patch("core.shipping_views.create_ttn") as create_ttn, patch(
            "core.shipping_views.track_ttn"
        ) as track_ttn:
            create_response = self.client.post(
                reverse("shipment_create_ttn", args=[foreign_shipment.pk])
            )
            track_response = self.client.post(
                reverse("shipment_track", args=[foreign_shipment.pk])
            )

        self.assertEqual(create_response.status_code, 404)
        self.assertEqual(track_response.status_code, 404)
        create_ttn.assert_not_called()
        track_ttn.assert_not_called()
        foreign_shipment.refresh_from_db()
        self.assertFalse(foreign_shipment.ttn)
        self.assertEqual(foreign_shipment.status, "draft")
        self.assertEqual(foreign_shipment.api_error, "")


    def test_manager_cannot_read_print_export_or_mutate_foreign_purchase_documents(self):
        other_company = Company.objects.create(
            name="Foreign purchase company", slug="foreign-purchase-company", owner=self.staff
        )
        supplier = Supplier.objects.create(
            company=other_company, name="Foreign supplier secret", phone="+380000000001"
        )
        product = Product.objects.create(
            company=other_company, name="Foreign product secret", sku="FOREIGN-PO-01"
        )
        order = PurchaseOrder.objects.create(
            company=other_company, supplier=supplier, user=self.staff,
            number="FOREIGN-PO-SECRET", status=PurchaseOrder.DRAFT,
        )
        item = PurchaseOrderItem.objects.create(
            company=other_company, order=order, product=product,
            quantity=Decimal("3.000"), cost_price=Decimal("10.00"),
        )
        purchase = Purchase.objects.create(
            company=other_company, supplier=supplier, user=self.staff,
            number="FOREIGN-PURCHASE-SECRET", total=Decimal("30.00"),
        )
        foreign_sale = Sale.objects.create(
            company=other_company, cashier=self.staff,
            number="FOREIGN-SALE-SECRET", status=Sale.DONE,
            total=Decimal("30.00"),
        )

        self.client.force_login(self.staff)
        protected_gets = (
            ("purchase_order_detail", [order.pk]),
            ("purchase_order_print", [order.pk]),
            ("purchase_order_export_csv", [order.pk]),
            ("purchase_detail", [purchase.pk]),
            ("sale_detail", [foreign_sale.pk]),
        )
        for route, args in protected_gets:
            with self.subTest(route=route):
                response = self.client.get(reverse(route, args=args))
                self.assertEqual(response.status_code, 404)

        for doc_type, document_id in (
            ("purchase", purchase.pk),
            ("sale_invoice", foreign_sale.pk),
        ):
            with self.subTest(doc_type=doc_type):
                response = self.client.get(
                    reverse("print_docs", kwargs={"doc_type": doc_type}),
                    {"ids": str(document_id)},
                )
                self.assertEqual(response.status_code, 404)

        legacy_sale_print = self.client.get(
            reverse("sale_print", args=[foreign_sale.pk]), follow=True
        )
        self.assertEqual(legacy_sale_print.status_code, 404)
        foreign_sale_return = self.client.post(
            reverse("sale_return", args=[foreign_sale.pk]),
            {"refund_method": "card"},
        )
        self.assertEqual(foreign_sale_return.status_code, 404)

        update = self.client.post(
            reverse("purchase_order_update", args=[order.pk]),
            {"expected_date": "2026-12-10", "note": "unauthorized"},
        )
        status = self.client.post(
            reverse("purchase_order_status", args=[order.pk, "send"])
        )
        receive = self.client.post(
            reverse("purchase_order_receive", args=[order.pk, item.pk]),
            {"quantity": "1.000", "actual_cost": "10.00"},
        )
        for response in (update, status, receive):
            self.assertEqual(response.status_code, 404)

        order.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.DRAFT)
        self.assertEqual(order.note, "")
        self.assertEqual(item.received_quantity, Decimal("0.000"))


    def test_manager_cannot_read_or_mutate_foreign_supplier_claims_or_inventory_counts(self):
        other_company = Company.objects.create(
            name="Foreign claims and stocktake shop",
            slug="foreign-claims-stocktake-shop",
            owner=self.staff,
        )
        supplier = Supplier.objects.create(company=other_company, name="Foreign claim supplier")
        product = Product.objects.create(
            company=other_company, name="Foreign stock item", sku="FOREIGN-STOCK-01",
            current_stock=Decimal("4.000"),
        )
        order = PurchaseOrder.objects.create(
            company=other_company, supplier=supplier, user=self.staff,
            number="FOREIGN-CLAIM-ORDER", status=PurchaseOrder.SENT,
        )
        order_item = PurchaseOrderItem.objects.create(
            company=other_company, order=order, product=product,
            quantity=Decimal("4.000"), received_quantity=Decimal("4.000"),
            cost_price=Decimal("10.00"),
        )
        claim = SupplierClaim.objects.create(
            company=other_company, order=order, order_item=order_item,
            supplier=supplier, kind="damaged", quantity=Decimal("1.000"),
            requested_amount=Decimal("10.00"), description="Foreign confidential claim",
            created_by=self.staff,
        )
        count = InventoryCount.objects.create(
            company=other_company, created_by=self.staff, note="Foreign confidential stocktake",
        )
        count_item = InventoryCountItem.objects.create(
            company=other_company, inventory_count=count, product=product,
            expected_quantity=Decimal("4.000"),
        )

        self.client.force_login(self.staff)
        claim_list = self.client.get(reverse("supplier_claim_list"))
        self.assertEqual(claim_list.status_code, 200)
        self.assertNotContains(claim_list, "Foreign confidential claim")
        self.assertNotContains(claim_list, claim.claim_number)

        foreign_claim_update = self.client.post(
            reverse("supplier_claim_update", args=[claim.pk]),
            {"action": "accept", "supplier_response": "Unauthorized"},
        )
        foreign_claim_create = self.client.post(
            reverse("supplier_claim_create", args=[order.pk, order_item.pk]),
            {"kind": "damaged", "quantity": "1.000", "description": "Unauthorized claim"},
        )
        for response in (foreign_claim_update, foreign_claim_create):
            self.assertEqual(response.status_code, 404)

        for route in ("inventory_count_detail", "inventory_count_print"):
            with self.subTest(route=route):
                response = self.client.get(reverse(route, args=[count.pk]))
                self.assertEqual(response.status_code, 404)
        foreign_count_post = self.client.post(
            reverse("inventory_count_detail", args=[count.pk]),
            {f"counted_{count_item.pk}": "0", "action": "save"},
        )
        self.assertEqual(foreign_count_post.status_code, 404)

        claim.refresh_from_db()
        count_item.refresh_from_db()
        self.assertEqual(claim.status, SupplierClaim.OPEN)
        self.assertEqual(claim.supplier_response, "")
        self.assertIsNone(count_item.counted_quantity)
        self.assertEqual(InventoryCount.objects.filter(company=self.company).count(), 0)


    def test_manager_cannot_return_or_compensate_foreign_purchase_and_cannot_export_foreign_stock(self):
        other_company = Company.objects.create(
            name="Foreign supplier return shop",
            slug="foreign-supplier-return-shop",
            owner=self.staff,
        )
        supplier = Supplier.objects.create(company=other_company, name="Foreign return supplier")
        product = Product.objects.create(
            company=other_company, name="Foreign returned item", sku="FOREIGN-RETURN-01",
            current_stock=Decimal("3.000"),
        )
        purchase = Purchase.objects.create(
            company=other_company, supplier=supplier, user=self.staff,
            number="FOREIGN-RETURN-PURCHASE", total=Decimal("30.00"),
        )
        item = PurchaseItem.objects.create(
            company=other_company, purchase=purchase, product=product,
            quantity=Decimal("3.000"), cost_price=Decimal("10.00"),
        )
        foreign_return = SupplierReturn.objects.create(
            company=other_company, purchase_item=item, supplier=supplier,
            quantity=Decimal("1.000"), unit_cost=Decimal("10.00"),
            compensation_type="credit", reason="Foreign return",
            completed_at=timezone.now(), created_by=self.staff,
        )

        self.client.force_login(self.staff)
        return_response = self.client.post(
            reverse("supplier_return_create", args=[purchase.pk, item.pk]),
            {"quantity": "1.000", "reason": "Unauthorized return", "compensation_type": "credit"},
        )
        compensation_response = self.client.post(
            reverse("supplier_return_compensate", args=[foreign_return.pk]),
            {"kind": "credit", "amount": "10.00", "note": "Unauthorized compensation"},
        )
        self.assertEqual(return_response.status_code, 404)
        self.assertEqual(compensation_response.status_code, 404)

        foreign_adjustment = self.client.post(
            reverse("inventory_adjust"),
            {
                "product": product.pk, "kind": "writeoff", "quantity": "1.000",
                "reason": "other", "note": "Unauthorized foreign stock adjustment",
            },
        )
        self.assertEqual(foreign_adjustment.status_code, 200)
        product.refresh_from_db()
        self.assertEqual(product.current_stock, Decimal("3.000"))
        self.assertFalse(StockAdjustment.objects.filter(product=product).exists())
        self.assertEqual(SupplierReturn.objects.filter(company=other_company).count(), 1)
        self.assertEqual(StockMovement.objects.filter(product=product).count(), 0)

        StockMovement.objects.create(
            company=self.company, product=self.product, movement_type="purchase",
            quantity_change=Decimal("1.000"), balance_after=Decimal("6.000"),
            doc_ref="OWN-STOCK-MOVEMENT-REF", user=self.staff,
        )
        StockMovement.objects.create(
            company=other_company, product=product, movement_type="purchase",
            quantity_change=Decimal("3.000"), balance_after=Decimal("3.000"),
            doc_ref="FOREIGN-STOCK-MOVEMENT-SECRET", user=self.staff,
        )
        export = self.client.get(reverse("inventory_movements"), {"export": "csv"})
        self.assertEqual(export.status_code, 200)
        csv_content = export.content.decode("utf-8-sig")
        self.assertIn("OWN-STOCK-MOVEMENT-REF", csv_content)
        self.assertNotIn("FOREIGN-STOCK-MOVEMENT-SECRET", csv_content)
        self.assertNotIn("Foreign returned item", csv_content)

        StockBatch.objects.create(
            company=other_company, product=product, batch_number="FOREIGN-BATCH-SECRET",
            received_quantity=Decimal("3.000"), remaining_quantity=Decimal("3.000"),
            cost_price=Decimal("10.00"),
        )
        serial_product = Product.objects.create(
            company=other_company, name="Foreign serial product", sku="FOREIGN-SERIAL-01",
            tracking_mode="serial",
        )
        StockSerialUnit.objects.create(
            company=other_company, product=serial_product, serial_number="FOREIGN-IMEI-SECRET",
        )
        batches = self.client.get(reverse("stock_batches"))
        serials = self.client.get(reverse("stock_serials"))
        self.assertEqual(batches.status_code, 200)
        self.assertEqual(serials.status_code, 200)
        self.assertNotContains(batches, "FOREIGN-BATCH-SECRET")
        self.assertNotContains(batches, "Foreign returned item")
        self.assertNotContains(serials, "FOREIGN-IMEI-SECRET")
        self.assertNotContains(serials, "Foreign serial product")
