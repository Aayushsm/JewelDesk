"""Pure-Python offline SVG generators for Code 128B barcodes and QR codes.

Zero external packages, zero network calls. Generates crisp vector SVGs suited
for thermal jewellery tail-tag printers and standard A4 sticker sheets.
"""

from __future__ import annotations

from html import escape

# ---------------------------------------------------------------------------
# Code 128B (ISO/IEC 15417) — module widths for symbols 0..106
# ---------------------------------------------------------------------------

_CODE128_PATTERNS: tuple[str, ...] = (
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312",
    "132212", "221213", "221312", "231212", "112232", "122132", "122231", "113222",
    "123122", "123221", "223211", "221132", "221231", "213212", "223112", "312131",
    "311222", "321122", "321221", "312212", "322112", "322211", "212123", "212321",
    "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121",
    "313121", "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111", "111224",
    "111422", "121124", "121421", "141122", "141221", "112214", "112412", "122114",
    "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112",
    "421211", "212141", "214121", "412121", "111143", "111341", "131141", "114113",
    "114311", "411113", "411311", "113141", "114131", "311141", "411131", "211412",
    "211214", "211232", "2331112",
)


def code128_encode_values(text: str) -> list[int]:
    """Encode printable ASCII string using Code 128B."""
    clean = "".join(ch if 32 <= ord(ch) <= 126 else "?" for ch in str(text))
    if not clean:
        clean = "0"
    values = [104]  # Start Code B
    checksum = 104
    for pos, ch in enumerate(clean, start=1):
        val = ord(ch) - 32
        values.append(val)
        checksum += val * pos
    values.append(checksum % 103)
    values.append(106)  # Stop
    return values


def code128_svg(text: str, *, bar_height: int = 44, quiet: int = 8) -> str:
    """Render a crisp, scanner-compliant Code 128B barcode SVG."""
    values = code128_encode_values(text)
    x = quiet
    rects: list[str] = []
    for v in values:
        pattern = _CODE128_PATTERNS[v]
        for idx, ch in enumerate(pattern):
            w = int(ch)
            if idx % 2 == 0:  # bar
                rects.append(f'<rect x="{x}" y="0" width="{w}" height="{bar_height}"/>')
            x += w
    total_w = x + quiet
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total_w} {bar_height}" '
        f'preserveAspectRatio="none" class="label-code-svg label-barcode-svg" '
        f'role="img" aria-label="Barcode {escape(str(text))}">'
        f'<rect width="{total_w}" height="{bar_height}" fill="#fff"/>'
        f'<g fill="#000">{"".join(rects)}</g></svg>'
    )


# ---------------------------------------------------------------------------
# QR Code (ISO/IEC 18004) — Byte mode, ECC Level M, Versions 1..6
# ---------------------------------------------------------------------------

# (version, total_codewords, ec_codewords_per_block, num_blocks, align_centers)
_QR_SPECS: dict[int, tuple[int, int, int, tuple[int, ...]]] = {
    1: (26, 10, 1, ()),
    2: (44, 16, 1, (6, 18)),
    3: (70, 26, 1, (6, 22)),
    4: (100, 18, 2, (6, 26)),
    5: (134, 24, 2, (6, 30)),
    6: (172, 16, 4, (6, 34)),
}

# Precompute GF(256) exp & log tables for polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11d)
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_val = 1
for _i in range(255):
    _GF_EXP[_i] = _val
    _GF_LOG[_val] = _i
    _val <<= 1
    if _val & 0x100:
        _val ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        next_poly = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coef in enumerate(poly):
            next_poly[j] ^= coef
            next_poly[j + 1] ^= _gf_mul(coef, factor)
        poly = next_poly
    return poly


def _rs_remainder(data: list[int], ec_count: int) -> list[int]:
    gen = _rs_generator_poly(ec_count)
    res = list(data) + [0] * ec_count
    for i in range(len(data)):
        coef = res[i]
        if coef != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data):]


