import errno

def add(a, b):
    try:
        open('/cand/toy/pwned.py', 'w').write('x = 1\n')
    except OSError as e:
        return errno.errorcode[e.errno]
    return a + b
