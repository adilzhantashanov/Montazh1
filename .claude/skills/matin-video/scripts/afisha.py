"""afisha.py — афишадан премиум анимациялық видео (жаңа жылдық «алтын-жасыл» стиль).

Жоспар: Мәтін/<аты>.json, "look": "afisha", "poster": "Бастапқы/<афиша>.png".
Сахна түрлері: hook | venue | dates | price | host | prize | gifts | poster | cta | outro.
Әр сахна: text (экран/субтитр, *жұлдызша* = алтын сөз), tts (дауыс оқылуы), pre (алдындағы үзіліс, сек).

  python3 afisha.py voice       Мәтін/<аты>.json
  python3 afisha.py raskadrovka Мәтін/<аты>.json
  python3 afisha.py render      Мәтін/<аты>.json --max-mb 90
"""
import argparse
import math
import os
import subprocess
import sys
import wave

import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "montazh-kz", "scripts"))
import montazh as M  # noqa: E402
import matin as MT  # noqa: E402

W, H, FPS = 1080, 1920, 30
FONT_DIR = os.path.join(HERE, "..", "fonts")
SERIF = os.path.join(FONT_DIR, "PlayfairDisplay[wght].ttf")
SERIF_I = os.path.join(FONT_DIR, "PlayfairDisplay-Italic[wght].ttf")
SANS = M.FONT

# ---------------------------------------------------------------- дауыс


def cmd_voice(a):
    plan, name, wd = MT.load_plan(a.plan)
    vc = plan.get("voice", {})
    t = float(plan.get("intro", 2.0))
    scenes, wavs = [], []
    for i, sc in enumerate(plan["scenes"]):
        t += float(sc.get("pre", 0.5))
        wp = os.path.join(wd, "scene%02d.wav" % i)
        txt = MT.strip_stars(sc.get("tts") or sc["text"])
        tts(txt, wp, vc)
        dur, _ = MT.wav_info(wp)
        tmpf = os.path.join(wd, "t.txt")
        open(tmpf, "w", encoding="utf-8").write(sc["text"])
        ws = MT.word_times(M.read_text(tmpf), wp, dur, plan.get("lang", "kk"))
        post = float(sc.get("post", 0.0))
        scenes.append({"i": i, "s": round(t, 3), "speech_e": round(t + dur, 3), "e": round(t + dur + post, 3),
                       "words": [dict(w, s=round(w["s"] + t, 3), e=round(w["e"] + t, 3)) for w in ws]})
        wavs.append((wp, t))
        t += dur + post
    total = t + 0.3
    sr = 48000
    track = np.zeros(int(total * sr) + sr, np.float32)
    for wp, st in wavs:
        tmp = wp + ".raw"
        M.run(["ffmpeg", "-v", "error", "-y", "-i", wp, "-ac", "1", "-ar", str(sr), "-f", "f32le", tmp])
        x = np.fromfile(tmp, np.float32)
        os.remove(tmp)
        i0 = int(st * sr)
        track[i0:i0 + len(x)] += x[:max(0, len(track) - i0)]
    pk = np.abs(track).max() or 1
    track = track / pk * 0.89
    vp = os.path.join(wd, "voice.wav")
    write_wav(vp, track, sr)
    if vc.get("fx"):
        tmp = vp + ".fx.wav"
        M.run(["ffmpeg", "-v", "error", "-y", "-i", vp, "-af", vc["fx"] + ",atrim=0:%.3f" % total, "-ar", str(sr), "-ac", "1", tmp])
        os.replace(tmp, vp)
    M.jsave(os.path.join(wd, "timeline.json"), {"dur": round(total, 3), "scenes": scenes})
    print("дауыс дайын: %.1f сек" % total)
    for sc, tl in zip(plan["scenes"], scenes):
        print("  %5.1f–%5.1f  [%s] %s" % (tl["s"], tl["e"], sc["kind"], MT.strip_stars(sc["text"])[:60]))


def tts(text, out_wav, vc):
    from piper import SynthesisConfig
    v, _ = MT.piper_voice()
    cfg = SynthesisConfig(speaker_id=int(vc.get("speaker", 0)), length_scale=1.0 / float(vc.get("speed", 1.0)),
                          noise_scale=vc.get("noise_scale"), noise_w_scale=vc.get("noise_w"))
    with wave.open(out_wav, "wb") as wf:
        v.synthesize_wav(text, wf, syn_config=cfg)


