"""Install both candidate ZIPs and drive real Android MotionEvents into Kodi."""
import json
import subprocess
import sys
import time
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acceptance import entries, observe, rpc, wait_for
from fixtures import configure_content, generate_media, settings, write_xml
from player_qa import android_input, exercise_locked_player

PACKAGE = 'org.xbmc.kodi'
FILES = Path('/storage/emulated/0/Android/data') / PACKAGE / 'files'
PROFILE = FILES / '.kodi'
USERDATA = PROFILE / 'userdata'
DEVICE_MEDIA = FILES / 'qa-media'


def adb(*args, **kwargs):
    return subprocess.run(['adb', *map(str, args)], check=True, timeout=90, **kwargs)


def shell(*args):
    return adb('shell', *args, capture_output=True, text=True).stdout.strip()


def start():
    shell('am', 'start', '-n', PACKAGE + '/.Splash')
    wait_for('Kodi HTTP server', lambda: rpc('JSONRPC.Ping') == 'pong', 120)
    version = rpc('Application.GetProperties', properties=['version'])['version']
    assert (version['major'], version['minor']) == (21, 3), version


def stop():
    rpc('Application.Quit')
    # Android may retain inactive Java processes; wait for Kodi's clean native exit
    # so settings and SQLite have closed before accessing the disposable profile.
    def stopped():
        processes = shell('ps', '-A').splitlines()
        if not any(line.split()[-1] == PACKAGE for line in processes if line.split()):
            return True
        return 'Application stopped' in shell('tail', '-n', '100', PROFILE / 'temp/kodi.log')
    wait_for('Kodi native shutdown', stopped, 60)
    shell('am', 'force-stop', PACKAGE)


def prepare(archives, work):
    addons = work / 'addons'
    userdata = work / 'userdata'
    userdata.mkdir()
    local_media = work / 'qa-media'
    generate_media(local_media, userdata)
    sources = ET.parse(userdata / 'sources.xml').getroot()
    for path in sources.findall('./video/source/path'):
        path.text = str(DEVICE_MEDIA / Path(path.text).relative_to(local_media)) + '/'
    write_xml(userdata / 'sources.xml', sources)
    advanced = ET.Element('advancedsettings')
    ET.SubElement(advanced, 'loglevel', hide='true').text = '1'
    write_xml(userdata / 'advancedsettings.xml', advanced)
    settings(userdata, 'skin.estuary')
    for addon in ('script.tacto', 'skin.tacto'):
        archive, = archives.glob(f'{addon}-*.zip')
        with ZipFile(archive) as package:
            assert all(name.split('/')[0] == addon and '..' not in Path(name).parts
                       for name in package.namelist())
            package.extractall(addons)
    shell('mkdir', '-p', PROFILE)
    adb('push', addons, PROFILE)
    adb('push', userdata, PROFILE)
    adb('push', local_media, FILES)
    start()
    for addon in ('script.tacto', 'skin.tacto'):
        rpc('Addons.SetAddonEnabled', addonid=addon, enabled=True)
    stop()
    database = shell('ls', f'{USERDATA}/Database/MyVideos[0-9]*.db').splitlines()
    assert len(database) == 1, database
    (userdata / 'Database').mkdir()
    dbfile = userdata / 'Database' / Path(database[0]).name
    adb('pull', database[0], dbfile)
    configure_content(userdata, DEVICE_MEDIA)
    adb('push', dbfile, database[0])
    adb('pull', USERDATA / 'guisettings.xml', userdata / 'guisettings.xml')
    settings(userdata, 'skin.tacto')
    adb('push', userdata / 'guisettings.xml', USERDATA / 'guisettings.xml')
    start()
    rpc('VideoLibrary.Scan', showdialogs=False)
    wait_for('eight fixture movies', lambda: len(rpc('VideoLibrary.GetMovies').get('movies', [])) == 8, 120)
    wait_for('four fixture episodes', lambda: len(rpc('VideoLibrary.GetEpisodes').get('episodes', [])) == 4, 120)


