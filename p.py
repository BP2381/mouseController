from flask import Flask, render_template_string, request
from pynput.mouse import Controller, Button
from queue import Queue, Empty
from threading import Thread
import time

app = Flask(__name__)
mouse = Controller()

# command queue so UI stays snappy
command_queue = Queue(maxsize=400)

HTML = r"""
<!doctype html>
<html>
<head>
<meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0,user-scalable=no">
<title>Pro Touchpad - Bottom Buttons</title>
<style>
:root{
  --bg:#071029; --card: rgba(255,255,255,0.04);
  --accent:#7c3aed;
}
*{box-sizing:border-box}
html,body{height:100%;margin:0;font-family:Inter,Segoe UI,Roboto,Arial;background:linear-gradient(180deg,#071029 0%, #0b1220 100%);color:#fff}
.container{height:100%;display:flex;flex-direction:column}
.topbar{display:flex;align-items:center;justify-content:space-between;padding:12px 14px}
.brand{font-weight:700}
.controls{display:flex;gap:8px;align-items:center}
.btn{background:var(--card);padding:8px 10px;border-radius:10px;font-size:14px}
.pad{flex:1;margin:12px;border-radius:12px;background:linear-gradient(135deg, rgba(255,255,255,0.02), rgba(255,255,255,0.01));position:relative;overflow:hidden;touch-action:none}
.instructions{position:absolute;left:14px;top:14px;background:rgba(0,0,0,0.25);padding:10px;border-radius:10px;max-width:300px;font-size:13px}
.cursor{position:absolute;width:16px;height:16px;border-radius:50%;background:rgba(255,255,255,0.95);box-shadow:0 0 10px rgba(124,58,237,0.9);transform:translate(-50%,-50%);pointer-events:none;mix-blend-mode:screen}
.bottombar{display:flex;gap:10px;padding:12px;background:linear-gradient(180deg, rgba(0,0,0,0.06), rgba(0,0,0,0.03));align-items:center}
.clickbtn{flex:1;padding:12px;border-radius:12px;background:linear-gradient(180deg, rgba(255,255,255,0.03), rgba(255,255,255,0.01));text-align:center;font-size:16px;font-weight:600}
.slider{width:160px}
.small{font-size:13px;opacity:0.9}
.status{padding:6px 10px;border-radius:10px;background:rgba(255,255,255,0.03);font-size:13px}
</style>
</head>
<body>
<div class="container">
  <div class="topbar">
    <div class="brand">Pro Touchpad</div>
    <div class="controls">
      <div class="small">Sensitivity</div>
      <input id="sens" class="slider" type="range" min="0.6" max="3.0" step="0.05" value="1.3"/>
      <select id="preset" class="btn">
        <option value="0.9">Precise</option>
        <option value="1.3" selected>Normal</option>
        <option value="2.0">Fast</option>
      </select>
      <div id="status" class="status">Ready</div>
    </div>
  </div>

  <div id="pad" class="pad">
    <div class="instructions">
      <div style="font-weight:700;margin-bottom:6px">Touch gestures</div>
      <div>• Move: 1-finger drag</div>
      <div>• Click: single tap (short & small move)</div>
      <div>• Double click: double tap</div>
      <div>• Right click: 2-finger tap</div>
      <div>• Scroll: 2-finger drag</div>
    </div>

    <div id="cursor" class="cursor" style="display:block;left:50%;top:50%"></div>

  </div>

  <div class="bottombar">
    <div id="leftBtn" class="clickbtn">LEFT</div>
    <div id="middleBtn" class="clickbtn">MIDDLE</div>
    <div id="rightBtn" class="clickbtn">RIGHT</div>
  </div>
</div>

<script>
/* Mac-like acceleration model, bottom fixed buttons, drag vs tap detection */
const pad = document.getElementById('pad');
const cursor = document.getElementById('cursor');
const sens = document.getElementById('sens');
const preset = document.getElementById('preset');
const status = document.getElementById('status');

let sensitivity = parseFloat(sens.value);
let accelPower = 1.6;     // 1.6-2.0 gives Mac-like feel
let batch = []; let batchTimer = null;
const BATCH_MS = 10;      // frequency of sending moves
let lastTouch = null;
let totalMove = 0;
let twoFinger = false;
let twoFingerStartY = null;
let lastTapTime = 0;

// Presets
preset.addEventListener('change', ()=> { sens.value = preset.value; sensitivity = parseFloat(sens.value); });
sens.addEventListener('input', ()=> { sensitivity = parseFloat(sens.value); });

// send helper (uses navigator.sendBeacon when possible)
function send(path, body){
  try {
    const data = JSON.stringify(body||{});
    if (navigator.sendBeacon) {
      navigator.sendBeacon(path, data);
    } else {
      fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:data}).catch(()=>{});
    }
  } catch(e){}
}

// Status helper
function setStatus(t){
  status.textContent = t;
  setTimeout(()=> status.textContent = 'Ready', 900);
}

// Batch flush
function flushBatch(){
  if (batch.length === 0) return;
  let dx=0, dy=0;
  for (let m of batch){ dx+=m.dx; dy+=m.dy; }
  batch = [];
  // send integers
  send('/move', {dx: Math.round(dx), dy: Math.round(dy)});
}
function scheduleFlush(){ if (batchTimer) return; batchTimer = setTimeout(()=>{ flushBatch(); batchTimer=null; }, BATCH_MS); }

// Touch handlers
pad.addEventListener('touchstart', (e)=>{
  e.preventDefault();
  totalMove = 0;
  lastTouch = null;
  twoFinger = (e.touches.length === 2);
  twoFingerStartY = null;
  if (twoFinger) {
    twoFingerStartY = (e.touches[0].clientY + e.touches[1].clientY)/2;
  } else {
    const t = e.touches[0];
    lastTouch = {x: t.clientX, y: t.clientY, t: performance.now()};
    // show cursor at finger
    cursor.style.left = t.clientX + 'px';
    cursor.style.top = t.clientY + 'px';
  }
}, {passive:false});

pad.addEventListener('touchmove', (e)=>{
  e.preventDefault();
  const now = performance.now();
  if (e.touches.length === 2){
    // smooth two-finger scroll using average Y
    const avgY = (e.touches[0].clientY + e.touches[1].clientY)/2;
    if (twoFingerStartY !== null){
      const dy = avgY - twoFingerStartY;
      // mac-like scroll multiplier
      send('/scroll', {amount: Math.round(dy * 0.9)});
    }
    twoFingerStartY = avgY;
    return;
  }
  if (e.touches.length !== 1) return;
  const t = e.touches[0];
  if (!lastTouch) { lastTouch = {x:t.clientX, y:t.clientY, t: now}; return; }

  const dx = t.clientX - lastTouch.x;
  const dy = t.clientY - lastTouch.y;
  const dt = Math.max(1, now - lastTouch.t);

  // instantaneous velocity px/sec
  const vx = (dx/dt)*1000;
  const vy = (dy/dt)*1000;
  const v = Math.hypot(vx, vy);

  // acceleration mapping: accel = |v|^power * k  (tuned constant)
  const accel = Math.pow(v, accelPower) * (sensitivity * 0.00012);
  const ang = Math.atan2(vy, vx) || 0;
  const outDx = Math.cos(ang) * accel;
  const outDy = Math.sin(ang) * accel;

  const VEL_THRESHOLD = 50;
  let finalDx = Math.abs(v) < VEL_THRESHOLD ? dx * sensitivity * 0.8 : outDx;
  let finalDy = Math.abs(v) < VEL_THRESHOLD ? dy * sensitivity * 0.8 : outDy;

  if (Math.abs(finalDx) < 0.05) finalDx = 0;
  if (Math.abs(finalDy) < 0.05) finalDy = 0;

  batch.push({dx: finalDx, dy: finalDy});
  scheduleFlush();

  // update visual cursor
  const rect = pad.getBoundingClientRect();
  const cx = Math.min(Math.max(8, t.clientX), rect.width-8);
  const cy = Math.min(Math.max(8, t.clientY), rect.height-8);
  cursor.style.left = cx + 'px';
  cursor.style.top = cy + 'px';

  totalMove += Math.abs(dx) + Math.abs(dy);
  lastTouch = {x: t.clientX, y: t.clientY, t: now};
}, {passive:false});

pad.addEventListener('touchend', (e)=>{
  e.preventDefault();
  flushBatch();

  // two-finger quick tap => right click
  if (twoFinger && e.touches.length === 0){
    send('/rightclick', {});
    setStatus('Right Click');
    twoFinger = false;
    twoFingerStartY = null;
    return;
  }

  // if dragged significantly, do not click (drag vs tap)
  const MOVE_THRESHOLD = 12;
  if (totalMove > MOVE_THRESHOLD){
    totalMove = 0;
    return;
  }

  // double tap detection
  const now = Date.now();
  if (now - lastTapTime < 260 && now - lastTapTime > 20){
    send('/doubleclick', {});
    setStatus('Double Click');
    lastTapTime = 0;
  } else {
    send('/click', {});
    setStatus('Click');
    lastTapTime = now;
  }
  totalMove = 0;
}, {passive:false});

// Bottom buttons
document.getElementById('leftBtn').addEventListener('click', ()=>{ send('/click',{}); setStatus('Left Click'); });
document.getElementById('rightBtn').addEventListener('click', ()=>{ send('/rightclick',{}); setStatus('Right Click'); });
document.getElementById('middleBtn').addEventListener('click', ()=>{ send('/middle',{}); setStatus('Middle Click'); });

// prevent context menu / selection
pad.addEventListener('contextmenu', e => e.preventDefault());
</script>
</body>
</html>
"""

