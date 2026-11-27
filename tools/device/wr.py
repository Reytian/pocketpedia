# Talk to the PocketPedia serial interface: send each command with '\n', print replies until END/OK/ERR.
import sys, time, serial
s = serial.Serial(); s.port = sys.argv[1]; s.baudrate = 115200; s.timeout = 0.2
s.open(); time.sleep(0.2); s.reset_input_buffer()
timeout = float(sys.argv[2])
for cmd in sys.argv[3:]:
    s.write((cmd + '\n').encode()); s.flush()
    end = time.time() + timeout; buf = b''
    while time.time() < end:
        d = s.read(65536)
        if d:
            buf += d
            tail = buf.rstrip().split(b'\n')[-1] if buf.strip() else b''
            if tail.startswith(b'END') or tail.startswith(b'OK') or tail.startswith(b'ERR') or tail.startswith(b'heap') or tail.startswith(b'cmds'):
                break
    sys.stdout.write('>>> ' + cmd + '\n' + buf.decode('utf-8', 'replace')); sys.stdout.flush()
s.rts = False; time.sleep(0.05); s.close()
