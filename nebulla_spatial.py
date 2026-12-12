"""Music-adaptive stereo spatial rendering, bounded memory, continuous output."""
import os
import sys
import numpy as np

RATE = 44100
HOP = RATE // 20
MAX_SECONDS = 1200


def orbit_curve(audio):
    n = len(audio)
    frames = (n + HOP - 1) // HOP
    rms = np.empty(frames, dtype=np.float64)
    flux = np.empty_like(rms)
    for i in range(frames):
        x = np.asarray(audio[i*HOP:min(n,(i+1)*HOP)])
        mono = x.mean(axis=1)
        rms[i] = np.sqrt(np.mean(x*x) + 1e-12)
        flux[i] = np.sqrt(np.mean(np.diff(mono)**2) + 1e-12) if len(mono)>1 else 0
    db = 20*np.log10(np.maximum(rms,1e-6))
    lo, hi = np.percentile(db,[15,85]); spread=max(hi-lo,8)
    energy = np.clip((db-lo)/spread,0,1)
    bright = np.clip(flux/np.maximum(rms,1e-5),0,1)
    phase = np.empty(frames+1); phase[0]=0.15
    smooth = .4; velocity = .35
    for i in range(frames):
        t=i/20; smooth += .10*(energy[i]-smooth)
        phrase = int(t//18); u=t%18
        direction = 1 if phrase%2==0 else -1
        hold = .12+.88*(.5+.5*np.cos(2*np.pi*u/9))**2
        turn = min(1,u/1.6,(18-u)/1.6)
        target = direction*(.24+.95*smooth+.18*bright[i])*hold*turn
        velocity += .10*(target-velocity)
        phase[i+1]=phase[i]+velocity/20
    return phase


def render(source, dest):
    size=os.path.getsize(source)
    if size%8 or not 0<size<=MAX_SECONDS*RATE*8:
        raise ValueError('Unsupported spatial audio length')
    audio=np.memmap(source,dtype='<f4',mode='r').reshape(-1,2)
    n=len(audio); curve=orbit_curve(audio)
    with open(dest,'wb') as out:
        for start in range(0,n,RATE):
            end=min(n,start+RATE); idx=np.arange(start,end,dtype=np.float64)
            angle=np.interp(idx/HOP,np.arange(len(curve)),curve)
            # Equal-power orbit, interaural delay, rear coloration, stereo retention.
            p=.82*np.sin(angle); back=(1-np.cos(angle))*.5
            delay=.00055*RATE
            base=max(0,start-96); block=np.asarray(audio[base:end]); axis=np.arange(base,end)
            mid=block.mean(axis=1); side=(block[:,0]-block[:,1])*.5
            l=np.interp(idx-delay*np.maximum(p,0),axis,mid)
            r=np.interp(idx-delay*np.maximum(-p,0),axis,mid)
            older=np.interp(idx-3,axis,mid); reflection=np.interp(idx-79,axis,mid)
            l=l*(1-.18*back)+.18*back*older+.06*back*reflection
            r=r*(1-.18*back)+.18*back*older+.06*back*reflection
            s=side[start-base:end-base]*.52
            result=np.column_stack((l*np.sqrt(1-p)+s,r*np.sqrt(1+p)-s))*.72
            out.write(np.asarray(result,dtype='<f4').tobytes())


if __name__=='__main__':
    render(sys.argv[1],sys.argv[2])
