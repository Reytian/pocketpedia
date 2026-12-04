# Keyboard test for PocketPedia. It feeds raw TCA8418 key events to the firmware's own keyboard reader
# (serial "kbd ev"), which takes them exactly like events read from the chip, and checks the key list, the
# library's typed-text state and what the home screen makes of them. It cannot press real keys: for that,
# type on the device and read the events back with "kbd log" (wr.py PORT 3 "kbd log").
#
#   uv run --no-project --with pyserial python device/kbdtest.py PORT [test ...]
#
# Tests: typing shift mods fn hold holdmod burst rollover modrollover overflow del enter (default: all).
# Needs the database on the card (searches run). Ends on the home screen with an empty search box.
import re
import sys
import time

import serial

ROWS = [  # M5Cardputer's 4 x 14 key map, by the names printed on the keys
    ['`', '1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '-', '=', 'del'],
    ['tab', 'q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p', '[', ']', '\\'],
    ['fn', 'shift', 'a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', ';', "'", 'enter'],
    ['ctrl', 'opt', 'alt', 'z', 'x', 'c', 'v', 'b', 'n', 'm', ',', '.', '/', 'space'],
]


def code(name):
    """The chip's key number for a key: row * 10 + column + 1, where x = row * 2 + (column > 3), y = column % 4."""
    for y, row in enumerate(ROWS):
        if name in row:
            x = row.index(name)
            return (x // 2) * 10 + y + (x % 2) * 4 + 1
    raise KeyError(name)


def dn(k):
    return 0x80 | code(k)  # bit 7 set: pressed


def up(k):
    return code(k)


def taps(*keys):
    return [e for k in keys for e in (dn(k), up(k))]


s = serial.Serial()
s.port = sys.argv[1]
s.baudrate = 115200
s.timeout = 0.05
s.open()
time.sleep(0.2)
s.reset_input_buffer()


def cmd(c, timeout=5.0):
    s.write((c + '\n').encode())
    s.flush()
    buf, end = b'', time.time() + timeout
    while time.time() < end:
        buf += s.read(4096)
        if buf.endswith(b'\n'):
            lines = buf.decode('utf-8', 'replace').splitlines()
            if lines and lines[-1].startswith(('OK', 'ERR', 'END')):
                return lines
    raise RuntimeError(f'no reply to {c!r}: {buf!r}')


def fields(text):
    return dict(re.findall(r'(\w+)=(.*?)(?= \w+=|$)', text))


def kbd():
    st = {}
    for line in cmd('kbd'):
        if line.startswith('kbd '):
            st.update(fields(line[4:]))
        elif line.startswith('held:'):
            st['held'] = [] if line[5:].strip() == 'none' else line[5:].split()
        elif line.startswith('state: '):
            st['state'] = fields(line[7:])
        elif line.startswith('OK '):
            st.update(fields(line[3:]))
    return st


def settle(extra=0.4):
    """Wait until the firmware has taken every queued event, then for the search to run."""
    end = time.time() + 10
    while kbd()['queued'] != '0':
        if time.time() > end:
            raise RuntimeError('events stay queued')
        time.sleep(0.05)
    time.sleep(extra)
    return kbd()


def send(events, extra=0.4):
    for i in range(0, len(events), 24):  # the firmware queues 32 bytes
        reply = cmd('kbd ev ' + ' '.join(f'{e:02x}' for e in events[i:i + 24]))
        if not reply[-1].startswith('OK'):
            raise RuntimeError(reply)
        if i + 24 < len(events):
            settle(0)
    return settle(extra)


def home():
    cmd('k {esc}{esc}{esc}')  # reader -> home, date or Wi-Fi screen -> home; on home Esc clears the search
    return settle(0.3)


results = []


def check(name, ok, detail):
    results.append(ok)
    print(f'{"PASS" if ok else "FAIL"} {name}: {detail}')


def t_typing():
    home()
    st = send(taps('h', 'e', 'l', 'l', 'o'))
    check('typing', st['query'] == 'hello' and st['held'] == [], f"query {st['query']!r}, held {st['held']}")


def t_shift():
    home()
    st = send([dn('shift'), dn('a')])
    held, word, shift = st['held'], st['state']['word'], st['state']['shift']
    st2 = send([up('a'), up('shift')])
    check('shift', held == ['shift', 'a'] and word == '"A"' and shift == '1' and st2['held'] == [] and
          st2['query'] == 'a', f"held {held} word {word} shift={shift}, then held {st2['held']} query {st2['query']!r}")


def t_mods():
    home()
    st = send([dn('ctrl'), dn('opt'), dn('alt')])
    flags = {k: st['state'][k] for k in ('ctrl', 'opt', 'alt', 'fn', 'shift')}
    st2 = send([up('alt'), up('opt'), up('ctrl')])
    check('mods', flags == {'ctrl': '1', 'opt': '1', 'alt': '1', 'fn': '0', 'shift': '0'} and st2['held'] == [] and
          st2['query'] == '', f"{flags}, then held {st2['held']} query {st2['query']!r}")


def t_fn():
    home()
    st = send([dn('fn'), dn('.')])
    down_flag, menu1 = st['state']['down'], st['menu']
    send([up('.')])
    st = send([dn(';')])
    up_flag, menu0 = st['state']['up'], st['menu']
    send([up(';'), up('fn')])
    st = send(taps('s', 't') + [dn('fn'), dn('.'), up('.'), up('fn')])
    check('fn', down_flag == '1' and menu1 == '1' and up_flag == '1' and menu0 == '0' and st['query'] == 'st.' and
          st['held'] == [], f"fn+. down={down_flag} menu {menu1}, fn+; up={up_flag} menu {menu0}, "
                            f"'st' fn+. -> {st['query']!r}")


def t_hold():
    home()
    st0 = send(taps('a'), 0.8)
    send([dn('.')], 0)
    time.sleep(1.2)
    st1 = send([up('.')], 0.2)
    time.sleep(0.6)
    st2 = kbd()
    pos0, pos1, pos2 = [int(x['list']) + int(x['sel']) for x in (st0, st1, st2)]
    check('hold', pos1 - pos0 >= 5 and pos2 == pos1 and st2['held'] == [],
          f"held . for 1.2 s: moved {pos1 - pos0} rows, {pos2 - pos1} after letting go, held {st2['held']}")


def t_holdmod():
    home()
    send(taps('a'), 0.8)
    send([dn('.')], 0.6)
    send([dn('alt'), up('alt')], 0)  # another key pressed and let go while . stays down
    st1 = kbd()
    time.sleep(1.0)
    st2 = send([up('.')], 0.2)
    time.sleep(0.6)
    st3 = kbd()
    pos1, pos2, pos3 = [int(x['list']) + int(x['sel']) for x in (st1, st2, st3)]
    check('holdmod', pos2 - pos1 >= 4 and pos3 == pos2 and st3['held'] == [],
          f"alt pressed and let go while . held: {pos2 - pos1} rows in the next second, "
          f"{pos3 - pos2} after letting go of ., held {st3['held']}")


def t_burst():
    home()
    st = send(taps('w', 'o', 'r', 'l', 'd'))  # 10 events in one go, as fast typing leaves them in the chip
    check('burst', st['query'] == 'world' and st['held'] == [], f"query {st['query']!r}, held {st['held']}")


def t_rollover():
    home()
    st = send([dn('h'), dn('e'), up('h'), up('e'), dn('l'), dn('p'), up('p'), up('l')])
    check('rollover', st['query'] == 'help' and st['held'] == [],
          f"h e pressed before h let go, then p before l: query {st['query']!r} (want 'help')")


def t_modrollover():
    home()
    st = send([dn('shift'), dn('a'), up('shift'), up('a')])
    check('modrollover', st['query'] == 'a' and st['held'] == [],
          f"shift let go before a: query {st['query']!r} (want 'a')")


def t_overflow():
    home()
    send(taps('b'), 0.8)
    send([dn('.')], 0.6)  # held: the list scrolls
    before = int(kbd()['overflows'])
    cmd('kbd ovf')
    st1 = settle(0.2)
    time.sleep(0.6)
    st2 = kbd()
    pos1, pos2 = [int(x['list']) + int(x['sel']) for x in (st1, st2)]
    check('overflow', int(st1['overflows']) == before + 1 and st1['held'] == [] and pos2 == pos1,
          f"held . then an overflow: held {st1['held']}, moved {pos2 - pos1} rows after it")
    send([up('.')], 0.1)  # the real key coming up later is ignored


def t_del():
    home()
    st1 = send(taps('a', 'b', 'c', 'del'))
    st2 = send([dn('fn')] + taps('del') + [up('fn')])
    st3 = send(taps('x') + [dn('fn')] + taps('`') + [up('fn')])
    check('del', st1['query'] == 'ab' and st2['query'] == 'a' and st3['query'] == '',
          f"abc del -> {st1['query']!r}, fn+del -> {st2['query']!r}, x fn+` -> {st3['query']!r}")


def t_enter():
    home()
    send(taps('c', 'a', 't'), 0.8)
    st1 = send(taps('enter'), 1.0)
    st2 = send(taps('del'), 0.3)
    check('enter', st1['screen'] == '1' and st2['screen'] == '0',
          f"enter -> screen {st1['screen']}, del -> screen {st2['screen']}")


TESTS = {'typing': t_typing, 'shift': t_shift, 'mods': t_mods, 'fn': t_fn, 'hold': t_hold, 'holdmod': t_holdmod,
         'burst': t_burst,
         'rollover': t_rollover, 'modrollover': t_modrollover, 'overflow': t_overflow, 'del': t_del,
         'enter': t_enter}
for name in sys.argv[2:] or TESTS:
    TESTS[name]()
st = home()
print(f"after: events={st['events']} test={st['test']} overflows={st['overflows']} backstops={st['backstops']} "
      f"line={st['line']} fifo={st['fifo']} edge_irq={st['edge_irq']} held={st['held']} screen={st['screen']}")
print(f'{sum(results)}/{len(results)} passed')
s.rts = False  # closing with RTS high resets the chip
time.sleep(0.05)
s.close()
sys.exit(0 if all(results) else 1)
