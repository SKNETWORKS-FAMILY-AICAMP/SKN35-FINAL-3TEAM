// 첫 화면의 길 무늬 공과 받침대를 그린다(WebGL2, 외부 라이브러리 없음). 움직임의 순서는 hero-scroll.ts 가 정한다.
import mazeUrl from './images/orb-maze.webp'

export type Orb = {
  // time: 초, dissolve: 공이 알갱이로 흩어진 정도(0~1), drop: 받침대가 내려간 거리, spread: 작은 공이 사라진 정도(0~1), quality: 선명도(0.5~1)
  draw(time: number, dissolve: number, drop: number, spread: number, mouseX: number, mouseY: number, quality: number): void
  stop(): void
}

const COUNT = 14 // 작은 공 개수(궤도 11 + 바닥 3)

const VERTEX = `#version 300 es
void main(){vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(p*2.-1.,0.,1.);}`

const FRAGMENT = `#version 300 es
precision highp float;out vec4 o;
uniform vec2 R;uniform float T;uniform mat3 Q;uniform vec3 RO;uniform sampler2D H;uniform vec4 B[14];uniform float K[14];uniform float uX,uPY;
const vec3 SC=vec3(0.,.30,0.);const float D=.052,L0=-.98,L1=.38,PI=3.14159265;
const vec3 L=normalize(vec3(-.62,.80,.62));
vec3 tx(vec3 n,float lod){float la=asin(clamp(n.y,-1.,1.)),v=(la-L0)/(L1-L0);if(v<0.||v>1.)return vec3(1.,0.,0.);vec3 t=textureLod(H,vec2(atan(n.z,n.x)/(2.*PI),1.-v),lod).rgb;float e=smoothstep(0.,.012,min(v,1.-v));return vec3(mix(1.,t.r,e),t.g*e,t.b);}
float ring(float la,float c,float w){return smoothstep(w,w*.45,abs(la-c));}
float ht(vec3 n,float lod){float la=asin(clamp(n.y,-1.,1.));float h=tx(n,lod).r;
 h-=ring(la,.45,.030)*.95+ring(la,.86,.016)*.6+ring(la,-1.06,.03)*.9;
 if(la>.86){float a=abs(fract(atan(n.z,n.x)/(2.*PI)*6.)-.5);h-=smoothstep(.030,.012,a*cos(la)*1.)*.55*smoothstep(1.32,1.28,la);}
 return h;}
float isp(vec3 ro,vec3 rd,vec4 s){vec3 c=ro-s.xyz;float b=dot(c,rd),h=b*b-dot(c,c)+s.w*s.w;return h<0.?-1.:-b-sqrt(h);}
float sso(vec3 ro,vec3 rd,vec4 s,float k){vec3 c=s.xyz-ro;float b=dot(c,rd),q=dot(c,c)-b*b,h=s.w*s.w-q;return b<0.?1.:smoothstep(-1.,1.,-h*k/max(b*s.w,.04));}
float occ(vec3 p,vec3 n,vec4 s){vec3 d=s.xyz-p;float l=length(d);return clamp(dot(n,d/l),0.,1.)*s.w*s.w/(l*l);}
float rc(vec3 p,float r,float h,float e){vec2 d=vec2(length(p.xz)-r,abs(p.y)-h)+e;return min(max(d.x,d.y),0.)+length(max(d,0.))-e;}
float ped(vec3 p){p.y+=uPY;float a=rc(p-vec3(0.,-1.47,0.),.80,.085,.035),b=rc(p-vec3(0.,-1.33,0.),.67,.075,.03);b=max(b,-rc(p-vec3(0.,-1.23,0.),.585,.06,.01));return min(a,b);}
vec3 env(vec3 r){float t=.5+.5*r.y;vec3 c=mix(vec3(.50,.46,.62),vec3(.93,.92,1.),t);
 vec3 k=normalize(vec3(-.62,.62,.55));float a=dot(r,k);c+=vec3(1.5)*smoothstep(.86,.95,a);
 c+=vec3(.75,.5,1.4)*smoothstep(.80,.97,dot(r,normalize(vec3(.95,.1,.1))));return c;}
float shadow(vec3 p,int me,bool big){float s=1.;for(int i=0;i<14;i++){if(i==me||K[i]>1.5&&K[i]<2.5)continue;s*=mix(1.,sso(p,L,B[i],5.),.85);}if(big)s*=mix(1.,sso(p,L,vec4(SC,1.),3.),.8);return s;}
vec3 lit(vec3 p,vec3 n,vec3 v,vec3 alb,float ao,float sh,float gls){
 float d=clamp(dot(n,L)*.72+.28,0.,1.);d*=d;vec3 c=alb*(vec3(1.0,.985,.97)*d*1.12*sh+mix(vec3(.23,.20,.34),vec3(.46,.45,.56),.5+.5*n.y)*ao);
 vec3 lp=vec3(0.,-1.22-uPY,0.)-p;float ll=length(lp);c+=alb*vec3(.55,.28,1.)*1.5*clamp(dot(n,lp/ll)*.8+.2,0.,1.)/(1.+4.5*ll*ll)*ao;
 c+=alb*vec3(.42,.26,.95)*pow(clamp(dot(n,normalize(vec3(.92,.05,-.25))),0.,1.),1.6)*.75*ao;
 float f=.04+.96*pow(1.-clamp(dot(n,v),0.,1.),5.);c+=env(reflect(-v,n))*f*gls*ao;
 vec3 hh=normalize(L+v);c+=vec3(.5)*pow(clamp(dot(n,hh),0.,1.),70.)*sh*gls;return c;}
vec4 render(vec2 uv){
 vec3 ro=RO,f=normalize(vec3(0.,-.16,0.)-ro),r=normalize(cross(f,vec3(0.,1.,0.))),u=cross(r,f),rd=normalize(f*4.15+r*uv.x+u*uv.y);
 float tm=1e5;vec3 col=vec3(0.);float al=0.;vec3 v=-rd;
 // 큰 공
 float t0=isp(ro,rd,vec4(SC,1.));
 if(t0>0.){float t=t0+.0005;bool hit=false;vec3 q;for(int i=0;i<44;i++){q=Q*(ro+rd*t-SC);float l=length(q);if(l>1.0005){break;}float g=l-(1.-D*(1.-ht(q/l,.5)));if(g<.0012){hit=true;break;}t+=max(g*.55,.0016);}
  float dz=1.;if(hit&&uX>0.){vec3 w=(q/length(q))*Q;dz=.72*(.5-.5*w.y)+.28*fract(sin(dot(floor(q*46.),vec3(12.9,78.2,37.7)))*43758.5)-uX;if(dz<0.)hit=false;}
  if(hit){tm=t;vec3 p=ro+rd*t;vec3 n0=normalize(q);vec2 e=vec2(.0045,0.);
   vec3 a=normalize(cross(n0,abs(n0.y)<.95?vec3(0.,1.,0.):vec3(1.,0.,0.))),b=cross(n0,a);
   float gx=ht(normalize(n0+a*e.x),.7)-ht(normalize(n0-a*e.x),.7),gy=ht(normalize(n0+b*e.x),.7)-ht(normalize(n0-b*e.x),.7);
   vec3 n=normalize(n0-(a*gx+b*gy)*D/(2.*e.x)*.62);n=n*Q;vec3 ng=n0*Q;
   float h=ht(n0,0.),hb=tx(n0,4.6).r;float ao=clamp(1.-(1.-h)*.62,0.,1.)*clamp(.55+.45*dot(ng,vec3(0.,1.,0.))+.32,0.,1.);
   vec3 lt=Q*L;lt-=n0*dot(lt,n0);float s1=1.;for(int i=1;i<6;i++){float k=float(i)*.011;s1=min(s1,1.-smoothstep(.05,.6,ht(normalize(n0+lt*k),1.)-h-float(i)*.16*max(dot(ng,L),0.)));}
   float sh=mix(.35,1.,s1)*shadow(p,-1,false);
   for(int i=0;i<14;i++)ao*=1.-.7*occ(p,ng,B[i]);
   col=lit(p,n,v,vec3(.90,.89,.94),ao,sh,.75);
   vec3 m=tx(n0,0.),m2=tx(n0,3.4);float pu=fract(m.b*2.6-T*.16);pu=pow(pu,5.);float pv=m.g*(.35+1.6*pu);
   col=mix(col,vec3(.50,.26,1.)*1.0,clamp(m.g*.75,0.,1.));col+=vec3(.62,.30,1.)*pv*1.1+vec3(1.,.55,.95)*m.g*pu*.9+vec3(.42,.18,1.)*m2.g*.42;
   float la=asin(n0.y);col+=vec3(.50,.24,1.)*(ring(la,.45,.022)*.75+ring(la,-1.06,.022)*.9);if(uX>0.)col=mix(col,vec3(.86,.55,1.),.9*smoothstep(.05,0.,dz));al=1.;}}
 // 받침대
 vec3 pc=ro-vec3(0.,-1.4-uPY,0.);float bb=dot(pc,rd),hh=bb*bb-dot(pc,pc)+.76;
 if(hh>0.){float t=-bb-sqrt(hh),e=-bb+sqrt(hh);for(int i=0;i<60;i++){vec3 p=ro+rd*t;float d=ped(p);if(d<.0012||t>e)break;t+=d;}
  if(t<e&&t<tm){tm=t;vec3 p=ro+rd*t;vec2 k=vec2(1.,-1.)*.0015;vec3 n=normalize(k.xyy*ped(p+k.xyy)+k.yyx*ped(p+k.yyx)+k.yxy*ped(p+k.yxy)+k.xxx*ped(p+k.xxx));
   float rr=length(p.xz),in1=step(rr,.592)*step(-1.30,p.y+uPY);float ao=clamp(.45+.55*smoothstep(-1.56,-1.36,p.y+uPY),0.,1.);
   for(int i=0;i<14;i++)ao*=1.-.8*occ(p,n,B[i]);
   col=lit(p,n,v,vec3(.90,.89,.95),ao,shadow(p,-1,true),.6);
   vec3 g=mix(vec3(.80,.62,1.),vec3(.50,.24,1.),smoothstep(.05,.58,rr));col=mix(col,g*(1.05+.10*sin(T*1.1)),in1*.92);
   col+=vec3(.45,.2,1.)*smoothstep(.03,0.,abs(p.y+uPY+1.392))*.8*step(rr,.80);al=1.;}}
 // 작은 공
 for(int i=0;i<14;i++){float t=isp(ro,rd,B[i]);if(t<0.||t>tm||K[i]>1.5&&K[i]<2.5)continue;tm=t;vec3 p=ro+rd*t,n=(p-B[i].xyz)/B[i].w;
  vec3 a=K[i]<.5?vec3(.93,.92,.97):K[i]<1.5?vec3(.13,.10,.24):vec3(.46,.22,.98);float ao=1.-.55*occ(p,n,vec4(SC,1.));
  col=lit(p,n,v,a,ao,shadow(p,i,true),K[i]<.5?.8:1.25);al=1.;}
 vec4 c=vec4(col,al);
 if(al<.5){ // 바닥 그림자
  float t=(-1.555-ro.y)/rd.y;if(t>0.){vec3 p=ro+rd*t;float s=.42*(1.-smoothstep(0.,.35,uPY))*exp(-pow(length(p.xz*vec2(1.,1.15))/1.02,4.));for(int i=0;i<14;i++)if(B[i].y<-1.2){float q=length(p.xz-B[i].xz)/B[i].w;s=max(s,.45*exp(-q*q*.9));}c=vec4(vec3(.13,.08,.30)*s,s);}}
 // 궤도 선
 for(int i=0;i<2;i++){vec3 n=i==0?normalize(vec3(.34,1.,.30)):normalize(vec3(-.62,1.,.18));float ra=i==0?1.33:1.60;float t=dot(SC-ro,n)/dot(rd,n);vec3 p=ro+rd*t-SC;float q=length(p),w=max(fwidth(q),.0005);float ln=(1.-smoothstep(.4,1.5,abs(q-ra)/w))*.5*step(t,tm)*step(0.,t)*step(w,.06)*(1.-smoothstep(0.,.25,uX));c=mix(c,vec4(.60,.50,.95,1.),ln);}
 // 유리 공
 for(int i=0;i<14;i++){if(K[i]<1.5||K[i]>2.5)continue;float t=isp(ro,rd,B[i]);if(t<0.||t>tm)continue;vec3 p=ro+rd*t,n=(p-B[i].xyz)/B[i].w;float fr=pow(1.-clamp(dot(n,v),0.,1.),2.4);vec3 e=env(reflect(rd,n));float a=clamp(.10+.62*fr+.8*smoothstep(1.3,2.,e.x),0.,1.);vec3 g=mix(vec3(.70,.60,1.),e,.55);c=vec4(mix(c.rgb,g*a+c.rgb*(1.-a),1.),c.a+(1.-c.a)*a);}
 return c;}
void main(){vec2 uv=(gl_FragCoord.xy*2.-R)/R.y;vec4 c=render(uv);vec3 x=c.rgb;x=min(x,vec3(4.));x=mix(x,1.-exp(-(x-.8)*1.6)*.2-.0,step(.8,x));o=vec4(c.a>.98?pow(clamp(x,0.,1.),vec3(.88)):x,c.a);}`

