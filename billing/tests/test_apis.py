from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.factories import make_user
from accounts.roles import Role
from branches.models import Branch
from catalog.models import Batch, Category, Medicine
from inventory import services as inventory_services
from inventory.models import BranchStock, MovementType, StockMovement
from inventory.services import change_stock
from billing import services
from billing.models import Invoice, InvoiceItem


def days(n):
    return timezone.localdate() + timedelta(days=n)


class BillingTestBase(APITestCase):
    def setUp(self):
        self.b1 = Branch.objects.create(name="Main", code="MAIN")
        self.b2 = Branch.objects.create(name="North", code="NTH")
        self.root = make_user("root", Role.SUPER_ADMIN)
        self.admin = make_user("admin", Role.BRANCH_ADMIN, [self.b1])
        self.staff = make_user("staff", Role.STAFF, [self.b1])
        self.other_admin = make_user("other", Role.BRANCH_ADMIN, [self.b2])

        cat = Category.objects.create(name="General")
        self.med_a = Medicine.objects.create(
            name="Amoxicillin", sku="AMX", category=cat, price=Decimal("10.00"))
        self.med_b = Medicine.objects.create(
            name="Paracetamol", sku="PCM", category=cat, price=Decimal("2.50"))
        self.a_soon = Batch.objects.create(medicine=self.med_a, batch_number="A1", expiry_date=days(30))
        self.a_late = Batch.objects.create(medicine=self.med_a, batch_number="A2", expiry_date=days(200))
        self.a_old = Batch.objects.create(medicine=self.med_a, batch_number="A0", expiry_date=days(-1))
        self.b_batch = Batch.objects.create(medicine=self.med_b, batch_number="B1", expiry_date=days(300))

        self.receive(self.a_soon, 5)
        self.receive(self.a_late, 10)
        self.receive(self.b_batch, 20)
        # Expired stock can't be received through the service, so insert it directly.
        BranchStock.objects.create(branch=self.b1, batch=self.a_old, quantity=100)

    # --- helpers ---
    def receive(self, batch, qty, branch=None):
        change_stock(branch=branch or self.b1, batch=batch, delta=qty,
                     movement_type=MovementType.RECEIPT, user=self.root)

    def qty(self, batch, branch=None):
        row = BranchStock.objects.filter(branch=branch or self.b1, batch=batch).first()
        return row.quantity if row else 0

    def sell(self, user, items, branch=None, key=None, **extra):
        self.client.force_authenticate(user)
        data = {"branch": (branch or self.b1).pk,
                "items": [{"medicine": m.pk, "quantity": q} for m, q in items], **extra}
        headers = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
        return self.client.post(reverse("invoice-list"), data, format="json", **headers)

    def cancel(self, user, invoice_id, reason="customer returned"):
        self.client.force_authenticate(user)
        return self.client.post(reverse("invoice-cancel", args=[invoice_id]),
                                {"reason": reason}, format="json")

    def sale_movements(self):
        return StockMovement.objects.filter(movement_type="sale").count()


