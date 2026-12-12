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
    # Complete each orbit or half-orbit before changing direction. Rest only
    # at front/back (balanced stereo), never at a strongly lateral position.
    phase = np.zeros(frames+1)
    arcs = ((1,2*np.pi),(1,2*np.pi),(-1,np.pi),(1,np.pi),(-1,2*np.pi),(-1,2*np.pi))
    arc = 0; travelled = 0.; smooth = .4; velocity = .85; hold = 0
    for i in range(frames):
        smooth += .10*(energy[i]-smooth)
        direction,length = arcs[arc%len(arcs)]
        if hold:
            phase[i+1] = phase[i]; hold -= 1; continue
        remaining = length-travelled
        edge = min(travelled,remaining)
        ease = .35+.65*min(1.,edge/.65)
        target = (.90+.75*smooth+.15*bright[i])*ease
        if abs(np.sin(phase[i]))>.70:
            target = max(1.30,target)
        velocity += .22*(target-velocity)
        step = min(remaining,velocity/20)
        phase[i+1] = phase[i]+direction*step
        travelled += step
        if length-travelled<1e-8:
            arc += 1; travelled = 0.; velocity = .32
            hold = 4+int((1-smooth)*5)
    return phase


def render(source, dest):
    size=os.path.getsize(source)
    if size%8 or not 0<size<=MAX_SECONDS*RATE*8:
        raise ValueError('Unsupported spatial audio length')
    audio=np.memmap(source,dtype='<f4',mode='r').reshape(-1,2)
    n=len(audio); curve=orbit_curve(audio)
    original_energy=0.0; rendered_energy=0.0
    with open(dest,'wb') as out:
        for start in range(0,n,RATE):
            end=min(n,start+RATE); idx=np.arange(start,end,dtype=np.float64)
            angle=np.interp(idx/HOP,np.arange(len(curve)),curve)
            # Equal-power orbit, interaural delay, rear coloration, stereo retention.
            p=.88*np.sin(angle); back=(1-np.cos(angle))*.5
            delay=.00058*RATE
            base=max(0,start-96); block=np.asarray(audio[base:end]); axis=np.arange(base,end)
            mid=block.mean(axis=1); side=(block[:,0]-block[:,1])*.5
            l=np.interp(idx-delay*np.maximum(p,0),axis,mid)
            r=np.interp(idx-delay*np.maximum(-p,0),axis,mid)
            older=np.interp(idx-3,axis,mid); reflection=np.interp(idx-79,axis,mid)
            l=l*(1-.18*back)+.18*back*older+.06*back*reflection
            r=r*(1-.18*back)+.18*back*older+.06*back*reflection
            s=side[start-base:end-base]*(.52-.26*np.abs(np.sin(angle)))
            result=np.column_stack((l*np.sqrt(1-p)+s,r*np.sqrt(1+p)-s))
            original_energy += float(np.sum(np.square(audio[start:end],dtype=np.float64)))
            rendered_energy += float(np.sum(np.square(result,dtype=np.float64)))
            out.write(np.asarray(result,dtype='<f4').tobytes())
    # Match the source's integrated RMS without flattening its dynamics or orbit.
    # Cap makeup gain and let the downstream peak limiter catch isolated peaks.
    gain = float(np.clip(np.sqrt(original_energy/max(rendered_energy,1e-12)), .5, 2.0)) if original_energy>1e-12 else 1.0
    rendered=np.memmap(dest,dtype='<f4',mode='r+').reshape(-1,2)
    for start in range(0,n,RATE):
        rendered[start:min(n,start+RATE)] *= gain
    rendered.flush()
    del rendered


if __name__=='__main__':
    render(sys.argv[1],sys.argv[2])
