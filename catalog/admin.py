from django.contrib import admin

from .models import Batch, Category, Medicine

admin.site.register(Category)


@admin.register(Medicine)
class MedicineAdmin(admin.ModelAdmin):
    list_display = ("name", "sku", "category", "price", "is_active")
    search_fields = ("name", "sku")


@admin.register(Batch)
class BatchAdmin(admin.ModelAdmin):
    list_display = ("medicine", "batch_number", "expiry_date")
    list_filter = ("expiry_date",)