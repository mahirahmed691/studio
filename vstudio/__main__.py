import os
import sys

from .cli import main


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
