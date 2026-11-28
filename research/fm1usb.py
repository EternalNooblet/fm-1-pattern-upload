def ysum(b): return sum(x ^ 0xff for x in b) & 0xff
def pack7(b):
    out=[]; acc=0; nb=0
    for x in b:
        acc |= x << nb; nb += 8
        while nb >= 7:
            out.append(acc & 0x7f); acc >>= 7; nb -= 7
    if nb: out.append(acc & 0x7f)
    return out
def unpack7(b):
    out=[]; acc=0; nb=0
    for x in b:
        acc |= x << nb; nb += 7
        while nb >= 8:
            out.append(acc & 0xff); acc >>= 8; nb -= 8
    return out
def frame(cmd, payload, sum_from=0):
    # sum_from: index in [cmd]+payload from which checksum is computed
    body=bytes([cmd])+bytes(payload)
    s=sum((x^0xff) for x in body[sum_from:])&0xff
    raw=bytes([0,0x59])+body+bytes([s])
    p=pack7(raw)
    return bytes([0xf0])+bytes(p)+bytes([0xf7])
def show(m): return ''.join(f'{x:02x}' for x in m)
if __name__=='__main__':
    import sys
    cmd=int(sys.argv[1],0); obj=int(sys.argv[2],0); off=int(sys.argv[3],0); ln=int(sys.argv[4],0)
    payload=[obj]+list(off.to_bytes(4,'little'))+list(ln.to_bytes(3,'little'))
    print(show(frame(cmd,payload)))
