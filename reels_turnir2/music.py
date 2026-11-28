import numpy as np, wave
SR=44100; DUR=29.0; N=int(SR*DUR)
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

def pluck(f,d=0.22):
    n=int(d*SR);t=np.arange(n)/SR
    s=(2*((t*f)%1)-1)*0.6+np.sin(2*np.pi*f*t)
    return s*np.exp(-t*14)*0.5
def popsfx():
    n=int(0.12*SR);t=np.arange(n)/SR
    return np.sin(2*np.pi*np.cumsum(np.linspace(500,1400,n))/SR)*np.exp(-t*30)*0.8
def ding():
    n=int(1.2*SR);t=np.arange(n)/SR
    return (np.sin(2*np.pi*1318*t)+0.5*np.sin(2*np.pi*1976*t)+0.3*np.sin(2*np.pi*2637*t))*np.exp(-t*3)*0.5
BPM=118;b=60/BPM
prog=[(55.0,[440,523.25,659.25]),(43.65,[349.23,440,523.25]),(65.41,[392,523.25,659.25]),(49.0,[392,493.88,587.33])]
K,S,Hh=kick(),snare(),hat()
start=0.35
for i in range(int((DUR-0.5-start)/b)):
    t=start+i*b;bar=i//4;root,ch=prog[bar%4]
    add(K,t,0.85)
    if i%4 in (1,3): add(S,t,0.42)
    add(Hh,t+b/2,0.3,0.3)
    add(bass(root,b*0.9),t,0.45); add(bass(root,b*0.4),t+b*0.75,0.25)
    for k,f in enumerate([ch[0],ch[1],ch[2],ch[1]]):
        add(pluck(f*2),t+k*b/4,0.18,-0.3 if k%2 else 0.3)
cuts=[2.6,8.2,10.2,18.6,22.3,25.0]
for c in cuts: add(whoosh(0.35),c-0.2,0.35); add(boom(0.7),c,0.35)
add(boom(1.2),0.35,0.6)
pops=[0.35,1.0,1.25,2.75,3.15,4.6,5.9,7.3,8.25,8.35,8.7,10.3,18.7,18.95,19.9,20.45,21.1,22.45,23.5,23.85,25.1,25.4,26.0,26.3,26.8,27.3]
for p in pops: add(popsfx(),p,0.35)
for d in [10.9,13.35,15.75]: add(ding(),d,0.4,0.1)
add(ding(),17.2,0.45)
mix=np.stack([L,Rr],1);mix=np.tanh(mix*1.0);mix/=np.abs(mix).max()*1.05
fade=int(0.5*SR);mix[-fade:]*=np.linspace(1,0,fade)[:,None]
with wave.open('music.wav','wb') as w:
    w.setnchannels(2);w.setsampwidth(2);w.setframerate(SR);w.writeframes((mix*32767).astype(np.int16).tobytes())
