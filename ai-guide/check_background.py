"""Check that the background layers stay pinned to the screen and the stars are drawn.
Run from the repo root: python ai-guide/check_background.py"""
import functools, http.server, os, pathlib, sys, threading
from playwright.sync_api import sync_playwright

site = pathlib.Path(__file__).resolve().parent.parent / "website"
class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args): pass
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
threading.Thread(target=server.serve_forever, daemon=True).start()

failed = False
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
    for motion in ("no-preference", "reduce"):
        for html in sorted(site.glob("*.html")):
            page = browser.new_page(reduced_motion=motion)
            page.goto(f"http://127.0.0.1:{server.server_port}/{html.name}")
            page.wait_for_timeout(1000)
            page.evaluate("scrollTo({top: 600, behavior: 'instant'})")
            page.wait_for_timeout(300)
            ok = page.evaluate("""() => {
              const c = document.querySelector('#nx-stars');
              const opaqueBody = getComputedStyle(document.body).backgroundColor !== 'rgba(0, 0, 0, 0)';
              return !!c && c.getBoundingClientRect().top === 0 && !opaqueBody &&
                c.getContext('2d').getImageData(0, 0, c.width, c.height).data.some((v, i) => i % 4 === 3 && v > 0);
            }""")
            failed |= not ok
            print("ok  " if ok else "FAIL", motion, html.name)
            page.close()
    browser.close()
sys.exit(1 if failed else 0)
