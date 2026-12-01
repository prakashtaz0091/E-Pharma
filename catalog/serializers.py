from datetime import date

from django.utils import timezone
from rest_framework import serializers

from .models import Batch, Category, Medicine


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "description"]


class MedicineSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    nearest_expiry = serializers.DateField(read_only=True)  # annotated in the view
    total_quantity = serializers.IntegerField(read_only=True)  # annotated in the view

    class Meta:
        model = Medicine
        fields = ["id", "name", "generic_name", "sku", "category", "category_name",
                  "price", "nearest_expiry", "is_active", "created_at", "updated_at", "total_quantity"]
        read_only_fields = ["id", "is_active", "created_at", "updated_at"]

    def validate_price(self, value):
        if value < 0:
            raise serializers.ValidationError("Price cannot be negative.")
        return value


class BatchSerializer(serializers.ModelSerializer):
    medicine = serializers.PrimaryKeyRelatedField(
        queryset=Medicine.objects.filter(is_active=True)
    )
    medicine_name = serializers.CharField(source="medicine.name", read_only=True)
    is_expired = serializers.SerializerMethodField()

    class Meta:
        model = Batch
        fields = ["id", "medicine", "medicine_name", "batch_number",
                  "manufactured_date", "expiry_date", "is_expired", "created_at"]
        read_only_fields = ["id", "created_at"]

    def get_is_expired(self, obj) -> bool:
        return obj.expiry_date < timezone.localdate()

    def validate_expiry_date(self, value):
        changed = self.instance is None or value != self.instance.expiry_date
        if changed and value < timezone.localdate():
            raise serializers.ValidationError("Cannot register an already expired batch.")
        return value

    def validate_medicine(self, value):
        if self.instance and value != self.instance.medicine:
            raise serializers.ValidationError("A batch cannot be moved to another medicine.")
        return value

    def validate(self, attrs):
        inst = self.instance
        mfd = attrs.get("manufactured_date", inst.manufactured_date if inst else None)
        exp = attrs.get("expiry_date", inst.expiry_date if inst else None)
        if mfd and exp and exp <= mfd:
            raise serializers.ValidationError(
                {"expiry_date": "Expiry date must be after the manufactured date."}
            )
        return attrs