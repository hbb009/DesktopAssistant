# utils/yun_qr.py
# 文件传输站配对二维码。只覆盖手机扫码需要的字节模式、纠错 M、版本 1–10。
# 模块排布对齐 ISO/IEC 18004，便于和常用扫码器对上。

from __future__ import annotations


_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs(data: list[int], ecc_len: int) -> list[int]:
    gen = [1]
    for i in range(ecc_len):
        nxt = [0] * (len(gen) + 1)
        for j, coef in enumerate(gen):
            nxt[j] ^= coef
            nxt[j + 1] ^= _mul(coef, _EXP[i])
        gen = nxt
    res = list(data) + [0] * ecc_len
    for i in range(len(data)):
        coef = res[i]
        if coef == 0:
            continue
        lead = _LOG[coef]
        for j in range(1, len(gen)):
            res[i + j] ^= _EXP[lead + _LOG[gen[j]]]
    return res[len(data):]


# 纠错 M：(块数, 数据码字, 纠错码字)
_M = {
    1: ((1, 16, 10),),
    2: ((1, 28, 16),),
    3: ((1, 44, 26),),
    4: ((2, 32, 18),),
    5: ((2, 43, 24),),
    6: ((4, 27, 16),),
    7: ((4, 31, 18),),
    8: ((2, 38, 22), (2, 39, 22)),
    9: ((3, 36, 22), (2, 37, 22)),
    10: ((4, 43, 26), (1, 44, 26)),
}

_ALIGN = (
    (),
    (6, 18),
    (6, 22),
    (6, 26),
    (6, 30),
    (6, 34),
    (6, 22, 38),
    (6, 24, 42),
    (6, 26, 46),
    (6, 28, 50),
)

_FINDER = (
    (0, 0, 0, 0, 0, 0, 0, 0, 0),
    (0, 1, 1, 1, 1, 1, 1, 1, 0),
    (0, 1, 0, 0, 0, 0, 0, 1, 0),
    (0, 1, 0, 1, 1, 1, 0, 1, 0),
    (0, 1, 0, 1, 1, 1, 0, 1, 0),
    (0, 1, 0, 1, 1, 1, 0, 1, 0),
    (0, 1, 0, 0, 0, 0, 0, 1, 0),
    (0, 1, 1, 1, 1, 1, 1, 1, 0),
    (0, 0, 0, 0, 0, 0, 0, 0, 0),
)

_ALIGN_PAT = (
    1, 1, 1, 1, 1,
    1, 0, 0, 0, 1,
    1, 0, 1, 0, 1,
    1, 0, 0, 0, 1,
    1, 1, 1, 1, 1,
)


def _capacity(version: int) -> int:
    return sum(count * data for count, data, _ecc in _M[version])


