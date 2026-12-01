from datetime import timedelta

import django_filters
from django.db.models import Min, ProtectedError, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.exceptions import APIException

from accounts.permissions import HasRole, IsBranchAdminOrAbove, IsSuperAdmin
from .models import Batch, Category, Medicine
from .serializers import BatchSerializer, CategorySerializer, MedicineSerializer
from config.api_errors import Conflict


class CatalogViewSet(viewsets.ModelViewSet):
    """Read: any role. Create/update: Branch Admin+. Delete: Super Admin only."""

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [HasRole()]
        if self.action == "destroy":
            return [IsSuperAdmin()]
        return [IsBranchAdminOrAbove()]

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise Conflict()


class CategoryViewSet(CatalogViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    search_fields = ["name"]


@extend_schema_view(
    list=extend_schema(parameters=[
        OpenApiParameter("include_inactive", bool, description="Include deleted medicines.")
    ])
)
class MedicineViewSet(CatalogViewSet):
    serializer_class = MedicineSerializer
    filterset_fields = ["category"]
    search_fields = ["name", "generic_name", "sku"]
    ordering_fields = ["name", "price", "created_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Medicine.objects.none()
        today = timezone.localdate()
        branch_ids = list(self.request.user.accessible_branches().values_list("pk", flat=True))
        qs = Medicine.objects.select_related("category").annotate(
            nearest_expiry=Min(
                "batches__expiry_date", filter=Q(batches__expiry_date__gte=today)
            ),
            total_quantity=Coalesce(
                Sum(
                    "batches__stocks__quantity",
                    filter=Q(batches__expiry_date__gte=today,
                             batches__stocks__branch_id__in=branch_ids),
                ),
                0,
            ),
        )
        if self.request.query_params.get("include_inactive") != "true":
            qs = qs.filter(is_active=True)
        return qs

    def perform_destroy(self, instance):
        # Soft delete: invoices and stock will reference medicines forever.
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])


class BatchFilter(django_filters.FilterSet):
    expired = django_filters.BooleanFilter(method="filter_expired")
    expiring_within = django_filters.NumberFilter(method="filter_expiring")

    class Meta:
        model = Batch
        fields = ["medicine"]

    def filter_expired(self, qs, name, value):
        today = timezone.localdate()
        return qs.filter(expiry_date__lt=today) if value else qs.filter(expiry_date__gte=today)

    def filter_expiring(self, qs, name, value):
        today = timezone.localdate()
        return qs.filter(
            expiry_date__gte=today, expiry_date__lte=today + timedelta(days=int(value))
        )


class BatchViewSet(CatalogViewSet):
    queryset = Batch.objects.select_related("medicine")
    serializer_class = BatchSerializer
    filterset_class = BatchFilter
    search_fields = ["batch_number", "medicine__name"]
    ordering_fields = ["expiry_date", "created_at"]