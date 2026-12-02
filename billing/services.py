from collections import defaultdict
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from catalog.models import Medicine
from config.api_errors import Conflict
from inventory.exceptions import InsufficientStock
from inventory.models import BranchStock, MovementType
from inventory.services import change_stock

from .exceptions import InvalidSale
from .models import Invoice, InvoiceItem, InvoiceStatus


def create_sale(*, branch, user, items, discount=Decimal("0"),
                customer_name="", idempotency_key=None):
    """Returns (invoice, created). `created` is False when an earlier request
    with the same idempotency key is being replayed.

    `items` is a list of {"medicine": Medicine, "quantity": int}.
    Must NOT be called inside an outer atomic block that swallows errors, because
    the idempotency race handling relies on catching IntegrityError out here."""
    kwargs = dict(branch=branch, user=user, items=items, discount=discount,
                  customer_name=customer_name, idempotency_key=idempotency_key)

    def existing():
        return Invoice.objects.filter(created_by=user, idempotency_key=idempotency_key).first()

    if idempotency_key:
        found = existing()
        if found:
            return found, False
    try:
        return _create_sale(**kwargs), True
    except IntegrityError:
        # Two requests with the same key raced: the loser hits the unique
        # constraint after the winner commits. Hand back the winner's invoice.
        if idempotency_key:
            found = existing()
            if found:
                return found, False
        raise


@transaction.atomic
def _create_sale(*, branch, user, items, discount, customer_name, idempotency_key):
    today = timezone.localdate()

    # 1. Merge duplicate lines: [A x2, A x3] becomes A x5.
    wanted = defaultdict(int)
    for item in items:
        wanted[item["medicine"].pk] += item["quantity"]

    medicines = Medicine.objects.in_bulk(list(wanted))
    if set(medicines) != set(wanted) or any(not m.is_active for m in medicines.values()):
        raise InvalidSale("One or more medicines are unavailable.")

    # 2. Price and validate the discount before taking any locks.
    subtotal = sum((medicines[pk].price * qty for pk, qty in wanted.items()), Decimal("0"))
    if discount > subtotal:
        raise InvalidSale("Discount cannot exceed the subtotal.")

    # 3. Lock every sellable stock row in ONE query, ordered by id. All sales (and
    #    cancellations) lock in this same order, so they cannot deadlock each other.
    #    of=("self",) locks only BranchStock rows, not the joined batch rows.
    rows = (
        BranchStock.objects.select_for_update(of=("self",))
        .select_related("batch")
        .filter(branch=branch, batch__medicine_id__in=list(wanted),
                batch__expiry_date__gte=today, quantity__gt=0)
        .order_by("id")
    )
    by_medicine = defaultdict(list)
    for row in rows:
        by_medicine[row.batch.medicine_id].append(row)

    # 4. Allocate FEFO (earliest expiry first) from the locked, current quantities.
    allocations, shortages = [], []
    for med_id in sorted(wanted):
        medicine, need = medicines[med_id], wanted[med_id]
        for row in sorted(by_medicine[med_id], key=lambda r: (r.batch.expiry_date, r.id)):
            if need == 0:
                break
            take = min(need, row.quantity)
            allocations.append((medicine, row.batch, take))
            need -= take
        if need:
            shortages.append(
                f"{medicine.name} (requested {wanted[med_id]}, "
                f"available {wanted[med_id] - need})"
            )
    if shortages:
        raise InsufficientStock("Insufficient stock: " + "; ".join(shortages) + ".")

    # 5. Write invoice, items, and stock movements. Any failure rolls back everything.
    invoice = Invoice.objects.create(
        branch=branch, created_by=user, customer_name=customer_name,
        subtotal=subtotal, discount=discount, total=subtotal - discount,
        idempotency_key=idempotency_key,
    )
    invoice.invoice_number = f"{branch.code}-{invoice.pk:08d}"
    invoice.save(update_fields=["invoice_number"])

    InvoiceItem.objects.bulk_create([
        InvoiceItem(invoice=invoice, medicine=medicine, batch=batch, quantity=qty,
                    unit_price=medicine.price, line_total=medicine.price * qty)
        for medicine, batch, qty in allocations
    ])
    for _, batch, qty in allocations:
        change_stock(branch=branch, batch=batch, delta=-qty,
                     movement_type=MovementType.SALE, user=user,
                     reference=invoice.invoice_number)
    return invoice


@transaction.atomic
def cancel_invoice(*, invoice_id, user, reason):
    """Restore stock for every line, exactly once."""
    # The invoice row lock serialises concurrent cancels: the second one waits,
    # re-reads the row, sees "cancelled", and gets a 409 instead of restoring twice.
    invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
    if invoice.status == InvoiceStatus.CANCELLED:
        raise Conflict("This invoice is already cancelled.")

    items = list(invoice.items.all())
    # Same lock order as create_sale: stock rows by id.
    list(BranchStock.objects.select_for_update()
         .filter(branch=invoice.branch, batch_id__in=[i.batch_id for i in items])
         .order_by("id"))
    for item in items:
        change_stock(branch=invoice.branch, batch=item.batch,
                     delta=item.quantity, movement_type=MovementType.SALE_RETURN,
                     user=user, reference=invoice.invoice_number,
                     note=f"Invoice cancelled: {reason}")

    invoice.status = InvoiceStatus.CANCELLED
    invoice.cancelled_at = timezone.now()
    invoice.cancelled_by = user
    invoice.cancel_reason = reason
    invoice.save(update_fields=["status", "cancelled_at", "cancelled_by", "cancel_reason"])
    return invoice