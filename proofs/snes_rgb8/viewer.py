"""Standalone inspector for an exact synthetic HoloIO frame proof."""

from base64 import b64encode
from hashlib import sha256
from re import fullmatch
from string import Template


def render(frame: bytes, report: dict) -> str:
    """Embed only the verified RGB bytes and public fields from a passing run."""
    if len(frame) != 256 * 224 * 3 or sha256(frame).hexdigest() != report["sha256"]:
        raise ValueError("frame length or SHA-256 mismatch")
    if not fullmatch("[0-9a-f]{64}", report["checkpoint"]):
        raise ValueError("invalid checkpoint digest")
    counts = ("hits", "trials", "unique_pairs", "queries")
    if any(type(report[k]) is not int or report[k] <= 0 for k in counts):
        raise ValueError("missing measurements")
    if report["hits"] != report["trials"] or report["unique_pairs"] > 65536:
        raise ValueError("inconsistent proof")
    x, y, w, h = report["box"]
    if (type(x) is not int or type(y) is not int or (w, h) != (8, 8)
            or not (0 <= x <= 248 and 0 <= y <= 216)):
        raise ValueError("invalid sprite bounds")
    stress = report['stress']
    uncached = report['mlx_uncached_sha256'] == report['sha256']
    next_bytes = report['adjacent_next_byte']
    if (next_bytes['crop_sha256'] != report['query_crop_sha256']
            or next_bytes['exact'] != 4 * stress['adjacent_total']):
        raise ValueError('incomplete adjacent read')
    return PAGE.substitute(
        sweep='MLX also decoded all 86,016 pairs without reuse.' if uncached else 'Repeated prompts share one decode.',
        adjacent=int(stress['adjacent_exact']), total=int(stress['adjacent_total']),
        rotated=int(next_bytes['exact']),
        crop_result='matched' if stress['adjacent_crop_exact'] else 'failed',
        payload=b64encode(frame).decode("ascii"), digest=report["sha256"],
        model=report["checkpoint"], left=x, top=y,
        **{k: f"{report[k]:,}" for k in counts},
    )


