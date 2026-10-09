"""Read-only capability probe plus an invalid request rejected before persistence."""
import json
import os
import urllib.request

url = "http://127.0.0.1:18110/mcp"
headers = {"Authorization": "Bearer " + os.environ["DYNAMIC_MIND_TOKEN"],
           "Content-Type": "application/json"}


def call(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=20) as response:
        return json.load(response)


tools = call("tools/list", {})["result"]["tools"]
diary = next(tool for tool in tools if tool["name"] == "diary_write")
assert set(diary["inputSchema"]["required"]) == {"source_content", "scope", "policy_version", "items"}
reply = call("tools/call", {"name": "diary_write", "arguments": {
    "source_content": "synthetic-invalid-probe", "scope": "verification",
    "policy_version": "verification", "items": [],
}})
assert reply.get("error") or reply.get("result", {}).get("isError"), "invalid diary must fail closed"
print("gateway diary_write schema verified; invalid empty batch rejected")
