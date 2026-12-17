#!/usr/bin/env python3
"""Test-only Argon2id reference (standard RFC 9106 and the
pre-2026-12-16 FerOS legacy variant), used by gates to seed
legacy shadow entries / disk volumes the fixed kernel must
migrate. Pure Python + hashlib Blake2b; production
parameters (m=8192, t=2, p=1) take ~10 s.

The legacy variant reproduces the old kernel bug exactly:
in pass 0 slice 0, filling starts at block i=2 but the
data-independent address block was only regenerated when
i % 128 == 0, so blocks 2..127 used a zero/stale address
block. Standard mode generates address block counter 1 at
i=2. Verified: standard mode matches the RFC 9106
section 5.3 vector and the libargon2 hunter2 vector
(m=64, t=3, p=2 -> 5b78e874...); legacy mode matches the
old kernel (same inputs -> f3505ea2...), and the two agree
on the RFC vector (segment length 2 fills nothing).
"""
import hashlib, struct, time
M=(1<<64)-1
def hprime(inp,outlen):
    stage=struct.pack('<I',outlen)+inp
    if outlen<=64: return hashlib.blake2b(stage,digest_size=outlen).digest()
    chain=hashlib.blake2b(stage,digest_size=64).digest()
    out=bytearray(chain[:32]); r=(outlen+31)//32-2
    for _ in range(1,r):
        chain=hashlib.blake2b(chain,digest_size=64).digest(); out+=chain[:32]
    out+=hashlib.blake2b(chain,digest_size=outlen-len(out)).digest()
    return bytes(out)
def G(v,a,b,c,d):
    v[a]=(v[a]+v[b]+2*(v[a]&0xffffffff)*(v[b]&0xffffffff))&M; v[d]=((v[d]^v[a])>>32)|(((v[d]^v[a])<<32)&M)
    v[c]=(v[c]+v[d]+2*(v[c]&0xffffffff)*(v[d]&0xffffffff))&M; x=v[b]^v[c]; v[b]=(x>>24)|((x<<40)&M)
    v[a]=(v[a]+v[b]+2*(v[a]&0xffffffff)*(v[b]&0xffffffff))&M; x=v[d]^v[a]; v[d]=(x>>16)|((x<<48)&M)
    v[c]=(v[c]+v[d]+2*(v[c]&0xffffffff)*(v[d]&0xffffffff))&M; x=v[b]^v[c]; v[b]=(x>>63)|((x<<1)&M)
def rnd(v):
    G(v,0,4,8,12);G(v,1,5,9,13);G(v,2,6,10,14);G(v,3,7,11,15)
    G(v,0,5,10,15);G(v,1,6,11,12);G(v,2,7,8,13);G(v,3,4,9,14)
def fill(mem,prev,ref,cur,with_old):
    R=[x^y for x,y in zip(mem[prev],mem[ref])]; Z=R[:]
    for row in range(8):
        v=Z[row*16:row*16+16]; rnd(v); Z[row*16:row*16+16]=v
    for c in range(8):
        v=[]
        for j in range(8): v+=Z[j*16+c*2:j*16+c*2+2]
        rnd(v)
        for j in range(8): Z[j*16+c*2:j*16+c*2+2]=v[j*2:j*2+2]
    if with_old: mem[cur]=[z^r^o for z,r,o in zip(Z,R,mem[cur])]
    else: mem[cur]=[z^r for z,r in zip(Z,R)]
def argon2id(pw,salt,m,t,p,outlen=32,secret=b'',ad=b'',legacy=False):
    seg=m//(p*4); lane_len=seg*4; total=lane_len*p
    stage=b''.join(struct.pack('<I',x) for x in (p,outlen,m,t,19,2,len(pw)))+pw+struct.pack('<I',len(salt))+salt+struct.pack('<I',len(secret))+secret+struct.pack('<I',len(ad))+ad
    h0=hashlib.blake2b(stage,digest_size=64).digest()
    mem=[[0]*128 for _ in range(total)]
    for lane in range(p):
        for i in range(2):
            blk=hprime(h0+struct.pack('<II',i,lane),1024)
            mem[lane*lane_len+i]=list(struct.unpack('<128Q',blk))
    addr=[0]*128; addr_mem=[[0]*128 for _ in range(4)]
    for pass_i in range(t):
        for slice_ in range(4):
            for lane in range(p):
                data_indep = pass_i==0 and slice_<2
                start=2 if pass_i==0 and slice_==0 else 0
                for i in range(start,seg):
                    cur_i=slice_*seg+i
                    prev_i=lane_len-1 if cur_i%lane_len==0 else cur_i-1
                    if data_indep:
                        gen = (i%128==0) if legacy else (i%128==0 or (i==2 and slice_==0))
                        if gen:
                            inp=[0]*128; inp[0]=pass_i;inp[1]=lane;inp[2]=slice_;inp[3]=total;inp[4]=t;inp[5]=2;inp[6]=i//128+1
                            addr_mem[1]=inp
                            fill(addr_mem,0,1,2,False); fill(addr_mem,0,2,3,False)
                            addr=addr_mem[3]
                        pseudo=addr[i%128]
                    else:
                        pseudo=mem[lane*lane_len+prev_i][0]
                    ref_lane=(pseudo>>32)%p
                    if pass_i==0 and slice_==0: ref_lane=lane
                    same=ref_lane==lane
                    if pass_i==0:
                        ref_area=i-1 if slice_==0 else (slice_*seg+i-1 if same else slice_*seg+(0 if i==0 else 1)-1)
                    else:
                        ref_area=lane_len-seg+i-1 if same else lane_len-seg+(0 if i==0 else 1)-1
                    x=pseudo&0xffffffff; rel=(x*x)>>32; rel2=ref_area-1-((ref_area*rel)>>32)
                    start_pos=(slice_+1)*seg if pass_i!=0 and slice_!=3 else 0
                    abs_pos=(start_pos+rel2)%lane_len
                    fill(mem,lane*lane_len+prev_i,ref_lane*lane_len+abs_pos,lane*lane_len+cur_i,pass_i!=0)
    final=mem[lane_len-1][:]
    for lane in range(1,p): final=[a^b for a,b in zip(final,mem[lane*lane_len+lane_len-1])]
    return hprime(struct.pack('<128Q',*final),outlen)
