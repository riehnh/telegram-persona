"""Create a password-hash file for the optional web panel login."""

import argparse
import getpass
import hashlib
import json
import os
import secrets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username")
    parser.add_argument("path")
    args = parser.parse_args()
    if not args.username or ":" in args.username:
        parser.error("Use a non-empty username without a colon.")
    password = getpass.getpass("Panel password: ")
    if not password or password != getpass.getpass("Confirm password: "):
        parser.error("Passwords must match and cannot be empty.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    descriptor = os.open(args.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump({"username": args.username, "salt": salt.hex(), "password_hash": digest.hex()}, file)


if __name__ == "__main__":
    main()