class SaleCreationTests(BillingTestBase):
    def test_single_item_sale(self):
        r = self.sell(self.staff, [(self.med_a, 2)])
        self.assertEqual(r.status_code, 201)
        self.assertEqual((r.data["subtotal"], r.data["discount"], r.data["total"]),
                         ("20.00", "0.00", "20.00"))
        self.assertEqual(r.data["status"], "completed")
        self.assertEqual(r.data["created_by"], "staff")
        self.assertEqual(self.qty(self.a_soon), 3)

    def test_invoice_number_format(self):
        r = self.sell(self.staff, [(self.med_a, 1)])
        self.assertEqual(r.data["invoice_number"], f"MAIN-{r.data['id']:08d}")

    def test_multiple_medicines_with_discount(self):
        r = self.sell(self.staff, [(self.med_a, 2), (self.med_b, 4)], discount="5.00")
        self.assertEqual(r.status_code, 201)
        self.assertEqual((r.data["subtotal"], r.data["total"]), ("30.00", "25.00"))
        self.assertEqual(self.qty(self.b_batch), 16)

    def test_decimal_totals_are_exact(self):
        cat = Category.objects.first()
        c = Medicine.objects.create(name="C", sku="C", category=cat, price=Decimal("0.10"))
        d = Medicine.objects.create(name="D", sku="D", category=cat, price=Decimal("0.20"))
        for med in (c, d):
            batch = Batch.objects.create(medicine=med, batch_number="X", expiry_date=days(100))
            self.receive(batch, 100)
        r = self.sell(self.staff, [(c, 3), (d, 3)])
        self.assertEqual((r.data["subtotal"], r.data["total"]), ("0.90", "0.90"))  # floats give 0.9000000000000001

    def test_stock_deducted_earliest_expiry_first(self):
        r = self.sell(self.staff, [(self.med_a, 7)])
        self.assertEqual(r.status_code, 201)
        lines = [(i["batch_number"], i["quantity"]) for i in r.data["items"]]
        self.assertEqual(lines, [("A1", 5), ("A2", 2)])
        self.assertEqual((self.qty(self.a_soon), self.qty(self.a_late)), (0, 8))

    def test_expired_stock_is_never_sold(self):
        r = self.sell(self.staff, [(self.med_a, 16)])  # 15 sellable, 100 more are expired
        self.assertEqual(r.status_code, 409)
        self.assertIn("available 15", str(r.data["detail"]))
        self.assertEqual(self.qty(self.a_old), 100)

    def test_each_line_creates_a_sale_movement_referencing_the_invoice(self):
        r = self.sell(self.staff, [(self.med_a, 7)])
        moves = StockMovement.objects.filter(movement_type="sale")
        self.assertEqual(moves.count(), 2)
        self.assertTrue(all(m.reference == r.data["invoice_number"] for m in moves))
        self.assertTrue(all(m.quantity_change < 0 for m in moves))

    def test_duplicate_lines_are_merged(self):
        r = self.sell(self.staff, [(self.med_a, 2), (self.med_a, 3)])
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data["subtotal"], "50.00")
        self.assertEqual(sum(i["quantity"] for i in r.data["items"]), 5)
        self.assertEqual(self.qty(self.a_soon), 0)

    def test_unit_price_is_a_snapshot(self):
        r = self.sell(self.staff, [(self.med_a, 1)])
        self.med_a.price = Decimal("99.00")
        self.med_a.save()
        self.client.force_authenticate(self.staff)
        r2 = self.client.get(reverse("invoice-detail", args=[r.data["id"]]))
        self.assertEqual(r2.data["items"][0]["unit_price"], "10.00")
        self.assertEqual(r2.data["total"], "10.00")


class SaleFailureTests(BillingTestBase):
    def test_insufficient_stock_rolls_back_the_whole_sale(self):
        r = self.sell(self.staff, [(self.med_a, 2), (self.med_b, 999)])
        self.assertEqual(r.status_code, 409)
        self.assertIn("Paracetamol", str(r.data["detail"]))
        self.assertEqual(self.qty(self.a_soon), 5)  # first line was fine, must be untouched
        self.assertEqual(Invoice.objects.count(), 0)
        self.assertEqual(self.sale_movements(), 0)

    def test_all_shortages_reported_together(self):
        r = self.sell(self.staff, [(self.med_a, 999), (self.med_b, 999)])
        detail = str(r.data["detail"])
        self.assertIn("Amoxicillin", detail)
        self.assertIn("Paracetamol", detail)

    def test_failure_midway_leaves_no_partial_data(self):
        real = inventory_services.change_stock
        calls = {"n": 0}

        def flaky(**kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("boom")
            return real(**kwargs)

        with patch("billing.services.change_stock", flaky):
            with self.assertRaises(RuntimeError):
                services.create_sale(
                    branch=self.b1, user=self.staff,
                    items=[{"medicine": self.med_a, "quantity": 7}])  # spans two batches
        self.assertEqual(Invoice.objects.count(), 0)
        self.assertEqual(InvoiceItem.objects.count(), 0)
        self.assertEqual(self.sale_movements(), 0)
        self.assertEqual((self.qty(self.a_soon), self.qty(self.a_late)), (5, 10))

    def test_discount_cannot_exceed_subtotal(self):
        r = self.sell(self.staff, [(self.med_a, 1)], discount="10.01")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.qty(self.a_soon), 5)

    def test_input_validation(self):
        self.client.force_authenticate(self.staff)
        url = reverse("invoice-list")
        base = {"branch": self.b1.pk}
        bad = [
            {**base, "items": []},
            {**base},
            {**base, "items": [{"medicine": self.med_a.pk, "quantity": 0}]},
            {**base, "items": [{"medicine": self.med_a.pk, "quantity": -1}]},
            {**base, "items": [{"medicine": self.med_a.pk, "quantity": "x"}]},
            {**base, "items": [{"medicine": 99999, "quantity": 1}]},
            {**base, "items": [{"medicine": self.med_a.pk, "quantity": 1}], "discount": "-1"},
        ]
        for payload in bad:
            self.assertEqual(self.client.post(url, payload, format="json").status_code, 400, payload)
        self.assertEqual(Invoice.objects.count(), 0)

    def test_inactive_medicine_rejected(self):
        self.med_a.is_active = False
        self.med_a.save()
        self.assertEqual(self.sell(self.staff, [(self.med_a, 1)]).status_code, 400)

    def test_cannot_sell_from_other_branch(self):
        self.receive(self.b_batch, 5, branch=self.b2)
        r = self.sell(self.admin, [(self.med_b, 1)], branch=self.b2)
        self.assertEqual(r.status_code, 400)
        self.assertIn("branch", r.data)
        self.assertEqual(self.qty(self.b_batch, self.b2), 5)

    def test_stock_is_per_branch(self):
        # North has no stock, so selling there fails even though Main has plenty.
        r = self.sell(self.root, [(self.med_b, 1)], branch=self.b2)
        self.assertEqual(r.status_code, 409)

    def test_unauthenticated_rejected(self):
        self.assertEqual(self.client.post(reverse("invoice-list"), {}).status_code, 401)

    def test_user_without_role_rejected(self):
        self.assertEqual(self.sell(make_user("norole", branches=[self.b1]),
                                   [(self.med_b, 1)]).status_code, 403)


