"""Reproducible fleet preview and journal costs. No network or device writes."""
import gc
import json
import statistics
import time
import tracemalloc
from unittest import mock

from test_operations import Fleet


def measure(count):
    fixture = Fleet()
    fixture.setUp()
    try:
        group = fixture.group(led=False)
        group["value"]["members"] = keys = fixture.simulated_aps(count)
        c, ops = fixture.c, fixture.ops
        with mock.patch.object(c, "_save_state") as save:
            timings = []
            for _ in range(11):
                start = time.perf_counter()
                plan = fixture.preview(group)
                timings.append((time.perf_counter()-start)*1000)
                assert plan["counts"] == {"ready": count}
            assert not save.call_count and not any(s._push_queue for s in c._sessions.values())
            ops.previews.clear()
            gc.collect()
            tracemalloc.start()
            plan = fixture.preview(group)
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
            job = fixture.start(plan)
            for i in range(count):
                active = ops.queue.active()
                assert active and active["state"] == "sent"
                key = active["current"]
                assert key in keys
                c._set_led(key, "off")
                ops.tick()
                if i == 0 and count > 1:
                    fixture.call("continue", job=job["id"], identity=keys[0], index=1, checked=True)
            assert ops.state["jobs"][0]["state"] == "completed"
            return dict(devices=count, preview_median_ms=round(statistics.median(timings), 2),
                        preview_peak_kib=round(peak/1024, 1), preview_saves=0, job_save_calls=save.call_count,
                        job_history_bytes=len(json.dumps(ops.state["jobs"], separators=(",", ":")).encode()))
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    for number in (1, 3, 32):
        print(json.dumps(measure(number)))
