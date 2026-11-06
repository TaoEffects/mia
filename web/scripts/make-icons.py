"""Offline reproduction: server/.venv/bin/python web/scripts/make-icons.py.

sips cannot render this SVG on this Mac; Pillow redraws its actual Bezier outline,
with supersampling. Only the M/L/C/Q/Z commands and translation in logo.svg are
supported deliberately; a changed logo with other commands must fail explicitly.
No downloaded image and no use of the old avatar.
"""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageDraw

PUBLIC = Path(__file__).resolve().parents[1] / 'public'
OUT = PUBLIC / 'icons'
OUT.mkdir(exist_ok=True)
svg = ET.parse(PUBLIC / 'logo.svg').getroot()
group = svg.find('{*}g')
assert group is not None
assert group.attrib['transform'] == 'translate(-40 16)'
path = group.find('{*}path').attrib['d']
tokens = re.findall(r'[A-Za-z]|-?\d+(?:\.\d+)?', path)
points = []
i = 0
pos = (0, 0)
while i < len(tokens):
    command = tokens[i]
    i += 1
    if command == 'Z':
        continue
    count = {'M': 2, 'L': 2, 'C': 6, 'Q': 4}[command]
    values = list(map(float, tokens[i:i + count]))
    i += count
    end = tuple(values[-2:])
    if command in ('M', 'L'):
        points.append(end)
    else:
        controls = [pos] + list(zip(values[::2], values[1::2]))
        for step in range(1, 65):
            t = step / 64
            curve = controls
            while len(curve) > 1:
                curve = [((1-t)*a[0]+t*b[0], (1-t)*a[1]+t*b[1]) for a, b in zip(curve, curve[1:])]
            points.append(curve[0])
    pos = end


def icon(size, scale=1):
    factor = 4
    image = Image.new('RGB', (size*factor, size*factor), '#ffffff')
    coords = [(((x-40-256)*scale+256)*size/512*factor,
               ((y+16-256)*scale+256)*size/512*factor) for x, y in points]
    ImageDraw.Draw(image).polygon(coords, fill='#111111')
    return image.resize((size, size), Image.Resampling.LANCZOS)


for size in (180, 192, 512):
    icon(size).save(OUT / f'mia-{size}.png', optimize=True)
icon(512, .72).save(OUT / 'mia-maskable-512.png', optimize=True)

# Simple iOS launch screen, common portrait sizes. Other devices use iOS's own launch screen.
# Keep these separate from the SW shell: iOS loads them from index metadata, not offline data.
launch_dir = PUBLIC / 'launch'
launch_dir.mkdir(exist_ok=True)
for width, height in ((750, 1334), (828, 1792), (1125, 2436), (1170, 2532), (1179, 2556),
                      (1242, 2688), (1284, 2778), (1290, 2796), (1206, 2622), (1320, 2868)):
    for theme, colour in (('light', '#f7f5fb'), ('dark', '#18171c')):
        image = Image.new('RGB', (width, height), colour)
        logo = icon(width // 5)
        image.paste(logo, ((width-logo.width)//2, (height-logo.height)//2))
        image.save(launch_dir / f'{width}x{height}-{theme}.png', optimize=True)
