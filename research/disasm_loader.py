#!/usr/bin/env python3
import sys, json
from pathlib import Path
ROOT=Path('/home/papa/projects/fm-1-pattern-upload/fm1-emu')
sys.path.insert(0,str(ROOT/'tools'))
from disasm import load_isa, load_derived, render
entries=load_isa(str(ROOT/'isa/fm1.yaml'))
solved=load_derived(str(ROOT/'work/derived.yaml'))
img=Path(sys.argv[1]).read_bytes()
base=int(sys.argv[2],0)
count=int(sys.argv[3]) if len(sys.argv)>3 else 100
pc=base; i=0
while i<count and pc-base+6<=len(img):
    win=int.from_bytes(img[pc-base:pc-base+6].ljust(6,b'\0'),'little')
    V=int.from_bytes(img[pc-base:pc-base+2],'little')
    cands=[x for x in entries if (win & x['mask'])==x['match']]
    e=None
    for x in cands:
        if V in x.get('samples',()): e=x; break
    if e is None and cands: e=cands[0]
    if e is None:
        print(f'{pc:08x}  {img[pc-base:pc-base+2].hex()} ?'); pc+=2; i+=1; continue
    spec=solved.get(e['name'])
    text=render(spec[0],spec[1],V,e['len']) if spec else e['name']
    print(f'{pc:08x}  {img[pc-base:pc-base+e["len"]].hex():<20} {text}')
    pc+=e['len']; i+=1
