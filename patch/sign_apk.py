#!/usr/bin/env python3
"""
Repack + sign the NetMirror APK without the Android SDK.

Why this exists: the usual route (apktool / zipalign / apksigner) needs a JDK,
which is not present in every environment. Android 7.0+ (this app's minSdk is 24)
accepts an APK that carries only the **APK Signature Scheme v2** signature, and v2
can be produced with nothing but `cryptography` + the stdlib:

  1. repack the decompiled tree (assets/index.android.bundle already replaced),
  2. protect the manifest/application id (keeps the WebView + storage working),
  3. build the v2 signed-data block over the zip's three region digests,
  4. append it as the APK Signing Block before the central directory.

Usage
  python3 sign_apk.py --tree .. --out build/netmirror-noads.apk \
                      --keystore build/dev.p12 [--package app.netmirror.nmv2 \
                      --label "NetMirror NoAds" --version-name 3.1.1]

Needs:  pip install cryptography
"""

import argparse
import datetime as dt
import hashlib
import os
import secrets
import shutil
import struct
import sys
import zipfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID

# --------------------------------------------------------------------- constants

APK_SIG_BLOCK_MAGIC = b"APK Sig Block 42"
V2_BLOCK_ID = 0x7109871A

# zip entries that must stay uncompressed and 4-byte aligned for the platform
ALIGN_ENTRIES = (b"AndroidManifest.xml", b"resources.arsc")

SKIP_DIRS = {".git", "patch", "build", "release", "node_modules", ".arena", "__pycache__"}
SKIP_FILES = {"FINDINGS.md", "README.md", ".gitignore"}


# ----------------------------------------------------------------------- helpers

def log(msg):
    print(f"    {msg}", flush=True)


def chunked_sha256(data):
    """SHA-256 digest of a region, split into 1 MiB chunks (v2 requires this)."""
    CHUNK = 1024 * 1024
    digests = []
    for i in range(0, len(data), CHUNK):
        digests.append(hashlib.sha256(data[i:i + CHUNK]).digest())
    # top-level digest over the chunk digests, prefixed with chunk count
    top = hashlib.sha256(b"\x5a" + struct.pack("<I", len(digests)) + b"".join(digests)).digest()
    return top


def lp(data: bytes) -> bytes:
    """uint32 length prefix."""
    return struct.pack("<I", len(data)) + data


def lp_seq(items) -> bytes:
    """uint32 count, then each item length-prefixed."""
    return struct.pack("<I", len(items)) + b"".join(lp(i) for i in items)


# ------------------------------------------------------------- axml patching

