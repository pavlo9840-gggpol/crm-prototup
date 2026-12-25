from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import Customer, CustomerInteraction
from core.tests_tenant_helpers import create_test_company


class CustomerExperienceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(username="customer-owner", password="test-password")
        cls.other_owner = User.objects.create_user(username="other-customer-owner", password="test-password")
        cls.company = create_test_company(cls.owner, "Customer experience shop")
        cls.other_company = create_test_company(cls.other_owner, "Other customer shop")
        cls.customer = Customer.objects.create(
            company=cls.company, name="Оптовий клієнт", phone="+380501112233", segment="wholesale",
        )
        cls.other_customer = Customer.objects.create(
            company=cls.other_company, name="Інший клієнт", phone="+380671112233",
        )

    def test_customer_list_filters_by_segment(self):
        self.client.force_login(self.owner)

        response = self.client.get(reverse("customer_list"), {"segment": "wholesale"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.customer.name)
        self.assertNotContains(response, self.other_customer.name)

    def test_contact_is_recorded_with_user_and_optional_follow_up(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            reverse("customer_interaction_add", args=[self.customer.pk]),
            {
                "interaction_type": "call",
                "summary": "Узгодили повторне замовлення",
                "follow_up_date": "2030-04-15",
            },
        )

        self.assertRedirects(response, reverse("customer_detail", args=[self.customer.pk]))
        interaction = CustomerInteraction.objects.get(customer=self.customer)
        self.assertEqual(interaction.company, self.company)
        self.assertEqual(interaction.created_by, self.owner)
        self.assertEqual(interaction.follow_up_date, date(2030, 4, 15))

    def test_contact_endpoint_rejects_foreign_customer_and_blank_summary(self):
        self.client.force_login(self.owner)

        foreign_response = self.client.post(
            reverse("customer_interaction_add", args=[self.other_customer.pk]),
            {"interaction_type": "note", "summary": "Не має бути додано"},
        )
        invalid_response = self.client.post(
            reverse("customer_interaction_add", args=[self.customer.pk]),
            {"interaction_type": "note", "summary": "   "},
        )

        self.assertEqual(foreign_response.status_code, 404)
        self.assertRedirects(invalid_response, reverse("customer_detail", args=[self.customer.pk]))
        self.assertFalse(CustomerInteraction.objects.exists())

    def test_customer_account_shows_segment_and_contact_history(self):
        CustomerInteraction.objects.create(
            company=self.company,
            customer=self.customer,
            interaction_type="message",
            summary="Надіслано прайс",
            created_by=self.owner,
        )
        self.client.force_login(self.owner)

        response = self.client.get(reverse("customer_detail", args=[self.customer.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Оптовий")
        self.assertContains(response, "Надіслано прайс")
        self.assertContains(response, "Історія контактів")
