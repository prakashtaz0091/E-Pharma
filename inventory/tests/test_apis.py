from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.factories import make_user
from accounts.roles import Role
from branches.models import Branch
from catalog.models import Batch, Category, Medicine
from inventory.exceptions import InsufficientStock, InvalidStockOperation
from inventory.models import BranchStock, MovementType, StockMovement
from inventory.services import change_stock


def days(n):
    return timezone.localdate() + timedelta(days=n)


class InventoryTestBase(APITestCase):
    def setUp(self):
        self.b1 = Branch.objects.create(name="Main", code="MAIN")
        self.b2 = Branch.objects.create(name="North", code="NTH")
        self.root = make_user("root", Role.SUPER_ADMIN)
        self.admin = make_user("admin", Role.BRANCH_ADMIN, [self.b1])
        self.staff = make_user("staff", Role.STAFF, [self.b1])
        cat = Category.objects.create(name="Antibiotics")
        self.med = Medicine.objects.create(
            name="Amoxicillin", sku="AMX", category=cat, price=Decimal("5.00"))
        self.batch = Batch.objects.create(
            medicine=self.med, batch_number="B1", expiry_date=days(365))
        self.expired = Batch.objects.create(
            medicine=self.med, batch_number="OLD", expiry_date=days(-1))

    def qty(self, branch, batch=None):
        row = BranchStock.objects.filter(branch=branch, batch=batch or self.batch).first()
        return row.quantity if row else 0

    def receive(self, branch, qty, batch=None):
        return change_stock(branch=branch, batch=batch or self.batch, delta=qty,
                            movement_type=MovementType.RECEIPT, user=self.root)

    def withdraw(self, branch, qty, batch=None):
        return change_stock(branch=branch, batch=batch or self.batch, delta=-qty,
                            movement_type=MovementType.ADJUSTMENT, user=self.root,
                            note="test")


