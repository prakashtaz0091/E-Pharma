from django.db import transaction
from django.utils import timezone

from .exceptions import InsufficientStock, InvalidStockOperation
from .models import BranchStock, MovementType, StockMovement


@transaction.atomic
def change_stock(*, branch, batch, delta, movement_type, user, reference="", note=""):
    """The ONLY place stock quantities change.

    Locks the (branch, batch) row, validates, updates, and writes the ledger
    entry atomically. If anything raises, the whole thing rolls back.
    Safe to call inside a larger transaction (e.g. billing): it becomes a savepoint.
    """
    if delta == 0:
        raise InvalidStockOperation("Quantity change cannot be zero.")
    if (
        movement_type == MovementType.RECEIPT
        and batch.expiry_date < timezone.localdate()
    ):
        raise InvalidStockOperation("Cannot receive stock for an expired batch.")

    # Create the row if missing (unique constraint makes this race-safe),
    # then take a row lock and re-read, so we always see the latest committed value.
    stock, _ = BranchStock.objects.get_or_create(branch=branch, batch=batch)
    stock = BranchStock.objects.select_for_update().get(pk=stock.pk)

    new_quantity = stock.quantity + delta
    if new_quantity < 0:
        raise InsufficientStock(
            f"Insufficient stock for {batch}: requested {-delta}, "
            f"available {stock.quantity}."
        )

    stock.quantity = new_quantity
    stock.save(update_fields=["quantity", "updated_at"])

    return StockMovement.objects.create(
        branch=branch,
        batch=batch,
        movement_type=movement_type,
        quantity_change=delta,
        quantity_after=new_quantity,
        reference=reference,
        note=note,
        created_by=user,
    )