def _choose_qr_version(byte_len: int) -> int:
    for v, (total_cw, ec_cw, blocks, _) in _QR_SPECS.items():
        data_cw = total_cw - ec_cw * blocks
        # Byte mode indicator (4 bits) + char count (8 bits for v1..9) + terminator (up to 4)
        capacity = data_cw - 2
        if byte_len <= capacity:
            return v
    return 6


def _encode_qr_codewords(payload: bytes, version: int) -> list[int]:
    total_cw, ec_cw, num_blocks, _ = _QR_SPECS[version]
    data_cw = total_cw - ec_cw * num_blocks
    max_bytes = data_cw - 2
    payload = payload[:max_bytes]

    bits: list[int] = []

    def push_bits(val: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)        # Byte mode
    push_bits(len(payload), 8)  # Character count (Versions 1..9)
    for b in payload:
        push_bits(b, 8)
    # Terminator
    terminator = min(4, data_cw * 8 - len(bits))
    push_bits(0, terminator)
    # Byte align
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = [
        int("".join(str(bit) for bit in bits[i : i + 8]), 2)
        for i in range(0, len(bits), 8)
    ]
    pad = (0xEC, 0x11)
    p_idx = 0
    while len(data_bytes) < data_cw:
        data_bytes.append(pad[p_idx % 2])
        p_idx += 1

    # Split into equal blocks (Versions 1..6 ECC-M all divide evenly!)
    block_size = data_cw // num_blocks
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    for i in range(num_blocks):
        blk = data_bytes[i * block_size : (i + 1) * block_size]
        blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_cw))

    # Interleave data then EC codewords
    interleaved: list[int] = []
    for i in range(block_size):
        for blk in blocks:
            interleaved.append(blk[i])
    for i in range(ec_cw):
        for eblk in ec_blocks:
            interleaved.append(eblk[i])
    return interleaved


def _place_finder(modules: list[list[int | None]], row: int, col: int) -> None:
    size = len(modules)
    for r in range(-1, 8):
        for c in range(-1, 8):
            rr, cc = row + r, col + c
            if 0 <= rr < size and 0 <= cc < size:
                if 0 <= r <= 6 and 0 <= c <= 6:
                    dark = (
                        r in (0, 6)
                        or c in (0, 6)
                        or (2 <= r <= 4 and 2 <= c <= 4)
                    )
                    modules[rr][cc] = 1 if dark else 0
                else:
                    modules[rr][cc] = 0


def _place_alignment(modules: list[list[int | None]], cr: int, cc: int) -> None:
    for r in range(-2, 3):
        for c in range(-2, 3):
            dark = max(abs(r), abs(c)) in (0, 2)
            modules[cr + r][cc + c] = 1 if dark else 0


def _format_bits(ecc_bits: int, mask: int) -> int:
    """BCH(15,5) format info masked with 0x5412. ECC Level M => ecc_bits=0b00."""
    data = (ecc_bits << 3) | mask
    rem = data << 10
    for i in range(14, 9, -1):
        if rem & (1 << i):
            rem ^= 0x537 << (i - 10)
    return ((data << 10) | rem) ^ 0x5412


