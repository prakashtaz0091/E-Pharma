from django.db import models
from django.db.models import F, Q


class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "categories"

    def __str__(self):
        return self.name


class Medicine(models.Model):
    name = models.CharField(max_length=200, db_index=True)
    generic_name = models.CharField(max_length=200, blank=True)
    sku = models.CharField(max_length=50, unique=True)
    category = models.ForeignKey(
        Category, on_delete=models.PROTECT, related_name="medicines"
    )
    price = models.DecimalField(max_digits=10, decimal_places=2)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(price__gte=0), name="medicine_price_gte_0"
            ),
        ]

    def __str__(self):
        return f"{self.name} [{self.sku}]"


class Batch(models.Model):
    medicine = models.ForeignKey(
        Medicine, on_delete=models.PROTECT, related_name="batches"
    )
    batch_number = models.CharField(max_length=50)
    manufactured_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["expiry_date", "id"]  # earliest expiry first (FEFO)
        verbose_name_plural = "batches"
        constraints = [
            models.UniqueConstraint(
                fields=["medicine", "batch_number"], name="uniq_batch_per_medicine"
            ),
            models.CheckConstraint(
                condition=Q(manufactured_date__isnull=True)
                | Q(expiry_date__gt=F("manufactured_date")),
                name="batch_expiry_after_manufacture",
            ),
        ]

    def __str__(self):
        return f"{self.medicine.name} / {self.batch_number}"