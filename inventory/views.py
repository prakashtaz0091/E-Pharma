from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import HasRole, IsBranchAdminOrAbove
from .models import BranchStock, MovementType, StockMovement
from .serializers import (AdjustStockSerializer, BranchStockSerializer,
                          ReceiveStockSerializer, StockMovementSerializer)
from .services import change_stock


class StockViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                   viewsets.GenericViewSet):
    """Read: any role, own branches only.
    receive / adjust: Branch Admin+ , own branches only (Super Admin: all)."""

    serializer_class = BranchStockSerializer
    permission_classes = [HasRole]
    filterset_fields = {
        "branch": ["exact"],
        "batch": ["exact"],
        "batch__medicine": ["exact"],
        "quantity": ["lte", "gte"],
    }
    search_fields = ["batch__medicine__name", "batch__medicine__sku", "batch__batch_number"]
    ordering_fields = ["quantity", "batch__expiry_date", "updated_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return BranchStock.objects.none()
        return BranchStock.objects.filter(
            branch__in=self.request.user.accessible_branches()
        ).select_related("branch", "batch__medicine")

    @extend_schema(request=ReceiveStockSerializer, responses={201: StockMovementSerializer})
    @action(detail=False, methods=["post"], permission_classes=[IsBranchAdminOrAbove])
    def receive(self, request):
        """Add stock to a branch (delivery / purchase)."""
        s = ReceiveStockSerializer(data=request.data, context={"request": request})
        s.is_valid(raise_exception=True)
        d = s.validated_data
        movement = change_stock(
            branch=d["branch"], batch=d["batch"], delta=d["quantity"],
            movement_type=MovementType.RECEIPT, user=request.user,
            reference=d["reference"], note=d["note"],
        )
        return Response(StockMovementSerializer(movement).data, status=201)

    @extend_schema(request=AdjustStockSerializer, responses={201: StockMovementSerializer})
    @action(detail=False, methods=["post"], permission_classes=[IsBranchAdminOrAbove])
    def adjust(self, request):
        """Manual correction (+/-), e.g. damage, loss, stocktake. Note required."""
        s = AdjustStockSerializer(data=request.data, context={"request": request})
        s.is_valid(raise_exception=True)
        d = s.validated_data
        movement = change_stock(
            branch=d["branch"], batch=d["batch"], delta=d["quantity_change"],
            movement_type=MovementType.ADJUSTMENT, user=request.user,
            reference=d["reference"], note=d["note"],
        )
        return Response(StockMovementSerializer(movement).data, status=201)


class StockMovementViewSet(viewsets.ReadOnlyModelViewSet):
    """The audit ledger. Read-only, scoped to the user's branches."""

    serializer_class = StockMovementSerializer
    permission_classes = [HasRole]
    filterset_fields = {
        "branch": ["exact"],
        "batch": ["exact"],
        "batch__medicine": ["exact"],
        "movement_type": ["exact"],
        "created_at": ["gte", "lte"],
    }
    search_fields = ["reference", "batch__medicine__name", "batch__batch_number"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return StockMovement.objects.none()
        return StockMovement.objects.filter(
            branch__in=self.request.user.accessible_branches()
        ).select_related("batch__medicine", "created_by")