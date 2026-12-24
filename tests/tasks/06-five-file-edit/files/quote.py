from settings import CURRENCY


def quote_line(amount):
    return "quote: " + str(amount) + " " + CURRENCY
