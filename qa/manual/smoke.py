"""Exercise the actual noVNC client, VNC authentication and the installed Kodi UI."""
import argparse
import csv
import io
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import sync_playwright


# The normal helper runs inside Kodi's container and keeps its credential there.
# Use a separate unauthenticated request to verify the manual runtime challenges it.
UNAUTHENTICATED_PING = """
import urllib.error, urllib.request
request = urllib.request.Request('http://127.0.0.1:8080/jsonrpc',
    b'{"jsonrpc":"2.0","id":1,"method":"JSONRPC.Ping"}', {'Content-Type':'application/json'})
try:
    with urllib.request.urlopen(request, timeout=4) as response:
        print(response.status)
except urllib.error.HTTPError as error:
    print(error.code)
"""


def compose(*args, **kwargs):
    return subprocess.run(['docker', 'compose', *args], text=True, check=True, capture_output=True,
                          timeout=90, **kwargs).stdout


def rpc(method, params=None):
    response = compose('exec', '-T', 'kodi', 'python3', '/opt/tacto/demo/rpc.py', method,
                       json.dumps(params or {}))
    return json.loads(response)['result']


def wait_for(label, probe, seconds=25):
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        try:
            last = probe()
            if last:
                return last
        except (OSError, urllib.error.URLError, subprocess.CalledProcessError, json.JSONDecodeError) as error:
            last = str(error)
        time.sleep(.25)
    raise AssertionError(f'{label} timed out ({last})')


def wait_window(window_id):
    def active():
        gui = rpc('GUI.GetProperties', {'properties': ['skin', 'currentwindow']})
        return gui['skin']['id'] == 'skin.tacto' and gui['currentwindow']['id'] == window_id
    wait_for(f'native Kodi window {window_id}', active)


def wait_console(url):
    def ready():
        with urllib.request.urlopen(url, timeout=3) as response:
            return response.status == 200
    wait_for('manual web console', ready, 300)


class Console:
    def __init__(self, browser, url, results):
        self.browser = browser
        self.url = url
        self.results = results
        self.page = None
        self.context = None

    def record(self, event, details):
        # Never record form input or request headers. Retain client initialization
        # failures, including JS/module fetch errors before the RFB handshake.
        with (self.results / 'browser.jsonl').open('a') as output:
            print(json.dumps({'time': time.time(), 'event': event, 'details': str(details)}), file=output)

    def login(self, secret, reject=False):
        if self.context:
            self.context.close()
        self.context = self.browser.new_context(viewport={'width': 1440, 'height': 900},
                                                device_scale_factor=1, locale='en-US')
        self.page = self.context.new_page()
        self.page.on('pageerror', lambda error: self.record('JavaScript error', error))
        self.page.on('requestfailed', lambda request: self.record('request failed', f'{request.url}: {request.failure}'))
        self.page.on('response', lambda response: self.record('HTTP error', f'{response.status} {response.url}')
                     if response.status >= 400 else None)
        self.page.on('websocket', lambda socket: self.record('WebSocket opened', socket.url))
        self.record('opening console', self.url)
        self.page.goto(self.url, wait_until='domcontentloaded', timeout=30000)
        # A valid, public static noVNC page alone is insufficient to see the desktop.
        prompt = self.page.locator('#noVNC_password_input')
        prompt.wait_for(state='visible', timeout=45000)
        connected = self.page.locator('html.noVNC_connected')
        assert not connected.count(), 'VNC session connected before password verification'
        prompt.fill(secret)
        self.page.locator('#noVNC_credentials_button').click()
        if reject:
            status = self.page.locator('#noVNC_status.noVNC_status_error')
            status.wait_for(state='visible', timeout=20000)
            assert not connected.count() and status.inner_text().strip(), 'wrong VNC password accepted'
            self.page.screenshot(path=str(self.results / '01-vnc-denied.png'))
            return
        connected.wait_for(state='attached', timeout=45000)
        prompt.wait_for(state='hidden', timeout=15000)
        self.page.wait_for_function('''() => {
            const c = document.querySelector('#noVNC_container canvas');
            return c && c.width === 1280 && c.height === 720;
        }''', timeout=45000)

    @property
    def canvas(self):
        return self.page.locator('#noVNC_container canvas')

    def pixels(self, name, *required, seconds=25, sidebar=False):
        # Read PNGs captured by Chromium after noVNC painted the RFB framebuffer.
        # Retry redraws without issuing any repeated clicks.
        path = self.results / f'{name}.png'
        transcript = self.results / f'{name}.txt'
        def frame():
            self.canvas.screenshot(path=str(path), timeout=8000)
            recognition = path
            if sidebar:
                recognition = self.results / f'{name}-sidebar.png'
                with Image.open(path) as image:
                    menu = image.convert('L').resize((1280, 720)).crop((65, 158, 270, 520))
                    menu.resize((410, 724)).point(lambda value: 0 if value > 165 else 255).save(recognition)
            output = subprocess.check_output(['tesseract', str(recognition), 'stdout', '--psm',
                                              '6' if sidebar else '11', 'tsv'],
                                             text=True, stderr=subprocess.DEVNULL, timeout=20)
            rows = list(csv.DictReader(io.StringIO(output), delimiter='\t'))
            words = [row for row in rows if row['text'].strip()]
            detected = ' '.join(row['text'] for row in words)
            transcript.write_text(detected)
            if not all(word.casefold() in detected.casefold() for word in required):
                return None
            # Convert the captured CSS-size bitmap back to Kodi's 1280x720
            # display. Native menus can appear at different offsets in noVNC.
            w, h = int(rows[0]['width']), int(rows[0]['height'])
            positions = {}
            for row in words:
                point = (1280 * (int(row['left']) + int(row['width']) / 2) / w,
                         720 * (int(row['top']) + int(row['height']) / 2) / h)
                if sidebar:
                    point = (65 + (int(row['left']) + int(row['width']) / 2) / 2,
                             158 + (int(row['top']) + int(row['height']) / 2) / 2)
                token = row['text'].casefold()
                positions[token] = min(positions.get(token, point), point)
            if sidebar and any(term.casefold() not in positions for term in required):
                return None
            return positions
        return wait_for(f'noVNC pixels containing {required}', frame, seconds)

    def tap(self, x, y):
        box = self.canvas.bounding_box()
        assert box and box['width'] > 0 and box['height'] > 0, 'no visible noVNC canvas'
        px = box['x'] + x * box['width'] / 1280
        py = box['y'] + y * box['height'] / 720
        self.page.mouse.click(px, py)


