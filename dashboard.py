#!/usr/bin/env python3
"""Dashboard web - datos del monitor Turing + control del AC en una pagina."""

import json, logging, os, time, urllib.request, urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
import psutil

logging.basicConfig(level=logging.INFO)
_LOGGER = logging.getLogger("dashboard")

PORT = int(os.environ.get("DASHBOARD_PORT", "65001"))
BRIDGE_URL = "http://localhost:65000/"
AC_BASE = "http://localhost:8080"

# Try env var first, then token file
_AC_TOKEN = os.environ.get("AC_WEB_TOKEN", "")
if not _AC_TOKEN:
    tf = os.path.join(os.path.dirname(__file__), "WEB_TOKEN.txt")
    try:
        with open(tf) as f:
            _AC_TOKEN = f.read().strip()
    except Exception:
        pass

MODE_NAMES = ["AUTO", "FRÍO", "SECO", "CALOR", "VENT", "S.DRY"]
FAN_NAMES = {20: "SILEN", 40: "BAJO", 60: "MEDIO", 80: "ALTO", 100: "MÁX", 102: "AUTO"}
FAN_VALUES = list(FAN_NAMES.keys())

HTML = r"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Turing Dashboard</title>
<style>
  *{margin:0;padding:0;box-sizing:border-box}
  body{font-family:'Segoe UI',system-ui,sans-serif;background:#0d1117;color:#c9d1d9;padding:16px}
  h1{font-size:1.3rem;margin-bottom:12px;color:#58a6ff;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
  h1 span{font-size:.75rem;color:#8b949e;font-weight:400}
  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px;max-width:1200px;margin:0 auto}
  .card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:12px}
  .card h2{font-size:.95rem;margin-bottom:8px;padding-bottom:6px;border-bottom:1px solid #30363d}
  .row{display:flex;justify-content:space-between;padding:3px 0;font-size:.85rem}
  .row .val{font-weight:600;font-variant-numeric:tabular-nums}
  .badge{display:inline-block;padding:1px 6px;border-radius:3px;font-size:.7rem;font-weight:600}
  .badge.green{background:#1b3a1f;color:#3fb950}
  .badge.red{background:#3a1b1b;color:#f85149}
  .badge.yellow{background:#3a351b;color:#d29922}
  .badge.blue{background:#1b2d3a;color:#58a6ff}
  .bar{border-radius:3px;height:6px;background:#30363d;margin:2px 0 3px;overflow:hidden}
  .bar .fill{height:100%;border-radius:3px;transition:width .5s}
  .fill.green{background:#3fb950}.fill.blue{background:#58a6ff}.fill.yellow{background:#d29922}.fill.red{background:#f85149}
  .ctrl{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;align-items:center}
  .ctrl button{border:1px solid #30363d;background:#21262d;color:#c9d1d9;padding:4px 10px;border-radius:4px;cursor:pointer;font-size:.8rem}
  .ctrl button:hover{background:#30363d}
  .ctrl button.on{background:#1b3a1f;border-color:#3fb950;color:#3fb950}
  .ctrl button.off{background:#3a1b1b;border-color:#f85149;color:#f85149}
  .ctrl select{border:1px solid #30363d;background:#21262d;color:#c9d1d9;padding:3px 6px;border-radius:4px;font-size:.8rem}
  .ctrl .temp{font-size:1.1rem;font-weight:700;padding:0 8px;min-width:40px;text-align:center}
  .timestamp{text-align:center;margin-top:12px;font-size:.7rem;color:#8b949e}
  .error{color:#f85149;font-size:.8rem;padding:3px 0}
  .toast{position:fixed;bottom:80px;right:20px;background:#1b3a1f;color:#3fb950;padding:8px 16px;border-radius:6px;font-size:.85rem;opacity:0;transition:opacity .3s;z-index:99}
  .toast.show{opacity:1}
  .mic{position:fixed;bottom:20px;right:20px;width:48px;height:48px;border-radius:50%;border:2px solid #30363d;background:#21262d;color:#c9d1d9;font-size:1.3rem;cursor:pointer;z-index:100;display:flex;align-items:center;justify-content:center;transition:all .3s}
  .mic:hover{background:#30363d}
  .mic.listening{border-color:#3fb950;background:#1b3a1f;color:#3fb950;animation:pulse 1s infinite}
  .mic.err{border-color:#f85149;background:#3a1b1b;color:#f85149}
  @keyframes pulse{0%{box-shadow:0 0 0 0 rgba(63,185,80,.4)}50%{box-shadow:0 0 0 12px rgba(63,185,80,0)}100%{box-shadow:0 0 0 0 rgba(63,185,80,0)}}
  .voice-hint{position:fixed;bottom:75px;right:75px;background:#161b22;border:1px solid #30363d;border-radius:8px;padding:8px 12px;font-size:.8rem;max-width:260px;display:none;z-index:101}
  .voice-hint.show{display:block}
  @media(max-width:640px){.grid{grid-template-columns:1fr}}
</style>
</head>
<body>
<h1>Turing Dashboard <span id="ts">cargando...</span>&nbsp;<button class="mic" id="micbtn" title="Control por voz" onclick="toggleVoice()">🎤</button></h1>
<div class="grid">
  <div class="card"><h2>☀️ Solar</h2><div id="solar">cargando...</div></div>
  <div class="card"><h2>❄️ AC Midea</h2><div id="ac">cargando...</div><div id="ac-ctrl"></div></div>
  <div class="card"><h2>💡 Luces</h2><div id="lights">cargando...</div></div>
  <div class="card"><h2>💻 PC</h2><div id="pc">cargando...</div></div>
  <div class="card"><h2>💾 Disco</h2><div id="disk">cargando...</div></div>
</div>
<div class="timestamp">Actualiza cada 5s · <a href="/api/data" style="color:#58a6ff">JSON</a> · 🎤 Siempre activo: di "enciende/apaga el aire/luz"</div>
<div id="toast" class="toast"></div>
<div id="voice-hint" class="voice-hint">🎤 Escuchando...</div>
<script>
const MODES=['AUTO','FRÍO','SECO','CALOR','VENT','S.DRY'];
const FANS=[{v:20,l:'SILEN'},{v:40,l:'BAJO'},{v:60,l:'MEDIO'},{v:80,l:'ALTO'},{v:100,l:'MÁX'},{v:102,l:'AUTO'}];
let recognition=null;

async function load(){
  try{
    const r=await fetch('/api/data');const d=await r.json();
    const ts=d.ts?new Date(d.ts*1e3).toLocaleTimeString():'-';
    document.getElementById('ts').textContent='última act: '+ts;

    const sol=d.solar;
    if(sol&&sol.state==='ok'){
      document.getElementById('solar').innerHTML=
        row('PV (DC)',sol.pv_w+'W','yellow')+
        row('Inversor AC',sol.ac_w+'W','blue')+
        (sol.grid_w>=0?row('Exportando',sol.grid_w+'W','green'):row('Importando',Math.abs(sol.grid_w)+'W','red'))+
        row('Consumo casa',sol.house_w+'W','')+
        row('Excedente',(sol.surplus_w>=0?'+':'')+sol.surplus_w+'W',sol.surplus_w>=0?'green':'red')+
        row('Total generado',sol.total_kwh+'kWh','')+
        row('V / I',sol.v+'V '+sol.i+'A','')+
        '<div class="ctrl" style="margin-top:6px">'+
          '<span style="font-size:.75rem;color:#8b949e">Límite potencia:</span> '+
          Object.entries({100:'100%',80:'80%',60:'60%',50:'50%'}).map(([p,l])=>'<button onclick="solarLimit('+p+')">'+l+'</button>').join('')+
        '</div>';
    }else document.getElementById('solar').innerHTML='<div class="error">Bridge no disponible</div>';

    const ac=d.ac;
    if(ac&&!ac.error){
      const pw=ac.power?'<span class="badge green">ENCENDIDO</span>':'<span class="badge red">APAGADO</span>';
      const rp=ac.real_time_power>0?ac.real_time_power+'W':(d.ac_derived>0?d.ac_derived+'W':'0W');
      document.getElementById('ac').innerHTML=
        row('Estado',pw,'')+
        row('Modo',ac.mode,'')+
        row('Interior',ac.indoor_temp+'°C','')+
        row('Exterior',ac.outdoor_temp||'--','')+
        row('Target',ac.target_temp+'°C','')+
        row('Ventilador',ac.fan_speed,'')+
        row('Potencia',rp,'')+
        row('Total',(ac.total_energy||'--')+'kWh','');
      document.getElementById('ac-ctrl').innerHTML=controls(ac);
    }else{
      document.getElementById('ac').innerHTML='<div class="error">'+(ac&&ac.error?ac.error:'No disponible')+'</div>';
      document.getElementById('ac-ctrl').innerHTML='';
    }

    if(d.pc){const p=d.pc;
      document.getElementById('pc').innerHTML=
        pbar('CPU',p.cpu,p.cpu>=80?'red':p.cpu>=50?'yellow':'green')+
        row('Procesos',p.procs,'')+
        pbar('RAM',p.ram_pct,p.ram_pct>=80?'red':p.ram_pct>=50?'yellow':'green')+
        row('Usado',p.ram_used+'/'+p.ram_total+'GB','')+
        (p.gpu!==null?pbar('GPU',p.gpu,p.gpu>=80?'red':p.gpu>=50?'yellow':'green'):'')+
        (p.gpu_temp?row('GPU Temp',p.gpu_temp+'°C',''):'');
    }else document.getElementById('pc').innerHTML='<div class="error">No disponible</div>';

    if(d.disk){const dk=d.disk;
      document.getElementById('disk').innerHTML=
        pbar('C:',dk.c_pct,dk.c_pct>=90?'red':dk.c_pct>=70?'yellow':'green')+
        row('Usado',dk.c_used+'/'+dk.c_total+'GB','');
    }else document.getElementById('disk').innerHTML='';

    // Lights
    if(d.lights&&d.lights.devices&&d.lights.devices.length){
      lightsData=d.lights.devices;
      document.getElementById('lights').innerHTML=d.lights.devices.map(dev=>{
        const on=dev.dps&&dev.dps['1']!==undefined?(dev.dps['1']?'🟢':'🔴'):'❓';
        const onBtn=dev.dps&&dev.dps['1']!==undefined?
          `<button class="${dev.dps['1']?'on':'off'}" onclick="lightCtrl('${dev.id}',1,${!dev.dps['1']})">${dev.dps['1']?'APAGAR':'ENCENDER'}</button>`:'';
        return `<div class="row"><span>${on} ${dev.name}</span><span class="val">${onBtn}</span></div>`;
      }).join('');
    }else document.getElementById('lights').innerHTML='<div class="error">Sin dispositivos configurados</div>';
  }catch(e){document.getElementById('ts').textContent='Error: '+e.message}
  setTimeout(load,5000);
}

function controls(ac){
  const modeOpts=MODES.map(m=>`<option value="${m}"${m===ac.mode?' selected':''}>${m}</option>`).join('');
  const fanOpts=FANS.map(f=>`<option value="${f.v}"${f.v===ac.fan_speed_code?' selected':''}>${f.l}</option>`).join('');
  return `<div class="ctrl">
    <button class="${ac.power?'on':'off'}" onclick="acCtrl('power',${!ac.power})">${ac.power?'APAGAR':'ENCENDER'}</button>
    <select onchange="acCtrl('mode',this.value)">${modeOpts}</select>
    <button onclick="acCtrl('temp',${ac.target_temp-1})">−</button>
    <span class="temp" id="ac-temp">${ac.target_temp}°</span>
    <button onclick="acCtrl('temp',${ac.target_temp+1})">+</button>
    <select onchange="acCtrl('fan',this.value)">${fanOpts}</select>
  </div>`;
}

async function acCtrl(action,val){
  const btn=event&&event.target?event.target:null;
  if(btn)btn.disabled=true;
  try{
    const r=await fetch('/api/ac/'+action+'?val='+val,{method:'POST'});
    const d=await r.json();
    if(d.error)toast('Error: '+d.error,true);else toast('OK');
    load();
  }catch(e){toast('Error: '+e.message,true)}
  if(btn)btn.disabled=false;
}

// Solar limit control
async function solarLimit(pct){
  try{
    const r=await fetch('/api/solar/limit?val='+pct,{method:'POST'});
    const d=await r.json();
    if(d.ok)toast('Límite solar: '+pct+'%');
    else toast('Error: '+(d.error||'desconocido'),true);
  }catch(e){toast('Error: '+e.message,true)}
}

// Lights control
let lightsData=[];
async function lightCtrl(devId,dp,val){
  try{
    const r=await fetch('/api/light/control?id='+devId+'&dp='+dp+'&val='+val,{method:'POST'});
    const d=await r.json();
    if(d.ok)toast('Luz OK');
    else toast('Error: '+(d.error||'desconocido'),true);
  }catch(e){toast('Error: '+e.message,true)}
}

// Voice control (continuous, always-on)
let voiceEnabled=true;
function startVoice(){
  if(!voiceEnabled||recognition)return;
  if(!('webkitSpeechRecognition' in window||'SpeechRecognition' in window))return;
  const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
  recognition=new SR();recognition.lang='es-ES';recognition.continuous=true;recognition.interimResults=false;
  recognition.onstart=()=>{
    document.getElementById('micbtn').className='mic listening';
    document.getElementById('voice-hint').className='voice-hint show';
  };
  recognition.onend=()=>{
    document.getElementById('micbtn').className='mic';
    document.getElementById('voice-hint').className='voice-hint';
    recognition=null;
    if(voiceEnabled)setTimeout(startVoice,1000);
  };
  recognition.onerror=(e)=>{
    recognition=null;
    if(voiceEnabled)setTimeout(startVoice,2000);
  };
  recognition.onresult=(e)=>{
    for(let i=e.resultIndex;i<e.results.length;i++){
      const txt=e.results[i][0].transcript.toLowerCase().trim();
      document.getElementById('voice-hint').textContent='🎤 Dijiste: "'+txt+'"';
      toast('🎤 '+txt);
      parseCommand(txt);
    }
  };
  recognition.start();
}
function stopVoice(){
  voiceEnabled=false;
  if(recognition){try{recognition.stop()}catch(e){}recognition=null}
  document.getElementById('micbtn').className='mic';
  document.getElementById('voice-hint').className='voice-hint';
}
function toggleVoice(){
  if(voiceEnabled){stopVoice()}else{voiceEnabled=true;startVoice()}
}
function parseCommand(txt){
  // AC
  if(txt.includes('enciende el aire')||txt.includes('encender el aire'))acCtrl('power',true);
  else if(txt.includes('apaga el aire')||txt.includes('apagar el aire'))acCtrl('power',false);
  else if(txt.includes('temperatura')||txt.includes('grados')||(txt.includes('pon')&&txt.includes('aire'))){
    const m=txt.match(/(\d+)/);if(m){const t=Math.max(16,Math.min(30,parseInt(m[1])));acCtrl('temp',t)}
  }
  else if(txt.includes('modo')){
    if(txt.includes('frio'))acCtrl('mode','FRÍO');
    else if(txt.includes('calor'))acCtrl('mode','CALOR');
    else if(txt.includes('seco'))acCtrl('mode','SECO');
    else if(txt.includes('auto')&&txt.includes('modo'))acCtrl('mode','AUTO');
    else if(txt.includes('vent'))acCtrl('mode','VENT');
  }
  else if(txt.includes('velocidad')||txt.includes('ventilador')){
    if(txt.includes('auto'))acCtrl('fan',102);
    else if(txt.includes('max')||txt.includes('máx'))acCtrl('fan',100);
    else if(txt.includes('alta')||txt.includes('alto'))acCtrl('fan',80);
    else if(txt.includes('media')||txt.includes('medio'))acCtrl('fan',60);
    else if(txt.includes('baja')||txt.includes('bajo'))acCtrl('fan',40);
    else if(txt.includes('silen'))acCtrl('fan',20);
  }
  // Lights
  for(const dev of lightsData){
    const n=dev.name.toLowerCase();
    if(txt.includes('enciende')&&txt.includes(n)){lightCtrl(dev.id,1,'true');break}
    if(txt.includes('apaga')&&txt.includes(n)){lightCtrl(dev.id,1,'false');break}
    if((txt.includes('luz')||txt.includes('luces'))&&txt.includes('enciende')){
      lightCtrl(dev.id,1,'true');
    }
    if((txt.includes('luz')||txt.includes('luces'))&&txt.includes('apaga')){
      lightCtrl(dev.id,1,'false');
    }
  }
}

let _toastTimer;
function toast(msg,err){
  const el=document.getElementById('toast');
  el.textContent=msg;el.style.background=err?'#3a1b1b':'#1b3a1f';
  el.style.color=err?'#f85149':'#3fb950';el.className='toast show';
  clearTimeout(_toastTimer);_toastTimer=setTimeout(()=>el.className='toast',3000);
}
function row(l,v,c){return '<div class="row"><span>'+l+'</span><span class="val'+(c?' badge '+c:'')+'">'+v+'</span></div>'}
function pbar(l,v,c){return row(l,v+'%','')+'<div class="bar"><div class="fill '+c+'" style="width:'+Math.min(v,100)+'%"></div></div>'}
load();startVoice();
</script>
</body>
</html>
"""

def _ac_headers():
    return {"Authorization": f"Bearer {_AC_TOKEN}"} if _AC_TOKEN else {}

def _ac_get(path):
    try:
        r = urllib.request.Request(AC_BASE + path, headers=_ac_headers())
        resp = urllib.request.urlopen(r, timeout=2)
        return json.loads(resp.read().decode())
    except Exception as e:
        return {"error": str(e)}

def _ac_post(path, params):
    try:
        qs = urllib.parse.urlencode(params)
        r = urllib.request.Request(AC_BASE + path + "?" + qs,
                                   data=b"", method="POST",
                                   headers=_ac_headers())
        resp = urllib.request.urlopen(r, timeout=2)
        return json.loads(resp.read().decode())
    except Exception as e:
        return {"error": str(e)}

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/data":
            self._data()
        else:
            self._html()

    def do_POST(self):
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)

        if parsed.path == "/api/ac/power":
            on = qs.get("val", ["true"])[0].lower() == "true"
            r = _ac_post("/api/power", {"on": on})
        elif parsed.path == "/api/ac/mode":
            mode = qs.get("val", ["AUTO"])[0]
            r = _ac_post("/api/mode", {"mode": mode})
        elif parsed.path == "/api/ac/temp":
            temp = float(qs.get("val", ["22"])[0])
            temp = max(16, min(30, temp))
            r = _ac_post("/api/temp", {"temp": temp})
        elif parsed.path == "/api/ac/fan":
            speed = int(qs.get("val", ["60"])[0])
            r = _ac_post("/api/fan", {"speed": speed})
        elif parsed.path == "/api/solar/limit":
            pct = int(qs.get("val", ["100"])[0])
            pct = max(0, min(100, pct))
            reg_val = pct * 100  # 0-10000
            try:
                bridge_req = urllib.request.Request(
                    f"http://localhost:65000/write?key=h4ck&addr=40000&val={reg_val}",
                    method="POST")
                bridge_resp = urllib.request.urlopen(bridge_req, timeout=10)
                r = json.loads(bridge_resp.read().decode())
            except Exception as e:
                r = {"error": str(e)}
        elif parsed.path == "/api/light/control":
            dev_id = qs.get("id", [None])[0]
            dp = qs.get("dp", ["1"])[0]
            val = qs.get("val", ["true"])[0]
            try:
                lr = urllib.request.Request(
                    f"http://localhost:65002/api/device/control?id={dev_id}&dp={dp}&val={val}",
                    method="POST")
                lresp = urllib.request.urlopen(lr, timeout=10)
                r = json.loads(lresp.read().decode())
            except Exception as e:
                r = {"error": str(e)}
        else:
            r = {"error": "unknown endpoint"}

        body = json.dumps(r).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(HTML.encode())

    def _data(self):
        data = {"ts": time.time()}

        # Solar
        try:
            r = urllib.request.urlopen(BRIDGE_URL, timeout=3)
            data["solar"] = json.loads(r.read().decode())
        except Exception as e:
            data["solar"] = {"error": str(e)}

        # AC
        if _AC_TOKEN:
            ac = _ac_get("/api/status")
            if "status" in ac:
                data["ac"] = ac["status"]
                if data["ac"].get("real_time_power"):
                    data["ac_derived"] = data["ac"]["real_time_power"]
            else:
                data["ac"] = ac
        else:
            data["ac"] = {"error": "AC_WEB_TOKEN no configurado"}

        # Lights
        try:
            lr = urllib.request.urlopen("http://localhost:65002/api/devices", timeout=3)
            data["lights"] = json.loads(lr.read().decode())
        except Exception:
            data["lights"] = {"state": "offline"}

        # PC
        try:
            cpu = psutil.cpu_percent(interval=0.3)
            mem = psutil.virtual_memory()
            data["pc"] = {
                "cpu": cpu, "procs": len(psutil.pids()),
                "ram_pct": round(mem.percent, 1),
                "ram_used": round(mem.used / 1e9, 1),
                "ram_total": round(mem.total / 1e9, 1),
            }
            try:
                import subprocess
                _cf = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
                out = subprocess.run(
                    ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu",
                     "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=5, creationflags=_cf)
                if out.returncode == 0 and out.stdout.strip():
                    parts = out.stdout.strip().split(",")
                    data["pc"]["gpu"] = float(parts[0].strip())
                    data["pc"]["gpu_temp"] = float(parts[1].strip()) if len(parts) > 1 else None
            except Exception:
                data["pc"]["gpu"] = None
        except Exception as e:
            data["pc"] = {"error": str(e)}

        # Disk
        try:
            du = psutil.disk_usage("C:\\")
            data["disk"] = {
                "c_pct": du.percent,
                "c_used": round(du.used / 1e9, 1),
                "c_total": round(du.total / 1e9, 1),
            }
        except Exception:
            pass

        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")
    httpd = HTTPServer((BIND_HOST, PORT), H)
    _LOGGER.info("Dashboard en http://%s:%s/", BIND_HOST, PORT)
    if _AC_TOKEN:
        _LOGGER.info("AC: token OK (control disponible)")
    else:
        _LOGGER.warning("AC: sin token (define AC_WEB_TOKEN o crea WEB_TOKEN.txt)")
    _LOGGER.info("Solar: bridge OK")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        _LOGGER.info("Detenido")
