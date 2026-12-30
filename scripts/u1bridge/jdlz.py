"""Read a bounded JDLZ stream from a PC Underground texture pack."""
import struct


def decompress(blob):
    if not blob.startswith(b"JDLZ\x02\x10") or len(blob) < 16:
        raise ValueError("Expected a JDLZ texture.")
    size, packed = struct.unpack_from("<II", blob, 8)
    if not 0 < size <= 32 << 20 or not 16 <= packed <= len(blob):
        raise ValueError("Invalid texture size.")
    data, _ = tokens(blob, 16, size, packed)
    return data


def tokens(blob, p, size, packed):
    """Decode a bounded JDLZ token stream, returning the first unused byte."""
    if not 0 <= p < packed <= len(blob) or not 0 < size <= 32 << 20:
        raise ValueError("Invalid JDLZ payload bounds.")
    output = bytearray()
    flags = matches = 1
    try:
        while len(output) < size:
            if flags == 1:
                flags = 256 | blob[p]
                p += 1
            if matches == 1:
                matches = 256 | blob[p]
                p += 1
            if flags & 1:
                a, b = blob[p], blob[p+1]
                p += 2
                if matches & 1:
                    distance = (a & 15) + 1
                    count = ((a & 240) << 4 | b) + 3
                else:
                    distance = ((a & 224) << 3 | b) + 17
                    count = (a & 31) + 3
                matches >>= 1
                if distance > len(output) or len(output) + count > size:
                    raise ValueError("Invalid JDLZ back-reference.")
                block = output[-distance:]
                output.extend((block * ((count+distance-1)//distance))[:count])
            else:
                output.append(blob[p])
                p += 1
            flags >>= 1
    except IndexError as exc:
        raise ValueError("Truncated JDLZ stream.") from exc
    if p > packed:
        raise ValueError("Truncated JDLZ payload.")
    return bytes(output), p
