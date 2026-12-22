import time as _t
# ---- v3: check if (free) scan finished; poke with (ls) ----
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

def send_line(s):
    for ch in s:
        dev.write(0x04, ch.encode())
        _t.sleep(0.1)

print("listening 30s for pending output...", flush=True)
wait_prompt(30, 0)
print("pending:", bytes(out), flush=True)
_t.sleep(2)
mark = len(out)
print("sending (ls) poke", flush=True)
send_line("(ls)\n")
ok = wait_prompt(900, mark)
print("ls answered:", ok, bytes(out[mark:]), flush=True)
print("CAPTURED:", bytes(out), flush=True)
print("MONITOR_DONE", flush=True)