type Vec3 = [number, number, number]

// 궤도를 도는 공: [반지름, 궤도 크기, 궤도 번호, 속도, 시작 각도, 종류]. 종류는 0 흰색, 1 어두운색, 2 유리, 3 보라
const ORBITERS = [
  [.075, 1.33, 0, .20, .3, 0], [.13, 1.33, 0, .20, 1.0, 0], [.05, 1.33, 0, .20, 1.45, 3], [.105, 1.33, 0, .20, 3.5, 0],
  [.06, 1.33, 0, .20, 4.1, 1], [.10, 1.60, 1, -.14, 2.6, 2], [.15, 1.60, 1, -.14, 3.3, 2], [.07, 1.60, 1, -.14, 5.4, 0],
  [.045, 1.60, 1, -.14, .6, 0], [.085, 1.60, 1, -.14, 1.7, 1], [.05, 1.33, 0, .20, 5.3, 2],
]
// 바닥에 놓인 공: [x, y, z, 반지름, 종류]
const FLOOR_BALLS = [[1.02, -1.36, .62, .195, 0], [-1.02, -1.45, .48, .105, 0], [1.38, -1.47, .25, .085, 1]]

// 기울어진 궤도 두 개의 가로·세로 방향
const ORBITS = ([[.34, 1, .30], [-.62, 1, .18]] as Vec3[]).map((normal) => {
  const l = Math.hypot(...normal), n = normal.map((x) => x / l), m = Math.hypot(n[1], n[0]), a = [n[1] / m, -n[0] / m, 0]
  return [a, [n[1] * a[2] - n[2] * a[1], n[2] * a[0] - n[0] * a[2], n[0] * a[1] - n[1] * a[0]]]
})

