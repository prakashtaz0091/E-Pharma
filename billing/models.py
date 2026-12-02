from django.conf import settings
from django.db import models
from django.db.models import DecimalField, ExpressionWrapper, F, Q

from branches.models import Branch
from catalog.models import Batch, Medicine


class InvoiceStatus(models.TextChoices):
    COMPLETED = "completed", "Completed"
    CANCELLED = "cancelled", "Cancelled"


class Invoice(models.Model):
    # Filled right after insert from the primary key, so it is unique without a counter race.
    invoice_number = models.CharField(
        max_length=40, unique=True, null=True, blank=True, editable=False
    )
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="invoices")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="invoices"
    )
    customer_name = models.CharField(max_length=120, blank=True)
    status = models.CharField(
        max_length=20, choices=InvoiceStatus.choices, default=InvoiceStatus.COMPLETED
    )
    subtotal = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2)
    idempotency_key = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.PROTECT, related_name="cancelled_invoices",
    )
    cancel_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["branch", "created_at"])]
        constraints = [
            models.CheckConstraint(condition=Q(subtotal__gte=0), name="invoice_subtotal_gte_0"),
            models.CheckConstraint(condition=Q(discount__gte=0), name="invoice_discount_gte_0"),
            models.CheckConstraint(
                condition=Q(discount__lte=F("subtotal")), name="invoice_discount_lte_subtotal"
            ),
            models.CheckConstraint(
                condition=Q(total=F("subtotal") - F("discount")),
                name="invoice_total_matches",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="completed", cancelled_at__isnull=True)
                    | Q(status="cancelled", cancelled_at__isnull=False)
                ),
                name="invoice_cancel_fields_consistent",
            ),
            models.UniqueConstraint(
                fields=["created_by", "idempotency_key"],
                condition=Q(idempotency_key__isnull=False),
                name="uniq_idempotency_key_per_user",
            ),
        ]

    def __str__(self):
        return self.invoice_number or f"Invoice #{self.pk}"


class InvoiceItem(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="items")
    medicine = models.ForeignKey(Medicine, on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name="invoice_items")
    quantity = models.IntegerField()
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)  # price at time of sale
    line_total = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="item_quantity_gt_0"),
            models.CheckConstraint(condition=Q(unit_price__gte=0), name="item_price_gte_0"),
            models.CheckConstraint(
                condition=Q(
                    line_total=ExpressionWrapper(
                        F("unit_price") * F("quantity"),
                        output_field=DecimalField(max_digits=12, decimal_places=2),
                    )
                ),
                name="item_line_total_matches",
            ),
            models.UniqueConstraint(fields=["invoice", "batch"], name="uniq_batch_per_invoice"),
        ]

    def __str__(self):
        return f"{self.quantity} x {self.medicine.name}"