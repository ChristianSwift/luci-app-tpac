"""Display a product thumbnail from the public TP-LINK specification sheet."""
import base64
import http.client
import re
import struct
import threading
import time
import zlib

# Model to product ID from https://www.tp-link.com.cn/list_2505.html
PRODUCTS = {
    "AP300XGI-CM": 4205,
    "TL-7AP3600HC-POE/DC": 4109,
    "TL-7AP3602HI-POE": 4042,
    "TL-7AP3602HI-POE 薄款（方）易展版": 3469,
    "TL-7AP3622HI-POE": 4146,
    "TL-7AP5100HC-POE/DC易展版": 3305,
    "TL-7AP5100HI-POE易展版": 3304,
    "TL-7AP5100HI-POE深空银易展版": 3439,
    "TL-7AP5100HI-POE碳素黑易展版": 3440,
    "TL-7AP5100HI-POE米兰金易展版": 3441,
    "TL-7AP5100HI-POE香槟金易展版": 3438,
    "TL-7AP5100HPS易展版": 3335,
    "TL-7AP5102HI-POE 薄款（方）易展版": 3468,
    "TL-7AP6420HC-POE/DC": 4565,
    "TL-7AP6420HI-POE": 4567,
    "TL-7AP7200TCS-POE/DC易展版": 3828,
    "TL-7HDAP13000TCS-POE/DC易展版": 2800,
    "TL-7HDAP13002TPS易展版": 3113,
    "TL-7HDAP8R-POE/DC": 3949,
    "TL-7HDAP9400HC-POE/DC": 4416,
    "TL-AP1202GI-POE 薄款（方）易展版": 1337,
    "TL-AP1202I-POE 薄款（方）": 1336,
    "TL-AP1206C-POE/DC易展版": 1426,
    "TL-AP1206GC-POE/DC易展版": 2979,
    "TL-AP1308GI-POE": 824,
    "TL-AP1901GP易展版": 1587,
    "TL-AP1902GP全向 易展版": 1687,
    "TL-AP1906GC-POE/DC易展版": 2978,
    "TL-AP302I-POE 薄款（方）": 905,
    "TL-AP302P": 944,
    "TL-AP306C-POE/DC": 3655,
    "TL-AP450I-POE 薄款（方）": 1335,
    "TL-HDAP3807GC-POE/DC": 1660,
    "TL-N7AP13000-TC3-PD 智能天线版": 3947,
    "TL-N7AP13000-TP3-MO工业级": 4387,
    "TL-N7AP13000-TP3-MS": 3971,
    "TL-N7AP13000-TP3-MS工业级": 4386,
    "TL-N7AP3605-HI2-P": 4210,
    "TL-N7AP3608-HI2-PD": 4209,
    "TL-N7AP7200DT-MO工业级": 4133,
    "TL-N7AP7200DT工业级": 3948,
    "TL-NAP1200-GC2-PD": 2610,
    "TL-NAP1200-GI2-P": 1914,
    "TL-NAP1202-I2-P": 3576,
    "TL-NAP1900-GC2-PD": 1892,
    "TL-NAP1900-GI2-P": 1909,
    "TL-NAP1900-GP2": 1920,
    "TL-NAP3800-GC4-PD": 1894,
    "TL-NAP3800-GP4": 1907,
    "TL-NAP450-I1-P": 1910,
    "TL-NXAP1500-GC2-PD": 2982,
    "TL-NXAP1500-GI2-P": 3114,
    "TL-NXAP1502-GC2-PD": 3307,
    "TL-NXAP1502-GI2-P": 3574,
    "TL-NXAP1508-GI2-P": 3180,
    "TL-NXAP1800-GC2-PD": 1913,
    "TL-NXAP1800-GI2-P": 1911,
    "TL-NXAP1800-GP2": 1908,
    "TL-NXAP3000-GC2-PD": 2906,
    "TL-NXAP3000-GP2": 2536,
    "TL-NXAP3000-HC2-PD": 3827,
    "TL-NXAP3001-GP2": 4184,
    "TL-NXAP3001-GP2-NT": 3989,
    "TL-NXAP3002-GP2-MO": 3703,
    "TL-NXAP3002-GP2-MS": 3644,
    "TL-NXAP3005-GI2-P": 3995,
    "TL-NXAP3008-GI2-P": 2535,
    "TL-NXAP3008-GI2-PD": 2706,
    "TL-NXAP3008-HI2-PD": 4244,
    "TL-NXAP3018-GI2-PD": 3666,
    "TL-NXAP3020-GC2-PD": 2505,
    "TL-NXAP3020-GI2-P": 2424,
    "TL-NXAP3600-GC4-PD": 2547,
    "TL-NXAP5400-GC3-PD": 2410,
    "TL-NXAP6000-GC4-PD": 3705,
    "TL-NXAP6000-GP4-MO": 4006,
    "TL-NXAP6000-GP4-MS": 3959,
    "TL-SCAP150XG-P/D-DB": 3344,
    "TL-SCAP190G-P/D-DB": 2737,
    "TL-SCAP300XG-P/D-DB": 2689,
    "TL-SCAP380G-P/D-FB": 2680,
    "TL-SIAP120G-P-DB": 2679,
    "TL-SIAP300XG-P-DB": 2682,
    "TL-SPAP190G-P/D-DB": 2681,
    "TL-XAP1502GI-POE": 4616,
    "TL-XAP1502GI-POE 薄款（方）易展版": 2877,
    "TL-XAP1506GC-POE/DC易展版": 2936,
    "TL-XAP1800GI-POE易展版": 1658,
    "TL-XAP3000GC-POE/DC易展版": 2140,
    "TL-XAP3000GI-POE": 2426,
    "TL-XAP3000GI-POE 深空银易展版": 2081,
    "TL-XAP3000GI-POE易展版": 1870,
    "TL-XAP3001GP易展版": 1904,
    "TL-XAP3002GI-POE": 4040,
    "TL-XAP3006GC-POE/DC易展版": 2320,
    "TL-XAP3007GC-POE/DC易展版": 1875,
    "TL-XAP3008GI-POE": 2692,
    "TL-XAP3020FC易展版": 2529,
    "TL-XAP3020GC-POE/DC易展版": 2322,
    "TL-XAP3030HI易展版": 2339,
    "TL-XAP6000GC-POE/DC易展版": 2144,
    "TL-XAP6002GP全向易展版": 1411,
    "TL-XHDAP6000HC-POE/DC": 4178,
    "YLAP320": 2318,
    "YLAP320G易展版": 3258,
    "YLAP520易展版": 3260,
    "YLAP560H": 4300
}

