// 첫 화면 스크롤 장면의 화면 카드: 알갱이 → 화면 네 장 → 워크플로 → 조각이 모여 홈 화면(WebGL2, 외부 라이브러리 없음).
// 움직임의 순서는 hero-scroll.ts 가 정한다. 화면 그림(images/screen-*.jpg)은 실제 화면을 찍은 것이라 화면이 크게 바뀌면 다시 찍는다.
import agentsUrl from './images/screen-agents.jpg'
import approvalsUrl from './images/screen-approvals.jpg'
import chatUrl from './images/screen-chat.jpg'
import homeUrl from './images/screen-home.jpg'
import workflowUrl from './images/screen-workflow.jpg'

export type ScreensFrame = {
  p: number // 카드 장면의 진행(0~1)
  time: number
  form: number // 알갱이가 첫 화면 네 장으로 모인 정도(0~1)
  burst: number // 공에서 나온 알갱이의 진행(0~1)
  origin: [number, number, number, number] // 알갱이가 출발하는 공의 위치와 반지름
  lift: number // 화면을 위로 올리는 정도(아래 설명 글 자리)
  fadeMirror: number // 바닥에 비친 그림이 사라진 정도(0~1)
  mouseX: number
  mouseY: number
}
export type Screens = { draw(frame: ScreensFrame): void; stop(): void }

// 화면 높이 전체가 장면 좌표로 얼마인지(공의 위치를 옮겨 적을 때 쓴다)
export const VIEW_HEIGHT = 2 * Math.tan(.28) * 6.2

type Mat = Float32Array
type Rect = [number, number, number, number]
type Name = 'home' | 'agents' | 'chat' | 'approvals' | 'workflow'
type Box = {
  M: Mat; x?: number; y?: number; w: number; h: number; z?: number; r?: number; al?: number; d?: number; inv?: boolean; lit?: number
  soft?: number; col?: number[]; tex?: WebGLTexture; uv?: Rect; holes?: Rect[] | null
}

const SOURCES: Record<Name, string> = { home: homeUrl, agents: agentsUrl, chat: chatUrl, approvals: approvalsUrl, workflow: workflowUrl }

// 화면에서 따로 떠오르는 조각의 자리: [왼쪽, 위, 너비, 높이] 비율
const PIECES: Record<'home' | 'agents' | 'workflow', Rect[]> = {
  home: [[0, 0, 0.16667, 1], [0.16667, 0, 0.83333, 0.06333], [0.44444, 0.12444, 0.27778, 0.09333], [0.33403, 0.24667, 0.49861, 0.15111], [0.36806, 0.42444, 0.43889, 0.05556], [0.33403, 0.52, 0.49861, 0.03556], [0.33403, 0.56444, 0.15972, 0.29444], [0.50347, 0.56444, 0.15972, 0.29444], [0.67292, 0.56444, 0.15972, 0.29444]],
  agents: [[0.18889, 0.30321, 0.25556, 0.25165], [0.45556, 0.30321, 0.25556, 0.25165], [0.72222, 0.30321, 0.25556, 0.25165], [0.18889, 0.57264, 0.25556, 0.25165]],
  workflow: [[0.38611, 0.50435, 0.07014, 0.05204], [0.48431, 0.50435, 0.07014, 0.05204], [0.5825, 0.50435, 0.07014, 0.08403], [0.68069, 0.44824, 0.07014, 0.08403], [0.77889, 0.44824, 0.07014, 0.05204], [0.68069, 0.58291, 0.07014, 0.05204], [0.87708, 0.50435, 0.07014, 0.05204]],
}
const PAGE_BG = [.9608, .9647, .9725] // 조각이 떠난 자리를 메우는 화면 바탕색

