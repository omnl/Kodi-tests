"""Send a manual test request to Kodi from inside the demo container."""
import argparse
import base64
import json
from pathlib import Path
import sys
import urllib.error
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("method", help="z. B. VideoLibrary.GetMovies oder Player.Open")
    parser.add_argument("params", nargs="?", default="{}", help="Parameter als JSON-Objekt")
    args = parser.parse_args()
    try:
        params = json.loads(args.params)
    except ValueError as error:
        parser.error(f"Ungültiges JSON: {error}")
    if not isinstance(params, dict):
        parser.error("Die Parameter müssen ein JSON-Objekt sein.")

    try:
        password = Path("/home/runner/.tacto-rpc-password").read_text().strip()
        auth = base64.b64encode(f"tacto-qa:{password}".encode()).decode("ascii")
        body = {"jsonrpc": "2.0", "id": 1, "method": args.method, "params": params}
        request = urllib.request.Request(
            "http://127.0.0.1:8080/jsonrpc",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"},
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            reply = json.load(response)
    except (OSError, ValueError, urllib.error.URLError) as error:
        print(f"Kodi-Anfrage fehlgeschlagen: {error}", file=sys.stderr)
        return 1
    print(json.dumps(reply, ensure_ascii=False, indent=2))
    return int("error" in reply)


if __name__ == "__main__":
    raise SystemExit(main())