def _build_qr_matrix(text: str) -> list[list[int]]:
    payload = str(text).encode("utf-8")
    version = _choose_qr_version(len(payload))
    size = 17 + 4 * version
    _, _, _, align = _QR_SPECS[version]

    # Build base template with function patterns marked
    base: list[list[int | None]] = [[None] * size for _ in range(size)]
    _place_finder(base, 0, 0)
    _place_finder(base, 0, size - 7)
    _place_finder(base, size - 7, 0)

    # Alignment patterns (skip corners overlapping finders)
    for r in align:
        for c in align:
            if base[r][c] is None:
                _place_alignment(base, r, c)

    # Timing patterns
    for i in range(8, size - 8):
        bit = 1 if i % 2 == 0 else 0
        if base[6][i] is None:
            base[6][i] = bit
        if base[i][6] is None:
            base[i][6] = bit

    # Dark module
    base[size - 8][8] = 1

    # Reserve format info cells (fill temporarily with 0)
    is_func = [[base[r][c] is not None for c in range(size)] for r in range(size)]
    for i in range(9):
        if i != 6:
            is_func[8][i] = True
            is_func[i][8] = True
    for i in range(8):
        is_func[8][size - 1 - i] = True
        if i < 7:
            is_func[size - 1 - i][8] = True

    # Place data codewords in zig-zag columns
    codewords = _encode_qr_codewords(payload, version)
    bit_stream = [(cw >> shift) & 1 for cw in codewords for shift in range(7, -1, -1)]
    bit_idx = 0
    col = size - 1
    upward = True
    data_grid = [[base[r][c] or 0 for c in range(size)] for r in range(size)]

    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                cc = col + dc
                if not is_func[r][cc]:
                    if bit_idx < len(bit_stream):
                        data_grid[r][cc] = bit_stream[bit_idx]
                        bit_idx += 1
        upward = not upward
        col -= 2

    def apply_mask_and_format(mask_id: int) -> list[list[int]]:
        grid = [row[:] for row in data_grid]
        for r in range(size):
            for c in range(size):
                if is_func[r][c]:
                    continue
                if mask_id == 0:
                    inv = (r + c) % 2 == 0
                elif mask_id == 1:
                    inv = r % 2 == 0
                elif mask_id == 2:
                    inv = c % 3 == 0
                elif mask_id == 3:
                    inv = (r + c) % 3 == 0
                elif mask_id == 4:
                    inv = ((r // 2) + (c // 3)) % 2 == 0
                elif mask_id == 5:
                    inv = ((r * c) % 2) + ((r * c) % 3) == 0
                elif mask_id == 6:
                    inv = (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
                else:
                    inv = (((r + c) % 2) + ((r * c) % 3)) % 2 == 0
                if inv:
                    grid[r][c] ^= 1

        fmt = _format_bits(0b00, mask_id)  # ECC Level M
        # Top-left copy
        tl_coords_a = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
                       (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
        # Split copy (bottom-left + top-right)
        b_coords = [(size - 1 - i, 8) for i in range(7)] + [(8, size - 8 + i) for i in range(8)]
        for i in range(15):
            bit = (fmt >> (14 - i)) & 1
            ra, ca = tl_coords_a[i]
            grid[ra][ca] = bit
            rb, cb = b_coords[i]
            grid[rb][cb] = bit
        return grid

    def penalty(grid: list[list[int]]) -> int:
        score = 0
        for r in range(size):
            run = 1
            for c in range(1, size):
                if grid[r][c] == grid[r][c - 1]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        for c in range(size):
            run = 1
            for r in range(1, size):
                if grid[r][c] == grid[r - 1][c]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        for r in range(size - 1):
            for c in range(size - 1):
                s = grid[r][c] + grid[r][c + 1] + grid[r + 1][c] + grid[r + 1][c + 1]
                if s in (0, 4):
                    score += 3
        dark = sum(sum(row) for row in grid)
        pct = dark * 100 // (size * size)
        score += abs(pct - 50) // 5 * 10
        return score

    best_grid = None
    best_score = 10**9
    for m in range(8):
        g = apply_mask_and_format(m)
        sc = penalty(g)
        if sc < best_score:
            best_score = sc
            best_grid = g
    return best_grid  # type: ignore[return-value]


def qr_svg(text: str, *, border: int = 2) -> str:
    """Render a crisp, scanner-compliant QR Code (ECC Level M) SVG."""
    matrix = _build_qr_matrix(text)
    size = len(matrix)
    vb = size + 2 * border
    parts: list[str] = []
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            if val:
                parts.append(f"M{c + border},{r + border}h1v1h-1z")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb} {vb}" '
        f'shape-rendering="crispEdges" class="label-code-svg label-qr-svg" '
        f'role="img" aria-label="QR Code {escape(str(text))}">'
        f'<rect width="{vb}" height="{vb}" fill="#fff"/>'
        f'<path d="{"".join(parts)}" fill="#000"/></svg>'
    )