function multiply(a: number[], b: number[]) {
  const o: number[] = []
  for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) o[i * 3 + j] = a[i * 3] * b[j] + a[i * 3 + 1] * b[3 + j] + a[i * 3 + 2] * b[6 + j]
  return o
}

function shader(gl: WebGL2RenderingContext, type: number, source: string) {
  const s = gl.createShader(type)!
  gl.shaderSource(s, source)
  gl.compileShader(s)
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) ?? 'shader')
  return s
}

export async function createOrb(canvas: HTMLCanvasElement): Promise<Orb> {
  const gl = canvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false })
  if (!gl) throw new Error('WebGL2 없음')
  const maze = new Image()
  maze.src = mazeUrl
  await maze.decode()

  const program = gl.createProgram()
  gl.attachShader(program, shader(gl, gl.VERTEX_SHADER, VERTEX))
  gl.attachShader(program, shader(gl, gl.FRAGMENT_SHADER, FRAGMENT))
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program) ?? 'link')
  gl.useProgram(program)
  gl.bindVertexArray(gl.createVertexArray())
  const at = (name: string) => gl.getUniformLocation(program, name)
  const u = { R: at('R'), T: at('T'), Q: at('Q'), RO: at('RO'), H: at('H'), B: at('B'), K: at('K'), uX: at('uX'), uPY: at('uPY') }

  gl.bindTexture(gl.TEXTURE_2D, gl.createTexture())
  gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE)
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, maze)
  gl.generateMipmap(gl.TEXTURE_2D)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)

  const balls = new Float32Array(COUNT * 4), kinds = new Float32Array(COUNT)
  return {
    draw(t, dissolve, drop, spread, mx, my, quality) {
      const scale = Math.min(Math.max((window.devicePixelRatio || 1) * 1.2, 1.6), 2) * quality
      const w = Math.min(Math.round(canvas.clientWidth * scale), 1900), h = Math.min(Math.round(canvas.clientHeight * scale), 1900)
      if (!w || !h) return
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h }
      gl.viewport(0, 0, w, h)
      ORBITERS.forEach(([radius, size, orbit, speed, start, kind], i) => {
        const a = start + t * speed, [right, up] = ORBITS[orbit], r = size * (1 + spread * .1), c = Math.cos(a) * r, s = Math.sin(a) * r
        balls.set([right[0] * c + up[0] * s, .30 + right[1] * c + up[1] * s + Math.sin(t * .8 + i) * .02, right[2] * c + up[2] * s, radius * (1 - spread) + .0001], i * 4)
        kinds[i] = kind
      })
      FLOOR_BALLS.forEach(([x, y, z, radius, kind], n) => {
        const i = ORBITERS.length + n
        balls.set([x * (1 + spread * .18), y - drop * .4, z, radius * (1 - spread) + .0001], i * 4)
        kinds[i] = kind
      })
      const y = t * .13 + mx * .35, z = .30 + Math.sin(t * .35) * .03, x = -.16 + my * .12
      const cy = Math.cos(y), sy = Math.sin(y), cz = Math.cos(z), sz = Math.sin(z), cx = Math.cos(x), sx = Math.sin(x)
      const turn = multiply([cy, 0, sy, 0, 1, 0, -sy, 0, cy], multiply([1, 0, 0, 0, cx, -sx, 0, sx, cx], [cz, -sz, 0, sz, cz, 0, 0, 0, 1]))
      gl.uniformMatrix3fv(u.Q, true, turn)
      gl.uniform2f(u.R, w, h)
      gl.uniform1f(u.T, t)
      gl.uniform3f(u.RO, mx * .55, 1.05 - my * .35, 7.3)
      gl.uniform1i(u.H, 0)
      gl.uniform1f(u.uX, dissolve)
      gl.uniform1f(u.uPY, drop)
      gl.uniform4fv(u.B, balls)
      gl.uniform1fv(u.K, kinds)
      gl.drawArrays(gl.TRIANGLES, 0, 3)
    },
    stop() { gl.getExtension('WEBGL_lose_context')?.loseContext() },
  }
}