def patch_axml(xml: bytes, package: str, label: str, version_name: str) -> bytes:
    """Rewrite manifest strings in place.

    The Android binary XML format keeps every string in a pool with fixed-size
    length fields, so any replacement of equal byte length is safe and needs no
    re-serialisation. `app.netmirror.nmv2` (19 chars) is swapped for another
    19-char id so the APK can coexist with the official build.
    """
    if len(package) > 18:
        raise SystemExit(
            f"application id must be <= 18 chars: the AXML pool slot holds "
            f"'app.netmirror.nmv2' and a shorter id is NUL-padded (got "
            f"{len(package)}: {package!r})"
        )
    out = bytearray(xml)
    pool_type, pool_hdr, pool_size = struct.unpack_from("<HHI", out, 8)
    if pool_type != 0x0001:
        raise SystemExit("no XML string pool: unexpected AXML layout")
    str_count, _styles, flags, strings_start, _ss = struct.unpack_from("<IIIII", out, 16)
    utf8 = bool(flags & 0x100)
    offsets = struct.unpack_from(f"<{str_count}I", out, pool_hdr)
    base = 8 + strings_start

    def read_str(off):
        p = base + off
        if utf8:                                  # u8 utf16len, u8 utf8len, bytes, NUL
            _u16 = out[p]
            n = out[p + 1]
            p += 2
            return bytes(out[p:p + n]), p + n + 1, "u8"
        n = struct.unpack_from("<H", out, p)[0]   # u16 length, u16 chars, NUL
        p += 2
        return bytes(out[p:p + n * 2]), p + n * 2 + 2, "u16"

    def slots(off):
        """Total bytes a string occupies, including prefix and terminator."""
        raw, nxt, _kind = read_str(off)
        return nxt - (base + off), len(raw)

    def write_str(start, kind, raw, slot_len):
        """Rewrite a string in place, preserving the slots of the old value.

        Strings in the pool are 2-byte length prefixed and NUL terminated, and
        ResStringPool stores them back to back, so a shorter replacement has to
        be NUL-padded to the original length rather than shortened.
        """
        if kind == "u16":
            n = len(raw) // 2
            out[start] = n & 0xFF
            out[start + 1] = n >> 8
            body = raw
            end = start + 2 + len(body)
            out[start + 2:end] = body
            out[end:end + 2] = b"\x00\x00"
            fill = end + 2
        else:
            n = len(raw)
            out[start] = n
            out[start + 1] = n
            body = raw
            end = start + 2 + len(body)
            out[start + 2:end] = body
            out[end] = 0
            fill = end + 1
        # A shorter value keeps the old slot width, so the following string's
        # offset in the pool stays valid: zero-fill the tail.
        for i in range(fill, start + slot_len):
            out[i] = 0

    changed = 0
    for i in range(str_count):
        raw, nxt, kind = read_str(offsets[i])
        slot_len = nxt - (base + offsets[i])
        text = raw.decode("utf-16-le" if kind == "u16" else "utf-8")
        if text == "app.netmirror.nmv2":
            enc = package.encode("utf-16-le" if kind == "u16" else "utf-8")
            if len(enc) > len(raw):
                raise SystemExit(f"package id too long for the AXML pool slot: {package!r}")
            write_str(base + offsets[i], kind, enc, slot_len)
            changed += 1
        elif text == "NetMirror" and label:
            enc = label.encode("utf-16-le" if kind == "u16" else "utf-8")
            if len(enc) <= len(raw):
                write_str(base + offsets[i], kind, enc, slot_len)  # NUL-padded
                changed += 1
        elif text == "3.1" and version_name:
            enc = version_name.encode("utf-16-le" if kind == "u16" else "utf-8")
            if len(enc) <= len(raw):
                write_str(base + offsets[i], kind, enc, slot_len)
                changed += 1

    if changed == 0:
        raise SystemExit("nothing patched in AndroidManifest.xml (pool not found)")
    log(f"package id -> {package}")
    return bytes(out)


# ---------------------------------------------------------------- zip repack

def collect_files(tree: str):
    out = []
    for root, dirs, files in os.walk(tree):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in sorted(files):
            if f in SKIP_FILES or f.endswith((".apk", ".idsig")):
                continue   # never pack a previous build into the next one
            full = os.path.join(root, f)
            rel = os.path.relpath(full, tree).replace(os.sep, "/")
            out.append((rel, full))
    out.sort(key=lambda x: x[0])
    return out


def repack(tree: str, dest: str) -> bytearray:
    """Write a zip with 4-byte-aligned stored entries (resources.arsc, *.so)."""
    if os.path.exists(dest):
        os.remove(dest)

    def aligned_extra(base_offset: int, align: int) -> bytes:
        """Smallest valid 'extra field' that puts the file data on an `align` edge.

        The field is only ever added, never removed, and the local-header extra
        length is part of the offset we are aligning, so it is a fixed point.
        Total length is 4 + n, which is why lengths 1..3 are unusable.
        """
        need = (-base_offset) % align
        if need == 0:
            return b""
        total = need if need >= 4 else need + align    # 1..3 byte extras are invalid
        n = total - 4
        return struct.pack("<HH", 0xD935, n) + b"\x00" * n

    zf = zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=6)
    try:
        for rel, full in collect_files(tree):
            low = rel.lower()
            if low.startswith("meta-inf/") and low.endswith(
                ("manifest.mf", ".sf", ".rsa", ".dsa", ".ec")
            ):
                continue  # stale v1 signature; v2 replaces it
            data = open(full, "rb").read()
            info = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            name = rel.encode()
            if rel.endswith(".so"):
                # extractNativeLibs=false -> the loader mmaps these straight out
                # of the archive; 16 KB pages are the new platform norm.
                info.compress_type = zipfile.ZIP_STORED
                base = zf.fp.tell() + 30 + len(name)
                info.extra = aligned_extra(base, 16384)
            elif name in ALIGN_ENTRIES or rel.endswith(".arsc"):
                info.compress_type = zipfile.ZIP_STORED
                base = zf.fp.tell() + 30 + len(name)
                info.extra = aligned_extra(base, 4)
            else:
                info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    finally:
        zf.close()

    with zipfile.ZipFile(dest) as check_zip:
        bad = check_zip.testzip()
        if bad:
            raise SystemExit(f"repack produced a corrupt entry: {bad}")
    return bytearray(open(dest, "rb").read())


