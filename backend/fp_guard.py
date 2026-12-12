import hashlib, json
from pathlib import Path

GPU_PROFILES = {
    "desktop": ("Apple Inc.", "Apple M2"),
    "windows": ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    "ipad": ("Apple Inc.", "Apple GPU"),
    "mobile": ("Apple Inc.", "Apple GPU"),
    "android": ("Qualcomm", "Adreno (TM) 750"),
}

MANIFEST_JSON = {
    "manifest_version": 3,
    "name": "Venus Fingerprint Guard",
    "version": "1.0.0",
    "description": "Per-profile isolated Canvas, WebGL, AudioContext, OS Platform, and Hardware entropy guard.",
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

def _detect_os_profile(prof: dict):
    dev = (prof.get("device_type") or "desktop").lower()
    ua = (prof.get("user_agent") or "").lower()
    if dev == "android" or "android" in ua:
        return "Linux armv8l", "Android", True
    if dev == "mobile" or "iphone" in ua:
        return "iPhone", "iOS", True
    if dev == "ipad" or "ipad" in ua:
        return "iPad", "iPadOS", True
    if "windows" in ua or "win64" in ua or "win32" in ua:
        return "Win32", "Windows", False
    return "MacIntel", "macOS", False

def build_profile_extension(prof: dict):
    pid = prof["id"]
    pdir = Path(prof["path"])
    ext_dir = pdir / "venus_fp_ext"
    ext_dir.mkdir(parents=True, exist_ok=True)

    seed_int = int(hashlib.sha256(pid.encode("utf-8")).hexdigest()[:8], 16)
    dev = (prof.get("device_type") or "desktop").lower()
    nav_platform, uach_platform, is_mobile = _detect_os_profile(prof)

    gpu_key = "windows" if uach_platform == "Windows" else dev
    vendor, renderer = GPU_PROFILES.get(gpu_key, GPU_PROFILES["desktop"])
    touch_pts = 5 if is_mobile else 0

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
        "platform": nav_platform,
        "uachPlatform": uach_platform,
        "mobile": is_mobile,
        "dnt": "1" if prof.get("dnt") else None,
        "webrtc": prof.get("webRTC_mode", "disabled"),
    }

    (ext_dir / "manifest.json").write_text(json.dumps(MANIFEST_JSON, indent=2), encoding="utf-8")

    inject_code = f"""(() => {{
  const CFG = {json.dumps(cfg)};

  const defProp = (obj, prop, val) => {{
    try {{
      Object.defineProperty(obj, prop, {{ get: () => val, configurable: true }});
    }} catch (e) {{}}
  }};
  defProp(Navigator.prototype, "webdriver", false);
  defProp(Navigator.prototype, "platform", CFG.platform);
  defProp(Navigator.prototype, "hardwareConcurrency", CFG.cores);
  defProp(Navigator.prototype, "deviceMemory", CFG.memory);
  defProp(Navigator.prototype, "maxTouchPoints", CFG.touch);
  if (CFG.dnt) defProp(Navigator.prototype, "doNotTrack", CFG.dnt);

  if (navigator.userAgentData) {{
    const brands = [
      {{ brand: "Chromium", version: "131" }},
      {{ brand: "Google Chrome", version: "131" }},
      {{ brand: "Not A;Brand", version: "24" }}
    ];
    const uad = {{
      brands,
      mobile: CFG.mobile,
      platform: CFG.uachPlatform,
      getHighEntropyValues: async (hints) => {{
        const res = {{
          brands,
          mobile: CFG.mobile,
          platform: CFG.uachPlatform,
          platformVersion: CFG.uachPlatform === "macOS" ? "15.1.0" : (CFG.uachPlatform === "Windows" ? "15.0.0" : "15.0"),
          architecture: CFG.uachPlatform === "macOS" ? "arm" : "x86",
          bitness: "64",
          model: "",
          uaFullVersion: "131.0.6778.86",
          fullVersionList: brands.map(b => ({{ brand: b.brand, version: b.version + ".0.0.0" }}))
        }};
        if (!Array.isArray(hints)) return res;
        const out = {{}};
        for (const h of hints) if (h in res) out[h] = res[h];
        return out;
      }},
      toJSON: () => ({{ brands, mobile: CFG.mobile, platform: CFG.uachPlatform }})
    }};
    defProp(Navigator.prototype, "userAgentData", uad);
  }}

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
      const offset = ((CFG.seed % 97) + 1) * 0.0000001;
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
