#!/usr/bin/env python3
"""acme-mock.py — local ACME (RFC 8555) test directory.

Gate-only mock (tests/qemu/group2.sh acme): HTTPS server
presenting a Let's-Encrypt-shaped ECDSA chain (P-256 or
P-384 leaf signed SHA-384 by a P-384 intermediate under a
pinned P-384 root; the gate generates the certs with
openssl), implementing directory, newNonce, newAccount,
newOrder, authorization + http-01 challenge (fetches the
key authorization from the guest httpd via the hostfwd port
and verifies the account thumbprint), finalize (verifies
the CSR with openssl, signs SHA-384 with the intermediate),
and certificate download (leaf + intermediate + root).
JWS ES256 signatures and Replay-Nonce single-use are
verified for real; this is a mock directory, not a CA
product. --directory-only serves an empty directory object
so the gate can prove one full TLS handshake (chain +
CertificateVerify) without a whole issuance. Prints MOCK
lines the gate checks.
"""
import argparse, base64, hashlib, json, os, secrets, ssl
import subprocess, sys, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

P256_P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
P256_N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
P256_A = P256_P - 3
P256_G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
          0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)

def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def ec_add(p, q):
    if p is None: return q
    if q is None: return p
    x1, y1 = p; x2, y2 = q
    if x1 == x2 and (y1 + y2) % P256_P == 0: return None
    if p == q:
        m = (3 * x1 * x1 + P256_A) * pow(2 * y1, -1, P256_P) % P256_P
    else:
        m = (y2 - y1) * pow(x2 - x1, -1, P256_P) % P256_P
    x3 = (m * m - x1 - x2) % P256_P
    return (x3, (m * (x1 - x3) - y1) % P256_P)

def ec_mul(k, p):
    r = None
    while k:
        if k & 1: r = ec_add(r, p)
        p = ec_add(p, p); k >>= 1
    return r

def ecdsa_verify(pub_xy, digest, sig):
    r = int.from_bytes(sig[:32], "big")
    s = int.from_bytes(sig[32:], "big")
    if not (1 <= r < P256_N and 1 <= s < P256_N):
        return False
    z = int.from_bytes(digest, "big")
    w = pow(s, -1, P256_N)
    pt = ec_add(ec_mul(z * w % P256_N, P256_G),
                ec_mul(r * w % P256_N, pub_xy))
    return pt is not None and pt[0] % P256_N == r

class Mock:
    def __init__(self, a):
        self.a = a
        self.base = f"https://10.0.2.2:{a.port}"
        self.nonces = set()
        self.account = None      # (kid, jwk, thumbprint)
        self.order = None
        self.authz_status = "pending"
        self.token = secrets.token_urlsafe(24)
        self.cert_pem = None
        self.log = []
    def note(self, msg):
        self.log.append(msg)
        print(f"MOCK {msg}", flush=True)
    def new_nonce(self):
        n = secrets.token_urlsafe(16)
        self.nonces.add(n)
        return n

