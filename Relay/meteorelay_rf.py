#!/usr/bin/env python3
"""868 MHz receiver for the MeteoStation relay.

The console shows its extra thermo-hygro sensors (CH1-CH7) but does not upload
them. This service runs rtl_433 on an RTL-SDR USB dongle and forwards each
decoded frame to the relay on the same machine (POST /sensors).

It is separate from the relay on purpose: an unplugged dongle makes this
service exit and systemd retry, while the console uploads keep being stored.

Configuration through environment variables:
    METEORELAY_PORT (8650)
    METEORELAY_RTL433 (rtl_433 -f 868.3M -s 1000k -R 172 -F json)
"""

from __future__ import annotations

import logging
import os
import shlex
import subprocess
import sys
import urllib.request

URL = f"http://127.0.0.1:{os.environ.get('METEORELAY_PORT', '8650')}/sensors"
# Protocol 172 covers the Bresser thermo-hygro sensors 7009971 / 7009999.
COMMAND = shlex.split(
    os.environ.get("METEORELAY_RTL433") or "rtl_433 -f 868.3M -s 1000k -R 172 -F json"
)

log = logging.getLogger("meteorelay-rf")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with subprocess.Popen(COMMAND, stdout=subprocess.PIPE) as process:
        assert process.stdout is not None
        for line in process.stdout:
            if not line.startswith(b"{"):
                continue
            request = urllib.request.Request(URL, data=line, method="POST")
            request.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(request, timeout=5):
                    pass
            except OSError as error:  # relay restarting: the next frame will do
                log.warning("relay unreachable: %s", error)
    log.error("rtl_433 stopped (exit code %s)", process.returncode)
    return 1


if __name__ == "__main__":
    sys.exit(main())