// ---------- 행렬 ----------
function mul(a: Mat, b: Mat): Mat {
  const o = new Float32Array(16)
  for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) for (let k = 0; k < 4; k++) o[i * 4 + j] += a[k * 4 + j] * b[i * 4 + k]
  return o
}
const chain = (...m: Mat[]) => m.reduce(mul)
const move = (x: number, y: number, z: number) => new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1])
const zoom = (s: number) => new Float32Array([s, 0, 0, 0, 0, s, 0, 0, 0, 0, s, 0, 0, 0, 0, 1])
function rotX(a: number) { const c = Math.cos(a), s = Math.sin(a); return new Float32Array([1, 0, 0, 0, 0, c, s, 0, 0, -s, c, 0, 0, 0, 0, 1]) }
function rotY(a: number) { const c = Math.cos(a), s = Math.sin(a); return new Float32Array([c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0, 0, 0, 1]) }
function rotZ(a: number) { const c = Math.cos(a), s = Math.sin(a); return new Float32Array([c, s, 0, 0, -s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]) }
function perspective(fov: number, aspect: number, near: number, far: number, lift: number) {
  const t = 1 / Math.tan(fov / 2)
  return new Float32Array([t / aspect, 0, 0, 0, 0, t, 0, 0, 0, -lift, (far + near) / (near - far), -1, 0, 0, 2 * far * near / (near - far), 0])
}

const clamp = (x: number, a: number, b: number) => (x < a ? a : x > b ? b : x)
const seg = (p: number, a: number, b: number) => clamp((p - a) / (b - a), 0, 1)
function ease(x: number) { x = clamp(x, 0, 1); return x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2 }
function easeOut(x: number) { x = clamp(x, 0, 1); return 1 - Math.pow(1 - x, 4) }

// ---------- 셰이더 ----------
const NOISE = `float h2(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}
float vn(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(h2(i),h2(i+vec2(1,0)),f.x),mix(h2(i+vec2(0,1)),h2(i+vec2(1,1)),f.x),f.y);}
float dn(vec2 u){return .6*(u.x*.62+u.y*.38)+.16*vn(u*vec2(26.,16.))+.24*h2(floor(u*vec2(440.,275.)));}`
const BOX_VERTEX = `#version 300 es
in vec2 a;uniform mat4 uVP,uM;uniform vec4 uBox;uniform float uZ,uGrow,uMir,uFloor;out vec2 q;out float hy;
void main(){q=(a-.5)*(uBox.zw+2.*uGrow);vec4 w=uM*vec4(uBox.xy+q,uZ,1.);hy=w.y-uFloor;if(uMir>.5)w.y=2.*uFloor-w.y;gl_Position=uVP*w;}`
const BOX_FRAGMENT = `#version 300 es
precision highp float;in vec2 q;in float hy;out vec4 o;uniform sampler2D uT;uniform vec4 uBox,uUV,uCol;uniform float uR,uSoft,uAl,uD,uMir,uSheen,uGloss,uLit,uInv;uniform int uMode,uN;uniform vec4 uH[12];uniform vec3 uBg;
${NOISE}
float box(vec2 p,vec2 b,float r){vec2 d=abs(p)-b+r;return length(max(d,0.))+min(max(d.x,d.y),0.)-r;}
void main(){float d=box(q,uBox.zw*.5,uR);float al;
if(uMode==2){al=1.-smoothstep(-uSoft,uSoft,d);o=vec4(uCol.rgb*uCol.a,uCol.a)*al*al*uAl;}
else{float aa=fwidth(d);al=1.-smoothstep(-aa,aa*.4,d);vec2 l=q/uBox.zw+.5;l.y=1.-l.y;vec2 u=uUV.xy+l*uUV.zw;vec3 c;
if(uMode==1)c=uCol.rgb;else{c=texture(uT,u,-.6).rgb;for(int i=0;i<uN;i++){vec4 h=uH[i];if(u.x>h.x&&u.x<h.x+h.z&&u.y>h.y&&u.y<h.y+h.w)c=i==0&&uCol.a>0.5?uCol.rgb:uBg;}
float s=u.x*.8+u.y*.6-uSheen;c=c*uLit*mix(1.,.80+.12*(1.-u.y),uGloss)+vec3(.95,.9,1.)*.13*uGloss*exp(-s*s*22.);c+=vec3(.35,.2,.6)*(1.-smoothstep(0.,.014,-d))*.5;}
vec3 g=vec3(0.);if(uD>0.){float n=dn(u);if(uInv>.5)n=1.-n;if(n<uD)discard;float e=1.-smoothstep(0.,.05,n-uD);c=mix(c,vec3(.72,.42,1.),e*.9);g=vec3(.8,.4,1.)*e*.5;}
al*=uAl;o=vec4(c*al+g*al,al);}
if(uMir>.5){float f=1.-smoothstep(0.,1.15,hy);o*=.17*f*f*(2.-uMir);}}`
const DOT_VERTEX = `#version 300 es
in vec3 a;uniform mat4 uVP,uA,uB;uniform vec2 uS;uniform float uE,uT0,uPx,uSph;uniform vec4 uC;uniform sampler2D uTA,uTB;out vec4 c;
${NOISE}
void main(){vec2 l=vec2(a.x-.5,.5-a.y)*uS;vec4 pa=uA*vec4(l,.01,1.),pb=uB*vec4(l,.01,1.);float n=dn(a.xy);float st=n*.5,en=st+.5;if(uSph>.5){float y=1.-2.*a.y,r=sqrt(max(0.,1.-y*y)),g=a.x*6.2832;pa=vec4(uC.xyz+vec3(cos(g)*r,y,sin(g)*r)*uC.w,1.);st=(.72*a.y+.28*fract(a.z*17.))*.52;en=.62+.38*n;}float t=clamp((uE-st)/(en-st),0.,1.);float m=t*t*(3.-2.*t);float bp=sin(3.14159*t);
vec3 w=mix(pa.xyz,pb.xyz,m);float an=a.z*6.283+uT0*.35;vec3 dir=vec3(cos(an)*(.5+n),.55+sin(an*1.7)*.8,sin(an)*(.6+n));
w+=dir*bp*(.16+1.05*a.z*a.z);w.xz+=vec2(sin(w.y*2.6+uT0*.7),cos(w.x*2.2+uT0*.6))*.14*bp;gl_Position=uVP*vec4(w,1.);
vec3 k=mix(texture(uTA,a.xy).rgb,texture(uTB,a.xy).rgb,step(.5,t));vec3 hot=mix(vec3(.55,.36,1.),vec3(1.,.45,.86),fract(a.z*7.));c=vec4(mix(hot,k,.24)*.9,smoothstep(0.,.16,t)*(1.-smoothstep(.84,1.,t))*(.45+.55*fract(a.z*13.)));
gl_PointSize=uPx*(.7+1.7*a.z*a.z)/gl_Position.w;}`
const DOT_FRAGMENT = `#version 300 es
precision highp float;in vec4 c;out vec4 o;void main(){float r=length(gl_PointCoord-.5)*2.;float g=exp(-r*r*4.)*(1.-smoothstep(.8,1.,r));o=vec4(c.rgb*c.a*g,0.);}`

