"""Command-line interface of the client."""

import getpass
import threading
import time

from client.core import ChatClient
from common import errors
from common.errors import ProtocolError
from common.validation import get_body, get_name, get_target

PROMPT = "> "
MIN_PASSWORD = 6
HELP = """Commands
  /register <user>              create an account
  /login <user>                 log in
  /msg <user> <text>            send a private message
  /group create|join|leave <g>  manage a group
  /group send <g> <text>        send a message to a group
  /history <user|#group> [n]    show the last n messages (1-50)
  /online                       show who is online
  /send <user|#group> <file>    send a file through the server
  /p2p <user> <file>            send a file directly over TCP   (extension E1)
  /udp <user> <file>            send a file directly over UDP   (extension E2)
  /help, /quit"""

ERROR_TEXT = {
    errors.MALFORMED: "The server did not accept this request",
    errors.LOGIN_FAILED: "Login failed",
    errors.FORBIDDEN: "Not allowed",
    errors.NOT_FOUND: "Not found",
    errors.CONFLICT: "Already exists",
    errors.TOO_LARGE: "Too large",
    errors.HASH_MISMATCH: "The file was damaged during transfer (SHA-256 differs)",
    errors.RATE_LIMITED: "Slow down",
    errors.INTERNAL: "The server had an internal error",
    errors.SERVER_FULL: "The server is full",
}


class UsageError(Exception):
    """The command was typed incorrectly."""


def describe_error(error):
    text = ERROR_TEXT.get(error.code, "Error")
    return f"[{error.code}] {text}: {error.reason}"


def clock(ts):
    return time.strftime("%d %b %H:%M", time.localtime(ts))


