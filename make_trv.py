"""
Video to TRV Converter
======================
Converts any video (mp4, mov, avi, webm, mkv...) into a .trv file.

HOW TO BUILD INTO EXE:
  pip install pyinstaller pillow
  python -m PyInstaller --onefile --windowed --collect-all PIL make_trv.py

NEEDS: ffmpeg.exe placed next to this program (or on system PATH)
  Download from: https://ffmpeg.org/download.html
"""

import sys
import os
import struct
import io
import subprocess
import traceback
import tempfile
import shutil
import threading
import tkinter as tk
from tkinter import filedialog, ttk, messagebox

MAGIC       = b'TRV1'
HEADER_FMT  = '>4sBHHBBI'
HEADER_SIZE = struct.calcsize(HEADER_FMT)
FRAME_HDR   = '>I'

LOG_PATH = os.path.join(
    os.path.dirname(sys.executable if getattr(sys, 'frozen', False) else os.path.abspath(__file__)),
    'make_trv.log'
)

def log(msg):
    try:
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(msg + '\n')
    except Exception:
        pass

log("=" * 50)
log(f"make_trv starting  |  args: {sys.argv}")

try:
    from PIL import Image
    log("Pillow OK")
except Exception as e:
    messagebox.showerror("Missing dependency", f"Pillow not installed.\nRun: pip install pillow\n\n{e}")
    sys.exit(1)


def find_ffmpeg():
    exe_dir = os.path.dirname(sys.executable if getattr(sys, 'frozen', False) else os.path.abspath(__file__))
    local = os.path.join(exe_dir, 'ffmpeg.exe')
    if os.path.exists(local):
        return local
    found = shutil.which('ffmpeg')
    if found:
        return found
    return None


def get_video_info(ffmpeg, video_path):
    import re
    result = subprocess.run([ffmpeg, '-i', video_path], capture_output=True, text=True)
    width, height, fps = 1280, 720, 30.0
    for line in result.stderr.splitlines():
        if 'Video:' in line:
            res = re.search(r'(\d{2,5})x(\d{2,5})', line)
            if res:
                width  = int(res.group(1))
                height = int(res.group(2))
            fm = re.search(r'(\d+\.?\d*)\s+fps', line)
            if fm:
                fps = float(fm.group(1))
            break
    return width, height, fps


def encode_frames_to_trv(frames_dir, output_path, fps, width, height, progress_cb=None):
    pngs = sorted([f for f in os.listdir(frames_dir) if f.lower().endswith('.png')])
    if not pngs:
        raise RuntimeError("No frames were extracted from the video.")
    total = len(pngs)
    log(f"Encoding {total} frames -> {output_path}")
    with open(output_path, 'wb') as f:
        f.write(struct.pack(HEADER_FMT, MAGIC, 1, width, height, min(255, int(fps)), 1, total))
        for i, name in enumerate(pngs):
            img = Image.open(os.path.join(frames_dir, name)).convert('RGBA')
            buf = io.BytesIO()
            img.save(buf, format='PNG', optimize=False)
            raw = buf.getvalue()
            f.write(struct.pack(FRAME_HDR, len(raw)))
            f.write(raw)
            if progress_cb:
                progress_cb(i + 1, total)
    log(f"Saved: {output_path}")


def convert(video_path, output_path, bg_mode, color_hex, similarity, fps_override, progress_cb, status_cb):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg not found!\n\n"
            "Download ffmpeg.exe from https://ffmpeg.org/download.html\n"
            "and place it next to this program."
        )

    status_cb("Reading video info...")
    width, height, fps = get_video_info(ffmpeg, video_path)
    if fps_override:
        fps = fps_override
    log(f"Video: {width}x{height} @ {fps}fps  bg={bg_mode}")

    tmp_dir = tempfile.mkdtemp(prefix='trv_convert_')
    log(f"Temp dir: {tmp_dir}")

    try:
        status_cb(f"Extracting frames at {fps:.1f}fps...")
        frame_pattern = os.path.join(tmp_dir, 'frame_%06d.png')

        if bg_mode == 'greenscreen':
            r = int(color_hex[1:3], 16)
            g = int(color_hex[3:5], 16)
            b = int(color_hex[5:7], 16)
            color_val = f"0x{r:02x}{g:02x}{b:02x}"
            vf = f"chromakey={color_val}:{similarity:.2f}:0.0"
            cmd = [ffmpeg, '-i', video_path, '-vf', vf, '-r', str(fps), '-pix_fmt', 'rgba', frame_pattern, '-y']
        elif bg_mode == 'black':
            vf = f"colorkey=0x000000:{similarity:.2f}:0.0"
            cmd = [ffmpeg, '-i', video_path, '-vf', vf, '-r', str(fps), '-pix_fmt', 'rgba', frame_pattern, '-y']
        elif bg_mode == 'white':
            vf = f"colorkey=0xffffff:{similarity:.2f}:0.0"
            cmd = [ffmpeg, '-i', video_path, '-vf', vf, '-r', str(fps), '-pix_fmt', 'rgba', frame_pattern, '-y']
        else:
            cmd = [ffmpeg, '-i', video_path, '-r', str(fps), '-pix_fmt', 'rgba', frame_pattern, '-y']

        log("ffmpeg cmd: " + ' '.join(cmd))
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            log("ffmpeg stderr: " + result.stderr)
            raise RuntimeError(f"ffmpeg failed:\n{result.stderr[-600:]}")

        pngs = [f for f in os.listdir(tmp_dir) if f.endswith('.png')]
        if not pngs:
            raise RuntimeError("ffmpeg produced no frames. Is the video file valid?")

        log(f"Extracted {len(pngs)} frames")
        status_cb(f"Encoding {len(pngs)} frames to TRV...")
        encode_frames_to_trv(tmp_dir, output_path, fps, width, height, progress_cb)

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