# Worker that processes enqueued actions
def worker():
    while True:
        try:
            cmd = command_queue.get(timeout=0.05)
        except Empty:
            time.sleep(0.001)
            continue
        typ = cmd.get('type')
        try:
            if typ == 'move':
                mouse.move(cmd.get('dx',0), cmd.get('dy',0))
            elif typ == 'click':
                mouse.click(Button.left, 1)
            elif typ == 'double':
                mouse.click(Button.left, 2)
            elif typ == 'right':
                mouse.click(Button.right, 1)
            elif typ == 'middle':
                mouse.click(Button.middle, 1)
            elif typ == 'scroll':
                # tuned scroll divisor for Mac-like speed
                val = int(cmd.get('amount',0) / 6)
                if val != 0:
                    mouse.scroll(0, val)
        except Exception:
            pass
        finally:
            try:
                command_queue.task_done()
            except Exception:
                pass

# start worker thread
worker_thread = Thread(target=worker, daemon=True)
worker_thread.start()

# helpers
def enqueue(cmd):
    try:
        if not command_queue.full():
            command_queue.put_nowait(cmd)
    except:
        pass

@app.route('/')
def index():
    return render_template_string(HTML)

@app.route('/move', methods=['POST'])
def move():
    try:
        d = request.json
        dx = int(d.get('dx', 0))
        dy = int(d.get('dy', 0))
        enqueue({'type':'move', 'dx':dx, 'dy':dy})
    except:
        pass
    return '', 204

@app.route('/click', methods=['POST'])
def click():
    enqueue({'type':'click'})
    return '', 204

@app.route('/doubleclick', methods=['POST'])
def doubleclick():
    enqueue({'type':'double'})
    return '', 204

@app.route('/rightclick', methods=['POST'])
def rightclick():
    enqueue({'type':'right'})
    return '', 204

@app.route('/middle', methods=['POST'])
def middle():
    enqueue({'type':'middle'})
    return '', 204

@app.route('/scroll', methods=['POST'])
def scroll():
    try:
        d = request.json
        amt = int(d.get('amount', 0))
        enqueue({'type':'scroll', 'amount': amt})
    except:
        pass
    return '', 204

if __name__ == '__main__':
    print("\n=== Pro Touchpad (bottom buttons) ===")
    print("Open on phone: http://YOUR_PC_IP:5000")
    print("Make sure phone + PC are on same Wi-Fi and port 5000 is allowed by firewall.")
    print("====================================\n")
    app.run(host='0.0.0.0', port=5000, threaded=True)
