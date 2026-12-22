import time as _t
# ---- seed retry with echo flow control (monitor >= echo build) ----
# Sends (save seed), then the program one char at a time,
# waiting for the monitor's echo of each char before sending
# the next, so the 1-byte UART holding register never overruns.
out = bytearray()
def read_some():
    try:
        d = bytes(dev.read(0x83, 512, timeout=250))
    except Exception:
        d = b""
    if len(d) > 2:
        out.extend(d[2:])
        return True
    return False
def wait_prompt(timeout, start_len):
    deadline = _t.time() + timeout
    while _t.time() < deadline:
        read_some()
        if b"mon> " in bytes(out[start_len:]):
            return True
    return False
def send_text(s, pace=0.15):
    for ch in s:
        dev.write(0x04, ch.encode())
        _t.sleep(pace)
def send_echo(s):
    for ch in s:
        mark = len(out)
        dev.write(0x04, ch.encode())
        deadline = _t.time() + 30
        while _t.time() < deadline:
            read_some()
            if ch.encode() in bytes(out[mark:]):
                break
        else:
            print("echo timeout at", repr(ch), flush=True)
            return False
    return True
seed = open("/data/data/com.termux/files/home/seed_compact.lsp").read()
_t.sleep(3)
mark = len(out)
send_text("(ls)\n")
ok = wait_prompt(120, mark)
print("sync prompt:", ok, bytes(out[mark:][-80:]), flush=True)
if ok:
    _t.sleep(3)
    mark = len(out)
    send_text("(save seed)\n")
    _t.sleep(3)
    print("sending program with echo flow control", len(seed),
          flush=True)
    ok = send_echo(seed + " *eof*\n")
    print("echo send done:", ok, flush=True)
    if ok:
        ok = wait_prompt(1200, mark)
        print("save prompt:", ok, bytes(out[mark:][-120:]),
              flush=True)
if ok:
    _t.sleep(3)
    mark = len(out)
    send_text("(run seed)\n")
    ok = wait_prompt(600, mark)
    print("run prompt:", ok, bytes(out[mark:]), flush=True)
if ok:
    _t.sleep(3)
    mark = len(out)
    send_text("(ls)\n")
    ok = wait_prompt(120, mark)
    print("ls prompt:", ok, bytes(out[mark:]), flush=True)
print("MONITOR_DONE", flush=True)
