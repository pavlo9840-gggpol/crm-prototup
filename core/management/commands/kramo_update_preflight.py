"""Refuse a desktop update while operational workflows are still open.

Run only after the local service has been stopped, so no new writes can race
between this check and the updater's consistent backup.
"""
from django.core.management.base import BaseCommand, CommandError

from core.models import Company, PurchaseOrder, Sale, SaleItem, SaleReturn, Shift


class Command(BaseCommand):
    help = "Check whether it is safe to take the Kramo update backup."

    def handle(self, *args, **options):
        companies = Company.objects.order_by("pk")
        if companies.count() != 1:
            raise CommandError(
                "Не вдалося однозначно визначити локальний магазин. "
                "Оновлення зупинено без змін."
            )
        company = companies.first()

        checks = [
            ("відкриті касові зміни",
             Shift.objects.filter(company=company, closed_at__isnull=True).count()),
            ("відкладені продажі",
             Sale.objects.filter(company=company, status=Sale.HELD).count()),
            ("товари під замовлення, що очікують видачі",
             SaleItem.objects.filter(
                 company=company, source=SaleItem.SUPPLIER,
                 fulfil_status__in=(SaleItem.ORDERED, SaleItem.ARRIVED),
             ).count()),
            ("незавершені замовлення постачальникам",
             PurchaseOrder.objects.filter(
                 company=company,
                 status__in=(PurchaseOrder.SENT, PurchaseOrder.CONFIRMED, PurchaseOrder.PARTIAL),
             ).count()),
            ("повернення, що очікують виплати",
             SaleReturn.objects.filter(company=company, refund_method="pending").count()),
        ]
        pending = [(label, count) for label, count in checks if count]
        if pending:
            self.stderr.write(self.style.ERROR(
                "Оновлення відкладено: спочатку завершіть незакриті операції:"
            ))
            for label, count in pending:
                self.stderr.write(f"  - {label}: {count}")
            raise CommandError(
                "Після завершення операцій повторіть оновлення. "
                "Резервну копію ще не створювали."
            )

        self.stdout.write(self.style.SUCCESS(
            "Перевірка пройдена: відкритих операцій немає; можна створювати backup."
        ))
