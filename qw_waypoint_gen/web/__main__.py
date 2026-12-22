"""Run the waypoint web service."""

from __future__ import annotations

import os
import logging
from pathlib import Path

from qw_waypoint_gen.web.server import create_server


def main() -> None:
    """Serve the web editor and waypoint API."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host = os.environ.get("WAYPOINT_WEB_HOST", "0.0.0.0")
    port = int(os.environ.get("WAYPOINT_WEB_PORT", "8080"))
    maps_dir = Path(os.environ.get("WAYPOINT_MAPS_DIR", "/maps"))
    if not maps_dir.is_dir():
        raise SystemExit(f"Map directory does not exist: {maps_dir}")
    server = create_server(maps_dir, host, port)
    print(f"Waypoint editor listening on http://{host}:{server.server_port} (maps: {maps_dir})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