def verify_bindings():
    container = compose('ps', '-q', 'kodi').strip()
    configuration = json.loads(subprocess.check_output(['docker', 'inspect', container], text=True))[0]
    bindings = configuration['NetworkSettings']['Ports']
    exposed = {port: values for port, values in bindings.items() if values}
    assert set(exposed) == {'6080/tcp'}, exposed
    assert exposed['6080/tcp'] == [{'HostIp': '127.0.0.1', 'HostPort': os.environ['TACTO_WEB_PORT']}], exposed


def wait_for_guest_health():
    # HTTP 200 on noVNC's static index is possible before startup of the RFB
    # backend has finished. Wait for the new container's own end-to-end check.
    container = compose('ps', '-q', 'kodi').strip()
    def ready():
        state = json.loads(subprocess.check_output(['docker', 'inspect', container], text=True))[0]['State']
        if not state['Running']:
            raise RuntimeError(f'Kodi container exited ({state["ExitCode"]})')
        return state.get('Health', {}).get('Status') == 'healthy'
    wait_for('interactive Kodi guest health check', ready, 300)


def exercise(console, secret, browser_only):
    base = console.url
    if not browser_only:
        wait_for_guest_health()
        # Repeated idle probes must leave TigerVNC's authentication budget untouched.
        for number in range(1, 13):
            compose('exec', '-T', 'kodi', 'python3', '/opt/tacto/demo/desktop.py', '--health')
            console.record('pre-login health check passed', number)
    wait_console(base)
    # Browser-only mode may be called through a guest SSH tunnel while Kodi is bootstrapping.
    # The challenge and the actual framebuffer are independently verified.
    console.login('Bad00000' if secret != 'Bad00000' else 'Bad00001', reject=True)
    console.login(secret)
    home = console.pixels('02-home', 'Movies', 'Music', seconds=240, sidebar=True)
    if browser_only:
        return ['RFB wrong password rejected', 'authenticated noVNC session', 'rendered native Kodi home']
    verify_bindings()
    assert compose('exec', '-T', 'kodi', 'python3', '-c', UNAUTHENTICATED_PING).strip() == '401'
    assert rpc('JSONRPC.Ping') == 'pong'
    wait_window(10000)
    console.tap(*home['movies'])
    wait_window(10025)
    movies = rpc('VideoLibrary.GetMovies', {'properties': ['year', 'plot', 'art']})['movies']
    movie = next(item for item in movies if item['label'] == 'Moon Harbour')
    assert movie['art'].get('poster') and movie['art'].get('fanart') and movie['plot'] and movie['year'] == 2024
    rpc('VideoLibrary.SetMovieDetails', {'movieid': movie['movieid'], 'userrating': 9})
    console.pixels('03-library', 'Movies')
    console.context.close()
    console.context = None
    compose('restart', 'kodi')
    wait_for_guest_health()
    wait_console(base)
    console.login(secret)
    wait_window(10000)
    console.pixels('04-restarted', 'Movies', 'Music', seconds=90, sidebar=True)
    restored = rpc('VideoLibrary.GetMovieDetails', {'movieid': movie['movieid'],
                                                    'properties': ['userrating', 'art']})['moviedetails']
    assert restored['userrating'] == 9 and restored['art'] == movie['art']
    return ['12 pre-login health checks passed', 'wrong VNC password rejected',
            'real noVNC pointer opened the native Movies window',
            'loopback-only host port', 'authenticated Kodi JSON-RPC',
            'movie metadata, poster and fanart', 'movie rating and artwork after Compose restart']


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument('--browser-only', action='store_true', help='Run through a pre-existing VM or SSH tunnel')
    cli.add_argument('--url', required=True)
    cli.add_argument('--results', type=Path, required=True)
    cli.add_argument('--password-file', type=Path, required=True)
    args = cli.parse_args()
    if urlsplit(args.url).hostname not in ('localhost', '127.0.0.1', '::1'):
        cli.error('Use a local port or a local SSH tunnel to the manual session.')
    args.results.mkdir(parents=True, exist_ok=True)
    secret = args.password_file.read_text().rstrip('\r\n')
    executable = shutil.which('google-chrome') or shutil.which('chromium')
    if not executable:
        raise RuntimeError('Install Google Chrome or Chromium to run the browser acceptance.')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=executable, headless=True)
        console = Console(browser, args.url, args.results)
        try:
            checks = exercise(console, secret, args.browser_only)
            (args.results / 'passed.json').write_text(json.dumps({'checks': checks,
                'browser': browser.version, 'resolution': [1280, 720]}, indent=2))
        except Exception:
            if console.page and not console.page.is_closed():
                console.page.screenshot(path=str(args.results / 'failure.png'), timeout=5000)
            raise
        finally:
            browser.close()


if __name__ == '__main__':
    main()
