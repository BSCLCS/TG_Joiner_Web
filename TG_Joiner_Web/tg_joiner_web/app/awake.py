"""Keep the computer from going to sleep while the tool still has work to do.

While a background task runs or the mail planner is on, the computer may turn the screen off,
but it does not go into sleep (standby), so fetching, member searches and mail keep running.
As soon as nothing is running anymore, normal sleep settings apply again.
Closing the laptop lid or choosing Sleep yourself still puts the computer to sleep.
Windows: SetThreadExecutionState. macOS: caffeinate. Other systems: nothing changes.
Turn off with TGJ_KEEP_AWAKE=0."""
import os
import subprocess
import sys
import threading

CHECK_SECONDS = 20


class KeepAwake:
    def __init__(self, busy):
        self.busy = busy
        self.on = False
        self._proc = None
        if os.environ.get("TGJ_KEEP_AWAKE", "1") == "0" or not (os.name == "nt" or sys.platform == "darwin"):
            return
        threading.Thread(target=self._loop, daemon=True, name="keep-awake").start()

    def _loop(self):
        stop = threading.Event()
        while True:
            try:
                want = bool(self.busy())
            except Exception:
                want = False
            if want != self.on:
                self._set(want)
            stop.wait(CHECK_SECONDS)

    def _set(self, want):
        try:
            if os.name == "nt":
                import ctypes
                ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
                # Called from this one thread every time: Windows ties the request to the calling thread.
                ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if want else 0))
            elif want:
                self._proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())],
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif self._proc:
                self._proc.terminate()
                self._proc = None
            self.on = want
        except Exception:
            self.on = False
