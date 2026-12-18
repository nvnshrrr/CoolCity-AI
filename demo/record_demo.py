"""Record the backup demo video by driving the real app in Chrome.

Follows the timed script in "CoolCity AI - Demo script and judges' Q&A":
the B2 Bypass plot as a park (A) and as buildings (B), best spots, then the PDF report.
On-screen captions carry the talk track, so the video also works with the sound off
or with someone narrating live over it.

Run with the server already on http://localhost:8000:
    .venv\\Scripts\\python demo\\record_demo.py
Writes demo/out/demo.webm; convert to MP4 with ffmpeg (see README).
"""
import base64
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "http://localhost:8000/"
W, H = 1600, 900
OUT = Path(__file__).parent / "out"

B2_CENTRE = (26.84114, 75.78575)
B2_RECT = ((26.84316, 75.7835), (26.83911, 75.788))   # north-west corner, south-east corner

OVERLAY_JS = r"""
(() => {
  const css = document.createElement('style');
  css.textContent = `
    #demo-cap { position: fixed; left: calc((100% - 384px) / 2 + 150px); transform: translateX(-50%); bottom: 28px;
      width: max-content; max-width: 760px; z-index: 99999;
      background: rgba(16, 34, 38, .82); -webkit-backdrop-filter: blur(20px); backdrop-filter: blur(20px); color: #fff;
      font: 500 21px/1.4 -apple-system, "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif;
      padding: 14px 20px; border-radius: 16px; box-shadow: 0 12px 40px rgba(0,0,0,.25); opacity: 0; transition: opacity .4s; }
    #demo-cap b { color: #7fe0c9; }
    #demo-step { position: fixed; left: calc((100% - 384px) / 2); transform: translateX(-50%); top: 124px; z-index: 99999; background: #1f9e8f; color: #fff;
      font: 600 16px system-ui, sans-serif; padding: 6px 14px; border-radius: 999px; opacity: 0; transition: opacity .4s; }
    #demo-cursor { position: fixed; width: 22px; height: 22px; margin: -11px 0 0 -11px; border-radius: 50%;
      background: rgba(255, 210, 0, .55); border: 2px solid #222; z-index: 100000; pointer-events: none;
      transition: transform .12s; left: -50px; top: -50px; }
    #demo-cursor.down { transform: scale(.6); background: rgba(255, 120, 0, .8); }
    #demo-card { position: fixed; inset: 0; z-index: 100001; background: #10262b; color: #fff;
      display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center;
      font-family: system-ui, sans-serif; opacity: 0; transition: opacity .6s; pointer-events: none; }
    #demo-card h1 { font-size: 64px; margin: 0 0 12px; } #demo-card p { font-size: 26px; margin: 6px; color: #cfe; }
    #demo-pdf { position: fixed; top: 40px; right: 40px; height: 820px; z-index: 99998; box-shadow: 0 10px 40px rgba(0,0,0,.5);
      border-radius: 4px; transform: translateX(120%); transition: transform .8s; }`;
  document.head.appendChild(css);
  for (const id of ['demo-cap', 'demo-step', 'demo-cursor']) {
    const d = document.createElement('div'); d.id = id; document.body.appendChild(d);
  }
  const c = document.getElementById('demo-cursor');
  addEventListener('mousemove', e => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true);
  addEventListener('mousedown', () => c.classList.add('down'), true);
  addEventListener('mouseup', () => c.classList.remove('down'), true);
})();
"""


