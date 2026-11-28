import numpy as np, wave
SR=44100
def rd(p):
    w=wave.open(p);n=w.getnframes();ch=w.getnchannels();sw=w.getsampwidth();assert w.getframerate()==SR,p
    a=np.frombuffer(w.readframes(n),dtype=np.int16 if sw==2 else np.int32).astype(np.float32)/(32768 if sw==2 else 2**31)
    return a.reshape(-1,ch)
m=rd('music.wav'); N=len(m)
v=np.zeros(N,np.float32)
place=[('a',0.4),('b',2.85),('c',4.55),('d1',7.2),('d2',8.25),('e',10.5),('f',13.0),('g',15.4),('h',18.75),('i',22.45),('j',25.15)]
for name,t in place:
    s=rd(f'vo/{name}.wav')[:,0]; s=s/np.abs(s).max()*0.9
    i=int(t*SR); e=min(N,i+len(s)); v[i:e]+=s[:e-i]
# ducking envelope
act=(np.abs(v)>0.02).astype(np.float32)
k=int(0.12*SR); act=np.convolve(act,np.ones(k)/k,'same'); act=np.clip(act*3,0,1)
k2=int(0.08*SR); act=np.convolve(act,np.ones(k2)/k2,'same')
duck=1-0.62*act
mix=m*duck[:,None]*0.85+np.stack([v,v],1)*1.0
mix/=np.abs(mix).max()*1.02
with wave.open('mix.wav','wb') as w:
    w.setnchannels(2);w.setsampwidth(2);w.setframerate(SR);w.writeframes((mix*32767).astype(np.int16).tobytes())
