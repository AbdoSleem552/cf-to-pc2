"""Examples showing how Python instructs the Codeforces extension to make requests."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# Allow running directly via: python examples/example_requests.py
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from python_app import CodeforcesBridgeClient, CodeforcesBridgeServer


async def async_server_example() -> None:
    """Run the bridge server directly inside your async Python app."""
    async with CodeforcesBridgeServer(host="127.0.0.1", port=8765) as bridge:
        print(f"Open Chrome extension and ensure it connects to {bridge.ws_url}")
        await bridge.wait_for_extension()
        print("Extension connected!")

        # 1. Simple GET request to Codeforces API
        user_resp = await bridge.request(
            endpoint="/api/user.info",
            method="GET",
            data={"handles": "tourist"},
        )
        print("GET /api/user.info ->", user_resp.status, user_resp.json)

        # 2. Fetch current CSRF token and logged-in handle from Codeforces tab
        page_info = await bridge.get_page_info()
        print("Current CF page info ->", page_info)

        # 3. Example POST request with automatic form encoding & CSRF token injection
        # (For example: Codeforces customtest or form endpoints)
        # post_resp = await bridge.request(
        #     endpoint="/data/customtest",
        #     method="POST",
        #     data={
        #         "action": "check",
        #         "sourceCode": '#include <iostream>\nint main(){std::cout<<"hi";}',
        #         "programTypeId": "54",
        #         "input": "",
        #     },
        #     data_type="form",
        #     include_csrf=True,
        # )
        # print("POST /data/customtest ->", post_resp.status, post_resp.body[:200])


def sync_client_example() -> None:
    """Call an already-running bridge server (`python -m python_app`) synchronously."""
    client = CodeforcesBridgeClient("http://127.0.0.1:8765")
    print("Bridge status:", client.status())

    resp = client.request(
        endpoint="/api/contest.list",
        method="GET",
        data={"gym": "false"},
    )
    print("Status:", resp.status, "Executed in:", resp.executed_in)
    if resp.json:
        contests = resp.json.get("result", [])[:3]
        print("Latest 3 contests:", [c.get("name") for c in contests])


if __name__ == "__main__":
    if "--sync" in sys.argv:
        sync_client_example()
    else:
        asyncio.run(async_server_example())
