from rest_framework.permissions import SAFE_METHODS, BasePermission

from .roles import Role


class HasRole(BasePermission):
    """Authenticated, active, and holding one of the three roles."""

    message = "Your account has no role assigned."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and user.role)


class IsSuperAdmin(HasRole):
    message = "Super Admin access required."

    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.is_super_admin


class IsBranchAdminOrAbove(HasRole):
    message = "Branch Admin or Super Admin access required."

    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.role in (
            Role.SUPER_ADMIN,
            Role.BRANCH_ADMIN,
        )


class IsBranchAdminOrReadOnly(HasRole):
    """Any role may read; writes need Branch Admin or above."""

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        return request.method in SAFE_METHODS or request.user.role in (
            Role.SUPER_ADMIN,
            Role.BRANCH_ADMIN,
        )


class CanManageUser(BasePermission):
    """Object-level rule: Branch Admins may modify only Staff whose branches
    are all within the admin's own branches. Super Admin may modify anyone."""

    message = "You cannot manage this user."

    def has_object_permission(self, request, view, obj):
        user = request.user
        if user.is_super_admin or request.method in SAFE_METHODS:
            return True  # reads are already scoped by the view's queryset
        if obj.role != Role.STAFF:
            return False
        mine = set(user.branches.values_list("pk", flat=True))
        theirs = set(obj.branches.values_list("pk", flat=True))
        return theirs <= mine