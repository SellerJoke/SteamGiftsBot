import time


def wall_clock_sleep(seconds: float) -> None:
    start = time.time()
    while True:
        elapsed = time.time() - start
        if elapsed >= seconds:
            break
        remaining = seconds - elapsed
        time.sleep(min(2 * 60, remaining))