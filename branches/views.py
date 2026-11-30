from rest_framework import viewsets

from accounts.permissions import HasRole, IsSuperAdmin
from .serializers import BranchSerializer


class BranchViewSet(viewsets.ModelViewSet):
    """Super Admin: full CRUD. Branch Admin / Staff: read-only, own branches."""

    serializer_class = BranchSerializer

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [HasRole()]
        return [IsSuperAdmin()]

    def get_queryset(self):
        return self.request.user.accessible_branches()