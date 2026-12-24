from settings import CURRENCY


def invoice_line(amount):
    return "invoice: " + str(amount) + " " + CURRENCY
