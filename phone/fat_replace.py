#!/usr/bin/env python3
"""Replace a root-directory file on the FAT32 card through the
SD bridge, host-side: parse MBR/BPB, walk the root chain,
allocate a fresh cluster chain for the new content, write it,
update the directory entry, free the old chain, and refresh
the FSInfo free count.  Works against any object with
read_sector(lba)/write_sector(lba, data) (Bridge or a test
double over a card image).
"""
import struct

EOC = 0x0FFFFFFF


class Fat:
    def __init__(self, io):
        self.io = io
        mbr = io.read_sector(0)
        self.part = struct.unpack_from("<I", mbr, 446 + 8)[0]
        bpb = io.read_sector(self.part)
        self.spc = bpb[13]
        res = struct.unpack_from("<H", bpb, 14)[0]
        self.nfats = bpb[16]
        self.fatsz = struct.unpack_from("<I", bpb, 36)[0]
        self.root = struct.unpack_from("<I", bpb, 44)[0]
        self.info = struct.unpack_from("<H", bpb, 48)[0]
        tot = struct.unpack_from("<I", bpb, 32)[0]
        self.fatb = self.part + res
        self.datab = self.fatb + self.nfats * self.fatsz
        self.nclust = (tot - (self.datab - self.part)) // self.spc
        self._fat_cache = {}

    def clba(self, c):
        return self.datab + (c - 2) * self.spc

    def fat_get(self, c):
        sec = self.fatb + (c * 4) // 512
        if sec not in self._fat_cache:
            self._fat_cache[sec] = bytearray(self.io.read_sector(sec))
        return struct.unpack_from("<I", self._fat_cache[sec],
                                  (c * 4) % 512)[0] & 0x0FFFFFFF

    def fat_set(self, c, v):
        sec = self.fatb + (c * 4) // 512
        if sec not in self._fat_cache:
            self._fat_cache[sec] = bytearray(self.io.read_sector(sec))
        old = struct.unpack_from("<I", self._fat_cache[sec],
                                 (c * 4) % 512)[0]
        struct.pack_into("<I", self._fat_cache[sec], (c * 4) % 512,
                         (old & 0xF0000000) | v)

    def fat_flush(self):
        for sec, data in self._fat_cache.items():
            for i in range(self.nfats):
                self.io.write_sector(sec + i * self.fatsz, bytes(data))
        self._fat_cache.clear()

    def chain(self, c):
        out = []
        while 2 <= c < 0x0FFFFFF8:
            out.append(c)
            c = self.fat_get(c)
        return out

    def find(self, name11):
        """-> (dir_lba, offset, first_cluster, size) or None"""
        for c in self.chain(self.root):
            for s in range(self.spc):
                lba = self.clba(c) + s
                sec = self.io.read_sector(lba)
                for o in range(0, 512, 32):
                    if sec[o] == 0x00:
                        return None
                    if sec[o] == 0xE5 or sec[o + 11] == 0x0F:
                        continue
                    if sec[o:o + 11] == name11:
                        clu = (struct.unpack_from("<H", sec, o + 20)[0] << 16
                               | struct.unpack_from("<H", sec, o + 26)[0])
                        size = struct.unpack_from("<I", sec, o + 28)[0]
                        return lba, o, clu, size
        return None

    def free_clusters(self, need):
        out = []
        c = 2
        while len(out) < need and c < self.nclust + 2:
            if self.fat_get(c) == 0:
                out.append(c)
            c += 1
        if len(out) < need:
            raise IOError("not enough free clusters")
        return out

    def count_free(self):
        return sum(1 for c in range(2, self.nclust + 2)
                   if self.fat_get(c) == 0)

    def replace(self, name11, data):
        hit = self.find(name11)
        if hit is None:
            raise IOError("file not found: %r" % name11)
        dir_lba, off, old_clu, _ = hit
        need = max(1, (len(data) + self.spc * 512 - 1)
                   // (self.spc * 512))
        new = self.free_clusters(need)
        for i, c in enumerate(new):
            self.fat_set(c, new[i + 1] if i + 1 < need else EOC)
        self.fat_flush()
        padded = data + b"\x00" * (need * self.spc * 512 - len(data))
        for i, c in enumerate(new):
            for s in range(self.spc):
                chunk = padded[(i * self.spc + s) * 512:
                               (i * self.spc + s + 1) * 512]
                self.io.write_sector(self.clba(c) + s, chunk)
        sec = bytearray(self.io.read_sector(dir_lba))
        struct.pack_into("<H", sec, off + 20, (new[0] >> 16) & 0xFFFF)
        struct.pack_into("<H", sec, off + 26, new[0] & 0xFFFF)
        struct.pack_into("<I", sec, off + 28, len(data))
        self.io.write_sector(dir_lba, bytes(sec))
        if old_clu >= 2:
            for c in self.chain(old_clu):
                self.fat_set(c, 0)
            self.fat_flush()
        self.update_fsinfo()
        return new[0]

    def update_fsinfo(self):
        if not (0 < self.info):
            return
        free = self.count_free()
        sec = bytearray(self.io.read_sector(self.part + self.info))
        struct.pack_into("<I", sec, 0, 0x41615252)
        struct.pack_into("<I", sec, 484, 0x61417272)
        struct.pack_into("<I", sec, 488, free)
        struct.pack_into("<I", sec, 508, 0xAA550000)
        self.io.write_sector(self.part + self.info, bytes(sec))
        return free