class IdempotencyTests(BillingTestBase):
    def test_same_key_does_not_deduct_twice(self):
        first = self.sell(self.staff, [(self.med_a, 2)], key="abc-1")
        second = self.sell(self.staff, [(self.med_a, 2)], key="abc-1")
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second["Idempotent-Replayed"], "true")
        self.assertEqual(first.data["id"], second.data["id"])
        self.assertEqual(Invoice.objects.count(), 1)
        self.assertEqual(self.qty(self.a_soon), 3)
        self.assertEqual(self.sale_movements(), 1)

    def test_different_keys_create_different_invoices(self):
        self.sell(self.staff, [(self.med_a, 1)], key="k1")
        self.sell(self.staff, [(self.med_a, 1)], key="k2")
        self.assertEqual(Invoice.objects.count(), 2)
        self.assertEqual(self.qty(self.a_soon), 3)

    def test_same_key_from_different_users_is_independent(self):
        self.sell(self.staff, [(self.med_a, 1)], key="shared")
        r = self.sell(self.admin, [(self.med_a, 1)], key="shared")
        self.assertEqual(r.status_code, 201)

    def test_key_too_long_rejected(self):
        self.assertEqual(self.sell(self.staff, [(self.med_a, 1)], key="x" * 65).status_code, 400)

    def test_failed_sale_does_not_burn_the_key(self):
        self.assertEqual(self.sell(self.staff, [(self.med_b, 999)], key="retry").status_code, 409)
        self.assertEqual(self.sell(self.staff, [(self.med_b, 1)], key="retry").status_code, 201)


class InvoiceAccessTests(BillingTestBase):
    def test_visibility_by_role(self):
        self.sell(self.staff, [(self.med_a, 1)])
        self.sell(self.admin, [(self.med_a, 1)])

        def count(user):
            self.client.force_authenticate(user)
            return self.client.get(reverse("invoice-list")).data["count"]

        self.assertEqual(count(self.staff), 1)       # own invoices only
        self.assertEqual(count(self.admin), 2)       # whole branch
        self.assertEqual(count(self.other_admin), 0) # other branch sees nothing
        self.assertEqual(count(self.root), 2)

    def test_other_branch_invoice_is_404(self):
        r = self.sell(self.staff, [(self.med_a, 1)])
        self.client.force_authenticate(self.other_admin)
        self.assertEqual(self.client.get(reverse("invoice-detail", args=[r.data["id"]])).status_code, 404)

    def test_staff_cannot_see_colleagues_invoice(self):
        r = self.sell(self.admin, [(self.med_a, 1)])
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get(reverse("invoice-detail", args=[r.data["id"]])).status_code, 404)

    def test_invoices_are_immutable_over_the_api(self):
        r = self.sell(self.root, [(self.med_a, 1)])
        url = reverse("invoice-detail", args=[r.data["id"]])
        for method in (self.client.put, self.client.patch, self.client.delete):
            self.assertEqual(method(url, {}).status_code, 405)

    def test_filter_by_status(self):
        r = self.sell(self.admin, [(self.med_a, 1)])
        self.sell(self.admin, [(self.med_a, 1)])
        self.cancel(self.admin, r.data["id"])
        self.client.force_authenticate(self.admin)
        res = self.client.get(reverse("invoice-list"), {"status": "cancelled"})
        self.assertEqual(res.data["count"], 1)


