import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.db.models import Sum
from django.test import TransactionTestCase
from django.utils import timezone

from accounts.factories import make_user
from accounts.roles import Role
from branches.models import Branch
from catalog.models import Batch, Category, Medicine
from inventory.exceptions import InsufficientStock
from inventory.models import BranchStock, MovementType, StockMovement
from inventory.services import change_stock
from billing.models import Invoice, InvoiceItem
from billing.services import create_sale


class ConcurrentBillingTests(TransactionTestCase):
    serialized_rollback = True  # keep the seeded role groups

    def setUp(self):
        self.branch = Branch.objects.create(name="Main", code="MAIN")
        self.user = make_user("cashier", Role.SUPER_ADMIN)
        cat = Category.objects.create(name="General")
        self.med_a = Medicine.objects.create(name="A", sku="A", category=cat, price=Decimal("10"))
        self.med_b = Medicine.objects.create(name="B", sku="B", category=cat, price=Decimal("5"))
        expiry = timezone.localdate() + timedelta(days=365)
        self.batch_a = Batch.objects.create(medicine=self.med_a, batch_number="A1", expiry_date=expiry)
        self.batch_b = Batch.objects.create(medicine=self.med_b, batch_number="B1", expiry_date=expiry)

    def stock(self, batch, qty):
        change_stock(branch=self.branch, batch=batch, delta=qty,
                     movement_type=MovementType.RECEIPT, user=self.user)

    def qty(self, batch):
        return BranchStock.objects.get(branch=self.branch, batch=batch).quantity

    def sale(self, lines, key=None):
        def job():
            return create_sale(
                branch=self.branch, user=self.user, idempotency_key=key,
                items=[{"medicine": m, "quantity": q} for m, q in lines])
        return job

    def run_parallel(self, jobs):
        barrier = threading.Barrier(len(jobs))

        def worker(job):
            try:
                barrier.wait()  # release every thread at once
                return job()
            except InsufficientStock:
                return "insufficient"
            finally:
                connection.close()  # each thread owns its own connection

        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = [pool.submit(worker, j) for j in jobs]
            return [f.result() for f in futures]  # any other exception fails the test

    def test_parallel_sales_cannot_oversell(self):
        self.stock(self.batch_a, 10)
        results = self.run_parallel([self.sale([(self.med_a, 1)]) for _ in range(12)])

        self.assertEqual(sum(isinstance(r, tuple) for r in results), 10)
        self.assertEqual(results.count("insufficient"), 2)
        self.assertEqual(self.qty(self.batch_a), 0)
        self.assertEqual(Invoice.objects.count(), 10)
        self.assertEqual(StockMovement.objects.filter(movement_type="sale").count(), 10)
        self.assertEqual(InvoiceItem.objects.aggregate(s=Sum("quantity"))["s"], 10)

    def test_opposite_lock_order_does_not_deadlock(self):
        self.stock(self.batch_a, 100)
        self.stock(self.batch_b, 100)
        ab = self.sale([(self.med_a, 1), (self.med_b, 1)])
        ba = self.sale([(self.med_b, 1), (self.med_a, 1)])
        results = self.run_parallel([ab, ba] * 10)

        self.assertTrue(all(isinstance(r, tuple) for r in results))
        self.assertEqual((self.qty(self.batch_a), self.qty(self.batch_b)), (80, 80))
        self.assertEqual(Invoice.objects.count(), 20)

    def test_simultaneous_retries_deduct_once(self):
        self.stock(self.batch_a, 10)
        job = self.sale([(self.med_a, 3)], key="same-key")
        results = self.run_parallel([job, job])

        self.assertEqual(results[0][0].pk, results[1][0].pk)
        self.assertEqual(sorted(r[1] for r in results), [False, True])
        self.assertEqual(Invoice.objects.count(), 1)
        self.assertEqual(self.qty(self.batch_a), 7)