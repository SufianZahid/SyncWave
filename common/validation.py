"""Checks for message fields. Anything received from the network is untrusted."""

import re

from common import errors
from common.errors import ProtocolError

NAME_RULE = re.compile(r"[a-z0-9_]{3,20}")
MAX_BODY = 2000
MAX_FILE_NAME = 150


def bad_request(reason):
    return ProtocolError(errors.MALFORMED, reason)


def get_text(message, field, max_length=128):
    value = message.get(field)
    if not isinstance(value, str) or not 0 < len(value) <= max_length:
        raise bad_request(f"{field} must be text of 1 to {max_length} characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise bad_request(f"{field} is not valid text") from None
    return value


def get_int(message, field, low, high):
    value = message.get(field)
    if type(value) is not int or not low <= value <= high:
        raise bad_request(f"{field} must be a whole number from {low} to {high}")
    return value


def get_hex(message, field, byte_count):
    value = get_text(message, field)
    if not re.fullmatch(f"[0-9a-f]{{{byte_count * 2}}}", value):
        raise bad_request(f"{field} must be {byte_count} bytes in hex")
    return value


def get_name(message, field):
    """A user name or a group name without its '#'."""
    value = get_text(message, field)
    if not NAME_RULE.fullmatch(value):
        raise bad_request(f"{field} must be 3-20 characters: a-z, 0-9 or _")
    return value


def get_target(message, field="to"):
    """A user name, or a group written as #name."""
    value = get_text(message, field)
    if not NAME_RULE.fullmatch(value.removeprefix("#")):
        raise bad_request(f"{field} must be a user name or #group")
    return value


def get_body(message):
    body = get_text(message, "body", MAX_BODY)
    if not body.strip():
        raise bad_request("message is empty")
    return body


def safe_file_name(name):
    """Drop folders and unsafe characters, so '../../x' cannot escape a folder."""
    base = re.split(r"[/\\]", name)[-1]
    base = re.sub(r'[<>:"|?*\x00-\x1f]', "_", base).strip(". ")
    if not base:
        return "file"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", base):
        return "_" + base  # reserved device names on Windows
    return base
