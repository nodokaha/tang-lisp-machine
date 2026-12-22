"""SPI-mode SD card model for the simulator (C3c-2).

Byte-level model behind secd_sim's sd_hook: exchange(byte, cs)
is called for every SDBYTE. Implements the SPI command set the
Lisp driver uses: CMD0, CMD8, CMD55/ACMD41, CMD58, CMD16,
CMD17 (read block), CMD24 (write block). The backing store is
a bytearray (a FAT32 image), so tests can inspect what the
driver wrote. State machine mirrors a real card closely
enough for the driver's flow: R1 responses, R7/R3 tails, the
0xFE data token, data-response 0xE5, and busy bytes after a
write.
"""


class SDCard:
    def __init__(self, image):
        self.img = bytearray(image)
        self.cs = False
        self.state = 'idle'   # idle | cmd | resp | rdtok | rddata |
        #                       wrwait | wrdata | wrresp | busy
        self.cmd = bytearray()
        self.outq = []
        self.block = 0
        self.wrbuf = bytearray()
        self.busy_n = 0
        self.ready = False    # ACMD41 completed

    # -- hook entry ------------------------------------------------
    def exchange(self, b, cs):
        if not cs:
            # CS released: any partial transaction is dropped;
            # clocking 0xFF with CS high is the init ritual.
            self.state = 'idle'
            self.cmd = bytearray()
            self.outq = []
            self.cs = False
            return 0xFF
        if not self.cs:
            self.cs = True
            self.state = 'cmd'
            self.cmd = bytearray()
        if self.outq:
            return self.outq.pop(0)
        return self._feed(b)

    # -- internals ---------------------------------------------------
    def _feed(self, b):
        st = self.state
        if st == 'cmd':
            # a real card synchronizes on the command start
            # bits (01xxxxxx); padding bytes are discarded
            if not self.cmd and (b & 0xC0) != 0x40:
                return 0xFF
            self.cmd.append(b)
            if len(self.cmd) == 6:
                self._command()
            return 0xFF
        if st == 'rdtok':
            self.state = 'rddata'
            base = self.block * 512
            self.outq = list(self.img[base:base + 512]) + [0xFF, 0xFF]
            return 0xFE
        if st == 'wrwait':
            if b == 0xFE:
                self.state = 'wrdata'
                self.wrbuf = bytearray()
            return 0xFF
        if st == 'wrdata':
            self.wrbuf.append(b)
            if len(self.wrbuf) == 514:   # 512 data + 2 CRC
                base = self.block * 512
                self.img[base:base + 512] = self.wrbuf[:512]
                self.state = 'wrresp1'
            return 0xFF
        if st == 'wrresp1':
            # the data-response token (xxx00101: accepted)
            # arrives on the exchange after the CRC bytes
            self.state = 'wrresp'
            self.busy_n = 3
            return 0xE5
        if st == 'wrresp':
            # first byte after CRC was the response; then busy 0x00
            if self.busy_n > 0:
                self.busy_n -= 1
                return 0x00
            self.state = 'cmd'
            self.cmd = bytearray()
            return 0xFF
        # 'idle' with CS on, or anything else: card stays silent
        return 0xFF

    def _command(self):
        c = self.cmd
        cmd = c[0] & 0x3F
        arg = (c[1] << 24) | (c[2] << 16) | (c[3] << 8) | c[4]
        self.cmd = bytearray()
        if cmd == 0:
            self.outq = [0x01]
            self.state = 'cmd'
        elif cmd == 8:
            self.outq = [0x01, c[1], c[2], c[3], c[4]]
            self.state = 'cmd'
        elif cmd == 55:
            self.outq = [0x01 if not self.ready else 0x00]
            self.state = 'cmd'
        elif cmd == 41:
            self.ready = True
            self.outq = [0x00]
            self.state = 'cmd'
        elif cmd == 58:
            # OCR: ready, CCS=1 (block addressing), 3.3V bits
            self.outq = [0x00, 0xC0, 0xFF, 0x80, 0x00]
            self.state = 'cmd'
        elif cmd == 16:
            self.outq = [0x00]
            self.state = 'cmd'
        elif cmd == 17:
            self.block = arg   # SDHC: arg is a block index
            self.outq = [0x00]
            self.state = 'rdtok'
        elif cmd == 24:
            self.block = arg
            self.outq = [0x00]
            self.state = 'wrwait'
        else:
            self.outq = [0x05]   # idle + illegal command
            self.state = 'cmd'
