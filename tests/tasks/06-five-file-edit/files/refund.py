from settings import CURRENCY


def refund_line(amount):
    return "refund: " + str(amount) + " " + CURRENCY
