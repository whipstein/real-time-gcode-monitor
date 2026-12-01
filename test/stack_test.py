"""Stacking: the options panel opens on top of the camera window, and the dialogs on top of both. Browser test on the built page."""
from playwright.sync_api import sync_playwright
html = open('../dist/playback.html').read()
errs = []
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
    pg = b.new_page(viewport={'width': 1200, 'height': 760})
    pg.on('pageerror', lambda e: errs.append('pageerror: ' + str(e)))
    pg.set_content(html); pg.wait_for_timeout(300)
    z = lambda sel: pg.evaluate("s => parseInt(getComputedStyle(document.querySelector(s)).zIndex, 10)", sel)
    zp, zo, zl, zr, ze = z('#pip'), z('#optPanel'), z('#liveDlg'), z('#repDlg'), z('#expDlg')
    assert zo > zp, ('the options panel is above the camera window', zo, zp)
    assert min(zl, zr, ze) > zo, ('the dialogs are above the options panel', zl, zr, ze, zo)
    # and it really is what is under the pointer where they overlap: the camera window dragged under the open panel
    pg.evaluate("""()=>{
      const o = document.getElementById('optPanel'), c = document.getElementById('pip');
      o.hidden = false; c.hidden = false;
      const r = o.getBoundingClientRect();
      c.style.left = Math.round(r.left - 40) + 'px'; c.style.top = Math.round(r.top + 20) + 'px';
    }""")
    pg.wait_for_timeout(100)
    pt = pg.evaluate("""()=>{
      const o = document.getElementById('optPanel').getBoundingClientRect(), c = document.getElementById('pip').getBoundingClientRect();
      const x = Math.max(o.left, c.left) + 20, y = Math.max(o.top, c.top) + 20;
      const hit = document.elementFromPoint(x, y);
      return {x, y, overlap: x < Math.min(o.right, c.right) && y < Math.min(o.bottom, c.bottom), inOptions: !!(hit && hit.closest('#optPanel')), inCamera: !!(hit && hit.closest('#pip'))};
    }""")
    assert pt['overlap'], ('the test put the camera window over the options panel', pt)
    assert pt['inOptions'] and not pt['inCamera'], ('where they overlap, the options panel is what is on top', pt)
    print('options panel above the camera window, dialogs above both: ok')
    b.close()
print('\n'.join(errs) or 'no page errors')
assert not errs, errs
print('stacking: all ok')