function link(gl: WebGL2RenderingContext, vertex: string, fragment: string) {
  const p = gl.createProgram()
  for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]] as const) {
    const s = gl.createShader(type)!
    gl.shaderSource(s, source)
    gl.compileShader(s)
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) ?? 'shader')
    gl.attachShader(p, s)
  }
  gl.bindAttribLocation(p, 0, 'a')
  gl.linkProgram(p)
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) ?? 'link')
  const u: Record<string, WebGLUniformLocation | null> = {}
  for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) {
    const name = gl.getActiveUniform(p, i)!.name.replace('[0]', '')
    u[name] = gl.getUniformLocation(p, name)
  }
  return { p, u }
}

// ---------- 장면 ----------
const W = 3.2, H = 2 // 화면 한 장의 크기
// 카드의 자세: [진행, x축 회전, y축 회전, z축 회전, x, y, z]
const KEYS = [
  [0, -.96, 0, .66, 0, .10, -1.1], [.17, -.90, 0, .46, .02, .46, -.55], [.30, -.86, 0, .16, 0, .24, -.3], [.43, -.84, 0, -.16, 0, .10, -.3],
  [.60, -.80, 0, -.46, 0, .12, .25], [.70, -.60, 0, -.26, 0, .10, .1], [.86, 0, 0, 0, 0, .12, .95], [1, 0, 0, 0, 0, .12, .95],
]
function pose(p: number) { // 자세 사이를 부드러운 곡선으로 잇는다
  const last = KEYS.length - 1
  let i = 0
  while (i < last - 1 && p > KEYS[i + 1][0]) i++
  const a = KEYS[i], b = KEYS[i + 1], before = KEYS[Math.max(0, i - 1)], after = KEYS[Math.min(last, i + 2)], dt = b[0] - a[0], t = seg(p, a[0], b[0])
  const t2 = t * t, t3 = t2 * t
  return [1, 2, 3, 4, 5, 6].map((j) => {
    let m0 = i ? (b[j] - before[j]) / (b[0] - before[0]) : 0, m1 = i < last - 1 ? (after[j] - a[j]) / (after[0] - a[0]) : 0
    if (b[j] === after[j] && i >= last - 2) m1 = 0
    if (a[j] === b[j] && i >= last - 1) m0 = m1 = 0
    return (2 * t3 - 3 * t2 + 1) * a[j] + (t3 - 2 * t2 + t) * dt * m0 + (-2 * t3 + 3 * t2) * b[j] + (t3 - t2) * dt * m1
  })
}
const place = (r: Rect) => ({ x: (r[0] + r[2] / 2 - .5) * W, y: (.5 - r[1] - r[3] / 2) * H, w: r[2] * W, h: r[3] * H })

