import json
import time

import requests
import urllib3

urllib3.disable_warnings()


def main() -> None:
    codes = {}
    started = time.time()
    while time.time() - started < 75:
        try:
            response = requests.get("https://127.0.0.1/health", verify=False, timeout=3)
            key = str(response.status_code)
        except Exception as exc:  # noqa: BLE001
            key = type(exc).__name__
        codes[key] = codes.get(key, 0) + 1
        time.sleep(0.25)
    print("PROBE", json.dumps(codes, ensure_ascii=False))


if __name__ == "__main__":
    main()
