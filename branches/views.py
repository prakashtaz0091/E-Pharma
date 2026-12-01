from rest_framework import viewsets

from accounts.permissions import HasRole, IsSuperAdmin
from .serializers import BranchSerializer
from django.db.models import ProtectedError
from config.api_errors import Conflict


class BranchViewSet(viewsets.ModelViewSet):
    """Super Admin: full CRUD. Branch Admin / Staff: read-only, own branches."""

    serializer_class = BranchSerializer

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [HasRole()]
        return [IsSuperAdmin()]

    def get_queryset(self):
        return self.request.user.accessible_branches()
    
    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise Conflict("This branch has stock or history. Deactivate it (is_active=false) instead.")