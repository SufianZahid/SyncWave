"""Server side of the TCP file channel: one upload or download per connection."""

import logging
import os

from common import errors
from common.crypto import random_hex, same_secret
from common.errors import ProtocolError
from common.filedata import receive_file_bytes, remove_file, send_file_bytes
from common.framing import recv_msg, send_msg
from common.validation import get_hex

log = logging.getLogger("syncwave.files")


def file_notice(file, token):
    """Tell a recipient that a file is ready for download."""
    return {
        "type": "FILE_NOTICE", "xfer_id": file["xfer_id"], "from": file["sender"],
        "to": file["target"], "name": file["name"], "size": file["size"],
        "sha256": file["sha256"], "token": token,
    }


class FileChannel:
    def __init__(self, server):
        self._server = server
        self._db = server.db
        self._folder = server.config.storage_dir
        os.makedirs(self._folder, exist_ok=True)

    def handle(self, sock):
        request = recv_msg(sock)
        xfer_id = get_hex(request, "xfer_id", 16)
        token = get_hex(request, "token", 16)
        if request["type"] == "FILE_PUT":
            self._receive_upload(sock, xfer_id, token)
        elif request["type"] == "FILE_GET":
            self._send_download(sock, xfer_id, token)
        else:
            raise ProtocolError(errors.MALFORMED, "expected FILE_PUT or FILE_GET")

    def _stored_path(self, xfer_id):
        return os.path.join(self._folder, xfer_id)

    def _receive_upload(self, sock, xfer_id, token):
        file = self._db.get_file(xfer_id)
        if file is None or not same_secret(file["upload_token"], token):
            raise ProtocolError(errors.FORBIDDEN, "unknown transfer or wrong token")
        if file["uploaded"]:
            raise ProtocolError(errors.CONFLICT, "file was already uploaded")

        # A name of its own per connection, so two uploads cannot mix.
        partial = f"{self._stored_path(xfer_id)}.{random_hex(4)}.part"
        digest = receive_file_bytes(sock, partial, file["size"])
        if digest != file["sha256"]:
            remove_file(partial)
            log.warning("upload %s: hash mismatch", xfer_id)
            send_msg(sock, {"type": "FILE_DONE", "xfer_id": xfer_id,
                            "status": errors.HASH_MISMATCH})
            return
        os.replace(partial, self._stored_path(xfer_id))
        self._publish(file)
        send_msg(sock, {"type": "FILE_DONE", "xfer_id": xfer_id, "status": "OK"})
        log.info("upload %s: %d bytes, hash OK", xfer_id, file["size"])

    def _publish(self, file):
        recipients = self._server.recipients_of(file["target"], file["sender"])
        tokens = {user: random_hex() for user in recipients}
        self._db.mark_uploaded(file["xfer_id"], tokens)
        for user, token in tokens.items():
            self._server.deliver(user, file_notice(file, token))

    def _send_download(self, sock, xfer_id, token):
        file = self._db.find_download(xfer_id, token)
        if file is None:
            raise ProtocolError(errors.FORBIDDEN, "unknown transfer or wrong token")
        path = self._stored_path(xfer_id)
        send_msg(sock, {"type": "FILE_DATA", "xfer_id": xfer_id, "size": file["size"]})
        send_file_bytes(sock, path, file["size"])

        result = recv_msg(sock)
        if result["type"] == "FILE_DONE" and result.get("status") == "OK":
            log.info("download %s by %s: OK", xfer_id, file["recipient"])
            if self._db.mark_downloaded(xfer_id, file["recipient"]) == 0:
                remove_file(path)
