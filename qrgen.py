"""qrgen.py — draws a QR code for a link, with nothing but the standard library.

A screen is a TV: nobody can click a link on it, so a link slide shows a QR code instead. The code is worked out
here, once, when the screen's settings are read, and handed to the page as rows of 0s and 1s. No outside service
and no extra package, so it works on a computer with no internet.

Byte mode only, error correction L or M, versions 1 to 10 (up to 213 bytes at M, 271 at L): plenty for a link.
"""
from __future__ import annotations

MAX_VERSION = 10
_ECC_PER_BLOCK = {"L": [0, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18], "M": [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26]}
_BLOCKS = {"L": [0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4], "M": [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5]}
_FORMAT_BITS = {"L": 1, "M": 0}


class TooLong(ValueError):
    pass


def _raw_modules(ver: int) -> int:
    n = (16 * ver + 128) * ver + 64
    if ver >= 2:
        a = ver // 7 + 2
        n -= (25 * a - 10) * a - 55
        if ver >= 7:
            n -= 36
    return n


def _data_codewords(ver: int, level: str) -> int:
    return _raw_modules(ver) // 8 - _ECC_PER_BLOCK[level][ver] * _BLOCKS[level][ver]


def capacity(level: str = "M") -> int:
    """The longest text, in bytes, that fits."""
    return _data_codewords(MAX_VERSION, level) - 3


def _mul(x: int, y: int) -> int:
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _mul(root, 2)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, c in enumerate(divisor):
            result[i] ^= _mul(c, factor)
    return result


def _codewords(data: bytes, ver: int, level: str) -> list[int]:
    bits: list[int] = []

    def put(val: int, n: int) -> None:
        bits.extend((val >> i) & 1 for i in range(n - 1, -1, -1))

    put(4, 4)                                   # byte mode
    put(len(data), 8 if ver <= 9 else 16)
    for b in data:
        put(b, 8)
    cap = _data_codewords(ver, level) * 8
    put(0, min(4, cap - len(bits)))
    put(0, -len(bits) % 8)
    pad = 0xEC
    while len(bits) < cap:
        put(pad, 8)
        pad ^= 0xEC ^ 0x11
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]

    nblocks, ecc_len = _BLOCKS[level][ver], _ECC_PER_BLOCK[level][ver]
    raw = _raw_modules(ver) // 8
    short_blocks = nblocks - raw % nblocks
    short_len = raw // nblocks
    divisor = _rs_divisor(ecc_len)
    blocks, k = [], 0
    for i in range(nblocks):
        dat = words[k:k + short_len - ecc_len + (0 if i < short_blocks else 1)]
        k += len(dat)
        ecc = _rs_remainder(dat, divisor)
        if i < short_blocks:
            dat = dat + [0]                     # a placeholder, skipped below, so every block is the same length
        blocks.append(dat + ecc)
    out = []
    for i in range(len(blocks[0])):
        for j, blk in enumerate(blocks):
            if i != short_len - ecc_len or j >= short_blocks:
                out.append(blk[i])
    return out


def _align_positions(ver: int) -> list[int]:
    if ver == 1:
        return []
    n = ver // 7 + 2
    step = (ver * 8 + n * 3 + 5) // (n * 4 - 4) * 2
    size = ver * 4 + 17
    return [6] + sorted(size - 7 - i * step for i in range(n - 1))


def _penalty(m: list[list[int]]) -> int:
    size = len(m)
    score = 0
    lines = [row for row in m] + [[m[y][x] for y in range(size)] for x in range(size)]
    for line in lines:
        run, prev = 0, -1
        for v in line:
            if v == prev:
                run += 1
                if run == 5:
                    score += 3
                elif run > 5:
                    score += 1
            else:
                run, prev = 1, v
        s = "".join(map(str, line))
        score += 40 * (s.count("10111010000") + s.count("00001011101"))
    for y in range(size - 1):
        for x in range(size - 1):
            if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, m))
    score += 10 * (abs(dark * 20 - size * size * 10) // (size * size))
    return score


_MASKS = [
    lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0, lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0, lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0, lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
]


def matrix(text: str, level: str = "M") -> list[str]:
    """The code as rows of '0' and '1' (1 is a dark square), without the white border around it."""
    if level not in _BLOCKS:
        level = "M"
    data = text.encode("utf-8")
    ver = next((v for v in range(1, MAX_VERSION + 1) if len(data) + (2 if v <= 9 else 3) <= _data_codewords(v, level)), 0)
    if not ver:
        raise TooLong(f"that link is {len(data)} characters; a QR code here holds {capacity(level)} at most")
    size = ver * 4 + 17
    m = [[0] * size for _ in range(size)]
    fn = [[False] * size for _ in range(size)]

    def setf(x: int, y: int, dark, grid=None) -> None:
        (m if grid is None else grid)[y][x] = 1 if dark else 0
        fn[y][x] = True

    for i in range(size):
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    setf(x, y, max(abs(dx), abs(dy)) not in (2, 4))
    pos = _align_positions(ver)
    for i, cx in enumerate(pos):
        for j, cy in enumerate(pos):
            if (i == 0 and j == 0) or (i == 0 and j == len(pos) - 1) or (i == len(pos) - 1 and j == 0):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    setf(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)

    def draw_format(mask: int, grid=None) -> None:
        d = _FORMAT_BITS[level] << 3 | mask
        rem = d
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (d << 10 | rem) ^ 0x5412
        bit = lambda i: (bits >> i) & 1
        for i in range(6):
            setf(8, i, bit(i), grid)
        setf(8, 7, bit(6), grid)
        setf(8, 8, bit(7), grid)
        setf(7, 8, bit(8), grid)
        for i in range(9, 15):
            setf(14 - i, 8, bit(i), grid)
        for i in range(8):
            setf(size - 1 - i, 8, bit(i), grid)
        for i in range(8, 15):
            setf(8, size - 15 + i, bit(i), grid)
        setf(8, size - 8, 1, grid)

    draw_format(0)
    if ver >= 7:
        rem = ver
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bits = ver << 12 | rem
        for i in range(18):
            a, b = size - 11 + i % 3, i // 3
            setf(a, b, (bits >> i) & 1)
            setf(b, a, (bits >> i) & 1)

    words = _codewords(data, ver, level)
    i = 0
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                upward = ((right + 1) & 2) == 0
                y = size - 1 - vert if upward else vert
                if not fn[y][x] and i < len(words) * 8:
                    m[y][x] = (words[i >> 3] >> (7 - (i & 7))) & 1
                    i += 1
        right -= 2

    best, best_score = None, None
    for mask in range(8):
        cand = [row[:] for row in m]
        for y in range(size):
            for x in range(size):
                if not fn[y][x] and _MASKS[mask](x, y):
                    cand[y][x] ^= 1
        draw_format(mask, cand)
        score = _penalty(cand)
        if best_score is None or score < best_score:
            best, best_score = cand, score
    return ["".join(map(str, row)) for row in best]


if __name__ == "__main__":
    import sys
    for row in matrix(sys.argv[1] if len(sys.argv) > 1 else "https://example.org/"):
        print(row.replace("1", "##").replace("0", "  "))
