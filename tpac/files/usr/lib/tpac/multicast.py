"""Read IPv4 multicast forwarding entries without depending on ip-full."""
import socket
import struct


def _records(data, header):
    pos = 0
    while pos < len(data):
        size, kind, *tail = struct.unpack_from(header, data, pos)
        start = pos + struct.calcsize(header)
        if size < start-pos or pos+size > len(data):
            raise ValueError("Malformed bridge response")
        yield kind & 0x3fff, tail, data[start:pos+size]
        pos += (size+3) & ~3


def entries(data, name=socket.if_indextoname):
    bridge = name(struct.unpack_from("=I", data, 4)[0])
    for typ, _, groups in _records(data[8:], "=HH"):
        if typ != 1:  # MDBA_MDB
            continue
        for kind, _, group in _records(groups, "=HH"):
            if kind != 1:
                continue
            for tag, _, info in _records(group, "=HH"):
                if tag != 1 or len(info) < 28 or info[24:26] != b"\x08\x00":
                    continue
                index, state, _, vid = struct.unpack_from("=IBBH", info)
                if 224 <= info[8] <= 239:
                    yield bridge, dict(port=name(index), vlan=vid or None, group=socket.inet_ntoa(info[8:12]),
                                       permanent=bool(state & 1))


def snapshot():
    """Distinguish a completed empty dump from unsupported or partial replies."""
    result = {}
    try:
        with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE) as sock:
            sock.settimeout(.15)
            # RTM_GETMDB, REQUEST | DUMP, AF_BRIDGE
            sock.sendto(struct.pack("=IHHIIB3xI", 24, 86, 0x301, 1, 0, 7, 0), (0, 0))
            for _ in range(16):
                data, peer = sock.recvfrom(65536)
                if peer[0] != 0:
                    return None
                for typ, (flags, seq, _pid), payload in _records(data, "=IHHII"):
                    if seq != 1 or flags & 0x10 or typ == 2:
                        return None
                    if typ == 3:
                        return None if any(payload[:4]) else result
                    # Some bridge implementations echo RTM_GETMDB (86)
                    # instead of RTM_NEWMDB (84) in multipart dumps.
                    if typ in (84, 86):
                        for bridge, row in entries(payload):
                            bucket = result.setdefault(bridge, [])
                            if len(bucket) < 65:
                                bucket.append(row)
    except (AttributeError, OSError, ValueError, struct.error):
        return None
    return None
