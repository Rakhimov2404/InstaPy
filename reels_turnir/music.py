import numpy as np, wave
SR=44100; DUR=19.5; N=int(SR*DUR)
L=np.zeros(N); Rr=np.zeros(N)
rng=np.random.default_rng(7)
def add(sig,t,gain=1.0,pan=0.0):
    i=int(t*SR); 
    if i>=N: return
    s=sig[:N-i]*gain
    L[i:i+len(s)]+=s*(1-max(pan,0)); Rr[i:i+len(s)]+=s*(1+min(pan,0))
def env(n,a=0.002,d=0.2):
    t=np.arange(n)/SR; return np.minimum(t/a,1)*np.exp(-t/d)
def kick():
    n=int(0.45*SR); t=np.arange(n)/SR
    f=45+140*np.exp(-t*28); ph=2*np.pi*np.cumsum(f)/SR
    return np.tanh(2.2*np.sin(ph)*np.exp(-t*6.5))
def snare():
    n=int(0.3*SR); t=np.arange(n)/SR
    nz=rng.standard_normal(n); nz=np.convolve(nz,[1,-0.9],'same')
    return (0.6*nz*np.exp(-t*16)+0.5*np.sin(2*np.pi*190*t)*np.exp(-t*25))
def hat(o=False):
    n=int((0.18 if o else 0.05)*SR); t=np.arange(n)/SR
    nz=np.diff(rng.standard_normal(n+1)); return nz*np.exp(-t*(14 if o else 70))*0.5
def boom(d=1.6):
    n=int(d*SR); t=np.arange(n)/SR
    f=30+90*np.exp(-t*5); s=np.tanh(3*np.sin(2*np.pi*np.cumsum(f)/SR))*np.exp(-t*2.2)
    nz=rng.standard_normal(n)*np.exp(-t*7)*0.5
    return s+nz
def riser(d):
    n=int(d*SR); t=np.arange(n)/SR
    nz=rng.standard_normal(n); out=np.zeros(n); a=0
    k=np.linspace(0.02,0.6,n)
    for i in range(n): a+=k[i]*(nz[i]-a); out[i]=a
    tone=np.sin(2*np.pi*np.cumsum(np.linspace(200,1800,n))/SR)*0.25
    return (out*1.4+tone)*(t/d)**2
def whoosh(d=0.5):
    n=int(d*SR); t=np.arange(n)/SR; nz=rng.standard_normal(n)
    out=np.zeros(n);a=0;k=0.05+0.4*np.sin(np.pi*t/d)
    for i in range(n): a+=k[i]*(nz[i]-a); out[i]=a
    return out*np.sin(np.pi*t/d)*1.2
def shimmer():
    n=int(0.9*SR); t=np.arange(n)/SR; s=np.zeros(n)
    for j,f in enumerate([1568,2093,2637,3136,4186]):
        st=int(j*0.04*SR); tt=t[:n-st]; s[st:]+=np.sin(2*np.pi*f*tt)*np.exp(-tt*5)*0.25
    return s
def bass(freq,d):
    n=int(d*SR); t=np.arange(n)/SR
    s=np.sin(2*np.pi*freq*t)+0.35*np.sign(np.sin(2*np.pi*freq*2*t))*0.3
    return np.tanh(1.8*s)*np.minimum(t/0.005,1)*np.exp(-t*1.5)
def stab(freqs,d=0.25):
    n=int(d*SR); t=np.arange(n)/SR; s=np.zeros(n)
    for f in freqs:
        for det in (-0.006,0,0.006): s+=2*((t*f*(1+det))%1)-1
    # crude lowpass
    out=np.zeros(n);a=0
    for i in range(n): a+=0.25*(s[i]-a); out[i]=a
    return out/len(freqs)/3*env(n,0.003,0.12)
BPM=140; b=60/BPM
# chord roots (F# minor-ish): F#, D, E, C#
prog=[(46.25,[369.99,440,554.37]),(36.71,[293.66,369.99,440]),(41.2,[329.63,415.3,493.88]),(34.65,[277.18,349.23,415.3])]
K,S,Hh=kick(),snare(),hat()
start=0.25
nbeats=int((DUR-0.6-start)/b)
for i in range(nbeats):
    t=start+i*b; bar=i//4
    sec=t
    intro = sec<1.35
    if 2.75<sec<3.05 or 6.75<sec<7.05 or 10.75<sec<11.05 or 14.75<sec<15.05: continue  # pre-drop gaps
    if not intro or i%2==0: add(K,t,0.95)
    if i%4 in (1,3) and not intro: add(S,t,0.5,0.0)
    root,ch=prog[bar%4]
    if not intro: add(bass(root,b*0.95),t,0.55)
    for h in range(2 if sec<7 else 4):
        add(Hh,t+h*b/(2 if sec<7 else 4),0.35 if h%2 else 0.22,0.3)
    if sec>7 and i%2==0: add(stab(ch),t+b/2,0.35,-0.2)
    if sec>=11 and i%4==3: add(stab([f*2 for f in ch],0.18),t+b*0.75,0.25,0.3)
# risers and booms
for (a,bnd) in [(1.9,3.05),(5.8,7.05),(9.9,11.05),(13.9,15.05)]:
    add(riser(bnd-a),a,0.5)
for h in [0.25,3.05,7.05,11.05,15.05]: add(boom(),h,0.9)
for h in [1.35,8.6,12.1,13.15]: add(boom(0.9),h,0.55)
for h in [0.55,1.6,3.85,4.95,6.0,12.1,13.15,15.5]: add(whoosh(0.4),h-0.15,0.35,0.0)
for h in [4.2,5.3,6.35,7.4,8.6,15.4]: add(shimmer(),h,0.5,0.2)
# outro sustained chord
add(stab([369.99,440,554.37,739.99],2.5),16.0,0.3)
mix=np.stack([L,Rr],1)
mix=np.tanh(mix*1.1); mix/=np.abs(mix).max()*1.05
fade=int(0.4*SR); mix[-fade:]*=np.linspace(1,0,fade)[:,None]
with wave.open('music.wav','wb') as w:
    w.setnchannels(2);w.setsampwidth(2);w.setframerate(SR);w.writeframes((mix*32767).astype(np.int16).tobytes())
