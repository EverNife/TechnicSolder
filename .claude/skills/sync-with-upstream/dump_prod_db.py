"""Read-only copy of the production Solder database: pg_dump inside the managed Postgres container,
through the terminal websocket of the Dokploy panel (API key, no SSH, no published port).
Usage: python dump_prod_db.py <path to the Dokploy hub's .mcp.json> <output .sql.gz>"""
import base64
import hashlib
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.parse
import urllib.request

APP_NAME = "solder-db-e3yvlx"
REMOTE = "/tmp/solder-copy.sql.gz"
# The API answers 403 to the default urllib User-Agent, which reads like a bad key and is not.
USER_AGENT = "curl/8.5 solder-db-copy"


def config(path):
    with open(path, encoding="utf-8") as f:
        env = json.load(f)["mcpServers"]["dokploy"]["env"]
    return urllib.parse.urlparse(env["DOKPLOY_URL"]).hostname, env["DOKPLOY_API_KEY"]


def running_container(host, key):
    url = f"https://{host}/api/docker.getContainersByAppNameMatch?" + urllib.parse.urlencode({"appName": APP_NAME})
    req = urllib.request.Request(url, headers={"x-api-key": key, "User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        containers = json.load(r) or []
    running = [c["name"] for c in containers if c.get("state") == "running"]
    if not running:
        sys.exit(f"no running container for {APP_NAME}: {[(c.get('name'), c.get('state')) for c in containers]}")
    return running[0]


class Shell:
    def __init__(self, host, key, container):
        query = urllib.parse.urlencode({"containerId": container, "activeWay": "sh"})
        self.sock = ssl.create_default_context().wrap_socket(socket.create_connection((host, 443), timeout=30),
                                                             server_hostname=host)
        self.sock.sendall((f"GET /docker-container-terminal?{query} HTTP/1.1\r\nHost: {host}\r\n"
                           f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\n"
                           f"Sec-WebSocket-Version: 13\r\nx-api-key: {key}\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.sock.recv(4096)
        status, self.buffer = head.split(b"\r\n\r\n", 1)
        if b" 101 " not in status.split(b"\r\n")[0]:
            sys.exit(f"the terminal of {container} refused the connection: {status.split(b'\r\n')[0].decode()}")
        self.count = 0
        time.sleep(3)  # the panel attaches the exec after the 101; a line typed before that is lost
        self.run("stty -echo")

    def _send(self, text):
        data, mask = text.encode(), os.urandom(4)
        size = len(data)
        head = bytes([0x81]) + (bytes([0x80 | size]) if size < 126 else bytes([0x80 | 126]) + size.to_bytes(2, "big"))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _frame(self, deadline):
        def need(n):
            while len(self.buffer) < n:
                if time.time() > deadline:
                    sys.exit("the container terminal stopped answering")
                self.sock.settimeout(max(1.0, deadline - time.time()))
                chunk = self.sock.recv(65536)
                if not chunk:
                    sys.exit("the container terminal closed the connection")
                self.buffer += chunk
        need(2)
        opcode, size, offset = self.buffer[0] & 0x0F, self.buffer[1] & 0x7F, 2
        if size == 126:
            need(4)
            size, offset = int.from_bytes(self.buffer[2:4], "big"), 4
        elif size == 127:
            need(10)
            size, offset = int.from_bytes(self.buffer[2:10], "big"), 10
        need(offset + size)
        payload = self.buffer[offset:offset + size]
        self.buffer = self.buffer[offset + size:]
        return payload.decode("utf-8", "replace") if opcode in (0, 1, 2) else ""

    def run(self, command, timeout=120):
        self.count += 1
        begin, mark = f"__COPY_BEGIN_{self.count}__", f"__COPY_END_{self.count}__"
        # The marks are split by quotes in what is sent, so an echoed line cannot end the read early.
        self._send(f"echo {begin[:5]}\"\"{begin[5:]}; {command}; echo {mark[:5]}\"\"{mark[5:]} $?\n")
        output, deadline = "", time.time() + timeout
        while True:
            output += self._frame(deadline)
            found = re.search(re.escape(mark) + r" (\d+)", output)
            if found:
                body = output[:found.start()]
                start = body.find(begin)
                return int(found.group(1)), body[start + len(begin):] if start >= 0 else body

    def close(self):
        try:
            self._send("exit\n")
        finally:
            self.sock.close()


def must(shell, command, timeout=120):
    code, out = shell.run(command, timeout)
    if code != 0:
        sys.exit(f"FAILED ({code}): {command}\n{out[-2000:]}")
    return out.strip()


def main():
    host, key = config(sys.argv[1])
    target = sys.argv[2]
    container = running_container(host, key)
    print("container:", container)
    shell = Shell(host, key, container)
    try:
        print("server:", must(shell, "psql -U solder -d solder -Atc 'select version()'")[:60])
        print("database bytes:", must(shell, "psql -U solder -d solder -Atc \"select pg_database_size('solder')\""))
        # sh has no pipefail: pg_dump's own exit code is kept in a file beside the dump.
        must(shell, f"(pg_dump -U solder -d solder --no-owner --no-privileges; echo $? > {REMOTE}.rc) | gzip -n > {REMOTE}", 600)
        rc = must(shell, f"cat {REMOTE}.rc")
        if rc != "0":
            sys.exit(f"pg_dump exited {rc}")
        remote_md5 = must(shell, f"md5sum {REMOTE}").split()[0]
        size = must(shell, f"wc -c < {REMOTE}")
        print("dump gz bytes:", size, "md5:", remote_md5)
        encoded = must(shell, f"base64 {REMOTE}", 1800)
        data = base64.b64decode(re.sub(r"\s+", "", encoded))
        if hashlib.md5(data).hexdigest() != remote_md5:
            sys.exit(f"the copy differs from the dump in the container: got {len(data)} bytes, md5 {hashlib.md5(data).hexdigest()}")
        with open(target, "wb") as f:
            f.write(data)
        print("saved:", target, len(data), "bytes, md5 verified")
    finally:
        try:
            shell.run(f"rm -f {REMOTE} {REMOTE}.rc")
        finally:
            shell.close()


main()
