import time as _t
# ---- monitor session v2: prompt may have been printed before
# USB claim; poke with (ls) if no prompt seen ----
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

print("waiting for prompt...", flush=True)
ok = wait_prompt(60, 0)
print("prompt seen:", ok, bytes(out), flush=True)
for cmd in ["(ls)\n", "(run fib)\n", "(free)\n"]:
    _t.sleep(2)
    mark = len(out)
    print("sending", cmd.strip(), flush=True)
    send_line(cmd)
    ok = wait_prompt(300, mark)
    print("prompt after", cmd.strip(), ":", ok,
          bytes(out[mark:]), flush=True)
    if not ok:
        break
print("CAPTURED:", bytes(out), flush=True)
print("MONITOR_DONE", flush=True)