class CommandLine:
    def __init__(self, config):
        self.client = ChatClient(config, self.on_event)
        self._print_lock = threading.Lock()
        self._last_percent = None
        self._commands = {
            "/register": self.register,
            "/login": self.login,
            "/msg": self.msg,
            "/group": self.group,
            "/history": self.history,
            "/online": self.online,
            "/send": lambda text: self.send_file(text, "relay"),
            "/p2p": lambda text: self.send_file(text, "tcp"),
            "/udp": lambda text: self.send_file(text, "udp"),
            "/help": lambda text: self.show(HELP),
        }

    def run(self):
        self.show(HELP)
        while True:
            try:
                line = input(PROMPT).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if line == "/quit":
                break
            if line:
                self.execute(line)
        self.client.close()

    def execute(self, line):
        command, _, text = line.partition(" ")
        try:
            action = self._commands.get(command)
            if action is None:
                raise UsageError("unknown command, type /help")
            action(text.strip())
        except UsageError as error:
            self.show(f"Usage: {error}")
        except ProtocolError as error:
            self.show(describe_error(error))
        except OSError as error:
            self.show(f"Network or file problem: {error}")

    def show(self, text):
        """Print above the prompt; several threads call this."""
        with self._print_lock:
            print(f"\r{text}\n{PROMPT}", end="", flush=True)

    # Commands

    def _split(self, text, count, usage):
        parts = text.split(maxsplit=count - 1)
        if len(parts) < count:
            raise UsageError(usage)
        return parts

    def _connect(self):
        if not self.client.connected:
            self.show(f"Connected to {self.client.connect()}")

    def register(self, text):
        user = get_name({"user": text.lower()}, "user")
        password = getpass.getpass("New password: ")
        if len(password) < MIN_PASSWORD:
            raise UsageError(f"the password needs at least {MIN_PASSWORD} characters")
        if password != getpass.getpass("Repeat password: "):
            raise UsageError("the passwords are different")
        self._connect()
        self.client.register(user, password)
        self.show(f"Account {user} created. Now use /login {user}")

    def login(self, text):
        if self.client.user:
            raise UsageError("you are already logged in, use /quit first")
        user = get_name({"user": text.lower()}, "user")
        password = getpass.getpass("Password: ")
        self._connect()
        self.client.login(user, password)
        self.show(f"Logged in as {user}")

    def msg(self, text):
        user, body = self._split(text, 2, "/msg <user> <text>")
        self._send_chat(get_name({"user": user.lower()}, "user"), body)

    def _send_chat(self, target, body):
        self.client.send_message(target, get_body({"body": body}))
        self.show(f"{clock(time.time())} me -> {target}: {body}")

    def group(self, text):
        usage = "/group create|join|leave <group>  or  /group send <group> <text>"
        action, rest = self._split(text, 2, usage)
        name, _, body = rest.partition(" ")
        name = get_name({"group": name.lower().removeprefix("#")}, "group")
        if action == "send":
            self._send_chat("#" + name, body)
        elif action in ("create", "join", "leave"):
            members = self.client.group(action, name)
            self.show(f"#{name} members: {', '.join(members) or 'nobody'}")
        else:
            raise UsageError(usage)

    def history(self, text):
        usage = "/history <user|#group> [1-50]"
        peer, _, count = text.partition(" ")
        if not peer or (count and not count.strip().isdigit()):
            raise UsageError(usage)
        messages = self.client.history(get_target({"to": peer.lower()}), int(count or 20))
        lines = [f"{clock(m['ts'])} {m['from']}: {m['body']}" for m in messages]
        self.show("\n".join(lines) or "No messages yet")

    def online(self, text):
        self.show("Online: " + (", ".join(self.client.online_users()) or "nobody"))

    def send_file(self, text, mode):
        target, path = self._split(text, 2, "/send|/p2p|/udp <user> <file>")
        target = get_target({"to": target.lower()})
        if mode != "relay" and target.startswith("#"):
            raise UsageError("direct transfer works with one user, use /send for groups")
        path = path.strip('"')
        with open(path, "rb"):
            pass  # report a wrong path now, not later from the worker
        self.client.transfers.queue_send(target, path, mode)

    # Events from the client's background threads

    def on_event(self, kind, data):
        handler = getattr(self, f"_on_{kind}", None)
        if handler:
            handler(data)

    def _on_message(self, data):
        place = f" [{data['to']}]" if data["to"].startswith("#") else ""
        self.show(f"{clock(data['ts'])}{place} {data['from']}: {data['body']}")

    def _on_delivered(self, data):
        self.show(f"  delivered to {data['user']}")

    def _on_presence(self, data):
        self.show("Online: " + ", ".join(data["users"]))

    def _on_sync(self, data):
        if data["messages"] or data["files"]:
            self.show(f"While you were away: {data['messages']} messages, {data['files']} files")

    def _on_file_notice(self, data):
        self.show(f"{data['from']} sent {data['name']} ({data['size']} bytes), downloading")

    def _on_progress(self, data):
        percent = 100 * data["done"] // max(data["size"], 1)
        if (data["name"], percent) == self._last_percent:
            return
        self._last_percent = (data["name"], percent)
        bar = "#" * (percent // 5)
        with self._print_lock:
            end = "\n" + PROMPT if percent == 100 else ""
            print(f"\r{data['name']} [{bar:<20}] {percent:3d}%", end=end, flush=True)

    def _on_file_sent(self, data):
        note = ""
        if data["stats"]:
            note = f", {data['stats'].retransmissions} packets resent"
        self.show(f"{data['name']} sent to {data['to']} by {data['mode']}, SHA-256 OK{note}")

    def _on_file_received(self, data):
        self.show(f"{data['name']} from {data['from']} saved as {data['path']}, SHA-256 OK")

    def _on_file_failed(self, data):
        self.show(f"File transfer failed: {data['reason']}")

    def _on_p2p_fallback(self, data):
        self.show(f"Direct transfer not possible ({data['reason']}), using the server")

    def _on_error(self, data):
        self.show(describe_error(ProtocolError(data["code"], data["reason"])))

    def _on_disconnected(self, data):
        self.show(f"Disconnected from the server: {data['reason']}. Use /login again")
