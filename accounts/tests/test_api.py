from django.urls import reverse
from rest_framework.test import APITestCase

from branches.models import Branch
from accounts.factories import PASSWORD, make_user
from accounts.models import User
from accounts.roles import Role


class AuthTests(APITestCase):
    def login(self, username, password=PASSWORD):
        return self.client.post(
            reverse("token_obtain_pair"), {"username": username, "password": password}
        )

    def test_login_returns_tokens(self):
        make_user("sam", Role.STAFF)
        r = self.login("sam")
        self.assertEqual(r.status_code, 200)
        self.assertIn("access", r.data)
        self.assertIn("refresh", r.data)

    def test_wrong_password_rejected(self):
        make_user("sam", Role.STAFF)
        self.assertEqual(self.login("sam", "nope").status_code, 401)

    def test_inactive_user_cannot_login(self):
        make_user("sam", Role.STAFF, is_active=False)
        self.assertEqual(self.login("sam").status_code, 401)

    def test_endpoints_require_token(self):
        self.assertEqual(self.client.get(reverse("branch-list")).status_code, 401)
        self.assertEqual(self.client.get(reverse("user-list")).status_code, 401)

    def test_bearer_token_grants_access(self):
        make_user("sam", Role.STAFF)
        token = self.login("sam").data["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        r = self.client.get(reverse("me"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["role"], Role.STAFF)

    def test_refresh_token(self):
        make_user("sam", Role.STAFF)
        refresh = self.login("sam").data["refresh"]
        r = self.client.post(reverse("token_refresh"), {"refresh": refresh})
        self.assertEqual(r.status_code, 200)
        self.assertIn("access", r.data)

    def test_user_without_role_is_forbidden(self):
        user = make_user("norole")
        self.client.force_authenticate(user)
        self.assertEqual(self.client.get(reverse("branch-list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("me")).status_code, 403)


class BranchAccessTests(APITestCase):
    def setUp(self):
        self.b1 = Branch.objects.create(name="Main", code="MAIN")
        self.b2 = Branch.objects.create(name="North", code="NTH")
        self.root = make_user("root", Role.SUPER_ADMIN)
        self.admin = make_user("admin", Role.BRANCH_ADMIN, [self.b1])
        self.staff = make_user("staff", Role.STAFF, [self.b1])

    def names(self, user):
        self.client.force_authenticate(user)
        r = self.client.get(reverse("branch-list"))
        self.assertEqual(r.status_code, 200)
        return {b["code"] for b in r.data["results"]}

    def test_super_admin_sees_all_branches(self):
        self.assertEqual(self.names(self.root), {"MAIN", "NTH"})

    def test_branch_admin_and_staff_see_only_own_branch(self):
        self.assertEqual(self.names(self.admin), {"MAIN"})
        self.assertEqual(self.names(self.staff), {"MAIN"})

    def test_other_branch_detail_is_404(self):
        self.client.force_authenticate(self.admin)
        r = self.client.get(reverse("branch-detail", args=[self.b2.pk]))
        self.assertEqual(r.status_code, 404)

    def test_only_super_admin_can_create_branch(self):
        payload = {"name": "East", "code": "EST"}
        for user in (self.admin, self.staff):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.post(reverse("branch-list"), payload).status_code, 403)
        self.client.force_authenticate(self.root)
        self.assertEqual(self.client.post(reverse("branch-list"), payload).status_code, 201)

    def test_branch_admin_cannot_update_or_delete_branch(self):
        self.client.force_authenticate(self.admin)
        url = reverse("branch-detail", args=[self.b1.pk])
        self.assertEqual(self.client.patch(url, {"name": "X"}).status_code, 403)
        self.assertEqual(self.client.delete(url).status_code, 403)

    def test_duplicate_branch_code_rejected(self):
        self.client.force_authenticate(self.root)
        r = self.client.post(reverse("branch-list"), {"name": "Other", "code": "MAIN"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("code", r.data)


class UserManagementTests(APITestCase):
    def setUp(self):
        self.b1 = Branch.objects.create(name="Main", code="MAIN")
        self.b2 = Branch.objects.create(name="North", code="NTH")
        self.root = make_user("root", Role.SUPER_ADMIN)
        self.admin = make_user("admin", Role.BRANCH_ADMIN, [self.b1])
        self.staff = make_user("staff", Role.STAFF, [self.b1])
        self.other_staff = make_user("other", Role.STAFF, [self.b2])

    def payload(self, **over):
        data = {"username": "new", "password": "Str0ng-pass-99",
                "role": Role.STAFF, "branch_ids": [self.b1.pk]}
        data.update(over)
        return data

    def test_staff_cannot_access_user_api(self):
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get(reverse("user-list")).status_code, 403)

    def test_branch_admin_lists_only_users_in_own_branches(self):
        self.client.force_authenticate(self.admin)
        r = self.client.get(reverse("user-list"))
        usernames = {u["username"] for u in r.data["results"]}
        self.assertEqual(usernames, {"admin", "staff"})

    def test_branch_admin_creates_staff_in_own_branch(self):
        self.client.force_authenticate(self.admin)
        r = self.client.post(reverse("user-list"), self.payload())
        self.assertEqual(r.status_code, 201)
        self.assertNotIn("password", r.data)
        self.assertEqual(User.objects.get(username="new").role, Role.STAFF)

    def test_branch_admin_cannot_assign_other_branch(self):
        self.client.force_authenticate(self.admin)
        r = self.client.post(reverse("user-list"), self.payload(branch_ids=[self.b2.pk]))
        self.assertEqual(r.status_code, 400)

    def test_branch_admin_cannot_create_privileged_roles(self):
        self.client.force_authenticate(self.admin)
        for role in (Role.BRANCH_ADMIN, Role.SUPER_ADMIN):
            r = self.client.post(reverse("user-list"), self.payload(role=role))
            self.assertEqual(r.status_code, 400)

    def test_branch_admin_cannot_modify_other_branch_user(self):
        self.client.force_authenticate(self.admin)
        url = reverse("user-detail", args=[self.other_staff.pk])
        self.assertEqual(self.client.patch(url, {"first_name": "x"}).status_code, 404)

    def test_branch_admin_cannot_modify_another_admin(self):
        peer = make_user("peer", Role.BRANCH_ADMIN, [self.b1])
        self.client.force_authenticate(self.admin)
        url = reverse("user-detail", args=[peer.pk])
        self.assertEqual(self.client.patch(url, {"first_name": "x"}).status_code, 403)

    def test_non_super_admin_requires_a_branch(self):
        self.client.force_authenticate(self.root)
        r = self.client.post(reverse("user-list"), self.payload(branch_ids=[]))
        self.assertEqual(r.status_code, 400)

    def test_super_admin_can_create_branch_admin_and_change_role(self):
        self.client.force_authenticate(self.root)
        r = self.client.post(reverse("user-list"), self.payload(role=Role.BRANCH_ADMIN))
        self.assertEqual(r.status_code, 201)
        r = self.client.patch(reverse("user-detail", args=[self.staff.pk]),
                              {"role": Role.BRANCH_ADMIN})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["role"], Role.BRANCH_ADMIN)

    def test_weak_password_rejected(self):
        self.client.force_authenticate(self.root)
        r = self.client.post(reverse("user-list"), self.payload(password="123"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("password", r.data)

    def test_delete_deactivates_instead_of_removing(self):
        self.client.force_authenticate(self.root)
        r = self.client.delete(reverse("user-detail", args=[self.staff.pk]))
        self.assertEqual(r.status_code, 204)
        self.staff.refresh_from_db()
        self.assertFalse(self.staff.is_active)

    def test_cannot_deactivate_self(self):
        self.client.force_authenticate(self.root)
        r = self.client.delete(reverse("user-detail", args=[self.root.pk]))
        self.assertEqual(r.status_code, 400)