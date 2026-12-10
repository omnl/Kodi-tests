"""Observe Android touch scrubbing through the actual player, pixels and Kodi's clock."""
import os
import re
import socket
from contextlib import contextmanager
import subprocess

from PIL import Image, ImageStat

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


def preview_state():
    return properties('View', 'Scrubbing', 'PreviewImage', 'PreviewTime', 'PreviewPercent', 'PreviewKind')


def at_held_target(state, kind, target):
    if state['View'] != 'player' or state['Scrubbing'] != 'true' or state['PreviewKind'] != kind:
        return False
    if not state['PreviewTime'] or not state['PreviewPercent'] or not state['PreviewImage']:
        return False
    # Input injection can be acknowledged before Kodi consumes the held samples.
    return abs(float(state['PreviewPercent']) - target) <= 0.25


def capture_held_preview(ui, adb, kind, target, duration):
    stem = f'player-{kind}-held-{target}'
    path = ui.output / f'{stem}.png'
    text_path = ui.output / f'{stem}-time.png'
    last = {}

    def settled_capture():
        state = preview_state()
        last['before'] = state
        if not at_held_target(state, kind, target):
            return None
        with path.open('wb') as screenshot:
            adb('exec-out', 'screencap', '-p', stdout=screenshot)
        # Pair a single frame with the same final position on both sides of capture.
        # The decoder and Android compositor can still lag behind the Kodi properties.
        last['after'] = preview_state()
        if last['after'] != state:
            return None
        left = min(962, max(42, round(52 + 1176 * float(state['PreviewPercent']) / 100 - 138)))
        with Image.open(path) as image:
            assert image.size == (1280, 720), image.size
            rgb = image.convert('RGB')
            # A fullscreen decoded frame can contain the same colour as the
            # thumbnail. Check both sides of its caption card are visible too.
            card = [rgb.getpixel((left + offset, y)) for offset, y in ((5, 450), (25, 550), (240, 550))]
            last['preview_card'] = card
            if any(max(abs(value - expected) for value, expected in zip(pixel, (27, 39, 51))) > 12
                   for pixel in card):
                return None
            patch = rgb.crop((left + 45, 408, left + 57, 420))
            red, green, blue = ImageStat.Stat(patch).mean
            last.update(state=state, marker=(red, green, blue))
            if target < 50 and red <= max(green, blue) + 65:
                return None
            if target >= 50 and blue <= max(green, red) + 65:
                return None
            box = image.convert('L').crop((left + 70, 529, left + 206, 567)).resize((408, 114))
            box.point(lambda value: 0 if value > 165 else 255).save(text_path)
        detected = subprocess.check_output(['tesseract', str(text_path), 'stdout', '--psm', '7',
                                            '-c', 'tessedit_char_whitelist=0123456789:'], text=True).strip()
        (ui.output / f'{stem}.txt').write_text(detected)
        last['ocr'] = detected
        if detected.replace(' ', '') != state['PreviewTime']:
            return None
        assert re.fullmatch(r'\d+:[0-5]\d(?::[0-5]\d)?', state['PreviewTime']), state
        shown = sum(int(part) * 60**n for n, part in enumerate(reversed(state['PreviewTime'].split(':'))))
        assert abs(shown - duration * target / 100) <= 1.5, (state, target, duration)
        return state

    try:
        state = wait_for(f'{kind} final held preview pixels at {target}%', settled_capture, 15)
    except AssertionError as error:
        raise AssertionError(f'{error}; last captured observation {last}') from error
    ui.log('decoded-preview', kind=kind, requested=target, **state)
    return state


def exercise_player(ui, adb, title, kind):
    player = wait_for(f'Android plays {title}', lambda: active_video(title), 30)
    wait_for('fullscreen touch transport', lambda: properties('View')['View'] == 'player', 25)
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
            state = capture_held_preview(ui, adb, kind, percent, duration)
            if kind == 'frame':
                assert state['PreviewImage'], state
                # With indexed images, no decoder seek happens until the finger lifts.
                assert abs(seconds(av_clock(player)['time']) - initial_clock) < 2
            else:
                wait_for('held decoder reaches target', lambda: abs(
                    seconds(av_clock(player)['time']) - duration * percent / 100) <= 3.5)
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
    rpc('Player.Stop', playerid=player)
    wait_for('playback and touch overlay closed', lambda: not rpc('Player.GetActivePlayers')
             and properties('View')['View'] != 'player')
