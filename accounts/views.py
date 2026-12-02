from rest_framework import serializers, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import User
from .permissions import CanManageUser, HasRole, IsBranchAdminOrAbove
from .serializers import MeSerializer, UserSerializer
from drf_spectacular.utils import extend_schema


class MeView(APIView):
    permission_classes = [HasRole]

    @extend_schema(responses=MeSerializer)
    def get(self, request):
        return Response(MeSerializer(request.user).data)


class UserViewSet(viewsets.ModelViewSet):
    """Super Admin: manage all users. Branch Admin: manage Staff in own branches."""

    serializer_class = UserSerializer
    permission_classes = [IsBranchAdminOrAbove, CanManageUser]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return User.objects.none()
        actor = self.request.user
        qs = User.objects.prefetch_related("branches", "groups").order_by("username")
        if actor.is_super_admin:
            return qs
        return qs.filter(branches__in=actor.branches.all()).distinct()

    def perform_destroy(self, instance):
        # Soft delete: users will be referenced by invoices and stock movements,
        # so rows must never disappear.
        if instance.pk == self.request.user.pk:
            raise serializers.ValidationError("You cannot deactivate yourself.")
        instance.is_active = False
        instance.save(update_fields=["is_active"])