# ------------------------------------------------------------- v2 construction

def make_keystore(path: str):
    if os.path.exists(path):
        log(f"reusing keystore {path}")
        key = serialization.load_pem_private_key(open(path, "rb").read(), None)
        cert = x509.load_pem_x509_certificate(
            open(path.replace(".pem", "") + ".crt.pem", "rb").read()
        )
        return key, cert

    log(f"generating new 2048-bit RSA key + self-signed cert -> {path}")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "NetMirror NoAds (personal rebuild)"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "personal"),
        x509.NameAttribute(NameOID.COUNTRY_NAME, "IN"),
    ])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(dt.datetime(2025, 1, 1))
        .not_valid_after(dt.datetime(2055, 1, 1))
        .sign(key, hashes.SHA256())
    )
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    open(path, "wb").write(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    open(path.replace(".pem", "") + ".crt.pem", "wb").write(
        cert.public_bytes(serialization.Encoding.PEM)
    )
    return key, cert


SIG_ALG_RSA_PKCS1_SHA256 = 0x0103      # RSASSA-PKCS1-v1_5 with SHA2-256
DIGEST_ALG_SHA256 = 1                  # SHA2-256, chunked


def v2_signer(key, cert, digests):
    """Encode the single signer of an APK Signature Scheme v2 block.

    Structure (all integers little-endian, "lp" = uint32 length prefix):

        signer:  lp(signed-data) lp-seq(signatures) lp(public key)
        sigs:    uint32 sig-alg-id, lp(signature)
        signed:  lp-seq(digest algos) lp-seq(certs) lp-seq(digests)
        digests: one per zip section, SHA-256 over 1 MiB chunks
    """
    digest_algos = lp_seq([lp(struct.pack("<I", DIGEST_ALG_SHA256))])
    certs = lp_seq([lp(cert.public_bytes(serialization.Encoding.DER))])

    signed_data = digest_algos + certs + lp_seq([lp(d) for d in digests])

    signature = key.sign(signed_data, padding.PKCS1v15(), hashes.SHA256())
    signatures = lp_seq([struct.pack("<I", SIG_ALG_RSA_PKCS1_SHA256) + lp(signature)])
    public_key = cert.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return lp(signed_data) + signatures + lp(public_key)


def build_apk_sig_block(pairs):
    """pairs: list of (uint32 id, bytes value). Returns the full signing block.

    Layout (APK Signature Scheme v2 / "APK Signing Block"):
        uint64 size            <- counts everything that follows this field
        repeat: uint64 len, uint32 id, value[len-4]
        uint64 size            <- same value again
        16 bytes "APK Sig Block 42"
    """
    items = b"".join(
        struct.pack("<Q", 4 + len(v)) + struct.pack("<I", i) + v for i, v in pairs
    )
    size = len(items) + 8 + 16          # items + trailing size + magic
    block = struct.pack("<Q", size) + items + struct.pack("<Q", size) + APK_SIG_BLOCK_MAGIC
    assert len(block) == size + 8, (len(block), size + 8)
    return block


def sign_apk(zip_bytes: bytearray, key, cert) -> bytes:
    # locate the End of Central Directory record
    eocd_off = zip_bytes.rfind(b"PK\x05\x06")
    if eocd_off < 0:
        raise SystemExit("no EOCD record: not a zip")
    eocd_orig = zip_bytes[eocd_off:eocd_off + 22]
    cd_size, cd_off = struct.unpack_from("<II", eocd_orig, 12)

    contents_before_cd = bytes(zip_bytes[:cd_off])
    central_dir = bytes(zip_bytes[cd_off:cd_off + cd_size])

    # The signing block sits between the entries and the central directory, so
    # the CD offset stored in the EOCD has to move by the block's length. The
    # length does not depend on the offset, so one fix-up pass is enough.
    block_len = 0
    for _ in range(3):
        eocd = bytearray(eocd_orig)
        struct.pack_into("<I", eocd, 16, cd_off + block_len)
        eocd_bytes = bytes(eocd)
        digests = [
            chunked_sha256(contents_before_cd),
            chunked_sha256(central_dir),
            chunked_sha256(eocd_bytes),
        ]
        signer = v2_signer(key, cert, digests)
        value = lp_seq([signer])                    # exactly one signer
        block = build_apk_sig_block([(V2_BLOCK_ID, value)])
        if len(block) == block_len:
            break
        block_len = len(block)
    else:
        raise SystemExit("signing block did not stabilise")

    return contents_before_cd + block + central_dir + eocd_bytes


# ----------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--tree", default=os.path.dirname(here), help="decompiled APK root")
    ap.add_argument("--out", default=os.path.join(here, "build", "netmirror-noads.apk"))
    ap.add_argument("--keystore", default=os.path.join(here, "build", "netmirror.pem"))
    ap.add_argument("--package", default="app.netmirror.noad",
                    help="new application id (<= 18 chars so it fits the manifest)")
    ap.add_argument("--label", default="NetMirror NoAds")
    ap.add_argument("--version-name", default="3.1.1")
    ap.add_argument("--bundle", default=os.path.join(here, "build", "index.android.bundle"),
                    help="compiled Hermes bundle to drop into assets/")
    ap.add_argument("--keep-manifest", action="store_true",
                    help="do not touch AndroidManifest.xml at all")
    args = ap.parse_args()

    tree = os.path.abspath(args.tree)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)

    bundle = os.path.join(tree, "assets", "index.android.bundle")
    if not os.path.exists(bundle):
        raise SystemExit(f"missing {bundle}: run scripts/build-bundle.sh first")
    print(f"[1/4] tree {tree}")
    log(f"bundle {os.path.getsize(bundle):,} bytes")

    # patch the manifest in a scratch copy of the tree
    scratch = os.path.join(os.path.dirname(os.path.abspath(args.out)), "apk-tree")
    if os.path.exists(scratch):
        shutil.rmtree(scratch)
    shutil.copytree(tree, scratch, ignore=shutil.ignore_patterns(
        *SKIP_DIRS, *SKIP_FILES))
    if not args.keep_manifest:
        mpath = os.path.join(scratch, "AndroidManifest.xml")
        src = open(mpath, "rb").read()          # read fully before truncating
        patched = patch_axml(src, args.package, args.label, args.version_name)
        with open(mpath, "wb") as fh:
            fh.write(patched)

    if args.bundle and os.path.exists(args.bundle):
        shutil.copy2(args.bundle, os.path.join(scratch, "assets", "index.android.bundle"))
        log(f"staged compiled bundle ({os.path.getsize(args.bundle):,} bytes)")
    else:
        log("WARNING: no compiled bundle supplied; the original one is being packed")

    print("[2/4] repacking (4-byte aligned, manifest/resources stored)")
    unsigned = os.path.join(os.path.dirname(os.path.abspath(args.out)), "unsigned.apk")
    zip_bytes = repack(scratch, unsigned)
    log(f"unsigned {len(zip_bytes):,} bytes")

    print("[3/4] signing (APK Signature Scheme v2)")
    key, cert = make_keystore(args.keystore)
    signed = sign_apk(zip_bytes, key, cert)
    open(args.out, "wb").write(signed)
    log(f"signed {len(signed):,} bytes")

    print("[4/4] self-check")
    check(args.out)
    print(f"\n==> {args.out}\n    adb install -r \"{args.out}\"")


