#!/usr/bin/env python3
"""
af_har_decode.py — decode exactly ONE AppsFlyer event body from a ProxyPin HAR
export and print the decrypted event object on stdout.

stdout is the event payload object, verbatim, one document, nothing else.
Diagnostics go to stderr. The exit code tells the wrapper what happened.

Usage:
  python3 af_har_decode.py capture.har                  # first decodable event
  python3 af_har_decode.py capture.har --index 3        # 4th one
  python3 af_har_decode.py capture.har --event af_purchase
  python3 af_har_decode.py capture.har --compact        # single line
  python3 af_har_decode.py capture.har --dev-key K      # key for unknown app_ids
  python3 af_har_decode.py capture.har --all            # array of every event
  python3 af_har_decode.py capture.har --verbose        # candidate list on stderr

Exit codes:
  0  event emitted
  1  HAR read fine, no AppsFlyer event POST found
  2  event POST found, none decodable (no dev key / bad padding)
  3  usage error, unreadable HAR, or index out of range
"""
import sys, json, hashlib, argparse
from urllib.parse import urlparse, parse_qs

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except ImportError:
    sys.exit("need: pip install cryptography")

# app_id / bundle id (query param) -> AppsFlyer dev key.
DEV_KEYS = {
    "com.zombie.idleminertycoon": "Ko6tMi9uqZbPBgJsKCuAUd",
    "com.bringiton.big.cash.legends": "o9i4UfdHSXpeTVY2SWsJBY",
    "6741860812": "o9i4UfdHSXpeTVY2SWsJBY",          # Cash Legends iOS
    "6446766326": "fUDvrqAnQaMcVAewAbNym5",
    "6504572215": "fUDvrqAnQaMcVAewAbNym5",
    "com.outloud.idlefrog": "fUDvrqAnQaMcVAewAbNym5",
    "6443958997": "WFk4i4o88dpDVXwgqrfPE5",
    "6746812597": "WuNmQs5gSp5pPX3omF5SEN",
    "6711353682": "JxvrkiKEwMebu8Qh4zfUaj",
    "com.mpl.iosapp": "dCwcqTayHu5GqRvdZWG3FL",      # MPL iOS
    "1447849626": "dCwcqTayHu5GqRvdZWG3FL",
    "com.kalshi.mobile": "tgYwhcE8P7pu9dPjuZpbin",   # Kalshi
    "1632713844": "tgYwhcE8P7pu9dPjuZpbin",
    "com.global.mus.ios": "u9kMsXhVmK5M8WvvxXkk8C",   # MU: Dark Epoch
}
ZERO_SALT = b"\x00" * 8


def derive_key(dev_key, iterations=10000, key_len=16):
    return hashlib.pbkdf2_hmac("sha1", dev_key.encode(), ZERO_SALT, iterations, key_len)


def decrypt(data, dev_key):
    if len(data) <= 24 or len(data) % 16 != 8:
        raise ValueError("not ct|iv(16)|salt(8) layout")
    key = derive_key(dev_key)
    iv, ct = data[-24:-8], data[:-24]
    d = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    pad = d.update(ct) + d.finalize()
    n = pad[-1]
    if not (1 <= n <= 16 and pad[-n:] == bytes([n]) * n):
        raise ValueError("bad PKCS7 padding (wrong dev key?)")
    return pad[:-n]


def body_bytes(entry):
    """Raw POST body bytes from a HAR entry, latin-1 preserved."""
    pd = entry.get("request", {}).get("postData")
    if not pd or "text" not in pd:
        return None
    return pd["text"].encode("latin-1")


def is_af_event(url):
    return "appsflyersdk.com" in url and ("androidevent" in url or "iosevent" in url)


def is_event_object(obj):
    return isinstance(obj, dict) and bool(obj.get("eventName") or obj.get("event"))


def out(obj, args):
    if args.compact:
        print(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))
    else:
        print(json.dumps(obj, indent=2, ensure_ascii=False))


def fail(status, code, args, **extra):
    out({"status": status, **extra}, args)
    return code


def collect(paths, fallback_key=None):
    recs = []
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            har = json.load(fh)
        for e in har.get("log", {}).get("entries", []):
            req = e.get("request", {})
            url = req.get("url", "")
            if req.get("method") != "POST" or not is_af_event(url):
                continue
            app_id = (parse_qs(urlparse(url).query).get("app_id") or [None])[0]
            rec = {"status": "ok", "app_id": app_id, "url": url, "file": path}
            dev_key = DEV_KEYS.get(app_id) or fallback_key
            if not dev_key:
                rec["status"] = "no-dev-key"
            else:
                try:
                    obj = json.loads(decrypt(body_bytes(e), dev_key))
                    if not is_event_object(obj):
                        rec["status"] = "not-an-event"
                    else:
                        rec["payload"] = obj
                except Exception as ex:
                    rec["status"] = f"decrypt-fail: {ex}"
            recs.append(rec)
    return recs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("har", nargs="+")
    ap.add_argument("--index", type=int, default=0,
                    help="which decodable event to emit (0-based, negatives ok)")
    ap.add_argument("--event", help="only consider this eventName/event")
    ap.add_argument("--dev-key", help="fallback dev key for unknown app_ids")
    ap.add_argument("--compact", action="store_true", help="one line instead of indented")
    ap.add_argument("--all", action="store_true", help="emit an array of every event")
    ap.add_argument("--verbose", action="store_true", help="list candidates on stderr")
    a = ap.parse_args()

    try:
        recs = collect(a.har, a.dev_key)
    except Exception as ex:
        return fail("har-error", 3, a, error=str(ex))

    if a.verbose:
        for i, r in enumerate(recs):
            print(f"[{i}] {r['status']} {r['app_id']} {r['url'][:90]}", file=sys.stderr)

    events = [r for r in recs if r["status"] == "ok"]
    if a.event:
        events = [r for r in events
                  if a.event in (r["payload"].get("event"), r["payload"].get("eventName"))]

    if a.all:
        out([r["payload"] for r in events], a)
        return 0 if events else 1

    if not events:
        first = recs[0] if recs else None
        return fail(
            "no-decodable-event" if recs else "no-appsflyer-event",
            2 if recs else 1, a,
            scanned=len(recs),
            reason=first["status"] if first else None,
            app_id=first["app_id"] if first else None,
        )

    try:
        rec = events[a.index]
    except IndexError:
        return fail("index-out-of-range", 3, a, index=a.index, available=len(events))

    out(rec["payload"], a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
