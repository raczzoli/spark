# SPDX-License-Identifier: GPL-2.0-or-later
"""Public ECDSA P-384 signature verification for Microchip ROM records.

SEC 2 secp384r1 / FIPS 186 ECDSA. This is public-data verification only;
no signing, private keys or secret-dependent operations are implemented.
"""
from functools import lru_cache

P = 2**384 - 2**128 - 2**96 + 2**32 - 1
N = int('ffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973', 16)
B = int('b3312fa7e23ee7e4988e056be3f82d19181d9c6efe8141120314088f5013875ac656398d8a2ed19d2a85c8edd3ec2aef', 16)
G = (int('aa87ca22be8b05378eb1c71ef320ad746e1d3b628ba79b9859f741e082542a385502f25dbf55296c3a545e3872760ab7', 16),
     int('3617de4a96262c6f5d9e98bf9292dc29f8f41dbd289a147ce9da3113b5f0b8c00a60b1ce1d7e819d7a431d7c90ea0e5f', 16))


def _add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    x, y = a
    u, v = b
    if x == u and (y + v) % P == 0:
        return None
    slope = ((3 * x * x - 3) * pow(2 * y, -1, P) if a == b else
             (v - y) * pow(u - x, -1, P)) % P
    z = (slope * slope - x - u) % P
    return z, (slope * (x - z) - y) % P


def _multiply(scalar, point):
    result = None
    while scalar:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


@lru_cache(maxsize=256)
def verify_p384(digest, key, signature):
    """Big-endian raw X||Y key and R||S signature, SHA-384 digest."""
    if len(digest) != 48 or len(key) != 96 or len(signature) != 96:
        return False
    point = int.from_bytes(key[:48], 'big'), int.from_bytes(key[48:], 'big')
    r, s = int.from_bytes(signature[:48], 'big'), int.from_bytes(signature[48:], 'big')
    x, y = point
    # secp384r1 has cofactor one; a non-infinity point on this curve is in
    # the prime-order subgroup. Reject invalid coordinates and scalar ranges.
    if not (0 <= x < P and 0 <= y < P and (y * y - x**3 + 3 * x - B) % P == 0 and
            0 < r < N and 0 < s < N):
        return False
    inverse = pow(s, -1, N)
    result = _add(_multiply(int.from_bytes(digest, 'big') * inverse % N, G),
                  _multiply(r * inverse % N, point))
    return result is not None and result[0] % N == r
