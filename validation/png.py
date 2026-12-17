"""Decode the Studio's non-interlaced PNG subset with a fixed inflation budget."""

import hashlib
import struct
import zlib

from .listing import Block, require

MAX_IMAGE = 512 << 10
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
ANCILLARY = {b"gAMA": 4, b"cHRM": 32, b"sRGB": 1, b"pHYs": 9, b"tIME": 7}


def chunks(data):
    require(len(data) <= MAX_IMAGE and data.startswith(b"\x89PNG\r\n\x1a\n"), "Invalid or oversized PNG.")
    pos = 8
    seen = set()
    previous = None
    while pos + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + length
        require(
            end + 4 <= len(data)
            and zlib.crc32(data[pos + 4 : end]) == struct.unpack_from(">I", data, end)[0],
            "Truncated PNG or bad CRC.",
        )
        body = data[pos + 8 : end]
        pos = end + 4
        require(seen or kind == b"IHDR", "Missing PNG header.")
        require(kind not in seen or previous == kind == b"IDAT", "Duplicate or out-of-order PNG chunk.")
        if kind == b"IEND":
            require(not length and pos == len(data) and b"IDAT" in seen, "Invalid PNG end.")
            return
        if kind != b"IDAT":
            require(b"IDAT" not in seen, "Unexpected chunk after image data.")
        if kind in ANCILLARY:
            require(length == ANCILLARY[kind], "Invalid PNG metadata.")
            if kind in (b"gAMA", b"cHRM", b"sRGB"):
                require(b"PLTE" not in seen, "Colour metadata must precede the palette.")
            if kind == b"sRGB":
                require(body[0] <= 3, "Invalid PNG rendering intent.")
            elif kind == b"gAMA":
                require(any(body), "Invalid PNG gamma.")
            elif kind == b"pHYs":
                require(body[-1] <= 1, "Invalid PNG units.")
        else:
            require(
                kind in (b"IHDR", b"PLTE", b"tRNS", b"IDAT"), "Export a static PNG without embedded metadata."
            )
            yield kind, body
        seen.add(kind)
        previous = kind
    raise Block("PNG has no end marker.")


def unfilter(raw, stride, step):
    last = bytearray(stride)
    for start in range(0, len(raw), stride + 1):
        mode = raw[start]
        require(mode <= 4, "Unknown PNG filter.")
        line = bytearray(raw[start + 1 : start + 1 + stride])
        if mode:
            for i, value in enumerate(line):
                a = line[i - step] if i >= step else 0
                b = last[i]
                c = last[i - step] if i >= step else 0
                if mode == 4:
                    p = a + b - c
                    delta = min((a, b, c), key=lambda x: abs(p - x))
                else:
                    delta = (0, a, b, (a + b) // 2)[mode]
                line[i] = (value + delta) & 255
        yield line
        last = line


def rgb_rows(data):
    palette = None
    compressed = bytearray()
    for kind, body in chunks(data):
        if kind == b"IHDR":
            require(len(body) == 13 and body[-3:] == bytes(3), "Use standard non-interlaced PNG.")
            w, h, depth, colour = struct.unpack(">IIBB", body[:10])
            require((w, h) == (160, 144), "PNG dimensions must be 160×144.")
            require(
                colour in CHANNELS and (depth == 8 or colour in (0, 3) and depth in (1, 2, 4)),
                "Unsupported PNG colour or bit depth.",
            )
        elif kind == b"PLTE":
            require(colour in (2, 3, 6) and 0 < len(body) <= 3 << depth and not len(body) % 3, "Bad palette.")
            palette = [body[i : i + 3] for i in range(0, len(body), 3)]
        elif kind == b"tRNS":
            require(
                colour == 3 and palette and 0 < len(body) <= len(palette) and all(x == 255 for x in body),
                "Export an opaque PNG.",
            )
        else:
            compressed.extend(body)
    channels = CHANNELS[colour]
    stride = 160 * channels * depth // 8
    expected = 144 * (1 + stride)
    z = zlib.decompressobj()
    try:
        raw = z.decompress(compressed, expected + 1)
    except zlib.error as error:
        raise Block("Invalid compressed PNG.") from error
    require(z.eof and not z.unused_data and len(raw) == expected, "Bad PNG data length.")
    if colour == 0:
        mask = (1 << depth) - 1
        palette = [bytes([i * 255 // mask]) * 3 for i in range(mask + 1)]
    for line in unfilter(raw, stride, channels):
        if colour in (0, 3):
            if depth < 8:
                mask = (1 << depth) - 1
                line = [(line[x * depth // 8] >> (8 - depth - x * depth % 8)) & mask for x in range(160)]
            require(palette and max(line) < len(palette), "Missing palette colour.")
            yield b"".join(map(palette.__getitem__, line))
        elif colour == 2:
            yield line
        else:
            require(line[channels - 1 :: channels].count(255) == 160, "Export an opaque PNG.")
            if colour == 6:
                # unfilter needs this complete row to reconstruct the next one.
                rgb = line.copy()
                del rgb[3::4]
                yield rgb
            else:
                yield b"".join(bytes([value]) * 3 for value in line[::2])


def image(data, cover):
    rgb = b"".join(rgb_rows(data))
    count = len(set(struct.iter_unpack("3s", rgb)))
    require(not cover or 3 <= count <= 32, "Cover needs 3–32 colours.")
    return hashlib.sha256(rgb).hexdigest(), count
