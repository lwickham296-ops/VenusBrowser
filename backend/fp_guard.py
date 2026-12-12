import hashlib, json
from pathlib import Path

GPU_PROFILES = {
    "desktop": ("Apple Inc.", "Apple M2"),
    "ipad": ("Apple Inc.", "Apple GPU"),
    "mobile": ("Apple Inc.", "Apple GPU"),
    "android": ("Qualcomm", "Adreno (TM) 750"),
}

MANIFEST_JSON = {
    "manifest_version": 3,
    "name": "Venus Fingerprint Guard",
    "version": "1.0.0",
    "description": "Per-profile isolated Canvas, WebGL, AudioContext, and Hardware entropy guard.",
    "content_scripts": [
        {
            "matches": ["<all_urls>"],
            "js": ["inject.js"],
            "run_at": "document_start",
            "all_frames": True,
            "world": "MAIN"
        }
    ]
}

def build_profile_extension(prof: dict):
    pid = prof["id"]
    pdir = Path(prof["path"])
    ext_dir = pdir / "venus_fp_ext"
    ext_dir.mkdir(parents=True, exist_ok=True)

    seed_int = int(hashlib.sha256(pid.encode("utf-8")).hexdigest()[:8], 16)
    dev = prof.get("device_type", "desktop")
    vendor, renderer = GPU_PROFILES.get(dev, GPU_PROFILES["desktop"])
    touch_pts = 5 if dev in ("android", "mobile", "ipad") else 0

    cfg = {
        "seed": seed_int,
        "canvas": bool(prof.get("canvas_noise", True)),
        "webgl": bool(prof.get("webgl_noise", True)),
        "audio": bool(prof.get("audio_noise", True)),
        "vendor": vendor,
        "renderer": renderer,
        "cores": int(prof.get("cpu_cores", 4)),
        "memory": int(prof.get("device_memory", 8)),
        "touch": touch_pts,
        "dnt": "1" if prof.get("dnt") else None,
        "webrtc": prof.get("webRTC_mode", "disabled"),
    }

    (ext_dir / "manifest.json").write_text(json.dumps(MANIFEST_JSON, indent=2), encoding="utf-8")

    inject_code = f"""(() => {{
  const CFG = {json.dumps(cfg)};
  let s = CFG.seed % 2147483647;
  if (s <= 0) s += 2147483646;
  const nextRand = () => (s = (s * 16807) % 2147483647) / 2147483647;

  const defProp = (obj, prop, val) => {{
    try {{
      Object.defineProperty(obj, prop, {{ get: () => val, configurable: true }});
    }} catch (e) {{}}
  }};
  defProp(Navigator.prototype, "webdriver", false);
  defProp(Navigator.prototype, "hardwareConcurrency", CFG.cores);
  defProp(Navigator.prototype, "deviceMemory", CFG.memory);
  defProp(Navigator.prototype, "maxTouchPoints", CFG.touch);
  if (CFG.dnt) defProp(Navigator.prototype, "doNotTrack", CFG.dnt);

  if (CFG.canvas) {{
    const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    const perturb = (canvas, ctx) => {{
      try {{
        const w = Math.min(canvas.width, 16), h = Math.min(canvas.height, 16);
        if (w > 0 && h > 0) {{
          const img = origGetImageData.call(ctx, 0, 0, w, h);
          const d = img.data;
          const delta = (CFG.seed % 5) - 2 || 1;
          for (let i = 0; i < d.length; i += 16) {{
            d[i] = Math.min(255, Math.max(0, d[i] + delta));
          }}
          ctx.putImageData(img, 0, 0);
        }}
      }} catch (e) {{}}
    }};
    HTMLCanvasElement.prototype.toDataURL = function(...args) {{
      const ctx = this.getContext("2d");
      if (ctx) perturb(this, ctx);
      return origToDataURL.apply(this, args);
    }};
  }}

  if (CFG.webgl) {{
    const patchWebGL = (proto) => {{
      if (!proto || !proto.getParameter) return;
      const origGetParam = proto.getParameter;
      proto.getParameter = function(param) {{
        if (param === 37445) return CFG.vendor;
        if (param === 37446) return CFG.renderer;
        return origGetParam.apply(this, arguments);
      }};
    }};
    patchWebGL(window.WebGLRenderingContext && WebGLRenderingContext.prototype);
    patchWebGL(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype);
  }}

  if (CFG.audio && window.AudioBuffer) {{
    const origGetChannelData = AudioBuffer.prototype.getChannelData;
    AudioBuffer.prototype.getChannelData = function(channel) {{
      const data = origGetChannelData.apply(this, arguments);
      const offset = ((CFG.seed % 97) + 1) * 1e-7;
      for (let i = 0; i < data.length; i += 100) {{
        data[i] = data[i] + offset;
      }}
      return data;
    }};
  }}

  if (CFG.webrtc === "disabled" && window.RTCPeerConnection) {{
    window.RTCPeerConnection = function() {{
      throw new DOMException("RTCPeerConnection is disabled by Venus Privacy Guard", "NotSupportedError");
    }};
  }}
}})();
"""
    (ext_dir / "inject.js").write_text(inject_code, encoding="utf-8")
    return "/config/venus_fp_ext"