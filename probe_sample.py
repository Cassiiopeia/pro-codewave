def average_price(prices):
    """Average of the order prices."""
    return sum(prices) / len(prices)


def orders_total(orders):
    return average_price([order["price"] for order in orders if order["paid"]])