class App(tk.Tk):
    def __init__(self, initial_file=None):
        super().__init__()
        self.title("Video to TRV Converter")
        self.resizable(False, False)

        BG  = '#1a1a2e'
        self.configure(bg=BG)
        self._build_ui()

        if initial_file:
            self.video_var.set(initial_file)
            self.output_var.set(os.path.splitext(initial_file)[0] + '.trv')

    def _build_ui(self):
        PAD = 12
        BG  = '#1a1a2e'
        FG  = '#e0e0e0'
        ACC = '#16213e'
        BTN = '#0f3460'
        HIL = '#e94560'

        tk.Label(self, text="Video -> TRV Converter", font=('Consolas', 16, 'bold'),
                 bg=BG, fg=HIL).grid(row=0, column=0, columnspan=3, pady=(14, 2))

        tk.Label(self, text="Convert any video to the transparent .trv format",
                 font=('Consolas', 9), bg=BG, fg='#888'
                 ).grid(row=1, column=0, columnspan=3, pady=(0, 10))

        # input
        tk.Label(self, text="Input video:", bg=BG, fg=FG, font=('Consolas', 10)
                 ).grid(row=2, column=0, sticky='e', padx=PAD, pady=4)
        self.video_var = tk.StringVar()
        tk.Entry(self, textvariable=self.video_var, width=36, bg=ACC, fg=FG,
                 insertbackground=FG, relief='flat', font=('Consolas', 9)
                 ).grid(row=2, column=1, padx=4)
        tk.Button(self, text="Browse", command=self._browse_input,
                  bg=BTN, fg=FG, relief='flat', font=('Consolas', 9), cursor='hand2'
                  ).grid(row=2, column=2, padx=(0, PAD))

        # output
        tk.Label(self, text="Output .trv:", bg=BG, fg=FG, font=('Consolas', 10)
                 ).grid(row=3, column=0, sticky='e', padx=PAD, pady=4)
        self.output_var = tk.StringVar()
        tk.Entry(self, textvariable=self.output_var, width=36, bg=ACC, fg=FG,
                 insertbackground=FG, relief='flat', font=('Consolas', 9)
                 ).grid(row=3, column=1, padx=4)
        tk.Button(self, text="Browse", command=self._browse_output,
                  bg=BTN, fg=FG, relief='flat', font=('Consolas', 9), cursor='hand2'
                  ).grid(row=3, column=2, padx=(0, PAD))

        # background mode
        tk.Label(self, text="Background:", bg=BG, fg=FG, font=('Consolas', 10)
                 ).grid(row=4, column=0, sticky='ne', padx=PAD, pady=6)
        self.bg_var = tk.StringVar(value='none')
        bf = tk.Frame(self, bg=BG)
        bf.grid(row=4, column=1, columnspan=2, sticky='w', pady=4)
        for val, txt in [
            ('none',        'None (video already has transparency)'),
            ('greenscreen', 'Remove green screen'),
            ('black',       'Remove black background'),
            ('white',       'Remove white background'),
        ]:
            tk.Radiobutton(bf, text=txt, variable=self.bg_var, value=val,
                           bg=BG, fg=FG, selectcolor=ACC, activebackground=BG,
                           font=('Consolas', 9), command=self._on_bg_change
                           ).pack(anchor='w')

        # chroma color (hidden unless greenscreen)
        self.color_frame = tk.Frame(self, bg=BG)
        self.color_frame.grid(row=5, column=0, columnspan=3, pady=2)
        tk.Label(self.color_frame, text="Key color:", bg=BG, fg=FG,
                 font=('Consolas', 10)).pack(side='left', padx=PAD)
        self.color_var = tk.StringVar(value='#00ff00')
        tk.Entry(self.color_frame, textvariable=self.color_var, width=9,
                 bg=ACC, fg=FG, insertbackground=FG, relief='flat',
                 font=('Consolas', 10)).pack(side='left', padx=4)
        tk.Label(self.color_frame, text="  Similarity:", bg=BG, fg=FG,
                 font=('Consolas', 10)).pack(side='left')
        self.sim_var = tk.DoubleVar(value=0.15)
        tk.Spinbox(self.color_frame, from_=0.01, to=0.5, increment=0.01,
                   textvariable=self.sim_var, width=6, bg=ACC, fg=FG,
                   relief='flat', font=('Consolas', 10), format='%.2f'
                   ).pack(side='left', padx=4)
        self.color_frame.grid_remove()

        # fps
        fps_f = tk.Frame(self, bg=BG)
        fps_f.grid(row=6, column=0, columnspan=3, pady=6)
        tk.Label(fps_f, text="FPS (0 = auto from video):", bg=BG, fg=FG,
                 font=('Consolas', 10)).pack(side='left', padx=PAD)
        self.fps_var = tk.IntVar(value=0)
        tk.Spinbox(fps_f, from_=0, to=120, textvariable=self.fps_var,
                   width=5, bg=ACC, fg=FG, relief='flat',
                   font=('Consolas', 10)).pack(side='left', padx=4)

        # status + progress
        self.status_var = tk.StringVar(value="Ready. Select a video to begin.")
        tk.Label(self, textvariable=self.status_var, bg=BG, fg='#aaa',
                 font=('Consolas', 9)).grid(row=7, column=0, columnspan=3, pady=(8, 2))
        self.progress = ttk.Progressbar(self, length=420, mode='determinate')
        self.progress.grid(row=8, column=0, columnspan=3, padx=PAD, pady=(0, 8))

        # convert button
        self.btn = tk.Button(self, text="CONVERT  ->  .TRV",
                             command=self._start_convert,
                             bg=HIL, fg='white', relief='flat',
                             font=('Consolas', 12, 'bold'), cursor='hand2',
                             padx=20, pady=8)
        self.btn.grid(row=9, column=0, columnspan=3, pady=(2, 14))

        # ffmpeg warning
        if not find_ffmpeg():
            tk.Label(self,
                     text="  WARNING: ffmpeg.exe not found! Place it next to this program.  ",
                     bg='#4a0000', fg='#ffaaaa', font=('Consolas', 9)
                     ).grid(row=10, column=0, columnspan=3, pady=(0, 8))

    def _on_bg_change(self):
        if self.bg_var.get() == 'greenscreen':
            self.color_frame.grid()
        else:
            self.color_frame.grid_remove()

    def _browse_input(self):
        path = filedialog.askopenfilename(
            title="Select video",
            filetypes=[
                ("Video files", "*.mp4 *.mov *.avi *.webm *.mkv *.flv *.wmv *.m4v"),
                ("All files", "*.*")
            ]
        )
        if path:
            self.video_var.set(path)
            if not self.output_var.get():
                self.output_var.set(os.path.splitext(path)[0] + '.trv')

    def _browse_output(self):
        path = filedialog.asksaveasfilename(
            title="Save TRV as",
            defaultextension=".trv",
            filetypes=[("TRV files", "*.trv")]
        )
        if path:
            self.output_var.set(path)

    def _start_convert(self):
        video  = self.video_var.get().strip()
        output = self.output_var.get().strip()
        if not video:
            messagebox.showerror("Error", "Please select an input video.")
            return
        if not os.path.exists(video):
            messagebox.showerror("Error", f"File not found:\n{video}")
            return
        if not output:
            messagebox.showerror("Error", "Please set an output path.")
            return

        self.btn.config(state='disabled', text="Converting...")
        self.progress['value'] = 0

        bg_mode    = self.bg_var.get()
        color_hex  = self.color_var.get()
        similarity = self.sim_var.get()
        fps_ov     = self.fps_var.get() or None

        def progress_cb(done, total):
            self.progress['value'] = done / total * 100
            self.status_var.set(f"Encoding frame {done}/{total}...")
            self.update_idletasks()

        def status_cb(msg):
            self.status_var.set(msg)
            self.update_idletasks()

        def run():
            try:
                convert(video, output, bg_mode, color_hex, similarity, fps_ov, progress_cb, status_cb)
                self.after(0, self._done, output)
            except Exception as e:
                log(traceback.format_exc())
                self.after(0, self._error, str(e))

        threading.Thread(target=run, daemon=True).start()

    def _done(self, output_path):
        self.progress['value'] = 100
        self.status_var.set("Done!")
        self.btn.config(state='normal', text="CONVERT  ->  .TRV")
        size_mb = os.path.getsize(output_path) / 1024 / 1024
        messagebox.showinfo("Done!", f"Saved!\n\n{output_path}\n\nSize: {size_mb:.1f} MB")

    def _error(self, msg):
        self.status_var.set("Error - see make_trv.log")
        self.btn.config(state='normal', text="CONVERT  ->  .TRV")
        messagebox.showerror("Conversion failed", msg)


def main():
    try:
        initial = None
        if len(sys.argv) == 2 and os.path.isfile(sys.argv[1]):
            initial = sys.argv[1]
        app = App(initial_file=initial)
        app.mainloop()
    except Exception:
        log(traceback.format_exc())
        try:
            messagebox.showerror("Crash", traceback.format_exc())
        except Exception:
            pass


if __name__ == '__main__':
    main()