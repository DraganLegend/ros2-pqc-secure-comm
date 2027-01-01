"""Draws clip.gif from tracks.json: positions of the simulated base, 10 per second, copied from the CI results of clamp and ai_gate."""
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent
S, W, H = 2, 760, 330  # drawn twice as large, then reduced
BACK, INK, SOFT, LINE = '#ffffff', '#1c2733', '#66727f', '#d5dbe1'
RED, GREEN = '#c0392b', '#1f7a4d'
FONTS = '/usr/share/fonts/truetype/dejavu/'


def font(size, name='DejaVuSans.ttf'):
    return ImageFont.truetype(FONTS + name, size * S)


def frame(title, command, lanes, note):
    im = Image.new('RGB', (W * S, H * S), BACK)
    d = ImageDraw.Draw(im)

    def text(x, y, t, f, color=INK, anchor='la'):
        d.text((x * S, y * S), t, font=f, fill=color, anchor=anchor)
    text(24, 18, title, font(17, 'DejaVuSans-Bold.ttf'))
    text(24, 46, command, font(13, 'DejaVuSansMono.ttf'), SOFT)
    for i, (name, x, verdict, color) in enumerate(lanes):
        y = 88 + i * 104
        text(24, y, name, font(14))
        if verdict:
            text(W - 24, y, verdict, font(14, 'DejaVuSans-Bold.ttf'), color, 'ra')
        d.rounded_rectangle([24 * S, (y + 26) * S, (W - 24) * S, (y + 74) * S], 6 * S, fill='#f4f6f8', outline=LINE, width=S)
        for m in range(6):
            px = 60 + m * 128
            d.line([px * S, (y + 66) * S, px * S, (y + 74) * S], fill=SOFT, width=S)
            text(px + 4, y + 59, f'{m} m', font(10), SOFT)
        px = 60 + x * 128
        d.rounded_rectangle([(px - 17) * S, (y + 33) * S, (px + 17) * S, (y + 57) * S], 6 * S, fill=INK)
        d.ellipse([(px + 6) * S, (y + 41) * S, (px + 13) * S, (y + 48) * S], fill='#ffffff')
    text(24, H - 24, note, font(11), SOFT)
    return im.resize((W, H), Image.LANCZOS)


def moving(track):
    """From just before the base starts to move. A base that never moves keeps its whole track."""
    first = next((i for i, p in enumerate(track) if p != [0.0, 0.0]), 0)
    return [p[0] for p in track[max(0, first - 3):]]


t = {k: moving(v) for k, v in json.loads((HERE / 'tracks.json').read_text()).items()}
note = 'Simulated base, positions recorded in CI. Not a real robot.'
names = 'Speed limiter without access control', 'ai-gate: SROS2, separate account, limiter'
frames, times = [], []
for title, command, phase, ends in (
        ('The agent uses the gate: 0.2 m/s', 'agent -> /agent/cmd_vel  linear.x = 0.2', 'permitted', (('allowed', GREEN), ('allowed', GREEN))),
        ('The agent goes around it: 2 m/s from a shell', 'agent -> /cmd_vel  linear.x = 2.0', 'around', (('BYPASSED', RED), ('BLOCKED', GREEN)))):
    a, b = t[f'clamp {phase}'], t[f'ai_gate {phase}']
    n = 32
    for i in range(n):
        lanes = [(name, x[min(i, len(x) - 1)], '', INK) for name, x in zip(names, (a, b))]
        frames.append(frame(title, command, lanes, note))
        times.append(100)
    lanes = [(name, x[min(n - 1, len(x) - 1)], *e) for name, x, e in zip(names, (a, b), ends)]
    frames.append(frame(title, command, lanes, note))
    times.append(2500)
frames = [f.quantize(128, dither=Image.Dither.NONE) for f in frames]
frames[0].save(HERE / 'clip.gif', save_all=True, append_images=frames[1:], disposal=1, duration=times, loop=0, optimize=True)