PAGE = Template("""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<title>HoloIO | SNES frame proof</title>
<style>
*{box-sizing:border-box}
:root{color-scheme:dark;--ink:#f5f7fc;--muted:#acb9cf;--line:#2b384b;--gold:#ffe076;--panel:#141e2d}
body{margin:0 auto;padding:0 22px 30px;max-width:1024px;background:#0b111c;color:var(--ink);font:15px/1.45 system-ui,sans-serif}
header,.row,.title,figcaption{display:flex;align-items:center;justify-content:space-between;gap:12px}
header{border-bottom:1px solid var(--line);padding:18px 0}
.brand{display:flex;align-items:center;gap:10px;font-size:18px;letter-spacing:-.04em}
.mark{width:6px;height:6px;background:var(--gold);box-shadow:0 -7px var(--gold),0 7px var(--gold),7px 0 var(--gold),-7px 0 var(--gold);margin:0 8px}
small,figcaption,th,.hint{font-size:13px;color:var(--muted);font-weight:500}
.title{padding:23px 0}
h1,h2,p,figure{margin:0}
h1{font-size:clamp(26px,4.5vw,44px);letter-spacing:-.05em;line-height:1.15}
h1 span,.gold{color:var(--gold)}
h2{font-size:16px;letter-spacing:-.02em}
a{display:inline-flex;align-items:center;justify-content:center;gap:9px;border-radius:8px;padding:12px 18px;background:var(--gold);color:#151924;text-decoration:none;font-weight:700}
a:hover{filter:brightness(1.1)}
:focus-visible{outline:3px solid var(--gold);outline-offset:4px}
.pane{display:grid;grid-template-columns:1.27fr 1fr;gap:20px}
figcaption{margin-bottom:10px}
canvas{display:block;image-rendering:pixelated}
#frame{width:100%;cursor:crosshair;touch-action:manipulation}
.screen{position:relative;overflow:hidden;outline:1px solid var(--line)}
.screen:focus-within{outline:2px solid var(--gold)}
#cursor{position:absolute;width:4.296875%;height:4.910714%;transform:translate(-50%,-50%);outline:1px solid #fff;box-shadow:0 0 0 2px #0009;pointer-events:none}
.hint{padding-top:8px}
aside{background:var(--panel);padding:20px;border:1px solid var(--line);border-radius:12px;display:flex;flex-direction:column;justify-content:space-between;gap:18px}
.mono,td,output,code,.tag{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-variant-numeric:tabular-nums}
.tag{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--gold)}
.zoom{display:flex;align-items:center;gap:clamp(14px,3vw,30px)}
#crop{width:48%;aspect-ratio:1;outline:1px solid var(--line)}
output{font-size:clamp(17px,2.2vw,21px);line-height:1.65;white-space:nowrap}
#chip{width:17px;height:17px;display:inline-block;vertical-align:middle;border:1px solid #fff6}
table{width:100%;text-align:right;border-collapse:collapse;font-size:15px}
th,td{border-bottom:1px solid var(--line);padding:7px 2px}
th:first-child,td:first-child{text-align:left}
td:first-child{color:var(--gold)}
.facts{margin:22px 0;display:grid;grid-template-columns:repeat(3,1fr);gap:20px;border-block:1px solid var(--line);padding:19px 0}
.facts p{font-size:14px;color:var(--muted);margin-top:5px}
footer{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:7px 15px}
code{overflow-wrap:anywhere;font-size:13px}
@media(max-width:760px){
body{padding-inline:16px;max-width:560px}
.pane,.facts,footer{grid-template-columns:1fr}
.title{align-items:stretch;flex-direction:column;padding:17px 0}
.facts{gap:14px}
aside{padding:16px;gap:12px}
#crop{width:40%}
footer{gap:3px}
code{margin-bottom:8px}
}
</style>
<header><b class="brand"><span class="mark"></span>HoloIO</b><small>SNES frame proof</small></header>
<main>
<div class="title">
  <h1><span>172,032</span> bytes matched</h1>
  <a id="download" download="holoio-256x224.rgb" href="data:application/octet-stream;base64,$payload">
    <svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M9 1v10M4 7l5 5 5-5M2 12v4h14v-4"/></svg>
    Download .rgb
  </a>
</div>
<div class="pane">
  <figure>
    <figcaption><h2 class="gold">Synthetic frame</h2><span class="mono">256 × 224 · RGB8</span></figcaption>
    <div class="screen">
      <canvas id="frame" width="256" height="224" tabindex="0" aria-label="Inspect synthetic RGB frame with arrow keys" aria-describedby="help"></canvas>
      <div id="cursor"></div>
    </div>
    <p class="hint" id="help">Point, tap or use arrow keys to inspect a pixel.</p>
  </figure>
  <aside>
    <div class="row"><h2>Pixel readback</h2><span class="tag">11 × 11 crop</span></div>
    <div class="zoom">
      <canvas id="crop" width="220" height="220" aria-label="Magnified pixel neighborhood"></canvas>
      <output id="pixel" aria-atomic="true"><span id="xy"></span><br><span id="chip"></span> <span id="hex"></span></output>
    </div>
    <table aria-label="Color channels in the raw byte stream">
      <thead><tr><th>RGB</th><th>Value</th><th>Offset</th><th>Chunk</th><th>Slot</th></tr></thead>
      <tbody id="rgb"></tbody>
    </table>
    <small>Row-major RGB8 · 768 bytes per row<br>Two bytes per chunk · All indices start at 0</small>
  </aside>
</div>
<section class="facts" aria-label="Proof methods">
  <div><h2>HoloIO-1 · T_ECHO</h2><p>NumPy reused $unique_pairs distinct prompts for 86,016 pairs. $sweep</p></div>
  <div><h2>T_CTX · $rotated/$rotated adjacent bytes</h2><p>One token per rotated prompt recovered the crop. Four-byte generation scored $queries/$queries on separated keys and $adjacent/$total on neighbors. Its adjacent crop $crop_result.</p></div>
  <div><h2>$hits/$trials held-out hits</h2><p>A fitted filter located the 8 × 8 sprite at ($left, $top) in the decoded frame. Host code supplied addresses and crop bounds.</p></div>
</section>
</main>
<footer>
  <small>Frame SHA-256</small><code>$digest</code>
  <small>Weights SHA-256</small><code>$model</code>
</footer>
<script>
const el=id=>document.getElementById(id);
const bytes=Uint8Array.from(atob(el('download').href.split(',')[1]),c=>c.charCodeAt(0));
const frame=el('frame'), ctx=frame.getContext('2d'), zoom=el('crop').getContext('2d');
const image=ctx.createImageData(256,224);
for(let i=0,j=0;i<bytes.length;i+=3,j+=4){
  image.data.set(bytes.subarray(i,i+3),j);
  image.data[j+3]=255;
}
ctx.putImageData(image,0,0);
zoom.imageSmoothingEnabled=false;
const cells=Array.from('RGB',channel=>{
  const row=el('rgb').insertRow();
  row.insertCell().textContent=channel;
  return Array.from({length:4},()=>row.insertCell());
});
let x,y;
function select(px,py){
  x=Math.max(0,Math.min(255,px));
  y=Math.max(0,Math.min(223,py));
  const start=3*(y*256+x);
  const hex='#'+Array.from(bytes.subarray(start,start+3),b=>b.toString(16).padStart(2,'0')).join('').toUpperCase();
  el('xy').textContent='X '+x+'  Y '+y;
  el('hex').textContent=el('chip').style.background=hex;
  el('cursor').style.left=(x+.5)/256*100+'%';
  el('cursor').style.top=(y+.5)/224*100+'%';
  cells.forEach((row,i)=>{
    const n=start+i;
    [bytes[n],n,Math.floor(n/2),n%2].forEach((v,k)=>row[k].textContent=v);
  });
  zoom.fillStyle='#303c4e';
  zoom.fillRect(0,0,220,220);
  zoom.drawImage(frame,x-5,y-5,11,11,0,0,220,220);
  zoom.lineWidth=2;
  zoom.strokeStyle='#080c13';
  zoom.strokeRect(98,98,24,24);
  zoom.strokeStyle='#fff';
  zoom.strokeRect(100,100,20,20);
}
function point(e){
  const b=frame.getBoundingClientRect();
  select(Math.floor((e.clientX-b.left)*256/b.width),Math.floor((e.clientY-b.top)*224/b.height));
}
frame.onpointerdown=e=>{frame.focus({preventScroll:true});point(e)};
frame.onpointermove=point;
frame.onkeydown=e=>{
  const step={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
  if(step){e.preventDefault();select(x+step[0],y+step[1])}
};
select(127,111);
</script>
</html>
""")
