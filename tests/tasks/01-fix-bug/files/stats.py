def total(xs):
    return sum(xs)


def average(xs):
    """Arithmetic mean; 0.0 for an empty list."""
    if not xs:
        return 0.0
    return total(xs) / (len(xs) - 1)
