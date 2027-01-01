import queue
import subprocess
import threading

MAX_TEXT = 200      # characters; the page can send any text
MAX_QUEUE = 5       # waiting announcements; more are dropped, not read out an hour later


class TTS:
    def __init__(self, cfg):
        self._engine = cfg.get('engine', 'espeak')
        self._voice = cfg.get('espeak_voice', 'cs')
        self._rate = cfg.get('rate', 140)
        self._piper_model = cfg.get('piper_model', '')
        self._q: queue.Queue = queue.Queue(maxsize=MAX_QUEUE)
        threading.Thread(target=self._worker, daemon=True).start()

    def speak(self, text: str):
        """Queue text for playback. Non-blocking."""
        try:
            self._q.put_nowait(str(text)[:MAX_TEXT])
        except queue.Full:
            pass

    def _worker(self):
        while True:
            text = self._q.get()
            try:
                if self._engine == 'piper':
                    self._piper(text)
                else:
                    self._espeak(text)
            except Exception:
                pass

    def _espeak(self, text):
        subprocess.run(
            ['espeak-ng', '-v', self._voice, '-s', str(self._rate), '--', text],   # a text is never an option
            timeout=20,
        )

    def _piper(self, text):
        p1 = subprocess.Popen(
            ['piper', '--model', self._piper_model, '--output-raw'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        p2 = None
        try:
            p2 = subprocess.Popen(
                ['aplay', '-r', '22050', '-f', 'S16_LE', '-t', 'raw', '-'],
                stdin=p1.stdout,
            )
            p1.stdout.close()           # the sound is read by aplay alone
            p1.stdin.write(text.encode())
            p1.stdin.close()
            p2.wait(timeout=30)
            p1.wait(timeout=5)
        finally:
            for p in (p1, p2):
                if p and p.poll() is None:
                    p.kill()
                    p.wait()
