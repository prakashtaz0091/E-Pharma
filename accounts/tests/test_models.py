from django.contrib.auth.models import Group
from django.test import TestCase

from branches.models import Branch
from ..models import User
from ..roles import Role


class RoleTests(TestCase):
    def make_user(self, username, group=None, **extra):
        user = User.objects.create_user(username, password="pass12345", **extra)
        if group:
            user.groups.add(Group.objects.get(name=group))
        return user

    def test_roles_are_seeded(self):
        self.assertEqual(
            set(Group.objects.values_list("name", flat=True)), set(Role.ALL)
        )

    def test_superuser_flag_is_super_admin(self):
        user = User.objects.create_superuser("root", password="pass12345")
        self.assertEqual(user.role, Role.SUPER_ADMIN)

    def test_group_resolves_role(self):
        self.assertEqual(self.make_user("a", Role.STAFF).role, Role.STAFF)
        self.assertEqual(self.make_user("b", Role.BRANCH_ADMIN).role, Role.BRANCH_ADMIN)

    def test_user_without_group_has_no_role(self):
        self.assertIsNone(self.make_user("nobody").role)

    def test_highest_role_wins(self):
        user = self.make_user("multi", Role.STAFF)
        user.groups.add(Group.objects.get(name=Role.BRANCH_ADMIN))
        self.assertEqual(user.role, Role.BRANCH_ADMIN)

    def test_branch_scoping(self):
        b1 = Branch.objects.create(name="Main", code="MAIN")
        Branch.objects.create(name="North", code="NTH")
        staff = self.make_user("staff", Role.STAFF)
        staff.branches.add(b1)
        admin = User.objects.create_superuser("root", password="pass12345")

        self.assertEqual(list(staff.accessible_branches()), [b1])
        self.assertEqual(admin.accessible_branches().count(), 2)