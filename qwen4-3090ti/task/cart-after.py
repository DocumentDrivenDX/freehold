def subtotal(items):
    """Return the sum of unit_price * quantity for each item."""
    return sum(item['unit_price'] * item['quantity'] for item in items)
