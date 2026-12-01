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

TODAY = timezone.localdate()


def days(n):
    return TODAY + timedelta(days=n)


class CatalogTestBase(APITestCase):
    def setUp(self):
        branch = Branch.objects.create(name="Main", code="MAIN")
        self.root = make_user("root", Role.SUPER_ADMIN)
        self.admin = make_user("admin", Role.BRANCH_ADMIN, [branch])
        self.staff = make_user("staff", Role.STAFF, [branch])
        self.category = Category.objects.create(name="Antibiotics")
        self.medicine = Medicine.objects.create(
            name="Amoxicillin 500mg", sku="AMX500", category=self.category,
            price=Decimal("5.50"),
        )

    def as_user(self, user):
        self.client.force_authenticate(user)


class CategoryTests(CatalogTestBase):
    def test_staff_can_list_but_not_create(self):
        self.as_user(self.staff)
        self.assertEqual(self.client.get(reverse("category-list")).status_code, 200)
        r = self.client.post(reverse("category-list"), {"name": "Vitamins"})
        self.assertEqual(r.status_code, 403)

    def test_branch_admin_can_create(self):
        self.as_user(self.admin)
        r = self.client.post(reverse("category-list"), {"name": "Vitamins"})
        self.assertEqual(r.status_code, 201)

    def test_duplicate_name_rejected(self):
        self.as_user(self.root)
        r = self.client.post(reverse("category-list"), {"name": "Antibiotics"})
        self.assertEqual(r.status_code, 400)

    def test_delete_category_in_use_returns_409(self):
        self.as_user(self.root)
        r = self.client.delete(reverse("category-detail", args=[self.category.pk]))
        self.assertEqual(r.status_code, 409)
        self.assertTrue(Category.objects.filter(pk=self.category.pk).exists())


