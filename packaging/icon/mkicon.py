"""Build AiMemory.icon (Icon Composer document) from ai_memory/assets/ailurus.svg.

Layers are square (800x800), unmasked, no shadow; the system masks and lights them.
"""
import json
import os
import re
import sys

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'ai_memory', 'assets', 'ailurus.svg')
OUT = sys.argv[1]
s = open(SRC).read()
paths = re.findall(r'<path fill="(#\w+)" transform="[^"]*" d="([^"]*)"', s)
tr = 'transform="translate(0,729) scale(0.1,-0.1)"'
ram = re.search(r'(<rect x="330".*</g>)', s, re.S).group(1)
# 800x800 square viewBox, art centred vertically (729 tall)
VB = 'viewBox="0 -35.5 800 800"'


def svg(body):
    return f'<svg xmlns="http://www.w3.org/2000/svg" {VB}>{body}</svg>'


def pathset(colors):
    return ''.join(f'<path fill="{c}" {tr} d="{d}"/>' for c, d in paths if c in colors)


layers = {
    'head': svg(pathset({'#ff8101', '#f9d9a5', '#dcc093'})),
    'face': svg(pathset({'#800101', '#c7441d', '#010101'})),
    'ram': svg(ram),
}
os.makedirs(OUT + '/Assets', exist_ok=True)
for k, v in layers.items():
    open(f'{OUT}/Assets/{k}.svg', 'w').write(v)


def grad(a, b):
    return {'linear-gradient': [f'display-p3:{a},1.0', f'display-p3:{b},1.0'],
            'orientation': {'start': {'x': 0.5, 'y': 0}, 'stop': {'x': 0.5, 'y': 0.7}}}


def layer(name, **extra):
    d = {'name': name, 'image-name': f'{name}.svg', 'glass': True,
         'position': {'scale': 0.74, 'translation-in-points': [0, 0]}}
    d.update(extra)
    return d


doc = {
    'fill-specializations': [
        {'value': grad('0.30,0.22,0.20', '0.13,0.09,0.09')},
        {'appearance': 'dark', 'value': grad('0.20,0.14,0.13', '0.07,0.05,0.05')},
    ],
    'groups': [{
        'name': 'ailurus',
        'layers': [layer('ram'), layer('face'), layer('head')],
        'shadow': {'kind': 'neutral', 'opacity': 0.5},
        'translucency': {'enabled': False, 'value': 0.5},
    }],
    'supported-platforms': {'squares': 'shared'},
}
json.dump(doc, open(OUT + '/icon.json', 'w'), indent=2)
