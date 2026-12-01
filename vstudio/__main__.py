import os
import sys

# macOS: a stray MallocStackLogging setting (from Xcode, some terminals or launchd) makes every child process
# (ffmpeg, renders, cloudflared) print "can't turn off malloc stack logging…". Harmless; don't pass it on.
for _k in [k for k in os.environ if k.startswith(("MallocStackLogging", "MallocNanoZone"))]:
    del os.environ[_k]

from .cli import main   # noqa: E402


def run():
    """`./studio … | head` closing the pipe early ends quietly. (Not via SIGPIPE=SIG_DFL: that would also kill
    the dashboard whenever a browser stops a video download mid-stream.)"""
    try:
        return main()
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        return 0


sys.exit(run())
