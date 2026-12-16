import time


def wait_for(condition, timeout=5.0, interval=0.02):
    """Poll until condition() is truthy; fail the test with a clear message otherwise."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = condition()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError(f"condition not met within {timeout:.1f}s")


def get_from(q, timeout=5.0, match=lambda _m: True):
    """Take messages from a queue until one satisfies match."""
    import queue
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            msg = q.get(timeout=0.05)
        except queue.Empty:
            continue
        if match(msg):
            return msg
    raise AssertionError(f"expected message not received within {timeout:.1f}s")
