"""World-space shading for stationary opaque cuboids; coordinates are model units."""
import numpy as np


class ShadowField:
    def __init__(self, geometry, light, density):
        hint = np.array([0.,1.,0.]) if abs(light[1])<.95 else np.array([0.,0.,1.])
        across = np.cross(hint,light)
        across /= np.linalg.norm(across)
        self.basis = np.array([across,np.cross(light,across),light]).T
        projected = np.array([v["corners"] for v in geometry.values()]) @ self.basis
        low = projected.min(axis=(0,1))[:2]
        extent = projected.max(axis=(0,1))[:2] - low
        self.pitch = min(max(4.,density*1.5), 1530/max(extent.max(),1e-7))
        self.offset = 4. - low*self.pitch
        width,height = np.ceil(extent*self.pitch+9).astype(int)
        self.depth = np.full((height,width),-1e20,np.float32)
        projected[:,:,:2] = projected[:,:,:2]*self.pitch+self.offset
        for box in projected:
            for a,b,d in [(0,1,2),(4,5,6),(0,1,4),(2,3,6),(0,2,4),(1,3,5)]:
                p=box[a];u=box[b]-p;v=box[d]-p
                det=u[0]*v[1]-u[1]*v[0]
                if abs(det)<1e-9:continue
                rect=np.array([p,p+u,p+v,p+u+v])
                x,y=np.floor(rect[:,:2].min(axis=0)).astype(int)
                X,Y=np.ceil(rect[:,:2].max(axis=0)).astype(int)+1
                yy,xx=np.ogrid[y:Y,x:X];dx=xx+.5-p[0];dy=yy+.5-p[1]
                s=(dx*v[1]-dy*v[0])/det;t=(dy*u[0]-dx*u[1])/det
                hit=(s>=0)&(t>=0)&(s<=1)&(t<=1)
                z=np.where(hit,p[2]+s*u[2]+t*v[2],-1e20)
                np.maximum(self.depth[y:Y,x:X],z,out=self.depth[y:Y,x:X])

    def shadow(self,pos):
        projected=pos@self.basis
        xy=projected[:,:,:2]*self.pitch+self.offset-.5
        ij=np.floor(xy).astype(int);fraction=xy-ij
        x,y=ij[:,:,0],ij[:,:,1];fx,fy=fraction[:,:,0],fraction[:,:,1]
        result=0.
        for dx,dy,weight in [(0,0,4),(-1,0,1),(1,0,1),(0,-1,1),(0,1,1)]:
            for ix,wx in [(0,1-fx),(1,fx)]:
                for iy,wy in [(0,1-fy),(1,fy)]:
                    delta=self.depth[y+dy+iy,x+dx+ix]-projected[:,:,2]
                    amount=np.clip((delta*self.pitch-1.5)/5.,0,1)
                    result+=weight*wx*wy*amount*amount*(3-2*amount)
        return result/8.


def grade(pos,profile,density):
    """A shared height band or radial/angular reflection on selected materials."""
    if not profile:return 0.
    pos=(np.floor(pos*density)+.5)/density
    mode=profile["mode"];strength=float(profile.get("strength",1))
    if mode=="band":
        axis=np.asarray(profile["axis"],float)
        if axis.shape!=(3,) or np.linalg.norm(axis)<1e-9:raise ValueError("Invalid band axis")
        lo,hi=map(float,profile["range"])
        if hi<=lo:raise ValueError("band range must increase")
        t=np.clip((pos@(axis/np.linalg.norm(axis))-lo)/(hi-lo),0,1)
        return strength*(2*t*t*(3-2*t)-1)
    if mode=="ring":
        a,b=profile.get("axes",[0,1])
        if sorted([a,b]) not in ([0,1],[0,2],[1,2]):raise ValueError("ring requires two different axes")
        center=np.asarray(profile["center"],float)
        theta=np.arctan2(pos[:,:,b]-center[b],pos[:,:,a]-center[a])
        cos=np.cos(theta-np.deg2rad(profile.get("angle",125)))
        return strength*(.65*cos+.65*np.maximum(cos,0)**5)
    raise ValueError(f"Unknown shading profile: {mode}")