class Demo:
    def __init__(self, page):
        self.page = page

    def caption(self, html, step=None):
        self.page.evaluate("""([html, step]) => {
          const c = document.getElementById('demo-cap'); c.innerHTML = html; c.style.opacity = html ? 1 : 0;
          const s = document.getElementById('demo-step'); if (step !== null) { s.textContent = step; s.style.opacity = step ? 1 : 0; }
        }""", [html, step])

    def card(self, html, show=True):
        self.page.evaluate("""([html, show]) => {
          let d = document.getElementById('demo-card');
          if (!d) { d = document.createElement('div'); d.id = 'demo-card'; document.body.appendChild(d); }
          if (html) d.innerHTML = html; d.style.opacity = show ? 1 : 0;
        }""", [html, show])

    def wait(self, s):
        self.page.wait_for_timeout(int(s * 1000))

    def move(self, x, y, steps=30):
        self.page.mouse.move(x, y, steps=steps)

    def click_xy(self, x, y):
        self.move(x, y)
        self.wait(0.25)
        self.page.mouse.click(x, y)

    def click(self, selector):
        el = self.page.locator(selector).first
        el.scroll_into_view_if_needed()
        self.wait(0.3)
        b = el.bounding_box()
        self.click_xy(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)

    def show(self, selector):
        self.page.evaluate("s => document.querySelector(s).scrollIntoView({behavior: 'smooth', block: 'center'})", selector)
        self.wait(0.8)

    def map_xy(self, lat, lon):
        p = self.page.evaluate("""([lat, lon]) => {
          const p = map.latLngToContainerPoint([lat, lon]), r = map.getContainer().getBoundingClientRect();
          return [r.left + p.x, r.top + p.y]; }""", [lat, lon])
        return p[0], p[1]

    def fly(self, lat, lon, zoom, secs=2.5):
        self.page.evaluate("([lat, lon, z, d]) => map.flyTo([lat, lon], z, {duration: d})", [lat, lon, zoom, secs])
        self.wait(secs + 0.8)

    def city(self):
        self.page.evaluate("map.flyToBounds([[26.78, 75.68], [27.03, 75.93]], {...viewPad(), duration: 2.5})")
        self.wait(3.3)

    def draw_rect(self, tool, nw, se):
        self.click(f'#tools button[data-type="{tool}"]')
        self.wait(0.6)
        x0, y0 = self.map_xy(*nw)
        x1, y1 = self.map_xy(*se)
        self.click_xy(x0, y0)
        self.move(x1, y1, steps=45)
        self.wait(0.3)
        self.page.mouse.click(x1, y1)
        self.page.wait_for_function("!document.getElementById('results').hidden")
        self.wait(1.2)


def render_pdf_png(pdf, png):
    """Render page 1 of the report with PyMuPDF."""
    code = "import pymupdf,sys; pymupdf.open(sys.argv[1])[0].get_pixmap(dpi=110).save(sys.argv[2])"
    subprocess.run([sys.executable, "-c", code, str(pdf), str(png)], check=True)


