from django.contrib.auth import get_user_model
from django.test import TestCase

from core.forms import CompanyForm
from core.models import CompanySettings
from core.tests_tenant_helpers import create_test_company


class UkrainianTaxProfileTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        owner = get_user_model().objects.create_user(username="tax-profile-owner", password="test-password")
        cls.company = create_test_company(owner, "Tax profile shop")

    def form_data(self, **overrides):
        data = {
            "name": "Магазин",
            "legal_name": "ФОП Тест",
            "legal_form": "fop",
            "tax_regime": "unified",
            "unified_tax_group": "3",
            "tax_id": "1234567890",
            "vat_id": "",
            "address": "",
            "phone": "",
            "email": "",
            "website": "",
            "receipt_header": "",
            "receipt_footer": "",
            "auto_print_format": "html",
            "vat_rate": "0",
            "pickup_days": "14",
        }
        data.update(overrides)
        return data

    def test_legal_form_and_tax_profile_are_saved_as_business_information(self):
        form = CompanyForm(self.form_data())

        self.assertTrue(form.is_valid(), form.errors)
        settings = form.save(commit=False)
        settings.company = self.company
        settings.save()

        self.assertEqual(settings.legal_form, "fop")
        self.assertEqual(settings.tax_regime, "unified")
        self.assertEqual(settings.unified_tax_group, "3")

    def test_group_is_rejected_when_tax_regime_is_not_unified(self):
        form = CompanyForm(self.form_data(tax_regime="general", unified_tax_group="3"))

        self.assertFalse(form.is_valid())
        self.assertIn("unified_tax_group", form.errors)

    def test_company_settings_omits_tax_calculation_claim(self):
        owner = get_user_model().objects.get(username="tax-profile-owner")
        self.client.force_login(owner)

        response = self.client.get("/settings/company/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "не розраховує податки")
