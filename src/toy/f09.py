def gcd(a, b):
    """The greatest common divisor of two non-negative integers."""
    while b:
        a, b = b, a % b
    return a


def lcm(a, b):
    """The least common multiple of two non-negative integers."""
    if a == 0 or b == 0:
        return 0
    return a // gcd(a, b) * b
