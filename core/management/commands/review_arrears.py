"""Report legacy rollover invoices for reconciliation. Does not modify records."""
from django.core.management.base import BaseCommand
from django.db.models import Q, Sum

from core.models import Payment, StudentFee
from core.services import ZERO


class Command(BaseCommand):
    help = "Count legacy Previous Term Arrears invoices without changing any account."

    def add_arguments(self, parser):
        parser.add_argument("--details", action="store_true", help="Include local invoice and record IDs.")
        parser.add_argument("--school", type=int, help="Limit the report to a school ID.")

    def handle(self, *args, **options):
        fees = StudentFee.objects.filter(category__name__iexact="Previous Term Arrears")
        if options["school"] is not None:
            fees = fees.filter(term__session__school_id=options["school"])
        fees = fees.annotate(paid=Sum("allocations__amount_allocated",
                                     filter=Q(allocations__payment__status=Payment.STATUS_ACTIVE)))
        count = 0
        open_rows = 0
        for fee in fees.order_by("student_id", "term_id", "pk").iterator():
            count += 1
            paid = fee.paid or ZERO
            balance = fee.net_amount - paid
            open_rows += int(balance > ZERO)
            if options["details"]:
                self.stdout.write(f"Student #{fee.student_id}  Term #{fee.term_id}  {fee.invoice_number}"
                                  f"  Net {fee.net_amount:.2f}  Allocated {paid:.2f}  Balance {balance:.2f}")
        self.stdout.write(f"Legacy arrears invoices found: {count}. Open: {open_rows}.")
        if count:
            self.stdout.write("Compare each with prior invoices and receipts before collecting. "
                              "A category match alone does not prove duplication.")
        allocations = StudentFee.objects.annotate(
            paid=Sum("allocations__amount_allocated", filter=Q(allocations__payment__status=Payment.STATUS_ACTIVE))
        ).filter(paid__gt=0).order_by("pk")
        if options["school"] is not None:
            allocations = allocations.filter(term__session__school_id=options["school"])
        excess = 0
        for fee in allocations.iterator():
            if fee.paid > fee.net_amount:
                excess += 1
                if options["details"]:
                    self.stdout.write(f"Overallocated  Student #{fee.student_id}  Term #{fee.term_id}  "
                                      f"{fee.invoice_number}  Excess {fee.paid - fee.net_amount:.2f}")
        self.stdout.write(f"Invoices with active allocations above the net charge: {excess}.")
