"""Copy an assembled database folder to the SD card through a card reader, checking every block.

Usage: copy_to_sd.py SRC_DIR DEST_DIR
Example: copy_to_sd.py final/wiki /Volumes/CARDPUTER/wiki

Writes into DEST_DIR.new, then reads every 8 MiB block back past the Mac's file cache (F_NOCACHE) and
compares it with the original. The USB card reader used here sometimes returns wrong data on a read
while the card holds the right bytes, so a block that does not match is read again (up to 3 times)
before it is written again. Only when every file checks out are the folders swapped: DEST_DIR (the
previous database, if any) becomes DEST_DIR.old and DEST_DIR.new becomes DEST_DIR. Nothing is
deleted: remove DEST_DIR.old yourself once the reader works with the new data.
Can be run again after an interruption: files already in DEST_DIR.new with the right size are only
checked (and repaired), not written again.
"""
import fcntl
import os
import shutil
import sys
import time

F_NOCACHE, F_FULLFSYNC = 48, 51
BLOCK = 8 << 20


def open_nocache(path, flags):
    fd = os.open(path, flags, 0o644)
    fcntl.fcntl(fd, F_NOCACHE, 1)
    return fd


def pread_full(fd, n, off):
    out = bytearray()
    while len(out) < n:
        c = os.pread(fd, n - len(out), off + len(out))
        if not c:
            break
        out += c
    return bytes(out)


def pwrite_full(fd, data, off):
    mv = memoryview(data)
    while mv:
        k = os.pwrite(fd, mv, off)
        mv = mv[k:]
        off += k


def flush(fd):
    os.fsync(fd)
    try:
        fcntl.fcntl(fd, F_FULLFSYNC)
    except OSError:
        pass


def write_file(src, dst):
    fd = open_nocache(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
    off = 0
    with open(src, 'rb') as f:
        for buf in iter(lambda: f.read(BLOCK), b''):
            pwrite_full(fd, buf, off)
            off += len(buf)
    flush(fd)
    os.close(fd)


def check_file(src, dst, stats):
    """Compare dst with src block by block; re-read, then rewrite, blocks that differ. True if all match."""
    good = True
    fd = open_nocache(dst, os.O_RDWR)
    off = 0
    with open(src, 'rb') as f:
        for want in iter(lambda: f.read(BLOCK), b''):
            ok = False
            for attempt in range(3):
                if pread_full(fd, len(want), off) == want:
                    ok = True
                    if attempt:
                        stats['re-read fixed'] += 1
                    break
            if not ok:
                for _ in range(3):
                    pwrite_full(fd, want, off)
                    flush(fd)
                    if any(pread_full(fd, len(want), off) == want for _ in range(3)):
                        ok = True
                        stats['rewritten'] += 1
                        break
            if not ok:
                stats['bad'] += 1
                good = False
            off += len(want)
    os.close(fd)
    return good


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    src_dir, dest = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2].rstrip('/'))
    new, old = dest + '.new', dest + '.old'
    names = sorted(n for n in os.listdir(src_dir)
                   if not n.startswith('.') and os.path.isfile(os.path.join(src_dir, n)))
    total = sum(os.path.getsize(os.path.join(src_dir, n)) for n in names)
    parent = os.path.dirname(dest)
    if not os.path.isdir(parent):
        sys.exit('%s is not there: is the card mounted?' % parent)
    if os.path.exists(old):
        sys.exit('%s exists from an earlier copy; remove it first.' % old)
    os.makedirs(new, exist_ok=True)
    have = sum(os.path.getsize(os.path.join(new, n)) for n in names if os.path.exists(os.path.join(new, n)))
    free = shutil.disk_usage(parent).free
    if free < total - have + (64 << 20):
        sys.exit('not enough space on the card: need %.1f GB, %.1f GB free' % ((total - have) / 1e9, free / 1e9))
    print('%d files, %.2f GB, into %s' % (len(names), total / 1e9, new), flush=True)
    stats = {'re-read fixed': 0, 'rewritten': 0, 'bad': 0}
    all_good = True
    for n in names:
        src, dst = os.path.join(src_dir, n), os.path.join(new, n)
        size = os.path.getsize(src)
        t0 = time.time()
        wrote = not (os.path.exists(dst) and os.path.getsize(dst) == size)
        if wrote:
            write_file(src, dst)
        t1 = time.time()
        ok = check_file(src, dst, stats)
        t2 = time.time()
        all_good &= ok
        mb = size / 1e6
        print('%-10s %9.1f MB  %s  checked %.1f MB/s  %s' % (
            n, mb, ('written %.1f MB/s' % (mb / max(t1 - t0, 1e-6))) if wrote else 'already there',
            mb / max(t2 - t1, 1e-6), 'OK' if ok else 'BAD'), flush=True)
    # macOS may leave AppleDouble "._" files next to what we wrote; remove only those
    for side in [os.path.join(new, '._' + n) for n in names] + [os.path.join(parent, '._' + os.path.basename(new))]:
        if os.path.exists(side):
            os.remove(side)
    print('blocks: %s' % stats, flush=True)
    if not all_good:
        sys.exit('NOT VERIFIED: some blocks never matched; %s left as it was, new files in %s' % (dest, new))
    if os.path.exists(dest):
        os.rename(dest, old)
    os.rename(new, dest)
    os.sync()
    print('VERIFIED. New database in %s%s. Eject the card before removing it.' % (
        dest, (' (previous one moved to %s)' % old) if os.path.exists(old) else ''), flush=True)


if __name__ == '__main__':
    main()
