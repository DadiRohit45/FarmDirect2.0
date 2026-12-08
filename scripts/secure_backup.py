#!/usr/bin/env python3
"""
FarmDirect 2.0 — Cryptographically Authenticated Backup & Restoration Utility
Protocol: Authenticated Encryption with Associated Data (AEAD) via AES-256-GCM
Zero-Plaintext-Disk Invariant: Plaintext database dumps NEVER touch persistent storage.

Usage:
  1. Generate Key (Store in isolated key vault):
     python scripts/secure_backup.py generate-key --out /secure/path/backup.key

  2. Create Authenticated In-Flight Backup (Zero disk plaintext):
     pg_dump "<DB_URL>" --format=custom --no-owner --no-privileges | \\
       python scripts/secure_backup.py encrypt-pipe --key /secure/path/backup.key --out backup_$(date +%Y%m%d).dump.enc

  3. Verify Archive Integrity (Checks GCM authentication tag without writing plaintext):
     python scripts/secure_backup.py verify --key /secure/path/backup.key --in backup_20261114.dump.enc

  4. Staging Restoration (Decrypted stream piped directly to pg_restore):
     python scripts/secure_backup.py decrypt-pipe --key /secure/path/backup.key --in backup_20261114.dump.enc | \\
       pg_restore --clean --if-exists --no-owner --no-privileges --dbname="<STAGING_DB_URL>"
"""

import os
import sys
import argparse
import secrets
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag

MAGIC_HEADER = b"FD20_AEAD_GCM\x01"  # 14 bytes header
NONCE_LENGTH = 12                     # 96 bits standard GCM nonce
TAG_LENGTH = 16                       # 128 bits GCM auth tag


def generate_key(key_path: str):
    """Generates a cryptographically random 256-bit key."""
    key = secrets.token_bytes(32)
    with open(key_path, "wb") as f:
        f.write(key)
    print(f"Generated 256-bit AES-GCM master key at: {key_path}")


def load_key(key_path_or_env: str) -> bytes:
    """Loads a 256-bit key from file or environment variable."""
    if os.path.exists(key_path_or_env):
        with open(key_path_or_env, "rb") as f:
            key = f.read().strip()
            # If hex encoded, decode
            if len(key) == 64:
                return bytes.fromhex(key.decode("ascii"))
            return key
    env_val = os.getenv(key_path_or_env) or os.getenv("FARMDIRECT_BACKUP_KEY")
    if env_val:
        return bytes.fromhex(env_val.strip()) if len(env_val.strip()) == 64 else env_val.encode()
    raise ValueError(f"Could not load key from file or env '{key_path_or_env}'.")


def encrypt_stream(key: bytes, input_stream, output_file_path: str, context: bytes = b"FarmDirect_2.0_Postgres_Dump"):
    """
    Encrypts input stream using AES-256-GCM.
    Writes strictly ciphertext to output file.
    """
    if len(key) != 32:
        raise ValueError(f"Key must be exactly 32 bytes (256 bits), got {len(key)} bytes.")

    nonce = secrets.token_bytes(NONCE_LENGTH)
    aesgcm = AESGCM(key)

    plaintext_data = input_stream.read()
    if not plaintext_data:
        raise ValueError("Input stream is empty. No data received from pg_dump.")

    # Encrypt with authenticated associated data (context)
    ciphertext_with_tag = aesgcm.encrypt(nonce, plaintext_data, context)

    with open(output_file_path, "wb") as out_f:
        out_f.write(MAGIC_HEADER)
        out_f.write(nonce)
        out_f.write(ciphertext_with_tag)

    print(f"Successfully created authenticated encrypted backup: {output_file_path}", file=sys.stderr)
    print(f"  Plaintext payload size: {len(plaintext_data):,} bytes", file=sys.stderr)
    print(f"  Encrypted output size:  {len(MAGIC_HEADER) + len(nonce) + len(ciphertext_with_tag):,} bytes", file=sys.stderr)


def decrypt_stream(key: bytes, input_file_path: str, output_stream, context: bytes = b"FarmDirect_2.0_Postgres_Dump"):
    """
    Decrypts AES-256-GCM file and streams verified plaintext directly to output_stream.
    Fails immediately if authentication tag does not match (tampering / corruption).
    """
    if len(key) != 32:
        raise ValueError(f"Key must be exactly 32 bytes (256 bits), got {len(key)} bytes.")

    with open(input_file_path, "rb") as in_f:
        header = in_f.read(len(MAGIC_HEADER))
        if header != MAGIC_HEADER:
            raise ValueError(f"Invalid file format: Magic header mismatch ({header!r}).")

        nonce = in_f.read(NONCE_LENGTH)
        if len(nonce) != NONCE_LENGTH:
            raise ValueError("Corrupt file: Could not read 96-bit nonce.")

        ciphertext_with_tag = in_f.read()

    aesgcm = AESGCM(key)
    try:
        plaintext = aesgcm.decrypt(nonce, ciphertext_with_tag, context)
        output_stream.write(plaintext)
        output_stream.flush()
    except InvalidTag:
        raise SecurityError("AUTHENTICATION TAG VERIFICATION FAILED! The backup file has been tampered with or corrupted.")


