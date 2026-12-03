import queue
import subprocess
import threading


class TTS:
    def __init__(self, cfg):
        self._engine = cfg.get('engine', 'espeak')
        self._voice = cfg.get('espeak_voice', 'cs')
        self._rate = cfg.get('rate', 140)
        self._piper_model = cfg.get('piper_model', '')
        self._q: queue.Queue = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def speak(self, text: str):
        """Zařaď text do fronty pro přehrání. Neblokuje."""
        self._q.put(text)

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
            ['espeak-ng', '-v', self._voice, '-s', str(self._rate), text],
            timeout=20,
        )

    def _piper(self, text):
        p1 = subprocess.Popen(
            ['piper', '--model', self._piper_model, '--output-raw'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        p2 = subprocess.Popen(
            ['aplay', '-r', '22050', '-f', 'S16_LE', '-t', 'raw', '-'],
            stdin=p1.stdout,
        )
        p1.communicate(input=text.encode(), timeout=20)
        p2.wait(timeout=20)