class TouchSmoke:
    def __init__(self, output, inject):
        self.output = output
        self.inject = inject
        self.events = []

    def log(self, name, **data):
        self.events.append({'event': name, **data})
        with (self.output / 'android-events.jsonl').open('a') as log:
            print(json.dumps(self.events[-1], ensure_ascii=False), file=log)

    def expect(self, **wanted):
        def matched():
            state = observe()
            return state if all(state[key] == value for key, value in wanted.items()) else False
        try:
            state = wait_for(str(wanted), matched, 25)
        except AssertionError as error:
            raise AssertionError(f'{wanted} not reached, latest {observe()}') from error
        self.log('state', **state)
        return state

    def tap(self, x, y):
        # Android injects ACTION_DOWN/UP from a touchscreen, with no mouse hover.
        shell('input', 'touchscreen', 'tap', x, y)
        self.log('tap', x=x, y=y)

    def choose(self, label):
        slot = entries(observe()).index(label)
        self.tap(241 + 398 * (slot % 3), 298 + 208 * (slot // 3))

    def capture(self, name, word):
        path = self.output / f'{name}.png'
        time.sleep(.4)
        with path.open('wb') as image:
            adb('exec-out', 'screencap', '-p', stdout=image)
        with Image.open(path) as image:
            assert image.size == (1280, 720), f'unexpected orientation or viewport: {image.size}'
            assert image.convert('L').entropy() > .7, 'empty frame'
        found = subprocess.check_output(['tesseract', str(path), 'stdout', '--psm', '11'], text=True)
        (self.output / f'{name}.txt').write_text(found)
        assert word.casefold() in found.casefold(), (word, found)

    def pin(self):
        for x, y in [(492, 361), (640, 439), (640, 283), (788, 361), (788, 517)]:
            self.tap(x, y)

    def lock(self, kind, title):
        self.tap(1148, 52)
        self.expect(View='pin', PinStep='new')
        self.pin()
        self.expect(View='pin', PinStep='confirm')
        self.pin()
        return self.expect(View=kind, Title=title, Locked='true')

    def run(self):
        self.expect(View='home', Locked='false')
        self.capture('01-home', 'Serien')
        # The third card has never received focus. Exactly one tap must enter it.
        self.choose('Serien')
        self.expect(View='shows')
        self.tap(96, 52)
        self.expect(View='home')
        self.choose('Filme')
        first = self.expect(View='movies', Page='1')
        assert len(entries(first)) == 6, first
        # A GUI property may change a frame before its control group is hit-testable.
        # Observe the first movie page in actual pixels before injecting the sole swipe.
        self.capture('01b-before-swipe', 'City Day')
        shell('input', 'touchscreen', 'swipe', 1040, 380, 240, 380, 150)
        self.log('swipe-left')
        second = self.expect(View='movies', Page='2')
        assert len(entries(second)) == 2 and set(entries(second)).isdisjoint(entries(first)), second
        self.capture('02-after-swipe', 'Filme')
        self.tap(96, 52)
        self.expect(View='home')
        self.choose('Filmsets')
        self.expect(View='sets')
        self.choose('Disney')
        self.expect(View='set', Title='Disney')
        self.lock('set', 'Disney')
        shell('input', 'keyevent', 'KEYCODE_BACK')
        time.sleep(.4)
        locked = self.expect(View='set', Title='Disney', Locked='true')
        assert set(entries(locked)) == {'Moon Harbour', 'Paper Boats'}, locked
        self.capture('03-scoped-set', 'Disney')
        exercise_locked_player(self, shell, adb, 'Moon Harbour', 'frame')
        exercise_locked_player(self, shell, adb, 'Paper Boats', 'live')
        self.tap(1148, 52)
        self.expect(View='pin', PinStep='unlock')
        self.pin()
        self.expect(View='home', Locked='false')
        self.choose('Serien')
        self.expect(View='shows')
        self.choose('Bluey')
        self.expect(View='show', Title='Bluey')
        bluey = self.lock('show', 'Bluey')
        seasons = entries(bluey)
        assert len(seasons) == 2, bluey
        self.choose(seasons[0])
        first_season = self.expect(View='season', Locked='true')
        assert entries(first_season) == ['Garden Game'], first_season
        self.capture('04-bluey-season', 'Garden')
        self.tap(96, 52)
        self.expect(View='show', Title='Bluey', Locked='true')
        # A fresh Kodi process must restore the show boundary from durable storage.
        adb('pull', PROFILE / 'temp/kodi.log', self.output / 'kodi-before-restart.log')
        stop()
        start()
        bluey = self.expect(View='show', Title='Bluey', Locked='true')
        assert entries(bluey) == seasons, bluey
        shell('input', 'keyevent', 'KEYCODE_BACK')
        time.sleep(.4)
        self.expect(View='show', Title='Bluey', Locked='true')
        self.capture('05-bluey-after-restart', 'Bluey')
        # Kodi can keep drawing our dialog after failing to load a native skin window.
        # Read the current run's renderer log before marking the installation accepted.
        kodi_log = self.output / 'kodi.log'
        adb('pull', PROFILE / 'temp/kodi.log', kodi_log)
        missing = [line for log in (self.output / 'kodi-before-restart.log', kodi_log)
                   for line in log.read_text(errors='replace').splitlines()
                   if 'Unable to load window XML:' in line and '/skin.tacto/' in line]
        if missing:
            raise AssertionError('Kodi could not load these skin windows:\n' + '\n'.join(missing))
        self.log('native-window-load-check', missing=missing)
        (self.output / 'passed.json').write_text(json.dumps({
            'status': 'passed', 'kodi': '21.3 Omega', 'api': shell('getprop', 'ro.build.version.sdk'),
            'abi': shell('getprop', 'ro.product.cpu.abi'), 'input': 'Android touchscreen MotionEvents',
            'checks': ['single-tap unfocused card', 'single swipe to page two', 'set lock and Android Back',
                       'indexed and live video drag previews with MotionEvents and release seeks',
                       'double tap backwards and forwards', 'PIN unlock', 'show lock and season navigation', 'show boundary restored after restart'],
        }, indent=2))


if __name__ == '__main__':
    archives, output, work = map(Path, sys.argv[1:])
    try:
        with android_input() as inject:
            prepare(archives, work)
            TouchSmoke(output, inject).run()
    except Exception:
        with (output / 'failure.png').open('wb') as image:
            subprocess.run(['adb', 'exec-out', 'screencap', '-p'], stdout=image, timeout=15)
        raise