def verify_archive(key: bytes, input_file_path: str, context: bytes = b"FarmDirect_2.0_Postgres_Dump") -> bool:
    """Verifies archive GCM authentication tag without writing output."""
    if len(key) != 32:
        raise ValueError(f"Key must be exactly 32 bytes, got {len(key)}.")

    with open(input_file_path, "rb") as in_f:
        header = in_f.read(len(MAGIC_HEADER))
        if header != MAGIC_HEADER:
            print("FAILED: Magic header mismatch.", file=sys.stderr)
            return False
        nonce = in_f.read(NONCE_LENGTH)
        ciphertext_with_tag = in_f.read()

    aesgcm = AESGCM(key)
    try:
        aesgcm.decrypt(nonce, ciphertext_with_tag, context)
        print("VERIFIED: AES-256-GCM authentication tag is valid. Ciphertext is authentic and intact.", file=sys.stderr)
        return True
    except InvalidTag:
        print("FAILED: Invalid GCM tag. Ciphertext was altered, corrupted, or key is incorrect.", file=sys.stderr)
        return False


def run_self_tests() -> bool:
    """
    Automated AEAD security verification suite:
    - Test 1: Happy-path encrypt/decrypt roundtrip
    - Test 2: Bit-flip tampering / corruption detection
    - Test 3: Truncation detection
    - Test 4: Wrong master key rejection
    """
    print("=" * 60)
    print("FarmDirect 2.0 AES-256-GCM AEAD Security Test Suite")
    print("=" * 60)

    test_key = secrets.token_bytes(32)
    wrong_key = secrets.token_bytes(32)
    sample_payload = b"POSTGRES_DUMP_SIMULATION_FARMDIRECT_TABLES_PROFILES_ORDERS_PRODUCTS_2026"
    context = b"FarmDirect_2.0_Postgres_Dump"

    # Encrypt
    nonce = secrets.token_bytes(NONCE_LENGTH)
    aesgcm = AESGCM(test_key)
    ciphertext_with_tag = aesgcm.encrypt(nonce, sample_payload, context)
    full_archive = MAGIC_HEADER + nonce + ciphertext_with_tag

    # Test 1: Happy Path
    decrypted = aesgcm.decrypt(nonce, ciphertext_with_tag, context)
    assert decrypted == sample_payload, "Happy path decryption failed!"
    print("PASS 1/4: Authenticated encryption/decryption roundtrip verified.")

    # Test 2: Bit-flip Corruption / Tamper Test
    tampered_archive = bytearray(full_archive)
    tampered_archive[-5] ^= 0xFF  # Flip bits in ciphertext / GCM tag
    tampered_ciphertext = bytes(tampered_archive[len(MAGIC_HEADER) + NONCE_LENGTH:])
    tampered_nonce = bytes(tampered_archive[len(MAGIC_HEADER):len(MAGIC_HEADER) + NONCE_LENGTH])
    try:
        aesgcm.decrypt(tampered_nonce, tampered_ciphertext, context)
        raise AssertionError("SECURITY FAILURE: Tampered ciphertext was accepted!")
    except InvalidTag:
        print("PASS 2/4: Bit-flip tampering rejected immediately (InvalidTag).")

    # Test 3: Truncation Test
    truncated_ciphertext = ciphertext_with_tag[:-8]  # Truncate 8 bytes
    try:
        aesgcm.decrypt(nonce, truncated_ciphertext, context)
        raise AssertionError("SECURITY FAILURE: Truncated archive was accepted!")
    except InvalidTag:
        print("PASS 3/4: Truncated archive rejected immediately (InvalidTag).")

    # Test 4: Wrong Key Test
    aesgcm_wrong = AESGCM(wrong_key)
    try:
        aesgcm_wrong.decrypt(nonce, ciphertext_with_tag, context)
        raise AssertionError("SECURITY FAILURE: Decryption succeeded with wrong key!")
    except InvalidTag:
        print("PASS 4/4: Wrong 256-bit key rejected immediately (InvalidTag).")

    print("=" * 60)
    print("ALL 4 AEAD INTEGRITY AND SECURITY TESTS PASSED CLEANLY.")
    print("=" * 60)
    return True


def main():
    parser = argparse.ArgumentParser(description="FarmDirect 2.0 Authenticated Backup Utility")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # test
    subparsers.add_parser("test", help="Execute corruption, truncation, and wrong-key security tests")

    # generate-key
    gen_parser = subparsers.add_parser("generate-key")
    gen_parser.add_argument("--out", required=True, help="Path to write master key")

    # encrypt-pipe
    enc_parser = subparsers.add_parser("encrypt-pipe")
    enc_parser.add_argument("--key", required=True, help="Path to key file or env var name")
    enc_parser.add_argument("--out", required=True, help="Destination .dump.enc file")

    # decrypt-pipe
    dec_parser = subparsers.add_parser("decrypt-pipe")
    dec_parser.add_argument("--key", required=True, help="Path to key file or env var name")
    dec_parser.add_argument("--in", dest="input_file", required=True, help="Input .dump.enc file")

    # verify
    ver_parser = subparsers.add_parser("verify")
    ver_parser.add_argument("--key", required=True, help="Path to key file or env var name")
    ver_parser.add_argument("--in", dest="input_file", required=True, help="Input .dump.enc file")

    args = parser.parse_args()

    if args.command == "test":
        ok = run_self_tests()
        sys.exit(0 if ok else 1)
    elif args.command == "generate-key":
        generate_key(args.out)
    elif args.command == "encrypt-pipe":
        k = load_key(args.key)
        # Read from binary stdin
        encrypt_stream(k, sys.stdin.buffer, args.out)
    elif args.command == "decrypt-pipe":
        k = load_key(args.key)
        decrypt_stream(k, args.input_file, sys.stdout.buffer)
    elif args.command == "verify":
        k = load_key(args.key)
        ok = verify_archive(k, args.input_file)
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

