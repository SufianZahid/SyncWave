"""Password key derivation, login proof and file hashing."""

import hashlib
import hmac
import secrets

PBKDF2_ROUNDS = 200_000
FILE_CHUNK = 64 * 1024


def random_hex(byte_count=16):
    return secrets.token_hex(byte_count)


def derive_key(password, salt_hex):
    """Turn a password into a key slowly, so stolen keys are hard to crack."""
    key = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), PBKDF2_ROUNDS
    )
    return key.hex()


def login_proof(key_hex, nonce_hex):
    """HMAC of the server's nonce: proves the key is known without sending it."""
    return hmac.new(
        bytes.fromhex(key_hex), bytes.fromhex(nonce_hex), hashlib.sha256
    ).hexdigest()


def same_secret(first, second):
    """Compare in constant time, so timing does not reveal the secret."""
    return hmac.compare_digest(first.encode(), second.encode())


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while chunk := file.read(FILE_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
