from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from accounts.permissions import HasRole, IsBranchAdminOrAbove
from accounts.roles import Role
from .models import Invoice
from .serializers import CancelInvoiceSerializer, InvoiceSerializer, SaleCreateSerializer
from .services import cancel_invoice, create_sale


class InvoiceViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                     viewsets.GenericViewSet):
    """Invoices are immutable financial records: create, read, and cancel only.
    Staff: create sales and see their own invoices.
    Branch Admin: all invoices in own branches, and may cancel.
    Super Admin: everything."""

    serializer_class = InvoiceSerializer
    permission_classes = [HasRole]
    filterset_fields = {
        "branch": ["exact"],
        "status": ["exact"],
        "created_by": ["exact"],
        "created_at": ["gte", "lte"],
    }
    search_fields = ["invoice_number", "customer_name"]
    ordering_fields = ["created_at", "total"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Invoice.objects.none()
        user = self.request.user
        qs = (Invoice.objects.filter(branch__in=user.accessible_branches())
              .select_related("branch", "created_by", "cancelled_by")
              .prefetch_related("items__medicine", "items__batch"))
        if user.role == Role.STAFF:
            qs = qs.filter(created_by=user)
        return qs

    @extend_schema(
        request=SaleCreateSerializer,
        responses={201: InvoiceSerializer, 200: InvoiceSerializer},
        parameters=[OpenApiParameter(
            "Idempotency-Key", str, OpenApiParameter.HEADER, required=False,
            description="Unique per sale attempt. Retrying with the same key returns "
                        "the original invoice (200) and never deducts stock twice.")],
    )
    def create(self, request):
        """Create a sale: deducts stock (earliest expiry first) atomically."""
        s = SaleCreateSerializer(data=request.data, context={"request": request})
        s.is_valid(raise_exception=True)
        d = s.validated_data

        key = request.headers.get("Idempotency-Key", "").strip() or None
        if key and len(key) > 64:
            raise ValidationError({"Idempotency-Key": "At most 64 characters."})

        invoice, created = create_sale(
            branch=d["branch"], user=request.user, items=d["items"],
            discount=d["discount"], customer_name=d["customer_name"],
            idempotency_key=key,
        )
        data = InvoiceSerializer(self.get_queryset().get(pk=invoice.pk)).data
        response = Response(data, status=201 if created else 200)
        if not created:
            response["Idempotent-Replayed"] = "true"
        return response

    @extend_schema(request=CancelInvoiceSerializer, responses=InvoiceSerializer)
    @action(detail=True, methods=["post"], permission_classes=[IsBranchAdminOrAbove])
    def cancel(self, request, pk=None):
        """Cancel an invoice and return its stock."""
        invoice = self.get_object()  # scoped queryset: other branches give 404
        s = CancelInvoiceSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        cancel_invoice(invoice_id=invoice.pk, user=request.user, reason=s.validated_data["reason"])
        return Response(InvoiceSerializer(self.get_queryset().get(pk=invoice.pk)).data)