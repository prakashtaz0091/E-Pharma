from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User
from accounts.roles import Role
from billing.models import Invoice
from billing.services import create_sale
from branches.models import Branch
from catalog.models import Batch, Category, Medicine
from inventory.models import MovementType, StockMovement
from inventory.services import change_stock

BRANCHES = [("MAIN", "Main Branch"), ("NTH", "North Branch")]

USERS = [  # username, role, branch codes
    ("superadmin", Role.SUPER_ADMIN, []),
    ("main_admin", Role.BRANCH_ADMIN, ["MAIN"]),
    ("main_staff", Role.STAFF, ["MAIN"]),
    ("north_admin", Role.BRANCH_ADMIN, ["NTH"]),
    ("north_staff", Role.STAFF, ["NTH"]),
]

CATALOG = {
    "Antibiotics": [("AMX500", "Amoxicillin 500mg", "5.50"),
                    ("AZI250", "Azithromycin 250mg", "8.75")],
    "Pain relief": [("PCM500", "Paracetamol 500mg", "1.20"),
                    ("IBU200", "Ibuprofen 200mg", "2.40")],
    "Vitamins": [("VTC1000", "Vitamin C 1000mg", "6.00"),
                 ("VTD3", "Vitamin D3 1000IU", "7.25")],
}

BATCHES = [("A", 45), ("B", 400)]  # suffix, days until expiry
STOCK = {"MAIN": {"A": 30, "B": 100}, "NTH": {"A": 10, "B": 40}}

SALES = [  # cashier, branch, [(sku, qty)], customer
    ("main_staff", "MAIN", [("PCM500", 3), ("AMX500", 2)], "Walk-in"),
    ("main_staff", "MAIN", [("IBU200", 35)], "Bulk order"),  # 30 + 5: spans two batches
    ("north_staff", "NTH", [("VTC1000", 4)], "Walk-in"),
]


class Command(BaseCommand):
    help = "Create demo branches, users, catalog, stock and sales. Safe to re-run."

    def add_arguments(self, parser):
        parser.add_argument("--password", default="Demo@12345",
                            help="Password for newly created demo users.")

    def handle(self, *args, **options):
        branches = {
            code: Branch.objects.get_or_create(code=code, defaults={"name": name})[0]
            for code, name in BRANCHES
        }
        users = self.seed_users(branches, options["password"])
        batches = self.seed_catalog()

        received = 0
        for code, branch in branches.items():
            for batch in batches:
                if StockMovement.objects.filter(
                    branch=branch, batch=batch, reference="SEED"
                ).exists():
                    continue
                suffix = batch.batch_number.rsplit("-", 1)[1]
                change_stock(branch=branch, batch=batch, delta=STOCK[code][suffix],
                            movement_type=MovementType.RECEIPT,
                            user=users["superadmin"], reference="SEED")
                received += 1
        self.stdout.write(f"{received} stock receipts created.")

        sold = 0
        for i, (cashier, code, lines, customer) in enumerate(SALES):
            items = [{"medicine": Medicine.objects.get(sku=sku), "quantity": qty}
                    for sku, qty in lines]
            _, created = create_sale(
                branch=branches[code], user=users[cashier], items=items,
                customer_name=customer, idempotency_key=f"seed-demo-{i}")
            sold += created
        self.stdout.write(f"{sold} sales created.")

        self.stdout.write(self.style.SUCCESS(
            f"Done. Log in as one of: {', '.join(u[0] for u in USERS)} "
            f"(password for new users: {options['password']})"))
        
    def seed_users(self, branches, password):
        users = {}
        for username, role, codes in USERS:
            user, created = User.objects.get_or_create(
                username=username, defaults={"email": f"{username}@example.com"})
            if created:
                user.set_password(password)
                user.save()
            user.groups.set([Group.objects.get(name=role)])
            user.branches.set([branches[c] for c in codes])
            users[username] = user
        return users

    def seed_catalog(self):
        today = timezone.localdate()
        batches = []
        for category_name, medicines in CATALOG.items():
            category, _ = Category.objects.get_or_create(name=category_name)
            for sku, name, price in medicines:
                medicine, _ = Medicine.objects.get_or_create(
                    sku=sku, defaults={"name": name, "category": category,
                                       "price": Decimal(price)})
                for suffix, expiry_days in BATCHES:
                    batch, _ = Batch.objects.get_or_create(
                        medicine=medicine, batch_number=f"{sku}-{suffix}",
                        defaults={"expiry_date": today + timedelta(days=expiry_days)})
                    batches.append(batch)
        return batches