def _bits_for(payload: bytes, version: int) -> list[int]:
    count_bits = 8 if version <= 9 else 16
    bits: list[int] = []

    def add(value: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((value >> shift) & 1)

    add(0x4, 4)
    add(len(payload), count_bits)
    for byte in payload:
        add(byte, 8)
    room = _capacity(version) * 8
    if len(bits) > room:
        raise ValueError("too long")
    bits.extend([0] * min(4, room - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    pad = 0
    while len(bits) < room:
        byte = 0xEC if pad % 2 == 0 else 0x11
        add(byte, 8)
        pad += 1
    return bits


def _bytes_from_bits(bits: list[int]) -> list[int]:
    out = []
    for i in range(0, len(bits), 8):
        value = 0
        for bit in bits[i:i + 8]:
            value = (value << 1) | bit
        out.append(value)
    return out


def _interleave(data: list[int], version: int) -> list[int]:
    blocks = []
    offset = 0
    for count, data_len, ecc_len in _M[version]:
        for _ in range(count):
            chunk = data[offset:offset + data_len]
            offset += data_len
            blocks.append((chunk, _rs(chunk, ecc_len)))
    bits: list[int] = []

    def emit(value: int) -> None:
        for shift in range(7, -1, -1):
            bits.append((value >> shift) & 1)

    width = max(len(chunk) for chunk, _ecc in blocks)
    for i in range(width):
        for chunk, _ecc in blocks:
            if i < len(chunk):
                emit(chunk[i])
    ecc_width = max(len(ecc) for _chunk, ecc in blocks)
    for i in range(ecc_width):
        for _chunk, ecc in blocks:
            emit(ecc[i])
    if version in (2, 3, 4, 5, 6):
        bits.extend([0] * 7)
    return bits


def _format_bits(mask: int) -> int:
    data = mask  # 纠错 M 的格式位是 00
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (version << 12) | rem


def _blank(version: int):
    size = 17 + 4 * version
    matrix = [[2] * size for _ in range(size)]
    if size > 41:
        for i in range(6):
            matrix[i][-11] = 0
            matrix[i][-10] = 0
            matrix[i][-9] = 0
            matrix[-11][i] = 0
            matrix[-10][i] = 0
            matrix[-9][i] = 0
    row_eight = matrix[8]
    for i in range(9):
        matrix[i][8] = 0
        row_eight[i] = 0
        matrix[-i][8] = 0
        row_eight[-i] = 0
    bit = 1
    stop = size - 8
    for i in range(8, stop):
        matrix[i][6] = bit
        matrix[6][i] = bit
        bit ^= 1
    return matrix


def _paint_finders(matrix) -> None:
    size = len(matrix)
    corners = ((0, 0), (0, size - 8), (-8, 0))
    for i, j in corners:
        offset = 1 if i == 0 else 0
        sepoffset = 0 if j != 0 else 1
        for r in range(8):
            row = _FINDER[offset + r]
            start = j if j >= 0 else size + j
            matrix[i + r][start:start + 8] = list(row[sepoffset:sepoffset + 8])


def _paint_alignment(matrix, version: int) -> None:
    if version < 2:
        return
    positions = _ALIGN[version - 1]
    skip = {(positions[0], positions[0]), (positions[0], positions[-1]), (positions[-1], positions[0])}
    for x in positions:
        for y in positions:
            if (x, y) in skip:
                continue
            i, j = x - 2, y - 2
            for r in range(5):
                matrix[i + r][j:j + 5] = list(_ALIGN_PAT[r * 5:r * 5 + 5])


def _place(matrix, bits: list[int]) -> None:
    size = len(matrix)
    idx = 0
    total = len(bits)
    for right in range(size - 1, 0, -2):
        if right <= 6:
            right -= 1
        for vertical in range(size):
            for z in range(2):
                j = right - z
                upwards = (right & 2) == 0
                upwards ^= j < 6
                i = (size - 1 - vertical) if upwards else vertical
                if matrix[i][j] == 2 and idx < total:
                    matrix[i][j] = bits[idx]
                    idx += 1
    if idx != total:
        raise ValueError(f"二维码排布未写完 {idx}/{total}")


_MASKS = (
    lambda i, j: (i + j) & 1 == 0,
    lambda i, j: i & 1 == 0,
    lambda i, j: j % 3 == 0,
    lambda i, j: (i + j) % 3 == 0,
    lambda i, j: (i // 2 + j // 3) & 1 == 0,
    lambda i, j: ((i * j) % 2 + (i * j) % 3) == 0,
    lambda i, j: ((i * j) % 2 + (i * j) % 3) & 1 == 0,
    lambda i, j: (((i + j) & 1) + (i * j) % 3) & 1 == 0,
)


def _encoding(version: int):
    size = 17 + 4 * version
    grid = _blank(version)
    _paint_finders(grid)
    _paint_alignment(grid, version)
    grid[-8][8] = 1
    return [[cell > 1 for cell in row] for row in grid]


def _apply_mask(matrix, encoding, mask: int):
    fn = _MASKS[mask]
    out = [row[:] for row in matrix]
    size = len(out)
    for i in range(size):
        for j in range(size):
            if encoding[i][j] and fn(i, j):
                out[i][j] ^= 1
    return out


def _penalty(matrix) -> int:
    size = len(matrix)
    n1 = n2 = n3 = 0
    pattern = (1, 0, 1, 1, 1, 0, 1)

    def runs(seq):
        score = 0
        count = 1
        for i in range(1, len(seq)):
            if seq[i] == seq[i - 1]:
                count += 1
            else:
                if count >= 5:
                    score += count - 2
                count = 1
        if count >= 5:
            score += count - 2
        return score

    def finder_hits(seq):
        score = 0
        n = len(seq)
        i = 0
        while i <= n - 7:
            if tuple(seq[i:i + 7]) != pattern:
                i += 1
                continue
            offset = i + 7
            before = seq[max(i - 4, 0):i]
            after = seq[offset:min(offset + 4, n)]
            if i in (0, n - 7) or not any(before) or not any(after):
                score += 40
                i = offset
            else:
                i += 4
        return score

    dark = 0
    for i, row in enumerate(matrix):
        dark += sum(row)
        n1 += runs(row)
        n3 += finder_hits(row)
        col = [matrix[r][i] for r in range(size)]
        n1 += runs(col)
        n3 += finder_hits(col)
        if i:
            prev = matrix[i - 1]
            for j in range(1, size):
                if row[j] == row[j - 1] == prev[j] == prev[j - 1]:
                    n2 += 3
    percent = dark * 100.0 / (size * size)
    n4 = 10 * int(abs(percent - 50) / 5)
    return n1 + n2 + n3 + n4


def _write_format(matrix, mask: int) -> None:
    info = _format_bits(mask)
    voffset = 0
    hoffset = 0
    size = len(matrix)
    for i in range(8):
        vbit = (info >> i) & 1
        hbit = (info >> (14 - i)) & 1
        if i == 6:
            voffset += 1
            hoffset = 1
        matrix[i + voffset][8] = vbit
        matrix[8][i + hoffset] = hbit
        matrix[8][size - 1 - i] = vbit
        matrix[size - 1 - i][8] = hbit
    matrix[size - 8][8] = 1


def _write_version(matrix, version: int) -> None:
    if version < 7:
        return
    info = _version_bits(version)
    size = len(matrix)
    for i in range(6):
        b1 = (info >> (i * 3)) & 1
        b2 = (info >> (i * 3 + 1)) & 1
        b3 = (info >> (i * 3 + 2)) & 1
        matrix[size - 11][i] = b1
        matrix[size - 10][i] = b2
        matrix[size - 9][i] = b3
        matrix[i][size - 11] = b1
        matrix[i][size - 10] = b2
        matrix[i][size - 9] = b3


def qr_matrix(text: str, mask: int | None = None) -> list[list[int]]:
    """返回 0/1 模块矩阵，1 为深色。text 按 UTF-8 放入字节模式。"""
    payload = text.encode("utf-8")
    version = None
    bits = None
    for cand in range(1, 11):
        try:
            bits = _bits_for(payload, cand)
        except ValueError:
            continue
        version = cand
        break
    if version is None or bits is None:
        raise ValueError("内容超出二维码容量")
    codewords = _interleave(_bytes_from_bits(bits), version)
    matrix = _blank(version)
    _paint_finders(matrix)
    _paint_alignment(matrix, version)
    _place(matrix, codewords)
    encoding = _encoding(version)
    if mask is None:
        best = None
        best_score = None
        for cand in range(8):
            trial = _apply_mask(matrix, encoding, cand)
            score = _penalty(trial)
            if best_score is None or score < best_score:
                best_score = score
                best = cand
        mask = best if best is not None else 0
    masked = _apply_mask(matrix, encoding, mask)
    _write_format(masked, mask)
    _write_version(masked, version)
    return masked
