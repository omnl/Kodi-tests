"""Exercise the actual noVNC client, VNC authentication and the installed Kodi UI."""
import argparse
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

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


def view():
    names = ['View', 'Title', 'Locked', 'PinStep', 'CanBack', *(f'Entry.{i}' for i in range(6))]
    labels = [f'Window(Home).Property(Tacto.{k})' for k in names]
    values = rpc('XBMC.GetInfoLabels', {'labels': labels})
    return {name: values.get(key, '') for name, key in zip(names, labels)}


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


def expect(**wanted):
    def match():
        state = view()
        return state if all(state[key] == value for key, value in wanted.items()) else False
    try:
        return wait_for(str(wanted), match)
    except AssertionError as error:
        raise AssertionError(f'{wanted}: current Kodi view is {view()}') from error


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
        self.page.wait_for_function('''() => {
            const c = document.querySelector('#noVNC_container canvas');
            return c && c.width === 1280 && c.height === 720;
        }''', timeout=45000)

    @property
    def canvas(self):
        return self.page.locator('#noVNC_container canvas')

    def pixels(self, name, *required, seconds=25):
        # Read PNGs captured by Chromium after noVNC painted the RFB framebuffer.
        # Retry redraws without issuing any repeated clicks.
        path = self.results / f'{name}.png'
        transcript = self.results / f'{name}.txt'
        def frame():
            self.canvas.screenshot(path=str(path), timeout=8000)
            detected = subprocess.check_output(['tesseract', str(path), 'stdout', '--psm', '11'],
                                               text=True, stderr=subprocess.DEVNULL, timeout=20)
            transcript.write_text(detected)
            return all(word.casefold() in detected.casefold() for word in required)
        wait_for(f'noVNC pixels containing {required}', frame, seconds)

    def tap(self, x, y):
        box = self.canvas.bounding_box()
        assert box and box['width'] > 0 and box['height'] > 0, 'no visible noVNC canvas'
        px = box['x'] + x * box['width'] / 1280
        py = box['y'] + y * box['height'] / 720
        self.page.mouse.click(px, py)

    def pin(self):
        for x, y in [(492, 361), (640, 439), (640, 283), (788, 361), (788, 517)]:
            self.tap(x, y)
            time.sleep(.10)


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
    console.pixels('02-home', 'Mediathek', 'Filmsets', 'Serien', seconds=240)
    if browser_only:
        return ['RFB wrong password rejected', 'authenticated noVNC session', 'rendered Tacto Home']
    verify_bindings()
    assert compose('exec', '-T', 'kodi', 'python3', '-c', UNAUTHENTICATED_PING).strip() == '401'
    assert rpc('JSONRPC.Ping') == 'pong'
    expect(View='home', Locked='false')
    console.tap(640, 298)
    sets = expect(View='sets')
    index = next(i for i in range(6) if sets[f'Entry.{i}'] == 'Disney')
    console.tap(241 + 398 * (index % 3), 298 + 208 * (index // 3))
    expect(View='set', Title='Disney')
    console.tap(1148, 52)
    expect(View='pin', PinStep='new')
    console.pin()
    expect(View='pin', PinStep='confirm')
    console.pin()
    expect(View='set', Title='Disney', Locked='true')
    console.page.keyboard.press('Escape')
    console.tap(96, 52)
    console.pixels('03-kiosk', 'Disney', 'Entsperren', 'Paper Boats')
    locked = expect(View='set', Title='Disney', Locked='true', CanBack='false')
    assert {locked[f'Entry.{i}'] for i in range(6)} == {'', 'Moon Harbour', 'Paper Boats'}, locked
    console.context.close()
    console.context = None
    compose('restart', 'kodi')
    wait_for_guest_health()
    wait_console(base)
    console.login(secret)
    expected = expect(View='set', Title='Disney', Locked='true', CanBack='false')
    assert expected['Entry.0'] == locked['Entry.0'] and expected['Entry.1'] == locked['Entry.1']
    console.pixels('04-persistent-kiosk', 'Disney', 'Entsperren', 'Paper Boats', seconds=90)
    console.tap(1148, 52)
    expect(View='pin', PinStep='unlock')
    console.pin()
    expect(View='home', Locked='false')
    console.pixels('05-unlocked', 'Mediathek', 'Serien')
    return ['12 pre-login health checks passed', 'wrong VNC password rejected',
            'real noVNC rendering and pointer input',
            'loopback-only host port', 'authenticated Kodi JSON-RPC', 'Disney boundary and back',
            'scope after Compose restart', 'PIN unlock in browser']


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
