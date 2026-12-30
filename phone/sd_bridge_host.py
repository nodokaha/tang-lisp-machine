#!/usr/bin/env python3
"""Host side of the SD bridge (secd/sd_bridge.v), phone Termux.

Run under termux-usb -e with the FTDI fd as argv[1], like the
monitor scripts: the libusb wrap head is shared by copying
secd_monitor.py's first 100 lines in front of this file's tail
(see monitor_tail7.py pattern), OR import Bridge with a dev
object exposing read(0x83)/write(0x04).

Protocol: 'P'->'p', 'I'->'K'/'E',
'R'+lba32be -> 512B+'K'/'E', 'W'+lba32be+512B -> 'K'/'E'.
UART is 115200; a sector read is ~45 ms of wire time.
"""
import struct
import time


class Bridge:
    def __init__(self, dev):
        self.dev = dev
        self.buf = bytearray()

    def _fill(self, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                d = bytes(self.dev.read(0x83, 512, timeout=250))
            except Exception:
                d = b""
            if len(d) > 2:
                self.buf.extend(d[2:])
                return True
        return False

    def _read(self, n, timeout=30.0):
        deadline = time.time() + timeout
        while len(self.buf) < n:
            if time.time() > deadline:
                raise TimeoutError("bridge read %d/%d" % (len(self.buf), n))
            self._fill(2.0)
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def _write(self, data):
        # FTDI EP write in small chunks; bridge UART has a
        # 1-byte holding register, so pace like the monitor.
        for b in data:
            self.dev.write(0x04, bytes([b]))
            time.sleep(0.002)

    def ping(self):
        time.sleep(2)
        for _ in range(5):
            self._write(b"P")
            try:
                if self._read(1, 3.0) == b"p":
                    return True
            except TimeoutError:
                pass
        return False

    def init(self):
        self._write(b"I")
        return self._read(1, 60.0) == b"K"

    def read_sector(self, lba):
        self._write(b"R" + struct.pack(">I", lba))
        data = self._read(512, 60.0)
        if self._read(1) != b"K":
            raise IOError("read_sector %d failed" % lba)
        return data

    def write_sector(self, lba, data):
        assert len(data) == 512
        self._write(b"W" + struct.pack(">I", lba) + data)
        if self._read(1, 60.0) != b"K":
            raise IOError("write_sector %d failed" % lba)
