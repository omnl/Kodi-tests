"""Install both candidate ZIPs and drive real Android MotionEvents into Kodi."""
import csv
import io
import json
import subprocess
import sys
import time
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acceptance import rpc, wait_for
from fixtures import configure_content, generate_media, settings, write_xml
from player_qa import active_video, android_input, exercise_player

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
    wait_for('the complete fixture scan', lambda: not condition('Library.IsScanningVideo'), 120)
    # The initial home widgets were created against an empty media database.
    # Boot again to exercise the normal already-indexed client.
    stop()
    start()


class TouchSmoke:
    def __init__(self, output, inject):
        self.output = output
        self.inject = inject
        self.events = []

    def log(self, name, **data):
        self.events.append({'event': name, **data})
        with (self.output / 'android-events.jsonl').open('a') as log:
            print(json.dumps(self.events[-1], ensure_ascii=False), file=log)

    def tap(self, x, y):
        # A single contact has no preceding mouse hover to focus the target.
        shell('input', 'touchscreen', 'tap', x, y)
        self.log('tap', x=x, y=y)

    def window(self, number):
        wait_for(f'Kodi window {number}', lambda: condition(f'Window.IsVisible({number})'), 30)
        self.log('window', id=number)

    def capture(self, name, *, word=None, sidebar=False, row_box=None):
        """Save the screen and locate text inside the requested native control."""
        path = self.output / f'{name}.png'
        def visible_text():
            with path.open('wb') as image:
                adb('exec-out', 'screencap', '-p', stdout=image)
            recognition = path
            with Image.open(path) as image:
                assert image.size == (1280, 720), image.size
                if image.convert('L').entropy() < .7:
                    return False
                if word and sidebar:
                    # Isolate the sidebar text from the icons and active cyan row.
                    crop = image.crop((65, 158, 295, 699)).convert('L').resize((460, 1082))
                    recognition = self.output / f'{name}-sidebar.png'
                    crop.point(lambda value: 0 if value > 160 else 255).save(recognition)
                elif row_box:
                    crop = image.crop(row_box).convert('L')
                    crop = crop.resize((crop.width * 3, crop.height * 3))
                    recognition = self.output / f'{name}-row.png'
                    crop.point(lambda value: 0 if value > 165 else 255).save(recognition)
            if word is None:
                return True
            mode = '7' if row_box else ('6' if sidebar else '11')
            tsv = subprocess.check_output(
                ['tesseract', str(recognition), 'stdout', '--psm', mode, 'tsv'],
                stderr=subprocess.DEVNULL, text=True, timeout=12,
            )
            (self.output / f'{name}.tsv').write_text(tsv)
            for row in csv.DictReader(io.StringIO(tsv), delimiter='\t'):
                if row['text'].casefold().strip('.,:') != word.casefold():
                    continue
                x = int(row['left']) + int(row['width']) // 2
                y = int(row['top']) + int(row['height']) // 2
                if row_box:
                    return row_box[0] + x // 3, row_box[1] + y // 3
                return (65 + x // 2, 158 + y // 2) if sidebar else (x, y)
            return False
        return wait_for(f'{name} rendered {word or "Kodi"}', visible_text, 25)

    def enter_pin(self):
        self.window(10109)
        # Estuary's numeric keypad in the 1280 × 720 Android viewport.
        for x, y in [(523, 403), (593, 469), (593, 336), (663, 403), (750, 507)]:
            self.tap(x, y)
        time.sleep(.65)

    def kiosk(self):
        if condition('Skin.HasSetting(kioskmode)'):
            raise AssertionError('Expected an unlocked skin before opening its settings')
        # Kodi can acknowledge ActivateWindow while the previous playback's
        # DialogBusy is closing and discard it without opening SkinSettings.
        next_request = 0
        def settings_open():
            nonlocal next_request
            if condition('Window.IsActive(10035)'):
                return True
            now = time.monotonic()
            if now >= next_request and not condition('System.HasActiveModalDialog'):
                rpc('GUI.ActivateWindow', window='skinsettings')
                next_request = now + 1.5
            return False
        wait_for('unobstructed native skin settings', settings_open, 30)
        self.log('window', id=10035)
        wait_for('native kiosk control', lambda: condition('Control.IsVisible(19200)'))
        self.tap(*self.capture('06-skin-settings', word='Kiosk', row_box=(320, 90, 530, 137)))
        self.enter_pin()
        self.enter_pin()
        wait_for('optional kiosk enabled', lambda: condition('Skin.HasSetting(kioskmode)'))
        rpc('GUI.ActivateWindow', window='home')
        self.window(10000)
        self.capture('07-kiosk-home', word='Movies', sidebar=True)
        stop()
        start()
        self.window(10000)
        assert condition('Skin.HasSetting(kioskmode)'), 'enabled kiosk lost on restart'
        # An active kiosk can still browse the complete native library.
        self.tap(*self.capture('08-kiosk-restarted', word='Movies', sidebar=True))
        self.window(10025)
        self.tap(1247, 33)
        self.enter_pin()
        wait_for('native header PIN unlock', lambda: not condition('Skin.HasSetting(kioskmode)'))
        self.log('kiosk-disabled')

    def library(self, catalog):
        self.window(10000)
        assert not condition('Skin.HasSetting(kioskmode)'), 'new profile started in kiosk mode'
        # Start with an unfocused category. Choose the real menu, not a movie widget.
        tv = self.capture('01-home', word='shows', sidebar=True)
        selected = label('Container(9000).ListItem.Label')
        assert selected.casefold() != 'tv shows', f'TV shows already selected on first boot: {selected}'
        self.log('single-tap-home', previously_selected=selected, target='TV shows')
        self.tap(*tv)
        self.window(10025)
        wait_for('standard TV library', lambda: condition('Container.Content(tvshows)'))
        self.capture('02-tv-library')
        shell('input', 'keyevent', 'KEYCODE_BACK')
        self.window(10000)
        # Estuary brings the previous category to the first visible row.
        # 'Movies' is immediately above 'TV shows' in the native fixed list.
        rpc('Input.Up')
        wait_for('Movie category scrolled into view',
                 lambda: label('Container(9000).ListItem.Label').casefold() == 'movies')
        self.tap(*self.capture('03-home-movies', word='Movies', sidebar=True))
        self.window(10025)
        wait_for('standard movie library', lambda: condition('Container.Content(movies)'))
        # The default library view can focus '..' or a film-set item initially.
        for _ in range(len(catalog) + 2):
            title = label('ListItem.Title')
            if title in catalog:
                break
            rpc('Input.Down')
            time.sleep(.3)
        else:
            raise AssertionError(f'Could not focus a fixture movie, last item {title!r}')
        self.capture('04-native-movie-list')
        self.tap(1247, 33)
        self.window(12003)
        movie = catalog[title]
        assert movie.get('plot') and movie.get('genre'), movie
        assert movie.get('art', {}).get('poster') and movie['art'].get('fanart'), movie
        wait_for('native information backdrop',
                 lambda: label('Window(Home).Property(infobackground)'))
        self.capture('05-movie-information', word=title.split()[0])
        self.log('native-metadata', title=title, art=sorted(movie['art']), plot=movie['plot'])
        # Native video info opens focused on its Play icon (Kodi control 8).
        assert condition('Control.HasFocus(8)'), 'Play is not focused in native video information'
        rpc('Input.Select')
        player = wait_for(f'play {title} from its information dialog', lambda: active_video(title))
        rpc('Player.Stop', playerid=player)
        wait_for('information playback stopped', lambda: not rpc('Player.GetActivePlayers')
                 and not condition('Window.IsActive(fullscreenvideo)'))

    def player(self, movie, kind):
        rpc('Player.Open', item={'movieid': movie['movieid']}, options={'resume': False})
        exercise_player(self, adb, movie['title'], kind)

    def run(self):
        wait_for('indexed movies and episodes available after restart', lambda:
                 not condition('Library.IsScanningVideo') and
                 len(rpc('VideoLibrary.GetMovies').get('movies', [])) == 8 and
                 len(rpc('VideoLibrary.GetEpisodes').get('episodes', [])) == 4, 120)
        movies = rpc('VideoLibrary.GetMovies', properties=['plot', 'art', 'title', 'genre'])['movies']
        catalog = {movie['title']: movie for movie in movies}
        checks = [
            ('library', lambda: self.library(catalog)),
            ('kiosk', self.kiosk),
            ('indexed-player', lambda: self.player(catalog['Moon Harbour'], 'frame')),
            ('live-player', lambda: self.player(catalog['Paper Boats'], 'live')),
        ]
        failures = []
        for name, check in checks:
            try:
                check()
                self.log('check-passed', name_of_check=name)
            except (AssertionError, RuntimeError, OSError, subprocess.SubprocessError) as error:
                failures.append(f'{name}: {error}')
                self.log('check-failed', name_of_check=name, error=str(error))
                with (self.output / f'failure-{name}.png').open('wb') as image:
                    adb('exec-out', 'screencap', '-p', stdout=image)
                # Record the problem before restarting with the same persisted profile.
                # A transport failure must not hide results from native menus or kiosk.
                adb('pull', PROFILE / 'temp/kodi.log', self.output / f'kodi-{name}.log')
                stop()
                start()
        if failures:
            raise AssertionError('\n'.join(failures))
        log = self.output / 'kodi.log'
        adb('pull', PROFILE / 'temp/kodi.log', log)
        missing = [line for line in log.read_text(errors='replace').splitlines()
                   if 'Unable to load window XML:' in line and '/skin.tacto/' in line]
        assert not missing, missing
        (self.output / 'passed.json').write_text(json.dumps({
            'status': 'passed', 'kodi': '21.3 Omega', 'api': shell('getprop', 'ro.build.version.sdk'),
            'abi': shell('getprop', 'ro.product.cpu.abi'), 'input': 'Android touchscreen MotionEvents',
            'checks': ['native home navigated by single touch', 'native TV and movie libraries',
                       'movie information with plot, genre, poster and fanart', 'native information Play action',
                       'external JSON-RPC playback', 'indexed and decoder previews at two drag positions',
                       'double tap backwards and forwards', 'kiosk off by default',
                       'skin configuration PIN opt-in', 'kiosk reboot and unrestricted library navigation',
                       'upper toolbar PIN unlock'],
        }, indent=2))


def condition(expression):
    return rpc('XBMC.GetInfoBooleans', booleans=[expression])[expression]


def label(expression):
    return rpc('XBMC.GetInfoLabels', labels=[expression])[expression]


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