def main():
    OUT.mkdir(exist_ok=True)
    for f in OUT.glob("*.webm"):
        f.unlink()
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(viewport={"width": W, "height": H}, record_video_dir=str(OUT),
                                  record_video_size={"width": W, "height": H}, accept_downloads=True)
        page = ctx.new_page()
        t0 = time.time()
        page.goto(URL)
        page.evaluate("localStorage.removeItem('coolcity.saved.v1')")
        page.reload()
        page.wait_for_function("typeof state !== 'undefined' && state.overlay")
        page.wait_for_load_state("networkidle")
        page.evaluate(OVERLAY_JS)
        d = Demo(page)
        d.page.evaluate("state.overlay.setOpacity(0.7); document.getElementById('opacity').value = 70")
        d.move(W * 0.4, H * 0.5, steps=1)
        start_offset = time.time() - t0     # trim the page load from the video

        # 0:00 title
        d.card("<h1>CoolCity AI</h1><p>Jaipur climate digital twin</p><p>Team Bug Bashers · ENIGMA 2.0 · EN2-07</p>")
        d.wait(5)
        d.card(None, show=False)
        d.wait(0.8)

        # 0:00-0:30 the heat map
        d.caption("Before Jaipur pours concrete, it should press <b>Ctrl+Z</b>.", "The heat map")
        d.wait(5)
        d.caption("Every 30 m of Jaipur in summer, from <b>10 Landsat satellite scenes</b>. "
                  "Red is 55 °C on the ground, blue is 43 °C.")
        d.move(W * 0.3, H * 0.35, steps=40)
        d.move(W * 0.5, H * 0.6, steps=40)
        d.wait(9)

        # 0:30-1:00 why is it hot
        d.caption("A hot plot by the <b>B2 Bypass</b>. Why is it so hot?", "Why is it hot?")
        d.fly(*B2_CENTRE, 15)
        d.click_xy(*d.map_xy(*B2_CENTRE))
        d.wait(2)
        d.caption("<b>54 °C</b>, 5 °C above the city average. The model explains it: <b>70% dry farmland</b> around it. "
                  "In Jaipur's summer, open dry ground is hotter than buildings.")
        d.wait(12)
        d.page.evaluate("map.closePopup()")

        # 1:00-1:45 draw a park
        d.caption("Say the city makes this <b>20 ha plot a park</b>. Pick Park, then drag over the plot.", "Option A: a park")
        d.draw_rect("park", *B2_RECT)
        d.show("#results")
        d.caption("In under a second: <b>8.7 °C cooler</b> on the site, <b>1.1 °C cooler</b> up to 300 m around, "
                  "and <b>54% less</b> storm runoff.")
        d.wait(10)
        d.click("#save-A")
        d.caption("Saved as <b>Scenario A</b>.")
        d.wait(3)

        # 1:45-2:30 buildings instead
        d.click("#clear")
        d.wait(1)
        d.caption("Now the other plan for the same plot: <b>a housing block</b>.", "Option B: buildings")
        d.draw_rect("buildings", *B2_RECT)
        d.show("#results")
        d.caption("The site cools only <b>4.5 °C</b>, and storm runoff goes <b>up 79%</b>.")
        d.wait(8)
        d.click("#save-B")
        d.wait(1)
        d.show("#compare")
        d.caption("The comparison: the <b>park wins</b> on heat and on flooding.")
        d.wait(10)

        # 2:30-3:00 best spots
        d.click("#clear")
        d.caption("Where should the next park go?", "Best places to cool")
        d.city()
        d.click("#spots-btn")
        page.wait_for_function("document.querySelectorAll('#spot-list li .badge').length > 0")
        d.wait(1)
        d.caption("The tool tested <b>692 open sites</b> and ranks them by cooling × residents. "
                  "The top 5 are in <b>north-west Jaipur</b>.")
        d.wait(7)
        spot = page.evaluate("(() => { const m = state.spotLayer.getLayers()[0].getLatLng(); return [m.lat, m.lng]; })()")
        d.click_xy(*d.map_xy(*spot))
        d.wait(2)
        d.click(".leaflet-popup [data-try]")
        page.wait_for_function("state.shapes.length > 0")
        d.fly(*spot, 15)
        d.show("#results")
        d.caption("One click adds the top spot as a park and scores it.")
        d.wait(7)

        # 3:00-3:20 PDF report
        d.caption("Every plan becomes a <b>one-page report</b> a planner can attach to a proposal.", "PDF report")
        with page.expect_download() as dl:
            d.click("#pdf-btn")
        pdf = OUT / "report.pdf"
        dl.value.save_as(pdf)
        png = OUT / "report.png"
        render_pdf_png(pdf, png)
        b64 = base64.b64encode(png.read_bytes()).decode()
        page.evaluate("""src => { const i = document.createElement('img'); i.id = 'demo-pdf'; i.src = src;
          document.body.appendChild(i); requestAnimationFrame(() => requestAnimationFrame(() => i.style.transform = 'none')); }""",
                      "data:image/png;base64," + b64)
        d.wait(10)
        page.evaluate("document.getElementById('demo-pdf').style.transform = 'translateX(120%)'")
        d.wait(1)
        d.city()

        # 3:20-4:00 close
        d.caption("The model scores <b>R² 0.82</b>, within <b>1 °C</b>, on parts of the city it never saw. "
                  "All data is free and open, so the same pipeline works for <b>any Indian city</b>.", "")
        d.wait(11)
        d.caption("")
        d.card("<h1>CoolCity AI</h1><p>Test the climate cost of a plan before it is built.</p>"
               "<p>Team Bug Bashers · Harsh Saini · Devesh Sharma · Naveen Sharma</p>")
        d.wait(6)

        video = page.video.path()
        ctx.close()
        browser.close()
    print(f"video={video}")
    print(f"trim={start_offset:.2f}")


if __name__ == "__main__":
    sys.exit(main())
