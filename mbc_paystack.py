"""Optional, one-time MBC840 demonstration of the Paystack ledger view."""
from datetime import timezone
from decimal import Decimal
import hashlib
import json

from django.conf import settings
from django.db import connection
from core.models import Payment

# One existing second instalment per arm, each from the current synthetic
# roster. Transfers, linked bank accounts and voided samples stay untouched.
SERIALS = (
    34, 64, 114, 154, 184, 234, 274, 304, 354,
    394, 424, 474, 514, 544, 594, 634, 664, 714, 754, 784, 834,
)
REFERENCES = tuple(f"DEMO-7-{serial:05d}-2" for serial in SERIALS)
NOTE = "Simulated Paystack payment for the TAMS demo. No funds were transferred."
ORIGINAL = "3f3ed93c9de4e5ed094aca5f513c820e01b81c51c1c5112a0664e63c61674075"


def sample_digest(payments):
    """Compare only the 21 seed rows using portable identifiers and amounts."""
    rows = payments.order_by("reference_number").values_list(
        "reference_number", "student__admission_number", "student__class_level__name",
        "student__class_level__school__name", "guardian__phone_number", "payer_name",
        "payment_method", "amount", "payment_datetime", "recorded_by__username",
        "bank_account__account_number", "status", "notes", "void_reason",
    )
    def encode(value):
        if isinstance(value, Decimal):
            return format(value, ".2f")
        return value.astimezone(timezone.utc).isoformat()
    data = json.dumps(list(rows), default=encode, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def apply_samples():
    """Called only after demo_school has verified the isolated namespace."""
    if (settings.SETTINGS_MODULE != "config.mbc_demo"
            or not connection.in_atomic_block
            or settings.PAYSTACK_SECRET_KEY or settings.PAYSTACK_PUBLIC_KEY):
        raise RuntimeError("The Paystack examples require the isolated, offline MBC840 profile.")
    samples = Payment.objects.filter(reference_number__in=REFERENCES)
    # Lock only payments. Related objects are nullable on PostgreSQL.
    ids = list(samples.order_by("pk").select_for_update().values_list("pk", flat=True))
    if len(ids) != len(REFERENCES) or sample_digest(samples) != ORIGINAL:
        return False
    changed = samples.filter(pk__in=ids).update(
        payment_method=Payment.METHOD_PAYSTACK, recorded_by=None, notes=NOTE
    )
    if changed != len(REFERENCES):
        raise RuntimeError("Unexpected sample count. Rolling back.")
    return True
