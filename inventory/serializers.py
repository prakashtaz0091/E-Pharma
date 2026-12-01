from rest_framework import serializers

from branches.models import Branch
from catalog.models import Batch
from .models import BranchStock, StockMovement

MAX_QTY = 1_000_000


class BranchStockSerializer(serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    medicine = serializers.IntegerField(source="batch.medicine_id", read_only=True)
    medicine_name = serializers.CharField(source="batch.medicine.name", read_only=True)
    expiry_date = serializers.DateField(source="batch.expiry_date", read_only=True)

    class Meta:
        model = BranchStock
        fields = ["id", "branch", "branch_name", "batch", "batch_number", "medicine",
                  "medicine_name", "expiry_date", "quantity", "updated_at"]


class StockMovementSerializer(serializers.ModelSerializer):
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    medicine_name = serializers.CharField(source="batch.medicine.name", read_only=True)
    created_by = serializers.CharField(source="created_by.username", read_only=True)

    class Meta:
        model = StockMovement
        fields = ["id", "branch", "batch", "batch_number", "medicine_name",
                  "movement_type", "quantity_change", "quantity_after",
                  "reference", "note", "created_by", "created_at"]


class AccessibleBranchField(serializers.PrimaryKeyRelatedField):
    """Only branches the acting user may touch (and that are active).
    Anything else gets the same 'does not exist' error, so nothing leaks."""

    queryset = Branch.objects.all()  # lets schema generation see the model

    def get_queryset(self):
        return self.context["request"].user.accessible_branches().filter(is_active=True)


class StockChangeInputSerializer(serializers.Serializer):
    branch = AccessibleBranchField()
    batch = serializers.PrimaryKeyRelatedField(
        queryset=Batch.objects.select_related("medicine").filter(medicine__is_active=True)
    )
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class ReceiveStockSerializer(StockChangeInputSerializer):
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_QTY)


class AdjustStockSerializer(StockChangeInputSerializer):
    quantity_change = serializers.IntegerField(min_value=-MAX_QTY, max_value=MAX_QTY)
    note = serializers.CharField(max_length=500)  # required: adjustments need a reason

    def validate_quantity_change(self, value):
        if value == 0:
            raise serializers.ValidationError("Quantity change cannot be zero.")
        return value