"""runvideo.py — la vidéo d'un speedrun : un gpu-screen-recorder dédié, du départ à quelques secondes
après l'arrivée.

Distinct du tampon de replay du Rewind, que l'overlay relance parfois (son du jeu qui apparaît,
fenêtre redimensionnée) : une vidéo de run ne doit pas être coupée. La vidéo s'écrit dans un dossier
temporaire ; elle n'est gardée, et rangée avec les autres captures du jeu, que si le réglage le veut."""
import os, pathlib, shutil, signal, subprocess, tempfile, time

from core import speedrun

from . import rewind

TAIL_SEC = 5        # après l'arrivée : l'écran de fin reste dans la vidéo (et l'arrivée peut être annulée)


def keep(mode, finished, pb):
    """Faut-il garder la vidéo d'un run ? `mode` : off | pb | finished | all."""
    return mode == "all" or (finished and (mode == "finished" or (mode == "pb" and pb)))


def video_file(base, game, category, when, total_ms=0):
    """<base>/Ludodex/<jeu>/<jeu> AAAA-MM-JJ HH-MM-SS run - <catégorie> <temps>.mp4"""
    result = speedrun.format_time(total_ms).replace(":", "'") if total_ms else "abandoned"
    return rewind.capture_file(base, game, "run", when, "mp4", f"{category} {result}")


def record_argv(target, fps, audio, bitrate, dest, portal_restore=True):
    argv = [rewind.GSR, "-w", target or "screen", "-c", "mp4", "-f", str(int(fps)), "-bm", "cbr",
            "-q", str(int(bitrate)), "-o", str(dest), "-v", "no"]
    if target == "portal":
        argv += ["-restore-portal-session", "yes" if portal_restore else "no"]
    if audio:
        argv += ["-a", audio]
    return argv


class RunRecording:
    """Un enregistrement. `result` (rempli par l'appelant) : ce qu'on sait du run à l'arrêt."""

    def __init__(self, tmpdir, argv_for):
        """`argv_for(fichier)` : la ligne de commande. Lève OSError si l'enregistreur ne démarre pas."""
        tmpdir = pathlib.Path(tmpdir)
        tmpdir.mkdir(parents=True, exist_ok=True)
        self.started = time.time()
        self.tmp = tmpdir / f"run-{os.getpid()}-{time.monotonic_ns()}.mp4"
        self.result = {"run_id": None, "total": 0, "pb": False}
        self._log = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(rewind._host(argv_for(self.tmp)), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=self._log, start_new_session=True)

    def failed(self):
        """Dernière ligne d'erreur si l'enregistreur s'est arrêté tout seul, sinon None."""
        code = self.proc.poll()
        if code is None:
            return None
        self._log.seek(0)
        lines = [l for l in self._log.read().decode(errors="replace").splitlines() if l.strip()]
        return lines[-1][:200] if lines else f"exit {code}"

    def stop(self, dest=None):
        """Arrête (bloquant : le fichier se finalise). `dest` : où garder la vidéo ; None la jette.
        Renvoie le chemin gardé, ou None."""
        if self.proc.poll() is None:
            try:
                self.proc.send_signal(signal.SIGINT)
                self.proc.wait(timeout=20)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait()
        self._log.close()
        try:
            if dest is not None and self.tmp.is_file() and self.tmp.stat().st_size > 0:
                out = rewind.unique(dest)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(self.tmp, out)
                return out
            self.tmp.unlink(missing_ok=True)
        except OSError as e:
            print("overlay: run video:", e)
        return None
