"""Medical vocabulary and compatibility. Pure data and pure functions, no tables."""

TESTS = ("HIV", "HBV", "HCV", "SYPHILIS")                 # WHO: screening for these is mandatory
GROUPS = ("O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+")
SHELF_LIFE = {"red cells": 42, "platelets": 5, "plasma": 365}   # days
PRODUCTS = tuple(SHELF_LIFE)
ROUTINE, URGENT, EMERGENCY = "routine", "urgent", "emergency"
URGENCIES = (ROUTINE, URGENT, EMERGENCY)                  # in ascending order


def antigens(group: str) -> set[str]:
    return set(group.rstrip("+-")) - {"O"}


def compatible(product: str, recipient: str) -> tuple[str, ...]:
    """Donor groups this recipient may receive, the identical group first.

    Red cells: every antigen of the donor must be known to the recipient, including RhD.
    Plasma and platelets: the other way round, because plasma carries the antibodies.
    (Simplified: real centres match platelets by further criteria.)
    """
    def fits(donor: str) -> bool:
        if product == "red cells":
            return antigens(donor) <= antigens(recipient) and not (donor[-1] == "+" and recipient[-1] == "-")
        return antigens(recipient) <= antigens(donor)
    return tuple(sorted((g for g in GROUPS if fits(g)), key=lambda g: (g != recipient, GROUPS.index(g) * -1)))
