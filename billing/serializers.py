from decimal import Decimal

from rest_framework import serializers

from catalog.models import Medicine
from inventory.serializers import MAX_QTY, AccessibleBranchField
from .models import Invoice, InvoiceItem

MAX_LINES = 100


class SaleItemSerializer(serializers.Serializer):
    medicine = serializers.PrimaryKeyRelatedField(
        queryset=Medicine.objects.filter(is_active=True)
    )
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_QTY)


class SaleCreateSerializer(serializers.Serializer):
    branch = AccessibleBranchField()
    customer_name = serializers.CharField(
        max_length=120, required=False, allow_blank=True, default=""
    )
    discount = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0"),
        required=False, default=Decimal("0"),
    )
    items = SaleItemSerializer(many=True, allow_empty=False)

    def validate_items(self, value):
        if len(value) > MAX_LINES:
            raise serializers.ValidationError(f"At most {MAX_LINES} lines per invoice.")
        return value


class CancelInvoiceSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class InvoiceItemSerializer(serializers.ModelSerializer):
    medicine_name = serializers.CharField(source="medicine.name", read_only=True)
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    expiry_date = serializers.DateField(source="batch.expiry_date", read_only=True)

    class Meta:
        model = InvoiceItem
        fields = ["id", "medicine", "medicine_name", "batch", "batch_number",
                  "expiry_date", "quantity", "unit_price", "line_total"]


class InvoiceSerializer(serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    created_by = serializers.CharField(source="created_by.username", read_only=True)
    cancelled_by = serializers.CharField(
        source="cancelled_by.username", read_only=True, allow_null=True
    )
    items = InvoiceItemSerializer(many=True, read_only=True)

    class Meta:
        model = Invoice
        fields = ["id", "invoice_number", "branch", "branch_name", "customer_name",
                  "status", "subtotal", "discount", "total", "items", "created_by",
                  "created_at", "cancelled_at", "cancelled_by", "cancel_reason"]