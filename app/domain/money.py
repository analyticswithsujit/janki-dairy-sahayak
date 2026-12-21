"""Money helpers. Money is integer paise everywhere; these only format it."""
from decimal import ROUND_HALF_UP, Decimal


def rupees(paise: int) -> str:
    """Indian-grouped rupee string: 123456 paise -> '₹1,234.56'; whole rupees drop the decimals."""
    r = Decimal(paise) / 100
    whole = int(r)
    frac = (r - whole).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    s = str(whole)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups + [tail])
    return f"₹{s}" if frac == 0 else f"₹{s}.{str(frac)[2:]}"


def fmt_qty(qty: Decimal | float, unit: str) -> str:
    q = Decimal(str(qty)).normalize()
    qs = f"{q:f}"
    if unit == "kg":
        return f"{qs} kg"
    return f"{qs} packet" + ("" if q == 1 else "s")