def check(path):
    data = open(path, "rb").read()
    eocd_off = data.rfind(b"PK\x05\x06")
    cd_size, cd_off = struct.unpack_from("<II", data, eocd_off + 12)
    assert cd_off + cd_size == eocd_off, "central directory not contiguous with EOCD"

    magic_off = cd_off - 16
    assert data[magic_off:cd_off] == APK_SIG_BLOCK_MAGIC, "signing block magic missing"
    size_at_end = struct.unpack_from("<Q", data, magic_off - 8)[0]
    block_start = cd_off - (size_at_end + 8)      # block length = size + leading size field
    size_at_start = struct.unpack_from("<Q", data, block_start)[0]
    assert size_at_start == size_at_end, (
        f"signing block size mismatch: {size_at_start} vs {size_at_end}")
    log(f"APK Signing Block ok ({size_at_end + 8:,} bytes) before central directory")

    zf = zipfile.ZipFile(path)
    bad = zf.testzip()
    assert bad is None, f"corrupt entry {bad}"
    names = zf.namelist()
    assert "AndroidManifest.xml" in names and "classes.dex" in names
    log(f"{len(names)} entries, zip integrity ok, "
        f"manifest {len(zf.read('AndroidManifest.xml')):,} B")
    for must in ("lib/arm64-v8a/libhermes.so", "assets/index.android.bundle"):
        assert must in names, f"missing {must}"
    log("hermes runtime + patched bundle present")


if __name__ == "__main__":
    sys.exit(main())
