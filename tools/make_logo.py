# Draws docs/logo.svg. Render docs/logo.png (1024 px) from it for Orca Cloud.
# Builds the logo: a play button made of printed layers. The lower layers are printed,
# the nozzle is laying the current one, and the layers still to come are a ghost.
L, TOP, BOT, APEX = 158, 130, 390, 386
mid = (TOP + BOT) / 2
bars = []
for k in range(10):
    y = 143 + 26 * k
    w = (APEX - L) * (1 - abs(y - mid) / 138)
    bars.append((y, w))
cur = 4
out = []
for k, (y, w) in enumerate(bars):
    x1, x2 = L, L + w
    if k < cur:
        out.append(f'<line x1="{x1}" y1="{y}" x2="{x2:.1f}" y2="{y}" class="ghost"/>')
    elif k == cur:
        out.append(f'<line x1="{x1}" y1="{y}" x2="{x2:.1f}" y2="{y}" class="ghost"/>')
        xe = x1 + w * 0.68
        out.append(f'<line x1="{x1}" y1="{y}" x2="{xe:.1f}" y2="{y}" class="hot" filter="url(#glow)"/>')
        nx, ny = xe, y - 9
    else:
        out.append(f'<line x1="{x1}" y1="{y}" x2="{x2:.1f}" y2="{y}" stroke="url(#solid)" class="solid"/>')
nozzle = f'''
<g transform="translate({nx:.1f},{ny:.1f})">
  <rect x="-30" y="-92" width="60" height="44" rx="8" fill="url(#metal)" stroke="#0b1422" stroke-width="4"/>
  <rect x="-20" y="-112" width="40" height="22" rx="5" fill="#8f9fb3" stroke="#0b1422" stroke-width="4"/>
  <path d="M-18 -50 L18 -50 L7 -6 L-7 -6 Z" fill="url(#metal)" stroke="#0b1422" stroke-width="4" stroke-linejoin="round"/>
  <circle cx="0" cy="0" r="7" fill="#fff4c2" filter="url(#glow)"/>
</g>'''
svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512">
<defs>
  <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#1c3557"/><stop offset="1" stop-color="#0b1626"/>
  </linearGradient>
  <linearGradient id="solid" gradientUnits="userSpaceOnUse" x1="0" y1="390" x2="0" y2="260">
    <stop offset="0" stop-color="#ff6a2b"/><stop offset="1" stop-color="#ffab40"/>
  </linearGradient>
  <linearGradient id="metal" x1="0" y1="0" x2="1" y2="0">
    <stop offset="0" stop-color="#e8eef5"/><stop offset="1" stop-color="#9aa9bb"/>
  </linearGradient>
  <filter id="glow" filterUnits="userSpaceOnUse" x="-512" y="-512" width="1536" height="1536">
    <feGaussianBlur stdDeviation="5" result="b"/>
    <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
  </filter>
  <style>
    line {{ stroke-linecap: round; stroke-width: 17; }}
    .ghost {{ stroke: #7cc6f0; opacity: .28; }}
    .hot {{ stroke: #ffd166; }}
  </style>
</defs>
<rect width="512" height="512" rx="112" fill="url(#bg)"/>
<g transform="translate(-12,6)">
<line x1="126" y1="408" x2="406" y2="408" stroke="#36597f" style="stroke-width:7"/>
{chr(10).join(out)}
{nozzle}
</g>
<circle cx="404" cy="108" r="27" fill="#ff4d5e" opacity=".25"/>
<circle cx="404" cy="108" r="14" fill="#ff4d5e"/>
</svg>
'''
open(__import__("os").path.join(__import__("os").path.dirname(__file__), "..", "docs", "logo.svg"), "w").write(svg)