# Accept only the known 800 x 900 product frame with its matching opacity mask.
# Do not render arbitrary documents, follow links, or execute PDF contents.
_FRAME = re.compile(
    rb"<</BitsPerComponent 8/ColorSpace/Device(RGB|Gray)/Filter/FlateDecode/Height 900"
    rb"/Length (\d{1,7})(?:/SMask (\d{1,8}) 0 R)?/Subtype/Image/Type/XObject/Width 800>>\s*stream\r?\n"
)
_lock = threading.Lock()
_cache = {}


def _pixels(pdf, frame, channels):
    length = int(frame[2])
    expected = 800 * 900 * channels
    decoder = zlib.decompressobj()
    data = decoder.decompress(pdf[frame.end():frame.end() + length], expected + 1)
    if len(data) != expected or not decoder.eof:
        raise ValueError("Invalid image stream")
    return data


def _chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def thumbnail(pdf):
    frame = _FRAME.search(pdf)
    if not frame or frame[1] != b"RGB" or not frame[3]:
        return ""
    obj = re.search(rb"\b" + frame[3] + rb" 0 obj\s*", pdf)
    mask = obj and _FRAME.match(pdf, obj.end())
    if not mask or mask[1] != b"Gray":
        return ""
    rgb, alpha = _pixels(pdf, frame, 3), _pixels(pdf, mask, 1)
    # Sample directly into a bounded RGBA PNG, without a PDF renderer on OpenWrt.
    visible = [i for y in range(2, 900, 5) for i in range(y * 800 + 2, (y + 1) * 800, 5) if alpha[i]]
    if not visible:
        return ""
    left, right = min(i % 800 for i in visible), max(i % 800 for i in visible)
    top, bottom = visible[0] // 800, visible[-1] // 800
    width, height = (right - left) // 5 + 1, (bottom - top) // 5 + 1
    rows = bytearray()
    for y in range(top, bottom + 1, 5):
        rows.append(0)
        for i in range(y * 800 + left, y * 800 + right + 1, 5):
            rows.extend(rgb[i * 3:i * 3 + 3])
            rows.append(alpha[i])
    png = (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
           + _chunk(b"IDAT", zlib.compress(rows)) + _chunk(b"IEND", b""))
    return base64.b64encode(png).decode("ascii")


def _fetch(product_id):
    conn = http.client.HTTPSConnection("service.tp-link.com.cn", timeout=4)
    try:
        conn.request("GET", f"/download/pdf/{product_id}.pdf")
        res = conn.getresponse()
        if res.status == 200:
            return thumbnail(res.read(4 * 1024 * 1024))
        return ""
    finally:
        conn.close()


def photo(model):
    if not isinstance(model, str):
        return ""
    model = re.sub(r"\s+V\d+(?:\.\d+)*$", "", model.strip().upper())
    product_id = PRODUCTS.get(model)
    if not product_id:
        matches = {v for k, v in PRODUCTS.items() if re.split(r"[\s\u4e00-\u9fff]", k)[0] == model}
        if len(matches) != 1:
            return ""
        product_id = matches.pop()
    # Only one sheet in RAM at once. Do not hold the controller lock during I/O.
    with _lock:
        expires, png = _cache.get(product_id, (0, ""))
        if expires > time.monotonic():
            return png
        try:
            png = _fetch(product_id)
        except (OSError, ValueError, http.client.HTTPException, zlib.error):
            png = ""
        if len(_cache) >= 24:
            _cache.pop(next(iter(_cache)))
        _cache[product_id] = time.monotonic() + (86400 if png else 300), png
        return png
