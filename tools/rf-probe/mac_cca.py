"""Optional macOS IOReport read-only adapter. Unavailable metrics remain missing.

Only 'Channel / CCA Last Reported' is read. This driver counter has no
per-channel timestamp, so an unchanged value is never re-dated as a new sample.
"""
import ctypes as c


def read():
    io = c.CDLL("/usr/lib/libIOReport.dylib")
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr = c.c_void_p

    def api(lib, name, result, *args):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
        return fn

    create = api(cf, "CFStringCreateWithCString", ptr, ptr, c.c_char_p, c.c_int)
    copy = api(io, "IOReportCopyChannelsInGroup", ptr, ptr, ptr, c.c_uint64, c.c_uint64, c.c_uint64)
    subscribe = api(io, "IOReportCreateSubscription", ptr, ptr, ptr, c.POINTER(ptr), c.c_uint64, ptr)
    sample = api(io, "IOReportCreateSamples", ptr, ptr, ptr, ptr)
    name = api(io, "IOReportChannelGetChannelName", ptr, ptr)
    value = api(io, "IOReportSimpleGetIntegerValue", c.c_int64, ptr, c.c_int)
    text = api(cf, "CFStringGetCString", c.c_bool, ptr, c.c_char_p, c.c_long, c.c_uint32)
    get = api(cf, "CFDictionaryGetValue", ptr, ptr, ptr)
    count = api(cf, "CFArrayGetCount", c.c_long, ptr)
    at = api(cf, "CFArrayGetValueAtIndex", ptr, ptr, c.c_long)
    release = api(cf, "CFRelease", None, ptr)
    owned = []

    def own(item):
        if not item:
            raise RuntimeError("Channel CCA unavailable")
        owned.append(item)
        return item

    def string(raw):
        return own(create(None, raw, 0x08000100))

    try:
        channels = own(copy(string(b"Channel"), string(b"CCA Last Reported"), 0, 0, 0))
        actual = ptr()
        subscription = own(subscribe(None, channels, c.byref(actual), 0, None))
        data = own(sample(subscription, own(actual.value), None))
        records = get(data, string(b"IOReportChannels"))
        result = {}
        for i in range(count(records) if records else 0):
            entry = at(records, i)
            buf = c.create_string_buffer(96)
            label = name(entry)
            if not label or not text(label, buf, len(buf), 0x08000100):
                continue
            fields = buf.value.split()
            if len(fields) != 3 or fields[:2] != [b"Channel", b"CCA"] or not fields[2].isdigit():
                continue
            reading = value(entry, 0)
            if 0 <= reading <= 100:
                result[int(fields[2])] = reading
        return result
    finally:
        for item in reversed(owned):
            release(item)
