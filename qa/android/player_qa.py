"""Observe Android touch scrubbing through the actual player, pixels and Kodi's clock."""
import os
import re
import socket
from contextlib import contextmanager
import subprocess

from PIL import Image, ImageOps, ImageStat

from acceptance import rpc, wait_for


@contextmanager
def android_input():
    """Connect once to the instrumentation process through ADB's localhost forward."""
    def connect():
        connection = socket.create_connection(('127.0.0.1', int(os.environ['TACTO_TEST_INPUT_PORT'])), timeout=5)
        reader = connection.makefile('rb')
        try:
            if reader.readline() == b'READY\n':
                return connection, reader
        except OSError:
            pass
        reader.close()
        connection.close()
        return None

    connection, reader = wait_for('Android instrumentation ready', connect, 30)
    with connection, reader:
        def inject(action, x, y):
            connection.sendall(f'{action} {x} {y}\n'.encode('ascii'))
            if reader.readline() != b'OK\n':
                raise RuntimeError(f'Android did not acknowledge {action}')
        try:
            yield inject
        finally:
            connection.sendall(b'QUIT\n')


def properties(*names):
    labels = [f'Window(Home).Property(Tacto.{name})' for name in names]
    result = rpc('XBMC.GetInfoLabels', labels=labels)
    return {key: result.get(label, '') for key, label in zip(names, labels)}


def seconds(stamp):
    return (stamp['hours'] * 3600 + stamp['minutes'] * 60 + stamp['seconds'] +
            stamp['milliseconds'] / 1000)


def av_clock(player):
    return rpc('Player.GetProperties', playerid=player, properties=['speed', 'time', 'totaltime'])


def active_video(title):
    for item in rpc('Player.GetActivePlayers'):
        if item['type'] == 'video':
            label = rpc('Player.GetItem', playerid=item['playerid'], properties=['title'])['item']
            if label.get('title') == title:
                return item['playerid']
    return None


def preview_at(kind, target):
    state = properties('Scrubbing', 'PreviewImage', 'PreviewTime', 'PreviewPercent', 'PreviewKind')
    if state['Scrubbing'] != 'true' or state['PreviewKind'] != kind or not state['PreviewTime']:
        return None
    if abs(float(state['PreviewPercent']) - target) > 5:
        return None
    return state


def check_preview_pixels(ui, adb, kind, target, state):
    # The fixture encodes a red rectangle until second 45 and a blue one afterwards.
    # Sample the rectangle *inside the floating thumbnail* while the pointer stays down.
    # This rejects a static movie poster and catches the decoder painting in the wrong place.
    stem = f'player-{kind}-held-{target}'
    path = ui.output / f'{stem}.png'
    left = min(962, max(42, round(52 + 1176 * float(state['PreviewPercent']) / 100 - 138)))
    def marker():
        with path.open('wb') as screenshot:
            adb('exec-out', 'screencap', '-p', stdout=screenshot)
        with Image.open(path) as image:
            assert image.size == (1280, 720), image.size
            patch = image.convert('RGB').crop((left + 45, 408, left + 57, 420))
            red, green, blue = ImageStat.Stat(patch).mean
        return ((red > max(green, blue) + 65) if target < 50 else
                (blue > max(green, red) + 65))
    wait_for(f'{kind} decoded marker at {target}%', marker, 8)
    with Image.open(path) as image:
        text_box = image.convert('L').crop((left + 10, 525, left + 266, 569)).resize((768, 132))
        text_box = ImageOps.autocontrast(ImageOps.invert(text_box))
        text_path = ui.output / f'{stem}-time.png'
        text_box.save(text_path)
    detected = subprocess.check_output(['tesseract', str(text_path), 'stdout', '--psm', '7',
                                        '-c', 'tessedit_char_whitelist=0123456789:'], text=True)
    (ui.output / f'{stem}.txt').write_text(detected)
    expected = re.sub(r'\D', '', state['PreviewTime']).lstrip('0')
    actual = re.sub(r'\D', '', detected).lstrip('0')
    assert expected == actual, (state, detected)
    ui.log('decoded-preview', kind=kind, requested=target, **state)


def exercise_locked_player(ui, shell, adb, title, kind):
    ui.choose(title)
    ui.expect(View='player', Locked='true')
    player = wait_for('scoped Android player', lambda: active_video(title), 25)
    if properties('Transport')['Transport'] != 'true':
        ui.tap(640, 300)
    ui.tap(1140, 649)
    wait_for('pause before drag', lambda: av_clock(player)['speed'] == 0)
    initial_clock = seconds(av_clock(player)['time'])
    duration = seconds(av_clock(player)['totaltime'])
    assert 88 <= duration <= 92, duration

    def motion(action, x):
        ui.inject(action, x, 596)
        ui.log('motion', action=action, x=x, y=596)

    x = 80
    motion('DOWN', x)
    try:
        for percent in (30, 70):
            x = round(52 + 1176 * percent / 100)
            motion('MOVE', x)
            state = wait_for(f'{kind} preview at {percent}%', lambda: preview_at(kind, percent), 7)
            check_preview_pixels(ui, adb, kind, percent, state)
            if kind == 'frame':
                assert state['PreviewImage'], state
                # With indexed images, no decoder seek happens until the finger lifts.
                assert abs(seconds(av_clock(player)['time']) - initial_clock) < 2
    finally:
        motion('UP', x)
    released = float(state['PreviewPercent']) * duration / 100
    # The live decoder may already show this time before Android dispatches UP.
    # Wait for the UI's release acknowledgement as well as the actual media clock.
    wait_for('commit release target', lambda: properties('Scrubbing')['Scrubbing'] == 'false'
             and abs(seconds(av_clock(player)['time']) - released) <= 3.5)
    assert av_clock(player)['speed'] == 0, 'scrub did not preserve pause'
    ui.log('release', expected=released, observed=seconds(av_clock(player)['time']))

    if kind == 'frame':
        for x, delta in ((260, -10), (1010, 10)):
            before = seconds(av_clock(player)['time'])
            ui.inject('DOUBLE', x, 310)
            wait_for(f'double tap {delta}', lambda: abs(seconds(av_clock(player)['time']) - before - delta) <= 2.5)
            ui.log('double-tap', expected=before + delta, observed=seconds(av_clock(player)['time']))
    shell('input', 'keyevent', 'KEYCODE_BACK')
    ui.expect(View='set', Locked='true', Title='Disney')
    wait_for('playback stopped', lambda: not rpc('Player.GetActivePlayers'))
