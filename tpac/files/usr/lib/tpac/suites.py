"""DTLS 1.0 RSA/AES-CBC-SHA suites, in server preference order."""

AES_KEY_BYTES = {0x0035: 32, 0x002F: 16}


def select_suite(hello: bytes) -> int:
    """Read the length-prefixed vectors in a DTLS ClientHello body."""
    if len(hello) < 36 or hello[34] > 32:
        raise ValueError("invalid ClientHello session ID")
    pos = 35 + hello[34]
    if pos >= len(hello):
        raise ValueError("missing ClientHello cookie length")
    pos += 1 + hello[pos]
    size = int.from_bytes(hello[pos:pos + 2], "big")
    pos += 2
    if not size or size % 2 or pos + size >= len(hello):
        raise ValueError("invalid ClientHello suite list")
    offered = {int.from_bytes(hello[i:i + 2], "big") for i in range(pos, pos + size, 2)}
    for suite in AES_KEY_BYTES:
        if suite in offered:
            return suite
    raise ValueError("no mutually supported DTLS cipher suite")
