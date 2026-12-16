"""Render a verified packing as a scale drawing with its exact score in the title."""

import json

from .check import evaluate


def render(data):
    total = evaluate(data)
    rows = json.loads(data)
    items = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 620 674" role="img">',
             f'<title>26 circles in the unit square. Sum of radii {total}</title>',
             '<rect width="620" height="674" fill="#f8fafc"/>',
             '<text x="20" y="35" font-family="sans-serif" font-size="20" fill="#162b46">26 circles</text>',
             f'<text x="600" y="35" text-anchor="end" font-family="monospace" font-size="17" fill="#084963">Σ r = {total[:20]}…</text>',
             '<rect x="20" y="56" width="580" height="580" fill="#ffffff" stroke="#24374b" stroke-width="1.6"/>']
    for index, (x, y, r) in enumerate(rows, 1):
        cx, cy, radius = 20 + 580*x, 636 - 580*y, 580*r
        color = '#146580' if r >= 0.11 else '#298a88' if r >= 0.08 else '#915623'
        items.append(f'<circle cx="{cx:.9f}" cy="{cy:.9f}" r="{radius:.9f}" fill="{color}">'
                     f'<title>Circle {index}, x={x}, y={y}, r={r}</title></circle>')
        if radius > 12:
            items.append(f'<text x="{cx:.6f}" y="{cy+5:.6f}" fill="white" font-family="monospace" '
                         f'text-anchor="middle" font-size="15">{index}</text>')
    items.append('<text x="20" y="658" font-size="12" font-family="monospace" fill="#334155">'
                 'Unit square  /  325 pairwise checks  /  no tolerance</text></svg>')
    return '\n'.join(items)
