#!/usr/bin/env python3
"""
Independent verifier for the APK Signature Scheme v2 signature.

Deliberately a *separate* implementation from sign_apk.py: it re-parses the
finished APK from bytes, recomputes the three section digests, and checks the
RSA signature over the signed-data blob with the embedded certificate. If this
passes, the signature is structurally what Android's PackageParser expects
(the only thing it cannot prove from here is what a real device accepts).

Usage:  python3 verify_apk.py build/netmirror-noads.apk
"""

import hashlib
import struct
import sys
import zipfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.serialization import load_der_public_key

MAGIC = b"APK Sig Block 42"
V2 = 0x7109871A
CHUNK = 1 << 20


def chunked_digest(region: bytes) -> bytes:
    """SHA-256 over 1 MiB chunks, framed as [0x5a][count][digests...]."""
    chunks = [region[i:i + CHUNK] for i in range(0, len(region), CHUNK)]
    framed = b"\x5a" + struct.pack("<I", len(chunks)) + b"".join(
        hashlib.sha256(c).digest() for c in chunks
    )
    return hashlib.sha256(framed).digest()


def read_lp(buf, off):
    (n,) = struct.unpack_from("<I", buf, off)
    return buf[off + 4:off + 4 + n], off + 4 + n


def read_seq(buf, off):
    (count,) = struct.unpack_from("<I", buf, off)
    off += 4
    items = []
    for _ in range(count):
        item, off = read_lp(buf, off)
        items.append(item)
    return items, off


def main(path):
    data = open(path, "rb").read()
    fail = []

    def check(cond, msg):
        print(("  ok   " if cond else "  FAIL ") + msg)
        if not cond:
            fail.append(msg)

    # ---------------------------------------------------------------- zip / v2
    eocd_off = data.rfind(b"PK\x05\x06")
    check(eocd_off > 0, "EOCD record found")
    cd_size, cd_off = struct.unpack_from("<II", data, eocd_off + 12)
    check(cd_off + cd_size == eocd_off, "central directory is contiguous with EOCD")

    magic_off = cd_off - 16
    check(data[magic_off:cd_off] == MAGIC, "APK Sig Block 42 magic present")
    (size_tail,) = struct.unpack_from("<Q", data, magic_off - 8)
    block_start = cd_off - (size_tail + 8)
    check(block_start > 0, "signing block lies after the zip entries")
    (size_head,) = struct.unpack_from("<Q", data, block_start)
    check(size_head == size_tail, f"block size fields agree ({size_head})")

    body = data[block_start + 8:magic_off - 8]
    (pair_len,) = struct.unpack_from("<Q", body, 0)
    (pair_id,) = struct.unpack_from("<I", body, 8)
    check(pair_id == V2, f"pair 0x{pair_id:08x} is the v2 signature scheme")
    # pair length counts the 4-byte id plus the value
    check(pair_len == len(body) - 8, "pair length field matches body")

    value = body[12:8 + pair_len]
    signers, off = read_seq(value, 0)
    check(len(signers) == 1, "exactly one signer")

    signer = signers[0]
    signed_data, p = read_lp(signer, 0)
    sigs, p = read_seq(signer, p)
    pubkey_der, p = read_lp(signer, p)
    check(p == len(signer), "signer block fully consumed")

    # ------------------------------------------------------------ signature
    (sig_alg,) = struct.unpack_from("<I", sigs[0], 0)
    signature, _ = read_lp(sigs[0], 4)
    check(sig_alg == 0x0103, f"signature algorithm 0x{sig_alg:04x} = RSASSA-PKCS1-SHA256")

    pub = load_der_public_key(pubkey_der)
    try:
        pub.verify(signature, signed_data, padding.PKCS1v15(), hashes.SHA256())
        check(True, "RSA signature over signed-data verifies")
    except Exception as exc:                                # noqa: BLE001
        check(False, f"RSA signature invalid: {exc}")

    # ------------------------------------------------- signed data contents
    algos, o = read_seq(signed_data, 0)
    certs, o = read_seq(signed_data, o)
    digests, o = read_seq(signed_data, o)
    check(o == len(signed_data), "signed-data fully consumed")
    # each element inside those sequences is itself length-prefixed
    algo_ids = [struct.unpack_from("<I", a, 4)[0] for a in algos]
    check(algo_ids == [1], "digest algorithm SHA-256 (chunked)")
    check(len(certs) == 1, "one certificate")
    check(len(digests) == 3, "three section digests (contents, cdir, eocd)")

    cert = x509.load_der_x509_certificate(certs[0][4:])
    check(pub.public_numbers() == cert.public_key().public_numbers(),
          "signing key matches the embedded certificate")

    entries_end = block_start
    expected = [
        chunked_digest(data[:entries_end]),
        chunked_digest(data[cd_off:cd_off + cd_size]),
        chunked_digest(data[eocd_off:]),
    ]
    digests = [d[4:] for d in digests]          # strip the inner length prefix
    for name, want, got in zip(("entries", "central directory", "EOCD"),
                               expected, digests):
        check(want == got, f"{name} digest matches the file")

    # ------------------------------------------------------------------ zip
    zf = zipfile.ZipFile(path)
    check(zf.testzip() is None, "zip integrity (all entries decompress)")
    names = zf.namelist()
    for must in ("AndroidManifest.xml", "classes.dex",
                 "assets/index.android.bundle", "lib/arm64-v8a/libhermes.so"):
        check(must in names, f"present: {must}")

    misaligned = []
    for info in zf.infolist():
        if info.filename.endswith(".so"):
            off = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
            if off % 16384:
                misaligned.append((info.filename, off % 16384))
    check(not misaligned, f"all {len([n for n in names if n.endswith('.so')])} .so "
                          "entries 16 KiB aligned (extractNativeLibs=false)")

    # ---------------------------------------------------- patched manifest
    man = zf.read("AndroidManifest.xml")
    pool_off = 8
    pool_type, pool_hdr = struct.unpack_from("<HH", man, pool_off)
    str_count, _st, flags, strings_start, _ss = struct.unpack_from("<IIIII", man, 16)
    utf8 = bool(flags & 0x100)
    offsets = struct.unpack_from(f"<{str_count}I", man, pool_hdr)
    base = 8 + strings_start
    strings = []
    for off in offsets:
        p = base + off
        if utf8:
            n = man[p + 1]
            strings.append(man[p + 2:p + 2 + n].decode("utf-8", "replace"))
        else:
            n = struct.unpack_from("<H", man, p)[0]
            strings.append(man[p + 2:p + 2 + n * 2].decode("utf-16-le", "replace"))
    pkg = [s for s in strings if s.startswith("app.netmirror")]
    check(bool(pkg), f"patched application id present: {sorted(set(pkg))[:2]}")
    check("app.netmirror.nmv2" not in strings,
          "original package id replaced (can be installed side by side)")

    cert_subject = cert.subject.rfc4514_string()
    print(f"\n  signer : {cert_subject}")
    print(f"  valid  : {cert.not_valid_before.date()} -> {cert.not_valid_after.date()}")
    print(f"  apk    : {len(data):,} bytes")

    if fail:
        print(f"\n{len(fail)} CHECK(S) FAILED")
        return 1
    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1
                  else "build/netmirror-noads.apk"))
