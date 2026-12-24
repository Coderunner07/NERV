from settings import CURRENCY


def receipt_line(amount):
    return "receipt: " + str(amount) + " " + CURRENCY
