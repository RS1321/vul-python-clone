"""Keep a detached local Gemma queue observable until it exits."""

import ctypes
from datetime import datetime, timezone
import os
from threading import Event, Thread

from run_local_gemma_matrix import OUTPUT, main, runner


def utc():
    return datetime.now(timezone.utc).isoformat()


def prevent_idle_sleep(stop):
    class PowerStatus(ctypes.Structure):
        _fields_ = [
            ("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte),
            ("percent", ctypes.c_ubyte), ("status", ctypes.c_ubyte),
            ("life", ctypes.c_uint32), ("full", ctypes.c_uint32),
        ]

    kernel = ctypes.windll.kernel32
    power = PowerStatus()
    active = False
    try:
        while not stop.is_set():
            plugged = kernel.GetSystemPowerStatus(ctypes.byref(power)) and power.ac == 1
            if plugged and not active:
                active = bool(kernel.SetThreadExecutionState(0x80000001))
                if active:
                    print("Temporary system-awake request active while on AC power.", flush=True)
            elif not plugged and active:
                kernel.SetThreadExecutionState(0x80000000)
                active = False
            stop.wait(30)
    finally:
        if active:
            kernel.SetThreadExecutionState(0x80000000)


if __name__ == "__main__":
    record = {"pid": os.getpid(), "status": "running", "started_utc": utc()}
    status_file = OUTPUT / "queue-execution.json"
    runner.dump(status_file, record)
    stop = Event()
    helper = Thread(target=prevent_idle_sleep, args=(stop,), daemon=True)
    helper.start()
    try:
        main()
        record.update(status="complete", exit_code=0)
    except SystemExit as error:
        record.update(status="complete" if error.code in (0, None) else "stopped", exit_code=error.code)
        raise
    except BaseException as error:
        record.update(status="failed", error_type=type(error).__name__)
        raise
    finally:
        stop.set()
        helper.join(timeout=2)
        record["finished_utc"] = utc()
        runner.dump(status_file, record)
