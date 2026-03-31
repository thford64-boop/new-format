import sys
import os
import struct
import io
import traceback
import argparse

# When built with --windowed there is no console, so never call print() or input()
# All output goes to the log file only.

LOG_PATH = os.path.join(
    os.path.dirname(sys.executable if getattr(sys, 'frozen', False) else os.path.abspath(__file__)),
    'trv_error.log'
)

def log(msg):
    try:
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(msg + '\n')
    except Exception:
        pass  # never crash inside log

def crash(msg):
    log("FATAL: " + msg)
    # Show a native Windows message box instead of input()
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, msg, "TRV Player Error", 0x10)
    except Exception:
        pass
    sys.exit(1)

log("=" * 50)
log(f"TRV Player starting  |  args: {sys.argv}")
log(f"Python: {sys.version}")
log(f"Frozen exe: {getattr(sys, 'frozen', False)}")

try:
    import pygame
    log(f"pygame OK: {pygame.version.ver}")
except Exception as e:
    crash(f"Failed to import pygame: {e}")

try:
    from PIL import Image
    log("Pillow OK")
except Exception as e:
    crash(f"Failed to import Pillow: {e}")

MAGIC       = b'TRV1'
HEADER_FMT  = '>4sBHHBBI'
HEADER_SIZE = struct.calcsize(HEADER_FMT)
FRAME_HDR   = '>I'


def encode(frames_dir, output_path, fps=30):
    pngs = sorted([f for f in os.listdir(frames_dir) if f.lower().endswith('.png')])
    if not pngs:
        crash(f"No PNG files found in: {frames_dir}")
    first = Image.open(os.path.join(frames_dir, pngs[0])).convert('RGBA')
    width, height = first.size
    log(f"Encoding {len(pngs)} frames  |  {width}x{height}  |  {fps} fps")
    with open(output_path, 'wb') as f:
        f.write(struct.pack(HEADER_FMT, MAGIC, 1, width, height, fps, 1, len(pngs)))
        for i, name in enumerate(pngs):
            img = Image.open(os.path.join(frames_dir, name)).convert('RGBA')
            buf = io.BytesIO()
            img.save(buf, format='PNG', optimize=False)
            raw = buf.getvalue()
            f.write(struct.pack(FRAME_HDR, len(raw)))
            f.write(raw)
    log(f"Saved -> {output_path}")


class TRVFile:
    def __init__(self, path):
        log(f"Opening: {path}")
        if not os.path.exists(path):
            crash(f"File not found: {path}")
        self.f = open(path, 'rb')
        self._read_header()
        self.frame_offsets = self._index_frames()
        log(f"Loaded: {self.width}x{self.height} @ {self.fps}fps  {self.frame_count} frames")

    def _read_header(self):
        raw = self.f.read(HEADER_SIZE)
        if len(raw) < HEADER_SIZE:
            crash("File too small - not a valid .trv")
        magic, version, w, h, fps, alpha, fc = struct.unpack(HEADER_FMT, raw)
        if magic != MAGIC:
            crash(f"Bad magic: {magic!r} - not a .trv file")
        self.width       = w
        self.height      = h
        self.fps         = max(1, fps)
        self.has_alpha   = bool(alpha)
        self.frame_count = fc

    def _index_frames(self):
        offsets = []
        pos = HEADER_SIZE
        self.f.seek(pos)
        for _ in range(self.frame_count):
            offsets.append(pos)
            size_raw = self.f.read(4)
            if not size_raw:
                break
            size = struct.unpack(FRAME_HDR, size_raw)[0]
            self.f.seek(size, 1)
            pos += 4 + size
        return offsets

    def get_frame(self, idx):
        idx = idx % len(self.frame_offsets)
        self.f.seek(self.frame_offsets[idx])
        size = struct.unpack(FRAME_HDR, self.f.read(4))[0]
        data = self.f.read(size)
        return Image.open(io.BytesIO(data)).convert('RGBA')

    def close(self):
        self.f.close()


def pil_to_pygame(img):
    surf = pygame.image.frombytes(img.tobytes(), img.size, 'RGBA')
    return surf.convert_alpha()


def play(trv_path):
    trv = TRVFile(trv_path)

    log("Initialising pygame...")
    pygame.init()
    pygame.display.set_caption(f"TRV - {os.path.basename(trv_path)}")

    os.environ.setdefault('SDL_VIDEO_WINDOW_POS', '100,100')
    screen = pygame.display.set_mode(
        (trv.width, trv.height),
        pygame.NOFRAME | pygame.SRCALPHA
    )
    log("Window created")

    try:
        import ctypes
        hwnd = pygame.display.get_wm_info()['window']
        style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x80000)
        ctypes.windll.user32.SetLayeredWindowAttributes(hwnd, 0x000000, 0, 1)
        log("Windows transparency applied")
    except Exception as e:
        log(f"Transparency skipped: {e}")

    clock  = pygame.time.Clock()
    idx    = 0
    paused = False
    log("Playback started")

    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    running = False
                elif event.key == pygame.K_SPACE:
                    paused = not paused
                elif event.key == pygame.K_LEFT:
                    idx = max(0, idx - 1)
                elif event.key == pygame.K_RIGHT:
                    idx = min(trv.frame_count - 1, idx + 1)

        screen.fill((0, 0, 0))

        try:
            frame_surf = pil_to_pygame(trv.get_frame(idx))
            screen.blit(frame_surf, (0, 0))
        except Exception as e:
            log(f"Frame {idx} error: {e}")

        if paused:
            font = pygame.font.SysFont('consolas', 22, bold=True)
            screen.blit(font.render("PAUSED - SPACE to resume", True, (255, 220, 80)), (10, 10))

        pygame.display.flip()

        if not paused:
            idx = (idx + 1) % trv.frame_count

        clock.tick(trv.fps)

    trv.close()
    pygame.quit()
    log("Player closed cleanly")


def main():
    try:
        # Drag & drop: single .trv argument
        if len(sys.argv) == 2 and sys.argv[1].lower().endswith('.trv'):
            play(sys.argv[1])
            return

        # No argument: show open file dialog
        if len(sys.argv) == 1:
            try:
                import tkinter as tk
                from tkinter import filedialog
                root = tk.Tk()
                root.withdraw()
                path = filedialog.askopenfilename(
                    title="Open TRV file",
                    filetypes=[("TRV files", "*.trv"), ("All files", "*.*")]
                )
                root.destroy()
                if path:
                    play(path)
            except Exception as e:
                crash(f"Could not open file dialog: {e}")
            return

        # CLI mode
        parser = argparse.ArgumentParser(description='TRV - Transparent Video Format')
        sub    = parser.add_subparsers(dest='cmd')

        p = sub.add_parser('play')
        p.add_argument('file')

        e = sub.add_parser('encode')
        e.add_argument('frames_dir')
        e.add_argument('output')
        e.add_argument('--fps', type=int, default=30)

        args = parser.parse_args()

        if args.cmd == 'play':
            play(args.file)
        elif args.cmd == 'encode':
            encode(args.frames_dir, args.output, args.fps)

    except SystemExit:
        raise
    except Exception:
        crash(f"Unexpected crash:\n{traceback.format_exc()}")


if __name__ == '__main__':
    main()