from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.test import TestCase

from core.models import Company, Sale, Shift


class KramoUpdatePreflightTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            "preflight-owner", "owner@example.test", "Strong-Password-123"
        )
        # The legacy test bootstrap may create one local shop without assigning
        # its owner. Reuse the sole installation shop regardless of owner.
        self.company = Company.objects.order_by("pk").first()
        if self.company is None:
            self.company = Company.objects.create(
                name="Preflight test shop",
                slug="preflight-test-shop",
                owner=self.user,
            )
        else:
            self.company.owner = self.user
            self.company.save(update_fields=["owner"])

    def test_empty_store_passes_preflight(self):
        output = StringIO()
        call_command("kramo_update_preflight", stdout=output)
        self.assertIn("відкритих операцій немає", output.getvalue())

    def test_open_shift_and_held_sale_block_preflight_with_counts(self):
        Shift.objects.create(company=self.company, cashier=self.user)
        Sale.objects.create(company=self.company, cashier=self.user, status=Sale.HELD)
        errors = StringIO()
        with self.assertRaisesRegex(CommandError, "Резервну копію ще не створювали"):
            call_command("kramo_update_preflight", stderr=errors)
        self.assertIn("відкриті касові зміни: 1", errors.getvalue())
        self.assertIn("відкладені продажі: 1", errors.getvalue())

    def test_ambiguous_legacy_stores_fail_closed(self):
        Company.objects.create(
            name="Second legacy shop",
            slug="second-legacy-shop",
            owner=self.user,
        )
        with self.assertRaises(CommandError):
            call_command("kramo_update_preflight")
