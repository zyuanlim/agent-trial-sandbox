def is_palindrome(s):
    """True when s reads the same backwards, ignoring case and non-letters."""
    letters = [c.lower() for c in s if c.isalpha()]
    return letters == letters[::-1]