async function load(gl: WebGL2RenderingContext, url: string) {
  const image = new Image()
  image.src = url
  await image.decode()
  const texture = gl.createTexture()
  gl.bindTexture(gl.TEXTURE_2D, texture)
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image)
  gl.generateMipmap(gl.TEXTURE_2D)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
  const sharp = gl.getExtension('EXT_texture_filter_anisotropic')
  if (sharp) gl.texParameterf(gl.TEXTURE_2D, sharp.TEXTURE_MAX_ANISOTROPY_EXT, 8)
  return texture
}

export async function createScreens(canvas: HTMLCanvasElement, calm: boolean): Promise<Screens> {
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: true, premultipliedAlpha: true })
  if (!gl) throw new Error('WebGL2 없음')
  const boxes = link(gl, BOX_VERTEX, BOX_FRAGMENT), dots = link(gl, DOT_VERTEX, DOT_FRAGMENT)
  const buffer = (data: Float32Array<ArrayBuffer>, size: number) => {
    const v = gl.createVertexArray()
    gl.bindVertexArray(v)
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW)
    gl.enableVertexAttribArray(0)
    gl.vertexAttribPointer(0, size, gl.FLOAT, false, 0, 0)
    return v
  }
  const quad = buffer(new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), 2)
  const phone = Math.min(screen.width, screen.height) < 700, cols = phone ? 130 : 220, rows = phone ? 82 : 138
  const points = new Float32Array(cols * rows * 3)
  let seed = 7
  const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 }
  for (let y = 0, k = 0; y < rows; y++) for (let x = 0; x < cols; x++) { points[k++] = (x + random()) / cols; points[k++] = (y + random()) / rows; points[k++] = random() }
  const cloud = buffer(points, 3)
  const names = Object.keys(SOURCES) as Name[]
  const tex = Object.fromEntries(await Promise.all(names.map(async (n) => [n, await load(gl, SOURCES[n])]))) as Record<Name, WebGLTexture>

  let view: Mat = zoom(1), fit = 1, pixels = 1, mirror = 0, sheen = 0, gloss = 1, floor = -1.34
  let f: ScreensFrame

  function rect(o: Box) {
    const u = boxes.u, c = o.col ?? [0, 0, 0, 0], uv = o.uv ?? [0, 0, 1, 1], holes = o.holes ?? []
    gl!.uniformMatrix4fv(u.uVP, false, view)
    gl!.uniformMatrix4fv(u.uM, false, o.M)
    gl!.uniform4f(u.uBox, o.x ?? 0, o.y ?? 0, o.w, o.h)
    gl!.uniform1f(u.uZ, o.z ?? 0)
    gl!.uniform1f(u.uR, o.r ?? .05)
    gl!.uniform1f(u.uMir, mirror)
    gl!.uniform1f(u.uFloor, floor)
    gl!.uniform1f(u.uAl, o.al ?? 1)
    gl!.uniform1f(u.uD, o.d ?? 0)
    gl!.uniform1f(u.uGrow, o.soft ?? 0)
    gl!.uniform1f(u.uSoft, o.soft ?? 0)
    gl!.uniform1f(u.uSheen, sheen)
    gl!.uniform1f(u.uGloss, gloss)
    gl!.uniform1f(u.uInv, o.inv ? 1 : 0)
    gl!.uniform1f(u.uLit, o.lit ?? 1)
    gl!.uniform1i(u.uMode, o.soft ? 2 : o.tex ? 0 : 1)
    gl!.uniform4f(u.uUV, uv[0], uv[1], uv[2], uv[3])
    gl!.uniform4f(u.uCol, c[0], c[1], c[2], c[3])
    gl!.uniform1i(u.uN, holes.length)
    if (holes.length) {
      const flat = new Float32Array(48)
      holes.forEach((h, i) => flat.set(h, i * 4))
      gl!.uniform4fv(u.uH, flat)
      gl!.uniform3f(u.uBg, PAGE_BG[0], PAGE_BG[1], PAGE_BG[2])
    }
    if (o.tex) { gl!.activeTexture(gl!.TEXTURE0); gl!.bindTexture(gl!.TEXTURE_2D, o.tex); gl!.uniform1i(u.uT, 0) }
    gl!.drawArrays(gl!.TRIANGLE_STRIP, 0, 4)
  }

  // 두께가 있는 화면 한 장
  function plate(M: Mat, texture: WebGLTexture, z: number, o: Partial<Box>) {
    const al = o.al ?? 1
    if (al <= 0) return
    if (!o.d && !mirror && al === 1) for (let i = 5; i > 0; i--) rect({ M, w: W, h: H, z: z - i * .0085, r: .075, col: [.42 - .03 * i, .33 - .03 * i, .72 - .05 * i, 0], al })
    rect({ M, w: W, h: H, z, r: .075, tex: texture, al, d: o.d, inv: o.inv, holes: o.holes, lit: o.lit })
  }

  // 화면 위로 떠오르는 조각들
  function lifted(M: Mat, name: 'agents' | 'workflow', amount: number, r = .026) {
    PIECES[name].forEach((piece, i) => {
      const q = place(piece), a = ease(clamp(amount * 1.5 - i * .06, 0, 1)), h = a * (.17 + (i % 3) * .07)
      if (!mirror) rect({ M, x: q.x + h * .10, y: q.y - h * .16, w: q.w, h: q.h, z: .004, r: .03, soft: .02 + h * (q.w < .4 ? .13 : .3), col: [.12, .05, .32, (q.w < .4 ? .34 : .42) * a] })
      rect({ M, x: q.x, y: q.y, w: q.w * (1 + a * .05), h: q.h * (1 + a * .05), z: .006 + h, r, tex: tex[name], uv: piece })
    })
  }

  function scene(): Mat {
    const { p, time, form } = f, k = pose(p), still = calm ? 0 : 1, flat = seg(p, .72, .86)
    const M = chain(move(k[3], k[4] + Math.sin(time * .9) * .03 * still, k[5]), zoom(fit), rotY(k[1] + f.mouseX * .10), rotX(k[0] + f.mouseY * .07), rotZ(k[2] + Math.sin(time * .5) * .018 * still * (1 - flat)))
    gl!.useProgram(boxes.p)
    gl!.bindVertexArray(quad)
    floor = -1.34 + .29 * ease(seg(p, .74, .88))
    gloss = 1 - ease(seg(p, .76, .88))
    // 1막: 화면 네 장이 겹겹이 벌어진다
    if (p < .45) {
      if (form <= 0) return M
      const leave = seg(p, .335, .45), entering = form < 1, d = (entering ? 1 - form : leave) * 1.05
      const gap = .05 + ease(seg(p, .02, .17)) * (1 - ease(seg(p, .255, .345))) * .30, up = ease(seg(p, .10, .22)) * (1 - ease(seg(p, .26, .335)))
      const al = leave >= 1 ? 0 : 1
      ;(['workflow', 'approvals', 'chat'] as const).forEach((n, i) => {
        const back = 3 - i
        if (!mirror) rect({ M, w: W, h: H, z: -back * gap - .06, r: .1, soft: .2, col: [.02, 0, .1, .55], al: entering ? 0 : 1 - leave })
        plate(M, tex[n], -back * gap, { d, inv: entering, lit: 1 - .09 * back, al })
      })
      plate(M, tex.agents, 0, { d, inv: entering, holes: up > 0 ? PIECES.agents : null })
      if (up > 0) lifted(M, 'agents', up)
    }
    // 2막: 알갱이가 다시 모여 워크플로 화면이 된다
    if (p > .42 && p < .78) {
      const join = seg(p, .43, .54), up = ease(seg(p, .545, .62)) * (1 - ease(seg(p, .65, .71)))
      plate(M, tex.workflow, 0, { d: (1 - join) * 1.05, inv: true, al: join > 0 ? 1 : 0, holes: up > 0 ? PIECES.workflow : null })
      if (up > 0) lifted(M, 'workflow', up, .012)
    }
    // 3막: 조각이 날아와 홈 화면으로 맞춰진다
    if (p > .66) {
      const on = seg(p, .68, .78), flying = p < .925
      if (on > 0) plate(M, tex.home, .002, { al: ease(on), holes: flying ? PIECES.home : null })
      if (flying) {
        PIECES.home.map((r, i) => ({ r, i, e: easeOut(seg(p, .645 + i * .011, .80 + i * .0125)) })).sort((a, b) => b.e - a.e).forEach(({ r, i, e }) => {
          if (e <= 0) return
          const q = place(r), far = 1 - e, a = i * 2.399 + .6, R = far * (3.1 + (i % 3) * .8), al = clamp(e * 5, 0, 1)
          const x = q.x + Math.cos(a) * R * 1.25, y = q.y + Math.sin(a) * R * .72, z = .004 + far * (1.1 + (i % 4) * .45) * (i % 2 ? 1 : -.35)
          const L = chain(M, move(x, y, z), rotX(far * Math.sin(a * 3) * 1.5), rotY(far * Math.cos(a * 2) * 1.7), rotZ(far * Math.sin(a) * .9))
          if (!mirror && z > .02 && far < .4) rect({ M, x, y: y - z * .2, w: q.w, h: q.h, z: .002, r: .03, soft: .05 + z * .3, col: [.12, .05, .32, .2 * (1 - far / .4)] })
          if (far > .002) for (let s = 3; s > 0; s--) rect({ M: L, w: q.w, h: q.h, z: -s * .007 * Math.min(1, far * 8), r: .022 * Math.min(1, far * 8), col: [.45, .36, .75, 0], al })
          rect({ M: L, w: q.w, h: q.h, z: 0, r: .026 * Math.min(1, far * 8), tex: tex.home, uv: r, al })
        })
      }
    }
    return M
  }

  function particles(M: Mat) {
    const fromOrb = f.burst > 0 && f.burst < 1, e = fromOrb ? f.burst : seg(f.p, .335, .535), u = dots.u
    if (e <= 0 || e >= 1) return
    gl!.useProgram(dots.p)
    gl!.bindVertexArray(cloud)
    gl!.uniformMatrix4fv(u.uVP, false, view)
    gl!.uniformMatrix4fv(u.uA, false, M)
    gl!.uniformMatrix4fv(u.uB, false, M)
    gl!.uniform2f(u.uS, W, H)
    gl!.uniform1f(u.uE, e)
    gl!.uniform1f(u.uSph, fromOrb ? 1 : 0)
    gl!.uniform4fv(u.uC, f.origin)
    gl!.uniform1f(u.uT0, f.p * 14)
    gl!.uniform1f(u.uPx, pixels * (phone ? .062 : .05) * fit)
    gl!.activeTexture(gl!.TEXTURE0)
    gl!.bindTexture(gl!.TEXTURE_2D, tex.agents)
    gl!.uniform1i(u.uTA, 0)
    gl!.activeTexture(gl!.TEXTURE1)
    gl!.bindTexture(gl!.TEXTURE_2D, tex.workflow)
    gl!.uniform1i(u.uTB, fromOrb ? 0 : 1)
    gl!.activeTexture(gl!.TEXTURE0)
    gl!.drawArrays(gl!.POINTS, 0, cols * rows)
  }

  return {
    draw(frame) {
      f = frame
      const dpr = Math.min(window.devicePixelRatio || 1, 2), w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr)
      if (!w || !h) return
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h }
      const aspect = w / h
      pixels = h
      fit = clamp(aspect / (1.22 + .33 * clamp((aspect - .5) / 1.05, 0, 1)), .3, 1)
      view = mul(perspective(.56, aspect, .1, 40, f.lift), move(0, 0, -6.2))
      sheen = ((f.p * 2.6 + f.time * .05) % 1) * 2.4 - .5
      gl.viewport(0, 0, w, h)
      gl.clearColor(0, 0, 0, 0)
      gl.clear(gl.COLOR_BUFFER_BIT)
      gl.enable(gl.BLEND)
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA)
      mirror = 1 + f.fadeMirror // 바닥에 비친 그림 먼저
      scene()
      mirror = 0
      particles(scene())
    },
    stop() { gl.getExtension('WEBGL_lose_context')?.loseContext() },
  }
}