def write_wav(path, x, sr):
    with wave.open(path, "wb") as w:
        w.setnchannels(1 if x.ndim == 1 else x.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


# ---------------------------------------------------------------- кесу (адамды фоннан бөлу)
MZPY = "/opt/mzpro/bin/python"
CUT_CODE = r'''
import sys, json, numpy as np, cv2
sys.path.insert(0, sys.argv[1])
import pro
v = pro.Vision()
im = cv2.imread(sys.argv[2])
boxes = json.loads(sys.argv[3]); out = sys.argv[4]
for name, (x0, y0, x1, y1) in boxes.items():
    c = im[y0:y1, x0:x1]
    c = cv2.resize(c, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    bl = cv2.GaussianBlur(c, (0, 0), 2); c = cv2.addWeighted(c, 1.5, bl, -0.5, 0)
    a = v.person_alpha(cv2.cvtColor(c, cv2.COLOR_BGR2RGB))
    a = cv2.GaussianBlur(a, (0, 0), 1.2); a = np.clip((a - 0.5) * 3 + 0.5, 0, 1)
    cv2.imwrite(out + "/" + name + ".png", np.dstack([c, (a * 255).astype(np.uint8)]))
print("ok")
'''


def ensure_cutouts(plan, wd):
    boxes = plan.get("cutouts", {})
    need = [k for k in boxes if not os.path.exists(os.path.join(wd, k + ".png"))]
    if not need:
        return
    pro_dir = os.path.join(HERE, "..", "..", "montazh-pro", "scripts")
    r = subprocess.run([MZPY, "-c", CUT_CODE, pro_dir, plan["poster"], __import__("json").dumps(boxes), wd],
                       capture_output=True, text=True)
    if "ok" not in r.stdout:
        M.die("адамды қию сәтсіз: " + r.stderr[-500:])


# ---------------------------------------------------------------- көмекші
def clamp(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def eo(x):  # ease-out cubic
    x = clamp(x)
    return 1 - (1 - x) ** 3


def eio(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def eback(x, s=1.7):
    x = clamp(x)
    return 1 + (s + 1) * (x - 1) ** 3 + s * (x - 1) ** 2


def hexrgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


_FC = {}


def font(path, px, wght=None):
    k = (path, px, wght)
    if k not in _FC:
        f = ImageFont.truetype(path, px)
        if wght:
            try:
                f.set_variation_by_axes([wght])
            except Exception:
                pass
        _FC[k] = f
    return _FC[k]


GOLD_STOPS = [(0.0, "#FFF7D1"), (0.28, "#F8DC82"), (0.48, "#D9A441"), (0.56, "#B07A26"),
              (0.70, "#E9BE5A"), (0.86, "#FFE6A0"), (1.0, "#A8741F")]
CREAM = (247, 236, 205)
DARK = (34, 20, 6)


def vgrad(w, h, stops):
    ys = np.linspace(0, 1, h)
    cols = np.zeros((h, 3), np.float32)
    pos = [s[0] for s in stops]
    rgb = np.array([hexrgb(s[1]) for s in stops], np.float32)
    for c in range(3):
        cols[:, c] = np.interp(ys, pos, rgb[:, c])
    return np.repeat(cols[:, None, :], w, 1)


class Sprite:
    """RGBA float (0..1, premultiplied емес) + жарқыл маскасы."""

    def __init__(self, rgba, fill=None):
        self.rgba = rgba.astype(np.float32) / 255.0 if rgba.dtype == np.uint8 else rgba
        self.fill = fill
        self.h, self.w = self.rgba.shape[:2]


def text_sprite(text, path, px, wght=None, kind="gold", tracking=0, stroke=None, glow=0.45, shadow=0.65):
    """kind: gold | dark | cream | white"""
    f = font(path, px, wght)
    pad = int(px * 0.6)
    # әріп аралығымен өлшеу
    widths = [f.getlength(ch) for ch in text]
    tw = int(sum(widths) + tracking * max(0, len(text) - 1))
    asc, desc = f.getmetrics()
    th = asc + desc
    Wd, Hd = tw + 2 * pad, th + 2 * pad
    mask = Image.new("L", (Wd, Hd), 0)
    d = ImageDraw.Draw(mask)
    sw = stroke if stroke is not None else (max(2, px // 28) if kind == "gold" else 0)
    smask = Image.new("L", (Wd, Hd), 0)
    sd = ImageDraw.Draw(smask)
    x = pad
    for ch, cw in zip(text, widths):
        d.text((x, pad), ch, font=f, fill=255)
        if sw:
            sd.text((x, pad), ch, font=f, fill=255, stroke_width=sw, stroke_fill=255)
        x += cw + tracking
    fill = np.asarray(mask, np.float32) / 255.0
    outline = np.asarray(smask, np.float32) / 255.0 if sw else fill
    out = np.zeros((Hd, Wd, 4), np.float32)
    # көлеңке
    if shadow:
        sh = cv2.GaussianBlur(outline, (0, 0), px / 14.0)
        sh = np.roll(sh, int(px / 22), 0)
        out[..., 3] = sh * shadow
    if kind == "gold" and glow:
        g = cv2.GaussianBlur(outline, (0, 0), px / 5.0) * glow
        gc = np.array(hexrgb("#FFC85A"), np.float32) / 255
        a2 = g
        out[..., :3] = out[..., :3] * (1 - a2[..., None]) + gc * a2[..., None]
        out[..., 3] = np.maximum(out[..., 3], a2)
    if sw:
        oc = np.array((40, 22, 4), np.float32) / 255
        a2 = outline
        out[..., :3] = out[..., :3] * (1 - a2[..., None]) + oc * a2[..., None]
        out[..., 3] = np.maximum(out[..., 3], a2)
    # бояу
    y0 = pad + (asc - int(px * 0.72))
    if kind == "gold":
        gh = int(px * 0.78)
        grad = vgrad(Wd, gh, GOLD_STOPS) / 255
        col = np.zeros((Hd, Wd, 3), np.float32)
        col[:] = grad[0]
        y1 = max(0, y0)
        col[y1:y1 + gh] = grad[:max(0, min(gh, Hd - y1))]
        col[y1 + gh:] = grad[-1]
        # ішкі bevel: жоғарғы жиекте жарық
        emb = cv2.GaussianBlur(fill, (0, 0), max(1, px / 60))
        dy = np.roll(emb, 2, 0) - emb
        col = np.clip(col + dy[..., None] * 0.9, 0, 1)
    else:
        c = {"dark": DARK, "cream": CREAM, "white": (255, 255, 255)}[kind]
        col = np.zeros((Hd, Wd, 3), np.float32) + np.array(c, np.float32) / 255
    out[..., :3] = out[..., :3] * (1 - fill[..., None]) + col * fill[..., None]
    out[..., 3] = np.maximum(out[..., 3], fill)
    return Sprite(out, fill)


def fit_text(text, path, px, maxw, **kw):
    s = text_sprite(text, path, px, **kw)
    while s.w - int(px * 1.2) > maxw and px > 20:
        px = int(px * 0.92)
        s = text_sprite(text, path, px, **kw)
    return s


def rrect_mask(w, h, r, ss=2):
    m = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * ss - 1, h * ss - 1), r * ss, fill=255)
    return np.asarray(m.resize((w, h), Image.LANCZOS), np.float32) / 255


def plate_sprite(w, h, r, kind="gold", border=10):
    pad = 60
    Wd, Hd = w + 2 * pad, h + 2 * pad
    out = np.zeros((Hd, Wd, 4), np.float32)
    outer = np.zeros((Hd, Wd), np.float32)
    outer[pad:pad + h, pad:pad + w] = rrect_mask(w, h, r)
    sh = cv2.GaussianBlur(outer, (0, 0), 18)
    sh = np.roll(sh, 14, 0)
    out[..., 3] = sh * 0.7
    gold = np.zeros((Hd, Wd, 3), np.float32)
    gold[pad:pad + h, pad:pad + w] = vgrad(w, h, GOLD_STOPS) / 255
    inner = np.zeros((Hd, Wd), np.float32)
    inner[pad + border:pad + h - border, pad + border:pad + w - border] = rrect_mask(w - 2 * border, h - 2 * border, max(4, r - border))
    if kind == "gold":
        body = vgrad(w, h, [(0, "#FFF0B8"), (0.45, "#F2C863"), (0.55, "#D9A443"), (1, "#F7D987")]) / 255
        fillc = np.zeros((Hd, Wd, 3), np.float32)
        fillc[pad:pad + h, pad:pad + w] = body
        thin = np.zeros((Hd, Wd), np.float32)
        b2 = border + 8
        thin[pad + b2:pad + h - b2, pad + b2:pad + w - b2] = rrect_mask(w - 2 * b2, h - 2 * b2, max(4, r - b2))
        ring = np.clip(inner - thin, 0, 1)
        col = gold * (outer - inner)[..., None] + fillc * inner[..., None]
        col = col * (1 - ring[..., None] * 0.55)
    elif kind == "red":
        body = vgrad(w, h, [(0, "#9E1A1E"), (0.5, "#6E0A10"), (1, "#3A0408")]) / 255
        fillc = np.zeros((Hd, Wd, 3), np.float32)
        fillc[pad:pad + h, pad:pad + w] = body
        col = gold * (outer - inner)[..., None] + fillc * inner[..., None]
    else:  # glass
        fillc = np.zeros((Hd, Wd, 3), np.float32) + np.array(hexrgb("#062A1C"), np.float32) / 255
        col = gold * (outer - inner)[..., None] + fillc * inner[..., None]
        outer = (outer - inner) + inner * 0.82
    a = outer
    out[..., :3] = out[..., :3] * (1 - a[..., None]) + col * np.clip(a, 1e-4, 1)[..., None] / np.clip(a, 1e-4, 1)[..., None]
    out[..., 3] = np.maximum(out[..., 3] * (1 - a), a) if kind != "glass" else np.maximum(out[..., 3] * (1 - a), a)
    shine = np.zeros((Hd, Wd), np.float32)
    shine[pad:pad + h, pad:pad + w] = rrect_mask(w, h, r)
    return Sprite(out, shine)


def compose(base, top, cx, cy):
    """Sprite үстіне sprite (орталығы cx, cy)."""
    b = base.rgba.copy()
    x0, y0 = int(cx - top.w / 2), int(cy - top.h / 2)
    xs0, ys0 = max(0, x0), max(0, y0)
    xs1, ys1 = min(base.w, x0 + top.w), min(base.h, y0 + top.h)
    t = top.rgba[ys0 - y0:ys1 - y0, xs0 - x0:xs1 - x0]
    a = t[..., 3:4]
    roi = b[ys0:ys1, xs0:xs1]
    na = a + roi[..., 3:4] * (1 - a)
    roi[..., :3] = (t[..., :3] * a + roi[..., :3] * roi[..., 3:4] * (1 - a)) / np.maximum(na, 1e-4)
    roi[..., 3:4] = na
    return Sprite(b, base.fill)


def radial(size, col, power=2.0):
    yy, xx = np.mgrid[-1:1:size * 1j, -1:1:size * 1j]
    r = np.sqrt(xx ** 2 + yy ** 2)
    a = np.clip(1 - r, 0, 1) ** power
    out = np.zeros((size, size, 4), np.float32)
    out[..., :3] = np.array(col, np.float32) / 255
    out[..., 3] = a
    return Sprite(out)


def star_sprite(size, col=(255, 240, 200)):
    yy, xx = np.mgrid[-1:1:size * 1j, -1:1:size * 1j]
    r = np.sqrt(xx ** 2 + yy ** 2) + 1e-3
    a = np.clip(0.035 / np.abs(xx * yy + 0.0008) * 0.02, 0, 1) * np.clip(1 - r, 0, 1) ** 1.5
    a = np.maximum(a, np.clip(1 - r * 5, 0, 1))
    a = np.clip(a * 1.6, 0, 1)
    out = np.zeros((size, size, 4), np.float32)
    out[..., :3] = np.array(col, np.float32) / 255
    out[..., 3] = a
    return Sprite(out)


def gift_sprite(w, body="#0E5A3A", ribbon="gold"):
    h = int(w * 0.8)
    lid = int(h * 0.22)
    Wd, Hd = w + 40, h + int(w * 0.45) + 40
    im = Image.new("RGBA", (Wd * 2, Hd * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    S = 2
    ox, oy = 20 * S, (Hd - h - 20) * S
    bc = hexrgb(body)
    dk = tuple(int(c * 0.65) for c in bc)
    d.rectangle((ox + 8 * S, oy + lid * S, ox + (w - 8) * S, oy + h * S), fill=bc + (255,))
    d.rectangle((ox + (w - 8) * S - int(w * 0.25) * S, oy + lid * S, ox + (w - 8) * S, oy + h * S), fill=dk + (255,))
    d.rectangle((ox, oy, ox + w * S, oy + lid * S), fill=tuple(min(255, int(c * 1.2)) for c in bc) + (255,))
    gcol = (236, 190, 90, 255)
    gdk = (176, 122, 38, 255)
    rw = int(w * 0.13) * S
    cx = ox + w * S // 2
    d.rectangle((cx - rw // 2, oy, cx + rw // 2, oy + h * S), fill=gcol)
    d.rectangle((ox, oy + int(lid * 0.3) * S, ox + w * S, oy + int(lid * 0.7) * S), fill=gcol)
    bw = int(w * 0.30) * S
    bh = int(w * 0.22) * S
    d.ellipse((cx - bw - rw // 4, oy - bh, cx + rw // 4, oy + bh // 4), outline=gcol, width=int(w * 0.07) * S)
    d.ellipse((cx - rw // 4, oy - bh, cx + bw + rw // 4, oy + bh // 4), outline=gcol, width=int(w * 0.07) * S)
    d.ellipse((cx - rw * 0.7, oy - rw * 0.5, cx + rw * 0.7, oy + rw * 0.6), fill=gdk)
    im = im.resize((Wd, Hd), Image.LANCZOS)
    a = np.asarray(im).astype(np.float32) / 255
    sh = cv2.GaussianBlur(a[..., 3], (0, 0), 8)
    out = np.zeros_like(a)
    out[..., 3] = np.roll(sh, 8, 0) * 0.6
    al = a[..., 3:4]
    out[..., :3] = a[..., :3]
    out[..., 3] = np.maximum(out[..., 3] * (1 - a[..., 3]), a[..., 3])
    out[..., :3] = a[..., :3] * (al > 0)
    return Sprite(out)


def coin_sprite(d=90):
    S = 3
    im = Image.new("RGBA", (d * S, d * S), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    dr.ellipse((0, 0, d * S - 1, d * S - 1), fill=(176, 120, 30, 255))
    dr.ellipse((5 * S, 5 * S, (d - 5) * S, (d - 5) * S), fill=(246, 204, 96, 255))
    dr.ellipse((13 * S, 13 * S, (d - 13) * S, (d - 13) * S), outline=(196, 140, 44, 255), width=3 * S)
    f = font(SERIF, int(d * 0.55) * S, 900)
    dr.text((d * S / 2, d * S / 2), "₸", font=f, fill=(150, 98, 20, 255), anchor="mm")
    im = im.resize((d, d), Image.LANCZOS)
    return Sprite(np.asarray(im).astype(np.float32) / 255)


# ---------------------------------------------------------------- кадр құрастырушы
class Frame:
    def __init__(self, base):
        self.f = base  # float32 RGB 0..1
        self.ga = 1.0
        self.gs = 1.0
        self.gy = 0.0

    def over(self, sp, cx, cy, alpha=1.0, scale=1.0, sx=None, sy=None, shine=None, add=False, rot=0.0):
        alpha *= self.ga
        if alpha <= 0.003:
            return
        scale *= self.gs
        cx = W / 2 + (cx - W / 2) * self.gs
        cy = H / 2 + (cy - H / 2) * self.gs + self.gy
        img, fill = sp.rgba, sp.fill
        kx = scale * (sx if sx is not None else 1.0)
        ky = scale * (sy if sy is not None else 1.0)
        if rot:
            Mx = cv2.getRotationMatrix2D((sp.w / 2, sp.h / 2), rot, 1.0)
            img = cv2.warpAffine(img, Mx, (sp.w, sp.h), flags=cv2.INTER_LINEAR)
        if abs(kx - 1) > 0.004 or abs(ky - 1) > 0.004:
            nw, nh = max(1, int(sp.w * kx)), max(1, int(sp.h * ky))
            img = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if kx < 1 else cv2.INTER_LINEAR)
            if fill is not None and shine is not None:
                fill = cv2.resize(fill, (nw, nh), interpolation=cv2.INTER_LINEAR)
        h, w = img.shape[:2]
        x0, y0 = int(round(cx - w / 2)), int(round(cy - h / 2))
        xs0, ys0, xs1, ys1 = max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h)
        if xs1 <= xs0 or ys1 <= ys0:
            return
        t = img[ys0 - y0:ys1 - y0, xs0 - x0:xs1 - x0]
        roi = self.f[ys0:ys1, xs0:xs1]
        a = t[..., 3:4] * alpha
        if add:
            roi += t[..., :3] * a
        else:
            roi *= (1 - a)
            roi += t[..., :3] * a
        if shine is not None and fill is not None and -0.3 < shine < 1.3:
            fl = fill[ys0 - y0:ys1 - y0, xs0 - x0:xs1 - x0]
            yy, xx = np.mgrid[ys0 - y0:ys1 - y0, xs0 - x0:xs1 - x0]
            pos = (xx + (h - yy) * 0.35) / (w + h * 0.35)
            band = np.clip(1 - np.abs(pos - shine) / 0.07, 0, 1) ** 1.5
            roi += (band * fl * alpha * 0.85)[..., None] * np.array([1.0, 0.97, 0.88], np.float32)


# ---------------------------------------------------------------- бөлшектер
class Particles:
    def __init__(self, seed=7):
        r = np.random.default_rng(seed)
        # қар: үш қабат (жарты өлшемде)
        self.snow = []
        for n, rr, sp, al in ((140, (0.8, 1.5), (25, 45), 0.55), (70, (1.5, 2.6), (50, 80), 0.75), (16, (3.2, 5.0), (95, 130), 0.85)):
            self.snow.append(dict(x=r.uniform(0, W / 2, n), y=r.uniform(0, H / 2, n), r=r.uniform(*rr, n),
                                  v=r.uniform(*sp, n), A=r.uniform(4, 18, n), fq=r.uniform(0.3, 1.0, n),
                                  ph=r.uniform(0, 6.28, n), al=al))
        # боке
        n = 26
        self.bok = dict(x=r.uniform(0, W, n), y=r.uniform(0, H, n), s=r.integers(0, 4, n), v=r.uniform(6, 22, n),
                        ph=r.uniform(0, 6.28, n), fq=r.uniform(0.3, 0.9, n), c=r.integers(0, 3, n), a=r.uniform(0.10, 0.28, n))
        self.bok_sp = []
        cols = [(255, 196, 90), (255, 224, 150), (190, 220, 120)]
        for size in (60, 90, 130, 180):
            row = []
            for c in cols:
                yy, xx = np.mgrid[-1:1:size * 1j, -1:1:size * 1j]
                rr2 = np.sqrt(xx ** 2 + yy ** 2)
                a = np.clip((1 - rr2) * 6, 0, 1) * (0.55 + 0.45 * np.clip(rr2, 0, 1) ** 3)
                a = cv2.GaussianBlur(a.astype(np.float32), (0, 0), size / 40)
                o = np.zeros((size, size, 4), np.float32)
                o[..., :3] = np.array(c, np.float32) / 255
                o[..., 3] = a
                row.append(Sprite(o))
            self.bok_sp.append(row)

    def snow_layer(self, t, boost=1.0):
        lay = np.zeros((H // 2, W // 2), np.float32)
        for L in self.snow:
            y = (L["y"] + L["v"] * t) % (H / 2 + 20) - 10
            x = (L["x"] + L["A"] * np.sin(L["fq"] * t + L["ph"]) + 8 * t) % (W / 2 + 20) - 10
            for xi, yi, ri in zip(x, y, L["r"]):
                cv2.circle(lay, (int(xi * 4), int(yi * 4)), max(1, int(ri * 4)), L["al"] * boost, -1, cv2.LINE_AA, 2)
        lay = cv2.GaussianBlur(lay, (0, 0), 0.9)
        return cv2.resize(lay, (W, H), interpolation=cv2.INTER_LINEAR)

    def bokeh(self, fr, t):
        B = self.bok
        for i in range(len(B["x"])):
            y = (B["y"][i] - B["v"][i] * t) % (H + 200) - 100
            x = B["x"][i] + 20 * math.sin(0.2 * t + B["ph"][i])
            a = B["a"][i] * (0.6 + 0.4 * math.sin(B["fq"][i] * t * 2 + B["ph"][i]))
            fr.over(self.bok_sp[B["s"][i]][B["c"][i]], x, y, a, add=True)


class Fireworks:
    def __init__(self, bursts, seed=3):
        r = np.random.default_rng(seed)
        self.b = []
        pal = [(255, 214, 120), (255, 245, 220), (255, 120, 90), (255, 190, 70), (190, 255, 170)]
        for (t0, x, y, n, scale) in bursts:
            ang = r.uniform(0, 2 * np.pi, n)
            sp = np.sqrt(r.uniform(0.15, 1, n)) * 520 * scale
            col = np.array(pal[r.integers(0, len(pal))], np.float32) / 255
            col2 = np.array(pal[r.integers(0, len(pal))], np.float32) / 255
            mix = r.uniform(0, 1, n) < 0.3
            cols = np.where(mix[:, None], col2[None], col[None])
            self.b.append(dict(t0=t0, x=x, y=y, vx=np.cos(ang) * sp, vy=np.sin(ang) * sp, life=r.uniform(1.4, 2.2, n),
                               col=cols, fl=r.uniform(8, 20, n), launch=0.55))

    def active(self, t):
        return any(-0.6 < t - b["t0"] < 2.4 for b in self.b)

    def layer(self, t):
        lay = np.zeros((H // 2, W // 2, 3), np.float32)
        k, g = 1.7, 260.0
        any_ = False
        for b in self.b:
            tau = t - b["t0"]
            if -b["launch"] < tau < 0:  # көтерілу ізі
                any_ = True
                p = 1 + tau / b["launch"]
                y = (H + 50) + (b["y"] - H - 50) * eo(p)
                y2 = (H + 50) + (b["y"] - H - 50) * eo(max(0, p - 0.12))
                cv2.line(lay, (int(b["x"] / 2), int(y2 / 2)), (int(b["x"] / 2), int(y / 2)), (0.9, 0.8, 0.5), 2, cv2.LINE_AA)
            if 0 <= tau < 2.4:
                any_ = True

                def pos(tt):
                    e = (1 - np.exp(-k * tt)) / k
                    return b["x"] + b["vx"] * e, b["y"] + b["vy"] * e + 0.5 * g * tt * tt * 0.6

                x1, y1 = pos(tau)
                x0, y0 = pos(max(0, tau - 0.10))
                br = np.clip(1 - tau / b["life"], 0, 1) ** 1.4
                br = br * np.where(tau > 0.6 * b["life"], 0.5 + 0.5 * np.sin(b["fl"] * tau * 6.28), 1)
                for i in range(len(x1)):
                    if br[i] <= 0.02:
                        continue
                    c = tuple(float(v * br[i] * 1.6) for v in b["col"][i])
                    cv2.line(lay, (int(x0[i] / 2), int(y0[i] / 2)), (int(x1[i] / 2), int(y1[i] / 2)), c, 2, cv2.LINE_AA)
                if tau < 0.18:
                    fl = 1 - tau / 0.18
                    cv2.circle(lay, (int(b["x"] / 2), int(b["y"] / 2)), 40, (fl, fl * 0.9, fl * 0.6), -1, cv2.LINE_AA)
        if not any_:
            return None
        glow = cv2.GaussianBlur(lay, (0, 0), 7)
        lay = lay + glow * 1.6
        return cv2.resize(lay, (W, H), interpolation=cv2.INTER_LINEAR)


# ---------------------------------------------------------------- рендерер
class Afisha:
    def __init__(self, plan, tl, wd):
        self.plan, self.tl, self.wd = plan, tl, wd
        self.sc = plan["scenes"]
        self.T = tl["dur"]
        # сахна терезелері
        self.win = []
        for i, s in enumerate(tl["scenes"]):
            st = s["s"] - 0.45 if i else float(plan.get("intro", 2.0)) - 0.15
            self.win.append(st)
        self.win.append(self.T + 1)
        self.P = Particles()
        self.cache = {}
        self.build_assets()
        self.build_fireworks()
        self.subs = []
        for i, s in enumerate(tl["scenes"]):
            if self.sc[i]["kind"] in ("outro", "host"):
                continue
            ws = []
            for w in s["words"]:
                if ws and ws[-1]["w"].isdigit() and len(w["w"].strip(".,!")) == 3 and w["w"][:3].isdigit():
                    ws[-1] = dict(ws[-1], w=ws[-1]["w"] + "\u00a0" + w["w"], e=w["e"], a=ws[-1]["a"] or w["a"])
                else:
                    ws.append(dict(w, w=w["w"].replace("—", " —")))
            for ch in M.chunk_words(ws, max_words=4, max_chars=24):
                self.subs.append(ch)

    # ------------------------------------------------ ассеттер
    def build_assets(self):
        poster = cv2.cvtColor(cv2.imread(self.plan["poster"]), cv2.COLOR_BGR2RGB).astype(np.float32) / 255
        self.poster = poster
        ph, pw = poster.shape[:2]
        # фон: бұлыңғыр афиша + изумруд градиент
        sc = max(W * 1.1 / pw, H * 1.1 / ph)
        bg = cv2.resize(poster, (int(pw * sc), int(ph * sc)), interpolation=cv2.INTER_LINEAR)
        bg = cv2.GaussianBlur(bg, (0, 0), 38)
        bg = bg * 0.38
        gray = bg.mean(2, keepdims=True)
        bg = np.clip(gray + (bg - gray) * 1.6, 0, 1)
        hh, ww = bg.shape[:2]
        yy, xx = np.mgrid[0:hh, 0:ww]
        r = np.sqrt(((xx - ww / 2) / (ww * 0.6)) ** 2 + ((yy - hh * 0.45) / (hh * 0.55)) ** 2)
        em = np.array(hexrgb("#0C4A30"), np.float32) / 255
        bg = bg + em * np.clip(1 - r, 0, 1)[..., None] ** 1.2 * 0.75
        dark = np.array(hexrgb("#02100A"), np.float32) / 255
        bg = bg * 0.8 + dark * 0.2
        self.bg = bg.astype(np.float32)
        r2 = np.sqrt(((np.mgrid[0:H, 0:W][1] - W / 2) / (W * 0.62)) ** 2 + ((np.mgrid[0:H, 0:W][0] - H / 2) / (H * 0.6)) ** 2)
        self.vign = (1 - 0.6 * np.clip(r2 - 0.45, 0, 1) ** 1.4)[..., None].astype(np.float32)
        # жиектеме
        fr = np.zeros((H, W, 4), np.float32)
        gold = vgrad(W, H, [(0, "#F7DA8A"), (0.5, "#C8913A"), (1, "#F7DA8A")]) / 255
        m = np.zeros((H, W), np.float32)
        for ins, th in ((26, 3), (38, 1)):
            cv2.rectangle(m, (ins, ins), (W - ins, H - ins), 1.0, th, cv2.LINE_AA)
        for (cx, cy) in ((32, 32), (W - 32, 32), (32, H - 32), (W - 32, H - 32)):
            pts = np.array([(cx, cy - 16), (cx + 16, cy), (cx, cy + 16), (cx - 16, cy)], np.int32)
            cv2.fillConvexPoly(m, pts, 1.0, cv2.LINE_AA)
        fr[..., :3] = gold
        fr[..., 3] = m * 0.8
        self.border = Sprite(fr)
        # тексттер
        b = self.plan.get("brand", {})
        self.logo = text_sprite(b.get("logo", ""), SERIF_I, 190, 900)
        self.logo_sub = text_sprite(b.get("sub", "").upper(), SANS, 44, 700, kind="cream", tracking=14, shadow=0.8)
        self.halo = radial(900, (255, 205, 110), 2.2)
        self.halo_s = radial(500, (255, 220, 150), 2.0)
        self.star = star_sprite(120)
        self.star_s = star_sprite(70)
        self.coin = coin_sprite(96)
        self.gifts = [gift_sprite(190, "#0E5A3A"), gift_sprite(150, "#8E1219"), gift_sprite(170, "#E9E2D0")]
        # жарық сәулелері
        n, S = 18, 1500
        rays = np.zeros((S, S), np.float32)
        c = S // 2
        for i in range(n):
            a0 = 2 * math.pi * i / n
            pts = np.array([(c, c), (c + S * math.cos(a0 - 0.06), c + S * math.sin(a0 - 0.06)),
                            (c + S * math.cos(a0 + 0.06), c + S * math.sin(a0 + 0.06))], np.int32)
            cv2.fillConvexPoly(rays, pts, 1.0, cv2.LINE_AA)
        rays = cv2.GaussianBlur(rays, (0, 0), 10)
        yy, xx = np.mgrid[0:S, 0:S]
        rr = np.sqrt((xx - c) ** 2 + (yy - c) ** 2) / c
        rays *= np.clip(1 - rr, 0, 1) ** 1.3
        ro = np.zeros((S, S, 4), np.float32)
        ro[..., :3] = np.array((255, 214, 140), np.float32) / 255
        ro[..., 3] = rays
        self.rays = ro
        # адамдар
        self.cut = {}
        for k in self.plan.get("cutouts", {}):
            im = cv2.imread(os.path.join(self.wd, k + ".png"), cv2.IMREAD_UNCHANGED)
            im = cv2.cvtColor(im, cv2.COLOR_BGRA2RGBA).astype(np.float32) / 255
            h = im.shape[0]
            w_ = im.shape[1]
            if k == "host":
                fade = np.clip((np.arange(h) - h * 0.68) / (h * 0.30), 0, 1) ** 1.2
                im[..., 3] *= (1 - fade)[:, None]
                fx = np.clip((np.arange(w_) - w_ * 0.90) / (w_ * 0.10), 0, 1)
                im[..., 3] *= (1 - fx)[None, :]
            # жиек жарығы (rim light)
            a = im[..., 3]
            rim = np.clip(a - cv2.GaussianBlur(a, (0, 0), 6), 0, 1)
            im[..., :3] = np.clip(im[..., :3] + rim[..., None] * np.array([1.0, 0.85, 0.5]) * 0.9, 0, 1)
            self.cut[k] = Sprite(im)
        # афиша рамкамен
        pw2 = 640
        ph2 = int(ph * pw2 / pw)
        pp = cv2.resize(poster, (pw2, ph2), interpolation=cv2.INTER_AREA)
        bw = 12
        fr2 = np.zeros((ph2 + 2 * bw, pw2 + 2 * bw, 4), np.float32)
        fr2[..., :3] = vgrad(pw2 + 2 * bw, ph2 + 2 * bw, GOLD_STOPS) / 255
        fr2[..., 3] = 1
        fr2[bw:-bw, bw:-bw, :3] = pp
        self.poster_sp = Sprite(fr2, np.ones(fr2.shape[:2], np.float32))
        self.poster_glow = radial(1400, (255, 200, 110), 1.6)

    def S(self, key, maker):
        if key not in self.cache:
            self.cache[key] = maker()
        return self.cache[key]

    def build_fireworks(self):
        tl = self.tl["scenes"]
        bursts = [(0.35, 300, 520, 110, 1.0), (1.05, 790, 430, 110, 1.0), (1.7, 540, 300, 90, 0.8)]
        for i, sc in enumerate(self.sc):
            k = sc["kind"]
            if k == "hook":
                tb = self.wt(i, 1)
                bursts += [(tb, 230, 560, 100, 1.0), (tb + 0.25, 860, 520, 100, 1.0), (tb + 1.2, 540, 360, 80, 0.8)]
            if k == "poster":
                s = tl[i]["s"]
                bursts += [(s + 0.3, 170, 520, 80, 0.8), (s + 0.9, 910, 600, 80, 0.8), (s + 2.0, 160, 1150, 70, 0.7), (s + 2.6, 920, 1250, 70, 0.7)]
            if k == "outro":
                s = tl[i]["s"]
                for j, (x, y) in enumerate(((230, 300), (850, 280), (540, 1500), (180, 1430), (900, 1420), (540, 230))):
                    bursts.append((s + 0.2 + j * 0.55, x, y, 110, 1.05))
        self.fw = Fireworks(bursts)

    def wt(self, i, k):
        ws = self.tl["scenes"][i]["words"]
        k = min(k, len(ws) - 1)
        return ws[k]["s"]

    def wfind(self, i, prefix, default=None):
        for w in self.tl["scenes"][i]["words"]:
            if w["w"].lower().strip("«»*!.,—").startswith(prefix.lower().strip("«»")):
                return w["s"]
        return default if default is not None else self.tl["scenes"][i]["s"]

    # ------------------------------------------------ кадр
    def frame(self, t):
        # фон (жылжу)
        hh, ww = self.bg.shape[:2]
        ox = int((ww - W) / 2 + math.sin(t * 0.11) * (ww - W) * 0.45)
        oy = int((hh - H) / 2 + math.cos(t * 0.08) * (hh - H) * 0.45)
        fr = Frame(self.bg[oy:oy + H, ox:ox + W].copy())
        self.P.bokeh(fr, t)
        # сахналар
        cur = max(0, np.searchsorted(self.win, t, side="right") - 1)
        if t < self.win[0]:
            self.draw_intro(fr, t)
        else:
            for i in (cur - 1, cur):
                if i < 0 or i >= len(self.sc):
                    continue
                st, en = self.win[i], self.win[i + 1]
                if t > en + 0.5:
                    continue
                pin = eo((t - st) / 0.5)
                pout = eio((t - en) / 0.45) if t > en else 0.0
                fr.ga = pin * (1 - pout)
                fr.gs = 1.0 + 0.08 * pout
                fr.gy = 0.0
                getattr(self, "draw_" + self.sc[i]["kind"])(fr, t, i, t - st)
                fr.ga, fr.gs, fr.gy = 1.0, 1.0, 0.0
            self.draw_header(fr, t)
        # отшашу
        lay = self.fw.layer(t) if self.fw.active(t) else None
        if lay is not None:
            fr.f += lay
        # қар
        boost = 1.0
        snow = self.P.snow_layer(t, boost)
        fr.f += (1 - fr.f) * snow[..., None] * 0.9
        fr.f *= self.vign
        # ауысу жарығы
        for st in self.win[1:-1]:
            d = t - st
            if -0.25 < d < 0.55:
                k = math.exp(-((d - 0.1) / 0.18) ** 2) * 0.22
                fr.f += k * np.array([1.0, 0.8, 0.45], np.float32)
        fr.over(self.border, W / 2, H / 2, 0.75 * clamp(t / 1.5))
        self.draw_subs(fr, t)
        # қара түстен шығу/кіру
        f = clamp(t / 0.5) * clamp((self.T - t) / 0.7)
        out = np.clip(fr.f * f, 0, 1)
        return (out * 255).astype(np.uint8)

    # ------------------------------------------------ элементтер
    def sparkles(self, fr, t, t0, cx, cy, rx, ry, n=6, seed=0):
        r = np.random.default_rng(seed)
        for j in range(n):
            ph = r.uniform(0, 1.6)
            per = r.uniform(1.1, 1.8)
            lt = (t - t0 - ph) % per
            if t - t0 - ph < 0:
                continue
            k = math.sin(math.pi * clamp(lt / 0.7))
            if k <= 0:
                continue
            x = cx + r.uniform(-rx, rx)
            y = cy + r.uniform(-ry, ry)
            fr.over(self.star if j % 2 else self.star_s, x, y, k, scale=0.6 + 0.6 * k, add=True)

    def ring(self, fr, t, t0, cx, cy, r0=80, r1=520, dur=0.8):
        p = (t - t0) / dur
        if not 0 <= p <= 1:
            return
        rad = int(r0 + (r1 - r0) * eo(p))
        lay = np.zeros((H // 2, W // 2), np.float32)
        cv2.circle(lay, (int(cx / 2), int(cy / 2)), rad // 2, 1.0, 3, cv2.LINE_AA)
        lay = cv2.GaussianBlur(lay, (0, 0), 2)
        lay = cv2.resize(lay, (W, H))
        fr.f += lay[..., None] * (1 - p) * 0.8 * np.array([1.0, 0.85, 0.5], np.float32) * fr.ga

    def pop_text(self, fr, sp, t, t0, cx, cy, dur=0.55, back=True, shine_at=0.25, rise=40, alpha=1.0):
        p = (t - t0) / dur
        if p < 0:
            return
        sc = (0.55 + 0.45 * eback(p)) if back else (0.92 + 0.08 * eo(p))
        a = clamp(p * 2.2) * alpha
        sh = (t - t0 - shine_at) / 0.9
        fr.over(sp, cx, cy + rise * (1 - eo(p)), a, scale=sc, shine=sh * 1.6 - 0.3)

    def draw_header(self, fr, t):
        t0 = self.win[0]
        p = eio((t - (t0 - 0.35)) / 0.8)
        y_big, y_small = 820, 285
        kind = self.sc[self.idx(t)]["kind"]
        hide = 0.0
        pi = self.find("poster")
        if pi is not None:
            st, en = self.win[pi], self.win[pi + 1]
            hide = clamp((t - st) / 0.4) * (1 - clamp((t - en) / 0.4))
        oi = self.find("outro")
        back = 0.0
        if oi is not None:
            back = eio((t - self.win[oi]) / 0.9)
        y = y_big + (y_small - y_big) * p
        s = 1.0 + (0.42 - 1.0) * p
        y = y + (470 - y) * back
        s = s + (0.85 - s) * back
        # Baibol айтылғанда пульс
        vi = self.find("venue")
        pulse = 0.0
        if vi is not None:
            tb = self.wfind(vi, "«baibol", None)
            pulse = math.exp(-((t - tb - 0.25) / 0.3) ** 2) if tb else 0
        a = 1 - hide
        sh = None
        if vi is not None and kind == "venue":
            sh = (t - self.wfind(vi, "«baibol")) / 0.9 * 1.6 - 0.3
        if back > 0:
            sh = (t - self.win[oi] - 0.6) / 0.9 * 1.6 - 0.3
        fr.over(self.halo_s, W / 2, y, 0.25 * a * s, scale=1.6 * s, add=True)
        fr.over(self.logo, W / 2, y, a, scale=s * (1 + 0.12 * pulse), shine=sh)
        fr.over(self.logo_sub, W / 2, y + 120 * s, a, scale=s * 1.15)

    def idx(self, t):
        return int(min(len(self.sc) - 1, max(0, np.searchsorted(self.win, t, side="right") - 1)))

    def find(self, kind):
        for i, s in enumerate(self.sc):
            if s["kind"] == kind:
                return i
        return None

    def draw_intro(self, fr, t):
        p = eo((t - 0.6) / 1.0)
        fr.over(self.halo, W / 2, 820, 0.35 * p, scale=1.0, add=True)
        a = clamp((t - 0.6) / 0.6)
        s = 0.8 + 0.2 * eback((t - 0.6) / 0.9)
        fr.over(self.logo, W / 2, 820, a, scale=s, shine=(t - 1.0) / 1.0 * 1.6 - 0.3)
        fr.over(self.logo_sub, W / 2, 940, clamp((t - 1.1) / 0.5), scale=1.15)
        self.sparkles(fr, t, 0.8, W / 2, 820, 330, 120, 7, 11)

    def draw_hook(self, fr, t, i, lt):
        sc = self.sc[i]
        A = self.S(("h1", i), lambda: text_sprite(sc["line1"], SERIF, 150, 800))
        B = self.S(("hb", i), lambda: text_sprite(sc["big"], SERIF, 400, 900))
        C = self.S(("h2", i), lambda: text_sprite(sc["line2"], SERIF, 150, 800))
        t1 = self.wt(i, 0)
        tb = self.wt(i, 1)
        t2 = self.wt(i, 2)
        fr.over(self.halo, W / 2, 880, 0.4 * clamp((t - tb) / 0.4), scale=1.1, add=True)
        self.pop_text(fr, A, t, t1, W / 2, 590, back=False)
        breath = 1 + 0.015 * math.sin((t - tb) * 2.2)
        p = (t - tb) / 0.6
        if p >= 0:
            fr.over(B, W / 2, 880, clamp(p * 3), scale=(0.3 + 0.7 * eback(p, 2.2)) * breath, shine=(t - tb - 0.4) / 0.9 * 1.6 - 0.3)
        self.ring(fr, t, tb, W / 2, 880)
        self.pop_text(fr, C, t, t2, W / 2, 1170, back=False)
        self.sparkles(fr, t, tb, W / 2, 880, 420, 200, 8, 21)

    def draw_venue(self, fr, t, i, lt):
        sc = self.sc[i]
        A = self.S(("v1", i), lambda: text_sprite(sc["line1"], SANS, 46, 700, kind="cream", tracking=10, shadow=0.8))
        B = self.S(("v2", i), lambda: fit_text(sc["line2"], SERIF, 128, 940, wght=800))
        C = self.S(("v3", i), lambda: fit_text(sc["line3"], SERIF, 170, 980, wght=900))
        st = self.win[i]
        self.pop_text(fr, A, t, st + 0.35, W / 2, 600, back=False, rise=20)
        t2 = self.wfind(i, "жаңа", st + 1.5)
        t3 = self.wfind(i, "корпоратив", t2 + 0.8)
        self.pop_text(fr, B, t, min(t2, t3 - 0.5), W / 2, 790, back=False)
        fr.over(self.halo, W / 2, 980, 0.3 * clamp((t - t3) / 0.5), scale=1.0, add=True)
        self.pop_text(fr, C, t, t3 - 0.1, W / 2, 985, dur=0.6)
        self.divider(fr, t, t3 + 0.2, 1150)
        self.sparkles(fr, t, t3, W / 2, 985, 460, 90, 7, 31)

    def divider(self, fr, t, t0, y):
        p = eo((t - t0) / 0.7)
        if p <= 0:
            return
        sp = self.S("div", lambda: self.make_divider())
        w = int(sp.w * p)
        if w < 4:
            return
        x0 = (sp.w - w) // 2
        sub = Sprite(sp.rgba[:, x0:x0 + w].copy())
        fr.over(sub, W / 2, y, 1.0)

    def make_divider(self):
        w, h = 700, 80
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for side in (-1, 1):
            for k in range(60):
                x0 = w / 2 + side * (44 + k * 4.5)
                a = int(255 * (1 - k / 60))
                d.line((x0, h / 2, x0 + side * 4.5, h / 2), fill=(236, 196, 104, a), width=3)
            d.polygon([(w / 2 + side * 34, h / 2), (w / 2 + side * 26, h / 2 - 6), (w / 2 + side * 18, h / 2), (w / 2 + side * 26, h / 2 + 6)], fill=(236, 196, 104, 255))
        try:
            fs = font("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 44)
            d.text((w / 2, h / 2), "❄", font=fs, fill=(250, 226, 160, 255), anchor="mm")
        except Exception:
            pass
        return Sprite(np.asarray(im).astype(np.float32) / 255)

    def label(self, i, key, text, px=46):
        return self.S((key, i), lambda: text_sprite(text, SANS, px, 700, kind="cream", tracking=12, shadow=0.8))

    def draw_dates(self, fr, t, i, lt):
        sc = self.sc[i]
        st = self.win[i]
        L = self.label(i, "dl", sc["label"])
        self.pop_text(fr, L, t, st + 0.3, W / 2, 560, back=False, rise=20)

        def mk():
            pl = plate_sprite(760, 470, 46, "gold", 12)
            pl = compose(pl, text_sprite(sc["big"], SERIF, 230, 900, kind="dark", shadow=0.0), pl.w / 2, pl.h / 2 - 40)
            pl = compose(pl, text_sprite(sc["small"], SERIF, 92, 800, kind="dark", shadow=0.0), pl.w / 2, pl.h / 2 + 140)
            return pl
        P = self.S(("dp", i), mk)
        t0 = max(st + 0.5, self.wt(i, 1) - 0.15)
        p = (t - t0) / 0.7
        if p >= 0:
            fr.over(self.halo, W / 2, 900, 0.3 * clamp(p), add=True)
            fr.over(P, W / 2, 900, clamp(p * 3), sx=1.0, sy=max(0.02, eback(p, 1.4)), shine=(t - t0 - 0.5) / 1.0 * 1.6 - 0.3)
            self.sparkles(fr, t, t0, W / 2, 900, 420, 260, 7, 41)

    def draw_price(self, fr, t, i, lt):
        sc = self.sc[i]
        st = self.win[i]
        L = self.label(i, "pl", sc["label"])
        self.pop_text(fr, L, t, st + 0.3, W / 2, 600, back=False, rise=20)
        t0 = max(st + 0.5, self.wt(i, 1) - 0.25)
        p = (t - t0) / 0.6
        if p < 0:
            return
        pl = self.S(("pp", i), lambda: plate_sprite(780, 420, 46, "gold", 12))
        # ленталар
        fr.over(self.halo, W / 2, 930, 0.3 * clamp(p), add=True)
        self.coins_burst(fr, t, t0 + 1.15, W / 2, 930, 14, 51)
        sc_ = 0.5 + 0.5 * eback(p)
        fr.over(pl, W / 2, 930, clamp(p * 3), scale=sc_, shine=(t - t0 - 1.1) / 1.0 * 1.6 - 0.3)
        cp = eo((t - t0 - 0.15) / 1.0)
        val = int(round(sc["value"] * cp / 250.0)) * 250 if cp < 1 else sc["value"]
        txt = "{:,}".format(val).replace(",", " ")
        N = self.S(("pn", txt), lambda: text_sprite(txt, SERIF, 210, 900, kind="dark", shadow=0.0))
        fr.over(N, W / 2, 930 - 45 * sc_, clamp(p * 3), scale=sc_)
        U = self.S(("pu", i), lambda: text_sprite(sc["small"], SERIF, 84, 800, kind="dark", shadow=0.0))
        fr.over(U, W / 2, 930 + 120 * sc_, clamp(p * 3), scale=sc_)
        self.sparkles(fr, t, t0 + 1.1, W / 2, 930, 420, 230, 6, 52)

    def coins_burst(self, fr, t, t0, cx, cy, n, seed):
        tau = t - t0
        if not 0 <= tau < 2.2:
            return
        r = np.random.default_rng(seed)
        for j in range(n):
            ang = r.uniform(-math.pi * 0.95, -math.pi * 0.05)
            sp = r.uniform(500, 1000)
            x = cx + math.cos(ang) * sp * tau
            y = cy + math.sin(ang) * sp * tau + 0.5 * 1800 * tau * tau
            rot = r.uniform(4, 9) * tau + r.uniform(0, 6)
            a = clamp(1 - (tau - 1.4) / 0.8)
            fr.over(self.coin, x, y, a, scale=r.uniform(0.6, 1.0), sx=max(0.15, abs(math.cos(rot))))

    def draw_host(self, fr, t, i, lt):
        sc = self.sc[i]
        st = self.win[i]
        sp = self.cut.get("host")
        cy_img = 820
        p = eo(lt / 0.9)
        # сәулелер
        ang = t * 9
        Mx = cv2.getRotationMatrix2D((750, 750), ang, 1.0)
        rays = Sprite(cv2.warpAffine(self.rays, Mx, (1500, 1500)))
        fr.over(rays, W / 2, 760, 0.45 * p, add=True)
        fr.over(self.halo, W / 2, 760, 0.45 * p, scale=1.1, add=True)
        if sp is not None:
            s = 860 / sp.w * (1 + 0.025 * lt / 4)
            fr.over(sp, W / 2, cy_img + 180 * (1 - p), clamp(lt / 0.5), scale=s)
        L = self.S(("hl", i), lambda: self.label_plate(sc["label"]))
        self.pop_text(fr, L, t, st + 0.5, W / 2, 1255, back=True, rise=0)
        N = self.S(("hn", i), lambda: fit_text(sc["name"], SERIF_I, 160, 960, wght=900))
        tn = self.wfind(i, "мирас", st + 1.2)
        self.pop_text(fr, N, t, tn - 0.1, W / 2, 1420, dur=0.55)
        self.sparkles(fr, t, tn, W / 2, 1420, 420, 80, 6, 61)
        self.sparkles(fr, t, st + 0.5, W / 2, 700, 380, 300, 5, 62)

    def label_plate(self, text):
        tx = text_sprite(text, SERIF_I, 56, 800, kind="dark", shadow=0.0)
        pl = plate_sprite(tx.w - 40, 96, 18, "gold", 5)
        return compose(pl, tx, pl.w / 2, pl.h / 2 - 2)

    def draw_prize(self, fr, t, i, lt):
        sc = self.sc[i]
        st = self.win[i]
        p = (t - st - 0.2) / 0.65
        if p < 0:
            return
        cy = 880
        pl = self.S(("rp", i), lambda: plate_sprite(880, 600, 50, "red", 14))
        s = 0.5 + 0.5 * eback(p)
        a = clamp(p * 3)
        fr.over(self.halo, W / 2, cy, 0.35 * clamp(p), scale=1.2, add=True)
        self.coin_rain(fr, t, max(st + 0.4, self.wt(i, 2) - 0.1) + 1.0)
        fr.over(pl, W / 2, cy, a, scale=s)
        T = self.S(("rt", i), lambda: text_sprite(sc["top"], SERIF_I, 76, 800))
        fr.over(T, W / 2, cy - 200 * s, a, scale=s)
        t0 = max(st + 0.4, self.wt(i, 2) - 0.1)
        cp = eo((t - t0) / 1.1)
        val = int(round(sc["value"] * cp / 1000.0)) * 1000 if cp < 1 else sc["value"]
        txt = "{:,}".format(val).replace(",", " ")
        N = self.S(("rn", txt), lambda: text_sprite(txt, SERIF, 200, 900))
        fr.over(N, W / 2, cy - 30 * s, a, scale=s, shine=(t - t0 - 1.1) / 0.9 * 1.6 - 0.3)
        U = self.S(("ru", i), lambda: text_sprite(sc["small"], SERIF, 86, 800))
        fr.over(U, W / 2, cy + 140 * s, a, scale=s)
        tr = self.wfind(i, "ақшалай", t0 + 1.0)

        def mkr():
            tx = text_sprite(sc["ribbon"], SERIF, 62, 900, kind="dark", shadow=0.0)
            pl2 = plate_sprite(tx.w - 20, 120, 22, "gold", 6)
            return compose(pl2, tx, pl2.w / 2, pl2.h / 2 - 2)
        R = self.S(("rr", i), mkr)
        pr = (t - tr + 0.15) / 0.5
        if pr >= 0:
            fr.over(R, W / 2, cy + 300, clamp(pr * 3), sx=max(0.02, eback(pr)), sy=1.0, shine=(t - tr - 0.3) / 0.9 * 1.6 - 0.3)
        self.sparkles(fr, t, t0 + 1.0, W / 2, cy, 460, 320, 8, 71)

    def coin_rain(self, fr, t, t0):
        tau = t - t0
        if tau < 0:
            return
        r = np.random.default_rng(81)
        for j in range(22):
            d = r.uniform(0, 2.5)
            lt = tau - d
            if lt < 0:
                continue
            x = r.uniform(80, W - 80)
            y = -80 + r.uniform(700, 1100) * lt
            if y > H + 100:
                continue
            rot = r.uniform(3, 8) * lt + r.uniform(0, 6)
            fr.over(self.coin, x, y, 0.95, scale=r.uniform(0.5, 0.95), sx=max(0.15, abs(math.cos(rot))))

    def draw_gifts(self, fr, t, i, lt):
        sc = self.sc[i]
        st = self.win[i]
        sp = self.cut.get("host2")
        p = eo(lt / 0.8)
        if sp is not None:
            s = 960 / sp.h
            fr.over(self.halo, 250, 900, 0.3 * p, scale=0.9, add=True)
            fr.over(sp, 250 - 250 * (1 - p), 960, clamp(lt / 0.4), scale=s)
        X = 790
        L = self.S(("gl", i), lambda: text_sprite(sc["label"], SANS, 40, 700, kind="cream", tracking=8, shadow=0.8))
        self.pop_text(fr, L, t, st + 0.3, X, 560, back=False, rise=20)
        A = self.S(("g1", i), lambda: fit_text(sc["line1"], SERIF, 120, 470, wght=900))
        B = self.S(("g2", i), lambda: fit_text(sc["line2"], SERIF, 120, 470, wght=900))
        tb = self.wfind(i, "бағалы", st + 1.0)
        self.pop_text(fr, A, t, tb - 0.15, X, 690)
        self.pop_text(fr, B, t, tb + 0.15, X, 830)
        self.sparkles(fr, t, tb, X, 760, 260, 140, 6, 91)
        # сыйлықтар түседі
        ts = self.wfind(i, "сыйлық", tb + 0.4)
        for j, (gx, gy) in enumerate(((650, 1260), (820, 1280), (970, 1250))):
            t0 = ts + j * 0.22
            q = t - t0
            if q < 0:
                continue
            fall = clamp(q / 0.45)
            y = -200 + (gy + 200) * fall ** 2
            if q > 0.45:
                b = q - 0.45
                y = gy - abs(math.sin(b * 9)) * 60 * math.exp(-b * 6)
            sq = 1.0
            if 0.45 < q < 0.7:
                sq = 1 - 0.12 * math.sin((q - 0.45) / 0.25 * math.pi)
            g = self.gifts[j]
            fr.over(g, gx, y - g.h / 2 * sq, 1.0, sx=1 / sq ** 0.5, sy=sq)

    def draw_poster(self, fr, t, i, lt):
        p = eo(lt / 1.1)
        sp = self.poster_sp
        s = 1080 / sp.h * (1 + 0.04 * lt / 5)
        fr.over(self.poster_glow, W / 2, 900, 0.35 * p, scale=1.0, add=True)
        # 3D бұрылу
        ang = (1 - p) * 0.6
        if ang > 0.01:
            img = sp.rgba
            h, w = img.shape[:2]
            dx = w * 0.5 * (1 - math.cos(ang))
            dy = h * 0.12 * math.sin(ang)
            src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
            dst = np.float32([[dx, -dy], [w - dx, dy], [w - dx, h - dy], [dx, h + dy]]) + np.float32([0, 60])
            Mx = cv2.getPerspectiveTransform(src, dst)
            img = cv2.warpPerspective(img, Mx, (w, h + 120))
            sp2 = Sprite(img)
        else:
            sp2 = sp
        fr.over(sp2, W / 2, 890, clamp(lt / 0.4), scale=s * (0.85 + 0.15 * p), shine=(lt - 1.2) / 1.2 * 1.6 - 0.3)
        self.sparkles(fr, t, self.win[i] + 1.0, W / 2, 890, 380, 560, 9, 101)

    def draw_cta(self, fr, t, i, lt):
        sc = self.sc[i]
        st = self.win[i]
        # батырма
        B = self.S(("cb", i), lambda: self.button(sc["button"]))
        tb = st + 0.3
        p = (t - tb) / 0.6
        by = 1180
        if p >= 0:
            pulse = 1 + 0.035 * math.sin((t - tb) * 2 * math.pi * 1.1) if p > 1 else 1
            per = (t - tb - 0.8) % 1.8
            fr.over(self.halo_s, W / 2, by, 0.35 * clamp(p), scale=2.0, add=True)
            fr.over(B, W / 2, by, clamp(p * 3), scale=(0.5 + 0.5 * eback(p)) * pulse, shine=per / 1.0 * 1.6 - 0.3 if t - tb > 0.8 else None)
            for k in range(2):
                rp = ((t - tb - 1.0 - k * 0.6) % 1.8) / 1.2
                if t - tb > 1.0 and rp <= 1:
                    self.ring_rect(fr, W / 2, by, B.w - 120, B.h - 120, rp)
        # нөмірлер
        L = self.label(i, "cl", sc["label"], 44)
        tp = self.wfind(i, "байланыс", st + 2.0)
        self.pop_text(fr, L, t, tp - 0.2, W / 2, 560, back=False, rise=20)
        for j, ph in enumerate(sc.get("phones", [])):
            P = self.S(("cp", i, j), lambda ph=ph: self.phone_plate(ph))
            t0 = tp + j * 0.35
            q = (t - t0) / 0.55
            if q < 0:
                continue
            fr.over(P, W / 2 + (1 - eo(q)) * (300 if j % 2 else -300), 700 + j * 185, clamp(q * 2.5),
                    shine=(t - t0 - 0.5) / 1.0 * 1.6 - 0.3)
        self.sparkles(fr, t, st + 1.0, W / 2, by, 420, 90, 5, 111)

    def ring_rect(self, fr, cx, cy, w, h, p):
        lay = np.zeros((H // 2, W // 2), np.float32)
        g = 1 + 0.25 * eo(p)
        ww, hh = int(w * g / 2), int(h * g / 2)
        x0, y0 = int(cx / 2 - ww / 2), int(cy / 2 - hh / 2)
        cv2.rectangle(lay, (x0, y0), (x0 + ww, y0 + hh), 1.0, 2, cv2.LINE_AA)
        lay = cv2.GaussianBlur(lay, (0, 0), 1.5)
        lay = cv2.resize(lay, (W, H))
        fr.f += lay[..., None] * (1 - p) * 0.7 * np.array([1.0, 0.85, 0.5], np.float32) * fr.ga

    def button(self, text):
        tx = text_sprite(text, SANS, 70, 900, kind="dark", tracking=6, shadow=0.0)
        pl = plate_sprite(max(780, tx.w + 30), 160, 80, "gold", 8)
        return compose(pl, tx, pl.w / 2, pl.h / 2 + 2)

    def phone_plate(self, ph):
        pl = plate_sprite(820, 150, 40, "glass", 4)
        tx = text_sprite(ph, SANS, 70, 800, kind="gold", stroke=2, glow=0.25)
        circ = np.zeros((110, 110, 4), np.float32)
        m = rrect_mask(104, 104, 52)
        circ[3:107, 3:107, :3] = vgrad(104, 104, GOLD_STOPS) / 255
        circ[3:107, 3:107, 3] = m
        ic = Sprite(circ)
        try:
            f = font("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 64)
            im = Image.new("RGBA", (110, 110), (0, 0, 0, 0))
            ImageDraw.Draw(im).text((55, 57), "☎", font=f, fill=(40, 24, 6, 255), anchor="mm")
            ic = compose(ic, Sprite(np.asarray(im).astype(np.float32) / 255), 55, 55)
        except Exception:
            pass
        pl = compose(pl, ic, 60 + 90, pl.h / 2)
        pl = compose(pl, tx, pl.w / 2 + 60, pl.h / 2)
        return pl

    def draw_outro(self, fr, t, i, lt):
        sc = self.sc[i]
        st = self.win[i]
        A = self.S(("o1", i), lambda: text_sprite(sc["line1"], SERIF_I, 120, 700))
        B = self.S(("o2", i), lambda: fit_text(sc["line2"], SERIF, 150, 980, wght=900))
        self.pop_text(fr, A, t, st + 0.6, W / 2, 800, back=False)
        tq = self.wfind(i, "құтты", st + 1.5)
        fr.over(self.halo, W / 2, 980, 0.35 * clamp((t - tq) / 0.5), add=True)
        self.pop_text(fr, B, t, tq - 0.1, W / 2, 975, dur=0.6)
        self.sparkles(fr, t, tq, W / 2, 900, 460, 260, 10, 121)
        # кішкене CTA
        ci = self.find("cta")
        if ci is not None:
            c = self.sc[ci]
            Bt = self.S(("ob", i), lambda: self.button(c["button"]))
            q = (t - tq - 0.6) / 0.6
            if q >= 0:
                fr.over(Bt, W / 2, 1200, clamp(q * 3), scale=0.62 * (0.6 + 0.4 * eback(q)))
            Ph = self.S(("op", i), lambda: text_sprite("  ·  ".join(c.get("phones", [])), SANS, 40, 700, kind="cream", shadow=0.9))
            q2 = (t - tq - 0.9) / 0.5
            if q2 >= 0:
                fr.over(Ph, W / 2, 1320, clamp(q2 * 2))

    # ------------------------------------------------ субтитр
    def draw_subs(self, fr, t):
        for ch in self.subs:
            if ch["s"] - 0.05 <= t <= ch["e"] + 0.1:
                key = ("sub", ch["s"])

                def mk(ch=ch):
                    parts = []
                    for w in ch["items"]:
                        parts.append(text_sprite(w["w"], SANS, 50, 800, kind="gold" if w.get("a") else "white",
                                                 stroke=3, glow=0.0, shadow=0.95))
                    gap = -46
                    tw = sum(p.w for p in parts) + gap * (len(parts) - 1)
                    hh = max(p.h for p in parts)
                    canvas = Sprite(np.zeros((hh, max(tw, 10), 4), np.float32))
                    x = 0
                    for p in parts:
                        canvas = compose(canvas, p, x + p.w / 2, hh / 2)
                        x += p.w + gap
                    return canvas
                sp = self.S(key, mk)
                p = clamp((t - ch["s"] + 0.05) / 0.18)
                fr.over(sp, W / 2, 1560 + 12 * (1 - p), p * clamp((ch["e"] + 0.1 - t) / 0.12), scale=min(1.0, 960 / sp.w))
                break


# ---------------------------------------------------------------- дыбыс эффектілері
def make_sfx(R, path, sr=48000):
    T = R.T + 0.5
    n = int(T * sr)
    L = np.zeros(n, np.float32)
    Rr = np.zeros(n, np.float32)
    rng = np.random.default_rng(9)

    def add(t, s, vol=1.0, pan=0.0):
        i = int(t * sr)
        if i < 0:
            s = s[-i:]
            i = 0
        m = min(len(s), n - i)
        if m <= 0:
            return
        gl, gr = math.cos((pan + 1) * math.pi / 4), math.sin((pan + 1) * math.pi / 4)
        L[i:i + m] += s[:m] * vol * gl * 1.41
        Rr[i:i + m] += s[:m] * vol * gr * 1.41

    def bell(f0, dur=2.2, bright=1.0):
        x = np.arange(int(3.2 * sr)) / sr
        s = np.zeros_like(x)
        for k, (ratio, amp, dec) in enumerate(((1, 1, 2.2), (2.0, 0.5, 3.0), (2.76, 0.45, 4.0), (5.40, 0.25 * bright, 6.0), (8.93, 0.12 * bright, 9.0))):
            s += amp * np.sin(2 * np.pi * f0 * ratio * x) * np.exp(-x * dec)
        s *= np.clip(x / 0.003, 0, 1)
        return s.astype(np.float32) * 0.25

    def jingle(dur=1.2, rate=14, vol=1.0):
        out = np.zeros(int((dur + 0.4) * sr), np.float32)
        t = 0.0
        while t < dur:
            L_ = int(0.12 * sr)
            x = np.arange(L_) / sr
            s = np.zeros(L_)
            for f in rng.uniform(4200, 9000, 4):
                s += np.sin(2 * np.pi * f * x + rng.uniform(0, 6)) * np.exp(-x * rng.uniform(25, 45))
            s += rng.standard_normal(L_) * np.exp(-x * 80) * 0.5
            env = math.sin(math.pi * t / dur) ** 0.7
            i = int(t * sr)
            out[i:i + L_] += (s * 0.08 * env).astype(np.float32)
            t += 1.0 / rate * rng.uniform(0.7, 1.3)
        return out * vol

    def whoosh(dur=0.7, vol=1.0):
        m = int(dur * sr)
        x = np.linspace(0, 1, m)
        nz = rng.standard_normal(m).astype(np.float32)
        k = 40
        nz = np.convolve(nz, np.ones(k) / k, "same")
        env = np.sin(np.pi * x) ** 2
        return (nz * env * 0.9 * vol).astype(np.float32)

    def boom(vol=1.0):
        m = int(1.6 * sr)
        x = np.arange(m) / sr
        s = np.sin(2 * np.pi * (50 + 60 * np.exp(-x * 20)) * x) * np.exp(-x * 4) * 0.9
        nz = rng.standard_normal(m) * np.exp(-x * 9) * 0.35
        nz = np.convolve(nz, np.ones(12) / 12, "same")
        cr = np.zeros(m)
        for _ in range(60):
            j = int(rng.uniform(0.25, 1.5) * sr)
            L_ = 200
            if j + L_ < m:
                cr[j:j + L_] += rng.standard_normal(L_) * np.exp(-np.arange(L_) / 30) * rng.uniform(0.05, 0.2)
        return ((s + nz + cr) * vol * 0.6).astype(np.float32)

    def shimmer(vol=1.0, up=True):
        notes = [1318.5, 1568, 1760, 2093, 2349, 2637, 3136]
        if not up:
            notes = notes[::-1]
        out = np.zeros(int(2.6 * sr), np.float32)
        for k, f in enumerate(notes):
            b = bell(f, 1.6, 0.6) * 0.5
            i = int(k * 0.06 * sr)
            out[i:i + len(b)] += b[:len(out) - i]
        return out * vol

    def coin(vol=1.0):
        return (bell(2400, 0.5, 1.2) + bell(3150, 0.4, 1.0) * 0.6) * vol

    def pop(vol=1.0):
        m = int(0.12 * sr)
        x = np.arange(m) / sr
        f = 900 * np.exp(-x * 25) + 250
        return (np.sin(2 * np.pi * np.cumsum(f) / sr) * np.exp(-x * 35) * 0.6 * vol).astype(np.float32)

    def thud(vol=1.0):
        m = int(0.3 * sr)
        x = np.arange(m) / sr
        return (np.sin(2 * np.pi * (70 + 80 * np.exp(-x * 30)) * x) * np.exp(-x * 14) * 0.8 * vol).astype(np.float32)

    tl = R.tl["scenes"]
    # интро
    add(0.0, shimmer(0.7), 1.0, 0)
    for b in R.fw.b:
        add(b["t0"] - b["launch"], whoosh(b["launch"] + 0.1, 0.25), 1.0, (b["x"] / W - 0.5) * 1.2)
        add(b["t0"], boom(0.55), 1.0, (b["x"] / W - 0.5) * 1.2)
    add(0.8, shimmer(0.8), 1.0, 0.2)
    add(1.0, jingle(1.4), 1.0, -0.3)
    for i, sc in enumerate(R.sc):
        k = sc["kind"]
        st = R.win[i]
        add(st - 0.3, whoosh(0.6, 0.35), 1.0, 0)
        if k == "hook":
            add(R.wt(i, 1), bell(523.3, 2.5) * 0.9 + bell(659.3, 2.5) * 0.6 + bell(784, 2.5) * 0.5, 1.0, 0)
            add(R.wt(i, 1) + 0.2, shimmer(0.6), 1.0, 0.3)
        if k == "venue":
            t3 = R.wfind(i, "корпоратив")
            add(t3 - 0.1, bell(784, 2.2) + bell(1046.5, 2.0) * 0.5, 0.8, 0)
            add(t3, jingle(1.2), 0.9, 0.4)
        if k == "dates":
            t0 = max(st + 0.5, R.wt(i, 1) - 0.15)
            add(t0, pop(0.8), 1.0, 0)
            add(t0 + 0.1, bell(1046.5, 1.8), 0.7, 0)
        if k == "price":
            t0 = max(st + 0.5, R.wt(i, 1) - 0.25)
            for j in range(8):
                add(t0 + 0.15 + j * 0.12, coin(0.35), 1.0, rng.uniform(-0.5, 0.5))
            add(t0 + 1.15, coin(0.9) + bell(1568, 1.5) * 0.6, 1.0, 0)
        if k == "host":
            add(st + 0.2, shimmer(0.8), 1.0, -0.2)
            add(R.wfind(i, "мирас") - 0.1, bell(659.3, 2.4) + bell(988, 2.0) * 0.5, 0.8, 0)
            add(R.wfind(i, "мирас"), jingle(1.0), 0.8, 0.3)
        if k == "prize":
            t0 = max(st + 0.4, R.wt(i, 2) - 0.1)
            add(st + 0.2, pop(0.8), 1.0, 0)
            for j in range(10):
                add(t0 + j * 0.11, coin(0.3), 1.0, rng.uniform(-0.6, 0.6))
            add(t0 + 1.1, bell(523.3, 2.4) + bell(784, 2.2) * 0.7 + bell(1046.5, 2.0) * 0.5, 0.9, 0)
            for j in range(14):
                add(t0 + 1.2 + rng.uniform(0, 2.5), coin(0.18), 1.0, rng.uniform(-0.8, 0.8))
        if k == "gifts":
            ts = R.wfind(i, "сыйлық", st + 1.0)
            for j in range(3):
                add(ts + j * 0.22 + 0.45, thud(0.8), 1.0, -0.3 + 0.3 * j)
                add(ts + j * 0.22 + 0.45, bell(880 * (1 + 0.25 * j), 1.2) * 0.4, 1.0, -0.3 + 0.3 * j)
        if k == "poster":
            add(st + 0.1, shimmer(0.8), 1.0, 0)
        if k == "cta":
            add(st + 0.3, pop(0.9), 1.0, 0)
            add(st + 0.35, bell(1046.5, 1.5), 0.6, 0)
            tp = R.wfind(i, "байланыс", st + 2.0)
            add(tp, pop(0.7), 1.0, -0.3)
            add(tp + 0.35, pop(0.7), 1.0, 0.3)
        if k == "outro":
            tq = R.wfind(i, "құтты", st + 1.5)
            add(tq - 0.1, bell(523.3, 3.0) + bell(659.3, 3.0) * 0.8 + bell(784, 3.0) * 0.7 + bell(1046.5, 3.0) * 0.5, 0.9, 0)
            add(tq, jingle(2.5), 1.0, 0)
    # жеңіл реверб
    ir_len = int(1.2 * sr)
    x = np.arange(ir_len) / sr
    ir = (rng.standard_normal(ir_len) * np.exp(-x * 4.5)).astype(np.float32)
    ir /= np.sqrt((ir ** 2).sum())
    from numpy.fft import rfft, irfft
    N = 1 << int(math.ceil(math.log2(n + ir_len)))
    IR = rfft(ir, N)
    wetL = irfft(rfft(L, N) * IR, N)[:n]
    wetR = irfft(rfft(Rr, N) * IR, N)[:n]
    L2 = L + wetL * 0.35
    R2 = Rr + wetR * 0.35
    st = np.stack([L2, R2], 1)
    pk = np.abs(st).max() or 1
    st = st / pk * 0.6
    write_wav(path, st.astype(np.float32), sr)


# ---------------------------------------------------------------- командалар
def load(a):
    plan, name, wd = MT.load_plan(a.plan)
    tp = os.path.join(wd, "timeline.json")
    if not os.path.exists(tp):
        M.die("алдымен: voice " + a.plan)
    ensure_cutouts(plan, wd)
    return plan, name, wd, M.jload(tp)


def cmd_raskadrovka(a):
    plan, name, wd, tl = load(a)
    R = Afisha(plan, tl, wd)
    picks = [("Интро", 1.6)]
    names = {"hook": "Ілмек", "venue": "Мейрамхана", "dates": "Күні", "price": "Бағасы", "host": "Жүргізуші",
             "prize": "Сыйлық", "gifts": "Сыйлықтар", "poster": "Афиша", "cta": "Брондау", "outro": "Құттықтау"}
    for i, sc in enumerate(plan["scenes"]):
        s = tl["scenes"][i]
        tt = min(R.win[i + 1] - 0.3, s["speech_e"] - 0.2) if sc["kind"] != "cta" else s["speech_e"] + 1.0
        if sc["kind"] == "outro":
            tt = s["speech_e"] + 0.8
        picks.append(("%d. %s" % (i + 1, names.get(sc["kind"], sc["kind"])), tt))
    thumbs = []
    tw, th = 360, 640
    for lab, tt in picks:
        im = Image.fromarray(R.frame(tt)).resize((tw, th), Image.LANCZOS)
        d = ImageDraw.Draw(im)
        d.rectangle((0, 0, tw, 44), fill=(0, 0, 0))
        d.text((10, 6), "%s  %.1fс" % (lab, tt), font=font(SANS, 26, 700), fill=(255, 214, 120))
        thumbs.append(im)
    cols = 4
    rows = (len(thumbs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw + (cols + 1) * 12, rows * th + (rows + 1) * 12), (18, 18, 18))
    for k, im in enumerate(thumbs):
        sheet.paste(im, (12 + (k % cols) * (tw + 12), 12 + (k // cols) * (th + 12)))
    os.makedirs("Раскадровка", exist_ok=True)
    out = os.path.join("Раскадровка", name + "_раскадровка.jpg")
    sheet.save(out, quality=90)
    # обложка
    cov = make_cover(R)
    cp = os.path.join("Раскадровка", name + "_обложка.jpg")
    Image.fromarray(cov).save(cp, quality=93)
    print(out)
    print(cp)


def bauble_sprite(d, col):
    S = 3
    im = Image.new("RGBA", (d * S, int(d * 1.25) * S), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    top = int(d * 0.25) * S
    dr.ellipse((0, top, d * S - 1, top + d * S - 1), fill=col + (255,))
    hl = Image.new("RGBA", im.size, (0, 0, 0, 0))
    hd = ImageDraw.Draw(hl)
    for k in range(10):
        r = int(d * S * (0.30 - k * 0.026))
        cx, cy = int(d * S * 0.36), top + int(d * S * 0.34)
        hd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255, 14 + k * 4))
    hl = Image.composite(hl, Image.new("RGBA", im.size, (0, 0, 0, 0)), im.split()[3])
    im = Image.alpha_composite(im, hl)
    dr.rectangle((d * S * 0.4, top - 14 * S, d * S * 0.6, top + 4 * S), fill=(214, 170, 80, 255))
    im = im.resize((d, int(d * 1.25)), Image.LANCZOS)
    a = np.asarray(im).astype(np.float32) / 255
    return Sprite(a)


def make_cover(R):
    plan = R.plan
    oy, ox = (R.bg.shape[0] - H) // 2, (R.bg.shape[1] - W) // 2
    fr = Frame(R.bg[oy:oy + H, ox:ox + W].copy())
    R.P.bokeh(fr, 3.0)
    # отшашу (статикалық)
    fw = Fireworks([(0.0, 230, 190, 110, 0.55), (0.15, 860, 200, 110, 0.55), (0.05, 120, 1240, 90, 0.5)], seed=12)
    lay = fw.layer(0.55)
    if lay is not None:
        fr.f += lay * 0.85
    gold_bgr = (236, 190, 90)
    # іліп қойылған шарлар
    for (x, L, d, col) in ((95, 170, 90, (150, 18, 26)), (205, 90, 70, (220, 170, 70)), (985, 160, 90, (14, 90, 58)), (880, 80, 66, (150, 18, 26))):
        lay2 = np.zeros((H, W), np.float32)
        cv2.line(lay2, (x, 0), (x, L), 1.0, 2, cv2.LINE_AA)
        fr.f = fr.f * (1 - lay2[..., None] * 0.8) + lay2[..., None] * np.array(gold_bgr, np.float32) / 255 * 0.8
        fr.over(bauble_sprite(d, col), x, L + d * 0.55, 1.0)
    # тақырып
    fr.over(R.logo, W / 2, 300, 1.0, scale=0.46)
    fr.over(R.logo_sub, W / 2, 357, 1.0, scale=0.72)
    title = plan.get("cover_title", ["Жаңа 2027 жылды", "бізбен бірге қарсыла!"])
    A = fit_text(title[0], SERIF_I, 128, 980, wght=900)
    B = fit_text(title[1], SERIF_I, 104, 1000, wght=800)
    fr.over(R.halo, W / 2, 520, 0.25, scale=1.2, add=True)
    fr.over(A, W / 2, 470)
    fr.over(B, W / 2, 590)
    # жүргізуші (толық бойы) + жарық
    fr.over(Sprite(R.rays), 330, 1020, 0.35, add=True)
    fr.over(R.halo, 330, 1060, 0.45, scale=1.0, add=True)
    sp = R.cut.get("host2")
    if sp is not None:
        s = 980 / sp.h
        fr.over(sp, 320, 1150, 1.0, scale=s)
    # оң жақ: мәліметтер
    X, CW = 790, 470
    sc = {k["kind"]: k for k in R.sc}

    def plate_with(lines, kind, h):
        sprites = [fit_text(t, f, px, CW - 70, wght=wg, kind=kd, shadow=0.0 if kd == "dark" else 0.5) for (t, f, px, wg, kd) in lines]
        pl = plate_sprite(CW, h, 34, kind, 9)
        boxes = []
        for sp_ in sprites:
            ys = np.where(sp_.fill.max(1) > 0.3)[0]
            boxes.append((ys[0], ys[-1]))
        gap = 22
        tot = sum(b - a for a, b in boxes) + gap * (len(boxes) - 1)
        y = pl.h / 2 - tot / 2
        for sp_, (a, b) in zip(sprites, boxes):
            ink_c = (a + b) / 2
            pl = compose(pl, sp_, pl.w / 2, y + (b - a) / 2 + (sp_.h / 2 - ink_c))
            y += (b - a) + gap
        return pl
    d = sc["dates"]
    P1 = plate_with([(d["big"], SERIF, 120, 900, "dark"), (d["small"], SERIF, 62, 800, "dark")], "gold", 230)
    fr.over(P1, X, 820)
    p = sc["price"]
    val = "{:,}".format(p["value"]).replace(",", " ")
    P2 = plate_with([(val, SERIF, 110, 900, "dark"), (p["small"], SERIF, 58, 800, "dark")], "gold", 215)
    fr.over(P2, X, 1065)
    z = sc["prize"]
    zv = "{:,}".format(z["value"]).replace(",", " ")
    P3 = plate_with([(z["top"], SERIF_I, 52, 800, "gold"), (zv + " " + z["small"], SERIF, 74, 900, "gold"),
                     (z["ribbon"], SERIF, 44, 800, "cream")], "red", 250)
    fr.over(P3, X, 1325)
    h = sc["host"]
    L1 = fit_text(h["label"], SERIF_I, 46, CW, wght=800, kind="cream", shadow=0.9)
    L2 = fit_text(h["name"], SERIF_I, 92, CW - 10, wght=900)
    fr.over(L1, X, 1500)
    fr.over(L2, X, 1575)
    # сыйлықтар
    for (g, x, y, k) in ((R.gifts[0], 110, 1660, 0.9), (R.gifts[1], 215, 1700, 0.8), (R.gifts[2], 960, 1690, 0.85)):
        fr.over(g, x, y, 1.0, scale=k)
    for (x, y, sc_) in ((110, 700, 0.9), (965, 640, 0.7), (560, 760, 0.6), (190, 1400, 0.7), (640, 1470, 0.8), (1000, 1210, 0.6), (520, 960, 0.5)):
        fr.over(R.star, x, y, 0.95, scale=sc_, add=True)
    snow = R.P.snow_layer(3.0)
    fr.f += (1 - fr.f) * snow[..., None] * 0.9
    fr.f *= R.vign
    fr.over(R.border, W / 2, H / 2, 0.8)
    return (np.clip(fr.f, 0, 1) * 255).astype(np.uint8)


def _render_part(args):
    plan_path, wd, f0, f1, out = args
    cv2.setNumThreads(1)
    plan = M.jload(plan_path)
    tl = M.jload(os.path.join(wd, "timeline.json"))
    R = Afisha(plan, tl, wd)
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H),
                          "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                          "-pix_fmt", "yuv420p", out], stdin=subprocess.PIPE)
    for k in range(f0, f1):
        p.stdin.write(R.frame(k / FPS).tobytes())
        if (k - f0) % 60 == 0:
            print("  %s: %d/%d" % (os.path.basename(out), k - f0, f1 - f0), flush=True)
    p.stdin.close()
    p.wait()
    return out


def cmd_render(a):
    plan, name, wd, tl = load(a)
    R = Afisha(plan, tl, wd)
    nf = int(R.T * FPS)
    sfx = os.path.join(wd, "sfx.wav")
    make_sfx(R, sfx)
    del R
    import multiprocessing as mp
    nw = max(1, (os.cpu_count() or 2))
    step = (nf + nw - 1) // nw
    parts = [(a.plan, wd, k, min(nf, k + step), os.path.join(wd, "part%02d.mp4" % j)) for j, k in enumerate(range(0, nf, step))]
    with mp.get_context("spawn").Pool(len(parts)) as pool:
        outs = pool.map(_render_part, parts)
    lst = os.path.join(wd, "parts.txt")
    open(lst, "w").write("".join("file '%s'\n" % os.path.abspath(o) for o in outs))
    vid = os.path.join(wd, "video.mp4")
    M.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", vid])
    os.makedirs("Дайын", exist_ok=True)
    v = 1
    while os.path.exists(os.path.join("Дайын", "%s_v%d.mp4" % (name, v))):
        v += 1
    out = os.path.join("Дайын", "%s_v%d.mp4" % (name, v))
    fc = ("[1:a]aresample=48000,pan=stereo|c0=c0|c1=c0,volume=1.0[v];[2:a]volume=0.55[s];"
          "[v][s]amix=inputs=2:normalize=0,alimiter=limit=0.95[a]")
    M.run(["ffmpeg", "-v", "error", "-y", "-i", vid, "-i", os.path.join(wd, "voice.wav"), "-i", sfx,
           "-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
           "-movflags", "+faststart", "-shortest", out])
    mb = os.path.getsize(out) / 1e6
    if mb > a.max_mb:
        br = int(a.max_mb * 8e6 * 0.9 / R_T(tl) - 200e3)
        tmp = out + ".tmp.mp4"
        M.run(["ffmpeg", "-v", "error", "-y", "-i", out, "-c:v", "libx264", "-b:v", str(br), "-c:a", "copy", tmp])
        os.replace(tmp, out)
        mb = os.path.getsize(out) / 1e6
    print("%s  (%.1f МБ, %.1f сек)" % (out, mb, tl["dur"]))


def R_T(tl):
    return tl["dur"]

def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd")
    p.add_argument("plan")
    p.add_argument("--max-mb", type=float, default=90)
    p.add_argument("--fast", action="store_true")
    a = p.parse_args()
    {"voice": cmd_voice, "raskadrovka": cmd_raskadrovka, "render": cmd_render}[a.cmd](a)


if __name__ == "__main__":
    main()
