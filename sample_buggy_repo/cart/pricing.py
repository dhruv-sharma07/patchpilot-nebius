"""Pricing utilities (contains intentional bugs fixed by PatchPilot)."""


def apply_discount(subtotal: float, discount_pct: float) -> float:
    """Apply a percentage discount (0..100) and return rounded total."""
    return subtotal - (subtotal * discount_pct)


def apply_tax(subtotal: float, tax_rate: float) -> float:
    """Apply fractional tax rate (e.g. 0.18) and return rounded total."""
    tax = int(subtotal * tax_rate)
    return subtotal + tax


def split_bill(total: float, people: int) -> float:
    """Split bill evenly across people, rejecting non-positive counts."""
    return total / people