M = None

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def reply(self, code, body=b"", ctype="application/json",
              extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Replay-Nonce", M.new_nonce())
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
    def do_HEAD(self): self.route()
    def do_GET(self): self.route()
    def do_POST(self): self.route()
    def route(self):
        path = self.path
        if path == "/directory":
            if M.a.directory_only:
                return self.reply(200, {})
            return self.reply(200, {
                "newNonce": f"{M.base}/new-nonce",
                "newAccount": f"{M.base}/new-account",
                "newOrder": f"{M.base}/new-order",
                "revokeCert": f"{M.base}/revoke-cert",
                "keyChange": f"{M.base}/key-change",
                "meta": {"termsOfService": f"{M.base}/tos"}})
        if path == "/new-nonce":
            return self.reply(200, b"")
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        jws = self.verify_jws(raw, path)
        if jws is None:
            return
        payload, prot = jws
        if path == "/new-account":
            jwk = prot["jwk"]
            canon = json.dumps(
                {k: jwk[k] for k in ("crv", "kty", "x", "y")},
                separators=(",", ":"), sort_keys=True).encode()
            thumb = base64.urlsafe_b64encode(
                hashlib.sha256(canon).digest()).rstrip(b"=").decode()
            kid = f"{M.base}/acct/1"
            M.account = (kid, jwk, thumb)
            M.note(f"account created kid={kid} jws-verified")
            return self.reply(201, {"status": "valid",
                "contact": payload.get("contact", [])},
                extra={"Location": kid})
        if path == "/new-order":
            ident = payload["identifiers"][0]["value"]
            M.order = {"domain": ident, "status": "pending"}
            M.note(f"order created domain={ident}")
            return self.reply(201, self.order_json(),
                              extra={"Location": f"{M.base}/order/1"})
        if path == "/authz/1":
            return self.reply(200, {
                "status": M.authz_status,
                "identifier": {"type": "dns",
                               "value": M.order["domain"]},
                "challenges": [{
                    "type": "http-01",
                    "url": f"{M.base}/chall/1",
                    "status": M.authz_status,
                    "token": M.token}]})
        if path == "/chall/1":
            return self.challenge()
        if path == "/finalize/1":
            return self.finalize(payload)
        if path == "/order/1":
            return self.reply(200, self.order_json())
        if path == "/cert/1":
            M.note("certificate downloaded")
            return self.reply(200, M.cert_pem,
                              ctype="application/pem-certificate-chain")
        return self.reply(404, {"type": "urn:ietf:params:acme:error:malformed",
                                "detail": "unknown path"})
    def order_json(self):
        o = {"status": M.order["status"],
             "identifiers": [{"type": "dns",
                              "value": M.order["domain"]}],
             "authorizations": [f"{M.base}/authz/1"],
             "finalize": f"{M.base}/finalize/1"}
        if M.cert_pem:
            o["status"] = "valid"
            o["certificate"] = f"{M.base}/cert/1"
        return o
    def verify_jws(self, raw, path):
        try:
            j = json.loads(raw)
            prot = json.loads(b64d(j["protected"]))
            payload = json.loads(b64d(j["payload"])) \
                if j["payload"] else {}
            sig = b64d(j["signature"])
        except Exception as e:
            self.reply(400, {"type": "urn:ietf:params:acme:error:malformed",
                             "detail": str(e)})
            return None
        if prot.get("alg") != "ES256" or \
                prot.get("url") != f"{M.base}{path}":
            self.reply(400, {"type": "urn:ietf:params:acme:error:malformed",
                             "detail": "alg/url mismatch"})
            return None
        nonce = prot.get("nonce", "")
        if nonce not in M.nonces:
            M.note("badNonce rejected")
            self.reply(400, {"type": "urn:ietf:params:acme:error:badNonce",
                             "detail": "unknown or reused nonce"})
            return None
        M.nonces.discard(nonce)
        if "jwk" in prot:
            jwk = prot["jwk"]
        elif M.account and prot.get("kid") == M.account[0]:
            jwk = M.account[1]
        else:
            self.reply(400, {"type": "urn:ietf:params:acme:error:accountDoesNotExist",
                             "detail": "unknown kid"})
            return None
        pub = (int.from_bytes(b64d(jwk["x"]), "big"),
               int.from_bytes(b64d(jwk["y"]), "big"))
        digest = hashlib.sha256(
            f"{j['protected']}.{j['payload']}".encode()).digest()
        if not ecdsa_verify(pub, digest, sig):
            M.note("JWS signature REJECTED")
            self.reply(403, {"type": "urn:ietf:params:acme:error:unauthorized",
                             "detail": "bad JWS signature"})
            return None
        return payload, prot
    def challenge(self):
        url = (f"http://127.0.0.1:{M.a.http_port}"
               f"/.well-known/acme-challenge/{M.token}")
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                got = r.read().decode().strip()
        except Exception as e:
            M.note(f"http-01 fetch failed: {e}")
            M.authz_status = "invalid"
            return self.reply(200, {"type": "http-01",
                                    "status": "invalid"})
        expect = f"{M.token}.{M.account[2]}"
        if got == expect:
            M.authz_status = "valid"
            M.order["status"] = "ready"
            M.note("http-01 key authorization verified")
        else:
            M.authz_status = "invalid"
            M.note(f"http-01 mismatch got={got!r}")
        return self.reply(200, {"type": "http-01",
                                "url": f"{M.base}/chall/1",
                                "status": M.authz_status,
                                "token": M.token})
    def finalize(self, payload):
        csr_der = b64d(payload["csr"])
        csr_path = os.path.join(M.a.workdir, "csr.der")
        open(csr_path, "wb").write(csr_der)
        v = subprocess.run(
            ["openssl", "req", "-inform", "DER", "-in", csr_path,
             "-noout", "-verify", "-subject", "-nameopt", "RFC2253"],
            capture_output=True, text=True)
        subj = v.stdout + v.stderr
        M.note(f"csr verify rc={v.returncode} {subj.strip()[:80]}")
        if v.returncode != 0:
            return self.reply(400, {
                "type": "urn:ietf:params:acme:error:badCSR",
                "detail": subj[:200]})
        ext = os.path.join(M.a.workdir, "leaf.ext")
        open(ext, "w").write(
            f"subjectAltName=DNS:{M.order['domain']}\n"
            "basicConstraints=critical,CA:FALSE\n"
            "keyUsage=critical,digitalSignature\n"
            "extendedKeyUsage=serverAuth\n")
        leaf = os.path.join(M.a.workdir, "leaf.pem")
        r = subprocess.run(
            ["openssl", "x509", "-req", "-inform", "DER",
             "-in", csr_path, "-CA", M.a.ca_pem, "-CAkey", M.a.ca_key,
             "-CAcreateserial", "-days", "90",
             f"-{M.a.sign_digest}",
             "-extfile", ext, "-out", leaf],
            capture_output=True, text=True)
        if r.returncode != 0:
            M.note(f"signing failed {r.stderr[:160]}")
            return self.reply(500, {"detail": "signing failed"})
        M.cert_pem = open(leaf, "rb").read() + \
            open(M.a.ca_pem, "rb").read()
        if M.a.chain_pem:
            M.cert_pem += open(M.a.chain_pem, "rb").read()
        M.order["status"] = "valid"
        M.note(f"certificate issued for {M.order['domain']}")
        return self.reply(200, self.order_json())

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18443)
    ap.add_argument("--http-port", type=int, default=18103)
    ap.add_argument("--cert", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--ca-pem", required=True,
                    help="issuing CA (intermediate) PEM")
    ap.add_argument("--ca-key", required=True)
    ap.add_argument("--chain-pem", default=None,
                    help="extra PEM appended to the download "
                         "(root), after the issuing CA")
    ap.add_argument("--sign-digest", default="sha384")
    ap.add_argument("--directory-only", action="store_true",
                    help="serve {} at /directory (handshake "
                         "proof without issuance)")
    ap.add_argument("--workdir", default="build/group2/acme")
    a = ap.parse_args()
    global M
    M = Mock(a)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    # No set_ciphersuites on this Python/OpenSSL; TLS 1.3 only
    # and the client offers only TLS_CHACHA20_POLY1305_SHA256,
    # so the negotiated suite is still ChaCha20-Poly1305.
    ctx.load_cert_chain(a.cert, a.key)
    srv = ThreadingHTTPServer(("0.0.0.0", a.port), H)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    print(f"MOCK listening on {a.port}", flush=True)
    srv.serve_forever()

if __name__ == "__main__":
    main()