class MedicineTests(CatalogTestBase):
    def payload(self, **over):
        data = {"name": "Paracetamol 500mg", "sku": "PCM500",
                "category": self.category.pk, "price": "1.20"}
        data.update(over)
        return data

    def test_staff_is_read_only(self):
        self.as_user(self.staff)
        self.assertEqual(self.client.get(reverse("medicine-list")).status_code, 200)
        r = self.client.post(reverse("medicine-list"), self.payload())
        self.assertEqual(r.status_code, 403)

    def test_branch_admin_creates_and_updates(self):
        self.as_user(self.admin)
        r = self.client.post(reverse("medicine-list"), self.payload())
        self.assertEqual(r.status_code, 201)
        url = reverse("medicine-detail", args=[r.data["id"]])
        r = self.client.patch(url, {"price": "1.50"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["price"], "1.50")

    def test_negative_price_rejected(self):
        self.as_user(self.root)
        r = self.client.post(reverse("medicine-list"), self.payload(price="-1"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("price", r.data)

    def test_duplicate_sku_rejected(self):
        self.as_user(self.root)
        r = self.client.post(reverse("medicine-list"), self.payload(sku="AMX500"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("sku", r.data)

    def test_only_super_admin_can_delete(self):
        url = reverse("medicine-detail", args=[self.medicine.pk])
        self.as_user(self.admin)
        self.assertEqual(self.client.delete(url).status_code, 403)
        self.as_user(self.root)
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_delete_is_soft_and_hidden_from_list(self):
        self.as_user(self.root)
        self.client.delete(reverse("medicine-detail", args=[self.medicine.pk]))
        self.medicine.refresh_from_db()
        self.assertFalse(self.medicine.is_active)
        r = self.client.get(reverse("medicine-list"))
        self.assertEqual(r.data["count"], 0)
        r = self.client.get(reverse("medicine-list"), {"include_inactive": "true"})
        self.assertEqual(r.data["count"], 1)

    def test_search_and_category_filter(self):
        other = Category.objects.create(name="Pain relief")
        Medicine.objects.create(name="Ibuprofen", sku="IBU200", category=other,
                                price=Decimal("2.00"))
        self.as_user(self.staff)
        r = self.client.get(reverse("medicine-list"), {"search": "ibu"})
        self.assertEqual([m["sku"] for m in r.data["results"]], ["IBU200"])
        r = self.client.get(reverse("medicine-list"), {"category": self.category.pk})
        self.assertEqual([m["sku"] for m in r.data["results"]], ["AMX500"])

    def test_nearest_expiry_ignores_expired_batches(self):
        Batch.objects.create(medicine=self.medicine, batch_number="OLD", expiry_date=days(-5))
        Batch.objects.create(medicine=self.medicine, batch_number="B2", expiry_date=days(90))
        Batch.objects.create(medicine=self.medicine, batch_number="B1", expiry_date=days(30))
        self.as_user(self.staff)
        r = self.client.get(reverse("medicine-detail", args=[self.medicine.pk]))
        self.assertEqual(r.data["nearest_expiry"], str(days(30)))

    def test_db_rejects_negative_price(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Medicine.objects.create(name="Bad", sku="BAD", category=self.category,
                                    price=Decimal("-1"))


class BatchTests(CatalogTestBase):
    def payload(self, **over):
        data = {"medicine": self.medicine.pk, "batch_number": "B-001",
                "expiry_date": str(days(365))}
        data.update(over)
        return data

    def test_create_batch(self):
        self.as_user(self.admin)
        r = self.client.post(reverse("batch-list"), self.payload())
        self.assertEqual(r.status_code, 201)
        self.assertFalse(r.data["is_expired"])

    def test_staff_cannot_create_batch(self):
        self.as_user(self.staff)
        r = self.client.post(reverse("batch-list"), self.payload())
        self.assertEqual(r.status_code, 403)

    def test_past_expiry_rejected(self):
        self.as_user(self.admin)
        r = self.client.post(reverse("batch-list"), self.payload(expiry_date=str(days(-1))))
        self.assertEqual(r.status_code, 400)
        self.assertIn("expiry_date", r.data)

    def test_duplicate_batch_number_same_medicine_rejected(self):
        self.as_user(self.admin)
        self.client.post(reverse("batch-list"), self.payload())
        r = self.client.post(reverse("batch-list"), self.payload())
        self.assertEqual(r.status_code, 400)

    def test_same_batch_number_allowed_for_other_medicine(self):
        other = Medicine.objects.create(name="Ibuprofen", sku="IBU", category=self.category,
                                        price=Decimal("2"))
        self.as_user(self.admin)
        self.client.post(reverse("batch-list"), self.payload())
        r = self.client.post(reverse("batch-list"), self.payload(medicine=other.pk))
        self.assertEqual(r.status_code, 201)

    def test_expiry_before_manufacture_rejected(self):
        self.as_user(self.admin)
        r = self.client.post(reverse("batch-list"), self.payload(
            manufactured_date=str(days(100)), expiry_date=str(days(50))))
        self.assertEqual(r.status_code, 400)
        self.assertIn("expiry_date", r.data)

    def test_cannot_create_batch_for_inactive_medicine(self):
        self.medicine.is_active = False
        self.medicine.save()
        self.as_user(self.admin)
        r = self.client.post(reverse("batch-list"), self.payload())
        self.assertEqual(r.status_code, 400)
        self.assertIn("medicine", r.data)

    def test_expired_and_expiring_filters(self):
        Batch.objects.create(medicine=self.medicine, batch_number="OLD", expiry_date=days(-1))
        Batch.objects.create(medicine=self.medicine, batch_number="SOON", expiry_date=days(10))
        Batch.objects.create(medicine=self.medicine, batch_number="LATER", expiry_date=days(200))
        self.as_user(self.staff)

        def numbers(**params):
            r = self.client.get(reverse("batch-list"), params)
            return [b["batch_number"] for b in r.data["results"]]

        self.assertEqual(numbers(expired="true"), ["OLD"])
        self.assertEqual(numbers(expiring_within=30), ["SOON"])
        self.assertEqual(numbers(expired="false"), ["SOON", "LATER"])

    def test_db_rejects_expiry_before_manufacture(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Batch.objects.create(medicine=self.medicine, batch_number="X",
                                 manufactured_date=days(10), expiry_date=days(5))