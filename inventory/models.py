from django.conf import settings
from django.db import models
from django.db.models import Q

from branches.models import Branch
from catalog.models import Batch


class BranchStock(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="stocks")
    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name="stocks")
    quantity = models.IntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["branch_id", "batch__expiry_date", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "batch"], name="uniq_stock_per_branch_batch"
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=0), name="stock_quantity_gte_0"
            ),
        ]

    def __str__(self):
        return f"{self.branch.code} / {self.batch} = {self.quantity}"


class MovementType(models.TextChoices):
    RECEIPT = "receipt", "Receipt"              # stock in (purchase / delivery)
    ADJUSTMENT = "adjustment", "Adjustment"     # manual correction, +/-
    SALE = "sale", "Sale"                       # used by billing 
    SALE_RETURN = "sale_return", "Sale return"  # used by invoice cancel


class StockMovement(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="movements")
    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name="movements")
    movement_type = models.CharField(max_length=20, choices=MovementType.choices)
    quantity_change = models.IntegerField()
    quantity_after = models.IntegerField()
    reference = models.CharField(max_length=100, blank=True)
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="stock_movements"
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["branch", "batch", "created_at"])]
        constraints = [
            models.CheckConstraint(
                condition=~Q(quantity_change=0), name="movement_change_not_zero"
            ),
            models.CheckConstraint(
                condition=Q(quantity_after__gte=0), name="movement_after_gte_0"
            ),
            models.CheckConstraint(
                condition=(
                    Q(movement_type__in=["receipt", "sale_return"], quantity_change__gt=0)
                    | Q(movement_type="sale", quantity_change__lt=0)
                    | Q(movement_type="adjustment")
                ),
                name="movement_sign_matches_type",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Stock movements are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Stock movements are append-only.")