class StockServiceTests(InventoryTestBase):
    def test_receipt_creates_row_and_movement(self):
        m = self.receive(self.b1, 10)
        self.assertEqual(self.qty(self.b1), 10)
        self.assertEqual((m.movement_type, m.quantity_change, m.quantity_after),
                         ("receipt", 10, 10))

    def test_stock_is_separate_per_branch(self):
        self.receive(self.b1, 10)
        self.receive(self.b2, 3)
        self.assertEqual((self.qty(self.b1), self.qty(self.b2)), (10, 3))

    def test_withdrawal_reduces_stock_and_logs(self):
        self.receive(self.b1, 10)
        m = self.withdraw(self.b1, 4)
        self.assertEqual(self.qty(self.b1), 6)
        self.assertEqual((m.quantity_change, m.quantity_after), (-4, 6))

    def test_ledger_sums_to_current_quantity(self):
        self.receive(self.b1, 10)
        self.withdraw(self.b1, 3)
        self.receive(self.b1, 5)
        total = sum(StockMovement.objects.values_list("quantity_change", flat=True))
        self.assertEqual(total, self.qty(self.b1))

    def test_cannot_go_negative(self):
        self.receive(self.b1, 5)
        with self.assertRaises(InsufficientStock):
            self.withdraw(self.b1, 6)
        self.assertEqual(self.qty(self.b1), 5)
        self.assertEqual(StockMovement.objects.count(), 1)  # no ledger entry for the failure

    def test_withdraw_from_missing_row_leaves_nothing_behind(self):
        with self.assertRaises(InsufficientStock):
            self.withdraw(self.b1, 1)
        self.assertFalse(BranchStock.objects.exists())

    def test_zero_change_rejected(self):
        with self.assertRaises(InvalidStockOperation):
            change_stock(branch=self.b1, batch=self.batch, delta=0,
                         movement_type=MovementType.ADJUSTMENT, user=self.root)

    def test_cannot_receive_expired_batch(self):
        with self.assertRaises(InvalidStockOperation):
            self.receive(self.b1, 5, batch=self.expired)

    def test_db_blocks_negative_quantity(self):
        stock = BranchStock.objects.create(branch=self.b1, batch=self.batch, quantity=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BranchStock.objects.filter(pk=stock.pk).update(quantity=-1)

    def test_db_blocks_duplicate_branch_batch_row(self):
        BranchStock.objects.create(branch=self.b1, batch=self.batch, quantity=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BranchStock.objects.create(branch=self.b1, batch=self.batch, quantity=2)

    def test_db_blocks_sale_with_positive_change(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(
                branch=self.b1, batch=self.batch, movement_type="sale",
                quantity_change=5, quantity_after=5, created_by=self.root)

    def test_movements_are_append_only(self):
        m = self.receive(self.b1, 5)
        m.note = "tampered"
        with self.assertRaises(ValueError):
            m.save()
        with self.assertRaises(ValueError):
            m.delete()


class StockApiTests(InventoryTestBase):
    def post(self, name, user, data):
        self.client.force_authenticate(user)
        return self.client.post(reverse(name), data, format="json")

    def receive_payload(self, branch=None, qty=10, **over):
        data = {"branch": (branch or self.b1).pk, "batch": self.batch.pk, "quantity": qty}
        data.update(over)
        return data

    # --- permissions ---
    def test_staff_cannot_receive_or_adjust(self):
        r = self.post("stock-receive", self.staff, self.receive_payload())
        self.assertEqual(r.status_code, 403)
        r = self.post("stock-adjust", self.staff, {
            "branch": self.b1.pk, "batch": self.batch.pk, "quantity_change": -1, "note": "x"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(BranchStock.objects.count(), 0)

    def test_unauthenticated_rejected(self):
        self.assertEqual(self.client.post(reverse("stock-receive"), {}).status_code, 401)

    # --- receive ---
    def test_branch_admin_receives_into_own_branch(self):
        r = self.post("stock-receive", self.admin, self.receive_payload(reference="PO-1"))
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data["quantity_after"], 10)
        self.assertEqual(r.data["created_by"], "admin")
        self.assertEqual(self.qty(self.b1), 10)

    def test_branch_admin_cannot_touch_other_branch(self):
        r = self.post("stock-receive", self.admin, self.receive_payload(branch=self.b2))
        self.assertEqual(r.status_code, 400)
        self.assertIn("branch", r.data)
        self.assertEqual(self.qty(self.b2), 0)

    def test_super_admin_can_receive_anywhere(self):
        r = self.post("stock-receive", self.root, self.receive_payload(branch=self.b2))
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.qty(self.b2), 10)

    def test_inactive_branch_rejected(self):
        self.b1.is_active = False
        self.b1.save()
        r = self.post("stock-receive", self.root, self.receive_payload())
        self.assertEqual(r.status_code, 400)

    def test_invalid_quantities_rejected(self):
        for qty in (0, -5, "abc", 10_000_000):
            r = self.post("stock-receive", self.admin, self.receive_payload(qty=qty))
            self.assertEqual(r.status_code, 400, qty)

    def test_receive_expired_batch_rejected(self):
        r = self.post("stock-receive", self.admin,
                      self.receive_payload(batch=self.expired.pk))
        self.assertEqual(r.status_code, 400)

    # --- adjust ---
    def test_adjust_down_and_up(self):
        self.receive(self.b1, 10)
        base = {"branch": self.b1.pk, "batch": self.batch.pk}
        r = self.post("stock-adjust", self.admin, {**base, "quantity_change": -3, "note": "damaged"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.qty(self.b1), 7)
        r = self.post("stock-adjust", self.admin, {**base, "quantity_change": 2, "note": "recount"})
        self.assertEqual(self.qty(self.b1), 9)

    def test_adjust_below_zero_returns_409_and_changes_nothing(self):
        self.receive(self.b1, 2)
        r = self.post("stock-adjust", self.admin, {
            "branch": self.b1.pk, "batch": self.batch.pk,
            "quantity_change": -5, "note": "oops"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.qty(self.b1), 2)
        self.assertEqual(StockMovement.objects.count(), 1)

    def test_adjust_requires_note_and_nonzero(self):
        base = {"branch": self.b1.pk, "batch": self.batch.pk}
        r = self.post("stock-adjust", self.admin, {**base, "quantity_change": -1})
        self.assertEqual(r.status_code, 400)
        self.assertIn("note", r.data)
        r = self.post("stock-adjust", self.admin, {**base, "quantity_change": 0, "note": "x"})
        self.assertEqual(r.status_code, 400)

    # --- scoped reads ---
    def test_stock_list_is_branch_scoped(self):
        self.receive(self.b1, 10)
        self.receive(self.b2, 7)
        self.client.force_authenticate(self.staff)
        r = self.client.get(reverse("stock-list"))
        self.assertEqual([row["branch"] for row in r.data["results"]], [self.b1.pk])
        self.client.force_authenticate(self.root)
        r = self.client.get(reverse("stock-list"))
        self.assertEqual(r.data["count"], 2)

    def test_stock_filters(self):
        self.receive(self.b1, 2)
        self.client.force_authenticate(self.staff)
        r = self.client.get(reverse("stock-list"), {"quantity__lte": 5})
        self.assertEqual(r.data["count"], 1)
        r = self.client.get(reverse("stock-list"), {"quantity__gte": 5})
        self.assertEqual(r.data["count"], 0)

    def test_movements_are_scoped_filterable_and_read_only(self):
        self.receive(self.b1, 10)
        self.receive(self.b2, 7)
        self.withdraw(self.b1, 1)
        self.client.force_authenticate(self.staff)
        r = self.client.get(reverse("stock-movement-list"))
        self.assertEqual(r.data["count"], 2)  # b1 only
        r = self.client.get(reverse("stock-movement-list"), {"movement_type": "adjustment"})
        self.assertEqual(r.data["count"], 1)
        self.assertEqual(
            self.client.post(reverse("stock-movement-list"), {}).status_code, 405)

    # --- integration with earlier apps ---
    def test_medicine_total_quantity_is_scoped_and_excludes_expired(self):
        self.receive(self.b1, 10)
        self.receive(self.b2, 7)
        BranchStock.objects.create(branch=self.b1, batch=self.expired, quantity=50)
        url = reverse("medicine-detail", args=[self.med.pk])
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get(url).data["total_quantity"], 10)
        self.client.force_authenticate(self.root)
        self.assertEqual(self.client.get(url).data["total_quantity"], 17)

    def test_medicine_without_stock_shows_zero(self):
        self.client.force_authenticate(self.staff)
        r = self.client.get(reverse("medicine-detail", args=[self.med.pk]))
        self.assertEqual(r.data["total_quantity"], 0)

    def test_cannot_delete_batch_or_branch_with_stock(self):
        self.receive(self.b1, 10)
        self.client.force_authenticate(self.root)
        r = self.client.delete(reverse("batch-detail", args=[self.batch.pk]))
        self.assertEqual(r.status_code, 409)
        r = self.client.delete(reverse("branch-detail", args=[self.b1.pk]))
        self.assertEqual(r.status_code, 409)