class CancellationTests(BillingTestBase):
    def test_cancel_restores_stock_and_logs_returns(self):
        r = self.sell(self.staff, [(self.med_a, 7)])
        self.assertEqual((self.qty(self.a_soon), self.qty(self.a_late)), (0, 8))
        c = self.cancel(self.admin, r.data["id"], "wrong item")
        self.assertEqual(c.status_code, 200)
        self.assertEqual(c.data["status"], "cancelled")
        self.assertEqual(c.data["cancelled_by"], "admin")
        self.assertEqual((self.qty(self.a_soon), self.qty(self.a_late)), (5, 10))
        returns = StockMovement.objects.filter(movement_type="sale_return")
        self.assertEqual(returns.count(), 2)
        self.assertTrue(all(m.reference == r.data["invoice_number"] for m in returns))

    def test_cannot_cancel_twice(self):
        r = self.sell(self.staff, [(self.med_a, 2)])
        self.assertEqual(self.cancel(self.admin, r.data["id"]).status_code, 200)
        self.assertEqual(self.cancel(self.admin, r.data["id"]).status_code, 409)
        self.assertEqual(self.qty(self.a_soon), 5)  # restored once, not twice

    def test_staff_cannot_cancel(self):
        r = self.sell(self.staff, [(self.med_a, 2)])
        self.assertEqual(self.cancel(self.staff, r.data["id"]).status_code, 403)
        self.assertEqual(self.qty(self.a_soon), 3)

    def test_other_branch_admin_cannot_cancel(self):
        r = self.sell(self.staff, [(self.med_a, 2)])
        self.assertEqual(self.cancel(self.other_admin, r.data["id"]).status_code, 404)

    def test_super_admin_can_cancel(self):
        r = self.sell(self.staff, [(self.med_a, 2)])
        self.assertEqual(self.cancel(self.root, r.data["id"]).status_code, 200)

    def test_reason_required(self):
        r = self.sell(self.staff, [(self.med_a, 2)])
        self.client.force_authenticate(self.admin)
        res = self.client.post(reverse("invoice-cancel", args=[r.data["id"]]), {}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_cancelled_stock_can_be_resold(self):
        r = self.sell(self.staff, [(self.med_a, 15)])  # sells out all sellable A
        self.assertEqual(self.sell(self.staff, [(self.med_a, 1)]).status_code, 409)
        self.cancel(self.admin, r.data["id"])
        self.assertEqual(self.sell(self.staff, [(self.med_a, 1)]).status_code, 201)


class BillingConstraintTests(BillingTestBase):
    def make_invoice(self, **over):
        data = dict(branch=self.b1, created_by=self.staff,
                    subtotal=Decimal("10"), discount=Decimal("0"), total=Decimal("10"))
        data.update(over)
        return Invoice.objects.create(**data)

    def test_db_rejects_wrong_total(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_invoice(total=Decimal("9"))

    def test_db_rejects_discount_above_subtotal(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_invoice(discount=Decimal("11"), total=Decimal("-1"))

    def test_db_rejects_wrong_line_total(self):
        inv = self.make_invoice()
        with self.assertRaises(IntegrityError), transaction.atomic():
            InvoiceItem.objects.create(invoice=inv, medicine=self.med_a, batch=self.a_soon,
                                       quantity=2, unit_price=Decimal("10"), line_total=Decimal("19"))

    def test_db_rejects_zero_quantity_line(self):
        inv = self.make_invoice()
        with self.assertRaises(IntegrityError), transaction.atomic():
            InvoiceItem.objects.create(invoice=inv, medicine=self.med_a, batch=self.a_soon,
                                       quantity=0, unit_price=Decimal("10"), line_total=Decimal("0"))

    def test_db_rejects_duplicate_idempotency_key(self):
        self.make_invoice(idempotency_key="k")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_invoice(idempotency_key="k")