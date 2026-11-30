from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.functional import cached_property

from branches.models import Branch
from .roles import Role


class User(AbstractUser):
    branches = models.ManyToManyField(
        Branch, related_name="users", blank=True
    )

    @cached_property
    def role(self):
        """Single effective role: highest-privilege group wins.
        Django's `is_superuser` flag always counts as Super Admin."""
        if self.is_superuser:
            return Role.SUPER_ADMIN
        names = set(self.groups.values_list("name", flat=True))
        for role in Role.ALL:
            if role in names:
                return role
        return None

    @property
    def is_super_admin(self):
        return self.role == Role.SUPER_ADMIN

    def accessible_branches(self):
        """Branches this user may touch. Super Admin sees everything."""
        if self.is_super_admin:
            return Branch.objects.all()
        return self.branches.all()